# Soulseek Client for lib-sync: Engineering Report

> Research artifact. Investigates the Soulseek/SoulseekQt protocol + the locally
> installed client, and proposes how to build a programmatic search/download
> client for lib-sync. Protocol claims were cross-checked against Nicotine+
> (`slskmessages.py`, `SLSKPROTOCOL.md`), aioslsk, Soulseek.NET, and Museek+.

## 1. Executive Summary & Recommended Build Approach

**Build a Python `soulseek/` subpackage inside lib-sync on top of [`aioslsk`](https://github.com/JurgenR/aioslsk) (pure-Python asyncio Soulseek client), driving an interactive Textual `DataTable` picker per track, and authenticating with a *dedicated second free Soulseek account* — not the SoulseekQt credentials.** This is the single decisive recommendation. aioslsk is the only actively maintained, pip-installable, in-process Soulseek library with first-class async `login`/`search`/`download`, so we avoid subprocess/.NET/Node glue. lib-sync already emits `Artist - Title` strings and already calls `asyncio.run` from `cli.py`, so the feature drops in cleanly alongside `spotify/` and `id/`. We deliberately do **not** reuse the on-disk SoulseekQt password despite having proven it is recoverable in cleartext, because the Soulseek server enforces **one connection per username** — logging in as `joshlebed` would kick the user's running SoulseekQt session (and vice versa). A separate account sidesteps that constraint entirely for free.

---

## 2. How Soulseek Works

### The three-layer model (plain terms)

Soulseek is a **centralized-index, decentralized-transfer** P2P network with three cooperating layers:

1. **Central server (`server.slsknet.org`, plain TCP).** It is the phone book and switchboard: it authenticates you, tracks who is online, resolves usernames to IP/port, and *injects* your search query into the network. It never carries search results or file bytes.
2. **Peer connections (client ↔ client, TCP).** Everything that matters flows here: search *results* come back directly from matching peers, and file bytes transfer directly peer-to-peer. Three connection sub-types, selected by a one-character string: `'P'` (peer messaging/results), `'F'` (raw file transfer), `'D'` (distributed search relay).
3. **Distributed network (a tree of peers).** Search queries fan out through a parent/child tree of peers so the server doesn't have to broadcast to everyone. **A download-only client can ignore this entirely** — stay your own branch root at level 0, never accept children. This is fully compliant and is exactly what every leech-style tool (sldl, etc.) does.

The practical consequence for us: we talk to the server to log in and to *launch* searches, then we sit on our peer listening port and collect inbound `'P'` connections carrying results, then we open `'F'` connections to download. aioslsk hides all of this — but understanding it is necessary to evaluate the library and debug it.

### Wire-level essentials

**Framing.** Every server message and every standard peer message is:

```
+--------------------+------------------+------------------------+
| length (uint32 LE) | code (uint32 LE) | payload (variable)     |
+--------------------+------------------+------------------------+
length = 4 (the code) + len(payload)   # length does NOT count itself
```

All integers are little-endian (uint8/16/32/64); `bool` = 1 byte; `string` = `uint32 LE` length prefix + bytes (decode UTF-8, fall back to latin-1/cp1252 — the wire is historically Windows-1252, *not* strictly UTF-8); `ip` = uint32 with octets reversed on decode.

> **Gotcha (verified):** the 4-byte code holds for server and standard peer messages, but **peer-init and distributed messages use a 1-byte (uint8) code**, and the `'F'` file connection has **no framing at all** (raw token/offset/bytes). Keep three separate framers.

**Login handshake — server code 1.** Client sends, in order:

```
string username
string password
uint32 major_version       # see version note below
string md5hex(username + password)   # 32 lowercase hex chars
uint32 minor_version
```

Server replies (code 1): `bool success`; on success → `string greeting/MOTD`, `uint32 your_external_ip`, `string md5hex(password)` *(password only — different from the request hash)*, `bool is_supporter`; on failure → `string reason` (`INVALIDPASS`, `INVALIDUSERNAME`, `SVRFULL`, …) plus optional detail. Auth is username+password only — **no OAuth, no tokens, no 2FA, no password recovery, and registration is implicit (first login claims the name)**. The `qtlogin.php`/`qtversion.txt`/`porttest.php` HTTP endpoints embedded in the SoulseekQt binary are a *separate web/donation/update site*, not part of protocol login — ignore them.

**Search.** Client → server `FileSearch` (code 26): `uint32 token; string query`. Results return **over a peer `'P'` connection** as `FileSearchResponse` (peer code 9, aioslsk calls it `PeerSearchReply`), and **the entire payload is zlib-compressed**. After inflate: `string user; uint32 token (echoes your search); uint32 num_results;` then per result `uint8(1); string filename; uint64 size; string ext; uint32 num_attrs;` then attrs of `uint32 code; uint32 value` (attr codes: `0`=bitrate kbps, `1`=duration s, `2`=VBR, `4`=sample rate Hz, `5`=bit depth); trailing `bool slot_free; uint32 avg_speed; uint32 queue_length; uint32 (=0)`.

**Download.** Modern flow is **queue-first**: downloader sends `QueueUpload` (peer code 43, `string filename`); when a slot frees the **uploader** sends `TransferRequest` (peer code 40, `direction=1, token, filename, filesize`); downloader replies `TransferResponse` (code 41, `token, allowed=true`). Then an `'F'` connection opens and:

```
'F' connection (raw, no framing):
  uploader   sends  uint32 transfer_token   # matches TransferRequest token
  downloader sends  uint64 offset           # 0 = fresh, else resume position
  uploader   streams raw bytes to EOF
  downloader closes the socket  # closing IS the completion signal
```

> **Verified correction:** the token comes from the *uploader* and the offset from the *downloader* (opposite ends), and downloads are initiated by `QueueUpload` (43), not `TransferRequest` — `TransferRequest direction=0` is the legacy path. We never implement this by hand; aioslsk does it.

---

## 3. SoulseekQt (the local client) & On-Disk Investigation

The installed client at `/Applications/SoulseekQt.app` is a Qt 6 universal Mach-O (~7.9 MB, x86_64+arm64), code-signed by **"nir arbel" (Team 5LXL7667Z7)** — Soulseek's author — timestamped 2024-02-02. It is closed source. Its version string is built at runtime from the compile date (`"SoulseekQt build %3.%1.%2 [%4]"`), so there is no static version literal; it speaks the standard binary protocol to `server.slsknet.org` and contains a full MD5 implementation (`MD5::init/update/finalize/hex_digest`, `md5.cc`) used to compute the login digest from the plaintext password.

**Credential storage — answered definitively.** The login username and password are stored in **cleartext on disk**, in two places using the same custom serialized-dictionary format:

- `~/Documents/soulseek_config.config.scd1`
- `~/.SoulseekQt/1/soulseek-client.dat.<timestamp>` (3 rotating ~256 KB files; newest timestamp = current state)

File format (little-endian): a `uint32` record count, then records of `keylen / keyname / value_count / value_count×(value_idx, value_len, bytes)`, then a trailing **link table** of `(key_idx, value_idx)` pairs binding schema keys to values. The `global` record is the schema (names), `global_value` holds the actual value strings, and the link table connects them. In the observed file `username` → value `"joshlebed"` and `password` → an **8-char plaintext alphanumeric string** (not a hash, not obfuscated).

> **Correction to the first-pass hypothesis:** the per-record framing is **not** `<id><len><str>`. That `<id:4LE><len:4LE><keystring>` layout applies only to the value list inside the `global` schema record. Resolve credentials via the link table (or by matching the `username`/`password` *names* in `global`) — **do not hardcode the schema indices 436/468**, which are derived from record ordering and could shift across SoulseekQt versions.

**Security note worth surfacing:** the Soulseek password sits in cleartext in `~/Documents` (a potentially synced folder) and `~/.SoulseekQt`. We should not add a third plaintext copy — read it at runtime, or prefer macOS Keychain / a prompt.

---

## 4. The Identity-Reuse Answer

**Can we reuse the SoulseekQt identity? Technically yes — practically, don't.**

- **Technically:** the password is plaintext on disk, and the login digest is just `md5(username+password)` over those cleartext values. A programmatic aioslsk/Nicotine+-style client can read the creds and log in as `joshlebed`. No decryption needed.

- **The blocking constraint (verified, high confidence):** **the Soulseek server permits exactly ONE active connection per username.** A second login under an already-online name causes the server to **forcibly disconnect the earlier session** via the `Relogged`/`Kicked-from-Server` message (server code 41, empty body). The *second* login wins. So a bot using SoulseekQt's credentials **cannot be online at the same time as SoulseekQt** — they will repeatedly kick each other.

> ⚠️ **Call-out:** This is the single most important design constraint. Sharing credentials between the bot and the GUI is not a "degraded but works" mode — it is mutually destructive. The "one connection per user" policy is *implemented* via the `Relogged` kick (it is not a documented rule in the spec), and you must handle code 41 as a **clean shutdown with no auto-reconnect** (auto-reconnect would create a kick war).

**Recommended path — use a dedicated second free account.** Among the three options:

| Option | Verdict |
|---|---|
| **(a) Reuse SoulseekQt creds** | Rejected — kicks the user's GUI session; password-in-Documents reuse is also a smell. |
| **(b) Separate dedicated account** ✅ | **Recommended.** Registration is implicit (first login claims the name); cost is $0. This is exactly what `sldl`/slskd users do. The bot and SoulseekQt coexist freely. |
| **(c) Single multiplexing proxy (one slskd daemon holding the one connection, both GUI + bot talking to it)** | Possible but heavyweight; true simultaneous independent GUI + bot is impossible by protocol, so a proxy is the *only* way to "share" — overkill for lib-sync. |

Store the second account's password durably (no recovery exists) — `.env` alongside the existing `SPOTIPY_*` vars, or Keychain. Optionally a small donation buys privileges (queue priority over non-privileged users + a permanent non-recycled username) via `CheckPrivileges` (code 92); not required.

---

## 5. Libraries & Tools Landscape — Recommended Foundation

| Tool | Lang | Role | Notes |
|---|---|---|---|
| **aioslsk** ✅ | Python (asyncio) | **Primary, in-process** | GPL-3.0, beta (Dev Status 4), v1.6.3 (2026-01-18), Python 3.10–3.14, actively maintained. `client.searches.search()` / `client.transfers.download()`. |
| **sldl / sockseek** | C#/.NET | Strong fallback / shell-out | Built on Soulseek.NET; already does list→download from CSV/Spotify. Renamed slsk-batchdl→sldl→sockseek. AGPL/GPL-3.0. |
| Soulseek.NET | C# | (powers sockseek) | Real protocol impl, not Python-embeddable. |
| Nicotine+ `pynicotine` | Python/GTK | Reference only | Owns the canonical protocol doc; **no stable API**, GTK-coupled — do not import. |
| f-hj/slsk-client (Node), jgchk/soulseek-ts, bh90210/soul (Go), oknozor/vessel (Rust) | — | Skip | Stale and/or unlicensed; none beats aioslsk for Python. |

**Recommendation: build on aioslsk in-process**, wrapped behind a thin adapter so the GPL-3.0 dependency is isolated (ship it as an optional extra, `lib-sync[soulseek]`, or as its own subpackage — a licensing call for the human, since lib-sync is MIT). Port the ranking heuristics from sockseek's `ResultSorter`/`FileConditions` rather than depending on it. Keep **shell-out to sockseek as a documented fallback** behind a feature flag for hard-to-match tracks.

> **Beta caveat (verified):** aioslsk is Development Status 4 / Beta. Wrap it defensively, pin the version, and confirm field names (`SearchResult.username/has_free_slots/queue_size/avg_speed/shared_items`, `FileData.filename/filesize/extension/attributes`) against the installed release before committing.

---

## 6. Proposed Architecture for lib-sync

### Module layout — `src/libsync/soulseek/`

```
soulseek/
  __init__.py
  engine.py     # SoulseekEngine: async ctx mgr, one client, login once,
                #   search (~6s wait), download (Semaphore(2-4) + progress)
  models.py     # Candidate dataclass; to_candidates() flattens
                #   SearchResult.shared_items, decodes attrs by AttributeKey
  ranking.py    # passes_necessary() hard filter + descending sort_key tuple
                #   (rapidfuzz for strict/fuzzy title+artist)
  tui.py        # Textual CandidatePicker (DataTable, cursor_type="row")
  fallback.py   # Rich Table + Prompt.ask for no-curses environments
  downloader.py # queue mgmt, retry/downrank failed users, tqdm progress
  cache.py      # per-query cache mirroring the Spotify search cache
```

Wire a `soulseek` subcommand into `cli.py`/`parser_utils.py` (reusing the `asyncio.run` pattern in `cli.py`), fed by `RekordboxTrack.artist`/`.name` (already `"{artist} - {name}"`) or the Spotify list.

### Pipeline: search → rank → select → download

1. **Search:** one persistent logged-in client; one `FileSearch` per track with a fixed ~6 s wait (`SearchTimeout` 6 s, max-stale 30 s). **Throttle** — the server bans ~30 min on excessive searches (sockseek limits to ~34 searches / 220 s); cache results per query like the Spotify cache.
2. **Rank:** hard-filter on necessary conditions (accepted format, length within tolerance), then sort.
3. **Select:** interactive Textual picker (or `--no-tui` Rich fallback / `--auto` to take rank #1).
4. **Download:** cap concurrency with `asyncio.Semaphore(2–4)`, prefer free-slot users, retry-and-downrank failed users.

### Result-ranking strategy (port of sockseek `SortKey`, sort **descending**)

Priority high→low: necessary-conditions-met → has-free-upload-slot → quantized fast upload speed → strict title match → fuzzy title → strict artist → fuzzy artist → length within tolerance → format (mp3/lossless) → bitrate in [200,2500] → quantized medium speed → raw bitrate bucket → lossless tiebreaker. **Free slot beats raw speed beats quality** (matches sockseek). Queue length is shown as an info column but is **not** in the sort key.

```python
# soulseek/ranking.py  (excerpt — sort DESCENDING by this tuple)
def sort_key(c, artist, title, want_len):
    name = os.path.basename(c.filename).lower()
    return (int(passes_necessary(c, want_len)),
            int(c.has_free_slots),
            c.avg_speed // (1024 * 650),
            int(title.lower() in name),
            int(fuzz.partial_ratio(title.lower(), name) >= 85),
            int(artist.lower() in c.filename.lower()),
            int(fuzz.partial_ratio(artist.lower(), c.filename.lower()) >= 85),
            int(want_len is None or c.duration is None or abs(c.duration - want_len) <= 3),
            int(ext(c.filename) == "mp3" or ext(c.filename) in LOSSLESS),
            int(c.bitrate is None or 200 <= c.bitrate <= 2500),
            c.avg_speed // (1024 * 350),
            (c.bitrate or 0) // 80,
            ext(c.filename) in LOSSLESS)
```

### TUI choice — Textual `DataTable`

`DataTable` with `cursor_type="row"` is the right fit: columnar, keyboard-navigable, live-updating. Columns: `# / User / File / Fmt / kbps / Size / Slot / Speed / Queue`. Provide a Rich `Table`+`Prompt.ask` fallback for non-TTY/no-curses.

```python
# soulseek/tui.py  (sketch)
class CandidatePicker(App):
    BINDINGS = [("s", "skip", "Skip"), ("q", "quit", "Quit")]
    def __init__(self, label, cands):
        super().__init__(); self.label, self.cands = label, cands
    def compose(self):
        yield Header(); yield Static(f"Pick: {self.label}")
        yield DataTable(cursor_type="row", zebra_stripes=True); yield Footer()
    def on_mount(self):
        t = self.query_one(DataTable)
        t.add_columns("#","User","File","Fmt","kbps","Size","Slot","Spd","Q")
        for i, c in enumerate(self.cands):
            t.add_row(str(i+1), c.username, os.path.basename(c.filename)[:50],
                      ext(c.filename), str(c.bitrate or "?"),
                      f"{c.size//1_000_000}MB",
                      "free" if c.has_free_slots else "busy",
                      f"{c.avg_speed//1024}KB", str(c.queue_size), key=str(i))
        t.focus()
    def on_data_table_row_selected(self, e):
        self.exit(self.cands[int(e.row_key.value)])   # key rows by index
    def action_skip(self): self.exit(None)
```

### Where files land

Default download dir `~/.libsync/downloads` (set `settings.shares.download`), mirroring lib-sync's existing `~/.libsync/data/` convention. **Share at least one real folder** to avoid leecher bans (see §7).

---

## 7. Risks, Etiquette & Legal

- **Sharing is mandatory etiquette.** The ToS says share only files you may legally share; empty-share **leechers get banned**. Configure aioslsk to share at least one non-trivial real folder.
- **IP exposure (inherent to P2P).** File bytes flow directly peer-to-peer, so peers see your real IP. Surface this to the user.
- **Copyright.** Most content on the network is copyrighted; downloading is the user's legal responsibility. lib-sync should make no claims of legality.
- **Rate limits.** The server bans ~30 min for excessive searches — enforce the ~34-searches / 220-s limiter and cache aggressively.
- **One-connection-per-username** (see §4) — handle `Relogged` (code 41) as a clean, non-reconnecting shutdown.
- **Licensing.** aioslsk (GPL-3.0) / sockseek (AGPL/GPL-3.0) vs lib-sync (MIT) — isolate the GPL dependency behind an optional extra; human decision required before merge.

---

## 8. Next-Steps Checklist / MVP Scope

**Spikes first**
- [ ] `pip install aioslsk`; pin version; confirm `SearchResult`/`FileData` field names against the installed release.
- [ ] Register a **dedicated second Soulseek account**; store creds in `.env` (`SOULSEEK_USERNAME`/`SOULSEEK_PASSWORD`) or Keychain. Do **not** reuse `joshlebed`.
- [ ] Smoke test: log in, search one track, download one file, with SoulseekQt **also running** to confirm no mutual kicking.

**MVP**
- [ ] `soulseek/engine.py` — `SoulseekEngine` async ctx manager (login once, search with ~6 s wait, semaphore-capped download).
- [ ] `soulseek/models.py` + `ranking.py` — `Candidate` + sockseek-ported descending sort; rapidfuzz matching.
- [ ] `soulseek/tui.py` (Textual picker) + `fallback.py` (Rich); `--no-tui` / `--auto` flags.
- [ ] Per-query cache (`cache.py`) + the ~34/220 s search throttle.
- [ ] Configure a shared folder + default download dir `~/.libsync/downloads`.
- [ ] `libsync soulseek` subcommand fed by `RekordboxTrack`/Spotify lists.
- [ ] Handle `Relogged`/disconnect as clean shutdown; downrank failed users on retry.

**Deferred / fallback**
- [ ] sockseek shell-out behind a feature flag for hard-to-match tracks.
- [ ] Optional credential-import-from-SoulseekQt helper (read-only, via link table — **not** hardcoded indices) *only if* the user opts to feed it a separate account name.

---

## Confidence & uncertainty notes

- **High confidence:** hostname `server.slsknet.org`, plain TCP/no TLS, framing, login handshake, search code 26 / result code 9 + zlib, one-connection-per-username (`Relogged` 41), cleartext credential storage, aioslsk suitability.
- **Imprecise / configurable:** **server port** — there is *no single standard*. Nicotine+ defaults to **2242**, Soulseek.NET/slskd to **2271** ("works for nearly everyone"), aioslsk to **2416**; all reach the same host. Make it configurable; let aioslsk's default drive it and override only if login fails.
- **Unverified / do not rely on:** `qtversion.txt` purpose (likely an update check); the exact integer SoulseekQt advertises in the Login `version` field (built from compile date, not a static literal) — use aioslsk's published version, do not impersonate SoulseekQt; the obfuscation algorithm (aioslsk-only source) — irrelevant since obfuscation is optional and `'F'`/`'D'` bodies are never obfuscated.
- **Two historical variants:** `TransferResponse` (code 41) trailing field (filesize-if-allowed vs reason-if-denied) — low risk for a download-only client and handled inside aioslsk.

---

### Primary sources

- Nicotine+ protocol doc & source: `doc/SLSKPROTOCOL.md`, `pynicotine/slskmessages.py`, `pynicotine/slskproto.py`, `pynicotine/config.py` — <https://github.com/nicotine-plus/nicotine-plus>
- aioslsk library + docs: <https://github.com/JurgenR/aioslsk>, <https://aioslsk.readthedocs.io/en/latest/SOULSEEK.html>
- Soulseek.NET: <https://github.com/jpdillingham/Soulseek.NET>
- slsk-batchdl / sldl / sockseek: <https://github.com/fiso64/slsk-batchdl>
- slskd: <https://github.com/slskd/slskd>
- Museek+ protocol doc: <https://museek-plus.sourceforge.net/soulseekprotocol.html>
