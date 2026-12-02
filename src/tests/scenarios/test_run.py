"""`ow run` scenarios: single TTY execution, multi-process runner, and WS:"ARGS"."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from ow.core.paths import venvs_dir
from tests.conftest import add_repo, init_stacks, init_workspace
from tests.lab import make_executable, make_fake_engine, read_jsonl


def _install_fake_venv_python(venv_dir: Path, log_path: Path) -> Path:
    py = venv_dir / "bin" / "python"
    py.parent.mkdir(parents=True, exist_ok=True)
    py.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "print('hello from fake odoo', os.environ.get('ODOO_RC'), flush=True)\n"
        f"with open({str(log_path)!r}, 'a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps({'odoo_rc': os.environ.get('ODOO_RC'), 'argv': sys.argv[1:]}) + '\\n')\n",
        encoding="utf-8",
    )
    make_executable(py)
    return py


def test_run_installs_requirements_once_for_real_venv_with_pyvenv_cfg(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = init_workspace(lab, "community", name="req-ws")
    venv_dir = venvs_dir() / "py3.12-18.0"
    (venv_dir / "bin").mkdir(parents=True, exist_ok=True)
    (venv_dir / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")

    pip_log = lab.root / "pip.jsonl"
    run_log = lab.root / "runs.jsonl"
    py = venv_dir / "bin" / "python"
    py.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "args = sys.argv[1:]\n"
        "if args[:2] == ['-m', 'pip']:\n"
        f"    with open({str(pip_log)!r}, 'a', encoding='utf-8') as f:\n"
        "        f.write(json.dumps(args) + '\\n')\n"
        "    sys.exit(0)\n"
        f"with open({str(run_log)!r}, 'a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps(args) + '\\n')\n",
        encoding="utf-8",
    )
    make_executable(py)

    r1 = lab.ow("run", "-fg", cwd=ws)
    assert r1.exit_code == 0, r1.stderr + r1.stdout
    assert (venv_dir / ".ow-requirements.sha256").is_file()
    pip_calls_1 = [json.loads(line) for line in pip_log.read_text().splitlines()]
    assert any(call[:3] == ["-m", "pip", "install"] for call in pip_calls_1)

    # Second run skips pip install because the requirements hash is stamped.
    r2 = lab.ow("run", "-fg", cwd=ws)
    assert r2.exit_code == 0, r2.stderr + r2.stdout
    pip_calls_2 = [json.loads(line) for line in pip_log.read_text().splitlines()]
    assert len(pip_calls_2) == len(pip_calls_1)


def test_run_inside_workspace_passes_args_and_odoorc(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = init_workspace(lab, "community", name="my-ws")
    log_path = lab.root / "runs.jsonl"
    _install_fake_venv_python(venvs_dir() / "py3.12-18.0", log_path)

    result = lab.ow("run", "--", "-i", "sale", "--stop-after-init", cwd=ws)

    assert result.exit_code == 0, result.stderr
    runs = read_jsonl(log_path)
    assert len(runs) == 1
    assert runs[0]["odoo_rc"] == str(ws / "odoorc")
    assert runs[0]["argv"] == [
        str(ws / "community" / "odoo-bin"),
        "-c",
        str(ws / "odoorc"),
        "-i",
        "sale",
        "--stop-after-init",
    ]


def test_run_refuses_a_spec_and_names_the_unknown_workspace(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    res = lab.ow("run", "enterprise#12345", cwd=lab.home)
    assert res.exit_code == 2
    assert res.stderr.splitlines() == ["error: unknown workspace or stack 'enterprise#12345'"]


def test_run_multi_stack_root_launches_all_runnable_stacks_and_skips_voip(lab):
    """`ow run` at a multi-stack workspace root runs all Odoo stacks in parallel and skips `voip`."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    add_repo(lab, "voip", {"master": {"README.md": "voip\n"}}, base="master")

    ws = lab.home / "review-stack"
    ws.mkdir(parents=True)
    init_stacks(lab, ws, {"odoo": ["community@18.0"], "iap": ["community@18.0"], "voip": ["voip"]})

    log_path = lab.root / "runs.jsonl"
    _install_fake_venv_python(venvs_dir() / "py3.12-18.0", log_path)

    res = lab.ow("run", "-fg", cwd=ws)
    assert res.exit_code == 0, res.stderr + res.stdout
    assert re.search(r"^voip\s+\(nothing to run\)$", res.stdout, re.MULTILINE)
    assert "[odoo] hello from fake odoo" in res.stdout
    assert "[iap] hello from fake odoo" in res.stdout

    runs = read_jsonl(log_path)
    assert len(runs) == 2
    rcs = {r["odoo_rc"] for r in runs}
    assert rcs == {str(ws / "odoo" / "odoorc"), str(ws / "iap" / "odoorc")}


def test_run_multi_stack_per_stack_colon_args(lab):
    """`ow run odoo:\"-d plop -i voip_hr\" iap:\"-i phone_service\"` forwards distinct args to each stack."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = lab.home / "per-args"
    ws.mkdir(parents=True)
    init_stacks(lab, ws, {"odoo": ["community@18.0"], "iap": ["community@18.0"]})

    log_path = lab.root / "runs.jsonl"
    _install_fake_venv_python(venvs_dir() / "py3.12-18.0", log_path)

    res = lab.ow("run", "-fg", 'odoo:-d plop -i voip_hr', 'iap:-i phone_service', cwd=ws)
    assert res.exit_code == 0, res.stderr + res.stdout

    runs = read_jsonl(log_path)
    by_rc = {r["odoo_rc"]: r["argv"] for r in runs}
    assert by_rc[str(ws / "odoo" / "odoorc")][-4:] == ["-d", "plop", "-i", "voip_hr"]
    assert by_rc[str(ws / "iap" / "odoorc")][-2:] == ["-i", "phone_service"]


def test_run_forwards_positional_subcommand_after_double_dash(lab):
    """`ow run -- shell` and `ow run -w ws -- shell` must forward `shell`, not treat it as TARGET."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = init_workspace(lab, "community", name="my-ws")
    log_path = lab.root / "runs.jsonl"
    _install_fake_venv_python(venvs_dir() / "py3.12-18.0", log_path)

    r1 = lab.ow("run", "--", "shell", "--no-http", cwd=ws)
    assert r1.exit_code == 0, r1.stderr

    r2 = lab.ow("run", "-w", "my-ws", "--", "shell", "--no-http", cwd=lab.home)
    assert r2.exit_code == 0, r2.stderr

    runs = read_jsonl(log_path)
    assert len(runs) == 2
    assert runs[0]["argv"][-2:] == ["shell", "--no-http"]
    assert runs[1]["argv"][-2:] == ["shell", "--no-http"]


def test_split_stack_args_cuts_the_arguments_at_the_first_colon():
    import pytest

    from ow.commands.run import _split_stack_args
    from ow.errors import UsageError

    assert _split_stack_args("odoo") == ("odoo", ())
    assert _split_stack_args("odoo:") == ("odoo", ())
    assert _split_stack_args("https://github.com/odoo/odoo/pull/1") == (
        "https://github.com/odoo/odoo/pull/1",
        (),
    )
    assert _split_stack_args('odoo:-d plop -i "a b"') == ("odoo", ("-d", "plop", "-i", "a b"))
    with pytest.raises(UsageError, match="missing workspace before ':'"):
        _split_stack_args(":-d x")
    with pytest.raises(UsageError, match="invalid arguments"):
        _split_stack_args('odoo:-d "x')


def test_run_multi_fail_fast_terminates_siblings_and_prints_summary(lab):
    import time

    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = lab.home / "ff-ws"
    ws.mkdir(parents=True)
    init_stacks(lab, ws, {"fast": ["community@18.0"], "slow": ["community@18.0"]})

    venv_py = venvs_dir() / "py3.12-18.0" / "bin" / "python"
    venv_py.parent.mkdir(parents=True, exist_ok=True)
    venv_py.write_text(
        f"#!{sys.executable}\n"
        "import sys, time\n"
        "if '--fail' in sys.argv:\n"
        "    print('failing fast', flush=True)\n"
        "    sys.exit(1)\n"
        "print('sleeping', flush=True)\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    make_executable(venv_py)

    t0 = time.monotonic()
    res = lab.ow("run", "-fg", "--fail-fast", "fast:--fail", "slow:--sleep", cwd=ws)
    elapsed = time.monotonic() - t0

    assert res.exit_code == 1
    assert elapsed < 10.0
    assert "# summary:" in res.stdout
    assert "fast: exit 1" in res.stdout


def test_run_has_no_tmp_option_any_more(lab):
    for option in ("--tmp", "--ephemeral"):
        res = lab.ow("run", option, "community@18.0", cwd=lab.home)
        assert res.exit_code == 2, option
        assert option in res.stderr, option


def test_run_reset_drops_database_and_filestore_via_postgres_container(lab, monkeypatch):
    from ow.plugins import _containers as containers

    calls, _running = make_fake_engine(monkeypatch, running={"ow-postgres": {5432: 5432}})
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)

    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = init_workspace(lab, "community", name="reset-ws")
    filestore = ws / ".odoo" / "filestore" / "reset-ws"
    filestore.mkdir(parents=True)
    (filestore / "stale.bin").write_bytes(b"old")

    log_path = lab.root / "runs.jsonl"
    _install_fake_venv_python(venvs_dir() / "py3.12-18.0", log_path)

    res = lab.ow("run", "-fg", "--reset", "-y", cwd=ws)
    assert res.exit_code == 0, res.stderr + res.stdout
    assert not filestore.exists()
    assert "# reset-ws: dropped database 'reset-ws' and filestore" in res.stdout
    assert any(
        c[:3] == ["docker", "exec", "ow-postgres"]
        and 'DROP DATABASE IF EXISTS "reset-ws" WITH (FORCE);' in c[-1]
        for c in calls
    )
    assert len(read_jsonl(log_path)) == 1


def test_run_reset_falls_back_to_host_psql_and_refuses_system_db(lab, monkeypatch):
    import os

    from ow.plugins import _containers as containers

    monkeypatch.setattr(containers, "detect_engine", lambda: None)

    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = init_workspace(lab, "community", name="host-reset")
    log_path = lab.root / "runs.jsonl"
    psql_log = lab.root / "psql.json"
    _install_fake_venv_python(venvs_dir() / "py3.12-18.0", log_path)

    bin_dir = Path(os.environ["PATH"].split(os.pathsep)[0])
    fake_psql = bin_dir / "psql"
    fake_psql.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"with open({str(psql_log)!r}, 'w', encoding='utf-8') as f:\n"
        "    json.dump({'argv': sys.argv[1:], 'pgpassword': os.environ.get('PGPASSWORD')}, f)\n",
        encoding="utf-8",
    )
    make_executable(fake_psql)

    res = lab.ow("run", "--reset", "-y", cwd=ws)
    assert res.exit_code == 0, res.stderr + res.stdout
    assert "# host-reset: dropped database 'host-reset'" in res.stdout
    psql_call = json.loads(psql_log.read_text(encoding="utf-8"))
    assert 'DROP DATABASE IF EXISTS "host-reset" WITH (FORCE);' in psql_call["argv"]
    assert psql_call["pgpassword"] == "odoo"

    # Safety guard: refusing to drop system DB `postgres`
    assert lab.ow("config", "set", "odoo.db_name", "postgres", cwd=ws).exit_code == 0
    refused = lab.ow("run", "--reset", "-y", cwd=ws)
    assert refused.exit_code == 2
    assert "refusing to drop database 'postgres'" in refused.stderr


def test_run_reset_without_terminal_and_without_yes_is_a_usage_error(lab, monkeypatch):
    from ow.plugins import _containers as containers

    calls, _running = make_fake_engine(monkeypatch, running={"ow-postgres": {5432: 5432}})
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)

    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = init_workspace(lab, "community", name="no-tty-reset")
    log_path = lab.root / "runs.jsonl"
    _install_fake_venv_python(venvs_dir() / "py3.12-18.0", log_path)

    res = lab.ow("run", "--reset", cwd=ws)

    assert res.exit_code == 2
    assert "re-run with -y" in res.stderr
    assert not any("DROP DATABASE" in c[-1] for c in calls)
    assert not log_path.exists()


def test_run_reset_shows_host_port_db_and_asks_before_dropping(lab, monkeypatch):
    from ow import term
    from ow.plugins import _containers as containers

    calls, _running = make_fake_engine(monkeypatch, running={"ow-postgres": {5432: 5432}})
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)
    monkeypatch.setattr(term, "interactive", lambda: True)

    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = init_workspace(lab, "community", name="ask-reset")
    log_path = lab.root / "runs.jsonl"
    _install_fake_venv_python(venvs_dir() / "py3.12-18.0", log_path)

    declined = lab.ow("run", "--reset", cwd=ws, input="n\n")
    assert declined.exit_code == 2
    assert "#   database odoo@localhost:5432/ask-reset" in declined.stdout
    assert "aborted" in declined.stderr
    assert not any("DROP DATABASE" in c[-1] for c in calls)
    assert not log_path.exists()

    accepted = lab.ow("run", "-fg", "--reset", cwd=ws, input="y\n")
    assert accepted.exit_code == 0, accepted.stderr + accepted.stdout
    assert any('DROP DATABASE IF EXISTS "ask-reset" WITH (FORCE);' in c[-1] for c in calls)
    assert len(read_jsonl(log_path)) == 1


def test_run_reset_multi_stack_only_resets_targeted_stack(lab, monkeypatch):
    from ow.plugins import _containers as containers

    calls, _running = make_fake_engine(monkeypatch, running={"ow-postgres": {5432: 5432}})
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)

    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    multi = lab.home / "multi-reset"
    multi.mkdir(parents=True)
    init_stacks(lab, multi, {"odoo": ["community@18.0"], "iap": ["community@18.0"]})

    for stack_name in ("odoo", "iap"):
        fs = multi / stack_name / ".odoo" / "filestore" / f"multi-reset-{stack_name}"
        fs.mkdir(parents=True)
        (fs / "a.bin").write_bytes(b"1")

    log_path = lab.root / "runs.jsonl"
    _install_fake_venv_python(venvs_dir() / "py3.12-18.0", log_path)

    res = lab.ow("run", "--reset", "-y", "odoo", cwd=multi)
    assert res.exit_code == 0, res.stderr + res.stdout
    assert not (multi / "odoo" / ".odoo" / "filestore" / "multi-reset-odoo").exists()
    assert (multi / "iap" / ".odoo" / "filestore" / "multi-reset-iap").exists()
    drop_sqls = [c[-1] for c in calls if c[:3] == ["docker", "exec", "ow-postgres"] and "DROP DATABASE" in c[-1]]
    assert any('"multi-reset-odoo"' in s for s in drop_sqls)
    assert not any('"multi-reset-iap"' in s for s in drop_sqls)


def test_run_refreshes_stale_generated_files_when_postgres_port_changes(lab, monkeypatch):
    """When ow-postgres moves from 5432 to 5433 after init, `ow run` refreshes odoorc before launching."""
    from ow.plugins import _containers as containers

    _calls, running = make_fake_engine(monkeypatch, running={"ow-postgres": {5432: 5432}})
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": True)

    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = init_workspace(lab, "community", name="port-shift")
    assert "db_port = 5432" in (ws / "odoorc").read_text()

    # Later, ow-postgres is running on fallback port 5433 instead of 5432.
    running["ow-postgres"] = {5432: 5433}
    monkeypatch.setattr(containers, "is_port_free", lambda port, host="127.0.0.1": port != 5432)

    log_path = lab.root / "runs.jsonl"
    _install_fake_venv_python(venvs_dir() / "py3.12-18.0", log_path)

    res = lab.ow("run", "-fg", cwd=ws)
    assert res.exit_code == 0, res.stderr + res.stdout
    assert "# refreshed odoorc" in res.stdout
    assert "db_port = 5433" in (ws / "odoorc").read_text()
    assert len(read_jsonl(log_path)) == 1

    # A second `ow run` with the same port does not rewrite or print `# refreshed`.
    res2 = lab.ow("run", "-fg", cwd=ws)
    assert res2.exit_code == 0, res2.stderr + res2.stdout
    assert "# refreshed" not in res2.stdout


def test_run_refuses_a_token_naming_no_indexed_workspace_whatever_it_looks_like(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    init_workspace(lab, "community", name="known")

    # Every token that names no indexed workspace or stack is refused, with or without a symbol in it.
    for token in ("enterprise#123", "https://github.com/odoo/odoo/pull/1", "nosuchworkspace", "a/b"):
        res = lab.ow("run", token, cwd=lab.home)
        assert res.exit_code == 2, token
        assert res.stderr.splitlines() == [f"error: unknown workspace or stack {token!r}"], token


def test_run_warns_when_another_odoo_workspace_uses_the_same_database(lab):
    """Issue #98: two Odoo workspaces on one database each see half of the attachments."""
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    add_repo(lab, "tools", {"main": {"README.md": "tools\n"}}, base="main")
    first = init_workspace(lab, "community", name="one")
    second = init_workspace(lab, "community", name="two")
    # Not an Odoo workspace: its `odoo.db_name` (`one`, from its name) runs no database.
    lab.ws("elsewhere").mkdir()
    assert lab.ow("init", "tools@main", cwd=lab.ws("elsewhere")).exit_code == 0
    (lab.ws("elsewhere") / ".ow" / "config.toml").write_text(
        (lab.ws("elsewhere") / ".ow" / "config.toml").read_text() + '\n[odoo]\ndb_name = "one"\n'
    )
    _install_fake_venv_python(venvs_dir() / "py3.12-18.0", lab.root / "runs.jsonl")

    alone = lab.ow("run", cwd=first)
    assert alone.exit_code == 0, alone.stderr + alone.stdout
    assert "also used by" not in alone.stderr

    assert lab.ow("config", "set", "odoo.db_name", "one", cwd=second).exit_code == 0
    shared = lab.ow("run", cwd=second)

    assert shared.exit_code == 0, shared.stderr + shared.stdout
    assert f"warning: odoo: database 'one' on localhost:5432 is also used by {first}" in shared.stderr
    assert "`ow config set odoo.db_name two`" in shared.stderr
    assert str(lab.ws("elsewhere")) not in shared.stderr


def _install_slow_python(venv_dir: Path, marker: Path) -> None:
    """A fake venv python that takes 0.6 s, then writes `marker`: it is done when ow returns only if ow waited."""
    py = venv_dir / "bin" / "python"
    py.parent.mkdir(parents=True, exist_ok=True)
    py.write_text(
        f"#!{sys.executable}\n"
        "import pathlib, time\n"
        "time.sleep(0.6)\n"
        f"pathlib.Path({str(marker)!r}).write_text('done')\n",
        encoding="utf-8",
    )
    make_executable(py)


def test_run_foreground_option_keeps_the_stack_attached_until_it_exits(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = init_workspace(lab, "community", name="fg-ws")
    marker = lab.root / "done"
    _install_slow_python(venvs_dir() / "py3.12-18.0", marker)

    res = lab.ow("run", "-fg", cwd=ws)

    assert res.exit_code == 0, res.stderr + res.stdout
    assert marker.read_text() == "done"
    assert "logs:" not in res.stdout
    assert not (ws / ".ow" / "run" / "fg-ws.json").exists()


def test_run_foreground_long_option_is_the_same_as_fg(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = init_workspace(lab, "community", name="fg-long")
    marker = lab.root / "done"
    _install_slow_python(venvs_dir() / "py3.12-18.0", marker)

    assert lab.ow("run", "--foreground", cwd=ws).exit_code == 0
    assert marker.read_text() == "done"


def test_run_stays_attached_for_odoo_subcommands_and_stop_after_init_without_the_flag(lab):
    add_repo(lab, "community", {"18.0": lab.odoo_files(series="18.0")})
    ws = init_workspace(lab, "community", name="one-shot")
    marker = lab.root / "done"
    _install_slow_python(venvs_dir() / "py3.12-18.0", marker)

    for args in (("shell",), ("db", "init"), ("--stop-after-init",), ("-i", "sale", "--stop-after-init")):
        marker.unlink(missing_ok=True)
        res = lab.ow("run", "--", *args, cwd=ws)
        assert res.exit_code == 0, (args, res.stderr + res.stdout)
        assert marker.read_text() == "done", args


