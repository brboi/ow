"""The import boundary of ow's built-in plugins.

ow has no public plugin API: its plugins are the ones shipped in ``ow.plugins``, and they import hooks,
data records, errors and helpers exclusively from this module, never from internal ``ow.core.*`` or
``ow.specs.*`` modules (``tests/plugins/test_builtin_imports.py`` enforces it).

Which hooks abort a command when they raise and which only warn is documented per hook in
``ow.core.plugins.CoreSpec``.
"""

from __future__ import annotations

from pathlib import Path

from ow.core.container_engine import detect_container_engine
from ow.core.facts import RepoFacts
from ow.core.plugins import (
    Answers,
    Diagnostic,
    GeneratedFile,
    KnownRepo,
    ResolvedRepo,
    ResolvedSpec,
    RunCommand,
    SandboxMounts,
    Setting,
    StackInfo,
    StatusInfo,
    hookimpl,
)
from ow.core.stacks import MultiWorkspace, is_port_free
from ow.core.workspace import Repo, Workspace
from ow.errors import PluginError, UsageError
from ow.specs.editors import DebugLaunch, EditorContribution
from ow.specs.python_env import PythonEnvironment, WorkspaceVenv, resolve_workspace_python, workspace_venv
from ow.specs.services import ContainerAddress, DatabaseService, SmtpService


def resolve_stack_python(ws: Workspace, answers: Answers) -> Path | None:
    """Return the Python executable of `ws` (its shared or local venv), or None when it has none.

    `answers` is the callable ow hands to hooks such as `ow_generated_files`; the python
    environment is whatever the plugins enabled for `ws` answer to `python_environment`, so `ws`
    may be a sibling stack of the workspace the hook runs for.
    """
    resolved = resolve_workspace_python(ws, answers.for_workspace(ws))
    return resolved[1].path / "bin" / "python" if resolved is not None else None


__all__ = [
    "Answers",
    "ContainerAddress",
    "DatabaseService",
    "DebugLaunch",
    "Diagnostic",
    "EditorContribution",
    "GeneratedFile",
    "KnownRepo",
    "MultiWorkspace",
    "PluginError",
    "PythonEnvironment",
    "Repo",
    "RepoFacts",
    "ResolvedRepo",
    "ResolvedSpec",
    "RunCommand",
    "SandboxMounts",
    "Setting",
    "SmtpService",
    "StackInfo",
    "StatusInfo",
    "UsageError",
    "Workspace",
    "WorkspaceVenv",
    "detect_container_engine",
    "hookimpl",
    "is_port_free",
    "resolve_stack_python",
    "workspace_venv",
]
