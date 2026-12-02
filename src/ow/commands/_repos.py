"""The "make a repo usable here" flow that `ow repo add` and `ow add` both run."""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from ow import term
from ow.core import bases, git, stacks
from ow.core.git import origin_head, remotes_of
from ow.core.paths import repos_dir
from ow.core.plan import GitStep, OwStep, Step
from ow.errors import UsageError
from ow.recipes.removal import PR_REFS, branch_is_pushed, orphan_commits
from ow.recipes.tracking import tracking_steps


def _apply(step: GitStep) -> None:
    """Run `step` in this process (inside another step); a failure raises."""
    result = git.run(step.argv)
    if result.returncode != 0:
        raise git.GitFailed(step.argv, result.returncode, result.stderr, result.stdout)


def head_upstream_steps(
    bare: Path,
    branch: str,
    head_branch: str,
    head_remote: str | None,
    head_url: str | None,
) -> tuple[Step, ...]:
    """The steps that make a PR's head branch `<head_remote>/<head_branch>` the upstream of `branch`.

    The remote is added to `bare` when it has none of that name. A head branch that cannot be
    fetched (a deleted fork) only warns: `branch` is then left without an upstream.
    """
    if head_remote is None:
        term.warn(f"{bare.stem}: head repository of the PR is unknown (deleted fork?); {branch} has no upstream")
        return ()
    steps: list[Step] = []
    if head_remote not in git.remotes(bare):
        if head_url is None:
            term.warn(f"{bare.stem}: no URL for remote {head_remote}; {branch} has no upstream")
            return ()
        key = f"remote.{head_remote}"
        steps.extend(
            (
                GitStep(("git", "-C", str(bare), "remote", "add", head_remote, head_url)),
                GitStep(("git", "-C", str(bare), "config", f"{key}.tagOpt", "--no-tags")),
                GitStep(("git", "-C", str(bare), "config", "--unset-all", f"{key}.fetch")),
            )
        )
    fetch = (
        "git", "-C", str(bare), "fetch", head_remote,
        f"+refs/heads/{head_branch}:refs/remotes/{head_remote}/{head_branch}",
    )

    def _run() -> None:
        result = git.run(fetch)
        if result.returncode != 0:
            reason = (result.stderr.strip().splitlines() or ["fetch failed"])[-1]
            term.warn(
                f"{bare.stem}: cannot fetch {head_branch} from {head_remote} ({reason}); "
                f"{branch} has no upstream"
            )
            return
        for step in tracking_steps(str(bare), branch, head_remote, head_branch):
            _apply(step)

    steps.append(OwStep(shown=git.show(fetch, None), run=_run))
    return tuple(steps)


def origin_has(bare: Path, branch: str) -> bool:
    """Whether `origin` in `bare` has `branch`."""
    try:
        return git.remote_has_branch(bare, "origin", branch)
    except git.GitFailed:
        return False


def resolve_base(
    name: str,
    base: str | None,
    others: Mapping[str, str],
) -> tuple[str, str]:
    """The default base of `name` and the source it came from (`--base` wins)."""
    bare = repos_dir() / f"{name}.git"

    def has(branch: str) -> bool:
        return origin_has(bare, branch)

    if base is not None:
        return bases.parse_base_for(base, name), "--base"
    inferred = bases.infer_default_base(others, has, origin_head(bare))
    if inferred is None:
        raise UsageError(f"no default base for {name}; pass --base")
    return inferred


def base_for(name: str, base: str | None, recorded: str | None, others: Mapping[str, str]) -> str:
    """The base to add `name` at: `--base`, its recorded value, or the inferred default."""
    if base is not None:
        return bases.parse_base_for(base, name)
    if recorded is not None:
        return recorded
    resolved, source = resolve_base(name, None, others)
    term.out(f"# {name}: default base {resolved} ({source})")
    return resolved


def _run_line(argv: Sequence[str], *, live: bool = False) -> str:
    """Print a git line, run it, and return its stdout; a failure raises `GitFailed`."""
    term.out(git.show(argv, None))
    result = git.run(argv, live=live)
    if result.returncode != 0:
        raise git.GitFailed(argv, result.returncode, result.stderr, result.stdout)
    return result.stdout.rstrip("\n")


def _default_branch(output: str) -> str | None:
    """The `ref: refs/heads/<b>` target in `ls-remote --symref` output, or None."""
    prefix = "refs/heads/"
    for line in output.splitlines():
        if not line.startswith("ref: "):
            continue
        ref = line[len("ref: "):].split("\t", 1)[0].strip()
        if ref.startswith(prefix) and len(ref) > len(prefix):
            return ref[len(prefix):]
    return None


def _config(bare: Path, key: str) -> str | None:
    """A bare's config value, or None when the key is unset."""
    result = git.run(["git", "-C", str(bare), "config", "--get", key])
    value = result.stdout.strip()
    return value if result.returncode == 0 and value else None


def _fetch_default(bare: Path, name: str, *, live: bool) -> None:
    """Fetch origin's default branch alone, and point `origin/HEAD` at it."""
    output = _run_line(("git", "-C", str(bare), "ls-remote", "--symref", "origin", "HEAD"))
    default = _default_branch(output)
    if default is None:
        raise UsageError(f"{name}: origin has no default branch; check the URL")
    _run_line(
        (
            "git", "-C", str(bare), "fetch", "--filter=blob:none", "origin",
            f"+refs/heads/{default}:refs/remotes/origin/{default}",
        ),
        live=live,
    )
    _run_line(("git", "-C", str(bare), "remote", "set-head", "origin", default))


def ensure_bare(name: str, url: str) -> Path:
    """The bare repo of `name`, created with the recipe when it does not exist yet.

    A failed or interrupted creation removes the bare it made, so a retry starts clean.
    """
    bare = repos_dir() / f"{name}.git"
    if bare.is_dir():
        return bare
    try:
        _run_line(("git", "init", "--bare", str(bare)))
        _run_line(("git", "-C", str(bare), "config", "remote.origin.url", url))
        _run_line(("git", "-C", str(bare), "config", "remote.origin.tagOpt", "--no-tags"))
        _run_line(("git", "-C", str(bare), "config", "core.logAllRefUpdates", "true"))
        _fetch_default(bare, name, live=True)
    except BaseException:
        shutil.rmtree(bare, ignore_errors=True)
        raise
    return bare


def repair_bare(bare: Path) -> None:
    """Repair a bare adopted from ow 2.x: origin's refspec, ref logs, and `origin/HEAD`.

    Only `origin` is touched, and no step fetches every branch.
    """
    has_origin = "origin" in git.remotes(bare)
    if _config(bare, "remote.origin.fetch") == "+refs/heads/*:refs/remotes/origin/*":
        _run_line(("git", "-C", str(bare), "config", "--unset-all", "remote.origin.fetch"))
    if has_origin and _config(bare, "remote.origin.tagOpt") is None:
        _run_line(("git", "-C", str(bare), "config", "remote.origin.tagOpt", "--no-tags"))
    if _config(bare, "core.logAllRefUpdates") != "true":
        _run_line(("git", "-C", str(bare), "config", "core.logAllRefUpdates", "true"))
    if has_origin and origin_head(bare) is None:
        _fetch_default(bare, bare.stem, live=False)


def _branch_on_one_remote(bare: Path, branch: str) -> tuple[str | None, bool]:
    """The remote holding `branch` when exactly one does, and whether it is cached."""
    remotes = tuple(remotes_of(bare.stem))
    cached = [remote for remote in remotes if git.has_ref(bare, f"refs/remotes/{remote}/{branch}")]
    if len(cached) == 1:
        return cached[0], True
    if len(cached) > 1:
        return None, False
    found: list[str] = []
    for remote in remotes:
        try:
            if git.remote_has_branch(bare, remote, branch):
                found.append(remote)
        except git.GitFailed:
            pass
    if len(found) == 1:
        return found[0], False
    return None, False


def _fetch_refspec(bare: Path, base: str) -> tuple[str, str]:
    """The (remote, branch) a base fetch names: the base's own remote when it has one."""
    if "/" in base:
        head, rest = base.split("/", 1)
        if head in tuple(remotes_of(bare.stem)):
            return head, rest
    return "origin", base.split("/", 1)[-1]


def _stale_registration(bare: Path, target: Path) -> bool:
    """Whether `bare` still registers a worktree at `target` whose directory is gone."""
    result = git.run(["git", "-C", str(bare), "worktree", "list", "--porcelain"])
    if result.returncode != 0:
        return False
    for line in result.stdout.splitlines():
        if not line.startswith("worktree "):
            continue
        registered = Path(line[len("worktree "):].strip())
        if registered.resolve() == target.resolve() and not registered.exists():
            return True
    return False


_PULL_REF_RE = re.compile(r"^refs/pull/(?P<num>\d+)/head$")


def pr_local_ref(fetch_ref: str, branch: str | None) -> tuple[str, str | None]:
    """Return `(refs/ow/pr/<id>, pr_number_or_None)` for `fetch_ref`."""
    match = _PULL_REF_RE.match(fetch_ref)
    if match:
        num = match.group("num")
        return f"{PR_REFS}/{num}", num
    slug = stacks.sanitize_slug(branch or fetch_ref, "pr")
    return f"{PR_REFS}/{slug}", None


def _same_sha(bare: Path, ref_a: str, ref_b: str) -> bool:
    """Whether `ref_a` and `ref_b` both exist in `bare` and resolve to the same commit."""
    res_a = git.run(["git", "-C", str(bare), "rev-parse", "--verify", "--quiet", ref_a])
    if res_a.returncode != 0:
        return False
    res_b = git.run(["git", "-C", str(bare), "rev-parse", "--verify", "--quiet", ref_b])
    if res_b.returncode != 0:
        return False
    return res_a.stdout.strip() == res_b.stdout.strip()


def _checked_out_branches(bare: Path, *, exclude: Path | None = None) -> dict[str, Path]:
    """The local branches checked out in a worktree of `bare` (bar the one at `exclude`), with its path."""
    res = git.run(["git", "-C", str(bare), "worktree", "list", "--porcelain"])
    if res.returncode != 0:
        return {}
    skipped = exclude.resolve() if exclude is not None else None
    checked: dict[str, Path] = {}
    here: Path | None = None
    for line in res.stdout.splitlines():
        if line.startswith("worktree "):
            here = Path(line[len("worktree "):])
        elif line.startswith("branch refs/heads/") and here is not None and here.resolve() != skipped:
            checked[line[len("branch refs/heads/"):]] = here
    return checked


def _refuse_checked_out(bare: Path, branch: str, *, exclude: Path | None = None) -> None:
    """Raise `UsageError` when `branch` is checked out in a worktree of `bare` other than the one at `exclude`."""
    path = _checked_out_branches(bare, exclude=exclude).get(branch)
    if path is not None:
        raise UsageError(f"{bare.stem}: branch {branch} is checked out in {git.display_path(path)}")


def _detach_commit_step(
    bare: Path,
    target: str,
    base: str,
    fetch_remote: str,
    commit: str,
) -> OwStep:
    """Checkout detached `commit` (fetching it if needed), falling back to `base` if unreachable."""
    short = commit[:10]

    def _run() -> None:
        start_ref = commit
        if not git.has_ref(bare, f"{commit}^{{commit}}"):
            fetched = git.run(["git", "-C", str(bare), "fetch", fetch_remote, commit])
            if fetched.returncode != 0 or not git.has_ref(bare, f"{commit}^{{commit}}"):
                term.warn(f"{bare.stem}: commit {short} not reachable; falling back to {base}")
                start_ref = base
        res = git.run(
            ["git", "-C", str(bare), "worktree", "add", "--detach", target, start_ref],
            live=True,
        )
        if res.returncode != 0:
            raise git.GitFailed(
                ("git", "-C", str(bare), "worktree", "add", "--detach", target, start_ref),
                res.returncode,
                res.stderr,
                res.stdout,
            )

    shown = git.show(("git", "-C", str(bare), "worktree", "add", "--detach", target, commit), None)
    return OwStep(shown=shown, run=_run)


def add_worktree(
    bare: Path,
    worktree: Path,
    *,
    branch: str | None,
    base: str,
    fetch_ref: str | None = None,
    remote_hint: str | None = None,
    ow_pr: str | None = None,
    head_remote: str | None = None,
    head_url: str | None = None,
    commit: str | None = None,
) -> tuple[Step, ...]:
    """The steps that add `worktree` to `bare` at `base`, detached or on `branch`.

    When `fetch_ref` is given (e.g. `refs/pull/12345/head`), fetches that ref first
    into `refs/ow/pr/<num>` and creates a worktree from it (detached when `branch is None`,
    else on a non-colliding local branch with `ow-base` and `ow-pr`,
    whose upstream is the PR's head branch on `head_remote`, added from `head_url` when
    the bare lacks it). A branch created from `base` and never pushed gets `origin/<branch>`
    as its upstream already, so a bare `git push` creates it and a bare `git pull` fails.
    When `commit` is given for a detached checkout (e.g. Runbot `base_match`), checks out
    that exact SHA with graceful fallback to `base`.
    """
    target = str(Path(worktree).resolve())
    fetch_remote, base_branch = _fetch_refspec(bare, base)
    steps: list[Step] = []
    if _stale_registration(bare, Path(target)):
        steps.append(GitStep(("git", "-C", str(bare), "worktree", "prune")))
    steps.append(
        GitStep(
            (
                "git", "-C", str(bare), "fetch", fetch_remote,
                f"+refs/heads/{base_branch}:refs/remotes/{fetch_remote}/{base_branch}",
            )
        )
    )
    if fetch_ref is not None:
        pr_remote = remote_hint or "origin"
        pr_ref, _pr_num = pr_local_ref(fetch_ref, branch)
        steps.append(
            GitStep(
                ("git", "-C", str(bare), "fetch", pr_remote, f"+{fetch_ref}:{pr_ref}")
            )
        )
        if branch is None:
            steps.append(
                GitStep(
                    ("git", "-C", str(bare), "worktree", "add", "--detach", target, pr_ref),
                    live=True,
                )
            )
            return tuple(steps)

        local_branch, reset_existing = _resolve_pr_local_branch(
            bare, branch, pr_ref, ow_pr, head_remote, remote_hint, exclude_worktree=Path(target)
        )
        if reset_existing:
            steps.append(GitStep(("git", "-C", str(bare), "branch", "-f", local_branch, pr_ref)))
            steps.append(
                GitStep(("git", "-C", str(bare), "worktree", "add", target, local_branch), live=True)
            )
        else:
            steps.append(
                GitStep(
                    (
                        "git", "-C", str(bare), "worktree", "add", "--no-track", "-b", local_branch,
                        target, pr_ref,
                    ),
                    live=True,
                )
            )
        steps.append(
            GitStep(("git", "-C", target, "config", f"branch.{local_branch}.ow-base", base))
        )
        if ow_pr:
            steps.append(
                GitStep(("git", "-C", target, "config", f"branch.{local_branch}.ow-pr", ow_pr))
            )
        steps.extend(head_upstream_steps(bare, local_branch, branch, head_remote, head_url))
        return tuple(steps)

    if branch is None:
        if commit is not None:
            steps.append(_detach_commit_step(bare, target, base, fetch_remote, commit))
            return tuple(steps)
        steps.append(
            GitStep(("git", "-C", str(bare), "worktree", "add", "--detach", target, base), live=True)
        )
        return tuple(steps)
    if git.has_ref(bare, f"refs/heads/{branch}"):
        _refuse_checked_out(bare, branch, exclude=Path(target))
        if remote_hint is not None and (remote_hint, branch) != (fetch_remote, base_branch):
            steps.append(
                GitStep(
                    (
                        "git", "-C", str(bare), "fetch", remote_hint,
                        f"+refs/heads/{branch}:refs/remotes/{remote_hint}/{branch}",
                    )
                )
            )
        steps.append(GitStep(("git", "-C", str(bare), "worktree", "add", target, branch), live=True))
        if remote_hint is not None and _config(bare, f"branch.{branch}.remote") is None:
            steps.extend(tracking_steps(target, branch, remote_hint))
        steps.append(GitStep(("git", "-C", target, "config", f"branch.{branch}.ow-base", base)))
        return tuple(steps)
    if remote_hint is not None:
        if (remote_hint, branch) != (fetch_remote, base_branch):
            steps.append(
                GitStep(
                    (
                        "git", "-C", str(bare), "fetch", remote_hint,
                        f"+refs/heads/{branch}:refs/remotes/{remote_hint}/{branch}",
                    )
                )
            )
        steps.append(
            GitStep(
                (
                    "git", "-C", str(bare), "worktree", "add", "--no-track", "-b", branch, target,
                    f"{remote_hint}/{branch}",
                ),
                live=True,
            )
        )
        steps.extend(tracking_steps(target, branch, remote_hint))
        steps.append(GitStep(("git", "-C", target, "config", f"branch.{branch}.ow-base", base)))
        return tuple(steps)
    remote, cached = _branch_on_one_remote(bare, branch)
    if remote is not None:
        if not cached:
            steps.append(
                GitStep(
                    (
                        "git", "-C", str(bare), "fetch", remote,
                        f"+refs/heads/{branch}:refs/remotes/{remote}/{branch}",
                    )
                )
            )
        steps.append(
            GitStep(
                (
                    "git", "-C", str(bare), "worktree", "add", "--no-track", "-b", branch, target,
                    f"{remote}/{branch}",
                ),
                live=True,
            )
        )
        steps.extend(tracking_steps(target, branch, remote))
    else:
        steps.append(
            GitStep(
                ("git", "-C", str(bare), "worktree", "add", "--no-track", "-b", branch, target, base),
                live=True,
            )
        )
        steps.extend(tracking_steps(target, branch, "origin"))
    steps.append(GitStep(("git", "-C", target, "config", f"branch.{branch}.ow-base", base)))
    return tuple(steps)


def _tracks_head(bare: Path, local_branch: str, head_remote: str | None, head_branch: str) -> bool:
    """Whether `local_branch` has `<head_remote>/<head_branch>` as its upstream."""
    return (
        head_remote is not None
        and _config(bare, f"branch.{local_branch}.remote") == head_remote
        and _config(bare, f"branch.{local_branch}.merge") == f"refs/heads/{head_branch}"
    )


def _pr_head_owner(ow_pr: str | None, head_remote: str | None, base_remote: str | None) -> str | None:
    """The owner of a PR's head repository: its remote is named after a fork's owner, else the base repository's owner."""
    if head_remote is None:
        return None
    if head_remote != (base_remote or "origin"):
        return head_remote
    return ow_pr.split("/", 1)[0] if ow_pr and "/" in ow_pr else None


def _resolve_pr_local_branch(
    bare: Path,
    branch: str,
    pr_ref: str,
    ow_pr: str | None,
    head_remote: str | None,
    base_remote: str | None,
    *,
    current_branch: str | None = None,
    exclude_worktree: Path | None = None,
) -> tuple[str, bool]:
    """Return `(local_branch_name, reset_existing)` for a PR checkout without clobbering unpushed work.

    The local branch is named like the PR's head branch, as `gh pr checkout` does. A local branch
    of that name that does not belong to this PR (not recorded as its, not at its tip, not
    tracking its head) makes it `<head-owner>-<branch>`.
    """
    local_branch = branch
    reset_existing = False
    if git.has_ref(bare, f"refs/heads/{local_branch}"):
        checked_out = _checked_out_branches(bare, exclude=exclude_worktree)
        if current_branch is not None:
            checked_out.pop(current_branch, None)
        same_pr = (
            local_branch not in checked_out
            and (
                (ow_pr is not None and _config(bare, f"branch.{local_branch}.ow-pr") == ow_pr)
                or _same_sha(bare, f"refs/heads/{local_branch}", pr_ref)
                or _tracks_head(bare, local_branch, head_remote, branch)
                or (current_branch == local_branch and branch_is_pushed(bare, local_branch))
            )
        )
        if same_pr:
            if not _same_sha(bare, f"refs/heads/{local_branch}", pr_ref) and not branch_is_pushed(
                bare, local_branch
            ):
                raise UsageError(
                    f"local branch {local_branch!r} in {bare.stem} has unpushed commits; "
                    "push, rename, or delete it before re-adding this PR"
                )
            reset_existing = True
        else:
            owner = _pr_head_owner(ow_pr, head_remote, base_remote)
            if owner is not None:
                local_branch = f"{owner}-{branch}"
            if git.has_ref(bare, f"refs/heads/{local_branch}"):
                if local_branch in checked_out:
                    raise UsageError(
                        f"{bare.stem}: branch {local_branch} is checked out in "
                        f"{git.display_path(checked_out[local_branch])}"
                    )
                if not _same_sha(bare, f"refs/heads/{local_branch}", pr_ref) and not branch_is_pushed(
                    bare, local_branch
                ):
                    raise UsageError(
                        f"local branch {local_branch!r} in {bare.stem} has unpushed commits; "
                        "push, rename, or delete it before re-adding this PR"
                    )
                reset_existing = True
    return local_branch, reset_existing


def attach_pr_to_worktree(
    bare: Path,
    worktree: Path,
    *,
    branch: str,
    base: str,
    fetch_ref: str | None = None,
    remote_hint: str | None = None,
    ow_pr: str | None = None,
    head_remote: str | None = None,
    head_url: str | None = None,
) -> tuple[Step, ...]:
    """Safely switch an existing healthy worktree onto a PR or feature branch.

    Refuses dirty worktrees, in-progress operations, detached orphan commits, or
    another local branch holding unpushed commits.
    """
    from ow.core.facts import operation_in_progress

    wt = Path(worktree).resolve()
    target = str(wt)
    op = operation_in_progress(wt)
    if op:
        raise UsageError(f"{bare.stem}: {op} in progress; finish or abort it first")

    status = git.read(["git", "-C", target, "status", "--porcelain"], check=False)
    if status.strip():
        raise UsageError(
            f"{bare.stem}: uncommitted changes in {wt.name}; commit or stash before attaching"
        )

    cur_branch_res = git.run(["git", "-C", target, "symbolic-ref", "--quiet", "--short", "HEAD"])
    cur_branch = cur_branch_res.stdout.strip() if cur_branch_res.returncode == 0 else None
    cur_head = git.read(["git", "-C", target, "rev-parse", "--verify", "HEAD"], check=False)

    if cur_branch is None and cur_head:
        orphans = orphan_commits(bare, cur_head)
        if orphans:
            raise UsageError(
                f"{bare.stem}: detached HEAD has {orphans} unpushed commit(s); save them to a branch first"
            )
    elif cur_branch is not None and cur_branch != branch:
        if not branch_is_pushed(bare, cur_branch):
            raise UsageError(
                f"{bare.stem}: currently on branch {cur_branch!r} with unpushed commits; "
                "push or switch first"
            )

    fetch_remote, base_branch = _fetch_refspec(bare, base)
    steps: list[Step] = [
        GitStep(
            (
                "git", "-C", str(bare), "fetch", fetch_remote,
                f"+refs/heads/{base_branch}:refs/remotes/{fetch_remote}/{base_branch}",
            )
        )
    ]

    if fetch_ref is not None:
        pr_remote = remote_hint or "origin"
        pr_ref, _pr_num = pr_local_ref(fetch_ref, branch)
        steps.append(
            GitStep(("git", "-C", str(bare), "fetch", pr_remote, f"+{fetch_ref}:{pr_ref}"))
        )
        local_branch, reset_existing = _resolve_pr_local_branch(
            bare, branch, pr_ref, ow_pr, head_remote, remote_hint, current_branch=cur_branch
        )
        if cur_branch == local_branch:
            steps.append(GitStep(("git", "-C", target, "reset", "--hard", pr_ref)))
        elif reset_existing:
            steps.append(GitStep(("git", "-C", str(bare), "branch", "-f", local_branch, pr_ref)))
            steps.append(GitStep(("git", "-C", target, "switch", local_branch)))
        else:
            steps.append(
                GitStep(("git", "-C", target, "switch", "--no-track", "-c", local_branch, pr_ref))
            )
        steps.append(GitStep(("git", "-C", target, "config", f"branch.{local_branch}.ow-base", base)))
        if ow_pr:
            steps.append(GitStep(("git", "-C", target, "config", f"branch.{local_branch}.ow-pr", ow_pr)))
        steps.extend(head_upstream_steps(bare, local_branch, branch, head_remote, head_url))
        return tuple(steps)

    # Feature branch attach (no PR fetch_ref)
    if remote_hint is not None and (remote_hint, branch) != (fetch_remote, base_branch):
        steps.append(
            GitStep(
                (
                    "git", "-C", str(bare), "fetch", remote_hint,
                    f"+refs/heads/{branch}:refs/remotes/{remote_hint}/{branch}",
                )
            )
        )
    if git.has_ref(bare, f"refs/heads/{branch}"):
        if cur_branch != branch:
            _refuse_checked_out(bare, branch, exclude=wt)
            steps.append(GitStep(("git", "-C", target, "switch", branch)))
        if remote_hint is not None and _config(bare, f"branch.{branch}.remote") is None:
            steps.extend(tracking_steps(target, branch, remote_hint))
    elif remote_hint is not None:
        steps.append(
            GitStep(("git", "-C", target, "switch", "--no-track", "-c", branch, f"{remote_hint}/{branch}"))
        )
        steps.extend(tracking_steps(target, branch, remote_hint))
    else:
        steps.append(GitStep(("git", "-C", target, "switch", "--no-track", "-c", branch, base)))
        steps.extend(tracking_steps(target, branch, "origin"))
    steps.append(GitStep(("git", "-C", target, "config", f"branch.{branch}.ow-base", base)))
    return tuple(steps)


WorktreeState = Literal["missing", "healthy", "moved", "broken", "forgotten", "foreign"]
"""What `worktree_state` found at a path: nothing, a worktree `bare` registers and `ow` can use,
one whose registration points at its old location (a moved workspace: `repair_step` fixes it),
a directory of an interrupted creation (nothing of the user's: `cleanup_worktree` removes it),
a directory whose registration `bare` forgot (`git worktree prune` after a move: it may hold
work, so nothing touches it), or something that is not a worktree of `bare` at all."""


def _holds_nothing(wt: Path) -> bool:
    """Whether `wt` is empty or holds only its `.git` file."""
    try:
        return all(entry.name == ".git" for entry in wt.iterdir())
    except OSError:
        return False


def _admin_dir(wt: Path) -> Path | None:
    """The administrative directory `wt/.git` points at, or None when it is not a gitdir file."""
    try:
        content = (wt / ".git").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    if not content.startswith("gitdir: "):
        return None
    raw = content[len("gitdir: "):].strip()
    admin = Path(raw) if os.path.isabs(raw) else wt / raw
    try:
        return admin.resolve()
    except OSError:
        return None


def _is_initializing(admin: Path) -> bool:
    """Whether `git worktree add` left `admin` locked as still being created."""
    try:
        return (admin / "locked").read_text(encoding="utf-8").strip().startswith("initializing")
    except (OSError, UnicodeDecodeError):
        return False


def worktree_state(bare: Path, wt_path: Path) -> WorktreeState:
    """Classify an existing worktree path for idempotent creation/update."""
    if not wt_path.exists() and not wt_path.is_symlink():
        return "missing"
    if wt_path.is_symlink() or not wt_path.is_dir():
        return "foreign"

    git_entry = wt_path / ".git"
    if not git_entry.exists() and not git_entry.is_symlink():
        try:
            has_entries = any(wt_path.iterdir())
        except OSError:
            return "foreign"
        return "foreign" if has_entries else "broken"
    if git_entry.is_dir() or not git_entry.is_file():
        return "foreign"

    admin = _admin_dir(wt_path)
    if admin is None:
        return "foreign"
    try:
        bare_resolved = bare.resolve()
    except OSError:
        return "foreign"
    if admin.parent.name != "worktrees" or admin.parent.parent != bare_resolved:
        return "foreign"
    if not admin.is_dir():
        return "broken" if _holds_nothing(wt_path) else "forgotten"
    if _is_initializing(admin):
        return "broken"

    try:
        stored = (admin / "gitdir").read_text(encoding="utf-8").strip()
        if (admin / stored).resolve() != git_entry.resolve():
            return "moved"
    except (OSError, UnicodeDecodeError):
        return "moved"

    head_check = git.run(["git", "-C", str(wt_path), "rev-parse", "--verify", "--quiet", "HEAD"])
    if head_check.returncode != 0:
        return "broken"
    return "healthy"


def repair_step(bare: Path, wt: Path) -> GitStep:
    """The step that re-registers a moved worktree: `bare` learns where `wt` is now."""
    return GitStep(("git", "-C", str(bare), "worktree", "repair", str(wt)))


def removal_blocker(wt: Path) -> str | None:
    """Why `cleanup_worktree` must not remove `wt`, or None when it provably holds no work.

    Safe to remove: nothing there, a directory of a creation git itself marks `initializing`,
    or a worktree whose `git status --porcelain --ignored` is empty.
    """
    if wt.is_symlink():
        return f"{wt} is a symlink"
    if not wt.exists():
        return None
    if not wt.is_dir():
        return f"{wt} is not a directory"
    admin = _admin_dir(wt)
    if (admin is not None and _is_initializing(admin)) or _holds_nothing(wt):
        return None
    status = git.run(["git", "-C", str(wt), "status", "--porcelain", "--ignored"])
    if status.returncode != 0:
        return f"{wt} may hold work and git cannot say (git status failed)"
    if status.stdout.strip():
        return f"{wt} holds changes or files git does not track (git status --porcelain --ignored is not empty)"
    return None


def cleanup_worktree(bare: Path, wt: Path) -> None:
    """Remove `wt` and its registration when it provably holds no work.

    Raises `UsageError` when `removal_blocker` finds any; nothing is touched then.
    """
    reason = removal_blocker(wt)
    if reason is not None:
        raise UsageError(f"{bare.stem}: refusing to remove: {reason}; move your work out first")
    for argv in (
        ["git", "-C", str(bare), "worktree", "unlock", str(wt)],
        ["git", "-C", str(bare), "worktree", "remove", "--force", str(wt)],
    ):
        git.run(argv)
    if wt.exists() or wt.is_symlink():
        shutil.rmtree(wt)
    git.run(["git", "-C", str(bare), "worktree", "prune"])
