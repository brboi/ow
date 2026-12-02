"""Plugin loader and hook specifications."""

from __future__ import annotations

import re
import types
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal

import pluggy

from ow.core import config
from ow.errors import PluginError, UsageError

if TYPE_CHECKING:
    from ow.core.facts import RepoFacts
    from ow.core.stacks import MultiWorkspace
    from ow.core.workspace import Workspace

# Plugin names ow keeps for itself: `python.` and `run.` are the namespaces of the settings ow declares.
_RESERVED_NAMES = frozenset({"python", "run"})

# Hook markers for the "ow" project
hookspec = pluggy.HookspecMarker("ow")
hookimpl = pluggy.HookimplMarker("ow")


@dataclass(frozen=True, kw_only=True)
class Setting:
    """A named, typed setting a plugin declares."""

    key: str  # "<plugin>.<name>"
    type: type  # str | int | bool | list
    default: object | Callable[[Workspace], object] | None
    help: str
    # The value must differ across workspaces: when a new workspace's resolved value is still at
    # its default and equals another indexed workspace's, `ow init`/`ow add` write `<value>-N`
    # into its config. Only meaningful for `str` settings.
    unique: bool = False
    # Marks a setting that no longer exists: reading `key` from a config is an error naming
    # `renamed_to`. Such a setting has no value, is never listed, and cannot be set.
    renamed_to: str | None = None


@dataclass(frozen=True, kw_only=True)
class GeneratedFile:
    """A file a plugin contributes to the workspace or stack."""

    path: PurePosixPath  # workspace-relative or multi-stack-root-relative
    data: bytes
    mode: int = 0o644

    def __post_init__(self) -> None:
        if isinstance(self.path, str):
            object.__setattr__(self, "path", PurePosixPath(self.path))


@dataclass(frozen=True, kw_only=True)
class Diagnostic:
    """A diagnostic message from a plugin."""

    level: Literal["info", "warning", "error"]
    text: str


@dataclass(frozen=True, kw_only=True)
class KnownRepo:
    """A repo a plugin knows about by name."""

    name: str
    url: str


@dataclass(frozen=True, kw_only=True)
class ResolvedRepo:
    """One repo resolved from a target (PR, Runbot bundle, etc.)."""

    name: str
    url: str | None = None
    branch: str | None = None
    base: str | None = None
    remote: str | None = None
    fetch_ref: str | None = None  # e.g. "refs/pull/12345/head"
    commit: str | None = None  # optional exact SHA for detached checkout (e.g. Runbot base_match)
    explicit: bool = True  # False for auto-discovered companions/sisters that explicit targets override
    pr: str | None = None  # opaque PR identity, recorded in `branch.<b>.ow-pr` and compared as-is
    head_remote: str | None = None  # remote holding the PR head branch: "origin" or the fork owner's login
    head_url: str | None = None  # clone URL for `head_remote`, added to the bare when that remote is missing


@dataclass(frozen=True, kw_only=True)
class ResolvedSpec:
    """A workspace creation plan resolved from a spec (PR, bundle, URL, `@<base>`)."""

    name: str
    repos: tuple[ResolvedRepo, ...]
    source: str


@dataclass(frozen=True, kw_only=True)
class StackInfo:
    """What a plugin tells users about a stack: coordinated ports and a one-line display note."""

    ports: Mapping[str, int] = field(default_factory=dict)
    note: str | None = None


@dataclass(frozen=True, kw_only=True)
class RunCommand:
    """Command a plugin provides to execute a workspace via `ow run` or `ow stop`."""

    argv: tuple[str, ...]
    cwd: Path
    env: Mapping[str, str] = field(default_factory=dict)
    # True when the command itself starts background services and exits (see `ow_runner`)
    self_detaching: bool = False
    # a one-shot or interactive command: `ow run` keeps it attached even without `--foreground`
    foreground: bool = False


@dataclass(frozen=True, kw_only=True)
class StatusInfo:
    """External or service status contribution for `ow status` (e.g. GitHub PR, Runbot, Postgres)."""

    plugin: str
    scope: Literal["workspace", "repo", "external", "service"]
    subject: str  # what the line is about: a repo, PR, service or workspace name
    summary: str


@dataclass(frozen=True, kw_only=True)
class SandboxMounts:
    """Extra paths and environment variables a plugin needs inside `ow sandbox`."""

    ro_paths: tuple[Path, ...] = ()
    rw_paths: tuple[Path, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)


class CoreSpec:
    """Core hookspecs declared by ow.

    Error policy, stated per hook as **Propagates** or **Collected**:

    - **Propagates**: a raise aborts the command as a `PluginError` naming the plugin
      (exit 1); a `UsageError` raised by the hook keeps its own exit code (2).
    - **Collected**: a raise becomes a warning naming the plugin and the command
      continues with the other plugins' answers.

    Hooks that return `None` mean "nothing to say"; the first non-None answer wins for
    `first`-style hooks (`ow_runner`, `ow_stop`, ...), every answer is gathered otherwise.
    """

    @hookspec
    def ow_settings(self) -> list[Setting]:
        """Return this plugin's settings; every key must start with `<plugin name>.`.

        An off-prefix or duplicate key is a bug in the built-in plugin and aborts the command
        as a `PluginError`, so a plugin can never shadow another plugin's setting. A raise
        aborts the command.
        """

    @hookspec
    def ow_generated_files(
        self,
        ws: Workspace,
        answers: Answers,
        multi: MultiWorkspace | None,
    ) -> list[GeneratedFile | Diagnostic]:
        """Return generated files and optional diagnostic messages. Propagates."""

    @hookspec
    def ow_diagnostics(
        self, ws: Workspace, multi: MultiWorkspace | None
    ) -> list[Diagnostic]:
        """Return diagnostic messages. Collected: a raise becomes a warning, never an abort."""

    @hookspec
    def ow_known_repos(self) -> list[KnownRepo]:
        """Return known repos this plugin provides. Propagates."""

    @hookspec
    def ow_workspace_created(self, ws: Workspace) -> None:
        """Event: workspace was created. Propagates."""

    @hookspec
    def ow_refreshed(self, ws: Workspace, owned: tuple[PurePosixPath, ...]) -> None:
        """Event: refresh completed. owned is every path ow wrote or up-to-date. Propagates."""

    @hookspec
    def ow_resolve_spec(
        self,
        spec: str,
        known_repos: Mapping[str, KnownRepo],
        settings: Mapping[str, object],
    ) -> ResolvedSpec | None:
        """Resolve a spec string (e.g. `enterprise#123`, `@18.0`, a Runbot URL) to a workspace plan. Propagates."""

    @hookspec
    def ow_expand_workspace_repos(
        self,
        repos: tuple[ResolvedRepo, ...],
        known_repos: Mapping[str, KnownRepo],
        settings: Mapping[str, object],
    ) -> tuple[ResolvedRepo, ...] | None:
        """Optionally expand resolved repos with implicit companion repos (e.g. Odoo core). Propagates."""

    @hookspec
    def ow_runner(
        self,
        ws: Workspace | None,
        multi: MultiWorkspace | None,
        args: tuple[str, ...],
        answers: Answers,
    ) -> RunCommand | None:
        """Return the command `ow run` executes, or None. Propagates.

        Called with `ws` the workspace and `multi=None` for a mono-stack workspace. At a
        multi-stack root it is called first with `ws=None, multi=<root>`: an answer there is the
        command for the whole multi-stack workspace (`answers` is then bound to its first
        stack). With no such answer it is called once per stack with `ws=<stack>, multi=<root>`.

        ow decides how the command runs. By default it starts it in the background. A command
        with `self_detaching=True` "starts the services, then returns": ow runs it and leaves
        them running; under `ow run -fg` it then follows the files `ow_logs` returns and calls
        `ow_stop` when interrupted. A command with `foreground=True` (one-shot or interactive)
        always runs on the terminal.
        """

    @hookspec
    def ow_running(self, ws: Workspace) -> list[str] | None:
        """Return active background process/service descriptions for `ws` if managed by this plugin.

        Collected: a raise becomes a warning and the plugin counts as not running.
        """

    @hookspec
    def ow_stop(self, ws: Workspace | None, multi: MultiWorkspace | None) -> RunCommand | list[str] | None:
        """Stop what this plugin runs for `ws` (`ow stop`, and `ow run`'s exit for a self-detaching runner). Propagates.

        Same `ws`/`multi` convention as `ow_runner`: `ws=None, multi=<root>` first for the whole
        multi-stack workspace, else once per stack.
        """

    @hookspec
    def ow_stop_services(self, ws: Workspace | None) -> list[str] | None:
        """Stop shared global services managed by this plugin (`ow stop --services` / `--all`).

        Collected: a failing plugin is reported and the others are still stopped.
        """

    @hookspec
    def ow_logs(self, ws: Workspace | None, multi: MultiWorkspace | None) -> list[tuple[str, Path]] | None:
        """Return the `(label, log_path)` files `ow logs` shows or follows. Propagates.

        Same `ws`/`multi` convention as `ow_runner`; an empty list means "nothing from this plugin".
        """

    @hookspec
    def ow_before_run(
        self, ws: Workspace, workspaces: Sequence[Workspace]
    ) -> list[str | Diagnostic] | None:
        """Prepare shared local services before `ow run` starts `workspaces`; return info lines.

        A `Diagnostic` in the list is shown as a warning (level `warning`) or an info line.
        Collected: a failure warns without blocking the run.
        """

    @hookspec
    def ow_reset_run(
        self, ws: Workspace, answers: Answers
    ) -> list[str] | None:
        """Reset local runtime state (e.g. database, filestore) before `ow run --reset`; return info lines.

        Propagates. A plugin implementing this without `ow_reset_preview` is listed as `<plugin>: local state` in the confirmation prompt.
        """

    @hookspec
    def ow_reset_preview(self, ws: Workspace, answers: Answers) -> list[str] | None:
        """Describe what `ow_reset_run` would remove, one line each (e.g. `database odoo@localhost:5433/rev`, `filestore <path>`); called before the confirmation prompt.

        Propagates: a failing preview aborts `--reset` rather than letting the user confirm blind. Return None or an empty list when there is nothing to remove.
        """

    @hookspec
    def ow_status(
        self,
        ws: Workspace | None,
        facts: Sequence[RepoFacts],
        spec: str | None,
        offline: bool,
        known_repos: Mapping[str, KnownRepo],
        settings: Mapping[str, object],
    ) -> list[StatusInfo]:
        """Return external status contributions for a workspace or an external spec (PR, Runbot URL).

        Collected: a raise becomes a warning and the plugin contributes nothing.
        """

    @hookspec
    def ow_multi_workspace_files(
        self,
        multi: MultiWorkspace,
        answers: Answers,
    ) -> list[GeneratedFile | Diagnostic]:
        """Return generated files for a multi-stack workspace (written in `multi.root`).

        `answers` is bound to the first stack of `multi`; ask about another with
        `answers.for_workspace(stack)`. Not called when `multi` has no stack. Propagates.
        """

    @hookspec
    def ow_stack_values(
        self,
        ws: Workspace | None,
        ws_values: Mapping[str, object],
        siblings: Sequence[Workspace],
        global_settings: Mapping[str, object],
        repo_paths: Sequence[Path] | None,
        repo_names: Sequence[str] | None,
    ) -> dict[str, object] | None:
        """Return the settings to pin explicitly for a stack (e.g. database name, coordinated ports). Propagates.

        `ws` is the existing workspace being promoted to a stack (None for a new stack),
        `ws_values` the stack's own explicit settings (which must not be overridden),
        `siblings` the stacks already on disk next to it.
        """

    @hookspec
    def ow_stack_info(self, ws: Workspace) -> StackInfo | None:
        """Return the ports and display note users see for `ws` (`ow ls`, `ow status`, `ow run`). Propagates."""

    @hookspec
    def ow_is_base_branch(self, repo: str, branch: str) -> bool | None:
        """Return True if `branch` on `repo` is an upstream base series (checked out detached). Propagates."""

    @hookspec
    def ow_infer_base(self, repo: str, branch: str) -> str | None:
        """Infer the base (e.g. `origin/17.0`) of a branch created outside ow, from its name. First answer wins. Propagates."""

    @hookspec
    def ow_sandbox_mounts(self, ws: Workspace, answers: Answers) -> SandboxMounts | None:
        """Return extra sandbox mounts and environment variables needed for `ws`, or None. Propagates."""


class Plugins:
    """Manages plugin registry and hooks."""

    def __init__(self, pm: pluggy.PluginManager, names: tuple[str, ...]) -> None:
        self.pm = pm
        self.names = names

    def _global_enabled_flags(self) -> Mapping[str, object]:
        """Read `<name>.enabled` overrides from global config."""
        from ow.core.paths import global_config

        declared = {
            f"{name}.enabled": Setting(key=f"{name}.enabled", type=bool, default=True, help="")
            for name in self.names
        }
        try:
            return config.read_global(global_config(), declared).values
        except (OSError, config.UsageError):
            return {}

    def is_enabled(self, name: str, ws: Workspace | None = None) -> bool:
        """Whether plugin `name` is enabled for `ws` (or globally when `ws` is None)."""
        return self._enabled_predicate(ws)(name)

    def settings(self) -> tuple[Setting, ...]:
        """Return all settings from all plugins, in order.

        Includes a synthesized `<name>.enabled` (bool, default True) for each plugin. A setting
        whose key is not prefixed `<plugin name>.`, or that an earlier plugin already
        declared, is a bug in that built-in plugin and raises a `PluginError`.
        """
        from ow.core.launch import SETTINGS as RUN_SETTINGS
        from ow.specs.python_env import SETTINGS as PYTHON_SETTINGS

        result: list[Setting] = [*PYTHON_SETTINGS, *RUN_SETTINGS]
        seen: set[str] = {setting.key for setting in result}
        impls = self.pm.hook.ow_settings.get_hookimpls()
        impl_to_name = {impl.plugin: self.pm.get_name(impl.plugin) for impl in impls}

        for name in self.names:
            enabled = Setting(
                key=f"{name}.enabled",
                type=bool,
                default=True,
                help=f"Enable or disable the {name} plugin",
            )
            result.append(enabled)
            seen.add(enabled.key)
            prefix = f"{name}."

            for impl in impls:
                if impl_to_name[impl.plugin] != name:
                    continue
                try:
                    plugin_settings = impl.function()
                except PluginError:
                    raise
                except Exception as e:
                    raise PluginError(name, "ow_settings", e) from e
                if plugin_settings is not None and not isinstance(plugin_settings, (list, tuple)):
                    raise PluginError(
                        name, "ow_settings", f"expected a list of Setting, got {type(plugin_settings).__name__}"
                    )
                for setting in plugin_settings or ():
                    if not isinstance(setting, Setting):
                        raise PluginError(
                            name, "ow_settings", f"expected a list of Setting, got {type(setting).__name__}"
                        )
                    if not setting.key.startswith(prefix) or len(setting.key) == len(prefix):
                        raise PluginError(
                            name, "ow_settings", f"setting {setting.key!r} must start with {prefix!r}"
                        )
                    if setting.key in seen:
                        raise PluginError(name, "ow_settings", f"setting {setting.key!r} is already declared")
                    seen.add(setting.key)
                    result.append(setting)

        return tuple(result)

    def diagnostics(
        self, ws: Workspace, multi: MultiWorkspace | None = None
    ) -> tuple[tuple[tuple[str, tuple[Diagnostic, ...]], ...], tuple[str, ...]]:
        """Collect `ow_diagnostics` as `(per-plugin diagnostics, warnings)`; a plugin that fails never aborts.

        `ow_diagnostics` is a *collected* hook: a raise, or an answer that is not a list of
        `Diagnostic`, becomes one warning naming the plugin and the other plugins still answer.
        Plugins that report nothing are omitted. Every caller (session, refresh) goes through
        here so the policy is the same everywhere.
        """
        found: list[tuple[str, tuple[Diagnostic, ...]]] = []
        warnings: list[str] = []
        for name, result in self.call("ow_diagnostics", ws, errors="collect", multi=multi):
            if isinstance(result, PluginError):
                warnings.append(f"{name}: ow_diagnostics failed: {result.cause}")
            elif not isinstance(result, list) or not all(isinstance(d, Diagnostic) for d in result):
                warnings.append(
                    f"{name}: ow_diagnostics failed: expected a list of Diagnostic, "
                    f"got {type(result).__name__}"
                )
            elif result:
                found.append((name, tuple(result)))
        return tuple(found), tuple(warnings)

    def _ordered_impls(self, hook: str) -> list[tuple[str, Any]]:
        """Return `(plugin_name, hookimpl)` pairs ordered by `self.names`."""
        hook_method = getattr(self.pm.hook, hook, None)
        if hook_method is None:
            return []
        order = {name: idx for idx, name in enumerate(self.names)}
        pairs: list[tuple[str, Any]] = []
        for impl in hook_method.get_hookimpls():
            name = self.pm.get_name(impl.plugin)
            if name is not None:
                pairs.append((name, impl))
        pairs.sort(key=lambda item: order.get(item[0], len(order)))
        return pairs

    def _enabled_predicate(self, ws: Workspace | None) -> Callable[[str], bool]:
        """Return a predicate checking whether a plugin name is enabled for `ws` (or globally)."""
        if ws is not None:
            return lambda name: bool(ws.settings.get(f"{name}.enabled", True))
        enabled_flags = self._global_enabled_flags()
        return lambda name: bool(enabled_flags.get(f"{name}.enabled", True))

    def _enabled_impls(self, hook: str, ws: Workspace | None) -> Iterator[tuple[str, Any]]:
        """Yield `(plugin_name, hookimpl)` for the plugins enabled for `ws` (or globally), in plugin order."""
        is_enabled = self._enabled_predicate(ws)
        for name, impl in self._ordered_impls(hook):
            if is_enabled(name):
                yield name, impl

    def _bind_kwargs(
        self,
        impl: Any,
        ws: Workspace | None,
        kwargs: Mapping[str, Any],
        *,
        extra: Mapping[str, Any] | None = None,
        scope: Workspace | None = None,
    ) -> dict[str, Any]:
        """The keyword arguments `impl` declares; `answers` is bound to `scope`, else to `ws`."""
        answers_for = scope if scope is not None else ws
        impl_kwargs: dict[str, Any] = {}
        for arg in (*impl.argnames, *impl.kwargnames):
            if extra and arg in extra:
                impl_kwargs[arg] = extra[arg]
            elif arg in kwargs:
                impl_kwargs[arg] = kwargs[arg]
            elif arg == "ws":
                impl_kwargs[arg] = ws
            elif arg == "answers" and answers_for is not None:
                impl_kwargs[arg] = Answers(self, answers_for)
        return impl_kwargs

    @staticmethod
    def _invoke(name: str, impl: Any, hook: str, impl_kwargs: Mapping[str, Any]) -> object:
        """Run one implementation; a plain exception becomes a `PluginError` naming `name`."""
        try:
            return impl.function(**impl_kwargs)
        except (PluginError, UsageError):
            raise
        except Exception as e:
            raise PluginError(name, hook, e) from e

    def call(
        self,
        hook: str,
        ws: Workspace | None = None,
        *,
        errors: Literal["raise", "collect"] = "raise",
        **kwargs: Any,
    ) -> list[tuple[str, object]]:
        """Call a hook on all enabled plugins.

        Returns (plugin_name, result) tuples in tuple order.
        Skips disabled plugins (checks workspace settings or global layer).
        With errors="raise" (default), raises on first PluginError (and propagates UsageError).
        With errors="collect", collects (name, PluginError(...)) and continues.
        Drops None results.
        """
        result: list[tuple[str, object]] = []

        for name, impl in self._enabled_impls(hook, ws):
            try:
                ret = self._invoke(name, impl, hook, self._bind_kwargs(impl, ws, kwargs))
            except (PluginError, UsageError) as e:
                if errors == "raise":
                    raise
                # Keep an existing PluginError unchanged (original plugin name and cause)
                result.append((name, e if isinstance(e, PluginError) else PluginError(name, hook, e)))
                continue
            if ret is not None:
                result.append((name, ret))

        return result

    def implementers(self, hook: str, ws: Workspace | None = None) -> tuple[str, ...]:
        """Names of the plugins enabled for `ws` (or globally) that implement `hook`, in plugin order."""
        return tuple(name for name, _impl in self._enabled_impls(hook, ws))

    def first_with_name(
        self, hook: str, ws: Workspace | None = None, *, scope: Workspace | None = None, **kwargs: Any
    ) -> tuple[str, object] | None:
        """Return `(plugin_name, answer)` for the first non-None answer of `hook`, else None.

        The hook receives `ws`. `scope` is the workspace whose settings decide which plugins are
        enabled and that `answers` is bound to, when that is not `ws` itself (a hook called
        with `ws=None` for a multi-stack root: its first stack).
        """
        context = scope if scope is not None else ws
        for name, impl in self._enabled_impls(hook, context):
            ret = self._invoke(name, impl, hook, self._bind_kwargs(impl, ws, kwargs, scope=context))
            if ret is not None:
                return name, ret
        return None

    def first(self, hook: str, ws: Workspace | None = None, **kwargs: Any) -> object | None:
        """Return the first non-None answer of `hook` among enabled plugins, in plugin order.

        Stops at that answer: later implementations do not run. Enablement and error
        semantics are those of `call` with errors="raise".
        """
        hit = self.first_with_name(hook, ws=ws, **kwargs)
        return hit[1] if hit is not None else None

    def pipe(
        self,
        hook: str,
        arg_name: str,
        value: Any,
        ws: Workspace | None = None,
        **kwargs: Any,
    ) -> Any:
        """Pass `value` sequentially through enabled implementations of `hook` in plugin order.

        Each non-None return value replaces `value` for the next implementation.
        """
        current = value

        for name, impl in self._enabled_impls(hook, ws):
            impl_kwargs = self._bind_kwargs(impl, ws, kwargs, extra={arg_name: current})
            ret = self._invoke(name, impl, hook, impl_kwargs)
            if ret is not None:
                current = ret

        return current

    def answers(self, ws: Workspace) -> Answers:
        """Return the `answers` callable for `ws`: collects answers to a hook, skipping disabled plugins.

        The returned callable takes a hook name and returns a list of results in tuple order.
        It skips disabled plugins and turns raises into PluginError naming the answering plugin.
        """
        return Answers(self, ws)


class Answers:
    """What a plugin gets as `answers`: `answers("hook")` lists every enabled plugin's answer for one workspace.

    `for_workspace(other)` is the same callable bound to another workspace of the same
    session (e.g. a sibling stack), so plugin helpers can ask about it.
    """

    def __init__(self, plugins: Plugins, ws: Workspace) -> None:
        self._plugins = plugins
        self._ws = ws

    def __call__(self, hook_name: str, **kwargs: Any) -> list:
        return [result for _name, result in self._plugins.call(hook_name, ws=self._ws, **kwargs)]

    def implementers(self, hook_name: str) -> tuple[str, ...]:
        """Names of the plugins enabled for this workspace that implement `hook_name`."""
        return self._plugins.implementers(hook_name, self._ws)

    def for_workspace(self, ws: Workspace) -> Answers:
        """Return the same callable bound to `ws`."""
        return Answers(self._plugins, ws)


_PLUGIN_NAME = re.compile(r"[A-Za-z0-9_-]+")


def _valid_plugin_name(name: str) -> bool:
    """A plugin name is a bare TOML key (it prefixes the plugin's settings and its config table)."""
    return _PLUGIN_NAME.fullmatch(name) is not None


def load_plugins(builtins: tuple[tuple[str, types.ModuleType], ...] | None = None) -> Plugins:
    """Load and register the built-in plugins and the shared specs.

    Raises PluginError when a plugin's hook implementations are invalid.
    """
    from ow.plugins import builtin_plugins
    from ow.specs.editors import EditorsSpec
    from ow.specs.python_env import PythonEnvSpec
    from ow.specs.services import ServicesSpec

    if builtins is None:
        builtins = builtin_plugins()

    pm = pluggy.PluginManager("ow")
    for spec in (CoreSpec, PythonEnvSpec, EditorsSpec, ServicesSpec):
        pm.add_hookspecs(spec)

    names = []
    for name, _module in builtins:
        if not _valid_plugin_name(name) or name in _RESERVED_NAMES:
            raise PluginError(name, "register", "plugin name must match [A-Za-z0-9_-]+ and not be reserved by ow")
    for name, module in builtins:
        names.append(name)
        try:
            pm.register(module, name=name)
        except (pluggy.PluginValidationError, ValueError) as e:
            raise PluginError(name, "register", str(e)) from e

    # Hookimpls whose name matches no spec surface here
    try:
        pm.check_pending()
    except pluggy.PluginValidationError as e:
        raise PluginError(pm.get_name(e.plugin), "check_pending", str(e)) from e

    return Plugins(pm, tuple(names))
