"""``hgnull model`` subcommand parser."""

from __future__ import annotations

from typing import Callable


def build_model_parser(subparsers, *, cmd_model: Callable) -> None:
    """Attach the ``model`` subcommand to ``subparsers``."""
    model_parser = subparsers.add_parser(
        "model", help="Select default model and provider",
        description="Interactively select your inference provider and default model")
    model_parser.add_argument(
        "--refresh", action="store_true",
        help="Wipe the model picker disk cache and re-fetch every provider's live /v1/models list.")
    model_parser.add_argument(
        "--portal-url", help="Portal base URL for OAuth login (set NOUS_PORTAL_BASE_URL)")
    model_parser.add_argument(
        "--inference-url",
        help="Inference API base URL for OAuth login (set NOUS_INFERENCE_BASE_URL)")
    model_parser.add_argument(
        "--client-id", default=None,
        help="OAuth client id to use for portal login (default: HGNULL_PORTAL_CLIENT_ID)")
    model_parser.add_argument("--scope", default=None, help="OAuth scope to request for portal login")
    model_parser.add_argument(
        "--no-browser", action="store_true",
        help="Do not attempt to open the browser automatically during portal login")
    model_parser.add_argument(
        "--timeout", type=float, default=15.0,
        help="HTTP request timeout in seconds for portal login (default: 15)")
    model_parser.add_argument(
        "--ca-bundle", help="Path to CA bundle PEM file for portal TLS verification")
    model_parser.add_argument(
        "--insecure", action="store_true",
        help="Disable TLS verification for portal login (testing only)")
    model_parser.set_defaults(func=cmd_model)
