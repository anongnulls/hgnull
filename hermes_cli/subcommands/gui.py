"""Parse the desktop command and its gui alias."""

from __future__ import annotations

from typing import Callable


def build_gui_parser(subparsers, *, cmd_gui: Callable) -> None:
    """Attach the native macOS app launcher to the CLI."""
    gui_parser = subparsers.add_parser(
        "desktop", aliases=["gui"], help="Build and launch the native macOS app",
        description=(
            "Open hgnull.app from HGNULL_APP_INSTALL_DIR on macOS, or use dist "
            "when no installed copy is available. Run 'hgnull dashboard' or "
            "'hgnull webapp' to use the browser interface on any platform."
        ),
    )
    gui_parser.add_argument(
        "--source", action="store_true",
        help="Use dist/hgnull.app from this checkout even if the app is installed",
    )
    gui_parser.add_argument(
        "--build-only", action="store_true",
        help="Build and verify dist/hgnull.app without installing or launching it",
    )
    build = gui_parser.add_mutually_exclusive_group()
    build.add_argument(
        "--skip-build", action="store_true",
        help="Require an existing app. With --build-only, verify the local build",
    )
    build.add_argument(
        "--force-build", action="store_true",
        help="Rebuild the local app before launching",
    )
    gui_parser.add_argument(
        "--cwd", metavar="DIRECTORY",
        help="Initial project directory for chat sessions (defaults to the current directory)",
    )
    gui_parser.add_argument(
        "--local", action="store_true",
        help="Open the models page to configure a local model",
    )
    gui_parser.set_defaults(func=cmd_gui)
