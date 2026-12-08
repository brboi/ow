"""Shared local service hookspecs (`DatabaseService`, `SmtpService`).

Service plugins like `postgres` and `mailsink` contribute connection details;
consumer plugins like `odoo` read them through `answers(...)` without knowing
which backend provides them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ow.core.plugins import hookspec

if TYPE_CHECKING:
    from ow.core.workspace import Workspace


@dataclass(frozen=True, kw_only=True)
class ContainerAddress:
    """Where a container reaches a service that itself runs as a container: by `host`, its name, and its
    `port` inside `network`, an engine network the service is attached to.

    A container joining `network` needs no route to the host, which rootless engines restrict
    (`host.docker.internal` from a bridge network) and firewalls often drop.
    """

    network: str
    host: str
    port: int


@dataclass(frozen=True, kw_only=True)
class DatabaseService:
    """Database connection details contributed by a database plugin.

    `host`/`port` is how a process of the host reaches the server.
    `user`/`password` is the role applications connect with (not a superuser).
    `admin_user`/`admin_password` is the superuser, for plugins that need to create
    roles or databases; do not assume its password equals `password`.
    Both default to empty when a provider has no superuser to expose.
    `web_url` is the database's web UI (e.g. pgweb), when one runs.
    `container` is how other containers reach the server, when it runs in one.
    """

    host: str
    port: int
    user: str
    password: str
    web_url: str | None = None
    drop: Callable[[str], None] | None = None
    admin_user: str = ""
    admin_password: str = ""
    container: ContainerAddress | None = None


@dataclass(frozen=True, kw_only=True)
class SmtpService:
    """SMTP server details contributed by a mail-capture plugin."""

    host: str
    port: int
    web_url: str | None = None


class ServicesSpec:
    """Hookspec for shared local service contributions."""

    @hookspec
    def database_service(self, ws: Workspace) -> DatabaseService | None:
        """Return DatabaseService connection details, or None."""

    @hookspec
    def smtp_service(self, ws: Workspace) -> SmtpService | None:
        """Return SmtpService connection details, or None."""
