"""Serve the local dashboard UI while initializing the existing API on the same socket."""

from __future__ import annotations

import asyncio
import os
import sys
from contextlib import AsyncExitStack, suppress
from pathlib import Path

from hermes_cli.web_server_boundary import (
    _DESKTOP_ATTACHMENT_WS_MAX_BYTES, _dashboard_public_hosts, local_request_error,
)


def can_start_early(args) -> bool:
    """Leave gated listeners, hosted deployments and custom renderers on their own bootstrap."""
    if (args.host != "127.0.0.1" or getattr(args, "external_supervisor", False)
            or os.environ.get("HGNULL_WEB_DIST")
            or os.environ.get("HGNULL_SERVE_HEADLESS")):
        return False
    return not _dashboard_public_hosts()


def start_dashboard(args, prepare_runtime) -> None:
    """Use one ASGI listener. API and socket requests wait for normal backend startup."""
    import uvicorn
    from fastapi import FastAPI, Request
    from starlette.responses import JSONResponse

    from hermes_cli import web_server_lifecycle as lifecycle
    from hermes_cli.web_server_dashboard import mount_spa
    from hermes_cli.web_server_session_token import resolve_session_token
    from hermes_cli.web_server_static_assets import is_static_asset_path
    from hermes_cli.web_routers import webapp
    from pm.extras import suppress_interactive_install_prompts

    host, port = args.host, args.port
    if lifecycle._port_bind_conflict(host, port):
        raise SystemExit(lifecycle._report_port_in_use(host, port, headless=False))

    shell = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    shell.state.initial_profile = getattr(args, "open_profile", "") or ""
    shell.state.startup_token = resolve_session_token()
    shell.get("/webapp/launch")(webapp.launch_page)
    shell.post("/webapp/window-session")(webapp.redeem_window_ticket)
    mount_spa(shell, initial_dist=Path(__file__).parent / "web_dist")
    ready = asyncio.Event()
    application = None

    async def dispatch(scope, receive, send):
        if not ready.is_set() and scope["type"] == "http":
            request = Request(scope)
            error = local_request_error(request.headers, request.url.scheme)
            if error:
                response = JSONResponse({"detail": "Invalid dashboard request"}, status_code=error)
                return await response(scope, receive, send)
            path = scope["path"]
            if ((scope["method"] == "GET" and (path in {"/", "/index.html", "/models", "/webapp/launch"}
                    or is_static_asset_path(path.removeprefix("/"))))
                    or (scope["method"] == "POST" and path == "/webapp/window-session")):
                return await shell(scope, receive, send)
        await ready.wait()
        if application is None:
            if scope["type"] == "websocket":
                return await send({"type": "websocket.close", "code": 1013})
            response = JSONResponse({"detail": "Dashboard unavailable"}, status_code=503)
            return await response(scope, receive, send)
        return await application(scope, receive, send)

    def prepare(should_exit):
        from hermes_cli.update_proxy_env import restore_user_proxy_env

        restore_user_proxy_env()
        # A stop can arrive while the worker is queued or between startup phases.
        # Finish any active work before shutdown, but avoid starting a heavy import.
        if should_exit():
            return None
        prepare_runtime(args, False, web_dist_ready=True, should_exit=should_exit)
        if should_exit():
            return None
        from hermes_cli import web_server
        return web_server

    async def run():
        nonlocal application
        config = uvicorn.Config(
            dispatch, host=host, port=port, lifespan="off", log_config=None, proxy_headers=False,
            access_log=False, ws_ping_interval=None, ws_per_message_deflate=False,
            ws_max_size=_DESKTOP_ATTACHMENT_WS_MAX_BYTES, timeout_graceful_shutdown=3,
        )
        config.load()
        server = uvicorn.Server(config)
        server.lifespan = config.lifespan_class(config)
        with server.capture_signals():
            await server.startup()
            async with AsyncExitStack() as stack:
                try:
                    actual = lifecycle._read_bound_port(server, port)
                    lifecycle._write_dashboard_ready_file(actual)
                    lifecycle._write_machine_sentinel_line(f"HGNULL_DASHBOARD_READY port={actual}")
                    lifecycle._announce_launch_link(shell.state, host, actual, not args.no_open,
                                                    shell.state.initial_profile)
                    backend = await asyncio.to_thread(prepare, lambda: server.should_exit)
                    if backend is None or server.should_exit:
                        return
                    application = backend.app
                    backend._configure_auth_gate(host, False, None, None)
                    if application.state.auth_required:
                        raise RuntimeError("The dashboard sign-in settings changed. Restart the dashboard.")
                    backend._SESSION_TOKEN = shell.state.startup_token
                    application.state.loopback_companion = None
                    application.state.webapp_window_tickets = getattr(shell.state, "webapp_window_tickets", {})
                    application.state.bound_host = host
                    application.state.bound_port = actual
                    application.state.initial_profile = shell.state.initial_profile
                    from hermes_cli.isolated_scope import record_launch_scope
                    from tui_gateway.launch_profile_policy import activate_multi_profile_hosting_eagerly

                    isolated = getattr(args, "isolated", False)
                    record_launch_scope(isolated=isolated, desktop_owned=backend.is_desktop_owned_backend())
                    activate_multi_profile_hosting_eagerly()
                    await stack.enter_async_context(application.router.lifespan_context(application))
                    backend._on_server_started(
                        server, host=host, port=actual, headless=False, isolated=isolated,
                        open_browser=False, initial_profile=shell.state.initial_profile,
                        start_mcp_discovery_after_bind=False, already_announced=True,
                    )
                    del shell.state.startup_token
                    ready.set()
                    await server.main_loop()
                finally:
                    if not ready.is_set():
                        application = None
                        ready.set()
                    # The normal signal handlers cannot be installed before the lightweight
                    # listener takes over. Flush any loaded chat sessions before it exits.
                    if chat := sys.modules.get("tui_gateway.server"):
                        with suppress(Exception):
                            chat._flush_sessions_before_exit()
                        with suppress(Exception):
                            chat._stop_turns_before_exit()
                    await server.shutdown()
                    if application is not None and (role := getattr(application.state, "host_role", None)):
                        from gateway.host_rendezvous import clear_record
                        clear_record(role)

    with suppress_interactive_install_prompts():
        try:
            asyncio.run(run())
        except KeyboardInterrupt:
            pass
