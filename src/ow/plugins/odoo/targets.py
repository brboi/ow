"""Odoo targets: `@<base>` resolution, series/base inference and companion core expansion."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from typing import cast

from ow.core import bases, git, stacks
from ow.core.paths import repos_dir
from ow.plugin_api import KnownRepo, ResolvedRepo, ResolvedSpec, UsageError
from ow.plugins._github import bare_gh_info, parse_git_slug, parse_pr_identity
from ow.plugins._odoo_repos import (
    ODOO_ADDON_NAMES,
    ODOO_ADDON_SLUGS,
    ODOO_CORE,
    ODOO_CORE_NAMES,
    ODOO_CORE_SLUGS,
    ODOO_NAMES,
    ODOO_SLUGS,
    is_odoo_series,
)

_SERIES_PREFIX_RE = re.compile(r"^(?P<series>master|saas-\d+\.\d+|\d+\.\d+)(?:-|$)")


def _bare_slugs(name: str) -> set[str]:
    """The GitHub slug the bare of `name` records, lower-cased, as a set of zero or one."""
    info = bare_gh_info(repos_dir() / f"{name}.git")
    return {info.gh_slug.lower()} if info is not None and info.gh_slug else set()


def _repo_slugs(repo: ResolvedRepo) -> set[str]:
    slugs: set[str] = _bare_slugs(repo.name)
    parsed = parse_git_slug(repo.url)
    if parsed is not None:
        slugs.add(f"{parsed[0]}/{parsed[1]}")
    if repo.pr is not None and (parsed_pr := parse_pr_identity(repo.pr)) is not None:
        slugs.add(parsed_pr[0].lower())
    return slugs


def _odoo_series(name: str, slugs: set[str], branch: str) -> str | None:
    """The series an Odoo repo's branch name starts with (`18.0-fix` -> `18.0`), else None."""
    if name not in ODOO_NAMES and not (slugs & ODOO_SLUGS):
        return None
    match = _SERIES_PREFIX_RE.match(branch)
    return match.group("series") if match else None


def _infer_odoo_base(repo: ResolvedRepo) -> str | None:
    """Infer `origin/<series>` from an Odoo branch name (e.g. `18.0-fix` -> `origin/18.0`)."""
    if repo.base is not None or not repo.branch:
        return None
    series = _odoo_series(repo.name, _repo_slugs(repo), repo.branch)
    if series is None:
        return None
    bare = repos_dir() / f"{repo.name}.git"
    if bare.is_dir() and git.remote_has_branch_or_cached(bare, "origin", series, prefer_cache=True):
        return f"origin/{series}"
    return None


def infer_base(repo: str, branch: str) -> str | None:
    """`origin/<series>` for an Odoo repo's branch named after a series, when the bare holds it.

    Reads the bare only: it runs whenever a workspace is opened, so it never asks the remote.
    """
    series = _odoo_series(repo, _bare_slugs(repo), branch)
    if series is None:
        return None
    if git.has_ref(repos_dir() / f"{repo}.git", f"refs/remotes/origin/{series}"):
        return f"origin/{series}"
    return None


def resolve_spec(
    spec: str,
    known_repos: Mapping[str, KnownRepo],
    settings: Mapping[str, object],
) -> ResolvedSpec | None:
    """Resolve `@<base>` into `odoo.default_repos` detached on `<base>`.

    `@<base>..<branch>` and `@<base>..<remote>/<branch>` put every default repo on `<branch>`
    over `<base>`: checked out when a remote holds it, created from `<base>` otherwise (the
    `<remote>/` prefix counts in the repos whose bare has that remote).
    """
    part = spec.strip()
    if not part.startswith("@"):
        return None
    raw_base = part[1:].strip()
    if not raw_base:
        raise UsageError(f"base ref cannot be empty in {part!r}")
    raw_base, raw_branch = bases.split_range(raw_base)
    if raw_branch is not None and (
        raw_branch.startswith("-")
        or "@{" in raw_branch
        or git.run(["git", "check-ref-format", f"refs/heads/{raw_branch}"]).returncode != 0
    ):
        raise UsageError(f"invalid branch name {raw_branch!r} in {part!r}")
    default_repos = tuple(dict.fromkeys(cast(list[str], settings["odoo.default_repos"])))
    if not default_repos:
        raise UsageError(
            f"cannot expand {part!r}: no default repos configured (set odoo.default_repos or specify <repo>@{raw_base})"
        )
    resolved_repos: list[ResolvedRepo] = []
    for rname in default_repos:
        known = known_repos.get(rname)
        bare = repos_dir() / f"{rname}.git"
        if not bare.is_dir() and known is None:
            raise UsageError(
                f"unknown default repo {rname!r}; register it with `ow repo add {rname} <url>`"
            )
        qualified_base = bases.parse_base_for(raw_base, rname)
        branch: str | None = None
        remote: str | None = None
        if raw_branch is not None:
            remote, branch = bases.split_remote_prefix(raw_branch, git.remotes(bare))
        resolved_repos.append(
            ResolvedRepo(
                name=rname,
                url=known.url if known else None,
                branch=branch,
                base=qualified_base,
                remote=remote,
                explicit=True,
            )
        )
    short_name = (raw_branch or raw_base).split("/", 1)[-1]
    return ResolvedSpec(
        name=stacks.sanitize_slug(short_name, "workspace"),
        repos=tuple(resolved_repos),
        source=f"base:{part[1:].strip()}",
    )


def is_base_branch(branch: str) -> bool:
    """Whether `branch` is an Odoo release/series branch (`18.0`, `saas-18.3`, `master`, `main`)."""
    return is_odoo_series(branch)


def _is_addon_repo(repo: ResolvedRepo) -> bool:
    return repo.name in ODOO_ADDON_NAMES or bool(_repo_slugs(repo) & ODOO_ADDON_SLUGS)


def _known_base(repo: ResolvedRepo) -> str | None:
    """The base `repo` will land on: its own, else its cloned bare's `origin/HEAD`; None when unknown."""
    if repo.base is not None:
        return repo.base
    head = git.origin_head(repos_dir() / f"{repo.name}.git")
    return f"origin/{head}" if head is not None else None


def _companion_base(repos: tuple[ResolvedRepo, ...]) -> str | None:
    """The base the core companion of `repos` takes: that of the first addon repo on a release series.

    `master` and `main` are not a release series: a repo on them (`upgrade-util`) only decides when
    no addon repo is on a numbered series. With no addon base known, the first base of any repo.
    """
    candidates = [base for repo in repos if _is_addon_repo(repo) and (base := _known_base(repo)) is not None]
    candidates = candidates or [repo.base for repo in repos if repo.base is not None]
    return next(
        (base for base in candidates if base.split("/", 1)[-1] not in ("master", "main")),
        candidates[0] if candidates else None,
    )


def expand_workspace_repos(
    repos: tuple[ResolvedRepo, ...],
    known_repos: Mapping[str, KnownRepo],
) -> tuple[ResolvedRepo, ...] | None:
    """Infer Odoo series bases for branch targets and ensure addon targets get an Odoo core repo."""
    updated: list[ResolvedRepo] = []
    changed = False
    for r in repos:
        inferred = _infer_odoo_base(r)
        if inferred is not None:
            updated.append(replace(r, base=inferred))
            changed = True
        else:
            updated.append(r)

    names = {r.name for r in updated}
    slugs: set[str] = set()
    for r in updated:
        slugs.update(_repo_slugs(r))
    if names & ODOO_CORE_NAMES or slugs & ODOO_CORE_SLUGS:
        return tuple(updated) if changed else None
    if not (names & ODOO_ADDON_NAMES) and not (slugs & ODOO_ADDON_SLUGS):
        return tuple(updated) if changed else None

    base = _companion_base(tuple(updated))
    core_known = known_repos.get(ODOO_CORE.name)
    core_url = core_known.url if core_known is not None else ODOO_CORE.clone_url
    core_name = ODOO_CORE.name
    if not (repos_dir() / f"{ODOO_CORE.name}.git").is_dir() and (repos_dir() / f"{ODOO_CORE.repo}.git").is_dir():
        core_name = ODOO_CORE.repo
    core_repo = ResolvedRepo(name=core_name, url=core_url, branch=None, base=base, explicit=False)
    return (core_repo, *updated)
