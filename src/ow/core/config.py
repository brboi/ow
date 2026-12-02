"""Configuration model: layers, type checking, and setting resolution."""

from __future__ import annotations

import difflib
import tomllib
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tomli_w

from ow.core.fs import atomic_write, sidecar_lock
from ow.errors import UsageError


@dataclass(frozen=True)
class Layer:
    """A configuration layer. `unknown` holds the dotted keys ow does not declare, and
    `wrong_type` those whose TOML type does not match the declared one."""
    values: Mapping[str, object]
    unknown: Mapping[str, object]
    wrong_type: tuple[str, ...]


@dataclass(frozen=True)
class StackConfig:
    """Parsed configuration of one stack inside a multi-stack workspace's `.ow/config.toml`."""

    layer: Layer
    accepted_repos: dict[str, str]
    rejected_repos: dict[str, str]


def _read_toml(path: Path, declared: Mapping[str, Any]) -> dict[str, Any]:
    """The TOML data of `path`, or `{}`; a UsageError when unreadable, invalid UTF-8/TOML, or
    holding a key that `declared` marks as renamed."""
    if not path.exists():
        return {}
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except (UnicodeDecodeError, OSError) as e:
        raise UsageError(f"cannot read {path}: {e}")
    except tomllib.TOMLDecodeError as e:
        raise UsageError(f"invalid TOML in {path}: {e}")
    _reject_renamed(data, declared, path)
    return data


def _reject_renamed(data: Mapping[str, Any], declared: Mapping[str, Any], path: Path) -> None:
    """Raise a UsageError naming the new key for every renamed setting `data` still sets,
    at the top level or inside a `[stacks.<name>]` table."""
    stacks_table = data.get("stacks")
    scopes = [data]
    if isinstance(stacks_table, dict):
        scopes.extend(entry for entry in stacks_table.values() if isinstance(entry, dict))
    for scope in scopes:
        for table, table_data in scope.items():
            if not isinstance(table_data, dict):
                continue
            for short in table_data:
                setting = declared.get(f"{table}.{short}")
                if setting is not None and setting.renamed_to:
                    raise UsageError(
                        f"{path}: setting {table}.{short} was renamed to {setting.renamed_to}; "
                        f"edit the file to use {setting.renamed_to}"
                    )


def _unknown_tables(
    data: Mapping[str, Any], declared: Mapping[str, Any], forget: Collection[str] = ()
) -> dict[str, Any]:
    """The tables of `data` ow does not declare, to write back as they are: unknown keys keep
    their value through every rewrite, and only `forget` removes one. `repos` is the caller's."""
    kept: dict[str, Any] = {}
    for table, table_data in data.items():
        if table == "repos" or table in forget:
            continue
        if not isinstance(table_data, dict):
            kept[table] = table_data
            continue
        for short, value in table_data.items():
            full_key = f"{table}.{short}"
            if full_key not in declared and full_key not in forget:
                kept.setdefault(table, {})[short] = value
    return kept


def _merge_unknown(tables: dict[str, Any], unknown: Mapping[str, Any]) -> dict[str, Any]:
    """`tables` with the `unknown` tables added after the known ones."""
    for table, value in unknown.items():
        if isinstance(value, dict) and isinstance(tables.get(table), dict):
            tables[table].update(value)
        else:
            tables[table] = value
    return tables


def _stacks_table(path: Path) -> dict[str, Any] | None:
    """The `[stacks]` table of the config at `path`, or None when it has none (or cannot be read)."""
    if not path.is_file():
        return None
    try:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None
    stacks_table = data.get("stacks")
    return stacks_table if isinstance(stacks_table, dict) else None


def declares_stacks(path: Path) -> bool:
    """Whether the config at `path` is a multi-stack root's: it has a `[stacks]` table, even an empty one."""
    return _stacks_table(path) is not None


def stack_names_in_config(path: Path) -> tuple[str, ...]:
    """Return stack names declared under `[stacks]` in `path`, in sorted order."""
    stacks_table = _stacks_table(path)
    if stacks_table is None:
        return ()
    return tuple(sorted(name for name, val in stacks_table.items() if isinstance(val, dict)))


def read_global(path: Path, declared: Mapping[str, Any]) -> Layer:
    """Read the global config file; an absent file is an empty layer."""
    return _parse_layer(_read_toml(path, declared), declared)


def read_workspace_config(
    path: Path,
    declared: Mapping[str, Any],
    remotes_of: Callable[[str], Collection[str]] = lambda n: ("origin",),
) -> tuple[Layer, dict[str, str], dict[str, str]]:
    """Read a mono-stack workspace config file into `(layer, accepted_repos, rejected_repos)`."""
    return _layer_and_repos(_read_toml(path, declared), declared, remotes_of)


def read_multi_config(
    path: Path,
    declared: Mapping[str, Any],
    remotes_of: Callable[[str], Collection[str]] = lambda n: ("origin",),
) -> tuple[Layer, dict[str, StackConfig]]:
    """Read a multi-stack root `.ow/config.toml` into `(workspace_layer, stacks_by_name)`."""
    data = _read_toml(path, declared)
    stacks_raw = data.get("stacks")
    top_data = {k: v for k, v in data.items() if k != "stacks"}
    ws_layer = _parse_layer(top_data, declared)
    stacks_parsed: dict[str, StackConfig] = {}
    if isinstance(stacks_raw, dict):
        for name, entry in stacks_raw.items():
            if not isinstance(entry, dict):
                continue
            layer, accepted, rejected = _layer_and_repos(entry, declared, remotes_of)
            stacks_parsed[name] = StackConfig(
                layer=layer,
                accepted_repos=accepted,
                rejected_repos=rejected,
            )
    return ws_layer, stacks_parsed


def _layer_and_repos(
    data: Mapping[str, Any],
    declared: Mapping[str, Any],
    remotes_of: Callable[[str], Collection[str]],
) -> tuple[Layer, dict[str, str], dict[str, str]]:
    """Split parsed TOML into a Layer and accepted/rejected `[repos]`."""
    from ow.core.bases import BaseError, parse_base

    repos = data.get("repos")
    if not isinstance(repos, dict):
        return _parse_layer(dict(data), declared), {}, {}

    layer = _parse_layer({k: v for k, v in data.items() if k != "repos"}, declared)
    accepted: dict[str, str] = {}
    rejected: dict[str, str] = {}
    for name, base_ref in repos.items():
        if not isinstance(base_ref, str):
            rejected[name] = base_ref
            continue
        remotes = set(remotes_of(name)) or {"origin"}
        try:
            accepted[name] = parse_base(base_ref, lambda segment: segment in remotes)
        except BaseError:
            rejected[name] = base_ref
    return layer, accepted, rejected


def _parse_layer(data: dict[str, Any], declared: Mapping[str, Any]) -> Layer:
    """Split parsed TOML into known typed values, unknown keys, and wrong-typed keys; a
    scalar at the top level, or any key ow does not declare, becomes unknown."""
    values: dict[str, object] = {}
    unknown: dict[str, object] = {}
    wrong_type: list[str] = []
    for table, table_data in data.items():
        if not isinstance(table_data, dict):
            unknown[table] = table_data
            continue
        for key_short, value in table_data.items():
            full_key = f"{table}.{key_short}"
            setting = declared.get(full_key)
            if setting is None:
                unknown[full_key] = value
            elif _check_type(value, setting.type):
                values[full_key] = value
            else:
                wrong_type.append(full_key)
    return Layer(values=values, unknown=unknown, wrong_type=tuple(wrong_type))


def as_int(value: object) -> int | None:
    """Return `value` when it is an `int` (excluding `bool`), else None."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _check_type(value: Any, expected_type: type) -> bool:
    """Whether `value` matches `expected_type`; an int is not a bool, a list means str items."""
    if expected_type is str:
        return isinstance(value, str)
    if expected_type is int:
        return as_int(value) is not None
    if expected_type is bool:
        return isinstance(value, bool)
    if expected_type is list:
        return isinstance(value, list) and all(isinstance(item, str) for item in value)
    return False


def resolve_settings(
    declared: Mapping[str, Any],
    global_layer: Layer,
    ws_layer: Layer,
    ws_for_defaults: Any | None,
    *,
    stack_layer: Layer | None = None,
) -> tuple[dict[str, object], dict[str, str]]:
    """Resolve every declared key to its value and origin (stack > workspace > global > default);
    a callable default is called with `ws_for_defaults` and is unset when that is None."""
    values: dict[str, object] = {}
    origins: dict[str, str] = {}
    for key, setting in declared.items():
        if setting.renamed_to:
            continue
        if stack_layer is not None and key in stack_layer.values:
            values[key] = stack_layer.values[key]
            origins[key] = "stack"
        elif key in ws_layer.values:
            values[key] = ws_layer.values[key]
            origins[key] = "workspace"
        elif key in global_layer.values:
            values[key] = global_layer.values[key]
            origins[key] = "global"
        else:
            default = setting.default
            if callable(default):
                values[key] = default(ws_for_defaults) if ws_for_defaults is not None else None
            else:
                values[key] = default
            origins[key] = "default"
    return values, origins


def _with_lock(path: Path, fn: Callable[[], Mapping[str, object]]) -> Mapping[str, object]:
    """Run fn while holding an exclusive lock on path's sidecar lock file."""
    with sidecar_lock(path):
        return fn()


def _values_by_table(
    values: Mapping[str, object], declared: Mapping[str, Any]
) -> dict[str, object]:
    """Group declared values into their plugin tables, in declared order, unset skipped."""
    tables: dict[str, dict[str, object]] = {}
    for key in declared:
        if key not in values or values[key] is None or "." not in key:
            continue
        table, short = key.split(".", 1)
        tables.setdefault(table, {})[short] = values[key]
    return tables


def _dropped_keys(
    values: Mapping[str, object],
    layer: Layer,
    raw: Mapping[str, Any],
    extra: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """The keys a rewrite drops: any wrong-typed key it does not re-set (with its raw old
    value), and `extra`. Unknown keys are never dropped: `forget` removes them."""
    dropped: dict[str, object] = dict(extra) if extra else {}
    for key in layer.wrong_type:
        if key in values:
            continue
        table, short = key.split(".", 1)
        table_data = raw.get(table)
        if isinstance(table_data, dict) and short in table_data:
            dropped[key] = table_data[short]
    return dropped


def update_global(
    path: Path,
    mutate: Callable[[dict[str, object]], Mapping[str, object]],
    *,
    declared: Mapping[str, Any],
    forget: Collection[str] = (),
) -> Mapping[str, object]:
    """Rewrite the global config after applying `mutate` to its known values, under an
    exclusive lock so concurrent runs cannot lose an update; returns the dropped keys.

    Keys ow does not declare (a plugin that is not loaded) are written back as they are,
    except those named in `forget`."""
    def _do_write() -> Mapping[str, object]:
        raw = _read_toml(path, declared)
        layer = _parse_layer(raw, declared)
        values = dict(mutate(dict(layer.values)))
        dropped = _dropped_keys(values, layer, raw)
        tables = _merge_unknown(_values_by_table(values, declared), _unknown_tables(raw, declared, forget))
        _atomic_write_toml(path, tables)
        return dropped

    return _with_lock(path, _do_write)


def update_workspace(
    path: Path,
    repos: Mapping[str, str],
    mutate: Callable[[dict[str, object]], Mapping[str, object]],
    *,
    declared: Mapping[str, Any],
    remotes_of: Callable[[str], Collection[str]] = lambda n: ("origin",),
    forget: Collection[str] = (),
) -> Mapping[str, object]:
    """Rewrite a mono-stack workspace config after applying `mutate` to its known values, under an
    exclusive lock; `repos` is the `[repos]` table, and an empty table is left out. Unknown keys
    are written back as they are, except those named in `forget`."""
    def _do_write() -> Mapping[str, object]:
        raw = _read_toml(path, declared)
        layer, _accepted, rejected = _layer_and_repos(raw, declared, remotes_of)
        values = dict(mutate(dict(layer.values)))
        extra = {f"repos.{name}": value for name, value in rejected.items()}
        dropped = _dropped_keys(values, layer, raw, extra)
        tables: dict[str, object] = {}
        if repos:
            tables["repos"] = dict(repos)
        tables.update(_values_by_table(values, declared))
        _merge_unknown(tables, _unknown_tables(raw, declared, forget))
        _atomic_write_toml(path, tables)
        return dropped

    return _with_lock(path, _do_write)


def write_workspace(
    path: Path,
    repos: Mapping[str, str],
    values: Mapping[str, object],
    *,
    declared: Mapping[str, Any],
    remotes_of: Callable[[str], Collection[str]] = lambda n: ("origin",),
) -> Mapping[str, object]:
    """Rewrite a mono-stack workspace config file with exactly `values`; returns dropped keys."""
    return update_workspace(
        path,
        repos,
        lambda _current: values,
        declared=declared,
        remotes_of=remotes_of,
    )


def update_stack(
    path: Path,
    stack_name: str,
    repos: Mapping[str, str],
    mutate: Callable[[dict[str, object]], Mapping[str, object]],
    *,
    declared: Mapping[str, Any],
    remotes_of: Callable[[str], Collection[str]] = lambda n: ("origin",),
    forget: Collection[str] = (),
) -> Mapping[str, object]:
    """Rewrite `[stacks.<stack_name>]` inside a multi-stack workspace's `.ow/config.toml`,
    preserving top-level workspace settings and all sibling stacks. Unknown keys of the stack
    are written back as they are, except those named in `forget`."""
    def _do_write() -> Mapping[str, object]:
        raw = _read_toml(path, declared)
        existing_stacks = raw.get("stacks")
        stacks_out: dict[str, Any] = (
            {k: v for k, v in existing_stacks.items() if isinstance(v, dict)}
            if isinstance(existing_stacks, dict)
            else {}
        )
        raw_stack = stacks_out.get(stack_name, {})
        layer, _accepted, rejected = _layer_and_repos(raw_stack, declared, remotes_of)
        values = dict(mutate(dict(layer.values)))
        extra = {f"repos.{name}": value for name, value in rejected.items()}
        dropped = _dropped_keys(values, layer, raw_stack, extra)

        stack_table: dict[str, object] = {}
        if repos:
            stack_table["repos"] = dict(repos)
        stack_table.update(_values_by_table(values, declared))
        _merge_unknown(stack_table, _unknown_tables(raw_stack, declared, forget))
        stacks_out[stack_name] = stack_table

        tables: dict[str, Any] = {
            k: v for k, v in raw.items() if k not in ("stacks", "repos")
        }
        tables["stacks"] = stacks_out
        _atomic_write_toml(path, tables)
        return dropped

    return _with_lock(path, _do_write)


def write_stack(
    path: Path,
    stack_name: str,
    repos: Mapping[str, str],
    values: Mapping[str, object],
    *,
    declared: Mapping[str, Any],
    remotes_of: Callable[[str], Collection[str]] = lambda n: ("origin",),
) -> Mapping[str, object]:
    """Rewrite `[stacks.<stack_name>]` with exactly `repos` and `values`; returns dropped keys."""
    return update_stack(
        path,
        stack_name,
        repos,
        lambda _current: values,
        declared=declared,
        remotes_of=remotes_of,
    )


def update_multi_workspace(
    path: Path,
    mutate: Callable[[dict[str, object]], Mapping[str, object]],
    *,
    declared: Mapping[str, Any],
    forget: Collection[str] = (),
) -> Mapping[str, object]:
    """Rewrite top-level workspace-wide settings in a multi-stack `.ow/config.toml`,
    preserving `[stacks]` untouched. Unknown keys are written back as they are, except those
    named in `forget`."""
    def _do_write() -> Mapping[str, object]:
        raw = _read_toml(path, declared)
        existing_stacks = raw.get("stacks")
        stacks_out: dict[str, Any] = (
            {k: v for k, v in existing_stacks.items() if isinstance(v, dict)}
            if isinstance(existing_stacks, dict)
            else {}
        )
        top_raw = {k: v for k, v in raw.items() if k != "stacks"}
        layer = _parse_layer(top_raw, declared)
        values = dict(mutate(dict(layer.values)))
        dropped = _dropped_keys(values, layer, top_raw)

        tables: dict[str, Any] = _merge_unknown(
            _values_by_table(values, declared), _unknown_tables(top_raw, declared, forget)
        )
        if stacks_out:
            tables["stacks"] = stacks_out
        _atomic_write_toml(path, tables)
        return dropped

    return _with_lock(path, _do_write)


def promote_to_multi(
    path: Path,
    stack_name: str,
    repos: Mapping[str, str],
    values: Mapping[str, object],
    *,
    declared: Mapping[str, Any],
    remotes_of: Callable[[str], Collection[str]] = lambda n: ("origin",),
) -> Mapping[str, object]:
    """Rewrite a mono-stack `.ow/config.toml` at `path` into multi-stack format with `[stacks.<stack_name>]`."""
    def _do_write() -> Mapping[str, object]:
        raw = _read_toml(path, declared)
        layer, _accepted, rejected = _layer_and_repos(raw, declared, remotes_of)
        extra = {f"repos.{name}": value for name, value in rejected.items()}
        dropped = _dropped_keys(values, layer, raw, extra)
        stack_table: dict[str, object] = {}
        if repos:
            stack_table["repos"] = dict(repos)
        stack_table.update(_values_by_table(values, declared))
        tables: dict[str, Any] = _merge_unknown({}, _unknown_tables(raw, declared))
        tables["stacks"] = {stack_name: stack_table}
        _atomic_write_toml(path, tables)
        return dropped

    return _with_lock(path, _do_write)


def declare_stacks(path: Path, *, declared: Mapping[str, Any]) -> None:
    """Make the config at `path` a multi-stack root's: it keeps its settings and unknown keys, gains an
    empty `[stacks]` table when it has none, and loses a mono-stack `[repos]` table. A missing file is created."""
    def _do_write() -> Mapping[str, object]:
        raw = _read_toml(path, declared)
        tables: dict[str, Any] = {k: v for k, v in raw.items() if k not in ("stacks", "repos")}
        tables["stacks"] = raw["stacks"] if isinstance(raw.get("stacks"), dict) else {}
        _atomic_write_toml(path, tables)
        return {}

    _with_lock(path, _do_write)


def remove_stack(path: Path, stack_name: str) -> bool:
    """Drop `[stacks.<stack_name>]` from `path`; returns True if any stacks remain, else deletes `path`."""
    def _do_remove() -> Mapping[str, object]:
        raw = _read_toml(path, {})
        existing_stacks = raw.get("stacks")
        if not isinstance(existing_stacks, dict):
            return {"remaining": False}
        stacks_out = {
            k: v for k, v in existing_stacks.items() if isinstance(v, dict) and k != stack_name
        }
        if not stacks_out:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            return {"remaining": False}
        tables: dict[str, Any] = {k: v for k, v in raw.items() if k != "stacks"}
        tables["stacks"] = stacks_out
        _atomic_write_toml(path, tables)
        return {"remaining": True}

    result = _with_lock(path, _do_remove)
    remaining = bool(result.get("remaining"))
    if not remaining:
        try:
            path.with_name(f".{path.name}.lock").unlink(missing_ok=True)
            path.parent.rmdir()
        except OSError:
            pass
    return remaining


def _atomic_write_toml(path: Path, data: dict[str, Any]) -> None:
    """Write `data` to `path` atomically via a 0600 temp file beside it."""
    atomic_write(path, lambda handle: tomli_w.dump(data, handle), mode=0o600, suffix=".toml")


def parse_cli_value(setting: Any, args: list[str]) -> object:
    """Parse one setting's CLI arguments: a str takes one value, an int is parsed, a bool is
    only `true`/`false`, and a list takes one item per argument (none yields an empty list)."""
    setting_type = setting.type
    setting_key = setting.key
    
    if setting_type is str:
        if len(args) != 1:
            raise UsageError(f"expected exactly one value for {setting_key}, got {len(args)}")
        return args[0]
    
    elif setting_type is int:
        if len(args) != 1:
            raise UsageError(f"expected exactly one value for {setting_key}, got {len(args)}")
        try:
            return int(args[0])
        except ValueError:
            raise UsageError(f"expected an integer for {setting_key}, got {args[0]!r}")
    
    elif setting_type is bool:
        if len(args) != 1:
            raise UsageError(f"expected exactly one value for {setting_key}, got {len(args)}")
        val = args[0].lower()
        if val == "true":
            return True
        elif val == "false":
            return False
        else:
            raise UsageError(f"expected 'true' or 'false' for {setting_key}, got {args[0]!r}")
    
    elif setting_type is list:
        return list(args)
    
    else:
        raise UsageError(f"unknown type for {setting_key}: {setting_type}")


def closest_key(key: str, declared: Mapping[str, Any]) -> str | None:
    """Find the closest key in declared settings using difflib.
    
    Returns the single closest match with cutoff 0.6, or None if no match.
    """
    matches = difflib.get_close_matches(key, declared.keys(), n=1, cutoff=0.6)
    return matches[0] if matches else None
