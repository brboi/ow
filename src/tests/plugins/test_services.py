"""Tests for the built-in `postgres` (+ pgweb) and `mailsink` (Mailpit) plugins."""

from __future__ import annotations

import json
import stat
import subprocess
from pathlib import Path

from ow.core import container_engine, paths
from ow.core.workspace import Workspace
from ow.plugin_api import ContainerAddress
from ow.plugins import _containers as containers
from ow.plugins import mailsink, postgres
from tests.conftest import add_repo, init_workspace
from tests.lab import make_fake_engine


def test_postgres_auto_port_falls_back_to_5433_when_5432_is_busy(monkeypatch):
    make_fake_engine(monkeypatch)
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": port != 5432)

    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={"postgres.port": 0})
    svc = postgres.database_service(ws)
    assert svc is not None
    assert svc.port == 5433
    assert svc.web_url == "http://localhost:8081"


def test_postgres_before_run_creates_network_postgres_and_pgweb(monkeypatch):
    calls, running = make_fake_engine(monkeypatch)
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)

    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={})
    notes = postgres.ow_before_run(ws, (ws,))
    assert notes == ["postgres: localhost:5432 (pgweb: http://localhost:8081)"]
    assert running["ow-postgres"] == {5432: 5432}
    assert running["ow-pgweb"] == {8081: 8081}
    assert any(c[:3] == ["docker", "network", "create"] for c in calls)
    pg_run = next(c for c in calls if c[:2] == ["docker", "run"] and "ow-postgres" in c)
    assert "POSTGRES_USER=postgres" not in pg_run
    assert "0.0.0.0:5432:5432" in pg_run
    pgweb_run = next(c for c in calls if c[:2] == ["docker", "run"] and "ow-pgweb" in c)
    assert "127.0.0.1:8081:8081" in pgweb_run
    role_execs = [c for c in calls if c[:3] == ["docker", "exec", "ow-postgres"] and "psql" in c]
    assert any("NOSUPERUSER CREATEDB" in c[-1] for c in role_execs)


def test_postgres_before_run_migrates_legacy_superuser_odoo_role(monkeypatch):
    calls, _running = make_fake_engine(monkeypatch, running={"ow-postgres": {5432: 5432}})
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)

    migrated = False

    def fake_exec(engine, name, cmd, timeout=15.0):
        nonlocal migrated
        calls.append([engine, "exec", name, *cmd])
        user = cmd[cmd.index("-U") + 1]
        sql = cmd[-1]
        # Before migration, `postgres` role does not exist yet (legacy container where OID 10 is `odoo`).
        if user == "postgres" and not migrated:
            return subprocess.CompletedProcess([engine, "exec", name, *cmd], 2, "", 'role "postgres" does not exist')
        if user == "ow_migrator" and 'RENAME TO "postgres"' in sql:
            migrated = True
            return subprocess.CompletedProcess([engine, "exec", name, *cmd], 0, "", "")
        if "FROM pg_database" in sql:
            return subprocess.CompletedProcess([engine, "exec", name, *cmd], 0, "voip\n", "")
        return subprocess.CompletedProcess([engine, "exec", name, *cmd], 0, "", "")

    monkeypatch.setattr(containers, "exec_container", fake_exec)
    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={"postgres.pgweb": False})

    notes = postgres.ow_before_run(ws, (ws,))
    assert notes == ["postgres: localhost:5432"]
    exec_calls = [c for c in calls if c[:3] == ["docker", "exec", "ow-postgres"]]
    assert any(c[c.index("-U") + 1] == "odoo" and 'CREATE ROLE "ow_migrator"' in c[-1] for c in exec_calls)
    assert any(
        c[c.index("-U") + 1] == "ow_migrator"
        and 'ALTER ROLE "odoo" RENAME TO "postgres"' in c[-1]
        and 'CREATE ROLE "odoo" WITH LOGIN NOSUPERUSER CREATEDB' in c[-1]
        for c in exec_calls
    )
    assert any(c[c.index("-U") + 1] == "postgres" and 'DROP ROLE IF EXISTS "ow_migrator"' in c[-1] for c in exec_calls)
    assert any("ALTER DATABASE %I OWNER TO %I" in c[-1] and "'voip'" in c[-1] for c in exec_calls)
    assert any(
        c[c.index("-d") + 1] == "voip"
        and "deptype IN ('a','i','e')" in c[-1]
        and "ALTER SEQUENCE public.%I OWNER TO %I" in c[-1]
        for c in exec_calls
    )


def test_postgres_respects_pgweb_disabled(monkeypatch):
    _calls, running = make_fake_engine(monkeypatch)
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)

    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={"postgres.pgweb": False})
    notes = postgres.ow_before_run(ws, (ws,))
    assert notes == ["postgres: localhost:5432"]
    assert "ow-postgres" in running
    assert "ow-pgweb" not in running


def test_mailsink_before_run_and_status(monkeypatch):
    _calls, running = make_fake_engine(monkeypatch)
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)
    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={})

    notes = mailsink.ow_before_run(ws, (ws,))
    assert notes == ["mailsink: smtp://localhost:1025 (ui: http://localhost:8025)"]
    assert running["ow-mailsink"] == {1025: 1025, 8025: 8025}

    infos = mailsink.ow_status(ws, (), None, True, ws.settings)
    assert len(infos) == 1
    assert "running on smtp://localhost:1025" in infos[0].summary
    assert "http://localhost:8025" in infos[0].summary


def test_mailsink_and_pgweb_success_prints_no_progress_line(monkeypatch, capsys):
    make_fake_engine(monkeypatch)
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)
    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={})

    assert postgres.ow_before_run(ws, (ws,)) is not None
    assert mailsink.ow_before_run(ws, (ws,)) is not None
    captured = capsys.readouterr()
    assert "starting" not in captured.out
    assert captured.err == ""


def test_mailsink_busy_port_warns_one_line_and_never_calls_the_engine_for_it(monkeypatch, capsys):
    calls, running = make_fake_engine(monkeypatch)
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": port != 1025)
    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={})

    assert mailsink.ow_before_run(ws, (ws,)) is None
    assert capsys.readouterr().err.splitlines() == [
        "warning: mailsink: 127.0.0.1:1025 is in use; free it or set mailsink.smtp_port"
    ]
    assert not any("ow-mailsink" in c and c[1] in ("start", "run") for c in calls)
    assert "ow-mailsink" not in running


def test_busy_port_is_ignored_when_the_container_already_runs(monkeypatch, capsys):
    _calls, running = make_fake_engine(monkeypatch, running={"ow-mailsink": {1025: 1025, 8025: 8025}})
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": False)
    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={})

    assert mailsink.ow_before_run(ws, (ws,)) == ["mailsink: smtp://localhost:1025 (ui: http://localhost:8025)"]
    assert capsys.readouterr().err == ""
    assert running["ow-mailsink"] == {1025: 1025, 8025: 8025}


def test_pgweb_busy_port_warns_and_is_skipped_but_postgres_is_still_reported(monkeypatch, capsys):
    calls, running = make_fake_engine(monkeypatch)
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": port != 8081)
    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={})

    assert postgres.ow_before_run(ws, (ws,)) == ["postgres: localhost:5432"]
    assert capsys.readouterr().err.splitlines() == [
        "warning: postgres: pgweb: 127.0.0.1:8081 is in use; free it or set postgres.pgweb_port"
    ]
    assert not any("ow-pgweb" in c and c[1] in ("start", "run") for c in calls)
    assert "ow-pgweb" not in running
    assert "ow-postgres" in running


def test_a_slow_engine_is_waited_for_not_taken_for_missing(tmp_path):
    """Right after a large clone, `podman info` took over 5 s: ow skipped the services and wrote
    odoorc with the default PostgreSQL port. A slow engine answers late; it is not absent."""
    import sys

    inspect = json.dumps([{"State": {"Running": True}, "NetworkSettings": {"Ports": {"5432/tcp": [{"HostPort": "5433"}]}}}])
    engine = tmp_path / "slow-engine"
    engine.write_text(
        f"#!{sys.executable}\nimport sys, time\ntime.sleep(5.5)\n"
        f"print({inspect!r}) if sys.argv[1] == 'inspect' else None\n"
    )
    engine.chmod(engine.stat().st_mode | stat.S_IXUSR)
    containers.engine_ready.cache_clear()

    assert containers.engine_ready(str(engine)) is True
    state = containers.inspect_container(str(engine), "ow-postgres")
    assert state is not None and state.status == "running" and dict(state.ports) == {5432: 5433}
    containers.engine_ready.cache_clear()


def test_engine_failure_warns_with_only_the_first_stderr_line(monkeypatch, capsys):
    make_fake_engine(monkeypatch, stopped={"ow-mailsink"})
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)
    fake_run = containers.subprocess.run

    def failing_start(argv, **kwargs):
        if argv[:3] == ["docker", "start", "ow-mailsink"]:
            stderr = "Error: cannot start\nsecond line\nthird line\n"
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr=stderr)
        return fake_run(argv, **kwargs)

    monkeypatch.setattr(containers.subprocess, "run", failing_start)
    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={})

    assert mailsink.ow_before_run(ws, (ws,)) is None
    assert capsys.readouterr().err.splitlines() == [
        "warning: mailsink: docker start ow-mailsink failed: Error: cannot start"
    ]


def test_engine_failure_keeps_the_cause_of_a_long_error_chain(monkeypatch, capsys):
    """podman chains its causes on one line, with storage paths in between: keep the head and the cause."""
    make_fake_engine(monkeypatch, stopped={"ow-mailsink"})
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)
    fake_run = containers.subprocess.run
    chain = (
        'Error: unable to start container "c865": mounting storage for container c865: creating overlay '
        'mount to /x/merged, mount_data="lowerdir=' + "/a/diff:" * 40 + '/b/diff,nodev": device or resource busy'
    )

    def failing_start(argv, **kwargs):
        if argv[:3] == ["docker", "start", "ow-mailsink"]:
            return subprocess.CompletedProcess(argv, 125, stdout="", stderr=chain + "\n")
        return fake_run(argv, **kwargs)

    monkeypatch.setattr(containers.subprocess, "run", failing_start)
    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={})

    assert mailsink.ow_before_run(ws, (ws,)) is None
    assert capsys.readouterr().err.splitlines() == [
        'warning: mailsink: docker start ow-mailsink failed: Error: unable to start container "c865": …: '
        "device or resource busy"
    ]


def test_odoorc_picks_up_postgres_and_mailsink_ports_unless_overridden(lab, monkeypatch):
    make_fake_engine(monkeypatch)
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": port != 5432)

    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = init_workspace(lab, "community", name="svc-ws")

    odoorc = (ws / "odoorc").read_text()
    assert "db_port = 5433" in odoorc
    assert "smtp_port = 1025" in odoorc

    # Explicit odoo.db_port override wins over postgres plugin default.
    assert lab.ow("config", "set", "odoo.db_port", "5499", cwd=ws).exit_code == 0
    odoorc2 = (ws / "odoorc").read_text()
    assert "db_port = 5499" in odoorc2
    assert "smtp_port = 1025" in odoorc2

    # An explicit value equal to the default is still explicit: it wins over the service.
    assert lab.ow("config", "set", "odoo.db_port", "5432", cwd=ws).exit_code == 0
    odoorc3 = (ws / "odoorc").read_text()
    assert "db_port = 5432" in odoorc3
    assert "smtp_port = 1025" in odoorc3


def test_before_run_warns_without_blocking_when_engine_missing(monkeypatch, capsys):
    monkeypatch.setattr(containers, "detect_engine", lambda: None)
    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={})

    assert postgres.ow_before_run(ws, (ws,)) is None
    assert mailsink.ow_before_run(ws, (ws,)) is None
    err = capsys.readouterr().err
    assert "postgres: docker/podman unavailable" in err
    assert "mailsink: docker/podman unavailable" in err


def test_stopped_postgres_container_recreated_on_fallback_port_when_5432_is_busy(monkeypatch):
    """When stopped `ow-postgres` is bound to busy 5432, it is recreated on 5433 preserving its volume."""
    stopped_ports: dict[str, dict[int, int]] = {"ow-postgres": {5432: 5432}}
    running_map: dict[str, dict[int, int]] = {}
    calls: list[list[str]] = []

    monkeypatch.setattr(containers, "detect_engine", lambda: "podman")
    containers.engine_ready.cache_clear()
    monkeypatch.setattr(containers, "engine_ready", lambda engine: True)
    monkeypatch.setattr(containers, "wait_for_tcp", lambda host, port, timeout=15.0: True)
    monkeypatch.setattr(containers, "wait_for_exec", lambda engine, name, cmd, timeout=30.0: True)
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": port != 5432)

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        cmd = argv[1:]
        if cmd[:2] == ["network", "inspect"]:
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if cmd[0] == "inspect":
            name = cmd[1]
            if name in running_map:
                ports = {
                    f"{c}/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(h)}]
                    for c, h in running_map[name].items()
                }
                payload = [{"State": {"Running": True}, "NetworkSettings": {"Ports": ports}}]
                return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(payload), stderr="")
            if name in stopped_ports:
                bindings = {
                    f"{c}/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(h)}]
                    for c, h in stopped_ports[name].items()
                }
                payload = [
                    {
                        "State": {"Running": False},
                        "NetworkSettings": {"Ports": {}},
                        "HostConfig": {"PortBindings": bindings},
                    }
                ]
                return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(payload), stderr="")
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="No such object")
        if cmd[0] == "rm":
            stopped_ports.pop(cmd[1], None)
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if cmd[0] == "run":
            name = cmd[cmd.index("--name") + 1]
            ports: dict[int, int] = {}
            for i, tok in enumerate(cmd):
                if tok == "-p" and i + 1 < len(cmd):
                    parts = cmd[i + 1].split(":")
                    ports[int(parts[-1])] = int(parts[-2])
            running_map[name] = ports
            return subprocess.CompletedProcess(argv, 0, stdout="cid\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(containers.subprocess, "run", fake_run)
    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={"postgres.pgweb": False})

    notes = postgres.ow_before_run(ws, (ws,))
    assert notes == ["postgres: localhost:5433"]
    assert ["podman", "rm", "ow-postgres"] in calls
    assert running_map["ow-postgres"] == {5432: 5433}
    pg_run = next(c for c in calls if c[:2] == ["podman", "run"] and "ow-postgres" in c)
    assert "ow-postgres-data:/var/lib/postgresql/data" in pg_run
    assert "0.0.0.0:5433:5432" in pg_run


def test_running_postgres_container_recreated_when_bind_address_changes(monkeypatch):
    """When running `ow-postgres` is bound to 127.0.0.1, switching to 0.0.0.0 stops, removes, and recreates it."""
    calls, running = make_fake_engine(monkeypatch,
    running={"ow-postgres": {5432: 5433}},
    running_ips={"ow-postgres": {5432: "127.0.0.1"}},)
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": port != 5432)

    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={"postgres.pgweb": False})
    notes = postgres.ow_before_run(ws, (ws,))
    assert notes == ["postgres: localhost:5433"]
    assert ["docker", "stop", "ow-postgres"] in calls
    assert ["docker", "rm", "ow-postgres"] in calls
    pg_run = next(c for c in calls if c[:2] == ["docker", "run"] and "ow-postgres" in c)
    assert "0.0.0.0:5433:5432" in pg_run
    assert "ow-postgres-data:/var/lib/postgresql/data" in pg_run
    assert running["ow-postgres"] == {5432: 5433}


def _state_file() -> Path:
    return paths.state_dir() / "postgres-admin-password"


def _state_password() -> str:
    return _state_file().read_text(encoding="utf-8").strip()


def _spy_env_files(monkeypatch) -> dict[str, tuple[int, str, Path]]:
    """Record, per container name, the mode and content of the `--env-file` a `run` was given."""
    seen: dict[str, tuple[int, str, Path]] = {}
    inner = containers.subprocess.run

    def spy(argv, **kwargs):
        if "--env-file" in argv:
            path = Path(argv[argv.index("--env-file") + 1])
            seen[argv[argv.index("--name") + 1]] = (
                stat.S_IMODE(path.stat().st_mode),
                path.read_text(encoding="utf-8"),
                path,
            )
        return inner(argv, **kwargs)

    monkeypatch.setattr(containers.subprocess, "run", spy)
    return seen


def test_new_postgres_container_gets_random_superuser_password_from_state(monkeypatch):
    calls, _running = make_fake_engine(monkeypatch)
    env_files = _spy_env_files(monkeypatch)
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)
    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={"postgres.pgweb": False})

    postgres.ow_before_run(ws, (ws,))

    state_file = _state_file()
    secret = _state_password()
    assert len(secret) >= 32
    assert secret != "odoo"
    assert stat.S_IMODE(state_file.stat().st_mode) == 0o600
    # The secret reaches the container through a 0600 env file, never through the command line.
    pg_run = next(c for c in calls if c[:2] == ["docker", "run"] and "ow-postgres" in c)
    assert not any(secret in token for token in pg_run)
    assert "-e" not in pg_run
    mode, content, env_path = env_files["ow-postgres"]
    assert mode == 0o600
    assert f"POSTGRES_PASSWORD={secret}\n" in content
    assert "POSTGRES_USER=postgres\n" in content
    # ... and the file is gone once the container exists.
    assert not env_path.exists()
    # The password is generated once: a later start reuses it.
    postgres.ow_before_run(ws, (ws,))
    assert _state_password() == secret


def test_existing_postgres_container_gets_alter_role_with_state_password(monkeypatch):
    calls, _running = make_fake_engine(monkeypatch, running={"ow-postgres": {5432: 5432}})
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)
    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={"postgres.pgweb": False})

    postgres.ow_before_run(ws, (ws,))

    secret = _state_password()
    assert not any(c[:2] == ["docker", "run"] and "ow-postgres" in c for c in calls)
    alters = [
        c
        for c in calls
        if c[:3] == ["docker", "exec", "ow-postgres"]
        and c[c.index("-U") + 1] == "postgres"
        and c[-1] == f"ALTER ROLE \"postgres\" WITH PASSWORD '{secret}';"
    ]
    assert len(alters) == 1
    # The Odoo role keeps `postgres.password`.
    assert any("CREATE ROLE \"odoo\"" in c[-1] and "PASSWORD 'odoo'" in c[-1] for c in calls if "psql" in c)


def test_database_service_exposes_admin_credentials(monkeypatch):
    make_fake_engine(monkeypatch)
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)
    ws = Workspace(root=Path("/tmp/ws"), name="ws", repos=(), settings={"postgres.password": "role-pw"})

    svc = postgres.database_service(ws)

    assert svc is not None
    assert (svc.user, svc.password) == ("odoo", "role-pw")
    assert svc.admin_user == "postgres"
    assert svc.admin_password == _state_password()
    assert svc.admin_password != svc.password
    # Containers on ow-net reach the server by its name and its own port, whatever host port it publishes.
    assert svc.container == ContainerAddress(network="ow-net", host="ow-postgres", port=5432)


def test_detect_container_engine_names_the_engine_even_when_configured_with_a_path(monkeypatch, tmp_path):
    fake = tmp_path / "engines" / "podman"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setenv("OW_CONTAINER_ENGINE", str(fake))

    # The binary to invoke stays the configured one; the public name is `podman`.
    assert container_engine.detect_engine() == str(fake)
    assert container_engine.detect_container_engine() == "podman"

    monkeypatch.setenv("OW_CONTAINER_ENGINE", "not-installed-anywhere")
    assert container_engine.detect_engine() is None
    assert container_engine.detect_container_engine() is None


def test_plugin_api_and_the_service_plugins_take_the_engine_from_the_core():
    from ow import plugin_api

    assert plugin_api.detect_container_engine is container_engine.detect_container_engine
    assert containers.detect_engine is container_engine.detect_engine


def test_container_images_are_pinned_to_a_tag():
    assert postgres._DEFAULTS["postgres.pgweb_image"] == "sosedoff/pgweb:0.17.0"
    assert mailsink._DEFAULTS["mailsink.image"] == "axllent/mailpit:v1.34.0"
    assert ":" in postgres._DEFAULTS["postgres.image"]


def test_a_container_environment_value_with_a_line_break_is_refused(monkeypatch):
    import pytest

    make_fake_engine(monkeypatch)
    monkeypatch.setattr(containers, "inspect_container", lambda engine, name: None)

    with pytest.raises(RuntimeError, match="cannot be passed to a container"):
        containers.ensure_container("docker", "x", image="img", ports=(), env={"K": "a\nb"})


def test_postgres_offers_the_existing_socket_directories_to_the_sandbox_once(monkeypatch, tmp_path):
    real = tmp_path / "run" / "postgresql"
    real.mkdir(parents=True)
    alias = tmp_path / "var-run-postgresql"
    alias.symlink_to(real)
    absent = tmp_path / "absent"
    monkeypatch.setattr(postgres, "_SOCKET_DIRS", (real, alias, absent))

    mounts = postgres.ow_sandbox_mounts()

    assert mounts is not None
    assert mounts.ro_paths == (real,)
    assert mounts.rw_paths == ()

    monkeypatch.setattr(postgres, "_SOCKET_DIRS", (absent,))
    assert postgres.ow_sandbox_mounts() is None
