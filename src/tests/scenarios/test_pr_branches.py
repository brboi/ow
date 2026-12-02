"""Local branches of `ow init`/`ow add`: refused when checked out elsewhere, named like their PR's head."""

from __future__ import annotations

from pathlib import Path

from ow.core.git import display_path
from ow.core.paths import repos_dir
from tests.conftest import add_repo, index_lines, route_github


def _world(lab) -> tuple[Path, Path, Path]:
    """`enterprise` (with `community`) cloned from `odoo/enterprise`, and an empty `odoo-dev` fork: origin, fork, bare."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    origin = lab.remote("enterprise", {"18.0": {"ent/__manifest__.py": "{}"}})
    fork = lab.remote("forks/odoo-dev/enterprise")
    route_github(odoo=origin.parent, odoo_dev=fork.parent)
    assert lab.ow("repo", "add", "enterprise", "git@github.com:odoo/enterprise.git").exit_code == 0
    return origin, fork, repos_dir() / "enterprise.git"


def _open_pr(lab, origin: Path, fork: Path, number: int, branch: str, owner: str) -> str:
    """PR `number` from `branch` of `owner` (`odoo` is the repository itself); returns its tip."""
    author = lab.collaborator(f"author-{number}", of=origin)
    author.git("checkout", "18.0")
    author.commit({f"ent/pr{number}.py": "pr = 1\n"}, message=f"PR {number}", branch=branch)
    author.push(branch)
    lab.publish_pr(origin, number, branch)
    if owner != "odoo":
        author.git("push", str(fork), branch)
        author.git("push", "origin", "--delete", branch)  # a fork's branch is not in the base repository
    lab.fake_gh(
        [
            {
                "repo": "odoo/enterprise",
                "number": number,
                "title": f"PR {number}",
                "url": f"https://github.com/odoo/enterprise/pull/{number}",
                "state": "OPEN",
                "isDraft": False,
                "headRefName": branch,
                "baseRefName": "18.0",
                "headRepositoryOwner": {"login": owner},
                "headRepository": {"name": "enterprise"},
            }
        ]
    )
    return lab.sha(origin, f"refs/pull/{number}/head")


def _empty_dir(lab, name: str) -> Path:
    path = lab.home / name
    path.mkdir(parents=True)
    return path


# --- a branch checked out in another worktree is refused at plan time ---------------------------


def test_init_refuses_a_branch_checked_out_in_another_worktree_before_creating_anything(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    first = _empty_dir(lab, "first")
    assert lab.ow("init", "community@18.0..feat", cwd=first).exit_code == 0
    bare = repos_dir() / "community.git"
    registered = lab.git(bare, "worktree", "list", "--porcelain")
    second = _empty_dir(lab, "second")
    before = index_lines()

    for args in (("init", "-n"), ("init",)):
        res = lab.ow(*args, "community@18.0..feat", cwd=second)

        assert res.exit_code == 2, res.stderr + res.stdout
        assert f"error: community: branch feat is checked out in {display_path(first / 'community')}" in res.stderr
        assert not (second / "community").exists()
        assert not (second / ".ow").exists()
        assert lab.git(bare, "worktree", "list", "--porcelain") == registered
        assert index_lines() == before


def test_add_refuses_to_switch_a_worktree_onto_a_branch_checked_out_elsewhere(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    first = _empty_dir(lab, "first")
    assert lab.ow("init", "community@18.0..feat", cwd=first).exit_code == 0
    second = _empty_dir(lab, "second")
    assert lab.ow("init", "community@18.0", cwd=second).exit_code == 0
    detached = lab.sha(second / "community", "HEAD")

    for args in (("add", "-n"), ("add",)):
        res = lab.ow(*args, "community@18.0..feat", cwd=second)

        assert res.exit_code == 2, res.stderr + res.stdout
        assert f"error: community: branch feat is checked out in {display_path(first / 'community')}" in res.stderr
        assert lab.git(second / "community", "branch", "--show-current") == ""
        assert lab.sha(second / "community", "HEAD") == detached


def test_a_worktree_may_keep_the_branch_it_is_already_on(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = _empty_dir(lab, "ws")
    assert lab.ow("init", "community@18.0..feat", cwd=ws).exit_code == 0

    res = lab.ow("add", "community@18.0..feat", cwd=ws)

    assert res.exit_code == 0, res.stderr + res.stdout
    assert lab.git(ws / "community", "branch", "--show-current") == "feat"


# --- a PR's local branch is named like its head branch --------------------------------------------


def test_a_fork_pr_gets_a_local_branch_named_like_its_head_branch(lab):
    origin, fork, bare = _world(lab)
    tip = _open_pr(lab, origin, fork, 401, "fix-name", "odoo-dev")
    ws = _empty_dir(lab, "fork-pr")

    res = lab.ow("init", "enterprise#401", cwd=ws)

    assert res.exit_code == 0, res.stderr + res.stdout
    wt = ws / "enterprise"
    assert lab.git(wt, "branch", "--show-current") == "fix-name"
    assert lab.sha(wt, "HEAD") == tip
    assert lab.git(wt, "rev-parse", "--abbrev-ref", "@{u}") == "odoo-dev/fix-name"
    assert lab.git(bare, "config", "branch.fix-name.ow-pr") == "odoo/enterprise#401"


def test_a_pr_from_the_repository_itself_tracks_its_head_branch_on_origin(lab):
    origin, fork, _bare = _world(lab)
    tip = _open_pr(lab, origin, fork, 402, "fix-name", "odoo")
    ws = _empty_dir(lab, "same-repo-pr")

    res = lab.ow("init", "enterprise#402", cwd=ws)

    assert res.exit_code == 0, res.stderr + res.stdout
    wt = ws / "enterprise"
    assert lab.git(wt, "branch", "--show-current") == "fix-name"
    assert lab.sha(wt, "HEAD") == tip
    assert lab.git(wt, "rev-parse", "--abbrev-ref", "@{u}") == "origin/fix-name"


def test_a_fork_pr_whose_head_name_is_taken_by_another_local_branch_is_named_after_the_fork_owner(lab):
    origin, fork, bare = _world(lab)
    tip = _open_pr(lab, origin, fork, 403, "fix-name", "odoo-dev")
    lab.git(bare, "branch", "fix-name", "origin/18.0")  # the user's own branch, tracking nothing
    mine = lab.sha(bare, "refs/heads/fix-name")
    ws = _empty_dir(lab, "taken-fork")

    res = lab.ow("init", "enterprise#403", cwd=ws)

    assert res.exit_code == 0, res.stderr + res.stdout
    wt = ws / "enterprise"
    assert lab.git(wt, "branch", "--show-current") == "odoo-dev-fix-name"
    assert lab.sha(wt, "HEAD") == tip
    assert lab.git(wt, "rev-parse", "--abbrev-ref", "@{u}") == "odoo-dev/fix-name"
    assert lab.sha(bare, "refs/heads/fix-name") == mine


def test_a_same_repository_pr_whose_head_name_is_taken_is_named_after_the_repository_owner(lab):
    origin, fork, bare = _world(lab)
    tip = _open_pr(lab, origin, fork, 404, "fix-name", "odoo")
    lab.git(bare, "branch", "fix-name", "origin/18.0")
    mine = lab.sha(bare, "refs/heads/fix-name")
    ws = _empty_dir(lab, "taken-same-repo")

    res = lab.ow("init", "enterprise#404", cwd=ws)

    assert res.exit_code == 0, res.stderr + res.stdout
    wt = ws / "enterprise"
    assert lab.git(wt, "branch", "--show-current") == "odoo-fix-name"
    assert lab.sha(wt, "HEAD") == tip
    assert lab.git(wt, "rev-parse", "--abbrev-ref", "@{u}") == "origin/fix-name"
    assert lab.sha(bare, "refs/heads/fix-name") == mine


def test_a_local_branch_that_tracks_the_head_of_the_pr_is_the_pr_branch(lab):
    origin, fork, bare = _world(lab)
    tip = _open_pr(lab, origin, fork, 405, "fix-name", "odoo")
    lab.git(bare, "branch", "fix-name", "origin/18.0")
    lab.git(bare, "config", "branch.fix-name.remote", "origin")
    lab.git(bare, "config", "branch.fix-name.merge", "refs/heads/fix-name")
    ws = _empty_dir(lab, "tracking-pr")

    res = lab.ow("init", "enterprise#405", cwd=ws)

    assert res.exit_code == 0, res.stderr + res.stdout
    wt = ws / "enterprise"
    assert lab.git(wt, "branch", "--show-current") == "fix-name"
    assert lab.sha(wt, "HEAD") == tip


def test_a_pr_added_in_two_workspaces_is_refused_while_both_its_branch_names_are_checked_out(lab):
    origin, fork, bare = _world(lab)
    _open_pr(lab, origin, fork, 406, "fix-name", "odoo")
    lab.git(bare, "branch", "fix-name", "origin/18.0")
    first = _empty_dir(lab, "first")
    assert lab.ow("init", "enterprise#406", cwd=first).exit_code == 0
    assert lab.git(first / "enterprise", "branch", "--show-current") == "odoo-fix-name"
    second = _empty_dir(lab, "second")

    res = lab.ow("init", "enterprise#406", cwd=second)

    assert res.exit_code == 2, res.stderr + res.stdout
    assert f"error: enterprise: branch odoo-fix-name is checked out in {display_path(first / 'enterprise')}" in res.stderr
    assert not (second / "enterprise").exists()


# --- the core companion follows the series of the addon repo ------------------------------------


def test_init_puts_the_companion_core_on_the_series_of_the_addon_repo(lab):
    """`iap-apps` on 18.0 and `upgrade-util` on master: community is on 18.0, not on its own default."""
    add_repo(
        lab,
        "community",
        {"18.0": lab.odoo_files(series="18.0"), "19.0": lab.odoo_files(series="19.0")},
        base="19.0",
    )
    add_repo(lab, "iap-apps", {"18.0": {"iap/__manifest__.py": "{}"}}, base="18.0")
    add_repo(lab, "upgrade-util", {"master": {"util/__init__.py": ""}}, base="master")
    community = repos_dir() / "community.git"

    for repos, name in (("iap-apps,upgrade-util", "series-first"), ("upgrade-util,iap-apps", "util-first")):
        ws = _empty_dir(lab, name)

        res = lab.ow("init", repos, cwd=ws)

        assert res.exit_code == 0, res.stderr + res.stdout
        assert lab.sha(ws / "community", "HEAD") == lab.sha(community, "refs/remotes/origin/18.0")
        assert lab.sha(ws / "iap-apps", "HEAD") == lab.sha(repos_dir() / "iap-apps.git", "refs/remotes/origin/18.0")
        assert lab.sha(ws / "upgrade-util", "HEAD") == lab.sha(
            repos_dir() / "upgrade-util.git", "refs/remotes/origin/master"
        )
