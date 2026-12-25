"""Single-owner Spotify cache. Separate from library revisions and portable archives."""

import json
import secrets
import threading
import time
from collections import Counter
from contextlib import contextmanager

from libsync import spotify_read as api
from libsync.hub import Problem
from libsync.spotify_compare import compare, playlist_links

TTL = 24 * 3600


class Cancelled(Exception):
    pass


class Spotify:
    def __init__(self, hub, host, client_id):
        self.hub = hub
        self.client_id = client_id
        self.redirect = f"https://{host}/spotify/callback"
        index = hub.root / "catalog.json"
        self.links, self.issues = playlist_links(
            json.loads(index.read_bytes()) if index.exists() else {}
        )
        with hub._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS spotify_control
                (hub TEXT PRIMARY KEY, payload TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS spotify_snapshots
                (hub TEXT, playlist TEXT, version TEXT, fetched BIGINT, items TEXT,
                 PRIMARY KEY(hub,playlist))""")
            self.sql(db, "INSERT INTO spotify_control VALUES (?, '{}') ON CONFLICT DO NOTHING")
        # Exactly one browser gateway per deployment. Never resume a pull on boot.
        with self.edit() as (db, state):
            if state.get("job", {}).get("running"):
                state["job"].update(running=False, message="Interrupted. Resume when ready.")
            state.pop("login", None)
            state.pop("exchange", None)
            self.expire(db)

    def sql(self, db, query, *args):
        return db.execute(query.replace("?", "%s") if self.hub.dsn else query, (self.hub.id, *args))

    @contextmanager
    def edit(self, run=None):
        # Short transactions only. No network I/O while holding the per-hub lock.
        with self.hub._db() as db:
            lock = " FOR UPDATE" if self.hub.dsn else ""
            if not self.hub.dsn:
                db.execute("BEGIN IMMEDIATE")
            raw = self.sql(db, "SELECT payload FROM spotify_control WHERE hub=?" + lock).fetchone()[
                0
            ]
            state = json.loads(raw)
            if run is not None and (
                state.get("job", {}).get("id") != run or not state["job"]["running"]
            ):
                raise Cancelled
            yield db, state
            new = json.dumps(state)
            if new != raw:
                db.execute(
                    "UPDATE spotify_control SET payload=%s WHERE hub=%s"
                    if self.hub.dsn
                    else "UPDATE spotify_control SET payload=? WHERE hub=?",
                    (new, self.hub.id),
                )

    def expire(self, db):
        self.sql(
            db, "DELETE FROM spotify_snapshots WHERE hub=? AND fetched<=?", int(time.time()) - TTL
        )

    def cleanup(self, stop):
        while not stop.wait(300):
            try:
                with self.edit() as (db, state):
                    self.expire(db)
                    if state.get("login", {}).get("until", 0) < time.time():
                        state.pop("login", None)
            except Exception:
                # Reads also enforce expiry. Retry cleanup on the next tick.
                continue

    def begin(self):
        if not self.client_id:
            raise Problem(503, "Configure the Spotify client ID on the hub.")
        state, cookie = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        verifier, url = api.authorization(self.client_id, self.redirect, state)
        with self.edit() as (_, control):
            if control.get("job", {}).get("running"):
                raise Problem(409, "Wait for the current sync to finish.")
            if control.get("retry", 0) > time.time():
                raise Problem(429, "Wait for Spotify's retry time.")
            control.pop("exchange", None)
            control["login"] = dict(
                state=state, cookie=cookie, verifier=verifier, until=time.time() + 600
            )
        return url, cookie

    def authorize(self, state, cookie, code):
        with self.edit() as (_, control):
            login = control.get("login")
            if (
                not login
                or login["until"] < time.time()
                or not cookie
                or not secrets.compare_digest(login["cookie"], cookie)
                or not secrets.compare_digest(login["state"], state)
            ):
                raise Problem(403, "Start a new Spotify connection from the library.")
            control.pop("login")
            control["exchange"] = state
        try:
            if not code:
                raise api.SpotifyError("Spotify connection cancelled.")
            token, refresh, expires = api.grant(
                self.client_id,
                code=code,
                code_verifier=login["verifier"],
                redirect_uri=self.redirect,
            )
            profile = api.identity(token)
        except api.SpotifyError as exc:
            with self.edit() as (_, control):
                if control.get("exchange") == state:
                    control.pop("exchange")
                    control["notice"] = str(exc)
                    control["retry"] = max(control.get("retry", 0), exc.retry_at)
            return
        with self.edit() as (_, control):
            if control.get("exchange") != state:
                raise Problem(403, "Connection expired.")
            control.pop("exchange")
            if control.get("credentials", profile)["account"] != profile["account"]:
                control["notice"] = "Different account. Disconnect the current account first."
                return
            control["credentials"] = dict(**profile, token=token, refresh=refresh, expires=expires)
            control.pop("notice", None)
            control.pop("reauth", None)

    def disconnect(self):
        with self.edit() as (db, state):
            retry = state.get("retry", 0)
            state.clear()
            state["retry"] = retry
            self.sql(db, "DELETE FROM spotify_snapshots WHERE hub=?")

    def status(self, *, results=True):
        with self.edit() as (db, state):
            self.expire(db)
            cache = {}
            if results:
                for pid, fetched, items in self.sql(
                    db, "SELECT playlist,fetched,items FROM spotify_snapshots WHERE hub=?"
                ):
                    if pid in self.links:
                        cache[pid] = dict(fetched=fetched, items=json.loads(items))
        result = dict(
            configured=bool(self.client_id),
            name=state.get("credentials", {}).get("name"),
            reauth=state.get("reauth", False),
            notice=state.get("notice", ""),
            retry=state.get("retry", 0),
            job=state.get("job", {}),
        )
        if results:
            lists = []
            for pid, (parts, _) in self.links.items():
                info = state.get("checks", {}).get(pid, {})
                saved = cache.get(pid, {})
                items = saved.get("items", [])
                skips = Counter(t["skip"] for t in items if "skip" in t)
                lists.append(
                    dict(
                        id=pid,
                        parts=parts,
                        checked=info.get("checked"),
                        error=info.get("error"),
                        fetched=saved.get("fetched"),
                        expires=saved.get("fetched", 0) + TTL,
                        count=len(items),
                        skipped=skips,
                        selected=pid in state.get("selected", self.links),
                    )
                )
            result.update(lists=lists, issues=self.issues, rows=[])
            if cache:
                revision = self.hub.state()
                result.update(
                    revision=revision["revision"],
                    rows=compare(revision["tracks"], self.links, cache),
                )
        return result

    def start(self, selected, pilot=None):
        if (
            not isinstance(selected, list)
            or not selected
            or any(not isinstance(p, str) or p not in self.links for p in selected)
            or len(set(selected)) != len(selected)
            or (pilot is not None and pilot not in selected)
        ):
            raise Problem(400, "Select linked playlists.")
        targets = [pilot] if pilot else selected
        with self.edit() as (db, state):
            if state.get("job", {}).get("running"):
                return state["job"]
            if not self.client_id or not state.get("credentials") or state.get("reauth"):
                raise Problem(403, "Connect Spotify first.")
            if state.get("retry", 0) > time.time():
                raise Problem(429, "Wait for Spotify's retry time.")
            state.pop("login", None)
            state.pop("exchange", None)
            state.pop("notice", None)
            state["selected"] = selected
            for pid in set(self.links) - set(selected):
                self.sql(db, "DELETE FROM spotify_snapshots WHERE hub=? AND playlist=?", pid)
                state.get("checks", {}).pop(pid, None)
            job = state["job"] = dict(
                id=secrets.token_hex(12),
                running=True,
                started=int(time.time()),
                total=len(targets),
                checked=0,
                changed=0,
                reused=0,
                blocked=0,
                pilot=pilot,
                message="",
            )
            credentials = state["credentials"]
        threading.Thread(
            target=self.run, args=(job["id"], targets, credentials), daemon=True
        ).start()
        return job

    def run(self, run, targets, credentials):
        def checkpoint(updated=None):
            with self.edit(run) as (_, state):
                if updated:
                    state["credentials"] = updated

        error = None
        try:
            reader = api.Reader(self.client_id, credentials, checkpoint)
            versions = reader.playlists(set(targets))
            # An interrupted run must not mark known changes as current.
            with self.edit(run) as (db, state):
                current = dict(
                    self.sql(db, "SELECT playlist,version FROM spotify_snapshots WHERE hub=?")
                )
                for pid in targets:
                    if pid in current and versions.get(pid) != current[pid]:
                        state.setdefault("checks", {}).setdefault(pid, {})["error"] = (
                            "Refresh incomplete."
                        )
            for pid in targets:
                version = versions.get(pid)
                issue = None
                if not version:
                    issue = "Missing or not owned by this account."
                else:
                    try:
                        self.refresh(run, reader, pid, version)
                    except api.SpotifyError as exc:
                        if exc.status not in (403, 404):
                            raise
                        issue = str(exc)
                if issue:
                    with self.edit(run) as (_, state):
                        state.setdefault("checks", {}).setdefault(pid, {})["error"] = issue
                        state["job"]["blocked"] += 1
        except Cancelled:
            return
        except api.SpotifyError as exc:
            error = exc
        except Exception:
            error = api.SpotifyError("Sync interrupted. Check the hub and resume.")
        try:
            with self.edit(run) as (_, state):
                job = state["job"]
                job.update(running=False, finished=int(time.time()))
                if error:
                    job["message"] = str(error)
                    state["retry"] = error.retry_at
                    if error.status == 401:
                        state["reauth"] = True
        except Cancelled:
            return

    def refresh(self, run, reader, pid, version):
        with self.edit(run) as (db, state):
            self.expire(db)
            row = self.sql(
                db, "SELECT version,items FROM spotify_snapshots WHERE hub=? AND playlist=?", pid
            ).fetchone()
            reuse = bool(row and row[0] == version)
            if not reuse:
                state.setdefault("checks", {}).setdefault(pid, {})["error"] = "Refresh incomplete."
        items = None if reuse else reader.tracks(pid, version)
        if row and not reuse:
            previous = json.loads(row[1])
            # Missing positions could hide an existing occurrence. Do not infer additions.
            if not any("skip" in item for item in previous):
                known = {item["uri"] for item in previous}
                for item in items:
                    if "uri" in item and item["uri"] not in known:
                        item["added"] = True
        now = int(time.time())
        with self.edit(run) as (db, state):
            if not reuse:
                self.sql(
                    db,
                    """INSERT INTO spotify_snapshots VALUES (?,?,?,?,?)
                    ON CONFLICT (hub,playlist) DO UPDATE SET version=excluded.version,
                    fetched=excluded.fetched, items=excluded.items""",
                    pid,
                    version,
                    now,
                    json.dumps(items),
                )
            state.setdefault("checks", {})[pid] = {"checked": now}
            state["job"]["checked"] += 1
            state["job"]["reused" if reuse else "changed"] += 1
