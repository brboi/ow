"""`ow prune`: drop stale metadata, never a worktree or a workspace.

Three kinds of item, all recoverable or already dead: an index entry whose workspace is gone, a
git worktree registration whose directory is gone, and a local branch checked out nowhere whose
same-named remote-tracking ref holds its tip (`git branch <b> <remote>/<b>` brings it back).
By default only the current workspace is surveyed: its index entry, the bare repos holding a
worktree inside it, and those bares' branches. `--all` surveys the whole machine.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ow import term
from ow.core import git, index, stacks
from ow.core.paths import repos_dir
from ow.core.plan import OwStep
from ow.core.workspace import resolve_target_root
from ow.errors import OwError, UsageError
from ow.recipes.removal import branch_removal


@dataclass(frozen=True)
class _Item:
    """One stale thing: its line, the git commands it comes down to, and how to drop it."""

    line: str
    commands: tuple[str, ...] = ()
    # None when another item's command already covers this one (one `git worktree prune` per bare).
    run: Callable[[], None] | None = None


@dataclass(frozen=True)
class _Registration:
    """One worktree registration of a bare: where it points, its branch, and whether its directory is gone."""

    path: Path
    branch: str | None
    dead: bool


def run(*, everything: bool, verbose: bool, dry_run: bool, yes: bool) -> int:
    """List the stale items of the current workspace (or of the machine), then drop them after one confirmation."""
    scope = None if everything else _current_scope()
    items = [*_index_items(scope)]
    for bare in _bares():
        items.extend(_bare_items(bare, scope))

    if not items:
        term.out("# nothing to prune")
        return 0
    for item in items:
        term.out(item.line)
        if verbose or dry_run:
            for command in item.commands:
                term.out(f"  {command}")

    if dry_run:
        term.out(f"# {_count(len(items))} to prune")
        return 0
    if not yes:
        if not term.interactive():
            raise UsageError("no terminal to confirm; re-run with -y")
        if not term.confirm(f"Prune {_count(len(items))}?"):
            raise UsageError("aborted")

    failed = 0
    for item in items:
        if item.run is None:
            continue
        try:
            item.run()
        except (OSError, OwError) as error:
            term.error(f"{item.line}: {error}")
            failed += 1
    term.out(f"# pruned {_count(len(items) - failed)}")
    return 1 if failed else 0


def _count(number: int) -> str:
    return f"{number} item" if number == 1 else f"{number} items"


def _current_scope() -> Path:
    """The workspace, stack or multi-stack root the command runs in."""
    try:
        return resolve_target_root()[0]
    except UsageError:
        raise UsageError(
            "not inside an ow workspace; cd into one, or run `ow prune --all` for the whole machine"
        ) from None


def _index_items(scope: Path | None) -> list[_Item]:
    items: list[_Item] = []
    for path in index.read():
        if scope is not None and path != scope:
            continue
        if (path / ".ow" / "config.toml").exists() or stacks.detect_multi_workspace(path):
            continue
        reason = "no longer a workspace" if path.exists() else "directory gone"
        items.append(
            _Item(
                f"index: drop {git.display_path(path)} ({reason})",
                run=lambda entry=path: index.remove(entry),
            )
        )
    return items


def _bares() -> tuple[Path, ...]:
    """Every bare repo of `repos_dir()`, by name; a stray directory is not surveyed."""
    directory = repos_dir()
    if not directory.is_dir():
        return ()
    bares: list[Path] = []
    for entry in sorted(directory.iterdir(), key=lambda path: path.name):
        if not entry.name.endswith(".git") or entry.name.startswith(".") or not entry.is_dir():
            continue
        result = git.run(["git", "-C", str(entry), "rev-parse", "--is-bare-repository"])
        if result.returncode == 0 and result.stdout.strip() == "true":
            bares.append(entry)
    return tuple(bares)


def _bare_items(bare: Path, scope: Path | None) -> list[_Item]:
    """The dead registrations and the pushed branches of `bare`; none when `scope` has no worktree of it."""
    registrations = _registrations(bare)
    if scope is not None and not any(
        reg.path.resolve().is_relative_to(scope) for reg in registrations
    ):
        return []

    name = bare.stem
    items: list[_Item] = []
    prune = ("git", "-C", str(bare), "worktree", "prune")
    for position, reg in enumerate(reg for reg in registrations if reg.dead):
        items.append(
            _Item(
                f"{name}: worktree registration of {git.display_path(reg.path)} (directory gone)",
                (git.show(prune),) if position == 0 else (),
                (lambda: _git_ok(prune)) if position == 0 else None,
            )
        )

    checked_out = {reg.branch for reg in registrations if reg.branch is not None}
    head = _head_branch(bare)
    remotes = git.remotes(bare)
    remote_refs = _remote_refs(bare)
    for branch in _local_branches(bare):
        if branch in checked_out or branch == head:
            continue
        held_by = _same_name_remote_ref(bare, branch, remotes, remote_refs)
        if held_by is None:
            continue
        steps, _ = branch_removal(bare, branch)
        if not steps:
            continue
        step = steps[0]
        assert isinstance(step, OwStep)
        items.append(
            _Item(
                f"{name}: delete branch {branch} (on {held_by})",
                (git.show(("git", "-C", str(bare), "branch", "-D", branch)),),
                step.run,
            )
        )
    return items


def _git_ok(argv: tuple[str, ...]) -> None:
    result = git.run(argv)
    if result.returncode != 0:
        raise git.GitFailed(argv, result.returncode, result.stderr, result.stdout)


def _same_name_remote_ref(
    bare: Path, branch: str, remotes: tuple[str, ...], remote_refs: frozenset[str]
) -> str | None:
    """`<remote>/<branch>` when that remote-tracking ref exists and contains the tip of `branch`."""
    for remote in remotes:
        ref = f"{remote}/{branch}"
        if ref not in remote_refs:
            continue
        contained = git.run(
            [
                "git", "-C", str(bare), "merge-base", "--is-ancestor",
                f"refs/heads/{branch}", f"refs/remotes/{ref}",
            ]
        )
        if contained.returncode == 0:
            return ref
    return None


def _remote_refs(bare: Path) -> frozenset[str]:
    """The remote-tracking refs of `bare` as `<remote>/<branch>`."""
    output = git.read(
        ["git", "-C", str(bare), "for-each-ref", "--format=%(refname:lstrip=2)", "refs/remotes/"]
    )
    return frozenset(line for line in output.split("\n") if line)


def _head_branch(bare: Path) -> str | None:
    result = git.run(["git", "-C", str(bare), "symbolic-ref", "--quiet", "--short", "HEAD"])
    return result.stdout.strip() if result.returncode == 0 else None


def _registrations(bare: Path) -> tuple[_Registration, ...]:
    listing = git.read(["git", "-C", str(bare), "worktree", "list", "--porcelain"])
    found: list[_Registration] = []
    path: Path | None = None
    branch: str | None = None
    dead = False

    def close() -> None:
        nonlocal path, branch, dead
        if path is not None:
            found.append(_Registration(path, branch, dead))
        path, branch, dead = None, None, False

    for line in listing.split("\n"):
        if not line:
            close()
        elif line.startswith("worktree "):
            close()
            path = Path(line[len("worktree "):])
        elif line.startswith("branch refs/heads/"):
            branch = line[len("branch refs/heads/"):]
        elif line == "prunable" or line.startswith("prunable "):
            dead = True
    close()
    return tuple(found)


def _local_branches(bare: Path) -> tuple[str, ...]:
    output = git.read(
        ["git", "-C", str(bare), "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads/"]
    )
    return tuple(line.strip() for line in output.split("\n") if line.strip())
