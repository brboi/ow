"""`ow stop` — stop detached workspaces/stacks and/or global shared services."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ow import term
from ow.commands._runtime import Target, enclosing_multi, open_target, plugin_running, run_command, scoped_answer
from ow.core import index, launch, runtime, stacks
from ow.core.plugins import RunCommand
from ow.core.workspace import resolve_target_root
from ow.errors import PluginError, UsageError

if TYPE_CHECKING:
    from ow.core.plugins import Plugins
    from ow.core.workspace import Workspace


@dataclass(frozen=True)
class Running:
    """Another indexed workspace with stacks running, and what it takes to stop it."""

    name: str
    stacks: tuple[str, ...]
    target: Target

    def __str__(self) -> str:
        return f"{self.name} ({', '.join(self.stacks)})"


def workspace_root(root: Path) -> Path:
    """The indexed root a workspace, stack or multi-stack root belongs to."""
    return (stacks.parent_multi_workspace(root) or root).resolve()


def running_elsewhere(plugins: Plugins, *, exclude: Collection[Path]) -> list[Running]:
    """The indexed workspaces, other than `exclude`, with a stack running; opened silently."""
    found: list[Running] = []
    for root in index.read():
        if not root.is_dir() or root.resolve() in exclude:
            continue
        kind = "multi" if stacks.detect_multi_workspace(root) is not None else "workspace"
        try:
            target = open_target(root, kind, plugins, quiet=True)
        except Exception:
            continue
        names = tuple(
            ws.name
            for ws in target.workspaces
            if runtime.running_for_workspace(ws) is not None or plugin_running(ws, target.plugins, report=False)
        )
        if names:
            name = target.multi.name if target.multi is not None else target.workspace.name
            found.append(Running(name, names, target))
    return found


def stop_running(others: Sequence[Running]) -> int:
    """Stop the other workspaces `running_elsewhere` found; the first failing exit code."""
    exit_code = 0
    for other in others:
        if other.target.multi is not None:
            _stopped, rc = _stop_multi(other.target.multi, other.target.plugins, quiet_if_idle=True)
        else:
            _stopped, rc = _stop_workspace(other.target.workspace, other.target.plugins, quiet_if_idle=True)
        exit_code = exit_code or rc
    return exit_code


def describe(others: Sequence[Running]) -> str:
    """`porting (odoo, voip) is running` / `a (x) and b (y) are running`."""
    names = [str(other) for other in others]
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" and {names[-1]}"
    return f"{listed} {'is' if len(names) == 1 else 'are'} running"


def _stop_global_services(plugins: Plugins) -> int:
    """Invoke `ow_stop_services` across enabled plugins."""
    stopped_any = False
    for plugin_name, result in plugins.call("ow_stop_services", ws=None, errors="collect"):
        if isinstance(result, PluginError):
            term.warn(f"{plugin_name}: {result.cause}")
        elif isinstance(result, list):
            for line in result:
                if isinstance(line, str) and line:
                    term.out(f"# {line}")
                    stopped_any = True
    if not stopped_any:
        term.out("# services: none running")
    return 0


def _apply_stop_answer(answer: object) -> tuple[bool, int]:
    """Carry out what a plugin's `ow_stop` returned: run its command, or print its lines."""
    if isinstance(answer, RunCommand):
        rc = run_command(answer)
        return True, rc
    if isinstance(answer, list):
        printed = False
        for line in answer:
            if isinstance(line, str) and line:
                term.out(f"# {line}")
                printed = True
        return printed, 0
    return False, 0


def plugin_stop(
    plugins: Plugins,
    ws: Workspace | None,
    multi: stacks.MultiWorkspace | None,
    *,
    quiet_if_idle: bool = False,
) -> tuple[bool, int]:
    """Run `ow_stop` for one scope; returns `(stopped something, exit code)`.

    With `ws` set the scope is that workspace or stack (`multi` its multi-stack root, None for a
    mono-stack workspace). With `ws` None it is the multi-stack root `multi`: a plugin's
    whole-root answer when there is one, else each stack's. With `quiet_if_idle`, a workspace no
    plugin reports running is left alone.
    """
    if ws is not None:
        if quiet_if_idle and not plugin_running(ws, plugins):
            return False, 0
        hit = scoped_answer(plugins, "ow_stop", ws, multi)
        return _apply_stop_answer(hit[1]) if hit is not None else (False, 0)

    assert multi is not None
    if not quiet_if_idle or any(plugin_running(stack, plugins) for stack in multi.stacks):
        hit = scoped_answer(plugins, "ow_stop", None, multi)
        if hit is not None:
            return _apply_stop_answer(hit[1])
    stopped = False
    exit_code = 0
    for stack in multi.stacks:
        stack_stopped, rc = plugin_stop(plugins, stack, multi, quiet_if_idle=quiet_if_idle)
        stopped = stopped or stack_stopped
        if rc != 0 and exit_code == 0:
            exit_code = rc
    return stopped, exit_code


def _stop_workspace(
    ws: Workspace, plugins: Plugins, *, quiet_if_idle: bool = False
) -> tuple[bool, int]:
    """Stop detached processes and plugin-managed services for a single workspace or stack."""
    stopped = False

    proc = runtime.running_for_workspace(ws)
    if proc is not None:
        if runtime.stop_process(runtime.runtime_root(ws), proc, timeout=launch.stop_timeout(ws)):
            term.out(f"# stopped {ws.name} (pid {proc.pid})")
            stopped = True

    plugin_stopped, exit_code = plugin_stop(
        plugins, ws, enclosing_multi(ws, plugins), quiet_if_idle=quiet_if_idle
    )
    stopped = stopped or plugin_stopped

    if not stopped and not quiet_if_idle:
        term.out(f"# {ws.name}: not running")
    return stopped, exit_code


def _stop_multi(
    multi: stacks.MultiWorkspace, plugins: Plugins, *, quiet_if_idle: bool = False
) -> tuple[bool, int]:
    """Stop detached processes and plugin-managed services for a multi-stack workspace."""
    stopped = False

    stacks_by_name = {stack.name: stack for stack in multi.stacks}
    for proc in runtime.list_running(multi.root):
        timeout = launch.stop_timeout(stacks_by_name.get(proc.label, multi.stacks[0]))
        if runtime.stop_process(multi.root, proc, timeout=timeout):
            term.out(f"# stopped {multi.name}/{proc.label} (pid {proc.pid})")
            stopped = True

    plugin_stopped, exit_code = plugin_stop(plugins, None, multi, quiet_if_idle=quiet_if_idle)
    stopped = stopped or plugin_stopped

    if not stopped and not quiet_if_idle:
        term.out(f"# {multi.name}: not running")
    return stopped, exit_code


def run(
    plugins: Plugins,
    *,
    ws_names: Sequence[str] = (),
    services: bool = False,
    all_workspaces: bool = False,
    yes: bool = False,
    cwd: Path | None = None,
) -> int:
    """Stop one or more running workspaces/stacks, global services (`--services`), or everything (`--all`).

    When none of the named targets was running, other indexed workspaces that are get offered
    for stopping: asked on a terminal, stopped with `yes`, else listed.
    """
    if all_workspaces and ws_names:
        raise UsageError("cannot combine --all with WS or -w/--workspace")

    if all_workspaces:
        exit_code = 0
        stopped_any = False
        for root in index.read():
            if not root.is_dir():
                continue
            kind = "multi" if stacks.detect_multi_workspace(root) is not None else "workspace"
            try:
                target = open_target(root, kind, plugins, quiet=True)
            except Exception:
                continue
            if target.multi is not None:
                did_stop, rc = _stop_multi(target.multi, target.plugins, quiet_if_idle=True)
            else:
                did_stop, rc = _stop_workspace(target.workspace, target.plugins, quiet_if_idle=True)
            stopped_any = stopped_any or did_stop
            if rc != 0 and exit_code == 0:
                exit_code = rc
        if not stopped_any:
            term.out("# workspaces: none running")
        svc_rc = _stop_global_services(plugins)
        return exit_code or svc_rc

    if services and not ws_names:
        return _stop_global_services(plugins)

    base_cwd = (cwd or Path.cwd()).resolve()
    raw_names: list[str | None] = list(ws_names) or [None]
    exit_code = 0
    stopped_any = False
    roots: set[Path] = set()

    for raw in raw_names:
        root, kind = resolve_target_root(raw, cwd=base_cwd)
        roots.add(workspace_root(root))
        target = open_target(root, kind, plugins)
        if target.multi is not None:
            stopped, rc = _stop_multi(target.multi, target.plugins, quiet_if_idle=False)
        else:
            stopped, rc = _stop_workspace(target.workspace, target.plugins, quiet_if_idle=False)
        stopped_any = stopped_any or stopped
        if rc != 0 and exit_code == 0:
            exit_code = rc

    if not stopped_any and (others := running_elsewhere(plugins, exclude=roots)):
        if yes or (term.interactive() and term.confirm(f"{describe(others)}. Stop {pronoun(others)}?", default=True)):
            exit_code = exit_code or stop_running(others)
        elif not term.interactive():
            names = " ".join(other.name for other in others)
            term.out(f"# {describe(others)}; stop {pronoun(others)} with `ow stop {names}`")

    if services:
        svc_rc = _stop_global_services(plugins)
        if svc_rc != 0 and exit_code == 0:
            exit_code = svc_rc

    return exit_code


def pronoun(others: Sequence[Running]) -> str:
    return "it" if len(others) == 1 else "them"
