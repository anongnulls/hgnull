"""Exercise the early dashboard listener without binding a socket."""

import asyncio
import builtins
import sys
import unittest
from contextlib import asynccontextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from hermes_cli import dashboard_startup, main, web_server_lifecycle


class DashboardStartupTest(unittest.TestCase):
    def setUp(self):
        self.args = SimpleNamespace(host="127.0.0.1", port=0, no_open=True, isolated=True)
        self.events = []
        self.stop_after = None
        self.server = SimpleNamespace(
            should_exit=False, capture_signals=nullcontext,
            startup=AsyncMock(side_effect=self.step("bind")),
            main_loop=AsyncMock(side_effect=self.step("loop")),
            shutdown=AsyncMock(side_effect=self.step("shutdown")),
        )
        self.config = self.enterContext(patch("uvicorn.Config"))
        self.enterContext(patch("uvicorn.Server", return_value=self.server))
        self.enterContext(patch.multiple(
            web_server_lifecycle, _port_bind_conflict=Mock(return_value=False),
            _read_bound_port=Mock(return_value=9100),
            _write_dashboard_ready_file=self.step("port"),
            _write_machine_sentinel_line=self.step("sentinel"),
            _announce_launch_link=self.step("announce"),
        ))
        self.enterContext(patch.multiple(
            main, _require_dashboard_web_deps=self.step("deps"),
            _sync_bundled_skills_quietly=self.step("seed"),
            _resolve_dashboard_web_dist=self.step("dist"),
            _is_desktop_owned_backend=Mock(return_value=True),
        ))
        self.enterContext(patch.dict(sys.modules, {
            "hermes_cli.update_proxy_env": SimpleNamespace(restore_user_proxy_env=self.step("proxy")),
            "hermes_cli.web_server_dashboard": SimpleNamespace(mount_spa=Mock()),
            "hermes_cli.web_server_session_token": SimpleNamespace(resolve_session_token=object),
            "hermes_logging": SimpleNamespace(setup_logging=self.step("log")),
            "hermes_cli.config": SimpleNamespace(apply_terminal_config_to_env=self.step("terminal")),
            "hermes_cli.plugins": SimpleNamespace(discover_plugins=self.step("plugins")),
            "hermes_cli.mcp_startup": SimpleNamespace(
                start_background_mcp_discovery=self.step("discover"),
                defer_background_mcp_discovery=self.step("defer"),
            ),
            "hermes_cli.isolated_scope": SimpleNamespace(record_launch_scope=self.step("scope")),
            "tui_gateway.launch_profile_policy": SimpleNamespace(
                activate_multi_profile_hosting_eagerly=self.step("profiles")),
            "tui_gateway.server": SimpleNamespace(
                _flush_sessions_before_exit=self.step("flush"),
                _stop_turns_before_exit=self.step("stop"),
            ),
            "gateway.host_rendezvous": SimpleNamespace(clear_record=self.step("clear")),
        }))

    def step(self, name):
        def record(*args, **kwargs):
            self.events.append(name)
            if self.stop_after == name:
                self.server.should_exit = True
        return record

    def launch(self):
        @asynccontextmanager
        async def lifespan(app):
            self.events.append("enter")
            yield
            self.events.append("leave")

        app = SimpleNamespace(state=SimpleNamespace(auth_required=False, host_role="desktop-serve"),
                              router=SimpleNamespace(lifespan_context=lifespan))
        backend = SimpleNamespace(
            app=app, is_desktop_owned_backend=lambda: True,
            _configure_auth_gate=self.step("gate"), _on_server_started=self.step("started"),
        )
        original_import = builtins.__import__

        def observe_import(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "hermes_cli" and fromlist == ("web_server",):
                self.step("import")()
                return SimpleNamespace(web_server=backend)
            return original_import(name, globals, locals, fromlist, level)

        with patch("builtins.__import__", observe_import):
            dashboard_startup.start_dashboard(self.args, main._dashboard_prepare_runtime)

    def test_quit_stops_at_phase_boundaries_and_releases_waiters(self):
        phases = ["bind", "port", "sentinel", "announce", "proxy", "log", "deps",
                  "seed", "terminal", "plugins", "discover", "import"]

        async def startup():
            self.events.append("bind")
            dispatch = self.config.call_args.args[0]
            pending.clear()
            for scope in ({"type": "websocket"}, {
                "type": "http", "method": "GET", "path": "/api/status",
                "headers": [(b"host", b"127.0.0.1")],
            }):
                entered = asyncio.Event()
                send = AsyncMock()

                async def request(scope=scope, entered=entered, send=send):
                    entered.set()
                    await dispatch(scope, AsyncMock(), send)

                task = asyncio.create_task(request())
                await entered.wait()
                self.assertFalse(task.done())
                pending.append((task, send))

        async def shutdown():
            async with asyncio.timeout(1):
                for task, _ in pending:
                    await task
            pending[0][1].assert_awaited_once_with({"type": "websocket.close", "code": 1013})
            self.assertEqual(pending[1][1].await_args_list[0].args[0]["status"], 503)
            self.events.append("shutdown")

        pending = []
        self.server.startup.side_effect = startup
        self.server.shutdown.side_effect = shutdown
        for phase in ("proxy", "deps", "seed", "terminal", "plugins", "discover", "import"):
            with self.subTest(phase=phase):
                self.events.clear()
                self.server.should_exit = False
                self.stop_after = phase
                self.launch()
                expected = phases[:phases.index(phase) + 1] + ["flush", "stop", "shutdown"]
                self.assertEqual(self.events, expected)

    def test_prepare_error_propagates_after_cleanup(self):
        with patch.object(main, "_require_dashboard_web_deps", side_effect=RuntimeError("unavailable")):
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                self.launch()
        self.assertEqual(self.events, [
            "bind", "port", "sentinel", "announce", "proxy", "log", "flush", "stop", "shutdown",
        ])

    def test_uninterrupted_launch_keeps_gate_and_lifespan_order(self):
        self.launch()
        self.assertEqual(self.events, [
            "bind", "port", "sentinel", "announce", "proxy", "log", "deps", "seed",
            "terminal", "plugins", "discover", "import", "gate", "scope", "profiles",
            "enter", "started", "loop", "flush", "stop", "shutdown", "clear", "leave",
        ])

    def test_other_listeners_keep_their_discovery_policy(self):
        self.assertTrue(main._dashboard_prepare_runtime(self.args, True))
        self.assertEqual(self.events, ["log", "deps", "seed", "terminal", "dist", "plugins"])
        self.events.clear()
        main._is_desktop_owned_backend.return_value = False
        self.assertFalse(main._dashboard_prepare_runtime(self.args, False))
        self.assertEqual(self.events, ["log", "deps", "seed", "terminal", "dist", "plugins", "defer"])
