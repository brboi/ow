"""End-to-end fleet scenarios on multi-stack workspaces: status, refresh, ls, cd, rm, prune, disambiguation."""

from __future__ import annotations

from tests.conftest import add_repo, init_stacks


def test_disambiguate_stacks_across_multiple_multi_stack_workspaces(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    add_repo(lab, "voip", {"master": {"README.md": "voip\n"}}, base="master")

    ws1 = lab.home / "task-alpha"
    ws2 = lab.home / "task-beta"
    ws1.mkdir(parents=True)
    ws2.mkdir(parents=True)
    init_stacks(lab, ws1, {"odoo": ["community@18.0"], "voip": ["voip"]})
    init_stacks(lab, ws2, {"odoo": ["community@18.0"]})

    # `ow cd task-alpha` prints the multi-stack root; `ow cd task-alpha/odoo` prints the stack
    assert lab.ow("cd", "task-alpha").stdout.strip() == str(ws1.resolve())
    assert lab.ow("cd", "task-alpha/odoo").stdout.strip() == str((ws1 / "odoo").resolve())
    assert lab.ow("cd", "task-beta/odoo").stdout.strip() == str((ws2 / "odoo").resolve())

    # Unique stack name (`voip`) resolves from anywhere; ambiguous (`odoo`) hints `<ws>/<stack>`
    assert lab.ow("cd", "voip").stdout.strip() == str((ws1 / "voip").resolve())
    ambig = lab.ow("cd", "odoo", cwd=lab.home)
    assert ambig.exit_code == 2
    assert "task-alpha/odoo" in ambig.stderr
    assert "task-beta/odoo" in ambig.stderr

    # Inside `task-alpha`, `-w odoo` resolves local `./odoo` unambiguously!
    st_local = lab.ow("status", "-w", "odoo", cwd=ws1)
    assert st_local.exit_code == 0, st_local.stderr
    assert "community" in st_local.stdout

    # `ow ls` lists both workspaces cleanly
    ls = lab.ow("ls")
    assert ls.exit_code == 0
    lines = ls.stdout.splitlines()
    assert any("task-alpha" in line and "stacks: odoo, voip" in line for line in lines)
    assert any("task-beta" in line and "stacks: odoo" in line for line in lines)

    # `ow refresh` at multi-stack root refreshes all stacks & regenerates `.code-workspace`
    (ws1 / "task-alpha.code-workspace").unlink()
    ref = lab.ow("refresh", cwd=ws1)
    assert ref.exit_code == 0, ref.stderr + ref.stdout
    assert (ws1 / "task-alpha.code-workspace").is_file()
