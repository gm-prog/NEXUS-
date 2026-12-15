#!/usr/bin/env python3
# Ruff exceptions are local to this small command-line helper: it writes its result to
# stdout for the shell wrapper, and its error messages are user-facing text.
# ruff: noqa: T201, TRY003
"""Single source of truth for the Phase 1A Compose project name.

Every checkout derives its own project name so that two checkouts on one Docker
host, or a cleanup step from another worktree, cannot validate, start, read logs
from, or remove another checkout's stack. The name is stable for a given
checkout path and can be overridden explicitly with
``NEXUS_PHASE1A_COMPOSE_PROJECT``.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping

PREFIX = "nexus-phase1a"
ENV_OVERRIDE = "NEXUS_PHASE1A_COMPOSE_PROJECT"
DIGEST_LENGTH = 12
_VALID_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_DRIVE_PREFIX = re.compile(r"^([a-z]):/(.*)$", re.IGNORECASE)
_GIT_BASH_PREFIX = re.compile(r"^/([a-z])/(.*)$", re.IGNORECASE)
_WSL_PREFIX = re.compile(r"^/mnt/([a-z])/(.*)$", re.IGNORECASE)
PathFlavor = Literal["windows", "git-bash", "wsl", "posix"]
SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent


def _runtime_path_flavor() -> PathFlavor:
    if os.environ.get("MSYSTEM"):
        return "git-bash"
    if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
        return "wsl"
    return "windows" if os.name == "nt" else "posix"


def normalize_path(value: str, *, flavor: PathFlavor | None = None) -> str:
    """Normalize a path string so bash and Python hash the same checkout identically.

    Windows drive paths, Git Bash ``/c/...`` paths, and WSL ``/mnt/c/...`` paths
    share a case-insensitive Windows identity. Slash-prefixed Windows forms are
    recognized only when their path flavor is explicit or detected at runtime.
    """
    path_flavor = _runtime_path_flavor() if flavor is None else flavor
    windows_path = value.replace("\\", "/")
    windows = _DRIVE_PREFIX.match(windows_path)
    normalized = windows_path if windows or path_flavor != "posix" else value
    wsl = _WSL_PREFIX.match(normalized) if path_flavor == "wsl" else None
    git_bash = _GIT_BASH_PREFIX.match(normalized) if path_flavor == "git-bash" else None
    if windows:
        normalized = f"win:{windows.group(1).lower()}:/{windows.group(2)}".casefold()
    elif wsl:
        normalized = f"win:{wsl.group(1).lower()}:/{wsl.group(2)}".casefold()
    elif git_bash:
        normalized = f"win:{git_bash.group(1).lower()}:/{git_bash.group(2)}".casefold()
    elif normalized.startswith("//"):
        normalized = "//" + normalized[2:].rstrip("/")
    return normalized.rstrip("/") or "/"


def canonical_checkout_path(checkout: str | Path, *, flavor: PathFlavor | None = None) -> str:
    value = os.fspath(checkout)
    path_flavor = _runtime_path_flavor() if flavor is None else flavor
    if _DRIVE_PREFIX.match(value.replace("\\", "/")) or value.startswith("/"):
        return normalize_path(value, flavor=path_flavor)
    return normalize_path(os.path.realpath(Path(checkout).resolve()), flavor=path_flavor)


def project_name(
    checkout: str | Path = REPO_ROOT,
    *,
    environ: Mapping[str, str] | None = None,
    flavor: PathFlavor | None = None,
) -> str:
    """Return the Compose project name for ``checkout``.

    An explicit ``NEXUS_PHASE1A_COMPOSE_PROJECT`` override wins, but must be a valid
    Compose project name; an invalid override fails instead of silently falling back.
    """
    env = os.environ if environ is None else environ
    override = env.get(ENV_OVERRIDE, "").strip()
    if override:
        if not _VALID_NAME.match(override):
            raise ValueError(
                f"{ENV_OVERRIDE}={override!r} is not a valid Compose project name; "
                "use lowercase letters, digits, hyphens or underscores"
            )
        return override
    digest = hashlib.sha256(
        canonical_checkout_path(checkout, flavor=flavor).encode("utf-8")
    ).hexdigest()
    return f"{PREFIX}-{digest[:DIGEST_LENGTH]}"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    checkout = args[0] if args else REPO_ROOT
    try:
        print(project_name(checkout))
    except ValueError as error:
        print(f"phase1a: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
