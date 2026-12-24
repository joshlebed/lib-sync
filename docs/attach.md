# Attach an existing MP3 library

Use this once per laptop after importing a verified catalog. Leave the music
folder in place. Keep a separate backup. The workspace must be new, outside
the music folder, with an existing parent on the same filesystem. Keep it
private because the database includes personal catalog metadata.

Forward a local loopback port to the authenticated hub using SSH. Keep the
tunnel open while attaching and syncing. Example using a configured SSH host
alias and a hub listening on port 8787 on that host, with the token already
available in the environment through a private secret store.

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18787:127.0.0.1:8787 "$HUB_HOST"
```

In a second terminal with the same token available, run the following from an
installed checkout. Set MUSIC to the existing music folder and ROOT to the new
private workspace. Use a stable, distinct device label on each laptop.

```sh
export LIBSYNC_HUB_TOKEN="$LIBSYNC_TOKEN"
python -m libsync.attach "$ROOT" "$MUSIC" "$DEVICE" 18787
python -m libsync.desk "$ROOT" status
python -m libsync.desk "$ROOT" preview
```

Attachment verifies MP3 filenames and SHA-256 against revision 1. It accepts
NFC and NFD spellings and keeps separate track IDs for byte-identical files.
A missing registered track, an unexpected MP3, changed bytes, nested directory
or symlink stops attachment. Pending MP3s may be absent. Attachment records
the baseline in the workspace. It does not copy audio, move files, edit
Rekordbox, publish changes or mark a backup complete.

Use `python -m libsync.desk "$ROOT" web` or replace `web` with `sync` for
interactive terminal review. Close applications using the music files before
applying changes. Only an explicit sync applies reviewed changes to the
attached folder and builds a [recovery set](library-lab.md). The recovery set
includes historical catalog versions and audio blobs, including review items.
Budget space for a full duplicate plus history. On macOS the client tries
copy-on-write clones first. The original FLACs and pending or dismissed MP3s
stay outside the managed MP3 list. Approve candidates on the hub first.
After an interrupted apply, use `resume` in place of `sync`.
