"""When there's a leak, in a real Home Assistant: its own state events, services,
saved entry, notifications and websocket commands, with made-up plugs.

Run in the Home Assistant image, with no network:
    docker run --rm --network none -v "$PWD:/repo:ro" --entrypoint python3 \
        ghcr.io/home-assistant/home-assistant:2026.10.4 /repo/tests/ha_runtime/leak_checks.py
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback

from homeassistant import bootstrap
from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.core import Context
from homeassistant.runner import RuntimeConfig

REPO = Path(__file__).resolve().parents[2]
PLUGS = {"return": "Return pump", "heater": "Heater", "stuck": "Stuck plug", "other": "Not ticked"}
FLOOR = "binary_sensor.t_floor"

PLUG_CODE = '''
from homeassistant.components.switch import SwitchEntity

async def async_setup_platform(hass, config, add, info=None):
    add([Plug(name) for name in %r])

class Plug(SwitchEntity):
    _attr_should_poll = False

    def __init__(self, name):
        self.entity_id = f"switch.t_{name}"
        self._attr_unique_id = name
        self._attr_is_on = True
        self.stuck = name == "stuck"

    async def async_turn_on(self, **kwargs):
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        if not self.stuck:
            self._attr_is_on = False
            self.async_write_ha_state()
''' % (list(PLUGS),)


def prepare(folder: Path) -> None:
    parts = folder / "custom_components"
    (parts / "reefplugs").mkdir(parents=True)
    (parts / "openreef").symlink_to(REPO / "custom_components" / "openreef")
    (parts / "reefplugs" / "__init__.py").write_text("")
    (parts / "reefplugs" / "switch.py").write_text(PLUG_CODE)
    (parts / "reefplugs" / "manifest.json").write_text(json.dumps(
        {"domain": "reefplugs", "name": "Plugs", "version": "1.0.0", "documentation": "", "codeowners": [], "requirements": []}))
    (folder / "configuration.yaml").write_text(
        "http:\n  server_host: 127.0.0.1\n  server_port: 8398\nconfig:\nswitch:\n  - platform: reefplugs\n")
    (folder / ".storage").mkdir()
    settings = {
        "sensors": {"leak": {"label": "Floor", "enabled": True, "entity_id": FLOOR}},
        "equipment": {name: {"label": label, "type": "other", "armed": True, "switch_entity_id": f"switch.t_{name}"}
                      for name, label in PLUGS.items()},
    }
    entry = {"created_at": "2026-01-01T00:00:00+00:00", "modified_at": "2026-01-01T00:00:00+00:00",
             "data": {}, "disabled_by": None, "discovery_keys": {}, "domain": "openreef", "entry_id": "reefentry",
             "minor_version": 1, "options": {"settings": settings}, "pref_disable_new_entities": False,
             "pref_disable_polling": False, "source": "user", "subentries": [], "title": "OpenReef",
             "unique_id": "openreef", "version": 1}
    (folder / ".storage" / "core.config_entries").write_text(json.dumps(
        {"version": 1, "minor_version": 5, "key": "core.config_entries", "data": {"entries": [entry]}}))


async def check(folder: Path) -> None:
    hass = await bootstrap.async_setup_hass(RuntimeConfig(config_dir=str(folder), skip_pip=True))
    entry = hass.config_entries.async_get_entry("reefentry")
    assert entry.state.name == "LOADED", entry.state
    user = await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    token = await hass.auth.async_create_refresh_token(user, client_id="http://127.0.0.1/")
    sent: list[dict] = []
    connection = ActiveConnection(
        logging.getLogger("leak"), hass,
        lambda message: sent.append(json.loads(message) if isinstance(message, (str, bytes)) else message), user, token, None)
    asked = 0

    async def ask(command: str, **fields) -> dict:
        nonlocal asked
        asked += 1
        connection.async_handle({"id": asked, "type": command, **fields})
        for _ in range(300):
            if found := next((row for row in sent if row["id"] == asked), None):
                return found
            await asyncio.sleep(0.1)
        raise AssertionError(f"{command} was not answered")

    async def until(what: str, true, seconds: float = 15) -> float:
        began = time.monotonic()
        while not true():
            assert time.monotonic() - began < seconds, f"{what}: {plugs()} {hold()}"
            await asyncio.sleep(0.02)
        return time.monotonic() - began

    def plugs() -> dict[str, str]:
        return {name: hass.states.get(f"switch.t_{name}").state for name in PLUGS}

    def hold():
        return (entry.options["settings"].get("leakResponse") or {}).get("hold")

    def notice() -> str:
        from homeassistant.components import persistent_notification  # noqa: PLC0415
        found = persistent_notification._async_get_or_create_notifications(hass).get("openreef_leak_response")
        return found["message"] if found else ""

    async def save(**change) -> None:
        config = (await ask("openreef/get_config"))["result"]["config"]
        config["leakResponse"] = {**config["leakResponse"], **change}
        answer = await ask("openreef/save_config", config=config)
        assert answer["success"], answer

    # An owner who never turned it on.
    hass.states.async_set(FLOOR, "on")
    await asyncio.sleep(1.5)
    assert set(plugs().values()) == {"on"} and hold() is None
    assert (await ask("openreef/leak_status"))["result"]["hold"] is None
    print("off: a wet sensor switches nothing")

    # Turned on over a wet floor.
    await save(enabled=True, waitSeconds=1, equipment={name: "" for name in ("return", "heater", "stuck")})
    took = await until("two plugs off", lambda: plugs()["return"] == plugs()["heater"] == "off")
    assert took > 0.7, f"it waited only {took:.2f} s"
    assert plugs()["stuck"] == plugs()["other"] == "on"
    await until("the owner is told", lambda: "STILL ON" in notice())
    assert "Stuck plug" in notice() and "Return pump" in notice(), notice()
    print(f"on: the ticked plugs are off {took:.1f} s later, with a wait of 1 s; told: {notice()}")

    # It stays through a dry sensor, a save, a mode and a restart of the integration.
    hass.states.async_set(FLOOR, "off")
    await save(enabled=False, equipment={})
    for mode in ("maintenance", "running"):
        applied = await ask("openreef/apply_mode", mode_id=mode)
        assert applied["success"], applied
    assert await hass.config_entries.async_reload("reefentry")
    entry = hass.config_entries.async_get_entry("reefentry")
    await hass.async_block_till_done()
    assert hold() and plugs()["return"] == plugs()["heater"] == "off", plugs()
    print("held: dry sensor, untick, modes and a reload leave both off")

    # A plug that loses power comes back on by itself; a person's switch is theirs.
    hass.states.async_set("switch.t_heater", "unavailable")
    await asyncio.sleep(0.1)
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.t_heater"}, blocking=True)
    await until("the plug that came back is off", lambda: plugs()["heater"] == "off")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.t_return"}, blocking=True, context=Context(user_id=user.id))
    await asyncio.sleep(1)
    assert plugs()["return"] == "on" and hold()["items"]["switch.t_return"]["byHand"]
    print("returned plug: switched off again; switched on by a person: left on")

    hass.states.async_set(FLOOR, "on")
    refused = await ask("openreef/leak_clear")
    assert refused["error"]["code"] == "hazard_active", refused
    hass.states.async_set(FLOOR, "off")
    before = plugs()
    cleared = await ask("openreef/leak_clear")
    assert cleared["success"] and cleared["result"]["leak"]["hold"] is None, cleared
    await asyncio.sleep(1)
    assert plugs() == before and hold() is None, plugs()
    await until("the notice is gone", lambda: not notice())
    print("cleared: refused while wet, then nothing was switched")
    await hass.async_stop(force=True)


def main() -> int:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        folder = Path(name)
        prepare(folder)
        try:
            asyncio.run(check(folder))
        except Exception:  # noqa: BLE001 - the failure is the result
            traceback.print_exc()
            return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)
