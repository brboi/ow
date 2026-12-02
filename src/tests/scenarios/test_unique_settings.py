"""`Setting.unique` (`odoo.db_name`) keeps a new workspace's default value apart from every other workspace's."""

from __future__ import annotations

from tests.conftest import add_repo


def _init(lab, parent: str, name: str):
    root = lab.home / parent / name
    root.mkdir(parents=True)
    res = lab.ow("init", "community@18.0", cwd=root)
    assert res.exit_code == 0, res.stderr + res.stdout
    return root


def test_two_workspaces_with_the_same_name_get_distinct_database_names(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})

    first = _init(lab, "one", "w")
    second = _init(lab, "two", "w")
    third = _init(lab, "three", "w")

    assert lab.ow("config", "get", "odoo.db_name", cwd=first).stdout.strip() == "w"
    assert lab.ow("config", "get", "odoo.db_name", cwd=second).stdout.strip() == "w-2"
    assert lab.ow("config", "get", "odoo.db_name", cwd=third).stdout.strip() == "w-3"
    assert "db_name = w-2" in (second / "odoorc").read_text()


def test_workspaces_with_different_names_keep_their_default_database_name(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})

    alpha = _init(lab, "one", "alpha")
    beta = _init(lab, "two", "beta")

    assert lab.ow("config", "get", "odoo.db_name", cwd=alpha).stdout.strip() == "alpha"
    assert lab.ow("config", "get", "odoo.db_name", cwd=beta).stdout.strip() == "beta"
    assert "db_name" not in (beta / ".ow" / "config.toml").read_text()
