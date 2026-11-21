"""Credential validation and aioslsk client construction.

All aioslsk imports are lazy (inside functions) so that importing this module
never requires the (beta) aioslsk dependency to be installed.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import TYPE_CHECKING, Any

from libsync.utils.constants import SOULSEEK_LISTEN_PORT
from libsync.utils.filepath_utils import get_soulseek_download_dir

if TYPE_CHECKING:
    from aioslsk.client import SoulSeekClient
    from aioslsk.settings import Settings

logger = logging.getLogger("libsync")

REQUIRED_SOULSEEK_ENV_VARS = [
    "SOULSEEK_USERNAME",
    "SOULSEEK_PASSWORD",
]


def validate_soulseek_env_vars() -> None:
    """Exit with a friendly message if Soulseek credentials are not configured."""
    missing_vars = [var for var in REQUIRED_SOULSEEK_ENV_VARS if not os.environ.get(var)]
    if missing_vars:
        print("Error: Missing required Soulseek environment variables:", file=sys.stderr)
        for var in missing_vars:
            print(f"  - {var}", file=sys.stderr)
        print(
            "\nUse a DEDICATED second Soulseek account (not your SoulseekQt login — "
            "the server allows only one connection per username). Set these in your "
            ".env file or environment. See .env.example for reference.",
            file=sys.stderr,
        )
        sys.exit(1)


def build_settings(
    username: str | None = None,
    password: str | None = None,
    download_dir: str | None = None,
    listen_port: int | None = None,
) -> Settings:
    """Build an aioslsk ``Settings`` from env (or explicit overrides).

    Only credentials are required by aioslsk; we additionally set a listening
    port (so peers can reverse-connect for transfers) and a download directory.
    We deliberately leave shared directories empty — this is a throwaway leech
    account; sharing is an opt-in later phase.
    """
    from aioslsk.settings import CredentialsSettings, Settings

    username = username or os.environ["SOULSEEK_USERNAME"]
    password = password or os.environ["SOULSEEK_PASSWORD"]
    download_dir = download_dir or str(get_soulseek_download_dir())
    listen_port = listen_port if listen_port is not None else SOULSEEK_LISTEN_PORT

    settings = Settings(credentials=CredentialsSettings(username=username, password=password))
    # Be tolerant of aioslsk's nested-settings shape across beta versions.
    _set_nested(settings, ("network", "listening", "port"), listen_port)
    _set_nested(settings, ("shares", "download"), download_dir)
    return settings


def build_client(settings: Settings | None = None) -> SoulSeekClient:
    """Construct (but do not start) an aioslsk ``SoulSeekClient``."""
    from aioslsk.client import SoulSeekClient

    return SoulSeekClient(settings or build_settings())


def _set_nested(obj: Any, path: tuple[str, ...], value: Any) -> None:
    """Best-effort assignment of a nested attribute; log if the shape changed."""
    target = obj
    try:
        for attr in path[:-1]:
            target = getattr(target, attr)
        setattr(target, path[-1], value)
    except AttributeError:
        logger.warning(
            "aioslsk Settings shape changed: could not set %s; using library default",
            ".".join(path),
        )
