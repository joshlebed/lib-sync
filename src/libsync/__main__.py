"""Dispatch before importing Spotify, recording or data-directory modules."""

import sys


def main():
    if sys.argv[1:2] == ["library"]:
        from libsync.desk import main as library_main

        return library_main(sys.argv[2:])
    from libsync.cli import cli

    return cli()


if __name__ == "__main__":
    main()
