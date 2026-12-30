"""A small screen's key: what it can see, what it can save, and that it switches nothing.

Run standalone:  python3 tests/test_small_screens.py
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import types
from copy import deepcopy
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _fake_ha import FakeConnection, FakeState, install_interval_scheduler, install_scheduler  # noqa: E402
from test_mixing import _stored_batch, integration, run  # noqa: E402
from test_take_back import CONF_SETTINGS, TASK, Tank  # noqa: E402

screens = integration.small_screens
DISK: dict[str, str] = {}
BROKEN_DISK: list[bool] = []
SLOW_DISK: list[bool] = []
WRITES: list[float] = []


class Store:
    """Home Assistant's store: JSON on a disk that outlives the integration."""

    def __init__(self, hass, version, key, private=False, *, atomic_writes=False):
        assert private and atomic_writes
        self.key = key

    async def async_load(self):
        return json.loads(DISK[self.key]) if self.key in DISK else None

    async def async_save(self, data):
        text = json.dumps(data)
        if SLOW_DISK:  # each write is quicker than the last, so an earlier one can land on top
            WRITES.append(0)
            await asyncio.sleep(0.02 / len(WRITES))
        if not BROKEN_DISK:  # the real one only logs it
            DISK[self.key] = text

    async def async_remove(self):
        DISK.pop(self.key, None)


sys.modules["homeassistant.helpers.storage"] = types.SimpleNamespace(Store=Store)
screens.WRONG_KEY_SECONDS = 0

BATCH_ONLY = {"activity": [], "mixingStation": {
    "enabled": True, "integrations": {"awcGuard": "warn"}, "batch": {"state": "storing"},
    "vessels": {"mix": {"volumeLitres": 60, "contents": "salt"}}}}
NOW = datetime.now(timezone.utc)
SENSORS = {
    "temp": {"enabled": True, "entity_id": "sensor.secret_probe", "min": 24, "max": 27, "unit": "°C", "label": "Tank temperature"},
    "ph": {"enabled": True, "entity_id": "sensor.secret_ph", "min": 7.8, "max": 8.5, "label": "pH"},
    "leak": {"enabled": True, "entity_id": "binary_sensor.secret_leak", "kind": "binary", "label": "Leak"},
}


def ago(**kw):
    return (datetime.now(timezone.utc) - timedelta(**kw)).isoformat()


class Reef(Tank):
    """A tank with everything a careless save could set off, and one screen."""

    def __init__(self, name="Desk clock", **kw):
        DISK.clear()
        super().__init__(**kw)
        self.intervals, self.timers = install_interval_scheduler(integration), install_scheduler(integration)
        config = deepcopy(self.settings)
        for sensor_id, sensor in SENSORS.items():
            config["sensors"][sensor_id].update(sensor)
        config["equipment"]["ato"] = {"label": "Top-off", "type": "ato", "switch_entity_id": "switch.secret_ato", "armed": True}
        config["maintenance"]["tasks"][TASK]["enabled"] = True
        config["alertEscalation"].update(enabled=True, sirenEntityId="switch.secret_siren", lightEntityId="light.secret_lamp")
        self.set(config)
        for entity, value in (("sensor.secret_probe", "25.52"), ("sensor.secret_ph", "8.1"), ("binary_sensor.secret_leak", "off"),
                              ("switch.secret_ato", "on"), ("switch.secret_siren", "off"), ("light.secret_lamp", "off")):
            self.state(entity, value)
        self.hass.data.setdefault("openreef", {})[self.entry.entry_id] = self.entry
        run(screens.async_start(self.hass))
        self.screen, self.key = self.add(name)

    def set(self, config):
        self.entry.options = {CONF_SETTINGS: integration._normalise_core_config(config)}

    def change(self, func):
        config = deepcopy(self.settings)
        func(config)
        self.set(config)

    def state(self, entity, value, **age):
        self.hass.states.set(entity, FakeState(value, last_changed=datetime.now(timezone.utc) - timedelta(**age)))

    @property
    def keys(self):
        return self.hass.data["openreef"][screens.KEY]

    def add(self, name):
        return run(self.keys.async_create(name))

    def ask(self, name, body=None, *, key=None, method=None, raw=None):
        given = json.dumps(body or {}).encode() if raw is None else raw
        sent = [given, b""]

        async def read(_most):
            return sent.pop(0)

        return run(screens.async_answer(
            self.hass, integration.SCREEN_ACTIONS, method or ("GET" if name == "look" else "POST"), name,
            self.key if key is None else key, read, "192.0.2.7"))

    def ok(self, name, body=None, **kw):
        status, answer = self.ask(name, body, **kw)
        assert status == 200, (status, answer)
        return answer

    def refused(self, code, name, body=None, **kw):
        before = deepcopy(self.settings)
        status, answer = self.ask(name, body, **kw)
        assert status >= 400 and answer["error"] == code, (status, answer)
        assert set(answer) == {"error", "message"} and self.settings == before
        assert len(answer["message"]) <= 110 and answer["message"].endswith("."), answer["message"]
        return answer["message"]

    def job(self, request="request-1", job=TASK, **body):
        return self.ok("job", {"request": request, "job": job, **body})

    def test(self, request="request-t", test="alkalinity", value=8.2, unit="dKH", **body):
        return self.ok("test", {"request": request, "test": test, "value": value, "unit": unit, **body})

    @property
    def results(self):
        return self.settings["manualReadings"]


def only_notifications(reef):
    return [c for c in reef.hass.services.calls if c.domain not in ("persistent_notification", "notify")]


# --- the key ------------------------------------------------------------------

def test_the_key_is_long_shown_once_and_kept_only_as_a_hash():
    reef = Reef()
    assert reef.key.startswith("openreef_") and len(reef.key) >= 50
    assert reef.key not in DISK[screens.STORE_KEY] and "hash" in DISK[screens.STORE_KEY]
    assert set(reef.screen) == {"id", "name", "madeAt", "usedAt"}
    assert set(reef.keys.listed()[0]) == {"id", "name", "madeAt", "usedAt"}


def test_no_key_or_hash_in_the_config_an_answer_or_a_log_line():
    reef = Reef()
    lines = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(logging.Formatter().format(record))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.DEBUG)
    try:
        answers = [reef.ok("look"), reef.job(), reef.test(), reef.ask("look", key=reef.key + "x"),
                   reef.ask("nonsense"), reef.ask("job", raw=b"{")]
    finally:
        logging.getLogger().removeHandler(handler)
    digest = json.loads(DISK[screens.STORE_KEY])["keys"][0]["hash"]
    seen = repr((answers, reef.entry.options, reef.hass.bus.events, lines, [vars(c) for c in reef.hass.services.calls]))
    assert reef.key not in seen and digest not in seen
    lines = [line for line in lines if "selector" not in line]
    assert len(lines) == 1, lines


def test_every_key_is_compared_in_constant_time():
    reef = Reef()
    reef.add("Second")
    compared = []
    real = screens.hmac.compare_digest
    screens.hmac = types.SimpleNamespace(compare_digest=lambda a, b: compared.append(1) or real(a, b))
    try:
        reef.ok("look")
        assert len(compared) == 2
    finally:
        import hmac
        screens.hmac = hmac


def test_missing_wrong_and_removed_keys_get_the_same_answer_and_wait():
    reef = Reef()
    other, gone = reef.add("Old tablet")
    run(reef.keys.async_remove(other["id"]))
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    real, screens.WRONG_KEY_SECONDS = screens.asyncio.sleep, 1.0
    screens.asyncio.sleep = sleep
    try:
        answers = [reef.ask(name, key=key) for key in ("", "openreef_guess", gone, "\udcff") for name in ("look", "job", "nonsense")]
        assert waits == [1.0] * 12
        reef.ok("look")
        assert len(waits) == 12, "a good key never waits"
    finally:
        screens.asyncio.sleep, screens.WRONG_KEY_SECONDS = real, 0
    assert all(a == answers[0] for a in answers) and answers[0][0] == 401
    assert not reef.hass.services.calls, "nothing reaches the owner's notifications"


def test_removed_stops_at_once_and_stays_removed_after_a_restart():
    reef = Reef()
    conn = FakeConnection()
    run(integration.websocket_small_screens_remove(reef.hass, conn, {"id": 1, "screenId": reef.screen["id"]}))
    assert conn.results and reef.ask("look")[0] == 401
    assert json.loads(DISK[screens.STORE_KEY]) == {"keys": []}
    run(screens.async_stop(reef.hass))
    run(screens.async_start(reef.hass))
    assert reef.ask("look")[0] == 401


def test_a_key_removed_while_its_request_waits_for_the_locks_saves_nothing():
    reef = Reef()

    async def race():
        async with integration._awc_lock(reef.hass):
            sent = [json.dumps({"request": "request-1", "job": TASK}).encode(), b""]

            async def read(_most):
                return sent.pop(0)
            waiting = asyncio.ensure_future(screens.async_answer(
                reef.hass, integration.SCREEN_ACTIONS, "POST", "job", reef.key, read, None))
            await asyncio.sleep(0.01)
            await reef.keys.async_remove(reef.screen["id"])
        return await waiting

    assert run(race())[0] == 401 and reef.jobs == []


def test_the_owner_is_told_when_a_removal_could_not_be_written_down():
    reef = Reef()
    BROKEN_DISK.append(True)
    try:
        run(reef.keys.async_remove(reef.screen["id"]))
    except screens.Refused as refusal:
        assert refusal.code == "not_written"
    else:
        raise AssertionError("said nothing")
    finally:
        BROKEN_DISK.clear()
    assert reef.ask("look")[0] == 401


def test_changes_made_at_the_same_moment_are_all_written_down():
    """Home Assistant's store only queues writes made through the same Store."""
    async def both(first, second):
        return await asyncio.gather(first, second)

    for remove_first in (True, False):
        reef = Reef()
        both_ways = [reef.keys.async_remove(reef.screen["id"]), reef.keys.async_create("Second")]
        SLOW_DISK.append(True)
        try:
            run(both(*(both_ways if remove_first else both_ways[::-1])))
        finally:
            SLOW_DISK.clear(), WRITES.clear()
        assert [row["name"] for row in json.loads(DISK[screens.STORE_KEY])["keys"]] == ["Second"]


def test_at_most_eight_with_names_that_tell_them_apart():
    reef = Reef()
    for index in range(7):
        reef.add(f"Screen {index}")
    for name, code in (("One more", "too_many"), (" desk  CLOCK ", "name_taken"), ("", "bad_name"), ("x" * 41, "bad_name"), ("a\x00b", "bad_name")):
        try:
            reef.add(name)
        except screens.Refused as refusal:
            assert refusal.code == code, (name, refusal.code)
        else:
            raise AssertionError(name)


def test_last_used_is_kept_without_a_look_writing_anything():
    reef = Reef()
    disk = dict(DISK)
    reef.ok("look")
    assert reef.keys.listed()[0]["usedAt"] and DISK == disk
    run(screens.async_stop(reef.hass))
    assert json.loads(DISK[screens.STORE_KEY])["keys"][0]["usedAt"]


def test_an_owner_with_no_key_gets_no_file():
    reef = Reef()
    DISK.clear()
    reef.hass.data["openreef"].pop(screens.KEY)
    run(screens.async_start(reef.hass))
    assert reef.ask("look", key="guess")[0] == 401
    run(screens.async_stop(reef.hass))
    assert DISK == {}


def test_deleting_the_integration_deletes_the_keys():
    reef = Reef()
    reef.ok("look")
    run(integration.async_remove_entry(reef.hass, reef.entry))
    assert DISK == {} and reef.ask("look")[0] == 503


def test_not_loaded_is_a_plain_not_ready_whatever_the_key():
    reef = Reef()
    reef.hass.data["openreef"]["unloading"] = True
    assert reef.ask("look") == reef.ask("job", key="guess") == (503, {"error": "not_ready", "message": "OpenReef isn't ready yet."})
    reef.hass.data["openreef"].pop("unloading")
    run(screens.async_stop(reef.hass))
    assert reef.ask("look")[0] == 503


# --- look -----------------------------------------------------------------------

def test_look_has_everything_and_nothing_private():
    reef = Reef()

    def private(config):
        config["maintenance"]["tasks"][TASK]["notes"] = "secret how-to"
        config["manualReadings"]["nitrate"] = [{"id": "n", "timestamp": ago(days=1), "value": 5, "unit": "ppm", "notes": "secret note", "source": "secret kit"}]
        config["mode"].update(active="feed", startedAt=ago(minutes=5), expiresAt=ago(minutes=-10), autoReturn=True)
        config["cameras"] = {"main": {"entity_id": "camera.secret"}}
    reef.change(private)
    look = reef.ok("look")
    assert set(look) == {"shape", "openreef", "now", "health", "mode", "alerts", "readings", "jobs", "tests"}
    assert look["shape"] == 1 and look["openreef"] == integration.INTEGRATION_VERSION
    assert set(look["health"]) == {"score", "status", "topReason", "workedOutAt"}
    assert look["mode"]["name"] and look["mode"]["startedAt"] and look["mode"]["endsAt"] > look["now"]
    assert [t["id"] for t in look["tests"]] == ["alkalinity", "calcium", "magnesium", "nitrate", "phosphate", "salinity", "ph", "temp"]
    assert next(t for t in look["tests"] if t["id"] == "nitrate")["last"]["value"] == 5
    said = json.dumps(look)
    for private_word in ("secret", "switch.", "sensor.", "camera", "light.", "192.0.2"):
        assert private_word not in said, private_word


def test_readings_are_openreefs_own_numbers():
    reef = Reef()
    reef.state("sensor.secret_probe", "27.98", minutes=5)
    reef.state("sensor.secret_ph", "8.104", hours=4)
    rows = {row["id"]: row for row in reef.ok("look")["readings"]}
    assert rows["temp"]["value"] == 28.0 and rows["temp"]["inRange"] is False and rows["temp"]["status"] == "critical"
    assert 295 <= rows["temp"]["ageSeconds"] <= 305 and rows["temp"]["stale"] is False
    assert rows["ph"] == {**rows["ph"], "name": "pH", "value": 8.1, "inRange": True, "stale": True}
    assert rows["leak"]["value"] == "off" and rows["leak"]["inRange"] is True and rows["leak"]["stale"] is False
    reef.state("sensor.secret_ph", "unavailable")
    row = next(r for r in reef.ok("look")["readings"] if r["id"] == "ph")
    assert (row["value"], row["inRange"], row["ageSeconds"], row["stale"], row["status"]) == (None, None, None, None, "unknown")


def test_a_muted_reading_still_says_it_is_out_of_range():
    reef = Reef()
    reef.state("sensor.secret_probe", "29")
    reef.change(lambda c: c["alerts"].setdefault("muteUntil", {}).update(temp=ago(hours=-1)))
    look = reef.ok("look")
    row = next(r for r in look["readings"] if r["id"] == "temp")
    assert row["status"] == "muted" and row["inRange"] is False and look["alerts"] == []


def test_alerts_are_the_ones_openreef_would_send_with_since_from_its_history():
    reef = Reef()
    reef.state("sensor.secret_probe", "29")
    assert reef.ok("look")["alerts"] == [{"title": "Tank temperature outside range", "severity": "critical", "since": None}]
    reef.change(lambda c: integration._sync_alert_state(reef.hass, c))
    at = reef.settings["alerts"]["history"][0]["timestamp"]
    assert reef.ok("look")["alerts"][0]["since"] == integration._screen_time(at)


def test_jobs_say_when_and_which_cannot_be_ticked_here():
    reef = Reef()

    def jobs(config):
        tasks = config["maintenance"]["tasks"]
        tasks.update({"glass": {"label": "Clean glass", "enabled": True, "cadenceDays": 3, "criticalAfterDays": 5},
                      "hidden": {"label": "Hidden", "enabled": False},
                      "brine_hatch_harvest": {"label": "Harvest", "enabled": True},
                      "brine_hand_feed": {"label": "Hand feed", "enabled": True}})
        config["maintenance"]["completions"]["glass"] = [{"id": "g", "timestamp": ago(days=9)}]
        config["maintenance"]["completions"][TASK] = [{"id": "w", "timestamp": ago(hours=2)}]
    reef.change(jobs)
    rows = {row["id"]: row for row in reef.ok("look")["jobs"]}
    assert rows["glass"]["state"] == "overdue" and rows["glass"]["nextDue"] is None and rows["glass"]["takesWater"] is False
    assert rows[TASK]["state"] == "ok" and rows[TASK]["nextDue"] > rows[TASK]["lastDone"] and rows[TASK]["takesWater"] is True
    assert "hidden" not in rows
    for job in ("brine_hatch_harvest", "brine_hand_feed"):
        assert rows[job]["canTick"] is False
        reef.refused("not_from_here", "job", {"request": "request-9", "job": job})
    due = {item["id"] for item in integration._maintenance_due_items(reef.settings)}
    assert due == {job for job, row in rows.items() if row["state"] != "ok"}


def test_looking_saves_sends_and_syncs_nothing_however_often():
    reef = Reef()
    reef.state("sensor.secret_probe", "29")  # an alert the siren is waiting for
    before, disk = deepcopy(reef.entry.options), dict(DISK)
    options = reef.entry.options
    for _ in range(50):
        reef.ok("look")
    assert reef.entry.options is options and options == before and DISK == disk
    assert not reef.hass.services.calls and not reef.hass.bus.events and not reef.hass.tasks
    assert not reef.intervals.intervals and not reef.timers.scheduled


def test_look_reads_the_monitors_copy_and_leaves_it_alone():
    reef = Reef()
    reef.state("sensor.secret_probe", "29")
    config = deepcopy(reef.settings)
    config["alerts"]["muteUntil"] = {"ph": ago(hours=1)}  # run out: working alerts out would drop it
    before = deepcopy(config)
    current = {"score": 81, "status": "warning", "top_reason": "Water change due", "worked_out_at": "2026-06-01T10:00:00+01:00"}
    reef.hass.data["openreef"][integration.health_monitor.KEY] = types.SimpleNamespace(config=lambda: config, current=current)
    look = reef.ok("look")
    assert look["health"] == {"score": 81, "status": "warning", "topReason": "Water change due", "workedOutAt": "2026-06-01T09:00:00+00:00"}
    assert config == before


# --- job, take back, test ---------------------------------------------------------

def test_a_job_is_saved_like_any_other_and_says_which_screen():
    reef = Reef()
    answer = reef.job(water=10, waterUnit="L")
    row = reef.jobs[0]
    assert answer == {"entry": f"screen:{reef.screen['id']}:request-1", "job": TASK, "name": "Water change",
                      "at": integration._screen_time(row["timestamp"]), "litresFromBatch": 10, "repeat": False}
    assert row["id"] == answer["entry"] and "source" not in row and row["volume"] == 10 and reef.litres == 30
    assert any(a["message"] == "Maintenance done: Water change (from Desk clock)" for a in reef.settings["activity"])
    assert [e.data["source"] for e in reef.done_events] == ["screen"]


def test_asking_twice_saves_once():
    reef = Reef()
    first = reef.job(water=10, waterUnit="L")
    assert reef.job(water=10, waterUnit="L") == {**first, "repeat": True}
    assert len(reef.jobs) == 1 and reef.litres == 30 and len(reef.done_events) == 1
    saved = reef.test(at=ago(days=1), kit="Salifert")
    assert reef.test(at=ago(days=1), kit="Salifert") == {**saved, "repeat": True}
    assert len(reef.results["alkalinity"]) == 1
    back = {"entry": first["entry"]}
    assert reef.ok("take-back", back)["litresReturned"] == 10 and reef.ok("take-back", back)["repeat"] is True
    assert reef.litres == 40
    reef.refused("taken_back", "job", {"request": "request-1", "job": TASK})


def test_two_copies_arriving_together_save_once():
    reef = Reef()

    async def both():
        def read():
            sent = [json.dumps({"request": "request-1", "job": TASK}).encode(), b""]

            async def _read(_most):
                await asyncio.sleep(0)
                return sent.pop(0)
            return _read
        return await asyncio.gather(*(screens.async_answer(
            reef.hass, integration.SCREEN_ACTIONS, "POST", "job", reef.key, read(), None) for _ in range(4)))

    assert sorted(a["repeat"] for _s, a in run(both())) == [False, True, True, True]
    assert len(reef.jobs) == 1


def test_a_request_id_belongs_to_one_job_and_one_screen():
    reef = Reef()
    reef.job()
    reef.refused("request_id_used", "test", {"request": "request-1", "test": "ph", "value": 8, "unit": ""})
    _row, other = reef.add("Second")
    assert reef.ok("job", {"request": "request-1", "job": TASK}, key=other)["repeat"] is False
    assert len(reef.jobs) == 2


def test_only_this_screens_own_job_and_only_for_ten_minutes():
    reef = Reef()
    theirs = reef.record(volume=5)["entry_id"]
    mine = reef.job()["entry"]
    _row, other = reef.add("Second")
    for entry in (theirs, "", None, 4, ["x"]):
        reef.refused("not_yours", "take-back", {"entry": entry})
    reef.refused("not_yours", "take-back", {"entry": mine}, key=other)
    reef.refused("no_such_job", "take-back", {"entry": f"screen:{reef.screen['id']}:never-was"})
    result = reef.test()["entry"]
    reef.refused("no_such_job", "take-back", {"entry": result})
    reef.change(lambda c: c["maintenance"]["completions"][TASK][0].update(loggedAt=ago(minutes=11)))
    assert reef.jobs[0]["id"] == mine
    assert "too late" in reef.refused("too_late", "take-back", {"entry": mine})


def test_a_job_with_an_earlier_time_can_still_be_taken_back_at_once():
    reef = Reef()
    mine = reef.job(at=ago(days=3))["entry"]
    assert reef.ok("take-back", {"entry": mine})["takenBack"] is True and reef.jobs == []
    assert "taken back: Water change (from Desk clock)" in reef.said


def test_a_result_answers_with_what_was_saved():
    reef = Reef()
    answer = reef.test(at=ago(hours=3), kit="Salifert")
    row = reef.results["alkalinity"][0]
    assert answer == {"entry": row["id"], "test": "alkalinity", "name": answer["name"], "value": 8.2, "unit": "dKH",
                      "at": integration._screen_time(row["timestamp"]), "kit": "Salifert", "repeat": False}
    assert row["source"] == "Salifert" and row["notes"] == ""
    assert f"Test result saved: {answer['name']} 8.2 dKH (from Desk clock)" == reef.said
    sg = reef.test("request-sg", "salinity", 1.0264, "SG")
    assert (sg["value"], sg["unit"]) == (1.0264, "SG") and round(reef.results["salinity"][0]["value"], 2) == 35
    last = {t["id"]: t["last"] for t in reef.ok("look")["tests"]}
    assert last["salinity"]["value"] == 1.0264 and last["salinity"]["unit"] == "SG" and last["alkalinity"]["value"] == 8.2


def test_what_is_wrong_is_refused_at_the_door_in_one_sentence():
    reef = Reef()
    job, test = {"request": "request-1", "job": TASK}, {"request": "request-1", "test": "alkalinity", "value": 8, "unit": "dKH"}
    for raw in (b"", b"[]", b"1", b"\xff", b"{", b"[" * 4000):
        reef.refused("not_json", "job", raw=raw)
    reef.refused("too_big", "job", raw=b" " * 5000)
    for request in (None, "", "short", "x" * 65, "has space", 12345678, "é" * 9, "request-1\n"):
        reef.refused("bad_request_id", "job", {**job, "request": request})
    for name in (None, "", "nope", [], {}):
        reef.refused("unknown_job", "job", {**job, "job": name})
        reef.refused("unknown_test", "test", {**test, "test": name})
    for at in ("yesterday", "2026-06-01", 5, "", "x" * 60, "9999-12-31T23:59:59-23:59", True):
        reef.refused("bad_time", "job", {**job, "at": at})
        reef.refused("bad_time", "test", {**test, "at": at})
    reef.refused("in_the_future", "job", {**job, "at": ago(minutes=-5)})
    reef.refused("too_long_ago", "test", {**test, "at": ago(days=8)})
    for value in (None, "8", True, [], 10 ** 400):
        reef.refused("not_a_number", "test", {**test, "value": value})
    for number in (b"NaN", b"Infinity", b"-Infinity", b"1e999"):
        reef.refused("not_a_number", "test", raw=json.dumps(test).encode().replace(b"8", number))
    for value in (-1, 41):
        reef.refused("bad_value", "test", {**test, "value": value})
    for unit in (None, "", "meq/L", "ppm"):
        reef.refused("bad_unit", "test", {**test, "unit": unit})
    reef.refused("bad_unit", "test", {**test, "test": "salinity", "value": 35, "unit": "SG"})
    for kit in (5, "x" * 41, "a\nb", "\ud800"):
        reef.refused("bad_text", "test", {**test, "kit": kit})
    for water in ({"water": 5}, {"waterUnit": "L"}, {"water": 5, "waterUnit": "gal"}, {"water": "5", "waterUnit": "L"},
                  {"water": 0, "waterUnit": "L"}, {"water": -5, "waterUnit": "L"}, {"water": 0.001, "waterUnit": "L"},
                  {"water": 101, "waterUnit": "%"}, {"water": 201, "waterUnit": "L"}, {"water": True, "waterUnit": "L"}):
        assert reef.ask("job", {**job, **water})[0] == 422, water
    for extra in ("notes", "volume", "mode", "source", "skipped"):
        reef.refused("unknown_field", "job", {**job, extra: 1})
        reef.refused("unknown_field", "test", {**test, extra: 1})
        reef.refused("unknown_field", "take-back", {"entry": "x", extra: 1})
    assert reef.jobs == [] and not reef.results.get("alkalinity") and reef.litres == 40


def test_a_job_that_takes_no_water_or_is_not_tracked_is_refused():
    reef = Reef()
    reef.change(lambda c: c["maintenance"]["tasks"].update(glass={"label": "Glass", "enabled": True}, off={"label": "Off", "enabled": False}))
    reef.refused("no_water", "job", {"request": "request-1", "job": "glass", "water": 5, "waterUnit": "L"})
    reef.refused("unknown_job", "job", {"request": "request-1", "job": "off"})
    assert reef.job(job="glass")["litresFromBatch"] == 0


def test_a_clock_a_little_fast_counts_as_now():
    reef = Reef()
    assert reef.job(at=ago(seconds=-90))["at"] <= datetime.now(timezone.utc).isoformat()


def test_a_looping_screen_is_stopped_before_it_fills_the_lists():
    reef = Reef()
    for index in range(screens.SAVES_PER_HOUR):
        reef.test(f"request-{index}")
    reef.refused("too_many_saves", "job", {"request": "request-1x", "job": TASK})
    assert reef.test("request-0")["repeat"] is True, "asking again is free"
    _row, other = reef.add("Second")
    assert reef.ok("job", {"request": "request-1", "job": TASK}, key=other)


def test_a_result_that_would_not_be_kept_is_not_called_saved():
    reef = Reef()
    reef.change(lambda c: c["manualReadings"].update(ph=[
        {"id": f"p{i}", "timestamp": ago(minutes=i), "value": 8} for i in range(integration.MANUAL_READINGS_MAX)]))
    reef.refused("history_full", "test", {"request": "request-1", "test": "ph", "value": 8, "at": ago(days=2)})


# --- an old panel's save ------------------------------------------------------------

def test_what_a_screen_logged_survives_an_old_panels_save_even_dated_earlier():
    for alias in (False, True):
        reef = Reef()
        reef.save(deepcopy(reef.settings))
        old_panel = deepcopy(reef.settings)
        job, result = reef.job(at=ago(days=3), water=10, waterUnit="L"), reef.test(at=ago(days=5))
        if alias:
            conn = FakeConnection()
            run(integration.websocket_update_config_alias(reef.hass, conn, {"id": 1, "settings": old_panel}))
            assert not conn.errors, conn.errors
        else:
            reef.save(old_panel)
        assert [row["id"] for row in reef.jobs] == [job["entry"]] and reef.jobs[0]["draw"]["litres"] == 10
        assert [row["id"] for row in reef.results["alkalinity"]] == [result["entry"]]
        assert reef.litres == 30 and len(reef.done_events) == 1
        assert reef.job(at=ago(days=3), water=10, waterUnit="L")["repeat"] is True


def test_a_panel_that_never_said_when_it_read_loses_nothing_either():
    reef = Reef()
    old_panel = deepcopy(reef.settings)
    old_panel["maintenance"].pop("completionsSyncedAt", None)
    reef.job(at=ago(days=3)), reef.test()
    reef.save(old_panel)
    assert len(reef.jobs) == 1 and len(reef.results["alkalinity"]) == 1


def test_a_job_taken_back_and_a_row_the_owner_deleted_stay_gone():
    reef = Reef()
    entry = reef.job(at=ago(days=3))["entry"]
    old_panel = deepcopy(reef.settings)
    reef.test()
    reef.ok("take-back", {"entry": entry})
    reef.save(old_panel)
    assert reef.jobs == [] and len(reef.results["alkalinity"]) == 1
    seen = deepcopy(reef.settings)
    seen["manualReadings"]["alkalinity"] = []
    reef.save(seen)
    assert reef.results["alkalinity"] == []


def test_asking_again_does_not_bring_back_what_the_owner_deleted():
    reef = Reef()
    reef.job(), reef.test()
    seen = deepcopy(reef.settings)
    seen["maintenance"]["completions"][TASK] = []
    seen["manualReadings"]["alkalinity"] = []
    reef.set(seen)
    reef.refused("deleted", "job", {"request": "request-1", "job": TASK})
    reef.refused("deleted", "test", {"request": "request-t", "test": "alkalinity", "value": 8.2, "unit": "dKH"})


def test_a_save_that_failed_can_be_asked_for_again():
    reef, real = Reef(), integration._async_save_records

    async def broken(*_args):
        raise OSError("disk")

    integration._async_save_records = broken
    try:
        assert reef.ask("test", {"request": "request-t", "test": "alkalinity", "value": 8.2, "unit": "dKH"})[0] == 500
    finally:
        integration._async_save_records = real
    assert reef.test()["repeat"] is False and len(reef.results["alkalinity"]) == 1


def test_restoring_a_backup_drops_what_a_screen_logged_since():
    reef = Reef()
    reef.save(deepcopy(reef.settings))
    conn = FakeConnection()
    run(integration.websocket_config_export(reef.hass, conn, {"id": 1}))
    reef.job(), reef.test()
    back = FakeConnection()
    run(integration.websocket_config_import(reef.hass, back, {"id": 2, "payload": deepcopy(conn.results[0].payload)}))
    assert not back.errors, back.errors
    assert reef.jobs == [] and not reef.results.get("alkalinity")


def test_with_no_screen_a_save_adds_nothing_to_the_config():
    reef = Reef()
    reef.record(volume=5)
    config = {"maintenance": {"completions": {}}}
    integration._merge_screen_records(reef.settings, config)
    assert config == {"maintenance": {"completions": {}}}
    assert "loggedAt" not in json.dumps(reef.settings) and "screen" not in json.dumps(reef.settings["maintenance"])


# --- it switches nothing --------------------------------------------------------------

def _everything(reef):
    """Every request a key can make, good and awkward. Returns how many were taken."""
    reef.change(lambda c: c["maintenance"]["tasks"].update(
        glass={"label": "Glass", "enabled": True},
        **{job: {"label": job, "enabled": True, "logsVolume": True} for job in (
            "brine_hatch_start", "brine_hatch_harvest", "culture_c1_feed", "nps_dose_x", "drip_flush_p1", "brine_hand_feed")}))
    bodies = [("look", None)]
    waters = [{}, {"water": 10, "waterUnit": "L"}, {"water": 5, "waterUnit": "%"}, {"water": 40, "waterUnit": "L"},
              {"water": 200, "waterUnit": "L"}, {"water": 100, "waterUnit": "%"}, {"water": -1, "waterUnit": "L"}]
    for job in [*reef.settings["maintenance"]["tasks"], "nope", None]:
        bodies += [("job", {"job": job, **water}) for water in waters]
    for test in [*integration.MANUAL_TEST_PARAMETERS, "nope"]:
        bodies += [("test", {"test": test, "value": value, "unit": unit}) for value in (0, 1.02, 14, 1e9, "x")
                   for unit in ("", "ppt", "SG", "ppm", "dKH", "°C")]
    bodies += [(name, body) for name in ("mode", "apply_mode", "arm", "feed", "dose", "../look", "")
               for body in ({}, {"mode_id": "feed"}, {"equipment_id": "ato"})]
    taken = 0
    for index, (name, body) in enumerate(bodies):
        reef.keys._saves.clear()
        body = body if body is None or name not in ("job", "test") else {"request": f"request-{index}", **body}
        for method in ("GET", "POST"):
            status, answer = reef.ask(name, body, method=method)
            assert status != 500, (name, body, answer)
            taken += status == 200
        if status == 200 and name == "job":
            reef.ok("take-back", {"entry": answer["entry"]})
    return taken


def test_nothing_a_key_can_ask_calls_a_service_that_is_not_a_notification():
    for guard in ("warn", "block", "off"):
        reef = Reef(guard=guard, batch=_stored_batch(circulateUntil="", nextCirculateAt=ago(hours=-3)))
        reef.state("sensor.secret_probe", "29")  # the siren is one ordinary save away
        settings = deepcopy(reef.settings)
        taken = _everything(reef)
        assert taken >= 25, taken
        assert only_notifications(reef) == [] and reef.hass.tasks == []
        assert reef.intervals.intervals == [] and reef.timers.scheduled == []
        for part in ("equipment", "automaticWaterChange", "dosing", "mode", "modeSettings", "alertEscalation", "nps", "mixingStation"):
            now = deepcopy(reef.settings[part])
            if part == "mixingStation":
                now["batch"].pop("drawId", None)
                settings[part]["batch"].pop("drawId", None)
            assert now == settings[part], part


def test_the_same_job_through_the_service_does_reach_the_siren():
    """So the test above would notice."""
    reef = Reef()
    reef.state("sensor.secret_probe", "29")
    reef.record(volume=5)
    assert "switch" in {c.domain for c in only_notifications(reef)}


def test_open_panels_are_told_without_the_event_that_makes_them_sync_alerts():
    reef = Reef()
    reef.state("sensor.secret_probe", "29")
    reef.job()
    kinds = {e.event_type for e in reef.hass.bus.events}
    assert integration.RECORDS_UPDATED_EVENT in kinds and integration.CONFIG_UPDATED_EVENT not in kinds
    conn, before = FakeConnection(), reef.entry.options
    run(integration.websocket_get_config(reef.hass, conn, {"id": 1, "quiet": True}))
    assert conn.results[0].payload["config"]["maintenance"]["completions"][TASK] and reef.entry.options is before
    assert only_notifications(reef) == []


def test_water_that_would_end_the_batch_or_that_guards_water_changes_is_refused():
    reef = Reef(batch=_stored_batch(nextCirculateAt=ago(hours=-3)))
    for water in ({"water": 40, "waterUnit": "L"}, {"water": 20, "waterUnit": "%"}, {"water": 60, "waterUnit": "L"}):
        reef.refused("empties_batch", "job", {"request": "request-1", "job": TASK, **water})
    assert reef.job(water=39, waterUnit="L")["litresFromBatch"] == 39
    reef = Reef(guard="block")
    reef.refused("guards_water_changes", "job", {"request": "request-1", "job": TASK, "water": 1, "waterUnit": "L"})
    assert reef.job()["litresFromBatch"] == 0
    reef = Reef()
    entry = reef.job(water=10, waterUnit="L")["entry"]
    reef.change(lambda c: c["mixingStation"]["integrations"].update(awcGuard="block"))
    reef.refused("guards_water_changes", "take-back", {"entry": entry})


def test_water_that_would_stop_a_stir_at_the_lowest_level_is_refused():
    for until, stirring in ((ago(minutes=-20), True), ("", False)):
        reef = Reef(batch=_stored_batch(circulateUntil=until, nextCirculateAt="" if stirring else ago(hours=-3)))
        reef.change(lambda c: c["mixingStation"]["vessels"]["mix"].update(lowestLitres=8))
        if stirring:
            reef.refused("stops_the_stir", "job", {"request": "request-1", "job": TASK, "water": 33, "waterUnit": "L"})
            assert reef.job(water=32, waterUnit="L")["litresFromBatch"] == 32
        else:
            assert reef.job(water=33, waterUnit="L")["litresFromBatch"] == 33


def test_the_door_and_the_ledger_agree_on_what_empties_the_vessel():
    """20.05 L less 20 L is a hair over 0.05 in floats and exactly 0.05 once the ledger rounds it."""
    for stirring in ({"nextCirculateAt": ago(hours=-3)}, {"circulateUntil": ago(minutes=-20)}):
        reef = Reef(batch=_stored_batch(**stirring))
        reef.change(lambda c: c["mixingStation"]["vessels"]["mix"].update(estimatedLitres=20.05))
        for water in ({"water": 20, "waterUnit": "L"}, {"water": 10, "waterUnit": "%"}):
            reef.refused("empties_batch", "job", {"request": "request-1", "job": TASK, **water})
    for held in range(1, 6000, 7):
        for litres in range(1, held // 10 + 2, 13):
            config = deepcopy(BATCH_ONLY)
            config["mixingStation"]["vessels"]["mix"]["estimatedLitres"] = held / 100
            refused = integration.mixing_engine.litres_left(config["mixingStation"], litres / 10) <= integration.mixing_engine.EMPTY_L
            integration._mixing_debit_batch(reef.hass, config, litres / 10, "a test")
            assert refused == (config["mixingStation"]["batch"]["state"] == "idle"), (held, litres)


def test_a_key_cannot_take_water_that_an_automatic_change_draws_from():
    """The next automatic change would find too little, and close the batch."""
    reef = Reef()
    entry = reef.job(water=10, waterUnit="L")["entry"]
    reef.change(lambda c: c["mixingStation"]["integrations"].update(freshFromVessel=False))
    reef.refused("guards_water_changes", "job", {"request": "request-2", "job": TASK, "water": 5, "waterUnit": "L"})
    reef.refused("guards_water_changes", "take-back", {"entry": entry})
    assert reef.job("request-2")["litresFromBatch"] == 0


def test_an_older_saved_config_loads_unchanged():
    reef = Reef()
    reef.record(volume=5)
    once = integration._normalise_core_config(deepcopy(reef.settings))
    assert once == reef.settings


def main() -> int:
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = []
    for name, fn in tests:
        try:
            fn()
            print(f"  PASS  {name}")
        except Exception as err:  # noqa: BLE001
            failed.append(name)
            print(f"  FAIL  {name}: line {err.__traceback__.tb_next.tb_lineno}: {type(err).__name__}: {err}")
    print(f"\n{len(tests) - len(failed)}/{len(tests)} passed", "" if not failed else f"— FAILED: {', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
