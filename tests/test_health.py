"""Reef Health: the integration's answer must be the panel's answer.

Runs the panel's own JavaScript (tests/_health_parity.mjs) and health.py over the
same made-up tanks and compares everything an owner can see. Needs node, like
the panel suites.

Run standalone:  python3 tests/test_health.py
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import time
from copy import deepcopy
from datetime import datetime, timedelta, timezone

os.environ["TZ"] = "UTC"       # the panel harness pins the same calendar
time.tzset()
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _HERE)
import _ha_stubs  # noqa: E402

_ha_stubs.install()
sys.path.insert(0, os.path.join(_ROOT, "custom_components"))
import openreef as integration  # noqa: E402
from openreef import cultures as cultures_engine  # noqa: E402
from openreef import health  # noqa: E402
from openreef import nps as nps_engine  # noqa: E402

from _fake_ha import FakeHass  # noqa: E402

NOW = datetime(2026, 9, 16, 21, 30, tzinfo=timezone.utc)
PROFILES = tuple(health.WEIGHTS)
READINGS = {
    "temp": 26.0, "ph": 8.1, "salinity": 34.0, "alkalinity": 9.0, "calcium": 420, "magnesium": 1350,
    "nitrate": 8.0, "phosphate": 0.07, "dissolved_oxygen": 7.0, "orp": 350, "flow": 500, "par": 200,
    "sump_temp": 26.0, "room_temp": 21.0, "co2": 600, "humidity": 50,
    "leak": "off", "high_water": "off", "low_water": "off",
}
GEAR = {
    "heater": "heater", "return": "return_pump", "wave_a": "display_wavemaker", "wave_b": "display_wavemaker",
    "skimmer": "skimmer", "ato": "ato", "uv": "uv",
}


def ago(**kw):
    return (NOW - timedelta(**kw)).isoformat()


class Tank:
    """A healthy, fully mapped tank for a scenario to break."""

    def __init__(self, profile="mixed_reef", sensors=("temp", "ph", "alkalinity", "salinity")):
        cfg = integration._normalise_core_config({"tank": {"profile": profile}, "manualTests": {"enabled": True}})
        self.cfg, self.states, self.trends = cfg, {}, {}
        for name in sensors:
            self.sensor(name)
        for item_id, kind in GEAR.items():
            cfg["equipment"][item_id] = {"label": item_id.title(), "type": kind, "armed": True,
                                         "switch_entity_id": f"switch.{item_id}"}
            self.states[f"switch.{item_id}"] = "on"

    def sensor(self, name, value=None, **fields):
        row = self.cfg["sensors"][name]
        row.update({"enabled": True, "entity_id": f"sensor.{name}", "lightGated": False, **fields})
        middle = (row["min"] + row["max"]) / 2 if isinstance(row.get("min"), (int, float)) and name not in (
            "leak", "high_water", "low_water") else "off"
        self.states[f"sensor.{name}"] = str(middle if value is None else value)
        return self

    def gear(self, name, state=None, **fields):
        self.cfg["equipment"][name].update(fields)
        if state is not None:
            self.states[f"switch.{name}"] = state
        return self

    def trend(self, name, days, days_read="7d", per_day=4):
        """``days`` holds each day's (middle, half swing), oldest first."""
        if f"sensor.{name}" not in self.states:
            self.sensor(name)
        start = NOW.replace(hour=0, minute=0) - timedelta(days=len(days) - 1)
        points = []
        for index, (middle, half) in enumerate(days):
            for step in range(per_day):
                at = start + timedelta(days=index, hours=step * 5)
                points.append({"time": at.timestamp() * 1000, "value": middle + half * (-1, 0, 1, 0)[step % 4]})
        self.trends[name] = {"points": points, "range": days_read}
        return self

    def test(self, name, cadence, critical, *ages, enabled=True):
        self.cfg["manualTests"]["schedules"][name] = {
            "enabled": enabled, "cadenceDays": cadence, "criticalAfterDays": critical, "preferredSource": ""}
        self.cfg["manualReadings"][name] = [
            {"id": f"{name}{age}", "value": 8, "unit": "", "timestamp": ago(days=age)} for age in ages]
        return self

    def job(self, name, done=None, **fields):
        self.cfg["maintenance"]["tasks"][name] = {
            "label": name.replace("_", " ").capitalize(), "enabled": True, "cadenceDays": 7, "criticalAfterDays": 14,
            "scheduleMode": "interval", "scheduleDays": [], "scheduleMonthDays": [], "snoozedUntil": None, **fields}
        if done is not None:
            self.cfg["maintenance"]["completions"][name] = [
                {"id": f"{name}:1", "timestamp": ago(hours=done), "notes": "private words"}]
        return self


def _every_loss():
    """name -> a tank with that one thing wrong. One entry for each way to lose
    points or meet a ceiling."""
    out = {}

    def add(name, change):
        out[name] = change

    add("all well", lambda t: t)
    for name in READINGS:
        numeric = name not in ("leak", "high_water", "low_water")
        if numeric:
            add(f"{name} high", lambda t, n=name: t.sensor(n, t.cfg["sensors"][n]["max"] * 1.5 + 1))
            add(f"{name} low", lambda t, n=name: t.sensor(n, t.cfg["sensors"][n]["min"] - 1))
            add(f"{name} near the top", lambda t, n=name: t.sensor(
                n, t.cfg["sensors"][n]["max"] - (t.cfg["sensors"][n]["max"] - t.cfg["sensors"][n]["min"]) * 0.05))
        else:
            add(f"{name} on", lambda t, n=name: t.sensor(n, "on"))
            add(f"{name} odd word", lambda t, n=name: t.sensor(n, "Perhaps_Wet"))
        add(f"{name} unavailable", lambda t, n=name: t.sensor(n, "unavailable"))
        add(f"{name} trend context or steady", lambda t, n=name: t.trend(n, [(8, 0.01)] * 6) if n not in (
            "leak", "high_water", "low_water") else t)
    add("sensor not mapped", lambda t: t.sensor("orp", entity_id=""))
    add("sensor entity gone", lambda t: (t.sensor("orp"), t.states.pop("sensor.orp")))
    add("no sensors", lambda t: [s.update(enabled=False) for s in t.cfg["sensors"].values()])
    add("every sensor silent", lambda t: t.states.update({k: "unavailable" for k in t.states if k[:7] == "sensor."}))
    add("alerts off on a bad reading", lambda t: t.sensor("ph", 3, alertsEnabled=False))
    add("muted", lambda t: (t.sensor("ph", 3), t.cfg["alerts"]["muteUntil"].update(ph=ago(hours=-2))))
    add("mute ran out", lambda t: (t.sensor("ph", 3), t.cfg["alerts"]["muteUntil"].update(ph=ago(hours=2))))
    add("mute at a local time", lambda t: (t.sensor("ph", 3), t.cfg["alerts"]["muteUntil"].update(ph="2026-09-16T23:00:00")))
    add("still alerting", lambda t: (t.sensor("ph", 8.33), t.cfg["alerts"]["lastStates"].update(ph="warning")))
    add("still alerting, low", lambda t: (t.sensor("ph", 7.868), t.cfg["alerts"]["lastStates"].update(ph="warning")))
    add("was fine", lambda t: t.sensor("ph", 8.33))
    add("state with a unit on it", lambda t: t.sensor("ph", "8.1 pH"))
    add("state that is a word", lambda t: t.sensor("ph", "calibrating"))
    add("co2 behind low ph", lambda t: t.sensor("ph", 7.2).sensor("co2", 2500))
    add("par low, lights off", lambda t: (t.sensor("par", 0, lightGated=True), t.cfg["lightingSchedule"].update(
        mode="manual", onTime="08:00", offTime="20:00")))
    add("par low, lights on", lambda t: (t.sensor("par", 0, lightGated=True), t.cfg["lightingSchedule"].update(
        mode="manual", onTime="08:00", offTime="23:30")))
    add("limits typed as text", lambda t: t.sensor("ph", 8.6, min="7.8", max="8.4", warningBuffer="15"))
    add("heater, temperature muted", lambda t: t.sensor("temp", alertsEnabled=False))
    add("heater, temperature disabled", lambda t: t.cfg["sensors"]["temp"].update(enabled=False))
    add("heater, temperature unmapped", lambda t: t.sensor("temp", entity_id=""))
    add("heater rule off", lambda t: (t.sensor("temp", "unknown"), t.cfg["interlocks"].update(heaterRequiresTankTemp=False)))
    for name in GEAR:
        add(f"{name} unavailable", lambda t, n=name: t.gear(n, "unavailable"))
        add(f"{name} off", lambda t, n=name: t.gear(n, "off"))
        add(f"{name} disarmed", lambda t, n=name: t.gear(n, armed=False))
        add(f"{name} without a switch", lambda t, n=name: t.gear(n, switch_entity_id=""))
    add("both wavemakers off", lambda t: t.gear("wave_a", "off").gear("wave_b", "off"))
    add("ato held", lambda t: (t.gear("return", "off"), t.cfg["interlocks"].update(atoBlockWhenReturnPumpOff=True)))
    add("ato warning off", lambda t: (t.gear("return", "off"), t.cfg["interlocks"].update(atoReturnPumpWarning=False)))
    add("ato schedule, none armed", lambda t: (t.gear("ato", armed=False), t.cfg["interlocks"].update(atoDutyCycleEnabled=True)))
    add("skimmer rule off", lambda t: (t.gear("return", "off"), t.cfg["interlocks"].update(returnPumpSkimmerWarning=False)))
    for word in ("Gyre", "Air pump", "Main return", "Chiller", "Top off", "Kessil", "Dosing head", "Reactor", "Old pump", "Mystery"):
        add(f"gear known only by name: {word}", lambda t, w=word: t.gear("uv", "off", type="", label=w))
    add("gear without a label", lambda t: t.gear("heater", "unavailable", label=""))
    for mode in ("feed", "maintenance", "dark_day"):
        def set_mode(t, m=mode, **kw):
            t.cfg["customModes"] = [{"id": "dark_day"}]
            t.cfg["mode"].update({"active": m, **kw})
            t.gear("wave_a", "off").gear("wave_b", "off").gear("return", "off").gear("heater", "unavailable")
            t.cfg["interlocks"].update(atoBlockWhenReturnPumpOff=True)
        add(f"{mode} mode", set_mode)
        add(f"{mode} ran out", lambda t, f=set_mode: f(t, expiresAt=ago(minutes=5)))
        add(f"{mode} returns itself", lambda t, f=set_mode: f(t, expiresAt=ago(minutes=5), autoReturn=True))
        add(f"{mode} still timed", lambda t, f=set_mode: f(t, expiresAt=ago(minutes=-5)))
    for name, low, high in (("temp", 0.9, 2), ("ph", 0.14, 0.4), ("salinity", 0.8, 2), ("alkalinity", 0.4, 0.9),
                            ("calcium", 35, 80), ("magnesium", 70, 150), ("nitrate", 6, 13), ("phosphate", 0.06, 0.2),
                            ("dissolved_oxygen", 1.1, 2.6)):
        base = READINGS[name]
        for size, shift in (("some", low), ("much", high)):
            add(f"{name} drifts, {size}", lambda t, n=name, b=base, s=shift: t.trend(n, [(b, 0.01)] * 5 + [(b + s, 0.01)]))
            add(f"{name} falls, {size}", lambda t, n=name, b=base, s=shift: t.trend(n, [(b, 0.01)] * 5 + [(b - s, 0.01)]))
        add(f"{name} learning, few days", lambda t, n=name, b=base: t.trend(n, [(b, 0.1)] * 3))
        add(f"{name} learning, one day", lambda t, n=name, b=base: t.trend(n, [(b, 0.1)], "24h"))
        add(f"{name} learning, no points", lambda t, n=name: (t.sensor(n), t.trends.update({n: {"points": [], "range": "7d"}})))
    add("temp swings today", lambda t: t.trend("temp", [(26, 0.2)] * 4 + [(26, 1.0)]))
    add("temp swings a day", lambda t: t.trend("temp", [(26, 1.4)], "24h"))
    add("ph swings wider", lambda t: t.trend("ph", [(8.1, 0.1)] * 5 + [(8.1, 0.33)]))
    add("alkalinity climbs all week", lambda t: t.trend("alkalinity", [(8 + d * 0.15, 0.02) for d in range(6)]))
    add("temp climbs all week", lambda t: t.trend("temp", [(24.8 + d * 0.3, 0.02) for d in range(6)]))
    add("the whole water test is off", lambda t: ([t.sensor(n, 99999) for n in (
        "ph", "alkalinity", "calcium", "magnesium", "nitrate", "phosphate", "salinity", "flow")],
        t.trend("temp", [(26, 0.1)] * 5 + [(28.5, 0.1)]), t.states.update({"sensor.temp": "26"}), t.gear("wave_a", "off")))
    add("nitrate doubles from little", lambda t: t.trend("nitrate", [(0.4, 0.01)] * 5 + [(0.9, 0.01)]))
    add("trend on a sensor since switched off", lambda t: (t.trend("calcium", [(420, 1)] * 5 + [(600, 1)]),
                                                           t.cfg["sensors"]["calcium"].update(enabled=False)))
    add("all trends learning", lambda t: [t.trend(n, [(8, 0.1)] * 2) for n in ("temp", "ph", "alkalinity", "salinity")])
    for name in health.MANUAL_TESTS:
        add(f"{name} test fresh", lambda t, n=name: t.test(n, 7, 14, 1, 12))
        add(f"{name} test due", lambda t, n=name: t.test(n, 7, 14, 9.5))
        add(f"{name} test overdue", lambda t, n=name: t.test(n, 7, 14, 30.5, 45))
        add(f"{name} test never logged", lambda t, n=name: t.test(n, 7, 14))
        add(f"{name} test at the usual pace", lambda t, n=name: t.test(n, None, None, 10))
    add("tests off", lambda t: (t.test("ph", 7, 14), t.cfg["manualTests"].update(enabled=False)))
    add("test dated by day only", lambda t: (t.test("ph", 7, 14), t.cfg["manualReadings"].update(
        ph=[{"id": "a", "value": 8, "date": "2026-09-08"}, {"id": "b", "value": None, "date": "2026-09-01"}])))
    add("job done", lambda t: t.job("water_change", 20))
    add("job due", lambda t: t.job("water_change", 24 * 9.5))
    add("job overdue", lambda t: t.job("water_change", 24 * 20.5))
    add("job never done", lambda t: t.job("water_change"))
    add("job only skipped", lambda t: (t.job("water_change", 5), t.cfg["maintenance"]["completions"]["water_change"][0].update(skipped=True)))
    add("job snoozed", lambda t: t.job("water_change", 24 * 40, snoozedUntil=ago(hours=-5)))
    add("snooze ran out", lambda t: t.job("water_change", 24 * 40, snoozedUntil=ago(hours=5)))
    add("jobs off", lambda t: (t.job("water_change"), t.cfg["maintenance"].update(enabled=False)))
    add("hourly job due", lambda t: t.job("rinse", 7.25, cadenceHours=6, criticalAfterHours=12))
    add("hourly job overdue", lambda t: t.job("rinse", 30, cadenceHours=6.5, criticalAfterHours=13))
    add("hourly job never done", lambda t: t.job("rinse", cadenceHours=6.5, criticalAfterHours=13))
    add("fixed day due", lambda t: t.job("bins", 24 * 5, scheduleMode="fixed", scheduleDays=[1]))
    add("fixed day missed", lambda t: t.job("bins", 24 * 25, scheduleMode="fixed", scheduleDays=[1]))
    add("fixed day done", lambda t: t.job("bins", 3, scheduleMode="fixed", scheduleDays=[2]))
    add("fixed job without a day", lambda t: t.job("bins", 3, scheduleMode="fixed"))
    add("fixed day of the month", lambda t: t.job("bins", scheduleMode="fixed", scheduleMonthDays=[3, 16]))
    add("whole-number keys sort first", lambda t: (t.cfg["equipment"].update({
        "zeta": {"label": "Zeta", "type": "heater", "armed": True, "switch_entity_id": "switch.zeta"},
        "10": {"label": "Ten", "type": "heater", "armed": True, "switch_entity_id": "switch.ten"},
        "2": {"label": "Two", "type": "heater", "armed": True, "switch_entity_id": "switch.two"}}),
        [t.states.update({f"switch.{n}": "unavailable"}) for n in ("zeta", "ten", "two")]))
    return out


LOSSES = _every_loss()


def _cultures_and_food(tank, dosed=6):
    """Jobs that run on another part's clock: a jar, the food shelf and a hatchery."""
    cfg = integration._normalise_core_config({
        **tank.cfg,
        "nps": {"enabled": True, "cultures": {"enabled": True, "jars": {"j1": {
            "name": "Rotifers", "species": "rotifer_l", "volumeL": 5, "state": {
                "startedAt": ago(days=20), "lastFedAt": ago(days=4), "lastHarvestAt": ago(days=6)}}}},
            "hatchery": {"vessels": {"v1": {"name": "One", "volumeL": 1, "state": {"hatchStartedAt": ago(hours=60)}}}}},
        "consumables": {"products": {"food": {
            "name": "Phyto", "category": "phyto", "bottleMl": 500, "remainingMl": 400, "openedAt": ago(days=2),
            "doseMl": 5, "doseEveryDays": 1, "lastDosedAt": ago(days=dosed)}}},
    })
    tank.cfg = cfg
    for task_id in ("culture_j1_feed", "culture_j1_harvest", "culture_j1_restart", "nps_dose_food",
                    "brine_hatch_harvest", "brine_hatch_start"):
        tank.job(task_id, 24 * 30)


def _wild(rng):
    """A tank with several things wrong at once."""
    tank = Tank(rng.choice(PROFILES), rng.sample(list(READINGS), rng.randint(0, 12)))
    for change in rng.sample(list(LOSSES.values()), rng.randint(1, 7)):
        try:
            change(tank)
        except KeyError:        # two changes that cannot both be true
            continue
    return tank


def _tanks():
    named = [(f"{name} [{profile}]", profile, change) for name, change in LOSSES.items() for profile in PROFILES]
    out = []
    for name, profile, change in named:
        tank = Tank(profile)
        change(tank)
        out.append((name, tank))
    for dosed in (0.5, 1.5, 6):
        clocks = Tank()
        _cultures_and_food(clocks, dosed)
        out.append((f"jobs on other clocks, dosed {dosed} days ago", clocks))
    rng = random.Random(20260916)
    out += [(f"wild {index}", _wild(rng)) for index in range(600)]
    return out


def _summaries(cfg):
    """What the panel would have been told by the parts that own a job's clock."""
    jars = ((cfg.get("nps") or {}).get("cultures") or {}).get("jars") or {}
    products = (cfg.get("consumables") or {}).get("products") or {}
    plans = nps_engine.hand_dose_plans(products, NOW, integration._awc_effective_tank_l(cfg), timezone.utc)
    vessels = []
    for vid in ((cfg.get("nps") or {}).get("hatchery") or {}).get("vessels") or {}:
        ids = dict(zip(("start", "harvest"), integration._nps_hatch_task_ids(str(vid))))
        vessels.append({"tasks": ids, "reminders": {
            kind: integration._nps_hatch_task_clock(cfg, task_id, NOW) or None for kind, task_id in ids.items()}})
    return ({"shelf": {"products": {pid: {"handDose": plan} for pid, plan in plans.items()}},
             "hatchery": {"vessels": vessels}},
            {"jars": [{"id": jid, "state": cultures_engine.culture_state(jar, NOW)} for jid, jar in jars.items()]})


def _both(tanks, series=()):
    """(panel's answers, integration's answers, panel's thinned points)."""
    payload = {"now": NOW.isoformat(), "sensorMeta": integration.MVP_SENSORS, "tanks": [], "series": list(series)}
    ours = []
    for _name, tank in tanks:
        cfg = tank.cfg
        hass = FakeHass(states=tank.states)
        low = {sid for sid, sensor in cfg["sensors"].items() if integration._sensor_low_suppressed(cfg, sensor, NOW)}
        food, cultures = _summaries(cfg)
        payload["tanks"].append({
            "config": cfg, "states": tank.states, "validation": integration._validate_config(hass, cfg),
            "lighting": {"configured": True, "lightsOnNow": not low}, "nps": food, "cultures": cultures,
            "trends": tank.trends})
        trends = {sid: health.analyse_trend(sid, cfg["sensors"][sid], data["points"], data["range"],
                                            health.tank_profile(cfg)) for sid, data in tank.trends.items()}
        ours.append({**integration._health_answer(hass, deepcopy(cfg), trends, NOW), "trends": trends})
    ran = subprocess.run(["node", os.path.join(_HERE, "_health_parity.mjs")], input=json.dumps(payload, default=str),
                         capture_output=True, text=True, timeout=120, check=False)
    assert ran.returncode == 0, ran.stderr[-2000:]
    theirs = json.loads(ran.stdout)
    return theirs["answers"], ours, theirs["points"]


COMPARED = ("score", "grade", "status", "cap", "categories", "topReason", "nextAction", "learning", "trends")


def test_the_panel_and_the_integration_agree_on_every_tank():
    tanks = _tanks()
    theirs, ours, _points = _both(tanks)
    wrong = []
    for (name, _tank), panel, mine in zip(tanks, theirs, ours, strict=True):
        for key in COMPARED:
            if key == "nextAction" and "Bins" in str(panel["topReason"]):
                continue        # a fixed-day job names its day in the browser's own language
            if panel[key] != mine[key]:
                wrong.append(f"{name}: {key}: panel {panel[key]!r}, integration {mine[key]!r}")
    assert not wrong, f"{len(wrong)} differences, first: " + " | ".join(wrong[:6])
    # The comparison is only worth as much as what it visited.
    assert {row["cap"] for row in theirs} == {None, 35, 45, 50, 60, 65, 70, 75}
    assert {row["status"] for row in theirs} == {"ok", "warning", "critical", "unknown"}
    assert {row["grade"] for row in theirs} == {"A", "B", "C", "D", "E", "—"}
    assert {t["status"] for row in theirs for t in row["trends"].values()} == {"learning", "context", "warning", "critical"}
    for name in ("life", "stability", "chemistry", "equipment", "maintenance", "confidence"):
        assert len({row["categories"][name] for row in theirs}) > 2, f"{name} hardly moved"


def test_a_score_on_an_exact_half_rounds_the_way_the_panel_rounds_it():
    # sps weighs chemistry at 0.25: six points off is 98.5, which Python alone calls 98.
    tank = Tank("sps")
    tank.sensor("ph", 8.35)
    theirs, ours, _points = _both([("half", tank)])
    assert theirs[0]["score"] == ours[0]["score"] == 99
    assert round(98.5) == 98 and health.js_round(98.5) == 99
    assert health.fixed(0.125, 2) == "0.13" and health.fixed(1.005, 2) == "1.00" and health.fixed(2.5, 0) == "3"


def test_the_history_is_thinned_to_the_same_points():
    hours = [{"start": (NOW - timedelta(hours=h)).timestamp(), "mean": 26 + (h % 7) / 10} for h in range(500)]
    odd = [{"start": NOW.timestamp(), "mean": None, "state": 8.5}, {"start": NOW.timestamp() - 9, "mean": None, "state": None,
            "max": None, "min": 3}, {"start": NOW.timestamp() - 5, "mean": None}]
    states = [{"last_updated": (NOW - timedelta(minutes=m)).isoformat(), "state": word}
              for m, word in enumerate(["8.1", "unavailable", "8.2 dKH", "", "unknown", "-0.5"] * 150)]
    series = [{"kind": "statistics", "rows": hours}, {"kind": "statistics", "rows": odd},
              {"kind": "history", "rows": states}, {"kind": "history", "rows": []}]
    _theirs, _ours, points = _both([], series)
    for panel, row in zip(points, series, strict=True):
        mine = (health.statistics_points if row["kind"] == "statistics" else health.history_points)(row["rows"])
        assert [(p["time"], p["value"]) for p in panel] == [(p["time"], p["value"]) for p in mine]
    assert len(points[0]) == 220 and len(points[2]) == 180


def test_an_unseen_tank_is_marked_so_nobody_reads_its_50_as_a_score():
    tank = Tank()
    LOSSES["every sensor silent"](tank)
    answer = integration._health_answer(FakeHass(states=tank.states), tank.cfg, {}, NOW)
    assert answer["seen"] is False and answer["score"] == 50 and answer["grade"] == "—"
    assert integration._health_answer(FakeHass(states=Tank().states), Tank().cfg, {}, NOW)["seen"] is True


def test_nothing_a_keeper_noted_reaches_the_answer():
    tank = Tank()
    tank.job("water_change", 24 * 20.5, notes="private words", steps=["private words"])
    answer = integration._health_answer(FakeHass(states=tank.states), tank.cfg, {}, NOW)
    assert answer["topReason"] == "Water change overdue"
    assert "private" not in json.dumps(answer)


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
