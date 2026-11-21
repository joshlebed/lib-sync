"""Tests that the soulseek CLI surface parses as expected."""

from __future__ import annotations

from libsync.utils.parser_utils import get_cli_argparser


def _parse(argv):
    return get_cli_argparser().parse_args(argv)


def test_parses_soulseek_search():
    args = _parse(["soulseek", "search", "--query", "Daft Punk - Around the World", "--auto"])
    assert args.command == "soulseek"
    assert args.subcommand == "search"
    assert args.query == "Daft Punk - Around the World"
    assert args.auto is True
    assert args.no_tui is False
    assert args.ignore_cache is False
    assert args.download_dir is None


def test_parses_soulseek_list_with_from_and_no_tui():
    args = _parse(["soulseek", "list", "--from", "/tmp/want.txt", "--no-tui", "--ignore-cache"])
    assert args.subcommand == "list"
    assert args.source == "/tmp/want.txt"
    assert args.no_tui is True
    assert args.ignore_cache is True


def test_parses_soulseek_login_test():
    args = _parse(["soulseek", "login-test"])
    assert args.subcommand == "login-test"


def test_parses_download_dir_override():
    args = _parse(["soulseek", "search", "--query", "x", "--download-dir", "/music"])
    assert args.download_dir == "/music"
