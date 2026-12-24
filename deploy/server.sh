#!/bin/sh
# Run in the checked-out repo on the Docker host.
set -eu
store=$1
export LIBSYNC_WEB_HOST="${2:-}"
export LIBSYNC_WEB_OWNER="${3:-}"
if [ -n "$LIBSYNC_WEB_HOST" ]; then
    test -n "$LIBSYNC_WEB_OWNER"
    sudo -n tailscale serve status --json | python3 -c '
import json, os, sys
cfg=json.load(sys.stdin)
host=os.environ["LIBSYNC_WEB_HOST"]
assert host.endswith(":8788") and not cfg.get("AllowFunnel",{}).get(host)
if "8788" in cfg.get("TCP",{}):
    assert cfg["Web"][host]["Handlers"]=={"/":{"Proxy":"http://127.0.0.1:8790"}}
'
fi
test -d "$store/data" && test -f "$store/.env" || exit 1
compose() {
    docker compose -p libsync --env-file "$store/.env" -f deploy/compose.yaml "$@"
}
compose config -q
compose up --build -d --wait
compose exec -T hub python -B - <<'PY'
import json
import os
import time
from urllib.request import Request, urlopen

request = Request("http://127.0.0.1:8787/history",
                  headers={"Authorization": "Bearer " + os.environ["LIBSYNC_HUB_TOKEN"]})
for attempt in range(15):
    try:
        with urlopen(request, timeout=4) as response:
            history = json.load(response)
        assert isinstance(history, list)
        print(f"✓ libsync authenticated · {len(history)} revisions")
        break
    except OSError:
        if attempt == 14:
            raise
        time.sleep(1)
PY

if [ -n "$LIBSYNC_WEB_HOST" ]; then
    sudo -n tailscale serve --bg --https=8788 http://127.0.0.1:8790
    sudo -n tailscale serve status | grep -F "https://$LIBSYNC_WEB_HOST (tailnet only)"
    test "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8790/)" = 403
fi
