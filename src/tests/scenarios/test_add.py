"""`ow add` scenarios: intra-workspace evolution, PR attach, `-s` stacks, and strict workspace guard."""

from __future__ import annotations

import json
import tomllib

from ow.core.paths import repos_dir
from tests.conftest import add_repo, git_ok, init_stacks, route_github, setup_pr_repo


def test_add_outside_workspace_refuses_with_init_hint(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    res = lab.ow("add", "@18.0", cwd=lab.home)
    assert res.exit_code == 2
    assert "ow init" in res.stderr


def test_add_repo_and_attach_pr_onto_existing_detached_worktree(lab):
    """Inside a 1-level workspace on `@18.0`, `ow add upgrade` adds upgrade and `ow add enterprise#99999` attaches the PR."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    setup_pr_repo(lab,
    "enterprise",
    "18.0",
    {"sale_ent/__manifest__.py": "{}"},
    99999,
    "18.0-late-pr",
    {"sale_ent/late.py": "late = True\n"},)
    add_repo(lab, "upgrade", {"master": {"migrations/u.py": "u = 1\n"}}, base="master")
    lab.fake_gh(
        [
            {
                "repo": "odoo/enterprise",
                "number": 99999,
                "title": "Late PR",
                "url": "https://github.com/odoo/enterprise/pull/99999",
                "state": "OPEN",
                "isDraft": False,
                "headRefName": "18.0-late-pr",
                "baseRefName": "18.0",
            }
        ]
    )

    ws = lab.home / "my-feat"
    ws.mkdir(parents=True)
    assert lab.ow("init", "@18.0", cwd=ws).exit_code == 0

    # 1. Add a new repo `upgrade` (falls back to origin/master since upgrade has no 18.0)
    r_upg = lab.ow("add", "upgrade", cwd=ws)
    assert r_upg.exit_code == 0, r_upg.stderr + r_upg.stdout
    assert (ws / "upgrade" / "migrations" / "u.py").is_file()

    # 2. If enterprise has uncommitted changes, attaching PR refuses cleanly
    (ws / "enterprise" / "dirty.txt").write_text("wip\n")
    r_dirty = lab.ow("add", "enterprise#99999", cwd=ws)
    assert r_dirty.exit_code == 2
    assert "uncommitted changes" in r_dirty.stderr
    (ws / "enterprise" / "dirty.txt").unlink()

    # 3. Clean detached enterprise switches onto PR #99999 and records ow-pr
    r_pr = lab.ow("add", "enterprise#99999", cwd=ws)
    assert r_pr.exit_code == 0, r_pr.stderr + r_pr.stdout
    assert lab.git(ws / "enterprise", "branch", "--show-current") == "18.0-late-pr"
    assert (ws / "enterprise" / "sale_ent" / "late.py").read_text() == "late = True\n"
    assert lab.git(
        repos_dir() / "enterprise.git", "config", "--get", "branch.18.0-late-pr.ow-pr"
    ) == "odoo/enterprise#99999"


def test_add_s_creates_a_stack_with_its_ports_and_the_code_workspace(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    add_repo(lab, "enterprise", {"18.0": {"ent/__manifest__.py": "{}"}})

    ws = lab.home / "porting"
    ws.mkdir(parents=True)
    assert lab.ow("init", "--multi-stack", cwd=ws).exit_code == 0

    res = lab.ow("add", "-s", "voip", "community@18.0", cwd=ws)
    assert res.exit_code == 0, res.stderr + res.stdout
    assert any(line.startswith("ready voip at ") for line in res.stdout.splitlines())
    assert not (ws / "voip" / ".ow").exists()
    assert (ws / "voip" / "community" / "odoo-bin").is_file()
    assert "http_port = 8069" in (ws / "voip" / "odoorc").read_text()

    other = lab.ow("add", "-s", "other", "community@18.0", cwd=ws)
    assert other.exit_code == 0, other.stderr + other.stdout
    assert "http_port = 8070" in (ws / "other" / "odoorc").read_text()

    code_ws = ws / "porting.code-workspace"
    folders = [f["name"] for f in json.loads(code_ws.read_text())["folders"]]
    assert folders == ["other", "voip"]

    # A second `-s voip` adds to the stack it made.
    more = lab.ow("add", "-s", "voip", "enterprise@18.0", cwd=ws)
    assert more.exit_code == 0, more.stderr + more.stdout
    assert (ws / "voip" / "enterprise" / "ent" / "__manifest__.py").is_file()
    stacks = tomllib.loads((ws / ".ow" / "config.toml").read_text())["stacks"]
    assert set(stacks) == {"voip", "other"}
    assert set(stacks["voip"]["repos"]) == {"community", "enterprise"}


def test_add_s_refuses_a_mono_stack_workspace_and_names_the_way_to_convert(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    holds = lab.home / "mono-holds"
    holds.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=holds).exit_code == 0
    empty = lab.home / "mono-empty"
    empty.mkdir(parents=True)
    assert lab.ow("init", cwd=empty).exit_code == 0

    with_repos = lab.ow("add", "-s", "main", "community@18.0", cwd=holds)
    without = lab.ow("add", "-s", "main", "community@18.0", cwd=empty)

    assert with_repos.exit_code == without.exit_code == 2
    assert with_repos.stderr.splitlines() == [
        "error: mono-holds is a mono-stack workspace, it has no stacks: "
        "`ow init --multi-stack --move-existing-to main` makes it a multi-stack workspace holding its repos in main"
    ]
    assert without.stderr.splitlines() == [
        "error: mono-empty is a mono-stack workspace, it has no stacks: "
        "`ow init --multi-stack` makes it a multi-stack workspace"
    ]
    assert not (holds / "main").exists()


def test_add_at_a_multi_stack_root_asks_for_the_stack(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    root = lab.home / "multi-root"
    init_stacks(lab, root, {"odoo": ["community@18.0"], "ps": ["community@18.0"]})

    res = lab.ow("add", "community@18.0", cwd=root)

    assert res.exit_code == 2
    assert res.stderr.splitlines() == [
        "error: multi-root is a multi-stack workspace: pass -s STACK to say which stack to add to (stacks: odoo, ps)"
    ]

    empty = lab.home / "multi-empty"
    init_stacks(lab, empty, {})
    bare = lab.ow("add", "community@18.0", cwd=empty)
    assert bare.stderr.splitlines() == [
        "error: multi-empty is a multi-stack workspace: pass -s STACK to say which stack to add to"
    ]


def test_add_in_multi_stack_updates_existing_stack_or_adds_new_stack(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    add_repo(lab, "enterprise", {"18.0": {"ent/__manifest__.py": "{}"}})
    add_repo(lab, "upgrade", {"master": {"u.py": "1\n"}}, base="master")
    add_repo(lab, "voip", {"master": {"v.py": "1\n"}}, base="master")

    ws = lab.home / "multi"
    init_stacks(lab, ws, {"odoo": ["community@18.0"]})

    # From the root, `-s odoo` adds enterprise to the existing `odoo` stack.
    r1 = lab.ow("add", "-s", "odoo", "enterprise@18.0", cwd=ws)
    assert r1.exit_code == 0, r1.stderr + r1.stdout
    assert (ws / "odoo" / "enterprise" / "ent" / "__manifest__.py").is_file()

    # From inside `odoo/`, `upgrade` goes into that stack; `-s voip` makes the sibling stack `voip/`.
    r2 = lab.ow("add", "upgrade", cwd=ws / "odoo")
    assert r2.exit_code == 0, r2.stderr + r2.stdout
    assert (ws / "odoo" / "upgrade" / "u.py").is_file()

    r3 = lab.ow("add", "-s", "voip", "voip", cwd=ws / "odoo")
    assert r3.exit_code == 0, r3.stderr + r3.stdout
    assert (ws / "voip" / "voip" / "v.py").is_file()
    assert not (ws / "odoo" / "voip").exists()
    assert set(tomllib.loads((ws / ".ow" / "config.toml").read_text())["stacks"]) == {"odoo", "voip"}


def test_add_dry_run_leaves_workspace_untouched(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    setup_pr_repo(lab,
    "enterprise",
    "18.0",
    {"sale_ent/__manifest__.py": "{}"},
    99999,
    "18.0-late-pr",
    {"sale_ent/late.py": "late = True\n"},)
    add_repo(lab, "upgrade", {"master": {"migrations/u.py": "u = 1\n"}}, base="master")
    lab.fake_gh(
        [
            {
                "repo": "odoo/enterprise",
                "number": 99999,
                "title": "Late PR",
                "url": "https://github.com/odoo/enterprise/pull/99999",
                "state": "OPEN",
                "isDraft": False,
                "headRefName": "18.0-late-pr",
                "baseRefName": "18.0",
            }
        ]
    )

    ws = lab.home / "dry-add-mono"
    ws.mkdir(parents=True)
    assert lab.ow("init", "@18.0", cwd=ws).exit_code == 0

    dry_repo = lab.ow("add", "-n", "upgrade", cwd=ws)
    assert dry_repo.exit_code == 0, dry_repo.stderr
    assert "worktree add" in dry_repo.stdout
    assert not (ws / "upgrade").exists()
    assert "upgrade" not in (ws / ".ow" / "config.toml").read_text()

    dry_pr = lab.ow("add", "-n", "enterprise#99999", cwd=ws)
    assert dry_pr.exit_code == 0, dry_pr.stderr
    assert "switch" in dry_pr.stdout
    assert lab.git(ws / "enterprise", "branch", "--show-current") == ""

    multi = lab.home / "dry-add-multi"
    multi.mkdir(parents=True)
    init_stacks(lab, multi, {"stack-a": ["@18.0"]})
    dry_stack = lab.ow("add", "-n", "-s", "stack-b", "@18.0", cwd=multi)
    assert dry_stack.exit_code == 0, dry_stack.stderr
    assert not (multi / "stack-b").exists()
    assert "stack-b" not in (multi / "dry-add-multi.code-workspace").read_text()


def test_add_dry_run_reports_each_worktree_state_like_a_real_add(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    add_repo(lab, "enterprise", {"18.0": {"ent/__manifest__.py": "{}"}})
    add_repo(lab, "upgrade", {"master": {"migrations/u.py": "u = 1\n"}}, base="master")
    ws = lab.home / "dry-states"
    ws.mkdir(parents=True)
    assert lab.ow("init", "@18.0", cwd=ws).exit_code == 0

    healthy = lab.ow("add", "-n", "community", cwd=ws)
    assert healthy.exit_code == 0, healthy.stderr
    assert "# community: already exists" in healthy.stdout
    assert "worktree add" not in healthy.stdout

    (ws / "upgrade").mkdir()  # an empty directory: an interrupted worktree
    broken = lab.ow("add", "-n", "upgrade", cwd=ws)
    assert broken.exit_code == 0, broken.stderr
    assert "remove incomplete worktree" in broken.stdout
    assert "worktree add" in broken.stdout
    assert list((ws / "upgrade").iterdir()) == []

    (ws / "upgrade" / "stray.txt").write_text("not a worktree\n")
    foreign = lab.ow("add", "-n", "upgrade", cwd=ws)
    assert foreign.exit_code == 2
    assert "not a worktree of upgrade" in foreign.stderr


def test_add_validates_its_target_before_resolving_specs(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    add_repo(lab, "enterprise", {"18.0": {"ent/__manifest__.py": "{}"}})
    gh_log = lab.fake_gh([])

    mono = lab.home / "early-mono"
    mono.mkdir(parents=True)
    assert lab.ow("init", "@18.0", cwd=mono).exit_code == 0
    r_mono = lab.ow("add", "-s", "bad", "enterprise#99999", cwd=mono)
    assert r_mono.exit_code == 2
    assert "mono-stack workspace" in r_mono.stderr
    assert not gh_log.exists()

    multi = lab.home / "early-multi"
    init_stacks(lab, multi, {"odoo": ["@18.0"]})
    r_root = lab.ow("add", "enterprise#99999", cwd=multi)
    assert r_root.exit_code == 2
    assert "pass -s STACK" in r_root.stderr
    assert not gh_log.exists()

    r_name = lab.ow("add", "-s", "../escape", "enterprise#99999", cwd=multi)
    assert r_name.exit_code == 2
    assert "invalid stack name" in r_name.stderr
    assert not (lab.home / "escape").exists()
    assert not gh_log.exists()


def test_add_attach_without_branch_raises_usage_error_not_assert(lab):
    import pytest

    from ow.commands._workspace import UnitMode, create_workspace_unit
    from ow.core.plugins import ResolvedRepo, ResolvedSpec, load_plugins
    from ow.errors import UsageError

    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = lab.home / "attach-no-branch"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0

    plugins = load_plugins()
    target = ResolvedSpec(
        name="community",
        repos=(
            ResolvedRepo(
                name="community",
                base="origin/18.0",
                fetch_ref="refs/pull/1/head",
                branch=None,
            ),
        ),
        source="test",
    )
    with pytest.raises(UsageError, match="without a target branch"):
        create_workspace_unit(
            plugins,
            root=ws,
            resolved=target,
            mode=UnitMode.mono(allow_existing_dir=True, allow_attach=True),
            dry_run=True,
        )


def test_add_healthy_worktree_warns_on_runbot_commit_mismatch(lab, capsys):
    from ow.commands._workspace import create_workspace_units, existing_unit_job
    from ow.core.plugins import ResolvedRepo, ResolvedSpec, load_plugins

    remote = add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    bare = repos_dir() / "community.git"
    sha_old = lab.sha(bare, "refs/remotes/origin/18.0")

    collab = lab.collaborator("adv", of=remote)
    collab.git("checkout", "18.0")
    collab.commit({"addons/web/new.py": "new = 1\n"}, message="advance")
    collab.push("18.0")

    ws = lab.home / "commit-warn"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0
    capsys.readouterr()

    target = ResolvedSpec(
        name="community",
        repos=(ResolvedRepo(name="community", base="origin/18.0", branch=None, commit=sha_old),),
        source="runbot:bundle:1",
    )
    _res, code = create_workspace_units(load_plugins(), [existing_unit_job(ws, target)])
    assert code == 0
    captured = capsys.readouterr()
    assert "requested commit" in captured.err
    assert "was not checked out" in captured.err


def test_add_expands_base_with_workspace_default_repos(lab):
    """`odoo.default_repos` set in the workspace wins over the global/default value for `ow add @<base>`."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    add_repo(lab, "upgrade", {"18.0": {"migrations/u.py": "u = 1\n"}})

    ws = lab.home / "ws-default-repos"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0
    set_repos = lab.ow("config", "set", "odoo.default_repos", "community", "upgrade", cwd=ws)
    assert set_repos.exit_code == 0, set_repos.stderr

    res = lab.ow("add", "@18.0", cwd=ws)
    assert res.exit_code == 0, res.stderr + res.stdout
    assert (ws / "upgrade" / "migrations" / "u.py").is_file()
    assert not (ws / "enterprise").exists()


def test_add_honours_workspace_plugin_enablement(lab):
    """A workspace-level `odoo.enabled = false` stops `ow add @<base>` from using the odoo plugin."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})

    ws = lab.home / "ws-odoo-disabled"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0
    assert lab.ow("config", "set", "odoo.enabled", "false", cwd=ws).exit_code == 0

    res = lab.ow("add", "@18.0", cwd=ws)
    assert res.exit_code == 2
    assert "no enabled plugin handles @<base> specs" in res.stderr


def _init_edited_community(lab, name: str):
    """A one-repo workspace whose community worktree holds a tracked edit and an untracked file."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = lab.home / name
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0
    (ws / "community" / "odoo-bin").write_text("my edit\n")
    (ws / "community" / "notes.txt").write_text("not committed\n")
    return ws


def test_add_on_a_moved_workspace_repairs_the_worktree_and_keeps_the_work(lab):
    """R1: a moved workspace's worktrees are re-registered, never treated as broken and removed."""
    ws = _init_edited_community(lab, "before-move")
    moved = lab.home / "after-move"
    ws.rename(moved)

    res = lab.ow("add", "community", cwd=moved)

    assert res.exit_code == 0, res.stderr + res.stdout
    assert "worktree repair" in res.stdout
    assert (moved / "community" / "odoo-bin").read_text() == "my edit\n"
    assert (moved / "community" / "notes.txt").read_text() == "not committed\n"
    listing = lab.git(repos_dir() / "community.git", "worktree", "list", "--porcelain")
    assert f"worktree {moved / 'community'}" in listing


def test_add_after_a_prune_of_a_moved_workspace_refuses_and_keeps_the_work(lab):
    """R1: once `git worktree prune` forgot a moved worktree, `ow add` refuses; the files are the user's."""
    ws = _init_edited_community(lab, "prune-before")
    moved = lab.home / "prune-after"
    ws.rename(moved)
    lab.git(repos_dir() / "community.git", "worktree", "prune")

    res = lab.ow("add", "community", cwd=moved)

    assert res.exit_code == 2
    assert "forgot" in res.stderr
    assert (moved / "community" / "odoo-bin").read_text() == "my edit\n"
    assert (moved / "community" / "notes.txt").read_text() == "not committed\n"


def test_add_refuses_to_replace_an_incomplete_worktree_that_holds_files(lab):
    """R1: only a directory proven incomplete is replaced; a `.git` file beside real files is not."""
    ws = _init_edited_community(lab, "has-files")
    add_repo(lab, "upgrade", {"master": {"migrations/u.py": "u = 1\n"}}, base="master")
    (ws / "upgrade").mkdir()
    (ws / "upgrade" / ".git").write_text("gitdir: /nowhere/upgrade.git/worktrees/upgrade\n")
    (ws / "upgrade" / "mine.txt").write_text("work\n")

    res = lab.ow("add", "upgrade", cwd=ws)

    assert res.exit_code != 0
    assert (ws / "upgrade" / "mine.txt").read_text() == "work\n"


def test_add_base_dotdot_branch_creates_the_branch_with_its_base_and_an_upstream(lab):
    """Q24 + Q20: `repo@<base>..<branch>` creates the branch from the base, upstream pre-set on origin."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    remote = add_repo(lab, "enterprise", {"18.0": {"ent/__manifest__.py": "{}"}})
    ws = lab.home / "fresh-branch"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0

    res = lab.ow("add", "enterprise@18.0..18.0-fix", cwd=ws)

    assert res.exit_code == 0, res.stderr + res.stdout
    wt = ws / "enterprise"
    bare = repos_dir() / "enterprise.git"
    assert lab.git(wt, "branch", "--show-current") == "18.0-fix"
    assert lab.git(bare, "config", "branch.18.0-fix.ow-base") == "origin/18.0"
    assert lab.git(bare, "config", "branch.18.0-fix.remote") == "origin"
    assert lab.git(bare, "config", "branch.18.0-fix.merge") == "refs/heads/18.0-fix"
    assert "base = origin/18.0" not in (ws / ".ow" / "config.toml").read_text()

    # G3: a bare `git pull` before the first push fails and merges nothing; the first `git push` creates it.
    head = lab.sha(wt, "HEAD")
    assert not git_ok(wt, "pull")
    assert lab.sha(wt, "HEAD") == head
    assert git_ok(wt, "push")
    assert lab.sha(remote, "refs/heads/18.0-fix") == head


def test_add_base_dotdot_branch_checks_out_a_branch_a_remote_has_and_tracks_it(lab):
    """Q24: when a remote holds the branch it is checked out tracking it, with the spelled base."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    remote = add_repo(lab, "enterprise", {"18.0": {"ent/__manifest__.py": "{}"}})
    collab = lab.collaborator("feat-author", of=remote)
    collab.git("checkout", "18.0")
    collab.commit({"ent/feat.py": "feat = 1\n"}, message="feature", branch="18.0-feat")
    collab.push("18.0-feat")
    ws = lab.home / "existing-branch"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0

    res = lab.ow("add", "enterprise@18.0..18.0-feat", cwd=ws)

    assert res.exit_code == 0, res.stderr + res.stdout
    bare = repos_dir() / "enterprise.git"
    assert (ws / "enterprise" / "ent" / "feat.py").read_text() == "feat = 1\n"
    assert lab.git(bare, "config", "branch.18.0-feat.ow-base") == "origin/18.0"
    assert lab.git(ws / "enterprise", "rev-parse", "--abbrev-ref", "@{u}") == "origin/18.0-feat"


def test_add_base_dotdot_remote_branch_takes_the_branch_from_that_remote(lab):
    """Q24: `repo@<base>..<remote>/<branch>` names the remote that holds the branch."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    remote = add_repo(lab, "enterprise", {"18.0": {"ent/__manifest__.py": "{}"}})
    fork = lab.remote("enterprise-dev", {"18.0": {"ent/__manifest__.py": "{}"}})
    collab = lab.collaborator("fork-author", of=fork)
    collab.git("checkout", "18.0")
    collab.commit({"ent/fork.py": "fork = 1\n"}, message="fork work", branch="18.0-fork")
    collab.push("18.0-fork")
    lab.git(repos_dir() / "enterprise.git", "remote", "add", "dev", str(fork))
    ws = lab.home / "remote-branch"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0
    assert remote.exists()

    res = lab.ow("add", "enterprise@18.0..dev/18.0-fork", cwd=ws)

    assert res.exit_code == 0, res.stderr + res.stdout
    assert (ws / "enterprise" / "ent" / "fork.py").read_text() == "fork = 1\n"
    assert lab.git(ws / "enterprise", "rev-parse", "--abbrev-ref", "@{u}") == "dev/18.0-fork"
    assert lab.git(repos_dir() / "enterprise.git", "config", "branch.18.0-fork.ow-base") == "origin/18.0"


def test_add_at_base_dotdot_branch_puts_every_default_repo_on_the_branch(lab):
    """Q24: `@<base>..<branch>` spans `odoo.default_repos`."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    add_repo(lab, "upgrade", {"18.0": {"migrations/u.py": "u = 1\n"}})
    ws = lab.home / "span-default-repos"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0
    assert lab.ow("config", "set", "odoo.default_repos", "community", "upgrade", cwd=ws).exit_code == 0

    res = lab.ow("add", "@18.0..18.0-span", cwd=ws)

    assert res.exit_code == 0, res.stderr + res.stdout
    for repo in ("community", "upgrade"):
        assert lab.git(ws / repo, "branch", "--show-current") == "18.0-span"
        assert lab.git(repos_dir() / f"{repo}.git", "config", "branch.18.0-span.ow-base") == "origin/18.0"


def test_add_branch_without_a_known_base_warns_and_suggests_the_range_form(lab):
    """Q21: `repo@<branch>` keeps inferring the base; a fall back to origin/HEAD is warned about."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    remote = add_repo(lab, "tools", {"main": {"tool.py": "t = 1\n"}}, base="main")
    collab = lab.collaborator("tools-author", of=remote)
    collab.git("checkout", "main")
    collab.commit({"tool2.py": "t = 2\n"}, message="topic work", branch="topic")
    collab.push("topic")
    ws = lab.home / "no-base"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0

    res = lab.ow("add", "tools@topic", cwd=ws)

    assert res.exit_code == 0, res.stderr + res.stdout
    assert "tools@<base>..topic" in res.stderr


def test_add_shows_the_whole_plan_including_the_clone_before_acting(lab):
    """Q11: a repo that is not cloned yet is a step of the plan; `-n` clones nothing."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    upgrade = lab.remote("upgrade", {"18.0": {"migrations/u.py": "u = 1\n"}})
    route_github(odoo=upgrade.parent)  # `upgrade` is a known repo that is not cloned yet
    ws = lab.home / "plan-first"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0
    assert not (repos_dir() / "upgrade.git").exists()

    dry = lab.ow("add", "-n", "upgrade", cwd=ws)

    assert dry.exit_code == 0, dry.stderr + dry.stdout
    assert "# upgrade: clone bare repo from" in dry.stdout
    assert "# upgrade: add worktree at" in dry.stdout
    assert not (repos_dir() / "upgrade.git").exists()
    assert not (ws / "upgrade").exists()

    real = lab.ow("add", "upgrade", cwd=ws)

    assert real.exit_code == 0, real.stderr + real.stdout
    lines = real.stdout.splitlines()
    clone = next(i for i, line in enumerate(lines) if line.startswith("# upgrade: clone bare repo"))
    result = next(i for i, line in enumerate(lines) if line.startswith(("ready ", "updated ")))
    assert clone < result
    assert (ws / "upgrade" / "migrations" / "u.py").is_file()


def test_add_base_dotdot_branch_attaches_to_a_detached_worktree_with_an_upstream(lab):
    """Q20: attaching a new branch to an existing detached worktree pre-sets its upstream like a creation does."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    remote = add_repo(lab, "enterprise", {"18.0": {"ent/__manifest__.py": "{}"}})
    ws = lab.home / "attach-branch"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0,enterprise@18.0", cwd=ws).exit_code == 0
    assert lab.git(ws / "enterprise", "branch", "--show-current") == ""

    res = lab.ow("add", "enterprise@18.0..18.0-attached", cwd=ws)

    assert res.exit_code == 0, res.stderr + res.stdout
    wt = ws / "enterprise"
    bare = repos_dir() / "enterprise.git"
    assert lab.git(wt, "branch", "--show-current") == "18.0-attached"
    assert lab.git(bare, "config", "branch.18.0-attached.ow-base") == "origin/18.0"
    assert lab.git(bare, "config", "branch.18.0-attached.remote") == "origin"
    assert lab.git(bare, "config", "branch.18.0-attached.merge") == "refs/heads/18.0-attached"
    assert not git_ok(wt, "pull")
    assert git_ok(wt, "push")
    assert git_ok(remote, "rev-parse", "--verify", "refs/heads/18.0-attached")


def test_add_keeps_the_config_keys_that_no_loaded_plugin_declares(lab):
    """Unknown keys survive the config rewrite of `ow add`."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    add_repo(lab, "upgrade", {"18.0": {"migrations/u.py": "u = 1\n"}})
    ws = lab.home / "keeps-keys"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0
    config = ws / ".ow" / "config.toml"
    config.write_text(config.read_text() + '\n[slot]\nname = "mine"\n\n[elsewhere]\nwho = "me"\n')

    res = lab.ow("add", "upgrade", cwd=ws)

    assert res.exit_code == 0, res.stderr + res.stdout
    data = tomllib.loads(config.read_text())
    assert data["slot"] == {"name": "mine"}
    assert data["elsewhere"] == {"who": "me"}
    assert "upgrade" in data["repos"]


def test_add_config_option_sets_the_new_stack_only(lab):
    """Q31: `-c KEY=VALUE` lands in `[stacks.<name>]` of the stack `-s` creates, not in the others."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    root = lab.home / "multi-configured"
    init_stacks(lab, root, {"a": ["community@18.0"], "b": ["community@18.0"]})

    dry = lab.ow("add", "-n", "-s", "c", "-c", "odoo.db_user=dev", "community@18.0", cwd=root)
    assert dry.exit_code == 0, dry.stderr + dry.stdout
    assert '# c: set odoo.db_user = "dev"' in dry.stdout.splitlines()
    assert "c" not in tomllib.loads((root / ".ow" / "config.toml").read_text())["stacks"]

    res = lab.ow(
        "add", "-s", "c", "-c", "odoo.db_user=dev", "-c", "odoo.debug_args=--dev=all --log-level=debug",
        "community@18.0",
        cwd=root,
    )

    assert res.exit_code == 0, res.stderr + res.stdout
    lines = res.stdout.splitlines()
    assert '# c: set odoo.db_user = "dev"' in lines
    assert '# c: set odoo.debug_args = ["--dev=all", "--log-level=debug"]' in lines
    stacks = tomllib.loads((root / ".ow" / "config.toml").read_text())["stacks"]
    assert stacks["c"]["odoo"]["db_user"] == "dev"
    assert stacks["c"]["odoo"]["debug_args"] == ["--dev=all", "--log-level=debug"]
    assert "db_user" not in stacks["a"].get("odoo", {})
    assert "db_user" not in stacks["b"].get("odoo", {})


def test_add_config_option_refuses_a_stack_that_exists(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    root = lab.home / "existing-stack-configured"
    init_stacks(lab, root, {"a": ["community@18.0"]})
    before = (root / ".ow" / "config.toml").read_text()

    res = lab.ow("add", "-s", "a", "-c", "odoo.db_user=dev", "community@18.0", cwd=root)

    assert res.exit_code == 2
    assert res.stderr.splitlines() == [
        "error: -c sets the settings of a new workspace or stack, and a already exists; "
        "change it with `ow config set`"
    ]
    assert (root / ".ow" / "config.toml").read_text() == before


def test_add_config_option_refuses_a_workspace_that_exists(lab):
    """`-c` sets the settings of what the command creates: repos added to an existing workspace refuse it."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    add_repo(lab, "upgrade", {"18.0": {"migrations/u.py": "u = 1\n"}})
    ws = lab.home / "existing-add"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0
    before = (ws / ".ow" / "config.toml").read_text()

    res = lab.ow("add", "-c", "odoo.db_user=dev", "upgrade", cwd=ws)

    assert res.exit_code == 2
    assert res.stderr.splitlines() == [
        "error: -c sets the settings of a new workspace or stack, and existing-add already exists; "
        "change it with `ow config set`"
    ]
    assert not (ws / "upgrade").exists()
    assert (ws / ".ow" / "config.toml").read_text() == before


def test_add_config_option_validates_like_config_set(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = lab.home / "validated-add"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0

    unknown = lab.ow("add", "-c", "odoo.nope=1", "community@18.0", cwd=ws)
    wrong_type = lab.ow("add", "-c", "odoo.http_port=abc", "community@18.0", cwd=ws)

    assert unknown.exit_code == wrong_type.exit_code == 2
    assert unknown.stderr.splitlines()[0].startswith("error: unknown setting 'odoo.nope'")
    assert wrong_type.stderr.splitlines() == ["error: expected an integer for odoo.http_port, got 'abc'"]


def test_add_refuses_a_name_in_front_of_a_spec_and_points_at_add_s(lab):
    """One command targets one workspace or stack: `voip=main` is refused, and `-s` names the stack."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    add_repo(lab, "voip", {"main": {"voip/__manifest__.py": "{}"}}, base="main")
    ws = lab.home / "bad-add-grammar"
    ws.mkdir(parents=True)
    assert lab.ow("init", "community@18.0", cwd=ws).exit_code == 0

    res = lab.ow("add", "voip=main", cwd=ws)

    assert res.exit_code == 2
    assert res.stderr.splitlines() == [
        "error: 'voip=main': ow init and ow add take no NAME=; use `ow add -s voip …` to target a stack"
    ]
    assert not (ws / "voip").exists()
