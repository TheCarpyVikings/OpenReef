"""Enrichment advice follows the product's own page; the brine shrimp feed is
on the shelf. Run: python3 tests/test_enrichment_guide.py."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest

import test_nps as fixtures
from _fake_ha import FakeConnection, FakeHass, run

integration, nps = fixtures.integration, fixtures.nps
cultures = integration.cultures_engine
SETTINGS = fixtures.CONF_SETTINGS
LIBRARY = {item["name"]: item for item in nps.PRODUCT_LIBRARY}
REEFPHYTO = {"name": "Rotifer & Artemia Enrichment", "brand": "Reefphyto"}


def soaking_entry(product):
    """A container soak whose planned hours have just run out."""
    entry = fixtures._enrich_entry()
    cfg = entry.options[SETTINGS]
    cfg["consumables"]["products"]["selcon"].update(product)
    conn = FakeConnection()
    run(integration.websocket_nps_hatch_enrich(FakeHass(entries=[entry]), conn, {"id": 1}))
    assert not conn.errors, conn.errors
    fixtures._elapse_soak(entry)
    return entry


def done_notices(entry):
    hass = FakeHass(entries=[entry])
    run(integration._async_nps_hatch_ready_push(hass, entry))
    return [c.data for c in hass.services.calls
            if c.domain == "persistent_notification" and (c.data or {}).get("notification_id") == "openreef_enrich_done"]


class Library(unittest.TestCase):
    def test_the_brine_shrimp_feed_is_a_culture_feed_with_no_invented_figure(self):
        feed = LIBRARY["Brine Shrimp Feed"]
        self.assertEqual((feed["brand"], feed["category"], feed["feedingUse"]), ("Reefphyto", "phyto", "culture_feed"))
        self.assertTrue(feed["refrigerated"] and feed["stirDaily"])
        self.assertIn(feed["bottleMl"], (30, 50, 100))
        self.assertEqual((feed["shelfLifeDaysOpened"], feed["particleUmMin"], feed["particleUmMax"]), (0, 0, 0))
        self.assertNotIn("doseGuide", feed)
        self.assertIn("lightly but not densely coloured", feed["notes"])
        self.assertIn("use within three months of delivery", feed["notes"])
        self.assertEqual(cultures.species_preset("brine_adult")["feedProduct"], feed["name"])

    def test_the_enrichment_note_says_what_the_page_says(self):
        note = LIBRARY["Rotifer & Artemia Enrichment"]["notes"]
        for wrong in ("6–12", "per vessel", "Rinse before feeding", "12 h loads", "FRESHLY HATCHED"):
            self.assertNotIn(wrong, note)
        for right in ("1–5 drops per 3 litres", "light brown", "4–6 h for Artemia", "2–4 h for rotifers",
                      "Do not rinse before feeding", "pre-feed enrichment only"):
            self.assertIn(right, note)


class Guide(unittest.TestCase):
    def test_the_library_product_carries_its_page_figures_per_animal(self):
        artemia = nps.enrichment_guide(REEFPHYTO, "artemia")
        rotifer = nps.enrichment_guide({"name": "rotifer & artemia enrichment", "brand": "REEFPHYTO"}, "rotifer")
        self.assertEqual((artemia["known"], artemia["minH"], artemia["maxH"], artemia["rinse"]), (True, 4.0, 6.0, False))
        self.assertEqual((rotifer["minH"], rotifer["maxH"], rotifer["rinse"]), (2.0, 4.0, False))
        self.assertIn("per 3 litres", artemia["dose"])
        self.assertEqual(nps.enrichment_after_soak(artemia), "feed without rinsing")

    def test_another_product_keeps_the_cautious_advice(self):
        for product in ({"name": "Selcon", "brand": "American Marine"}, {"name": "My own mix", "brand": ""}, None, {}):
            guide = nps.enrichment_guide(product, "artemia")
            self.assertEqual(guide, {"known": False, "rinse": True})
            self.assertEqual(nps.enrichment_after_soak(guide), "rinse before feeding")


class SavedSoakTimes(unittest.TestCase):
    def test_a_saved_soak_time_is_never_changed(self):
        saved = integration._normalise_cultures({"enabled": True, "enrichment": {"soakH": 6, "drops": 3}})
        self.assertEqual(saved["enrichment"]["soakH"], 6)
        hatch = integration._normalise_hatchery({"enrichment": {"hours": 12}}, True)
        self.assertEqual(hatch["enrichment"]["hours"], 12)

    def test_a_rotifer_soak_never_saved_starts_inside_the_page_range(self):
        fresh = integration._normalise_cultures({"enabled": True})
        self.assertEqual(fresh["enrichment"]["soakH"], 4)
        self.assertEqual(cultures.species_preset("rotifer_L")["enrichSoakH"], 4.0)

    def test_the_brine_default_stays_generic(self):
        self.assertEqual(integration._normalise_hatchery({}, True)["enrichment"]["hours"], 12)


class SoakDone(unittest.TestCase):
    def test_the_reefphyto_soak_says_feed_without_rinsing(self):
        entry = soaking_entry(dict(REEFPHYTO, category="enrichment"))
        notice = done_notices(entry)[0]
        self.assertEqual(notice["title"], "OpenReef: Brine enrichment done")
        self.assertIn("Reefphyto's page says to feed without rinsing.", notice["message"])
        self.assertNotIn("Rinse", notice["message"])
        cfg = entry.options[SETTINGS]
        self.assertIsNone(integration._nps_enrich_loaded_apply(cfg, datetime.now(timezone.utc)))
        self.assertTrue(cfg["activity"][0]["message"].endswith("feed without rinsing"), cfg["activity"][0]["message"])

    def test_another_product_is_still_told_to_rinse(self):
        entry = soaking_entry({})
        notice = done_notices(entry)[0]
        self.assertEqual(notice["title"], "OpenReef: Brine enrichment done — rinse & load")
        self.assertIn("Rinse on a fine screen", notice["message"])
        cfg = entry.options[SETTINGS]
        self.assertIsNone(integration._nps_enrich_loaded_apply(cfg, datetime.now(timezone.utc)))
        self.assertTrue(cfg["activity"][0]["message"].endswith("rinse before feeding"), cfg["activity"][0]["message"])

    def test_the_summaries_carry_the_guide_for_the_linked_bottle(self):
        entry = soaking_entry(dict(REEFPHYTO, category="enrichment"))
        cfg = entry.options[SETTINGS]
        cfg["nps"]["cultures"] = {"enabled": True, "jars": {}, "enrichment": {"productId": "selcon"}}
        conn = FakeConnection()
        run(integration.websocket_nps_summary(FakeHass(entries=[entry]), conn, {"id": 1}))
        guide = conn.results[-1].payload["hatchery"]["enrichment"]["guide"]
        self.assertEqual((guide["known"], guide["minH"], guide["maxH"], guide["rinse"]), (True, 4.0, 6.0, False))
        rack = integration._cultures_summary_payload(FakeHass(entries=[entry]), deepcopy(cfg))
        self.assertEqual((rack["enrichment"]["guide"]["minH"], rack["enrichment"]["guide"]["maxH"]), (2.0, 4.0))


class Guards(unittest.TestCase):
    def test_a_running_soak_still_refuses_every_feed_from_the_container(self):
        now = datetime.now(timezone.utc)
        hatchery = {"reservoir": {"remainingMl": 300, "mixedAt": (now - timedelta(hours=2)).isoformat()},
                    "enrichment": {"state": {"startedAt": (now - timedelta(hours=1)).isoformat()}}}
        source = nps.brine_feed_sources(hatchery, now)["container"]
        self.assertFalse(source["available"])
        self.assertEqual(source["pauseReason"], "Finish or cancel the enrichment soak before feeding.")


if __name__ == "__main__":
    unittest.main()
