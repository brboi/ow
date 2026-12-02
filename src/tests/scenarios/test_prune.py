"""`ow prune` scenarios: it drops stale metadata only — dead index entries, forgotten worktree
registrations, local branches their same-named remote-tracking ref already holds — and never a
worktree or a workspace present on disk.

The workspace comes from `ow repo add` + `ow init`; the stale states are then arranged by hand,
the states prune is asked to clean up.
"""

from __future__ import annotations

import shutil

from ow.core.index import add as index_add
from ow.core.paths import repos_dir
from tests.conftest import (
    add_repo,
    add_worktree,
    git,
    git_ok,
    index_lines,
    init_workspace,
    make_bare,
)

BARE = "~/.local/share/ow/repos"
REPO = "community"
BASE = "18.0"


def _publish(lab, bare, branch: str) -> None:
    """`branch` at the base tip, and the remote-tracking ref of the same name: a pushed branch."""
    tip = lab.sha(bare, f"origin/{BASE}")
    lab.git(bare, "branch", branch, tip)
    lab.git(bare, "update-ref", f"refs/remotes/origin/{branch}", tip)


def _machine(lab):
    """A machine with two bares and every kind of item or non-item.

    `community`, used by the workspace `~/ws/voip`: a dead registration (its worktree moved),
    a pushed branch (deleted), a branch only another ref holds, a diverged branch, an unpushed
    branch, and `master`, pushed and pointed at by HEAD (the last four are kept).
    `other`, used by no workspace: a dead registration and a pushed branch. Plus a dead index entry.
    """
    add_repo(lab, REPO, {BASE: {"README.md": "c\n"}})
    ws = init_workspace(lab, REPO, branch="18.0-voip")
    bare = repos_dir() / f"{REPO}.git"

    # The worktree moves away: its registration is dead, and its branch still counts as checked out.
    (ws / REPO).rename(ws / f"{REPO}-moved")
    _publish(lab, bare, "pushed")
    # Held by origin/18.0 only: no remote-tracking ref of the same name.
    lab.git(bare, "branch", "contained", f"origin/{BASE}")
    # A commit no remote has, held only by the bare; `diverged` also has a same-named remote ref
    # that does not hold it.
    tree = lab.sha(bare, f"origin/{BASE}^{{tree}}")
    sha = git(bare, "commit-tree", tree, "-m", "local only")
    lab.git(bare, "branch", "kept", sha)
    lab.git(bare, "branch", "diverged", sha)
    lab.git(bare, "update-ref", "refs/remotes/origin/diverged", lab.sha(bare, f"origin/{BASE}"))
    # A stale default branch the bare's HEAD points at, as an adopted 2.x bare has, and pushed.
    _publish(lab, bare, "master")
    lab.git(bare, "symbolic-ref", "HEAD", "refs/heads/master")

    other = make_bare(lab, "other")
    elsewhere = lab.home / "elsewhere"
    add_worktree(lab, other, elsewhere, branch="elsewhere")
    shutil.rmtree(elsewhere)
    _publish(lab, other, "stale")

    index_add(lab.ws("gone"))
    return ws, bare, other


def _registered(lab, bare, path) -> bool:
    return f"worktree {path}" in lab.git(bare, "worktree", "list", "--porcelain")


def _has_branch(bare, branch: str) -> bool:
    return git_ok(bare, "rev-parse", "--verify", f"refs/heads/{branch}")


COMMUNITY_ITEMS = [
    f"{REPO}: worktree registration of ~/ws/voip/{REPO} (directory gone)",
    f"  git -C {BARE}/{REPO}.git worktree prune",
    f"{REPO}: delete branch pushed (on origin/pushed)",
    f"  git -C {BARE}/{REPO}.git branch -D pushed",
]
OTHER_ITEMS = [
    "other: worktree registration of ~/elsewhere (directory gone)",
    f"  git -C {BARE}/other.git worktree prune",
    "other: delete branch stale (on origin/stale)",
    f"  git -C {BARE}/other.git branch -D stale",
]
INDEX_ITEMS = ["index: drop ~/ws/gone (directory gone)"]


def test_prune_all_lists_one_item_per_line_with_its_git_commands_on_a_dry_run(lab):
    ws, bare, other = _machine(lab)

    dry = lab.ow("prune", "--all", "-n")

    assert dry.exit_code == 0
    assert dry.stdout.splitlines() == [
        *INDEX_ITEMS,
        *COMMUNITY_ITEMS,
        *OTHER_ITEMS,
        "# 5 items to prune",
    ]
    # `-n` cleans nothing.
    assert _registered(lab, bare, ws / REPO)
    assert _has_branch(bare, "pushed")
    assert _has_branch(other, "stale")
    assert str(lab.ws("gone")) in index_lines()


def test_prune_all_drops_the_stale_metadata_after_one_confirmation_and_keeps_the_rest(lab):
    ws, bare, other = _machine(lab)

    result = lab.ow("prune", "--all", "-y")

    assert result.exit_code == 0, result.stderr + result.stdout
    # Without -v: the items, no git command.
    assert result.stdout.splitlines() == [
        *INDEX_ITEMS,
        COMMUNITY_ITEMS[0],
        COMMUNITY_ITEMS[2],
        OTHER_ITEMS[0],
        OTHER_ITEMS[2],
        "# pruned 5 items",
    ]
    assert not _registered(lab, bare, ws / REPO)
    assert not _has_branch(bare, "pushed")
    assert not _has_branch(other, "stale")
    assert str(lab.ws("gone")) not in index_lines()
    assert str(ws) in index_lines()
    # The workspace's files stay, and so does the branch of its (now unregistered) worktree.
    assert (ws / f"{REPO}-moved" / "README.md").is_file()
    assert _has_branch(bare, "18.0-voip")
    # Kept: held by another ref only, diverged from its remote, unpushed, and HEAD's branch.
    for branch in ("contained", "diverged", "kept", "master"):
        assert _has_branch(bare, branch), branch
    assert "contained" not in result.stdout


def test_prune_without_all_acts_on_the_current_workspace_only(lab):
    ws, bare, other = _machine(lab)

    dry = lab.ow("prune", "-n", cwd=ws)

    assert dry.exit_code == 0
    assert dry.stdout.splitlines() == [*COMMUNITY_ITEMS, "# 2 items to prune"]

    result = lab.ow("prune", "-y", cwd=ws)

    assert result.exit_code == 0, result.stderr + result.stdout
    assert result.stdout.splitlines() == [COMMUNITY_ITEMS[0], COMMUNITY_ITEMS[2], "# pruned 2 items"]
    assert not _registered(lab, bare, ws / REPO)
    assert not _has_branch(bare, "pushed")
    # The bare no workspace piece of `ws` uses, and the dead index entry, are the machine's.
    assert _has_branch(other, "stale")
    assert _registered(lab, other, lab.home / "elsewhere")
    assert str(lab.ws("gone")) in index_lines()


def test_prune_from_a_subdirectory_of_the_workspace_acts_on_the_workspace(lab):
    ws, bare, _ = _machine(lab)
    (ws / "sub").mkdir()

    result = lab.ow("prune", "-n", cwd=ws / "sub")

    assert result.exit_code == 0, result.stderr + result.stdout
    assert result.stdout.splitlines()[0] == COMMUNITY_ITEMS[0]


def test_prune_outside_a_workspace_asks_for_all(lab):
    _machine(lab)

    result = lab.ow("prune", "-y", cwd=lab.home)

    assert result.exit_code == 2
    assert "ow prune --all" in result.stderr
    assert str(lab.ws("gone")) in index_lines()


def test_prune_shows_the_git_commands_with_verbose(lab):
    _, bare, _ = _machine(lab)

    result = lab.ow("prune", "--all", "-v", "-y")

    assert result.exit_code == 0, result.stderr + result.stdout
    assert result.stdout.splitlines() == [
        *INDEX_ITEMS,
        *COMMUNITY_ITEMS,
        *OTHER_ITEMS,
        "# pruned 5 items",
    ]
    assert not _has_branch(bare, "pushed")


def test_prune_deletes_a_pushed_branch_that_shares_its_name_with_a_tag(lab):
    _, bare, _ = _machine(lab)
    lab.git(bare, "tag", "pushed", f"origin/{BASE}")

    result = lab.ow("prune", "--all", "-y")

    assert result.exit_code == 0, result.stderr + result.stdout
    assert f"{REPO}: delete branch pushed (on origin/pushed)" in result.stdout.splitlines()
    assert not _has_branch(bare, "pushed")
    assert git_ok(bare, "rev-parse", "--verify", "refs/tags/pushed")


def test_a_declined_prompt_prunes_nothing(lab, monkeypatch):
    ws, bare, other = _machine(lab)
    monkeypatch.setattr("ow.term.interactive", lambda: True)

    result = lab.ow("prune", "--all", input="n\n")

    assert result.exit_code == 2
    assert result.stdout.count("Prune 5 items?") == 1
    assert _registered(lab, bare, ws / REPO)
    assert _has_branch(bare, "pushed")
    assert _has_branch(other, "stale")
    assert str(lab.ws("gone")) in index_lines()


def test_an_accepted_prompt_prunes(lab, monkeypatch):
    _, bare, _ = _machine(lab)
    monkeypatch.setattr("ow.term.interactive", lambda: True)

    result = lab.ow("prune", "--all", input="y\n")

    assert result.exit_code == 0, result.stderr + result.stdout
    assert result.stdout.count("Prune 5 items?") == 1
    assert not _has_branch(bare, "pushed")
    assert str(lab.ws("gone")) not in index_lines()


def test_prune_without_a_terminal_nor_yes_is_refused_and_does_nothing(lab):
    ws, bare, other = _machine(lab)

    result = lab.ow("prune", "--all")

    assert result.exit_code == 2
    assert "no terminal to confirm; re-run with -y" in result.stderr
    assert _registered(lab, bare, ws / REPO)
    assert _has_branch(bare, "pushed")
    assert _has_branch(other, "stale")
    assert str(lab.ws("gone")) in index_lines()


def test_prune_drops_a_dead_index_entry(lab):
    index_add(lab.ws("gone"))

    result = lab.ow("prune", "--all", "-y")

    assert result.exit_code == 0, result.stderr + result.stdout
    assert result.stdout.splitlines() == [*INDEX_ITEMS, "# pruned 1 item"]
    assert index_lines() == []


def test_prune_on_a_clean_machine_has_nothing_to_do(lab):
    result = lab.ow("prune", "--all", "-y")

    assert result.exit_code == 0
    assert result.stdout == "# nothing to prune\n"


def test_prune_never_removes_a_workspace_whose_pr_is_merged(lab):
    lab.fake_gh(
        [
            {
                "repo": "odoo/enterprise",
                "number": 555,
                "title": "Merged fix",
                "url": "https://github.com/odoo/enterprise/pull/555",
                "state": "MERGED",
                "isDraft": False,
                "headRefName": "18.0-merged-fix",
                "baseRefName": "18.0",
            }
        ]
    )
    add_repo(lab, "enterprise", {"18.0": {"ent/__manifest__.py": "{}"}})
    bare = repos_dir() / "enterprise.git"
    lab.git(bare, "config", "ow.github-repo", "odoo/enterprise")
    ws = init_workspace(lab, "enterprise", name="merged", branch="18.0-merged-fix")

    for args in (("prune", "-y"), ("prune", "--all", "-y")):
        result = lab.ow(*args, cwd=ws)
        assert result.exit_code == 0, result.stderr + result.stdout
        assert result.stdout == "# nothing to prune\n"

    assert (ws / "enterprise" / ".git").exists()
    assert _registered(lab, bare, ws / "enterprise")
    assert _has_branch(bare, "18.0-merged-fix")
    assert str(ws) in index_lines()
