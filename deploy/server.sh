#!/bin/sh
# Run in the checked-out repo on the Docker host.
set -eu
store=$1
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
