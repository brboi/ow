"""Move a mono-stack workspace's repos into a stack, making it a multi-stack workspace."""

from __future__ import annotations

import shutil
from pathlib import Path

from ow.commands._shared import print_dropped, refresh_workspace, remotes_of
from ow.commands._workspace import pin_stack_values
from ow.core import config, index, refresh, stacks
from ow.core.plan import Batch, GitStep, OwStep, RepoPlan, Step, run_batch
from ow.core.session import Session, global_settings, open_session
from ow.errors import UsageError


def move_into_stack(
    session: Session,
    *,
    stack: str,
    dry_run: bool,
    yes: bool,
) -> tuple[Path | None, int]:
    """Move the repos of the mono-stack workspace `session` into stack `stack` of a multi-stack workspace.

    Displays the exact plan and confirms with `[y/N]` before moving files.
    Pins plugin-provided stack values (such as database name and ports) so the stack keeps
    its exact local database and ports, repairs git worktree links, rewrites the config with
    `[stacks.<stack>]`, and refreshes.
    Returns `(new_stack_root, exit_code)`; the root is None on a dry run or a failure.
    """
    assert session.workspace is not None
    assert session.config_path is not None
    ws = session.workspace
    root = ws.root.resolve()
    stack = stacks.validate_name(stack, kind="stack")

    for loc in session.locations:
        if loc.problem == "forgotten":
            raise UsageError(
                f"cannot move {ws.name!r}: {loc.name} has a forgotten worktree; "
                "remove or recreate it first"
            )

    dest = root / stack
    staging = root / ".ow-promote-tmp"
    if staging.exists():
        raise UsageError(f"temporary staging directory already exists: {staging}")

    preserved_values = dict(session.workspace_layer.values)
    newly_pinned = pin_stack_values(
        session.plugins,
        preserved_values,
        ws=ws,
        siblings=(),
        global_settings=global_settings(session.plugins),
    )

    entries_to_move = sorted(
        (p for p in root.iterdir() if p.name not in (staging.name, ".ow")),
        key=lambda p: p.name,
    )

    def _move_existing() -> None:
        staging.mkdir(parents=False, exist_ok=False)
        for entry in entries_to_move:
            shutil.move(str(entry), str(staging / entry.name))
        staging.rename(dest)

    def _update_config_and_refresh() -> None:
        root_cfg = root / ".ow" / "config.toml"
        refresh.migrate_lock_to_prefix(root, stack)
        dropped = config.promote_to_multi(
            root_cfg,
            stack,
            dict(session.accepted_bases),
            preserved_values,
            declared=session.declared,
            remotes_of=remotes_of,
        )
        print_dropped(dropped)
        index.add(root)
        reloaded = open_session(str(dest), need_workspace=True, plugins=session.plugins, cwd=dest)
        refresh_workspace(reloaded)

    steps: list[Step] = [
        OwStep(
            shown=f"# move existing workspace contents into {stack}/",
            run=_move_existing,
        ),
    ]
    for loc in session.locations:
        new_wt = dest / loc.path.name
        steps.append(
            GitStep(("git", "-C", str(loc.bare), "worktree", "repair", str(new_wt)))
        )

    pinned_notes = [f"{k} = {v!r}" for k, v in newly_pinned.items() if isinstance(v, str)]
    pin_note = f" (preserving {', '.join(pinned_notes)})" if pinned_notes else ""
    steps.append(
        OwStep(
            shown=f"# mark {stack}/ as a stack{pin_note} and refresh generated files",
            run=_update_config_and_refresh,
        )
    )

    notes = (f"making mono-stack workspace {root.name!r} a multi-stack workspace ({stack}/ holds its repos)",)
    outcome = run_batch(
        Batch(
            root=root,
            repos=(RepoPlan(repo=root.name, steps=tuple(steps), notes=notes),),
        ),
        prompt=True,
        dry_run=dry_run,
        yes=yes,
    )
    if dry_run or not outcome.mutated or outcome.exit_code != 0:
        return None, outcome.exit_code
    return dest, 0
