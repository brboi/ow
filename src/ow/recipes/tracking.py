"""The steps that make a remote branch the upstream of a local one."""

from __future__ import annotations

from ow.core.plan import GitStep


def tracking_steps(
    path: str, branch: str, remote: str, remote_branch: str | None = None
) -> tuple[GitStep, ...]:
    """The steps that make `<remote>/<remote_branch>` the upstream of `branch`.

    `remote_branch` defaults to `branch`. `branch.<b>.remote` and `merge` name it, and a fetch
    refspec for that one branch lets git resolve `@{u}` (a bare holds no wildcard refspec); the
    refspec is added once, however often the steps run. The upstream need not exist yet: a branch
    never pushed still names where `git push` will create it, and `git pull` fails until then.
    """
    remote_branch = remote_branch or branch
    refspec = f"+refs/heads/{remote_branch}:refs/remotes/{remote}/{remote_branch}"
    return (
        GitStep(
            (
                "git", "-C", path, "config", "--fixed-value", "--replace-all",
                f"remote.{remote}.fetch", refspec, refspec,
            )
        ),
        GitStep(("git", "-C", path, "config", f"branch.{branch}.remote", remote)),
        GitStep(("git", "-C", path, "config", f"branch.{branch}.merge", f"refs/heads/{remote_branch}")),
    )
