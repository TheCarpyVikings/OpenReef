"""When there's a leak: what goes off, what keeps it off, and what the owner is told.

Everything here runs the integration's own code over the fakes in ``_fake_ha``. ``Tank``
adds what those leave out: state changes reach whoever listens for them, and a saved
setting reaches the update listeners.

Run standalone:  python3 tests/test_leak_response.py
"""

from __future__ import annotations

import ast
import asyncio
import logging
import os
import sys
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _HERE)
import _ha_stubs  # noqa: E402

_ha_stubs.install()

sys.path.insert(0, os.path.join(_ROOT, "custom_components"))
import openreef as integration  # noqa: E402
from openreef import leak_response  # noqa: E402

from _fake_ha import FakeConnection, FakeEntry, FakeHass, FakeState, install_scheduler, run  # noqa: E402

logging.disable(logging.CRITICAL)
CONF_SETTINGS = integration.CONF_SETTINGS
WATER, OWN = "binary_sensor.water_leak", "binary_sensor.floor_leak"
RP, HEAT, ATO, LIGHT = "switch.return", "switch.heater", "switch.ato", "switch.light"

_real_sleep = asyncio.sleep


async def _no_wait(_seconds, *_args):
    await _real_sleep(0)


asyncio.sleep = _no_wait  # a plug that never answers is waited for, just not for real


def _equipment(**over):
    base = {
        "rp": {"type": "return_pump", "armed": True, "label": "Return pump", "switch_entity_id": RP},
        "heat": {"type": "heater", "armed": True, "label": "Heater", "switch_entity_id": HEAT},
        "ato": {"type": "ato", "armed": True, "label": "Top-off", "switch_entity_id": ATO},
        "light": {"type": "light", "armed": True, "label": "Light", "switch_entity_id": LIGHT},
    }
    for key, value in over.items():
        base[key] = {**base.get(key, {}), **value}
    return base


class Tank:
    def __init__(self, ticked=("rp", "heat"), enabled=True, equipment=None, sensors=("own",), states=None,
                 leak=None, **config):
        self.calls_late = []
        equipment = equipment or _equipment()
        settings = {
            "equipment": equipment,
            "leakResponse": {"enabled": enabled, "waitSeconds": 10,
                             "equipment": {key: equipment.get(key, {}).get("label", key) for key in ticked},
                             **(leak or {})},
            "sensors": {"leak": {"enabled": "own" in sensors, "entity_id": OWN, "label": "Floor sensor"}},
            "alerts": {"modeVerifyEnabled": False},
            **config,
        }
        if "water" in sensors:
            settings.setdefault("automaticWaterChange", {}).setdefault("safety", {})["leakEntity"] = WATER
        self.entry = FakeEntry(options={CONF_SETTINGS: integration._normalise_core_config(settings)})
        self.boot({RP: "on", HEAT: "on", ATO: "on", LIGHT: "on", WATER: "off", OWN: "off", **(states or {})})

    # --- Home Assistant -------------------------------------------------------
    def boot(self, states):
        """Home Assistant starts: nothing is listening yet, and no timer is armed."""
        self.hass = FakeHass(states=states, entries=[self.entry])
        self.entry.update_listeners = []
        self.listeners, self.timers, self.events = [], [], []
        self.points = install_scheduler(integration)
        leak_response.async_track_state_change_event = self._track
        leak_response.async_call_later = self._later
        put = self.hass.states.set
        self._put = put

        def announce(entity, value, attributes=None):
            old = self.hass.states.get(entity)
            put(entity, value, attributes)
            self.events.append((entity, old, self.hass.states.get(entity)))
        self.hass.states.set = announce

    def start(self):
        run(integration._async_start_leak_watch(self.hass, self.entry))
        self.settle()
        return self

    def restart(self, **states):
        kept = {entity: state.state for entity, state in self.hass.states._states.items()}
        integration._stop_leak_watch(self.hass)
        self.boot({**kept, **states})
        return self.start()

    def _track(self, _hass, entities, action):
        row = (set(entities), action)
        self.listeners.append(row)
        return lambda: self.listeners.remove(row)

    def _later(self, _hass, seconds, action):
        row = SimpleNamespace(seconds=seconds, action=action)
        self.timers.append(row)
        return lambda: self.timers.remove(row) if row in self.timers else None

    async def _settle(self):
        seen = None
        for _ in range(40):
            while self.events:
                entity, old, new = self.events.pop(0)
                event = SimpleNamespace(data={"entity_id": entity, "old_state": old, "new_state": new})
                for entities, action in list(self.listeners):
                    if entity in entities:
                        await action(event)
            if seen is self.entry.options:
                return
            seen = self.entry.options
            for listener in list(self.entry.update_listeners):
                await listener(self.hass, self.entry)
        raise AssertionError("the leak watch never comes to rest")

    def settle(self):
        run(self._settle())

    def set(self, entity, value, user=None):
        state = FakeState(value)
        state.context = SimpleNamespace(user_id=user, parent_id=None, id="x")
        self.hass.states.set(entity, state)
        self.settle()

    def later(self, seconds):
        """The timers of this length run out."""
        due = [row for row in self.timers if row.seconds == seconds]
        for row in due:
            self.timers.remove(row)
            run(row.action(None))
        self.settle()
        return len(due)

    def wet(self, entity=OWN, wait=10):
        self.set(entity, "on")
        assert self.later(wait), "nothing was waiting"

    def deaf(self, *entities):
        for entity in entities:
            self.hass.services.fail_on.add(("switch", "turn_off", entity))

    # --- what came of it ------------------------------------------------------
    def state(self, entity):
        return self.hass.states.get(entity).state

    def states(self, *entities):
        return [self.state(entity) for entity in entities]

    @property
    def settings(self):
        return self.entry.options[CONF_SETTINGS]

    @property
    def hold(self):
        return self.settings["leakResponse"]["hold"]

    def orders(self, service, entity=None):
        return [call for call in self.hass.services.calls if call.domain == "switch" and call.service == service
                and (entity is None or entity in call.data.values())]

    def log(self):
        return [row["message"] for row in self.settings["activity"]]

    def told(self):
        return [call.data["message"] for call in self.hass.services.calls
                if call.domain == "persistent_notification" and call.service == "create"
                and call.data["notification_id"] == "openreef_leak_response"]

    def ask(self, handler, **msg):
        connection = FakeConnection()
        run(handler(self.hass, connection, {"id": 1, **msg}))
        self.settle()
        return connection

    def status(self):
        return self.ask(integration.websocket_leak_status).results[0].payload

    def clear(self):
        connection = self.ask(integration.websocket_leak_clear)
        assert not connection.errors, connection.errors
        return connection.results[0].payload

    def mode(self, mode_id):
        result = run(integration._async_apply_mode(self.hass, self.entry, mode_id, None))
        self.settle()
        return result

    def timers_fire(self):
        run(self.points.fire_all())
        self.settle()

    def save(self, change):
        """A person saves the settings in the panel."""
        config = deepcopy(self.settings)
        change(config)
        connection = self.ask(integration.websocket_save_config, config=config)
        assert not connection.errors, connection.errors


# --- an owner who never turned it on --------------------------------------------

def test_an_old_config_gets_the_setting_off_with_nothing_ticked():
    config = integration._normalise_core_config({"equipment": _equipment()})
    assert config["leakResponse"] == {"enabled": False, "waitSeconds": 10, "equipment": {},
                                      "stopMixing": False, "stopDosing": False, "hold": None}


def test_a_leak_switches_nothing_until_an_owner_turns_it_on():
    tank = Tank(enabled=False).start()
    before = deepcopy(tank.settings)
    tank.set(OWN, "on")
    assert not tank.timers and not tank.listeners
    tank.mode("maintenance")
    assert not tank.orders("turn_off")
    assert tank.hold is None and before["leakResponse"] == tank.settings["leakResponse"]


def test_settings_that_make_no_sense_are_put_right():
    for raw in (None, [], "x", {"waitSeconds": "soon", "equipment": ["rp"], "hold": "yes", "enabled": "on"}):
        assert leak_response.normalise(raw)["enabled"] is False
        assert leak_response.normalise(raw)["waitSeconds"] == 10
        assert leak_response.normalise(raw)["hold"] is None
    assert leak_response.normalise({"waitSeconds": -4})["waitSeconds"] == 0
    assert leak_response.normalise({"waitSeconds": 1e9})["waitSeconds"] == 300
    assert leak_response.normalise({"waitSeconds": float("inf")})["waitSeconds"] == 10


# --- listening ------------------------------------------------------------------

def test_a_wet_sensor_switches_off_what_was_ticked_and_nothing_else():
    for sensor, where in (("own", OWN), ("water", WATER)):
        tank = Tank(sensors=(sensor,)).start()
        tank.set(where, "on")
        assert tank.states(RP, HEAT) == ["on", "on"], "it waits first"
        tank.later(10)
        assert tank.states(RP, HEAT, ATO, LIGHT) == ["off", "off", "on", "on"]
        assert not tank.orders("turn_on")


def test_a_splash_stops_nothing():
    tank = Tank().start()
    tank.set(OWN, "on")
    tank.set(OWN, "off")
    tank.later(10)
    assert tank.hold is None and not tank.orders("turn_off")
    tank.wet()
    assert tank.state(RP) == "off", "the next one is looked at afresh"


def test_a_sensor_that_flickers_wet_at_the_end_of_the_wait_is_a_leak():
    tank = Tank().start()
    for value in ("on", "off", "on"):
        tank.set(OWN, value)
    assert tank.later(10) == 1
    assert tank.state(RP) == "off"


def test_a_sensor_that_does_not_answer_is_not_a_leak():
    for silent in ("unavailable", "unknown"):
        tank = Tank().start()
        tank.set(OWN, silent)
        assert not tank.timers and tank.hold is None
        assert tank.status()["sensors"][0]["reading"] == "silent"


def test_a_sensor_that_goes_quiet_while_wet_is_still_a_leak():
    tank = Tank().start()
    tank.set(OWN, "on")
    tank.set(OWN, "unavailable")
    tank.later(10)
    assert tank.state(RP) == "off"


def test_the_owner_chooses_the_wait():
    tank = Tank(leak={"waitSeconds": 45}).start()
    tank.set(OWN, "on")
    assert [row.seconds for row in tank.timers] == [45]


def test_one_sensor_bound_twice_is_one_sensor():
    tank = Tank(sensors=("own", "water"), automaticWaterChange={"safety": {"leakEntity": OWN}},
                leak={"waitSeconds": 10})
    tank.entry.options[CONF_SETTINGS]["automaticWaterChange"]["safety"]["leakEntity"] = OWN
    tank.start()
    tank.wet()
    assert len(tank.hold["wet"]) == 1 and len(tank.told()) == 1


def test_a_sensor_wet_when_openreef_starts_or_when_this_is_turned_on_is_a_leak():
    tank = Tank(states={OWN: "on"}).start()
    assert tank.state(RP) == "on"
    tank.later(10)
    assert tank.state(RP) == "off"

    tank = Tank(enabled=False, states={OWN: "on"}).start()
    tank.save(lambda config: config["leakResponse"].update(enabled=True))
    tank.later(10)
    assert tank.state(RP) == "off"


def test_turning_it_off_inside_the_wait_calls_it_off():
    tank = Tank().start()
    tank.set(OWN, "on")
    tank.save(lambda config: config["leakResponse"].update(enabled=False))
    assert not tank.timers and tank.state(RP) == "on"


def test_while_a_sensor_is_wet_nothing_that_is_about_to_go_off_comes_on():
    tank = Tank(states={RP: "off"}).start()
    tank.set(OWN, "on")
    tank.entry.options[CONF_SETTINGS]["modePreviews"]["maintenance"] = {"rp": "on", "light": "on"}
    tank.mode("maintenance")
    assert tank.state(RP) == "off"
    assert any("Return pump stays off: a leak sensor is wet" in line for line in tank.log())


# --- nothing automatic brings it back --------------------------------------------

def _held(ticked=("rp", "heat", "ato", "light"), before=lambda tank: None, **over):
    tank = Tank(ticked=ticked, **over).start()
    before(tank)
    tank.wet()
    return tank


def test_the_end_of_a_mode_leaves_it_off_until_it_is_cleared():
    def feed(tank):
        tank.settings["modePreviews"]["feed"] = {"rp": "off", "light": "off"}
        tank.mode("feed")
    tank = _held(before=feed)
    tank.mode("running")
    for _ in range(3):
        tank.timers_fire()
    assert tank.states(RP, LIGHT) == ["off", "off"] and not tank.orders("turn_on")
    assert len([line for line in tank.log() if "stay off: there was a leak" in line]) == 1
    tank.set(OWN, "off")
    tank.timers_fire()
    assert not tank.orders("turn_on"), "dry is not enough"
    rows = {row["id"]: row["comesBack"] for row in tank.status()["hold"]["items"]}
    assert rows["rp"] == "within a minute" and rows["heat"] == ""
    tank.clear()
    assert not tank.orders("turn_on"), "clearing switches nothing on"
    tank.timers_fire()
    assert tank.states(RP, LIGHT, HEAT) == ["on", "on", "off"]


def test_a_max_off_limit_a_restart_delay_and_a_timer_leave_it_off():
    def maintenance(tank):
        tank.settings["modePreviews"]["maintenance"] = {"rp": "off", "heat": "off", "light": "off"}
        tank.settings["modeEquipmentTimers"] = {"maintenance": {
            "light": {"enabled": True, "timerMode": "cycle", "onSeconds": 60, "offSeconds": 60},
            "heat": {"enabled": True, "timerMode": "once", "holdSeconds": 60}}}
        tank.mode("maintenance")
    tank = _held(before=maintenance, equipment=_equipment(rp={"maxOffSeconds": 600}))
    for _ in range(4):
        tank.timers_fire()
    assert not tank.orders("turn_on")
    assert "rp" in tank.settings["mode"]["maxOffTimers"], "still owed"

    def delayed(tank):
        tank.settings["modePreviews"]["maintenance"] = {"heat": "off"}
        tank.mode("maintenance")
        tank.mode("running")
        assert tank.state(HEAT) == "off"
    tank = _held(before=delayed, equipment=_equipment(heat={"powerOnDelaySeconds": 120}))
    for _ in range(3):
        tank.timers_fire()
    assert not tank.orders("turn_on")


def test_a_schedule_window_and_a_passed_max_off_limit_leave_the_ato_off():
    tank = _held(interlocks={"atoDutyCycleEnabled": True, "atoDutyCycleIntervalMinutes": 5,
                             "atoDutyCycleOnSeconds": 300})
    for window in ("one", "two"):
        run(integration._async_set_ato_duty_cycle_state(tank.hass, tank.entry, "on", window, "started"))
    assert tank.state(ATO) == "off" and not tank.orders("turn_on")
    assert tank.status()["hold"]["items"][2]["comesBack"] == "at its next schedule window"
    tank.set(OWN, "off")
    tank.clear()
    run(integration._async_set_ato_duty_cycle_state(tank.hass, tank.entry, "on", "three", "started"))
    assert tank.state(ATO) == "on"


def test_the_end_of_a_water_change_leaves_the_ato_off():
    tank = _held(sensors=("own", "water"))
    state = tank.settings["automaticWaterChange"]["state"]
    state["atoTurnedOff"] = ["ato"]
    config = integration._config_from_entry(tank.entry)
    assert run(integration._async_awc_resume_ato(tank.hass, config, None)) is True
    assert tank.state(ATO) == "off"


def test_cooling_spawning_lamp_stirrer_and_feed_pause_leave_it_off():
    for name in ("cooling", "spawning", "light"):
        tank = _held()
        if name == "cooling":
            runtime = {}
            config = integration._config_from_entry(tank.entry)
            integration._cooling_cfg(config)["dehumidifier"].update(mode="auto", armed=True, switchEntity=HEAT)
            snap = {"issues": {}, "plan": {"shouldRun": True, "kind": "now"}}
            run(integration._async_cooling_actuator_reconcile(
                tank.hass, config, snap, runtime, datetime.now(timezone.utc), [], "dehumidifier"))
        elif name == "spawning":
            runtime = {}
            assert run(integration._async_spawning_set_plug(tank.hass, HEAT, True, runtime)) is False
            assert "leak" in str(runtime["issues"])
        else:
            tank.settings["nps"]["truce"] = {"enabled": True, "state": {"skimmer": {
                "turnedOff": [LIGHT], "restoreAt": "2026-01-01T00:00:00+00:00"}}}
            for _ in range(2):
                run(integration._async_nps_truce_tick(tank.hass, tank.entry))
            assert integration._config_from_entry(
                tank.entry)["nps"]["truce"]["state"]["skimmer"]["turnedOff"] == [LIGHT], "still owed"
        assert not tank.orders("turn_on"), name


def test_every_switch_on_in_the_code_asks_the_leak_first():
    """A new way to switch something on has to ask, or be named here with its reason."""
    exempt = {
        "_async_toggle_escalation_outputs": "the siren and warning light an alert sets off",
        "websocket_toggle_equipment": "somebody pressing that one plug's own switch",
        "_async_dosing_awc_suspend": "on means stop: the dosing pump's hold",
        "_async_dosing_reconcile_suspend": "on means stop: the dosing pump's hold",
        "_async_dosing_stop_pump": "on means stop: the dosing pump's hold",
        "_async_cooling_set_plug": "asked by _async_cooling_actuator_reconcile; else somebody pressing Run",
        "stop_output": "on means stop: the dosing pump's hold, at shutdown",
        "_async_dosing_ha_run_locked": "asked by _async_dosing_ha_run, its only caller, under the lock",
    }
    asks = {"_awc_ato_wait_reason", "_leak_keeps_off", "_leak_hold_reason", "_equipment_safety_block_reason", "_leak_response_now"}
    base = os.path.join(_ROOT, "custom_components", "openreef")
    found, silent = set(), set()
    for name in sorted(os.listdir(base)):
        if not name.endswith(".py"):
            continue
        tree = ast.parse(open(os.path.join(base, name), encoding="utf-8").read())
        functions = [node for node in ast.walk(tree) if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef))]
        for call in ast.walk(tree):
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "async_call"):
                continue
            service = ast.unparse(call.args[1]) if len(call.args) > 1 else ""
            if "turn_" not in service or service in ("'turn_off'",):
                continue
            owners = [fn for fn in functions if fn.lineno <= call.lineno <= fn.end_lineno]
            owner = max(owners, key=lambda fn: fn.lineno)
            found.add(owner.name)
            names = {node.func.id for fn in owners for node in ast.walk(fn)
                     if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
            if owner.name not in exempt and not names & asks:
                silent.add(f"{name}:{call.lineno} {owner.name}")
    assert len(found) > 15, found
    assert not silent, silent
    assert not set(exempt) - found, set(exempt) - found


# --- by hand ------------------------------------------------------------------------

def test_somebody_who_switches_it_on_gets_it_and_it_stays_on():
    tank = _held()
    connection = tank.ask(integration.websocket_toggle_equipment, equipment_id="heat")
    assert not connection.errors
    assert tank.state(HEAT) == "on"
    tank.later(30)
    assert tank.state(HEAT) == "on" and tank.state(RP) == "off"
    row = next(row for row in tank.status()["hold"]["items"] if row["id"] == "heat")
    assert row["byHand"] and row["state"] == "on"
    assert len([line for line in tank.log() if "Heater was switched on by hand" in line]) == 1


def test_the_run_button_of_a_cooling_plug_is_by_hand_too():
    tank = _held(coolingHeadroom={"dehumidifier": {"switchEntity": HEAT, "mode": "manual", "armed": True}})
    run(integration._async_cooling_manual(
        tank.hass, FakeConnection(), {"id": 1, "action": "run"}, "dehumidifier"))
    tank.settle()
    tank.later(0)
    assert tank.state(HEAT) == "on" and tank.hold["items"][HEAT]["byHand"]


def test_switching_it_on_in_home_assistant_counts_as_by_hand():
    tank = _held()
    tank.set(HEAT, "on", user="owner")
    assert tank.hold["items"][HEAT]["byHand"] and not tank.later(0)
    tank.hold["items"][RP]["firstOffAt"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    tank.set(RP, "on")  # the button on the plug itself
    assert tank.hold["items"][RP]["byHand"] and tank.state(RP) == "on"
    tank.set(RP, "off")
    assert not tank.hold["items"][RP]["byHand"], "off again, so held again"


def test_an_order_that_was_on_its_way_when_the_leak_came_is_undone():
    tank = _held()
    tank.set(RP, "on")
    assert tank.later(0)
    assert tank.state(RP) == "off"


def test_a_new_leak_takes_back_what_was_switched_on_by_hand():
    tank = _held(sensors=("own", "water"))
    tank.set(HEAT, "on", user="owner")
    tank.wet(WATER)
    assert tank.state(HEAT) == "off"
    assert [row["id"] for row in tank.hold["wet"]] == ["own", "water"]
    assert "Water change leak sensor got wet" in tank.told()[-1] and "Heater" in tank.told()[-1]


def test_a_sensor_that_dries_and_gets_wet_again_says_nothing_new():
    tank = _held()
    tank.set(OWN, "off")
    tank.wet()
    assert len(tank.told()) == 1


# --- it proves that it worked ---------------------------------------------------------

def test_the_owner_hears_what_was_wet_and_what_went_off():
    tank = Tank(states={HEAT: "off"}).start()
    tank.wet()
    message, = tank.told()
    assert message.startswith("Floor sensor got wet at ") and "Switched off: Return pump." in message
    assert "Off already: Heater." in message and "STILL ON" not in message
    assert message in tank.log()


def test_a_plug_that_does_not_switch_off_is_named_and_tried_again():
    tank = Tank().start()
    tank.deaf(HEAT)
    tank.wet()
    message, = tank.told()
    assert "Switched off: Return pump." in message and "STILL ON: Heater. Switch it off at the plug now." in message
    row = next(row for row in tank.status()["hold"]["items"] if row["id"] == "heat")
    assert row["state"] == "on" and not row["offAt"]
    sent = len(tank.orders("turn_off", HEAT))
    for _ in range(3):
        assert tank.later(30) == 1
    assert len(tank.orders("turn_off", HEAT)) == sent + 3 and len(tank.told()) == 1, "tried, not repeated"
    tank.hass.services.fail_on.clear()
    tank.later(30)
    assert tank.state(HEAT) == "off" and "Heater is off now." in tank.told()[-1]
    assert not tank.later(30), "and then it rests"


def test_a_plug_that_hangs_does_not_keep_the_others_on():
    tank = Tank().start()
    real, first = tank.hass.services.async_call, []

    async def call(domain, service, data=None, **kwargs):
        if service == "turn_off" and HEAT in data.values():
            first.append(tank.state(RP))
            await asyncio.Event().wait()
        return await real(domain, service, data, **kwargs)
    tank.hass.services.async_call = call
    was, integration.LEAK_ORDER_TIMEOUT_S = integration.LEAK_ORDER_TIMEOUT_S, 0.05
    try:
        tank.wet()
    finally:
        integration.LEAK_ORDER_TIMEOUT_S = was
    assert tank.state(RP) == "off" and "STILL ON: Heater" in tank.told()[0]


def test_a_plug_that_does_not_answer_is_switched_off_when_it_does():
    tank = Tank(states={HEAT: "unavailable"}).start()
    tank.deaf(HEAT)
    tank.wet()
    assert "Not answering: Heater." in tank.told()[0]
    tank.hass.services.fail_on.clear()
    tank.set(HEAT, "on")
    assert tank.later(0)
    assert tank.state(HEAT) == "off"


def test_a_plug_that_comes_back_from_no_answer_switched_on_goes_off_again():
    tank = _held()
    tank.set(RP, "unavailable")
    tank.set(RP, "on")
    tank.later(0)
    assert tank.state(RP) == "off"
    assert any("Return pump came on again" in line for line in tank.log())


def test_the_phone_is_told_too():
    tank = Tank(alerts={"modeNotifyTarget": "mobile_app_phone"}).start()
    tank.wet()
    assert any(call.domain == "notify" and "Return pump" in call.data["message"]
               for call in tank.hass.services.calls)


# --- saves, restarts, renames -------------------------------------------------------------

def test_a_save_while_a_leak_holds_keeps_the_hold():
    tank = Tank().start()
    stale = deepcopy(tank.settings)
    tank.wet()
    tank.ask(integration.websocket_save_config, config=deepcopy(stale))
    assert set(tank.hold["items"]) == {RP, HEAT}
    gone = deepcopy(stale)
    gone.pop("leakResponse")
    tank.ask(integration.websocket_save_config, config=gone)
    assert tank.hold and tank.settings["leakResponse"]["enabled"], "a page that has never heard of it"
    run(integration._async_save_config(tank.hass, tank.entry, deepcopy(stale)))
    integration._persist_entry_config(tank.hass, tank.entry, deepcopy(stale))
    assert tank.hold


def test_a_page_cannot_make_up_a_hold():
    tank = Tank().start()
    tank.save(lambda config: config["leakResponse"].update(
        hold={"since": "2026-01-01T00:00:00+00:00", "items": {LIGHT: {"id": "light"}}}))
    assert tank.hold is None


def test_an_old_task_cannot_turn_the_setting_back():
    tank = Tank(enabled=False).start()
    stale = deepcopy(tank.settings)
    tank.save(lambda config: config["leakResponse"].update(enabled=True))
    run(integration._async_save_config(tank.hass, tank.entry, stale))
    assert tank.settings["leakResponse"]["enabled"] is True


def test_a_restart_keeps_everything_off():
    tank = _held().restart(**{OWN: "unavailable"})
    tank.set(OWN, "on")
    tank.later(10)
    assert not tank.told(), "the same leak, not a new one"
    tank.later(0)
    for _ in range(3):
        tank.timers_fire()
    assert tank.hold and not tank.orders("turn_on")
    tank.mode("maintenance")
    tank.mode("running")
    assert tank.states(RP, HEAT) == ["off", "off"]


def test_a_plug_found_on_after_a_restart_goes_off_again():
    tank = _held().restart(**{RP: "on"})
    tank.later(0)
    assert tank.state(RP) == "off"


def test_a_plug_switched_on_by_hand_is_left_on_over_a_restart():
    tank = _held()
    tank.set(HEAT, "on", user="owner")
    tank.restart()
    tank.later(0)
    tank.later(10)
    assert tank.states(RP, HEAT) == ["off", "on"], "the floor was wet all along: no second leak"
    assert not tank.told()
    tank.set(OWN, "off")
    tank.wet()
    assert tank.states(RP, HEAT) == ["off", "off"], "and this is one"


def test_a_mode_pressed_before_a_slow_plug_is_off_does_not_switch_it_on():
    tank = Tank(ticked=("rp",)).start()
    tank.settings["modePreviews"]["maintenance"] = {"rp": "on", "light": "on"}
    tank.wet()
    tank._put(RP, FakeState("on"))  # its order is on the way, and it still reads on
    tank.mode("maintenance")
    assert not tank.orders("turn_on", RP) and tank.orders("turn_on", LIGHT)
    assert tank.settings["mode"]["returnPlan"]["rp"] == "on", "on is how the owner runs it"
    tank.set(RP, "off")
    tank.mode("running")
    assert tank.state(RP) == "off"


def test_equipment_renamed_unticked_or_removed_while_held_stays_off():
    tank = _held()
    tank.save(lambda config: config["equipment"]["rp"].update(label="Main pump"))
    tank.save(lambda config: config["leakResponse"]["equipment"].pop("rp"))
    tank.save(lambda config: config["equipment"].pop("rp"))
    tank.save(lambda config: config["leakResponse"].update(enabled=False))
    assert integration._leak_keeps_off(tank.hass, RP)
    row = next(row for row in tank.status()["hold"]["items"] if row["entityId"] == RP)
    assert row["label"] == "Return pump" and row["state"] == "off"


def test_what_is_ticked_or_armed_while_a_leak_stands_goes_off_at_once():
    tank = Tank(ticked=("rp", "heat"), equipment=_equipment(heat={"armed": False})).start()
    tank.wet()
    assert tank.states(HEAT, LIGHT) == ["on", "on"]
    tank.save(lambda config: config["equipment"]["heat"].update(armed=True))
    tank.save(lambda config: config["leakResponse"]["equipment"].update(light="Light"))
    assert tank.states(HEAT, LIGHT) == ["off", "off"]
    assert any("Heater joins what the leak holds off" in line for line in tank.log())


def test_a_backup_leaves_the_hold_out_and_cannot_lift_it():
    tank = _held()
    blob = tank.ask(integration.websocket_config_export).results[0].payload
    assert blob["config"]["leakResponse"]["hold"] is None
    assert blob["config"]["leakResponse"]["equipment"]
    connection = tank.ask(integration.websocket_config_import, payload=blob)
    assert not connection.errors, connection.errors
    assert tank.hold
    blob["config"].pop("leakResponse")
    tank.ask(integration.websocket_config_import, payload=blob)
    assert tank.settings["leakResponse"]["enabled"], "an older backup says nothing about it"


def test_a_leak_part_way_through_a_mode_change_wins():
    tank = Tank(ticked=("rp", "light"), states={RP: "off", LIGHT: "off", HEAT: "off"}).start()
    tank.settings["modePreviews"]["maintenance"] = {"heat": "on", "rp": "on", "light": "on"}
    real = tank.hass.services.async_call

    async def call(domain, service, data=None, **kwargs):
        await real(domain, service, data, **kwargs)
        if service == "turn_on" and HEAT in data.values():
            tank._put(OWN, "on")
            await integration._async_leak_act(
                tank.hass, tank.entry, leak_response.sensors(integration._config_from_entry(tank.entry)))
    tank.hass.services.async_call = call
    tank.mode("maintenance")
    assert tank.states(HEAT, RP, LIGHT) == ["on", "off", "off"]
    assert tank.hold


# --- clearing --------------------------------------------------------------------------------

def test_a_leak_cannot_be_cleared_while_wet_or_while_its_sensor_is_silent():
    tank = _held(sensors=("own", "water"))
    for entity, value, code in ((OWN, "on", "hazard_active"), (OWN, "unavailable", "hazard_unavailable")):
        tank.set(entity, value)
        assert tank.ask(integration.websocket_leak_clear).error_codes == [code]
        assert tank.status()["hold"]["cannotClear"]
    tank.set(OWN, "off")
    tank.set(WATER, "on")
    assert tank.ask(integration.websocket_leak_clear).error_codes == ["hazard_active"]
    tank.set(WATER, "unavailable")
    tank.clear()
    assert tank.hold is None
    assert tank.ask(integration.websocket_leak_clear).error_codes == ["no_leak"]


def test_a_broken_sensor_that_was_taken_off_does_not_keep_the_leak_for_ever():
    tank = _held()
    tank.set(OWN, "unavailable")
    tank.save(lambda config: config["sensors"]["leak"].update(enabled=False))
    tank.clear()
    assert tank.hold is None


def test_clearing_says_what_comes_back_and_what_is_left():
    def feed(tank):
        tank.settings["modePreviews"]["feed"] = {"rp": "off"}
        tank.mode("feed")
    tank = _held(before=feed, states={LIGHT: "off"})
    tank.set(OWN, "off")
    tank.clear()
    said = next(line for line in tank.log() if line.startswith("The leak is cleared."))
    assert "Return pump comes back on when Feed mode ends." in said
    assert "Switch Heater and Top-off on yourself" in said and "Light" not in said, said
    assert not tank.orders("turn_on")


# --- trying it ----------------------------------------------------------------------------------

def test_try_it_says_what_would_go_off_and_why_not_and_switches_nothing():
    equipment = _equipment(heat={"armed": False}, light={"switch_entity_id": "switch.nowhere"},
                           fan={"type": "fan", "armed": True, "label": "Fan", "switch_entity_id": "switch.fan"},
                           bare={"type": "fan", "armed": True, "label": "Bare", "switch_entity_id": ""})
    tank = Tank(ticked=("rp", "heat", "ato", "light", "fan", "bare", "sold"), equipment=equipment,
                states={ATO: "off", "switch.fan": "unavailable"}).start()
    calls = len(tank.hass.services.calls)
    status = tank.status()
    assert {row["id"]: row["would"] for row in status["rows"]} == {
        "rp": "switch_off", "heat": "not_armed", "ato": "already_off", "light": "missing",
        "fan": "unavailable", "bare": "no_switch", "sold": "gone"}
    assert len(tank.hass.services.calls) == calls and tank.hold is None


# --- a water change, the mixing station, dosing ---------------------------------------------------

def _changing(sensors=("own", "water"), ticked=("heat",), **awc):
    tank = Tank(ticked=ticked, sensors=sensors, states={"switch.fill": "off", "switch.drain": "on"},
                automaticWaterChange={
                    "enabled": True, "pumps": {"drain": {"switchEntity": "switch.drain", "mlPerS": 20},
                                               "fill": {"switchEntity": "switch.fill", "mlPerS": 20}},
                    **awc})
    now = datetime.now(timezone.utc)
    tank.settings["automaticWaterChange"]["state"].update(
        status="draining", method="batch_sequential", targetLitres=2.0, legStartedAt=now.isoformat(),
        legEndsAt=(now + timedelta(seconds=90)).isoformat())
    return tank.start()


def _awc_state(tank):
    return tank.settings["automaticWaterChange"]["state"]


def test_the_own_sensor_stops_a_water_change_and_leaves_an_unticked_return_pump_running():
    tank = _changing()
    tank.wet(OWN)
    assert _awc_state(tank)["status"] == "fault" and tank.state("switch.drain") == "off"
    assert tank.states(HEAT, RP) == ["off", "on"]
    assert "The water change was stopped." in tank.told()[0]
    tank.set(OWN, "off")
    tank.clear()
    assert _awc_state(tank)["status"] == "idle" and tank.hold is None


def test_the_water_change_sensor_stops_the_return_pump_with_it_as_before():
    tank = _changing()
    tank.wet(WATER)
    assert _awc_state(tank)["leakStop"] and tank.state(RP) == "off"
    assert RP not in tank.hold["items"]


def test_clearing_on_the_water_change_page_clears_the_same_leak():
    tank = _changing()
    tank.wet(WATER)
    assert tank.ask(integration.websocket_awc_acknowledge).error_codes == ["hazard_active"]
    assert tank.hold
    tank.set(WATER, "off")
    tank.set(OWN, "on")
    assert tank.ask(integration.websocket_awc_acknowledge).error_codes == ["hazard_active"]
    tank.set(OWN, "off")
    assert not tank.ask(integration.websocket_awc_acknowledge).errors
    assert tank.hold is None and _awc_state(tank)["status"] == "idle"
    assert any("Return pump is still off after the leak" in line for line in tank.log())


def test_no_water_change_starts_while_a_leak_holds():
    tank = _held(sensors=("own", "water"), automaticWaterChange={
        "enabled": True, "pumps": {"drain": {"switchEntity": "switch.drain", "mlPerS": 20},
                                   "fill": {"switchEntity": "switch.fill", "mlPerS": 20}}},
                 states={"switch.fill": "off", "switch.drain": "off"})
    tank.set(OWN, "off")
    started, reasons = run(integration._async_awc_start(tank.hass, tank.entry, 1.0, None, True, None))[:2]
    assert not started and "leak_hold" in str(reasons), reasons
    assert not tank.orders("turn_on")


def _mixing(**over):
    tank = Tank(ticked=(), leak={"stopMixing": True}, states={
        "switch.booster": "on", "switch.mix_a": "on", "switch.mix_b": "on", "switch.mix_heat": "off"},
        mixingStation={
            "enabled": True, "layout": "dual",
            "vessels": {"rodi": {"volumeLitres": 50, "estimatedLitres": 20},
                        "mix": {"volumeLitres": 50, "estimatedLitres": 40}},
            "switches": {"rodiBooster": {"switchEntity": "switch.booster"},
                         "mixPumpA": {"switchEntity": "switch.mix_a"},
                         "mixPumpB": {"switchEntity": "switch.mix_b"},
                         "heater": {"switchEntity": "switch.mix_heat"}},
            "rodi": {"rateLph": 0, "fillCapMin": 240, "draw": {
                "active": True, "litres": 0, "destination": "store",
                "startedAt": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
                "endsAt": (datetime.now(timezone.utc) + timedelta(minutes=50)).isoformat()}},
            "batch": {"state": "salting", "litres": 40,
                      "startedAt": datetime.now(timezone.utc).isoformat(),
                      "stageAt": datetime.now(timezone.utc).isoformat()}, **over})
    return tank.start()


_PLUGS = ("switch.booster", "switch.mix_a", "switch.mix_b", "switch.mix_heat")


def test_the_mixing_station_stops_keeps_its_place_and_carries_on_when_cleared():
    tank = _mixing()
    tank.wet()
    assert tank.states(*_PLUGS) == ["off"] * 4
    station = tank.settings["mixingStation"]
    assert station["batch"]["state"] == "salting", "the mix itself is not thrown away"
    assert not station["rodi"]["draw"]["active"]
    assert station["vessels"]["rodi"]["estimatedLitres"] == 20, "nobody knows how much arrived"
    assert "The mixing station is stopped." in tank.told()[0]
    for _ in range(3):
        tank.timers_fire()
        tank.later(30)
    assert not tank.orders("turn_on")
    draw = tank.ask(integration.websocket_mixing_rodi_draw, litres=0, destination="store").results[0].payload
    assert draw["success"] is False and "leak" in draw["reasons"][0]
    tank.set(OWN, "off")
    tank.clear()
    assert tank.states("switch.mix_a", "switch.mix_b", "switch.booster") == ["on", "on", "off"]
    assert any("the mix carries on" in line for line in tank.log())


def test_a_restart_during_a_leak_leaves_the_mixing_station_off():
    tank = _mixing()
    tank.wet()
    tank.restart()
    run(integration._async_mixing_recover_orphaned(tank.hass, tank.entry))
    tank.settle()
    assert tank.states(*_PLUGS) == ["off"] * 4 and not tank.orders("turn_on")


def test_the_mixing_station_runs_on_if_it_was_not_ticked():
    tank = _mixing()
    tank.save(lambda config: config["leakResponse"].update(stopMixing=False))
    tank.wet()
    assert tank.state("switch.mix_a") == "on"


def _dosing(**over):
    channels = {
        "alk": {"name": "Alk", "chemical": "alk", "enabled": True,
                "driver": {"type": "openreef_esphome_stepper", "entities": {
                    "enabledSwitch": "switch.alk_enable", "haSuspendSwitch": "switch.alk_suspend"}},
                "guards": {"suspendDuringAwc": False},
                "schedule": {"enabled": True, "mlPerDay": 30}, "calibration": {"stepsPerMl": 9000}},
        "cal": {"name": "Cal", "chemical": "ca", "enabled": True,
                "driver": {"type": "ha_switch_timed", "entities": {"powerSwitch": "switch.cal"}},
                "schedule": {"enabled": True, "mlPerDay": 30}, "calibration": {"mlPerS": 1},
                "state": {"haRunStartedAt": datetime.now(timezone.utc).isoformat(),
                          "haRunEndsAt": (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat(),
                          "haRunTargetMl": 5}},
    }
    return Tank(ticked=(), leak={"stopDosing": True}, dosing={"enabled": True, "channels": channels},
                states={"switch.alk_enable": "on", "switch.alk_suspend": "off", "switch.cal": "on"}, **over).start()


def test_dosing_stops_the_way_it_stops_itself_and_stays_stopped():
    tank = _dosing()
    tank.wet()
    assert tank.states("switch.alk_suspend", "switch.cal") == ["on", "off"]
    channels = integration._config_from_entry(tank.entry)["dosing"]["channels"]
    assert not channels["cal"]["state"]["haRunEndsAt"], "the dose it cut short is settled"
    assert integration._dosing_desired_switches(
        channels["alk"], None, integration._config_from_entry(tank.entry))["enabledSwitch"] is False
    run(integration._async_dosing_awc_suspend(
        tank.hass, integration._config_from_entry(tank.entry), False, None))
    run(integration._async_dosing_reconcile_suspend(tank.hass, tank.entry, "alk"))
    assert tank.state("switch.alk_suspend") == "on", "the end of a water change doesn't let it go"
    dose = run(integration._async_dosing_ha_run(
        tank.hass, tank.entry, integration._config_from_entry(tank.entry), "cal", channels["cal"], 2.0))
    assert not dose.started and tank.state("switch.cal") == "off"
    assert "Dosing is stopped." in tank.told()[0]
    tank.set(OWN, "off")
    tank.clear()
    assert tank.states("switch.alk_suspend", "switch.cal") == ["off", "off"]


def test_a_dosing_pump_that_does_not_stop_is_named_and_tried_again():
    tank = _dosing()
    tank.hass.services.fail_on |= {("switch", "turn_on", "switch.alk_suspend"),
                                   ("switch", "turn_off", "switch.alk_enable")}
    tank.wet()
    assert "Dosing has not confirmed that it stopped: Alk." in tank.told()[0]
    assert tank.status()["hold"]["dosingRunning"] == ["Alk"]
    tank.hass.services.fail_on.clear()
    assert tank.later(30)
    assert tank.state("switch.alk_suspend") == "on"


def test_dosing_carries_on_if_it_was_not_ticked():
    tank = _dosing()
    tank.save(lambda config: config["leakResponse"].update(stopDosing=False))
    tank.wet()
    assert tank.state("switch.alk_suspend") == "off"


def test_something_going_wrong_part_way_is_tried_again():
    tank = Tank().start()
    real = integration._async_leak_switch_off

    async def breaks(*_args):
        raise RuntimeError("boom")
    integration._async_leak_switch_off = breaks
    try:
        tank.wet()
    finally:
        integration._async_leak_switch_off = real
    assert tank.hold, "on record before the first order"
    assert not tank.told()
    tank.later(30)
    tank.later(10)
    assert tank.state(RP) == "off" and len(tank.told()) == 1


# --- tiny standalone runner --------------------------------------------------

def _main() -> int:
    tests = sorted((name, obj) for name, obj in globals().items() if name.startswith("test_") and callable(obj))
    failed = []
    for name, fn in tests:
        try:
            fn()
            print(f"  PASS  {name}")
        except Exception as exc:  # noqa: BLE001
            failed.append(name)
            line = exc.__traceback__
            while line.tb_next:
                line = line.tb_next
            print(f"  FAIL  {name}: {type(exc).__name__}: {exc} ({os.path.basename(line.tb_frame.f_code.co_filename)}:{line.tb_lineno})")
    print(f"\n{len(tests) - len(failed)}/{len(tests)} passed", "" if not failed else f"— FAILED: {', '.join(failed)}")
    return 1 if failed else 0


# --- found by an independent review ---------------------------------------------------

def _said_on_clearing(tank):
    before = len(tank.log())
    tank.clear()
    return " ".join(tank.log()[:len(tank.log()) - before])


def test_a_mode_started_during_a_leak_does_not_take_the_leak_for_the_tanks_own_state():
    for mode in ("maintenance", "feed"):
        tank = Tank().start()
        tank.settings["modePreviews"][mode] = {"rp": "off", "heat": "off"}
        tank.wet()
        tank.mode(mode)
        tank.set(OWN, "off")
        tank.clear()
        for entity in (RP, HEAT):
            tank.set(entity, "on", user="owner")
        tank.mode("running")
        assert tank.states(RP, HEAT) == ["on", "on"], mode


def test_clearing_never_sends_the_owner_to_switch_on_something_with_a_run_of_its_own():
    tank = _mixing()
    booster = "switch.booster"
    tank.wet()
    tank.set(OWN, "off")
    row = next(row for row in tank.status()["hold"]["items"] if row["entityId"] == booster)
    assert not row["yours"]
    assert "RODI booster" not in _said_on_clearing(tank)

    tank = _changing()

    def card(config):
        config["equipment"]["dp"] = {"type": "other", "armed": True, "label": "Drain pump", "switch_entity_id": "switch.drain"}
        config["leakResponse"]["equipment"]["dp"] = "Drain pump"
    tank.save(card)
    tank.wet()
    tank.set(OWN, "off")
    assert "Drain pump" not in _said_on_clearing(tank)


def test_a_return_pump_the_water_change_stopped_first_is_still_the_owners_to_switch_on():
    tank = _changing()
    tank.save(lambda config: config["leakResponse"]["equipment"].update(rp="Return pump"))
    tank.set(WATER, "on")
    run(integration._async_schedule_awc(tank.hass, tank.entry))
    tank.timers_fire()
    assert tank.state(RP) == "off" and tank.hold is None, "the water change did not wait"
    tank.later(10)
    assert "Switched off: " in tank.told()[-1] and "Off already: Return pump" not in tank.told()[-1], tank.told()
    tank.set(WATER, "off")
    said = _said_on_clearing(tank)
    assert "Return pump" in said and "yourself" in said, said


def test_an_automation_that_keeps_switching_a_plug_on_counts_as_the_owner():
    tank = Tank(ticked=("rp",)).start()
    tank.wet()
    rounds = 0
    while not tank.hold["items"][RP]["byHand"] and rounds < 30:
        tank.set(RP, "on")
        tank.later(0)
        rounds += 1
        if rounds == 5:
            tank.hold["items"][RP]["firstOffAt"] = (datetime.now(timezone.utc) - timedelta(seconds=11)).isoformat()
    assert rounds == 6, rounds
    assert tank.state(RP) == "on"
    assert sum("came on again" in line for line in tank.log()) == 1, "the log is not filled with it"


def test_a_sensor_that_gets_wet_while_the_leak_is_being_cleared_keeps_the_hold():
    tank = _changing()
    tank.wet()
    tank.set(OWN, "off")
    stop = integration._async_awc_stop_pumps

    async def slow(*args):
        tank.hass.states.set(OWN, "on")
        return await stop(*args)
    integration._async_awc_stop_pumps = slow
    try:
        connection = tank.ask(integration.websocket_leak_clear)
    finally:
        integration._async_awc_stop_pumps = stop
    assert [error.code for error in connection.errors] == ["hazard_active"], connection.errors
    assert tank.hold and tank.state(HEAT) == "off"


def test_a_floor_wet_again_after_a_restart_takes_back_what_was_switched_on_by_hand():
    tank = Tank().start()
    tank.wet()
    tank.set(OWN, "off")
    tank.set(RP, "on", user="owner")
    tank.restart(**{OWN: "on"})
    assert tank.later(10) and tank.state(RP) == "off"
    tank.restart()
    tank.later(10)
    assert not tank.told(), "the same leak is not news after every restart"


def test_a_skimmer_that_follows_the_return_pump_follows_it_here_too():
    def tank(**interlocks):
        made = Tank(ticked=("rp",), states={"switch.skimmer": "on"}, interlocks=interlocks, equipment=_equipment(
            sk={"type": "skimmer", "armed": True, "label": "Skimmer", "switch_entity_id": "switch.skimmer"})).start()
        named = [row["label"] for row in made.status()["rows"]]
        made.wet()
        return made.state("switch.skimmer"), named
    assert tank(skimmerAutoOffWhenReturnPumpOff=True) == ("off", ["Return pump", "Skimmer"])
    assert tank(skimmerAutoOffWhenReturnPumpOff=False) == ("on", ["Return pump"])


def test_what_comes_back_is_said_as_it_will_happen():
    # An ATO its Max off limit had already handed back to the schedule.
    tank = Tank(ticked=("ato",), interlocks={"atoDutyCycleEnabled": True},
                mode={"active": "maintenance", "returnPlan": {"ato": "on"},
                      "maxOffTimers": {"ato": {"fireAt": "2026-01-01T00:00:00+00:00", "onSchedule": True}}}).start()
    tank.wet()
    row = tank.status()["hold"]["items"][0]
    assert row["comesBack"] == "at its next schedule window", row

    # A mixing pump that is on an equipment card as well, and one standing in too little water.
    tank = _mixing()

    def card(config):
        config["equipment"]["mp"] = {"type": "flow_pump", "armed": True, "label": "Mix pump", "switch_entity_id": "switch.mix_a"}
        config["leakResponse"]["equipment"]["mp"] = "Mix pump"
    tank.save(card)
    tank.wet()
    tank.set(OWN, "off")
    row = next(row for row in tank.status()["hold"]["items"] if row["entityId"] == "switch.mix_a")
    assert row["comesBack"].startswith("straight away") and not row["yours"], row
    tank.settings["mixingStation"]["vessels"]["mix"].update(lowestLitres=10, estimatedLitres=4)
    row = next(row for row in tank.status()["hold"]["items"] if row["entityId"] == "switch.mix_a")
    assert row["comesBack"].startswith("once the vessel is above"), row
    tank.clear()
    assert tank.state("switch.mix_a") == "off"

    tank = _dosing()
    tank.wet()
    tank.set(OWN, "off")
    assert tank.status()["hold"]["resumes"] == ["Dosing follows its own schedule again."]
    assert "Dosing follows its own schedule again." in _said_on_clearing(tank)


def test_a_dosing_pump_is_not_primed_or_calibrated_during_a_leak():
    for handler, extra in ((integration.websocket_dosing_prime, {}), (integration.websocket_dosing_calibrate_start, {})):
        tank = _dosing()
        tank.wet()
        before = len(tank.hass.services.calls)
        connection = tank.ask(handler, channel_id=next(iter(tank.settings["dosing"]["channels"])), **extra)
        assert [error.code for error in connection.errors] == ["leak_hold"], connection.errors
        assert not [call for call in tank.hass.services.calls[before:] if call.domain == "button"]


if __name__ == "__main__":
    raise SystemExit(_main())
