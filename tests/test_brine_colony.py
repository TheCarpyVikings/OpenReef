"""The standing brine shrimp colony. Run: python3 tests/test_brine_colony.py."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest

import test_nps as fixtures
from _fake_ha import FakeConnection, FakeHass, FakeState, run

integration, nps = fixtures.integration, fixtures.nps
cultures = integration.cultures_engine
SETTINGS = fixtures.CONF_SETTINGS
NOW = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)


def ago(now=None, **delta):
    return ((now or datetime.now(timezone.utc)) - timedelta(**delta)).isoformat()


def colony_jar(started_days=None, **state):
    jar = {"name": "Colony", "species": "brine_adult", "volumeL": 5.0, "cadence": {}, "state": {}, "history": []}
    if started_days is not None:
        at = ago(days=started_days)
        jar["state"] = {"startedAt": at, "lastRestartAt": at, "lastFedAt": at}
        jar["history"] = [{"event": "seeded", "at": at}]
    jar["state"].update(state)
    return jar


def rotifer_jar(started_days=20):
    at = ago(days=started_days)
    return {"name": "Old cone", "species": "rotifer_L", "volumeL": 2.5, "cadence": {},
            "state": {"startedAt": at, "lastRestartAt": at, "lastFedAt": ago(hours=30), "lastTint": "green",
                      "lastHarvestAt": ago(days=2), "lastSign": "foam", "lastSignAt": ago(days=1)},
            "history": [{"event": "harvest", "at": ago(days=2), "ml": 600, "to": "tank", "tankMl": 40},
                        {"event": "sign", "at": ago(days=1), "sign": "foam"},
                        {"event": "seeded", "at": at}]}


def crashed_rotifer_jar():
    jar = rotifer_jar()
    jar["state"]["crashedAt"] = ago(hours=6)
    return jar


def entry_with(jars=None, container_age=None, bottle_age=None, ml=300, figures=True):
    """A hatchery with a batch in the container and/or the bottle, hatched in
    the 1 L vessel and carried over on 750 ml, plus the culture vessels."""
    now = datetime.now(timezone.utc)
    entry = fixtures._v2_entry(reservoir={"volumeMl": 750, **(
        {"remainingMl": ml, "mixedAt": ago(now, hours=container_age)} if container_age is not None else {})})
    cfg = entry.options[SETTINGS]
    hatch = cfg["nps"]["hatchery"]
    hatch["history"] = []
    for age in (container_age, bottle_age):
        if age is not None:
            hatch["history"].append({"vesselId": "v1", "startedAt": ago(now, hours=age + 24),
                                     "harvestedAt": ago(now, hours=age), "plannedHours": 24, "actualHours": 24,
                                     **({"vesselL": 1.0, "loadedMl": 750} if figures else {})})
    if bottle_age is not None:
        hatch["fridgeBottle"] = {"remainingMl": ml, "mixedAt": ago(now, hours=bottle_age),
                                 "refrigeratedAt": ago(now, hours=bottle_age)}
    cfg["nps"]["cultures"] = {"enabled": True, "jars": jars if jars is not None else {"c1": colony_jar()}}
    return entry, now


def call(handler, entry, states=None, **msg):
    hass, conn = FakeHass(entries=[entry], states=states or {}), FakeConnection()
    run(handler(hass, conn, {"id": 1, **msg}))
    return conn


def resolve(entry, **msg):
    return call(integration.websocket_nps_brine_resolve, entry, **msg)


def log(entry, **msg):
    return call(integration.websocket_cultures_log, entry, jar_id="c1", **msg)


def jar_of(entry, jid="c1"):
    return entry.options[SETTINGS]["nps"]["cultures"]["jars"][jid]


def hatchery(entry):
    return entry.options[SETTINGS]["nps"]["hatchery"]


def summary(entry, states=None):
    return integration._cultures_summary_payload(FakeHass(entries=[entry], states=states or {}),
                                                 deepcopy(entry.options[SETTINGS]))


def resolve_view(entry):
    config = deepcopy(entry.options[SETTINGS])
    return integration._nps_brine_resolve_view(config, integration._nps_hatchery_v2(config),
                                               datetime.now(timezone.utc))


def clocks(entry):
    st = cultures.culture_state(jar_of(entry), datetime.now(timezone.utc))
    return {key: st[key]["at"] for key in ("feed", "harvest", "waterChange")}, st["status"]


class Engine(unittest.TestCase):
    def test_the_colony_is_its_own_species_with_its_own_words(self):
        preset = cultures.species_preset("brine_adult")
        self.assertEqual((preset["kind"], preset["tempMinC"], preset["tempMaxC"]), ("brine", 25.0, 28.0))
        self.assertEqual((preset["firstHarvestDays"], preset["bottleShelfDays"], preset["feedIntervalH"]), (14.0, 0.0, 24.0))
        self.assertEqual(cultures.tints_for("brine_adult"), ("dense", "light", "clear"))
        self.assertEqual(cultures.HARVEST_SIZES, ("small", "medium", "large"))
        self.assertNotIn("harvestPct", cultures.cadence_for("brine_adult", {}))
        self.assertFalse(cultures.takes_phyto_doses("brine_adult"))
        self.assertTrue(cultures.takes_phyto_doses("rotifer_L") and cultures.takes_phyto_doses("tigriopus"))

    def test_the_other_species_are_untouched(self):
        self.assertEqual(cultures.tints_for("rotifer_L"), ("green", "clearing", "clear"))
        self.assertEqual(cultures.tints_for("nanno"), ("pale", "green", "dark", "off"))
        self.assertEqual(cultures.phyto_seed_tint("rotifer_L"), "green")
        self.assertEqual(cultures.cadence_for("rotifer_L", {})["harvestPct"], 25.0)
        self.assertEqual(cultures.temperature_advice(31, "rotifer_L")["status"], "hot")
        self.assertEqual(cultures.temperature_advice(33, "rotifer_L")["status"], "critical")

    def test_temperature_advice_is_the_25_to_28_band_and_nothing_more(self):
        seen = {t: cultures.temperature_advice(t, "brine_adult") for t in (21, 25, 28, 29, 40)}
        self.assertEqual([seen[t]["status"] for t in (21, 25, 28, 29, 40)], ["cool", "ok", "ok", "warm", "warm"])
        self.assertTrue(all(not advice["act"] and advice["hardMaxC"] is None for advice in seen.values()))

    def test_first_harvest_comes_two_weeks_after_the_start(self):
        jar = {"species": "brine_adult", "cadence": {}, "history": [],
               "state": {"startedAt": (NOW - timedelta(days=10)).isoformat()}}
        st = cultures.culture_state(jar, NOW)
        self.assertEqual((st["status"], st["harvest"]["due"]), ("establishing", False))
        self.assertEqual(st["harvest"]["at"], (NOW + timedelta(days=4)).isoformat())
        later = cultures.culture_state(jar, NOW + timedelta(days=5))
        self.assertEqual((later["status"], later["harvest"]["due"], later["splitEligible"]), ("producing", True, False))
        self.assertTrue(later["waterChange"]["due"] and later["feed"]["due"])
        self.assertFalse(later["restart"]["available"])

    def test_a_sign_brings_the_water_change_forward(self):
        jar = {"species": "brine_adult", "cadence": {}, "history": [],
               "state": {"startedAt": (NOW - timedelta(days=2)).isoformat(),
                         "lastSignAt": (NOW - timedelta(hours=1)).isoformat(), "lastSign": "smell"}}
        self.assertEqual(cultures.culture_state(jar, NOW)["waterChange"]["reason"], "sign")

    def test_feed_advice_says_let_it_clear(self):
        due = {"due": True}
        self.assertEqual(cultures.feed_advice("dense", due, species_id="brine_adult"),
                         {"action": "skip", "reason": "densely coloured — let it clear before you feed again"})
        self.assertEqual(cultures.feed_advice("light", due, species_id="brine_adult")["action"], "feed_now")
        self.assertEqual(cultures.feed_advice("clear", {"due": False}, species_id="brine_adult")["action"], "feed_now")
        self.assertEqual(cultures.feed_advice("", due, species_id="brine_adult")["action"], "check")

    def test_the_guide_is_the_room_left_at_the_batch_density(self):
        guide = cultures.colony_stock_guide(5.0, 600, [], NOW)
        self.assertEqual((guide["available"], guide["ml"], guide["naupliiPerMl"]), (True, 16, 600))
        topped = [{"event": "topup", "at": (NOW - timedelta(days=3)).isoformat(), "ml": 10, "nauplii": 6000}]
        self.assertEqual(cultures.colony_stock_guide(5.0, 600, topped, NOW)["ml"], 6)
        full = [{"event": "seeded", "at": (NOW - timedelta(days=1)).isoformat(), "ml": 40, "nauplii": 24000}]
        self.assertEqual(cultures.colony_stock_guide(5.0, 600, full, NOW)["ml"], 0)

    def test_nauplii_stop_counting_once_grown_out_or_crashed(self):
        grown = [{"event": "seeded", "at": (NOW - timedelta(days=15)).isoformat(), "ml": 40, "nauplii": 24000}]
        self.assertEqual(cultures.colony_stock_guide(5.0, 600, grown, NOW)["ml"], 16)
        crashed = [{"event": "seeded", "at": (NOW - timedelta(hours=1)).isoformat(), "ml": 1, "nauplii": 600},
                   {"event": "crashed", "at": (NOW - timedelta(days=1)).isoformat()},
                   {"event": "topup", "at": (NOW - timedelta(days=2)).isoformat(), "ml": 40, "nauplii": 24000}]
        self.assertEqual(cultures.colony_stock_guide(5.0, 600, crashed, NOW)["ml"], 15)

    def test_brine_put_in_with_no_estimate_is_counted_at_this_batch_density(self):
        typed = [{"event": "topup", "at": (NOW - timedelta(days=1)).isoformat(), "ml": 6}]
        guide = cultures.colony_stock_guide(5.0, 600, typed, NOW)
        self.assertEqual((guide["available"], guide["ml"], guide["uncountedMl"]), (True, 10, 6))
        typed[0]["ml"] = 50
        self.assertEqual(cultures.colony_stock_guide(5.0, 600, typed, NOW)["ml"], 0)
        self.assertFalse(cultures.colony_stock_guide(5.0, 0, [], NOW)["available"])

    def test_a_tiny_vessel_is_still_offered_an_amount(self):
        self.assertEqual(cultures.colony_stock_guide(0.2, 1500, [], NOW)["ml"], 0.2)

    def test_a_batch_is_matched_to_the_hatch_that_loaded_it(self):
        loaded = (NOW - timedelta(hours=5)).isoformat()
        history = [{"vesselId": "v2", "harvestedAt": NOW.isoformat()}, {"vesselId": "v1", "harvestedAt": loaded}]
        self.assertEqual(nps.brine_batch_hatch(history, loaded)["vesselId"], "v1")
        self.assertEqual(nps.brine_batch_hatch(history, ago(NOW, hours=9)), {})
        self.assertEqual(nps.brine_batch_hatch(history, ""), {})

    def test_the_density_is_the_eggs_over_the_ml(self):
        self.assertEqual(nps.brine_nauplii_per_ml(2.0, 750), 600)
        self.assertEqual(round(nps.brine_nauplii_per_ml(nps.CYST_G_PER_TSP / 3, 300)), 625)
        self.assertEqual((nps.brine_nauplii_per_ml(0, 300), nps.brine_nauplii_per_ml(2, 0)), (0.0, 0.0))

    def test_the_cyst_guide_speaks_teaspoons_too(self):
        self.assertEqual(nps.cyst_dose_guide(1.0)["teaspoons"], 0.8)
        self.assertIsNone(nps.cyst_dose_guide(0)["teaspoons"])


class GrownOn(unittest.TestCase):
    def test_a_harvest_records_the_figures_the_guide_needs(self):
        entry, _now = entry_with()
        call(integration.websocket_nps_hatch_start, entry)
        self.assertFalse(call(integration.websocket_nps_hatch_cancel, entry, harvested=True).errors)
        row = hatchery(entry)["history"][0]
        self.assertEqual((row["vesselL"], row["loadedMl"]), (1.0, 750))
        view = resolve_view(entry)
        self.assertEqual(view["colony"], {"jarId": "c1", "name": "Colony", "running": False, "volumeL": 5.0})
        self.assertEqual((view["container"]["guide"]["available"], view["container"]["guide"]["ml"]), (True, 16))

    def test_a_harvest_with_no_loaded_volume_records_no_figures_and_can_still_be_undone(self):
        # No container size set: nothing measured rode into the container.
        entry = fixtures._v2_entry(reservoir={})
        call(integration.websocket_nps_hatch_start, entry)
        self.assertFalse(call(integration.websocket_nps_hatch_cancel, entry, harvested=True).errors)
        row = hatchery(entry)["history"][0]
        self.assertNotIn("vesselL", row)
        self.assertNotIn("loadedMl", row)
        undo = call(integration.websocket_nps_harvest_repair, entry, action="undo", vessel_id=row["vesselId"],
                    harvested_at=row["harvestedAt"], started_at=row["startedAt"])
        self.assertFalse(undo.errors, [e.message for e in undo.errors])

    def test_hatch_figures_come_as_a_pair_or_not_at_all(self):
        self.assertEqual(integration._nps_hatch_figures(4, 750), {"vesselL": 4.0, "loadedMl": 750.0})
        self.assertEqual(integration._nps_hatch_figures(4, 0), {})
        self.assertEqual(integration._nps_hatch_figures(0, 750), {})

    def test_the_first_batch_starts_the_colony(self):
        entry, _now = entry_with(container_age=30)
        self.assertFalse(resolve(entry, source="container", colony_ml=16, fed_ml=100, discard_ml=184).errors)
        jar = jar_of(entry)
        row = jar["history"][0]
        self.assertTrue(jar["state"]["startedAt"])
        self.assertEqual((row["event"], row["ml"], row["from"], row["nauplii"], row["pastBest"]),
                         ("seeded", 16, "container", 9600, True))
        self.assertEqual((jar["state"]["lastTint"], jar["state"]["lastTopUpAt"]), ("", ""))
        res = hatchery(entry)["reservoir"]
        self.assertEqual((res["remainingMl"], res["mixedAt"]), (0, ""))
        self.assertEqual(hatchery(entry)["handFeeds"][0]["ml"], 100)
        self.assertTrue(any("16 ml grown on in Colony" in row["message"]
                            for row in entry.options[SETTINGS]["activity"]))

    def test_a_top_up_is_its_own_event_and_moves_no_clock(self):
        entry, _now = entry_with(jars={"c1": colony_jar(started_days=20, lastHarvestAt=ago(days=3),
                                                        lastWaterChangeAt=ago(days=2), lastTint="light")},
                                 container_age=5)
        before_state, before_clocks = deepcopy(jar_of(entry)["state"]), clocks(entry)
        self.assertFalse(resolve(entry, source="container", colony_ml=10).errors)
        jar = jar_of(entry)
        self.assertTrue(jar["state"]["lastTopUpAt"])
        changed = {key for key in jar["state"] if jar["state"][key] != before_state.get(key, "")
                   and (jar["state"][key] or before_state.get(key))}
        self.assertEqual(changed, {"lastTopUpAt"})
        self.assertEqual(clocks(entry), before_clocks)
        row = jar["history"][0]
        self.assertEqual((row["event"], row["ml"], row["from"], row["nauplii"]), ("topup", 10, "container", 6000))
        self.assertNotIn("pastBest", row)

    def test_a_fresh_batch_keeps_its_clock_after_a_top_up(self):
        entry, _now = entry_with(jars={"c1": colony_jar(started_days=3)}, container_age=5)
        loaded = hatchery(entry)["reservoir"]["mixedAt"]
        self.assertFalse(resolve(entry, source="container", colony_ml=10).errors)
        res = hatchery(entry)["reservoir"]
        self.assertEqual((res["remainingMl"], res["mixedAt"]), (290, loaded))

    def test_an_old_bottle_can_be_split_three_ways(self):
        entry, _now = entry_with(jars={"c1": colony_jar(started_days=3)}, bottle_age=60)
        self.assertEqual(resolve(entry, source="bottle", colony_ml=10, fed_ml=100).errors[-1].code, "amounts_mismatch")
        self.assertFalse(resolve(entry, source="bottle", colony_ml=10, fed_ml=100, discard_ml=190).errors)
        bottle = hatchery(entry)["fridgeBottle"]
        self.assertEqual((bottle["remainingMl"], bottle["mixedAt"]), (0, ""))
        row = jar_of(entry)["history"][0]
        self.assertEqual((row["event"], row["from"], row["pastBest"]), ("topup", "bottle", True))
        feed = hatchery(entry)["handFeeds"][0]
        self.assertEqual((feed["ml"], feed["from"], feed["pastBest"]), (100, "bottle", True))

    def test_enrichment_never_goes_in_the_colony(self):
        entry, _now = entry_with(jars={"c1": colony_jar(started_days=3)}, container_age=30)
        hatchery(entry)["enrichment"] = {"state": {"startedAt": ago(hours=2)}}
        before = deepcopy(entry.options[SETTINGS]["nps"]["cultures"])
        conn = resolve(entry, source="container", colony_ml=10, discard_ml=290)
        self.assertEqual(conn.errors[-1].code, "soaking")
        self.assertEqual(entry.options[SETTINGS]["nps"]["cultures"], before)

    def test_a_batch_with_no_hatch_figures_still_gets_an_amount(self):
        # Hatched before the figures were recorded: one full 750 ml container.
        entry, _now = entry_with(jars={"c1": colony_jar(started_days=3)}, container_age=5, figures=False)
        guide = resolve_view(entry)["container"]["guide"]
        self.assertEqual((guide["available"], guide["ml"], guide["eggs"]["batchMl"]), (True, 16, 750))
        self.assertEqual((guide["eggs"]["grams"], guide["eggs"]["kept"]), (2.0, False))
        self.assertFalse(resolve(entry, source="container", colony_ml=10).errors)
        self.assertEqual(jar_of(entry)["history"][0]["nauplii"], 6000)
        self.assertEqual(resolve_view(entry)["container"]["guide"]["ml"], 6)

    def test_a_batch_no_hatch_made_still_gets_an_amount(self):
        entry, _now = entry_with(container_age=5)
        hatchery(entry)["history"] = []
        self.assertEqual(resolve_view(entry)["container"]["guide"]["ml"], 16)

    def test_the_eggs_the_keeper_gives_set_the_amount_and_are_remembered(self):
        # A third of a teaspoon into a 300 ml container, for a 5 L colony.
        entry, _now = entry_with(container_age=30, figures=False)
        hatchery(entry)["reservoir"]["volumeMl"] = 300
        self.assertFalse(resolve(entry, source="container", colony_ml=16, discard_ml=284, eggs_g=0.833).errors)
        self.assertEqual(jar_of(entry)["history"][0]["nauplii"], 9996)
        self.assertEqual(hatchery(entry)["vessels"]["v1"]["cysts"]["batchG"], 0.833)
        # The next hatch opens on the same eggs, and the pouch stamp leaves them.
        self.assertFalse(call(integration.websocket_nps_cysts_opened, entry, vessel_id="v1").errors)
        call(integration.websocket_nps_hatch_start, entry)
        self.assertFalse(call(integration.websocket_nps_hatch_cancel, entry, harvested=True).errors)
        eggs = resolve_view(entry)["container"]["guide"]["eggs"]
        self.assertEqual((eggs["grams"], eggs["kept"], eggs["batchMl"]), (0.833, True, 300))

    def test_eggs_left_at_the_guide_are_not_remembered_as_the_keepers(self):
        entry, _now = entry_with(container_age=5)
        for extra in ({}, {"eggs_g": 0}, {"eggs_g": -2}):
            self.assertFalse(resolve(entry, source="container", colony_ml=1, **extra).errors)
        self.assertNotIn("batchG", hatchery(entry)["vessels"]["v1"]["cysts"])

    def test_a_page_opened_earlier_cannot_undo_the_remembered_eggs(self):
        entry, _now = entry_with(container_age=5)
        stale = deepcopy(entry.options[SETTINGS])
        self.assertFalse(resolve(entry, source="container", colony_ml=1, eggs_g=0.625).errors)
        self.assertFalse(call(integration.websocket_save_config, entry, config=stale).errors)
        self.assertEqual(hatchery(entry)["vessels"]["v1"]["cysts"]["batchG"], 0.625)

    def test_an_idle_colony_says_which_brine_it_could_start_from(self):
        entry, _now = entry_with(container_age=5, bottle_age=60)
        start_from = lambda: next(j for j in summary(entry)["jars"] if j["id"] == "c1")["colony"]["startFrom"]
        self.assertEqual(start_from(), [{"source": "container", "ml": 300}, {"source": "bottle", "ml": 300}])
        hatchery(entry)["enrichment"] = {"state": {"startedAt": ago(hours=2)}}
        self.assertEqual(start_from(), [{"source": "bottle", "ml": 300}])
        jar_of(entry).update(colony_jar(started_days=3))
        self.assertEqual(start_from(), [])
        entry, _now = entry_with()
        self.assertEqual(start_from(), [])

    def test_cultures_switched_off_means_no_colony(self):
        entry, _now = entry_with(container_age=30)
        entry.options[SETTINGS]["nps"]["cultures"]["enabled"] = False
        self.assertIsNone(resolve_view(entry)["colony"])
        self.assertEqual(resolve(entry, source="container", colony_ml=10, discard_ml=290).errors[-1].code, "no_colony")


class ColonyDay(unittest.TestCase):
    def running(self, days=20, **state):
        return entry_with(jars={"c1": colony_jar(started_days=days, **state)})[0]

    def test_a_colour_and_a_feed_are_logged_and_debit_nothing(self):
        entry = self.running()
        jar_of(entry)["feed"] = {"productId": "phyto", "doseMl": 5}
        entry.options[SETTINGS].setdefault("consumables", {})["products"] = {
            "phyto": {"name": "Feed", "bottleMl": 100.0, "remainingMl": 60.0, "history": []}}
        self.assertFalse(log(entry, tint="light", fed=True).errors)
        jar = jar_of(entry)
        self.assertEqual((jar["state"]["lastTint"], jar["history"][0]["event"], jar["history"][0]["tint"]),
                         ("light", "feed", "light"))
        self.assertEqual(entry.options[SETTINGS]["consumables"]["products"]["phyto"]["remainingMl"], 60.0)
        self.assertEqual(log(entry, tint="green").errors[-1].code, "nothing_to_log")

    def test_a_harvest_is_a_size_word_and_a_feed_of_the_tank(self):
        entry = self.running()
        self.assertEqual(log(entry, harvested=True).errors[-1].code, "invalid_size")
        self.assertEqual(log(entry, harvested=True, size="medium", ml=200).errors[-1].code, "colony_only")
        self.assertFalse(log(entry, harvested=True, size="medium").errors)
        jar = jar_of(entry)
        row = jar["history"][0]
        self.assertEqual((row["event"], row["size"], row["to"], row["ml"], row.get("tankMl")),
                         ("harvest", "medium", "tank", 0, None))
        self.assertTrue(jar["state"]["lastHarvestAt"])
        feed_log = nps.feed_log(datetime.now().astimezone(), products={}, channels={},
                                cultures=entry.options[SETTINGS]["nps"]["cultures"])
        fed = feed_log["rows"][0]
        self.assertEqual((fed["source"], fed["how"], fed["ml"], fed["note"]),
                         ("culture:c1", "hand", None, "a medium harvest, netted by hand"))
        self.assertEqual(feed_log["counts"]["hand"], 1)
        self.assertEqual(fed["size"], "medium")
        kept = integration._feeding_normalise({"rows": [{**fed, "id": "h1"}]})["rows"][0]
        self.assertEqual(kept["size"], "medium", "the feeding history keeps the size word")

    def test_a_harvest_can_be_logged_before_the_two_weeks_are_up(self):
        entry = self.running(days=3)
        self.assertFalse(log(entry, harvested=True, size="small").errors)

    def test_the_summary_shows_three_dates_and_no_bottle(self):
        entry = self.running(lastTopUpAt=ago(days=4), lastHarvestAt=ago(days=1))
        jar_of(entry)["history"].insert(0, {"event": "harvest", "at": ago(days=1), "size": "large", "to": "tank"})
        jar = summary(entry)["jars"][0]
        self.assertEqual(jar["kind"], "brine")
        self.assertEqual(jar["colony"]["lastHarvestSize"], "large")
        self.assertTrue(jar["colony"]["startedAt"] and jar["colony"]["lastTopUpAt"] and jar["colony"]["lastHarvestAt"])
        self.assertEqual(jar["colony"]["sizes"], ["small", "medium", "large"])
        self.assertEqual((jar["hasBottle"], jar["harvestTo"], jar["tints"]), (False, "tank", ["dense", "light", "clear"]))
        self.assertEqual(jar["tintTarget"], "lightly coloured, never dense")

    def test_a_vessel_sensor_gives_advice_at_25_to_28(self):
        entry = self.running()
        jar_of(entry)["light"] = {"tempEntity": "sensor.colony"}
        jar = summary(entry, {"sensor.colony": FakeState("23.5")})["jars"][0]
        self.assertEqual((jar["temp"]["status"], jar["temp"]["source"], jar["temp"]["minC"], jar["temp"]["maxC"]),
                         ("cool", "vessel", 25.0, 28.0))
        self.assertEqual(summary(entry)["jars"][0]["temp"]["available"], False)

    def test_a_water_change_answers_the_sign(self):
        entry = self.running(lastSign="smell", lastSignAt=ago(hours=2))
        self.assertFalse(call(integration.websocket_cultures_water_change, entry, jar_id="c1").errors)
        jar = jar_of(entry)
        self.assertEqual((jar["state"]["lastSign"], jar["history"][0]["event"], jar["history"][0]["ml"]),
                         ("", "water_change", 1250))

    def test_crashed_then_start_again(self):
        entry = self.running()
        self.assertEqual(call(integration.websocket_cultures_restart, entry, jar_id="c1").errors[-1].code, "no_restart")
        self.assertFalse(call(integration.websocket_cultures_crash, entry, jar_id="c1").errors)
        self.assertEqual(clocks(entry)[1], "crashed")
        self.assertEqual(log(entry, fed=True).errors[-1].code, "jar_idle")
        self.assertFalse(call(integration.websocket_cultures_seed, entry, jar_id="c1").errors)
        self.assertEqual(clocks(entry)[1], "establishing")

    def test_a_colony_started_again_shows_none_of_the_dead_ones_dates(self):
        entry, _now = entry_with(jars={"c1": colony_jar(started_days=20)}, container_age=5)
        resolve(entry, source="container", colony_ml=10)
        log(entry, harvested=True, size="large")
        call(integration.websocket_cultures_crash, entry, jar_id="c1")
        call(integration.websocket_cultures_seed, entry, jar_id="c1")
        shown = summary(entry)["jars"][0]["colony"]
        self.assertTrue(shown["startedAt"])
        self.assertEqual((shown["lastTopUpAt"], shown["lastHarvestAt"], shown["lastHarvestSize"]), ("", "", ""))

    def test_taking_back_the_first_colour_says_so_in_words(self):
        entry = self.running()
        log(entry, tint="light")
        stamp = jar_of(entry)["history"][0]["at"]
        self.assertFalse(call(integration.websocket_cultures_undo, entry, jar_id="c1", at=stamp).errors)
        message = entry.options[SETTINGS]["activity"][0]["message"]
        self.assertFalse(message.rstrip().endswith("back to"), message)

    def test_a_feed_tap_can_be_undone_and_a_harvest_cannot(self):
        entry = self.running()
        fed_before = jar_of(entry)["state"]["lastFedAt"]
        log(entry, fed=True, tint="dense")
        stamp = jar_of(entry)["history"][0]["at"]
        self.assertFalse(call(integration.websocket_cultures_undo, entry, jar_id="c1", at=stamp).errors)
        self.assertEqual((jar_of(entry)["state"]["lastFedAt"], jar_of(entry)["state"]["lastTint"]), (fed_before, ""))
        log(entry, harvested=True, size="small")
        stamp = jar_of(entry)["history"][0]["at"]
        self.assertEqual(call(integration.websocket_cultures_undo, entry, jar_id="c1", at=stamp).errors[-1].code,
                         "not_undoable")

    def test_the_phone_offers_fed_but_never_a_harvest_button(self):
        entry = self.running(days=30)
        plan = integration._cultures_push_plan(summary(entry))
        actions = [a["action"] for a in plan[0]["actions"]]
        self.assertIn("OPENREEF_CULTURE_FED:c1", actions)
        self.assertFalse([a for a in actions if "HARVEST" in a or "RESTART" in a])
        self.assertIn("harvest", plan[0]["title"])


class StaleSave(unittest.TestCase):
    def save(self, entry, config):
        return call(integration.websocket_save_config, entry, config=config)

    def test_an_old_panel_cannot_undo_a_top_up_a_feed_or_a_harvest(self):
        entry, _now = entry_with(jars={"c1": colony_jar(started_days=20)}, container_age=5)
        stale = deepcopy(entry.options[SETTINGS])
        resolve(entry, source="container", colony_ml=10)
        log(entry, fed=True, tint="light")
        log(entry, harvested=True, size="large")
        after = deepcopy(jar_of(entry))
        stale["nps"]["cultures"]["jars"]["c1"]["name"] = "Renamed"
        self.assertFalse(self.save(entry, stale).errors)
        jar = jar_of(entry)
        self.assertEqual((jar["state"], jar["history"], jar["name"]), (after["state"], after["history"], "Renamed"))
        self.assertEqual([row["event"] for row in jar["history"][:3]], ["harvest", "feed", "topup"])
        self.assertEqual(hatchery(entry)["reservoir"]["remainingMl"], 290)

    def test_a_rotifer_vessel_changed_to_brine_starts_clean_and_keeps_its_past(self):
        entry, _now = entry_with(jars={"c1": crashed_rotifer_jar()})
        old = deepcopy(jar_of(entry))
        edited = deepcopy(entry.options[SETTINGS])
        edited["nps"]["cultures"]["jars"]["c1"]["species"] = "brine_adult"
        self.assertFalse(self.save(entry, edited).errors)
        jar = jar_of(entry)
        self.assertEqual((jar["species"], jar["history"]), ("brine_adult", []))
        self.assertFalse(any(jar["state"][key] for key in
                             ("startedAt", "lastFedAt", "lastHarvestAt", "lastTint", "lastSign", "lastSignAt")))
        self.assertEqual([row["event"] for row in jar["shelved"]["rotifer_L"]["history"]],
                         [row["event"] for row in old["history"]])
        self.assertEqual(jar["shelved"]["rotifer_L"]["state"]["startedAt"], old["state"]["startedAt"])
        shown = summary(entry)["jars"][0]
        self.assertEqual((shown["state"]["status"], shown["history"], shown["lastSign"], shown["tint"]),
                         ("none", [], "", ""))
        self.assertFalse(shown["colony"]["startedAt"] or shown["colony"]["lastHarvestAt"])
        feed_log = nps.feed_log(datetime.now().astimezone(), products={}, channels={}, days=7,
                                cultures=entry.options[SETTINGS]["nps"]["cultures"],
                                culture_bottle_species=("rotifer_L",))
        self.assertEqual([(row["name"], row["ml"]) for row in feed_log["rows"]],
                         [("Rotifers from the cone (Old cone)", 40)])

    def test_changing_back_swaps_the_two_and_loses_neither(self):
        entry, _now = entry_with(jars={"c1": crashed_rotifer_jar()}, container_age=30)
        rotifers = deepcopy(jar_of(entry))
        to_brine = deepcopy(entry.options[SETTINGS])
        to_brine["nps"]["cultures"]["jars"]["c1"]["species"] = "brine_adult"
        self.save(entry, to_brine)
        resolve(entry, source="container", colony_ml=16, discard_ml=284)
        self.assertFalse(call(integration.websocket_cultures_crash, entry, jar_id="c1").errors)
        colony = deepcopy(jar_of(entry))
        back = deepcopy(entry.options[SETTINGS])
        back["nps"]["cultures"]["jars"]["c1"]["species"] = "rotifer_L"
        self.save(entry, back)
        jar = jar_of(entry)
        self.assertEqual((jar["species"], jar["state"]["startedAt"], len(jar["history"])),
                         ("rotifer_L", rotifers["state"]["startedAt"], 3))
        self.assertEqual(jar["shelved"]["brine_adult"]["history"], colony["history"])
        self.assertIsNone(resolve_view(entry)["colony"])
        again = deepcopy(entry.options[SETTINGS])
        again["nps"]["cultures"]["jars"]["c1"]["species"] = "brine_adult"
        self.save(entry, again)
        jar = jar_of(entry)
        self.assertEqual((jar["state"], jar["history"]), (colony["state"], colony["history"]))
        self.assertEqual(len(jar["shelved"]["rotifer_L"]["history"]), 3)

    def test_a_running_colony_keeps_its_species_under_an_old_panels_save(self):
        entry, _now = entry_with(jars={"c1": crashed_rotifer_jar()}, container_age=30)
        # A panel open since before the change still says rotifers.
        stale = deepcopy(entry.options[SETTINGS])
        to_brine = deepcopy(entry.options[SETTINGS])
        to_brine["nps"]["cultures"]["jars"]["c1"]["species"] = "brine_adult"
        self.save(entry, to_brine)
        resolve(entry, source="container", colony_ml=16, discard_ml=284)
        colony = deepcopy(jar_of(entry))
        stale["nps"]["cultures"]["jars"]["c1"]["name"] = "Renamed"
        self.assertFalse(self.save(entry, stale).errors)
        jar = jar_of(entry)
        self.assertEqual((jar["species"], jar["state"], jar["history"], jar["name"]),
                         ("brine_adult", colony["state"], colony["history"], "Renamed"))
        self.assertEqual(resolve_view(entry)["colony"]["running"], True)

    def test_a_running_rotifer_vessel_cannot_be_turned_into_the_colony_by_a_save(self):
        entry, _now = entry_with(jars={"c1": rotifer_jar()})
        edited = deepcopy(entry.options[SETTINGS])
        edited["nps"]["cultures"]["jars"]["c1"]["species"] = "brine_adult"
        self.assertFalse(self.save(entry, edited).errors)
        self.assertEqual(jar_of(entry)["species"], "rotifer_L")
        self.assertTrue(jar_of(entry)["state"]["startedAt"])

    def test_a_running_colony_survives_a_save_from_before_its_vessel_was_added(self):
        entry, _now = entry_with(jars={"c1": rotifer_jar()}, container_age=30)
        stale = deepcopy(entry.options[SETTINGS])
        added = deepcopy(entry.options[SETTINGS])
        added["nps"]["cultures"]["jars"]["c2"] = colony_jar()
        self.save(entry, added)
        resolve(entry, source="container", colony_ml=16, discard_ml=284)
        colony = deepcopy(jar_of(entry, "c2"))
        self.assertFalse(self.save(entry, deepcopy(stale)).errors)
        self.assertEqual(jar_of(entry, "c2")["history"], colony["history"])
        # Crashed, it is the owner's to remove, as for every other vessel.
        call(integration.websocket_cultures_crash, entry, jar_id="c2")
        self.assertFalse(self.save(entry, deepcopy(stale)).errors)
        self.assertNotIn("c2", entry.options[SETTINGS]["nps"]["cultures"]["jars"])

    def test_a_client_cannot_plant_or_drop_the_shelf(self):
        entry, _now = entry_with(jars={"c1": crashed_rotifer_jar()})
        edited = deepcopy(entry.options[SETTINGS])
        edited["nps"]["cultures"]["jars"]["c1"]["species"] = "brine_adult"
        self.save(entry, edited)
        forged = deepcopy(entry.options[SETTINGS])
        forged["nps"]["cultures"]["jars"]["c1"]["shelved"] = {
            "brine_adult": {"state": {"startedAt": ago(days=40)}, "history": []}}
        self.save(entry, forged)
        self.assertEqual(list(jar_of(entry)["shelved"]), ["rotifer_L"])
        self.assertEqual(jar_of(entry)["state"]["startedAt"], "")


class NoColony(unittest.TestCase):
    def test_an_owner_without_a_colony_sees_none(self):
        entry, _now = entry_with(jars={"c1": rotifer_jar()}, container_age=30)
        view = resolve_view(entry)
        self.assertIsNone(view["colony"])
        self.assertNotIn("guide", view["container"])
        shown = summary(entry)
        self.assertNotIn("colony", shown["jars"][0])
        self.assertEqual(shown["jars"][0]["tints"], ["green", "clearing", "clear"])
        self.assertNotIn("lastTopUpAt", jar_of(entry)["state"])
        saved = integration._normalise_cultures(entry.options[SETTINGS]["nps"]["cultures"])["jars"]["c1"]
        self.assertNotIn("lastTopUpAt", saved["state"])
        self.assertNotIn("shelved", saved)

    def test_rotifer_reminders_on_the_phone_are_as_before(self):
        entry, _now = entry_with(jars={"c1": rotifer_jar()})
        actions = [a["action"] for a in integration._cultures_push_plan(summary(entry))[0]["actions"]]
        self.assertIn("OPENREEF_CULTURE_HARVEST:c1", actions)

    def test_an_older_saved_config_loads(self):
        old = {"enabled": True, "jars": {"c1": {"name": "Cone", "species": "rotifer_L",
                                                "state": {"startedAt": ago(days=5), "lastTint": "green"},
                                                "history": [{"event": "seeded", "at": ago(days=5)}]},
                                         "c2": {"species": "something_newer"}}}
        jars = integration._normalise_cultures(old)["jars"]
        self.assertEqual((jars["c1"]["state"]["lastTint"], jars["c2"]["species"]), ("green", "rotifer_L"))
        hatch = integration._normalise_hatchery({"history": [{"vesselId": "v1", "harvestedAt": ago(hours=3)}]})
        self.assertNotIn("vesselL", hatch["history"][0])

    def test_a_colony_is_never_offered_a_phyto_dose(self):
        entry, _now = entry_with(jars={"c1": colony_jar(started_days=20),
                                       "p1": {"name": "Phyto", "species": "nanno",
                                              "state": {"startedAt": ago(days=3), "lastTint": "green", "workingL": 3}}})
        phyto = next(j for j in summary(entry)["jars"] if j["kind"] == "phyto")
        self.assertEqual(phyto.get("cones", []), [])


if __name__ == "__main__":
    unittest.main()
