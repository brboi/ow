# Commands

This page is the reference for every `ow` command: synopsis, flags, exit codes and confirmation rules. `ow <command> --help` shows the same arguments, with the options folded into `[OPTIONS]`.

- [Naming](#naming), [Exit codes](#exit-codes), [Shared options](#shared-options), [Specs](#specs), [Bases and upstreams](#bases-and-upstreams)
- Workspaces: [`init`](#ow-init), [`add`](#ow-add), [`run`](#ow-run), [`stop`](#ow-stop), [`logs`](#ow-logs), [`exec`](#ow-exec), [`sandbox`](#ow-sandbox)
- Git: [`rebase`](#ow-rebase), [`status`](#ow-status), [`repo`](#repos)
- Files and settings: [`refresh`](#ow-refresh), [`files`](#ow-files), [`config`](#ow-config)
- Fleet: [`ls`](#ow-ls), [`cd`](#ow-cd), [`shell-init`](#ow-shell-init), [`rm`](#ow-rm), [`prune`](#ow-prune)
- [Confirmation rules](#confirmation-rules)

## Naming

- **`WS`** is a workspace, by name or path. Where a stack is accepted it is `WS[/STACK]`: `review` is a workspace and `review/iap` is one of its stacks. Resolution order: a path (`./iap` inside a multi-stack root wins), a sibling stack when you are inside a stack, `<workspace>/<stack>`, an indexed workspace name, then a stack name that is unique across indexed multi-stack workspaces. An ambiguous name is a usage error that lists the matches.
- **`STACK`** is the name of a stack inside a multi-stack workspace (`ow add -s STACK`, `[stacks.<stack>]`).
- **`SPEC`** says what to check out. See [Specs](#specs): `enterprise#12345`, `@18.0`, a Runbot URL, `iap@18.0`.

## Exit codes

- **0**: the command succeeded, or nothing needed doing.
- **1**: a repo was refused, a step failed, a plugin hook failed, or a plugin diagnostic blocked a refresh. `ow logs` with no log to show also exits 1.
- **2**: a usage error, a declined prompt, or a prompt with no terminal and no `-y`.
- **130**: interrupted with Ctrl+C.
- **The child's code.** An attached `ow run` (`-fg`, a one-shot command), `ow exec` and `ow sandbox` pass on the exit code of the process they ran. So does `ow stop` when a plugin's `ow_stop` supplies the command. Death by signal `n` is `128 + n`. A `1` or `2` from these commands may be the child's, not ow's. At a multi-stack root, an attached `ow run` returns the code of the first stack, in stack order, that exited non-zero. A background `ow run` exits 0 once the stacks are started.

## Shared options

- **`-w, --workspace WS`**: the workspace or stack to act on. The default is the current directory's. It excludes a positional `WS`, `SPEC` or `PATH`.
- **`--only REPO`**: repeatable. Limits `status` (one workspace or stack) and `rebase` to the named repos.
- **`-n, --dry-run`**: print the plan without running it. Accepted by `init`, `add`, `sandbox`, `repo rm`, `rm`, `prune` and `rebase`.
- **`-y, --yes`**: skip confirmation prompts. Accepted by `init`, `add`, `repo rm`, `rm`, `prune`, `rebase` and `run --reset`.
- **`--offline`**: skip external network lookups (`status`).

---

## Specs

`ow init`, `ow add` and `ow status` share one grammar:

```
<item>[,<item>...]
```

A command acts on one workspace or stack. Several specs (`ow init a b`) and comma composites (`a,b`) are the same: every item goes to that workspace or stack. An `<item>` takes one of these forms:

1. **GitHub PR** (`github` plugin): `enterprise#12345`, `odoo/iap-apps#42`, `enterprise/pull/12345` or a PR URL.
   - It fetches `refs/pull/<num>/head`.
   - It adds the open sister PRs on the same branch across the known repos of the same org.
   - It adds the Odoo core next to an addon repo, detached on the addon repo's series (`iap@18.0` brings community `18.0`).
   - It pins detached companion repos to Runbot's exact `base_match` SHA when available and prints the SHA, or a fallback note when Runbot is unreachable.
   - The local branch is named after the PR's head branch, like `gh pr checkout`, or `<owner>-<branch>` when another branch already has that name. A branch already checked out in another worktree is refused when the plan is built; the error names that worktree's path.
   - The branch gets the PR's head branch as its [upstream](#bases-and-upstreams).
2. **Runbot bundle or batch URL** (`runbot` plugin): `https://runbot.odoo.com/runbot/bundle/<id_or_name>` or `.../batch/<id>`. It checks out the exact batch commits, detached. It keeps only the repos that are registered locally or listed in `odoo.default_repos`, so ow never clones an unregistered repo on its own.
3. **`<repo>@<ref>`** or `<repo>@<remote>/<ref>`: resolves `<ref>` across the configured remotes. `origin` wins a tie, then local branches.
   - A base or series ref (`master`, `main`, `18.0`, `saas-*`, `origin/HEAD`) is checked out detached, so workspaces never collide on a local branch.
   - Any other ref is a feature branch. It is checked out as a local branch, and its base is inferred (the Odoo series for an Odoo repo).
   - When the inference falls back to `origin/HEAD`, ow warns and suggests the next form. A branch that no remote has is an error that suggests it too.
4. **`<repo>@<base>..<branch>`** or `<repo>@<base>..<remote>/<branch>`: names the base. ow checks out `<branch>` when a remote has it and creates it from `<base>` otherwise. `<remote>/` says which remote holds it. The branch records `<base>` as its base. Example: `enterprise@18.0..18.0-my-fix`.
5. **`@<base>`** or `@<base>..<branch>`: the same on every repo of `odoo.default_repos` (default `["community", "enterprise"]`). `@18.0` leaves them detached on `18.0`. `@18.0..18.0-my-fix` puts them on a new branch `18.0-my-fix` based on `origin/18.0`.
6. **`<repo>`**: a registered or known repo (`voip`, `upgrade`), detached on the stack's shared base when `origin` has it, else on `origin/HEAD`.

Plugins resolve PRs and URLs through `ow_resolve_spec` ([Plugins](plugins.md#hook-reference)). A repo named twice in one workspace or stack is refused.

## Bases and upstreams

- **Base.** Each branch remembers the remote branch it is kept level with, for example `origin/18.0`, as `branch.<b>.ow-base` in the bare repo. The workspace's `[repos]` table holds the default base of each repo, used when ow creates a branch there or leaves it detached. A branch's own base wins. A branch with no `ow-base` (made with plain git) is measured against the base a plugin infers from its name, else the default. The `odoo` plugin reads the series prefix: `17.0-fix` gives `origin/17.0`, `saas-18.2-fix` gives `origin/saas-18.2`, `master-fix` gives `origin/master`. `ow status` marks that base `(inferred)` and writes nothing; `ow rebase` records it ([adoption](#ow-rebase)).
- **Upstream of a PR branch.** The PR's head branch. For a PR from the same repo it is `origin/<head>`. For a fork, ow adds a remote named after the fork owner's login to the bare (ssh or https, like `origin`), fetches it and tracks `<login>/<head>`. When ow cannot find the head branch, it warns and sets no upstream.
- **A branch that was never pushed.** ow pre-sets `branch.<b>.remote=origin` and `branch.<b>.merge=refs/heads/<b>`. A bare `git pull` then fails cleanly, and the first bare `git push` creates the branch.
- **Narrow fetch refspec.** A bare repo has no wide fetch refspec. For each tracked branch ow adds `+refs/heads/<b>:refs/remotes/<r>/<b>` on its remote, so `@{u}` resolves. A plan shows it as `config --fixed-value --replace-all remote.<r>.fetch <refspec> <refspec>`, which adds it once however often the plan runs.
- **Not pushed yet.** `ow status` shows an upstream whose remote ref is missing as `<remote>/<b> (not pushed)`. A branch with no `branch.<b>.merge` at all shows `origin/<b>` with its counts when that ref exists, else `origin/<b> (not pushed)`. `ow status --fetch` and `ow rebase` check quietly whether it has been pushed since.

---

## Workspace initialization, evolution and execution

### `ow init`

```
ow init [SPEC…] [--multi-stack [--move-existing-to STACK]] [-c KEY=VALUE]… [-n] [-y]
```

Initialize, compose, adopt or repair the current directory (`.`) in place.

- With no spec in an empty directory, it creates an empty `.ow/config.toml` and registers `.` in the workspace index.
- With specs (`ow init enterprise#12345`, `ow init community#56789,enterprise#12345 iap`, `ow init @18.0..18.0-fix`), it initializes a mono-stack workspace in `.` that holds those repos.
- `--multi-stack` creates an empty multi-stack root: one root `.ow/config.toml` and `<workspace>.code-workspace`. Add stacks with [`ow add -s`](#ow-add); each stack gets a `[stacks.<stack>]` table and, for an Odoo stack, its own `odoo.http_port` and `odoo.gevent_port`.
- A new workspace or stack whose `unique` setting (`odoo.db_name`) is still at its default and equals another indexed workspace's or stack's gets `<value>-2` in its config. The next free suffix is used.
- Run in an existing workspace, it repairs worktrees, updates the index, refreshes the generated files and applies the specs you add.
- Run in a workspace written by 3.0.0a1 or 2.x, it migrates `.ow/config.toml`. See [Migrating](migrating-to-3.0.md#from-300a1-and-2x).
- It refuses a parent directory that already contains standalone (non-stack) workspaces and names the way out: `error: ~/Odoo already contains standalone ow workspaces; create the workspace in a new directory: mkdir dev && cd dev && ow init` (with the specs when you gave some).

**Converting to multi-stack.** `ow init --multi-stack --move-existing-to STACK` in a mono-stack workspace turns it into a multi-stack one. The repos and the settings move into the stack `STACK`. ow prints the plan, then asks `Proceed?`; `-y` skips the prompt and `-n` previews. It moves the existing worktrees and `.ow/` into `<STACK>/` through a staging directory, repairs the git worktrees, keeps `odoo.db_name` and the ports, and writes `<workspace>.code-workspace`. Without `--move-existing-to`, a workspace that holds repos is refused: `<path> holds repos (<names>): ow init --multi-stack --move-existing-to <stack> moves them into the stack <stack>, e.g. --move-existing-to <workspace-name>`.

**Plan.** `ow init` and `ow add` gather what exists, then print the whole plan before they act. A header says `# create workspace <name> at <path>` or `# update workspace …` (`stack` for a stack). Cloning a repo is a step of the plan. `# <workspace-or-stack>: set <key> = <value>` lines show what `-c` writes, the value as TOML. `-n` stops after the plan. A refusal changes nothing. When a unit fails or you press Ctrl+C, ow undoes it: a new workspace is removed, and an existing one keeps the repos it already added.

**`-c, --config KEY=VALUE`.** Repeatable. It sets a [setting](configuration.md#settings) on the workspace or stack the command creates, so it starts configured: `ow init voip@master -c run.command="voip/dev.py run" -c run.stop_timeout=120`. The key and value are checked like `ow config set`: an unknown key or a wrong type is a usage error, and a list setting takes shell-style words (`-c "odoo.debug_args=--dev=all --log-level=debug"`). The command refuses, with exit 2, what it cannot apply:

- `expected KEY=VALUE after -c, got '…'`, and `invalid value for <key>: …` for a value that does not split.
- A target that already exists: ``-c sets the settings of a new workspace or stack, and <name> already exists; change it with `ow config set` ``.

**Moved workspace.** After `mv`, ow repairs the moved worktrees with `git worktree repair`. A worktree that `git worktree prune` already forgot is refused (exit 2) and its files stay untouched. ow removes a worktree only when it is provably empty, locked as `initializing`, or clean according to `git status --porcelain --ignored`. It never removes a non-empty directory.

### `ow add`

```
ow add SPEC… [-s STACK] [-c KEY=VALUE]… [-n] [-y]
```

Evolve an initialized workspace. Outside a workspace it refuses and points at `ow init`. It prints the same plan as `ow init` and takes the same `-c`. `ow add a b` merges the specs into one stack.

- **Without `-s`**, it adds to the stack you are in, or to the mono-stack workspace. At a multi-stack root it is an error that asks for `-s`. It adds missing repos or attaches a PR or feature branch to an existing clean or detached worktree. It refuses dirty worktrees, orphan commits and unpushed work.
- **`-s, --stack STACK`** adds the specs to the stack `STACK` of a multi-stack workspace and creates it when missing, with its own ports, and updates `<workspace>.code-workspace`. `-c` sets the settings of the stack it creates. On a mono-stack workspace `-s` is an error that points at `ow init --multi-stack --move-existing-to`.

```sh
ow add -s phone_service iap@18.0 upgrade-util -c run.enabled=false
```

### `ow run`

```
ow run [WS…] [-w WS] [-fg] [--fail-fast] [--reset] [-y] [-- ARGS…]
```

Start one or more stacks in the background, or attached to the terminal with `-fg`. Before it starts, `ow_before_run` starts the [shared services](configuration.md#shared-services) and refreshes the generated files that depend on them. The `odoo` plugin also warns when an Odoo stack uses the same database as another indexed workspace: each keeps its own filestore, so attachments go missing. The warning names the `ow config set odoo.db_name` to run.

**What it starts.** Per stack, the [`run.command`](configuration.md#settings) setting when it is set, else the runner a plugin provides. The `odoo` plugin runs `odoo-bin -c odoorc`. It prefers the workspace virtualenv, then `mise exec`, then `python3`. `run.command` is a shell command run in the stack directory that must stay in the foreground. The arguments are `run.args`, then `WS:"ARGS"` or `-- ARGS`. They go to either runner. A runner a plugin provides for a whole multi-stack root gets neither `run.args` nor the `OW_*` variables.

**Environment.** Every command `ow run` starts gets `OW_WORKSPACE` (the workspace or stack name), `OW_ROOT` (the workspace root, or the multi-stack root for a stack), `OW_STACK` (stacks only), `OW_CONTAINER_ENGINE`, `OW_DB_HOST`, `OW_DB_PORT`, `OW_DB_USER`, `OW_DB_PASSWORD`, `OW_DB_ADMIN_USER`, `OW_DB_ADMIN_PASSWORD`, `OW_DB_CONTAINER_NETWORK`, `OW_DB_CONTAINER_HOST`, `OW_DB_CONTAINER_PORT`, `OW_SMTP_HOST` and `OW_SMTP_PORT`. `OW_DB_HOST` and `OW_DB_PORT` are how the host reaches the database. `OW_DB_CONTAINER_*` is how a container reaches it when it runs in one: a container attached to `OW_DB_CONTAINER_NETWORK` connects to `OW_DB_CONTAINER_HOST:OW_DB_CONTAINER_PORT`, with no route through the host. A variable is set only when ow knows its value. A variable the runner's own command sets wins. `ow exec` exports the same.

- **In the background (default).** ow records the PID under `<root>/.ow/run/` and the output under `<root>/.ow/logs/`, prints one aligned block and exits 0. Each start truncates the stack's log. A runner that detaches itself is started and left alone; one that exits non-zero is an error (exit 2) and stops the stacks started before it.
  ```
  odoo           http://localhost:8071   logs: .ow/logs/odoo.log
  phone_service  http://localhost:8070   logs: .ow/logs/phone_service.log
  voip           (nothing to run)
  postgres       localhost:5432          pgweb: http://localhost:8081
  mailsink       smtp://localhost:1025   ui: http://localhost:8025
  # follow: ow logs -f · stop: ow stop
  ```
  A stack row holds its URL (from the stack's HTTP port, else `-`), then `logs: <path>`, `started` (self-detaching runner), `already running (pid N)` or `(nothing to run)` for a stack with no runner, such as `voip`. The shared services follow. When no stack has a runner, it is a usage error.
- **`-fg`, `--foreground`.** Keep the stacks attached to the terminal; Ctrl+C stops them.
  - **Single stack or mono-stack workspace.** The runner inherits the terminal, so `pdb` works.
  - **Multi-stack root** (no `WS`, or several). All runnable stacks run in parallel with `[stack]` prefixes on their output. Ctrl+C ends the process groups cleanly. If any stack exits non-zero, ow prints a `# summary:` line. `--fail-fast` stops the others as soon as one fails.
  - **Runner that detaches itself.** ow follows its logs like `ow logs -f` and stops it when nothing runs any more or when you press Ctrl+C (exit 130). The contract is in [Plugins](plugins.md#hook-reference).
- **Always attached, without `-fg`.** A one-shot or interactive command the runner marks as such. For the `odoo` runner that is a first argument that does not start with `-` (`odoo-bin` subcommands such as `shell`, `db` or `scaffold`) or `--stop-after-init`. `ow run -- shell` thus runs attached, beside a stack that is already running and without restarting it.
- **Idempotent.** A stack that already runs is kept and reported as `already running (pid N)`; the command exits 0. With arguments (`WS:"ARGS"`, `-- ARGS`) or `--reset`, a running stack is restarted instead: ow prints `# <stack>: restarting (was pid N)`, stops it, resets it when asked and starts it again. `-fg` on a stack that runs in the background is a usage error: `<stack> is running in the background; follow it with `ow logs -f``.
- **Stacks that only provide code.** A stack with `run.enabled = false` is skipped by `ow run` and listed as `(not run: run.enabled = false)`; `ow status` shows no port for it. Naming it (`ow run upgrade`) is a usage error that says how to turn it back on.
- **One workspace at a time.** When another indexed workspace has a stack running, ow asks `porting (odoo, voip) is running. Stop it first? [Y/n]` before starting anything. Yes stops it (with its `run.stop_timeout`); no starts beside it. `-y` stops it without asking. Without a terminal and without `-y`, ow warns `porting (odoo, voip) is running; starting beside it` and starts. The shared services do not count.
- **`--reset`.** Before each launched stack starts, ow shows what it will drop and asks `Drop it?`.
  - The list holds `database <user>@<host>:<port>/<db>`, the local filestore `.odoo/filestore/<db>`, and `<plugin>: local state` for a plugin that resets something without describing it.
  - `-y` skips the question. Without a terminal and without `-y`, or after you answer no, it is a usage error (exit 2) and nothing is dropped.
  - The drop uses the managed `postgres` container (`DROP DATABASE IF EXISTS ... WITH (FORCE)`), or `psql` and `dropdb` for a custom host. ow refuses the system databases `postgres`, `template0` and `template1`.
- **Per-stack arguments.** Pass `WS:"ARGS"`. ow splits it with `shlex.split` on the first `:` outside `://` and `git@host:`:
  ```sh
  ow run odoo:"-i voip --dev=all" iap:"--log-level=debug"
  ```
  `-- ARGS…` goes to the one launched stack. It cannot combine with several `WS`. At a multi-stack root, `ow run -- ARGS` is refused when several stacks are runnable: name the stack.
- **No silent creation.** `WS` names an existing workspace or stack. A token that names none is one error: `unknown workspace or stack X`. To try a PR, create a workspace for it:
  ```sh
  mkdir /tmp/x && cd /tmp/x && ow init enterprise#12345 && ow run
  ```

### `ow stop`

```
ow stop [WS…] [-w WS] [--services] [--all] [-y]
```

Stop background workspaces or stacks, and the shared service containers.

- Without `--services` or `--all`, it stops only the named workspaces or stacks. A process group gets SIGTERM, then SIGKILL after `run.stop_timeout` seconds (default 10, per stack). A plugin's `ow_stop` hook stops what the plugin started. The shared containers keep running.
- `--services` stops the shared service containers (`ow-postgres`, `ow-pgweb`, `ow-mailsink`). Their data survives.
- When none of the named workspaces or stacks was running, ow looks at the other indexed workspaces. On a terminal it asks `porting (odoo, voip) is running. Stop it? [Y/n]`; `-y` stops them without asking; without either it prints `# porting (odoo, voip) is running; stop it with `ow stop porting``.
- `--all` stops every running indexed workspace and all shared services. It cannot combine with `WS` or `-w`. It opens the other workspaces without warnings.

### `ow logs`

```
ow logs [WS…] [-w WS] [-f] [-n LINES]
```

Print the last `LINES` lines (default 50) of the logs of a background workspace or stack. The logs are `<root>/.ow/logs/<stack>.log`, or the files a plugin's `ow_logs` hook names. Several logs are interleaved chronologically, each line prefixed with `[stack]`.

- `-f, --follow` keeps following new output until the process stops, or until you press Ctrl+C (exit 130). A last read picks up what it wrote on exit.
- With nothing to show, it exits 1 with `no logs found; start the workspace with `ow run` first`. The log of a stopped workspace still prints (exit 0).
- ow never rotates logs. The next background `ow run` starts a fresh one.

### `ow exec`

```
ow exec [WS] [-w WS] [-- COMMAND [ARGS…]]
```

Run a command (`pip install phonenumbers`, `pytest`, `odoo-bin shell`) or, without `COMMAND`, an interactive shell, in the stack's virtualenv and plugin environment. The exit code is the command's.

- **`--` separates.** What comes before it is an optional `WS` (exclusive with `-w`). What comes after is the command.
  ```sh
  ow exec -- pip install phonenumbers        # current workspace or stack
  ow exec iap -- pip install phonenumbers    # a stack of a multi-stack root
  ow exec iap                                # interactive shell in stack `iap`
  ```
- **Multi-stack root.** Without `WS` or `-w`, ow picks the one stack that has a Python environment. With several it refuses and lists them.
- **Environment.** ow sets `VIRTUAL_ENV` and `VIRTUAL_ENV_PROMPT`, the `OW_*` variables [`ow run` exports](#ow-run), clears `PYTHONHOME`, prepends `<venv>/bin` and the plugins' `PATH` entries (such as `<ws>/community` for `odoo-bin`), and adds the plugins' variables (such as `ODOO_RC`). It keeps the current directory when you are inside the stack, else it changes to the stack root.
- **Python stacks.** ow prepares the virtualenv like `ow run` does, creating it through the environment plugin and installing the requirements under a sidecar lock. Bootstrap output goes to stderr, so stdout stays clean for pipes. If the configured virtualenv is missing, ow never falls back to the system Python.
- **Stacks without a Python environment.** The command runs in the stack directory, wrapped by the environment plugin when it offers a wrapper (`mise exec --`).
- **Services.** `ow exec` starts nothing. It asks the services plugins for the addresses of the shared services, so `OW_DB_*` and `OW_SMTP_*` are set when they are known.
- **Shell mode.** ow prints a line on stderr: `# <ws>: venv <path> (shared|local)`, or `managed environment`, or `shell`.

### `ow sandbox`

```
ow sandbox [WS] [-w WS] [-p PROFILE] [--ro PATH…] [--rw PATH…] [--env VAR…] [-n] [-- COMMAND [ARGS…]]
```

> **Experimental.** `ow sandbox` may change or break during 3.x, and it is outside the compatibility promise. It prints `# experimental: …` on stderr every time, a dry run included.

Run a command, an AI agent harness (`claude`, `opencode`, `codex`, `pi`, `omp`) or, without `--`, an interactive shell, inside a Linux bubblewrap (`bwrap`) sandbox scoped to a workspace, stack or multi-stack root. Arguments outside `--` are a usage error (exit 2), except `WS`. The exit code is the command's. `sandbox.enabled = false` refuses the command (exit 1).

**Threat model.** The sandbox protects the host's secrets during the session: `~/.ssh`, git credentials, and every environment variable it does not forward. It does not protect the host from what a session leaves behind in the workspace, in the shared bare repos or in a harness's config. See [Residual risks](#residual-risks).

**What the session sees**

- **System.** `/usr`, `/etc`, `/bin`, `/sbin`, `/lib`, `/lib64`, `/opt`, `/nix` and the directory holding `resolv.conf` under `/run` are read-only. `/dev`, `/proc`, `/tmp` and `$HOME` are empty tmpfs. The network is shared, so local services and LLM APIs work.
- **In `$HOME`, read-only.** The git config files (never `credentials`), the auto-detected harness binary and the profile's `ro_paths`.
- **In `$HOME`, read-write.** The profile's own state directories and files. ow mounts only paths that exist. It creates nothing on the host except `<bare>/logs`. The state of a harness whose directory does not exist on the host is lost when the session ends.
- **Workspace root, read-write**, with read-only overlays on `<root>/.ow/`, each repo's `.git` file and every file of the lock that exists on disk.
- **Shared bare repos.** Read-only, except `objects/`, `refs/`, `logs/` and this workspace's `worktrees/<id>/`. In that directory `commondir` and `gitdir` are read-only again. `hooks/`, `config` and the other workspaces' worktrees stay read-only. `git add`, `commit`, `stash` and `rebase` work.
- **Plugins.** `ow_sandbox_mounts` adds read-only and read-write paths and variables: the shared virtualenvs, mise's installs and config, and the Postgres socket directory (`postgres` plugin, `/run/postgresql` and `/var/run/postgresql` when they exist). `mise` also trusts the workspace's fragment inside the sandbox through `MISE_TRUSTED_CONFIG_PATHS`.
- **Extra mounts.** `sandbox.ro_paths`, `sandbox.rw_paths`, `--ro` and `--rw` apply last.
- **Environment.** `bwrap --clearenv`, then an allowlist: `HOME`, `USER`, `PATH`, `TERM`, `LANG` and `LC_*`, the git identity variables, `OW_SANDBOX=1`, `OW_WORKSPACE`, the plugins' variables (`ODOO_RC`, `MISE_*`), the profile's API variables, and what `--env` and `sandbox.pass_env` name.
- **Namespaces.** IPC, PID, UTS and cgroup are unshared. The session dies with ow.
- **Profiles.** Five profiles exist, one per harness. `--profile <name|auto|none>` or `sandbox.profile` picks one. `auto` detects it from `COMMAND`. `none` mounts nothing extra.
- **Services.** `ow_before_run` starts the shared services before the sandbox opens. Docker and Podman sockets are never mounted.

**`-n, --dry-run`** prints the exact `bwrap` command and the forwarded variables. A variable whose name contains `KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `PASSWD` or `CREDENTIAL`, or is the whole word `AUTH` or `AUTHORIZATION`, shows `<redacted>`.

#### Residual risks

- **Harness configs are writable.** A session can plant instructions or hooks in `~/.claude`, `~/.codex` or `~/.config/opencode`. The harness reads them later, outside the sandbox.
- **Shared refs.** `refs/` and `logs/` are writable and shared by every workspace of the same bare repo. A session can rewrite the branches of another workspace. The reflog recovers them.
- **Git limits.** `packed-refs` and `config` are read-only, so `git branch -D` on a packed branch, `gc --auto` and `pack-refs` fail. Git cannot rewrite a protected file inside the session.
- **Running services.** The shared services start before the sandbox and stay reachable over the shared network.
- **Network.** The session reaches whatever the host reaches.

---

## Repos

### `ow repo add`

```
ow repo add NAME [URL] [--base REF] [-w WS]
```

Register a bare repo under `$XDG_DATA_HOME/ow/repos/<name>.git` and, inside a workspace, add its worktree. A repo a plugin knows (`community`, `enterprise`) needs no URL. When it finds a bare left by ow 2.x, it repairs it in place (`remote.origin.tagOpt --no-tags`, `core.logAllRefUpdates true` and `origin/HEAD`) without adding a wide fetch refspec.

### `ow repo ls`

```
ow repo ls [-w WS]
```

List the registered bare repos and their `origin` URLs. It marks the ones this workspace uses.

### `ow repo rm`

```
ow repo rm NAME [-n] [-y] [-w WS]
```

Remove a repo's worktree from the workspace. It refuses dirty worktrees and orphan commits. It keeps unpushed local branches.

---

## Git

### `ow rebase`

```
ow rebase [BASE] [--autostash] [--no-fetch] [--only REPO…] [-n] [-y] [-w WS]
```

Guarded multi-repo update. `ow rebase` has two uses.

**Update my branch on its base: `ow rebase`.** With no argument, ow fetches the tracked refs of each repo (`--no-fetch` skips it), then plans every repo and prints the plan:

- A branch is rebased onto its base.
- A detached repo advances to the new tip of its base.
- Commits a colleague pushed to the branch's upstream come in first. A branch with no local commit fast-forwards (`cherry-pick --ff`). A branch with local commits has them replayed on the upstream (`rebase --fork-point`), then on the base. An upstream equal to the base is never treated as a colleague's branch.
- A repo with no base (none recorded, inferred or default) is refused: `no base; run `ow init` to migrate an older workspace, or `ow rebase <base>` to set one`.
- A repo with modified files is refused unless you pass `--autostash`. So is a repo in the middle of a git operation.
- ow asks before it runs, except when every repo only fast-forwards.

**Change series: `ow rebase BASE`.** `BASE` is a series or ref (`19.0`, `origin/19.0`). ow moves every repo onto it: a branch is replayed with `rebase --onto`, and a clean detached repo switches with `git switch --detach`. A repo whose remote lacks that branch (`upgrade` when you move to `19.0`) is skipped with a note. ow records `BASE` as the base of each branch (`branch.<b>.ow-base`) and in `[repos]` of `.ow/config.toml`.

After either, ow refreshes the generated files when a repo changed. On a multi-stack workspace, pass `-w <stack>` to act on one stack.

**Adoption.** A branch made with plain git is adopted the first time `ow rebase` acts on it. The plan shows the steps: `config branch.<b>.ow-base <base>` (the base inferred from the branch name, else the default), and for a branch with no upstream `config --fixed-value --replace-all remote.origin.fetch <refspec> <refspec>`, `config branch.<b>.remote origin` and `config branch.<b>.merge refs/heads/<b>`. The colleague guard applies from then on. ow installs no git hooks, so it notices a branch switched with plain git only when you run a command.

### `ow status`

```
ow status [SPEC] [-w WS] [--only REPO…] [--fetch] [--offline]
```

Show each repo's branch, base, upstream, ahead and behind counts and dirty state, then the plugins' status lines: GitHub PR state, Runbot build state and shared services. Network lookups are cached with a TTL. `--offline` skips the network.

- The base column reads `origin/17.0 (inferred)` for a branch with no recorded base whose base a plugin read off its name, and `(default)` for the repo's default. See [Bases and upstreams](#bases-and-upstreams).
- A stack running in the background shows `running (pid N) · http://localhost:8069 · logs: <path>`: in the header of a multi-stack workspace, in the section title on a TTY, and as `# running: pid N · URL · logs: …` in plain output. A stack whose background process died since the last look shows `exited (pid N) · logs: <path>` once.
- On a color terminal (no `NO_COLOR`), each stack and shared service title starts with its state: a green `●` and `running` with the URL, a red `✗` and `exited` with the log path, or a dim `○`.
- A running stack with `run.status` set gets its own services under its title. ow runs that command in the stack directory, with the `OW_*` variables, at each `ow status`, and waits for it: it must answer fast. Each line `running|stopped<TAB>name<TAB>detail` becomes `● name  running  detail` or `○ name  stopped  detail` (`# <stack>: name running detail` in plain output); any other line shows as is.
- At a multi-stack root, or with `-w <multi-ws>`, it inspects every stack. `--only` is refused there: pass `-w <stack>`.
- `--fetch` runs parallel narrow fetches of the tracked refs first.
- `SPEC` asks the status plugins about an external spec (`ow status enterprise#12345`, `ow status https://runbot.odoo.com/runbot/bundle/12345`). It excludes `-w`, `--only` and `--fetch`.

---

## Files and settings

### `ow refresh`

```
ow refresh [-w WS]
```

Recompute and write the owned generated files. For a multi-stack workspace it also syncs `<workspace>.code-workspace`.

### `ow files`

```
ow files [--diff] [-w WS]
```

Show the generated files and their state (`absent`, `up to date`, `outdated`, `yours`, `skipped`), or unified diffs with `--diff`. It works on a mono-stack workspace, a stack and a multi-stack root. See [Generated files](files.md).

### `ow config`

```
ow config [--global] [-w WS]
ow config get KEY [--global] [-w WS]
ow config set KEY VALUE… [--global] [-w WS]
ow config unset KEY [--global] [-w WS]
```

Read and write typed plugin settings across the default, global, workspace and stack layers. At a multi-stack root, `set` and `unset` write workspace-wide settings. Inside a stack, or with `-w <stack>`, they write stack overrides. Layers, file format and every setting are in [Configuration](configuration.md).

---

## Fleet management

### `ow ls`

List the indexed workspaces, their paths, and their repos (mono-stack) or stacks (multi-stack).

### `ow cd`

```
ow cd [WS]
```

Print a workspace or stack path: `my-ws`, `review`, `review/iap`, or `iap` inside `review/`. `ow shell-init` wraps it.

### `ow shell-init`

```
ow shell-init SHELL
```

Print the shell wrapper for `ow cd` and the completion script. `SHELL` is `bash`, `zsh` or `fish`.

### `ow rm`

```
ow rm WS [-n] [-y]
```

Remove a mono-stack workspace, a whole multi-stack workspace (`ow rm review`) or one stack (`ow rm review/iap`, or `ow rm iap` inside `review/`), with its worktrees and pushed branches.

- It refuses dirty worktrees, orphan commits, stray checkouts and a workspace with a running process. Run `ow stop` first.
- In a multi-stack workspace, every stack is checked before anything is deleted.
- While stacks remain, `<workspace>.code-workspace` is refreshed.
- Removing the last stack removes the multi-stack workspace. Its recorded root files that still match the lock are deleted. Hand-edited files stay. This is the only case where ow deletes generated files.

### `ow prune`

```
ow prune [--all] [-v] [-n] [-y]
```

Remove stale metadata of the current workspace, or of the whole index with `--all`:

- dead index entries;
- dead worktree registrations;
- local branches checked out nowhere whose same-named remote ref `<remote>/<branch>` contains their tip.

It never removes a worktree on disk, and never a workspace because its PR is merged or closed: `ow status` shows the PR state and `ow rm` removes the workspace. The output is one line per item; `-v` or `-n` also prints the git commands. It then asks `Prune N items? [y/N]`; `-y` skips the prompt and `-n` stops after the list. Without a terminal and without `-y` it is refused (exit 2).

---

## Confirmation rules

ow prompts (`Proceed?` after it prints the plan, `Drop it?` for `--reset`) for:

- the conversion of a mono-stack workspace to multi-stack by `init --multi-stack --move-existing-to`;
- `repo rm`, `rm` and `prune`;
- an `ow rebase` that is not a pure fast-forward;
- `run --reset`, which shows what it will drop first.

Pass `-y` to confirm non-interactively or `-n` for a dry run. Without a terminal and without `-y`, a prompting command exits 2 (`no terminal to confirm; re-run with -y`). Answering no also exits 2.

**SSH and credentials.** On a terminal, git's SSH and credential prompts pass through to you. When several repos fetch in parallel and one fails with an SSH key denial, ow retries it alone so the passphrase prompt stays readable. Without a terminal nothing prompts: ow sets `GIT_TERMINAL_PROMPT=0` and `ssh -o BatchMode=yes`, unless you set `GIT_SSH_COMMAND`, `GIT_SSH` or a global `core.sshCommand` yourself. For unattended use, load your key with `ssh-add` or configure a credential helper.
