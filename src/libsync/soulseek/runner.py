"""Entry point that turns parsed CLI args into a Soulseek run.

Builds the want-list from the chosen source, dedupes against what's already on
disk, then launches either the Textual TUI (interactive) or the headless
auto-downloader (``--auto``, ``--no-tui``, or a non-TTY stdout).
"""

from __future__ import annotations

import asyncio
import logging
import sys
from typing import Any

from libsync.soulseek import sources
from libsync.soulseek.config import validate_soulseek_env_vars
from libsync.soulseek.engine import SoulSeekEngine
from libsync.utils.filepath_utils import (
    get_soulseek_download_dir,
    get_soulseek_search_cache_path,
)

logger = logging.getLogger("libsync")


def run_soulseek(args: Any) -> None:
    """Dispatch a ``libsync soulseek <subcommand>`` invocation."""
    validate_soulseek_env_vars()
    subcommand = args.subcommand

    if subcommand == "login-test":
        asyncio.run(_login_test())
        return

    if subcommand == "search":
        want_list = sources.from_query(args.query)
    elif subcommand == "list":
        want_list = sources.from_file(args.source)
    else:
        print(f"Unknown soulseek subcommand: {subcommand}", file=sys.stderr)
        sys.exit(1)

    want_list = sources.dedupe(want_list)
    if not want_list:
        print("No tracks to look up.")
        return

    download_dir = args.download_dir or str(get_soulseek_download_dir())
    pending, skipped = sources.filter_already_downloaded(want_list, download_dir)
    if skipped:
        print(f"Skipping {len(skipped)} track(s) already present in {download_dir}")
    if not pending:
        print("Everything on the want-list is already downloaded.")
        return

    cache = None if args.ignore_cache else _build_cache()
    use_tui = (not args.auto) and (not args.no_tui) and sys.stdout.isatty()

    if use_tui:
        _quiet_console_logging()
        from libsync.soulseek.tui.app import SoulseekApp

        SoulseekApp(pending, cache=cache, download_dir=download_dir).run()
    else:
        asyncio.run(_run_headless(pending, cache, download_dir))


def _build_cache() -> Any:
    from libsync.soulseek.cache import SoulseekSearchCache

    return SoulseekSearchCache(get_soulseek_search_cache_path())


async def _run_headless(want_list: list, cache: Any, download_dir: str) -> None:
    from libsync.soulseek.headless import run_auto

    engine = SoulSeekEngine.from_env(cache=cache)
    try:
        await engine.start()
    except Exception as exc:  # noqa: BLE001 - surface any login/connect failure
        print(f"Soulseek login failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
    try:
        await run_auto(want_list, engine, download_dir=download_dir)
    finally:
        await engine.stop()


async def _login_test() -> None:
    import os

    engine = SoulSeekEngine.from_env(cache=None)
    try:
        await engine.start()
    except Exception as exc:  # noqa: BLE001
        print(f"Login FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
    print(f"Login OK — connected to Soulseek as {os.environ.get('SOULSEEK_USERNAME')!r}.")
    await engine.stop()


def _quiet_console_logging() -> None:
    """Remove console log handlers (keep file logging) so logs don't corrupt the TUI."""
    for name in ("", "libsync"):
        lg = logging.getLogger(name)
        for handler in list(lg.handlers):
            if isinstance(handler, logging.StreamHandler) and not isinstance(
                handler, logging.FileHandler
            ):
                lg.removeHandler(handler)
    logging.getLogger("aioslsk").setLevel(logging.ERROR)
