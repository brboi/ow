"""`ow add` — add repos and PRs to one workspace or stack, creating the stack `-s` names when it is new."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from ow.commands._workspace import (
    AddResult,
    UnitResult,
    create_workspace_units,
    existing_unit_job,
    open_workspace_session,
    parse_setting_options,
    report_result,
    resolve_specs,
    stack_job,
    sync_multi_files,
)
from ow.core import index, stacks
from ow.core.workspace import derive_repos, find_root
from ow.errors import UsageError

if TYPE_CHECKING:
    from ow.core.plugins import Plugins


def _add_to_mono_workspace(
    plugins: Plugins,
    ws_root: Path,
    specs: Sequence[str],
    *,
    dry_run: bool,
    values: Mapping[str, object],
) -> AddResult:
    ws = open_workspace_session(plugins, ws_root).workspace
    job = existing_unit_job(ws_root, resolve_specs(plugins, specs, ws), values)
    created, exit_code = create_workspace_units(plugins, [job], dry_run=dry_run)
    return AddResult(workspaces=created, exit_code=exit_code)


def _add_to_stack(
    plugins: Plugins,
    multi_root: Path,
    stack: str,
    specs: Sequence[str],
    *,
    dry_run: bool,
    values: Mapping[str, object],
) -> AddResult:
    """Add `specs` to stack `stack` of `multi_root`; a stack that does not exist yet is created."""
    target = multi_root / stack
    ws = open_workspace_session(plugins, target).workspace if stacks.is_stack_dir(target) else None
    job = stack_job(multi_root, stack, resolve_specs(plugins, specs, ws), values)
    created: tuple[UnitResult, ...] = ()
    exit_code = 0
    ws_files: tuple[Path, ...] = ()
    try:
        created, exit_code = create_workspace_units(plugins, [job], dry_run=dry_run)
    finally:
        if not dry_run and stacks.is_stack_dir(target):
            index.add(multi_root)
            ws_files = sync_multi_files(multi_root, plugins)
    return AddResult(workspaces=created, workspace_files=ws_files, exit_code=exit_code)


def apply_specs_to_existing(
    plugins: Plugins,
    specs: Sequence[str],
    *,
    cwd: Path,
    stack: str | None = None,
    dry_run: bool = False,
    values: Mapping[str, object] | None = None,
) -> AddResult:
    """Add `specs` to the workspace or stack `cwd` is in, or to the stack `stack` of its multi-stack workspace.

    `values` are the `-c` settings of the stack it creates; a workspace or stack that exists refuses them.
    """
    ws_root = find_root(cwd)
    multi_stacks = stacks.detect_multi_workspace(cwd) if ws_root is None else None
    if ws_root is None and multi_stacks is None:
        raise UsageError("not inside an ow workspace; run `ow init` first")
    if stack is not None:
        stacks.validate_name(stack, kind="stack")
    values = values or {}

    if ws_root is not None and not stacks.is_stack_dir(ws_root):
        if stack is not None:
            how = (
                f"`ow init --multi-stack --move-existing-to {stack}` makes it a multi-stack workspace "
                f"holding its repos in {stack}"
                if derive_repos(ws_root)
                else "`ow init --multi-stack` makes it a multi-stack workspace"
            )
            raise UsageError(f"{ws_root.name} is a mono-stack workspace, it has no stacks: {how}")
        return _add_to_mono_workspace(plugins, ws_root, specs, dry_run=dry_run, values=values)

    if ws_root is not None:
        multi_root = ws_root.parent.resolve()
        return _add_to_stack(
            plugins, multi_root, stack or ws_root.name, specs, dry_run=dry_run, values=values
        )

    assert multi_stacks is not None
    if stack is None:
        names = ", ".join(path.name for path in multi_stacks)
        raise UsageError(
            f"{cwd.resolve().name} is a multi-stack workspace: pass -s STACK to say which stack "
            f"to add to{f' (stacks: {names})' if names else ''}"
        )
    return _add_to_stack(plugins, cwd.resolve(), stack, specs, dry_run=dry_run, values=values)


def run(
    plugins: Plugins,
    specs: Sequence[str],
    *,
    config_options: Sequence[str] = (),
    stack: str | None = None,
    dry_run: bool = False,
    cwd: Path | None = None,
) -> int:
    """Add repos or attach PRs to the current workspace or stack, or to the stack `stack`.

    `config_options` are the `-c KEY=VALUE` settings of the stack it creates.
    """
    if not specs:
        raise UsageError("pass at least one SPEC (e.g. upgrade, enterprise#12345)")

    values = parse_setting_options(plugins, config_options)
    result = apply_specs_to_existing(
        plugins,
        specs,
        cwd=(cwd or Path.cwd()).resolve(),
        stack=stack,
        dry_run=dry_run,
        values=values,
    )
    return report_result(result, create_verb="ready")
