"""Unit tests for Mode Actions V2 — per-equipment timers, max-off safety caps, and
exit verification.

These exercise the REAL ``_async_apply_mode`` / scheduler / normalisation code with
Home Assistant stubbed (``_ha_stubs``) + faked (``_fake_ha``). ``install_scheduler``
swaps the point-in-time scheduler for a capturing fake so the timer callbacks can be
fired deterministically; ``_FakeServices`` mutates switch state on turn_on/off so the
on-fire re-checks behave like real HA.

Run standalone:  python3 tests/test_mode_equipment_timers.py
Or with pytest:  pytest tests/
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

sys.path.insert(0, _HERE)
import _ha_stubs  # noqa: E402

_ha_stubs.install()

sys.path.insert(0, os.path.join(_ROOT, "custom_components"))
import openreef as integration  # noqa: E402

from _fake_ha import FakeEntry, FakeHass, install_scheduler, run  # noqa: E402

CONF_SETTINGS = integration.CONF_SETTINGS


def _equip(profile, switch, armed=True, **extra):
    base = {"type": profile, "armed": armed, "switch_entity_id": switch}
    base.update(extra)
    return base


def _cfg(equipment, previews, timers=None, interlocks=None, **extra):
    """Build a config for timer-mechanics tests. Exit verification is disabled here so
    a single fire_all() pass exercises only the timer/cap callbacks (a dedicated test
    covers verification)."""
    cfg = {
        "equipment": equipment,
        "modePreviews": previews,
        "alerts": {"modeVerifyEnabled": False},
    }
    if timers is not None:
        cfg["modeEquipmentTimers"] = timers
    if interlocks is not None:
        cfg["interlocks"] = interlocks
    cfg.update(extra)
    return cfg


def _mode(entry):
    return entry.options[CONF_SETTINGS]["mode"]


def _has_call(calls, service, entity):
    return any(c.service == service and entity in c.data.values() for c in calls)


# --- Normalisation ----------------------------------------------------------

def test_normalise_clamps_floors_and_strips():
    cfg = {
        "modePreviews": {"feed": {"wave": "on", "rp": "off", "light": "unchanged"}},
        "modeEquipmentTimers": {
            "feed": {
                # cycle: onSeconds below the floor -> 10; offSeconds above max -> 86400
                "wave": {"enabled": True, "timerMode": "cycle", "onSeconds": 3, "offSeconds": 999999},
                # once with no hold -> degenerate -> disabled
                "rp": {"enabled": True, "timerMode": "once", "holdSeconds": 0},
                # preview "unchanged" -> stripped
                "light": {"enabled": True, "timerMode": "once", "holdSeconds": 30},
                # no preview at all -> stripped
                "ghost": {"enabled": True, "timerMode": "once", "holdSeconds": 30},
            }
        },
    }
    out = integration._normalise_core_config(cfg)
    timers = out["modeEquipmentTimers"]["feed"]
    assert "light" not in timers and "ghost" not in timers
    assert timers["wave"]["onSeconds"] == integration.MODE_EQUIPMENT_CYCLE_MIN_SECONDS
    assert timers["wave"]["offSeconds"] == integration.MODE_EQUIPMENT_TIMER_MAX_SECONDS
    assert timers["wave"]["enabled"] is True
    assert timers["rp"]["enabled"] is False


def test_normalise_keeps_valid_enabled_timer():
    # A freshly-enabled timer with a real duration must survive the save round-trip
    # (regression: the UI checkbox reverted when the backend stripped it).
    cfg = {
        "modePreviews": {"feed": {"wave": "on"}},
        "modeEquipmentTimers": {
            "feed": {"wave": {"enabled": True, "timerMode": "once", "holdSeconds": 60}}
        },
    }
    out = integration._normalise_core_config(cfg)
    assert out["modeEquipmentTimers"]["feed"]["wave"]["enabled"] is True
    assert out["modeEquipmentTimers"]["feed"]["wave"]["holdSeconds"] == 60


def test_normalise_running_clears_runtime_state():
    cfg = {
        "mode": {
            "active": "running",
            "equipmentTimers": {"wave": {"phase": "on", "action": "on"}},
            "maxOffTimers": {"rp": {"fireAt": "2026-01-01T00:00:00+00:00"}},
        }
    }
    out = integration._normalise_core_config(cfg)
    assert out["mode"]["equipmentTimers"] == {}
    assert out["mode"]["maxOffTimers"] == {}


def test_normalise_equipment_max_off_clamped():
    cfg = {"equipment": {"rp": _equip("return_pump", "switch.rp", maxOffSeconds=10**9)}}
    out = integration._normalise_core_config(cfg)
    assert out["equipment"]["rp"]["maxOffSeconds"] == integration.EQUIPMENT_MAX_OFF_MAX_SECONDS


# --- Single-shot (hold then revert to pre-mode state) -----------------------

def test_once_timer_drives_then_reverts():
    cfg = _cfg(
        {"wave": _equip("flow_pump", "switch.wave")},
        {"feed": {"wave": "on"}},
        {"feed": {"wave": {"enabled": True, "timerMode": "once", "holdSeconds": 60}}},
    )
    entry = FakeEntry(options={CONF_SETTINGS: cfg})
    hass = FakeHass(states={"switch.wave": "off"}, entries=[entry])
    sched = install_scheduler(integration)

    run(integration._async_apply_mode(hass, entry, "feed", None))
    assert _has_call(hass.services.calls, "turn_on", "switch.wave")  # driven immediately
    assert _mode(entry)["equipmentTimers"]["wave"]["phase"] == "hold"
    assert _mode(entry)["returnPlan"]["wave"] == "off"

    n = len(hass.services.calls)
    run(sched.fire_all())  # fire the hold -> revert to pre-mode "off"
    assert _has_call(hass.services.calls[n:], "turn_off", "switch.wave")
    assert _mode(entry)["equipmentTimers"]["wave"]["phase"] == "done"


# --- Repeating cycle --------------------------------------------------------

def test_cycle_toggles_and_rearms():
    cfg = _cfg(
        {"wave": _equip("flow_pump", "switch.wave")},
        {"feed": {"wave": "on"}},
        {"feed": {"wave": {"enabled": True, "timerMode": "cycle", "onSeconds": 30, "offSeconds": 30}}},
    )
    entry = FakeEntry(options={CONF_SETTINGS: cfg})
    hass = FakeHass(states={"switch.wave": "off"}, entries=[entry])
    sched = install_scheduler(integration)

    run(integration._async_apply_mode(hass, entry, "feed", None))
    assert _has_call(hass.services.calls, "turn_on", "switch.wave")
    assert _mode(entry)["equipmentTimers"]["wave"]["phase"] == "on"

    n = len(hass.services.calls)
    run(sched.fire_all())  # ON -> OFF, re-arm
    assert _has_call(hass.services.calls[n:], "turn_off", "switch.wave")
    assert _mode(entry)["equipmentTimers"]["wave"]["phase"] == "off"
    assert len(sched.pending()) >= 1  # re-armed for the next phase

    n2 = len(hass.services.calls)
    run(sched.fire_all())  # OFF -> ON again
    assert _has_call(hass.services.calls[n2:], "turn_on", "switch.wave")
    assert _mode(entry)["equipmentTimers"]["wave"]["phase"] == "on"


def test_cycle_from_off_action():
    # Cycle must work when the device's action is "off" too (e.g. a feed mode that
    # mostly keeps a pump off but pulses it on). Phase 1 = off, phase 2 = on.
    cfg = _cfg(
        {"wave": _equip("flow_pump", "switch.wave")},
        {"feed": {"wave": "off"}},
        {"feed": {"wave": {"enabled": True, "timerMode": "cycle", "onSeconds": 30, "offSeconds": 30}}},
    )
    entry = FakeEntry(options={CONF_SETTINGS: cfg})
    hass = FakeHass(states={"switch.wave": "on"}, entries=[entry])
    sched = install_scheduler(integration)

    run(integration._async_apply_mode(hass, entry, "feed", None))
    assert _has_call(hass.services.calls, "turn_off", "switch.wave")
    assert _mode(entry)["equipmentTimers"]["wave"]["phase"] == "off"

    n = len(hass.services.calls)
    run(sched.fire_all())  # off -> on
    assert _has_call(hass.services.calls[n:], "turn_on", "switch.wave")
    assert _mode(entry)["equipmentTimers"]["wave"]["phase"] == "on"

    n2 = len(hass.services.calls)
    run(sched.fire_all())  # on -> off
    assert _has_call(hass.services.calls[n2:], "turn_off", "switch.wave")
    assert _mode(entry)["equipmentTimers"]["wave"]["phase"] == "off"


# --- Start-delay staggering -------------------------------------------------

def test_start_delay_defers_action():
    cfg = _cfg(
        {
            "rp": _equip("return_pump", "switch.rp"),
            "sk": _equip("skimmer", "switch.sk"),
        },
        {"feed": {"rp": "off", "sk": "off"}},
        {"feed": {"sk": {"enabled": True, "timerMode": "once", "startDelaySeconds": 10, "holdSeconds": 60}}},
    )
    entry = FakeEntry(options={CONF_SETTINGS: cfg})
    hass = FakeHass(states={"switch.rp": "on", "switch.sk": "on"}, entries=[entry])
    sched = install_scheduler(integration)

    run(integration._async_apply_mode(hass, entry, "feed", None))
    # rp (no timer) fires immediately; sk (10s start delay) is only scheduled
    assert _has_call(hass.services.calls, "turn_off", "switch.rp")
    assert not any("switch.sk" in c.data.values() for c in hass.services.calls)
    assert _mode(entry)["equipmentTimers"]["sk"]["phase"] == "delay"

    run(sched.fire_all())  # the delay elapses -> sk turns off
    assert _has_call(hass.services.calls, "turn_off", "switch.sk")
    assert _mode(entry)["equipmentTimers"]["sk"]["phase"] == "hold"


# --- Safety guard re-applied on a timer fire --------------------------------

def test_safety_guard_blocks_timer_fire():
    cfg = _cfg(
        {
            "rp": _equip("return_pump", "switch.rp"),
            "ato": _equip("ato", "switch.ato"),
        },
        {"feed": {"ato": "on"}},
        {"feed": {"ato": {"enabled": True, "timerMode": "once", "startDelaySeconds": 5, "holdSeconds": 30}}},
        interlocks={"atoBlockWhenReturnPumpOff": True},
    )
    entry = FakeEntry(options={CONF_SETTINGS: cfg})
    # Return pump ON at apply time, so the guard passes and the timer is scheduled.
    hass = FakeHass(states={"switch.rp": "on", "switch.ato": "off"}, entries=[entry])
    sched = install_scheduler(integration)

    run(integration._async_apply_mode(hass, entry, "feed", None))
    assert _mode(entry)["equipmentTimers"]["ato"]["phase"] == "delay"

    hass.states.set("switch.rp", "off")  # return pump now off -> ATO turn-on unsafe
    n = len(hass.services.calls)
    run(sched.fire_all())
    assert not _has_call(hass.services.calls[n:], "turn_on", "switch.ato")
    assert _mode(entry)["equipmentTimers"]["ato"]["phase"] == "done"


# --- Mode change cancels timers and reverts ---------------------------------

def test_mode_change_cancels_timers_and_reverts():
    cfg = _cfg(
        {"wave": _equip("flow_pump", "switch.wave")},
        {"feed": {"wave": "on"}},
        {"feed": {"wave": {"enabled": True, "timerMode": "cycle", "onSeconds": 30, "offSeconds": 30}}},
    )
    entry = FakeEntry(options={CONF_SETTINGS: cfg})
    hass = FakeHass(states={"switch.wave": "off"}, entries=[entry])
    sched = install_scheduler(integration)

    run(integration._async_apply_mode(hass, entry, "feed", None))
    assert len(sched.pending()) >= 1

    n = len(hass.services.calls)
    run(integration._async_apply_mode(hass, entry, "running", None))
    assert _has_call(hass.services.calls[n:], "turn_off", "switch.wave")  # reverted
    assert _mode(entry)["equipmentTimers"] == {}
    assert len(sched.pending()) == 0  # cycle cancelled


# --- Restart re-arm ---------------------------------------------------------

def test_restart_rearms_from_persisted_state():
    past = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    cfg = _cfg(
        {"wave": _equip("flow_pump", "switch.wave")},
        {"feed": {"wave": "on"}},
        {"feed": {"wave": {"enabled": True, "timerMode": "cycle", "onSeconds": 30, "offSeconds": 30}}},
    )
    cfg["mode"] = {
        "active": "feed",
        "startedAt": "",
        "expiresAt": "",
        "autoReturn": False,
        "returnPlan": {"wave": "off"},
        "equipmentTimers": {
            "wave": {
                "timerMode": "cycle",
                "phase": "on",
                "action": "on",
                "nextFireAt": past,
                "onSeconds": 30,
                "offSeconds": 30,
                "holdSeconds": 0,
            }
        },
        "maxOffTimers": {},
    }
    entry = FakeEntry(options={CONF_SETTINGS: cfg})
    hass = FakeHass(states={"switch.wave": "on"}, entries=[entry])
    sched = install_scheduler(integration)

    run(
        integration._async_schedule_equipment_timers(
            hass, entry, integration._config_from_entry(entry)
        )
    )
    assert len(sched.pending()) == 1  # re-armed despite a past nextFireAt

    run(sched.fire_all())  # phase "on" -> toggle off
    assert _has_call(hass.services.calls, "turn_off", "switch.wave")
    assert _mode(entry)["equipmentTimers"]["wave"]["phase"] == "off"


# --- "unchanged" preview + enabled timer is a no-op -------------------------

def test_unchanged_preview_timer_is_noop():
    cfg = _cfg(
        {"light": _equip("lighting", "switch.light")},
        {"feed": {"light": "unchanged"}},
        {"feed": {"light": {"enabled": True, "timerMode": "once", "holdSeconds": 30}}},
    )
    entry = FakeEntry(options={CONF_SETTINGS: cfg})
    hass = FakeHass(states={"switch.light": "on"}, entries=[entry])
    sched = install_scheduler(integration)

    run(integration._async_apply_mode(hass, entry, "feed", None))
    assert not any("switch.light" in c.data.values() for c in hass.services.calls)
    assert _mode(entry)["equipmentTimers"] == {}
    assert len(sched.pending()) == 0


# --- Exit verification ------------------------------------------------------

def test_verify_flags_stuck_device():
    cfg = {
        "equipment": {"heater": _equip("heater", "switch.heater")},
        "modePreviews": {"feed": {"heater": "off"}},
        "alerts": {
            "modeVerifyEnabled": True,
            "modeStuckNotify": True,
            "modeVerifyDelaySeconds": 5,
        },
    }
    entry = FakeEntry(options={CONF_SETTINGS: cfg})
    hass = FakeHass(states={"switch.heater": "on"}, entries=[entry])
    sched = install_scheduler(integration)

    run(integration._async_apply_mode(hass, entry, "feed", None))
    # Simulate a stranded device: the heater bounces back on after we drove it off.
    hass.states.set("switch.heater", "on")

    run(sched.fire_all())  # fire the read-back verification
    assert any(
        c.domain == "persistent_notification"
        and c.service == "create"
        and c.data.get("notification_id") == "openreef_mode_verify"
        for c in hass.services.calls
    )


def test_verify_silent_when_devices_match():
    cfg = {
        "equipment": {"heater": _equip("heater", "switch.heater")},
        "modePreviews": {"feed": {"heater": "off"}},
        "alerts": {"modeVerifyEnabled": True, "modeStuckNotify": True},
    }
    entry = FakeEntry(options={CONF_SETTINGS: cfg})
    hass = FakeHass(states={"switch.heater": "on"}, entries=[entry])
    sched = install_scheduler(integration)

    run(integration._async_apply_mode(hass, entry, "feed", None))
    run(sched.fire_all())  # heater actually went off -> no stuck notification
    assert not any(
        c.data.get("notification_id") == "openreef_mode_verify"
        for c in hass.services.calls
        if c.domain == "persistent_notification"
    )


# --- Max-off safety cap -----------------------------------------------------

def test_max_off_cap_force_restores():
    cfg = _cfg(
        {"rp": _equip("return_pump", "switch.rp", maxOffSeconds=600)},
        {"feed": {"rp": "off"}},
    )
    entry = FakeEntry(options={CONF_SETTINGS: cfg})
    hass = FakeHass(states={"switch.rp": "on"}, entries=[entry])
    sched = install_scheduler(integration)

    run(integration._async_apply_mode(hass, entry, "feed", None))
    assert _has_call(hass.services.calls, "turn_off", "switch.rp")
    assert "rp" in _mode(entry)["maxOffTimers"]
    assert len(sched.pending()) == 1  # the cap timer

    n = len(hass.services.calls)
    run(sched.fire_all())  # cap elapses -> force back on
    assert _has_call(hass.services.calls[n:], "turn_on", "switch.rp")
    assert _mode(entry)["maxOffTimers"] == {}


def test_max_off_cap_cancelled_on_return():
    cfg = _cfg(
        {"rp": _equip("return_pump", "switch.rp", maxOffSeconds=600)},
        {"feed": {"rp": "off"}},
    )
    entry = FakeEntry(options={CONF_SETTINGS: cfg})
    hass = FakeHass(states={"switch.rp": "on"}, entries=[entry])
    sched = install_scheduler(integration)

    run(integration._async_apply_mode(hass, entry, "feed", None))
    assert "rp" in _mode(entry)["maxOffTimers"]

    run(integration._async_apply_mode(hass, entry, "running", None))
    assert _mode(entry)["maxOffTimers"] == {}
    assert len(sched.pending()) == 0


# --- an ATO on its own schedule waits for that schedule ------------------------

def _scheduled_ato(minutes_to_window, **extra):
    """An ATO that Maintenance switches off, with two-minute windows every hour."""
    entry = FakeEntry(options={CONF_SETTINGS: integration._normalise_core_config(_cfg(
        {"ato1": _equip("ato", "switch.ato", label="Top-off", **extra)},
        {"maintenance": {"ato1": "off"}},
        interlocks={"atoDutyCycleEnabled": True},
    ))})
    _window_starts(entry, minutes_to_window)
    hass = FakeHass(states={"switch.ato": "on"}, entries=[entry])
    return entry, hass


def _window_starts(entry, in_minutes):
    anchor = integration.dt_util.now() + timedelta(minutes=in_minutes)
    entry.options[CONF_SETTINGS]["interlocks"].update(
        atoDutyCycleAnchorTime=anchor.strftime("%H:%M"),
        atoDutyCycleIntervalMinutes=60, atoDutyCycleOnSeconds=120)


def _duty(hass, entry, target):
    run(integration._async_set_ato_duty_cycle_state(hass, entry, target, f"window-{target}", "started"))


def _messages(entry, text):
    return [row["message"] for row in entry.options[CONF_SETTINGS]["activity"] if text in row["message"]]


def test_the_max_off_limit_leaves_an_ato_off_outside_its_schedule_window():
    sched = install_scheduler(integration)
    entry, hass = _scheduled_ato(30, maxOffSeconds=600)
    run(integration._async_apply_mode(hass, entry, "maintenance", None))
    run(sched.fire_all())
    assert hass.states.get("switch.ato").state == "off"
    assert len(_messages(entry, "Top-off is past its max-off limit")) == 1
    # The schedule has it back, so its next window tops up although Maintenance is still on,
    # and the end of that window switches it off.
    run(sched.fire_all())
    assert len(_messages(entry, "Top-off is past its max-off limit")) == 1, "said once"
    _duty(hass, entry, "on")
    assert hass.states.get("switch.ato").state == "on"
    _duty(hass, entry, "off")
    assert hass.states.get("switch.ato").state == "off"


def test_the_max_off_limit_restores_a_scheduled_ato_inside_its_window():
    sched = install_scheduler(integration)
    entry, hass = _scheduled_ato(0, maxOffSeconds=600)
    run(integration._async_apply_mode(hass, entry, "maintenance", None))
    run(sched.fire_all())
    assert hass.states.get("switch.ato").state == "on"
    _duty(hass, entry, "off")
    assert hass.states.get("switch.ato").state == "off", "the window's end still counts"


def test_the_schedule_leaves_an_ato_alone_until_its_max_off_limit_passes():
    install_scheduler(integration)
    entry, hass = _scheduled_ato(0, maxOffSeconds=600)
    run(integration._async_apply_mode(hass, entry, "maintenance", None))
    _duty(hass, entry, "on")
    assert hass.states.get("switch.ato").state == "off"


def test_the_max_off_limit_restores_the_ato_when_its_schedule_is_switched_off():
    sched = install_scheduler(integration)
    entry, hass = _scheduled_ato(30, maxOffSeconds=600)
    run(integration._async_apply_mode(hass, entry, "maintenance", None))
    run(sched.fire_all())
    assert hass.states.get("switch.ato").state == "off"
    entry.options[CONF_SETTINGS]["interlocks"]["atoDutyCycleEnabled"] = False
    run(integration._async_schedule_max_off_timers(hass, entry))
    run(sched.fire_all())
    assert hass.states.get("switch.ato").state == "on"


def test_a_restart_delay_leaves_an_ato_to_a_schedule_switched_on_since():
    sched = install_scheduler(integration)
    entry, hass = _scheduled_ato(30, powerOnDelaySeconds=120)
    entry.options[CONF_SETTINGS]["interlocks"]["atoDutyCycleEnabled"] = False
    run(integration._async_apply_mode(hass, entry, "maintenance", None))
    run(integration._async_apply_mode(hass, entry, "running", None))
    entry.options[CONF_SETTINGS]["interlocks"]["atoDutyCycleEnabled"] = True
    run(sched.fire_all())
    assert hass.states.get("switch.ato").state == "off"


def test_the_end_of_a_mode_leaves_an_ato_to_its_schedule():
    for extra in ({}, {"powerOnDelaySeconds": 120}, {"type": ""}):
        sched = install_scheduler(integration)
        entry, hass = _scheduled_ato(30, **extra)
        run(integration._async_apply_mode(hass, entry, "maintenance", None))
        run(integration._async_apply_mode(hass, entry, "running", None))
        run(sched.fire_all())
        assert hass.states.get("switch.ato").state == "off", extra


# --- tiny standalone runner -------------------------------------------------

def _main() -> int:
    tests = sorted(
        (name, obj)
        for name, obj in globals().items()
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


# --- The mode block is server-owned on save ---------------------------------

def test_preserve_runtime_mode_edges():
    preserve = integration._preserve_runtime_mode
    # Nothing stored / junk shapes: the incoming payload is left alone.
    payload = {"mode": {"active": "feed"}}
    preserve(None, payload)
    assert payload["mode"]["active"] == "feed"
    preserve({"mode": "not-a-dict"}, payload)
    assert payload["mode"]["active"] == "feed"
    # A stored block always replaces the client's — including a missing one.
    empty = {}
    preserve({"mode": {"active": "feed", "returnPlan": {"air": "off"}}}, empty)
    assert empty["mode"]["returnPlan"] == {"air": "off"}


def test_settings_save_never_clobbers_the_live_mode_or_its_return_plan():
    """Reece's air pump, end to end. Bubble scrubbing turns the air pump on and
    the skimmer off; a settings save from a snapshot fetched BEFORE the mode was
    applied used to wipe the captured return plan; re-applying the mode then
    recaptured the plan from the already-switched equipment, and Return to
    Running faithfully restored the mode's own states — air pump never off.
    The mode block is runtime state: a client save must never write it."""
    import copy as _copy
    from _fake_ha import FakeConnection

    cfg = _cfg(
        {"air": _equip("air_pump", "switch.air"), "sk": _equip("skimmer", "switch.sk")},
        {"feed": {"air": "on", "sk": "off"}},
    )
    entry = FakeEntry(options={CONF_SETTINGS: cfg})
    hass = FakeHass(states={"switch.air": "off", "switch.sk": "on"}, entries=[entry])
    install_scheduler(integration)

    # The panel fetched its copy while Running — before any mode was applied.
    stale = _copy.deepcopy(entry.options[CONF_SETTINGS])

    run(integration._async_apply_mode(hass, entry, "feed", None))
    assert _mode(entry)["returnPlan"] == {"air": "off", "sk": "on"}, "plan captures pre-mode states"

    # The stale settings save mid-mode: edits stick, the mode block does not.
    stale["alerts"]["modeVerifyEnabled"] = True  # the user's actual edit
    conn = FakeConnection()
    run(integration.websocket_save_config(hass, conn, {"id": 1, "config": stale}))
    assert not conn.errors
    saved = entry.options[CONF_SETTINGS]
    assert saved["alerts"]["modeVerifyEnabled"] is True, "the edit the user made must save"
    assert saved["mode"]["active"] == "feed", "the live mode must survive the save"
    assert saved["mode"]["returnPlan"] == {"air": "off", "sk": "on"}, "the return plan must survive the save"

    # Re-applying the mode must keep the ORIGINAL captures (equipment is now in
    # its in-mode states; recapturing them was the corruption).
    run(integration._async_apply_mode(hass, entry, "feed", None))
    assert _mode(entry)["returnPlan"] == {"air": "off", "sk": "on"}

    # And Return to Running restores the pre-mode truth.
    hass.services.calls.clear()
    run(integration._async_apply_mode(hass, entry, "running", None))
    assert _has_call(hass.services.calls, "turn_off", "switch.air"), "air pump must turn back off"
    assert _has_call(hass.services.calls, "turn_on", "switch.sk"), "skimmer must turn back on"
    assert _mode(entry)["returnPlan"] == {}


if __name__ == "__main__":
    raise SystemExit(_main())
