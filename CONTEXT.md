# ow

A CLI that keeps several git repos side by side as worktrees of shared bare repos, grouped into
workspaces. Odoo, GitHub and Runbot knowledge lives in plugins. This file defines the words the
code, the docs and the help text use. The commands are in [docs/commands.md](docs/commands.md).

## Language

### Repos, workspaces and stacks

**Workspace**:
A directory initialized with `ow init` and tracked in the workspace index. A mono-stack workspace holds worktrees directly at its root; a multi-stack workspace groups named **stacks** as direct subdirectories with coordinated ports and a generated `<workspace>.code-workspace`.
_Avoid_: project, environment, task

**Stack**:
A named subdirectory inside a multi-stack workspace (e.g. `odoo/`, `iap/`, `voip/`) declared under `[stacks.<stack>]` in the workspace root's `.ow/config.toml` (stacks hold no `.ow/` directory of their own). Each stack owns its own worktrees, ports and editor config, plus an `odoorc` when it holds an Odoo core. A mono-stack workspace has no stack name.
_Avoid_: sub-workspace, task

**WS**:
How a command names the workspace or stack it acts on, by name or path: `WS` is a workspace, `WS/STACK` (`review/iap`) one of its stacks, and inside a multi-stack workspace a bare `iap` is its stack. Where a stack is accepted the help shows `WS[/STACK]`; `-w/--workspace` takes the same.
_Avoid_: target (for a workspace)

**Conversion**:
Turning a mono-stack workspace into a multi-stack one with `ow init --multi-stack --move-existing-to STACK`: the existing repos and settings move into the stack `STACK`. Nothing converts a workspace on its own.
_Avoid_: promotion, upgrade, migration

**Repo**:
A named source of code, backed by one bare repo shared by every workspace on the machine.
_Avoid_: alias (as a noun for the thing), clone

**Bare**:
The `<name>.git` directory under `$XDG_DATA_HOME/ow/repos` holding a repo's refs and objects; every worktree of that repo is a checkout of it.
_Avoid_: mirror, source repo

**Remote**:
A named URL a repo fetches from or pushes to, such as `origin` or `dev`.

**Known repo**:
A repo a plugin can add by name alone because it knows where it lives, such as `enterprise`.

**Companion repo**:
A repo a plugin adds to a spec's repos without the user naming it, such as the Odoo core next to an addon PR, detached on its base; the Runbot plugin may pin it to the commit Runbot built against.
_Avoid_: dependency, implicit repo

**Stray checkout**:
A direct subdirectory of a workspace holding a `.git` that ow does not manage: a second worktree of the same bare, a plain clone, or a worktree of a repo outside the workspace. `ow rm` lists them and refuses.
_Avoid_: extra repo, unmanaged clone

**Adopted bare**:
A bare repo ow 2.x left without reflogs, `remote.origin.tagOpt` and `origin/HEAD` that 3.0 relies on; `ow repo add` repairs it in place when it finds one.
_Avoid_: legacy repo, migrated repo

### Branches

**Base**:
The remote branch a branch is kept level with, such as `origin/18.0`, recorded per branch as `branch.<name>.ow-base` in the bare; each branch remembers its own.
_Avoid_: target, version, branch spec

**Default base**:
The base a workspace keeps for a repo in its `[repos]` table, used when it creates a branch there or leaves it detached; a branch's recorded base wins over it.
_Avoid_: fallback branch, main branch

**Branch**:
The local branch a workspace works on, carrying the same name in every repo of the workspace.
_Avoid_: feature, branch spec

**Upstream**:
The remote branch collaborators share and push to for a branch, such as `dev/18.0-voip-boi`; distinct from its base.
_Avoid_: tracking branch, base

**Inferred base**:
The base a plugin derives from a branch's name when it has no recorded one, such as `origin/17.0` for `17.0-fix` (the Odoo plugin reads the series prefix); `ow status` marks it `(inferred)`. A recorded base wins.
_Avoid_: guessed base, default base

**Adoption**:
What `ow rebase` does the first time it acts on a branch created outside ow: it records the branch's base, a fetch refspec and its upstream, after which the colleague guard applies.
_Avoid_: import, migration

**Orphan commits**:
Commits reachable from a detached HEAD and from no branch nor remote-tracking ref; ow refuses to drop them without saying so.
_Avoid_: lost commits, dangling commits

### Commands

**Spec**:
What `ow init`, `ow add` and `ow status` take to say what to check out or look up: `<item>[,<item>...]`. An item is a PR, a Runbot URL, `<repo>@<ref>`, `<repo>@<base>..<branch>`, `@<base>`, `@<base>..<branch>` or a bare `<repo>`. The grammar is in [docs/commands.md](docs/commands.md#specs). Plugins resolve PRs and URLs.
_Avoid_: target, target DSL

**Sister PR**:
An open PR with the same branch name as the spec's PR on another known repo of the same GitHub organization, which the GitHub plugin adds with it.
_Avoid_: linked PR, related PR

**Plan**:
The exact git commands a command will run in each repo, and the repos it refuses, shown before ow asks to proceed.
_Avoid_: preview, dry run

**Runner**:
The command `ow run` executes for a workspace or stack: a plugin's `ow_runner` answer, such as `odoo-bin -c odoorc` from the Odoo plugin, or the shell command of the stack's `run.command` setting, which replaces it. A stack without one has nothing to run.
_Avoid_: task, launcher

**Detached run**:
A runner started in the background, in its own session: what `ow run` does unless `-fg` keeps it attached. ow records its PID under `<root>/.ow/run/` and its output under `<root>/.ow/logs/`, which `ow logs` shows and `ow stop` ends. A one-shot or interactive command always stays attached.
_Avoid_: daemon, background job

**Self-detaching runner**:
A runner that starts background services itself and returns, flagged `self_detaching`. By default ow only starts it; under `-fg` ow follows its logs and stops it when you interrupt.
_Avoid_: daemonizing runner

**Shared service**:
A container started by `ow run` or `ow sandbox` for every workspace on the machine, not for one: `ow-postgres` and `ow-pgweb` from the `postgres` plugin, `ow-mailsink` from `mailsink`. They outlive the run until `ow stop --services`; plugins reach them through the `database_service` and `smtp_service` hooks.
_Avoid_: stack service, compose stack

### Extension

**Plugin**:
A built-in unit outside the core that contributes settings, generated files, spec resolution, status, runners, known repos and diagnostics, and reacts to what happens in a workspace. The built-in ones are listed in [docs/plugins.md](docs/plugins.md#built-in-plugins).
_Avoid_: extension, module, template

**Generated file**:
A file a plugin contributes to a workspace and ow writes, rewritten only while nobody has edited it since ow last wrote it.
_Avoid_: rendered file, template output

**Setting**:
A named, typed value a plugin declares under its own prefix, such as `odoo.http_port`, whose effective value each workspace resolves from its default, then the user's global choice, then the workspace's own, then its stack's. Its origin says which layer supplied it; a value with any origin but default is explicit and never overridden by a service. A **unique** setting (`odoo.db_name`) must differ across workspaces.
_Avoid_: option, override

**Refresh**:
Recomputing every generated file of a workspace (and `<workspace>.code-workspace` for a multi-stack workspace) from its current state and settings, then writing the ones ow still owns.
_Avoid_: render, regenerate

**Sandbox profile**:
What `ow sandbox` mounts and forwards for one AI agent harness (`claude`, `opencode`, `codex`, `pi`, `omp`) besides the workspace: that harness's own state, config and binary paths, and its API variables. `auto` picks it from the command, `none` mounts nothing extra.
_Avoid_: sandbox config, policy

### Odoo

**Odoo core**:
The one repo of a workspace or stack that holds Odoo's server itself, whatever it is named; a workspace with none, or with two, gets nothing from the Odoo plugin.
_Avoid_: core (alone, which means ow's own core), main repo, community

**Series**:
An Odoo release line named by its branch: `18.0`, `saas-18.2` or `master`. Series branches are checked out detached, and a feature branch such as `18.0-fix` takes `origin/18.0` as its base.
_Avoid_: version, release branch
