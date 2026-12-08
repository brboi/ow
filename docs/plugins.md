# Plugins

ow is built from plugins. A plugin is a Python module whose `@hookimpl` functions ow calls at defined moments: to declare settings, generate files, resolve specs, run a workspace, report status and more. Every plugin is built in: it ships in `ow.plugins` and `builtin_plugins()` lists it, in order.

This page documents that internal architecture. It is not a public API. ow loads no plugin from a repo or from an installed package, so there is nothing to trust, no API version and no stability promise: hooks and records change with ow. The built-ins import hooks, records, errors and helpers only from `ow.plugin_api`, never from `ow.core.*` or `ow.specs.*`. `src/tests/plugins/test_builtin_imports.py` enforces that boundary.

- [Built-in plugins](#built-in-plugins)
- [Conventions](#conventions)
- [Settings](#settings)
- [Hook reference](#hook-reference)
- [Data records](#data-records)

## Built-in plugins

Plugins run in this order. The order matters for `pipe` and `first` hooks: `odoo` comes before `runbot`, so companion repos are expanded before Runbot pins them.

| Plugin | What it does |
|---|---|
| `mise` | Builds the shared virtualenv and wraps commands with `mise exec`. Writes `mise/conf.d/00-ow.toml`. Needs mise ≥ 2026.8.13 |
| `odoo` | Detects the Odoo core. Writes `odoorc` (`addons_path`, `upgrade_path`), `odools.toml`, `pyrightconfig.json` and `requirements-dev.txt`. Expands `@<base>` specs and companion repos, infers a branch's base from its name, allocates ports, provides the `ow run` runner and `--reset` |
| `postgres` | Starts the shared PostgreSQL and pgweb containers and answers `database_service` |
| `mailsink` | Starts the shared Mailpit container and answers `smtp_service` |
| `github` | Resolves PR specs and sister PRs, reports PR status. Needs `gh` |
| `runbot` | Resolves Runbot URLs, pins companion repos to the commit Runbot built against, reports build status |
| `vscode` | Writes `.vscode/settings.json`, `.vscode/launch.json` and `<workspace>.code-workspace` |
| `zed` | Writes `.zed/settings.json` and `.zed/debug.json` |
| `local` | Copies `~/.config/ow/local` into a new workspace's `.local/` |
| `sandbox` | Declares the `sandbox.*` settings for [`ow sandbox`](commands.md#ow-sandbox) |

The files each plugin writes are in [Generated files](files.md). The settings are in [Configuration](configuration.md#settings).

**Base inference (`odoo`).** A branch with no recorded `ow-base` takes its base from its name when the repo is an Odoo repo and the name starts with a series: `17.0-fix` gives `origin/17.0`, `saas-18.2-fix` gives `origin/saas-18.2`, `master-fix` gives `origin/master`. The series must exist as `origin/<series>` in the bare repo, which ow reads and never fetches. `ow status` marks such a base `(inferred)`. `ow rebase` records it when it adopts the branch ([`ow rebase`](commands.md#ow-rebase)).

## Conventions

- A hook implementation declares **any subset** of the hook's arguments, by name: `ow_generated_files(ws)`, not the full `(ws, answers, multi)`.
- A parameter with a default value is passed too when the hook has an argument of that name (`multi=None`). Otherwise it keeps its default.
- Returning `None` means "nothing to say".
- Hooks are plain module-level functions. The module itself is the plugin.
- A plugin's name prefixes its settings and names its `[<name>]` config table. It matches `[A-Za-z0-9_-]+`. `python` and `run` are reserved: ow declares the `python.*` and `run.*` settings itself.

## Settings

A plugin declares settings from `ow_settings` and reads them from `ws.settings`:

```python
Setting(key="odoo.http_port", type=int, default=8069, help="…", unique=False)
```

- **Prefix.** Every key starts with `<plugin name>.`. A key outside the prefix, or one that is already declared, is a bug in the built-in plugin: it aborts the command as a `PluginError`. A plugin can never shadow another plugin's setting. The `python.` and `run.` prefixes belong to ow.
- **`enabled`.** ow synthesizes `<plugin name>.enabled` (bool, default `true`) for every plugin. A plugin does not declare it. When it is `false` for a workspace, none of the plugin's hooks run there.
- **Types.** `str`, `int`, `bool` or `list`. A config value of the wrong type keeps the default and warns.
- **Default.** A value, or a function of the `Workspace` (`odoo.db_name` defaults to the workspace name). The function's result is `None` where there is no workspace.
- **`unique=True`**, meaningful for `str` only. The value must differ across workspaces. When ow creates a workspace or stack whose value is still the default and equals what another indexed workspace resolves to, it writes `<value>-2` (next free suffix) into the new config. A value the user set is never changed.
- **`renamed_to="<new key>"`** marks a setting that no longer exists. A config that still sets it is refused with `<key> was renamed to <new key>`. The setting has no value, is never listed and cannot be set. The `mise` plugin uses it for `mise.python` and `mise.shared_venv`.
- **Explicit or default.** `ws.is_explicit("odoo.http_port")` is true when any config layer set the key. `ws.origins` maps each explicit key to its layer (`global`, `workspace`, `stack`). A plugin that takes values from a service fills only the settings the user left at their default. An explicit value, even one equal to the default, always wins.

Users set them with `ow config set`. See [Configuration](configuration.md). A key no plugin declares stays in the config file: [Unknown keys](configuration.md#unknown-keys-and-wrong-types).

## Hook reference

Plugins run in the order of the [built-in table](#built-in-plugins). A plugin is skipped for a workspace where `<name>.enabled` is false.

**Call style**

- **call**: every enabled plugin is called, in plugin order. `None` answers are dropped and the others are gathered.
- **first**: plugins are called in order until one answers non-`None`. That answer wins and later plugins are not called.
- **pipe**: one value is threaded through every plugin in order. Each non-`None` return replaces it for the next.
- **answers**: the core does not call the hook directly. A consumer asks `answers("hook_name")` and gets every enabled plugin's answer for one workspace.

**Error policy**

- **Propagates**: an exception aborts the command as `plugin <name> failed in <hook>: …` (exit 1). A `UsageError` raised by the hook keeps its own exit code (2).
- **Collected**: an exception becomes a warning naming the plugin. The command continues with the other plugins' answers.

**Arguments.** `ws` is the `Workspace` (a workspace or one stack). `multi` is a `MultiWorkspace` when the command runs at a multi-stack root. `answers` is injected when you declare it and a workspace is known. `answers("python_environment")` returns every enabled plugin's answer for that workspace. `answers.for_workspace(other_ws)` binds it to another workspace of the same session, such as a sibling stack. `answers.implementers("hook")` lists the enabled plugins that implement a hook.

`ow_multi_workspace_files` is the one hook that gets `answers` without a `ws`. Its `answers` is bound to the first stack of `multi`. It is not called for a root without stacks.

### Core hooks

| Hook → returns | Called when | Style | Errors |
|---|---|---|---|
| `ow_settings()` → `list[Setting]` | ow collects the plugins' settings (loading, `ow config`, every command) | call | Propagates |
| `ow_generated_files(ws, answers, multi)` → `list[GeneratedFile \| Diagnostic]` | Every refresh of a workspace or stack | call | Propagates |
| `ow_diagnostics(ws, multi)` → `list[Diagnostic]` | Opening a session and every refresh | call | Collected |
| `ow_known_repos()` → `list[KnownRepo]` | Resolving a repo name or spec, `ow repo add`, completion | call | Propagates |
| `ow_workspace_created(ws)` → `None` | After `ow init` or `ow add` creates a workspace or stack | call | Propagates |
| `ow_refreshed(ws, owned)` → `None` | After a refresh. `owned` is every path ow wrote or found up to date | call | Propagates |
| `ow_resolve_spec(spec, known_repos, settings)` → `ResolvedSpec \| None` | Resolving each item of a spec (`enterprise#123`, `@18.0`, a URL) | first | Propagates |
| `ow_expand_workspace_repos(repos, known_repos, settings)` → `tuple[ResolvedRepo, ...] \| None` | After resolving, to add companion repos (the Odoo core next to an addon PR) | pipe | Propagates |
| `ow_runner(ws, multi, args, answers)` → `RunCommand \| None` | `ow run`. `args` are the extra arguments | first | Propagates |
| `ow_running(ws)` → `list[str] \| None` | Asking whether a plugin-managed process runs: `ow run` (keep or restart a running stack, refuse `-fg` on it, follow a self-detaching run), `ow stop`, `ow logs -f`, `ow rm` | call | Collected. A warning names the plugin and it counts as not running |
| `ow_stop(ws, multi)` → `RunCommand \| list[str] \| None` | `ow stop`, the restart of a running stack by `ow run`, and the end of an attached self-detaching `ow run -fg`. A `RunCommand` is executed, a list of lines is printed | first | Propagates |
| `ow_stop_services(ws)` → `list[str] \| None` | `ow stop --services` and `--all`. `ws` is `None` | call | Collected |
| `ow_logs(ws, multi)` → `list[tuple[str, Path]] \| None` | `ow logs`, and the follow of an attached self-detaching `ow run -fg`. `(label, log_path)` pairs | first | Propagates |
| `ow_before_run(ws, workspaces)` → `list[str \| Diagnostic] \| None` | Before `ow run` and `ow sandbox` start. Prepares shared services and returns info lines; a `warning` `Diagnostic` is shown as a warning | call | Collected. It warns and the run goes on |
| `ow_reset_preview(ws, answers)` → `list[str] \| None` | `ow run --reset`, before the confirmation: one line per thing `ow_reset_run` removes | call | Propagates. A failing preview aborts `--reset` |
| `ow_reset_run(ws, answers)` → `list[str] \| None` | `ow run --reset`, once confirmed. Removes local runtime state and returns info lines. Without `ow_reset_preview`, the confirmation lists `<plugin>: local state` | call | Propagates |
| `ow_status(ws, facts, spec, offline, known_repos, settings)` → `list[StatusInfo]` | `ow status`. For `ow status SPEC`, `ws` is `None` and `spec` is set | call | Collected. It contributes nothing |
| `ow_stack_values(ws, ws_values, siblings, global_settings, repo_paths, repo_names)` → `dict[str, object] \| None` | Creating a stack, or converting a mono-stack workspace with `ow init --multi-stack --move-existing-to`: settings to pin explicitly (coordinated ports, database name) | call | Propagates |
| `ow_stack_info(ws)` → `StackInfo \| None` | Showing a stack (`ow ls`, `ow status`, `ow run`): ports and a note. The `http` port gives the URL `ow run` and `ow status` print | call, merged | Propagates |
| `ow_is_base_branch(repo, branch)` → `bool \| None` | Deciding whether a branch is an upstream series, checked out detached | first | Propagates |
| `ow_infer_base(repo, branch)` → `str \| None` | Opening a workspace, for each branch with no recorded `ow-base`: the base (`origin/17.0`) its name implies | first | Propagates |
| `ow_sandbox_mounts(ws, answers)` → `SandboxMounts \| None` | `ow sandbox`: extra mounts and variables. Experimental | call, merged | Propagates |
| `ow_multi_workspace_files(multi, answers)` → `list[GeneratedFile \| Diagnostic]` | Every refresh of a multi-stack root: files written at the root | call | Propagates |

Details worth knowing:

- **`ow_generated_files`** returns `GeneratedFile`s (path relative to the workspace root, bytes, mode) and optionally `Diagnostic`s. Ownership, the lock and "never overwrite a hand edit" are ow's job ([Generated files](files.md)).
  - Two plugins producing one path, an absolute path, a path escaping the workspace, or `.ow/config.toml` and the lock are errors.
  - A `Diagnostic` of level `error` blocks the whole refresh: nothing is written and the exit code is 1. A `warning` is printed. An `info` shows in `ow status` as `# <plugin>: <text>`.
- **`ow_status`** returns `StatusInfo(plugin=…, scope=…, subject=…, summary=…)`. `scope` is `workspace`, `repo`, `external` or `service`. Network lookups must honour `offline`.
- **`ow_stack_values`** answers are merged in plugin order. A key already present is never overridden, whether it is the user's or an earlier plugin's. **`ow_stack_info`** answers are merged: `ports` are combined and `note`s are joined with `, `.
- **`ow_resolve_spec`** returns `ResolvedSpec(name, repos, source)` for a spec it recognises and `None` for the rest. `ow_expand_workspace_repos` receives and returns the tuple of `ResolvedRepo`s.
- **`ow_infer_base`** must not touch the network: ow calls it whenever it opens a workspace.
- **Files a plugin generates inside a repo's worktree** must be gitignored, or git reports them as untracked. If a tool of the repo rewrites one, it no longer matches ow's bytes and becomes `yours` ([Generated files](files.md)). ow then leaves it alone until it is deleted.

### Run, stop and logs: one hook per subject

`ow_runner`, `ow_stop` and `ow_logs` take `(ws, multi)`:

| Where | Call |
|---|---|
| Mono-stack workspace | `ws=<workspace>, multi=None` |
| Multi-stack root | First `ws=None, multi=<root>`. An answer there covers the whole workspace. With none, once per stack: `ws=<stack>, multi=<root>` |
| A stack addressed alone | `ws=<stack>, multi=<root>` |

At the root, `answers` is bound to the first stack.

**How `ow run` runs a `RunCommand`.** The command is what the plugin hands over; ow decides the rest:

- **Background by default.** ow starts the command detached, tracks its pid and log under `.ow/run/` and `.ow/logs/`, and returns. `ow run -fg` keeps it attached to the terminal instead.
- **`foreground=True`** marks a one-shot or interactive command (the `odoo` runner sets it for an `odoo-bin` subcommand such as `shell`, and for `--stop-after-init`). ow always runs it attached, even without `-fg`, and beside a stack that is already running.
- **`self_detaching=True`** means: this command starts background services, then exits.
  - By default ow runs it, waits for it to exit and reports the stack as `started`.
  - Under `-fg`, ow runs it, then follows the files `ow_logs` returns, as `ow logs -f` does (the last 50 lines first). It stops following when `ow_running` reports nothing, or on Ctrl+C. Then it calls `ow_stop`. Without `ow_running`, only Ctrl+C ends the follow.
  - If the start fails, ow exits with the start's exit code. Under `-fg` it calls `ow_stop` first. Ctrl+C exits 130.
- **An attached `RunCommand` gets ow's terminal.** Ctrl+C reaches it too. The first Ctrl+C only makes ow keep waiting, so the command can tear down. A second one terminates it (SIGTERM, then SIGKILL after a few seconds). An interrupted run exits 130.
- **Idempotent.** A stack that already runs, as `ow_running` or the tracked pid says, is kept and reported. With arguments or `--reset`, ow stops it (with `ow_stop` for what a plugin runs, after `run.stop_timeout` for a tracked process) and starts it again.
- **`run.command` and `run.args`.** For one stack, a `run.command` setting replaces whatever `ow_runner` would answer, and `ow_runner` is not called. `run.args` go before the arguments of the `ow run` invocation and reach every runner. A runner that answers at the multi-stack root as a whole (`ws=None`) gets neither `run.args` nor the `OW_*` variables.
- **Environment.** `RunCommand.env` is laid over the `OW_*` variables ow exports to every command it launches per stack, and over ow's own environment. The `RunCommand.env` value wins on a clash. The `env` of `python_environment` answers is **not** applied: put what the command needs in `RunCommand.env`. The variables are listed under [`ow exec`](commands.md#ow-exec).
- **`ow_logs`** returns log files only. ow shows or follows them for `-f` and `-n`, which a command could not honour. An empty list means "nothing from this plugin", like `None`: `ow logs` then shows `.ow/logs`.
- **`ow_stop`** returns a `RunCommand` that ow executes, or lines that ow prints. A `RunCommand`'s exit code becomes ow's exit code.

### Shared specs

Six more hooks let plugins cooperate without knowing each other. All are **answers**-style: consumers call `answers("<name>")`. An exception propagates.

| Hook → returns | Consumed by | Merge |
|---|---|---|
| `python_environment(ws)` → `PythonEnvironment \| None` | `ow run`, `ow exec`, the venv resolution, `resolve_stack_python` | `path`, `requirements`, `postinstall` concatenated. `env`, `env_paths`, `aliases`: the later answer wins per key. `python` and `venv_key`: the later non-`None` wins |
| `python_bootstrap(ws, venv, log_to_stderr)` → `bool \| None` | The venv preparation of `ow run` and `ow exec` | The plugin that builds the interpreter and the virtualenv at `venv.path` returns `True`. Others return `None`. ow checks afterwards that the venv exists |
| `python_wrap(ws, argv)` → `tuple[str, ...] \| None` | `ow exec` and the runner, where ow finds no virtualenv | The first answer is used. It returns `argv` prefixed to run inside the environment the plugin manages |
| `editors_contribution(ws, answers)` → `EditorContribution \| None` | `vscode`, `zed` | `launches` concatenated. `excludes` concatenated and deduplicated. `language_servers` merged per server and key, later wins. `python`: the later non-`None` wins |
| `database_service(ws)` → `DatabaseService \| None` | `odoo`, which fills `odoo.db_*` left at their default. ow itself, for the `OW_DB_*` variables | The consumer decides. Both take the first |
| `smtp_service(ws)` → `SmtpService \| None` | `odoo`, which fills `odoo.smtp_*` left at their default. ow itself, for the `OW_SMTP_*` variables | The consumer decides. Both take the first |

`PythonEnvironment` paths are relative to the workspace root. ow computes the virtualenv once, from the merged answers, and the generated files, the runner and `ow exec` all use that result. The version comes from `python.version`, bounded by `PythonEnvironment.python`. The venv is shared under `$XDG_DATA_HOME/ow/venvs` only when `python.shared_venv` is true **and** an enabled plugin implements `python_bootstrap` (today `mise`). Otherwise it is `<workspace>/.venv`.

`resolve_stack_python(ws, answers)` gives a stack's interpreter path. `answers` is the one ow hands to your hook. `ws` may be a sibling stack. `workspace_venv(ws, env, *, shareable=True)` resolves a `WorkspaceVenv` from a merged `PythonEnvironment`.

## Data records

Exported by `ow.plugin_api`. All are immutable dataclasses with **keyword-only** fields. Build them as `Setting(key=…, type=…)`, never positionally. Fields appear in declaration order. `= x` is a default:

| Record | Fields |
|---|---|
| `Setting` | `key`, `type`, `default`, `help`, `unique = False`, `renamed_to = None` |
| `GeneratedFile` | `path` (a `str` or `PurePosixPath`, relative), `data: bytes`, `mode = 0o644` |
| `Diagnostic` | `level` (`"info"`, `"warning"` or `"error"`), `text` |
| `KnownRepo` | `name`, `url` |
| `ResolvedRepo` | `name`, `url = None`, `branch = None`, `base = None`, `remote = None`, `fetch_ref = None`, `commit = None`, `explicit = True`, `pr = None`, `head_remote = None`, `head_url = None` |
| `ResolvedSpec` | `name`, `repos: tuple[ResolvedRepo, ...]`, `source` |
| `StackInfo` | `ports = {}`, `note = None` |
| `RunCommand` | `argv: tuple[str, ...]`, `cwd: Path`, `env = {}`, `self_detaching = False`, `foreground = False` |
| `StatusInfo` | `plugin`, `scope`, `subject`, `summary` |
| `SandboxMounts` | `ro_paths = ()`, `rw_paths = ()`, `env = {}` |
| `PythonEnvironment` | `env = {}`, `env_paths = {}`, `path = ()`, `python = None` (supported `((min major, minor), (max major, minor))`), `venv_key = None`, `requirements = ()`, `postinstall = ()`, `aliases = {}` |
| `EditorContribution` | `launches = ()`, `language_servers = {}`, `excludes = ()`, `python = None` |
| `DebugLaunch` | `name`, `program: Path`, `args`, `cwd: Path`, `env` |
| `DatabaseService` | `host`, `port`, `user`, `password`, `web_url = None`, `drop = None` (callable dropping a database), `admin_user = ""`, `admin_password = ""`, `container = None` (a `ContainerAddress`) |
| `ContainerAddress` | `network`, `host`, `port`: how a container attached to `network` reaches a service that runs in a container |
| `SmtpService` | `host`, `port`, `web_url = None` |
| `WorkspaceVenv` | `python_version`, `path`, `diagnostics = ()`. `is_local(ws)` |

`ResolvedRepo.head_remote` names the remote that holds a PR's head branch (`origin`, or the fork owner's login). `head_url` is the clone URL ow adds to the bare when that remote is missing.

What plugins receive. These are read-only keyword-only dataclasses:

| Record | Fields |
|---|---|
| `Workspace` | `root: Path`, `name`, `repos: tuple[Repo, ...]`, `settings` (mapping), `is_stack`, `origins`. `is_explicit(key)` |
| `Repo` | `name`, `path` (the worktree), `branch` (`None` = detached), `base` |
| `MultiWorkspace` | `root`, `name`, `stacks: tuple[Workspace, ...]` |
| `RepoFacts` | `name`, `path`, `bare`, `remotes`, `head`, `branch`, `upstream`, `upstream_ab`, `base`, `default_base`, `explicit_base`, `operation`, `modified`, `untracked`, `problem`, `unpushed_upstream = None`, `inferred_base = None`, `upstream_unset = False` |
| `Answers` | Callable `answers("hook")` → `list`. `for_workspace(ws)`, `implementers("hook")` |

Errors: `UsageError` (exit 2: a mistake the user can fix) and `PluginError` (exit 1). Raise `UsageError("message")` for a clean one-line error. Any other exception is reported as a `PluginError` naming the plugin and the hook.

Helpers: `hookimpl`, `resolve_stack_python(ws, answers)`, `workspace_venv(ws, env, *, shareable=True)`, `detect_container_engine()` (`docker`, `podman` or `None`) and `is_port_free(port, host="127.0.0.1")`.
