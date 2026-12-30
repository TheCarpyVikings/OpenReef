"""Real Home Assistant authorization tests, isolated from the lightweight stubs.

Run in a venv with homeassistant==2026.10.4:
    python tests/ha_runtime/security_checks.py

No HTTP listener, real config, credentials or devices are used. Requests pass
through HA's actual auth middleware and view wrapper with synthetic accounts.
"""

from __future__ import annotations

from datetime import timedelta
import functools
import json
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web
from aiohttp.streams import StreamReader
from aiohttp.test_utils import make_mocked_request
from homeassistant.components import api
from homeassistant.components.http.auth import async_setup_auth, async_sign_path
from homeassistant.components.http.ban import KEY_BAN_MANAGER, KEY_FAILED_LOGIN_ATTEMPTS, setup_bans
from homeassistant.components.http.cors import setup_cors
from homeassistant.components.websocket_api.auth import AuthPhase
from homeassistant.components.websocket_api.error import Disconnect
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized, UnknownUser
from homeassistant.helpers.http import KEY_HASS, HomeAssistantView, request_handler_factory
import voluptuous as vol

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "custom_components"))
import openreef as integration
from openreef import diagnostics, small_screens
from openreef.media import OpenReefMediaView, async_sign_capture_paths


class SecurityChecks(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="openreef-ha-auth-test-")
        self.hass = HomeAssistant(self.temp.name)
        self.root = Path(self.temp.name) / integration.CAPTURES_DIR_NAME
        (self.root / "corals").mkdir(parents=True)
        self.relative = "corals/test_20261026T120000.jpg"
        (self.root / self.relative).write_bytes(b"synthetic photo")
        self.users = {
            name: SimpleNamespace(id=name, is_admin=(name == "admin"), is_active=True,
                                  local_only=False, refresh_tokens={})
            for name in ("admin", "user", "read_only", "content")
        }
        self.tokens = {}
        for name, user in self.users.items():
            token = SimpleNamespace(id=f"{name}-refresh", user=user)
            user.refresh_tokens[token.id] = token
            self.tokens[token.id] = token
        self.hass.auth = SimpleNamespace(
            async_get_user=AsyncMock(side_effect=lambda name: self.users.get(name)),
            async_get_refresh_token=lambda token_id: self.tokens.get(token_id),
            async_validate_access_token=lambda token: self.tokens.get(token),
            # Newer Home Assistant (2026.12.4 does) records each use of an access token.
            async_log_access_token_usage=lambda token, remote_ip: None,
        )
        self.app = web.Application()
        self.app[KEY_HASS] = self.hass
        with patch("homeassistant.components.http.auth.Store.async_load", AsyncMock(return_value={"content_user": "content"})):
            await async_setup_auth(self.hass, self.app)
        self.view = OpenReefMediaView(self.hass, self.root)
        self.handler = request_handler_factory(self.hass, self.view, self.view.get)

    async def asyncTearDown(self):
        await self.hass.async_stop(force=True)
        self.temp.cleanup()

    async def request(self, url=None, *, user=None, filename=None):
        url = url or f"{integration.CAPTURES_STATIC_URL}/{self.relative}"
        filename = filename if filename is not None else url.split("?", 1)[0].removeprefix(integration.CAPTURES_STATIC_URL + "/")
        request = make_mocked_request(
            "GET", url,
            headers={"Authorization": f"Bearer {user}-refresh"} if user else {},
            app=self.app, match_info={"filename": filename},
        )
        # Run the actual HA middleware, including JWT expiry/path/user checking.
        return await self.app.middlewares[0](request, self.handler)

    async def test_anonymous_capture_request_is_denied(self):
        with self.assertRaises(web.HTTPUnauthorized):
            await self.request()

    async def test_capture_setup_registers_private_view_and_no_static_route(self):
        self.hass.http = SimpleNamespace(register_view=Mock(), async_register_static_paths=AsyncMock())
        await integration._async_register_captures_path(self.hass)
        await integration._async_register_captures_path(self.hass)
        self.hass.http.register_view.assert_called_once()
        self.assertIsInstance(self.hass.http.register_view.call_args.args[0], OpenReefMediaView)
        self.hass.http.async_register_static_paths.assert_not_awaited()

    async def test_admin_bearer_allowed_and_non_admin_denied(self):
        response = await self.request(user="admin")
        self.assertIsInstance(response, web.FileResponse)
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        for user in ("user", "read_only"):
            with self.subTest(user=user), self.assertRaises(web.HTTPForbidden):
                await self.request(user=user)

    async def test_signed_url_works_and_is_bound_to_path_expiry_and_session(self):
        payload = await async_sign_capture_paths(self.hass, self.root, [self.relative], "admin-refresh")
        url = payload["urls"][self.relative]
        self.assertIn("authSig=", url)
        self.assertIsInstance(await self.request(url), web.FileResponse)
        with self.assertRaises(web.HTTPUnauthorized):
            await self.request(url.replace("test_", "other_", 1))
        expired = async_sign_path(self.hass, f"{integration.CAPTURES_STATIC_URL}/{self.relative}",
                                  timedelta(seconds=-1), refresh_token_id="admin-refresh")
        with self.assertRaises(web.HTTPUnauthorized):
            await self.request(expired)
        del self.tokens["admin-refresh"]
        with self.assertRaises(web.HTTPUnauthorized):
            await self.request(url)

    async def test_generic_ha_signature_does_not_grant_non_admin_access(self):
        url = async_sign_path(self.hass, f"{integration.CAPTURES_STATIC_URL}/{self.relative}",
                              timedelta(minutes=1), refresh_token_id="read_only-refresh")
        with self.assertRaises(web.HTTPForbidden):
            await self.request(url)

    async def test_media_path_and_symlink_denied_even_to_admin(self):
        outside = Path(self.temp.name) / "outside.jpg"
        outside.write_bytes(b"private synthetic marker")
        (self.root / "corals" / "linked.jpg").symlink_to(outside)
        for relative in ("../outside.jpg", "corals/linked.jpg", "corals/missing.jpg", "settings.json"):
            with self.subTest(relative=relative), self.assertRaises(web.HTTPNotFound):
                await self.request(user="admin", filename=relative)
        result = await async_sign_capture_paths(self.hass, self.root,
            [self.relative, "../outside.jpg", "corals/linked.jpg", "corals/missing.jpg", "settings.json"],
            "admin-refresh")
        self.assertEqual(set(result["urls"]), {self.relative})
        with self.assertRaises(ValueError):
            await async_sign_capture_paths(self.hass, self.root, [self.relative] * 101, "admin-refresh")

    async def test_signing_websocket_uses_real_admin_decorator(self):
        for user in ("user", "read_only"):
            connection = SimpleNamespace(user=self.users[user], refresh_token_id=f"{user}-refresh")
            with self.subTest(user=user), self.assertRaises(Unauthorized):
                integration.websocket_sign_capture_urls(self.hass, connection, {"id": 1, "paths": [self.relative]})

    async def test_every_registered_service_denies_non_admin_and_unknown_users(self):
        # Registration and authorization are real HA. Replace only each action's
        # body so an allowed action cannot start hardware or background work.
        services = (
            (integration.SERVICE_APPLY_MODE, "_handle_apply_mode", {"mode_id": "running"}),
            (integration.SERVICE_RECORD_MANUAL_READING, "_handle_record_manual_reading", {"parameter": "ph", "value": 8.1}),
            (integration.SERVICE_RECORD_TASK_COMPLETION, "_handle_record_task_completion", {"task_id": "test"}),
            (integration.SERVICE_TAKE_BACK_TASK_COMPLETION, "_handle_take_back_task_completion", {"entry_id": "test"}),
            (integration.SERVICE_ARM_EQUIPMENT, "_handle_arm_equipment_service", {"equipment_id": "pump"}),
            (integration.SERVICE_DISARM_EQUIPMENT, "_handle_disarm_equipment_service", {"equipment_id": "pump"}),
            (integration.SERVICE_ACKNOWLEDGE_ALERT, "_handle_acknowledge_alert", {"sensor_id": "ph"}),
            (integration.SERVICE_TEST_NOTIFICATION, "_handle_test_notification", {}),
            (integration.SERVICE_REFRESH_TRUST_CHECK, "_handle_refresh_trust_check", {}),
            (integration.SERVICE_HEARTBEAT, "_handle_heartbeat", {}),
        )
        for service, name, data in services:
            body = AsyncMock()
            with patch.object(integration, name, body):
                await integration.async_setup(self.hass, {})
            for user in ("user", "read_only", "missing"):
                with self.subTest(service=service, user=user), self.assertRaises((Unauthorized, UnknownUser)):
                    await self.hass.services.async_call(integration.DOMAIN, service, data,
                        blocking=True, context=Context(user_id=user))
                body.assert_not_awaited()
            for user in ("admin", None):
                await self.hass.services.async_call(integration.DOMAIN, service, data,
                    blocking=True, context=Context(user_id=user))
            self.assertEqual(body.await_count, 2)
            self.assertIs(body.await_args.args[0], self.hass)

    async def test_a_test_result_with_every_field_filled_in_gets_through(self):
        data = {"parameter": "nitrate", "value": 5, "unit": "ppm", "source": "Test kit",
                "notes": "synthetic", "date": "2026-06-01", "timestamp": "2026-06-01T19:30:00Z"}
        body = AsyncMock()
        with patch.object(integration, "_handle_record_manual_reading", body):
            await integration.async_setup(self.hass, {})
        call = functools.partial(self.hass.services.async_call, integration.DOMAIN,
                                 integration.SERVICE_RECORD_MANUAL_READING, blocking=True)
        await call(data)
        self.assertEqual(body.await_args.args[1].data, data)
        with self.assertRaises(vol.Invalid):
            await call({**data, "kit": "not a field"})
        self.assertEqual(body.await_count, 1)

    async def test_diagnostics_redacts_nested_beta_tokens_without_losing_settings(self):
        entry = SimpleNamespace(data={}, options={
            integration.CONF_SETTINGS: {"tank": {"name": "Synthetic reef"}},
            integration.beta_feedback.OPT_KEY: {"token": "SYNTHETIC-NOT-A-REAL-TOKEN", "enabled": True},
        })
        result = await diagnostics.async_get_config_entry_diagnostics(self.hass, entry)
        self.assertNotIn("SYNTHETIC-NOT-A-REAL-TOKEN", repr(result))
        self.assertEqual(result["options"][integration.CONF_SETTINGS]["tank"]["name"], "Synthetic reef")

    # --- a small screen's key ------------------------------------------------

    async def screen(self, login_threshold=3):
        """OpenReef set up behind Home Assistant's own ban, auth and CORS code, and one key."""
        setup_bans(self.hass, self.app, login_threshold)
        for where, what in (("homeassistant.components.http.ban.gethostbyaddr", Mock(return_value=("test", [], []))),
                            ("openreef.small_screens.WRONG_KEY_SECONDS", 0)):
            patcher = patch(where, what)
            patcher.start()
            self.addCleanup(patcher.stop)
        for service in ("create", "dismiss"):
            self.hass.services.async_register("persistent_notification", service, AsyncMock())
        # The real order: bans are checked before logins.
        self.app.middlewares.insert(0, self.app.middlewares.pop())
        setup_cors(self.app, ["https://cast.home-assistant.io"])
        self.hass.http = SimpleNamespace(
            app=self.app, supervisor_unix_socket_path=None,
            register_view=lambda view: view.register(self.hass, self.app, self.app.router))
        await integration.async_setup(self.hass, {})
        self.app.router.add_route("get", integration.CAPTURES_STATIC_URL + "/{filename:.*}", self.handler)
        self.views = [view for view in vars(api).values() if isinstance(view, type) and issubclass(view, HomeAssistantView)
                      and view is not HomeAssistantView and getattr(view, "url", None)]
        self.assertGreater(len(self.views), 8)
        for view in self.views:
            self.hass.http.register_view(view())
        entry = SimpleNamespace(entry_id="reef", options={integration.CONF_SETTINGS: integration._normalise_core_config({
            "maintenance": {"tasks": {"glass": {"label": "Clean glass", "enabled": True, "cadenceDays": 3}}}})})

        def update(target, options):
            target.options = options
        self.hass.config_entries = SimpleNamespace(async_entries=lambda *_: [entry], async_update_entry=update)
        self.app.freeze()
        await small_screens.async_start(self.hass)
        row, key = await small_screens.ready(self.hass).async_create("Desk clock")
        return entry, row, key

    async def send(self, method, url, body=None, headers=None):
        payload = StreamReader(Mock(), 2**16, loop=self.hass.loop)
        payload.feed_data(b"" if body is None else json.dumps(body).encode())
        payload.feed_eof()
        transport = Mock()
        transport.get_extra_info = lambda name, default=None: ("192.0.2.7", 40000) if name == "peername" else default
        request = make_mocked_request(method, url, headers=headers or {}, app=self.app, payload=payload, transport=transport)
        try:
            response = await self.app._handle(request)
        except web.HTTPException as err:
            return err.status, None
        text = response.body if isinstance(response.body, bytes) else b""
        return response.status, json.loads(text) if text.startswith(b"{") else text

    async def test_screen_key_needs_no_login_and_opens_its_four_requests(self):
        entry, row, key = await self.screen()
        self.hass.states.async_set("sensor.synthetic", "1")
        mine = {small_screens.HEADER: key}
        base = "/api/openreef/screen/v1/"
        status, look = await self.send("GET", base + "look", headers=mine)
        self.assertEqual((status, look["shape"], look["jobs"][0]["name"]), (200, 1, "Clean glass"))
        request = {"request": "request-1", "job": "glass"}
        status, job = await self.send("POST", base + "job", request, mine)
        self.assertEqual((status, job["repeat"]), (200, False))
        self.assertEqual((await self.send("POST", base + "job", request, mine))[1]["repeat"], True)
        self.assertEqual((await self.send("POST", base + "take-back", {"entry": job["entry"]}, mine))[1]["takenBack"], True)
        result = {"request": "request-2", "test": "ph", "value": 8.1}
        self.assertEqual((await self.send("POST", base + "test", result, mine))[1]["value"], 8.1)
        self.assertEqual((await self.send("POST", base + "test", "x" * 5000, mine))[0], 413)
        # Beside a Home Assistant login the key is still what counts.
        self.assertEqual((await self.send("GET", base + "look", headers={"Authorization": "Bearer admin-refresh"}))[0], 401)
        for method in ("PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"):
            self.assertIn((await self.send(method, base + "look", headers=mine))[0], (403, 405))

    async def test_screen_key_opens_no_other_command_service_or_view(self):
        _entry, _row, key = await self.screen(login_threshold=10**6)
        ways = ({small_screens.HEADER: key}, {"Authorization": f"Bearer {key}"})
        services = list(self.hass.services.async_services()[integration.DOMAIN])
        commands = [name for name in self.hass.data["websocket_api"] if name.startswith("openreef/")]
        self.assertGreater(len(services), 9)
        self.assertGreater(len(commands), 60)
        for way in ways:
            for service in services:
                status, _ = await self.send("POST", f"/api/services/openreef/{service}", {}, way)
                self.assertEqual(status, 401, service)
            for view in self.views:
                if not view.requires_auth:
                    continue
                url = re.sub(r"\{[^}]+\}", "openreef", view.url)
                for method in ("GET", "POST", "DELETE"):
                    if hasattr(view, method.lower()):
                        self.assertEqual((await self.send(method, url, {}, way))[0], 401, view.url)
            self.assertEqual((await self.send("GET", f"{integration.CAPTURES_STATIC_URL}/{self.relative}", headers=way))[0], 401)
        # The commands all sit behind the WebSocket's own login, which refuses the key.
        for login in ({"type": "auth", "access_token": key}, {"type": "auth", "api_password": key}):
            sent = []
            code = AuthPhase.__init__.__code__
            given = {"logger": Mock(), "hass": self.hass, "cancel_ws": Mock(), "send_message": sent.append,
                     "send_bytes_text": AsyncMock(side_effect=sent.append), "request": make_mocked_request("GET", "/api/websocket", app=self.app)}
            phase = AuthPhase(**{name: given.get(name) for name in code.co_varnames[1:code.co_argcount]})
            with patch("homeassistant.components.websocket_api.auth.process_wrong_login", AsyncMock()), \
                    self.assertRaises(Disconnect):
                await phase.async_handle(login)
            self.assertNotIn("auth_ok", repr(sent))
        # Nor is any of them, or a service, hidden behind the key's own address.
        for name in [*commands, *services]:
            name = name.removeprefix("openreef/")
            for method in ("GET", "POST"):
                self.assertEqual((await self.send(method, f"/api/openreef/screen/v1/{name}", {}, ways[0]))[0], 404, name)
        self.assertEqual({name: method for name, (method, _action) in integration.SCREEN_ACTIONS.items()},
                         {"look": "GET", "job": "POST", "take-back": "POST", "test": "POST"})

    async def test_an_old_screen_neither_bans_the_home_nor_fills_its_notifications(self):
        _entry, row, key = await self.screen()
        await small_screens.ready(self.hass).async_remove(row["id"])
        answers = [await self.send("GET", "/api/openreef/screen/v1/look", headers=headers)
                   for headers in ({small_screens.HEADER: key}, {}, {small_screens.HEADER: "guess"}) for _ in range(20)]
        self.assertTrue(all(answer == answers[0] for answer in answers))
        self.assertEqual(answers[0][0], 401)
        self.assertEqual(dict(self.app[KEY_FAILED_LOGIN_ATTEMPTS]), {})
        self.assertEqual(self.app[KEY_BAN_MANAGER].ip_bans_lookup, {})
        self.assertNotIn("persistent_notification", self.hass.data)
        # So the check can fail: a raised 401 from the same address is counted.
        await self.send("GET", "/api/states")
        self.assertEqual(sum(self.app[KEY_FAILED_LOGIN_ATTEMPTS].values()), 1)

    async def test_a_web_page_elsewhere_cannot_send_the_key(self):
        await self.screen()
        asked = {"Origin": "https://cast.home-assistant.io", "Access-Control-Request-Method": "GET"}
        for origin in (asked["Origin"], "https://example.com"):
            status, _ = await self.send("OPTIONS", "/api/openreef/screen/v1/look", headers={
                **asked, "Origin": origin, "Access-Control-Request-Headers": small_screens.HEADER.lower()})
            self.assertEqual(status, 403)

    async def test_only_an_administrator_makes_lists_or_removes_a_key(self):
        _entry, row, _key = await self.screen()
        asks = {"openreef/small_screens_list": {}, "openreef/small_screens_create": {"name": "Hall"},
                "openreef/small_screens_remove": {"screenId": row["id"]}}
        for name, fields in asks.items():
            handler, schema = self.hass.data["websocket_api"][name]
            msg = {"id": 7, "type": name, **fields}
            msg = schema(msg) if schema else msg
            for user in ("user", "read_only"):
                connection = SimpleNamespace(user=self.users[user], send_result=Mock())
                with self.subTest(name=name, user=user), self.assertRaises(Unauthorized):
                    handler(self.hass, connection, msg)
                connection.send_result.assert_not_called()
        for name, fields in asks.items():
            handler, _schema = self.hass.data["websocket_api"][name]
            connection = SimpleNamespace(user=self.users["admin"], send_result=Mock(), send_error=Mock())
            handler(self.hass, connection, {"id": 7, "type": name, **fields})
            await self.hass.async_block_till_done(wait_background_tasks=True)
            connection.send_result.assert_called_once()
            connection.send_error.assert_not_called()
        self.assertEqual([screen["name"] for screen in small_screens.ready(self.hass).listed()], ["Hall"])

    async def test_keys_live_in_their_own_file_and_go_with_the_integration(self):
        entry, row, key = await self.screen()
        path = Path(self.temp.name) / ".storage" / "openreef.small_screens"
        text = path.read_text()
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        self.assertNotIn(key, text)
        digest = json.loads(text)["data"]["keys"][0]["hash"]
        entry.data = {}
        seen = repr((entry.options, await diagnostics.async_get_config_entry_diagnostics(self.hass, entry)))
        self.assertNotIn(digest, seen)
        self.assertNotIn(key, seen)
        await self.send("GET", "/api/openreef/screen/v1/look", headers={small_screens.HEADER: key})
        self.assertEqual(path.read_text(), text)
        await small_screens.async_stop(self.hass)
        self.assertTrue(json.loads(path.read_text())["data"]["keys"][0]["usedAt"])
        self.assertEqual((await self.send("GET", "/api/openreef/screen/v1/look", headers={small_screens.HEADER: key}))[0], 503)
        await small_screens.async_start(self.hass)
        self.assertEqual((await self.send("GET", "/api/openreef/screen/v1/look", headers={small_screens.HEADER: key}))[0], 200)
        await integration.async_remove_entry(self.hass, entry)
        self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
