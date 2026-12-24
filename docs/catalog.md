# Private library hub

Run the hub on a trusted Docker host with a loopback port and SSH access.
Use a private directory on a mounted volume, mode 0700. Create a writable
`data` subdirectory and a mode 0600 `.env` in that directory's parent
(the private store). Set STORE to the absolute private store path, OWNER
to the numeric uid:gid, and DB_PASSWORD and LIBSYNC_HUB_TOKEN to separate
random 32-byte hex secrets. Keep the store outside the checkout. PostgreSQL
uses the libsync_pg Docker volume. Only the authenticated API is published
to host loopback. Run one instance per host.

Clone the branch on the host. Set HUB_HOST (SSH alias), HUB_REPO (absolute
checkout) and HUB_STORE (absolute private store) in ignored deploy.local.mk
on the development machine. Run make deploy from a clean checkout with
the current branch pushed or ready to push. Keep the API closed to clients
until the [initial import](seed.md) has passed. On the Docker host run

```sh
docker compose -p libsync --env-file "$STORE/.env" -f deploy/compose.yaml run --rm \
  -v "$KIT:/kit:ro" -v "$AUDIO:/audio:ro" -e LIBSYNC_CONVERTED_SHA256 \
  hub python -B -m libsync.seed /kit /audio /data
```

## Laptop

Keep the private client in `~/.local/share/libsync` with mode 0700. Copy
the branch's src/libsync package into src/ there. Install requests, mutagen
and pillow in a Python 3.13 venv named venv. Write the SSH alias to host and
the API secret to token with mode 0600. [Attach](attach.md) the workspace
as workspace in that directory with local port 18787. Close the setup tunnel.
Copy deploy/libsync.command into your Applications directory and open it.
Closing the terminal ends the session. Relaunch after a network change.

- Port 8788 opens the shared catalog. Search with /, play with Space,
  select with X or Shift+arrows, edit with E, save with Command+Enter.
  The original slash-separated Rekordbox comment tags appear as labels.
  Bulk label edits default to adding unique values. Choose Remove or
  Replace to change that behavior. Other edited fields replace the value
  for the whole selection. Saving creates a shared revision immediately.
  Approving or dismissing candidates leaves music files intact.
- Port 8789 opens the local sync desk. Check changes, resolve conflicts and
  approve before writing. A successful sync saves history and recovery
  audio locally. Playback and covers prefer matching local recovery files.
  If SSH is unavailable the launcher opens the last saved snapshot read-only.
  Reopen it after reconnecting. Sync again to refresh the offline copy.
- Keep the older native library and source exports. Browser edits currently
  live in libsync. Playlists reflect the import. Rekordbox writeback and
  Spotify refresh are separate operations outside this workflow.

Only run the launcher on trusted single-user Macs. Anyone with local
loopback access during the session can use the browser UI. Never publish
these ports. Test recovery in a new directory and database per the
[recovery guide](library-lab.md). Keep the PostgreSQL volume, hub data,
original recovery kit and laptop recovery copies private.
