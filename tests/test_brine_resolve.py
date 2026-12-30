"""Old brine: fed, grown on or thrown away. Run: python3 tests/test_brine_resolve.py."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest

import test_nps as fixtures
from _fake_ha import FakeConnection, FakeHass, run

integration, nps = fixtures.integration, fixtures.nps
SETTINGS = fixtures.CONF_SETTINGS


def stamp(hours_ago, now):
    return (now - timedelta(hours=hours_ago)).isoformat()


def entry_with(container_age=None, bottle_age=None, ml=300, **reservoir):
    now = datetime.now(timezone.utc)
    entry = fixtures._v2_entry(reservoir={
        "volumeMl": 750, **({"remainingMl": ml, "mixedAt": stamp(container_age, now)}
                            if container_age is not None else {}), **reservoir})
    if bottle_age is not None:
        entry.options[SETTINGS]["nps"]["hatchery"]["fridgeBottle"] = {
            "remainingMl": ml, "mixedAt": stamp(bottle_age, now),
            "refrigeratedAt": stamp(bottle_age, now)}
    return entry, now


def resolve(entry, **msg):
    hass, conn = FakeHass(entries=[entry]), FakeConnection()
    run(integration.websocket_nps_brine_resolve(hass, conn, {"id": 1, **msg}))
    return conn


def hatchery(entry):
    return entry.options[SETTINGS]["nps"]["hatchery"]


def pump_channel(config, mixed_at, ml=300):
    channel = {"chemical": "livefood", "enabled": True,
               "schedule": {"enabled": True, "mlPerDay": 100},
               "calibration": {"stepsPerMl": 100},
               "reservoir": {"volumeMl": 750, "remainingMl": ml,
                             "mixedAt": mixed_at, "shelfLifeDays": 1}}
    config["dosing"] = {"channels": {"brine": channel}}
    config["nps"].setdefault("feedExchange", {})["channelId"] = "brine"
    return channel


class ResolvePlan(unittest.TestCase):
    def test_an_old_batch_must_be_accounted_for_in_full(self):
        plan = nps.brine_resolve_plan(300, True, fed_ml=100, colony_ml=50, discard_ml=150)
        self.assertTrue(plan["ok"])
        self.assertEqual((plan["fedMl"], plan["colonyMl"], plan["discardMl"], plan["leftMl"]),
                         (100, 50, 150, 0))
        for amounts in ({"fed_ml": 100}, {"fed_ml": 200, "discard_ml": 200}, {}):
            self.assertEqual(nps.brine_resolve_plan(300, True, **amounts)["code"], "amounts_mismatch")

    def test_a_fresh_batch_keeps_what_is_not_moved(self):
        plan = nps.brine_resolve_plan(300, False, colony_ml=40)
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["leftMl"], 260)
        self.assertEqual(nps.brine_resolve_plan(300, False, colony_ml=301)["code"], "amounts_mismatch")
        self.assertEqual(nps.brine_resolve_plan(300, False)["code"], "nothing_to_log")

    def test_junk_amounts_are_refused(self):
        for bad in (-1, float("nan"), float("inf"), True, "lots"):
            self.assertEqual(nps.brine_resolve_plan(300, True, fed_ml=bad, discard_ml=300)["code"],
                             "invalid_amount", bad)
        self.assertEqual(nps.brine_resolve_plan(0, True, discard_ml=0)["code"], "no_brine")

    def test_a_trace_of_old_brine_can_only_be_thrown_away(self):
        # A timed pump leaves hundredths of a ml: too little to type, but it
        # still blocks the next load once it is past its window.
        plan = nps.brine_resolve_plan(0.01, True)
        self.assertTrue(plan["ok"])
        self.assertEqual((plan["fedMl"], plan["colonyMl"], plan["discardMl"], plan["leftMl"]), (0, 0, 0.01, 0))
        self.assertEqual(nps.brine_resolve_plan(0.01, True, fed_ml=1)["code"], "amounts_mismatch")
        self.assertEqual(nps.brine_resolve_plan(0.01, False)["code"], "no_brine")


class ResolveContainer(unittest.TestCase):
    def test_old_brine_fed_by_hand_is_logged_as_a_feed_past_its_best(self):
        entry, now = entry_with(container_age=30)
        conn = resolve(entry, source="container", fed_ml=300)
        self.assertFalse(conn.errors)
        res = hatchery(entry)["reservoir"]
        self.assertEqual((res["remainingMl"], res["mixedAt"]), (0, ""))
        feed = hatchery(entry)["handFeeds"][0]
        self.assertEqual((feed["ml"], feed["from"], feed["pastBest"]), (300, "container", True))
        config = entry.options[SETTINGS]
        log = nps.feed_log(now.astimezone(), products={}, channels={},
                           brine_feeds=hatchery(entry)["handFeeds"])
        row = log["rows"][0]
        self.assertEqual((row["source"], row["ml"], row["pastBest"]), ("brine", 300, True))
        self.assertEqual(log["counts"]["hand"], 1)
        kept = integration._feeding_normalise({"rows": [{**row, "id": "f1"}]})["rows"][0]
        self.assertIs(kept["pastBest"], True, "the feeding history keeps the past-its-best mark")
        self.assertTrue(any("300 ml fed to the tank past its best" in row["message"]
                            for row in config["activity"]))

    def test_one_batch_can_be_split_between_the_tank_and_the_bin(self):
        entry, _now = entry_with(container_age=30)
        conn = resolve(entry, source="container", fed_ml=120, discard_ml=180)
        self.assertFalse(conn.errors)
        self.assertEqual(hatchery(entry)["reservoir"]["remainingMl"], 0)
        self.assertEqual(hatchery(entry)["handFeeds"][0]["ml"], 120)
        self.assertEqual(len(hatchery(entry)["handFeeds"]), 1)

    def test_thrown_away_matches_discard(self):
        via_resolve, _ = entry_with(container_age=30)
        via_discard = deepcopy(via_resolve)
        self.assertFalse(resolve(via_resolve, source="container", discard_ml=300).errors)
        run(integration.websocket_nps_reservoir_discard(
            FakeHass(entries=[via_discard]), FakeConnection(), {"id": 1}))
        for key in ("reservoir", "fridgeBottle", "enrichment", "handFeeds"):
            self.assertEqual(hatchery(via_resolve)[key], hatchery(via_discard)[key], key)

    def test_amounts_that_do_not_add_up_change_nothing(self):
        entry, _now = entry_with(container_age=30)
        before = deepcopy(entry.options[SETTINGS])
        for amounts in ({"fed_ml": 100}, {"fed_ml": 250, "discard_ml": 100}, {"discard_ml": 0}):
            conn = resolve(entry, source="container", **amounts)
            self.assertEqual(conn.errors[-1].code, "amounts_mismatch", amounts)
            self.assertEqual(entry.options[SETTINGS], before)

    def test_grown_on_needs_a_colony_vessel(self):
        entry, _now = entry_with(container_age=30)
        before = deepcopy(entry.options[SETTINGS])
        conn = resolve(entry, source="container", colony_ml=100, discard_ml=200)
        self.assertEqual(conn.errors[-1].code, "no_colony")
        self.assertIn("Culture settings", conn.errors[-1].message)
        self.assertEqual(entry.options[SETTINGS], before)

    def test_a_fresh_load_is_allowed_once_the_old_batch_is_accounted_for(self):
        entry, now = entry_with(container_age=30)
        config = entry.options[SETTINGS]
        integration._nps_hatchery_v2(config)
        self.assertEqual(integration._nps_container_load(config, config["nps"]["hatchery"], now,
                                                         enriched=False)[0], "stale_brine")
        self.assertFalse(resolve(entry, source="container", fed_ml=300).errors)
        config = entry.options[SETTINGS]
        self.assertIsNone(integration._nps_container_load(config, config["nps"]["hatchery"], now,
                                                          enriched=False))

    def test_a_refusal_for_old_brine_points_at_the_step_that_clears_it(self):
        entry, now = entry_with(container_age=30, bottle_age=60)
        config = entry.options[SETTINGS]
        integration._nps_hatchery_v2(config)
        said = [integration._nps_container_load(config, config["nps"]["hatchery"], now, enriched=False)[1]]
        for action in ("fill", "return"):
            conn = FakeConnection()
            run(integration.websocket_nps_fridge_bottle(FakeHass(entries=[entry]), conn, {"id": 1, "action": action}))
            said.append(conn.errors[-1].message)
        for message in said:
            self.assertIn("log where it went", message)

    def test_a_trace_left_by_the_pump_can_be_cleared_so_the_next_hatch_loads(self):
        for source in ("container", "bottle"):
            entry, now = entry_with(container_age=30, bottle_age=60, ml=0.01)
            self.assertFalse(resolve(entry, source=source).errors, source)
            vessel = hatchery(entry)["reservoir" if source == "container" else "fridgeBottle"]
            self.assertEqual((vessel["remainingMl"], vessel["mixedAt"]), (0, ""), source)
            self.assertEqual(hatchery(entry)["handFeeds"], [])
        self.assertFalse(resolve(entry, source="container").errors)
        config = entry.options[SETTINGS]
        self.assertIsNone(integration._nps_container_load(config, integration._nps_hatchery_v2(config), now,
                                                          enriched=False))
        self.assertIn("Old brine discarded", " ".join(row["message"] for row in config["activity"]))

    def test_an_empty_container_has_nothing_to_log(self):
        entry, _now = entry_with()
        self.assertEqual(resolve(entry, source="container", discard_ml=10).errors[-1].code, "no_brine")


class ResolveBottle(unittest.TestCase):
    def test_the_fridge_bottle_takes_the_same_three_answers(self):
        entry, _now = entry_with(bottle_age=60)
        conn = resolve(entry, source="bottle", fed_ml=200, discard_ml=100)
        self.assertFalse(conn.errors)
        bottle = hatchery(entry)["fridgeBottle"]
        self.assertEqual((bottle["remainingMl"], bottle["mixedAt"], bottle["refrigeratedAt"]), (0, "", ""))
        feed = hatchery(entry)["handFeeds"][0]
        self.assertEqual((feed["ml"], feed["from"], feed["pastBest"]), (200, "bottle", True))

    def test_the_bottle_and_the_container_are_separate_ledgers(self):
        entry, now = entry_with(container_age=2, bottle_age=60)
        loaded = hatchery(entry)["reservoir"]["mixedAt"]
        self.assertFalse(resolve(entry, source="bottle", discard_ml=300).errors)
        res = hatchery(entry)["reservoir"]
        self.assertEqual((res["remainingMl"], res["mixedAt"]), (300, loaded))


class PumpGuard(unittest.TestCase):
    def test_nothing_refreshes_an_old_batch(self):
        entry, now = entry_with(container_age=30)
        config = entry.options[SETTINGS]
        channel = pump_channel(config, stamp(30, now))
        self.assertEqual(integration._dosing_food_freshness(channel, now, config)["status"], "stale")
        self.assertEqual(resolve(entry, source="container", fed_ml=100).errors[-1].code, "amounts_mismatch")
        config = entry.options[SETTINGS]
        channel = config["dosing"]["channels"]["brine"]
        self.assertEqual(channel["reservoir"]["mixedAt"], stamp(30, now))
        self.assertEqual(integration._dosing_food_freshness(channel, now, config)["status"], "stale")
        self.assertFalse(integration._dosing_desired_switches(channel, now, config)["enabledSwitch"])

    def test_resolving_the_pump_container_empties_it_and_never_restamps_it(self):
        entry, now = entry_with(container_age=30)
        pump_channel(entry.options[SETTINGS], stamp(30, now))
        self.assertFalse(resolve(entry, source="container", fed_ml=100, discard_ml=200).errors)
        config = entry.options[SETTINGS]
        channel = config["dosing"]["channels"]["brine"]
        self.assertEqual((channel["reservoir"]["remainingMl"], channel["reservoir"]["mixedAt"]), (0, ""))
        self.assertNotEqual(integration._dosing_food_freshness(channel, now, config)["status"], "fresh")
        self.assertFalse(nps.brine_feed_sources(integration._nps_feed_hatchery(config), now)["container"]["available"])

    def test_a_fresh_batch_keeps_its_own_clock_when_part_is_thrown_away(self):
        entry, now = entry_with(container_age=5)
        loaded = hatchery(entry)["reservoir"]["mixedAt"]
        self.assertFalse(resolve(entry, source="container", discard_ml=100).errors)
        res = hatchery(entry)["reservoir"]
        self.assertEqual((res["remainingMl"], res["mixedAt"]), (200, loaded))
        feed = resolve(entry, source="container", fed_ml=50)
        self.assertFalse(feed.errors)
        self.assertNotIn("pastBest", hatchery(entry)["handFeeds"][0])


class StaleSaveAndUndo(unittest.TestCase):
    def test_a_stale_panel_cannot_undo_the_log(self):
        entry, _now = entry_with(container_age=30)
        stale_panel = deepcopy(entry.options[SETTINGS])
        self.assertFalse(resolve(entry, source="container", fed_ml=300).errors)
        hass, conn = FakeHass(entries=[entry]), FakeConnection()
        run(integration.websocket_save_config(hass, conn, {"id": 2, "config": stale_panel}))
        self.assertFalse(conn.errors)
        res = hatchery(entry)["reservoir"]
        self.assertEqual((res["remainingMl"], res["mixedAt"]), (0, ""))
        self.assertTrue(hatchery(entry)["handFeeds"][0]["pastBest"])

    def test_taking_back_a_past_best_feed_never_puts_old_brine_back(self):
        entry, _now = entry_with(container_age=30)
        self.assertFalse(resolve(entry, source="container", fed_ml=300).errors)
        at = hatchery(entry)["handFeeds"][0]["at"]
        hass, conn = FakeHass(entries=[entry]), FakeConnection()
        run(integration.websocket_nps_hand_feed_undo(hass, conn, {"id": 2, "at": at}))
        self.assertFalse(conn.errors)
        self.assertTrue(hatchery(entry)["handFeeds"][0]["undoneAt"])
        self.assertEqual(hatchery(entry)["reservoir"]["remainingMl"], 0)

    def test_an_old_feed_taken_back_never_lands_in_another_batch(self):
        # The container's old batch is fed, then the fridge bottle (inside its
        # window, mixed before the feed) is poured back into the container.
        entry, now = entry_with(container_age=30)
        config = entry.options[SETTINGS]
        hatchery(entry)["fridgeBottle"] = {"remainingMl": 200, "mixedAt": stamp(20, now),
                                           "refrigeratedAt": stamp(19, now)}
        pump_channel(config, stamp(30, now))
        self.assertFalse(resolve(entry, source="container", fed_ml=300).errors)
        hass, conn = FakeHass(entries=[entry]), FakeConnection()
        run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 2, "action": "return"}))
        self.assertFalse(conn.errors)
        channel = entry.options[SETTINGS]["dosing"]["channels"]["brine"]
        self.assertEqual(channel["reservoir"]["remainingMl"], 200)
        at = hatchery(entry)["handFeeds"][0]["at"]
        conn = FakeConnection()
        run(integration.websocket_nps_hand_feed_undo(hass, conn, {"id": 3, "at": at}))
        self.assertFalse(conn.errors)
        channel = entry.options[SETTINGS]["dosing"]["channels"]["brine"]
        self.assertEqual(channel["reservoir"]["remainingMl"], 200, "old brine must not join the fresh batch")
        self.assertIn("not credited: that old batch is gone", entry.options[SETTINGS]["activity"][0]["message"])

    def test_the_feeding_page_cannot_put_an_old_feed_back_either(self):
        for action in ("undo", "edit"):
            entry, _now = entry_with(container_age=5, bottle_age=60)
            self.assertFalse(resolve(entry, source="bottle", fed_ml=300).errors)
            hass, conn = FakeHass(entries=[entry]), FakeConnection()
            run(integration.websocket_nps_fridge_bottle(hass, conn, {"id": 2, "action": "fill"}))
            self.assertFalse(conn.errors)
            before = hatchery(entry)["fridgeBottle"]["remainingMl"]
            at = hatchery(entry)["handFeeds"][0]["at"]
            conn = FakeConnection()
            if action == "undo":
                run(integration.websocket_feeding_undo(hass, conn, {"id": 3, "entry_id": "brine@" + at}))
            else:
                run(integration.websocket_feeding_edit(hass, conn, {"id": 3, "entry_id": "brine@" + at, "amount": 100}))
            self.assertEqual(hatchery(entry)["fridgeBottle"]["remainingMl"], before, action)

    def test_a_fresh_batch_fed_in_full_can_be_taken_back(self):
        for source, key in (("container", "reservoir"), ("bottle", "fridgeBottle")):
            entry, _now = entry_with(container_age=5, bottle_age=5)
            loaded = hatchery(entry)[key]["mixedAt"]
            self.assertFalse(resolve(entry, source=source, fed_ml=200, discard_ml=100).errors)
            self.assertEqual((hatchery(entry)[key]["remainingMl"], hatchery(entry)[key]["mixedAt"]), (0, loaded))
            at = hatchery(entry)["handFeeds"][0]["at"]
            hass, conn = FakeHass(entries=[entry]), FakeConnection()
            run(integration.websocket_nps_hand_feed_undo(hass, conn, {"id": 2, "at": at}))
            self.assertFalse(conn.errors)
            vessel = hatchery(entry)[key]
            self.assertEqual((vessel["remainingMl"], vessel["mixedAt"]), (200, loaded), source)

    def test_a_fresh_batch_thrown_away_in_full_clears_its_clock_as_discard_does(self):
        entry, _now = entry_with(container_age=5)
        self.assertFalse(resolve(entry, source="container", discard_ml=300).errors)
        self.assertEqual((hatchery(entry)["reservoir"]["remainingMl"], hatchery(entry)["reservoir"]["mixedAt"]), (0, ""))

    def test_the_summary_says_which_vessel_is_past_its_window(self):
        entry, _now = entry_with(container_age=30, bottle_age=2)
        hass, conn = FakeHass(entries=[entry]), FakeConnection()
        run(integration.websocket_nps_summary(hass, conn, {"id": 1}))
        resolve_view = conn.results[-1].payload["hatchery"]["resolve"]
        self.assertTrue(resolve_view["container"]["pastWindow"])
        self.assertFalse(resolve_view["bottle"]["pastWindow"])
        self.assertEqual(resolve_view["container"]["remainingMl"], 300)
        self.assertIsNone(resolve_view["colony"])


if __name__ == "__main__":
    unittest.main()
