"""``hgnull debug`` subcommand parser."""

from __future__ import annotations

import argparse
from typing import Callable


def build_debug_parser(subparsers, *, cmd_debug: Callable) -> None:
    """Attach the ``debug`` subcommand to ``subparsers``."""
    debug_parser = subparsers.add_parser(
        "debug", help="Debug tools — inspect local logs and system info",
        description="Local debug utilities for hgnull. Use 'hgnull debug share --local' "
        "to print a redacted local debug summary (external uploads are disabled in hgnull).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
Examples:
    hgnull debug share --local            Print a redacted debug summary locally
    hgnull debug share --local --lines 500  Include more log lines locally
    hgnull debug share --local --no-redact  Print unredacted local logs
""")
    debug_sub = debug_parser.add_subparsers(dest="debug_command")
    share_parser = debug_sub.add_parser(
        "share", help="Print a redacted local debug summary (external uploads are disabled)")
    share_parser.add_argument(
        "--lines", type=int, default=200,
        help="Log lines per file included with --local (default: 200)")
    share_parser.add_argument(
        "--expire", type=int, default=1,
        help="Unused (external paste uploads are disabled in hgnull).")
    share_parser.add_argument(
        "--local", action="store_true", help="Print the report locally")
    share_parser.add_argument(
        "-y", "--yes", action="store_true",
        help="Skip interactive confirmation prompts")
    share_parser.add_argument(
        "--no-redact", action="store_true",
        help="Disable secret redaction of logs printed with --local (default: redact).")
    share_parser.add_argument(
        "--nous", action="store_true", help=argparse.SUPPRESS)
    delete_parser = debug_sub.add_parser(
        "delete", help="Disabled in hgnull (external paste uploads are removed)")
    delete_parser.add_argument(
        "urls", nargs="*", default=[],
        help="External paste uploads/deletes are disabled in hgnull")
    debug_parser.set_defaults(func=cmd_debug)
