"""Automated NPS system — Stage A: the consumables (bottle) engine, its
normaliser, the WS ledger commands, and the food-chemical dosing hooks.

Covers: nps.py pure maths (runway forecast honesty, fail-closed expiry, low
grading), _normalise_nps_config (schema ownership, caps, junk tolerance), the
consumable_* WS handlers against the fake HA, the dosing_reset_reservoir →
bottle "transfer" debit bridge, and the food chemical joining the livefood
freshness guard.

Run standalone:  python3 tests/test_nps.py
Or with pytest:  pytest tests/
"""

from __future__ import annotations

import os
import sys
from copy import deepcopy as _deepcopy
from datetime import datetime, timedelta, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

sys.path.insert(0, _HERE)
import _ha_stubs  # noqa: E402

_ha_stubs.install()

sys.path.insert(0, os.path.join(_ROOT, "custom_components"))
import openreef as integration  # noqa: E402
from openreef import dosing, nps  # noqa: E402

from _fake_ha import FakeConnection, FakeEntry, FakeHass, run  # noqa: E402

CONF_SETTINGS = integration.CONF_SETTINGS
NOW = datetime(2026, 8, 13, 12, 0, 0, tzinfo=timezone.utc)


def _iso(dt):
    return dt.isoformat()


def _product(**over):
    product = {
        "name": "Phyto", "brand": "AlgaeBarn", "category": "phyto",
        "bottleMl": 1000.0, "remainingMl": 500.0, "lowThresholdMl": 0.0,
        "openedAt": _iso(NOW - timedelta(days=2)), "shelfLifeDaysOpened": 28.0,
        "refrigerated": True, "stirDaily": True,
        "particleUmMin": 1.0, "particleUmMax": 10.0,
        "notes": "", "createdAt": _iso(NOW - timedelta(days=2)),
        "history": [],
    }
    product.update(over)
    return product


# --------------------------------------------------------------------------- #
# nps.py — pure maths
# --------------------------------------------------------------------------- #
def test_runway_none_without_history():
    state = nps.consumable_state(_product(), NOW)
    assert state["usageMlPerDay"] is None
    assert state["daysUntilEmpty"] is None      # no guess, ever


def test_runway_averages_over_observed_span():
    history = [
        {"at": _iso(NOW - timedelta(days=2)), "ml": 10, "kind": "dose"},
        {"at": _iso(NOW - timedelta(days=1)), "ml": 10, "kind": "pump"},
        {"at": _iso(NOW - timedelta(days=1)), "ml": 400, "kind": "refill"},  # supply, not demand
        {"at": _iso(NOW - timedelta(days=40)), "ml": 999, "kind": "dose"},   # outside window
    ]
    state = nps.consumable_state(_product(history=history), NOW)
    # 20 ml over an observed 2-day span = 10 ml/day; 500 remaining → 50 days.
    assert state["usageMlPerDay"] == 10.0
    assert state["daysUntilEmpty"] == 50.0


def test_transfer_counts_as_demand():
    history = [{"at": _iso(NOW - timedelta(hours=12)), "ml": 250, "kind": "transfer"}]
    assert nps.usage_ml_per_day(_product(history=history), NOW) == 250.0


def test_low_auto_threshold_is_ten_percent():
    assert nps.consumable_state(_product(remainingMl=99), NOW)["low"] is True
    assert nps.consumable_state(_product(remainingMl=101), NOW)["low"] is False
    # explicit threshold wins over the auto 10%
    state = nps.consumable_state(_product(remainingMl=180, lowThresholdMl=200), NOW)
    assert state["low"] is True


def test_expiry_fail_closed_and_shelf_stable():
    assert nps.expiry_state(_product(shelfLifeDaysOpened=0), NOW)["status"] == "fresh"
    assert nps.expiry_state(_product(openedAt=""), NOW)["status"] == "expired"  # unknown age
    assert nps.expiry_state(_product(openedAt=_iso(NOW - timedelta(days=27))), NOW)["status"] == "aging"
    assert nps.expiry_state(_product(openedAt=_iso(NOW - timedelta(days=29))), NOW)["status"] == "expired"


def test_shelf_summary_counts():
    products = {
        "ok": _product(),
        "low": _product(remainingMl=50),
        "old": _product(openedAt=_iso(NOW - timedelta(days=40))),
        "junk": "not-a-dict",
    }
    shelf = nps.shelf_summary(products, NOW)
    assert shelf["count"] == 3
    assert shelf["lowCount"] == 1
    assert shelf["expiredCount"] == 1


# --------------------------------------------------------------------------- #
# Normaliser — schema ownership
# --------------------------------------------------------------------------- #
def test_normalise_defaults():
    config = integration._normalise_core_config({})
    assert config["nps"]["enabled"] is False
    assert config["nps"]["feedExchange"]["enabled"] is False
    assert config["consumables"] == {"products": {}}


def test_normalise_product_clamps():
    config = integration._normalise_core_config({
        "consumables": {"products": {
            "phyto": {
                "name": "Phyto", "category": "not-a-category",
                "bottleMl": 1000, "remainingMl": 5000,          # over-full → clamped
                "history": [
                    {"at": "x", "ml": 5, "kind": "dose"},
                    {"at": "x", "ml": 5, "kind": "nonsense"},   # kind coerced to dose
                    "junk",
                ],
            },
            "junk": "not-a-dict",
        }},
    })
    products = config["consumables"]["products"]
    assert set(products) == {"phyto"}
    phyto = products["phyto"]
    assert phyto["category"] == "other"
    assert phyto["remainingMl"] == 1000
    assert [h["kind"] for h in phyto["history"]] == ["dose", "dose"]


def test_normalise_product_cap():
    raw = {str(i): {"name": f"P{i}"} for i in range(80)}
    config = integration._normalise_core_config({"consumables": {"products": raw}})
    assert len(config["consumables"]["products"]) == integration.CONSUMABLES_MAX_PRODUCTS


def test_food_chemical_and_bridge_fields_survive():
    config = integration._normalise_core_config({
        "dosing": {"channels": {
            "phyto_pump": {
                "name": "Phyto", "chemical": "food",
                "reservoir": {"volumeMl": 500, "productId": "phyto", "productIsBottle": True},
            },
        }},
    })
    channel = config["dosing"]["channels"]["phyto_pump"]
    assert channel["chemical"] == "food"                       # not coerced to "other"
    assert channel["reservoir"]["productId"] == "phyto"
    assert channel["reservoir"]["productIsBottle"] is True
    assert channel["reservoir"]["shelfLifeDays"] == 0          # shelf-stable by default


def test_channel_cap_is_32():
    raw = {f"ch{i}": {"name": f"C{i}", "chemical": "food"} for i in range(40)}
    config = integration._normalise_core_config({"dosing": {"channels": raw}})
    assert len(config["dosing"]["channels"]) == 32


# --------------------------------------------------------------------------- #
# Freshness guard — food joins livefood (opt-in via shelfLifeDays)
# --------------------------------------------------------------------------- #
def test_food_freshness_guard_opt_in():
    base = {
        "enabled": True, "chemical": "food",
        "schedule": {"enabled": True, "mlPerDay": 10, "mode": "doses", "dosesPerDay": 4},
        "guards": {}, "state": {},
        "driver": {"type": "openreef_esphome_stepper", "entities": {"reservoirLowSensor": "b.low"}},
    }
    stale = dict(base, reservoir={"volumeMl": 500, "remainingMl": 400,
                                  "shelfLifeDays": 2, "mixedAt": ""})
    codes = [r["code"] for r in dosing.guard_reasons(stale, {}, 720, False, NOW)]
    assert "stale_food" in codes                                # fail-closed once opted in

    shelf_stable = dict(base, reservoir={"volumeMl": 500, "remainingMl": 400,
                                         "shelfLifeDays": 0, "mixedAt": ""})
    codes = [r["code"] for r in dosing.guard_reasons(shelf_stable, {}, 720, False, NOW)]
    assert "stale_food" not in codes                            # 0 = never expires


# --------------------------------------------------------------------------- #
# WS handlers — ledger operations against the fake HA
# --------------------------------------------------------------------------- #
def _entry(products=None, channels=None):
    cfg = {
        "nps": {"enabled": True},
        "consumables": {"products": products or {}},
    }
    if channels:
        cfg["dosing"] = {"channels": channels}
    return FakeEntry(options={CONF_SETTINGS: cfg})


def _saved_products(entry):
    return entry.options[CONF_SETTINGS]["consumables"]["products"]


def test_ws_log_dose_decrements_and_logs():
    entry = _entry({"phyto": _product()})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_consumable_log_dose(
        hass, conn, {"id": 1, "product_id": "phyto", "ml": 25}))
    assert not conn.errors
    saved = _saved_products(entry)["phyto"]
    assert saved["remainingMl"] == 475.0
    assert saved["history"][-1]["kind"] == "dose"
    assert saved["history"][-1]["ml"] == 25


def test_ws_log_dose_unknown_product_errors():
    entry = _entry({})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_consumable_log_dose(
        hass, conn, {"id": 1, "product_id": "ghost", "ml": 5}))
    assert conn.error_codes == ["unknown_product"]


def test_ws_refill_new_bottle_restarts_expiry_clock():
    stale_open = _iso(NOW - timedelta(days=40))
    entry = _entry({"phyto": _product(remainingMl=10, openedAt=stale_open)})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_consumable_refill(
        hass, conn, {"id": 1, "product_id": "phyto"}))
    saved = _saved_products(entry)["phyto"]
    assert saved["remainingMl"] == 1000.0
    assert saved["openedAt"] != stale_open                      # clock restarted
    assert saved["history"][-1]["kind"] == "refill"


def test_ws_refill_top_up_keeps_opened_clock_and_clamps():
    opened = _iso(NOW - timedelta(days=3))
    entry = _entry({"phyto": _product(remainingMl=900, openedAt=opened)})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_consumable_refill(
        hass, conn, {"id": 1, "product_id": "phyto", "ml": 500}))
    saved = _saved_products(entry)["phyto"]
    assert saved["remainingMl"] == 1000.0                       # clamped to the bottle
    assert saved["openedAt"] == opened                          # same bottle, same clock


def test_ws_delete_removes_product():
    entry = _entry({"phyto": _product()})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_consumable_delete(
        hass, conn, {"id": 1, "product_id": "phyto"}))
    assert _saved_products(entry) == {}


def test_ws_nps_summary_shape():
    entry = _entry({"phyto": _product(remainingMl=50)})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    assert not conn.errors
    payload = conn.results[-1].payload
    assert payload["enabled"] is True
    assert payload["shelf"]["lowCount"] == 1
    assert payload["library"]                                    # seeded presets present
    assert "phyto" in payload["categories"]


def test_reset_reservoir_debits_linked_bottle_as_transfer():
    channels = {
        "phyto_pump": {
            "name": "Phyto pump", "chemical": "food", "enabled": True,
            "reservoir": {"volumeMl": 400, "remainingMl": 100,
                          "productId": "phyto", "productIsBottle": False},
        },
    }
    entry = _entry({"phyto": _product(remainingMl=800)}, channels=channels)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_dosing_reset_reservoir(
        hass, conn, {"id": 1, "channel_id": "phyto_pump"}))
    assert not conn.errors
    saved = _saved_products(entry)["phyto"]
    # 400 ml reservoir refilled from 100 ml remaining = 300 ml poured from the bottle.
    assert saved["remainingMl"] == 500.0
    assert saved["history"][-1]["kind"] == "transfer"
    assert saved["history"][-1]["ml"] == 300


def test_reset_reservoir_bottle_is_reservoir_not_double_debited():
    channels = {
        "phyto_pump": {
            "name": "Phyto pump", "chemical": "food", "enabled": True,
            "reservoir": {"volumeMl": 400, "remainingMl": 100,
                          "productId": "phyto", "productIsBottle": True},
        },
    }
    entry = _entry({"phyto": _product(remainingMl=800)}, channels=channels)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_dosing_reset_reservoir(
        hass, conn, {"id": 1, "channel_id": "phyto_pump"}))
    # Doses debit the bottle live in that mode — a refill must not also debit it.
    assert _saved_products(entry)["phyto"]["remainingMl"] == 800.0


# --------------------------------------------------------------------------- #
# Stage B — feed-exchange engine maths
# --------------------------------------------------------------------------- #
def test_feed_exchange_owed_includes_chaser():
    # 30 ml brine + 200 ml line-flush chaser: BOTH entered the tank, both owed.
    assert nps.feed_exchange_owed(0, 30, 200, 2000) == (230.0, 0.0)


def test_feed_exchange_owed_cap_reports_dropped():
    owed, dropped = nps.feed_exchange_owed(1900, 30, 200, 2000)
    assert owed == 2000.0
    assert dropped == 130.0


def test_feed_exchange_batch_rules():
    assert nps.feed_exchange_batch(100, 150, 2000) == 0.0        # below the minimum
    assert nps.feed_exchange_batch(500, 150, 2000) == 500.0      # drain it all
    assert nps.feed_exchange_batch(5000, 150, 2000) == 2000.0    # per-run cap
    assert nps.feed_exchange_batch(500, 150, 2000, waste_headroom_ml=300) == 300.0
    assert nps.feed_exchange_batch(500, 150, 2000, waste_headroom_ml=100) == 0.0


def test_hatch_prime_state():
    assert nps.hatch_prime_state(_iso(NOW - timedelta(hours=6)), NOW)["status"] == "prime"
    fading = nps.hatch_prime_state(_iso(NOW - timedelta(hours=30)), NOW)
    assert fading["status"] == "fading"
    assert fading["primeLeftHours"] == 0.0
    assert fading["enriched"] is False and fading["window"] == "yolk"
    assert nps.hatch_prime_state("", NOW)["status"] == "unknown"


def test_an_enriched_batch_is_gut_loaded_not_depleted():
    """Reece, 0.7.89: the yolk clock condemned the batch the app had just told
    him to gut-load. Loaded 22 h ago, soak finished 2 h ago -> fed, not fading."""
    loaded = _iso(NOW - timedelta(hours=22))
    soaked = _iso(NOW - timedelta(hours=2))
    st = nps.hatch_prime_state(loaded, NOW, soaked)
    assert st["status"] == "gutloaded"          # NOT "fading"
    assert st["enriched"] is True and st["window"] == "boost"
    assert st["ageHours"] == 22.0               # the load age is still reported
    assert st["primeLeftHours"] == 10.0         # 12 h room hold, 2 h spent
    assert st["windowHours"] == nps.ENRICH_SHELF_H_ROOM


def test_the_boost_has_its_own_ending_and_the_fridge_extends_it():
    loaded = _iso(NOW - timedelta(hours=40))
    soaked = _iso(NOW - timedelta(hours=20))
    warm = nps.hatch_prime_state(loaded, NOW, soaked)
    assert warm["status"] == "boost_fading"     # 20 h > 12 h room hold
    assert warm["primeLeftHours"] == 0.0
    assert warm["soakAgeHours"] == 20.0
    cold = nps.hatch_prime_state(loaded, NOW, soaked, refrigerated=True)
    assert cold["status"] == "gutloaded"        # <10 C holds the HUFAs
    assert cold["primeLeftHours"] == 28.0
    # No soak stamp = never enriched: the yolk clock still rules.
    assert nps.hatch_prime_state(loaded, NOW, "")["status"] == "fading"


def test_instar_two_delay_follows_the_temperature():
    warm = nps.instar_two_delay_hours(28.0)
    assert warm["available"] is True and warm["hours"] == nps.INSTAR_II_HOURS
    cool = nps.instar_two_delay_hours(26.4)      # Reece's bench
    assert cool["hours"] > warm["hours"]
    assert nps.instar_two_delay_hours(2.0)["hours"] <= nps.INSTAR_II_DELAY_MAX_H
    assert nps.instar_two_delay_hours(None)["available"] is False


def test_normalise_feed_exchange():
    config = integration._normalise_core_config({})
    fx = config["nps"]["feedExchange"]
    assert fx["enabled"] is False
    assert fx["minDrainMl"] == 150
    assert fx["maxOwedMl"] == 2000
    assert fx["state"]["owedMl"] == 0
    clamped = integration._normalise_core_config({
        "nps": {"feedExchange": {"minDrainMl": 5, "maxOwedMl": 999999,
                                 "state": {"owedMl": -50}}},
    })["nps"]["feedExchange"]
    assert clamped["minDrainMl"] == 10
    assert clamped["maxOwedMl"] == 20000
    assert clamped["state"]["owedMl"] == 0


# --------------------------------------------------------------------------- #
# Stage B — orchestration against the fake HA
# --------------------------------------------------------------------------- #
def _fx_entry(owed=500.0, fx_over=None, awc_over=None):
    awc = {
        "enabled": True,
        "pumps": {
            "drain": {"switchEntity": "switch.drain", "mlPerS": 10.0,
                      "exchangeFactor": 1.0, "spinUpMl": 0.0},
            "fill": {"switchEntity": "switch.fill", "mlPerS": 10.0},
        },
        "reservoirs": {"fresh": {"capacityLitres": 25},
                       "waste": {"capacityLitres": 25, "filledMl": 0}},
        "safety": {"floodMissingAcknowledged": True},
        "state": {"status": "idle"},
    }
    for key, value in (awc_over or {}).items():
        if isinstance(value, dict) and isinstance(awc.get(key), dict):
            awc[key].update(value)
        else:
            awc[key] = value
    fx = {"enabled": True, "channelId": "brine", "minDrainMl": 150,
          "maxOwedMl": 2000, "state": {"owedMl": owed}}
    fx.update(fx_over or {})
    cfg = {
        "nps": {"enabled": True, "feedExchange": fx},
        "automaticWaterChange": awc,
        "consumables": {"products": {}},
        # The linked channel has to exist (0.7.132): a link to a channel that
        # is gone is no link, and the normaliser says so.
        "dosing": {"channels": {"brine": {"name": "Live brine", "chemical": "livefood", "enabled": True}}},
    }
    return FakeEntry(options={CONF_SETTINGS: cfg})


def _fx_state(entry):
    return entry.options[CONF_SETTINGS]["nps"]["feedExchange"]["state"]


def test_accrue_banks_dose_plus_chaser_and_credits_fill_ledger():
    entry = _fx_entry(owed=0.0)
    hass = FakeHass(entries=[entry])
    run(integration._async_nps_feed_exchange_accrue(hass, entry, "brine", 30.0, 200.0))
    assert _fx_state(entry)["owedMl"] == 230.0
    ledger = entry.options[CONF_SETTINGS]["automaticWaterChange"]["ledger"]
    assert abs(ledger["cumulativeFilledL"] - 0.03) < 1e-9   # the dose; chaser credits separately


def test_accrue_ignores_disabled_and_other_channels():
    entry = _fx_entry(owed=0.0)
    hass = FakeHass(entries=[entry])
    run(integration._async_nps_feed_exchange_accrue(hass, entry, "kalk_pump", 30.0, 0.0))
    assert _fx_state(entry)["owedMl"] == 0.0
    entry2 = _fx_entry(owed=0.0, fx_over={"enabled": False})
    hass2 = FakeHass(entries=[entry2])
    run(integration._async_nps_feed_exchange_accrue(hass2, entry2, "brine", 30.0, 0.0))
    assert _fx_state(entry2)["owedMl"] == 0.0


def test_accrue_cap_records_dropped():
    entry = _fx_entry(owed=1900.0)
    hass = FakeHass(entries=[entry])
    run(integration._async_nps_feed_exchange_accrue(hass, entry, "brine", 30.0, 200.0))
    state = _fx_state(entry)
    assert state["owedMl"] == 2000.0
    assert state["droppedMl"] == 130.0


def test_matched_drain_full_cycle():
    from _fake_ha import install_scheduler
    entry = _fx_entry(owed=500.0)
    hass = FakeHass(states={"switch.drain": "off", "switch.fill": "off"}, entries=[entry])
    scheduler = install_scheduler(integration)
    now_local = datetime(2026, 8, 13, 14, 0, 0)

    async def scenario():
        started = await integration._async_nps_matched_drain_maybe(hass, entry, now_local)
        assert started is True
        assert hass.states.get("switch.drain").state == "on"
        state = _fx_state(entry)
        assert state["drainTargetMl"] == 500.0
        assert state["drainStartedAt"]
        # A checkpoint before the deadline keeps monitoring; finish at the
        # persisted deadline, after confirming the pump remained on.
        assert await scheduler.fire_all() == 1
        assert hass.states.get("switch.drain").state == "on"
        _fx_state(entry)["drainEndsAt"] = (datetime.now(timezone.utc) - timedelta(milliseconds=10)).isoformat()
        assert await scheduler.fire_all() == 1
        assert hass.states.get("switch.drain").state == "off"
        state = _fx_state(entry)
        assert state["owedMl"] == 0.0
        assert state["lastDrainMl"] == 500.0
        assert state["drainStartedAt"] == ""
        awc = entry.options[CONF_SETTINGS]["automaticWaterChange"]
        assert awc["reservoirs"]["waste"]["filledMl"] == 500.0
        assert abs(awc["ledger"]["cumulativeDrainedL"] - 0.5) < 1e-9

    run(scenario())


def test_matched_drain_blocked_by_leak_records_reason():
    entry = _fx_entry(owed=500.0, awc_over={"safety": {"leakEntity": "binary_sensor.leak"}})
    hass = FakeHass(states={"switch.drain": "off", "binary_sensor.leak": "on"}, entries=[entry])
    started = run(integration._async_nps_matched_drain_maybe(
        hass, entry, datetime(2026, 8, 13, 14, 0, 0)))
    assert started is False
    assert hass.states.get("switch.drain").state == "off"
    assert _fx_state(entry)["lastBlockedReason"] == "leak"


def test_matched_drain_waits_below_minimum_and_when_busy():
    entry = _fx_entry(owed=100.0)   # below the 150 ml minimum
    hass = FakeHass(states={"switch.drain": "off"}, entries=[entry])
    assert run(integration._async_nps_matched_drain_maybe(
        hass, entry, datetime(2026, 8, 13, 14, 0, 0))) is False
    busy = _fx_entry(owed=500.0, awc_over={"state": {"status": "draining"}})
    hass2 = FakeHass(states={"switch.drain": "off"}, entries=[busy])
    assert run(integration._async_nps_matched_drain_maybe(
        hass2, busy, datetime(2026, 8, 13, 14, 0, 0))) is False
    assert hass2.states.get("switch.drain").state == "off"


def test_orphaned_drain_recovery_latches_unknown_volume_without_replaying():
    entry = _fx_entry(owed=500.0)
    started_at = datetime.now(timezone.utc) - timedelta(seconds=30)
    _fx_state(entry).update({
        "drainStartedAt": started_at.isoformat(),
        "drainEndsAt": (started_at + timedelta(seconds=50)).isoformat(),
        "drainTargetMl": 500.0,
    })
    hass = FakeHass(states={"switch.drain": "on"}, entries=[entry])
    run(integration._async_nps_recover_orphaned_drain(hass, entry))
    assert hass.states.get("switch.drain").state == "off"
    state = _fx_state(entry)
    # HA downtime cannot distinguish an early power cut from a running pump.
    # Cancel pending drainage without inventing a measured volume.
    assert state["lastDrainMl"] == 0
    assert state["owedMl"] == 0
    assert state["droppedMl"] == 500
    assert state["drainStartedAt"] == ""
    waste = entry.options[CONF_SETTINGS]["automaticWaterChange"]["reservoirs"]["waste"]
    assert waste["filledMl"] == 0
    assert entry.options[CONF_SETTINGS]["automaticWaterChange"]["state"]["status"] == "fault"
    assert not entry.options[CONF_SETTINGS]["nps"]["feedExchange"]["enabled"]


def test_awc_start_blocked_while_matched_drain_runs():
    from _fake_ha import install_scheduler
    entry = _fx_entry(owed=500.0)
    hass = FakeHass(states={"switch.drain": "off", "switch.fill": "off"}, entries=[entry])
    scheduler = install_scheduler(integration)

    async def scenario():
        assert await integration._async_nps_matched_drain_maybe(
            hass, entry, datetime(2026, 8, 13, 14, 0, 0)) is True
        started, reasons = await integration._async_awc_start(
            hass, entry, 2.0, "batch_sequential", True, None)
        assert started is False
        assert any(r["code"] == "busy" for r in reasons)
        await scheduler.fire_all()   # let the drain finish cleanly

    run(scenario())


# --------------------------------------------------------------------------- #
# Stage C — feed truce (UV/ozone/skimmer pause after food doses)
# --------------------------------------------------------------------------- #
def _truce_entry(enabled=True, equipment=None, truce_state=None):
    cfg = {
        "nps": {
            "enabled": True,
            "truce": {"enabled": enabled, "uvOffMinutes": 120,
                      "ozoneOffMinutes": 120, "skimmerOffMinutes": 45,
                      "state": truce_state or {}},
        },
        "equipment": equipment or {
            "uv1": {"armed": True, "type": "uv", "switch_entity_id": "switch.uv"},
            "skim1": {"armed": True, "type": "skimmer", "switch_entity_id": "switch.skimmer"},
            "uv_unarmed": {"armed": False, "type": "uv", "switch_entity_id": "switch.uv2"},
        },
    }
    return FakeEntry(options={CONF_SETTINGS: cfg})


def _truce_state(entry):
    return entry.options[CONF_SETTINGS]["nps"]["truce"]["state"]


def test_truce_engage_pauses_armed_on_equipment_only():
    entry = _truce_entry()
    hass = FakeHass(states={"switch.uv": "on", "switch.uv2": "on", "switch.skimmer": "off"},
                    entries=[entry])
    run(integration._async_nps_truce_engage(hass, entry))
    assert hass.states.get("switch.uv").state == "off"
    assert hass.states.get("switch.uv2").state == "on"        # unarmed: untouched
    state = _truce_state(entry)
    assert state["uv"]["turnedOff"] == ["switch.uv"]
    assert state["uv"]["restoreAt"]
    # The skimmer was already off (keeper's choice) — never claimed.
    assert state.get("skimmer", {}).get("turnedOff", []) == []


def test_truce_engage_noop_when_disabled():
    entry = _truce_entry(enabled=False)
    hass = FakeHass(states={"switch.uv": "on"}, entries=[entry])
    run(integration._async_nps_truce_engage(hass, entry))
    assert hass.states.get("switch.uv").state == "on"


def test_truce_tick_restores_when_due_and_only_claimed_entities():
    past = _iso(datetime.now(timezone.utc) - timedelta(minutes=1))
    entry = _truce_entry(truce_state={
        "uv": {"restoreAt": past, "turnedOff": ["switch.uv"]},
    })
    hass = FakeHass(states={"switch.uv": "off", "switch.skimmer": "off"}, entries=[entry])
    run(integration._async_nps_truce_tick(hass, entry))
    assert hass.states.get("switch.uv").state == "on"
    assert hass.states.get("switch.skimmer").state == "off"   # never claimed, never touched
    state = _truce_state(entry)
    assert state["uv"]["turnedOff"] == []
    assert state["uv"]["restoreAt"] == ""


def test_truce_tick_waits_until_due_but_restores_if_disabled():
    future = _iso(datetime.now(timezone.utc) + timedelta(minutes=30))
    entry = _truce_entry(truce_state={
        "uv": {"restoreAt": future, "turnedOff": ["switch.uv"]},
    })
    hass = FakeHass(states={"switch.uv": "off"}, entries=[entry])
    run(integration._async_nps_truce_tick(hass, entry))
    assert hass.states.get("switch.uv").state == "off"        # window still open
    disabled = _truce_entry(enabled=False, truce_state={
        "uv": {"restoreAt": future, "turnedOff": ["switch.uv"]},
    })
    hass2 = FakeHass(states={"switch.uv": "off"}, entries=[disabled])
    run(integration._async_nps_truce_tick(hass2, disabled))
    assert hass2.states.get("switch.uv").state == "on"        # disabled mid-hold ⇒ restore now


def test_truce_repeat_dose_extends_window():
    entry = _truce_entry(truce_state={
        "uv": {"restoreAt": _iso(datetime.now(timezone.utc) + timedelta(minutes=5)),
               "turnedOff": ["switch.uv"]},
    })
    hass = FakeHass(states={"switch.uv": "off"}, entries=[entry])
    run(integration._async_nps_truce_engage(hass, entry))
    # switch.uv is off so nothing new is claimed, but a fresh ON dose elsewhere
    # in the profile would extend; simulate the extend path with the uv back on:
    hass.states.set("switch.uv", "on")
    before = _truce_state(entry)["uv"]["restoreAt"]
    run(integration._async_nps_truce_engage(hass, entry))
    after = _truce_state(entry)["uv"]["restoreAt"]
    assert after > before                                      # pushed out to now+120 min


def test_uv_profile_alias_normalises():
    assert integration._normalise_equipment_profile("uv sterilizer") == "uv"
    assert integration._normalise_equipment_profile("Ozone") == "ozone"


# --------------------------------------------------------------------------- #
# Stage C — ha_switch_timed generic pump driver
# --------------------------------------------------------------------------- #
def _ha_channel(**over):
    ch = {
        "name": "Phyto pump", "chemical": "food", "enabled": True,
        "driver": {"type": "ha_switch_timed", "entities": {"powerSwitch": "switch.pump"}},
        "schedule": {"enabled": True, "mlPerDay": 20, "mode": "doses", "dosesPerDay": 4,
                     "windowStart": "00:00", "windowEnd": "00:00",
                     "night": {"enabled": False}},
        "guards": {},
        "calibration": {"mlPerS": 1.0, "spinUpMl": 0.0},
        "reservoir": {"volumeMl": 1000, "remainingMl": 500, "shelfLifeDays": 0},
        "state": {}, "wear": {},
    }
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(ch.get(key), dict):
            ch[key].update(value)
        else:
            ch[key] = value
    return ch


def _ha_entry(channel=None, products=None):
    cfg = {
        "nps": {"enabled": True},
        "consumables": {"products": products or {}},
        "dosing": {"enabled": True, "channels": {"phyto_pump": channel or _ha_channel()}},
    }
    return FakeEntry(options={CONF_SETTINGS: cfg})


def _saved_channel(entry):
    return entry.options[CONF_SETTINGS]["dosing"]["channels"]["phyto_pump"]


def test_ha_timed_guard_calibration_is_flow_based():
    ch = _ha_channel()
    codes = [r["code"] for r in dosing.guard_reasons(ch, {}, 720, False, NOW)]
    assert "not_calibrated" not in codes
    ch_uncal = _ha_channel(calibration={"mlPerS": 0})
    codes = [r["code"] for r in dosing.guard_reasons(ch_uncal, {}, 720, False, NOW)]
    assert "not_calibrated" in codes


def test_ha_executor_full_dose_cycle():
    from _fake_ha import install_scheduler
    entry = _ha_entry()
    hass = FakeHass(states={"switch.pump": "off"}, entries=[entry])
    scheduler = install_scheduler(integration)
    now_utc = datetime.now(timezone.utc)
    now_local = datetime(2026, 8, 13, 12, 0, 0)

    async def scenario():
        config = integration._config_from_entry(entry)
        changed = await integration._async_dosing_ha_executor(
            hass, entry, config, now_utc, now_local, None)
        assert changed is True
        assert hass.states.get("switch.pump").state == "on"
        # 20 ml/day over 4 doses = 5 ml per dose at 1 ml/s = 5 s run
        channel = config["dosing"]["channels"]["phyto_pump"]
        assert channel["state"]["haRunTargetMl"] == 5.0
        # stop timer settles the books
        assert await scheduler.fire_all() == 1
        assert hass.states.get("switch.pump").state == "off"
        saved = _saved_channel(entry)
        assert saved["state"]["haDosedTodayMl"] == 5.0
        assert saved["state"]["lastDoseAt"]
        assert saved["reservoir"]["remainingMl"] == 495.0
        assert saved["wear"]["doseCount"] == 1

    run(scenario())


def test_ha_executor_paces_by_interval_and_daily_plan():
    from _fake_ha import install_scheduler
    entry = _ha_entry(_ha_channel(state={
        "haDoseDate": datetime(2026, 8, 13).strftime("%Y-%m-%d"),
        "haDosedTodayMl": 0.0,
        "lastDoseAt": _iso(datetime.now(timezone.utc) - timedelta(minutes=2)),
    }))
    hass = FakeHass(states={"switch.pump": "off"}, entries=[entry])
    install_scheduler(integration)

    async def scenario():
        config = integration._config_from_entry(entry)
        # last dose 2 min ago, interval is 1440/4 = 360 min — must wait
        await integration._async_dosing_ha_executor(
            hass, entry, config, datetime.now(timezone.utc),
            datetime(2026, 8, 13, 12, 0, 0), None)
        assert hass.states.get("switch.pump").state == "off"
        # daily plan met — never a catch-up bolus
        config["dosing"]["channels"]["phyto_pump"]["state"].update(
            {"haDosedTodayMl": 20.0, "lastDoseAt": ""})
        await integration._async_dosing_ha_executor(
            hass, entry, config, datetime.now(timezone.utc),
            datetime(2026, 8, 13, 12, 0, 0), None)
        assert hass.states.get("switch.pump").state == "off"

    run(scenario())


def _ha_dosing_day(schedule, ml_per_s=1.0):
    """The real executor through one whole day, a tick a minute. Returns the
    minute of the day and the volume of every dose."""
    clock = [None]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0].astimezone(tz) if tz else clock[0].replace(tzinfo=None)

    def at(moment):
        clock[0] = Clock.fromtimestamp(moment.timestamp(), timezone.utc)

    timers = []

    def track(_hass, callback, when):
        record = {"when": when, "callback": callback, "live": True}
        timers.append(record)
        return lambda: record.update(live=False)

    channel = _ha_channel(chemical="alkalinity", schedule=schedule,
                          calibration={"mlPerS": ml_per_s},
                          reservoir={"volumeMl": 5000, "remainingMl": 5000})
    entry = _ha_entry(channel)
    hass = FakeHass(states={"switch.pump": "off"}, entries=[entry])
    start = datetime(2026, 8, 13, tzinfo=timezone.utc)
    doses = []

    async def scenario():
        for minute in range(1440):
            tick = start + timedelta(minutes=minute)
            for record in [r for r in timers if r["live"] and r["when"] <= tick]:
                record["live"] = False
                at(record["when"])
                await record["callback"](record["when"])
            at(tick)
            before = len(hass.services.calls)
            await integration._async_dosing_ha_executor(
                hass, entry, integration._config_from_entry(entry), clock[0], clock[0], None)
            if any(c.service == "turn_on" for c in hass.services.calls[before:]):
                doses.append((minute, _saved_channel(entry)["state"]["haRunTargetMl"]))

    kept = (integration.datetime, integration.dt_util.now, integration.async_track_point_in_time)
    integration.datetime, integration.dt_util.now = Clock, lambda *a, **k: clock[0]
    integration.async_track_point_in_time = track
    try:
        run(scenario())
    finally:
        (integration.datetime, integration.dt_util.now,
         integration.async_track_point_in_time) = kept
    return doses


def test_ha_executor_keeps_to_the_set_hours():
    # Night weighting off, 10:00 to 18:00: the plan still carries a night
    # interval, and the executor took that for "night is on" and gave the whole
    # day's volume from midnight.
    for schedule in ({"mode": "doses", "dosesPerDay": 8}, {"mode": "continuous"}):
        doses = _ha_dosing_day({"mlPerDay": 40, "windowStart": "10:00", "windowEnd": "18:00",
                                "night": {"enabled": False}, **schedule})
        assert doses and all(600 <= minute < 1080 for minute, _ in doses), (schedule, doses)
        assert 39.5 <= sum(ml for _, ml in doses) <= 40.01, (schedule, doses)


def test_ha_executor_gives_the_whole_days_volume_with_a_slow_pump():
    # A dose that takes 17 s used to push the next one back a whole tick, so
    # ten-minute dosing ran every eleven and the day came up 8% short.
    doses = _ha_dosing_day({"mlPerDay": 40, "mode": "continuous", "windowStart": "10:00",
                            "windowEnd": "18:00", "night": {"enabled": False}}, ml_per_s=0.05)
    assert {b - a for (a, _), (b, _) in zip(doses, doses[1:])} == {10}, doses
    assert 39.5 <= sum(ml for _, ml in doses) <= 40.01


def test_ha_executor_night_weighting_stays_inside_the_set_hours():
    # 18:00 to 06:00, with 70% between 22:00 and 08:00: nothing after 06:00.
    doses = _ha_dosing_day({"mlPerDay": 40, "mode": "continuous", "windowStart": "18:00",
                            "windowEnd": "06:00",
                            "night": {"enabled": True, "percent": 70, "useLightingSchedule": False,
                                      "windowStart": "22:00", "windowEnd": "08:00"}})
    assert doses and all(minute < 360 or minute >= 1080 for minute, _ in doses), doses
    by_night = [b - a for (a, _), (b, _) in zip(doses, doses[1:]) if b < 360]
    by_day = [b - a for (a, _), (b, _) in zip(doses, doses[1:]) if a >= 1080 and b < 1320]
    assert max(by_night) < min(by_day), "the night pace is the quicker one"


def test_ha_executor_refuses_kalk_and_stale_food():
    from _fake_ha import install_scheduler
    kalk = _ha_channel(chemical="kalk")
    entry = _ha_entry(kalk)
    hass = FakeHass(states={"switch.pump": "off"}, entries=[entry])
    install_scheduler(integration)

    async def scenario():
        config = integration._config_from_entry(entry)
        await integration._async_dosing_ha_executor(
            hass, entry, config, datetime.now(timezone.utc),
            datetime(2026, 8, 13, 12, 0, 0), None)
        assert hass.states.get("switch.pump").state == "off"   # kalk refused outright

    run(scenario())
    # stale food (shelf life set, no mixedAt) — the guard chain is enforcement
    stale = _ha_channel(reservoir={"volumeMl": 1000, "remainingMl": 500,
                                   "shelfLifeDays": 1, "mixedAt": ""})
    entry2 = _ha_entry(stale)
    hass2 = FakeHass(states={"switch.pump": "off"}, entries=[entry2])

    async def scenario2():
        config = integration._config_from_entry(entry2)
        await integration._async_dosing_ha_executor(
            hass2, entry2, config, datetime.now(timezone.utc),
            datetime(2026, 8, 13, 12, 0, 0), None)
        assert hass2.states.get("switch.pump").state == "off"

    run(scenario2())


def test_ha_recover_orphan_stops_and_requires_manual_reconciliation():
    entry = _ha_entry(_ha_channel(state={
        "haRunStartedAt": _iso(datetime.now(timezone.utc) - timedelta(seconds=60)),
        "haRunEndsAt": _iso(datetime.now(timezone.utc) - timedelta(seconds=55)),
        "haRunTargetMl": 5.0,
        "haDoseDate": datetime.now().strftime("%Y-%m-%d"),
        "haDosedTodayMl": 0.0,
    }))
    hass = FakeHass(states={"switch.pump": "on"}, entries=[entry])
    run(integration._async_dosing_ha_recover(hass, entry))
    assert hass.states.get("switch.pump").state == "off"
    saved = _saved_channel(entry)
    # Downtime is not evidence the output stayed ON. Do not invent delivery.
    assert saved["state"]["haDosedTodayMl"] == 0
    assert saved["enabled"] is False
    assert saved["state"]["haRunEndsAt"] == ""
    assert any(e.get("kind") == "warn" for e in saved.get("events", []))


def test_ha_dose_decrements_linked_bottle():
    from _fake_ha import install_scheduler
    channel = _ha_channel(reservoir={"volumeMl": 1000, "remainingMl": 500,
                                     "shelfLifeDays": 0, "productId": "phyto",
                                     "productIsBottle": True})
    entry = _ha_entry(channel, products={"phyto": _product(remainingMl=400)})
    hass = FakeHass(states={"switch.pump": "off"}, entries=[entry])
    scheduler = install_scheduler(integration)

    async def scenario():
        config = integration._config_from_entry(entry)
        assert await integration._async_dosing_ha_executor(
            hass, entry, config, datetime.now(timezone.utc),
            datetime(2026, 8, 13, 12, 0, 0), None)
        await scheduler.fire_all()
        products = entry.options[CONF_SETTINGS]["consumables"]["products"]
        assert products["phyto"]["remainingMl"] == 395.0       # bottle IS the reservoir
        assert products["phyto"]["history"][-1]["kind"] == "pump"

    run(scenario())


# --------------------------------------------------------------------------- #
# Stage D — species plans + nutrient budget
# --------------------------------------------------------------------------- #
def test_species_plan_gap_detection():
    # Dendronephthya with nothing on the shelf → a phyto gap.
    plan = nps.compile_feed_plan(["dendronephthya"], {}, {})
    assert len(plan["gaps"]) == 1
    assert "phyto" in plan["gaps"][0]
    # A phyto product in the particle window closes the gap.
    plan = nps.compile_feed_plan(
        ["dendronephthya"],
        {"phyto": _product(particleUmMin=1, particleUmMax=10)}, {})
    assert plan["gaps"] == []


def test_species_plan_pump_suggestion_and_night():
    products = {"brine": _product(name="Baby brine", category="zooLive",
                                  particleUmMin=400, particleUmMax=500)}
    channels = {"brine_pump": {
        "name": "Brine pump", "chemical": "livefood",
        "reservoir": {"productId": "brine"},
    }}
    plan = nps.compile_feed_plan(["chili"], products, channels)
    assert len(plan["suggestions"]) == 1
    sug = plan["suggestions"][0]
    assert sug["channelId"] == "brine_pump"
    assert sug["night"] is True                      # chili is strictly nocturnal
    assert sug["dosesPerDay"] == 1


def test_species_plan_particle_mismatch_warns():
    products = {"mysis": _product(name="Mysis blend", category="zooPrepared",
                                  particleUmMin=1000, particleUmMax=3000)}
    channels = {"p1": {"name": "Blend pump", "chemical": "food",
                       "reservoir": {"productId": "mysis"}}}
    plan = nps.compile_feed_plan(["gorgonian_easy"], products, channels)
    assert any("particle" in w for w in plan["warnings"])
    # Difficulty-5 honesty banner
    plan5 = nps.compile_feed_plan(["dendronephthya"],
                                  {"phyto": _product(particleUmMin=1, particleUmMax=10)}, {})
    assert any("expert" in w.lower() for w in plan5["warnings"])


def test_nutrient_budget_math_and_verdicts():
    assert nps.nutrient_budget({}, NOW, 100, 2.0) == {"available": False}
    history = [{"at": _iso(NOW - timedelta(days=1)), "ml": 10, "kind": "dose"}]
    phyto = _product(history=history)                 # 10 ml/day phyto
    budget = nps.nutrient_budget({"phyto": phyto}, NOW, 100, 2.0)
    assert budget["available"] is True
    assert budget["feedingMlPerDay"] == 10.0
    # 10 ml × 0.4 mgN/ml × 4.43 / 100 L = 0.177 ppm NO3/day; ÷ 2% daily = 8.86
    assert abs(budget["no3PpmPerDay"] - 0.18) < 0.01
    assert abs(budget["steadyNo3"] - 8.9) < 0.2
    assert budget["verdict"] == "balanced"
    assert nps.nutrient_budget({"phyto": phyto}, NOW, 100, 20.0)["verdict"] == "clean"
    assert nps.nutrient_budget({"phyto": phyto}, NOW, 100, 0.1)["verdict"] == "heavy"
    assert nps.nutrient_budget({"phyto": phyto}, NOW, 100, 0.0)["verdict"] == "no_export"


def test_normalise_species_whitelist():
    config = integration._normalise_core_config({
        "nps": {"species": ["chili", "made_up", "chili", "dendronephthya"]},
    })
    assert config["nps"]["species"] == ["chili", "dendronephthya"]


# --------------------------------------------------------------------------- #
# Hatchery (v1) — the incubation clock
# --------------------------------------------------------------------------- #
def test_hatch_state_lifecycle():
    assert nps.hatch_state("", 24, NOW)["status"] == "none"
    mid = nps.hatch_state(_iso(NOW - timedelta(hours=15)), 24, NOW)
    assert mid["status"] == "incubating"
    assert mid["hoursLeft"] == 9.0
    assert mid["percent"] == 62
    assert nps.hatch_state(_iso(NOW - timedelta(hours=25)), 24, NOW)["status"] == "ready"
    # Past the grace window the yolk clock nags.
    assert nps.hatch_state(_iso(NOW - timedelta(hours=40)), 24, NOW)["status"] == "overdue"


def test_next_hatch_suggestion_freshness_timed():
    # Loaded 4 h ago, 48 h shelf, no reservoir data, 24 h eggs: the new batch
    # must be ready by loaded+48 -> start 48-4-25 = 19 h from now.
    s = nps.next_hatch_suggestion(NOW, 24, _iso(NOW - timedelta(hours=4)), 48, None, None, "")
    assert s["status"] == "wait" and s["driver"] == "freshness"
    assert s["hoursUntil"] == 19.0
    assert not s["overlap"]


def test_next_hatch_suggestion_depletion_wins():
    # 100 ml left at 60 ml/day = dry in 40 h, sooner than the 46 h of freshness
    # left -> depletion drives the clock: start at 40 - 25 = 15 h.
    s = nps.next_hatch_suggestion(NOW, 24, _iso(NOW - timedelta(hours=2)), 48, 100, 60, "")
    assert s["status"] == "wait" and s["driver"] == "depletion"
    assert s["hoursUntil"] == 15.0


def test_next_hatch_suggestion_overlap_says_start_now():
    # 36 h eggs but brine only keeps 24 h: batches must overlap, waiting is
    # never the answer.
    s = nps.next_hatch_suggestion(NOW, 36, _iso(NOW - timedelta(hours=2)), 24, None, None, "")
    assert s["status"] == "start_now"
    assert s["overlap"] is True


def test_next_hatch_suggestion_overdue_and_no_brine():
    stale = nps.next_hatch_suggestion(NOW, 24, _iso(NOW - timedelta(hours=30)), 24, None, None, "")
    assert stale["status"] == "overdue"
    dry = nps.next_hatch_suggestion(NOW, 24, _iso(NOW - timedelta(hours=1)), 48, 0, 40, "")
    assert dry["status"] == "overdue" and dry["driver"] == "depletion"
    assert nps.next_hatch_suggestion(NOW, 24, "", 24, None, None, "")["status"] == "no_brine"


def test_next_hatch_suggestion_chained_while_incubating():
    # 6 h into a 36 h hatch with 48 h shelf: the next start keeps the chain
    # unbroken at started + shelf -> 42 h from now.
    s = nps.next_hatch_suggestion(NOW, 36, "", 48, None, None, _iso(NOW - timedelta(hours=6)))
    assert s["status"] == "chained" and s["driver"] == "chain"
    assert s["hoursUntil"] == 42.0 and s["chainVessel"] is None


def test_next_hatch_chain_counts_the_brine_on_hand():
    # Reece's live case (0.7.118): Hatchery 1 is 25.9 h into a 38 h batch,
    # the container is empty, and a feeding bottle in the fridge has 46 h
    # left. The old chain ignored the bottle: that load lands at +12.1 h and
    # (plain 24 h shelf) fades at +37.1 h, a 38 h batch needs 39 h of runway
    # -> "start now". With no feed rate the bottle outlives that load, so
    # the honest deadline is the bottle's fade at +46 h: start in ~7 h.
    batch = [{"startedAt": _iso(NOW - timedelta(hours=25.9)), "hatchHours": 38, "id": "v1"}]
    bottle_loaded = _iso(NOW - timedelta(hours=2))
    s = nps.next_hatch_suggestion(NOW, 38, bottle_loaded, 48, None, None, batch,
                                  chain_shelf_hours=24)
    assert s["status"] == "chained" and s["driver"] == "freshness"
    assert abs(s["hoursUntil"] - 7.0) < 0.05 and s["chainVessel"] == "v1"
    # At 500 ml fed out at 500 ml/day the bottle is GONE at +24 h, before the
    # incoming load fades: the incoming harvest is the deadline -> start now.
    s = nps.next_hatch_suggestion(NOW, 38, bottle_loaded, 48, 500, 500, batch,
                                  chain_shelf_hours=24)
    assert s["status"] == "start_now" and s["driver"] == "chain"
    assert s["chainVessel"] == "v1"
    # A bottle big enough to feed past the incoming load's fade pushes the
    # deadline to ITS depletion.
    s = nps.next_hatch_suggestion(NOW, 38, bottle_loaded, 48, 900, 500, batch,
                                  chain_shelf_hours=24)
    assert s["driver"] == "depletion" and abs(s["hoursUntil"] - (43.2 - 39.0)) < 0.05
    # Nothing on hand: the chain alone, as before.
    s = nps.next_hatch_suggestion(NOW, 38, "", 24, None, None, batch, chain_shelf_hours=24)
    assert s["status"] == "start_now" and s["driver"] == "chain"


def test_next_hatch_blocked_when_every_cone_is_busy():
    # Reece's live screen (0.7.154): Hatchery 1 is 24.8 h into a 36 h batch,
    # Hatchery 2 is 9.4 h into a 24 h one, 250 ml of brine is loaded. The chain
    # anchors on H2's load (+14.6 h), which fades at +39.6 h, so a 36 h batch
    # ideally starts in 2.6 h — a moment NEITHER cone can honour: the first to
    # free is H1 at +11.2 h. The honest answer is that start, 8.6 h late.
    batch = [
        {"startedAt": _iso(NOW - timedelta(hours=24.8)), "hatchHours": 36, "id": "v1"},
        {"startedAt": _iso(NOW - timedelta(hours=9.4)), "hatchHours": 24, "id": "v2"},
    ]
    loaded = _iso(NOW - timedelta(hours=16.1))
    ideal = nps.next_hatch_suggestion(NOW, 36, loaded, 24, 250, 250, batch,
                                      chain_shelf_hours=24)
    assert ideal["status"] == "chained" and ideal["hoursUntil"] == 2.6
    assert ideal["freeAt"] is None and ideal["lateHours"] == 0
    blocked = nps.next_hatch_suggestion(NOW, 36, loaded, 24, 250, 250, batch,
                                        chain_shelf_hours=24,
                                        free_at_iso=_iso(NOW + timedelta(hours=11.2)))
    assert blocked["status"] == "blocked" and blocked["driver"] == "chain"
    assert blocked["hoursUntil"] == 11.2 and blocked["lateHours"] == 8.6
    # The deadline is untouched — only the start moved onto the real rack.
    assert blocked["readyBy"] == ideal["readyBy"] and blocked["chainVessel"] == "v2"
    assert blocked["startAt"] == blocked["freeAt"]
    # A cone that frees BEFORE the ideal start changes nothing.
    early = nps.next_hatch_suggestion(NOW, 36, loaded, 24, 250, 250, batch,
                                      chain_shelf_hours=24,
                                      free_at_iso=_iso(NOW + timedelta(hours=1)))
    assert early["status"] == "chained" and early["hoursUntil"] == 2.6
    assert early["lateHours"] == 0
    # A ripe-but-unharvested cone frees the moment you pull it: floored at now,
    # never dragged into the past.
    ripe = nps.next_hatch_suggestion(NOW, 36, loaded, 24, 250, 250, batch,
                                     chain_shelf_hours=24,
                                     free_at_iso=_iso(NOW - timedelta(hours=5)))
    assert ripe["status"] == "chained" and ripe["hoursUntil"] == 2.6
    assert ripe["freeAt"] == _iso(NOW)
    # Already behind AND every cone busy: still blocked, and the shortfall
    # counts from the deadline, not from the moment the maths gave up.
    late = nps.next_hatch_suggestion(NOW, 39.3, loaded, 24, 250, 250, batch,
                                     chain_shelf_hours=24,
                                     free_at_iso=_iso(NOW + timedelta(hours=11.2)))
    assert late["status"] == "blocked" and late["lateHours"] == 11.9


def test_ws_summary_blocks_the_next_hatch_when_every_cone_is_busy():
    # The same screen through the WS lockstep: the summary must never print a
    # start no vessel can take, and must name the cone that frees first.
    now = datetime.now(timezone.utc)
    entry = _v2_entry(reservoir={
        "volumeMl": 750, "remainingMl": 250, "loadVolumeMl": 0,
        "mixedAt": (now - timedelta(hours=16)).isoformat()})
    cfg = entry.options[CONF_SETTINGS]
    vessels = cfg["nps"]["hatchery"]["vessels"]
    vessels["v1"]["hatchHours"] = 36
    vessels["v1"]["state"] = {
        "hatchStartedAt": (now - timedelta(hours=24.8)).isoformat(), "hatchHours": 36}
    vessels["v2"]["hatchHours"] = 24
    vessels["v2"]["state"] = {
        "hatchStartedAt": (now - timedelta(hours=9.4)).isoformat(), "hatchHours": 24}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    hatchery = conn.results[-1].payload["hatchery"]
    nxt = hatchery["nextHatch"]
    assert nxt["status"] == "chained", nxt
    # H2 frees later but completes its next 24 h batch sooner.
    assert hatchery["nextStartVessel"] == "v2"
    assert abs(nxt["hoursUntil"] - 14.6) < 0.1, nxt
    assert nxt["lateHours"] == 0, nxt
    # The LAST load still sets the deadline, blocked or not.
    assert nxt["chainVessel"] == "v2"
    # Harvest H1 and the cone is free: the ideal start is reachable again.
    vessels["v1"]["state"] = {}
    run(integration.websocket_nps_summary(hass, conn, {"id": 2}))
    nxt = conn.results[-1].payload["hatchery"]["nextHatch"]
    assert nxt["status"] == "chained", nxt
    assert nxt["freeAt"] is None and nxt["lateHours"] == 0


def test_ws_summary_next_hatch_sees_the_bottle_and_names_the_vessel():
    now = datetime.now(timezone.utc)
    entry = _v2_entry(reservoir={"volumeMl": 750, "remainingMl": 0, "loadVolumeMl": 0})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["hatchHours"] = 38
    cfg["nps"]["hatchery"]["vessels"]["v1"]["state"] = {
        "hatchStartedAt": (now - timedelta(hours=25.9)).isoformat(), "hatchHours": 38}
    cfg["nps"]["hatchery"]["fridgeBottle"] = {
        "remainingMl": 500, "mixedAt": (now - timedelta(hours=2)).isoformat(),
        "refrigeratedAt": (now - timedelta(hours=2)).isoformat(), "lastLoadEnriched": True,
        "enrichedAt": (now - timedelta(hours=2)).isoformat()}
    cfg["nps"]["hatchery"]["handFeed"] = {"defaultDoseMl": 30, "feedsPerDay": 2}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    hatchery = conn.results[-1].payload["hatchery"]
    nxt = hatchery["nextHatch"]
    assert nxt["chainVessel"] == "v1"
    # 60 ml/day out of 500 ml: the bottle outlives the incoming load (its
    # boost window, 2 h soak offset + 48 h cold = 50 h) -> chained on the bottle.
    assert nxt["status"] == "chained" and nxt["driver"] == "freshness"
    assert hatchery["reservoir"]["freshness"] is None
    assert hatchery["fridgeBottle"]["remainingMl"] == 500


def test_next_hatch_multi_vessel_chains_on_latest():
    # Two batches running (18 h and 6 h in): every load resets the container's
    # clock, so the chain anchors on the LATEST start.
    starts = [_iso(NOW - timedelta(hours=18)), _iso(NOW - timedelta(hours=6))]
    s = nps.next_hatch_suggestion(NOW, 24, "", 48, None, None, starts)
    assert s["status"] == "chained" and s["busyCount"] == 2
    assert s["hoursUntil"] == 42.0    # latest start + 48 h shelf


def test_next_hatch_respects_each_batches_stamped_clock():
    # Reece's live catch (0.7.62): a 36 h batch was 9.2 h in when the default
    # clock was dropped to 24 h. The chain must anchor on the BATCH's stamped
    # clock — it loads at +26.8 h — not the new default, which would have
    # called for a start 12 h early.
    batch = [{"startedAt": _iso(NOW - timedelta(hours=9.2)), "hatchHours": 36}]
    s = nps.next_hatch_suggestion(NOW, 24, "", 24, None, None, batch)
    assert s["status"] == "chained"
    assert s["hoursUntil"] == 26.8
    assert s["busyCount"] == 1


def _rack(*vessels):
    """(id, name, clock, hours-in) tuples -> rack_rhythm's vessel dicts.
    hours_in None = the cone sits idle."""
    out = []
    for vid, name, clock, hours_in in vessels:
        out.append({"id": vid, "name": name, "hatchHours": clock,
                    "startedAt": "" if hours_in is None else _iso(NOW - timedelta(hours=hours_in)),
                    "batchHours": 0 if hours_in is None else clock})
    return out


def test_rack_rhythm_leaves_an_even_rack_alone():
    # Two 36 h cones half a cycle apart: a load every 18 h against a 24 h
    # shelf. Nothing to say, and nothing to prescribe.
    r = nps.rack_rhythm(NOW, _rack(("v1", "Hatchery 1", 36, 24.8),
                                   ("v2", "Hatchery 2", 36, 6.8)), 24)
    assert r["available"] and r["status"] == "even"
    assert r["worstGapHours"] == 18.0 and r["fix"] is None and r["matched"] is None


def test_rack_rhythm_does_not_delay_past_the_current_batches_supply():
    # Reece's screenshot: two 36 h hatches, 14.2 h and 0.7 h underway.
    # Their current loads arrive at +22.8 and +36.3 h. Restarting promptly
    # brings the next load at +58.8 h, within the 24 h supply window.
    # The old "hold Hatchery 1 back 31.5 h" suggestion moved that load to
    # +90.3 h, leaving Hatchery 2's following load (+72.3 h) to bridge a
    # 36 h interval: 12 h with no supply. Later 18 h spacing hid that gap.
    vessels = _rack(("v1", "Hatchery 1", 36, 14.2),
                    ("v2", "Hatchery 2", 36, 0.7))
    rhythm = nps.rack_rhythm(NOW, vessels, 24)
    assert rhythm["status"] == "tight"
    assert rhythm["worstGapHours"] == 22.5
    assert rhythm["fix"] is None, "do not prescribe a delay that hides the transition gap"
    # The separate next-start deadline remains valid for this same rack.
    plan = nps.next_hatch_suggestion(
        NOW, 36, _iso(NOW - timedelta(hours=0.8)), 24, 750, None, vessels,
        chain_shelf_hours=24, free_at_iso=_iso(NOW + timedelta(hours=21.8)),
        load_volume_ml=750)
    assert plan["hoursUntil"] == 23.3 and plan["chainVessel"] == "v2"
    assert plan["supplyGapHours"] == 0 and plan["lateHours"] == 0


def test_rack_rhythm_does_not_hide_a_clustered_racks_transition_gap():
    # Two 36 h cones only 3.4 h apart leave 32.6 h between the last current
    # load and the next possible load. Delaying a restart cannot close that
    # hole, even if later cycles could be spaced 18 h apart.
    r = nps.rack_rhythm(NOW, _rack(("v1", "Hatchery 1", 36, 24.8),
                                   ("v2", "Hatchery 2", 36, 21.4)), 24)
    assert nps.vessels_needed(36, 24) == 2      # the COUNT was never the problem
    assert r["status"] == "dry" and r["worstGapHours"] == 32.6
    assert r["fix"] is None, "a better later rhythm must not hide the initial 8.6 h supply gap"


def test_rack_rhythm_can_even_the_rack_when_the_transition_is_covered():
    # Current loads arrive at +7 and +31 h. Holding Hatchery 1's next
    # start back 6 h moves its next load from +43 to +49 h. The transition
    # is then 18 h, followed by Hatchery 2 at +67 h and Hatchery 1 at +85 h.
    r = nps.rack_rhythm(NOW, _rack(("v1", "Hatchery 1", 36, 30),
                                   ("v2", "Hatchery 2", 36, 6)), 24)
    assert r["status"] == "tight" and r["worstGapHours"] == 24
    fix = r["fix"]
    assert fix["vesselId"] == "v1" and fix["delayHours"] == 6, fix
    assert fix["gapAfterHours"] == 18 and fix["idle"] is False
    next_load = 6 + fix["delayHours"] + 36 + nps.HATCH_HARVEST_BUFFER_H
    assert next_load == 49 and next_load - 31 <= r["shelfHours"]
    assert 67 - next_load == 18


def test_rack_rhythm_delays_an_idle_cone_by_starting_it_later():
    # Two idle cones started together would land their loads on the same
    # minute and then go quiet for a whole cycle. The lever is the same one,
    # worded the other way round: start one of them later.
    r = nps.rack_rhythm(NOW, _rack(("v1", "Hatchery 1", 24, None),
                                   ("v2", "Hatchery 2", 24, None)), 24)
    assert r["status"] in ("dry", "tight") and r["worstGapHours"] == 24.0
    fix = r["fix"]
    assert fix["idle"] is True and abs(fix["delayHours"] - 12.0) < 0.6, fix
    assert fix["gapAfterHours"] == 12.0


def test_rack_rhythm_says_so_when_no_delay_can_help():
    # Reece's live rack (0.7.155): a 36 h cone and a 24 h one. Their phases
    # repeat every 72 h around a fixed 24 h hole — exactly the shelf, so it
    # holds with nothing to spare, and NO phase shift opens it. Rather than
    # prescribe a chore that changes nothing, say what would: one shared clock.
    r = nps.rack_rhythm(NOW, _rack(("v1", "Hatchery 1", 36, 24.8),
                                   ("v2", "Hatchery 2", 24, 9.4)), 24)
    assert r["status"] == "tight" and r["worstGapHours"] == 24.0
    assert r["fix"] is None, r["fix"]
    assert r["matched"] == {"clockHours": 36.0, "gapHours": 18.0}
    # One cone that simply cannot keep up is a COUNT problem, not a phase one:
    # no fix, and no matched-clock advice to give with a single clock.
    lone = nps.rack_rhythm(NOW, _rack(("v1", "Hatchery 1", 36, 24.8)), 24)
    assert lone["status"] == "dry" and lone["worstGapHours"] == 36.0
    assert lone["fix"] is None and lone["matched"] is None


def test_rack_rhythm_measures_only_what_the_keeper_can_still_move():
    # The first adjustable load remains the forecast boundary. The gap
    # leading into it counts even though its preceding load is committed.
    vessels = _rack(("v1", "Hatchery 1", 36, 24.8), ("v2", "Hatchery 2", 36, 21.4))
    r = nps.rack_rhythm(NOW, vessels, 24)
    at = datetime.fromisoformat
    first_movable = at(r["fromAt"])
    assert all(at(load) >= first_movable for load in r["loads"]), r["loads"]
    # The committed pair lands at +12.2 h and +15.6 h; the window opens after
    # both, at the earliest load still on the table.
    assert (first_movable - NOW).total_seconds() / 3600.0 > 15.6
    assert nps.rack_rhythm(NOW, [], 24)["available"] is False
    assert nps.rack_rhythm(NOW, None, 24)["vesselCount"] == 0


def test_ws_summary_carries_the_rack_rhythm():
    now = datetime.now(timezone.utc)
    entry = _v2_entry()
    cfg = entry.options[CONF_SETTINGS]
    vessels = cfg["nps"]["hatchery"]["vessels"]
    for vid, clock, hours_in in (("v1", 36, 14.2), ("v2", 36, 0.7)):
        vessels[vid]["hatchHours"] = clock
        vessels[vid]["state"] = {
            "hatchStartedAt": (now - timedelta(hours=hours_in)).isoformat(),
            "hatchHours": clock}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    hatchery = conn.results[-1].payload["hatchery"]
    rhythm = hatchery["rackRhythm"]
    # The screenshot's next-start deadline and rhythm must not conflict.
    assert hatchery["vesselsNeeded"] == 2 and len(hatchery["vessels"]) == 2
    assert rhythm["status"] == "tight" and rhythm["vesselCount"] == 2
    assert rhythm["worstGapHours"] == 22.5 and rhythm["fix"] is None
    assert hatchery["nextStartVessel"] == "v1"
    assert hatchery["nextHatch"]["hoursUntil"] == 23.3
    # Each cone is read on its OWN clock, exactly as the chain reads them.
    vessels["v2"]["hatchHours"] = 24
    vessels["v2"]["state"]["hatchHours"] = 24
    run(integration.websocket_nps_summary(hass, conn, {"id": 2}))
    assert conn.results[-1].payload["hatchery"]["rackRhythm"]["shelfHours"] == 24.0


def test_hatchery_v2_pure_helpers():
    assert nps.vessels_needed(36, 24) == 2      # the documented 2-vessel stagger
    assert nps.vessels_needed(24, 48) == 1
    history = [
        {"eggType": "standard", "actualHours": 20.0},
        {"eggType": "standard", "actualHours": 21.0},
        {"eggType": "decapsulated", "actualHours": 14.0},
        {"eggType": "standard", "actualHours": 19.0},
    ]
    learned = nps.learned_hatch_hours(history, "standard")
    assert learned["available"] and learned["hours"] == 20.0 and learned["samples"] == 3
    assert not nps.learned_hatch_hours(history, "decapsulated")["available"]  # 1 sample
    temp = nps.expected_hatch_hours(24, 21)     # 7 °C below optimum
    assert temp["available"] and temp["factor"] == 1.56
    assert temp["expectedHours"] == 37.4
    assert nps.expected_hatch_hours(24, 32)["warm"] is True
    guide = nps.cyst_dose_guide(1.0)
    assert guide["grams"] == 2.0 and guide["nauplii"] == 450000


def _v2_entry(reservoir=None, vessels=None):
    entry = _entry({})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"] = {
        "hatchHours": 24, "eggType": "standard",
        "vessels": vessels or {
            "v1": {"name": "Hatchery 1", "volumeL": 1.0, "state": {}},
            "v2": {"name": "Hatchery 2", "volumeL": 0.7, "state": {}},
        },
        "reservoir": reservoir or {},
    }
    return entry


def test_ws_hatch_start_picks_idle_vessel_and_refuses_when_all_busy():
    entry = _v2_entry()
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 1}))
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 2}))
    vessels = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]
    assert vessels["v1"]["state"]["hatchStartedAt"] and vessels["v2"]["state"]["hatchStartedAt"]
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 3}))
    assert conn.errors and conn.errors[-1].code == "all_busy"


def test_ws_harvest_hard_gate_and_volume_move():
    # Stale leftovers HARD-block the load (Reece, locked); discard unlocks it,
    # and the load then tops the container to full (loadVolumeMl 0).
    stale_mix = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat()
    entry = _v2_entry(reservoir={"volumeMl": 500, "remainingMl": 200, "mixedAt": stale_mix})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["vessels"]["v1"]["state"] = {
        "hatchStartedAt": (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat(),
        "eggType": "standard", "hatchHours": 24,
    }
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 1, "harvested": True}))
    assert conn.errors and conn.errors[-1].code == "stale_brine"
    vessels = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]
    assert vessels["v1"]["state"]["hatchStartedAt"], "a blocked load must not clear the batch"
    run(integration.websocket_nps_reservoir_discard(hass, conn, {"id": 2}))
    reservoir = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["reservoir"]
    assert reservoir["remainingMl"] == 0 and not reservoir["mixedAt"]
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 3, "harvested": True}))
    saved = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    assert saved["reservoir"]["remainingMl"] == 500     # top-to-full
    assert saved["reservoir"]["mixedAt"]
    assert not saved["vessels"]["v1"]["state"]["hatchStartedAt"]
    assert saved["history"] and saved["history"][0]["vesselId"] == "v1"


def test_ws_harvest_fixed_load_volume_clamps():
    entry = _v2_entry(reservoir={"volumeMl": 1000, "remainingMl": 800,
                                 "loadVolumeMl": 400,
                                 "mixedAt": datetime.now(timezone.utc).isoformat()})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 1, "harvested": True}))
    assert not conn.errors
    reservoir = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["reservoir"]
    assert reservoir["remainingMl"] == 1000    # 800 + 400 clamped at the brim


def test_ws_hand_feed_debits_the_container():
    entry = _v2_entry(reservoir={"volumeMl": 500, "remainingMl": 300,
                                 "mixedAt": datetime.now(timezone.utc).isoformat()})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["handFeed"] = {"defaultDoseMl": 30, "feedsPerDay": 2}
    cfg["maintenance"] = {"seeded": True, "enabled": True, "tasks": {
        "brine_hand_feed": {"label": "Feed live brine", "enabled": True,
                            "cadenceDays": 1, "cadenceHours": 12}}, "completions": {}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hand_feed(hass, conn, {"id": 1}))
    saved = entry.options[CONF_SETTINGS]
    assert saved["nps"]["hatchery"]["reservoir"]["remainingMl"] == 270   # default dose
    logged = saved["maintenance"]["completions"].get("brine_hand_feed") or []
    assert logged and logged[0]["source"] == "hatchery"
    run(integration.websocket_nps_hand_feed(hass, conn, {"id": 2, "ml": 50}))
    assert entry.options[CONF_SETTINGS]["nps"]["hatchery"]["reservoir"]["remainingMl"] == 220


def test_ws_hatch_clock_moves_the_batch_the_push_and_the_reminders():
    """Reece's live catch (0.7.79): "Set clock to 34 h" changed the number and
    nothing else. Everything downstream of the clock has to move with it —
    the countdown already running, the ready push, and the hour cadence of the
    hatchery reminders."""
    now = datetime.now(timezone.utc)
    entry = _v2_entry()
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["vessels"]["v1"]["state"] = {
        "hatchStartedAt": (now - timedelta(hours=0.7)).isoformat(),
        "eggType": "standard", "hatchHours": 24,
    }
    # v2 is already ripe on its own clock — no arithmetic un-hatches nauplii.
    cfg["nps"]["hatchery"]["vessels"]["v2"]["state"] = {
        "hatchStartedAt": (now - timedelta(hours=26)).isoformat(),
        "eggType": "standard", "hatchHours": 24,
        "readyNotifiedAt": now.isoformat(),
    }
    cfg["maintenance"] = {"seeded": True, "enabled": True, "completions": {}, "tasks": {
        "brine_hatch_start": {"label": "Start brine shrimp hatch", "enabled": True,
                              "cadenceDays": 1, "cadenceHours": 24,
                              "criticalAfterDays": 2, "criticalAfterHours": 48},
        "brine_hatch_harvest": {"label": "Harvest, rinse & load brine", "enabled": True,
                                "cadenceDays": 1, "cadenceHours": 24,
                                "criticalAfterDays": 2, "criticalAfterHours": 36,
                                "snoozedUntil": (now + timedelta(hours=23.3)).isoformat()},
        # Hatchery 2's own pair (0.7.147), stuck on a snooze from the old clock.
        "brine_hatch_harvest_v2": {"label": "Harvest, rinse & load brine (Hatchery 2)",
                                   "enabled": True, "cadenceDays": 1, "cadenceHours": 24,
                                   "criticalAfterDays": 2, "criticalAfterHours": 36,
                                   "snoozedUntil": (now + timedelta(hours=23.3)).isoformat()},
    }}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_clock(hass, conn, {"id": 1, "hours": 33.8}))
    assert not conn.errors
    hatchery = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    assert hatchery["hatchHours"] == 34                     # rounded into the grid
    assert hatchery["vessels"]["v1"]["hatchHours"] == 34 and hatchery["vessels"]["v2"]["hatchHours"] == 34, \
        "a sweep sets every hatchery's own clock"
    v1_state = hatchery["vessels"]["v1"]["state"]
    assert v1_state["hatchHours"] == 34, "the running countdown is the visible half"
    assert not v1_state["readyNotifiedAt"], "a longer clock must re-arm the ready push"
    v2_state = hatchery["vessels"]["v2"]["state"]
    assert v2_state["hatchHours"] == 24 and v2_state["readyNotifiedAt"], \
        "a hatched batch keeps its own result"
    tasks = entry.options[CONF_SETTINGS]["maintenance"]["tasks"]
    assert tasks["brine_hatch_start"]["cadenceHours"] == 34
    assert tasks["brine_hatch_start"]["criticalAfterHours"] == 58
    assert tasks["brine_hatch_harvest"]["cadenceHours"] == 34
    assert tasks["brine_hatch_harvest"]["criticalAfterHours"] == 46
    assert tasks["brine_hatch_harvest"]["cadenceDays"] == 1     # round(34/24) == 1
    # Each hatchery's harvest reminder follows ITS OWN batch (0.7.147):
    # Hatchery 1's lands when its re-timed batch ripens; Hatchery 2 is ripe
    # NOW, so its reminder must not sit snoozed on a stamp from the old clock.
    v1_snooze = datetime.fromisoformat(tasks["brine_hatch_harvest"]["snoozedUntil"])
    assert abs((v1_snooze - (now + timedelta(hours=33.3))).total_seconds()) < 60
    assert tasks["brine_hatch_harvest_v2"]["snoozedUntil"] is None
    assert tasks["brine_hatch_harvest_v2"]["cadenceHours"] == 34
    payload = conn.results[-1].payload
    assert payload["hours"] == 34 and payload["previous"] == 24
    assert [b["name"] for b in payload["restamped"]] == ["Hatchery 1"]
    assert payload["restamped"][0]["hoursLeft"] == 33.3
    assert payload["kept"] == ["Hatchery 2"]


def test_ws_hatch_clock_re_anchors_the_harvest_snooze_and_clamps():
    now = datetime.now(timezone.utc)
    started = now - timedelta(hours=2)
    entry = _v2_entry(vessels={"v1": {"name": "Hatchery 1", "volumeL": 0.7, "state": {
        "hatchStartedAt": started.isoformat(), "eggType": "standard", "hatchHours": 24}}})
    cfg = entry.options[CONF_SETTINGS]
    cfg["maintenance"] = {"seeded": True, "enabled": True, "completions": {}, "tasks": {
        "brine_hatch_harvest": {"label": "Harvest", "enabled": True, "cadenceDays": 1,
                                "cadenceHours": 24, "snoozedUntil": None}}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    # Out of range on purpose: the clock is an 8-48 h grid.
    run(integration.websocket_nps_hatch_clock(hass, conn, {"id": 1, "hours": 96}))
    saved = entry.options[CONF_SETTINGS]
    assert saved["nps"]["hatchery"]["hatchHours"] == 48
    snoozed = datetime.fromisoformat(
        saved["maintenance"]["tasks"]["brine_hatch_harvest"]["snoozedUntil"])
    assert abs((snoozed - (started + timedelta(hours=48))).total_seconds()) < 5, \
        "the harvest reminder lands when this batch actually ripens"
    # A start chore the keeper never added must not be conjured into existence.
    assert "brine_hatch_start" not in saved["maintenance"]["tasks"]


def test_ws_hatch_clock_can_leave_running_batches_alone():
    now = datetime.now(timezone.utc)
    entry = _v2_entry(vessels={"v1": {"name": "Hatchery 1", "volumeL": 0.7, "state": {
        "hatchStartedAt": (now - timedelta(hours=3)).isoformat(),
        "eggType": "standard", "hatchHours": 24}}})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_clock(
        hass, conn, {"id": 1, "hours": 36, "restamp": False}))
    hatchery = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    assert hatchery["hatchHours"] == 36
    assert hatchery["vessels"]["v1"]["state"]["hatchHours"] == 24
    assert conn.results[-1].payload["kept"] == ["Hatchery 1"]


def test_ws_hatch_clock_aligns_a_stranded_batch_with_no_hours():
    """Reece's state on 2026-08-25: the clock already said 34 h, so the
    learned chip had retired itself — and the batch started before the change
    was stamped 24 h with NO route back. Aligning takes no hours at all."""
    now = datetime.now(timezone.utc)
    started = now - timedelta(hours=1.8)
    entry = _v2_entry(vessels={"v1": {"name": "Hatchery 1", "volumeL": 0.7, "state": {
        "hatchStartedAt": started.isoformat(), "eggType": "standard",
        "hatchHours": 24, "readyNotifiedAt": ""}}})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["hatchHours"] = 34
    cfg["maintenance"] = {"seeded": True, "enabled": True, "completions": {}, "tasks": {
        "brine_hatch_harvest": {"label": "Harvest", "enabled": True,
                                "cadenceDays": 1, "cadenceHours": 24}}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_clock(hass, conn, {"id": 1}))
    assert not conn.errors
    saved = entry.options[CONF_SETTINGS]
    assert saved["nps"]["hatchery"]["hatchHours"] == 34, "no hours given — the clock must not move"
    assert saved["nps"]["hatchery"]["vessels"]["v1"]["state"]["hatchHours"] == 34
    assert saved["maintenance"]["tasks"]["brine_hatch_harvest"]["cadenceHours"] == 34
    payload = conn.results[-1].payload
    assert payload["restamped"][0]["hoursLeft"] == 32.2


def test_ws_hatch_clock_vessel_id_overrides_the_egg_type_rule():
    now = datetime.now(timezone.utc)
    entry = _v2_entry(vessels={
        "v1": {"name": "Hatchery 1", "volumeL": 0.7, "state": {
            "hatchStartedAt": (now - timedelta(hours=2)).isoformat(),
            "eggType": "decapsulated", "hatchHours": 18}},
        "v2": {"name": "Hatchery 2", "volumeL": 0.7, "state": {
            "hatchStartedAt": (now - timedelta(hours=2)).isoformat(),
            "eggType": "standard", "hatchHours": 24}},
    })
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    # Sweeping change: the decapsulated batch is a different animal, left alone.
    run(integration.websocket_nps_hatch_clock(hass, conn, {"id": 1, "hours": 34}))
    vessels = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]
    assert vessels["v1"]["state"]["hatchHours"] == 18, "an 18 h decap batch is not a 34 h one"
    assert vessels["v2"]["state"]["hatchHours"] == 34
    assert conn.results[-1].payload["kept"] == ["Hatchery 1"]
    # Naming it is an explicit override — move THAT batch.
    run(integration.websocket_nps_hatch_clock(hass, conn, {"id": 2, "vessel_id": "v1"}))
    vessels = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]
    assert vessels["v1"]["state"]["hatchHours"] == 34
    run(integration.websocket_nps_hatch_clock(hass, conn, {"id": 3, "vessel_id": "nope"}))
    assert conn.errors[-1].code == "unknown_vessel"


def test_save_config_carries_the_running_batch_onto_a_new_clock():
    """The settings field is a route to the clock too — Reece changed it there
    and the running countdown stayed behind (0.7.80)."""
    now = datetime.now(timezone.utc)
    entry = _v2_entry(vessels={"v1": {"name": "Hatchery 1", "volumeL": 0.7, "state": {
        "hatchStartedAt": (now - timedelta(hours=3)).isoformat(),
        "eggType": "standard", "hatchHours": 24, "readyNotifiedAt": ""}}})
    incoming = _deepcopy(entry.options[CONF_SETTINGS])
    incoming["nps"]["hatchery"]["hatchHours"] = 36
    incoming["maintenance"] = {"seeded": True, "enabled": True, "completions": {}, "tasks": {
        "brine_hatch_harvest": {"label": "Harvest", "enabled": True,
                                "cadenceDays": 1, "cadenceHours": 24}}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_save_config(hass, conn, {"id": 1, "config": incoming}))
    saved = entry.options[CONF_SETTINGS]
    assert saved["nps"]["hatchery"]["vessels"]["v1"]["state"]["hatchHours"] == 36
    assert saved["maintenance"]["tasks"]["brine_hatch_harvest"]["cadenceHours"] == 36
    # A save that does NOT touch the clock leaves the batch entirely alone.
    again = _deepcopy(saved)
    again["nps"]["hatchery"]["vessels"]["v1"]["state"]["hatchHours"] = 36
    again["tank"] = {"volumeLitres": 60}
    run(integration.websocket_save_config(hass, conn, {"id": 2, "config": again}))
    assert entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]["v1"]["state"]["hatchHours"] == 36


def test_save_config_never_un_hatches_a_ripe_batch():
    now = datetime.now(timezone.utc)
    entry = _v2_entry(vessels={"v1": {"name": "Hatchery 1", "volumeL": 0.7, "state": {
        "hatchStartedAt": (now - timedelta(hours=26)).isoformat(),
        "eggType": "standard", "hatchHours": 24,
        "readyNotifiedAt": now.isoformat()}}})
    incoming = _deepcopy(entry.options[CONF_SETTINGS])
    incoming["nps"]["hatchery"]["hatchHours"] = 40
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_save_config(hass, conn, {"id": 1, "config": incoming}))
    state = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]["v1"]["state"]
    assert state["hatchHours"] == 24, "those nauplii have hatched"
    assert state["readyNotifiedAt"], "and the keeper was already told"


def test_hatch_ready_push_fires_exactly_once():
    entry = _v2_entry()
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["vessels"]["v1"]["state"] = {
        "hatchStartedAt": (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat(),
        "eggType": "standard", "hatchHours": 24, "readyNotifiedAt": "",
    }
    hass = FakeHass(entries=[entry])
    run(integration._async_nps_hatch_ready_push(hass, entry))
    pushes = [c for c in hass.services.calls
              if c.domain == "persistent_notification" and c.service == "create"
              and "hatch_ready" in (c.data or {}).get("notification_id", "")]
    assert len(pushes) == 1, "the ready push should fire for the ripe batch"
    assert entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]["v1"]["state"]["readyNotifiedAt"]
    run(integration._async_nps_hatch_ready_push(hass, entry))
    pushes = [c for c in hass.services.calls
              if c.domain == "persistent_notification" and c.service == "create"
              and "hatch_ready" in (c.data or {}).get("notification_id", "")]
    assert len(pushes) == 1, "a batch must notify exactly once"


def test_enrich_state_lifecycle():
    assert nps.enrich_state("", 12, False, "", NOW)["status"] == "none"
    mid = nps.enrich_state(_iso(NOW - timedelta(hours=7)), 12, False, "", NOW)
    assert mid["status"] == "enriching" and mid["hoursLeft"] == 5.0
    assert mid["secondDoseDue"] is False
    # Split-dose protocol: the T+10 top-up comes due mid-soak, once.
    due = nps.enrich_state(_iso(NOW - timedelta(hours=10.5)), 12, True, "", NOW)
    assert due["secondDoseDue"] is True
    dosed = nps.enrich_state(_iso(NOW - timedelta(hours=10.5)), 12, True,
                             _iso(NOW - timedelta(minutes=5)), NOW)
    assert dosed["secondDoseDue"] is False
    assert nps.enrich_state(_iso(NOW - timedelta(hours=13)), 12, False, "", NOW)["status"] == "done"
    assert nps.enrich_state(_iso(NOW - timedelta(hours=19)), 12, False, "", NOW)["status"] == "overdue"


def _enrich_entry(dose_delay_h=0, remaining=300, mixed_hours_ago=10):
    # Container semantics: the brine being enriched is ALREADY loaded — give
    # the reservoir a batch of the requested age (wall clock; handlers do).
    mixed_at = ((datetime.now(timezone.utc) - timedelta(hours=mixed_hours_ago)).isoformat()
                if mixed_hours_ago is not None else "")
    entry = _v2_entry(reservoir={"volumeMl": 500, "remainingMl": remaining,
                                 "mixedAt": mixed_at})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["enrichment"] = {
        "hours": 12, "doseMl": 2, "productId": "selcon", "splitDose": True,
        "doseDelayH": dose_delay_h,
    }
    cfg["consumables"] = {"products": {"selcon": _product(
        name="Selcon", category="other", bottleMl=60, remainingMl=50,
        openedAt=_iso(datetime.now(timezone.utc) - timedelta(days=1)))}}
    return entry


def test_enrich_state_dose_delay_anchors_on_first_dose():
    # Reece's catch: instar I can't eat. Holding phase — no dose yet, +8 h
    # delay: percent 0, no clock, the dose comes due only past the molt.
    early = nps.enrich_state(_iso(NOW - timedelta(hours=3)), 12, False, "", NOW, "", 8)
    assert early["status"] == "enriching" and early["percent"] == 0.0
    assert early["firstDoseDue"] is False and early["hoursLeft"] is None
    due = nps.enrich_state(_iso(NOW - timedelta(hours=9)), 12, False, "", NOW, "", 8)
    assert due["firstDoseDue"] is True
    # Container semantics: the molt clock runs on the BATCH's load stamp —
    # engaging 1 h ago on a 9 h-old batch is due immediately.
    batch_due = nps.enrich_state(_iso(NOW - timedelta(hours=1)), 12, False, "", NOW,
                                 "", 8, _iso(NOW - timedelta(hours=9)))
    assert batch_due["firstDoseDue"] is True
    batch_young = nps.enrich_state(_iso(NOW - timedelta(hours=1)), 12, False, "", NOW,
                                   "", 8, _iso(NOW - timedelta(hours=3)))
    assert batch_young["firstDoseDue"] is False
    # Dosed: the soak counts from the DOSE — 5 h fed of 12 leaves 7.
    fed = nps.enrich_state(_iso(NOW - timedelta(hours=13)), 12, False, "", NOW,
                           _iso(NOW - timedelta(hours=5)), 8)
    assert fed["status"] == "enriching" and fed["hoursLeft"] == 7.0
    assert fed["firstDoseDue"] is False
    # Done anchors on the dose too, not the load.
    done = nps.enrich_state(_iso(NOW - timedelta(hours=21)), 12, False, "", NOW,
                            _iso(NOW - timedelta(hours=13)), 8)
    assert done["status"] == "done"
    # And the split top-up counts 10 h from the first dose.
    topup = nps.enrich_state(_iso(NOW - timedelta(hours=19)), 12, True, "", NOW,
                             _iso(NOW - timedelta(hours=10.5)), 8)
    assert topup["secondDoseDue"] is True


def test_ws_enrich_dose_delay_flow():
    # A YOUNG batch (3 h old, delay 8): engage holds — no debit, no dose —
    # and the top-up refuses to jump the queue. The dose logs later.
    entry = _enrich_entry(dose_delay_h=8, mixed_hours_ago=3)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_enrich(hass, conn, {"id": 1}))
    saved = entry.options[CONF_SETTINGS]
    assert saved["consumables"]["products"]["selcon"]["remainingMl"] == 50, \
        "no debit before the batch can eat"
    state = saved["nps"]["hatchery"]["enrichment"]["state"]
    assert not state["firstDoseAt"] and state["doseDelayH"] == 8
    assert state["batchLoadedAt"], "the soak must remember the batch's load stamp"
    run(integration.websocket_nps_enrich_second_dose(hass, conn, {"id": 2}))
    assert conn.errors and conn.errors[-1].code == "no_first_dose"
    run(integration.websocket_nps_enrich_dose(hass, conn, {"id": 3}))
    saved = entry.options[CONF_SETTINGS]
    assert saved["consumables"]["products"]["selcon"]["remainingMl"] == 48
    assert saved["nps"]["hatchery"]["enrichment"]["state"]["firstDoseAt"]
    run(integration.websocket_nps_enrich_dose(hass, conn, {"id": 4}))
    assert conn.errors[-1].code == "already_dosed"


def test_ws_enrich_old_batch_doses_immediately():
    # Reece's evening scenario: brine loaded at 8am, enriched at night — the
    # batch is past the molt, so the dose (and debit) happen at engage even
    # with a delay configured.
    entry = _enrich_entry(dose_delay_h=8, mixed_hours_ago=10)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_enrich(hass, conn, {"id": 1}))
    saved = entry.options[CONF_SETTINGS]
    assert saved["consumables"]["products"]["selcon"]["remainingMl"] == 48
    assert saved["nps"]["hatchery"]["enrichment"]["state"]["firstDoseAt"]
    assert not conn.errors


def test_enrich_state_reports_the_hours_to_the_planned_dose():
    # 0.7.168: the hold is advice — the card needs to know how far off the
    # planned feeding stage is, both while holding and after an early dose.
    holding = nps.enrich_state(_iso(NOW - timedelta(hours=1)), 12, False, "", NOW,
                               "", 8, _iso(NOW - timedelta(hours=2)))
    assert holding["firstDoseDue"] is False and holding["moltInHours"] == 6.0
    # Dosed 1 h ago on a batch loaded 3 h ago: the soak counts from the dose
    # (11 h left) and the planned feeding stage is still 5 h off.
    early = nps.enrich_state(_iso(NOW - timedelta(hours=1)), 12, False, "", NOW,
                             _iso(NOW - timedelta(hours=1)), 8, _iso(NOW - timedelta(hours=3)))
    assert early["status"] == "enriching" and early["hoursLeft"] == 11.0
    assert early["firstDoseDue"] is False and early["moltInHours"] == 5.0
    # Past the molt the number is 0; a no-delay protocol has none to report;
    # nor does an idle or finished soak.
    late = nps.enrich_state(_iso(NOW - timedelta(hours=1)), 12, False, "", NOW,
                            _iso(NOW - timedelta(hours=1)), 8, _iso(NOW - timedelta(hours=9)))
    assert late["moltInHours"] == 0.0
    assert nps.enrich_state(_iso(NOW - timedelta(hours=1)), 12, False, "", NOW)["moltInHours"] is None
    assert nps.enrich_state("", 12, False, "", NOW)["moltInHours"] is None
    assert nps.enrich_state(_iso(NOW - timedelta(hours=13)), 12, False, "", NOW)["moltInHours"] is None


def test_ws_enrich_dose_now_starts_the_soak_early():
    # Reece (2026-09-11): "can we make it possible to start brine shrimp
    # enrichment early" — ReefPhyto's live-algae enrichment goes in with
    # freshly hatched nauplii. A 2 h-old batch, delay 8: engage holds, then
    # the keeper doses now — debit, clock from the dose, an honest activity
    # row, and the molt push never fires for a dose already in.
    entry = _enrich_entry(dose_delay_h=8, mixed_hours_ago=2)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_enrich(hass, conn, {"id": 1}))
    assert entry.options[CONF_SETTINGS]["consumables"]["products"]["selcon"]["remainingMl"] == 50
    run(integration.websocket_nps_enrich_dose(hass, conn, {"id": 2}))
    assert not conn.errors, "an early dose must be accepted — the hold is advice"
    saved = entry.options[CONF_SETTINGS]
    assert saved["consumables"]["products"]["selcon"]["remainingMl"] == 48
    assert saved["nps"]["hatchery"]["enrichment"]["state"]["firstDoseAt"]
    assert any("dose added early" in str(item.get("message", ""))
               and "planned dose was +8 h" in str(item.get("message", ""))
               for item in saved["activity"]), "the log must say the dose went in early"
    run(integration.websocket_nps_summary(hass, conn, {"id": 3}))
    es = conn.results[-1].payload["hatchery"]["enrichment"]["state"]
    assert es["status"] == "enriching" and es["hoursLeft"] == 12.0, "the soak runs from the dose"
    assert es["firstDoseDue"] is False and es["moltInHours"] == 6.0
    run(integration.websocket_nps_enrich_dose(hass, conn, {"id": 4}))
    assert conn.errors[-1].code == "already_dosed"

    def _notes(nid):
        return [c for c in hass.services.calls
                if c.domain == "persistent_notification" and c.service == "create"
                and (c.data or {}).get("notification_id") == nid]

    # The batch crosses the molt with the dose already in: nothing to ask for.
    hatchery = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    for holder, key in ((hatchery["enrichment"]["state"], "batchLoadedAt"),
                        (hatchery["reservoir"], "mixedAt")):
        holder[key] = (datetime.fromisoformat(holder[key]) - timedelta(hours=7)).isoformat()
    run(integration._async_nps_hatch_ready_push(hass, entry))
    assert not _notes("openreef_enrich_dose"), "a dose already in must not be asked for again"
    assert not _notes("openreef_enrich_done"), "the soak is not done at 1 h"
    # And the done push counts its hours from the early dose.
    _elapse_soak(entry)
    run(integration._async_nps_hatch_ready_push(hass, entry))
    assert len(_notes("openreef_enrich_done")) == 1
    assert not _notes("openreef_enrich_dose")


def test_enrich_push_reminds_the_first_dose_once():
    entry = _enrich_entry(dose_delay_h=8)
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"] = integration._normalise_hatchery(cfg["nps"]["hatchery"], True)
    cfg["nps"]["hatchery"]["enrichment"]["state"].update({
        # Engaged only 1 h ago — but the BATCH is 9 h old: the dose is due.
        "startedAt": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        "batchLoadedAt": (datetime.now(timezone.utc) - timedelta(hours=9)).isoformat(),
        "enrichHours": 12, "doseDelayH": 8,
    })
    hass = FakeHass(entries=[entry])
    def _notes(nid):
        return [c for c in hass.services.calls
                if c.domain == "persistent_notification" and c.service == "create"
                and (c.data or {}).get("notification_id") == nid]
    run(integration._async_nps_hatch_ready_push(hass, entry))
    assert len(_notes("openreef_enrich_dose")) == 1, "the dose push should fire past the molt"
    assert not _notes("openreef_enrich_done"), "no done push before any food went in"
    run(integration._async_nps_hatch_ready_push(hass, entry))
    assert len(_notes("openreef_enrich_dose")) == 1, "the dose push must fire exactly once"


def _elapse_soak(entry):
    hatchery = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    state = hatchery["enrichment"]["state"]
    hours = float(state["enrichHours"]) + 0.01
    old_load = hatchery["reservoir"]["mixedAt"]
    for key in ("startedAt", "firstDoseAt", "batchLoadedAt"):
        if state.get(key):
            state[key] = (datetime.fromisoformat(state[key]) - timedelta(hours=hours)).isoformat()
    hatchery["reservoir"]["mixedAt"] = state["batchLoadedAt"]
    for row in hatchery["history"]:
        if row["harvestedAt"] == old_load:
            row["harvestedAt"] = state["batchLoadedAt"]


def test_ws_enrich_is_a_container_action():
    # Reece's mesh flow: "Enrich" soaks the LOADED brine and must NEVER touch
    # a running hatch. Soak done stamps the boost clock — nothing moves.
    entry = _enrich_entry()
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 1}))
    run(integration.websocket_nps_hatch_enrich(hass, conn, {"id": 2}))
    saved = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    assert saved["vessels"]["v1"]["state"]["hatchStartedAt"], \
        "the running hatch must be untouched"
    assert saved["enrichment"]["state"]["startedAt"], "the soak clock must start"
    assert saved["enrichment"]["state"]["batchLoadedAt"]
    products = entry.options[CONF_SETTINGS]["consumables"]["products"]
    assert products["selcon"]["remainingMl"] == 48                   # dose at engage (delay 0)
    run(integration.websocket_nps_hatch_enrich(hass, conn, {"id": 3}))
    assert conn.errors and conn.errors[-1].code == "enrich_busy"
    _elapse_soak(entry)
    run(integration.websocket_nps_enrich_loaded(hass, conn, {"id": 4}))
    saved = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    assert saved["reservoir"]["remainingMl"] == 300, "soak done moves NO volume"
    assert saved["reservoir"]["lastLoadEnriched"] is True
    assert saved["reservoir"]["enrichedAt"], "the boost decays from soak end"
    assert not saved["enrichment"]["state"]["startedAt"], "the soak must clear"
    assert not saved["history"], "a container soak inserts no journal row of its own"
    assert saved["vessels"]["v1"]["state"]["hatchStartedAt"], \
        "the hatch survives the whole soak lifecycle"


def test_ws_soak_done_badges_the_harvested_batch():
    # Reece's catch (0.7.112): every enriched batch after 0.7.70 lost its
    # journal badge — soak done stamped the container but never the row.
    # The row the HARVEST wrote is the one that earns "enriched N h", keyed
    # by the shared load stamp; no second row appears.
    entry = _enrich_entry(remaining=0, mixed_hours_ago=None)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 1}))
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 2, "harvested": True}))
    saved = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    assert len(saved["history"]) == 1 and not saved["history"][0].get("enriched")
    assert saved["history"][0]["vesselId"] == "v1"
    run(integration.websocket_nps_hatch_enrich(hass, conn, {"id": 3}))
    _elapse_soak(entry)
    run(integration.websocket_nps_enrich_loaded(hass, conn, {"id": 4}))
    saved = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    assert len(saved["history"]) == 1, "soak done badges the harvest row, never adds one"
    row = saved["history"][0]
    assert row["enriched"] is True and row["enrichedHours"] == 12.0
    assert row["vesselId"] == "v1", "the badge stays on the cone that hatched it"
    log = entry.options[CONF_SETTINGS]["activity"]
    assert any("Hatchery 1 batch is gut-loaded" in str(item.get("message", "")) for item in log), \
        "the log names the hatchery whose batch soaked"
    # A second harvest into the same container (top-up) then a second soak
    # badges the NEW row and leaves the first badge alone.
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 40, "action": "fill"}))
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 5}))
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 6, "harvested": True}))
    run(integration.websocket_nps_hatch_enrich(hass, conn, {"id": 7}))
    _elapse_soak(entry)
    run(integration.websocket_nps_enrich_loaded(hass, conn, {"id": 8}))
    saved = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    assert len(saved["history"]) == 2
    assert saved["history"][0]["enriched"] is True and saved["history"][1]["enriched"] is True


def test_ws_enrich_needs_loaded_brine():
    entry = _enrich_entry(remaining=0, mixed_hours_ago=None)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_enrich(hass, conn, {"id": 1}))
    assert conn.errors and conn.errors[-1].code == "no_brine"


def test_ws_enrich_second_dose_debits_once():
    entry = _enrich_entry()   # old batch → first dose at engage
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_enrich(hass, conn, {"id": 1}))
    run(integration.websocket_nps_enrich_second_dose(hass, conn, {"id": 2}))
    products = entry.options[CONF_SETTINGS]["consumables"]["products"]
    assert products["selcon"]["remainingMl"] == 46                   # 50 - 2 - 2
    assert entry.options[CONF_SETTINGS]["nps"]["hatchery"]["enrichment"]["state"]["secondDoseAt"]
    run(integration.websocket_nps_enrich_second_dose(hass, conn, {"id": 3}))
    assert conn.errors and conn.errors[-1].code == "already_dosed"


def test_enriched_load_caps_the_shelf_clock():
    # The HUFA boost is transient: enriched load = 12 h shelf warm, 48 h fridged.
    entry = _v2_entry(reservoir={"volumeMl": 500, "remainingMl": 300,
                                 "mixedAt": datetime.now(timezone.utc).isoformat(),
                                 "lastLoadEnriched": True})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"] = integration._normalise_hatchery(cfg["nps"]["hatchery"], True)
    _loaded, shelf_h, _rem, _rate = integration._nps_brine_supply(cfg)
    assert shelf_h == 12.0
    # The same batch in the feeding bottle, fridged the moment it was loaded
    # (0.7.116): the bottle's own clock reads the full 48 h.
    cfg["nps"]["hatchery"]["fridgeBottle"] = {
        "remainingMl": 300, "mixedAt": cfg["nps"]["hatchery"]["reservoir"]["mixedAt"],
        "refrigeratedAt": cfg["nps"]["hatchery"]["reservoir"]["mixedAt"],
        "lastLoadEnriched": True}
    bottle = integration._nps_fridge_bottle_state(cfg, datetime.now(timezone.utc))
    assert abs(bottle["shelfHours"] - 48.0) < 0.05
    # Container soak (0.7.70): the boost decays from SOAK END, so an evening
    # enrich of a morning batch keeps an honest clock — loaded 6 h ago,
    # soaked done 1 h ago, room temp: shelf = min(24, 5 + 12) = 17 h.
    cfg["nps"]["hatchery"]["reservoir"].update({
        "fridgeSavedH": 0,
        "mixedAt": (datetime.now(timezone.utc) - timedelta(hours=6)).isoformat(),
        "enrichedAt": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
    })
    _loaded, shelf_h, _rem, _rate = integration._nps_brine_supply(cfg)
    assert abs(shelf_h - 17.0) < 0.1


def test_enrich_push_fires_done_and_topup_once():
    entry = _enrich_entry()
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"] = integration._normalise_hatchery(cfg["nps"]["hatchery"], True)
    cfg["nps"]["hatchery"]["enrichment"]["state"].update({
        "startedAt": (datetime.now(timezone.utc) - timedelta(hours=10.5)).isoformat(),
        "enrichHours": 12,
    })
    hass = FakeHass(entries=[entry])
    def _topups():
        return [c for c in hass.services.calls
                if c.domain == "persistent_notification" and c.service == "create"
                and (c.data or {}).get("notification_id") == "openreef_enrich_topup"]
    run(integration._async_nps_hatch_ready_push(hass, entry))
    assert len(_topups()) == 1, "the split-dose top-up should notify at T+10"
    run(integration._async_nps_hatch_ready_push(hass, entry))
    assert len(_topups()) == 1, "the top-up must notify exactly once"
    # Roll the soak past done: the finish push fires once too.
    cfg = integration._config_from_entry(entry)
    cfg["nps"]["hatchery"]["enrichment"]["state"]["startedAt"] = (
        datetime.now(timezone.utc) - timedelta(hours=13)).isoformat()
    integration._persist_entry_config(hass, entry, cfg)
    def _dones():
        return [c for c in hass.services.calls
                if c.domain == "persistent_notification" and c.service == "create"
                and (c.data or {}).get("notification_id") == "openreef_enrich_done"]
    run(integration._async_nps_hatch_ready_push(hass, entry))
    assert len(_dones()) == 1, "the enrichment-done push should fire"
    run(integration._async_nps_hatch_ready_push(hass, entry))
    assert len(_dones()) == 1, "the done push must fire exactly once"


def test_hatchery_standalone_gate():
    # 0.7.71: hatchery.enabled inherits nps.enabled for existing configs, and
    # an explicit choice wins in both directions (breeders: NPS off, rig on).
    on = integration._normalise_core_config({"nps": {"enabled": True}})
    assert on["nps"]["hatchery"]["enabled"] is True
    off = integration._normalise_core_config({"nps": {"enabled": False}})
    assert off["nps"]["hatchery"]["enabled"] is False
    standalone = integration._normalise_core_config(
        {"nps": {"enabled": False, "hatchery": {"enabled": True}}})
    assert standalone["nps"]["hatchery"]["enabled"] is True
    opted_out = integration._normalise_core_config(
        {"nps": {"enabled": True, "hatchery": {"enabled": False}}})
    assert opted_out["nps"]["hatchery"]["enabled"] is False


def test_hatch_ready_push_fires_for_standalone_hatcheries():
    entry = _v2_entry()
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["enabled"] = False
    cfg["nps"]["hatchery"]["enabled"] = True
    cfg["nps"]["hatchery"]["vessels"]["v1"]["state"] = {
        "hatchStartedAt": (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat(),
        "eggType": "standard", "hatchHours": 24, "readyNotifiedAt": "",
    }
    hass = FakeHass(entries=[entry])
    run(integration._async_nps_hatch_ready_push(hass, entry))
    pushes = [c for c in hass.services.calls
              if c.domain == "persistent_notification" and c.service == "create"]
    assert pushes, "a breeder with NPS off must still get the harvest push"


def test_egg_type_hours_and_normaliser():
    assert nps.egg_type_hours("decapsulated") == 24
    assert nps.egg_type_hours("nonsense") == 24        # unknown → standard
    config = integration._normalise_core_config({
        "nps": {"hatchery": {"eggType": "made_up", "hatchHours": 200}},
    })
    hatchery = config["nps"]["hatchery"]
    assert hatchery["eggType"] == "standard"
    assert hatchery["hatchHours"] == 48                # clamped
    # v2: the single clock migrated into vessel v1.
    assert hatchery["vessels"]["v1"]["state"]["hatchStartedAt"] == ""


def test_ws_hatch_start_and_cancel():
    entry = _entry({})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 1}))
    vessels = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]
    assert vessels["v1"]["state"]["hatchStartedAt"], "hatch start did not stamp the clock"
    # Per-batch stamps: the batch carries its own egg type + hours (v2).
    assert vessels["v1"]["state"]["eggType"] == "standard"
    assert vessels["v1"]["state"]["hatchHours"] == 24
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 2}))
    assert entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]["v1"]["state"]["hatchStartedAt"] == ""
    assert not conn.errors


def _hatch_reminder_entry(hatch_hours=36, harvest_snooze=None, started=""):
    entry = _entry({})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"] = {"hatchHours": hatch_hours,
                              "state": {"hatchStartedAt": started}}
    cfg["maintenance"] = {
        "seeded": True,
        "enabled": True,
        "tasks": {
            "brine_hatch_start": {
                "label": "Start brine shrimp hatch", "enabled": True,
                "cadenceDays": 2, "criticalAfterDays": 4,
                "cadenceHours": hatch_hours, "criticalAfterHours": hatch_hours + 24,
                "snoozedUntil": _iso(NOW + timedelta(hours=5)),
            },
            "brine_hatch_harvest": {
                "label": "Harvest, rinse & load brine", "enabled": True,
                "cadenceDays": 2, "criticalAfterDays": 4,
                "cadenceHours": hatch_hours, "criticalAfterHours": hatch_hours + 12,
                "snoozedUntil": harvest_snooze,
            },
        },
        "completions": {},
    }
    return entry


def test_ws_hatch_start_syncs_the_reminders():
    # Starting a hatch IS the "start" chore — it gets logged done (hatchery-
    # sourced, snooze cleared) — and the harvest reminder is pointed at the
    # moment this hatch ripens: snoozed until now + hatchHours.
    entry = _hatch_reminder_entry(hatch_hours=36)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    before = datetime.now(timezone.utc)
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 1}))
    saved = entry.options[CONF_SETTINGS]["maintenance"]
    logged = saved["completions"]["brine_hatch_start"]
    assert logged and logged[0]["source"] == "hatchery"
    assert not saved["tasks"]["brine_hatch_start"].get("snoozedUntil")
    assert saved["tasks"]["brine_hatch_harvest"]["cadenceHours"] == 36  # survives the save
    snooze = datetime.fromisoformat(saved["tasks"]["brine_hatch_harvest"]["snoozedUntil"])
    hours_out = (snooze - before).total_seconds() / 3600.0
    assert 35.9 < hours_out < 36.2, f"harvest reminder should land ~36 h out, got {hours_out}"
    assert not conn.errors


def test_ws_hatch_start_earlier_uses_actual_time_for_countdown_and_reminders():
    now = datetime.now(timezone.utc)
    started = now - timedelta(hours=12)
    entry = _rack_entry(now)
    _mixing_station_for_hatchery(entry)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    # The client's local time includes its offset; storage and clocks use UTC.
    local_start = started.astimezone(timezone(timedelta(hours=1))).isoformat()
    run(integration.websocket_nps_hatch_start(
        hass, conn, {"id": 1, "vessel_id": "v2", "started_at": local_start}))
    saved = entry.options[CONF_SETTINGS]
    state = saved["nps"]["hatchery"]["vessels"]["v2"]["state"]
    assert not conn.errors
    assert state["hatchStartedAt"] == started.isoformat()
    assert state["eggType"] == "decapsulated" and state["hatchHours"] == 16
    assert not saved["nps"]["hatchery"]["vessels"]["v1"]["state"]["hatchStartedAt"]
    clock = nps.hatch_state(state["hatchStartedAt"], state["hatchHours"], now)
    assert clock["status"] == "incubating" and clock["hoursLeft"] == 4
    maintenance = saved["maintenance"]
    assert maintenance["completions"]["brine_hatch_start_v2"][0]["timestamp"] == started.isoformat()
    assert not maintenance["completions"].get("brine_hatch_start")
    assert maintenance["tasks"]["brine_hatch_harvest_v2"]["snoozedUntil"] == (
        started + timedelta(hours=16)).isoformat()
    assert _mix_litres(entry) == 39.3, "late logging accounts for the cone's water once"
    assert any(started.isoformat() in row["message"] for row in saved["activity"])
    # A repeat submission cannot restart the batch or debit the water twice.
    before = _deepcopy(saved)
    run(integration.websocket_nps_hatch_start(
        hass, conn, {"id": 2, "vessel_id": "v2", "started_at": local_start}))
    assert conn.errors[-1].code == "vessel_busy"
    assert entry.options[CONF_SETTINGS] == before


def test_ws_hatch_start_earlier_ready_or_overdue_clears_stale_harvest_snooze():
    for elapsed, expected in ((37, "ready"), (72, "overdue")):
        now = datetime.now(timezone.utc)
        started = now - timedelta(hours=elapsed)
        entry = _hatch_reminder_entry(
            hatch_hours=36, harvest_snooze=_iso(now + timedelta(hours=48)))
        hass = FakeHass(entries=[entry])
        conn = FakeConnection()
        run(integration.websocket_nps_hatch_start(
            hass, conn, {"id": 1, "started_at": started.isoformat().replace("+00:00", "Z")}))
        assert not conn.errors
        saved = entry.options[CONF_SETTINGS]
        assert saved["maintenance"]["tasks"]["brine_hatch_harvest"]["snoozedUntil"] is None
        state = saved["nps"]["hatchery"]["vessels"]["v1"]["state"]
        assert nps.hatch_state(state["hatchStartedAt"], state["hatchHours"], now)["status"] == expected
        assert not state["readyNotifiedAt"], "the ready notification must remain eligible"
        assert saved["maintenance"]["completions"]["brine_hatch_start"][0]["timestamp"] == started.isoformat()


def test_ws_hatch_start_rejects_bad_or_future_time_without_saving():
    now = datetime.now(timezone.utc)
    for value, code in [
        ("", "invalid_started_at"), ("invalid", "invalid_started_at"),
        ("2026-02-30T21:00:00Z", "invalid_started_at"),
        ("2026-08-12T21:00:00", "invalid_started_at"),
        (None, "invalid_started_at"),
        ((now + timedelta(hours=1)).isoformat(), "future_started_at"),
    ]:
        entry = _rack_entry(now)
        _mixing_station_for_hatchery(entry)
        before = _deepcopy(entry.options[CONF_SETTINGS])
        hass = FakeHass(entries=[entry])
        conn = FakeConnection()
        run(integration.websocket_nps_hatch_start(
            hass, conn, {"id": 1, "vessel_id": "v1", "started_at": value}))
        assert conn.errors[-1].code == code, value
        assert entry.options[CONF_SETTINGS] == before, "invalid starts must not alter any ledger"
        assert not hass.services.calls


def test_ws_hatch_start_earlier_rejects_unknown_vessel():
    entry = _v2_entry()
    before = _deepcopy(entry.options[CONF_SETTINGS])
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_start(hass, conn, {
        "id": 1, "vessel_id": "missing",
        "started_at": (datetime.now(timezone.utc) - timedelta(hours=12)).isoformat(),
    }))
    assert conn.errors[-1].code == "unknown_vessel"
    assert entry.options[CONF_SETTINGS] == before


def test_ws_hatch_cancel_harvested_logs_the_chore():
    # "Hatched & loaded" chains a harvested cancel: the harvest chore is done.
    entry = _hatch_reminder_entry(harvest_snooze=_iso(NOW + timedelta(hours=30)),
                                  started=_iso(NOW - timedelta(hours=6)))
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 1, "harvested": True}))
    saved = entry.options[CONF_SETTINGS]["maintenance"]
    logged = saved["completions"].get("brine_hatch_harvest") or []
    assert logged and logged[0]["source"] == "hatchery"
    assert not saved["tasks"]["brine_hatch_harvest"].get("snoozedUntil")


def test_ws_hatch_plain_cancel_only_drops_the_stale_snooze():
    # Abandoning a batch logs NOTHING (nothing was harvested) but drops a
    # harvest snooze that now points at a hatch that will never come ripe.
    future = datetime.now(timezone.utc) + timedelta(hours=30)
    entry = _hatch_reminder_entry(harvest_snooze=future.isoformat(),
                                  started=_iso(NOW - timedelta(hours=6)))
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 1}))
    saved = entry.options[CONF_SETTINGS]["maintenance"]
    assert not (saved["completions"].get("brine_hatch_harvest") or [])
    assert not saved["tasks"]["brine_hatch_harvest"].get("snoozedUntil")


def test_ws_summary_carries_hatchery():
    entry = _entry({})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    hatchery = conn.results[-1].payload["hatchery"]
    assert hatchery["state"]["status"] == "none"
    assert len(hatchery["eggTypes"]) == 4
    assert hatchery["nextHatch"]["status"] == "no_brine"


def test_ws_summary_hand_dose_brine_clocks():
    # No linked channel: the hatchery's own "Hatched & loaded" stamp drives
    # the prime/freshness clocks AND the next-hatch advice.
    entry = _entry({})
    cfg = entry.options[CONF_SETTINGS]
    loaded = (datetime.now(timezone.utc) - timedelta(hours=4)).isoformat()
    cfg["nps"]["hatchery"] = {"hatchHours": 24,
                              "state": {"hatchStartedAt": "", "loadedAt": loaded}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    payload = conn.results[-1].payload
    fx = payload["feedExchange"]
    assert fx["channelId"] == ""
    assert fx["prime"]["status"] == "prime"
    assert fx["freshness"]["status"] == "fresh"
    next_hatch = payload["hatchery"]["nextHatch"]
    # The current batch is already 4 h old, so start now; equal steady-state
    # cycles do not require structural overlap if harvest handling overlaps restart.
    assert next_hatch["status"] == "start_now"
    assert next_hatch["overlap"] is False


def test_ws_summary_never_calls_an_enriched_batch_stale():
    """The whole of Reece's 0.7.89 report in one assert set: load, wait out the
    molt, soak 12 h, and the card used to answer "past prime, hatch fresh" —
    about the batch it had just had him gut-load. Now the boost clock rules,
    and the container's shelf runs to the end of that boost too."""
    now = datetime.now(timezone.utc)
    entry = _entry({})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"] = {
        "hatchHours": 34,
        "reservoir": {"volumeMl": 750, "remainingMl": 500,
                      "mixedAt": (now - timedelta(hours=26)).isoformat(),
                      "refrigerated": False, "lastLoadEnriched": True,
                      "enrichedAt": (now - timedelta(hours=4)).isoformat()},
    }
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    payload = conn.results[-1].payload
    prime = payload["feedExchange"]["prime"]
    assert prime["status"] == "gutloaded"        # 26 h old, and NOT fading
    assert prime["primeLeftHours"] == 8.0        # 12 h room hold, 4 h spent
    container = payload["hatchery"]["reservoir"]
    # Soak ended 22 h after the load, so the window is 22 + 12 — the old min()
    # against the 24 h yolk shelf declared it stale two hours ago.
    assert container["shelfHours"] == 34.0
    assert payload["feedExchange"]["freshness"]["status"] != "stale"
    # And the molt advice is on the payload for the card to argue with.
    assert "instar" in payload["hatchery"]


def test_ws_hatch_loaded_stamps_the_hand_dose_clock():
    # Harvested without a pump: loadedAt is stamped, and the overlap case
    # (24 h hatch vs 24 h shelf) re-anchors the start reminder to DUE NOW —
    # a stale snooze must not suppress it. Started relative to REAL now: the
    # handler computes actualHours against the wall clock.
    entry = _hatch_reminder_entry(
        hatch_hours=24,
        started=(datetime.now(timezone.utc) - timedelta(hours=25)).isoformat())
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    before = datetime.now(timezone.utc)
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 1, "harvested": True}))
    saved = entry.options[CONF_SETTINGS]
    # v2: the load stamp lives on the container ledger (reservoir.mixedAt).
    loaded = saved["nps"]["hatchery"]["reservoir"]["mixedAt"]
    assert loaded and datetime.fromisoformat(loaded) >= before - timedelta(seconds=5)
    assert not saved["maintenance"]["tasks"]["brine_hatch_start"].get("snoozedUntil")
    # The harvested batch's story landed in the history (learned-clock feed).
    history = saved["nps"]["hatchery"]["history"]
    assert history and history[0]["plannedHours"] == 24
    assert 24.9 < history[0]["actualHours"] < 25.2


def test_ws_hatch_loaded_snoozes_start_to_the_smart_time():
    # An 8 h hatch against the 24 h shelf: the next start lands at
    # 24 - (8 + 1) = 15 h out, and the start reminder snoozes right to it.
    entry = _hatch_reminder_entry(hatch_hours=8,
                                  started=_iso(NOW - timedelta(hours=9)))
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    before = datetime.now(timezone.utc)
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 1, "harvested": True}))
    saved = entry.options[CONF_SETTINGS]
    snooze = saved["maintenance"]["tasks"]["brine_hatch_start"]["snoozedUntil"]
    hours_out = (datetime.fromisoformat(snooze) - before).total_seconds() / 3600.0
    assert 14.9 < hours_out < 15.2, f"start reminder should snooze ~15 h, got {hours_out}"


def test_capture_trigger_registered_for_feed_exchange():
    config = integration._normalise_core_config({})
    assert config["capture"]["triggers"]["npsFeedExchange"] is False
    assert integration.CAPTURE_TRIGGER_FIELD["nps_feed_exchange"] == "npsFeedExchange"


def test_ws_summary_carries_stage_d_blocks():
    entry = _entry({"phyto": _product()})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    payload = conn.results[-1].payload
    assert payload["speciesLibrary"]
    assert "gaps" in payload["speciesPlan"]
    assert payload["budget"] == {"available": False}   # no usage logged yet




# ------------------------------------------------- the mixing station pays
# for hatch water (doc §30)

def _mixing_station_for_hatchery(entry, *, coupled=True, guard="warn", litres=40.0):
    cfg = entry.options[CONF_SETTINGS]
    cfg["mixingStation"] = {
        "enabled": True, "layout": "dual",
        "vessels": {"rodi": {"volumeLitres": 50, "estimatedLitres": 40},
                    "mix": {"volumeLitres": 50, "estimatedLitres": litres, "contents": "salt"}},
        "salt": {"brand": "nyos_pure", "targetPpt": 35.0, "mixHours": 0, "customGPerL": 0},
        "storage": {"circulateEveryH": 6, "circulateForMin": 10, "retestAfterDays": 7},
        "batch": {"state": "storing", "type": "salt", "litres": litres, "usedLitres": 0,
                  "stageAt": _iso(NOW), "testedAt": _iso(NOW)},
        "integrations": {"awcGuard": guard, "hatcheryFromVessel": coupled},
    }


def _mix_litres(entry):
    return entry.options[CONF_SETTINGS]["mixingStation"]["vessels"]["mix"]["estimatedLitres"]


def test_hatchery_from_vessel_defaults_on():
    cfg = integration._normalise_core_config({"mixingStation": {"enabled": True}})
    assert cfg["mixingStation"]["integrations"]["hatcheryFromVessel"] is True
    cfg = integration._normalise_core_config(
        {"mixingStation": {"integrations": {"hatcheryFromVessel": False}}})
    assert cfg["mixingStation"]["integrations"]["hatcheryFromVessel"] is False


def test_ws_hatch_start_draws_the_cone_from_the_mix_vessel():
    # Reece (0.7.113): a 0.5 L hatchery set up in settings takes 0.5 L of
    # saltwater out of the mixing station's vessel the moment a hatch starts.
    entry = _v2_entry(vessels={
        "v1": {"name": "Hatchery 1", "volumeL": 0.5, "state": {}},
        "v2": {"name": "Hatchery 2", "volumeL": 0.7, "state": {}},
    })
    _mixing_station_for_hatchery(entry)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 1}))
    assert _mix_litres(entry) == 39.5, "the 0.5 L cone must leave the vessel ledger"
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 2}))
    assert _mix_litres(entry) == 38.8, "the second cone draws its own 0.7 L"
    log = entry.options[CONF_SETTINGS]["activity"]
    assert any("0.5 L drawn by the hatch in Hatchery 1" in str(i.get("message", "")) for i in log)


def test_ws_harvest_backflush_draws_the_container_fill_from_the_mix_vessel():
    # The harvest backflushes the nauplii home on fresh 35 ppt — a 750 ml
    # container filled from empty is 0.75 L out of the vessel. A top-up onto
    # a half-full container draws only what the container actually gained.
    entry = _v2_entry(vessels={"v1": {"name": "Hatchery 1", "volumeL": 0.5, "state": {}}},
                      reservoir={"volumeMl": 750, "remainingMl": 0, "loadVolumeMl": 0})
    _mixing_station_for_hatchery(entry)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 1}))
    assert _mix_litres(entry) == 39.5
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 2, "harvested": True}))
    assert entry.options[CONF_SETTINGS]["nps"]["hatchery"]["reservoir"]["remainingMl"] == 750
    assert _mix_litres(entry) == 38.75, "the 750 ml backflush must leave the vessel"
    log = entry.options[CONF_SETTINGS]["activity"]
    assert any("0.75 L drawn by the brine backflush" in str(i.get("message", "")) for i in log)
    # Second batch: the container still holds 750 ml (top-to-full) — refuse
    # the harvest without consuming the batch or drawing backflush water.
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 3}))
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 4, "harvested": True}))
    assert conn.errors[-1].code == "container_full"
    assert entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]["v1"]["state"]["hatchStartedAt"]
    assert _mix_litres(entry) == 38.25, "a full container gains nothing, draws nothing"
    # A cancelled (not harvested) hatch never backflushes — no container draw.
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 5, "harvested": False}))
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 6}))
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 7, "harvested": False}))
    assert _mix_litres(entry) == 37.75


def test_ws_hatchery_draw_respects_the_toggle_and_the_guard():
    entry = _v2_entry(vessels={"v1": {"name": "Hatchery 1", "volumeL": 0.5, "state": {}}},
                      reservoir={"volumeMl": 750, "remainingMl": 0, "loadVolumeMl": 0})
    _mixing_station_for_hatchery(entry, coupled=False)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 1}))
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 2, "harvested": True}))
    assert _mix_litres(entry) == 40.0, "unticked: the keeper's hatch water comes from elsewhere"
    entry2 = _v2_entry(vessels={"v1": {"name": "Hatchery 1", "volumeL": 0.5, "state": {}}})
    _mixing_station_for_hatchery(entry2, guard="off")
    hass2 = FakeHass(entries=[entry2])
    run(integration.websocket_nps_hatch_start(hass2, FakeConnection(), {"id": 1}))
    assert _mix_litres(entry2) == 40.0, "guard Off: the ledger is never touched from outside"


# ------------------------------------------------- the per-batch fridge and
# the hatchery audit (doc §12, 0.7.115)

def test_brine_window_is_a_two_rate_clock():
    loaded = _iso(NOW - timedelta(hours=12))
    # Never fridged: the room window, full stop.
    assert nps.brine_window_hours(loaded, NOW, 24, 48) == 24.0
    # Fridged at load: the full fridge window.
    assert nps.brine_window_hours(loaded, NOW, 24, 48, loaded) == 48.0
    # Fridged after 12 warm hours of a 24 h window: half the life is left and
    # it is spent at the slow rate — 12 + 24 = 36 h from load, not 48.
    assert nps.brine_window_hours(loaded, NOW, 24, 48, loaded) == 48.0
    late = nps.brine_window_hours(loaded, NOW, 24, 48, _iso(NOW))
    assert late == 36.0
    # Fridged once it is already spent: nothing comes back.
    spent = _iso(NOW - timedelta(hours=30))
    assert nps.brine_window_hours(spent, NOW, 24, 48, _iso(NOW)) == 24.0
    # Banked credit from an earlier spell extends the room window.
    assert nps.brine_window_hours(loaded, NOW, 24, 48, None, 5.0) == 29.0
    # Exit: 20 h at 4 °C on a 24/48 clock spends 10 warm-equivalent hours and
    # banks the other 10.
    cold_h, saved_h = nps.fridge_saved_on_exit(_iso(NOW - timedelta(hours=20)), NOW, 24, 48)
    assert cold_h == 20.0 and saved_h == 10.0
    # A fridge no better than the room banks nothing.
    assert nps.fridge_saved_on_exit(_iso(NOW - timedelta(hours=20)), NOW, 24, 24)[1] == 0.0


def test_prime_yolk_window_is_fridge_aware_per_batch():
    # The old fixed 24 h called a cold unfed batch "fading" while the container
    # beside it read fresh for 48 h. Loaded 30 h ago, fridged after 6 h warm:
    # 6 + (18/24) * 48 = 42 h window -> still prime with 12 h left.
    loaded = _iso(NOW - timedelta(hours=30))
    st = nps.hatch_prime_state(loaded, NOW, fridged_at_iso=_iso(NOW - timedelta(hours=24)))
    assert st["status"] == "prime" and st["refrigerated"] is True
    assert st["windowHours"] == 42.0 and st["primeLeftHours"] == 12.0
    # Same batch never fridged: fading, as before.
    assert nps.hatch_prime_state(loaded, NOW)["status"] == "fading"
    # The boost window rides the same clock from the soak end.
    soaked = _iso(NOW - timedelta(hours=20))
    st = nps.hatch_prime_state(loaded, NOW, soaked, fridged_at_iso=_iso(NOW - timedelta(hours=14)))
    # 6 h warm of a 12 h hold = half left, spent at 48 h rate: 6 + 24 = 30 h hold.
    assert st["status"] == "gutloaded" and st["windowHours"] == 30.0
    assert st["primeLeftHours"] == 10.0


def test_legacy_fridge_stamps_migrate_to_the_feeding_bottle():
    loaded = _iso(NOW - timedelta(hours=3))
    # Pre-0.7.115 global toggle: the current load moves to the bottle, cold
    # since its window began. The container comes back empty and warm.
    cfg = integration._normalise_hatchery({"reservoir": {
        "volumeMl": 500, "remainingMl": 300, "mixedAt": loaded, "refrigerated": True}}, True)
    assert "refrigerated" not in cfg["reservoir"] and "refrigeratedAt" not in cfg["reservoir"]
    assert cfg["reservoir"]["remainingMl"] == 0 and cfg["reservoir"]["mixedAt"] == ""
    bottle = cfg["fridgeBottle"]
    assert bottle["remainingMl"] == 300 and bottle["mixedAt"] == loaded
    assert bottle["refrigeratedAt"] == loaded
    # 0.7.115's container stamp: the same move, stamp and credit ride along,
    # the enriched anchors carry.
    soaked = _iso(NOW - timedelta(hours=1))
    cold = _iso(NOW - timedelta(minutes=30))
    cfg = integration._normalise_hatchery({"reservoir": {
        "volumeMl": 500, "remainingMl": 300, "mixedAt": loaded, "refrigeratedAt": cold,
        "fridgeSavedH": 2.5, "lastLoadEnriched": True, "enrichedAt": soaked}}, True)
    bottle = cfg["fridgeBottle"]
    assert bottle["refrigeratedAt"] == cold and bottle["fridgeSavedH"] == 2.5
    assert bottle["lastLoadEnriched"] is True and bottle["enrichedAt"] == soaked
    assert cfg["reservoir"]["lastLoadEnriched"] is False and cfg["reservoir"]["fridgeSavedH"] == 0
    # A stamp on an EMPTY container is just dropped.
    cfg = integration._normalise_hatchery({"reservoir": {
        "volumeMl": 500, "remainingMl": 0, "refrigeratedAt": cold}}, True)
    assert cfg["fridgeBottle"]["remainingMl"] == 0 and cfg["fridgeBottle"]["mixedAt"] == ""
    # A stored bottle survives the normaliser untouched.
    cfg = integration._normalise_hatchery({"fridgeBottle": {
        "remainingMl": 400, "mixedAt": loaded, "refrigeratedAt": cold}}, True)
    assert cfg["fridgeBottle"]["remainingMl"] == 400
    assert cfg["fridgeBottle"]["refrigeratedAt"] == cold


def _bottle(entry):
    return entry.options[CONF_SETTINGS]["nps"]["hatchery"]["fridgeBottle"]


def test_ws_fridge_fill_drains_the_container_into_the_bottle():
    now = datetime.now(timezone.utc)
    loaded = (now - timedelta(hours=6)).isoformat()
    entry = _v2_entry(reservoir={"volumeMl": 750, "remainingMl": 500, "mixedAt": loaded})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 1, "action": "fill"}))
    res = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["reservoir"]
    bottle = _bottle(entry)
    assert res["remainingMl"] == 0 and res["mixedAt"] == "", \
        "the container is drained — free for the next hatch"
    assert bottle["remainingMl"] == 500 and bottle["mixedAt"] == loaded
    assert bottle["refrigeratedAt"], "the stamp says WHEN it went cold"
    # Nothing left to fill from.
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 2, "action": "fill"}))
    assert conn.errors and conn.errors[-1].code == "no_brine"
    # The summary: the bottle wears its OWN clock — 6 h warm of 24 then cold
    # = 6 + (18/24) * 48 = 42 h from load, 36 h of it still to come.
    run(integration.websocket_nps_summary(hass, conn, {"id": 3}))
    hatchery = conn.results[-1].payload["hatchery"]
    bottle_sum = hatchery["fridgeBottle"]
    assert bottle_sum["remainingMl"] == 500 and abs(bottle_sum["shelfHours"] - 42.0) < 0.1
    assert bottle_sum["freshness"]["status"] == "fresh"
    assert abs(bottle_sum["freshness"]["hoursLeft"] - 36.0) < 0.1
    assert "refrigerated" not in hatchery["reservoir"], "the container is never the cold thing"
    assert hatchery["reservoir"]["freshness"] is None, "the container is empty"
    # Next-hatch planning counts the bottle as supply: its clock, its volume.
    assert abs(hatchery["nextHatch"]["shelfHours"] - 42.0) < 0.1
    log = entry.options[CONF_SETTINGS]["activity"]
    assert any("drained into the feeding bottle" in str(i.get("message", "")) for i in log)


def test_ws_fridge_fill_refusals_and_the_enriched_bottle():
    now = datetime.now(timezone.utc)
    # Stale brine: the fridge won't bring it back.
    entry = _v2_entry(reservoir={"volumeMl": 750, "remainingMl": 500,
                                 "mixedAt": (now - timedelta(hours=30)).isoformat()})
    conn = FakeConnection()
    run(integration.websocket_nps_fridge_bottle(FakeHass(entries=[entry]), conn,
                                                {"id": 1, "action": "fill"}))
    assert conn.errors and conn.errors[-1].code == "stale_brine"
    # Mid-soak: the soak needs to stay warm.
    entry = _enrich_entry(mixed_hours_ago=10)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_enrich(hass, conn, {"id": 1}))
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 2, "action": "fill"}))
    assert conn.errors and conn.errors[-1].code == "soaking"
    # Soak done, then fill: the gut-loaded batch goes cold on the BOOST clock.
    _elapse_soak(entry)
    run(integration.websocket_nps_enrich_loaded(hass, conn, {"id": 3}))
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 4, "action": "fill"}))
    bottle = _bottle(entry)
    assert bottle["lastLoadEnriched"] is True and bottle["enrichedAt"] and bottle["refrigeratedAt"]
    run(integration.websocket_nps_summary(hass, conn, {"id": 5}))
    bottle_sum = conn.results[-1].payload["hatchery"]["fridgeBottle"]
    assert bottle_sum["lastLoadEnriched"] is True
    assert bottle_sum["shelfHours"] > 48, "soak offset + the 48 h cold boost hold"
    assert bottle_sum["shelfHours"] <= 72
    # A stale bottle refuses a refill until it is emptied.
    entry = _v2_entry(reservoir={"volumeMl": 750, "remainingMl": 500, "mixedAt": now.isoformat()})
    entry.options[CONF_SETTINGS]["nps"]["hatchery"]["fridgeBottle"] = {
        "remainingMl": 200, "mixedAt": (now - timedelta(hours=60)).isoformat(),
        "refrigeratedAt": (now - timedelta(hours=59)).isoformat()}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 1, "action": "fill"}))
    assert conn.errors and conn.errors[-1].code == "bottle_stale"
    run(integration.websocket_nps_summary(hass, conn, {"id": 2}))
    assert conn.results[-1].payload["hatchery"]["fridgeBottle"]["freshness"]["status"] == "stale"
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 3, "action": "empty"}))
    assert _bottle(entry)["remainingMl"] == 0 and _bottle(entry)["mixedAt"] == ""
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 4, "action": "fill"}))
    assert _bottle(entry)["remainingMl"] == 500


def test_ws_fridge_feed_return_and_empty():
    now = datetime.now(timezone.utc)
    loaded = (now - timedelta(hours=26)).isoformat()
    entry = _v2_entry(reservoir={"volumeMl": 750, "remainingMl": 0, "loadVolumeMl": 0})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["fridgeBottle"] = {
        "remainingMl": 400, "mixedAt": loaded,
        "refrigeratedAt": (now - timedelta(hours=20)).isoformat()}
    cfg["nps"]["hatchery"]["handFeed"] = {"defaultDoseMl": 30, "feedsPerDay": 2}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    # Feed by hand from the bottle: the default dose, then an explicit one.
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 1, "action": "feed"}))
    assert _bottle(entry)["remainingMl"] == 370
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 2, "action": "feed", "ml": 70}))
    assert _bottle(entry)["remainingMl"] == 300
    log = entry.options[CONF_SETTINGS]["activity"]
    assert any("Hand-fed 70 ml of live brine from the fridge bottle" in str(i.get("message", ""))
               for i in log)
    # Pour back: 20 h cold on a 24/48 clock banks 10 h; the container takes
    # the batch, its load stamp and the credit.
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 3, "action": "return"}))
    res = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["reservoir"]
    assert res["remainingMl"] == 300 and res["mixedAt"] == loaded
    assert abs(res["fridgeSavedH"] - 10.0) < 0.05
    assert _bottle(entry)["remainingMl"] == 0 and _bottle(entry)["refrigeratedAt"] == ""
    # 26 h old with 10 h banked: the room clock reads a 34 h window.
    _l, shelf_h, _r, _rt = integration._nps_brine_supply(
        integration._config_from_entry(entry), now)
    assert abs(shelf_h - 34.0) < 0.1
    log = entry.options[CONF_SETTINGS]["activity"]
    assert any("poured back" in str(i.get("message", "")) and "banked" in str(i.get("message", ""))
               for i in log)
    # Empty bottle: feed / return / empty all say so.
    for action in ("feed", "return", "empty"):
        run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 9, "action": action}))
        assert conn.errors[-1].code == "bottle_empty"


def test_ws_fridge_fill_on_top_and_return_keep_the_older_clock():
    now = datetime.now(timezone.utc)
    older = (now - timedelta(hours=20)).isoformat()
    entry = _v2_entry(reservoir={"volumeMl": 750, "remainingMl": 300, "loadVolumeMl": 0,
                                 "mixedAt": now.isoformat()})
    entry.options[CONF_SETTINGS]["nps"]["hatchery"]["fridgeBottle"] = {
        "remainingMl": 200, "mixedAt": older,
        "refrigeratedAt": (now - timedelta(hours=19)).isoformat()}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 1, "action": "fill"}))
    bottle = _bottle(entry)
    assert bottle["remainingMl"] == 500 and bottle["mixedAt"] == older, \
        "topping up: the older batch's clock rules the mix"
    log = entry.options[CONF_SETTINGS]["activity"]
    assert any("shorter remaining window rules" in str(i.get("message", "")) for i in log)
    # A fresh harvest fills the drained container; pouring the bottle back
    # clamps at the brim and the older batch's clock rules again.
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 2}))
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 3, "harvested": True}))
    res = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["reservoir"]
    assert res["remainingMl"] == 750
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 4, "action": "return"}))
    res = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["reservoir"]
    assert conn.errors[-1].code == "container_full"
    assert res["remainingMl"] == 750
    assert _bottle(entry)["remainingMl"] == 500, "an overflowing return must not erase stock"


def test_planning_supply_counts_the_feeding_bottle():
    now = datetime.now(timezone.utc)
    entry = _v2_entry(reservoir={"volumeMl": 750, "remainingMl": 200,
                                 "mixedAt": (now - timedelta(hours=20)).isoformat()})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["handFeed"] = {"defaultDoseMl": 30, "feedsPerDay": 2}
    bottle_loaded = (now - timedelta(hours=8)).isoformat()
    cfg["nps"]["hatchery"]["fridgeBottle"] = {
        "remainingMl": 300, "mixedAt": bottle_loaded,
        "refrigeratedAt": (now - timedelta(hours=6)).isoformat()}
    config = integration._config_from_entry(entry)
    c_loaded, c_shelf, c_rem, c_rate = integration._nps_brine_supply(config, now)
    p_loaded, p_shelf, p_rem, p_rate = integration._nps_brine_supply_for_planning(config, now)
    assert c_shelf == 24.0 and c_rem == 200, "the container's own clock is unchanged"
    assert p_loaded == bottle_loaded, "the bottle dies later: it anchors the planning clock"
    assert abs(p_shelf - (2 + 22 / 24 * 48)) < 0.1
    assert abs(p_rem - 95) < 0.01 and p_rate == c_rate, "only stock usable before each expiry counts"
    # An older bottle than the container: the container anchors, the volume is still both.
    cfg["nps"]["hatchery"]["fridgeBottle"] = {
        "remainingMl": 300, "mixedAt": (now - timedelta(hours=45)).isoformat(),
        "refrigeratedAt": (now - timedelta(hours=44)).isoformat()}
    config = integration._config_from_entry(entry)
    p_loaded, p_shelf, p_rem, _ = integration._nps_brine_supply_for_planning(config, now)
    assert p_loaded == c_loaded and p_shelf == 24.0 and abs(p_rem - 10) < 0.01


def test_vessel_ledger_keeps_two_decimals_across_a_save():
    # 0.7.113's sub-litre hatchery draws were rounded away by the next save:
    # a 0.75 L backflush left 38.75 L on the log and 38.8 L in the ledger.
    cfg = integration._normalise_core_config({"mixingStation": {
        "enabled": True,
        "vessels": {"mix": {"volumeLitres": 50, "estimatedLitres": 38.75},
                    "rodi": {"volumeLitres": 50, "estimatedLitres": 12.25}}}})
    assert cfg["mixingStation"]["vessels"]["mix"]["estimatedLitres"] == 38.75
    assert cfg["mixingStation"]["vessels"]["rodi"]["estimatedLitres"] == 12.25


def test_summary_temperature_stretch_uses_the_rated_hours():
    # Reece's live case: 26.1 °C, a 38 h clock. Stretching the clock itself
    # said "expect ~43.7 h" — about batches that actually ran 36.
    entry = _v2_entry()
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["hatchHours"] = 38
    cfg["nps"]["hatchery"]["tempEntity"] = "sensor.hatch_temp"
    hass = FakeHass(states={"sensor.hatch_temp": "26.1"}, entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    temp = conn.results[-1].payload["hatchery"]["temp"]
    assert temp["available"] is True and temp["ratedHours"] == 24.0
    assert temp["expectedHours"] == nps.expected_hatch_hours(24, 26.1)["expectedHours"]
    assert temp["expectedHours"] < 38, "the stretch is on the rated 24 h, never on the clock"


def test_next_hatch_chain_plans_on_the_plain_shelf():
    # An enriched container holds for 34 h, but the batch that loads NEXT is
    # unfed at load: the chain must plan on 24 h, not 34.
    started = _iso(NOW - timedelta(hours=2))
    plain = nps.next_hatch_suggestion(NOW, 24, None, 34, None, None, [started],
                                      chain_shelf_hours=24)
    boosted = nps.next_hatch_suggestion(NOW, 24, None, 34, None, None, [started])
    assert plain["status"] == "chained" and boosted["status"] == "chained"
    assert plain["hoursUntil"] < boosted["hoursUntil"]
    assert abs(boosted["hoursUntil"] - plain["hoursUntil"] - 10.0) < 0.1
    # Wired: the summary hands the chain the plain shelf and the payload says so.
    now = datetime.now(timezone.utc)
    entry = _v2_entry(reservoir={"volumeMl": 750, "remainingMl": 500,
                                 "mixedAt": (now - timedelta(hours=26)).isoformat(),
                                 "lastLoadEnriched": True,
                                 "enrichedAt": (now - timedelta(hours=4)).isoformat()})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 1}))
    run(integration.websocket_nps_summary(hass, conn, {"id": 2}))
    hatchery = conn.results[-1].payload["hatchery"]
    assert hatchery["reservoir"]["shelfHours"] == 34.0
    assert hatchery["reservoir"]["plainShelfHours"] == 24.0
    assert hatchery["vesselsNeeded"] == nps.vessels_needed(24, 24), \
        "vessels-needed is structural: the plain shelf, never the boost"


# --------------------------------------------------------------------------- #
# 0.7.129 — the hand-dose plan (Reef Juice moved off the cultures onto the shelf)
# --------------------------------------------------------------------------- #
def _reef_juice(now=None, **over):
    product = _product(name="Reef Juice", brand="Reefphyto", bottleMl=250.0, remainingMl=200.0,
                       # WS tests use the wall clock; pure tests pass their fixed clock.
                       openedAt=_iso((now or datetime.now(timezone.utc)) - timedelta(days=2)),
                       doseGuide={"light": 27, "medium": 18, "heavy": 9}, doseStocking="medium",
                       doseMl=0.0, doseEveryDays=1.0, doseNote="At dusk, skimmer off.", lastDosedAt="")
    product.update(over)
    return product


def test_hand_dose_guide_reads_the_stocking_band_off_the_tank_volume():
    rj = _reef_juice()
    assert nps.hand_dose_guide(rj, 52) == {"available": True, "ml": 2.9, "stocking": "medium", "perLitres": 18.0}
    assert nps.hand_dose_guide({**rj, "doseStocking": "heavy"}, 90)["ml"] == 10.0
    assert nps.hand_dose_guide({**rj, "doseStocking": "junk"}, 90)["stocking"] == "medium"
    assert nps.hand_dose_guide(rj, 0)["available"] is False and nps.hand_dose_guide(rj, 0)["ml"] is None
    assert nps.hand_dose_guide(_product(), 100)["available"] is False, "a bottle without a guide is not guided"


def test_hand_dose_state_size_cadence_and_clock():
    never = nps.hand_dose_state(_reef_juice(now=NOW), NOW, 52)
    assert never["planned"] and never["ml"] == 2.9 and never["everyDays"] == 1.0
    assert never["clock"]["due"] and never["clock"]["hoursOverdue"] == 0.0, "planned but never dosed = due now"
    fresh = nps.hand_dose_state(_reef_juice(now=NOW, lastDosedAt=_iso(NOW - timedelta(hours=6))), NOW, 52)
    assert not fresh["clock"]["due"] and fresh["clock"]["hoursUntil"] == 18.0
    late = nps.hand_dose_state(_reef_juice(now=NOW, lastDosedAt=_iso(NOW - timedelta(hours=30))), NOW, 52)
    assert late["clock"]["due"] and late["clock"]["hoursOverdue"] == 6.0
    explicit = nps.hand_dose_state(_reef_juice(now=NOW, doseMl=5), NOW, 52)
    assert explicit["ml"] == 5.0, "the keeper's size beats the guide"
    off = nps.hand_dose_state(_reef_juice(now=NOW, doseEveryDays=0), NOW, 52)
    assert off["planned"] is False and off["clock"]["available"] is False, "no size, no cadence = no plan"
    plain = nps.hand_dose_state(_product(doseMl=3, doseEveryDays=2, lastDosedAt=_iso(NOW - timedelta(days=1))), NOW, None)
    assert plain["planned"] and plain["ml"] == 3.0 and plain["clock"]["hoursUntil"] == 24.0
    state = nps.consumable_state(_reef_juice(now=NOW), NOW, 52)
    assert state["handDose"]["ml"] == 2.9
    shelf = nps.shelf_summary({"rj": _reef_juice(now=NOW), "p": _product()}, NOW, 52)
    assert shelf["doseDueCount"] == 1 and shelf["products"]["p"]["handDose"]["planned"] is False


def test_normalise_hand_dose_plan_and_the_reef_juice_migration():
    config = integration._normalise_core_config({
        "consumables": {"products": {
            "rj": {"name": "Reef Juice", "bottleMl": 250, "doseMl": "junk", "doseEveryDays": 999,
                   "doseStocking": "purple", "doseGuide": {"light": 27, "medium": -1, "heavy": "x", "extra": 4},
                   "doseNote": "n" * 300, "lastDosedAt": _iso(NOW)},
            "plain": {"name": "Pods"},
        }},
    })
    rj = config["consumables"]["products"]["rj"]
    assert rj["doseMl"] == 0 and rj["doseEveryDays"] == 60 and rj["doseStocking"] == "medium"
    assert rj["doseGuide"] == {"light": 27} and len(rj["doseNote"]) == 200 and rj["lastDosedAt"] == _iso(NOW)
    plain = config["consumables"]["products"]["plain"]
    assert plain["doseGuide"] == {} and plain["doseEveryDays"] == 0 and plain["lastDosedAt"] == ""
    # A 0.7.128 config: the cultures block carried the plan and the panel had
    # seeded culture_phyto_dose. Both land on the shelf, once.
    legacy = integration._normalise_core_config({
        "nps": {"cultures": {"phytoDose": {"productId": "rj", "cadenceDays": 2, "stocking": "heavy",
                                            "doseMl": 0, "lastDosedAt": _iso(NOW - timedelta(days=1))}}},
        "consumables": {"products": {"rj": {"name": "Reef Juice", "bottleMl": 250}}},
        "maintenance": {"tasks": {"culture_phyto_dose": {"label": "Dose phyto", "cadenceDays": 2, "criticalAfterDays": 4}},
                        "completions": {"culture_phyto_dose": [{"id": "x", "timestamp": _iso(NOW - timedelta(days=1)), "notes": ""}]}},
    })
    rj = legacy["consumables"]["products"]["rj"]
    assert rj["doseEveryDays"] == 2 and rj["doseStocking"] == "heavy" and rj["lastDosedAt"] == _iso(NOW - timedelta(days=1))
    assert rj["doseGuide"] == {"light": 27, "medium": 18, "heavy": 9} and rj["doseNote"]
    assert "phytoDose" not in legacy["nps"]["cultures"]
    assert "culture_phyto_dose" not in legacy["maintenance"]["tasks"] and legacy["maintenance"]["tasks"]["nps_dose_rj"]["cadenceDays"] == 2
    assert legacy["maintenance"]["completions"]["nps_dose_rj"] and "culture_phyto_dose" not in legacy["maintenance"]["completions"]
    # Migrated once: a stale client re-sending the legacy block cannot undo an edit.
    again = integration._normalise_core_config({
        "nps": {"cultures": {"phytoDose": {"productId": "rj", "cadenceDays": 2, "stocking": "heavy"}}},
        "consumables": {"products": {"rj": {**rj, "doseEveryDays": 3, "doseStocking": "light"}}},
    })
    assert again["consumables"]["products"]["rj"]["doseEveryDays"] == 3 and again["consumables"]["products"]["rj"]["doseStocking"] == "light"


def test_ws_log_dose_without_ml_uses_the_plan_and_keeps_the_reminder():
    entry = _entry({"rj": _reef_juice()})
    cfg = entry.options[CONF_SETTINGS]
    cfg["tank"] = {"volumeLitres": 52}
    cfg["maintenance"] = {"tasks": {"nps_dose_rj": {"label": "Dose Reef Juice by hand", "cadenceDays": 1, "snoozedUntil": "2099-01-01T00:00:00+00:00"}},
                          "completions": {}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    plan = conn.results[-1].payload["shelf"]["products"]["rj"]["handDose"]
    assert plan["ml"] == 2.9 and plan["clock"]["due"] and conn.results[-1].payload["shelf"]["doseDueCount"] == 1
    run(integration.websocket_consumable_log_dose(hass, conn, {"id": 2, "product_id": "rj"}))
    assert not conn.errors
    saved = _saved_products(entry)["rj"]
    assert saved["remainingMl"] == 197.1 and saved["history"][-1] == {"at": saved["history"][-1]["at"], "ml": 2.9, "kind": "dose", "to": "tank"}
    assert saved["lastDosedAt"]
    maintenance = entry.options[CONF_SETTINGS]["maintenance"]
    assert maintenance["completions"]["nps_dose_rj"][0]["source"] == "shelf"
    assert maintenance["tasks"]["nps_dose_rj"]["snoozedUntil"] is None, "the tap clears the snooze, like the panel"
    assert any(item.get("message") == "Reef Juice dosed by hand — 2.9 ml" for item in entry.options[CONF_SETTINGS]["activity"])
    run(integration.websocket_nps_summary(hass, conn, {"id": 3}))
    plan = conn.results[-1].payload["shelf"]["products"]["rj"]["handDose"]
    assert not plan["clock"]["due"] and abs(plan["clock"]["hoursUntil"] - 24.0) < 0.2
    # An explicit ml still stamps the plan; a plan-less bottle without ml is refused.
    run(integration.websocket_consumable_log_dose(hass, conn, {"id": 4, "product_id": "rj", "ml": 1}))
    assert _saved_products(entry)["rj"]["remainingMl"] == 196.1
    entry2 = _entry({"p": _product()})
    hass2 = FakeHass(entries=[entry2])
    conn2 = FakeConnection()
    run(integration.websocket_consumable_log_dose(hass2, conn2, {"id": 5, "product_id": "p"}))
    assert conn2.error_codes == ["no_dose_size"]


def test_hand_dose_stamp_survives_a_stale_save_and_leaves_with_the_bottle():
    stored = {"consumables": {"products": {"rj": _reef_juice(remainingMl=197.1, lastDosedAt=_iso(NOW),
                                                             history=[{"at": _iso(NOW), "ml": 2.9, "kind": "dose"}])}}}
    incoming = _deepcopy(stored)
    incoming["consumables"]["products"]["rj"].update({"remainingMl": 200.0, "lastDosedAt": "", "history": [], "doseEveryDays": 3})
    integration._nps_preserve_runtime(stored, incoming)
    rj = incoming["consumables"]["products"]["rj"]
    assert rj["lastDosedAt"] == _iso(NOW) and rj["remainingMl"] == 197.1 and rj["doseEveryDays"] == 3
    entry = _entry({"rj": _reef_juice()})
    entry.options[CONF_SETTINGS]["maintenance"] = {"tasks": {"nps_dose_rj": {"label": "x", "cadenceDays": 1}, "other": {"label": "y", "cadenceDays": 7}},
                                                   "completions": {"nps_dose_rj": [{"id": "a", "timestamp": _iso(NOW)}]}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_consumable_delete(hass, conn, {"id": 1, "product_id": "rj"}))
    assert not conn.errors
    maintenance = entry.options[CONF_SETTINGS]["maintenance"]
    assert "nps_dose_rj" not in maintenance["tasks"] and "nps_dose_rj" not in maintenance["completions"] and "other" in maintenance["tasks"]


def test_the_reef_juice_preset_carries_its_plan():
    rj = next(item for item in nps.PRODUCT_LIBRARY if item["name"].startswith("Reef Juice"))
    assert rj["doseGuide"] == {"light": 27, "medium": 18, "heavy": 9} and rj["doseEveryDays"] == 1 and rj["doseNote"]
    # A guide is a DAILY plan (the card's hint says "a day"): every preset that
    # carries one names all three bands and a one-day cadence.
    for item in nps.PRODUCT_LIBRARY:
        if "doseGuide" in item:
            assert set(item["doseGuide"]) == {"light", "medium", "heavy"} and item["doseEveryDays"] == 1 and item["doseNote"], item["name"]
            assert all(nps._f(v) > 0 for v in item["doseGuide"].values()), item["name"]
        else:
            assert "doseEveryDays" not in item and "doseNote" not in item, item["name"]


def test_the_shop_shelf_presets_read_their_labels():
    """0.7.167: the products a keeper buys — every entry complete, names unique,
    categories known, and Red Sea's AB+ label turned into a guide."""
    names = [item["name"] for item in nps.PRODUCT_LIBRARY]
    assert len(names) == len(set(names)), "preset names must be unique — the panel keys buttons by index, the keeper by name"
    for item in nps.PRODUCT_LIBRARY:
        assert item["category"] in nps.CATEGORY_LABELS, item["name"]
        for key in ("brand", "bottleMl", "shelfLifeDaysOpened", "refrigerated", "stirDaily", "particleUmMin", "particleUmMax"):
            assert key in item, f"{item['name']} lacks {key}"
        assert nps._f(item["particleUmMax"]) >= nps._f(item["particleUmMin"]), item["name"]
    by_name = {item["name"]: item for item in nps.PRODUCT_LIBRARY}
    ab = by_name["Reef Energy Plus (AB+)"]
    assert ab["brand"] == "Red Sea" and ab["category"] == "amino" and ab["refrigerated"] and ab["shelfLifeDaysOpened"] == 365
    # 4 / 8 / 12 ml per 100 L a day -> 25 / 12.5 / 8.3 L per ml; a 300 L SPS tank gets 24 ml.
    assert ab["doseGuide"] == {"light": 25, "medium": 12.5, "heavy": 8.3}
    guided = nps.hand_dose_guide({"doseGuide": ab["doseGuide"], "doseStocking": "medium"}, 300)
    assert guided["available"] and guided["ml"] == 24.0
    assert by_name["Zooplanktos-S"]["particleUmMin"] == 50 and by_name["Zooplanktos-S"]["particleUmMax"] == 300 and not by_name["Zooplanktos-S"]["refrigerated"]
    assert by_name["Arcti-Pods"]["category"] == "zooPrepared" and by_name["Arcti-Pods"]["particleUmMin"] >= 2000
    assert by_name["MicroBacter7"]["category"] == "bacteria" and by_name["Coral Frenzy slurry"]["shelfLifeDaysOpened"] == 1
    assert by_name["Live copepods (shop pouch)"]["category"] == "zooLive"
    # Every shop preset explains itself — the note is what the card shows.
    for name in ("Reef Energy Plus (AB+)", "PhytoGreen-M", "Zooplanktos-S", "Arcti-Pods", "Coral Frenzy slurry",
                 "AF Power Food slurry", "Ultra LPS Grow + Color (M)", "Polyp-Booster", "AF Amino Mix",
                 "Live copepods (shop pouch)", "MicroBacter7"):
        assert by_name[name].get("notes"), name



# --- Feed timeline v2 (doc §13): the slot model, the skip, the late log, the strip.

def _tl(now_local, **kw):
    kw.setdefault("products", {})
    kw.setdefault("channels", {})
    return nps.feed_timeline(now_local, **kw)


def _by_id(timeline, prefix):
    return [e for e in timeline["events"] if e["id"].startswith(prefix)]


def test_hand_dose_slots_derive_from_the_cadence():
    hourly = nps.hand_dose_slots(_product(doseEveryHours=6, doseFirstAt="08:00"))
    assert hourly["unit"] == "hours" and hourly["perDay"] == 4 and hourly["slots"] == [2 * 60, 8 * 60, 14 * 60, 20 * 60]
    assert hourly["text"] == "every 6 h from 08:00 · 4 a day"
    odd = nps.hand_dose_slots(_product(doseEveryHours=5, doseFirstAt="08:00"))
    assert odd["perDay"] == 4 and odd["slots"] == [8 * 60, 13 * 60, 18 * 60, 23 * 60], "restarts at the anchor each day — no drift"
    chips = nps.hand_dose_slots(_product(doseEveryHours=12))
    assert chips["perDay"] == 2 and chips["slots"] == [] and chips["firstAt"] == "", "no anchor = any-time chips"
    daily = nps.hand_dose_slots(_product(doseEveryDays=2, doseFirstAt="20:30"))
    assert daily["unit"] == "days" and daily["perDay"] == 1 and daily["slots"] == [20 * 60 + 30] and daily["text"] == "every 2 days at 20:30"
    none = nps.hand_dose_slots(_product())
    assert none["unit"] == "" and none["perDay"] == 0
    both = nps.hand_dose_slots(_product(doseEveryDays=3, doseEveryHours=8))
    assert both["unit"] == "hours", "hours outrank days when both are set"


def test_hand_dose_clock_snaps_to_the_anchored_slot_and_stays_in_lockstep():
    tz = timezone.utc
    # Every day at 08:00, dosed yesterday 20:00 -> due today 08:00, not 20:00.
    dosed = datetime(2026, 8, 12, 20, 0, tzinfo=tz)
    state = nps.hand_dose_state(_product(doseMl=3, doseEveryDays=1, doseFirstAt="08:00", lastDosedAt=_iso(dosed)), NOW, None, tz)
    assert state["clock"]["at"] == _iso(datetime(2026, 8, 13, 8, 0, tzinfo=tz)) and state["clock"]["due"]
    assert state["cadenceText"] == "every day at 08:00" and state["slots"] == ["08:00"]
    # Dosed early today (07:00) -> tomorrow 08:00, the day cadence gates the day.
    early = nps.hand_dose_state(_product(doseMl=3, doseEveryDays=1, doseFirstAt="08:00",
                                         lastDosedAt=_iso(datetime(2026, 8, 13, 7, 0, tzinfo=tz))), NOW, None, tz)
    assert early["clock"]["at"] == _iso(datetime(2026, 8, 14, 8, 0, tzinfo=tz)) and early["clock"]["hoursUntil"] == 20.0
    # Every 6 h from 08:00, dosed 08:10 -> next 14:00 (snapped, not 14:10).
    hourly = nps.hand_dose_state(_product(doseMl=1, doseEveryHours=6, doseFirstAt="08:00",
                                          lastDosedAt=_iso(datetime(2026, 8, 13, 8, 10, tzinfo=tz))), NOW, None, tz)
    assert hourly["clock"]["at"] == _iso(datetime(2026, 8, 13, 14, 0, tzinfo=tz)) and hourly["clock"]["hoursUntil"] == 2.0
    assert hourly["everyHours"] == 6.0 and hourly["everyDays"] == 0.0 and hourly["slotsPerDay"] == 4
    # A dose between slots owns the nearer one: 10:59 -> 14:00, 11:01 -> 20:00.
    mid = nps.hand_dose_state(_product(doseMl=1, doseEveryHours=6, doseFirstAt="08:00",
                                       lastDosedAt=_iso(datetime(2026, 8, 13, 10, 59, tzinfo=tz))), NOW, None, tz)
    assert mid["clock"]["at"] == _iso(datetime(2026, 8, 13, 14, 0, tzinfo=tz))
    # No anchor = plain arithmetic (the 0.7.129 contract holds).
    plain = nps.hand_dose_state(_product(doseMl=1, doseEveryHours=6, lastDosedAt=_iso(NOW - timedelta(hours=2))), NOW, None, tz)
    assert plain["clock"]["hoursUntil"] == 4.0
    # Late in the day past the last slot -> wraps to tomorrow's first.
    late = nps.hand_dose_state(_product(doseMl=1, doseEveryHours=6, doseFirstAt="08:00",
                                        lastDosedAt=_iso(datetime(2026, 8, 13, 20, 5, tzinfo=tz))), NOW, None, tz)
    assert late["clock"]["at"] == _iso(datetime(2026, 8, 14, 2, 0, tzinfo=tz))
    # A skip holds the cadence: never dosed but skipped at NOW -> next slot, not "due now".
    skipped = nps.hand_dose_state(_product(doseMl=3, doseEveryDays=1, doseFirstAt="08:00", doseSkippedAt=_iso(NOW)), NOW, None, tz)
    assert not skipped["clock"]["due"] and skipped["clock"]["at"] == _iso(datetime(2026, 8, 14, 8, 0, tzinfo=tz))
    assert skipped["lastAt"] == "" and skipped["skippedAt"] == _iso(NOW), "the real last dose stays untouched"


def test_normalise_hours_cadence_anchor_and_skip_stamp():
    config = integration._normalise_core_config({"consumables": {"products": {
        "p": {"name": "Phyto", "doseEveryHours": 99, "doseFirstAt": "25:99", "doseSkippedAt": "x" * 80},
        "q": {"name": "Pods", "doseEveryHours": 6, "doseFirstAt": "8:5"},
    }}})
    p = config["consumables"]["products"]["p"]
    assert p["doseEveryHours"] == 24 and p["doseFirstAt"] == "" and len(p["doseSkippedAt"]) == 40
    q = config["consumables"]["products"]["q"]
    assert q["doseEveryHours"] == 6 and q["doseFirstAt"] == "08:05"
    # The skip stamp is server-written: a stale save must not clobber a newer one.
    stored = {"consumables": {"products": {"p": _product(doseSkippedAt=_iso(NOW))}}}
    incoming = _deepcopy(stored)
    incoming["consumables"]["products"]["p"]["doseSkippedAt"] = ""
    integration._nps_preserve_runtime(stored, incoming)
    assert incoming["consumables"]["products"]["p"]["doseSkippedAt"] == _iso(NOW)


def test_ws_skip_dose_holds_the_cadence_and_snoozes_the_reminder():
    entry = _entry({"rj": _reef_juice(doseFirstAt="20:00")})
    cfg = entry.options[CONF_SETTINGS]
    cfg["tank"] = {"volumeLitres": 52}
    cfg["maintenance"] = {"tasks": {"nps_dose_rj": {"label": "Dose Reef Juice by hand", "cadenceDays": 1}}, "completions": {}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_consumable_skip_dose(hass, conn, {"id": 1, "product_id": "rj"}))
    assert not conn.errors
    saved = _saved_products(entry)["rj"]
    assert saved["doseSkippedAt"] and saved["lastDosedAt"] == "" and saved["remainingMl"] == 200.0 and saved["history"] == []
    maintenance = entry.options[CONF_SETTINGS]["maintenance"]
    comp = maintenance["completions"]["nps_dose_rj"][0]
    assert comp["skipped"] is True and comp["source"] == "shelf"
    assert maintenance["tasks"]["nps_dose_rj"]["snoozedUntil"], "the reminder sleeps until the engine's next slot"
    run(integration.websocket_nps_summary(hass, conn, {"id": 2}))
    plan = conn.results[-1].payload["shelf"]["products"]["rj"]["handDose"]
    assert not plan["clock"]["due"] and plan["clock"]["at"] == maintenance["tasks"]["nps_dose_rj"]["snoozedUntil"], "one clock, two readers"
    # No cadence = nothing to skip.
    entry2 = _entry({"p": _product(doseMl=2)})
    conn2 = FakeConnection()
    run(integration.websocket_consumable_skip_dose(FakeHass(entries=[entry2]), conn2, {"id": 3, "product_id": "p"}))
    assert conn2.error_codes == ["no_plan"]


def test_ws_log_dose_late_stamps_when_it_happened():
    entry = _entry({"rj": _reef_juice(doseMl=3)})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    earlier = datetime.now(timezone.utc) - timedelta(hours=3)
    run(integration.websocket_consumable_log_dose(hass, conn, {"id": 1, "product_id": "rj", "at": _iso(earlier)}))
    assert not conn.errors
    saved = _saved_products(entry)["rj"]
    assert saved["history"][-1]["at"] == _iso(earlier) and saved["lastDosedAt"] == _iso(earlier) and saved["remainingMl"] == 197.0
    # A later real dose keeps lastDosedAt at the newest stamp even if a back-dated one follows.
    run(integration.websocket_consumable_log_dose(hass, conn, {"id": 2, "product_id": "rj"}))
    newest = _saved_products(entry)["rj"]["lastDosedAt"]
    run(integration.websocket_consumable_log_dose(hass, conn, {"id": 3, "product_id": "rj", "at": _iso(earlier - timedelta(hours=1))}))
    saved = _saved_products(entry)["rj"]
    assert saved["lastDosedAt"] == newest and [h["at"] for h in saved["history"]] == sorted(h["at"] for h in saved["history"]), "history stays in time order"
    # Future or ancient stamps are refused.
    for bad in (_iso(datetime.now(timezone.utc) + timedelta(minutes=5)), _iso(datetime.now(timezone.utc) - timedelta(days=2)), "junk"):
        c = FakeConnection()
        run(integration.websocket_consumable_log_dose(hass, c, {"id": 9, "product_id": "rj", "at": bad}))
        assert c.error_codes == ["bad_stamp"], bad


def test_feed_timeline_pumps_hand_slots_and_the_ladder():
    tz = timezone.utc
    now = datetime(2026, 8, 13, 14, 20, tzinfo=tz)  # 14:20
    channels = {
        "phyto": {"name": "Phyto pump", "chemical": "food", "enabled": True,
                  "reservoir": {"productId": "phyto"},
                  "schedule": {"enabled": True, "mlPerDay": 4, "mode": "doses", "dosesPerDay": 4,
                               "windowStart": "08:00", "windowEnd": "20:00"},
                  "state": {"lastDoseAt": _iso(datetime(2026, 8, 13, 12, 31, tzinfo=tz))}},
        "cont": {"name": "Drip", "chemical": "livefood", "enabled": True,
                 "schedule": {"enabled": True, "mlPerDay": 50, "mode": "continuous",
                              "windowStart": "22:00", "windowEnd": "06:00"}},
        "alk": {"name": "Alk", "chemical": "alk", "schedule": {"enabled": True, "mlPerDay": 20, "mode": "doses", "dosesPerDay": 4}},
    }
    products = {
        "phyto": _product(name="Phyto"),
        # Every 6 h from 08:00: 08:00 done (logged 08:12), 14:00 due (20 min ago), 20:00 planned, 02:00 missed (successor due).
        "pods": _product(name="Pods", doseMl=2, doseEveryHours=6, doseFirstAt="08:00",
                         history=[{"at": _iso(datetime(2026, 8, 13, 8, 12, tzinfo=tz)), "ml": 2, "kind": "dose"},
                                  {"at": _iso(datetime(2026, 8, 12, 8, 0, tzinfo=tz)), "ml": 2, "kind": "dose"}],
                         lastDosedAt=_iso(datetime(2026, 8, 13, 8, 12, tzinfo=tz))),
        # Every day at 09:00, never dosed -> late (days cadence never goes red).
        "rj": _reef_juice(now=now, doseMl=3, doseFirstAt="09:00"),
        # Every 2 days at 20:00, dosed yesterday -> ghost today.
        "ghost": _product(name="Amino", doseMl=1, doseEveryDays=2, doseFirstAt="20:00",
                          lastDosedAt=_iso(datetime(2026, 8, 12, 20, 0, tzinfo=tz))),
        # Every 12 h, no anchor -> two any-time chips; one extra logged without a plan match counts as the first.
        "chips": _product(name="Zoo", doseMl=5, doseEveryHours=12,
                          history=[{"at": _iso(datetime(2026, 8, 13, 10, 0, tzinfo=tz)), "ml": 5, "kind": "dose"}]),
        # No plan at all, but a dose logged today -> an extra done dot.
        "loose": _product(name="Loose", history=[{"at": _iso(datetime(2026, 8, 13, 11, 0, tzinfo=tz)), "ml": 4, "kind": "dose"}]),
    }
    tl = _tl(now, products=products, channels=channels,
             awc={"enabled": True, "schedule": {"enabled": True, "mode": "times", "times": ["02:00", "22:00"]}},
             lighting={"configured": True, "onTime": "09:00", "offTime": "21:00"})
    assert tl["nowMin"] == 14 * 60 + 20 and tl["night"] == {"onMin": 540, "offMin": 1260}
    pump = _by_id(tl, "channel:phyto:")
    assert [e["at"] for e in pump] == [570, 750, 930, 1110] and all(e["ml"] == 1.0 for e in pump)
    assert [e["status"] for e in pump] == ["expected", "done", "planned", "planned"], "past ticks are expected; the run stamp's nearest is done"
    assert pump[1]["doneAt"] == 12 * 60 + 31
    band = _by_id(tl, "channel:cont:")
    assert len(band) == 1 and band[0]["kind"] == "band" and band[0]["band"] == [1320, 360]
    assert not _by_id(tl, "channel:alk"), "only food pumps ride the strip"
    pods = _by_id(tl, "shelf:pods:")
    assert [(e["at"], e["status"]) for e in pods] == [(120, "missed"), (480, "done"), (840, "due"), (1200, "planned")]
    assert pods[1]["doneAt"] == 8 * 60 + 12 and pods[1]["actualMl"] == 2.0
    rj = _by_id(tl, "shelf:rj:")
    assert [(e["at"], e["status"]) for e in rj] == [(540, "late")] and rj[0]["how"] == "hand"
    ghost = _by_id(tl, "shelf:ghost:")
    assert ghost[0]["status"] == "ghost" and ghost[0]["at"] == 1200 and ghost[0]["nextDate"] == "2026-08-14"
    chips = _by_id(tl, "shelf:chips:")
    assert [e["at"] for e in chips] == [None, None] and sorted(e["status"] for e in chips) == ["done", "due"]
    loose = _by_id(tl, "shelf:loose:")
    assert loose[0]["status"] == "done" and loose[0]["unplanned"] and loose[0]["at"] == 660
    awc = _by_id(tl, "awc:")
    assert [(e["at"], e["how"], e["status"]) for e in awc] == [(120, "system", "expected"), (1320, "system", "planned")]
    # Sorted: timed first by minute, bands and chips after.
    ats = [e["at"] for e in tl["events"] if e["kind"] == "dose" and e["at"] is not None]
    assert ats == sorted(ats)
    assert tl["events"][-1]["kind"] == "band"
    # Next: the due/late ones first (0 min), then the soonest planned.
    assert tl["next"][0]["minutesUntil"] == 0 and len(tl["next"]) == 3
    assert tl["counts"]["pump"] == 4 and tl["counts"]["missed"] == 1 and tl["counts"]["late"] == 1 and tl["counts"]["extra"] == 1
    assert tl["text"].startswith("12 feeds today — 4 pumped (Phyto pump), 8 by hand ("), tl["text"]
    assert "1 missed" in tl["text"] and "Set a first-dose time" in tl["text"], tl["text"]


def test_feed_timeline_skip_carried_overdue_and_the_zero_states():
    tz = timezone.utc
    now = datetime(2026, 8, 13, 14, 20, tzinfo=tz)
    # Skipped today: every slot left open reads skipped; the logged one stays done.
    skipped = _product(name="Skip", doseMl=1, doseEveryHours=8, doseFirstAt="06:00",
                       doseSkippedAt=_iso(datetime(2026, 8, 13, 14, 0, tzinfo=tz)),
                       history=[{"at": _iso(datetime(2026, 8, 13, 6, 5, tzinfo=tz)), "ml": 1, "kind": "dose"}])
    # Overdue since Tuesday (every day at 20:00, last dosed Monday) -> due now, not planned for 20:00.
    carried = _product(name="Carried", doseMl=1, doseEveryDays=1, doseFirstAt="20:00",
                       lastDosedAt=_iso(datetime(2026, 8, 10, 20, 0, tzinfo=tz)))
    tl = _tl(now, products={"s": skipped, "c": carried})
    assert [e["status"] for e in _by_id(tl, "shelf:s:")] == ["done", "skipped", "skipped"]
    c = _by_id(tl, "shelf:c:")
    assert c[0]["status"] == "due" and c[0]["at"] == 1200 and c[0]["note"].startswith("overdue since")
    # Nothing at all.
    empty = _tl(now)
    assert empty["events"] == [] and empty["next"] == [] and empty["text"].startswith("Nothing scheduled")
    # A days-cadence slot past its time is late, never missed, right up to midnight.
    late_day = _tl(datetime(2026, 8, 13, 23, 59, tzinfo=tz),
                   products={"rj": _reef_juice(now=now, doseMl=3, doseFirstAt="09:00")})
    assert _by_id(late_day, "shelf:rj:")[0]["status"] == "late"
    # Local-day bucketing: a dose logged 23:30 UTC yesterday is TODAY in UTC+2.
    east = timezone(timedelta(hours=2))
    stamped = _product(name="East", doseMl=1, doseEveryDays=1,
                       history=[{"at": _iso(datetime(2026, 8, 12, 23, 30, tzinfo=timezone.utc)), "ml": 1, "kind": "dose"}],
                       lastDosedAt=_iso(datetime(2026, 8, 12, 23, 30, tzinfo=timezone.utc)))
    tl_east = _tl(datetime(2026, 8, 13, 10, 0, tzinfo=east), products={"e": stamped})
    e = _by_id(tl_east, "shelf:e:")
    assert e[0]["status"] == "done" and e[0]["doneAt"] == 90, e


def test_feed_timeline_cultures_and_hand_brine():
    tz = timezone.utc
    now = datetime(2026, 8, 13, 14, 20, tzinfo=tz)
    cultures = {"enabled": True, "jars": {
        "pods": {"name": "Pod tub", "species": "copepod_tisbe",
                 "state": {"startedAt": _iso(now - timedelta(days=40)), "lastHarvestAt": _iso(now - timedelta(days=11))},
                 "cadence": {"harvestIntervalDays": 10},
                 "history": [{"event": "harvest", "at": _iso(datetime(2026, 8, 13, 9, 0, tzinfo=tz)), "ml": 300}]},
        "rots": {"name": "Cone", "species": "rotifer_L",
                 "state": {"startedAt": _iso(now - timedelta(days=20)), "lastHarvestAt": _iso(now - timedelta(days=2))},
                 "cadence": {"harvestIntervalDays": 1},
                 "history": [{"event": "harvest", "at": _iso(datetime(2026, 8, 13, 9, 0, tzinfo=tz)), "ml": 500}]},
    }, "bottle": {"history": [{"event": "fed_tank", "at": _iso(datetime(2026, 8, 13, 12, 0, tzinfo=tz)), "ml": 40}]}}
    hatchery = {"enabled": True, "reservoir": {"remainingMl": 600, "mixedAt": _iso(now - timedelta(hours=1))}, "fridgeBottle": {"remainingMl": 0},
                "handFeed": {"defaultDoseMl": 30, "feedsPerDay": 2}}
    feeds = [{"at": _iso(datetime(2026, 8, 13, 8, 0, tzinfo=tz)), "ml": 30}]
    tl = _tl(now, cultures=cultures, hatchery=hatchery, brine_feeds=feeds,
             culture_bottle_species={"rotifer_L"})
    pods = _by_id(tl, "culture:pods:")
    assert len(pods) == 1 and pods[0]["status"] == "done" and pods[0]["doneAt"] == 540 and pods[0]["actualMl"] is None
    assert not _by_id(tl, "culture:rots"), "a rotifer harvest fills the bottle — the bottle feeds the tank"
    bottle = _by_id(tl, "cultures-bottle:")
    assert bottle[0]["status"] == "done" and bottle[0]["at"] == 720 and bottle[0]["ml"] == 40.0
    brine = _by_id(tl, "brine:")
    assert sorted(e["status"] for e in brine) == ["done", "due"] and [e["ml"] for e in brine] == [30.0, 30.0]
    assert tl["counts"]["hand"] == 4 and tl["counts"]["done"] == 3
    # With the exchange pump doing the brine, retain completed hand feeds only.
    auto = _tl(now, hatchery=hatchery, brine_feeds=feeds, fx_enabled=True)
    assert [e["status"] for e in _by_id(auto, "brine:")] == ["done"]
    # Empty container, no chips either — nothing to feed.
    dry = _tl(now, hatchery={**hatchery, "reservoir": {"remainingMl": 0}})
    assert not _by_id(dry, "brine:")


def test_ws_summary_carries_the_timeline():
    tz_now = datetime.now(timezone.utc)
    entry = _entry({"rj": _reef_juice(doseMl=3, doseFirstAt="23:59")},
                   channels={"phyto": {"name": "Phyto pump", "chemical": "food", "enabled": True,
                                       "schedule": {"enabled": True, "mlPerDay": 4, "mode": "doses", "dosesPerDay": 2,
                                                    "windowStart": "00:00", "windowEnd": "00:00"}}})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"] = {"enabled": True, "reservoir": {"volumeMl": 1000, "remainingMl": 400, "mixedAt": _iso(tz_now)},
                              "handFeed": {"defaultDoseMl": 30, "feedsPerDay": 2},
                              "handFeeds": [{"at": _iso(tz_now), "ml": 25, "from": "container"}]}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    assert not conn.errors
    tl = conn.results[-1].payload["timeline"]
    assert set(tl) == {"date", "nowMin", "night", "events", "next", "counts", "text"}
    ids = [e["id"] for e in tl["events"]]
    assert "channel:phyto:0" in ids and "shelf:rj:0" in ids and "brine:0" in ids, ids
    brine = [e for e in tl["events"] if e["source"] == "brine"]
    assert any(e["status"] == "done" and e["actualMl"] == 25.0 for e in brine), "the hatchery's own feed log is the done mark"
    assert all(s in nps.TIMELINE_STATUSES for s in (e["status"] for e in tl["events"]))



def test_hand_feed_log_is_written_by_both_fed_buttons_and_survives_a_stale_save():
    """0.7.131: the strip's brine done-marks no longer depend on the keeper
    having synced the hatchery reminders — every Fed tap is stamped."""
    entry = _v2_entry(reservoir={"volumeMl": 500, "remainingMl": 300,
                                 "mixedAt": datetime.now(timezone.utc).isoformat()})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["handFeed"] = {"defaultDoseMl": 30, "feedsPerDay": 2}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hand_feed(hass, conn, {"id": 1}))
    assert not conn.errors
    feeds = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["handFeeds"]
    assert len(feeds) == 1 and feeds[0]["ml"] == 30 and feeds[0]["from"] == "container" and feeds[0]["at"], feeds
    assert "brine_hand_feed" not in (entry.options[CONF_SETTINGS].get("maintenance") or {}).get("completions", {}), "no reminder, no completion — the log stands alone"
    # The strip reads it.
    run(integration.websocket_nps_summary(hass, conn, {"id": 2}))
    brine = [e for e in conn.results[-1].payload["timeline"]["events"] if e["source"] == "brine"]
    assert any(e["status"] == "done" and e["actualMl"] == 30.0 for e in brine), brine
    # The fridge bottle's Fed writes the same log, tagged.
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["fridgeBottle"] = {"volumeMl": 250, "remainingMl": 200, "mixedAt": datetime.now(timezone.utc).isoformat(),
                                             "filledAt": datetime.now(timezone.utc).isoformat()}
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 3, "action": "feed", "ml": 20}))
    assert not conn.errors, conn.errors
    feeds = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["handFeeds"]
    assert feeds[0]["from"] == "bottle" and feeds[0]["ml"] == 20 and len(feeds) == 2, feeds
    # A stale panel save (no log) must not lose either; a union keeps both, newest first.
    stored = {"nps": {"hatchery": {"handFeeds": list(feeds)}}}
    incoming = {"nps": {"hatchery": {"handFeeds": [{"at": "2020-01-01T00:00:00+00:00", "ml": 5, "from": "container"}]}}}
    integration._nps_preserve_runtime(stored, incoming)
    merged = incoming["nps"]["hatchery"]["handFeeds"]
    assert [f["ml"] for f in merged] == [20, 30, 5], merged
    # The normaliser caps and cleans it.
    config = integration._normalise_core_config({"nps": {"enabled": True, "hatchery": {"handFeeds": [{"at": "x", "ml": 1}, {"ml": 2}, {"at": "y", "ml": -3, "from": "junk"}]}}})
    assert config["nps"]["hatchery"]["handFeeds"] == [{"at": "x", "ml": 1, "from": "container"}, {"at": "y", "ml": 0, "from": "container"}]


def test_ws_undo_dose_takes_back_a_mis_tap_within_the_window():
    now = datetime.now(timezone.utc)
    stale = _iso(now - timedelta(hours=26))   # yesterday's dose: outside the day-long window
    entry = _entry({"rj": _reef_juice(doseMl=3, doseFirstAt="20:00", remainingMl=197.0, lastDosedAt=stale,
                                      history=[{"at": stale, "ml": 3, "kind": "dose"}])})
    cfg = entry.options[CONF_SETTINGS]
    cfg["maintenance"] = {"tasks": {"nps_dose_rj": {"label": "Dose Reef Juice by hand", "cadenceDays": 1}}, "completions": {}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    # Nothing inside the window: nothing to undo.
    run(integration.websocket_consumable_undo_dose(hass, conn, {"id": 0, "product_id": "rj"}))
    assert conn.error_codes == ["nothing_to_undo"]
    conn = FakeConnection()
    run(integration.websocket_consumable_log_dose(hass, conn, {"id": 2, "product_id": "rj"}))
    assert not conn.errors
    saved = _saved_products(entry)["rj"]
    assert saved["remainingMl"] == 194.0 and len(saved["history"]) == 2 and saved["lastDosedAt"] != stale
    assert len(entry.options[CONF_SETTINGS]["maintenance"]["completions"]["nps_dose_rj"]) == 1
    # The plan advertises the undo — for a day.
    run(integration.websocket_nps_summary(hass, conn, {"id": 3}))
    undo = conn.results[-1].payload["shelf"]["products"]["rj"]["handDose"]["undo"]
    assert undo["available"] and undo["ml"] == 3.0 and undo["at"] == saved["lastDosedAt"] and 1430 <= undo["minutesLeft"] <= 1440, undo
    # Undo: the ml goes back, the row is tombstoned (not deleted), the clock falls back to the earlier dose, the completion goes.
    run(integration.websocket_consumable_undo_dose(hass, conn, {"id": 4, "product_id": "rj"}))
    assert not conn.errors, conn.errors
    saved = _saved_products(entry)["rj"]
    assert saved["remainingMl"] == 197.0 and len(saved["history"]) == 2 and saved["history"][-1]["undoneAt"] and "undoneAt" not in saved["history"][0]
    assert saved["lastDosedAt"] == stale
    assert entry.options[CONF_SETTINGS]["maintenance"]["completions"].get("nps_dose_rj", []) == []
    assert any(item.get("message") == "Reef Juice hand dose undone — 3 ml back in the bottle" for item in entry.options[CONF_SETTINGS]["activity"])
    # Usage sees only the stale dose (3 ml over ~1.08 days ≈ 2.8 ml/day), never the taken-back one (which would double it).
    assert nps.usage_ml_per_day(saved, now) < 3.0, "a taken-back dose is not usage"
    # The stale one is outside the window, the undone one is gone: nothing more to undo.
    conn = FakeConnection()
    run(integration.websocket_consumable_undo_dose(hass, conn, {"id": 5, "product_id": "rj"}))
    assert conn.error_codes == ["nothing_to_undo"]
    # A pump debit is never undoable, and the ml never overfills the bottle.
    pumped = _product(bottleMl=100, remainingMl=99, history=[{"at": _iso(now), "ml": 5, "kind": "pump"}])
    assert not nps.hand_dose_undo(pumped, now)["available"]
    entry2 = _entry({"p": _product(bottleMl=100, remainingMl=99, doseMl=5, history=[{"at": _iso(now), "ml": 5, "kind": "dose"}], lastDosedAt=_iso(now))})
    conn2 = FakeConnection()
    run(integration.websocket_consumable_undo_dose(FakeHass(entries=[entry2]), conn2, {"id": 6, "product_id": "p"}))
    assert not conn2.errors and _saved_products(entry2)["p"]["remainingMl"] == 100.0 and _saved_products(entry2)["p"]["lastDosedAt"] == ""
    # A bottle replaced since the dose keeps its level — the row still goes.
    entry3 = _entry({"p": _product(bottleMl=100, remainingMl=100, doseMl=5, openedAt=_iso(now),
                                   history=[{"at": _iso(now - timedelta(hours=2)), "ml": 5, "kind": "dose"}], lastDosedAt=_iso(now - timedelta(hours=2)))})
    conn3 = FakeConnection()
    run(integration.websocket_consumable_undo_dose(FakeHass(entries=[entry3]), conn3, {"id": 7, "product_id": "p"}))
    p3 = _saved_products(entry3)["p"]
    assert not conn3.errors and p3["remainingMl"] == 100.0 and p3["history"][-1]["undoneAt"] and p3["lastDosedAt"] == ""


def test_normalise_drops_a_feed_exchange_link_to_a_channel_that_is_gone():
    """Reece's live catch (0.7.132): a stale channelId left the settings select
    on its placeholder while the panel believed a pump was bound — and never
    seeded the hand-feed reminder."""
    stale = integration._normalise_core_config({
        "nps": {"enabled": True, "feedExchange": {"enabled": True, "channelId": "ghost_pump"}},
        "dosing": {"channels": {}}})
    fx = stale["nps"]["feedExchange"]
    assert fx["channelId"] == "" and fx["enabled"] is False, fx
    live = integration._normalise_core_config({
        "nps": {"enabled": True, "feedExchange": {"enabled": True, "channelId": "brine"}},
        "dosing": {"channels": {"brine": {"name": "Live brine", "chemical": "livefood"}}}})
    assert live["nps"]["feedExchange"] == {**live["nps"]["feedExchange"], "channelId": "brine", "enabled": True}
    # No dosing block at all (a hand-feeder's config) — same answer: no link.
    bare = integration._normalise_core_config({"nps": {"enabled": True, "feedExchange": {"channelId": "brine"}}})
    assert bare["nps"]["feedExchange"]["channelId"] == ""



def test_feed_timeline_keeps_soak_and_jar_bottles_off_the_strip():
    """Selcon into the soak and phyto into a jar are logged as bottle doses,
    but they are not tank feeds (Reece's strip showed a Selcon dot). These
    rows are UNSTAMPED — the pre-0.7.165 link rule; stamped rows are next."""
    tz = timezone.utc
    now = datetime(2026, 8, 13, 14, 20, tzinfo=tz)
    row = [{"at": _iso(datetime(2026, 8, 13, 1, 19, tzinfo=tz)), "ml": 0.5, "kind": "dose"}]
    products = {"selcon": _product(name="Selcon", history=row),
                "jarphyto": _product(name="Jar phyto", history=row, doseMl=2, doseEveryDays=1, doseFirstAt="09:00")}
    loud = _tl(now, products=products)
    assert _by_id(loud, "shelf:selcon:") and _by_id(loud, "shelf:jarphyto:")[0]["status"] == "done", "without the link they are just doses"
    quiet = _tl(now, products=products, quiet_product_ids={"selcon", "jarphyto"})
    assert not _by_id(quiet, "shelf:selcon:"), "the soak bottle stays off the strip"
    jar = _by_id(quiet, "shelf:jarphyto:")
    assert [e["id"] for e in jar] == ["shelf:jarphyto:0"] and jar[0]["status"] == "late", "a keeper-set tank cadence still lands its slot; the jar dose is not its done mark"
    # The summary wires the links up.
    entry = _entry({"selcon": _product(name="Selcon", history=[{"at": _iso(datetime.now(timezone.utc)), "ml": 0.5, "kind": "dose"}])})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"] = {"enabled": True, "enrichment": {"productId": "selcon"}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    assert not any(e["productId"] == "selcon" for e in conn.results[-1].payload["timeline"]["events"])


def test_a_dose_row_says_where_it_went_and_the_strip_reads_the_row():
    """0.7.165: the strip, the log and the budget read each row's own
    destination, never the bottle's current link — the link rewrote the past
    in both directions (a Selcon soak dose became a tank feed once the link
    moved on or broke; a phyto bottle linked to a jar lost its tank feeds)."""
    tz = timezone.utc
    now = datetime(2026, 9, 10, 20, 0, tzinfo=tz)
    soak = {"at": _iso(datetime(2026, 9, 10, 9, 45, tzinfo=tz)), "ml": 0.5, "kind": "dose", "to": "soak"}
    tank = {"at": _iso(datetime(2026, 9, 10, 19, 23, tzinfo=tz)), "ml": 2, "kind": "dose", "to": "tank"}
    jar = {"at": _iso(datetime(2026, 9, 10, 8, 0, tzinfo=tz)), "ml": 5, "kind": "dose", "to": "jar", "jarId": "j1"}
    legacy = {"at": _iso(datetime(2026, 9, 10, 7, 0, tzinfo=tz)), "ml": 1, "kind": "dose"}
    products = {
        # Yesterday's enrichment bottle, link long gone: its soak doses stay soak doses.
        "selcon": _product(name="Selcon", category="enrichment", history=[soak, legacy],
                           doseMl=0.5, doseTimesPerDay=2, doseFirstAt="09:00", doseWindowEnd="21:00"),
        # One phyto bottle feeding the tank by hand AND a rotifer jar.
        "rj": _product(name="Reef Juice", history=[jar, tank, legacy]),
    }
    done_ml = lambda events: sorted(e["ml"] for e in events if e["status"] == "done")  # noqa: E731
    # No link at all: stamped rows speak for themselves; the unstamped one is a tank feed (the old rule).
    strip = _tl(now, products=products)
    sel = _by_id(strip, "shelf:selcon:")
    assert not sel, "an enrichment bottle: the soak row never lands, its unstamped row is a soak dose too (0.7.166), its cadence plans no tank slots"
    assert done_ml(_by_id(strip, "shelf:rj:")) == [1, 2], "the jar dose is not a tank feed"
    # The links (the 0.7.133 rule) now decide the unstamped rows only.
    strip = _tl(now, products=products, quiet_product_ids={"selcon", "rj"})
    assert not _by_id(strip, "shelf:selcon:"), "the legacy row follows the link; the stamped soak row was never a feed"
    assert done_ml(_by_id(strip, "shelf:rj:")) == [2], "the tank-stamped dose shows though the bottle is linked to a jar"
    # The log agrees, row for row.
    log = nps.feed_log(now, products=products, channels={}, quiet_product_ids={"selcon", "rj"})
    assert [(r["productId"], r["ml"]) for r in log["rows"]] == [("rj", 2)]
    log = nps.feed_log(now, products=products, channels={})
    assert sorted((r["productId"], r["ml"]) for r in log["rows"]) == [("rj", 1), ("rj", 2)], "the enrichment bottle's legacy row is not a feed, link or no link"
    # The budget counts only what went in the tank; the runway counts every drop.
    assert nps.usage_ml_per_day(products["rj"], now) == 8.0
    assert nps.usage_ml_per_day(products["rj"], now, tank_only=True) == 3.0
    assert nps.usage_ml_per_day(products["rj"], now, tank_only=True, legacy_tank=False) == 2.0
    assert nps.nutrient_budget({"rj": products["rj"]}, now, 100, 2.0, quiet_product_ids={"rj"})["feedingMlPerDay"] == 2.0
    assert nps.nutrient_budget({"selcon": products["selcon"]}, now, 100, 2.0, quiet_product_ids={"selcon"}) == {"available": False}
    assert nps.nutrient_budget({"selcon": products["selcon"]}, now, 100, 2.0) == {"available": False}, "and not load either, unlinked"
    # A plain `other` bottle (a keeper who does dose Selcon into the tank) keeps the link rule.
    other = {"vits": _product(name="Vitamins", category="other", history=[legacy])}
    assert done_ml(_by_id(_tl(now, products=other), "shelf:vits:")) == [1]
    assert not _by_id(_tl(now, products=other, quiet_product_ids={"vits"}), "shelf:vits:")


def test_library_enrichment_bottles_migrate_to_the_enrichment_category_once():
    """Schema 58 (0.7.166): a Selcon or Reefphyto R&A bottle added from the
    library carried the old ``other`` category; a config saved before 58 has
    them re-categorised by the library's name + brand. A keeper's later
    choice (saved at 58+) and a bottle the library never knew are left alone."""
    def cfg(schema, **products):
        return {"schemaVersion": schema, "consumables": {"products": products}}
    out = integration._normalise_core_config(cfg(
        57, sel=_product(name="Selcon", brand="American Marine", category="other"),
        rae=_product(name="Rotifer & Artemia Enrichment", brand="Reefphyto", category="other"),
        mine=_product(name="My vitamins", brand="American Marine", category="other"),
        rj=_product(name="Reef Juice (live phyto blend)", brand="Reefphyto")))
    products = out["consumables"]["products"]
    assert [products[k]["category"] for k in ("sel", "rae", "mine", "rj")] == ["enrichment", "enrichment", "other", "phyto"]
    assert out["schemaVersion"] == integration.const.CORE_SCHEMA_VERSION == 59
    kept = integration._normalise_core_config(cfg(58, sel=_product(name="Selcon", brand="American Marine", category="other")))
    assert kept["consumables"]["products"]["sel"]["category"] == "other", "a choice saved at 58 stands"
    assert integration._normalise_core_config(cfg(
        57, sel=_product(name="Selcon", brand="American Marine", category="enrichment")))["consumables"]["products"]["sel"]["category"] == "enrichment"


def test_ws_dose_rows_carry_their_destination():
    """The writers stamp the row: the shelf tap (tank; soak on an enrichment
    bottle; or as the tap says), the hatchery's enrichment dose (soak), a jar
    feed (jar + its id). The normaliser round-trips a stamp and drops a
    nonsense one. With NO link configured the strip and the log are right."""
    entry = _entry({"selcon": _product(name="Selcon", category="enrichment", bottleMl=60, remainingMl=50),
                    "rj": _product(name="Reef Juice")})
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_consumable_log_dose(hass, conn, {"id": 1, "product_id": "selcon", "ml": 0.5}))
    run(integration.websocket_consumable_log_dose(hass, conn, {"id": 2, "product_id": "selcon", "ml": 0.5, "to": "tank"}))
    run(integration.websocket_consumable_log_dose(hass, conn, {"id": 3, "product_id": "rj", "ml": 2}))
    assert not conn.errors, conn.errors
    saved = _saved_products(entry)
    assert [row["to"] for row in saved["selcon"]["history"]] == ["soak", "tank"]
    assert saved["rj"]["history"][-1]["to"] == "tank"
    activity = [item.get("message") for item in entry.options[CONF_SETTINGS]["activity"]]
    assert "Selcon dosed into the soak — 0.5 ml" in activity and "Reef Juice dosed by hand — 2 ml" in activity
    run(integration.websocket_nps_summary(hass, conn, {"id": 4}))
    payload = conn.results[-1].payload
    assert sorted((e["productId"], e["ml"]) for e in payload["timeline"]["events"] if e["source"].startswith("shelf:")) == [("rj", 2), ("selcon", 0.5)]
    assert sorted((r["productId"], r["ml"]) for r in payload["feedLog"]["rows"]) == [("rj", 2), ("selcon", 0.5)]
    assert payload["hatchery"]["enrichment"]["productName"] is None, "unlinked reads unlinked — the panel says so, not 'Selcon'"
    config = integration._config_from_entry(entry)
    integration._nps_enrich_debit(config, {"productId": "selcon", "doseMl": 1})
    integration._cultures_feed_debit(config, {"feed": {"productId": "rj", "doseMl": 5}}, "j1")
    rows = config["consumables"]["products"]
    assert rows["selcon"]["history"][-1]["to"] == "soak"
    assert rows["rj"]["history"][-1]["to"] == "jar" and rows["rj"]["history"][-1]["jarId"] == "j1"
    rows["rj"]["history"].append({"at": _iso(NOW), "ml": 1, "kind": "dose", "to": "moon"})
    normalised = integration._normalise_core_config({"consumables": {"products": rows}})["consumables"]["products"]
    assert normalised["rj"]["history"][-2]["to"] == "jar" and normalised["rj"]["history"][-2]["jarId"] == "j1"
    assert "to" not in normalised["rj"]["history"][-1]



def test_spread_slots_and_the_times_a_day_unit():
    assert nps.spread_slots(3, "11:00", "21:00") == [11 * 60, 16 * 60, 21 * 60], "3 feeds 11–21 = 11:00, 16:00, 21:00"
    assert nps.spread_slots(2, "08:00", "20:00") == [8 * 60, 20 * 60]
    assert nps.spread_slots(1, "11:00", "21:00") == [11 * 60], "one feed = the window start"
    assert nps.spread_slots(3, "08:00") == [0, 8 * 60, 16 * 60], "no end = spread across 24 h from the start"
    assert nps.spread_slots(3, "22:00", "04:00") == [60, 4 * 60, 22 * 60], "a window across midnight"
    assert nps.spread_slots(3, "", "21:00") == [] and nps.spread_slots(0, "11:00", "21:00") == []
    cad = nps.hand_dose_slots(_product(doseTimesPerDay=3, doseFirstAt="11:00", doseWindowEnd="21:00"))
    assert cad["unit"] == "perDay" and cad["perDay"] == 3 and cad["slots"] == [660, 960, 1260] and cad["text"] == "3 a day, 11:00–21:00"
    assert nps.hand_dose_slots(_product(doseTimesPerDay=2, doseFirstAt="09:00"))["text"] == "2 a day from 09:00"
    assert nps.hand_dose_slots(_product(doseTimesPerDay=1))["text"] == "once a day" and nps.hand_dose_slots(_product(doseTimesPerDay=2))["slots"] == []
    assert nps.hand_dose_slots(_product(doseTimesPerDay=3, doseEveryHours=6, doseEveryDays=1))["unit"] == "perDay", "times a day outranks the rest"
    # The clock walks the uneven window: dosed 11:10 -> 16:00; dosed 21:05 -> tomorrow 11:00; dosed 13:31 (nearer 16:00) -> 21:00.
    tz = timezone.utc
    plan = lambda h, m: nps.hand_dose_state(_product(doseMl=250, doseTimesPerDay=3, doseFirstAt="11:00", doseWindowEnd="21:00",
                                                     lastDosedAt=_iso(datetime(2026, 8, 13, h, m, tzinfo=tz))), NOW, None, tz)
    assert plan(11, 10)["clock"]["at"] == _iso(datetime(2026, 8, 13, 16, 0, tzinfo=tz))
    assert plan(21, 5)["clock"]["at"] == _iso(datetime(2026, 8, 14, 11, 0, tzinfo=tz))
    assert plan(13, 31)["clock"]["at"] == _iso(datetime(2026, 8, 13, 21, 0, tzinfo=tz))
    state = plan(11, 10)
    assert state["timesPerDay"] == 3 and state["windowEnd"] == "21:00" and state["everyDays"] == 0.0 and state["cadenceText"] == "3 a day, 11:00–21:00"
    # No anchor: plain arithmetic at 24/n.
    chips = nps.hand_dose_state(_product(doseMl=1, doseTimesPerDay=4, lastDosedAt=_iso(NOW - timedelta(hours=2))), NOW, None, tz)
    assert chips["clock"]["hoursUntil"] == 4.0
    # The normaliser.
    config = integration._normalise_core_config({"consumables": {"products": {"p": {"name": "P", "doseTimesPerDay": 99.7, "doseWindowEnd": "21:00", "doseFirstAt": "11:00"}}},
                                                 "nps": {"enabled": True, "hatchery": {"handFeed": {"feedsPerDay": 3, "windowStart": "11:00", "windowEnd": "9pm"}},
                                                         "cultures": {"bottle": {"feedsPerDay": 2, "windowStart": "10:00", "windowEnd": "18:00"}}}})
    p = config["consumables"]["products"]["p"]
    assert p["doseTimesPerDay"] == 24 and p["doseWindowEnd"] == "21:00"
    hand = config["nps"]["hatchery"]["handFeed"]
    assert hand["windowStart"] == "11:00" and hand["windowEnd"] == "", "junk end = spread across the day"
    bottle = config["nps"]["cultures"]["bottle"]
    assert bottle["feedsPerDay"] == 2 and bottle["windowStart"] == "10:00" and bottle["windowEnd"] == "18:00"


def test_feed_timeline_windows_for_the_shelf_the_brine_and_the_bottle():
    tz = timezone.utc
    now = datetime(2026, 8, 13, 16, 40, tzinfo=tz)   # 16:40
    # Shelf: 3 a day 11–21, 11:00 logged at 11:08; 16:00 is 40 min past -> late (its successor 21:00 isn't due); 21:00 planned.
    products = {"rj": _product(name="Reef Juice", doseMl=3, doseTimesPerDay=3, doseFirstAt="11:00", doseWindowEnd="21:00",
                               history=[{"at": _iso(datetime(2026, 8, 13, 11, 8, tzinfo=tz)), "ml": 3, "kind": "dose"}],
                               lastDosedAt=_iso(datetime(2026, 8, 13, 11, 8, tzinfo=tz)))}
    # Brine: 3 feeds 11–21 with one fed 11:02; the bottle: 2 a day 10–18, nothing fed yet, plus an unplanned pour at 07:00.
    hatchery = {"enabled": True, "reservoir": {"remainingMl": 600, "mixedAt": _iso(now - timedelta(hours=1))}, "fridgeBottle": {"remainingMl": 0},
                "handFeed": {"defaultDoseMl": 250, "feedsPerDay": 3, "windowStart": "11:00", "windowEnd": "21:00"}}
    feeds = [{"at": _iso(datetime(2026, 8, 13, 11, 2, tzinfo=tz)), "ml": 250}]
    cultures = {"enabled": True, "jars": {}, "bottle": {"remainingMl": 300, "filledAt": _iso(now - timedelta(hours=1)), "doseMl": 40, "feedsPerDay": 2, "windowStart": "10:00", "windowEnd": "18:00",
                                                       "history": [{"event": "fed_tank", "at": _iso(datetime(2026, 8, 13, 7, 0, tzinfo=tz)), "ml": 40}]}}
    tl = _tl(now, products=products, hatchery=hatchery, brine_feeds=feeds, cultures=cultures, culture_bottle_species={"rotifer_L"})
    rj = _by_id(tl, "shelf:rj:")
    assert [(e["at"], e["status"]) for e in rj] == [(660, "done"), (960, "late"), (1260, "planned")], rj
    brine = _by_id(tl, "brine:")
    assert [(e["at"], e["status"]) for e in brine] == [(660, "done"), (960, "late"), (1260, "planned")] and brine[0]["doneAt"] == 662, brine
    bottle = [e for e in tl["events"] if e["source"] == "cultures-bottle"]
    # The 07:00 pour is within half the gap of the 10:00 slot, so it owns it.
    assert [(e["at"], e["status"], e["doneAt"]) for e in bottle] == [(600, "done", 420), (1080, "planned", None)], bottle
    assert bottle[0]["kind"] == "dose" and bottle[0]["name"] == "Rotifers from the bottle" and bottle[0]["ml"] == 40.0
    # A window slot goes missed once its successor is due: at 18:10 the 16:00 Reef Juice slot is still late (21:00 not due) but the bottle's 10:00 was missed at 18:00.
    later = _tl(datetime(2026, 8, 13, 21, 5, tzinfo=tz), products=products, hatchery=hatchery, brine_feeds=feeds)
    assert [(e["at"], e["status"]) for e in _by_id(later, "shelf:rj:")] == [(660, "done"), (960, "missed"), (1260, "due")]
    # No window on the brine = any-time chips, as before.
    plain = _tl(now, hatchery={**hatchery, "handFeed": {"defaultDoseMl": 250, "feedsPerDay": 2}}, brine_feeds=feeds)
    assert [e["at"] for e in _by_id(plain, "brine:")] == [None, None] and sorted(e["status"] for e in _by_id(plain, "brine:")) == ["done", "due"]
    # An empty bottle plans nothing, its pours still show.
    empty = _tl(now, cultures={**cultures, "bottle": {**cultures["bottle"], "remainingMl": 0}})
    assert [(e["status"], e["actualMl"]) for e in empty["events"] if e["source"] == "cultures-bottle"] == [("done", 40)]


def test_a_feed_that_names_its_slot_fills_that_slot():
    """Reece, live: he tapped Fed on the missed 11:00 brine slot at 17:11 and
    the feed landed on the 16:00 slot (nearest open) — the tap must file
    against the slot it was made from."""
    tz = timezone.utc
    now = datetime(2026, 8, 13, 17, 20, tzinfo=tz)
    hatchery = {"enabled": True, "reservoir": {"remainingMl": 600, "mixedAt": _iso(now - timedelta(hours=1))}, "fridgeBottle": {"remainingMl": 0},
                "handFeed": {"defaultDoseMl": 250, "feedsPerDay": 3, "windowStart": "11:00", "windowEnd": "21:00"}}
    fed = [{"at": _iso(datetime(2026, 8, 13, 17, 11, tzinfo=tz)), "ml": 250, "slot": "11:00"}]
    tl = _tl(now, hatchery=hatchery, brine_feeds=fed)
    assert [(e["at"], e["status"], e["doneAt"]) for e in _by_id(tl, "brine:")] == [(660, "done", 1031), (960, "late", None), (1260, "planned", None)]
    # Without the slot the same feed takes the nearest open slot (16:00) — the old behaviour, still right for the hatchery card's plain Fed.
    plain = _tl(now, hatchery=hatchery, brine_feeds=[{"at": fed[0]["at"], "ml": 250}])
    assert [(e["at"], e["status"]) for e in _by_id(plain, "brine:")] == [(660, "missed"), (960, "done"), (1260, "planned")]
    # A second slotted feed for a slot already filled falls back to greedy; a slot that isn't planned becomes an extra.
    twice = _tl(now, hatchery=hatchery, brine_feeds=fed + [{"at": _iso(datetime(2026, 8, 13, 17, 15, tzinfo=tz)), "ml": 250, "slot": "11:00"}])
    assert [(e["at"], e["status"]) for e in _by_id(twice, "brine:")] == [(660, "done"), (960, "done"), (1260, "planned")]
    odd = _tl(now, hatchery=hatchery, brine_feeds=[{"at": fed[0]["at"], "ml": 250, "slot": "03:00"}])
    assert [(e["at"], e["status"]) for e in _by_id(odd, "brine:")] == [(660, "missed"), (960, "done"), (1260, "planned")], "an unknown slot falls back to nearest"
    # Shelf doses carry the slot the same way.
    product = _product(name="RJ", doseMl=3, doseTimesPerDay=3, doseFirstAt="11:00", doseWindowEnd="21:00",
                       history=[{"at": fed[0]["at"], "ml": 3, "kind": "dose", "slot": "11:00"}], lastDosedAt=fed[0]["at"])
    shelf = _tl(now, products={"rj": product})
    assert [(e["at"], e["status"]) for e in _by_id(shelf, "shelf:rj:")] == [(660, "done"), (960, "late"), (1260, "planned")]
    # The commands store it: hand feed, fridge feed, shelf dose, rotifer bottle.
    entry = _v2_entry(reservoir={"volumeMl": 500, "remainingMl": 300, "mixedAt": datetime.now(timezone.utc).isoformat()})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["handFeed"] = {"defaultDoseMl": 30, "feedsPerDay": 3, "windowStart": "11:00", "windowEnd": "21:00"}
    cfg["consumables"]["products"]["rj"] = _reef_juice(doseMl=3)
    cfg["nps"]["cultures"] = {"enabled": True, "bottle": {"volumeMl": 1000, "remainingMl": 300, "doseMl": 40, "filledAt": datetime.now(timezone.utc).isoformat()}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hand_feed(hass, conn, {"id": 1, "slot": "11:00"}))
    run(integration.websocket_consumable_log_dose(hass, conn, {"id": 2, "product_id": "rj", "slot": "16:00"}))
    run(integration.websocket_cultures_bottle(hass, conn, {"id": 3, "action": "fed", "slot": "21:00"}))
    assert not conn.errors, conn.errors
    saved = entry.options[CONF_SETTINGS]
    assert saved["nps"]["hatchery"]["handFeeds"][0]["slot"] == "11:00"
    assert saved["consumables"]["products"]["rj"]["history"][-1]["slot"] == "16:00"
    assert saved["nps"]["cultures"]["bottle"]["history"][0]["slot"] == "21:00"
    assert any("(the 11:00 feed)" in item.get("message", "") for item in saved["activity"])
    # Junk slots are dropped, not stored.
    run(integration.websocket_nps_hand_feed(hass, conn, {"id": 4, "slot": "midnight-ish"}))
    assert "slot" not in entry.options[CONF_SETTINGS]["nps"]["hatchery"]["handFeeds"][0]


def test_undo_any_of_todays_feeds_from_the_strip():
    """Reece: "add an undo for the completed feeds so I can fix my timeline"
    (0.7.136). Every done mark — brine from the container or the fridge
    bottle, the rotifer bottle, the shelf — can be taken back from its card:
    the row is tombstoned (a stale save cannot bring it back), the ml goes
    back where it came from if that vessel still holds the same load, the
    reminder completion goes, and the mark reopens."""
    now = datetime.now(timezone.utc)
    loaded = _iso(now - timedelta(hours=6))
    entry = _v2_entry(reservoir={"volumeMl": 500, "remainingMl": 300, "mixedAt": loaded})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["handFeed"] = {"defaultDoseMl": 30, "feedsPerDay": 3, "windowStart": "11:00", "windowEnd": "21:00"}
    cfg["nps"]["hatchery"]["fridgeBottle"] = {"remainingMl": 200, "mixedAt": loaded, "refrigeratedAt": loaded}
    cfg["nps"]["cultures"] = {"enabled": True, "bottle": {"volumeMl": 1000, "remainingMl": 300, "doseMl": 40, "filledAt": _iso(now - timedelta(hours=3))}}
    cfg["consumables"]["products"]["rj"] = _reef_juice(doseMl=3)
    cfg["maintenance"] = {"tasks": {"brine_hand_feed": {"label": "Feed live brine", "cadenceDays": 1},
                                    "nps_dose_rj": {"label": "Dose Reef Juice by hand", "cadenceDays": 1}}, "completions": {}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hand_feed(hass, conn, {"id": 1, "slot": "11:00"}))                         # container 300 -> 270
    run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 2, "action": "feed", "ml": 20, "slot": "16:00"}))  # fridge bottle 200 -> 180
    run(integration.websocket_cultures_bottle(hass, conn, {"id": 3, "action": "fed"}))                        # rotifer bottle 300 -> 260
    run(integration.websocket_consumable_log_dose(hass, conn, {"id": 4, "product_id": "rj"}))                 # shelf 200 -> 197
    assert not conn.errors, conn.errors
    saved = entry.options[CONF_SETTINGS]
    assert [f["from"] for f in saved["nps"]["hatchery"]["handFeeds"]] == ["bottle", "container"]
    assert len(saved["maintenance"]["completions"]["brine_hand_feed"]) == 3 and len(saved["maintenance"]["completions"]["nps_dose_rj"]) == 1
    run(integration.websocket_nps_summary(hass, conn, {"id": 5}))
    tl = conn.results[-1].payload["timeline"]
    done = [e for e in tl["events"] if e["status"] == "done"]
    assert sorted(e["source"] for e in done) == ["brine", "brine", "cultures-bottle", "shelf:rj"], done
    assert all(e["undoable"] and e["doneStamp"] for e in done), done
    brine = sorted((e for e in done if e["source"] == "brine"), key=lambda e: e["at"])
    assert [e["at"] for e in brine] == [660, 960], "the slotted feeds sit on their slots"
    container_stamp, bottle_stamp = brine[0]["doneStamp"], brine[1]["doneStamp"]
    rot_stamp = next(e["doneStamp"] for e in done if e["source"] == "cultures-bottle")
    rj_stamp = next(e["doneStamp"] for e in done if e["source"] == "shelf:rj")
    # --- The container feed: credited (same load), tombstoned, completion gone.
    run(integration.websocket_nps_hand_feed_undo(hass, conn, {"id": 6, "at": container_stamp}))
    assert not conn.errors, conn.errors
    saved = entry.options[CONF_SETTINGS]
    assert saved["nps"]["hatchery"]["reservoir"]["remainingMl"] == 300
    rows = {f["at"]: f for f in saved["nps"]["hatchery"]["handFeeds"]}
    assert rows[container_stamp]["undoneAt"] and "undoneAt" not in rows[bottle_stamp] and len(rows) == 2, "tombstoned, not deleted"
    assert [c["timestamp"] for c in saved["maintenance"]["completions"]["brine_hand_feed"]] == [rot_stamp, bottle_stamp]
    assert any("Brine hand feed undone — 30 ml back in the container" == item.get("message") for item in saved["activity"])
    # --- The fridge-bottle feed goes back to the fridge bottle.
    run(integration.websocket_nps_hand_feed_undo(hass, conn, {"id": 7, "at": bottle_stamp}))
    assert not conn.errors and entry.options[CONF_SETTINGS]["nps"]["hatchery"]["fridgeBottle"]["remainingMl"] == 200
    # --- The rotifer bottle.
    run(integration.websocket_cultures_bottle(hass, conn, {"id": 8, "action": "undo", "at": rot_stamp}))
    assert not conn.errors, conn.errors
    saved = entry.options[CONF_SETTINGS]
    assert saved["nps"]["cultures"]["bottle"]["remainingMl"] == 300 and saved["nps"]["cultures"]["bottle"]["history"][0]["undoneAt"]
    assert saved["maintenance"]["completions"].get("brine_hand_feed", []) == []
    # --- The shelf, by stamp.
    run(integration.websocket_consumable_undo_dose(hass, conn, {"id": 9, "product_id": "rj", "at": rj_stamp}))
    assert not conn.errors, conn.errors
    rj = _saved_products(entry)["rj"]
    assert rj["remainingMl"] == 200.0 and rj["history"][-1]["undoneAt"] and rj["lastDosedAt"] == ""
    assert entry.options[CONF_SETTINGS]["maintenance"]["completions"].get("nps_dose_rj", []) == []
    # --- The strip forgets them all; the marks reopen.
    run(integration.websocket_nps_summary(hass, conn, {"id": 10}))
    tl2 = conn.results[-1].payload["timeline"]
    assert not any(e["status"] == "done" for e in tl2["events"]) and tl2["counts"]["done"] == 0
    assert [e["at"] for e in tl2["events"] if e["source"] == "brine"] == [660, 960, 1260], "the brine slots are open again"
    # --- A stale save from another tab still carrying the live rows cannot resurrect them.
    saved = entry.options[CONF_SETTINGS]
    stored = _deepcopy(saved)
    incoming = _deepcopy(saved)
    for row in incoming["nps"]["hatchery"]["handFeeds"]:
        row.pop("undoneAt", None)
    for row in incoming["consumables"]["products"]["rj"]["history"]:
        row.pop("undoneAt", None)
    incoming["consumables"]["products"]["rj"]["remainingMl"] = 197.0
    incoming["consumables"]["products"]["rj"]["lastDosedAt"] = rj_stamp
    for row in incoming["nps"]["cultures"]["bottle"]["history"]:
        row.pop("undoneAt", None)
    incoming["nps"]["cultures"]["bottle"]["remainingMl"] = 260
    integration._nps_preserve_runtime(stored, incoming)
    assert all(row.get("undoneAt") for row in incoming["nps"]["hatchery"]["handFeeds"]), "the tombstones win the union"
    assert incoming["consumables"]["products"]["rj"]["remainingMl"] == 200.0 and incoming["consumables"]["products"]["rj"]["history"][-1]["undoneAt"] and incoming["consumables"]["products"]["rj"]["lastDosedAt"] == ""
    assert incoming["nps"]["cultures"]["bottle"]["remainingMl"] == 300 and incoming["nps"]["cultures"]["bottle"]["history"][0]["undoneAt"]
    # --- No credit when the container was reloaded after the feed; the row still goes.
    run(integration.websocket_nps_hand_feed(hass, conn, {"id": 11}))                        # 300 -> 270
    cfg = entry.options[CONF_SETTINGS]
    late_stamp = cfg["nps"]["hatchery"]["handFeeds"][0]["at"]
    cfg["nps"]["hatchery"]["reservoir"]["mixedAt"] = _iso(datetime.now(timezone.utc) + timedelta(seconds=1))
    run(integration.websocket_nps_hand_feed_undo(hass, conn, {"id": 12, "at": late_stamp}))
    assert not conn.errors, conn.errors
    saved = entry.options[CONF_SETTINGS]
    assert saved["nps"]["hatchery"]["reservoir"]["remainingMl"] == 270 and saved["nps"]["hatchery"]["handFeeds"][0]["undoneAt"]
    assert any("not credited: the container was reloaded since" in item.get("message", "") for item in saved["activity"])
    # --- Outside the day, an unknown stamp, an already-undone row: nothing to undo.
    old_stamp = _iso(datetime.now(timezone.utc) - timedelta(hours=25))
    entry.options[CONF_SETTINGS]["nps"]["hatchery"]["handFeeds"].append({"at": old_stamp, "ml": 30, "from": "container"})
    for bad in (old_stamp, "2020-01-01T00:00:00+00:00", late_stamp):
        c = FakeConnection()
        run(integration.websocket_nps_hand_feed_undo(hass, c, {"id": 13, "at": bad}))
        assert c.error_codes == ["nothing_to_undo"], bad
    c = FakeConnection()
    run(integration.websocket_cultures_bottle(hass, c, {"id": 14, "action": "undo", "at": rot_stamp}))
    assert c.error_codes == ["nothing_to_undo"], "already undone"


# --------------------------------------------------------------------------- #
# 0.7.137 — the feed truce on the strip's system lane (doc §13.17)
# --------------------------------------------------------------------------- #
def _truce_profiles(**over):
    base = {
        "uv": {"minutes": 120, "armed": True, "names": ["UV sterilizer"], "pausedAt": "", "restoreAt": "",
               "active": False, "history": []},
        "skimmer": {"minutes": 45, "armed": True, "names": ["Skimmer"], "pausedAt": "", "restoreAt": "",
                    "active": False, "history": []},
        "ozone": {"minutes": 120, "armed": False, "names": [], "pausedAt": "", "restoreAt": "",
                  "active": False, "history": []},
    }
    for key, fields in over.items():
        base[key] = {**base[key], **fields}
    return base


def _truce_channel(doses, start, end, last=None):
    ch = {"name": "Phyto pump", "chemical": "food", "enabled": True,
          "schedule": {"enabled": True, "mlPerDay": 4, "dosesPerDay": doses, "windowStart": start, "windowEnd": end}}
    if last:
        ch["state"] = {"lastDoseAt": last}
    return ch


def test_timeline_truce_bands_ran_running_and_projected():
    """The truce's own history is the ran band, its live state the running
    one, and today's remaining pump doses the faint expected ones — all on
    the system lane, none of them a feed."""
    now = datetime(2026, 8, 13, 12, 0, tzinfo=timezone.utc)
    channels = {"phyto": _truce_channel(2, "08:00", "20:00", last="2026-08-13T11:00:00+00:00")}   # 11:00 done, 17:00 planned
    truce = {"enabled": True, "profiles": _truce_profiles(
        uv={"pausedAt": "2026-08-13T11:00:00+00:00", "restoreAt": "2026-08-13T13:00:00+00:00", "active": True},
        skimmer={"history": [{"at": "2026-08-13T09:00:00+00:00", "until": "2026-08-13T09:45:00+00:00"},
                             {"at": "2026-08-12T22:00:00+00:00", "until": "2026-08-12T22:45:00+00:00"}]})}
    tl = _tl(now, channels=channels, truce=truce)
    bands = [e for e in tl["events"] if e["kind"] == "band" and e["source"].startswith("truce:")]
    by = {e["id"]: e for e in bands}
    ran = by["truce:skimmer:h0"]
    assert ran["band"] == [540, 585] and ran["status"] == "done" and ran["how"] == "system" and ran["name"] == "Feed truce — Skimmer"
    assert "truce:skimmer:h1" not in by, "yesterday's pause is not today's"
    run_ = by["truce:uv:run"]
    assert run_["band"] == [660, 780] and run_["status"] == "running" and run_["name"] == "Feed truce — UV sterilizer"
    assert run_["note"] == "off since 11:00 — back on at 13:00, 1 h to go", run_["note"]
    assert by["truce:uv:p0"]["band"] == [1020, 1140] and by["truce:uv:p0"]["status"] == "planned"
    assert by["truce:skimmer:p0"]["band"] == [1020, 1065]
    assert by["truce:skimmer:p0"]["note"] == "after the 17:00 dose — 45 min each", by["truce:skimmer:p0"]["note"]
    assert not [e for e in bands if e["source"] == "truce:ozone"], "an unarmed profile draws nothing"
    pump = _by_id(tl, "channel:phyto:")
    assert pump and all(e["truce"] == "UV 2 h · skimmer 45 min" for e in pump), [e["truce"] for e in pump]
    assert all(s in nps.TIMELINE_STATUSES for s in (e["status"] for e in tl["events"]))
    # Bands are not feeds: they neither count nor queue, and they sort last.
    assert tl["counts"]["feeds"] == 2 and all(not n["id"].startswith("truce:") for n in tl["next"])
    assert tl["events"][-1]["kind"] == "band"
    # Off, or nothing armed: no bands and no consequence line.
    off = _tl(now, channels=channels, truce={**truce, "enabled": False})
    assert not [e for e in off["events"] if e["source"].startswith("truce:")]
    assert all(e["truce"] == "" for e in _by_id(off, "channel:phyto:"))
    unarmed = _tl(now, channels=channels, truce={"enabled": True, "profiles": _truce_profiles(
        uv={"armed": False}, skimmer={"armed": False})})
    assert not [e for e in unarmed["events"] if e["source"].startswith("truce:")]
    assert all(e["truce"] == "" for e in _by_id(unarmed, "channel:phyto:"))
    # Hand doses never project a pause — only the dosing tick engages the truce.
    hand_only = _tl(now, products={"rj": _product(doseEveryHours=6, doseFirstAt="08:00")}, truce=truce)
    assert not [e for e in hand_only["events"] if e["id"].startswith("truce:") and e["status"] == "planned"]


def test_timeline_truce_spans_clamp_to_today_and_merge():
    # A pause that began last night shows from 00:00; one that outlives the
    # day runs to midnight; a window over back-to-back doses is one band.
    late = datetime(2026, 8, 13, 22, 0, tzinfo=timezone.utc)
    channels = {"phyto": _truce_channel(2, "22:00", "00:00")}   # 22:30 and 23:30, both planned
    truce = {"enabled": True, "profiles": _truce_profiles(
        uv={"history": [{"at": "2026-08-12T23:30:00+00:00", "until": "2026-08-13T00:15:00+00:00"}]},
        skimmer={"minutes": 150, "pausedAt": "2026-08-13T21:50:00+00:00", "restoreAt": "2026-08-14T00:20:00+00:00", "active": True})}
    tl = _tl(late, channels=channels, truce=truce)
    by = {e["id"]: e for e in tl["events"] if e["source"].startswith("truce:")}
    assert by["truce:uv:h0"]["band"] == [0, 15]
    assert by["truce:skimmer:run"]["band"] == [1310, 1440]
    assert by["truce:skimmer:run"]["note"] == "off since 21:50 — back on after midnight"
    assert by["truce:uv:p0"]["band"] == [1350, 1440] and "after the 22:30, 23:30 doses" in by["truce:uv:p0"]["note"]
    assert "truce:skimmer:p0" not in by, "nothing to project past a pause that already runs to midnight"
    # Four doses an hour apart under a two-hour UV window: one band, clipped
    # to the end of the pause that is running now.
    noon = datetime(2026, 8, 13, 12, 0, tzinfo=timezone.utc)
    tl = _tl(noon, channels={"phyto": _truce_channel(4, "12:00", "16:00")},
             truce={"enabled": True, "profiles": _truce_profiles(
                 uv={"pausedAt": "2026-08-13T11:00:00+00:00", "restoreAt": "2026-08-13T13:00:00+00:00", "active": True})})
    uv = [e for e in tl["events"] if e["source"] == "truce:uv"]
    assert [e["id"] for e in uv] == ["truce:uv:run", "truce:uv:p0"], [e["id"] for e in uv]
    assert uv[1]["band"] == [780, 1050] and uv[1]["note"] == "after the 12:30, 13:30, 14:30 +1 doses — 2 h each", uv[1]["note"]
    # ...while the skimmer's 45 minutes do not reach the next dose: four bands.
    skim = [e for e in tl["events"] if e["source"] == "truce:skimmer"]
    assert [e["band"] for e in skim] == [[750, 795], [810, 855], [870, 915], [930, 975]], [e["band"] for e in skim]
    assert skim[0]["note"] == "after the 12:30 dose — 45 min each" and skim[0]["id"] == "truce:skimmer:p0"
    # A running pause whose restore is overdue (the tick is the backstop) says so.
    overdue = _tl(noon, channels={}, truce={"enabled": True, "profiles": _truce_profiles(
        uv={"pausedAt": "2026-08-13T09:00:00+00:00", "restoreAt": "2026-08-13T11:00:00+00:00", "active": True})})
    assert overdue["events"][0]["note"] == "off since 09:00 — back on at 11:00 — any minute now"
    # A legacy running pause with no pausedAt starts where its window says.
    legacy = _tl(noon, channels={}, truce={"enabled": True, "profiles": _truce_profiles(
        uv={"restoreAt": "2026-08-13T13:00:00+00:00", "active": True})})
    assert legacy["events"][0]["band"] == [660, 780]


def test_truce_engage_stamps_paused_at_and_the_tick_files_the_pause():
    entry = _truce_entry()
    hass = FakeHass(states={"switch.uv": "on", "switch.uv2": "on", "switch.skimmer": "on"}, entries=[entry])
    run(integration._async_nps_truce_engage(hass, entry))
    state = _truce_state(entry)
    first = state["uv"]["pausedAt"]
    assert first and state["skimmer"]["pausedAt"]
    # The keeper flips the UV back on; the next dose claims it again — the
    # pause extends, the band keeps its start.
    hass.states.set("switch.uv", "on")
    run(integration._async_nps_truce_engage(hass, entry))
    assert _truce_state(entry)["uv"]["pausedAt"] == first
    # The window passes: the pause is filed, the running stamps clear.
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    for profile in ("uv", "skimmer"):
        _truce_state(entry)[profile]["restoreAt"] = past
    run(integration._async_nps_truce_tick(hass, entry))
    state = _truce_state(entry)
    assert state["uv"]["turnedOff"] == [] and state["uv"]["pausedAt"] == "" and state["uv"]["restoreAt"] == ""
    assert len(state["uv"]["history"]) == 1 and state["uv"]["history"][0]["at"] == first and state["uv"]["history"][0]["until"]
    assert state["skimmer"]["history"][0]["at"] == state["skimmer"]["history"][0]["at"] and hass.states.get("switch.skimmer").state == "on"
    # A pre-0.7.137 pause (no pausedAt) is filed from its window.
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["truce"]["state"]["uv"] = {"restoreAt": past, "turnedOff": ["switch.uv"], "pausedAt": "", "history": []}
    hass.states.set("switch.uv", "off")
    run(integration._async_nps_truce_tick(hass, entry))
    filed = _truce_state(entry)["uv"]["history"][-1]
    assert filed["until"] and datetime.fromisoformat(filed["at"]) == datetime.fromisoformat(past) - timedelta(minutes=120)
    # The normaliser keeps the stamps, drops junk and caps the log (newest kept).
    cfg["nps"]["truce"]["state"]["uv"] = {
        "restoreAt": "", "turnedOff": [], "pausedAt": "2026-08-13T11:00:00+00:00",
        "history": [{"at": f"2026-08-{d:02d}T10:00:00+00:00", "until": f"2026-08-{d:02d}T12:00:00+00:00"} for d in range(1, 31)]
        + [{"junk": 1}, {"at": "x", "until": ""}]}
    cfg.setdefault("dosing", {"channels": {}})
    integration._normalise_nps_config(cfg)
    uv = cfg["nps"]["truce"]["state"]["uv"]
    assert uv["pausedAt"] == "2026-08-13T11:00:00+00:00"
    assert len(uv["history"]) == nps.TRUCE_HISTORY_MAX and uv["history"][-1]["at"].startswith("2026-08-30")
    # The stale-save guard carries the whole state block, history included.
    stored = {"nps": {"truce": {"enabled": True, "state": cfg["nps"]["truce"]["state"]}}}
    incoming = {"nps": {"truce": {"enabled": True, "state": {}}}}
    integration._nps_preserve_runtime(stored, incoming)
    assert len(incoming["nps"]["truce"]["state"]["uv"]["history"]) == nps.TRUCE_HISTORY_MAX


def test_ws_nps_summary_carries_the_truce_bands():
    local_now = integration.dt_util.as_local(datetime.now(timezone.utc))
    start = local_now.replace(hour=12, minute=0, second=0, microsecond=0)
    entry = _truce_entry(truce_state={"skimmer": {"restoreAt": "", "turnedOff": [], "pausedAt": "",
                                                  "history": [{"at": start.isoformat(),
                                                               "until": (start + timedelta(minutes=45)).isoformat()}]}})
    entry.options[CONF_SETTINGS]["consumables"] = {"products": {}}
    cfg = integration._nps_truce_timeline_cfg(entry.options[CONF_SETTINGS])
    assert cfg["enabled"] and cfg["profiles"]["uv"]["armed"] and cfg["profiles"]["uv"]["names"] == ["uv1"]
    assert cfg["profiles"]["skimmer"]["minutes"] == 45 and len(cfg["profiles"]["skimmer"]["history"]) == 1
    assert not cfg["profiles"]["ozone"]["armed"] and cfg["profiles"]["ozone"]["names"] == []
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    assert not conn.errors, conn.errors
    tl = conn.results[-1].payload["timeline"]
    band = next(e for e in tl["events"] if e["id"] == "truce:skimmer:h0")
    assert band["band"] == [720, 765] and band["status"] == "done" and band["name"] == "Feed truce — skim1"


def test_hatch_ready_push_waits_for_quiet_hours_to_end():
    """V3: a hatch that ripens in the night is not announced until the quiet
    window ends; nothing is stamped meanwhile, and the late push says how
    long it has been ready."""
    entry = _v2_entry()
    cfg = entry.options[CONF_SETTINGS]
    now = datetime.now(timezone.utc)
    local = integration.dt_util.as_local(now)
    hm = lambda off: f"{((local.hour * 60 + local.minute + off) % 1440) // 60:02d}:{((local.hour * 60 + local.minute + off) % 1440) % 60:02d}"
    cfg["nps"]["hatchery"]["vessels"]["v1"]["state"] = {
        "hatchStartedAt": (now - timedelta(hours=26)).isoformat(),
        "eggType": "standard", "hatchHours": 24, "readyNotifiedAt": "",
    }
    cfg["quietHours"] = {"enabled": True, "start": hm(-60), "end": hm(60)}
    hass = FakeHass(entries=[entry])
    run(integration._async_nps_hatch_ready_push(hass, entry))
    ready = [c for c in hass.services.calls if c.domain == "persistent_notification" and c.service == "create"
             and "hatch_ready" in (c.data or {}).get("notification_id", "")]
    assert ready == [], "held through the quiet window"
    assert not entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]["v1"]["state"]["readyNotifiedAt"]
    entry.options[CONF_SETTINGS]["quietHours"] = {"enabled": True, "start": hm(60), "end": hm(120)}
    run(integration._async_nps_hatch_ready_push(hass, entry))
    ready = [c for c in hass.services.calls if c.domain == "persistent_notification" and c.service == "create"
             and "hatch_ready" in (c.data or {}).get("notification_id", "")]
    assert len(ready) == 1 and ready[0].data["message"].startswith("Ready since ")
    assert "held through your quiet hours" in ready[0].data["message"]
    assert entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]["v1"]["state"]["readyNotifiedAt"]
    # Announced within the hour and a half of ripening: no "held" preamble.
    fresh = _v2_entry()
    fresh.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]["v1"]["state"] = {
        "hatchStartedAt": (now - timedelta(hours=24, minutes=10)).isoformat(),
        "eggType": "standard", "hatchHours": 24, "readyNotifiedAt": ""}
    hass2 = FakeHass(entries=[fresh])
    run(integration._async_nps_hatch_ready_push(hass2, fresh))
    prompt = [c for c in hass2.services.calls if c.domain == "persistent_notification" and c.service == "create"
              and "hatch_ready" in (c.data or {}).get("notification_id", "")]
    assert len(prompt) == 1 and prompt[0].data["message"].startswith("The 24 h hatch timer has finished.")



def test_soak_pushes_carry_buttons_and_the_taps_do_the_thing():
    # 0.7.140 (doc §8.11 #9): the hatchery's three soak notices get the same
    # buttons the NPS tab offers, and a tap runs the same core.
    entry = _enrich_entry(dose_delay_h=8)
    cfg = entry.options[CONF_SETTINGS]
    cfg["maintenance"] = {"reminders": {"enabled": True, "notifyTarget": "mobile_app_phone"}}
    cfg["nps"]["hatchery"] = integration._normalise_hatchery(cfg["nps"]["hatchery"], True)
    cfg["nps"]["hatchery"]["enrichment"]["state"].update({
        "startedAt": (datetime.now(timezone.utc) - timedelta(hours=9)).isoformat(),
        "enrichHours": 12, "doseDelayH": 8,
        "batchLoadedAt": cfg["nps"]["hatchery"]["reservoir"]["mixedAt"],
    })
    hass = FakeHass(entries=[entry])

    class Ev:
        def __init__(self, action):
            self.data = {"action": action}

    def pushes():
        return [c for c in hass.services.calls if c.domain == "notify"]

    def remaining():
        return integration._config_from_entry(entry)["consumables"]["products"]["selcon"]["remainingMl"]

    run(integration._async_nps_hatch_ready_push(hass, entry))
    push = pushes()[-1]
    assert push.data["data"]["actions"][0] == {"action": "OPENREEF_ENRICH_DOSE", "title": "Dose added"}
    assert push.data["data"]["actions"][1]["action"] == "OPENREEF_LATER" and push.data["data"]["tag"] == "openreef_enrich_dose"
    run(integration._async_notification_action(hass, Ev("OPENREEF_ENRICH_DOSE")))
    state = integration._config_from_entry(entry)["nps"]["hatchery"]["enrichment"]["state"]
    assert state["firstDoseAt"] and remaining() == 48, "the tap logs the first dose and debits the bottle"
    run(integration._async_notification_action(hass, Ev("OPENREEF_ENRICH_DOSE")))
    assert remaining() == 48, "a second tap is refused, not double-dosed"
    activity = integration._config_from_entry(entry).get("activity") or []
    assert any("Phone tap ignored" in str(a.get("message", "")) for a in activity)
    # The top-up, 10 h past the first dose.
    cfg = integration._config_from_entry(entry)
    cfg["nps"]["hatchery"]["enrichment"]["state"]["firstDoseAt"] = (
        datetime.now(timezone.utc) - timedelta(hours=10.5)).isoformat()
    integration._persist_entry_config(hass, entry, cfg)
    run(integration._async_nps_hatch_ready_push(hass, entry))
    push = pushes()[-1]
    assert push.data["data"]["actions"][0]["action"] == "OPENREEF_ENRICH_TOPUP" and push.data["data"]["tag"] == "openreef_enrich_topup"
    run(integration._async_notification_action(hass, Ev("OPENREEF_ENRICH_TOPUP")))
    state = integration._config_from_entry(entry)["nps"]["hatchery"]["enrichment"]["state"]
    assert state["secondDoseAt"] and remaining() == 46
    # The soak done: the tap stamps the boost and stands the soak down.
    cfg = integration._config_from_entry(entry)
    cfg["nps"]["hatchery"]["enrichment"]["state"]["firstDoseAt"] = (
        datetime.now(timezone.utc) - timedelta(hours=13)).isoformat()
    integration._persist_entry_config(hass, entry, cfg)
    run(integration._async_nps_hatch_ready_push(hass, entry))
    push = pushes()[-1]
    assert push.data["data"]["actions"][0] == {"action": "OPENREEF_ENRICH_LOADED", "title": "Enriched & loaded"}
    run(integration._async_notification_action(hass, Ev("OPENREEF_ENRICH_LOADED")))
    hatchery = integration._config_from_entry(entry)["nps"]["hatchery"]
    assert hatchery["reservoir"]["lastLoadEnriched"] is True and hatchery["reservoir"]["enrichedAt"]
    assert hatchery["enrichment"]["state"]["startedAt"] == "", "the soak stands down"
    # The WS handlers still answer through the same cores, errors included.
    conn = FakeConnection()
    run(integration.websocket_nps_enrich_loaded(hass, conn, {"id": 1}))
    assert conn.errors and conn.errors[-1].code == "no_enrichment"
    run(integration.websocket_nps_enrich_dose(hass, conn, {"id": 2}))
    assert conn.errors[-1].code == "no_enrichment"
    run(integration.websocket_nps_enrich_second_dose(hass, conn, {"id": 3}))
    assert conn.errors[-1].code == "no_enrichment"


# --- Per-hatchery settings + reminders (0.7.147) ----------------------------

def _rack_entry(now):
    """Reece's rack, 2026-09-08: Hatchery 1 on standard 24 h cysts, Hatchery 2
    on decapsulated 16 h — each with its own pair of reminders."""
    entry = _v2_entry(vessels={
        "v1": {"name": "Hatchery 1", "volumeL": 1.0, "eggType": "standard", "hatchHours": 24,
               "cysts": {"openedAt": (now - timedelta(days=30)).isoformat()}, "state": {}},
        "v2": {"name": "Hatchery 2", "volumeL": 0.7, "eggType": "decapsulated", "hatchHours": 16,
               "state": {}},
    })
    cfg = entry.options[CONF_SETTINGS]
    task = lambda label, hours, grace: {  # noqa: E731
        "label": label, "enabled": True, "cadenceDays": 1, "criticalAfterDays": 2,
        "cadenceHours": hours, "criticalAfterHours": hours + grace, "snoozedUntil": None}
    cfg["maintenance"] = {"seeded": True, "enabled": True, "completions": {}, "tasks": {
        "brine_hatch_start": task("Start brine shrimp hatch (Hatchery 1)", 24, 24),
        "brine_hatch_harvest": task("Harvest, rinse & load brine (Hatchery 1)", 24, 12),
        "brine_hatch_start_v2": task("Start brine shrimp hatch (Hatchery 2)", 16, 24),
        "brine_hatch_harvest_v2": task("Harvest, rinse & load brine (Hatchery 2)", 16, 12),
    }}
    return entry


def test_hatchery_settings_are_per_vessel_and_migrate_from_the_globals():
    # An older config: one global egg type / clock / pouch → every vessel
    # inherits them, so nothing moves on the migration save.
    hatchery = integration._normalise_hatchery({
        "eggType": "premium", "hatchHours": 20, "cysts": {"openedAt": "2026-08-20T10:00:00+00:00"},
        "vessels": {"v1": {"name": "A", "volumeL": 1, "state": {}},
                    "v2": {"name": "B", "volumeL": 1, "eggType": "decapsulated", "hatchHours": 16,
                           "cysts": {"openedAt": "2026-09-01T10:00:00+00:00"}, "state": {}}},
    })
    assert hatchery["vessels"]["v1"]["eggType"] == "premium"
    assert hatchery["vessels"]["v1"]["hatchHours"] == 20
    assert hatchery["vessels"]["v1"]["cysts"]["openedAt"] == "2026-08-20T10:00:00+00:00"
    assert hatchery["vessels"]["v1"]["state"]["eggType"] == "premium"
    assert hatchery["vessels"]["v1"]["state"]["hatchHours"] == 20
    # A vessel with its own settings keeps them — the whole point.
    assert hatchery["vessels"]["v2"]["eggType"] == "decapsulated"
    assert hatchery["vessels"]["v2"]["hatchHours"] == 16
    assert hatchery["vessels"]["v2"]["cysts"]["openedAt"] == "2026-09-01T10:00:00+00:00"
    assert hatchery["vessels"]["v2"]["state"]["hatchHours"] == 16
    # Garbage is clamped per vessel too.
    bad = integration._normalise_hatchery({"vessels": {"v1": {"eggType": "nope", "hatchHours": 400, "state": {}}}})
    assert bad["vessels"]["v1"]["eggType"] == "standard" and bad["vessels"]["v1"]["hatchHours"] == 48
    assert integration._nps_hatch_task_ids("v1") == ("brine_hatch_start", "brine_hatch_harvest")
    assert integration._nps_hatch_task_ids("v2") == ("brine_hatch_start_v2", "brine_hatch_harvest_v2")


def test_ws_hatch_start_stamps_the_vessels_own_cysts_and_syncs_its_own_reminders():
    now = datetime.now(timezone.utc)
    entry = _rack_entry(now)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 1, "vessel_id": "v2"}))
    assert not conn.errors
    saved = entry.options[CONF_SETTINGS]
    v2_state = saved["nps"]["hatchery"]["vessels"]["v2"]["state"]
    assert v2_state["eggType"] == "decapsulated" and v2_state["hatchHours"] == 16, \
        "the batch carries ITS hatchery's cysts and clock, not a global"
    m = saved["maintenance"]
    assert m["completions"].get("brine_hatch_start_v2"), "Hatchery 2's start chore is the one logged"
    assert not m["completions"].get("brine_hatch_start"), "Hatchery 1's is not"
    snooze = datetime.fromisoformat(m["tasks"]["brine_hatch_harvest_v2"]["snoozedUntil"])
    assert abs((snooze - (now + timedelta(hours=16))).total_seconds()) < 60, \
        "Hatchery 2's harvest reminder lands when ITS batch ripens"
    assert m["tasks"]["brine_hatch_harvest"]["snoozedUntil"] is None, \
        "Hatchery 1's harvest reminder is not dragged onto Hatchery 2's batch"
    # Now Hatchery 1 starts too — each reminder follows its own vessel.
    run(integration.websocket_nps_hatch_start(hass, conn, {"id": 2, "vessel_id": "v1"}))
    m = entry.options[CONF_SETTINGS]["maintenance"]
    snooze1 = datetime.fromisoformat(m["tasks"]["brine_hatch_harvest"]["snoozedUntil"])
    assert abs((snooze1 - (now + timedelta(hours=24))).total_seconds()) < 60
    snooze2 = datetime.fromisoformat(m["tasks"]["brine_hatch_harvest_v2"]["snoozedUntil"])
    assert abs((snooze2 - (now + timedelta(hours=16))).total_seconds()) < 60, "v2's stays put"
    # Harvesting Hatchery 2 logs ITS harvest chore and leaves Hatchery 1's snooze alone.
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 3, "vessel_id": "v2", "harvested": True}))
    m = entry.options[CONF_SETTINGS]["maintenance"]
    assert m["completions"].get("brine_hatch_harvest_v2") and not m["completions"].get("brine_hatch_harvest")
    assert m["tasks"]["brine_hatch_harvest_v2"]["snoozedUntil"] is None
    assert m["tasks"]["brine_hatch_harvest"]["snoozedUntil"] is not None, "Hatchery 1 is still brewing"
    history = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["history"]
    assert history[0]["vesselId"] == "v2" and history[0]["eggType"] == "decapsulated"
    # Cancelling Hatchery 1 drops ITS stale snooze only.
    run(integration.websocket_nps_hatch_cancel(hass, conn, {"id": 4, "vessel_id": "v1"}))
    m = entry.options[CONF_SETTINGS]["maintenance"]
    assert m["tasks"]["brine_hatch_harvest"]["snoozedUntil"] is None


def test_ws_hatch_clock_is_per_vessel():
    now = datetime.now(timezone.utc)
    entry = _rack_entry(now)
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["vessels"]["v2"]["state"] = {
        "hatchStartedAt": (now - timedelta(hours=2)).isoformat(),
        "eggType": "decapsulated", "hatchHours": 16, "readyNotifiedAt": ""}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    # Naming a vessel moves THAT clock — and its batch, and its reminders — only.
    run(integration.websocket_nps_hatch_clock(hass, conn, {"id": 1, "hours": 18, "vessel_id": "v2"}))
    assert not conn.errors
    saved = entry.options[CONF_SETTINGS]
    vessels = saved["nps"]["hatchery"]["vessels"]
    assert vessels["v2"]["hatchHours"] == 18 and vessels["v2"]["state"]["hatchHours"] == 18
    assert vessels["v1"]["hatchHours"] == 24, "Hatchery 1's clock is its own"
    tasks = saved["maintenance"]["tasks"]
    assert tasks["brine_hatch_harvest_v2"]["cadenceHours"] == 18 and tasks["brine_hatch_start_v2"]["cadenceHours"] == 18
    assert tasks["brine_hatch_harvest"]["cadenceHours"] == 24, "Hatchery 1's reminders untouched"
    snooze = datetime.fromisoformat(tasks["brine_hatch_harvest_v2"]["snoozedUntil"])
    assert abs((snooze - (now + timedelta(hours=16))).total_seconds()) < 60
    payload = conn.results[-1].payload
    assert payload["previous"] == 16 and payload["hours"] == 18 and payload["vessels"] == ["v2"]
    assert payload["restamped"][0]["id"] == "v2"
    # A sweep by egg type re-times only the hatcheries running those cysts.
    run(integration.websocket_nps_hatch_clock(hass, conn, {"id": 2, "hours": 30, "egg_type": "standard"}))
    vessels = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]
    assert vessels["v1"]["hatchHours"] == 30 and vessels["v2"]["hatchHours"] == 18
    assert conn.results[-1].payload["vessels"] == ["v1"]
    run(integration.websocket_nps_hatch_clock(hass, conn, {"id": 3, "hours": 30, "egg_type": "unicorn"}))
    assert conn.errors[-1].code == "unknown_egg_type"


def test_save_config_follows_each_vessels_own_clock():
    now = datetime.now(timezone.utc)
    entry = _rack_entry(now)
    cfg = entry.options[CONF_SETTINGS]
    for vid, hours in (("v1", 24), ("v2", 16)):
        cfg["nps"]["hatchery"]["vessels"][vid]["state"] = {
            "hatchStartedAt": (now - timedelta(hours=1)).isoformat(),
            "eggType": cfg["nps"]["hatchery"]["vessels"][vid]["eggType"],
            "hatchHours": hours, "readyNotifiedAt": ""}
    incoming = _deepcopy(cfg)
    incoming["nps"]["hatchery"]["vessels"]["v2"]["hatchHours"] = 20   # the settings field, Hatchery 2 only
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_save_config(hass, conn, {"id": 1, "config": incoming}))
    saved = entry.options[CONF_SETTINGS]
    vessels = saved["nps"]["hatchery"]["vessels"]
    assert vessels["v2"]["state"]["hatchHours"] == 20, "Hatchery 2's running batch follows its clock"
    assert vessels["v1"]["state"]["hatchHours"] == 24, "Hatchery 1's batch stays on its own clock"
    tasks = saved["maintenance"]["tasks"]
    assert tasks["brine_hatch_harvest_v2"]["cadenceHours"] == 20 and tasks["brine_hatch_harvest"]["cadenceHours"] == 24
    snooze = datetime.fromisoformat(tasks["brine_hatch_harvest_v2"]["snoozedUntil"])
    assert abs((snooze - (now + timedelta(hours=19))).total_seconds()) < 60


def test_ws_cysts_opened_stamps_one_pouch_or_every_pouch():
    now = datetime.now(timezone.utc)
    entry = _rack_entry(now)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_cysts_opened(hass, conn, {"id": 1, "vessel_id": "v2"}))
    vessels = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]
    v2_opened = datetime.fromisoformat(vessels["v2"]["cysts"]["openedAt"])
    assert abs((v2_opened - now).total_seconds()) < 60
    v1_opened = datetime.fromisoformat(vessels["v1"]["cysts"]["openedAt"])
    assert abs((v1_opened - (now - timedelta(days=30))).total_seconds()) < 60, "Hatchery 1's old pouch stays old"
    # The summary says so per vessel; the legacy field carries the primary's.
    run(integration.websocket_nps_summary(hass, conn, {"id": 2}))
    hatchery = conn.results[-1].payload["hatchery"]
    by_id = {v["id"]: v for v in hatchery["vessels"]}
    assert by_id["v1"]["cysts"]["status"] == "old" and by_id["v2"]["cysts"]["status"] == "fresh"
    assert by_id["v1"]["eggType"] == "standard" and by_id["v2"]["eggType"] == "decapsulated"
    assert by_id["v1"]["hatchHours"] == 24 and by_id["v2"]["hatchHours"] == 16
    assert by_id["v2"]["tasks"] == {"start": "brine_hatch_start_v2", "harvest": "brine_hatch_harvest_v2"}
    assert "learned" in by_id["v2"] and "temp" in by_id["v2"]
    assert hatchery["primaryVessel"] == "v1" and hatchery["cysts"]["status"] == "old"
    # No vessel named: one pouch for the whole rack.
    run(integration.websocket_nps_cysts_opened(hass, conn, {"id": 3}))
    vessels = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]
    assert all(abs((datetime.fromisoformat(v["cysts"]["openedAt"]) - now).total_seconds()) < 60
               for v in vessels.values())
    run(integration.websocket_nps_cysts_opened(hass, conn, {"id": 4, "vessel_id": "nope"}))
    assert conn.errors[-1].code == "unknown_vessel"


def test_next_hatch_two_cones_running_anchors_on_the_last_load():
    """Reece's screen, 2026-09-08 — Hatchery 1 at 1.2/36 h, Hatchery 2 at
    24.4/36 h, 500 ml loaded 2.9 h ago on a 24 h shelf. The next batch must
    land before the LAST load (Hatchery 1's, +34.8 h, fading +58.8 h + the
    1 h harvest buffer) goes stale: 59.8 - 37 = start at +22.8 h."""
    now = NOW
    s = nps.next_hatch_suggestion(
        now, 36, _iso(now - timedelta(hours=2.9)), 24, 500, 500,
        [{"startedAt": _iso(now - timedelta(hours=1.2)), "hatchHours": 36, "id": "v1"},
         {"startedAt": _iso(now - timedelta(hours=24.4)), "hatchHours": 36, "id": "v2"}],
        chain_shelf_hours=24)
    assert s["status"] == "chained" and s["driver"] == "chain"
    assert abs(s["hoursUntil"] - 22.8) < 0.05, s
    assert s["chainVessel"] == "v1", "the anchor is the cone that loads LAST, not the one that harvests next"
    loads_at = datetime.fromisoformat(s["chainLoadsAt"])
    assert abs((loads_at - (now + timedelta(hours=35.8))).total_seconds()) < 5
    ready_by = datetime.fromisoformat(s["readyBy"])
    assert abs((ready_by - (now + timedelta(hours=59.8))).total_seconds()) < 5
    assert s["overlap"] is True and s["busyCount"] == 2
    # Hatchery 2 alone (its load lands +11.6 h, fades +35.6 h; a 37 h lead
    # is already too long) -> start now, and it is the incoming harvest.
    s2 = nps.next_hatch_suggestion(
        now, 36, _iso(now - timedelta(hours=2.9)), 24, 500, 500,
        [{"startedAt": _iso(now - timedelta(hours=24.4)), "hatchHours": 36, "id": "v2"}],
        chain_shelf_hours=24)
    assert s2["status"] == "start_now" and s2["chainVessel"] == "v2"


def test_ws_summary_primary_is_the_cone_nearest_harvest_and_next_start_is_the_first_free():
    now = datetime.now(timezone.utc)
    entry = _rack_entry(now)
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["vessels"]["v1"]["state"] = {
        "hatchStartedAt": (now - timedelta(hours=1.2)).isoformat(),
        "eggType": "standard", "hatchHours": 24, "readyNotifiedAt": ""}
    cfg["nps"]["hatchery"]["vessels"]["v2"]["state"] = {
        "hatchStartedAt": (now - timedelta(hours=10)).isoformat(),
        "eggType": "decapsulated", "hatchHours": 16, "readyNotifiedAt": ""}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    hatchery = conn.results[-1].payload["hatchery"]
    assert hatchery["primaryVessel"] == "v2", "the mission row quotes the cone nearest harvest, not the first id"
    assert hatchery["state"]["percent"] > 60 and hatchery["eggType"] == "decapsulated" and hatchery["hatchHours"] == 16
    assert hatchery["idleVessel"] == "" and hatchery["nextStartVessel"] == "v2", "every cone busy: the next start goes where the first harvest frees a cone"
    assert hatchery["nextHatch"]["hatchHours"] == 16, "and is planned on THAT cone's clock"
    assert hatchery["nextHatch"]["chainVessel"] == "v1", "while the deadline is the LAST load"


def test_ws_summary_plans_the_next_hatch_on_the_idle_vessels_clock():
    now = datetime.now(timezone.utc)
    entry = _rack_entry(now)
    cfg = entry.options[CONF_SETTINGS]
    # Hatchery 1 is busy; the next batch goes into Hatchery 2 — a 16 h batch.
    cfg["nps"]["hatchery"]["vessels"]["v1"]["state"] = {
        "hatchStartedAt": (now - timedelta(hours=3)).isoformat(),
        "eggType": "standard", "hatchHours": 24, "readyNotifiedAt": ""}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    hatchery = conn.results[-1].payload["hatchery"]
    assert hatchery["idleVessel"] == "v2"
    assert hatchery["nextHatch"]["hatchHours"] == 16, "the next start is planned on Hatchery 2's clock"
    assert hatchery["state"]["status"] == "incubating" and hatchery["eggType"] == "standard" \
        and hatchery["hatchHours"] == 24, "the compact surfaces quote the running batch"
    by_id = {v["id"]: v for v in hatchery["vessels"]}
    assert by_id["v1"]["state"]["hatchHours"] == 24 and by_id["v1"]["state"]["eggType"] == "standard"
    assert by_id["v2"]["state"]["hatchHours"] is None and by_id["v2"]["state"]["eggType"] == ""


def test_the_strip_and_the_log_read_where_a_rotifer_harvest_went():
    """0.7.161: a tank-default rotifer cone plans its harvest on the strip and
    its to:tank rows are done feeds; a bottle-default cone plans nothing but a
    one-off straight harvest still lands as a done mark; the feeding log names
    the cone and skips harvests that filled the bottle."""
    tz = timezone.utc
    now = datetime(2026, 8, 13, 14, 20, tzinfo=tz)
    at = _iso(datetime(2026, 8, 13, 9, 0, tzinfo=tz))
    straight = {"enabled": True, "jars": {
        "rots": {"name": "Cone A", "species": "rotifer_L", "harvestTo": "tank",
                 "state": {"startedAt": _iso(now - timedelta(days=20)), "lastHarvestAt": _iso(now - timedelta(days=2))},
                 "cadence": {"harvestIntervalDays": 1},
                 "history": [{"event": "harvest", "at": at, "ml": 500, "to": "tank", "tankMl": 120}]},
    }, "bottle": {"history": []}}
    tl = _tl(now, cultures=straight, culture_bottle_species={"rotifer_L"})
    marks = _by_id(tl, "culture:rots")
    assert marks and marks[0]["status"] == "done" and marks[0]["doneAt"] == 540 and marks[0]["actualMl"] == 120.0
    assert marks[0]["jarId"] == "rots" and marks[0]["hasBottle"] is True
    due = {"enabled": True, "jars": {"rots": {**straight["jars"]["rots"], "history": [],
                                            "state": {"startedAt": _iso(now - timedelta(days=20)), "lastHarvestAt": _iso(now - timedelta(days=2))}}},
           "bottle": {"history": []}}
    tl = _tl(now, cultures=due, culture_bottle_species={"rotifer_L"})
    planned = _by_id(tl, "culture:rots")
    assert planned and planned[0]["status"] == "due" and "straight into the tank" in planned[0]["note"]
    bottled = {"enabled": True, "jars": {"rots": {**straight["jars"]["rots"], "harvestTo": "bottle",
                                                "history": [{"event": "harvest", "at": at, "ml": 500, "to": "bottle"}]}},
               "bottle": {"history": []}}
    assert not _by_id(_tl(now, cultures=bottled, culture_bottle_species={"rotifer_L"}), "culture:rots"), "a bottle harvest is not a feed"
    once = {"enabled": True, "jars": {"rots": {**bottled["jars"]["rots"],
                                             "history": [{"event": "harvest", "at": at, "ml": 500, "to": "tank"}]}},
            "bottle": {"history": []}}
    one_off = _by_id(_tl(now, cultures=once, culture_bottle_species={"rotifer_L"}), "culture:rots")
    assert len(one_off) == 1 and one_off[0]["status"] == "done" and one_off[0]["actualMl"] is None, "a one-off straight harvest is a done mark, nothing planned"
    log = nps.feed_log(now, products={}, channels={}, cultures=straight, culture_bottle_species={"rotifer_L"})
    rows = [r for r in log["rows"] if r["source"] == "culture:rots"]
    assert len(rows) == 1 and rows[0]["name"] == "Rotifers from the cone (Cone A)" and rows[0]["ml"] == 120.0 \
        and rows[0]["note"] == "sieved harvest straight into the tank; culture water discarded"
    assert not [r for r in nps.feed_log(now, products={}, channels={}, cultures=bottled, culture_bottle_species={"rotifer_L"})["rows"] if r["source"] == "culture:rots"]
    # Older pods rows carry no destination and still count.
    pods = {"enabled": True, "jars": {"pods": {"name": "Pod tub", "species": "copepod_tisbe",
                                              "state": {"startedAt": _iso(now - timedelta(days=40))},
                                              "history": [{"event": "harvest", "at": at, "ml": 300}]}}}
    assert nps.feed_log(now, products={}, channels={}, cultures=pods, culture_bottle_species={"rotifer_L"})["rows"][0]["name"] == "Pod tub harvest"


# Keep this LAST: a test defined below the runner is a test that never runs.

# ------------------------------------------------- the hatchery stocks the shelf (doc §14, 0.7.149)
def test_live_brine_product_runs_the_nutritional_clock_in_hours():
    loaded = _iso(NOW - timedelta(hours=4))
    feeds = [{"at": _iso(NOW - timedelta(hours=1)), "ml": 250, "from": "container"},
             {"at": _iso(NOW - timedelta(hours=2)), "ml": 40, "from": "bottle"},
             {"at": _iso(NOW - timedelta(hours=3)), "ml": 250, "from": "container",
              "undoneAt": _iso(NOW - timedelta(hours=2, minutes=50))}]
    prime = nps.hatch_prime_state(loaded, NOW)
    product = nps.live_brine_product("container", 500, 750, loaded, prime, feeds)
    assert product["name"] == "Live baby brine (container)" and product["category"] == "zooLive"
    assert product["particleUmMin"] == 400 and product["particleUmMax"] == 500
    assert product["bottleMl"] == 750 and product["remainingMl"] == 500
    # Only this vessel's feeds, and never an undone one.
    assert [h["ml"] for h in product["history"]] == [250]
    live = product["live"]
    assert live["vessel"] == "container" and live["status"] == "prime" and live["window"] == "yolk"
    assert live["hoursLeft"] == 20.0 and live["windowHours"] == 24.0 and live["expired"] is False
    state = nps.consumable_state(product, NOW)
    assert state["expiry"]["status"] == "fresh" and state["expiry"]["hoursLeft"] == 20.0
    assert state["expiry"]["daysLeft"] == 0.83
    assert state["low"] is False and state["usageMlPerDay"] == 250.0 and state["daysUntilEmpty"] == 2.0
    assert state["live"]["vessel"] == "container"
    # The last quarter of the window is "aging", like any bottle.
    old = nps.live_brine_product("container", 500, 750, _iso(NOW - timedelta(hours=19)),
                                 nps.hatch_prime_state(_iso(NOW - timedelta(hours=19)), NOW), [])
    assert nps.consumable_state(old, NOW)["expiry"]["status"] == "aging"
    # Gut-loaded: the boost window is the clock, and it is longer in the fridge.
    enriched_at = _iso(NOW - timedelta(hours=2))
    warm = nps.live_brine_product("bottle", 200, 200, _iso(NOW - timedelta(hours=20)),
                                  nps.hatch_prime_state(_iso(NOW - timedelta(hours=20)), NOW, enriched_at), [])
    assert warm["live"]["status"] == "gutloaded" and warm["live"]["enriched"] is True
    assert warm["live"]["hoursLeft"] == 10.0 and warm["live"]["expired"] is False
    cold = nps.live_brine_product("bottle", 200, 200, _iso(NOW - timedelta(hours=20)),
                                  nps.hatch_prime_state(_iso(NOW - timedelta(hours=20)), NOW, enriched_at,
                                                        fridged_at_iso=enriched_at), [])
    assert cold["live"]["refrigerated"] is True and cold["refrigerated"] is True
    assert cold["live"]["hoursLeft"] == 46.0, cold["live"]
    assert cold["name"] == "Live baby brine (fridge bottle)"
    # Faded: past the yolk window — on the shelf, expired, covering nothing.
    faded = nps.live_brine_product("container", 300, 750, _iso(NOW - timedelta(hours=30)),
                                   nps.hatch_prime_state(_iso(NOW - timedelta(hours=30)), NOW), [])
    assert faded["live"]["expired"] is True
    assert nps.consumable_state(faded, NOW)["expiry"] == {
        "status": "expired", "daysLeft": 0.0, "ageDays": 1.25, "hoursLeft": 0.0, "soaking": False}
    # Mid-soak: the yolk clock must not condemn the batch the app asked to gut-load.
    soaking = nps.live_brine_product("container", 500, 750, _iso(NOW - timedelta(hours=30)),
                                     nps.hatch_prime_state(_iso(NOW - timedelta(hours=30)), NOW), [],
                                     soak={"status": "enriching", "hoursLeft": 5.5})
    assert soaking["live"]["status"] == "enriching" and soaking["live"]["expired"] is False
    assert soaking["live"]["hoursLeft"] == 5.5 and soaking["live"]["enriched"] is True
    assert nps.consumable_state(soaking, NOW)["expiry"]["status"] == "fresh"
    # The shelf counts live entries but leaves the attention counts to the bottles.
    summary = nps.shelf_summary({"a": product, "b": faded, "c": _product()}, NOW)
    assert summary["count"] == 3 and summary["liveCount"] == 2
    assert summary["expiredCount"] == 0 and summary["lowCount"] == 0
    # Coverage: live brine feeds the 50–500 µm gorgonian, a faded one does not;
    # brine on the way is "soon", not a gap.
    plan = nps.compile_feed_plan(["gorgonian_easy", "gorgonian_hard"], {"a": product}, {})
    assert plan["gaps"] == ["Gorgonians — Euplexaura, Guaiagorgia: nothing on the shelf feeds it "
                            "(needs zooPrepared or zooLive, 50–300 µm)."]
    assert plan["soon"] == []
    plan = nps.compile_feed_plan(["gorgonian_easy"], {"b": faded}, {})
    assert len(plan["gaps"]) == 1 and "Menella" in plan["gaps"][0]
    pending = [{"name": "live baby brine from the hatchery", "category": "zooLive",
                "particleUmMin": 400, "particleUmMax": 500, "note": "Hatchery 2 harvests in ~10.5 h"}]
    plan = nps.compile_feed_plan(["gorgonian_easy", "gorgonian_hard"], {}, {}, pending=pending)
    assert plan["soon"] == ["Gorgonians — Menella, Swiftia, Diodogorgia: nothing on the shelf feeds it "
                            "yet — live baby brine from the hatchery will (Hatchery 2 harvests in ~10.5 h)."]
    assert len(plan["gaps"]) == 1 and "Euplexaura" in plan["gaps"][0]


def test_ws_summary_stocks_the_shelf_with_the_hatcherys_brine():
    now = datetime.now(timezone.utc)
    entry = _v2_entry(reservoir={"volumeMl": 750, "remainingMl": 500,
                                 "mixedAt": _iso(now - timedelta(hours=3))})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["species"] = ["gorgonian_easy", "gorgonian_hard"]
    hatchery = cfg["nps"]["hatchery"]
    hatchery["handFeeds"] = [{"at": _iso(now - timedelta(hours=1)), "ml": 250, "from": "container"}]
    hatchery["fridgeBottle"] = {"remainingMl": 200, "mixedAt": _iso(now - timedelta(hours=10)),
                                "refrigeratedAt": _iso(now - timedelta(hours=9)),
                                "lastLoadEnriched": True, "enrichedAt": _iso(now - timedelta(hours=9, minutes=30))}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    payload = conn.results[-1].payload
    shelf = payload["shelf"]
    assert set(shelf["live"]) == {"live_brine_container", "live_brine_bottle"}
    assert shelf["count"] == 2 and shelf["liveCount"] == 2 and shelf["expiredCount"] == 0
    container = shelf["products"]["live_brine_container"]
    assert container["remainingMl"] == 500 and container["bottleMl"] == 750
    assert container["expiry"]["status"] == "fresh" and 20.9 <= container["expiry"]["hoursLeft"] <= 21.0
    assert container["usageMlPerDay"] == 250.0 and container["low"] is False
    assert container["live"]["where"] == "the brine container"
    bottle = shelf["products"]["live_brine_bottle"]
    assert bottle["live"]["enriched"] is True and bottle["live"]["refrigerated"] is True
    assert bottle["live"]["status"] == "gutloaded" and bottle["remainingMl"] == 200
    # The two-rate boost clock (doc §12.3): half an hour warm off the 12 h
    # window before the bottle went cold, the rest at the 48 h rate.
    assert 36.9 <= bottle["live"]["hoursLeft"] <= 37.1, bottle["live"]
    # Coverage: the 50–500 µm gorgonian is fed by the brine on hand; the
    # 50–300 µm one honestly still is not.
    plan = payload["speciesPlan"]
    assert len(plan["gaps"]) == 1 and "Euplexaura" in plan["gaps"][0], plan
    assert plan["soon"] == []
    # The brine on the way covers the gap in words, once the container is empty.
    hatchery["reservoir"]["remainingMl"] = 0
    hatchery["fridgeBottle"]["remainingMl"] = 0
    hatchery["vessels"]["v1"]["state"] = {"hatchStartedAt": _iso(now - timedelta(hours=10)),
                                          "eggType": "standard", "hatchHours": 24}
    run(integration.websocket_nps_summary(hass, conn, {"id": 2}))
    payload = conn.results[-1].payload
    assert payload["shelf"]["live"] == {} and payload["shelf"]["count"] == 0
    plan = payload["speciesPlan"]
    assert len(plan["soon"]) == 1 and "Hatchery 1 harvests in ~14.0 h" in plan["soon"][0], plan
    assert len(plan["gaps"]) == 1 and "Euplexaura" in plan["gaps"][0]
    # A soak running says so instead.
    hatchery["reservoir"].update({"remainingMl": 500, "mixedAt": _iso(now - timedelta(hours=26))})
    hatchery["enrichment"] = {"hours": 12, "state": {"startedAt": _iso(now - timedelta(hours=4)),
                                                     "enrichHours": 12, "batchLoadedAt": _iso(now - timedelta(hours=26))}}
    run(integration.websocket_nps_summary(hass, conn, {"id": 3}))
    payload = conn.results[-1].payload
    soaking = payload["shelf"]["products"]["live_brine_container"]
    assert soaking["live"]["status"] == "enriching" and soaking["expiry"]["status"] == "fresh", soaking["live"]
    assert 7.9 <= soaking["live"]["hoursLeft"] <= 8.1
    assert len(payload["speciesPlan"]["soon"]) == 1, "a running soak is future food, not available food"


def test_ws_summary_live_shelf_defers_to_a_linked_pump_bottle():
    # A bound feed-exchange pump whose reservoir IS a shelf product: that
    # product is the container — one physical vessel, one card.
    now = datetime.now(timezone.utc)
    entry = _entry(
        {"brine": _product(name="Baby brine", category="zooLive", particleUmMin=400,
                           particleUmMax=500)},
        {"pump": {"name": "Brine pump", "chemical": "livefood",
                  "reservoir": {"productId": "brine", "volumeMl": 1000, "remainingMl": 600,
                                "mixedAt": _iso(now - timedelta(hours=2)), "shelfLifeDays": 1}}})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["feedExchange"] = {"enabled": True, "channelId": "pump"}
    cfg["nps"]["hatchery"] = {"fridgeBottle": {"remainingMl": 150, "mixedAt": _iso(now - timedelta(hours=5)),
                                               "refrigeratedAt": _iso(now - timedelta(hours=4))}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    shelf = conn.results[-1].payload["shelf"]
    assert set(shelf["live"]) == {"live_brine_bottle"}, shelf["live"].keys()
    assert shelf["count"] == 2 and shelf["liveCount"] == 1
    assert shelf["products"]["live_brine_bottle"]["live"]["refrigerated"] is True


# ------------------------------------------------- the species catalogue expanded (0.7.150)
def test_species_library_is_well_formed_and_grouped():
    ids = [s["id"] for s in nps.SPECIES_LIBRARY]
    assert len(ids) == len(set(ids)) == 24, ids
    group_ids = [gid for gid, _ in nps.SPECIES_GROUPS]
    assert group_ids == ["stony", "gorgonian", "soft", "filter"]
    valid_foods = {"zooPrepared", "zooLive", "blend", "phyto", "bacteria"}
    for sp in nps.SPECIES_LIBRARY:
        assert sp["group"] in group_ids, sp["id"]
        assert 1 <= sp["difficulty"] <= 5, sp["id"]
        assert 0 < sp["particleUmMin"] < sp["particleUmMax"], sp["id"]
        assert sp["cadence"] in ("pulse", "continuous", "target"), sp["id"]
        assert sp["foods"] and set(sp["foods"]) <= valid_foods, sp["id"]
        assert sp["name"] and sp["note"], sp["id"]
    # The original ten keep their ids — they are config keys on live tanks.
    for sid in ("tubastraea", "dendrophyllia", "chili", "gorgonian_easy", "gorgonian_hard",
                "rhizotrochus", "blueberry", "dendronephthya", "filterfeeders", "crinoid"):
        assert sid in ids, sid
    # The gorgonian family is the one the keeper asked to see more of.
    gorgs = [s["id"] for s in nps.SPECIES_LIBRARY if s["group"] == "gorgonian"]
    assert len(gorgs) == 7 and {"gorgonian_whip", "gorgonian_fan", "gorgonian_atlantic",
                                 "gorgonian_purple"} <= set(gorgs), gorgs


def test_new_species_compile_and_survive_the_save_guard():
    # A new id is a valid config key, the compiler reads its window, and a
    # phyto shelf covers the filter feeders but not a whip's zooplankton mouth.
    phyto = _product(name="Phyto", category="phyto", particleUmMin=2, particleUmMax=20)
    plan = nps.compile_feed_plan(["gorgonian_whip", "featherduster", "seaapple", "cerianthus"],
                                 {"p": phyto}, {})
    assert [s["name"] for s in plan["species"]][0].startswith("Sea whips")
    assert len(plan["gaps"]) == 2, plan["gaps"]
    assert plan["gaps"][0].startswith("Sea whips — Ellisella") and "50–300 µm" in plan["gaps"][0]
    assert plan["gaps"][1].startswith("Tube anemone") and "500–5000 µm" in plan["gaps"][1]
    config = integration._normalise_core_config({
        "nps": {"species": ["basketstar", "gorgonian_fan", "not_a_species", "basketstar"]}})
    assert config["nps"]["species"] == ["basketstar", "gorgonian_fan"]


def test_ws_summary_carries_the_species_groups():
    hass = FakeHass(entries=[_entry({}, {})])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    payload = conn.results[-1].payload
    assert [g["id"] for g in payload["speciesGroups"]] == ["stony", "gorgonian", "soft", "filter"]
    assert payload["speciesGroups"][1]["name"] == "Gorgonians (non-photosynthetic)"
    assert {s["group"] for s in payload["speciesLibrary"]} == {"stony", "gorgonian", "soft", "filter"}



# ------------------------------------------------- the rotifer bottle joins the shelf (doc §14.4, 0.7.151)
def test_live_rotifer_bottle_runs_the_fridge_shelf_with_the_dha_boost_beside_it():
    from openreef import cultures as cultures_engine
    filled = _iso(NOW - timedelta(hours=30))
    bottle = {"volumeMl": 1000, "remainingMl": 400, "filledAt": filled,
              "lastLoadEnriched": True, "enrichedAt": _iso(NOW - timedelta(hours=4)),
              "history": [{"event": "filled", "at": filled, "ml": 500},
                          {"event": "fed_tank", "at": _iso(NOW - timedelta(hours=6)), "ml": 50},
                          {"event": "fed_tank", "at": _iso(NOW - timedelta(hours=18)), "ml": 50},
                          {"event": "fed_tank", "at": _iso(NOW - timedelta(hours=20)), "ml": 50,
                           "undoneAt": _iso(NOW - timedelta(hours=19))}]}
    state = cultures_engine.bottle_state(bottle, 5.0, NOW)
    prime = nps.rotifer_bottle_prime(state, 5.0)
    assert prime == {"status": "prime", "ageHours": 30.0, "primeLeftHours": 90.0, "enriched": False,
                     "window": "shelf", "windowHours": 120.0, "soakAgeHours": None, "refrigerated": True}
    product = nps.live_brine_product("rotifers", state["remainingMl"], 1000, filled, prime,
                                     bottle["history"], boost=cultures_engine.bottle_boost(bottle, 24, NOW))
    assert product["name"] == "Live rotifers (fridge bottle)" and product["brand"] == "Home culture"
    assert product["particleUmMin"] == 90 and product["particleUmMax"] == 360
    assert [h["ml"] for h in product["history"]] == [50, 50], "fed_tank rows only, undone ones skipped"
    live = product["live"]
    assert live["kind"] == "rotifers" and live["source"] == "cultures" and live["stockedBy"] == "the Cultures tab"
    assert live["hoursLeft"] == 90.0 and live["windowHours"] == 120.0 and live["expired"] is False
    assert live["enriched"] is True and live["boostHoursLeft"] == 20.0 and live["refrigerated"] is True
    st = nps.consumable_state(product, NOW)
    assert st["expiry"]["status"] == "fresh" and st["expiry"]["hoursLeft"] == 90.0 and st["low"] is False
    assert st["usageMlPerDay"] == 100.0 and st["daysUntilEmpty"] == 4.0
    # A boost that has worn off never expires the bottle — still live food.
    worn = dict(bottle, enrichedAt=_iso(NOW - timedelta(hours=30)))
    product = nps.live_brine_product("rotifers", 400, 1000, filled, prime, [],
                                     boost=cultures_engine.bottle_boost(worn, 24, NOW))
    assert product["live"]["boostHoursLeft"] == 0.0 and product["live"]["expired"] is False
    plain = nps.live_brine_product("rotifers", 400, 1000, filled, prime, [],
                                   boost=cultures_engine.bottle_boost(dict(bottle, lastLoadEnriched=False), 24, NOW))
    assert plain["live"]["boostHoursLeft"] is None and plain["live"]["enriched"] is False
    # Past the fridge shelf: expired, covers nothing; no stamp = fail-closed.
    old = _iso(NOW - timedelta(days=6))
    stale_state = cultures_engine.bottle_state({"remainingMl": 100, "filledAt": old}, 5.0, NOW)
    stale = nps.live_brine_product("rotifers", 100, 1000, old, nps.rotifer_bottle_prime(stale_state, 5.0), [])
    assert stale["live"]["expired"] is True and nps.consumable_state(stale, NOW)["expiry"]["status"] == "expired"
    assert nps.rotifer_bottle_prime(cultures_engine.bottle_state({"remainingMl": 100}, 5.0, NOW), 5.0)["status"] == "fading"
    # Coverage: 90–360 µm rotifers feed the 50–300 µm gorgonian that brine cannot.
    plan = nps.compile_feed_plan(["gorgonian_hard"], {"r": product}, {})
    assert plan["gaps"] == [] and plan["soon"] == []
    assert len(nps.compile_feed_plan(["gorgonian_hard"], {"r": stale}, {})["gaps"]) == 1


def test_ws_summary_stocks_the_shelf_with_the_rotifer_bottle_and_says_what_the_cones_are_doing():
    now = datetime.now(timezone.utc)
    entry = _v2_entry()
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["species"] = ["gorgonian_hard"]
    jar = {"name": "Cone A", "species": "rotifer_L", "volumeL": 2.5, "salinityPpt": 27,
           "feed": {"productId": "", "doseMl": 5}, "cadence": {}, "history": [],
           "state": {"startedAt": _iso(now - timedelta(days=10)), "lastRestartAt": _iso(now - timedelta(days=10)),
                     "lastFedAt": _iso(now - timedelta(hours=2))}}
    cfg["nps"]["cultures"] = {"enabled": True, "jars": {"c1": jar},
                              "bottle": {"volumeMl": 1000, "remainingMl": 300, "filledAt": _iso(now - timedelta(hours=12)),
                                         "doseMl": 25, "lastLoadEnriched": True, "enrichedAt": _iso(now - timedelta(hours=2)),
                                         "history": [{"event": "fed_tank", "at": _iso(now - timedelta(hours=3)), "ml": 25}]}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    payload = conn.results[-1].payload
    shelf = payload["shelf"]
    assert set(shelf["live"]) == {"live_rotifer_bottle"} and shelf["liveCount"] == 1
    rot = shelf["products"]["live_rotifer_bottle"]
    assert rot["remainingMl"] == 300 and rot["bottleMl"] == 1000 and rot["usageMlPerDay"] == 25.0
    assert 107.9 <= rot["live"]["hoursLeft"] <= 108.1 and rot["expiry"]["status"] == "fresh"
    assert 21.9 <= rot["live"]["boostHoursLeft"] <= 22.1 and rot["live"]["enriched"] is True
    # The 50–300 µm gorgonian is fed by the rotifers on hand.
    assert payload["speciesPlan"]["gaps"] == [] and payload["speciesPlan"]["soon"] == []
    # Empty bottle, producing cone: on its way.
    cfg["nps"]["cultures"]["bottle"].update({"remainingMl": 0, "filledAt": ""})
    run(integration.websocket_nps_summary(hass, conn, {"id": 2}))
    plan = conn.results[-1].payload["speciesPlan"]
    assert plan["gaps"] == [] and len(plan["soon"]) == 1
    assert "live rotifers from the cone will (Cone A is producing — harvest into the bottle)" in plan["soon"][0], plan
    # A cone still establishing says when the first harvest lands.
    jar["state"]["startedAt"] = jar["state"]["lastRestartAt"] = _iso(now - timedelta(days=2))
    run(integration.websocket_nps_summary(hass, conn, {"id": 3}))
    plan = conn.results[-1].payload["speciesPlan"]
    assert len(plan["soon"]) == 1 and "Cone A's first harvest in ~4.0 d" in plan["soon"][0], plan
    # The DHA soak running outranks the cones.
    cfg["nps"]["cultures"]["enrichment"] = {"soakH": 6, "state": {"startedAt": _iso(now - timedelta(hours=2)),
                                                                   "portionMl": 200, "jarId": "c1"}}
    run(integration.websocket_nps_summary(hass, conn, {"id": 4}))
    plan = conn.results[-1].payload["speciesPlan"]
    assert len(plan["soon"]) == 1 and "the DHA soak finishes in ~4.0 h" in plan["soon"][0], plan
    # No cultures at all: nothing said, nothing stocked.
    cfg["nps"]["cultures"] = {}
    run(integration.websocket_nps_summary(hass, conn, {"id": 5}))
    payload = conn.results[-1].payload
    assert payload["shelf"]["live"] == {} and len(payload["speciesPlan"]["gaps"]) == 1


# --------------------------------------------------------------------------- #
# The feeding log (doc §13.19, 0.7.157): every mouthful across days, as a list.
# --------------------------------------------------------------------------- #

def test_feed_log_sweeps_every_ledger_newest_first():
    """The shelf's dose/pump rows, the brine hand feeds, the rotifer bottle,
    the pods harvested into the display and the doses OpenReef timed itself —
    newest first, per-day counts, taken-back rows flagged but never counted,
    soak/jar bottles and older days left out, undo only inside the window."""
    tz = timezone.utc
    now = datetime(2026, 9, 10, 12, 0, tzinfo=tz)

    def stamp(days_back, h, m=0):
        return _iso(datetime(2026, 9, 10, h, m, tzinfo=tz) - timedelta(days=days_back))

    products = {
        "rj": _product(name="Reef Juice", history=[
            {"at": stamp(0, 11, 34), "ml": 2, "kind": "dose", "slot": "11:00"},
            {"at": stamp(0, 9, 0), "ml": 2, "kind": "dose", "undoneAt": stamp(0, 9, 4)},
            {"at": stamp(0, 10, 30), "ml": 250, "kind": "refill"},
            {"at": stamp(0, 10, 31), "ml": 40, "kind": "transfer"},
            {"at": stamp(1, 20, 30), "ml": 2, "kind": "dose"},
            {"at": stamp(8, 20, 30), "ml": 2, "kind": "dose"},
            {"at": "junk", "ml": 2, "kind": "dose"},
        ]),
        "phyto": _product(name="Phyto", history=[
            {"at": stamp(0, 8, 45), "ml": 1.5, "kind": "pump"},
            {"at": stamp(1, 8, 45), "ml": 1.5, "kind": "pump"},
        ]),
        "selcon": _product(name="Selcon", history=[{"at": stamp(0, 7, 0), "ml": 1, "kind": "dose"}]),
    }
    channels = {
        "p1": {"name": "Phyto pump", "chemical": "food", "enabled": True,
               "driver": {"type": "openreef_esphome_brushed"},
               "schedule": {"enabled": True, "mlPerDay": 3},
               "reservoir": {"productId": "phyto", "productIsBottle": True},
               # Bottle-bound: the bottle's pump rows are the record, not these.
               "events": [{"at": stamp(0, 8, 45), "kind": "dose", "detail": "x", "ml": 1.5}]},
        "z1": {"name": "Zoo pump", "chemical": "food", "enabled": True,
               "driver": {"type": "ha_switch_timed"},
               "schedule": {"enabled": True, "mlPerDay": 9},
               "reservoir": {"productId": "", "productIsBottle": False},
               "events": [
                   {"at": stamp(0, 7, 15), "kind": "dose", "detail": "HA-timed dose started: 4.5 ml", "ml": 4.5},
                   {"at": stamp(0, 7, 0), "kind": "dose", "detail": "pre-0.7.157 row, no volume"},
                   {"at": stamp(1, 19, 0), "kind": "manual_dose", "detail": "3 ml manual dose started", "ml": 3},
                   {"at": stamp(1, 18, 0), "kind": "calibrated", "detail": "1 ml/s", "ml": 30},
               ]},
        "f1": {"name": "Firmware pump", "chemical": "livefood", "enabled": True,
               "driver": {"type": "openreef_esphome_brushed"},
               "schedule": {"enabled": True, "mlPerDay": 10}, "reservoir": {}, "events": []},
        "alk": {"name": "Alk", "chemical": "alk", "enabled": True,
                "events": [{"at": stamp(0, 6, 0), "kind": "dose", "detail": "x", "ml": 10}]},
    }
    brine = [
        {"at": stamp(0, 11, 10), "ml": 250, "from": "container", "slot": "11:00"},
        {"at": stamp(0, 9, 5), "ml": 250, "from": "bottle", "undoneAt": stamp(0, 9, 20)},
        {"at": stamp(2, 16, 0), "ml": 250, "from": "container"},
        {"at": stamp(30, 16, 0), "ml": 250, "from": "container"},
    ]
    cultures = {"enabled": True, "jars": {
        "pods": {"name": "Pod tub", "species": "copepod_tisbe", "history": [
            {"event": "harvest", "at": stamp(0, 6, 5), "ml": 300},
            {"event": "feed", "at": stamp(0, 6, 6), "ml": 5}]},
        "rots": {"name": "Cone A", "species": "rotifer_L", "history": [
            {"event": "harvest", "at": stamp(0, 6, 30), "ml": 500}]},
    }, "bottle": {"history": [
        {"event": "fed_tank", "at": stamp(0, 10, 0), "ml": 40, "slot": "10:00"},
        {"event": "fed_tank", "at": stamp(1, 10, 0), "ml": 40, "undoneAt": stamp(1, 10, 5)},
        {"event": "filled", "at": stamp(1, 9, 0), "ml": 500}]}}

    log = nps.feed_log(now, products=products, channels=channels, cultures=cultures, brine_feeds=brine,
                       quiet_product_ids={"selcon"}, culture_bottle_species={"rotifer_L"})
    assert log["date"] == "2026-09-10" and log["since"] == "2026-09-04" and log["days"] == 7
    seen = [(r["date"], r["time"], r["source"]) for r in log["rows"]]
    assert seen == [
        ("2026-09-10", "11:34", "shelf:rj"), ("2026-09-10", "11:10", "brine"),
        ("2026-09-10", "10:00", "cultures-bottle"), ("2026-09-10", "09:05", "brine"),
        ("2026-09-10", "09:00", "shelf:rj"), ("2026-09-10", "08:45", "shelf:phyto"),
        ("2026-09-10", "07:15", "channel:z1"), ("2026-09-10", "06:05", "culture:pods"),
        ("2026-09-09", "20:30", "shelf:rj"), ("2026-09-09", "19:00", "channel:z1"),
        ("2026-09-09", "10:00", "cultures-bottle"), ("2026-09-09", "08:45", "shelf:phyto"),
        ("2026-09-08", "16:00", "brine"),
    ], seen
    by = {(r["date"], r["time"], r["source"]): r for r in log["rows"]}
    rj = by[("2026-09-10", "11:34", "shelf:rj")]
    assert rj["how"] == "hand" and rj["slot"] == "11:00" and rj["productId"] == "rj" and rj["ml"] == 2.0
    assert rj["undoable"] is True and rj["undone"] is False and rj["at"] == stamp(0, 11, 34)
    assert rj["id"] == f"shelf:rj@{stamp(0, 11, 34)}"
    assert set(rj) == {"drip", "running", "targetMl", "pulses",   # the drip's day-row fields (phyto-drip §5.6)
                       "id", "at", "date", "time", "how", "source", "name", "productId", "ml", "from", "via",
                       "slot", "note", "undone", "undoneAt", "undoable"}
    undone = by[("2026-09-10", "09:00", "shelf:rj")]
    assert undone["undone"] is True and undone["undoneAt"] == stamp(0, 9, 4) and undone["undoable"] is False
    feed = by[("2026-09-10", "11:10", "brine")]
    assert feed["from"] == "container" and feed["slot"] == "11:00" and feed["ml"] == 250.0 and feed["undoable"] is True
    assert by[("2026-09-10", "09:05", "brine")]["from"] == "bottle" and by[("2026-09-10", "09:05", "brine")]["undone"] is True
    pumped = by[("2026-09-10", "08:45", "shelf:phyto")]
    assert pumped["how"] == "pump" and pumped["via"] == "Phyto pump" and pumped["undoable"] is False
    timed = by[("2026-09-10", "07:15", "channel:z1")]
    assert timed["how"] == "pump" and timed["name"] == "Zoo pump" and timed["ml"] == 4.5 and timed["note"] == ""
    assert by[("2026-09-09", "19:00", "channel:z1")]["note"] == "manual dose"
    pods = by[("2026-09-10", "06:05", "culture:pods")]
    assert pods["name"] == "Pod tub harvest" and pods["ml"] is None and pods["note"] == "sieved harvest into the display; culture water discarded" and not pods["undoable"]
    assert by[("2026-09-10", "10:00", "cultures-bottle")]["undoable"] is True and by[("2026-09-10", "10:00", "cultures-bottle")]["slot"] == "10:00"
    assert by[("2026-09-09", "10:00", "cultures-bottle")]["undone"] is True
    # The window, not the day, decides undo: yesterday evening's dose is inside a day.
    assert by[("2026-09-09", "20:30", "shelf:rj")]["undoable"] is True
    assert by[("2026-09-09", "08:45", "shelf:phyto")]["undoable"] is False
    assert by[("2026-09-08", "16:00", "brine")]["undoable"] is False
    assert log["perDay"] == [
        {"date": "2026-09-10", "feeds": 6, "hand": 4, "pump": 2, "undone": 2},
        {"date": "2026-09-09", "feeds": 3, "hand": 1, "pump": 2, "undone": 1},
        {"date": "2026-09-08", "feeds": 1, "hand": 1, "pump": 0, "undone": 0},
    ], log["perDay"]
    assert log["counts"] == {"feeds": 10, "hand": 6, "pump": 4, "undone": 3}
    assert log["unrecorded"] == ["Firmware pump"] and log["truncated"] is False
    assert log["text"] == ("10 feeds in the last 7 days — 6 by hand, 4 pumped · 3 taken back. Firmware pump: the "
                           "firmware runs its own clock, so each dose is logged only when the pump draws from a "
                           "bottle on the shelf."), log["text"]
    # Today only; two days; the cap; junk windows.
    today = nps.feed_log(now, products=products, channels=channels, cultures=cultures, brine_feeds=brine,
                         quiet_product_ids={"selcon"}, culture_bottle_species={"rotifer_L"}, days=1)
    assert len(today["rows"]) == 8 and today["since"] == "2026-09-10" and today["text"].startswith("6 feeds today — 4 by hand, 2 pumped · 2 taken back.")
    two = nps.feed_log(now, products=products, channels=channels, cultures=cultures, brine_feeds=brine,
                       quiet_product_ids={"selcon"}, culture_bottle_species={"rotifer_L"}, days=2)
    assert len(two["rows"]) == 12 and two["since"] == "2026-09-09"
    capped = nps.feed_log(now, products=products, channels=channels, cultures=cultures, brine_feeds=brine,
                          quiet_product_ids={"selcon"}, culture_bottle_species={"rotifer_L"}, limit=3)
    assert capped["truncated"] is True and [r["time"] for r in capped["rows"]] == ["11:34", "11:10", "10:00"]
    assert capped["counts"]["feeds"] == 3, "the counts follow the rows carried"
    assert nps.feed_log(now, products={}, channels={}, days="x")["days"] == 7
    assert nps.feed_log(now, products={}, channels={}, days=500)["days"] == nps.FEED_LOG_DAYS_MAX
    # Nothing at all: the honest zero-states.
    empty = nps.feed_log(now, products={}, channels={})
    assert empty["rows"] == [] and empty["perDay"] == [] and empty["text"] == "No feeds logged in the last 7 days."
    assert nps.feed_log(now, products={}, channels={}, days=1)["text"].startswith("No feeds logged today — every Fed tap")
    # A different zone buckets by ITS day: 23:30 UTC on the 9th is the 10th in Auckland.
    nz = timezone(timedelta(hours=12))
    row = nps.feed_log(datetime(2026, 9, 10, 12, 0, tzinfo=nz),
                       products={"rj": _product(name="Reef Juice", history=[{"at": stamp(1, 23, 30), "ml": 2, "kind": "dose"}])},
                       channels={}, days=1)["rows"]
    assert len(row) == 1 and row[0]["date"] == "2026-09-10" and row[0]["time"] == "11:30"


def test_ws_summary_carries_the_feed_log_and_a_timed_dose_stamps_its_volume():
    tz_now = datetime.now(timezone.utc)
    entry = _entry({"rj": _reef_juice(doseMl=3, doseFirstAt="23:59", history=[
                        {"at": _iso(tz_now - timedelta(minutes=30)), "ml": 3, "kind": "dose"},
                        {"at": _iso(tz_now - timedelta(days=3)), "ml": 3, "kind": "dose"}])},
                   channels={"zoo": {"name": "Zoo pump", "chemical": "food", "enabled": True,
                                     "driver": {"type": "ha_switch_timed"},
                                     "schedule": {"enabled": True, "mlPerDay": 4, "mode": "doses", "dosesPerDay": 2,
                                                  "windowStart": "00:00", "windowEnd": "00:00"}}})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"] = {"enabled": True, "reservoir": {"volumeMl": 1000, "remainingMl": 400, "mixedAt": _iso(tz_now)},
                              "handFeed": {"defaultDoseMl": 30, "feedsPerDay": 2},
                              "handFeeds": [{"at": _iso(tz_now - timedelta(hours=1)), "ml": 25, "from": "container"}]}
    # A dose OpenReef timed itself stamps its volume; a firmware "requested"
    # manual dose does not — the guard chain may still refuse it.
    channel = cfg["dosing"]["channels"]["zoo"]
    integration._dosing_record_event(channel, "dose", "HA-timed dose started: 4.5 ml", ml=4.5)
    integration._dosing_record_event(channel, "manual_dose", "2 ml manual dose requested")
    assert channel["events"][1]["ml"] == 4.5 and "ml" not in channel["events"][0]
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    assert not conn.errors, conn.errors
    log = conn.results[-1].payload["feedLog"]
    assert set(log) == {"date", "since", "days", "rows", "perDay", "counts", "truncated", "unrecorded", "text"}
    assert log["days"] == nps.FEED_LOG_DAYS_DEFAULT
    assert [r["source"] for r in log["rows"]] == ["channel:zoo", "shelf:rj", "brine", "shelf:rj"], log["rows"]
    assert log["rows"][0]["ml"] == 4.5 and log["rows"][0]["how"] == "pump"
    assert log["rows"][1]["undoable"] is True and log["rows"][3]["undoable"] is False
    assert log["counts"] == {"feeds": 4, "hand": 3, "pump": 1, "undone": 0} and log["unrecorded"] == []
    # The window rides the request.
    run(integration.websocket_nps_summary(hass, conn, {"id": 2, "log_days": 2}))
    log = conn.results[-1].payload["feedLog"]
    assert log["days"] == 2 and [r["source"] for r in log["rows"]] == ["channel:zoo", "shelf:rj", "brine"]
    # The strip is untouched by the log's existence.
    assert "channel:zoo:0" in [e["id"] for e in conn.results[-1].payload["timeline"]["events"]]


def test_feed_timeline_reads_the_jars_own_harvest_clock():
    """0.7.158 (doc §13.20): the Pod's tub on day 1 said "harvest · due now"
    on the strip while the Cultures card said "first harvest in ~27 d". The
    strip re-derived the clock; now it reads cultures.culture_state, so an
    establishing jar plans nothing, a crashed jar has no clock, and a
    producing jar is due on its day and not before."""
    from openreef import cultures as cultures_engine
    tz = timezone.utc
    now = datetime(2026, 9, 10, 12, 0, tzinfo=tz)

    def jar(started_days, last_harvest_days=None, crashed_days=None):
        state = {"startedAt": _iso(now - timedelta(days=started_days))}
        if last_harvest_days is not None:
            state["lastHarvestAt"] = _iso(now - timedelta(days=last_harvest_days))
        if crashed_days is not None:
            state["crashedAt"] = _iso(now - timedelta(days=crashed_days))
        return {"enabled": True, "jars": {"pods": {"name": "Pod's", "species": "tigriopus",
                                                    "state": state, "cadence": {}, "history": []}}}

    # Day 1 of generation 1: establishing — the card's clock says 27 days.
    establishing = jar(1)
    clock = cultures_engine.culture_state(establishing["jars"]["pods"], now)
    assert clock["status"] == "establishing" and clock["harvest"]["due"] is False and clock["harvest"]["hoursUntil"] == 27 * 24.0
    tl = _tl(now, cultures=establishing)
    assert not _by_id(tl, "culture:pods"), "an establishing jar plans no harvest on the strip"
    assert tl["counts"]["feeds"] == 0 and tl["next"] == [] and tl["text"].startswith("Nothing scheduled")
    # Establishment over (28 d), never harvested: the first harvest is due.
    first = _tl(now, cultures=jar(29))
    chips = _by_id(first, "culture:pods")
    assert len(chips) == 1 and chips[0]["status"] == "due" and chips[0]["at"] is None and chips[0]["name"] == "Pod's harvest"
    assert first["next"][0]["name"] == "Pod's harvest" and first["counts"]["feeds"] == 1
    # Producing, harvested three days ago on a ten-day interval: not today.
    assert not _by_id(_tl(now, cultures=jar(40, last_harvest_days=3)), "culture:pods")
    # Producing, eleven days since the last harvest: due.
    assert _by_id(_tl(now, cultures=jar(40, last_harvest_days=11)), "culture:pods")[0]["status"] == "due"
    # Crashed: no clock, no chip — whatever the stamps say.
    assert not _by_id(_tl(now, cultures=jar(40, last_harvest_days=11, crashed_days=2)), "culture:pods")
    # The real payload path: the summary normalises the jar and the strip agrees with the card.
    entry = _entry({})
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["cultures"] = {"enabled": True, "jars": {"pods": {"name": "Pod's", "species": "tigriopus",
                                                                  "volumeL": 3, "state": {"startedAt": _iso(datetime.now(timezone.utc) - timedelta(days=1))}}}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    assert not conn.errors, conn.errors
    events = conn.results[-1].payload["timeline"]["events"]
    assert not [e for e in events if e["source"].startswith("culture:")], events
    run(integration.websocket_cultures_summary(hass, conn, {"id": 2}))
    assert not conn.errors, conn.errors
    card = conn.results[-1].payload["jars"][0]["state"]
    assert card["status"] == "establishing" and card["harvest"]["due"] is False, card


def test_species_coverage_reads_each_mouth():
    # 0.7.162: every selected animal gets a card — the foods in words, the
    # window, the mouth in the keeper's own foods, the rhythm — and a verdict
    # naming who on the shelf feeds it.
    hard = nps.species_card(nps._SPECIES_BY_ID["gorgonian_hard"])
    assert hard["foodWords"] == ["prepared zooplankton", "live zooplankton"] and hard["particle"] == "50–300 µm"
    assert hard["mouth"] == {
        "fits": ["rotifers", "oyster eggs"],
        "tooBig": ["baby brine", "adult copepods", "mysis-sized meaty food"],
        "tooFine": ["live phyto"],
        "note": "Rotifers and oyster eggs fit; baby brine, adult copepods and mysis-sized meaty food "
                "are too big; live phyto is too fine."}
    assert hard["rhythm"] == "2 feeds a day, by day"
    dendro = nps.species_card(nps._SPECIES_BY_ID["dendronephthya"])
    assert dendro["mouth"]["fits"] == ["live phyto"] and dendro["mouth"]["tooFine"] == []
    assert dendro["mouth"]["note"].startswith("Live phyto fits; rotifers, oyster eggs, baby brine")
    assert dendro["rhythm"] == "A standing food density — near-continuous, 12 small feeds a day at the least"
    assert nps.species_card(nps._SPECIES_BY_ID["tubastraea"])["rhythm"] == \
        "1 feed a day, after lights-out — trainable to open by day"
    assert nps.species_card(nps._SPECIES_BY_ID["rhizotrochus"])["rhythm"].startswith("Target-fed by hand")
    # The blueberry's own note names oyster eggs: prepared zooplankton fits now.
    assert "oyster eggs" in nps.species_card(nps._SPECIES_BY_ID["blueberry"])["mouth"]["fits"]
    # The report: who feeds whom, the pump that doses it, the culture's feed
    # that would have matched but never reaches the tank, the hand-fed one.
    products = {
        "rj": _product(name="Reef Juice", particleUmMin=1, particleUmMax=20),
        "rfc": _product(name="Rotifer Feed Concentrate", particleUmMin=1, particleUmMax=12),
        "bb": _product(name="Live baby brine", category="zooLive", particleUmMin=400, particleUmMax=500),
    }
    channels = {"c1": {"name": "Brine pump", "chemical": "livefood", "reservoir": {"productId": "bb"}},
                "c2": {"name": "Cone drip", "chemical": "food", "reservoir": {"productId": "rfc"}}}
    plan = nps.compile_feed_plan(["gorgonian_easy", "dendronephthya", "rhizotrochus", "gorgonian_hard"],
                                 products, channels, quiet_product_ids={"rfc"})
    by_id = {e["id"]: e for e in plan["species"]}
    easy = by_id["gorgonian_easy"]
    assert easy["status"] == "covered" and easy["fedBy"] == [{"id": "bb", "name": "Live baby brine", "live": False}]
    assert easy["pumps"] == ["Brine pump"] and easy["verdict"] == "Fed by Live baby brine, dosed by Brine pump."
    dendro = by_id["dendronephthya"]
    assert dendro["status"] == "covered" and [f["name"] for f in dendro["fedBy"]] == ["Reef Juice"]
    assert dendro["cultureFeeds"] == ["Rotifer Feed Concentrate"]
    assert dendro["verdict"] == "Fed by Reef Juice. Rotifer Feed Concentrate is a culture's feed, so not counted."
    assert by_id["rhizotrochus"]["status"] == "hand"
    assert by_id["rhizotrochus"]["verdict"] == "Target-fed by hand — the shelf is not asked to cover it."
    hard = by_id["gorgonian_hard"]
    assert hard["status"] == "gap" and hard["fedBy"] == [] and hard["coming"] is None
    assert hard["needs"] == "prepared zooplankton or live zooplankton at 50–300 µm"
    assert hard["verdict"] == "Nothing on the shelf feeds it — needs prepared zooplankton or live zooplankton at 50–300 µm."
    assert plan["counts"] == {"covered": 2, "soon": 0, "gap": 1, "hand": 1}
    # The one-line forms are untouched; the cone's pump raises no warning and drives no suggestion.
    assert plan["gaps"] == ["Gorgonians — Euplexaura, Guaiagorgia: nothing on the shelf feeds it "
                            "(needs zooPrepared or zooLive, 50–300 µm)."]
    assert plan["soon"] == [] and [s["channelId"] for s in plan["suggestions"]] == ["c1"]
    assert not [w for w in plan["warnings"] if "Cone drip" in w], plan["warnings"]
    # Nothing quiet: the concentrate counts like any phyto bottle.
    plan = nps.compile_feed_plan(["dendronephthya"], products, {})
    assert plan["species"][0]["verdict"] == "Fed by Reef Juice and Rotifer Feed Concentrate."
    assert plan["species"][0]["cultureFeeds"] == []
    # Food on its way is the soon row, with the source named.
    pending = [{"name": "live rotifers from the cone", "category": "zooLive", "particleUmMin": 90,
                "particleUmMax": 360, "note": "Cone A's first harvest in ~4.0 d"}]
    plan = nps.compile_feed_plan(["gorgonian_hard"], {}, {}, pending=pending)
    row = plan["species"][0]
    assert row["status"] == "soon"
    assert row["coming"] == {"name": "live rotifers from the cone", "note": "Cone A's first harvest in ~4.0 d"}
    assert row["verdict"] == ("Nothing on the shelf feeds it yet — live rotifers from the cone will "
                              "(Cone A's first harvest in ~4.0 d).")
    assert plan["counts"]["soon"] == 1 and len(plan["soon"]) == 1


def test_ws_summary_species_report_sets_the_cones_feed_aside():
    # 0.7.162: the jar's linked phyto is the cone's, not the display's — the
    # summary's report says so instead of calling the Dendronephthya fed, and
    # the library rides the summary as cards.
    now = datetime.now(timezone.utc)
    entry = _v2_entry()
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["species"] = ["dendronephthya"]
    cfg["consumables"]["products"]["rfc"] = _product(name="Rotifer Feed Concentrate", particleUmMin=1, particleUmMax=12)
    cfg["nps"]["cultures"] = {"enabled": True, "jars": {"c1": {
        "name": "Cone A", "species": "rotifer_L", "volumeL": 2.5, "salinityPpt": 27,
        "feed": {"productId": "rfc", "doseMl": 5}, "cadence": {}, "history": [],
        "state": {"startedAt": _iso(now - timedelta(days=2)), "lastRestartAt": _iso(now - timedelta(days=2))}}}}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    assert not conn.errors, conn.errors
    payload = conn.results[-1].payload
    row = payload["speciesPlan"]["species"][0]
    assert row["id"] == "dendronephthya" and row["status"] == "gap", row
    assert row["cultureFeeds"] == ["Rotifer Feed Concentrate"] and row["fedBy"] == []
    assert row["verdict"] == ("Nothing on the shelf feeds it — needs live phyto at 1–20 µm. "
                              "Rotifer Feed Concentrate is a culture's feed, so not counted.")
    assert payload["speciesPlan"]["counts"] == {"covered": 0, "soon": 0, "gap": 1, "hand": 0}
    lib = {s["id"]: s for s in payload["speciesLibrary"]}
    assert lib["dendronephthya"]["particle"] == "1–20 µm" and lib["dendronephthya"]["foodWords"] == ["live phyto"]
    assert lib["gorgonian_hard"]["mouth"]["fits"] == ["rotifers", "oyster eggs"]
    # A tank phyto on the shelf: fed by that one alone, the cone's still set aside.
    cfg["consumables"]["products"]["rj"] = _product(name="Reef Juice", particleUmMin=1, particleUmMax=20,
                                                   openedAt=_iso(now - timedelta(days=1)))
    run(integration.websocket_nps_summary(hass, conn, {"id": 2}))
    row = conn.results[-1].payload["speciesPlan"]["species"][0]
    assert row["status"] == "covered" and [f["name"] for f in row["fedBy"]] == ["Reef Juice"]
    assert row["verdict"] == "Fed by Reef Juice. Rotifer Feed Concentrate is a culture's feed, so not counted."



def _join_entry(mixed_hours_ago=10, dose_delay_h=0):
    # Reece's screen (2026-09-11): the container loaded and enriched, and
    # Hatchery 2 ripe — one container, two cones, a 12 h soak.
    entry = _enrich_entry(dose_delay_h=dose_delay_h, remaining=300,
                          mixed_hours_ago=mixed_hours_ago)
    cfg = entry.options[CONF_SETTINGS]
    cfg["nps"]["hatchery"]["vessels"]["v2"]["state"] = {
        "hatchStartedAt": (datetime.now(timezone.utc) - timedelta(hours=23)).isoformat(),
        "eggType": "standard", "hatchHours": 24,
    }
    return entry


def _shift_soak(entry, hours):
    # Time passes on a running soak: every stamp that anchors it ages by
    # `hours` — the container's load stamp included, so Soak done still finds
    # its batch — and every journal row ages with it.
    hatchery = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    state = hatchery["enrichment"]["state"]
    for key in ("startedAt", "firstDoseAt", "batchLoadedAt"):
        if state.get(key):
            state[key] = (datetime.fromisoformat(state[key]) - timedelta(hours=hours)).isoformat()
    hatchery["reservoir"]["mixedAt"] = state["batchLoadedAt"]
    for row in hatchery.get("history") or []:
        if row.get("harvestedAt"):
            row["harvestedAt"] = (datetime.fromisoformat(row["harvestedAt"])
                                  - timedelta(hours=hours)).isoformat()


def test_ws_harvest_joins_a_running_soak_while_enough_of_it_remains():
    # Reece (2026-09-11): Hatchery 2 at 96 %, the container 0.6 h into a
    # 12 h soak, "Harvest now" refused out of sight. Two cones ~12 h apart
    # and a 12 h soak collide EVERY cycle, so a ripe harvest JOINS the soak:
    # the newest nauplii get what remains of it, the older portion keeps its
    # stamps, and Soak done still finds its batch.
    entry = _join_entry()
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_enrich(hass, conn, {"id": 1}))  # dose in, 12 h soak
    _shift_soak(entry, 4)                                               # 4 h in, 8 h left
    saved = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    soak_before = dict(saved["enrichment"]["state"])
    load_before = saved["reservoir"]["mixedAt"]
    run(integration.websocket_nps_summary(hass, conn, {"id": 2}))
    join = conn.results[-1].payload["hatchery"]["enrichment"]["join"]
    assert join["active"] is True and join["ok"] is True and join["holding"] is False, join
    assert abs(join["hoursLeft"] - 8.0) < 0.05 and join["minHours"] == 6.0, join
    run(integration.websocket_nps_hatch_cancel(
        hass, conn, {"id": 3, "harvested": True, "vessel_id": "v2"}))
    assert not conn.errors, conn.errors
    saved = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    assert saved["reservoir"]["remainingMl"] == 500, "the harvest tops the container to full"
    assert saved["reservoir"]["mixedAt"] == load_before, "the older portion keeps the load stamp"
    assert saved["enrichment"]["state"] == soak_before, "the soak's own stamps are untouched"
    assert not saved["vessels"]["v2"]["state"]["hatchStartedAt"], "the cone stands down"
    assert saved["history"][0]["vesselId"] == "v2" and not saved["history"][0].get("enriched")
    log = entry.options[CONF_SETTINGS]["activity"]
    assert any("Hatchery 2 — joined the running soak" in str(i.get("message", ""))
               and "~8 h of it" in str(i.get("message", "")) for i in log), \
        [i.get("message") for i in log][-3:]
    # Soak done still finds its batch, and the join row earns the hours IT
    # soaked (8), not the soak's full 12.
    _shift_soak(entry, 8.01)
    run(integration.websocket_nps_enrich_loaded(hass, conn, {"id": 4}))
    assert not conn.errors, conn.errors
    saved = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    assert saved["reservoir"]["lastLoadEnriched"] is True
    assert not saved["enrichment"]["state"]["startedAt"], "the soak stands down"
    row = saved["history"][0]
    assert row["vesselId"] == "v2" and row["enriched"] is True and row["enrichedHours"] == 8.0, row


def test_ws_harvest_waits_under_the_join_floor_and_joins_a_holding_soak():
    # Under the floor the harvest waits, out loud: nothing moves, the cone
    # keeps its clock, the refusal names the hours and the way out.
    entry = _join_entry()
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_enrich(hass, conn, {"id": 1}))
    _shift_soak(entry, 10)                                              # 2 h left
    run(integration.websocket_nps_summary(hass, conn, {"id": 2}))
    join = conn.results[-1].payload["hatchery"]["enrichment"]["join"]
    assert join["active"] is True and join["ok"] is False and abs(join["hoursLeft"] - 2.0) < 0.05, join
    run(integration.websocket_nps_hatch_cancel(
        hass, conn, {"id": 3, "harvested": True, "vessel_id": "v2"}))
    assert conn.errors and conn.errors[-1].code == "soaking", conn.errors
    assert "~2 h left" in conn.errors[-1].message and "6 h minimum" in conn.errors[-1].message
    assert "Soak done" in conn.errors[-1].message and "cancel the soak" in conn.errors[-1].message
    saved = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    assert saved["reservoir"]["remainingMl"] == 300, "a refused harvest moves nothing"
    assert saved["vessels"]["v2"]["state"]["hatchStartedAt"], "a refused harvest keeps the batch"
    # A finished soak nobody has acknowledged: the way out is Soak done.
    _shift_soak(entry, 2.5)
    run(integration.websocket_nps_hatch_cancel(
        hass, conn, {"id": 4, "harvested": True, "vessel_id": "v2"}))
    assert conn.errors[-1].code == "soaking" and "has finished" in conn.errors[-1].message
    # Holding for the molt (no dose in yet): the join gets the whole soak.
    entry = _join_entry(mixed_hours_ago=2, dose_delay_h=8)
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_enrich(hass, conn, {"id": 1}))
    run(integration.websocket_nps_summary(hass, conn, {"id": 2}))
    join = conn.results[-1].payload["hatchery"]["enrichment"]["join"]
    assert join == {"active": True, "ok": True, "hoursLeft": 12.0, "minHours": 6.0,
                    "holding": True}, join
    run(integration.websocket_nps_hatch_cancel(
        hass, conn, {"id": 3, "harvested": True, "vessel_id": "v2"}))
    assert not conn.errors, conn.errors
    saved = entry.options[CONF_SETTINGS]["nps"]["hatchery"]
    assert saved["reservoir"]["remainingMl"] == 500
    assert not saved["enrichment"]["state"]["firstDoseAt"], "the dose is still to come"
    log = entry.options[CONF_SETTINGS]["activity"]
    assert any("Hatchery 2 — joined the holding container" in str(i.get("message", ""))
               for i in log), [i.get("message") for i in log][-3:]
    # No soak: the verdict is idle and the plain row stands.
    entry = _join_entry()
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    join = conn.results[-1].payload["hatchery"]["enrichment"]["join"]
    assert join == {"active": False, "ok": True, "hoursLeft": None, "minHours": 6.0,
                    "holding": False}, join
    run(integration.websocket_nps_hatch_cancel(
        hass, conn, {"id": 2, "harvested": True, "vessel_id": "v2"}))
    log = entry.options[CONF_SETTINGS]["activity"]
    assert any("Hatchery 2 — container loaded" in str(i.get("message", "")) for i in log)
    # A soak whose batch has left the container is a soak to cancel, not join.
    entry = _join_entry()
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_enrich(hass, conn, {"id": 1}))
    entry.options[CONF_SETTINGS]["nps"]["hatchery"]["reservoir"]["remainingMl"] = 0
    run(integration.websocket_nps_hatch_cancel(
        hass, conn, {"id": 2, "harvested": True, "vessel_id": "v2"}))
    assert conn.errors and conn.errors[-1].code == "soaking"
    assert "no longer in the container" in conn.errors[-1].message


def test_ws_summary_vessels_carry_their_reminder_clocks():
    """0.7.195: each vessel's two reminders quote the hatchery's own clock so
    the panel reads it rather than re-deriving it."""
    now = datetime.now(timezone.utc)
    entry = _v2_entry()
    vessels = entry.options[CONF_SETTINGS]["nps"]["hatchery"]["vessels"]
    vessels["v1"]["state"] = {"hatchStartedAt": (now - timedelta(hours=10)).isoformat(), "hatchHours": 24}
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
    hatchery = conn.results[-1].payload["hatchery"]
    by_id = {v["id"]: v for v in hatchery["vessels"]}
    v1, v2 = by_id["v1"]["reminders"], by_id["v2"]["reminders"]
    assert v1["harvest"]["available"] and not v1["harvest"]["due"] and v1["harvest"]["hoursUntil"] == 14.0
    assert v1["start"]["reason"] == "running"
    assert v2["harvest"]["reason"] == "idle"
    # v2 is the cone the chain picks next; its start clock follows the plan's status.
    assert hatchery["nextStartVessel"] == "v2"
    assert v2["start"] == {} or v2["start"]["reason"] == hatchery["nextHatch"]["status"]



# --- The phyto drip (docs/phyto-drip-brainstorm.md): a standing density ----------

def _drip_channel(**over):
    ch = {
        "name": "Phyto drip", "chemical": "food", "enabled": True,
        "driver": {"type": "openreef_esphome_stepper", "entities": {}},
        "schedule": {"enabled": True, "mlPerDay": 5.8, "mode": "continuous",
                     "windowStart": "00:00", "windowEnd": "00:00",
                     "standing": {"enabled": True, "targetCellsPerMl": 10000, "turnoverPerDay": 22,
                                  "lineMl": 3, "skimmer": {"policy": "on"}, "uv": {"policy": "on"}}},
        "reservoir": {"productId": "rj", "productIsBottle": True, "shelfLifeDays": 1},
        "state": {}, "dailyLog": [], "events": [],
    }
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(ch.get(key), dict):
            ch[key].update(value)
        else:
            ch[key] = value
    return ch


def test_normalise_derives_the_drip_rate_from_a_counted_bottle():
    """52 L × 10,000 cells/mL × 22 a day ÷ 2e9 cells/ml = 5.72 ml/day, written
    over whatever the panel saved; an uncounted bottle leaves the keeper's
    number alone; the jar gets its day clock by default."""
    raw = {
        "tank": {"volumeLitres": 52},
        "consumables": {"products": {"rj": {"name": "Reef Flourish", "category": "phyto",
                                            "bottleMl": 250, "cellsPerMl": 2e9}}},
        "dosing": {"channels": {"drip": _drip_channel(schedule={"mlPerDay": 1})}},
    }
    config = integration._normalise_core_config(raw)
    channel = config["dosing"]["channels"]["drip"]
    assert channel["schedule"]["mlPerDay"] == 5.72
    assert channel["schedule"]["standing"]["targetCellsPerMl"] == 10000
    assert channel["reservoir"]["shelfLifeDays"] == 1 and channel["reservoir"]["refrigerated"] is False
    assert config["consumables"]["products"]["rj"]["cellsPerMl"] == 2e9
    # Idempotent: a second pass changes nothing.
    assert integration._normalise_core_config(config) == config
    raw["consumables"]["products"]["rj"]["cellsPerMl"] = 0
    config = integration._normalise_core_config(raw)
    assert config["dosing"]["channels"]["drip"]["schedule"]["mlPerDay"] == 1


def test_feed_timeline_drip_band_says_the_density_it_holds():
    now_local = datetime(2026, 9, 17, 12, 0, tzinfo=timezone.utc)
    products = {"rj": _product(name="Reef Flourish", cellsPerMl=2e9, particleUmMax=20)}
    tl = _tl(now_local, products=products, channels={"drip": _drip_channel()}, tank_l=52)
    band = _by_id(tl, "channel:drip:band")[0]
    assert band["kind"] == "band" and band["standing"] is True
    assert band["note"] == "Holding ~10,000 cells/mL · 0.1 ml every 25 min · 5.8 ml/day"
    plain = _tl(now_local, products=products,
                channels={"p": {**_drip_channel(), "schedule": {**_drip_channel()["schedule"], "standing": {"enabled": False}}}})
    assert _by_id(plain, "channel:p:band")[0]["standing"] is False


def test_feed_log_drip_is_one_running_day_row_and_a_stall():
    """Never a row per pulse (§8 Q8): today live from the sensor and still
    running, yesterday from the channel's rollup, the bottle's coalesced pump
    rows skipped, a held stall as its own row."""
    tz = timezone.utc
    now = datetime(2026, 9, 17, 12, 0, tzinfo=tz)
    products = {"rj": _product(name="Reef Flourish", history=[
        {"at": _iso(datetime(2026, 9, 17, 0, 25, tzinfo=tz)), "ml": 3.4, "kind": "pump", "drip": True},
        {"at": _iso(datetime(2026, 9, 16, 0, 25, tzinfo=tz)), "ml": 5.7, "kind": "pump", "drip": True},
    ])}
    channels = {"drip": _drip_channel(
        state={"lastSensorMl": 3.4, "missedSince": _iso(datetime(2026, 9, 17, 10, 10, tzinfo=tz)), "missedMl": 0.6},
        dailyLog=[{"date": "2026-09-16", "targetMl": 5.8, "deliveredMl": 5.7}])}
    log = nps.feed_log(now, products=products, channels=channels, days=7, live_dosed={"drip": 3.5})
    drip = [r for r in log["rows"] if r["drip"]]
    # Newest first: the stall stamped 10:10 sits above the day row it belongs to.
    assert [r["source"] for r in log["rows"] if r["how"] == "pump"] == [
        "channel:drip:stall", "channel:drip", "channel:drip"]
    stall, today, yesterday = drip
    assert today["running"] is True and today["ml"] == 3.5 and today["pulses"] == 35
    # The target is the REALISED rate — 57 pulses of 0.1 ml at 25 min is 5.7,
    # not the 5.8 typed — the same honesty the card's bar keeps.
    assert today["note"] == "3.5 of 5.7 ml so far · 35 pulses · running"
    assert today["date"] == "2026-09-17" and today["time"] == "00:00"
    assert stall["time"] == "10:10" and stall["ml"] is None and "0.6 ml short" in stall["note"]
    assert yesterday["date"] == "2026-09-16" and yesterday["ml"] == 5.7 and yesterday["note"] == "5.7 of 5.8 ml · 57 pulses"
    assert not [r for r in log["rows"] if r["source"] == "shelf:rj"]
    # Without a live reading the flushed sensor stands in.
    log2 = nps.feed_log(now, products=products, channels=channels, days=1)
    assert [r for r in log2["rows"] if r["running"]][0]["ml"] == 3.4


def test_compile_feed_plan_carnation_is_held_by_the_drip():
    products = {"rj": _product(name="Reef Flourish", cellsPerMl=2e9, particleUmMin=1, particleUmMax=20)}
    plan = nps.compile_feed_plan(["dendronephthya"], products, {"drip": _drip_channel()})
    dendro = plan["species"][0]
    assert dendro["status"] == "covered"
    assert dendro["standingPumps"] == [{"name": "Phyto drip", "held": "~10,000 cells/mL"}]
    assert dendro["verdict"] == "Standing density held by Phyto drip (~10,000 cells/mL)."
    assert plan["suggestions"][0]["standing"] is True and plan["suggestions"][0]["dosesPerDay"] == 0
    products["rj"]["cellsPerMl"] = 0
    plan = nps.compile_feed_plan(["dendronephthya"], products, {"drip": _drip_channel()})
    assert plan["species"][0]["verdict"] == "Standing density held by Phyto drip (set by tint)."


def test_standing_band_holds_the_skimmer_through_a_disabled_truce():
    """The drip's own off-band (§5.5): engaged from the dosing tick, filed in
    the truce's registry with the band flag, so a disabled truce does not
    restore it early — the band end is its stamp, and that restores it."""
    now_local = datetime.now().astimezone()
    start = (now_local - timedelta(hours=1)).strftime("%H:%M")
    end = (now_local + timedelta(hours=1)).strftime("%H:%M")
    cfg = {
        "nps": {"enabled": True,
                "truce": {"enabled": False, "uvOffMinutes": 120, "ozoneOffMinutes": 120,
                          "skimmerOffMinutes": 45, "state": {}}},
        "equipment": {"skim1": {"armed": True, "type": "skimmer", "switch_entity_id": "switch.skimmer"}},
        "dosing": {"channels": {"drip": _drip_channel(schedule={"standing": {
            "enabled": True, "targetCellsPerMl": 10000, "turnoverPerDay": 22, "lineMl": 3,
            "skimmer": {"policy": "band", "start": start, "end": end}, "uv": {"policy": "on"}}})}},
    }
    entry = FakeEntry(options={CONF_SETTINGS: cfg})
    hass = FakeHass(states={"switch.skimmer": "on"}, entries=[entry])
    run(integration._async_nps_standing_bands_tick(hass, entry))
    assert hass.states.get("switch.skimmer").state == "off"
    state = _truce_state(entry)
    assert state["skimmer"]["turnedOff"] == ["switch.skimmer"] and state["skimmer"]["band"] is True
    assert state["skimmer"]["restoreAt"]
    run(integration._async_nps_truce_tick(hass, entry))
    assert hass.states.get("switch.skimmer").state == "off"      # the truce is off; the band holds
    state["skimmer"]["restoreAt"] = _iso(datetime.now(timezone.utc) - timedelta(minutes=1))
    run(integration._async_nps_truce_tick(hass, entry))
    assert hass.states.get("switch.skimmer").state == "on"
    state = _truce_state(entry)
    assert state["skimmer"]["turnedOff"] == [] and state["skimmer"]["band"] is False
    assert state["skimmer"]["history"] and state["skimmer"]["history"][-1]["until"]


def _care_entry(channel_over=None, products=None):
    cfg = {
        "tank": {"volumeLitres": 52},
        "consumables": {"products": products or {"rj": {"name": "Reef Flourish", "category": "phyto",
                                                         "bottleMl": 250, "cellsPerMl": 2e9,
                                                         "openedAt": _iso(datetime.now(timezone.utc) - timedelta(days=2)),
                                                         "shelfLifeDaysOpened": 90}}},
        "dosing": {"channels": {"drip": _drip_channel(**(channel_over or {}))}},
    }
    return FakeEntry(options={CONF_SETTINGS: integration._normalise_core_config(cfg)})


def test_standing_care_tick_runs_the_stirrer_plug_on_its_cadence():
    """Stage B: the plug turns on when the cadence has run (first tick with no
    stamp), the burst end is stamped, and the tick past it turns the plug off,
    stamps lastStirredAt and files the event. The pump is never touched."""
    entry = _care_entry({"schedule": {"standing": {
        "enabled": True, "targetCellsPerMl": 10000, "turnoverPerDay": 22, "lineMl": 3,
        "stir": {"switchEntity": "switch.stirrer", "everyHours": 8, "burstMinutes": 2}}}})
    hass = FakeHass(states={"switch.stirrer": "off"}, entries=[entry])
    run(integration._async_dosing_standing_care_tick(hass, entry))
    assert hass.states.get("switch.stirrer").state == "on"
    state = integration._config_from_entry(entry)["dosing"]["channels"]["drip"]["state"]
    assert state["stirUntil"] and not state["lastStirredAt"]
    run(integration._async_dosing_standing_care_tick(hass, entry))   # mid-burst: nothing changes
    assert hass.states.get("switch.stirrer").state == "on"
    cfg = integration._config_from_entry(entry)
    cfg["dosing"]["channels"]["drip"]["state"]["stirUntil"] = _iso(datetime.now(timezone.utc) - timedelta(seconds=5))
    entry.options = {CONF_SETTINGS: cfg}
    run(integration._async_dosing_standing_care_tick(hass, entry))
    assert hass.states.get("switch.stirrer").state == "off"
    channel = integration._config_from_entry(entry)["dosing"]["channels"]["drip"]
    assert channel["state"]["stirUntil"] == "" and channel["state"]["lastStirredAt"]
    assert channel["events"][0]["detail"] == "Stirred — 2 min on the plug"
    run(integration._async_dosing_standing_care_tick(hass, entry))   # freshly stirred: stays off
    assert hass.states.get("switch.stirrer").state == "off"
    switch_calls = [(c.service) for c in hass.services.calls if c.domain == "switch"]
    assert switch_calls == ["turn_on", "turn_off"], "the care tick touches only the plug, once each way"


def test_standing_care_tick_fridge_warm_files_once_and_pushes():
    """A refrigerated jar's sensor over its ceiling: one event + one activity
    line on the way up, one push a shift, cleared when it cools."""
    entry = _care_entry({"reservoir": {"refrigerated": True, "productId": "rj", "productIsBottle": True},
                         "schedule": {"standing": {
                             "enabled": True, "targetCellsPerMl": 10000, "turnoverPerDay": 22, "lineMl": 3,
                             "fridge": {"tempEntity": "sensor.fridge", "maxC": 8}}}})
    hass = FakeHass(states={"sensor.fridge": "11.4"}, entries=[entry])
    hass.states.set("sensor.fridge", "11.4", {"unit_of_measurement": "°C"})
    run(integration._async_dosing_standing_care_tick(hass, entry))
    run(integration._async_dosing_standing_care_tick(hass, entry))
    channel = integration._config_from_entry(entry)["dosing"]["channels"]["drip"]
    assert channel["state"]["fridgeWarm"] is True
    assert [e["detail"] for e in channel["events"]] == ["Phyto fridge warm — 11.4 °C, above 8 °C"]
    notes = [c for c in hass.services.calls if c.domain == "persistent_notification" and c.service == "create"
             and c.data.get("notification_id") == "openreef_dosing_fridge_drip"]
    assert len(notes) == 1 and notes[0].data["title"].endswith("Phyto fridge warm"), "one push a shift"
    hass.states.set("sensor.fridge", "4.2", {"unit_of_measurement": "°C"})
    run(integration._async_dosing_standing_care_tick(hass, entry))
    channel = integration._config_from_entry(entry)["dosing"]["channels"]["drip"]
    assert channel["state"]["fridgeWarm"] is False and channel["events"][0]["detail"] == "Phyto fridge back to 4.2 °C"
    # The summary block reads the same sensor.
    now_local = datetime.now().astimezone()
    block = integration._dosing_standing_payload(hass, integration._config_from_entry(entry), "drip", channel, now_local)
    assert block["fridge"]["status"] == "ok" and block["fridge"]["tempC"] == 4.2


def test_flush_chore_follows_the_drip_and_the_flushed_tap_marks_it_done():
    """The line-flush chore is synced from flushEveryDays (made, kept in
    step, disabled — never deleted — at 0), and the pump card's Flushed tap
    stamps the line and logs the chore's completion."""
    entry = _care_entry()
    cfg = integration._config_from_entry(entry)
    task = cfg["maintenance"]["tasks"]["drip_flush_drip"]
    assert task["enabled"] is True and task["cadenceDays"] == 7 and task["label"] == "Flush the phyto line — Phyto drip"
    assert integration._maintenance_task_source("drip_flush_drip") == "dosing"
    cfg["dosing"]["channels"]["drip"]["schedule"]["standing"]["flushEveryDays"] = 14
    cfg = integration._normalise_core_config(cfg)
    assert cfg["maintenance"]["tasks"]["drip_flush_drip"]["cadenceDays"] == 14
    cfg["dosing"]["channels"]["drip"]["schedule"]["standing"]["flushEveryDays"] = 0
    cfg = integration._normalise_core_config(cfg)
    assert cfg["maintenance"]["tasks"]["drip_flush_drip"]["enabled"] is False
    hass = FakeHass(entries=[entry])
    conn = FakeConnection()
    run(integration.websocket_dosing_mark_standing(hass, conn, {"id": 1, "channel_id": "drip", "what": "flushed"}))
    assert not conn.errors
    saved = integration._config_from_entry(entry)
    channel = saved["dosing"]["channels"]["drip"]
    assert channel["state"]["lastFlushedAt"] and channel["events"][0]["detail"] == "Line flushed"
    done = saved["maintenance"]["completions"]["drip_flush_drip"]
    assert len(done) == 1 and done[0]["source"] == "dosing"
    run(integration.websocket_dosing_mark_standing(hass, conn, {"id": 2, "channel_id": "drip", "what": "stirred"}))
    channel = integration._config_from_entry(entry)["dosing"]["channels"]["drip"]
    assert channel["state"]["lastStirredAt"] and channel["events"][0]["detail"] == "Stirred by hand"
    conn2 = FakeConnection()
    cfg = integration._config_from_entry(entry)
    cfg["dosing"]["channels"]["kalk"] = {**_drip_channel(), "schedule": {**_drip_channel()["schedule"], "standing": {"enabled": False}}}
    entry.options = {CONF_SETTINGS: cfg}
    run(integration.websocket_dosing_mark_standing(hass, conn2, {"id": 3, "channel_id": "kalk", "what": "stirred"}))
    assert conn2.error_codes == ["not_standing"]


def test_unstirred_jar_degrades_the_freshness_verdict_at_the_choke_point():
    """Four days unstirred: fresh reads aging with the note, at the one
    freshness function every surface reads — advisory, the guards see aging,
    not stale."""
    now = datetime.now(timezone.utc)
    entry = _care_entry({"reservoir": {"mixedAt": _iso(now - timedelta(hours=2)), "productId": "rj", "productIsBottle": True},
                         "state": {"lastStirredAt": _iso(now - timedelta(hours=100))}})
    cfg = integration._config_from_entry(entry)
    channel = cfg["dosing"]["channels"]["drip"]
    fresh = integration._dosing_food_freshness(channel, now, cfg)
    assert fresh["status"] == "aging" and fresh["note"] == "unstirred for days"
    channel["state"]["lastStirredAt"] = _iso(now - timedelta(hours=3))
    assert integration._dosing_food_freshness(channel, now, cfg)["status"] == "fresh"


def test_the_home_presets_say_they_are_hand_kept():
    """0.7.212: the presets under the rack's and the hatchery's own bylines are
    for bottles the keeper logs by hand — the rack and the hatchery put their
    real entries on the shelf themselves. Reece added the rotifer preset on
    10/09 (renamed "harvest vessel") and later read it as the rack's; the
    note now says the truth. The particle-window lookup still resolves the
    rotifer preset by its brand and name."""
    by_name = {item["name"]: item for item in nps.PRODUCT_LIBRARY}
    for name in ("Live rotifers (fridge bottle)", "Live baby brine (rinsed, tank-salinity)"):
        note = by_name[name]["notes"]
        assert "not linked to the" in note and "by hand" in note and "only moves when you log it" in note, name
    assert "does not stock the shelf" in by_name["Live Tigriopus (from the tub)"]["notes"]
    lib = nps.live_library("rotifers")
    assert lib["name"] == "Live rotifers (fridge bottle)" and lib["particleUmMin"] == 90 and lib["particleUmMax"] == 360
    assert nps.live_library("brine")["particleUmMin"] == 400 and nps.live_library("brine")["particleUmMax"] == 500


def test_a_cone_feeding_the_tank_is_a_source_that_never_reads_expired():
    """A producing cone has no shelf clock. Read as "expired" it was a critical
    row on the Attention list for a culture with nothing wrong."""
    cone = nps.live_cone_product("c1", "Cone A", {"due": False, "hoursUntil": 9}, 300, "", [])
    state = nps.consumable_state(cone, NOW)
    assert state["expiry"]["status"] == "fresh", state["expiry"]
    assert state["expiry"]["hoursLeft"] is None and state["empty"] is False and state["low"] is False
    # A bottle whose clock is unknown is still treated as gone.
    unknown = nps.live_brine_product("bottle", 100, 100, "", {"status": "unknown"}, [])
    assert nps.consumable_state(unknown, NOW)["expiry"]["status"] == "expired"


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"  ok  {name}")
            except Exception as err:  # noqa: BLE001 - report every failure kind
                failures += 1
                print(f"FAIL  {name}: {type(err).__name__}: {err}")
    raise SystemExit(1 if failures else 0)
