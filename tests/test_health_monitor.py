"""Reef Health without the panel: when it is worked out, what the sensor says,
and the day's row in the report's ledger.

Run standalone:  python3 tests/test_health_monitor.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import types
from copy import deepcopy
from datetime import datetime, timedelta, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _HERE)
import _ha_stubs  # noqa: E402

_ha_stubs.install()
sys.path.insert(0, os.path.join(_ROOT, "custom_components"))
import openreef as integration  # noqa: E402
from openreef import health_monitor, sensor as sensor_platform  # noqa: E402

from _fake_ha import FakeEntry, FakeHass  # noqa: E402

CONF_SETTINGS = integration.CONF_SETTINGS
DOMAIN = integration.DOMAIN
NOW = datetime(2026, 9, 16, 9, 0, tzinfo=timezone.utc)
MAPPED = {"temp": ("sensor.tank", "26"), "ph": ("sensor.ph", "8.1")}


class Rig:
    """One entry in a Home Assistant whose clock only moves when told to."""

    def __init__(self, states=None, sensors=("temp", "ph"), running=True, recorder=True, settings=None):
        raw = {"sensors": {sid: {"enabled": True, "entity_id": MAPPED[sid][0]} for sid in sensors},
               "equipment": {"heater": {"label": "Heater", "type": "heater", "armed": True, "switch_entity_id": "switch.heater"}},
               **(settings or {})}
        self.entry = FakeEntry(options={CONF_SETTINGS: integration._normalise_core_config(raw)})
        if states is None:
            states = {MAPPED[sid][0]: MAPPED[sid][1] for sid in sensors} | {"switch.heater": "on"}
        self.hass = FakeHass(states=states, entries=[self.entry], is_running=running)
        if recorder:
            self.hass.config.components.add("recorder")
        self.clock, self.now = 1000.0, NOW
        self.timers, self.watching, self.on_started = [], [], None
        self.reads, self.reading, self.most_at_once = [], 0, 0
        self.points, self.raw = [], False

    def __enter__(self):
        m = health_monitor
        self._was = {name: getattr(m, name) for name in (
            "async_call_later", "async_track_time_interval", "async_track_state_change_event", "async_at_started",
            "monotonic", "dt_util", "_read_history")}
        m.async_call_later = lambda _h, wait, cb: self._timer(wait, cb, None)
        m.async_track_time_interval = lambda _h, cb, every: self._timer(every.total_seconds(), cb, every.total_seconds())
        m.async_track_state_change_event = self._watch
        m.async_at_started = self._at_started
        m.monotonic = lambda: self.clock
        m.dt_util = types.SimpleNamespace(now=lambda: self.now, utcnow=lambda: self.now)
        m._read_history = lambda _h, entity, _end: self._history(entity)
        recorder = types.ModuleType("homeassistant.components.recorder")
        recorder.get_instance = lambda _h: types.SimpleNamespace(async_add_executor_job=self._executor)
        sys.modules["homeassistant.components.recorder"] = recorder
        return self

    def __exit__(self, *_exc):
        for name, value in self._was.items():
            setattr(health_monitor, name, value)
        sys.modules.pop("homeassistant.components.recorder", None)

    def _timer(self, wait, cb, every):
        row = [self.clock + wait, cb, every]
        self.timers.append(row)
        return lambda: self.timers.remove(row) if row in self.timers else None

    def _watch(self, _hass, entities, cb):
        row = (entities, cb)
        self.watching.append(row)
        return lambda: self.watching.remove(row)

    def _at_started(self, hass, cb):
        if hass.is_running:
            cb(hass)
            return lambda: None
        self.on_started = cb
        return lambda: setattr(self, "on_started", None)

    async def _executor(self, func, *args):
        self.reading += 1
        self.most_at_once = max(self.most_at_once, self.reading)
        await asyncio.sleep(0)
        self.reading -= 1
        return func(*args)

    def _history(self, entity):
        self.reads.append((self.clock, entity))
        if isinstance(self.points, Exception):
            raise self.points
        return self.points, "7d", self.raw

    # --- driving it ---

    async def setup(self):
        integration._start_health_monitor(self.hass, self.entry)
        await self.settle()
        return self

    async def settle(self):
        for _ in range(60):
            await asyncio.sleep(0)

    async def advance(self, seconds):
        end = self.clock + seconds
        while due := [row for row in self.timers if row[0] <= end]:
            row = min(due, key=lambda item: item[0])
            self.now += timedelta(seconds=row[0] - self.clock)
            self.clock = row[0]
            self.timers.remove(row)
            if row[2]:
                self.timers.append([row[0] + row[2], row[1], row[2]])
            row[1](self.now)
            await self.settle()
        self.now += timedelta(seconds=end - self.clock)
        self.clock = end

    async def become(self, entity, value):
        old = self.hass.states.get(entity)
        self.hass.states.set(entity, value)
        event = types.SimpleNamespace(data={"old_state": old, "new_state": self.hass.states.get(entity)})
        for entities, cb in list(self.watching):
            if entity in entities:
                cb(event)
        await self.settle()

    async def save(self, change):
        settings = deepcopy(self.entry.options[CONF_SETTINGS])
        change(settings)
        self.entry.options = {**self.entry.options, CONF_SETTINGS: settings}
        for listener in list(self.entry.update_listeners):
            await listener(self.hass, self.entry)
        await self.settle()

    @property
    def monitor(self):
        return self.hass.data[DOMAIN][health_monitor.KEY]

    @property
    def shown(self):
        return self.monitor.current

    @property
    def log(self):
        return self.entry.options[CONF_SETTINGS]["reports"]["scoreLog"]


def go(scenario, **kw):
    async def body():
        with Rig(**kw) as rig:
            await scenario(rig)
    asyncio.run(body())


def test_the_sensor_shows_a_whole_score_and_a_few_facts():
    async def scenario(rig):
        await rig.setup()
        await rig.advance(3)
        assert rig.shown["score"] == 100 and rig.shown["grade"] == "A" and rig.shown["status"] == "ok"
        entity = sensor_platform.ReefHealthSensor(rig.entry, rig.monitor)
        assert entity.native_value == 100
        assert set(entity.extra_state_attributes) == {
            "grade", "status", "top_reason", "next_action", "cap", "categories", "trends_learning", "worked_out_at"}
        assert entity.extra_state_attributes["trends_learning"] == 2
        assert entity.extra_state_attributes["worked_out_at"] == "2026-09-16T09:00:02+00:00"
    go(scenario)


def test_a_tank_out_of_sight_is_unknown_with_the_reason_and_never_fifty():
    async def scenario(rig):
        await rig.setup()
        await rig.advance(3)
        for entity in ("sensor.tank", "sensor.ph"):
            await rig.become(entity, "unavailable")
        await rig.advance(61)
        assert rig.shown["score"] is None and rig.shown["grade"] is None and rig.shown["cap"] is None
        assert rig.shown["status"] == "unknown"
        assert rig.shown["top_reason"] == "OpenReef cannot see this tank yet"
        await rig.become("sensor.tank", "26")
        await rig.advance(61)
        assert isinstance(rig.shown["score"], int), "and it comes back by itself"
    go(scenario)


def test_a_start_is_unknown_until_everything_has_arrived():
    async def scenario(rig):
        await rig.setup()
        assert rig.shown["status"] == "starting" and rig.shown["score"] is None
        await rig.advance(600)
        assert rig.shown["status"] == "starting" and not rig.reads, "nothing is judged or read before Home Assistant is up"
        seen = []
        rig.monitor.listeners.add(lambda: seen.append(rig.shown["score"]))
        rig.hass.is_running = True
        rig.on_started(rig.hass)
        await rig.settle()
        await rig.become("sensor.tank", "26")
        await rig.advance(20)
        await rig.become("sensor.ph", "unknown")
        await rig.advance(20)
        assert rig.shown["status"] == "starting", "the heater's plug and the pH probe are still on their way"
        await rig.become("switch.heater", "on")
        await rig.become("sensor.ph", "8.1")
        await rig.advance(3)
        assert seen == [100], f"the first score is the real one, got {seen}"
    go(scenario, states={}, running=False)


def test_a_device_that_never_turns_up_is_counted_after_five_minutes():
    async def scenario(rig):
        await rig.setup()
        await rig.advance(295)
        assert rig.shown["status"] == "starting"
        await rig.advance(10)
        assert rig.shown["status"] == "critical" and rig.shown["cap"] == 60, "the heater has no temperature to go by"
    go(scenario, states={"switch.heater": "on", "sensor.ph": "8.1", "sensor.tank": "unavailable"})


def test_shutting_down_is_not_trouble_either():
    async def scenario(rig):
        await rig.setup()
        await rig.advance(3)
        rig.hass.is_running = False
        await rig.become("sensor.tank", "unavailable")
        await rig.advance(120)
        assert rig.shown["score"] == 100
    go(scenario)


def test_a_change_counts_within_the_minute_but_never_twice_in_one():
    async def scenario(rig):
        await rig.setup()
        await rig.advance(3)
        worked_out = []
        answer = rig.monitor._answer
        rig.monitor._answer = lambda *a: worked_out.append(rig.clock) or answer(*a)
        for step in range(90):
            await rig.become("sensor.tank", str(26 + step % 5))
            await rig.advance(2)
        assert 2 <= len(worked_out) <= 4, worked_out
        gaps = [b - a for a, b in zip(worked_out, worked_out[1:])]
        assert min(gaps) >= 60, gaps
        assert rig.shown["score"] < 100
    go(scenario)


def test_the_same_reading_again_costs_nothing():
    async def scenario(rig):
        await rig.setup()
        await rig.advance(70)
        waiting = len(rig.timers)
        await rig.become("sensor.tank", "26")
        assert len(rig.timers) == waiting
    go(scenario)


def test_a_steady_tank_is_not_written_to_the_history_every_minute():
    async def scenario(rig):
        await rig.setup()
        writes = []
        rig.monitor.listeners.add(lambda: writes.append(rig.clock))
        for step in range(60):
            await rig.become("sensor.tank", f"26.0{step % 9}")
            await rig.advance(60)
        assert len(writes) <= 7, f"{len(writes)} writes in an hour of the same answer"
    go(scenario)


def test_what_falls_due_by_the_clock_is_noticed_without_a_state_change():
    async def scenario(rig):
        await rig.setup()
        await rig.advance(3)
        assert rig.shown["categories"]["maintenance"] == 100
        await rig.advance(3600)
        assert rig.shown["categories"]["maintenance"] == 98 and rig.shown["top_reason"] == "Rinse sock due"
    go(scenario, settings={"maintenance": {"tasks": {"sock": {"label": "Rinse sock", "enabled": True, "cadenceDays": 7}},
                                           "completions": {"sock": [{"id": "a", "timestamp": (NOW - timedelta(days=7) + timedelta(minutes=30)).isoformat()}]}}})


def test_history_is_read_hourly_two_at_a_time_and_raw_rows_less_often():
    six = {sid: {"enabled": True, "entity_id": f"sensor.{sid}"} for sid in
           ("temp", "ph", "alkalinity", "calcium", "magnesium", "salinity")}

    async def hourly(rig):
        await rig.setup()
        await rig.advance(6 * 3600 - 60)
        assert rig.most_at_once == 2
        per = {entity: [at for at, name in rig.reads if name == entity] for _at, entity in rig.reads}
        assert len(per) == 6
        for times in per.values():
            assert 5 <= len(times) <= 6 and min(b - a for a, b in zip(times, times[1:])) >= 3600
    go(hourly, settings={"sensors": six}, states={f"sensor.{sid}": "8" for sid in six} | {"switch.heater": "on"})

    async def raw(rig):
        rig.raw = True
        await rig.setup()
        await rig.advance(6 * 3600 - 60)
        assert len(rig.reads) == 2, "once each"
    go(raw)


def test_no_recorder_or_a_broken_one_only_means_learning():
    async def scenario(rig):
        rig.points = RuntimeError("database is locked")
        await rig.setup()
        await rig.advance(3)
        assert rig.shown["score"] == 100 and rig.shown["trends_learning"] == 2
    go(scenario)
    go(scenario, recorder=False)


def test_a_trend_costs_points_and_leaves_with_its_sensor():
    points = [{"time": (NOW - timedelta(days=d)).timestamp() * 1000, "value": 26 if d else 29} for d in range(6)] * 2

    async def scenario(rig):
        rig.points = sorted(points, key=lambda p: p["time"])
        await rig.setup()
        await rig.advance(3)
        assert rig.shown["categories"]["stability"] == 88 and rig.shown["top_reason"].endswith("trend needs attention")

        def remap(settings):
            settings["sensors"]["temp"]["entity_id"] = "sensor.new"
        rig.hass.states.set("sensor.new", "26")
        rig.points = []
        await rig.save(remap)
        await rig.advance(61)
        assert rig.shown["categories"]["stability"] == 100, "the old probe's history is not the new probe's"
    go(scenario)


def test_the_days_row_is_written_with_no_panel_one_a_day():
    async def scenario(rig):
        await rig.setup()
        await rig.advance(3)
        assert [(r["date"], r["total"]) for r in rig.log] == [("2026-09-16", 100)]
        assert rig.log[0]["parts"]["life"] == 100 and len(rig.log[0]["parts"]) == 6
        first = rig.log[0]["at"]
        await rig.advance(3600)
        assert rig.log[0]["at"] == first, "not again within six hours"
        await rig.advance(47 * 3600)
        assert [r["date"] for r in rig.log] == ["2026-09-18", "2026-09-17", "2026-09-16"]
        assert rig.log[2]["at"] > first, "the day's later score replaces its earlier one"
    go(scenario)


def test_a_day_out_of_sight_stays_a_gap():
    async def scenario(rig):
        await rig.setup()
        await rig.advance(36 * 3600)
        assert rig.shown["status"] == "unknown" and rig.log == []
    go(scenario, states={"switch.heater": "on", "sensor.tank": "unavailable", "sensor.ph": "unavailable"})


def test_a_row_lost_to_another_save_is_written_again():
    async def scenario(rig):
        await rig.setup()
        await rig.advance(3)
        await rig.save(lambda settings: settings["reports"].update(scoreLog=[]))
        await rig.advance(61)
        assert [r["date"] for r in rig.log] == ["2026-09-16"]
    go(scenario)


def test_a_fault_in_the_maths_is_said_and_never_leaves_an_old_score_up():
    async def scenario(rig):
        await rig.setup()
        await rig.advance(3)
        rig.monitor._answer = lambda *_a: 1 / 0
        await rig.become("sensor.tank", "26.2")
        level = integration._LOGGER.manager.disable
        integration.logging.disable(integration.logging.CRITICAL)
        try:
            await rig.advance(61)
        finally:
            integration.logging.disable(level)
        assert rig.shown["score"] is None and rig.shown["status"] == "error"
    go(scenario)


def test_unloading_leaves_nothing_behind_and_a_reload_starts_clean():
    async def scenario(rig):
        await rig.setup()
        await rig.advance(3)
        old = rig.monitor
        assert await integration.async_unload_entry(rig.hass, rig.entry)
        assert health_monitor.KEY not in rig.hass.data[DOMAIN]
        assert not rig.timers and not rig.watching and not rig.entry.update_listeners
        await rig.advance(3600)
        assert old.current["score"] == 100 and not rig.timers
        await rig.setup()
        await rig.advance(3)
        assert rig.monitor is not old and rig.shown["score"] == 100
        assert len(rig.watching) == 1 and len(rig.entry.update_listeners) == 1
    go(scenario)


def test_unloading_mid_read_stops_the_read():
    async def scenario(rig):
        integration._start_health_monitor(rig.hass, rig.entry)
        await asyncio.sleep(0)
        assert await integration.async_unload_entry(rig.hass, rig.entry)
        await rig.settle()
        assert not rig.timers and health_monitor.KEY not in rig.hass.data[DOMAIN]
    go(scenario)


def test_the_tank_sensor_search_never_offers_openreefs_own():
    def row(entity_id, platform):
        return types.SimpleNamespace(entity_id=entity_id, platform=platform, name="Reef tank temperature",
                                     original_name=None, device_class=None, area_id=None)
    rows = [row("sensor.openreef_reef_health", DOMAIN), row("sensor.reef_tank_temperature", "esphome")]
    was = integration.er.async_get
    integration.er.async_get = lambda _h: types.SimpleNamespace(entities={r.entity_id: r for r in rows})
    try:
        hass = FakeHass(states={r.entity_id: "26" for r in rows})
        for target in ({"domains": ["sensor"], "keywords": ["reef", "health", "tank"], "id": "sensor.openreef_reef_health"},
                       {**integration.MVP_SENSORS["temp"]["target"]}):
            found = [c["entity_id"] for c in integration._search_entities(hass, target, 10)]
            assert found == ["sensor.reef_tank_temperature"]
    finally:
        integration.er.async_get = was


def main() -> int:
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = []
    for name, fn in tests:
        try:
            fn()
            print(f"  PASS  {name}")
        except Exception as err:  # noqa: BLE001
            failed.append(name)
            print(f"  FAIL  {name}: {type(err).__name__}: {err}")
    print(f"\n{len(tests) - len(failed)}/{len(tests)} passed", "" if not failed else f"— FAILED: {', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
