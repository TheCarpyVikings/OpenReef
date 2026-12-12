"""Sensors node: entity names vs the OpenReef sensor matcher, and the real filter lambdas.

Standalone: python3 tests/test_sensornode_entities.py
Needs PyYAML and a C++17 compiler (g++); no hardware, no ESPHome install.

Two things are pinned here:
1. Each entity the sensors node exposes is the TOP-RANKED candidate, by the
   integration's own scoring function, for the OpenReef sensor role it is meant
   to fill. Rename an entity carelessly and the panel's "Find matches" stops offering it first.
2. The bad-reading rules in the YAML (drop impossible values, never publish them) and the
   temperature-compensation push behave as documented, by compiling the actual lambdas.
"""

from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from _ha_stubs import install  # noqa: E402

install()
sys.path.insert(0, str(ROOT))
from custom_components import openreef as integration  # noqa: E402
from custom_components.openreef.const import MVP_SENSORS  # noqa: E402

SENSOR_YAML = ROOT / "docs/manual/sensornode-s3zero-reference.yaml"
DOSING_YAML = ROOT / "docs/manual/dosingnode-s3zero-reference.yaml"
DOSING_UPS_PACKAGE = ROOT / "docs/manual/dosingnode-ups3s-package.yaml"


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor("!lambda", lambda loader, node: loader.construct_scalar(node))
Loader.add_constructor("!secret", lambda loader, node: loader.construct_scalar(node))
Loader.add_constructor("!include", lambda loader, node: loader.construct_scalar(node))


def load(path):
    return yaml.load(path.read_text(), Loader=Loader)


def snake(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


# What ESPHome fills in when the YAML says nothing (checked against the 2026.10.0 schemas).
DEFAULTS = {
    "dallas_temp": {"device_class": "temperature", "unit": "°C"},
    "scd30.co2": {"device_class": "carbon_dioxide", "unit": "ppm"},
    "scd30.temperature": {"device_class": "temperature", "unit": "°C"},
    "scd30.humidity": {"device_class": "humidity", "unit": "%"},
    "ezo": {},
    "ina219.bus_voltage": {"device_class": "voltage", "unit": "V"},
    "ina219.current": {"device_class": "current", "unit": "A"},
    "ina219.power": {"device_class": "power", "unit": "W"},
}


def entities(path, package=None):
    """(entity_id, original_name, device_class, unit, state_class) for every sensor-domain entity,
    including ones that are `internal` while their switch is off (they appear when it is on).
    `package` is an optional ESPHome package file whose `sensor:` list is merged in, as ESPHome does."""
    cfg = load(path)
    if package is not None:
        cfg = {**cfg, "sensor": cfg.get("sensor", []) + load(package).get("sensor", [])}
    prefix = snake(cfg["substitutions"]["friendly_name"])
    rows = []

    def add(name, kind, conf):
        if not name:
            return
        base = DEFAULTS.get(kind, {})
        rows.append((
            f"sensor.{prefix}_{snake(name)}", name,
            conf.get("device_class", base.get("device_class")),
            conf.get("unit_of_measurement", base.get("unit")),
            conf.get("state_class", "measurement" if kind in DEFAULTS else None),
        ))

    for item in cfg.get("sensor", []):
        platform = item["platform"]
        if platform == "ina219":
            for part in ("bus_voltage", "current", "power"):
                if part in item:
                    add(item[part].get("name"), f"ina219.{part}", item[part])
        elif platform == "scd30":
            for part in ("co2", "temperature", "humidity"):
                if part in item:
                    add(item[part].get("name"), f"scd30.{part}", item[part])
        else:
            add(item.get("name"), platform, item)
    for item in cfg.get("text_sensor", []):
        add(item.get("name"), "text", item)
    return rows


def score(row, role):
    entity_id, name, device_class, unit, state_class = row
    attributes = {"unit_of_measurement": unit, "state_class": state_class, "friendly_name": name}
    hass = SimpleNamespace(states=SimpleNamespace(get=lambda _eid: SimpleNamespace(attributes=attributes)))
    registry_entry = SimpleNamespace(name=None, original_name=name, device_class=device_class, area_id=None)
    target = {"id": role, "label": MVP_SENSORS[role]["label"], **MVP_SENSORS[role]["target"]}
    found = integration._entity_search_candidate(hass, None, entity_id, registry_entry, target)
    return found["score"] if found else 0


ROLES = {
    "temp": "sensor.openreef_sensors_tank_temperature",
    "ph": "sensor.openreef_sensors_tank_ph",
    "orp": "sensor.openreef_sensors_tank_orp",
    "salinity": "sensor.openreef_sensors_tank_salinity",
    "room_temp": "sensor.openreef_sensors_room_temperature",
    "co2": "sensor.openreef_sensors_room_co2",
    "humidity": "sensor.openreef_sensors_room_humidity",
}


class EntityMatchingTests(unittest.TestCase):
    def test_entity_ids_are_the_documented_ones(self):
        ids = {row[0] for row in entities(SENSOR_YAML)}
        for expected in ROLES.values():
            self.assertIn(expected, ids)

    def test_each_role_ranks_its_own_entity_first(self):
        # Rivals: everything else on this node, plus the dosing node's sensors (the other
        # OpenReef node that will be on the same Home Assistant).
        rivals = entities(SENSOR_YAML) + entities(DOSING_YAML)
        for role, expected in ROLES.items():
            with self.subTest(role=role):
                ranked = sorted(((score(row, role), row[0]) for row in rivals), reverse=True)
                self.assertEqual(ranked[0][1], expected, f"{role}: {ranked[:3]}")
                self.assertGreater(ranked[0][0], 35, "below the matcher's cut-off it is not offered at all")
                if len(ranked) > 1:
                    self.assertGreater(ranked[0][0], ranked[1][0], f"{role} ties with {ranked[1]}")

    def test_the_optional_ups_battery_package_does_not_outrank_a_role(self):
        # With the package on, the dosing node also exposes pack voltage/current/power and a
        # battery %. None of them may take a sensor role's top spot, or tie with it.
        rivals = entities(SENSOR_YAML) + entities(DOSING_YAML, DOSING_UPS_PACKAGE)
        self.assertIn("sensor.openreef_dosing_battery_level", {row[0] for row in rivals})
        for role, expected in ROLES.items():
            with self.subTest(role=role):
                ranked = sorted(((score(row, role), row[0]) for row in rivals), reverse=True)
                self.assertEqual(ranked[0][1], expected, f"{role}: {ranked[:3]}")
                self.assertGreater(ranked[0][0], ranked[1][0], f"{role} ties with {ranked[1]}")

    def test_the_kalk_guard_ph_entity_is_the_documented_id(self):
        # The kalk channel's pH guard takes a typed entity id, so the doc names this exact one.
        self.assertIn("sensor.openreef_sensors_tank_ph", ROLES.values())
        design = (ROOT / "docs/manual/sensornode-s3zero-design.md").read_text()
        self.assertIn("sensor.openreef_sensors_tank_ph", design)
        self.assertIn(integration.DOSING_PH_MIRROR_ENTITY, design)


class FilterLambdaTests(unittest.TestCase):
    """Compile the real lambdas. `return {};` means "drop this reading"."""

    @staticmethod
    def _filter_lambda(item_id_or_part):
        cfg = load(SENSOR_YAML)
        for item in cfg["sensor"]:
            if item.get("id") == item_id_or_part:
                filters = item["filters"]
                break
            for part in ("co2", "temperature", "humidity"):
                if isinstance(item.get(part), dict) and item[part].get("id") == item_id_or_part:
                    filters = item[part]["filters"]
                    break
            else:
                continue
            break
        else:
            raise KeyError(item_id_or_part)
        return next(f["lambda"] for f in filters if isinstance(f, dict) and "lambda" in f)

    def run_cases(self, sensor_id, cases):
        body = self._filter_lambda(sensor_id)
        checks = "\n".join(
            f"  {{ auto r = f({value}); assert(r.has_value() == {str(kept).lower()}); }}"
            + (f" {{ auto r = f({value}); assert(*r == {value}); }}" if kept else "")
            for value, kept in cases)
        source = f"""
#include <cassert>
#include <cmath>
#include <limits>
#include <optional>
template <class T> using optional = std::optional<T>;
optional<float> f(float x) {{ {body} }}
int main() {{
  const float NaN = std::numeric_limits<float>::quiet_NaN();
  const float Inf = std::numeric_limits<float>::infinity();
  (void) NaN; (void) Inf;
{checks}
}}
"""
        with tempfile.TemporaryDirectory(prefix="openreef-sensornode-") as directory:
            root = Path(directory)
            (root / "t.cpp").write_text(source)
            subprocess.run(["g++", "-std=c++17", "-Wall", "-Werror", str(root / "t.cpp"), "-o", str(root / "t")],
                           check=True, capture_output=True)
            subprocess.run([str(root / "t")], check=True, capture_output=True)

    def test_tank_temperature_drops_reset_value_and_nonsense_but_keeps_real_extremes(self):
        self.run_cases("tank_temperature", [
            ("25.5f", True), ("85.0f", False), ("NaN", False), ("Inf", False), ("-127.0f", False),
            ("61.0f", False), ("-11.0f", False),
            ("50.0f", True),   # a runaway heater must still be visible
            ("4.0f", True),    # so must a cold tank
        ])

    def test_ph_drops_everything_outside_0_to_14(self):
        self.run_cases("ezo_ph", [
            ("8.2f", True), ("0.0f", False), ("14.0f", False), ("-1.2f", False), ("NaN", False),
            ("7.0f", True),
        ])

    def test_orp_and_salinity_bounds(self):
        self.run_cases("ezo_orp", [("250.0f", True), ("-300.0f", True), ("1020.0f", False), ("NaN", False)])
        # 53000 is what an EZO-EC left on its default output (µS/cm) would send: must not pass as salinity.
        self.run_cases("ezo_ec", [("35.0f", True), ("53000.0f", False), ("0.0f", False), ("NaN", False)])

    def test_scd30_drops_startup_zero_and_impossible_values(self):
        self.run_cases("room_co2", [("620.0f", True), ("0.0f", False), ("249.0f", False), ("10001.0f", False),
                                    ("NaN", False)])
        self.run_cases("room_humidity", [("45.0f", True), ("-1.0f", False), ("100.5f", False), ("NaN", False)])
        self.run_cases("room_temperature", [("21.0f", True), ("-50.0f", False), ("NaN", False)])

    def test_every_reading_ends_in_a_timeout_that_publishes_nan(self):
        cfg = load(SENSOR_YAML)
        parts = []
        for item in cfg["sensor"]:
            if item["platform"] == "scd30":
                parts += [item[p] for p in ("co2", "temperature", "humidity")]
            elif item["platform"] in ("dallas_temp", "ezo"):
                parts.append(item)
        self.assertEqual(len(parts), 7)
        for part in parts:
            with self.subTest(sensor=part["name"]):
                last = part["filters"][-1]
                self.assertIn("timeout", last, "stale readings must go unknown")
                self.assertNotIn("value", last, "the default timeout value is NaN; never 'last' or a number")

    def test_temperature_push_only_sends_a_good_reading(self):
        cfg = load(SENSOR_YAML)
        body = cfg["interval"][0]["then"][0]["lambda"]
        for ec in ("false", "true"):
            code = re.sub(r"\$\{[^}]*\}", ec, body)
            code = re.sub(r"id\((\w+)\)", r"\1", code)
            source = f"""
#include <cassert>
#include <cmath>
#include <limits>
#include <vector>
struct Ezo {{ std::vector<float> sent; void set_t(float v) {{ sent.push_back(v); }} }};
struct Temp {{ float state = 0; }};
Ezo ezo_ph, ezo_ec; Temp tank_temperature;
void push() {{ {code} }}
int main() {{
  const bool ec = {ec};
  tank_temperature.state = 25.4f; push();
  assert(ezo_ph.sent.size() == 1 && ezo_ph.sent[0] == 25.4f);
  assert(ezo_ec.sent.size() == (ec ? 1u : 0u));
  for (float bad : {{std::numeric_limits<float>::quiet_NaN(), std::numeric_limits<float>::infinity(), 5.0f, 45.0f, -3.0f, 85.0f}}) {{
    tank_temperature.state = bad; push();
  }}
  assert(ezo_ph.sent.size() == 1);   // none of the bad ones were sent
  assert(ezo_ec.sent.size() == (ec ? 1u : 0u));
}}
"""
            with tempfile.TemporaryDirectory(prefix="openreef-sensornode-") as directory:
                root = Path(directory)
                (root / "t.cpp").write_text(source)
                subprocess.run(["g++", "-std=c++17", "-Wall", "-Werror", str(root / "t.cpp"), "-o", str(root / "t")],
                               check=True, capture_output=True)
                subprocess.run([str(root / "t")], check=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
