"""CLI entry point"""

import logging
import os
import sys
import time

from dotenv import load_dotenv

from libsync.analyze.analyze_rekordbox_library import analyze_rekordbox_library
from libsync.id.get_ids_from_recording import (
    get_track_ids_from_audio_file,
    get_track_ids_from_youtube_link,
)
from libsync.spotify.spotify_auth import validate_spotify_env_vars
from libsync.spotify.sync_rekordbox_to_spotify import sync_rekordbox_to_spotify
from libsync.utils.filepath_utils import get_log_file_path
from libsync.utils.parser_utils import get_cli_argparser
from libsync.utils.rekordbox_library import LibsyncCommand


def setup_logger(logger):
    logger.setLevel(logging.DEBUG)

    # Console handler
    ch = logging.StreamHandler()
    ch.setLevel(logging.DEBUG)

    # File handler — write logs to timestamped file
    log_path = get_log_file_path()
    fh = logging.FileHandler(str(log_path))
    fh.setLevel(logging.DEBUG)

    # Shared formatter
    formatter = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    ch.setFormatter(formatter)
    fh.setFormatter(formatter)

    logger.addHandler(ch)
    logger.addHandler(fh)

    logger.debug(f"Log file: {log_path}")


def get_rekordbox_xml_path_or_throw(args, logger):
    rekordbox_xml_path = args.rekordbox_xml_path or os.getenv("REKORDBOX_XML_PATH")
    if not rekordbox_xml_path:
        logger.error(
            "Error: rekordbox_xml_path is required. "
            "Provide it via --rekordbox_xml_path flag or REKORDBOX_XML_PATH environment variable"
        )
        sys.exit(1)
    return rekordbox_xml_path


def cli():
    """
    parse command line args, call other components
    """

    logger = logging.getLogger("libsync")
    setup_logger(logger)
    load_dotenv()

    start_time = time.time()
    parser = get_cli_argparser()
    args = parser.parse_args()

    verbose = args.verbose
    if verbose >= 2:
        logger.setLevel(level=logging.DEBUG)
    elif verbose == 1:
        logger.setLevel(level=logging.INFO)
    else:
        logger.setLevel(level=logging.ERROR)

    logger.info("running cli()")
    command = args.command

    if command == LibsyncCommand.SYNC:
        validate_spotify_env_vars()
        rekordbox_xml_path = get_rekordbox_xml_path_or_throw(args, logger)

        sync_rekordbox_to_spotify(
            rekordbox_xml_path=rekordbox_xml_path,
            skip_collection_playlist=args.skip_collection_playlist,
            make_playlists_public=args.make_playlists_public,
            include_loose_songs=args.include_loose_songs,
            ignore_spotify_search_cache=args.ignore_spotify_search_cache,
            skip_interactive_mode=args.skip_interactive_mode,
            skip_interactive_mode_pending_tracks=args.skip_interactive_mode_pending_tracks,
            skip_spotify_playlist_sync=args.skip_spotify_playlist_sync,
            dry_run=args.dry_run,
            use_cached_spotify_playlist_data=args.use_cached_spotify_playlist_data,
            overwrite_spotify_playlists=args.overwrite_spotify_playlists,
        )

    elif command == LibsyncCommand.ANALYZE:
        rekordbox_xml_path = get_rekordbox_xml_path_or_throw(args, logger)
        include_loose_songs = args.include_loose_songs

        analyze_rekordbox_library(
            rekordbox_xml_path,
            include_loose_songs,
        )

    elif command == LibsyncCommand.ID:
        # ID command defaults to INFO so users always see progress/results
        if verbose == 0:
            logger.setLevel(logging.INFO)
            for handler in logger.handlers:
                handler.setLevel(logging.INFO)

        subcommand = args.subcommand
        if subcommand == LibsyncCommand.FILE:
            recording_audio_file_path = args.recording_audio_file_path
            get_track_ids_from_audio_file(recording_audio_file_path)

        elif subcommand == LibsyncCommand.YOUTUBE:
            youtube_url = args.youtube_url
            get_track_ids_from_youtube_link(youtube_url)

        elif subcommand == LibsyncCommand.EXPERIMENT:
            import asyncio

            from libsync.id.experiments import run_all_experiments

            experiments = args.experiments.split(",") if args.experiments != "all" else None
            asyncio.run(run_all_experiments(args.recording_audio_file_path, experiments))

    elif command == LibsyncCommand.SOULSEEK:
        # Soulseek defaults to INFO so users see search/download progress.
        if verbose == 0:
            logger.setLevel(logging.INFO)
            for handler in logger.handlers:
                handler.setLevel(logging.INFO)

        from libsync.soulseek.runner import run_soulseek

        run_soulseek(args)

    logger.info(f"total runtime: {(time.time() - start_time):.3f} seconds")


def main():
    cli()


if __name__ == "__main__":
    main()
