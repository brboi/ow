"""`ow config` scenarios: listing, get, set and unset through the real CLI.

The workspace is built here with plain git, `write_workspace` and the index —
never with `ow init` — so these scenarios stand alone.
"""

from __future__ import annotations

import fcntl
import threading
import tomllib
from pathlib import Path

import pytest
import tomli_w

from ow.core.config import _atomic_write_toml, update_global
from ow.core.paths import global_config, repos_dir
from ow.core.plugins import Setting
from tests.conftest import workspace

REPO = "community"
BASE = "18.0"

# The bare listing of a workspace whose only repo is not an Odoo core: every
# value is the built-in default, and `odoo.db_name` takes the workspace's name.
LISTING = [
    "python.version = (unset) (default) # Python version of the workspace virtualenv (e.g. '3.11', '3.12'); defaults to the newest the checkout supports",
    "python.shared_venv = true (default) # Share Python virtualenvs by version and series under $XDG_DATA_HOME/ow/venvs",
    "run.command = (unset) (default) # Shell command `ow run` starts in the stack directory instead of the plugin's runner; it must stay in the foreground",
    "run.args = (unset) (default) # Arguments appended to the command `ow run` starts (any runner)",
    "run.stop_timeout = 10 (default) # Seconds `ow stop` waits after SIGTERM before SIGKILL",
    "run.status = (unset) (default) # Shell command `ow status` runs in the stack directory while the stack runs: "
    "its lines `running|stopped<TAB>name<TAB>detail` list the stack's own services",
    "run.enabled = true (default) # Whether `ow run` starts this stack; false for a stack that only provides code to others",
    "mise.enabled = true (default) # Enable or disable the mise plugin",
    "odoo.enabled = true (default) # Enable or disable the odoo plugin",
    "odoo.http_port = 8069 (default) # HTTP port for Odoo",
    "odoo.gevent_port = 8072 (default) # Gevent/longpolling port for Odoo",
    'odoo.db_name = "voip" (default) # Database name (defaults to the workspace name, <workspace>-<stack> for a stack)',
    'odoo.db_host = "localhost" (default) # Database host',
    "odoo.db_port = 5432 (default) # Database port",
    'odoo.db_user = "odoo" (default) # Database user',
    'odoo.db_password = "odoo" (default) # Database password',
    'odoo.admin_passwd = "Password" (default) # Odoo admin password',
    'odoo.smtp_server = "localhost" (default) # SMTP server',
    "odoo.smtp_port = 25 (default) # SMTP port",
    'odoo.debug_args = ["--dev=all"] (default) # Arguments of the editor "Run Instance With Debug" launch',
    'odoo.debug_test_args = ["--test-tags=voip"] (default) # Arguments of the editor "Debug Tests" launch',
    'odoo.default_repos = ["community", "enterprise"] (default) # Default repos expanded by `@<base>` specs in `ow init` / `ow add`',
    "postgres.enabled = true (default) # Enable or disable the postgres plugin",
    'postgres.image = "pgvector/pgvector:pg17" (default) # PostgreSQL container image (PG 17 + pgvector, compatible with Odoo 18/19/20.0)',
    "postgres.port = 0 (default) # Host port for PostgreSQL (0 = auto: 5432 if free, else 5433)",
    'postgres.bind_address = "0.0.0.0" (default) # Host address to bind PostgreSQL on. The default 0.0.0.0 exposes the server to the whole LAN (needed by containers that reach it through the host, via host.docker.internal; containers on the ow-net network reach it as ow-postgres:5432 without it. The `postgres` superuser password is random, but the Odoo role uses postgres.password); use 127.0.0.1 for loopback only',
    'postgres.user = "odoo" (default) # PostgreSQL role name for Odoo (NOSUPERUSER CREATEDB)',
    'postgres.password = "odoo" (default) # PostgreSQL role password for the Odoo role (not the superuser, whose password is random)',
    "postgres.pgweb = true (default) # Run pgweb alongside PostgreSQL",
    'postgres.pgweb_image = "sosedoff/pgweb:0.17.0" (default) # pgweb container image',
    "postgres.pgweb_port = 8081 (default) # Host port for pgweb",
    "mailsink.enabled = true (default) # Enable or disable the mailsink plugin",
    'mailsink.image = "axllent/mailpit:v1.34.0" (default) # Mailpit container image',
    "mailsink.smtp_port = 1025 (default) # Host SMTP port for mailsink",
    "mailsink.web_port = 8025 (default) # Host Web UI port for mailsink",
    "github.enabled = true (default) # Enable or disable the github plugin",
    'github.default_org = "odoo" (default) # Default GitHub org for short PR specs (e.g. enterprise#12345)',
    "github.cache_ttl = 120 (default) # Cache TTL in seconds for GitHub PR status lookups",
    "runbot.enabled = true (default) # Enable or disable the runbot plugin",
    'runbot.url = "https://runbot.odoo.com" (default) # Base URL of the Odoo Runbot instance',
    "runbot.cache_ttl = 120 (default) # Cache TTL in seconds for Runbot API lookups",
    "vscode.enabled = true (default) # Enable or disable the vscode plugin",
    "zed.enabled = true (default) # Enable or disable the zed plugin",
    "local.enabled = true (default) # Enable or disable the local plugin",
    "sandbox.enabled = true (default) # Enable or disable the sandbox plugin",
    "sandbox.profile = (unset) (default) # Default harness profile for `ow sandbox` (auto, claude, opencode, codex, pi, omp, none)",
    "sandbox.ro_paths = [] (default) # Extra host paths mounted read-only inside `ow sandbox`",
    "sandbox.rw_paths = [] (default) # Extra host paths mounted read-write inside `ow sandbox`",
    "sandbox.pass_env = [] (default) # Extra host environment variable names forwarded into `ow sandbox`",
]

# The same listing outside a workspace: no workspace, so no callable default
# has anything to resolve against and every one of them is unset.
LISTING_OUTSIDE = [
    "python.version = (unset) (default) # Python version of the workspace virtualenv (e.g. '3.11', '3.12'); defaults to the newest the checkout supports",
    "python.shared_venv = true (default) # Share Python virtualenvs by version and series under $XDG_DATA_HOME/ow/venvs",
    "run.command = (unset) (default) # Shell command `ow run` starts in the stack directory instead of the plugin's runner; it must stay in the foreground",
    "run.args = (unset) (default) # Arguments appended to the command `ow run` starts (any runner)",
    "run.stop_timeout = 10 (default) # Seconds `ow stop` waits after SIGTERM before SIGKILL",
    "run.status = (unset) (default) # Shell command `ow status` runs in the stack directory while the stack runs: "
    "its lines `running|stopped<TAB>name<TAB>detail` list the stack's own services",
    "run.enabled = true (default) # Whether `ow run` starts this stack; false for a stack that only provides code to others",
    "mise.enabled = true (default) # Enable or disable the mise plugin",
    "odoo.enabled = true (default) # Enable or disable the odoo plugin",
    "odoo.http_port = 8069 (default) # HTTP port for Odoo",
    "odoo.gevent_port = 8072 (default) # Gevent/longpolling port for Odoo",
    "odoo.db_name = (unset) (default) # Database name (defaults to the workspace name, <workspace>-<stack> for a stack)",
    'odoo.db_host = "localhost" (default) # Database host',
    "odoo.db_port = 5432 (default) # Database port",
    'odoo.db_user = "odoo" (default) # Database user',
    'odoo.db_password = "odoo" (default) # Database password',
    'odoo.admin_passwd = "Password" (default) # Odoo admin password',
    'odoo.smtp_server = "localhost" (default) # SMTP server',
    "odoo.smtp_port = 25 (default) # SMTP port",
    'odoo.debug_args = (unset) (default) # Arguments of the editor "Run Instance With Debug" launch',
    'odoo.debug_test_args = (unset) (default) # Arguments of the editor "Debug Tests" launch',
    'odoo.default_repos = ["community", "enterprise"] (default) # Default repos expanded by `@<base>` specs in `ow init` / `ow add`',
    "postgres.enabled = true (default) # Enable or disable the postgres plugin",
    'postgres.image = "pgvector/pgvector:pg17" (default) # PostgreSQL container image (PG 17 + pgvector, compatible with Odoo 18/19/20.0)',
    "postgres.port = 0 (default) # Host port for PostgreSQL (0 = auto: 5432 if free, else 5433)",
    'postgres.bind_address = "0.0.0.0" (default) # Host address to bind PostgreSQL on. The default 0.0.0.0 exposes the server to the whole LAN (needed by containers that reach it through the host, via host.docker.internal; containers on the ow-net network reach it as ow-postgres:5432 without it. The `postgres` superuser password is random, but the Odoo role uses postgres.password); use 127.0.0.1 for loopback only',
    'postgres.user = "odoo" (default) # PostgreSQL role name for Odoo (NOSUPERUSER CREATEDB)',
    'postgres.password = "odoo" (default) # PostgreSQL role password for the Odoo role (not the superuser, whose password is random)',
    "postgres.pgweb = true (default) # Run pgweb alongside PostgreSQL",
    'postgres.pgweb_image = "sosedoff/pgweb:0.17.0" (default) # pgweb container image',
    "postgres.pgweb_port = 8081 (default) # Host port for pgweb",
    "mailsink.enabled = true (default) # Enable or disable the mailsink plugin",
    'mailsink.image = "axllent/mailpit:v1.34.0" (default) # Mailpit container image',
    "mailsink.smtp_port = 1025 (default) # Host SMTP port for mailsink",
    "mailsink.web_port = 8025 (default) # Host Web UI port for mailsink",
    "github.enabled = true (default) # Enable or disable the github plugin",
    'github.default_org = "odoo" (default) # Default GitHub org for short PR specs (e.g. enterprise#12345)',
    "github.cache_ttl = 120 (default) # Cache TTL in seconds for GitHub PR status lookups",
    "runbot.enabled = true (default) # Enable or disable the runbot plugin",
    'runbot.url = "https://runbot.odoo.com" (default) # Base URL of the Odoo Runbot instance',
    "runbot.cache_ttl = 120 (default) # Cache TTL in seconds for Runbot API lookups",
    "vscode.enabled = true (default) # Enable or disable the vscode plugin",
    "zed.enabled = true (default) # Enable or disable the zed plugin",
    "local.enabled = true (default) # Enable or disable the local plugin",
    "sandbox.enabled = true (default) # Enable or disable the sandbox plugin",
    "sandbox.profile = (unset) (default) # Default harness profile for `ow sandbox` (auto, claude, opencode, codex, pi, omp, none)",
    "sandbox.ro_paths = [] (default) # Extra host paths mounted read-only inside `ow sandbox`",
    "sandbox.rw_paths = [] (default) # Extra host paths mounted read-write inside `ow sandbox`",
    "sandbox.pass_env = [] (default) # Extra host environment variable names forwarded into `ow sandbox`",
]


def test_config_rejects_unsetting_workspace_task(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})

    bad_unset = lab.ow("config", "unset", "stacks.foo", cwd=root)
    assert bad_unset.exit_code == 2
    assert "stacks" in bad_unset.stderr.lower()


def test_config_lists_keys_inside_and_outside_a_workspace(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})

    inside = lab.ow("config", cwd=root)
    assert inside.exit_code == 0
    assert inside.stdout.splitlines() == LISTING

    outside = lab.ow("config", cwd=lab.home)
    assert outside.exit_code == 0
    assert outside.stdout.splitlines() == LISTING_OUTSIDE


def test_config_get_value_and_unknown_key(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})

    got = lab.ow("config", "get", "odoo.http_port", cwd=root)
    assert got.exit_code == 0
    assert got.stdout == "8069\n"
    assert got.stderr == ""

    # An unset value prints nothing, and that is not an error.
    unset = lab.ow("config", "get", "python.version", cwd=root)
    assert unset.exit_code == 0
    assert unset.stdout == ""

    unknown = lab.ow("config", "get", "odoo.http_prt", cwd=root)
    assert unknown.exit_code == 2
    assert unknown.stdout == ""
    assert (
        "error: unknown setting 'odoo.http_prt'; did you mean 'odoo.http_port'?"
        in unknown.stderr
    )


def test_config_set_workspace_key_refreshes(lab):
    root = workspace(lab, branches={BASE: lab.odoo_files(with_demo=False)})
    config_path = root / ".ow" / "config.toml"

    result = lab.ow("config", "set", "odoo.debug_args", "--", "--dev=all", cwd=root)
    assert result.exit_code == 0
    assert "wrote odoorc" in result.stdout.splitlines()

    written = tomllib.loads(config_path.read_text())
    assert written["odoo"]["debug_args"] == ["--dev=all"]
    assert written["repos"] == {REPO: f"origin/{BASE}"}

    # The automatic refresh used the new value: the editor launches dropped the
    # `--without-demo=all` that the pre-19 default had put there.
    launch = (root / ".vscode" / "launch.json").read_text()
    assert '"--dev=all"' in launch
    assert "--without-demo=all" not in launch
    assert (root / "odoorc").exists()

    # The listing now names the workspace layer as the value's origin.
    listing = lab.ow("config", cwd=root)
    assert (
        'odoo.debug_args = ["--dev=all"] (workspace) # Arguments of the editor "Run Instance With Debug" launch'
        in listing.stdout.splitlines()
    )

    # A type error is a usage error and writes nothing.
    before = config_path.read_bytes()
    bad = lab.ow("config", "set", "odoo.http_port", "notanint", cwd=root)
    assert bad.exit_code == 2
    assert "error: expected an integer for odoo.http_port, got 'notanint'" in bad.stderr
    assert config_path.read_bytes() == before

    # An unknown key is rejected with the closest declared one.
    typo = lab.ow("config", "set", "odoo.http_prt", "8070", cwd=root)
    assert typo.exit_code == 2
    assert "error: unknown setting 'odoo.http_prt'; did you mean 'odoo.http_port'?" in typo.stderr


def test_config_set_needs_a_workspace_without_global(lab):
    result = lab.ow("config", "set", "odoo.http_port", "8070", cwd=lab.home)
    assert result.exit_code == 2
    assert "error: not inside an ow workspace; pass --global or use -w" in result.stderr

    unset = lab.ow("config", "unset", "odoo.http_port", cwd=lab.home)
    assert unset.exit_code == 2
    assert "error: not inside an ow workspace; pass --global or use -w" in unset.stderr


def test_config_set_global_refreshes_the_current_workspace(lab):
    root = workspace(lab, branches={BASE: lab.odoo_files()})

    result = lab.ow("config", "set", "--global", "python.version", "3.12", cwd=root)
    assert result.exit_code == 0
    assert tomllib.loads(global_config().read_text()) == {"python": {"version": "3.12"}}

    # The resolved workspace is refreshed even for a global write.
    fragment = root / "mise" / "conf.d" / "00-ow.toml"
    assert tomllib.loads(fragment.read_text())["tools"]["python"] == "3.12"

    listing = lab.ow("config", cwd=root)
    assert listing.stdout.splitlines()[0] == (
        "python.version = \"3.12\" (global) # Python version of the workspace virtualenv "
        "(e.g. '3.11', '3.12'); defaults to the newest the checkout supports"
    )

    # `--global` shows the global layer alone: built-in defaults still fill the
    # keys it does not set, exactly as they do outside a workspace.
    expected = list(LISTING_OUTSIDE)
    expected[0] = listing.stdout.splitlines()[0]
    global_listing = lab.ow("config", "--global", cwd=root)
    assert global_listing.stdout.splitlines() == expected


def test_config_unset_global_key(lab):
    root = workspace(lab, branches={BASE: lab.odoo_files()})
    assert lab.ow("config", "set", "--global", "python.version", "3.12", cwd=root).exit_code == 0

    result = lab.ow("config", "unset", "--global", "python.version", cwd=root)
    assert result.exit_code == 0
    assert "python" not in global_config().read_text()

    # Nothing is left to remove, so the second run is a no-op.
    again = lab.ow("config", "unset", "--global", "python.version", cwd=root)
    assert again.exit_code == 0
    assert again.stdout == ""
    assert again.stderr == ""


def test_config_unset_an_unknown_key(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})
    config_path = root / ".ow" / "config.toml"
    config_path.write_text(config_path.read_text() + "[theme]\ndark = true\n")

    result = lab.ow("config", "unset", "theme.dark", cwd=root)
    assert result.exit_code == 0
    assert result.stderr == ""
    assert tomllib.loads(config_path.read_text()) == {"repos": {REPO: f"origin/{BASE}"}}


def test_config_unset_unknown_global_key_removes_only_that_key(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})
    global_config().parent.mkdir(parents=True, exist_ok=True)
    global_config().write_text("[nosuchplugin]\nenabled = true\n")

    result = lab.ow("config", "unset", "--global", "nosuchplugin.enabled", cwd=root)
    assert result.exit_code == 0
    assert result.stderr == ""
    assert tomllib.loads(global_config().read_text()) == {}

    # The other unknown keys of the file are kept: only `unset` removes a key.
    global_config().write_text("[nosuchplugin]\nenabled = true\n\n[future]\nx = 1\n")
    result = lab.ow("config", "unset", "--global", "nosuchplugin.enabled", cwd=root)
    assert result.exit_code == 0
    assert "nosuchplugin.enabled" not in result.stderr
    assert "dropped" not in result.stderr
    assert tomllib.loads(global_config().read_text()) == {"future": {"x": 1}}


def test_config_set_global_outside_a_workspace_keeps_a_plugin_table_that_is_not_loaded(lab):
    global_config().parent.mkdir(parents=True, exist_ok=True)
    global_config().write_text('[hello]\ngreeting = "hi"\n')

    result = lab.ow("config", "set", "--global", "odoo.http_port", "8070", cwd=lab.home)

    assert result.exit_code == 0, result.stderr
    assert "dropped" not in result.stderr
    assert tomllib.loads(global_config().read_text()) == {
        "hello": {"greeting": "hi"},
        "odoo": {"http_port": 8070},
    }


def test_config_set_in_a_workspace_keeps_unknown_keys(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})
    config_path = root / ".ow" / "config.toml"
    config_path.write_text(config_path.read_text() + '[hello]\ngreeting = "hi"\n')

    assert lab.ow("config", "set", "odoo.http_port", "8071", cwd=root).exit_code == 0

    written = tomllib.loads(config_path.read_text())
    assert written["hello"] == {"greeting": "hi"}
    assert written["odoo"] == {"http_port": 8071}
    assert written["repos"] == {REPO: f"origin/{BASE}"}


def test_a_config_in_the_old_format_gets_one_warning_not_one_per_key(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})
    config_path = root / ".ow" / "config.toml"
    config_path.write_text(
        'version = 2\ntemplates = ["x"]\nfoo = 1\n\n'
        "[vars]\nhttp_port = 8070\n\n"
        f'[repos]\n{REPO} = "{BASE}..{BASE}-x"\n'
    )

    result = lab.ow("status", cwd=root)

    warnings = [line for line in result.stderr.splitlines() if line.startswith("warning:")]
    migrate = [w for w in warnings if "ow init" in w]
    assert len(migrate) == 1
    assert ".ow/config.toml uses the ow 2.x/3.0.0a1 format; run `ow init` to migrate it" in migrate[0]
    # A key that is genuinely unknown keeps its own note.
    assert "unknown setting foo in .ow/config.toml; remove it with `ow config unset foo`" in result.stderr
    for legacy in ("version", "templates", "vars.http_port"):
        assert f"unknown setting {legacy}" not in result.stderr
    assert f"ignoring {REPO}" not in result.stderr


def test_config_lists_unknown_keys_marked_as_such(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})
    global_config().parent.mkdir(parents=True, exist_ok=True)
    global_config().write_text('[hello]\ngreeting = "hi"\n')
    config_path = root / ".ow" / "config.toml"
    config_path.write_text(config_path.read_text() + "[theme]\ndark = true\n")

    inside = lab.ow("config", cwd=root)
    assert inside.exit_code == 0
    tail = inside.stdout.splitlines()[len(LISTING):]
    assert tail == [
        'hello.greeting = "hi" (global) # unknown (plugin not loaded?)',
        "theme.dark = true (workspace) # unknown (plugin not loaded?)",
    ]

    only_global = lab.ow("config", "--global", cwd=root)
    assert only_global.stdout.splitlines()[len(LISTING_OUTSIDE):] == [
        'hello.greeting = "hi" (global) # unknown (plugin not loaded?)',
    ]


def test_config_refuses_the_renamed_mise_python_keys_naming_the_new_ones(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})
    global_config().parent.mkdir(parents=True, exist_ok=True)
    global_config().write_text('[mise]\npython = "3.12"\n')

    result = lab.ow("config", cwd=root)
    assert result.exit_code == 2
    assert "mise.python was renamed to python.version" in result.stderr

    global_config().write_text("[mise]\nshared_venv = false\n")
    result = lab.ow("config", cwd=root)
    assert result.exit_code == 2
    assert "mise.shared_venv was renamed to python.shared_venv" in result.stderr

    global_config().unlink()
    config_path = root / ".ow" / "config.toml"
    config_path.write_text(config_path.read_text() + '[mise]\npython = "3.12"\n')
    result = lab.ow("config", cwd=root)
    assert result.exit_code == 2
    assert "mise.python was renamed to python.version" in result.stderr


def test_config_set_of_a_renamed_key_names_the_new_one(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})

    result = lab.ow("config", "set", "mise.python", "3.12", cwd=root)

    assert result.exit_code == 2
    assert "mise.python was renamed to python.version" in result.stderr
    assert lab.ow("config", cwd=root).stdout.count("mise.python") == 0


def test_config_workspace_overrides_global(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})
    assert lab.ow("config", "set", "--global", "odoo.http_port", "8070", cwd=root).exit_code == 0
    assert lab.ow("config", "set", "odoo.http_port", "8071", cwd=root).exit_code == 0

    # The workspace layer wins over the global one, and the listing names it.
    assert lab.ow("config", "get", "odoo.http_port", cwd=root).stdout == "8071\n"
    listing = lab.ow("config", cwd=root)
    assert "odoo.http_port = 8071 (workspace) # HTTP port for Odoo" in listing.stdout.splitlines()

    # `--global` reads the global layer alone: the workspace value is invisible.
    assert lab.ow("config", "get", "--global", "odoo.http_port", cwd=root).stdout == "8070\n"
    # A key the global file does not set prints nothing there, default or not.
    assert lab.ow("config", "get", "--global", "odoo.db_port", cwd=root).stdout == ""


def test_config_get_prints_a_string_raw(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})
    result = lab.ow("config", "get", "odoo.db_host", cwd=root)
    assert result.exit_code == 0
    assert result.stdout == "localhost\n"


def test_config_set_parses_bools_and_empty_lists(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})
    config_path = root / ".ow" / "config.toml"

    assert lab.ow("config", "set", "vscode.enabled", "false", cwd=root).exit_code == 0
    assert lab.ow("config", "set", "odoo.debug_args", cwd=root).exit_code == 0

    written = tomllib.loads(config_path.read_text())
    assert written["vscode"]["enabled"] is False
    assert written["odoo"]["debug_args"] == []

    # A bool and a list keep a parseable spelling.
    assert lab.ow("config", "get", "vscode.enabled", cwd=root).stdout == "false\n"
    assert lab.ow("config", "get", "odoo.debug_args", cwd=root).stdout == "[]\n"

    bad = lab.ow("config", "set", "vscode.enabled", "1", cwd=root)
    assert bad.exit_code == 2
    assert "error: expected 'true' or 'false' for vscode.enabled, got '1'" in bad.stderr


def test_config_set_drops_a_wrong_type_key(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})
    config_path = root / ".ow" / "config.toml"
    config_path.write_text(config_path.read_text() + '[odoo]\nhttp_port = "not-an-int"\n')

    result = lab.ow("config", "set", "python.version", "3.12", cwd=root)
    assert result.exit_code == 0
    assert 'warning: dropped odoo.http_port = "not-an-int"' in result.stderr
    assert "http_port" not in tomllib.loads(config_path.read_text()).get("odoo", {})


def test_config_set_drops_a_rejected_repo_base(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})
    config_path = root / ".ow" / "config.toml"
    config_path.write_text(config_path.read_text().replace(f"origin/{BASE}", "not a base"))

    result = lab.ow("config", "set", "python.version", "3.12", cwd=root)
    assert result.exit_code == 0
    assert f'warning: dropped repos.{REPO} = "not a base"' in result.stderr
    assert "repos" not in tomllib.loads(config_path.read_text())


def test_config_unset_repos_is_refused(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})
    config_path = root / ".ow" / "config.toml"

    result = lab.ow("config", "unset", f"repos.{REPO}", cwd=root)
    assert result.exit_code == 2
    assert (
        "error: `[repos]` is not a setting; remove a repo with `ow repo rm <name>`"
        in result.stderr
    )
    assert tomllib.loads(config_path.read_text()) == {"repos": {REPO: f"origin/{BASE}"}}


def test_config_file_that_is_not_utf8_is_a_usage_error(lab):
    root = workspace(lab, branches={BASE: {"README.md": "hi\n"}})
    config_path = root / ".ow" / "config.toml"
    config_path.write_bytes(b'[mise]\npython = "\xff"\n')

    result = lab.ow("config", cwd=root)
    assert result.exit_code == 2
    assert f"error: cannot read {config_path}" in result.stderr


def test_config_write_waits_for_the_lock(tmp_path):
    path = tmp_path / "config.toml"
    declared = {"python.version": Setting(key="python.version", type=str, default=None, help="")}
    written = threading.Event()

    def writer() -> None:
        update_global(path, lambda current: current | {"python.version": "3.12"}, declared=declared)
        written.set()

    with open(tmp_path / ".config.toml.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        thread = threading.Thread(target=writer)
        thread.start()
        # The writer needs the same sidecar lock, so it cannot have written yet.
        assert not written.wait(0.5)
        assert not path.exists()
    thread.join(5)
    assert written.is_set()
    assert tomllib.loads(path.read_text()) == {"python": {"version": "3.12"}}


def test_atomic_write_removes_its_temp_file_on_interrupt(tmp_path, monkeypatch):
    target = tmp_path / "cfg"
    target.mkdir()

    def interrupted(data, handle):
        raise KeyboardInterrupt

    monkeypatch.setattr(tomli_w, "dump", interrupted)
    with pytest.raises(KeyboardInterrupt):
        _atomic_write_toml(target / "config.toml", {"mise": {"python": "3.12"}})
    assert list(target.iterdir()) == []


def test_paths_ignore_a_relative_xdg_value(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative")
    monkeypatch.setenv("XDG_DATA_HOME", "~/unexpanded")
    assert global_config() == Path.home() / ".config" / "ow" / "config.toml"
    assert repos_dir() == Path.home() / ".local" / "share" / "ow" / "repos"

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    assert global_config() == tmp_path / "cfg" / "ow" / "config.toml"
