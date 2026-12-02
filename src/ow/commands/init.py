"""`ow init` — initialize, adopt, or repair the current directory as an ow workspace."""

from __future__ import annotations

import re
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ow import term
from ow.commands import add as add_cmd
from ow.commands._promote import move_into_stack
from ow.commands._repos import resolve_base
from ow.commands._shared import (
    known_repo_catalog,
    print_dropped,
    refresh_workspace,
    remotes_of,
    render_value,
    run_steps,
)
from ow.commands._specs import is_known_repo
from ow.commands._workspace import (
    AddResult,
    UnitMode,
    UnitResult,
    create_workspace_unit,
    existing_values_error,
    open_workspace_session,
    parse_setting_options,
    report_result,
    resolve_specs,
    stack_info,
    sync_multi_files,
    unique_setting_values,
)
from ow.core import bases, config, git, index, stacks
from ow.core.paths import repos_dir
from ow.core.plan import GitStep
from ow.core.session import (
    LEGACY_ROOT_KEYS,
    open_session,
    vars_target,
)
from ow.core.workspace import build_workspace, derive_repos, find_root
from ow.errors import OwError, UsageError

if TYPE_CHECKING:
    from ow.core.plugins import Plugins


def _legacy_bases(rejected: Mapping[str, object]) -> dict[str, tuple[str, str]]:
    """The `[repos]` entries in the ow 3.0.0a1 format: repo -> (qualified base, feature branch).

    That format spelled `<base>..<feature>`; the base now lives in `branch.<feature>.ow-base`
    and `[repos]` only holds the repo's default base.
    """
    legacy: dict[str, tuple[str, str]] = {}
    for name, raw in rejected.items():
        if not isinstance(raw, str) or ".." not in raw:
            continue
        try:
            base_text, feature = bases.split_range(raw)
            if feature is not None:
                legacy[name] = (bases.parse_base_for(base_text, name), feature)
        except bases.BaseError:
            continue
    return legacy


def _migrate_legacy_bases(
    root: Path, legacy: Mapping[str, tuple[str, str]], *, dry_run: bool
) -> None:
    """Record each legacy entry's base as `branch.<feature>.ow-base`, unless that branch has one."""
    for name, (base, feature) in legacy.items():
        bare = repos_dir() / f"{name}.git"
        term.out(f"# {name}: [repos] entry in the 3.0.0a1 format; its base is now {base}")
        if not git.has_ref(bare, f"refs/heads/{feature}"):
            term.warn(f"{name}: branch {feature} not found; only the default base {base} is recorded")
            continue
        if git.read(["git", "-C", str(bare), "config", "--get", f"branch.{feature}.ow-base"], check=False):
            continue
        argv = ("git", "-C", str(bare), "config", f"branch.{feature}.ow-base", base)
        if run_steps(name, [GitStep(argv)], root=root, dry_run=dry_run) != 0:
            raise OwError(f"{name}: could not record the base of {feature}")


def _legacy_layout(
    unknown: Mapping[str, object],
    values: Mapping[str, object],
    declared: Mapping[str, Any],
) -> tuple[dict[str, object], set[str]]:
    """What `ow init` rewrites of an ow 3.0.0a1 or 2.x `.ow/config.toml`: `(moved, forget)`.

    `version` and `templates` go. Each `[vars]` key that is a declared `odoo.<key>` setting moves
    to `[odoo]` unless `[odoo]` already sets it (its value wins and the `[vars]` one goes);
    any other `[vars]` key stays: an unknown key like the rest. `moved` maps the new keys to their values and
    `forget` holds the old keys the rewrite removes.
    """
    moved: dict[str, object] = {}
    forget: set[str] = set()
    for key, value in unknown.items():
        if key in LEGACY_ROOT_KEYS:
            term.out(f"# {key}: removed from .ow/config.toml (ow 3.0.0a1 format)")
            forget.add(key)
        elif key.startswith("vars."):
            target = vars_target(key, value, declared)
            if target is None:
                continue  # an unknown key like any other: the session warns about it
            forget.add(key)
            if target in values:
                term.warn(f"{key} dropped: [odoo] already sets {target}")
            else:
                term.out(f"# {key} moves to {target}")
                moved[target] = value
    return moved, forget


def _repair_and_adopt_single(
    root: Path,
    plugins: Plugins,
    *,
    values: Mapping[str, object] | None = None,
    dry_run: bool = False,
) -> tuple[UnitResult, int]:
    """Repair prunable worktrees, adopt any missing `[repos]` entries, re-index, and refresh."""
    declared = {s.key: s for s in plugins.settings()}
    is_stack = stacks.is_stack_dir(root)
    config_path = (root.parent / ".ow" / "config.toml") if is_stack else (root / ".ow" / "config.toml")
    is_new_config = not is_stack and not config_path.is_file()

    layer_unknown: Mapping[str, object] = {}
    root_unknown: Mapping[str, object] = {}
    if is_stack:
        ws_layer, stacks_cfg = config.read_multi_config(config_path, declared, remotes_of)
        root_unknown = ws_layer.unknown
        sc = stacks_cfg.get(root.name)
        accepted = dict(sc.accepted_repos) if sc else {}
        rejected = dict(sc.rejected_repos) if sc else {}
        ws_values = dict(sc.layer.values) if sc else {}
    elif not is_new_config:
        ws_layer, accepted, rejected = config.read_workspace_config(
            config_path, declared, remotes_of
        )
        layer_unknown = ws_layer.unknown
        ws_values = dict(ws_layer.values)
    else:
        accepted = {}
        rejected = {}
        ws_values = {}

    if values:
        if not is_new_config:
            raise existing_values_error(root.name)
        ws_values.update(values)
        for key, value in values.items():
            term.out(f"# {root.name}: set {key} = {render_value(value)}")

    legacy = _legacy_bases(rejected)
    migrated_keys = {f"repos.{name}" for name in legacy}
    accepted.update({name: base for name, (base, _feature) in legacy.items()})
    _migrate_legacy_bases(root, legacy, dry_run=dry_run)
    moved, forget = _legacy_layout(layer_unknown, ws_values, declared)
    root_only = {key: value for key, value in root_unknown.items() if key in LEGACY_ROOT_KEYS}
    _no_moves, root_forget = _legacy_layout(root_only, {}, declared)
    ws_values.update(moved)

    if dry_run:
        initial_locations = derive_repos(root, accepted)
        for loc in initial_locations:
            if loc.problem == "prunable":
                argv = ("git", "-C", str(loc.bare), "worktree", "repair", str(loc.path))
                term.out(git.show(argv, root))
            elif loc.problem == "forgotten":
                term.warn(
                    f"{loc.name}: worktree was forgotten by {loc.bare.name}; "
                    f"remove {loc.path} and re-add it"
                )
            elif loc.name not in accepted:
                try:
                    inferred, src = resolve_base(loc.name, None, accepted)
                    term.out(f"# {loc.name}: default base {inferred} ({src})")
                except UsageError as exc:
                    term.warn(f"{loc.name}: {exc}")
        if is_new_config:
            term.out(f"# initialize empty workspace at {git.display_path(root)}")
        preview_ws = build_workspace(root, initial_locations, ws_values, is_stack=is_stack)
        info = stack_info(preview_ws, plugins)
        return (
            UnitResult(
                name=root.name,
                root=root,
                is_stack=is_stack,
                action="planned",
                note=info.note,
            ),
            0,
        )

    # Repair prunable worktrees first so derive_repos sees them healthy.
    initial_locations = derive_repos(root, accepted)
    repaired_any = False
    for loc in initial_locations:
        if loc.problem == "prunable":
            argv = ("git", "-C", str(loc.bare), "worktree", "repair", str(loc.path))
            term.out(git.show(argv, root))
            res = git.run(argv)
            if res.returncode != 0:
                term.warn(f"{loc.name}: worktree repair failed: {res.stderr.strip()}")
            else:
                repaired_any = True
        elif loc.problem == "forgotten":
            term.warn(
                f"{loc.name}: worktree was forgotten by {loc.bare.name}; "
                f"remove {loc.path} and re-add it"
            )

    locations = derive_repos(root, accepted)
    changed = is_new_config or bool(legacy) or bool(forget) or bool(root_forget)
    for loc in locations:
        if loc.name not in accepted and loc.problem != "forgotten":
            try:
                inferred, src = resolve_base(loc.name, None, accepted)
                term.out(f"# {loc.name}: default base {inferred} ({src})")
                accepted[loc.name] = inferred
                changed = True
            except UsageError as exc:
                term.warn(f"{loc.name}: {exc}")

    def write_config(known: Mapping[str, Any] = declared) -> None:
        if is_stack:
            dropped = config.write_stack(
                config_path,
                root.name,
                accepted,
                ws_values,
                declared=known,
                remotes_of=remotes_of,
            )
            if root_forget:
                config.update_multi_workspace(
                    config_path, lambda current: current, declared=known, forget=root_forget
                )
        else:
            dropped = config.update_workspace(
                config_path,
                accepted,
                lambda _current: ws_values,
                declared=known,
                remotes_of=remotes_of,
                forget=forget,
            )
        print_dropped({key: value for key, value in dropped.items() if key not in migrated_keys})

    if changed:
        write_config()

    if not is_stack:
        index.add(root)
    else:
        index.add(root.parent.resolve())

    session = open_session(str(root), need_workspace=True, plugins=plugins, cwd=root)
    assert session.workspace is not None
    if is_new_config:
        unique_values = unique_setting_values(session, plugins)
        if unique_values:
            ws_values.update(unique_values)
            write_config()
            changed = True
            session = session.reload()
    for warning in session.warnings:
        term.warn(warning)
    if is_new_config:
        session.plugins.call("ow_workspace_created", ws=session.workspace)
    code = refresh_workspace(session)

    info = stack_info(session.workspace, session.plugins)
    action = "created" if is_new_config else ("updated" if (changed or repaired_any) else "unchanged")
    unit = UnitResult(
        name=session.workspace.name,
        root=root,
        is_stack=is_stack,
        action=action,
        note=info.note,
    )
    return unit, code


def _refuse_nested(target_dir: Path, new_directory_recipe: str) -> None:
    """Refuse to start a workspace inside another one, or in a container of standalone workspaces (e.g. `~/dev`)."""
    enclosing = find_root(target_dir.parent)
    if enclosing is not None:
        raise UsageError(
            f"{target_dir} is inside existing workspace {enclosing}; "
            "run `ow init` in a separate directory or `ow add` from the workspace"
        )
    if _has_unrelated_child_workspaces(target_dir):
        raise UsageError(
            f"{git.display_path(target_dir)} already contains standalone ow workspaces; "
            f"create the workspace in a new directory: {new_directory_recipe}"
        )


def _has_unrelated_child_workspaces(target_dir: Path) -> bool:
    """True when `target_dir` holds direct child standalone workspaces (e.g. `~/dev`)."""
    try:
        for entry in target_dir.iterdir():
            if entry.name.startswith(".") or not entry.is_dir():
                continue
            if (entry / ".ow" / "config.toml").is_file():
                return True
    except OSError:
        return False
    return False


_DIRECTORY_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _new_directory_recipe(specs: Sequence[str], plugins: Plugins) -> str:
    """The commands that make `ow init` run in a new directory, keeping the specs given.

    A lone plain word that is no known repo is taken for the name of the directory.
    """
    if (
        len(specs) == 1
        and _DIRECTORY_NAME_RE.fullmatch(specs[0])
        and not is_known_repo(specs[0], known_repo_catalog(plugins))
    ):
        return f"mkdir {specs[0]} && cd {specs[0]} && ow init"
    tail = "".join(f" {shlex.quote(spec)}" for spec in specs)
    return f"mkdir <dir> && cd <dir> && ow init{tail}"


def run(
    plugins: Plugins,
    specs: Sequence[str] = (),
    *,
    config_options: Sequence[str] = (),
    multi_stack: bool = False,
    move_existing_to: str | None = None,
    dry_run: bool = False,
    yes: bool = False,
    cwd: Path | None = None,
) -> int:
    """Initialize, adopt, or repair the current directory as an ow workspace.

    One workspace per command: `specs` all go to its one stack, `ow init` alone makes it empty.
    `config_options` are the `-c KEY=VALUE` settings of the workspace it creates.
    `multi_stack` makes an empty multi-stack workspace instead; on a mono-stack workspace that holds
    repos, `move_existing_to` names the stack that receives them.
    """
    if move_existing_to is not None and not multi_stack:
        raise UsageError("--move-existing-to goes with --multi-stack")
    if multi_stack and specs:
        raise UsageError(
            "--multi-stack makes a workspace without repos; add them with `ow add -s STACK SPEC…`"
        )
    if multi_stack and config_options:
        raise UsageError(
            "-c sets the settings of a stack, and --multi-stack creates none; "
            "pass it to `ow add -s STACK`"
        )
    values = parse_setting_options(plugins, config_options)
    target_dir = (cwd or Path.cwd()).resolve()
    if multi_stack:
        result = _init_multi_stack(
            plugins, target_dir, move_existing_to=move_existing_to, dry_run=dry_run, yes=yes
        )
    else:
        result = _execute(plugins, target_dir, specs, values=values, dry_run=dry_run)
    return report_result(result, create_verb="initialized")


def _init_multi_stack(
    plugins: Plugins,
    target_dir: Path,
    *,
    move_existing_to: str | None,
    dry_run: bool,
    yes: bool,
) -> AddResult:
    """Make `target_dir` an empty multi-stack workspace, or turn its mono-stack workspace into one.

    A mono-stack workspace that holds repos moves them into the stack `move_existing_to`.
    An empty multi-stack workspace is not indexed before its first stack.
    """
    shown = git.display_path(target_dir)
    if stacks.detect_multi_workspace(target_dir) is not None:
        if move_existing_to is not None:
            raise UsageError(f"{shown} is already a multi-stack workspace: nothing to move")
        return _execute(plugins, target_dir, (), values={}, dry_run=dry_run)
    if stacks.is_stack_dir(target_dir):
        raise UsageError(
            f"{shown} is a stack of {target_dir.parent.name}; run `ow init --multi-stack` in a new directory"
        )

    config_path = target_dir / ".ow" / "config.toml"
    declared = {s.key: s for s in plugins.settings()}
    if config_path.is_file():
        session = open_workspace_session(plugins, target_dir)
        names = [loc.name for loc in session.locations]
        if names:
            if move_existing_to is None:
                raise UsageError(
                    f"{shown} holds repos ({', '.join(names)}): "
                    "ow init --multi-stack --move-existing-to <stack> moves them into the stack <stack>, "
                    f"e.g. --move-existing-to {target_dir.name}"
                )
            moved_root, code = move_into_stack(
                session, stack=move_existing_to, dry_run=dry_run, yes=yes
            )
            if moved_root is None:
                return AddResult(workspaces=(), exit_code=code)
            return AddResult(
                workspaces=(
                    UnitResult(name=move_existing_to, root=moved_root, is_stack=True, action="updated"),
                ),
                workspace_files=sync_multi_files(target_dir, plugins),
            )
        if move_existing_to is not None:
            raise UsageError(f"--move-existing-to has nothing to move: {shown} holds no repos")
        action = "planned" if dry_run else "updated"
        term.out(f"# make workspace {target_dir.name} at {shown} a multi-stack workspace")
        if not dry_run:
            config.declare_stacks(config_path, declared=declared)
            index.remove(target_dir)
        return AddResult(
            workspaces=(UnitResult(name=target_dir.name, root=target_dir, is_stack=False, action=action),)
        )

    adoptable = derive_repos(target_dir)
    if adoptable:
        raise UsageError(
            f"{shown} holds repos ({', '.join(loc.name for loc in adoptable)}) that ow has not adopted: "
            "run `ow init` first"
        )
    if move_existing_to is not None:
        raise UsageError(f"--move-existing-to has nothing to move: {shown} holds no repos")
    _refuse_nested(target_dir, "mkdir <dir> && cd <dir> && ow init --multi-stack")

    action = "planned" if dry_run else "created"
    term.out(f"# initialize empty multi-stack workspace at {shown}")
    if not dry_run:
        config.declare_stacks(config_path, declared=declared)
    return AddResult(
        workspaces=(UnitResult(name=target_dir.name, root=target_dir, is_stack=False, action=action),)
    )


def _execute(
    plugins: Plugins,
    target_dir: Path,
    specs: Sequence[str],
    *,
    values: Mapping[str, object],
    dry_run: bool,
) -> AddResult:
    # 1. Existing multi-stack workspace root
    existing_multi = stacks.detect_multi_workspace(target_dir)
    if existing_multi is not None:
        if specs:
            raise UsageError(
                f"{git.display_path(target_dir)} is a multi-stack workspace: add repos with `ow add -s STACK SPEC…`"
            )
        if values:
            raise existing_values_error(target_dir.name)
        repaired_list: list[UnitResult] = []
        exit_code = 0
        for stack_path in existing_multi:
            ws_info, code = _repair_and_adopt_single(stack_path, plugins, dry_run=dry_run)
            repaired_list.append(ws_info)
            exit_code = max(exit_code, code)
        ws_files: tuple[Path, ...] = ()
        if not existing_multi:
            repaired_list.append(
                UnitResult(name=target_dir.name, root=target_dir, is_stack=False, action="unchanged")
            )
        elif not dry_run:
            index.add(target_dir)
            ws_files = sync_multi_files(target_dir, plugins)
        return AddResult(
            workspaces=tuple(repaired_list),
            workspace_files=ws_files,
            exit_code=exit_code,
        )

    # 2. Existing mono-stack workspace or stack (or directory with adoptable/interrupted ow worktrees)
    has_own_config = (target_dir / ".ow" / "config.toml").is_file() or stacks.is_stack_dir(target_dir)
    adoptable_locs = () if has_own_config else derive_repos(target_dir)
    if has_own_config or adoptable_locs:
        if not specs:
            repaired, code = _repair_and_adopt_single(
                target_dir, plugins, values=values, dry_run=dry_run
            )
            ws_files = ()
            if not dry_run and repaired.is_stack:
                ws_files = sync_multi_files(target_dir.parent.resolve(), plugins)
            return AddResult(workspaces=(repaired,), workspace_files=ws_files, exit_code=code)
        if has_own_config:
            _repaired, code = _repair_and_adopt_single(
                target_dir, plugins, values=None, dry_run=dry_run
            )
            add_res = add_cmd.apply_specs_to_existing(
                plugins, specs, cwd=target_dir, dry_run=dry_run, values=values
            )
            return replace(add_res, exit_code=max(code, add_res.exit_code))
    else:
        # A fresh directory
        _refuse_nested(target_dir, _new_directory_recipe(specs, plugins))
        if not specs:
            created, code = _repair_and_adopt_single(
                target_dir, plugins, values=values, dry_run=dry_run
            )
            return AddResult(workspaces=(created,), exit_code=code)

    # 3. Specs, no `.ow/config.toml`: a fresh directory, or an interrupted `ow init` to resume
    # (its broken `initializing` worktrees are cleaned up before the refresh).
    resolved = resolve_specs(plugins, specs)
    created_one, code = create_workspace_unit(
        plugins,
        root=target_dir,
        resolved=resolved,
        mode=UnitMode.mono(allow_existing_dir=True, allow_attach=bool(adoptable_locs)),
        values=values,
        dry_run=dry_run,
    )
    return AddResult(workspaces=(created_one,), exit_code=code)
