"""contains constants used across modules"""

import os
from enum import Enum


class SpotifyMappingDbFlags(str, Enum):
    """enum with database flag strings"""

    NOT_ON_SPOTIFY = "libsync:NOT_ON_SPOTIFY"
    SKIP_TRACK = "libsync:SKIP_TRACK"


class InteractiveWorkflowCommands(str, Enum):
    """enum with song match interactive workflow command strings"""

    NOT_ON_SPOTIFY = "NOT_ON_SPOTIFY"
    EXIT_AND_SAVE = "EXIT_AND_SAVE"
    SKIP_TRACK = "SKIP_TRACK"
    SKIP_REMAINING = "SKIP_REMAINING"
    CANCEL = "CANCEL"


# Constants

ARTIST_LIST_DELIMITERS = r",| & |vs\.|\n|ft\.|feat\.|featuring| / |; "
NUMBER_OF_RESULTS_PER_QUERY = 5
MINIMUM_SIMILARITY_THRESHOLD_NEW_MATCHES = 0.95
MINIMUM_SIMILARITY_THRESHOLD_PENDING_MATCHES = 0.7
SPOTIFY_TRACK_URI_PREFIX = "spotify:track:"
SPOTIFY_API_ITEMS_PER_PAGE = 100
SPOTIFY_API_GET_TRACKS_ITEMS_PER_PAGE = 50
SPOTIFY_API_MAX_CONCURRENT_PLAYLIST_WRITES = int(
    os.environ.get("SPOTIFY_MAX_CONCURRENT_PLAYLIST_WRITES", "5")
)  # Max playlists overwritten in parallel - limits the API burst to reduce 429s

NUM_SHAZAM_MATCHES_THRESHOLD = 4

# Shazam processing configuration
SHAZAM_SEGMENT_LENGTH_MS = 15000  # 15 seconds - optimal for Shazam accuracy
SHAZAM_MAX_CONCURRENT = int(
    os.environ.get("SHAZAM_MAX_CONCURRENT", "1")
)  # Max parallel Shazam API requests (tunable via env var)
SHAZAM_REQUEST_DELAY = float(
    os.environ.get("SHAZAM_REQUEST_DELAY", "6.0")
)  # Seconds between API requests (tunable via env var)
SHAZAM_FFMPEG_WORKERS = 4  # Max parallel FFmpeg processes

# Two-pass recognition strategy
SHAZAM_PASS1_STEP_MS = 30000  # Discovery pass: 30s steps
SHAZAM_PASS2_STEP_MS = 7500  # Gap-filling pass: 7.5s steps
SHAZAM_MIN_GAP_MS = 45000  # Only fill gaps >45s

# Confidence scoring
SHAZAM_MIN_MATCHES = 2  # Minimum matches for detection
SHAZAM_MIN_CONFIDENCE = 0.7  # Minimum composite confidence score


# Soulseek configuration
# Minimum seconds between consecutive searches. The server bans for ~30 min on
# excessive searches (sldl uses ~34 searches / 220s ≈ 6.5s apart); stay under it.
SOULSEEK_SEARCH_INTERVAL_S = float(os.environ.get("SOULSEEK_SEARCH_INTERVAL_S", "6.5"))
# How long to collect streamed peer results after sending a search before ranking.
SOULSEEK_SEARCH_COLLECT_S = float(os.environ.get("SOULSEEK_SEARCH_COLLECT_S", "6.0"))
# Max simultaneous file transfers.
SOULSEEK_MAX_CONCURRENT_DOWNLOADS = int(os.environ.get("SOULSEEK_MAX_CONCURRENT_DOWNLOADS", "3"))
# Local listening port advertised to peers so they can reverse-connect for transfers.
SOULSEEK_LISTEN_PORT = int(os.environ.get("SOULSEEK_LISTEN_PORT", "2234"))
# Match score (0-1) at/above which a candidate is considered a confident match.
SOULSEEK_CONFIDENT_MATCH_SCORE = 0.55


# Flags

USE_RB_TO_SPOTIFY_MATCHES_CACHE = True
DEBUG_SIMILARITY = False

FORCE_REDO_SHAZAM = False
SHOW_URL_IN_SHAZAM_OUTPUT = False

MAX_RETRIES = 5
