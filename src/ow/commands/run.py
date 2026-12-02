"""`ow run` — start a workspace or the stacks of a multi-stack workspace, in the background or attached."""

from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from ow import term
from ow.commands import stop
from ow.commands._runtime import (
    EXIT_INTERRUPTED,
    enclosing_multi,
    exit_status,
    open_target,
    plugin_running,
    run_command,
    running_probe,
    scoped_answer,
)
from ow.commands._shared import prepare_services, print_service_lines
from ow.commands._workspace import stack_info
from ow.commands.logs import entries_for
from ow.commands.stop import plugin_stop
from ow.core import git, launch, refresh, runtime, stacks
from ow.core.plugins import RunCommand
from ow.core.workspace import resolve_target_root
from ow.errors import OwError, UsageError

if TYPE_CHECKING:
    from ow.core.plugins import Plugins
    from ow.core.workspace import Workspace

_ANSI_COLORS = ("\033[36m", "\033[33m", "\033[35m", "\033[32m", "\033[34m")
_ANSI_RESET = "\033[0m"


def _split_stack_args(raw: str) -> tuple[str, tuple[str, ...]]:
    """Split `WS:"ARGS"` at its first `:` (not a `://`) into the workspace or stack and its shell-split arguments."""
    parts = re.split(r":(?!//)", raw, maxsplit=1)
    name = parts[0].strip()
    if len(parts) == 1:
        return name, ()
    if not name:
        raise UsageError(f"missing workspace before ':' in {raw!r}")
    try:
        return name, tuple(shlex.split(parts[1]))
    except ValueError as exc:
        raise UsageError(f"invalid arguments in {raw!r}: {exc}") from exc


def _find_runner(
    ws: Workspace | None,
    plugins: Plugins,
    args: tuple[str, ...],
    multi: stacks.MultiWorkspace | None,
) -> RunCommand | None:
    """The command of the first enabled plugin answering `ow_runner` for that scope, or None.

    `ws` None asks for the whole multi-stack root `multi`; otherwise `ws` is one workspace or stack
    and `multi` its multi-stack root (None for a mono-stack workspace).
    """
    hit = scoped_answer(plugins, "ow_runner", ws, multi, args=args)
    return hit[1] if hit is not None and isinstance(hit[1], RunCommand) else None


def _stack_command(
    ws: Workspace,
    plugins: Plugins,
    args: tuple[str, ...],
    multi: stacks.MultiWorkspace | None,
    *,
    env: bool = False,
) -> RunCommand | None:
    """What `ow run` starts for `ws`: its `run.command`, else its plugins' runner, given `run.args` then `args`.

    With `env`, the `OW_*` variables of `launch.ow_env` go under the command's own `env`.
    """
    full = launch.run_args(ws) + args
    cmd = launch.configured_runner(ws, full) or _find_runner(ws, plugins, full, multi)
    if cmd is not None and env:
        exported = launch.ow_env(ws, plugins, root=multi.root if multi is not None else None)
        cmd = replace(cmd, env={**exported, **cmd.env})
    return cmd


@dataclass(frozen=True)
class _Unit:
    """One thing `ow run` starts: a workspace or stack (`ws`), or a multi-stack root as a whole (`ws` None).

    `multi` is the multi-stack root its hooks get (None for a mono-stack workspace), `args` the
    arguments of this invocation and `cmd` the command to run, once resolved.
    """

    label: str
    ws: Workspace | None
    multi: stacks.MultiWorkspace | None
    args: tuple[str, ...]
    cmd: RunCommand | None = None

    @property
    def workspaces(self) -> tuple[Workspace, ...]:
        if self.ws is not None:
            return (self.ws,)
        assert self.multi is not None
        return tuple(self.multi.stacks)

    @property
    def root(self) -> Path:
        """The directory holding the `.ow/` its detached process is tracked in."""
        if self.ws is not None:
            return runtime.runtime_root(self.ws)
        assert self.multi is not None
        return self.multi.root

    @property
    def process_label(self) -> str:
        """The name its pid and log files carry."""
        if self.ws is not None:
            return self.ws.name
        assert self.multi is not None
        return self.multi.name

    @property
    def stop_timeout(self) -> float:
        return launch.stop_timeout(self.workspaces[0])


def _unit_command(unit: _Unit, plugins: Plugins, *, env: bool = False) -> RunCommand | None:
    if unit.ws is None:
        return _find_runner(None, plugins, unit.args, unit.multi)
    return _stack_command(unit.ws, plugins, unit.args, unit.multi, env=env)


@dataclass(frozen=True)
class _Running:
    """The detached processes and plugin-reported services a unit already has."""

    procs: tuple[runtime.RunningProcess, ...] = ()
    services: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.procs or self.services)

    def describe(self) -> str:
        return ", ".join((*(f"pid {proc.pid}" for proc in self.procs), *self.services))


def _running(unit: _Unit, plugins: Plugins) -> _Running:
    if unit.ws is not None:
        proc = runtime.running_for_workspace(unit.ws)
        return _Running((proc,) if proc is not None else (), tuple(plugin_running(unit.ws, plugins)))
    assert unit.multi is not None
    services = [item for stack in unit.multi.stacks for item in plugin_running(stack, plugins)]
    return _Running(tuple(runtime.list_running(unit.multi.root)), tuple(services))


def _stop(unit: _Unit, plugins: Plugins, running: _Running) -> None:
    """Stop what `running` describes: the detached processes, then what the plugins run."""
    for proc in running.procs:
        runtime.stop_process(unit.root, proc, timeout=unit.stop_timeout)
    if running.services:
        _stopped, rc = plugin_stop(plugins, unit.ws, unit.multi)
        if rc != 0:
            raise UsageError(f"{unit.label} failed to stop (exit {rc})")


@dataclass(frozen=True)
class _Entry:
    """What `ow run` does with one unit: nothing to run (`idle`), never run (`off`, `run.enabled` false),
    already running (`keep`) or `launch`.

    A launch is `attached` to the terminal or detached, and stops `running` first when it restarts a unit.
    """

    unit: _Unit
    action: Literal["idle", "off", "keep", "launch"]
    attached: bool = False
    running: _Running | None = None


def _plan(unit: _Unit, plugins: Plugins, *, foreground: bool, reset: bool) -> _Entry:
    """Decide what to do with `unit`.

    A one-shot command (`RunCommand.foreground`) runs attached beside a running stack. Otherwise a
    running stack is left alone, restarted when this run brings arguments or `--reset`, and refused
    when `-fg` would have to follow it.
    """
    if unit.ws is not None and not launch.enabled(unit.ws):
        return _Entry(unit, "off")
    cmd = _unit_command(unit, plugins)
    if cmd is None:
        return _Entry(unit, "idle")
    unit = replace(unit, cmd=cmd)
    attached = foreground or cmd.foreground
    running = _running(unit, plugins)
    if not running:
        return _Entry(unit, "launch", attached)
    if cmd.foreground and not reset:
        return _Entry(unit, "launch", True)
    if reset or unit.args:
        return _Entry(unit, "launch", attached, running)
    if foreground:
        raise UsageError(f"{unit.label} is running in the background; follow it with `ow logs -f`")
    return _Entry(unit, "keep", running=running)


def _signal_group(proc: subprocess.Popen[str], sig: signal.Signals) -> None:
    try:
        os.killpg(proc.pid, sig)
    except OSError:
        try:
            proc.send_signal(sig)
        except OSError:
            pass


def _terminate_all(
    procs: Sequence[tuple[str, subprocess.Popen[str]]],
    signals: Sequence[signal.Signals] = (signal.SIGINT, signal.SIGTERM),
) -> None:
    """Terminate all live child process groups: each of `signals` with 2 s grace, then SIGKILL."""
    for sig in signals:
        alive = [p for _label, p in procs if p.poll() is None]
        if not alive:
            return
        for proc in alive:
            _signal_group(proc, sig)
        for proc in alive:
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
    for _label, proc in procs:
        if proc.poll() is None:
            _signal_group(proc, signal.SIGKILL)
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass


def _interrupt_all(procs: Sequence[tuple[str, subprocess.Popen[str]]]) -> None:
    """Ctrl+C: SIGINT every child group and wait for them; one more Ctrl+C terminates them."""
    for _label, proc in procs:
        _signal_group(proc, signal.SIGINT)
    term.warn("interrupted; waiting for the processes to exit (Ctrl+C again to terminate them)")
    try:
        for _label, proc in procs:
            proc.wait()
    except KeyboardInterrupt:
        _terminate_all(procs, (signal.SIGTERM,))


def _run_multi(
    entries: Sequence[tuple[str, str | None, RunCommand]], *, fail_fast: bool = False
) -> int:
    """Run multiple stack commands in parallel with `[label]` prefixed logs."""
    use_color = sys.stdout.isatty()
    write_lock = threading.Lock()
    done_cond = threading.Condition()
    procs: list[tuple[str, subprocess.Popen[str]]] = []
    stream_threads: list[threading.Thread] = []
    wait_threads: list[threading.Thread] = []
    results: dict[str, int] = {}

    def _stream(prefix: str, pipe) -> None:
        try:
            for line in pipe:
                with write_lock:
                    sys.stdout.write(f"{prefix}{line}")
                    sys.stdout.flush()
        finally:
            try:
                pipe.close()
            except OSError:
                pass

    def _wait_proc(label: str, proc: subprocess.Popen[str]) -> None:
        rc = exit_status(proc.wait())
        with done_cond:
            results[label] = rc
            done_cond.notify_all()

    interrupted = False
    try:
        for idx, (label, stack_note, cmd) in enumerate(entries):
            note = f" ({stack_note})" if stack_note else ""
            term.out(f"# starting {label}{note}")
            env = dict(os.environ)
            env.update(cmd.env)
            try:
                proc = subprocess.Popen(
                    cmd.argv,
                    cwd=cmd.cwd,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                    start_new_session=True,
                )
            except OSError as exc:
                _terminate_all(procs)
                raise UsageError(f"failed to execute {cmd.argv[0]!r} for {label}: {exc}") from exc

            color = _ANSI_COLORS[idx % len(_ANSI_COLORS)] if use_color else ""
            reset = _ANSI_RESET if use_color else ""
            prefix = f"{color}[{label}]{reset} "
            procs.append((label, proc))
            assert proc.stdout is not None
            st = threading.Thread(target=_stream, args=(prefix, proc.stdout), daemon=True)
            st.start()
            stream_threads.append(st)
            wt = threading.Thread(target=_wait_proc, args=(label, proc), daemon=True)
            wt.start()
            wait_threads.append(wt)

        terminated_fast = False
        with done_cond:
            while len(results) < len(procs):
                if fail_fast and not terminated_fast and any(rc != 0 for rc in results.values()):
                    terminated_fast = True
                    _terminate_all(procs)
                done_cond.wait(timeout=0.5)
    except KeyboardInterrupt:
        interrupted = True
        _interrupt_all(procs)
    finally:
        for t in stream_threads:
            t.join(timeout=2.0)
        for wt in wait_threads:
            wt.join(timeout=2.0)

    if interrupted:
        return 130

    exit_code = 0
    for label, _proc in procs:
        rc = results.get(label, 1)
        if rc != 0:
            term.warn(f"{label} exited with code {rc}")
            if exit_code == 0:
                exit_code = rc
    if exit_code != 0:
        summary = ", ".join(f"{label}: exit {results.get(label, 1)}" for label, _p in procs)
        term.out(f"# summary: {summary}")
    return exit_code


def _confirm_reset(workspaces: Sequence[Workspace], plugins: Plugins, *, yes: bool) -> None:
    """Print what `--reset` will drop, as plugins preview it, and ask; no TTY and no `-y` refuses.

    A plugin that implements `ow_reset_run` but no `ow_reset_preview` is listed as `<plugin>: local
    state`, so the user is still asked. Nothing to drop (no plugin resets anything) means nothing
    to confirm. A preview that raises aborts the run (`ow_reset_preview` propagates) instead of
    asking without the full list.
    """
    lines: list[str] = []
    for ws in workspaces:
        for _name, answer in plugins.call("ow_reset_preview", ws=ws, answers=plugins.answers(ws)):
            if isinstance(answer, list):
                lines.extend(item for item in answer if isinstance(item, str) and item)
        previewing = set(plugins.implementers("ow_reset_preview", ws))
        for name in plugins.implementers("ow_reset_run", ws):
            line = f"{name}: local state"
            if name not in previewing and line not in lines:
                lines.append(line)
    if not lines:
        return
    term.out("# --reset will drop:")
    for line in lines:
        term.out(f"#   {line}")
    if yes:
        return
    if not term.interactive():
        raise UsageError("no terminal to confirm --reset; re-run with -y")
    if not term.confirm("Drop it?"):
        raise UsageError("aborted")


def _reset_workspaces(workspaces: Sequence[Workspace], plugins: Plugins) -> None:
    """Invoke `ow_reset_run` for each workspace to reset runtime state (e.g. DB + filestore)."""
    for ws in workspaces:
        results = plugins.call("ow_reset_run", ws=ws, answers=plugins.answers(ws))
        for _plugin_name, result in results:
            if isinstance(result, list):
                for line in result:
                    if isinstance(line, str) and line:
                        term.out(f"# {line}")


def _refresh_before_run(
    workspaces: Sequence[Workspace],
    plugins: Plugins,
    *,
    multi: stacks.MultiWorkspace | None = None,
) -> None:
    """Sync managed files after `prepare_services` if dynamic service values (e.g. Postgres port) changed."""
    for ws in workspaces:
        eff_multi = multi if multi is not None else refresh._enclosing_multi(ws, plugins)
        try:
            written = refresh.sync_if_stale(ws, plugins, multi=eff_multi)
        except OwError as exc:
            term.warn(f"{ws.name}: refresh before run skipped: {exc}")
            continue
        if written:
            prefix = f"{ws.name}/" if ws.is_stack else ""
            paths = ", ".join(f"{prefix}{p.as_posix()}" for p in written)
            term.out(f"# refreshed {paths}")


def _run_workspaces(
    items: Sequence[tuple[str, Workspace, tuple[str, ...]]],
    plugins: Plugins,
    *,
    fail_fast: bool = False,
    reset: bool = False,
    yes: bool = False,
    foreground: bool = False,
    multi: stacks.MultiWorkspace | None = None,
) -> int:
    """Run one workspace or several stacks: `multi` is the multi-stack root being run, else each stack's own."""
    units = [
        _Unit(label, ws, multi if multi is not None else enclosing_multi(ws, plugins), args)
        for label, ws, args in items
    ]
    return _launch(units, plugins, fail_fast=fail_fast, reset=reset, yes=yes, foreground=foreground)


def _launch(
    units: Sequence[_Unit],
    plugins: Plugins,
    *,
    fail_fast: bool,
    reset: bool,
    yes: bool,
    foreground: bool,
) -> int:
    """Start the units (detached ones under a launch lock), then run the attached ones on the terminal."""
    with runtime.launch_lock(unit.root for unit in units):
        attached = _start(units, plugins, reset=reset, yes=yes, foreground=foreground)
    return _run_attached(attached, plugins, fail_fast=fail_fast) if attached else 0


def _start(
    units: Sequence[_Unit], plugins: Plugins, *, reset: bool, yes: bool, foreground: bool
) -> list[_Unit]:
    """Plan every unit, restart those that must, prepare services, start the detached ones and report.

    Returns the units left to run attached.
    """
    entries = [_plan(unit, plugins, foreground=foreground, reset=reset) for unit in units]
    if all(entry.action in ("idle", "off") for entry in entries):
        if len(units) == 1 and entries[0].action == "off":
            raise UsageError(
                f"{units[0].label}: run.enabled is false; `ow config set run.enabled true` there to run it"
            )
        if len(units) == 1:
            raise UsageError(
                f"no runner available for workspace {units[0].label!r}; ensure a runnable plugin (e.g. odoo) is enabled"
            )
        raise UsageError(f"no runnable stacks among: {', '.join(unit.label for unit in units)}")

    launching = [entry for entry in entries if entry.action == "launch"]
    services: list[str] = []
    ready: list[_Entry] = []
    if launching:
        workspaces = [ws for entry in launching for ws in entry.unit.workspaces]
        if reset:
            _confirm_reset(workspaces, plugins, yes=yes)
        for entry in launching:
            if entry.running:
                term.out(f"# {entry.unit.label}: restarting (was {entry.running.describe()})")
                _stop(entry.unit, plugins, entry.running)
        services = prepare_services(workspaces, plugins)
        for entry in launching:
            _refresh_before_run(entry.unit.workspaces, plugins, multi=entry.unit.multi)
        # Resolved again now that services and generated files are in place.
        for entry in launching:
            cmd = _unit_command(entry.unit, plugins, env=True)
            if cmd is None:
                raise UsageError(f"no runner available for {entry.unit.label!r}")
            ready.append(replace(entry, unit=replace(entry.unit, cmd=cmd)))
        if reset:
            _reset_workspaces(workspaces, plugins)

    outcome = _start_detached([entry.unit for entry in ready if not entry.attached])
    _report(entries, outcome, services, plugins)
    return [entry.unit for entry in ready if entry.attached]


def _start_detached(units: Sequence[_Unit]) -> dict[str, str]:
    """Start each unit in the background; `{label: what the report says}`. One failing stops those already started."""
    outcome: dict[str, str] = {}
    started: list[tuple[Path, runtime.RunningProcess, float]] = []
    try:
        for unit in units:
            cmd = unit.cmd
            assert cmd is not None
            if cmd.self_detaching:
                rc = run_command(cmd)
                if rc != 0:
                    raise UsageError(f"{unit.label} failed to start (exit {rc})")
                outcome[unit.label] = "started"
                continue
            proc = runtime.start_detached(unit.root, unit.process_label, cmd.argv, cwd=cmd.cwd, env=cmd.env)
            started.append((unit.root, proc, unit.stop_timeout))
            outcome[unit.label] = f"logs: {_display_log(proc.log_path)}"
    except Exception:
        for root, proc, timeout in reversed(started):
            runtime.stop_process(root, proc, timeout=timeout)
        raise
    return outcome


def _display_log(path: Path) -> str:
    """`path` relative to the current directory when it is inside it, else as git shows paths."""
    try:
        return shlex.quote(path.resolve().relative_to(Path.cwd().resolve()).as_posix())
    except (ValueError, OSError):
        return git.display_path(path)


_SERVICE_LINE = re.compile(r"^([\w.-]+): (\S+)(?: \((.*)\))?$")


def _report(entries: Sequence[_Entry], outcome: Mapping[str, str], services: Sequence[str], plugins: Plugins) -> None:
    """Print one aligned row per unit that is not attached, then the services' rows; the services alone as `# ` lines.

    A service line is `<service>: <address> (<extra>)`; one that is not shaped so stays a `# ` line.
    """
    rows: list[tuple[str, str, str]] = []
    for entry in entries:
        unit = entry.unit
        if entry.action == "idle":
            rows.append((unit.label, "(nothing to run)", ""))
            continue
        if entry.action == "off":
            rows.append((unit.label, "(not run: run.enabled = false)", ""))
            continue
        if entry.action == "keep":
            assert entry.running is not None
            extra = f"already running ({entry.running.describe()})"
        elif unit.label in outcome:
            extra = outcome[unit.label]
        else:
            continue
        url = launch.stack_url(unit.ws, plugins) if unit.ws is not None else None
        rows.append((unit.label, url or "-", extra))
    if not rows:
        print_service_lines(services)
        return
    others: list[str] = []
    for line in services:
        match = _SERVICE_LINE.match(line)
        if match is None:
            others.append(line)
        else:
            rows.append((match[1], match[2], match[3] or ""))
    print_service_lines(others)
    widths = [max(len(row[col]) for row in rows) for col in range(2)]
    for name, address, extra in rows:
        term.out(f"{name:<{widths[0]}}  {address:<{widths[1]}}  {extra}".rstrip())
    if any(entry.action == "keep" or entry.unit.label in outcome for entry in entries):
        term.out("# follow: ow logs -f · stop: ow stop")


def _run_attached(units: Sequence[_Unit], plugins: Plugins, *, fail_fast: bool) -> int:
    """Run the units on the terminal: one inherits it, several run in parallel with prefixed output."""
    if any(unit.cmd.self_detaching for unit in units):
        return _run_foreground_with_services(units, plugins, fail_fast=fail_fast)
    if len(units) == 1:
        return run_command(units[0].cmd)
    return _run_multi(_multi_entries(units, plugins), fail_fast=fail_fast)


def _multi_entries(units: Sequence[_Unit], plugins: Plugins) -> list[tuple[str, str | None, RunCommand]]:
    """The `(label, note, command)` entries `_run_multi` takes."""
    return [
        (unit.label, stack_info(unit.ws, plugins).note if unit.ws is not None else None, unit.cmd)
        for unit in units
    ]


Scope = tuple["Workspace | None", "stacks.MultiWorkspace | None"]


def _run_foreground_with_services(runnable: Sequence[_Unit], plugins: Plugins, *, fail_fast: bool) -> int:
    """Run stacks of which some are self-detaching: start those, run the others on the terminal
    (or follow the services' logs when there are no others), then stop the started services."""
    started: list[Scope] = []
    result = 0
    try:
        for unit in runnable:
            if not unit.cmd.self_detaching:
                continue
            started.append((unit.ws, unit.multi))
            rc = run_command(unit.cmd)
            if rc != 0:
                raise UsageError(f"{unit.label} failed to start (exit {rc})")
        plain = [unit for unit in runnable if not unit.cmd.self_detaching]
        if not plain:
            result = _follow_services(plugins, started)
        elif len(plain) == 1:
            result = run_command(plain[0].cmd)
        else:
            result = _run_multi(_multi_entries(plain, plugins), fail_fast=fail_fast)
    finally:
        stop_rc = _stop_services(plugins, started)
    return result or stop_rc


def _follow_services(plugins: Plugins, scopes: Sequence[Scope]) -> int:
    """Follow the logs of the services just started, as `ow logs -f` does, until none is running or Ctrl+C.

    Returns 130 when interrupted. Without a plugin reporting what runs (`ow_running`) there is
    nothing to wait on but Ctrl+C.
    """
    entries: list[tuple[str, Path]] = []
    probes = []
    tracked = False
    for ws, multi in scopes:
        entries.extend(entries_for(plugins, ws, multi))
        workspaces = (ws,) if ws is not None else (multi.stacks if multi is not None else ())
        probes.append(running_probe(plugins, workspaces, multi if ws is None else None))
        tracked = tracked or any(plugins.implementers("ow_running", w) for w in workspaces)
    running = (lambda: any(probe() for probe in probes)) if tracked else None
    if entries:
        return runtime.follow_files(entries, lines=50, follow=True, running=running)
    try:
        while running is None or running():
            time.sleep(0.5)
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    return 0


def _stop_services(plugins: Plugins, scopes: Sequence[Scope]) -> int:
    """Run `ow_stop` for every scope whose services were started; the first non-zero exit code."""
    exit_code = 0
    for ws, multi in scopes:
        _stopped, rc = plugin_stop(plugins, ws, multi)
        if rc != 0 and exit_code == 0:
            exit_code = rc
    return exit_code


def _exec_multi_runner(
    multi: stacks.MultiWorkspace,
    plugins: Plugins,
    args: tuple[str, ...],
    *,
    reset: bool,
    yes: bool,
    foreground: bool,
) -> int:
    """Run the plugin's whole-root `ow_runner` answer for a multi-stack workspace."""
    return _launch(
        [_Unit(multi.name, None, multi, args)],
        plugins,
        fail_fast=False,
        reset=reset,
        yes=yes,
        foreground=foreground,
    )


def _stop_others_first(plugins: Plugins, roots: Sequence[Path], *, yes: bool) -> None:
    """One workspace at a time: offer to stop the other running ones before starting `roots`.

    Asked on a terminal (yes by default), done with `yes`; without either, ow starts beside them.
    """
    others = stop.running_elsewhere(plugins, exclude={stop.workspace_root(root) for root in roots})
    if not others:
        return
    what = stop.describe(others)
    if yes or (term.interactive() and term.confirm(f"{what}. Stop {stop.pronoun(others)} first?", default=True)):
        stop.stop_running(others)
    elif not term.interactive():
        term.warn(f"{what}; starting beside {stop.pronoun(others)}")


def run(
    plugins: Plugins,
    *,
    items: Sequence[str] = (),
    workspace: str | None = None,
    fail_fast: bool = False,
    reset: bool = False,
    yes: bool = False,
    foreground: bool = False,
    extra_args: Sequence[str] = (),
    cwd: Path | None = None,
) -> int:
    """Start a workspace or multi-stack workspace, attached or in the background."""
    if items and workspace is not None:
        raise UsageError("pass either WS or -w/--workspace, not both")
    if len(items) > 1 and extra_args:
        raise UsageError(
            'cannot combine `-- ARGS` with more than one WS or SPEC; pass per-stack arguments as WS:"ARGS"'
        )
    if reset and not yes and not term.interactive():
        raise UsageError("no terminal to confirm --reset; re-run with -y")

    base_cwd = (cwd or Path.cwd()).resolve()
    passthrough = tuple(extra_args)

    # Mode 2: No positional items (`ow run` or `ow run -w WS`)
    if not items:
        root, kind = resolve_target_root(workspace, cwd=base_cwd)
        _stop_others_first(plugins, (root,), yes=yes)
        target = open_target(root, kind, plugins)
        if target.multi is None:
            ws = target.workspace
            return _run_workspaces(
                [(ws.name, ws, passthrough)],
                target.plugins,
                fail_fast=fail_fast,
                reset=reset,
                yes=yes,
                foreground=foreground,
            )

        multi = target.multi
        if _find_runner(None, target.plugins, passthrough, multi) is not None:
            return _exec_multi_runner(
                multi, target.plugins, passthrough, reset=reset, yes=yes, foreground=foreground
            )
        if passthrough:
            runnable_ws = [
                ws
                for ws in multi.stacks
                if _stack_command(ws, target.plugins, passthrough, multi) is not None
            ]
            if len(runnable_ws) > 1:
                names = ", ".join(ws.name for ws in runnable_ws)
                raise UsageError(
                    f"multiple runnable stacks in {multi.name!r} ({names}); "
                    'specify a stack with `ow run <stack> -- ...` or `ow run <stack>:"..."`'
                )
        items = [(ws.name, ws, passthrough) for ws in multi.stacks]
        return _run_workspaces(
            items,
            target.plugins,
            fail_fast=fail_fast,
            reset=reset,
            yes=yes,
            foreground=foreground,
            multi=multi,
        )

    # Mode 3: Positional workspaces -> existing workspace(s) or stack(s) only
    to_run = []
    roots: list[Path] = []
    for raw in items:
        lookup, stack_args = _split_stack_args(raw)
        try:
            root, kind = resolve_target_root(lookup, cwd=base_cwd)
        except UsageError as exc:
            raise UsageError(f"unknown workspace or stack {lookup!r}") from exc

        roots.append(root)
        combined_args = stack_args + (passthrough if len(items) == 1 else ())
        target = open_target(root, kind, plugins)
        if target.multi is None:
            if not launch.enabled(target.workspace):
                raise UsageError(
                    f"{target.workspace.name}: run.enabled is false; `ow config set run.enabled true` there to run it"
                )
            to_run.append((target.workspace.name, target.workspace, combined_args))
            continue
        if len(items) == 1 and _find_runner(None, target.plugins, combined_args, target.multi) is not None:
            _stop_others_first(plugins, roots, yes=yes)
            return _exec_multi_runner(
                target.multi, target.plugins, combined_args, reset=reset, yes=yes, foreground=foreground
            )
        if combined_args:
            raise UsageError(
                f"{root.name!r} is a multi-stack workspace; pass arguments to individual stacks"
            )
        for ws in target.multi.stacks:
            to_run.append((ws.name, ws, ()))

    _stop_others_first(plugins, roots, yes=yes)
    return _run_workspaces(
        to_run,
        plugins,
        fail_fast=fail_fast,
        reset=reset,
        yes=yes,
        foreground=foreground,
    )
