"""`ow.core.launch`: the `run.*` settings and the `OW_*` variables ow exports to what it launches."""

from __future__ import annotations

import tomllib
import types
from pathlib import Path
from types import MappingProxyType

import pytest

from ow.core import launch
from ow.core.launch import configured_runner, ow_env, run_args, stack_url, stop_timeout
from ow.core.plugins import PluginError, Plugins, StackInfo, hookimpl, load_plugins
from ow.core.workspace import Workspace
from ow.specs.services import ContainerAddress, DatabaseService, SmtpService
from tests.conftest import add_repo, init_stacks


def _ws(root: Path, settings: dict[str, object] | None = None, *, name: str = "w", is_stack: bool = False) -> Workspace:
    return Workspace(root=root, name=name, repos=(), settings=MappingProxyType(settings or {}), is_stack=is_stack)


def _plugins(
    *,
    db: DatabaseService | None = None,
    smtp: SmtpService | None = None,
    info: StackInfo | None = None,
) -> Plugins:
    """A plugin set whose one plugin answers the service and stack-info hooks with the given values."""
    plugin = types.ModuleType("fake")

    @hookimpl
    def database_service(ws: Workspace) -> DatabaseService | None:
        return db

    @hookimpl
    def smtp_service(ws: Workspace) -> SmtpService | None:
        return smtp

    @hookimpl
    def ow_stack_info(ws: Workspace) -> StackInfo | None:
        return info

    plugin.database_service = database_service  # type: ignore[attr-defined]
    plugin.smtp_service = smtp_service  # type: ignore[attr-defined]
    plugin.ow_stack_info = ow_stack_info  # type: ignore[attr-defined]
    return load_plugins(builtins=(("fake", plugin),))


@pytest.fixture
def no_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(launch, "detect_engine", lambda: None)


# --- settings -------------------------------------------------------------------------------


def test_run_settings_are_declared_with_their_defaults():
    declared = {setting.key: setting for setting in load_plugins(builtins=()).settings()}

    assert declared["run.command"].type is str and declared["run.command"].default is None
    assert declared["run.args"].type is list and declared["run.args"].default is None
    assert declared["run.stop_timeout"].type is int and declared["run.stop_timeout"].default == 10
    assert declared["run.status"].type is str and declared["run.status"].default is None
    assert declared["run.enabled"].type is bool and declared["run.enabled"].default is True


def test_stack_services_reads_the_lines_of_run_status(tmp_path):
    from ow.core.launch import ServiceLine, stack_services

    script = "printf 'running\\twazo main\\thttp://localhost:8480\\nstopped\\thomer\\tdev sip up\\nnote: ok\\n\\n'"
    ws = _ws(tmp_path, {"run.status": script})

    assert stack_services(ws, load_plugins(builtins=())) == [
        ServiceLine(True, "wazo main", "http://localhost:8480"),
        ServiceLine(False, "homer", "dev sip up"),
        ServiceLine(None, "note: ok"),
    ]


def test_stack_services_reports_a_failing_run_status(tmp_path):
    from ow.core.launch import ServiceLine, stack_services

    ws = _ws(tmp_path, {"run.status": "echo 'no config' >&2; exit 3"})

    assert stack_services(ws, load_plugins(builtins=())) == [ServiceLine(None, "run.status exited with 3: no config")]
    assert stack_services(_ws(tmp_path, {}), load_plugins(builtins=())) == []


def test_no_plugin_can_be_named_run():
    with pytest.raises(PluginError, match="reserved by ow"):
        load_plugins(builtins=(("run", types.ModuleType("run")),))


def test_configured_runner_wraps_the_command_in_a_shell_that_forwards_the_arguments(tmp_path):
    ws = _ws(tmp_path, {"run.command": "make serve"})

    bare = configured_runner(ws, ())
    with_args = configured_runner(ws, ("--port", "8070"))

    assert bare is not None and with_args is not None
    assert bare.argv == ("sh", "-c", 'make serve "$@"', "sh")
    assert with_args.argv == ("sh", "-c", 'make serve "$@"', "sh", "--port", "8070")
    assert with_args.cwd == ws.root
    assert not with_args.self_detaching


@pytest.mark.parametrize("settings", [{}, {"run.command": None}, {"run.command": ""}, {"run.command": "  "}])
def test_configured_runner_is_none_without_a_command(tmp_path, settings):
    assert configured_runner(_ws(tmp_path, settings), ("x",)) is None


def test_run_args_default_to_none(tmp_path):
    assert run_args(_ws(tmp_path)) == ()
    assert run_args(_ws(tmp_path, {"run.args": None})) == ()
    assert run_args(_ws(tmp_path, {"run.args": ["--dev=all", "a b"]})) == ("--dev=all", "a b")


@pytest.mark.parametrize(
    ("settings", "expected"),
    [({}, 10.0), ({"run.stop_timeout": 3}, 3.0), ({"run.stop_timeout": 0}, 0.0), ({"run.stop_timeout": -1}, 10.0)],
)
def test_stop_timeout_falls_back_to_ten_seconds_when_invalid(tmp_path, settings, expected):
    assert stop_timeout(_ws(tmp_path, settings)) == expected


# --- ow_env ---------------------------------------------------------------------------------


def test_ow_env_of_a_mono_stack_workspace_exports_what_is_known(tmp_path, no_engine):
    db = DatabaseService(
        host="localhost",
        port=5433,
        user="odoo",
        password="pw",
        admin_user="postgres",
        admin_password="root",
        container=ContainerAddress(network="ow-net", host="ow-postgres", port=5432),
    )
    smtp = SmtpService(host="localhost", port=1025)
    ws = _ws(tmp_path / "voip", name="voip")

    env = ow_env(ws, _plugins(db=db, smtp=smtp))

    assert env == {
        "OW_WORKSPACE": "voip",
        "OW_ROOT": str(tmp_path / "voip"),
        "OW_DB_HOST": "localhost",
        "OW_DB_PORT": "5433",
        "OW_DB_USER": "odoo",
        "OW_DB_PASSWORD": "pw",
        "OW_DB_ADMIN_USER": "postgres",
        "OW_DB_ADMIN_PASSWORD": "root",
        "OW_DB_CONTAINER_NETWORK": "ow-net",
        "OW_DB_CONTAINER_HOST": "ow-postgres",
        "OW_DB_CONTAINER_PORT": "5432",
        "OW_SMTP_HOST": "localhost",
        "OW_SMTP_PORT": "1025",
    }


def test_ow_env_without_services_or_engine_exports_the_workspace_only(tmp_path, no_engine):
    ws = _ws(tmp_path / "voip", name="voip")

    assert ow_env(ws, _plugins()) == {"OW_WORKSPACE": "voip", "OW_ROOT": str(tmp_path / "voip")}


def test_ow_env_leaves_out_an_admin_the_service_does_not_expose(tmp_path, no_engine):
    db = DatabaseService(host="db", port=5432, user="odoo", password="pw")

    env = ow_env(_ws(tmp_path), _plugins(db=db))

    assert env["OW_DB_HOST"] == "db"
    assert "OW_DB_ADMIN_USER" not in env
    assert "OW_DB_ADMIN_PASSWORD" not in env


def test_ow_env_of_a_stack_points_at_the_multi_stack_root(tmp_path, no_engine):
    ws = _ws(tmp_path / "multi" / "odoo", name="odoo", is_stack=True)

    env = ow_env(ws, _plugins(), root=tmp_path / "multi")

    assert env == {"OW_WORKSPACE": "odoo", "OW_ROOT": str(tmp_path / "multi"), "OW_STACK": "odoo"}


def test_ow_env_exports_the_detected_container_engine(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, "detect_engine", lambda: "podman")

    assert ow_env(_ws(tmp_path), _plugins())["OW_CONTAINER_ENGINE"] == "podman"


# --- stack_url ------------------------------------------------------------------------------


def test_stack_url_is_the_http_port_a_plugin_announces(tmp_path):
    ws = _ws(tmp_path)

    assert stack_url(ws, _plugins(info=StackInfo(ports={"http": 8071, "gevent": 8074}))) == "http://localhost:8071"
    assert stack_url(ws, _plugins(info=StackInfo(ports={"gevent": 8074}))) is None
    assert stack_url(ws, _plugins()) is None


# --- config round trip ----------------------------------------------------------------------


def test_run_settings_are_set_per_stack_and_listed(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    root = lab.home / "multi"
    root.mkdir(parents=True)
    init_stacks(lab, root, {"a": ["community@18.0"], "b": ["community@18.0"]})

    for args in (
        ("run.args", "--", "--verbose", "a b"),
        ("run.command", "make serve"),
        ("run.stop_timeout", "30"),
    ):
        res = lab.ow("config", "set", *args, cwd=root / "a")
        assert res.exit_code == 0, res.stderr + res.stdout

    stacks = tomllib.loads((root / ".ow" / "config.toml").read_text())["stacks"]
    assert stacks["a"]["run"] == {"args": ["--verbose", "a b"], "command": "make serve", "stop_timeout": 30}
    assert "run" not in stacks["b"]
    assert lab.ow("config", "get", "run.args", cwd=root / "a").stdout == '["--verbose", "a b"]\n'
    assert lab.ow("config", "get", "run.command", cwd=root / "a").stdout == "make serve\n"
    assert lab.ow("config", "get", "run.args", cwd=root / "b").stdout == ""
    assert lab.ow("config", "get", "run.stop_timeout", cwd=root / "b").stdout == "10\n"

    listing = lab.ow("config", cwd=root / "a").stdout.splitlines()
    assert any(line.startswith('run.command = "make serve" (stack) # ') for line in listing)
    assert any(line.startswith('run.args = ["--verbose", "a b"] (stack) # ') for line in listing)
    assert any(line.startswith("run.stop_timeout = 30 (stack) # ") for line in listing)
    listing_b = lab.ow("config", cwd=root / "b").stdout.splitlines()
    assert any(line.startswith("run.stop_timeout = 10 (default) # ") for line in listing_b)

    bad = lab.ow("config", "set", "run.stop_timeout", "soon", cwd=root / "a")
    assert bad.exit_code == 2
    assert "error: expected an integer for run.stop_timeout, got 'soon'" in bad.stderr
