# Generated files

ow generates and maintains a set of workspace files: Odoo config, Python environment and IDE settings. It tracks what it wrote and never overwrites a hand edit. A refresh never deletes a file.

## Where ow keeps its files

| Path | What |
|---|---|
| `<workspace>/.ow/config.toml` | The workspace config, and every stack's, in one file ([Configuration](configuration.md#file-format)) |
| `<workspace>/.ow/rendered.lock.toml` | The lock, below |
| `<workspace>/.ow/run/`, `<workspace>/.ow/logs/` | PID records and output of the stacks `ow run` starts in the background |
| `$XDG_CONFIG_HOME/ow/config.toml` | The global config |
| `$XDG_CONFIG_HOME/ow/local/` | Seed files copied once into a new workspace's `.local/` |
| `$XDG_DATA_HOME/ow/repos/<name>.git` | One bare repo per repo, shared by every workspace |
| `$XDG_DATA_HOME/ow/venvs/py<ver>-<series>` | Shared Python virtualenvs |
| `$XDG_STATE_HOME/ow/workspaces` | The workspace index |
| `$XDG_STATE_HOME/ow/postgres-admin-password` | The superuser password of the shared Postgres |
| `$XDG_CACHE_HOME/ow/` | The PR and Runbot status cache |

A `$XDG_STATE_HOME/ow/trusted-plugins.toml` left by an earlier 3.0 pre-release is no longer read. Delete it.

The sections below are about the generated files.

## The lock

`.ow/rendered.lock.toml` records, for each generated path, the SHA-256 of the bytes ow last wrote or adopted. It is the source of truth for ownership.

```toml
# Managed by ow.
".vscode/settings.json" = "d89faae4d0f4ed3f137c2ebab18f9eed714a3a6cfbca1db87551352bbe797c9c"
"mise/conf.d/00-ow.toml" = "0b65e75ac6cfe566dbad81cc1711d03880c718ac28474ce7841b0e34a8cfb8e0"
odoorc = "4bbae601dedf2efc38cdd231f885c4bc3f166b21c87c763191bd1e7679ae7f1a"
```

A flat path → hash map with a one-line header, sorted, keys quoted only when TOML needs it. ow rewrites it only when its bytes change. Do not edit it by hand. A malformed lock is reported (`malformed lock at .ow/rendered.lock.toml; files that differ from ow's are treated as yours`) and treated as empty.

A multi-stack workspace has a single lock, at the root: `<root>/.ow/rendered.lock.toml`. It records `<workspace>.code-workspace` and, for each stack, that stack's files under a `<stack>/` prefix (`"odoo/odoorc"`, `"voip/.vscode/settings.json"`); stacks carry no lock of their own. Removing a stack drops its prefix from the lock.

## States

Every generated file has one state, comparing disk with the lock and ow's proposal:

- **`absent`** — the file should exist and doesn't. The next refresh writes it.
- **`up to date`** — disk matches ow's proposal.
- **`outdated`** — disk differs from the proposal but matches the lock: ow wrote it, and something else changed. The next refresh rewrites it.
- **`yours`** — disk matches neither. Someone edited it by hand, or it is not a writable regular file (a directory, a symlink, an unreadable file). ow leaves it alone.
- **`skipped`** — a parent directory is a symlink, or is not a directory, so writing through it is unsafe.

During a refresh, `yours` and `skipped` files are reported:

```
warning: odoorc: not overwritten (yours); delete it and run `ow refresh` to get ow's version back
warning: .zed/settings.json: skipped (.zed is a symlink)
```

A `yours` file that is a directory gets a different hint: `move it away and run \`ow refresh\` to get ow's version back`.

## `ow files`

```sh
ow files            # path <tab> state
ow files --diff     # unified diff of every file that differs
ow files -w myws
```

```
mise/conf.d/00-ow.toml	up to date
odoorc	yours
odools.toml	up to date
pyrightconfig.json	absent
.vscode/settings.json	up to date
.zed/settings.json	skipped	.zed is a symlink
```

Tab-separated, one line per file, no header, stdout verbatim. `yours` and `skipped` lines carry a reason. A lock entry no plugin produces any more has no state column and prints as `stale (no longer produced)`; its file stays on disk:

```
.zed/debug.json	stale (no longer produced)
```

`--diff` reads current → ow's proposal, so `+` lines are what ow would add:

```
--- odoorc
+++ ow's odoorc
@@ -1,5 +1,5 @@
 [options]
-http_port = 9069
+http_port = 8070
```

An absent file has no current bytes, so its diff is all additions. A file ow has no text for prints as `path: binary`.

If any plugin reports an `error` diagnostic, the errors are printed and `ow files` exits 1 — the same diagnostic that would block a refresh. Otherwise it exits 0. `ow files` only reads; it never writes.

## What ow generates

| Plugin | Path | Written when |
|---|---|---|
| mise | `mise/conf.d/00-ow.toml` | a plugin answers `python_environment`, or `python.version` is set |
| odoo | `odoorc` (mode `0600`) | the workspace has exactly one readable Odoo core |
| odoo | `odools.toml` | same |
| odoo | `pyrightconfig.json` | same |
| odoo | `requirements-dev.txt` | same |
| vscode | `.vscode/settings.json` | a plugin contributes a language server, exclude, or shared venv |
| vscode | `.vscode/launch.json` | a plugin contributes a launch config |
| vscode | `<workspace>.code-workspace` (at multi-stack root) | workspace has multiple stacks |
| zed | `.zed/settings.json` | a plugin contributes a language server or an exclude |
| zed | `.zed/debug.json` | a plugin contributes a launch config |

`odoorc` holds the `[options]` Odoo loads: `http_port`, `gevent_port`, database settings, `addons_path`, `upgrade_path` and `data_dir` pointing at `.odoo/`. `upgrade_path` lists `<workspace>/upgrade-util/src` and `<workspace>/upgrade/migrations`, the ones that exist. When `python.shared_venv` is `true` (the default) and `mise` is enabled, `mise/conf.d/00-ow.toml`, `odools.toml`, `pyrightconfig.json`, `.vscode/settings.json`, `.vscode/launch.json`, and `.zed/debug.json` all point at the shared virtualenv under `$XDG_DATA_HOME/ow/venvs/py<ver>-<series>`. Otherwise they point at `<workspace>/.venv`. A workspace with no Odoo core and no `python.version` gets no Python files.

The local plugin is different: instead of generating files, it copies the regular files under `~/.config/ow/local` into `.local/` when the workspace is created, and only where nothing is there yet. Those copies are not tracked in the lock. Addons under `.local/` come first in `addons_path`, so they shadow the same-named modules in the repos.

## Never overwrite

ow writes a file only when its state is `absent` or `outdated`. Before writing, it re-reads the destination: if the bytes changed since the projection, that is a hand edit landing in between, so ow leaves the file alone and keeps the old lock entry — the next run reads it as `yours`.

Other guarantees:

- No `--force`. A `yours` file stays until you delete it or make the config match it.
- Writes go through a same-directory temp file and a rename, so a destination is never truncated in place, and a symlink there is never followed.
- ow never deletes generated files on refresh. A file that no plugin produces any more (for example when a plugin is disabled) just loses its lock entry and stays on disk; re-enabling the plugin regenerates it.
- The only deletion is when ow removes a multi-stack workspace itself (`ow rm` removing the root): the recorded root files whose bytes still match the lock are deleted, hand-edited files stay. `ow prune` drops stale metadata only and never removes files.

To get ow's version of a `yours` file back:

```sh
ow files --diff                 # see the difference
rm .vscode/settings.json        # accept that yours goes away
ow refresh
```

A corrupted lock is recoverable the same way: delete `.ow/rendered.lock.toml` and refresh. Files matching ow's proposal are relocked as `up to date`; files that differ are reported as `yours`.

## When refresh runs

- After `ow init`, `ow add`, `ow repo add` and `ow repo rm`.
- After `ow config set` and `ow config unset`.
- After `ow rebase`, when a repo actually changed.
- On explicit `ow refresh` (which also syncs `<workspace>.code-workspace` for multi-stack workspaces).

A dry run or a declined prompt does not refresh.

## Diagnostics

- A `yours` or `skipped` file produces a warning (above).
- A plugin `info` diagnostic is not shown by a refresh; `ow status` prints it as `# <plugin>: <text>`.
- A plugin `warning` diagnostic is reported by its name during a refresh.
- A plugin `error` diagnostic blocks the whole refresh: nothing is written and the command exits 1.
- A generated path that is absolute, escapes the workspace, or targets `.ow/config.toml` or the lock aborts the command, naming the plugin.

## Outside the workspace

A worktree's `.git` points into its bare repo under `$XDG_DATA_HOME/ow/repos`. With `python.shared_venv` true (the default) and `mise` enabled, `odools.toml`, the editor settings and `ow run` point at `$XDG_DATA_HOME/ow/venvs`. A sandbox you build yourself around a workspace must mount both, besides the workspace, or git and the Python tooling fail inside it. `ow sandbox` mounts them for you ([Commands](commands.md#ow-sandbox)). Set `python.shared_venv = false` to use a local `.venv/` instead.

## See also

- [Configuration](configuration.md) — the settings behind these files.
- [Commands](commands.md) — `ow refresh` and every other command.
