# Test library sync

The lab has two simulated users on one computer. Each gets a temporary home
folder, a SQLite database, its own local audio files, a review page and a
recovery set. Their only shared state is the disposable hub. No existing
workspaces, Spotify configuration or Rekordbox files are needed. These
profiles do not provide operating system account isolation.

## Walk through a change

1. Run `make lab` on macOS or Linux. The first run may fetch Python and requests.
2. Open Jade's URL, scan and discard. Scan again. Everything should still
   be pending. Pick the laptop rename and one of the two energy values.
3. Review the summary and apply. Open Indigo's URL and accept the server
   rename. A fresh scan on either side should show no differences.
4. Stop with Ctrl+C. All lab files are temporary. Use only generated data.

## Listen without syncing

Open **Library** with `B` to browse local tracks without connecting to the
hub. Use Refresh after adding files. Search by title, artist, album or
filename with `/`, then press Enter. Use ↑ and ↓ to move and Space to play
or pause the selected song. The player stays open while you browse.

Review plays the laptop file when present. Server-only tracks stream
on demand without installing the file. Playback depends on browser codec
support. Titles and artwork come from embedded tags, with a filename and
music note as fallbacks. The lab uses generated 16-second loops and covers.

## Review with the keyboard

The review screen uses a dark theme regardless of your system setting.
A lavender bar marks the selected row. The remaining count turns from
amber to mint when every change has a decision.

Press `C` to check for changes, `/` to search and Enter to focus the list.
Move with ↑ and ↓ or switch filters with `[` and `]`. Press `L` for the
laptop version or `S` for the server version. The selection advances to the
next undecided row. Undo with `U` and redo with Shift+U.

Cmd+Enter or Ctrl+Enter opens the summary. Tab from Back to the apply
button and press Enter to sync. Escape cancels the dialog. Press `?` for
all shortcuts or to turn single-key shortcuts off.

## Rehearse recovery in a persistent test workspace

Use an installed source checkout in a private shell. Keep the scratch
directory separate from any live library. The hub listens on loopback.
This example uses SQLite for a standalone demo. For PostgreSQL install
the hub extra and supply a dedicated empty database through
`LIBSYNC_HUB_DSN`. Never point a rehearsal at an existing server.

```sh
scratch=$(mktemp -d)
export LIBSYNC_HUB_TOKEN=$(python -c 'import secrets; print(secrets.token_hex(32))')
unset LIBSYNC_HUB_DSN
python -m libsync.hub --root "$scratch/server" --port 18787 &
hub_pid=$!
libsync library "$scratch/first" init --device First --hub-port 18787
libsync library "$scratch/second" init --device Second --hub-port 18787
python -c 'from pathlib import Path; from libsync.lab import tone; import sys; tone(Path(sys.argv[1]), 330)' "$scratch/first/Music/Sample.wav"
libsync library "$scratch/first" sync
libsync library "$scratch/second" sync
libsync library "$scratch/second" tracks
```

Use `web` in place of `sync` for interactive review in the browser. `status`
reads the local checkpoint. `preview` compares against the server without
applying changes. `tag UUID FIELD VALUE` queues a text tag. Omit VALUE to
clear the tag. Each successful sync saves the last common revision.
A missing path or replacement requires a choice. Ambiguous names, an
unexpectedly empty folder and divergent server history stop the sync.

`resume` continues a previously approved job after an interruption.
A failed transfer before approval is committed can be retried by scanning
again. Completed blobs are reused. An interrupted file restarts from byte
zero. Files moved out of Music are retained in history. If an unrelated
edit blocks recovery, preserve both files and inspect the job before retrying.

Use `restore REVISION` from a clean, current client to publish an older
snapshot as a new revision. Add `--track UUID` to restore one track from
that revision. This restores the full track record. For one field, set the
previous value with `tag`. To undo the most recent batch, restore the preceding
revision. Review later edits before reverting multiple revisions.

To simulate server loss, stop the demo hub and rebuild in a new directory.

```sh
kill "$hub_pid"
mkdir "$scratch/recovered"
cp -R "$scratch/second/blobs" "$scratch/recovered/blobs"
python -m libsync.hub --root "$scratch/recovered" --restore "$scratch/second/backups/catalog.json.gz"
python -m libsync.hub --root "$scratch/recovered" --port 18787
```

## Automated rehearsal

Run `make check` with the development environment installed. The additional
browser test needs Playwright with Chromium, psycopg and PostgreSQL binaries.
Set `LIBSYNC_PG_BIN` to the directory containing initdb and pg_ctl and
`LIBSYNC_BROWSER_TEST=1`. Set `LIBSYNC_BROWSER_CHANNEL=chrome` to use installed
Chrome. With downloaded Chromium, set `PLAYWRIGHT_BROWSERS_PATH` to the same
absolute directory for installation and testing. The test uses an isolated
home directory, so it cannot see the normal browser cache. It starts private Unix-socket clusters in fresh temporary
directories and builds a second cluster from a laptop backup. It ignores
the normal hub DSN. See the library-lab workflow for the Linux setup.

## Limits before a live rollout

- No live migration, native DJ database writes, music analysis, playlist
  synchronization or streaming in this lab. Tags live in the catalog only.
- Full recovery blobs duplicate current music bytes on each laptop. Old
  versions remain indefinitely in this build. There is no automated purge.
  Full catalog snapshots are stored per revision and transferred at sync.
  A recovery set covers the last successful sync and excludes later work.
- The browser and CLI operate on a single computer. The hub requires a
  bearer token. Keep both listeners private. The reviewer trusts local
  users of that machine. Production remote transport and authentication
  still require setup. Only use generated data until deployment testing.
