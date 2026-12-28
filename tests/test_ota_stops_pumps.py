"""Every pump is off before an over-the-air upload starts. No upload and no hardware.

An ESPHome node's main loop stops while an upload arrives. Its max-runtime delays and its float and
leak cutoffs stop with it, so a pump left running would run until the upload ended.

Run: python3 tests/test_ota_stops_pumps.py (PyYAML required).
"""

import unittest

from test_firmware_security import ROOT, config

# What has to be off by the time `on_begin` is done, and any script that must be running or stopped.
PROFILES = {
    "docs/manual/awc-esphome-reference.yaml": {"off": {"drain_pump", "fill_pump"}},
    "docs/manual/dosingnode-s3zero-reference.yaml": {
        "off": {"drain_pump", "fresh_pump", "livefood_pump"},
        # The stepper is cut in here, and a feed can't carry on after a failed upload.
        "runs": {"stop_stepper"},
        "stopped": {"run_stepper", "run_dose", "lf_run_dose", "lf_service_run"},
    },
    "docs/manual/reefnode-s3-reference.yaml": {
        # The master rail feeds the stepper. The latch stops a half-run feed turning a pump back on.
        "off": {"drain_pump", "fresh_pump", "fresh2_pump", "livefood_pump", "master_enable"},
        "latched": True,
    },
    "esphome/openreef_edge_failsafes.example.yaml": {"off": {"ato_pump_relay"}, "stopped": {"ato_timed_run"}},
}


def done_at_once(cfg):
    """What `on_begin` does, following the scripts it runs. Anything that waits is a failure."""
    scripts = {item["id"]: item["then"] for item in cfg["script"]}
    did = {"off": set(), "runs": set(), "stopped": set(), "latched": False}

    def walk(actions):
        for action in actions:
            for name, value in action.items():
                target = value["id"] if isinstance(value, dict) and "id" in value else value
                if name in ("delay", "wait_until", "script.wait"):
                    raise AssertionError(f"on_begin waits ({name}), and nothing waits once an upload has begun")
                if name == "switch.turn_on":
                    raise AssertionError(f"on_begin turns {target} on")
                if name == "switch.turn_off":
                    did["off"].add(target)
                elif name == "script.stop":
                    did["stopped"].add(target)
                elif name == "globals.set" and target == "awc_locked":
                    did["latched"] = value["value"] == "true"
                elif name == "script.execute" and target not in did["runs"]:
                    did["runs"].add(target)
                    walk(scripts[target])

    for ota in cfg["ota"]:
        begin = ota["on_begin"]
        walk(begin["then"] if isinstance(begin, dict) else begin)
    return did


class OtaStopsPumps(unittest.TestCase):
    def test_every_pump_is_off_before_an_upload_starts(self):
        for path, want in PROFILES.items():
            with self.subTest(profile=path):
                did = done_at_once(config(path))
                for kind in ("off", "runs", "stopped"):
                    self.assertLessEqual(want.get(kind, set()), did[kind], kind)
                if want.get("latched"):
                    self.assertTrue(did["latched"])

    def test_the_kalk_driver_is_cut_by_its_pin(self):
        scripts = {item["id"]: item["then"] for item in config("docs/manual/dosingnode-s3zero-reference.yaml")["script"]}
        self.assertIn("TMC2209Component::enable(false)", scripts["stop_stepper"][0]["lambda"])

    def test_a_new_pump_cannot_be_forgotten(self):
        for path, want in PROFILES.items():
            with self.subTest(profile=path):
                pumps = {s["id"] for s in config(path)["switch"] if "pump" in s.get("id", "")}
                # The return pump is meant to keep running.
                self.assertEqual(pumps - {"return_pump_relay"}, {i for i in want["off"] if "pump" in i})

    def test_every_profile_with_a_pump_is_covered(self):
        paths = [*(ROOT / "docs/manual").glob("*reference.yaml"), *(ROOT / "esphome").glob("*.yaml")]
        with_pumps = {str(p.relative_to(ROOT)) for p in paths
                      if any("pump" in s.get("id", "") for s in config(p.relative_to(ROOT)).get("switch", []))}
        self.assertEqual(with_pumps, set(PROFILES))


if __name__ == "__main__":
    unittest.main()
