"""Dose trust for pumps that run for a time (standard heads and smart plugs).

A stepper is calibrated in steps per ml; a standard (brushed) head and a
smart-plug pump are calibrated in ml per second. Both kinds get the same
checks: calibration age, drift between calibrations, a refill without a
prime, and sync trouble. A pump with no calibration in its own unit still
reads "Not calibrated" and its scheduled dosing stays blocked.

Also here: the runtime fields a dosing save must carry (a smart-plug prime),
the advisor's shared daily dose surviving a save, and a stale panel's save
not undoing a newer calibration or prime.

Run standalone:  python3 tests/test_pump_trust.py
Or with pytest:  pytest tests/
"""

from __future__ import annotations

import os
import sys
from copy import deepcopy
from datetime import datetime, timedelta, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

sys.path.insert(0, _HERE)
import _ha_stubs  # noqa: E402

_ha_stubs.install()

sys.path.insert(0, os.path.join(_ROOT, "custom_components"))
import openreef as integration  # noqa: E402
from openreef import dosing  # noqa: E402

from _fake_ha import FakeConnection, FakeEntry, FakeHass, install_scheduler, run  # noqa: E402

CONF_SETTINGS = integration.CONF_SETTINGS
NOW_LOCAL = datetime(2026, 1, 1, 12, 0, 0)
NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

STEPPER = "openreef_esphome_stepper"
STANDARD = "openreef_esphome_brushed"
SMART_PLUG = "ha_switch_timed"
FLOW_DRIVERS = (STANDARD, SMART_PLUG)


class _FixedDt:
    def now(self):
        return NOW_LOCAL

    def utcnow(self):
        return NOW

    def as_local(self, value):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)

    def as_utc(self, value):
        return self.as_local(value)

    def __getattr__(self, name):
        return _ha_stubs._Universal()


integration.dt_util = _FixedDt()


def _iso(days_ago=0.0, hours_ago=0.0):
    return (NOW - timedelta(days=days_ago, hours=hours_ago)).isoformat()


def _wall(days_ago):
    """A stamp against the wall clock, which the dosing tick reads."""
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def _pump(driver, **over):
    flow = driver in FLOW_DRIVERS
    entities = {"powerSwitch": "switch.pump"} if driver == SMART_PLUG else {
        "enabledSwitch": "switch.pump_enabled",
        "haSuspendSwitch": "switch.pump_suspend",
        "primeButton": "button.pump_prime",
        "dosedTodaySensor": "sensor.pump_dosed_today",
    }
    ch = {
        "name": "Pump", "chemical": "food", "enabled": True,
        "driver": {"type": driver, "entities": entities},
        "schedule": {"enabled": True, "mlPerDay": 20, "mode": "doses", "dosesPerDay": 4,
                     "windowStart": "00:00", "windowEnd": "00:00"},
        "guards": {},
        "reservoir": {"volumeMl": 1000, "remainingMl": 500, "lowThresholdMl": 100},
        "calibration": ({"mlPerS": 1.5, "measuredMl": 45.0} if flow
                        else {"stepsPerMl": 11851, "measuredMl": 27.0}),
        "sync": {"state": "synced"},
        "state": {}, "wear": {},
    }
    ch["calibration"]["calibratedAt"] = _iso(days_ago=3)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(ch.get(key), dict):
            ch[key].update(value)
        else:
            ch[key] = value
    return ch


def _entry(channel, **dosing_extra):
    cfg = {"dosing": {"enabled": True, "channels": {"pump": channel}, **dosing_extra}}
    return FakeEntry(options={CONF_SETTINGS: integration._normalise_core_config(cfg)})


def _saved(entry):
    return entry.options[CONF_SETTINGS]["dosing"]["channels"]["pump"]


def _hass(entry, **states):
    base = {"switch.pump": "off", "switch.pump_enabled": "off", "switch.pump_suspend": "off",
            "button.pump_prime": "idle", "sensor.pump_dosed_today": "0.0"}
    return FakeHass(states={**base, **states}, entries=[entry])


def _notes(hass):
    return [str(c.data) for c in hass.services.calls
            if c.domain == "persistent_notification" and c.service == "create"]


# --------------------------------------------------------------------------- #
# 1. The trust check reads the calibration the pump actually has
# --------------------------------------------------------------------------- #
def test_a_calibrated_flow_pump_is_trusted():
    for driver in FLOW_DRIVERS:
        out = dosing.integrity(_pump(driver), NOW)
        assert out == {"status": "ok", "reasons": []}, (driver, out)


def test_an_uncalibrated_pump_still_says_so_and_stays_blocked():
    for driver in (STEPPER, *FLOW_DRIVERS):
        unit = "mlPerS" if driver in FLOW_DRIVERS else "stepsPerMl"
        ch = _pump(driver, calibration={unit: 0})
        assert dosing.integrity(ch, NOW) == {"status": "untrusted", "reasons": ["Not calibrated."]}, driver
        codes = [r["code"] for r in dosing.guard_reasons(ch, {}, 720, False, NOW)]
        assert "not_calibrated" in codes, driver


def test_the_other_drivers_unit_never_counts_as_a_calibration():
    # A figure left behind by a change of pump type is not this pump's calibration.
    for driver in FLOW_DRIVERS:
        ch = _pump(driver, calibration={"mlPerS": 0, "stepsPerMl": 11851})
        assert dosing.integrity(ch, NOW)["status"] == "untrusted", driver
        assert "not_calibrated" in [r["code"] for r in dosing.guard_reasons(ch, {}, 720, False, NOW)]
    stepper = _pump(STEPPER, calibration={"stepsPerMl": 0, "mlPerS": 1.5})
    assert dosing.integrity(stepper, NOW)["status"] == "untrusted"
    assert "not_calibrated" in [r["code"] for r in dosing.guard_reasons(stepper, {}, 720, False, NOW)]


def test_an_old_flow_calibration_is_flagged():
    for driver in FLOW_DRIVERS:
        out = dosing.integrity(_pump(driver, calibration={"calibratedAt": _iso(days_ago=90)}), NOW)
        assert out["status"] == "attention", driver
        assert any("90 days old" in reason for reason in out["reasons"]), out


def test_drift_between_flow_calibrations_is_flagged():
    for driver in FLOW_DRIVERS:
        steady = _pump(driver, calibration={"history": [
            {"mlPerS": 1.5, "calibratedAt": _iso(days_ago=3)},
            {"mlPerS": 1.45, "calibratedAt": _iso(days_ago=40)}]})
        assert dosing.integrity(steady, NOW)["status"] == "ok", driver
        drifted = _pump(driver, calibration={"history": [
            {"mlPerS": 1.5, "calibratedAt": _iso(days_ago=3)},
            {"mlPerS": 1.2, "calibratedAt": _iso(days_ago=40)}]})
        out = dosing.integrity(drifted, NOW)
        assert out["status"] == "attention", driver
        assert any("differ by more than 10%" in reason for reason in out["reasons"]), out


def test_stepper_drift_still_reads_steps():
    drifted = _pump(STEPPER, calibration={"history": [
        {"stepsPerMl": 11851, "calibratedAt": _iso(days_ago=3)},
        {"stepsPerMl": 9000, "calibratedAt": _iso(days_ago=40)}]})
    assert dosing.integrity(drifted, NOW)["status"] == "attention"


def test_a_flow_pump_refilled_without_a_prime_is_flagged():
    for driver in FLOW_DRIVERS:
        out = dosing.integrity(_pump(driver, reservoir={"refilledAt": _iso(hours_ago=1)}), NOW)
        assert out["status"] == "attention", driver
        assert any("without re-priming" in reason for reason in out["reasons"]), out
        primed = _pump(driver, reservoir={"refilledAt": _iso(hours_ago=1), "primedAt": _iso()})
        assert dosing.integrity(primed, NOW)["status"] == "ok", driver


def test_a_flow_pump_with_sync_trouble_is_flagged():
    for state in ("failed", "drift"):
        out = dosing.integrity(_pump(STANDARD, sync={"state": state}), NOW)
        assert out["status"] == "attention", state
        assert any("diverged" in reason for reason in out["reasons"]), out


def test_the_summary_carries_the_flow_calibration():
    for driver in FLOW_DRIVERS:
        entry = dosing.summary({"pump": _pump(driver)}, {}, NOW)["pump"]
        assert entry["integrity"]["status"] == "ok", driver
        assert entry["calibration"]["mlPerS"] == 1.5, driver
        assert "not_calibrated" not in [g["code"] for g in entry["guards"]], driver


def test_an_old_flow_calibration_sends_the_recalibrate_notice():
    old = _pump(STANDARD, calibration={"calibratedAt": _wall(90)})
    entry = _entry(old)
    hass = _hass(entry)
    install_scheduler(integration)
    run(integration._async_dosing_tick(hass, entry))
    notes = [note for note in _notes(hass) if "Recalibrate doser" in note]
    assert len(notes) == 1, _notes(hass)
    assert "90 days old" in notes[0]
    assert "30 s" in notes[0] and "100-revolution" not in notes[0], notes[0]


def test_an_uncalibrated_flow_pump_gets_no_recalibrate_notice():
    # calibratedAt with no rate in the pump's unit is not a calibration to age.
    bare = _pump(STANDARD, calibration={"mlPerS": 0, "stepsPerMl": 11851,
                                        "calibratedAt": _wall(90)})
    entry = _entry(bare)
    hass = _hass(entry)
    install_scheduler(integration)
    run(integration._async_dosing_tick(hass, entry))
    assert not [note for note in _notes(hass) if "Recalibrate doser" in note]


def test_a_stepper_keeps_its_recalibrate_wording():
    entry = _entry(_pump(STEPPER, chemical="alk", calibration={"calibratedAt": _wall(90)}))
    hass = _hass(entry)
    install_scheduler(integration)
    run(integration._async_dosing_tick(hass, entry))
    notes = [note for note in _notes(hass) if "Recalibrate doser" in note]
    assert len(notes) == 1 and "100-revolution" in notes[0], _notes(hass)


# --------------------------------------------------------------------------- #
# 2. A smart-plug pump's prime is kept
# --------------------------------------------------------------------------- #
def _prime(hass, entry):
    conn = FakeConnection()
    run(integration.websocket_dosing_prime(hass, conn, {"id": 1, "channel_id": "pump", "seconds": 5}))
    return conn


def test_a_smart_plug_prime_is_kept_and_clears_the_refill_flag():
    entry = _entry(_pump(SMART_PLUG, reservoir={"refilledAt": _iso(hours_ago=1)}))
    hass = _hass(entry)
    install_scheduler(integration)
    assert dosing.integrity(_saved(entry), NOW)["status"] == "attention"
    conn = _prime(hass, entry)
    assert not conn.error_codes, conn.error_codes
    assert hass.states.get("switch.pump").state == "on", "the prime burst must have run"
    saved = _saved(entry)
    assert saved["reservoir"]["primedAt"], "the prime stamp was dropped by the save"
    out = dosing.integrity(saved, datetime.now(timezone.utc))
    assert not any("without re-priming" in reason for reason in out["reasons"]), out


def test_a_refused_smart_plug_prime_stamps_nothing():
    entry = _entry(_pump(SMART_PLUG, reservoir={"refilledAt": _iso(hours_ago=1)}))
    hass = _hass(entry, **{"switch.pump": "on"})  # already on: the run is refused
    install_scheduler(integration)
    conn = _prime(hass, entry)
    assert conn.error_codes == ["not_started"], conn.error_codes
    assert not _saved(entry)["reservoir"]["primedAt"]


def _burst(hass, entry):
    conn = FakeConnection()
    run(integration.websocket_dosing_calibrate_start(hass, conn, {"id": 1, "channel_id": "pump"}))
    return conn


def _dose(hass, entry, ml):
    conn = FakeConnection()
    run(integration.websocket_dosing_dose_now(hass, conn, {"id": 1, "channel_id": "pump", "ml": ml}))
    return conn


def test_the_30_s_burst_runs_a_smart_plug_pump_for_30_s():
    # The button answered "Unknown error" and the pump never ran.
    entry = _entry(_pump(SMART_PLUG, calibration={"mlPerS": 0}))
    hass = _hass(entry)
    install_scheduler(integration)
    conn = _burst(hass, entry)
    assert not conn.errors, conn.errors
    assert hass.states.get("switch.pump").state == "on"
    state = _saved(entry)["state"]
    ran = datetime.fromisoformat(state["haRunEndsAt"]) - datetime.fromisoformat(state["haRunStartedAt"])
    assert ran == timedelta(seconds=30)
    assert state["haRunTargetMl"] == 0, "a calibration burst is never counted as a dose"


def test_every_name_the_integration_uses_is_there():
    # The burst's length was used and never imported, which only shows when the
    # button is pressed. This reads every function without running any.
    import builtins
    import dis
    from types import CodeType

    def codes(code):
        yield code
        for const in code.co_consts:
            if isinstance(const, CodeType):
                yield from codes(const)

    from openreef import cultures, health, mixing, nps
    for module in (integration, dosing, cultures, health, mixing, nps):
        with open(module.__file__, encoding="utf-8") as source:
            top = compile(source.read(), module.__file__, "exec")
        missing = sorted({
            f"{op.argval} in {code.co_name}" for code in codes(top) for op in dis.get_instructions(code)
            if op.opname == "LOAD_GLOBAL" and op.argval not in vars(module) and not hasattr(builtins, op.argval)})
        assert not missing, (module.__name__, missing)


def test_a_timed_run_that_does_not_start_says_why():
    # All of these used to read "Bind the pump switch entity first".
    water_change = {"automaticWaterChange": {"enabled": True, "state": {"status": "draining"}}}
    unbound = {"driver": {"entities": {"powerSwitch": ""}}}
    cases = [
        ("already on", {}, {}, {"switch.pump": "on"}, "is already on"),
        ("not answering", {}, {}, {"switch.pump": "unavailable"}, "is not answering"),
        ("not bound", unbound, {}, {}, "Bind the pump switch entity first"),
        ("kalkwasser", {"chemical": "kalk"}, {}, {}, "own safety limits"),
        ("a water change", {}, water_change, {}, "water change is running"),
        ("shared", {}, {"mixingStation": {"switches": {"mixPumpA": {"switchEntity": "switch.pump"}}}}, {},
         "switch.pump is shared by dosing pump Pump and mixing pump 1. Give each its own"),
    ]
    for what, over, extra, states, words in cases:
        for press in (_prime, _burst):
            pump = _pump(SMART_PLUG)
            for key, value in over.items():
                pump[key] = {**pump[key], **value} if isinstance(value, dict) else value
            cfg = {"dosing": {"enabled": True, "channels": {"pump": pump}}, **deepcopy(extra)}
            entry = FakeEntry(options={CONF_SETTINGS: integration._normalise_core_config(cfg)})
            hass = _hass(entry, **states)
            install_scheduler(integration)
            conn = press(hass, entry)
            assert conn.error_codes == ["not_started"], (what, conn.errors, conn.results)
            assert words in conn.errors[0].message, (what, conn.errors[0].message)
            assert not [c for c in hass.services.calls if c.service == "turn_on"], what


def test_a_manual_dose_that_does_not_start_says_why():
    entry = _entry(_pump(SMART_PLUG, state={"haDoseDate": NOW_LOCAL.strftime("%Y-%m-%d"), "haDosedTodayMl": 22}))
    hass = _hass(entry)
    install_scheduler(integration)
    conn = _dose(hass, entry, 10)
    assert conn.error_codes == ["not_started"], (conn.errors, conn.results)
    assert "10 ml would go over today's limit of 25 ml (22 ml dosed so far today)" in conn.errors[0].message, (
        conn.errors[0].message)
    assert hass.states.get("switch.pump").state == "off"


def test_a_firmware_prime_that_cannot_be_sent_stamps_nothing():
    # The prime button is unavailable: no press goes out, so the refill is
    # still unprimed and the card must go on saying so.
    for driver in (STANDARD, STEPPER):
        entry = _entry(_pump(driver, reservoir={"refilledAt": _iso(hours_ago=1)}))
        hass = _hass(entry, **{"button.pump_prime": "unavailable"})
        install_scheduler(integration)
        conn = _prime(hass, entry)
        assert conn.error_codes, f"{driver}: the press was not refused"
        assert not [call for call in hass.services.calls if call.domain == "button"], driver
        saved = _saved(entry)
        assert not saved["reservoir"]["primedAt"], f"{driver}: stamped a prime that never ran"
        out = dosing.integrity(saved, datetime.now(timezone.utc))
        assert any("without re-priming" in reason for reason in out["reasons"]), (driver, out)


def test_a_firmware_prime_that_is_sent_is_stamped():
    for driver in (STANDARD, STEPPER):
        entry = _entry(_pump(driver, reservoir={"refilledAt": _iso(hours_ago=1)}))
        hass = _hass(entry)
        install_scheduler(integration)
        conn = _prime(hass, entry)
        assert not conn.error_codes, (driver, conn.error_codes)
        assert [call for call in hass.services.calls if call.domain == "button"], driver
        assert _saved(entry)["reservoir"]["primedAt"], driver


def test_a_dosing_save_never_winds_a_prime_back():
    # A pass holding an older snapshot saves after a prime landed.
    entry = _entry(_pump(SMART_PLUG, reservoir={"primedAt": _iso(days_ago=2)}))
    hass = _hass(entry)
    stale = integration._config_from_entry(entry)
    fresh = integration._config_from_entry(entry)
    newer = _iso(hours_ago=1)
    fresh["dosing"]["channels"]["pump"]["reservoir"]["primedAt"] = newer

    async def scenario():
        async with integration._awc_lock(hass), integration._dosing_lock(hass):
            await integration._async_save_config(hass, entry, fresh)
        await integration._async_dosing_save(hass, entry, stale)

    run(scenario())
    assert _saved(entry)["reservoir"]["primedAt"] == newer


def test_a_dosing_save_leaves_a_concurrent_refill_alone():
    # The refill owns refilledAt and the ledger; a prime saved across it adds
    # only its own stamp, and the refill (newer) still asks for a prime.
    entry = _entry(_pump(SMART_PLUG, reservoir={"remainingMl": 200}))
    hass = _hass(entry)
    stale = integration._config_from_entry(entry)
    fresh = integration._config_from_entry(entry)
    refilled = datetime.now(timezone.utc).isoformat()
    fresh["dosing"]["channels"]["pump"]["reservoir"].update({"remainingMl": 1000, "refilledAt": refilled})
    stale["dosing"]["channels"]["pump"]["reservoir"]["primedAt"] = _iso(hours_ago=1)

    async def scenario():
        async with integration._awc_lock(hass), integration._dosing_lock(hass):
            await integration._async_save_config(hass, entry, fresh)
        await integration._async_dosing_save(hass, entry, stale)

    run(scenario())
    reservoir = _saved(entry)["reservoir"]
    assert reservoir["remainingMl"] == 1000 and reservoir["refilledAt"] == refilled
    assert reservoir["primedAt"] == _iso(hours_ago=1)
    assert dosing.reservoir_state(reservoir, 20, datetime.now(timezone.utc))["refillWithoutReprime"] is True


# --------------------------------------------------------------------------- #
# A stale panel's save cannot undo a newer calibration or prime
# --------------------------------------------------------------------------- #
def _stale_panel_save(hass, entry, stale_blob):
    conn = FakeConnection()
    run(integration.websocket_save_config(hass, conn, {"id": 1, "config": stale_blob}))
    return conn


def test_a_stale_panel_save_keeps_a_newer_flow_calibration_and_prime():
    for driver in FLOW_DRIVERS:
        entry = _entry(_pump(driver, enabled=False, calibration={"mlPerS": 0, "calibratedAt": ""}))
        hass = _hass(entry)
        panel_blob = deepcopy(entry.options[CONF_SETTINGS])  # the panel loaded before calibration

        stored = integration._config_from_entry(entry)
        channel = stored["dosing"]["channels"]["pump"]
        stamp = datetime.now(timezone.utc).isoformat()
        channel["calibration"].update({
            "mlPerS": 1.5, "measuredMl": 45.0, "calibratedAt": stamp,
            "history": [{"mlPerS": 1.5, "measuredMl": 45.0, "calibratedAt": stamp}]})
        channel["reservoir"].update({"refilledAt": _iso(hours_ago=2), "primedAt": stamp})

        async def land():
            async with integration._awc_lock(hass), integration._dosing_lock(hass):
                await integration._async_save_config(hass, entry, stored)

        run(land())
        conn = _stale_panel_save(hass, entry, panel_blob)
        assert not conn.error_codes, (driver, conn.error_codes)
        saved = _saved(entry)
        assert saved["calibration"]["mlPerS"] == 1.5, driver
        assert saved["calibration"]["calibratedAt"] == stamp, driver
        assert saved["calibration"]["history"][0]["mlPerS"] == 1.5, driver
        assert saved["reservoir"]["primedAt"] == stamp, driver
        assert dosing.integrity(saved, datetime.now(timezone.utc))["status"] == "ok", driver


# --------------------------------------------------------------------------- #
# 3. The advisor's shared daily dose survives a save
# --------------------------------------------------------------------------- #
def _system(**system):
    return integration._normalise_core_config({"dosing": {"system": system}})["dosing"]["system"]


def test_the_shared_daily_dose_is_kept():
    assert _system(sharedDailyDoseMl=42.5)["sharedDailyDoseMl"] == 42.5
    assert _system(sharedDailyDoseMl="12")["sharedDailyDoseMl"] == 12.0
    assert _system()["sharedDailyDoseMl"] == 0.0


def test_a_junk_shared_daily_dose_falls_back_to_none():
    assert _system(sharedDailyDoseMl=-5)["sharedDailyDoseMl"] == 0.0
    assert _system(sharedDailyDoseMl="lots")["sharedDailyDoseMl"] == 0.0
    assert _system(sharedDailyDoseMl=None)["sharedDailyDoseMl"] == 0.0


def test_every_default_advisor_field_survives_a_save():
    defaults = integration.DEFAULT_CORE_CONFIG["dosing"]["system"]
    assert sorted(_system()) == sorted(defaults)


def test_the_shared_daily_dose_survives_a_panel_save_and_reload():
    entry = _entry(_pump(STEPPER, chemical="alk", enabled=False))
    hass = _hass(entry)
    blob = deepcopy(entry.options[CONF_SETTINGS])
    blob["dosing"]["system"]["sharedDailyDoseMl"] = 37.5
    conn = _stale_panel_save(hass, entry, blob)
    assert not conn.error_codes, conn.error_codes
    reloaded = integration._config_from_entry(entry)
    assert reloaded["dosing"]["system"]["sharedDailyDoseMl"] == 37.5


def _main() -> int:
    tests = sorted(
        (name, obj) for name, obj in globals().items()
        if name.startswith("test_") and callable(obj)
    )
    passed = 0
    failed = []
    for name, fn in tests:
        try:
            fn()
            passed += 1
            print(f"  PASS  {name}")
        except Exception as exc:  # noqa: BLE001
            failed.append(name)
            print(f"  FAIL  {name}: {type(exc).__name__}: {exc}")
    print(f"\n{passed}/{len(tests)} passed", "" if not failed else f"— FAILED: {', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(_main())
