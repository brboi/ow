# Changelog

All notable changes to ow. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow [PEP 440](https://peps.python.org/pep-0440/): `3.0.0b1` is a pre-release.

## Unreleased

## 3.0.0b2

### Added

- `OW_DB_CONTAINER_NETWORK`, `OW_DB_CONTAINER_HOST` and `OW_DB_CONTAINER_PORT`: how a container reaches the shared PostgreSQL on the `ow-net` network (`ow-postgres:5432`), with no route through the host. `DatabaseService` has a `container` field for it ([`ow run`](docs/commands.md#ow-run)).

## 3.0.0b1

ow 3.0 is a rewrite of ow 2.x around a generic worktree core, a Workspace + Stack model and plugins. **Read [Migrating to 3.0](docs/migrating-to-3.0.md) first.** It lists what to run, what to delete and what to script differently.

This is a beta. [`ow sandbox`](docs/commands.md#ow-sandbox) is experimental.

### Breaking changes

- ow 2.x is gone: the TUI, templates (`[templates]`, `[vars]`), `ow mv`, `ow archive`, `ow unarchive`, `ow switch`, `ow pull`, `ow reset`, `ow fetch` and `ow open`. The [migration page](docs/migrating-to-3.0.md#commands-that-changed) maps each one.
- Linux only. Requirements are in the [README](README.md#requirements).
- `mise.python` and `mise.shared_venv` are `python.version` and `python.shared_venv`. A config with the old keys is refused.
- `--branch` is gone from `ow init` and `ow add`. Name the base in the spec: `@18.0..18.0-fix` ([Specs](docs/commands.md#specs)).
- `ow run` starts shared PostgreSQL, pgweb and Mailpit containers. The 2.x compose stack is no longer read ([Shared services](docs/configuration.md#shared-services)).
- No `--json` on any command.
- `ow run`, `ow exec` and `ow sandbox` return the child's exit code ([Exit codes](docs/commands.md#exit-codes)).
- A workspace is `WS` and a spec is `SPEC`.

### Added

- **Workspaces and stacks**: mono-stack, or multi-stack with coordinated ports and a generated `<workspace>.code-workspace`. One stack per command: `ow init a b` makes a mono-stack workspace with those repos, `ow init --multi-stack` an empty multi-stack root, and `ow add -s STACK SPEC…` adds repos to a stack and creates it when missing. `ow init --multi-stack --move-existing-to STACK` converts a mono-stack workspace. `ow init` and `ow add` print the whole plan before they act and undo a failed unit ([`ow init`](docs/commands.md#ow-init), [`ow add`](docs/commands.md#ow-add)).
- **Specs**: PRs with sister PRs, Runbot URLs, `<repo>@<ref>`, `<repo>@<base>..<branch>`, `@<base>` ([Specs](docs/commands.md#specs)).
- **Upstreams**: a PR branch tracks its head branch, on `origin` or on a fork remote. A branch never pushed is set up so the first `git push` creates it ([Bases and upstreams](docs/commands.md#bases-and-upstreams)).
- **`ow rebase`** puts each branch back on its base and takes in a colleague's commits. `ow rebase BASE` changes the series ([`ow rebase`](docs/commands.md#ow-rebase)).
- **`ow run`**: parallel multi-stack runs, background by default with `ow stop` and `ow logs`, `-fg` to stay attached with the real terminal, `--reset`. A runner that detaches itself is started and left running ([`ow run`](docs/commands.md#ow-run)).
- **`ow exec`**, **`ow status`**, **`ow files`**, **`ow refresh`**.
- **`ow sandbox`** (experimental): bubblewrap, with profiles for common AI agent harnesses.
- **Shared Python virtualenvs** and generated `odoorc`, `odools.toml`, `pyrightconfig.json`, VS Code and Zed settings that never overwrite a hand edit ([Generated files](docs/files.md)).
- **Shared services** and unique database names ([Configuration](docs/configuration.md)).
- **Run settings**: `run.command` replaces a stack's plugin runner with a shell command, `run.args` appends arguments to any runner, `run.stop_timeout` sets the SIGTERM grace, `run.status` names a command whose `running|stopped<TAB>name<TAB>detail` lines `ow status` shows under the running stack, `run.enabled = false` keeps `ow run` from starting a stack that only provides code. Every command `ow run` and `ow exec` start gets `OW_WORKSPACE`, `OW_ROOT`, `OW_STACK`, `OW_CONTAINER_ENGINE`, `OW_DB_*` and `OW_SMTP_*` ([Configuration](docs/configuration.md)).
- **Plugins**: the Odoo, GitHub, Runbot, PostgreSQL, mailsink, editor, Python environment and sandbox features are built-in plugins. Their architecture is internal ([Plugins](docs/plugins.md)).

### Changed

- Config rewrites keep keys they do not know. Only `ow config unset` removes one ([Unknown keys](docs/configuration.md#unknown-keys-and-wrong-types)).
- Container images are pinned: `sosedoff/pgweb:0.17.0` and `axllent/mailpit:v1.34.0`.
- `ow rm` refuses a workspace with a running process. Each background `ow run` starts a fresh log, and `ow logs -f` stops when the process dies.
- A PR's local branch is named after its head branch, like `gh pr checkout`, or `<owner>-<branch>` when another branch has that name. A branch already checked out in another worktree is refused when the plan is built, naming that worktree's path. The Odoo core added next to an addon repo follows the addon repo's series: `iap@18.0` brings community `18.0` ([Specs](docs/commands.md#specs)).
- `ow prune` acts on the current workspace, or on the whole index with `--all`, and removes only stale metadata: dead index entries, dead worktree registrations and local branches checked out nowhere whose same-named remote ref contains their tip. It never removes a worktree on disk, nor a workspace because its PR is merged or closed (`ow status` shows the PR state, `ow rm` removes). Its output is one line per item, with the git commands under `-v` or `-n`, then `Prune N items? [y/N]` (`-y`, `-n`). Without a terminal and without `-y` it is refused ([`ow prune`](docs/commands.md#ow-prune)).
- Ctrl+C on a foreground `ow run`, `ow exec`, `ow sandbox` or `ow stop` lets the child tear down. A second one terminates it. The exit code is 130.
- A detached process whose start time is unknown is not treated as ours.
- `ow exec` asks the services hooks for their addresses and starts nothing.

### Removed

- `ow trust` and plugins shipped inside a repo (`[tool.ow] plugin`, `ow_plugin.py`). A repo that shipped an ow plugin now uses `run.command`; the voip repo moved to it in [odoo/voip#78](https://github.com/odoo/voip/pull/78). `<state>/ow/trusted-plugins.toml` is no longer read and can be deleted. `ow status` no longer lists external plugins.
- `ow run -d/--detach`: a run is in the background unless `-fg` is given.
- `ow run --tmp` and `--ephemeral`. To try a PR, create a directory: `mkdir /tmp/x && cd /tmp/x && ow init enterprise#12345 && ow run`.
- The `<stack>=<spec>` syntax, `ow add --as` and the automatic promotion of a mono-stack workspace to multi-stack by `ow add` or `ow init`. Run `ow init --multi-stack --move-existing-to STACK` to convert, then `ow add -s STACK SPEC…`. Without `--move-existing-to`, `ow init --multi-stack` refuses a workspace that holds repos.

### Fixed

- A stack's database defaults to `<workspace>-<stack>` (`dev-odoo`), so same-named stacks of two workspaces no longer share one database while each keeps its own filestore ([#98](https://github.com/brboi/ow/issues/98)). A stack that relied on the old default (the stack name) moves to the new name; `ow config set odoo.db_name <old>` keeps the old database. `ow run` also warns when an Odoo stack still shares its database with another indexed workspace, and names a free `odoo.db_name`.
- `ow rebase` adopts a branch the first time it acts on it: it records the base and a fetch refspec for the branch and gives it an upstream, so the colleague guard applies from then on. `ow status` shows `origin/17.0 (inferred)` as the base when a plugin inferred it from the branch name (the Odoo plugin reads the series prefix of `17.0-x`, `saas-18.2-x`, `master-x`), and `origin/<branch> (ahead X, behind Y)` or `origin/<branch> (not pushed)` for a branch without an upstream. Plans set a fetch refspec with `config --fixed-value --replace-all remote.<r>.fetch` instead of `--add` ([#94](https://github.com/brboi/ow/issues/94); [Bases and upstreams](docs/commands.md#bases-and-upstreams)).
- `ow init` and `ow add` take `-c, --config KEY=VALUE`, repeatable, to set a setting of the workspace or stack they create, validated like `ow config set`. `ow init` run in a directory that already holds standalone workspaces says how to create the workspace elsewhere. The generated `odoorc` adds `upgrade-util/src` and `upgrade/migrations` to `upgrade_path` when they exist ([#95](https://github.com/brboi/ow/issues/95); [`ow init`](docs/commands.md#ow-init)).
- `ow run` starts in the background by default and prints one block of URLs and log paths; `-fg` keeps the stacks attached. A stack already running is kept and reported. `ow stop` waits `run.stop_timeout` seconds before SIGKILL. A busy `mailsink.smtp_port`, `mailsink.web_port` or `postgres.pgweb_port` skips that service with one warning line instead of failing the run, and engine errors print one line: their first one, shortened to its head and its cause when podman chains storage paths in it. `ow status` shows the PID, URL and log path of a running background stack ([#96](https://github.com/brboi/ow/issues/96); [`ow run`](docs/commands.md#ow-run)).
- Inside a stack, a stack name means the sibling stack of the same workspace before any other workspace's stack of that name: `ow exec phone_service` from `dev/voip` is `dev/phone_service`.
- A slow container engine is waited for. `podman info` and `podman inspect` had a 5 s limit: right after a large clone podman answered later, `ow run` skipped the shared services and wrote `odoorc` with the default PostgreSQL port instead of the container's.
- One workspace at a time: `ow run` offers to stop the other running workspaces first (`[Y/n]`, `-y` stops them, no starts beside them), and `ow stop` where nothing runs offers them too; `ow stop` gains `-y`. Without a terminal, `ow run` warns and starts beside them, and `ow stop` lists them ([`ow run`](docs/commands.md#ow-run)).
- `ow status` on a color terminal marks each stack and shared service: a green `●` running with its URL, a red `✗` for a background process that died since the last look (reported once, also in plain output), or a dim `○`.
- `ow stop --all` and `ow prune` open other workspaces silently. An old-format `.ow/config.toml` (2.x or 3.0.0a1) gets one warning per file telling you to run `ow init`, not one per key; only genuinely unknown keys are reported as such ([#97](https://github.com/brboi/ow/issues/97)).

### Security

- A moved workspace is repaired, never recreated. ow removes a worktree only when it is provably empty, locked as `initializing`, or clean.
- The `postgres` superuser has a random password, passed to the container through a `0600` env file. The `odoo` role is still reachable on every interface by default: [Security: Postgres](docs/configuration.md#security-postgres).
- `ow sandbox` mounts `commondir`, `gitdir`, the lock's files and `.ow/` read-only, and documents what it does not protect ([Residual risks](docs/commands.md#residual-risks)).

### Release

- `release.yml` publishes only after the tests pass. CI tests git 2.45.4, the minimum, on Ubuntu and Alpine ([RELEASE.md](RELEASE.md)).

[Unreleased]: https://github.com/brboi/ow/compare/v3.0.0b1...HEAD
[3.0.0b1]: https://github.com/brboi/ow/compare/v3.0.0a1...v3.0.0b1
