"""`ow` top-level CLI behaviour: help, --version, exit codes, flags, completion."""

from __future__ import annotations

import re

import pytest

from ow import term
from ow.core.paths import global_config
from tests.conftest import workspace

REPO = "community"
BASE = "18.0"

COMMANDS = (
    "init", "add", "run", "sandbox", "status",
    "refresh", "files", "ls", "cd", "shell-init", "rm", "prune",
    "repo", "config", "rebase",
)
HELP_PAGES = (
    ("init",), ("add",), ("run",), ("stop",), ("logs",), ("exec",), ("sandbox",),
    ("status",), ("rebase",), ("refresh",), ("files",), ("ls",), ("cd",),
    ("shell-init",), ("rm",), ("prune",), ("repo",), ("repo", "add"), ("repo", "ls"),
    ("repo", "rm"), ("config",), ("config", "get"), ("config", "set"), ("config", "unset"),
)
REMOVED_COMMANDS = ("fetch", "switch", "pull", "retarget", "reset", "trust")


def test_bare_ow_prints_help_and_exits_zero(lab):
    result = lab.ow()

    assert result.exit_code == 0
    assert "Ready-to-code Odoo workspaces on git worktrees" in result.stdout
    for command in COMMANDS:
        assert re.search(rf"^  {re.escape(command)}\s", result.stdout, re.M), command
    for command in REMOVED_COMMANDS:
        assert not re.search(rf"^  {re.escape(command)}\s", result.stdout, re.M), command


def test_root_help_never_truncates_a_summary(lab):
    result = lab.ow("--help")

    assert result.exit_code == 0
    assert "Commands:" in result.stdout
    summaries = result.stdout.partition("Commands:")[2].splitlines()
    assert summaries
    # A truncated summary ends in an ellipsis (`...` from click, `…` from rich).
    # Typer's `[ARGS]...` lives in the usage line, above the listing, so it is not one.
    for line in summaries:
        assert not line.rstrip().endswith(("...", "…")), line


def test_workspace_and_only_metavars(lab):
    status_help = lab.ow("status", "--help").stdout
    assert "-w, --workspace WS" in status_help
    assert "--only REPO" in status_help


def test_rebase_takes_an_optional_positional_base_and_no_base_option(lab):
    help_text = lab.ow("rebase", "--help").stdout

    assert re.search(r"^Usage: \S+ rebase \[OPTIONS\] \[BASE\]$", help_text, re.M)
    assert "--base" not in help_text


@pytest.mark.parametrize(
    ("command", "synopsis"),
    [
        ("run", r"\[OPTIONS\] \[WS\]\.\.\. \[-- ARGS\.\.\.\]"),
        ("exec", r"\[OPTIONS\] \[WS\] \[-- COMMAND\.\.\.\]"),
        ("sandbox", r"\[OPTIONS\] \[WS\] \[-- COMMAND\.\.\.\]"),
    ],
)
def test_passthrough_commands_show_the_double_dash_in_their_usage(lab, command, synopsis):
    help_text = lab.ow(command, "--help").stdout

    assert re.search(rf"^Usage: \S+ {command} {synopsis}$", help_text, re.M)


def test_no_help_page_shows_a_type_tag_or_a_required_brace(lab):
    for argv in HELP_PAGES:
        help_text = lab.ow(*argv, "--help").stdout

        assert help_text.startswith("Usage:"), argv
        assert not re.search(r"<[^>\s]+>|\{\w+\}", help_text), argv


def test_a_usage_error_is_reported_as_an_ow_error(lab):
    result = lab.ow("status", "--nope")

    assert result.exit_code == 2
    assert result.stdout == ""
    assert re.search(r"^Usage: \S+ status \[OPTIONS\] \[SPEC\]$", result.stderr, re.M)
    assert re.search(r"^Try '\S+ status --help' for help\.$", result.stderr, re.M)
    assert "error: No such option: --nope" in result.stderr
    assert "Error:" not in result.stderr


def test_a_missing_argument_is_reported_as_an_ow_error(lab):
    result = lab.ow("rm")

    assert result.exit_code == 2
    assert re.search(r"^Usage: \S+ rm \[OPTIONS\] WS$", result.stderr, re.M)
    assert "error: Missing argument 'WS'." in result.stderr


def test_repo_with_no_arguments_prints_help_and_exits_zero(lab):
    result = lab.ow("repo")

    assert result.exit_code == 0
    assert "Register, list and remove repos" in result.stdout


def test_version_exits_zero(lab):
    result = lab.ow("--version")

    assert result.exit_code == 0
    assert result.stdout.startswith("ow ")
    assert result.stderr == ""


def test_unknown_command_exits_two(lab):
    result = lab.ow("nope")

    assert result.exit_code == 2
    assert "No such command 'nope'" in result.stderr


def test_only_with_an_unknown_repo_names_the_valid_ones(lab):
    root = workspace(lab)

    result = lab.ow("status", "--only", "bogus", cwd=root)

    assert result.exit_code == 2
    assert result.stdout == ""
    assert "bogus" in result.stderr
    assert REPO in result.stderr


def test_status_supports_only_option(lab):
    root = workspace(lab)

    result = lab.ow("status", "--only", REPO, cwd=root)

    assert result.exit_code == 0
    assert REPO in result.stdout


def test_cd_outside_a_workspace_exits_two_without_advising_a_missing_option(lab):
    result = lab.ow("cd", cwd=lab.home)

    assert result.exit_code == 2
    assert "error: not inside an ow workspace; pass a workspace name or path" in result.stderr
    assert "-w" not in result.stderr


def test_config_get_global_reads_the_global_layer_only(lab):
    root = workspace(lab)
    global_config().parent.mkdir(parents=True, exist_ok=True)
    global_config().write_text("[odoo]\nhttp_port = 8070\n")
    (root / ".ow" / "config.toml").write_text(
        f'[repos]\n{REPO} = "origin/{BASE}"\n\n[odoo]\nhttp_port = 9000\n'
    )

    global_read = lab.ow("config", "get", "--global", "odoo.http_port", cwd=root)
    assert global_read.exit_code == 0
    assert global_read.stdout == "8070\n"

    effective = lab.ow("config", "get", "odoo.http_port", cwd=root)
    assert effective.stdout == "9000\n"


def test_repo_names_complete_for_repo_add(lab):
    from typer.testing import CliRunner

    from ow.cli import build_app
    from ow.core.plugins import load_plugins

    workspace(lab)
    runner = CliRunner()
    app = build_app(load_plugins())
    env = {"_OW_COMPLETE": "complete_bash", "COMP_WORDS": "ow repo add ", "COMP_CWORD": "3"}

    result = runner.invoke(app, [], env=env, prog_name="ow")

    assert result.exit_code == 0
    assert REPO in result.stdout.split()


def test_repo_names_complete_for_rebase_only(lab):
    from typer.testing import CliRunner

    from ow.cli import build_app
    from ow.core.plugins import load_plugins

    workspace(lab)
    runner = CliRunner()
    app = build_app(load_plugins())
    env = {
        "_OW_COMPLETE": "complete_bash",
        "COMP_WORDS": "ow rebase --only ",
        "COMP_CWORD": "3",
    }

    result = runner.invoke(app, [], env=env, prog_name="ow")

    assert result.exit_code == 0
    assert REPO in result.stdout.split()


def test_out_prints_text_verbatim(capsys):
    term.out("a:fire:b\tc")

    assert capsys.readouterr().out == "a:fire:b\tc\n"


def test_keyboard_interrupt_exits_130(monkeypatch, capsys):
    import ow.__main__ as entry

    def interrupted() -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(entry, "load_plugins", interrupted)
    with pytest.raises(SystemExit) as exit_info:
        entry.main()

    assert exit_info.value.code == 130
    assert "interrupted" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["init", "add"])
def test_init_and_add_take_repeatable_config_options(lab, command):
    help_text = lab.ow(command, "--help").stdout

    assert "-c, --config KEY=VALUE" in help_text


def test_init_add_and_run_options_follow_one_stack_per_command(lab):
    init_help = lab.ow("init", "--help").stdout
    add_help = lab.ow("add", "--help").stdout
    run_help = lab.ow("run", "--help").stdout

    assert "--multi-stack" in init_help
    assert "--move-existing-to STACK" in init_help
    assert "-s, --stack STACK" in add_help
    assert "--as" not in init_help
    assert "--as" not in add_help
    assert "-y, --yes" not in add_help  # nothing in `ow add` asks for confirmation
    assert "--tmp" not in run_help
    assert "--ephemeral" not in run_help
