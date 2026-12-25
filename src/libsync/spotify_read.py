"""Read-only Spotify Web API client for the private hub. No desktop credential cache."""

import base64
import hashlib
import json
import math
import re
import secrets
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

SCOPE = "playlist-read-private"
ID = re.compile(r"[A-Za-z0-9]{22}")
ACCOUNTS = "https://accounts.spotify.com"
API = "https://api.spotify.com/v1"


class SpotifyError(Exception):
    """Only fixed, display-safe messages cross the gateway."""

    def __init__(self, message, *, status=0, retry_at=0):
        super().__init__(message)
        self.status = status
        self.retry_at = retry_at


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _request(url, *, token=None, form=None):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, urlencode(form).encode() if form else None, headers)
    try:
        with build_opener(_NoRedirect).open(request, timeout=15) as response:
            data = json.load(response)
            if not isinstance(data, dict):
                raise ValueError
            return data
    except HTTPError as exc:
        with exc:
            if exc.code == 429:
                try:
                    delay = int(exc.headers.get("Retry-After", ""))
                    if delay <= 0:
                        raise ValueError
                except ValueError:
                    delay = 60
                try:
                    quota = json.load(exc)["error"]["reason"] == "QUOTA_EXCEEDED"
                except (ValueError, TypeError, KeyError):
                    quota = False
                raise SpotifyError(
                    "Spotify quota exhausted." if quota else "Spotify rate limit reached.",
                    status=429,
                    retry_at=math.ceil(time.time()) + delay,
                ) from None
            if exc.code == 401 or (form and exc.code == 400):
                raise SpotifyError("Reconnect to Spotify.", status=401) from None
            if exc.code in (403, 404):
                raise SpotifyError("Spotify denied access.", status=exc.code) from None
            raise SpotifyError("Spotify request failed.", status=exc.code) from None
    except (URLError, OSError, ValueError):
        raise SpotifyError("Could not reach Spotify. Try again.") from None


def authorization(client_id, redirect, state):
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    query = urlencode(
        dict(
            client_id=client_id,
            response_type="code",
            redirect_uri=redirect,
            scope=SCOPE,
            state=state,
            code_challenge_method="S256",
            code_challenge=challenge.decode().rstrip("="),
            show_dialog="true",
        )
    )
    return verifier, f"{ACCOUNTS}/authorize?{query}"


def grant(client_id, *, refresh=None, **params):
    if refresh:
        params = dict(grant_type="refresh_token", refresh_token=refresh)
    else:
        params["grant_type"] = "authorization_code"
    result = _request(ACCOUNTS + "/api/token", form=dict(client_id=client_id, **params))
    if set(result.get("scope", SCOPE if refresh else "").split()) != {SCOPE}:
        raise SpotifyError("Spotify did not grant just playlist read access.", status=401)
    token = result.get("access_token")
    next_refresh = result.get("refresh_token") or refresh
    if not token or not next_refresh:
        raise SpotifyError("Reconnect to Spotify.", status=401)
    return token, next_refresh, time.time() + int(result.get("expires_in", 3600)) - 60


def identity(token):
    profile = _request(API + "/me", token=token)
    if not profile.get("id"):
        raise SpotifyError("Unable to verify the Spotify account.")
    return dict(
        account=profile.get("account_id") or profile["id"],
        user=profile["id"],
        name=profile.get("display_name") or profile["id"],
    )


def pages(get, path):
    """Use known endpoints and offsets. Never forward credentials to a pagination URL."""
    offset = 0
    total = None
    while True:
        page = get(f"{path}?limit=50&offset={offset}")
        items = page.get("items")
        if total is None:
            total = page.get("total")
        if (
            type(total) is not int
            or total != page.get("total")
            or page.get("offset") != offset
            or not isinstance(items, list)
            or offset + len(items) > total
            or "next" not in page
            or (not items and total != 0)
        ):
            raise SpotifyError("Incomplete playlist. Retry sync.")
        yield from items
        offset += len(items)
        if offset == total and not page["next"]:
            return
        if offset >= total or not page["next"]:
            raise SpotifyError("Playlist changed while reading. Retry sync.")


def compact(entry):
    if entry is None:
        return {"skip": "Unavailable"}
    item = entry.get("item", entry.get("track"))
    if entry.get("is_local") or (item and item.get("is_local")):
        return {"skip": "Local file"}
    if not item or item.get("is_playable") is False or item.get("restrictions"):
        return {"skip": "Unavailable"}
    if item.get("type") != "track":
        return {"skip": "Other media"}
    uri = item.get("uri", "")
    if not re.fullmatch(r"spotify:track:[A-Za-z0-9]{22}", uri):
        return {"skip": "Unavailable"}
    return dict(
        uri=uri,
        title=item.get("name") or "Unknown track",
        artist=", ".join(a["name"] for a in item.get("artists", []) if a.get("name")),
        explicit=bool(item.get("explicit")),
    )


class Reader:
    def __init__(self, client_id, credentials, checkpoint):
        self.client_id = client_id
        self.credentials = credentials
        self.checkpoint = checkpoint
        self.next_call = 0

    def get(self, path):
        for attempt in range(2):
            time.sleep(max(0, self.next_call - time.monotonic()))
            self.checkpoint()
            if attempt or time.time() >= self.credentials["expires"]:
                token, refresh, expires = grant(self.client_id, refresh=self.credentials["refresh"])
                self.credentials.update(token=token, refresh=refresh, expires=expires)
                self.checkpoint(self.credentials)
            self.next_call = time.monotonic() + 0.4
            try:
                return _request(API + path, token=self.credentials["token"])
            except SpotifyError as exc:
                if exc.status != 401 or attempt:
                    raise

    def playlists(self, selected):
        result = {}
        for row in pages(self.get, "/me/playlists"):
            if row and row.get("id") in selected:
                pid = row["id"]
                if pid in result:
                    raise SpotifyError("Playlist index changed. Retry sync.")
                if row["owner"]["id"] == self.credentials["user"] and row.get("snapshot_id"):
                    result[pid] = row["snapshot_id"]
        return result

    def tracks(self, pid, version):
        if not ID.fullmatch(pid):
            raise ValueError
        path = f"/playlists/{pid}"
        tracks = [compact(entry) for entry in pages(self.get, path + "/items")]
        if self.get(path + "?fields=snapshot_id").get("snapshot_id") != version:
            raise SpotifyError("Playlist changed while reading. Retry sync.")
        return tracks
