# Private library hub

Run the hub on a trusted Docker host with a loopback port and SSH access.
Use a private directory on a mounted volume, mode 0700. Create a writable
`data` subdirectory and a mode 0600 `.env` in that directory's parent
(the private store). Set STORE to the absolute private store path, OWNER
to the numeric uid:gid, and DB_PASSWORD and LIBSYNC_HUB_TOKEN to separate
random 32-byte hex secrets. Keep the store outside the checkout. PostgreSQL
uses the libsync_pg Docker volume. The authenticated API and optional browser gateway bind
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

## Hosted browser

For a private browser address, set HUB_WEB to the Docker host's full Tailscale
DNS name followed by `:8788` and HUB_OWNER to your exact Tailscale login in
deploy.local.mk. Run make deploy. The HTTPS address works on your own
tailnet devices. Open it directly to stream music, browse and edit. Refresh
to load a new release. The service worker caches only the application page.

Use a trusted single-user host. Tailscale Serve supplies identity to the
browser gateway on loopback port 8790. Local processes with access to that
port can impersonate the proxy. Never make it public, use Funnel, expose the
sync API on 8787, or publish PostgreSQL. The browser has no sync credentials.

## Laptop

Keep the private client in `~/.local/share/libsync` with mode 0700. Copy
the branch's src/libsync package into src/ there. Install requests, mutagen
and pillow in a Python 3.13 venv named venv. Write the SSH alias to host and
the API secret to token with mode 0600. [Attach](attach.md) the workspace
as workspace in that directory with local port 18787. Close the setup tunnel.
Copy deploy/libsync.command into your Applications directory and open it.
For the hosted UI, put its exact HTTPS origin (including port, no trailing
slash) in web-origin beside token. Start the launcher, allow local network
access for that origin if prompted, and refresh the page. Local audio means
the helper has a saved catalog. Each track uses local media only when its
digest matches. Streaming works independently of the helper. The launcher
also refreshes the offline interface over the authenticated tunnel.

Closing the terminal ends the helper session. Relaunch after a network change.

- Port 8788 opens the shared catalog. Open the shortcut guide with ?.
  Select with X or Shift+arrows, edit with E, save with Command+Enter.
  The original slash-separated Rekordbox comment tags appear as labels.
  Bulk tag edits default to adding unique values. Choose Remove or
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


## Browse and build a track selection

With the helper running, the saved library can appear while connecting.
Editing becomes available once the hub answers. An explicit sync updates
the laptop recovery copy. These browser operations never call Spotify.

- **T** opens tag suggestions for the marked tracks or the current track.
  Use arrows and Enter to choose tags. Review the titles before saving.
  Press **M** on a matching track to use it as the new reference.
  Press **M** on the reference itself to restore the previous filters.
  **[** and **]** step through tracks. Comma and period seek ten seconds.
- **Command+K** finds a collection, folder or playlist. Type a name, then press Enter to open it.
  Use the arrow keys to navigate the tree. The folder name shows all its
  tracks once. A playlist retains repeated entries and the original order.
  The arrow beside a folder toggles expansion. Drag the sidebar edge or
  use the left and right arrows on its separator to adjust the width.
- **P** lists the playlists containing the focused track. Pick one to jump
  to the track there. Option+Left and Option+Right revisit recent views.
  Filters, sort order and position are held per view during the session.
- **/** searches the current view. Try `artist:"example duo" -tag:vocal`,
  `bpm:118-124 rating:>=4` or `key:8A`. Use **F** for filters including
  any/all tag matching. **M** uses the focused track's BPM ±3% and
  compatible Camelot keys, keeping the other active filters. From a playlist,
  use the match count in the status bar to look across the full library.
- Click a column heading to sort ascending, descending, then clear.
  Shift-click another heading for a second sort. Click **#** to restore
  playlist order. Sorting never changes the imported playlists. Drag
  column edges to resize. Use **Columns** for width, order, visibility,
  density and keyboard sorting. Layout and expanded folders are saved
  locally in the browser.
- **Enter** plays the focused track. **Space** pauses or resumes playback.
  **J** reveals the current track. **Command+A** selects the filtered set.
  Repeated tracks share a single edit. Filtering keeps only marks still visible.

Restart the launcher after a helper upgrade. UI-only changes appear on
refresh. Running the launcher online caches that release for offline use.
