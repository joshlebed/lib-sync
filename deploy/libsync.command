#!/bin/bash
# Keep the hub's credential and loopback forwarding private to this login.
set -eu
cd "$HOME/.local/share/libsync"
export PYTHONPATH="$PWD/src"
export LIBSYNC_HUB_TOKEN="$(cat token)"
host="$(cat host)"
if [[ -f web-origin ]]; then
    LIBSYNC_WEB_ORIGIN="$(cat web-origin)"
    export LIBSYNC_WEB_ORIGIN
fi
if curl -fsS --max-time 2 http://127.0.0.1:8788/ 2>/dev/null | grep -q 'libsync'; then
    open "${LIBSYNC_WEB_ORIGIN:-http://127.0.0.1:8788}/"
    exit
fi
socket="$PWD/forward-$$"
if ! ssh -fNM -S "$socket" -o BatchMode=yes -o ExitOnForwardFailure=yes \
    -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=3 \
    -L 127.0.0.1:18787:127.0.0.1:8787 "$host"; then
    echo "Opening the last saved library offline."
    exec venv/bin/python -B -m libsync.viewer workspace --open --offline
fi
trap 'ssh -S "$socket" -O exit "$host" 2>/dev/null || true' EXIT
venv/bin/python -B -m libsync.viewer workspace --open
