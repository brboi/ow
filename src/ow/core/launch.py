"""What `ow run` and `ow exec` hand to the processes they launch: the `run.*` settings and `OW_*` variables."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ow.core import config
from ow.core.container_engine import detect_engine
from ow.core.plugins import RunCommand, Setting, StackInfo
from ow.specs.services import DatabaseService, SmtpService

if TYPE_CHECKING:
    from pathlib import Path

    from ow.core.plugins import Plugins
    from ow.core.workspace import Workspace

_DEFAULT_STOP_TIMEOUT = 10

SETTINGS = (
    Setting(
        key="run.command",
        type=str,
        default=None,
        help="Shell command `ow run` starts in the stack directory instead of the plugin's runner; it must stay in the foreground",
    ),
    Setting(
        key="run.args",
        type=list,
        default=None,
        help="Arguments appended to the command `ow run` starts (any runner)",
    ),
    Setting(
        key="run.stop_timeout",
        type=int,
        default=_DEFAULT_STOP_TIMEOUT,
        help="Seconds `ow stop` waits after SIGTERM before SIGKILL",
    ),
    Setting(
        key="run.status",
        type=str,
        default=None,
        help="Shell command `ow status` runs in the stack directory while the stack runs: "
        "its lines `running|stopped<TAB>name<TAB>detail` list the stack's own services",
    ),
    Setting(
        key="run.enabled",
        type=bool,
        default=True,
        help="Whether `ow run` starts this stack; false for a stack that only provides code to others",
    ),
)


def configured_runner(ws: Workspace, args: tuple[str, ...]) -> RunCommand | None:
    """The `run.command` of `ws` as a command run from its root with `args` as `"$@"`, or None when unset."""
    command = ws.settings.get("run.command")
    if not isinstance(command, str) or not command.strip():
        return None
    return RunCommand(argv=("sh", "-c", f'{command} "$@"', "sh", *args), cwd=ws.root)


def enabled(ws: Workspace) -> bool:
    """Whether `ow run` may start `ws` (`run.enabled`, true unless set to false)."""
    return ws.settings.get("run.enabled") is not False


def run_args(ws: Workspace) -> tuple[str, ...]:
    """The `run.args` of `ws`, or none."""
    value = ws.settings.get("run.args")
    return tuple(value) if isinstance(value, list) else ()


def stop_timeout(ws: Workspace) -> float:
    """Seconds `ow stop` waits after SIGTERM; the default when `run.stop_timeout` is negative."""
    seconds = config.as_int(ws.settings.get("run.stop_timeout"))
    return float(_DEFAULT_STOP_TIMEOUT if seconds is None or seconds < 0 else seconds)


def ow_env(ws: Workspace, plugins: Plugins, *, root: Path | None = None) -> dict[str, str]:
    """The variables exported to every process ow launches for `ws`; one is set only when its value is known.

    `root` is the multi-stack root `ws` belongs to when it is a stack; `OW_ROOT` is `ws.root` otherwise.
    """
    answers = plugins.answers(ws)
    env = {"OW_WORKSPACE": ws.name, "OW_ROOT": str(ws.root if root is None else root)}
    if ws.is_stack:
        env["OW_STACK"] = ws.name
    if engine := detect_engine():
        env["OW_CONTAINER_ENGINE"] = engine
    db = next((a for a in answers("database_service") if isinstance(a, DatabaseService)), None)
    if db is not None:
        env.update(
            OW_DB_HOST=db.host, OW_DB_PORT=str(db.port), OW_DB_USER=db.user, OW_DB_PASSWORD=db.password
        )
        if db.admin_user:
            env["OW_DB_ADMIN_USER"] = db.admin_user
        if db.admin_password:
            env["OW_DB_ADMIN_PASSWORD"] = db.admin_password
        if db.container is not None:
            env.update(
                OW_DB_CONTAINER_NETWORK=db.container.network,
                OW_DB_CONTAINER_HOST=db.container.host,
                OW_DB_CONTAINER_PORT=str(db.container.port),
            )
    smtp = next((a for a in answers("smtp_service") if isinstance(a, SmtpService)), None)
    if smtp is not None:
        env.update(OW_SMTP_HOST=smtp.host, OW_SMTP_PORT=str(smtp.port))
    return env


def stack_url(ws: Workspace, plugins: Plugins) -> str | None:
    """`http://localhost:<port>` for the HTTP port a plugin's `ow_stack_info` announces for `ws`, or None."""
    for _plugin, answer in plugins.call("ow_stack_info", ws=ws):
        if isinstance(answer, StackInfo) and (port := answer.ports.get("http")) is not None:
            return f"http://localhost:{port}"
    return None


@dataclass(frozen=True)
class ServiceLine:
    """One line of a stack's `run.status`: a service and its state, or (`running` None) free text."""

    running: bool | None
    name: str
    detail: str = ""


def stack_services(ws: Workspace, plugins: Plugins, *, root: Path | None = None) -> list[ServiceLine]:
    """What the `run.status` command of `ws` says about its services; nothing when unset.

    The command runs from `ws.root` with the `ow_env` variables, and must answer quickly: ow waits for it.
    """
    command = ws.settings.get("run.status")
    if not isinstance(command, str) or not command.strip():
        return []
    proc = subprocess.run(
        ["sh", "-c", command],
        cwd=ws.root,
        env={**os.environ, **ow_env(ws, plugins, root=root)},
        capture_output=True,
        text=True,
        check=False,
    )
    lines: list[ServiceLine] = []
    for raw in proc.stdout.splitlines():
        state, tab, rest = raw.partition("\t")
        name, _, detail = rest.partition("\t")
        if tab and state in ("running", "stopped") and name:
            lines.append(ServiceLine(state == "running", name, detail))
        elif raw.strip():
            lines.append(ServiceLine(None, raw.strip()))
    if proc.returncode:
        cause = next(iter(proc.stderr.strip().splitlines()), "")
        lines.append(ServiceLine(None, f"run.status exited with {proc.returncode}" + (f": {cause}" if cause else "")))
    return lines
