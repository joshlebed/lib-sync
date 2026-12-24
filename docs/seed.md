# First import from a recovery kit

Run this once on the hub host with the service offline and a verified,
private recovery kit. Keep the original backup. Mount the kit and audio
read-only. Use a separate, writable, empty hub directory with space for a
copy of the music. Keep all three directories outside the repository.

The kit needs one Rekordbox XML export, one song mapping CSV matching
`libsync_song_mapping_cache*.csv`, one playlist mapping CSV matching
`libsync_spotify_playlist_mapping_cache*.csv`, and two SHA-256 manifests.
`audio.json` maps flat audio filenames to hex digests. `checks.json` does
the same for the other four inputs. Use a trusted copy of both manifests.
The original XML can include SoundCloud references. The importer skips
those references in the collection and playlists.

First inspect the kit. This validates metadata without opening audio or a
database. Check the counts against the source before proceeding.

```sh
python -m libsync.seed "$KIT" --inspect
```

The audio directory needs the files listed in the manifest. For an
unregistered FLAC, retain the original and provide a separate converted
MP3 with the same stem. If there is one conversion, set
`LIBSYNC_CONVERTED_SHA256` to the trusted SHA-256 digest of that MP3 to
verify it independently. Only the MP3 enters review. The importer ignores
unlisted files other than these conversions.

Use a private environment for the PostgreSQL connection string. The
import command reads `LIBSYNC_DSN`. If omitted, it creates a local SQLite
hub for testing. The standalone `libsync.hub` command uses
`LIBSYNC_HUB_DSN` for the same database.

```sh
: "${LIBSYNC_DSN:?Set the target PostgreSQL connection first}"
python -m libsync.seed "$KIT" "$AUDIO" "$HUB_ROOT"
```

A failed upload may leave verified blobs in the hub. Retry with the same
inputs if the revision is still zero. The first successful import creates
revision one. Distinct Rekordbox IDs retain separate records even when
audio bytes match. Files outside the collection enter manual review.
The importer never contacts Spotify or changes the source library.

The private `catalog.json` index holds original playlist order, empty
playlists, folders and playlist mappings. Keep it beside the blob store.
Version 2 [recovery archives](library-lab.md) include this index and
validate membership against revision one. Restore requires all historical
blobs. Use current clients for these archives. After checking the imported
counts, [attach the existing laptop libraries](attach.md).
