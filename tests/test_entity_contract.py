"""The frozen entity-binding contract, machine-checked for the first time.

The panel's auto-bind discovers a doser by entity-id suffixes; the suffix table
lives in three places that historically drifted apart until nothing could bind:
the panel's DOSER_BINDING_SUFFIXES, const.py's DOSING_BINDING_ROLES, and the
design doc's §6 table (docs/manual/kalk-doser-esphome-design.md). These tests
pin all three to each other and to reality (real HA domains only — the rev-1
contract shipped a `text_sensor.` domain that does not exist in HA).

Run standalone:  python3 tests/test_entity_contract.py
Or with pytest:  pytest tests/
"""

from __future__ import annotations

import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

sys.path.insert(0, _HERE)
import _ha_stubs  # noqa: E402

_ha_stubs.install()

sys.path.insert(0, os.path.join(_ROOT, "custom_components"))
from openreef.const import DOSING_BINDING_ROLES, DOSING_BRUSHED_BINDING_ROLES  # noqa: E402

_PANEL = os.path.join(_ROOT, "custom_components", "openreef", "frontend", "openreef-panel.js")
_DOC = os.path.join(_ROOT, "docs", "manual", "kalk-doser-esphome-design.md")
_REF_YAML = os.path.join(_ROOT, "docs", "manual", "awc-esphome-reference.yaml")
_S3_DOC = os.path.join(_ROOT, "docs", "manual", "reefnode-s3-design.md")
_S3_YAML = os.path.join(_ROOT, "docs", "manual", "reefnode-s3-reference.yaml")
_DOSINGNODE_YAML = os.path.join(_ROOT, "docs", "manual", "dosingnode-s3zero-reference.yaml")

# Domains that exist in Home Assistant for ESPHome-created entities. There is
# deliberately no "text_sensor" here: ESPHome text sensors register as sensor.
_REAL_DOMAINS = {"sensor", "binary_sensor", "number", "switch", "button"}


def _panel_suffix_map() -> dict[str, str]:
    src = open(_PANEL, encoding="utf-8").read()
    block = re.search(r"DOSER_BINDING_SUFFIXES\(\)\s*\{\s*return\s*\{(.*?)\};", src, re.S)
    assert block, "DOSER_BINDING_SUFFIXES not found in the panel"
    return dict(re.findall(r"(\w+):\s*\"([a-z_]+\.[a-z0-9_]+)\"", block.group(1)))


def _doc_table_rows(path: str = _DOC) -> dict[str, str]:
    src = open(path, encoding="utf-8").read()
    rows = re.findall(r"\|\s*`(\w+)`\s*\|\s*`([a-z_]+)\.<p>(_[a-z0-9_]+)`\s*\|", src)
    return {role: f"{domain}.{suffix}" for role, domain, suffix in rows}


def _panel_brushed_suffix_map() -> dict[str, str]:
    src = open(_PANEL, encoding="utf-8").read()
    block = re.search(r"DOSER_BRUSHED_BINDING_SUFFIXES\(\)\s*\{\s*return\s*\{(.*?)\};", src, re.S)
    assert block, "DOSER_BRUSHED_BINDING_SUFFIXES not found in the panel"
    return dict(re.findall(r"(\w+):\s*\"([a-z_]+\.[a-z0-9_]+)\"", block.group(1)))


def _esphome_slug(name: str) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", name.lower())).strip("_")


def test_panel_suffixes_cover_every_backend_role():
    panel = _panel_suffix_map()
    assert set(panel) == set(DOSING_BINDING_ROLES), (
        f"panel-vs-const drift: only-panel={set(panel) - set(DOSING_BINDING_ROLES)}, "
        f"only-const={set(DOSING_BINDING_ROLES) - set(panel)}"
    )


def test_panel_suffix_domains_are_real_ha_domains():
    for role, pattern in _panel_suffix_map().items():
        domain = pattern.split(".", 1)[0]
        assert domain in _REAL_DOMAINS, (
            f"{role}: '{domain}.' is not a real HA domain — the rev-1 text_sensor bug class"
        )


def test_doc_table_matches_the_panel_exactly():
    panel = _panel_suffix_map()
    doc = _doc_table_rows()
    assert set(doc) == set(panel), (
        f"doc-vs-panel drift: only-doc={set(doc) - set(panel)}, only-panel={set(panel) - set(doc)}"
    )
    mismatches = {role: (doc[role], panel[role]) for role in doc if doc[role] != panel[role]}
    assert not mismatches, f"suffix mismatches (doc, panel): {mismatches}"


def test_reference_yaml_keeps_the_friendly_name_contract():
    # Contract rev 2: without friendly_name a verbatim build yields prefix-less
    # ids; the reference node must set it (auto-bind's suffix scan depends on it).
    src = open(_REF_YAML, encoding="utf-8").read()
    assert re.search(r"^\s*friendly_name:\s*\S+", src, re.M), (
        "awc-esphome-reference.yaml lost its friendly_name — part of the frozen contract (rev 2)"
    )


# --- Live-food (brushed) contract — frozen at Stage D --------------------------

def test_brushed_panel_suffixes_cover_every_backend_role():
    panel = _panel_brushed_suffix_map()
    assert set(panel) == set(DOSING_BRUSHED_BINDING_ROLES), (
        f"brushed panel-vs-const drift: only-panel={set(panel) - set(DOSING_BRUSHED_BINDING_ROLES)}, "
        f"only-const={set(DOSING_BRUSHED_BINDING_ROLES) - set(panel)}"
    )


def test_brushed_panel_suffix_domains_are_real_ha_domains():
    for role, pattern in _panel_brushed_suffix_map().items():
        domain = pattern.split(".", 1)[0]
        assert domain in _REAL_DOMAINS, (
            f"{role}: '{domain}.' is not a real HA domain — the rev-1 text_sensor bug class"
        )


def test_brushed_doc_table_matches_the_panel_exactly():
    panel = _panel_brushed_suffix_map()
    doc = _doc_table_rows(_S3_DOC)
    assert set(doc) == set(panel), (
        f"brushed doc-vs-panel drift: only-doc={set(doc) - set(panel)}, only-panel={set(panel) - set(doc)}"
    )
    mismatches = {role: (doc[role], panel[role]) for role in doc if doc[role] != panel[role]}
    assert not mismatches, f"brushed suffix mismatches (doc, panel): {mismatches}"


def test_reefnode_yaml_keeps_the_friendly_name_contract():
    src = open(_S3_YAML, encoding="utf-8").read()
    assert re.search(r"^\s*friendly_name:\s*\S+", src, re.M), (
        "reefnode-s3-reference.yaml lost its friendly_name — part of the frozen contract (rev 2)"
    )


def test_reefnode_yaml_carries_every_frozen_entity():
    # The merged node duplicates the kalk fragment's entities — this pins the copy
    # to BOTH frozen tables so the two YAML sources can never drift apart. ESPHome
    # derives entity-id suffixes by slugifying `name:`, so we slugify every name
    # in the merged YAML and demand full coverage of both contract tables.
    src = open(_S3_YAML, encoding="utf-8").read()
    yaml_slugs = {_esphome_slug(n) for n in re.findall(r'^\s*name:\s*"([^"]+)"', src, re.M)}
    for table_name, rows in (("kalk", _doc_table_rows(_DOC)),
                             ("live-food", _doc_table_rows(_S3_DOC))):
        for role, pattern in rows.items():
            suffix = pattern.split(".", 1)[1].lstrip("_")
            assert suffix in yaml_slugs, (
                f"reefnode YAML is missing the frozen {table_name} entity for {role}: "
                f"expected a name slugifying to '{suffix}'"
            )


# --- Dosing node (multi-node Node 1) — held to the same contract ----------------
# The pivot's first node carries the same two frozen channels; PUMPS ONLY, with the
# reservoir-low floats stubbed clear. Stub or not, the NAMES must survive — the
# auto-bind counts (25/25 + 22/22) depend on them.

def test_dosingnode_yaml_keeps_the_friendly_name_contract():
    src = open(_DOSINGNODE_YAML, encoding="utf-8").read()
    assert re.search(r"^\s*friendly_name:\s*\S+", src, re.M), (
        "dosingnode-s3zero-reference.yaml lost its friendly_name — part of the frozen contract"
    )


def test_dosingnode_yaml_carries_every_frozen_entity():
    src = open(_DOSINGNODE_YAML, encoding="utf-8").read()
    yaml_slugs = {_esphome_slug(n) for n in re.findall(r'^\s*name:\s*"([^"]+)"', src, re.M)}
    for table_name, rows in (("kalk", _doc_table_rows(_DOC)),
                             ("live-food", _doc_table_rows(_S3_DOC))):
        for role, pattern in rows.items():
            suffix = pattern.split(".", 1)[1].lstrip("_")
            assert suffix in yaml_slugs, (
                f"dosingnode YAML is missing the frozen {table_name} entity for {role}: "
                f"expected a name slugifying to '{suffix}'"
            )


def test_dosingnode_reservoir_floats_are_stubbed_not_removed():
    # The accepted trade (MULTINODE_PIVOT_BRIEF §4): no floats fitted, so the two
    # reservoir-low sensors are template stubs reading permanently clear — but they
    # must EXIST under their frozen names, or auto-bind drops to 24/25 + 21/22 and
    # the guard chains lose their reservoir_low step's input.
    src = open(_DOSINGNODE_YAML, encoding="utf-8").read()
    for name in ("Kalk Reservoir Low", "Live Food Reservoir Low"):
        block = re.search(
            r'- platform: (\w+)\n\s*name: "' + re.escape(name) + r'"[^-]*?lambda: \'return false;\'',
            src,
        )
        assert block, f"'{name}' must be a template stub reading clear on the pumps-only node"
        assert block.group(1) == "template", f"'{name}' must be a template sensor (no GPIO float exists)"


def test_dosingnode_yaml_has_no_relay_and_no_hardware_sensors():
    # PUMPS ONLY is a locked decision: no master relay, no leak/display-high/tank
    # floats. Any of these reappearing means someone merged reefnode blocks back in.
    src = open(_DOSINGNODE_YAML, encoding="utf-8").read()
    for forbidden in ("master_enable", "id: leak", "id: display_high",
                      "id: fresh_empty", "id: fresh2_empty", "id: waste_full",
                      "id: fresh2_pump"):
        assert forbidden not in src, (
            f"dosingnode YAML must not carry '{forbidden}' — Node 1 is pumps-only "
            "(MULTINODE_PIVOT_BRIEF §2, locked)"
        )
    # And the logger must be on native USB — UART0's pins drive the TMC2209.
    assert "hardware_uart: USB_CDC" in src, (
        "dosingnode logger must run on native USB (GP43/44 belong to the TMC2209)"
    )


def test_dosingnode_motion_is_serialised_and_trip_covers_the_stepper():
    # Lost INDEX feedback used to leave the stepper running forever, outside
    # the node's kill routine. Every entry point must use one bounded executor.
    src = open(_DOSINGNODE_YAML, encoding="utf-8").read()
    kill = src.split("  - id: kill_all_pumps\n", 1)[1].split("  - id: stop_stepper\n", 1)[0]
    assert "script.execute: stop_stepper" in kill
    stop = src.split("  - id: stop_stepper\n", 1)[1].split("  - id: stepper_watchdog\n", 1)[0]
    for action in ("script.stop: run_stepper", "script.stop: run_dose", "script.stop: stepper_watchdog", "id(kalk_driver).enable(false)"):
        assert action in stop, action
    motion = src.split("  - id: run_stepper\n", 1)[1].split("  - id: trip_lock\n", 1)[0]
    assert "mode: single" in motion and "!id(awc_locked)" in motion
    assert "id: stepper_watchdog" in motion and "has_reached_target()" in motion
    assert src.count("- stepper.set_target:") == 1, "prime, calibration and doses share the bounded executor"
    dose = src.split("  - id: run_dose\n", 1)[1].split("  - id: do_one_dose\n", 1)[0]
    assert "script.wait: run_stepper" in dose, "a dose stays busy until motion finishes"
    for guard in ("check_guards", "lf_check_guards"):
        body = src.split(f"  - id: {guard}\n", 1)[1].split("  - id:", 1)[0]
        assert "id(awc_locked)" in body and 'reason = "busy"' in body


def test_dosingnode_dependency_and_boot_configuration_are_reproducible():
    src = open(_DOSINGNODE_YAML, encoding="utf-8").read()
    assert re.search(r"github://slimcdk/esphome-custom-components@[0-9a-f]{40}", src)
    assert "ota:\n  - platform: esphome" in src
    stepper = src.split("\nstepper:\n", 1)[1].split("\nbutton:\n", 1)[0]
    assert "on_boot:" not in stepper, "TMC setup belongs to esphome.on_boot, not the driver schema"
    boot = src.split("\nesphome:\n", 1)[1].split("\nesp32:\n", 1)[0]
    assert "tmc2209.configure" in boot and "tmc2209.currents" in boot


# --- Dosing node: the OPTIONAL UPS 3S battery package ----------------------------
# Off by default. With its `packages:` line commented out the reference config must
# carry none of the battery block; with the line on it must pull in exactly the
# package file that sits beside it, on pins nothing else uses.

_UPS_PACKAGE = os.path.join(_ROOT, "docs", "manual", "dosingnode-ups3s-package.yaml")
_DOSINGNODE_DOC = os.path.join(_ROOT, "docs", "manual", "dosingnode-s3zero-design.md")
_UPS_ENTITY_NAMES = ("Battery Pack Voltage", "Battery Pack Current", "Battery Pack Power",
                     "Battery Level", "On Battery")
_ZERO_STRAPPING = {0, 3, 45, 46}


def _yaml_loader():
    import yaml

    class _Loader(yaml.SafeLoader):
        pass

    for tag in ("!lambda", "!secret", "!include"):
        _Loader.add_constructor(tag, lambda loader, node: loader.construct_scalar(node))
    return yaml, _Loader


def _load_yaml_text(text: str) -> dict:
    yaml, loader = _yaml_loader()
    return yaml.load(text, Loader=loader)


def _gpios(text: str) -> set[int]:
    return {int(n) for n in re.findall(r"\bGPIO(\d+)\b", text)}


def _uncomment_package_line(src: str) -> str:
    on = re.sub(r"^# (packages:)$", r"\1", src, flags=re.M)
    return re.sub(r"^#   (ups3s: !include .*)$", r"  \1", on, flags=re.M)


def test_dosingnode_battery_package_is_off_by_default():
    src = open(_DOSINGNODE_YAML, encoding="utf-8").read()
    cfg = _load_yaml_text(src)
    assert "packages" not in cfg, "the UPS package must stay commented out in the shipped reference"
    assert "i2c" not in cfg, "no I2C bus on the dosing node unless the UPS package is on"
    for item in cfg.get("sensor", []):
        assert item.get("platform") != "ina219", "ina219 belongs to the optional package"
    names = {i.get("name") for k in ("sensor", "binary_sensor") for i in cfg.get(k, [])}
    for name in _UPS_ENTITY_NAMES:
        assert name not in names, f"'{name}' is a battery entity and must not ship in the reference"
    live = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
    assert not ({7, 8} & _gpios(live)), "GPIO7/GPIO8 are spare unless the UPS package is on"


def test_dosingnode_reference_carries_the_commented_package_line_that_turns_it_on():
    src = open(_DOSINGNODE_YAML, encoding="utf-8").read()
    assert re.search(r"^# packages:\n#   ups3s: !include dosingnode-ups3s-package\.yaml$", src, re.M), (
        "the reference needs the commented-out two-line `packages:` switch for the UPS package"
    )
    cfg = _load_yaml_text(_uncomment_package_line(src))
    assert cfg.get("packages") == {"ups3s": "dosingnode-ups3s-package.yaml"}
    assert os.path.exists(os.path.join(os.path.dirname(_DOSINGNODE_YAML), cfg["packages"]["ups3s"]))


def test_dosingnode_battery_package_adds_only_the_documented_entities():
    cfg = _load_yaml_text(open(_UPS_PACKAGE, encoding="utf-8").read())
    assert set(cfg) == {"i2c", "sensor", "binary_sensor"}, "the package must not touch pumps, scripts or switches"
    ina = next(i for i in cfg["sensor"] if i["platform"] == "ina219")
    names = {ina[k]["name"] for k in ("bus_voltage", "current", "power")}
    names |= {i["name"] for i in cfg["sensor"] + cfg["binary_sensor"] if "name" in i}
    assert names == set(_UPS_ENTITY_NAMES)
    assert ina["address"] == 0x41 and cfg["i2c"][0]["frequency"] == "100kHz"
    level = next(i for i in cfg["sensor"] if i["platform"] == "copy")
    assert level["device_class"] == "battery" and level["unit_of_measurement"] == "%"
    assert level["filters"][0]["calibrate_linear"] == ["9.0 -> 0.0", "12.6 -> 100.0"]
    assert level["filters"][1]["clamp"] == {"min_value": 0, "max_value": 100}
    on_battery = cfg["binary_sensor"][0]
    assert "-0.05f" in on_battery["lambda"] and "get_raw_state()" in on_battery["lambda"]
    assert on_battery["filters"] == [{"delayed_on": "6s"}, {"delayed_off": "20s"}]


def test_dosingnode_battery_package_pins_are_free_and_safe():
    pkg = open(_UPS_PACKAGE, encoding="utf-8").read()
    cfg = _load_yaml_text(pkg)
    pins = {int(re.sub(r"\D", "", str(cfg["i2c"][0][k]))) for k in ("sda", "scl")}
    assert pins == {7, 8}
    ref = open(_DOSINGNODE_YAML, encoding="utf-8").read()
    live = "\n".join(l for l in ref.splitlines() if not l.lstrip().startswith("#"))
    assert not (pins & _gpios(live)), "the package's pins collide with a pin the reference uses"
    assert not (pins & _ZERO_STRAPPING), "never put the bus on a strapping pin"
    assert all(1 <= pin <= 13 for pin in pins), "the Zero only breaks out GP1-GP13 for spares"
    # Nothing in the pump logic may read the UPS: a dead INA219 must not change a pump decision.
    pump_logic = ref.split("\nsensor:\n", 1)[0]
    assert "ups_" not in pump_logic


def test_dosingnode_design_doc_documents_the_battery_package():
    doc = open(_DOSINGNODE_DOC, encoding="utf-8").read()
    for needle in ("dosingnode-ups3s-package.yaml", "| I²C SDA — *optional* | **7** |",
                   "| I²C SCL — *optional* | **8** |", "0x41", "J1", "pin 8", "pin 7",
                   "about 3.3 V", "pin 1", "No 3V3 or 5V wire", "below zero", "uncomment"):
        assert needle in doc, f"dosingnode-s3zero-design.md §6 should mention {needle!r}"


# --- Dosing node: the OPTIONAL water-change floats package ------------------------
# Off by default, on pins nothing else uses. The float names match the other AWC
# references, and each input reads "tripped" when its wire is cut.

_FLOATS_PACKAGE = os.path.join(_ROOT, "docs", "manual", "dosingnode-awc-floats-package.yaml")
_FLOAT_ENTITIES = {"AWC Fresh Reservoir Empty": 9, "AWC Waste Reservoir Full": 10}


def test_dosingnode_floats_package_is_off_by_default():
    src = open(_DOSINGNODE_YAML, encoding="utf-8").read()
    cfg = _load_yaml_text(src)
    assert "packages" not in cfg, "the floats package must stay commented out in the shipped reference"
    names = {i.get("name") for i in cfg.get("binary_sensor", [])}
    assert not (names & set(_FLOAT_ENTITIES)), "a float nobody fitted must not look like a working one"
    live = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
    assert not ({9, 10} & _gpios(live)), "GPIO9/GPIO10 are spare unless the floats package is on"
    blocked = {g["id"]: g for g in cfg["globals"] if g["id"] in ("awc_fill_blocked", "awc_drain_blocked")}
    assert len(blocked) == 2
    for g in blocked.values():
        assert g["initial_value"] == "false" and g["restore_value"] is False, "no package, no block"


def test_dosingnode_floats_package_turns_on_alone_or_with_the_battery():
    src = open(_DOSINGNODE_YAML, encoding="utf-8").read()
    alone = re.sub(r"^# (packages:)$", r"\1", src, flags=re.M)
    alone = re.sub(r"^#   (awc_floats: !include .*)$", r"  \1", alone, flags=re.M)
    assert _load_yaml_text(alone)["packages"] == {"awc_floats": "dosingnode-awc-floats-package.yaml"}
    both = _load_yaml_text(_uncomment_package_line(alone))["packages"]
    assert both == {"ups3s": "dosingnode-ups3s-package.yaml",
                    "awc_floats": "dosingnode-awc-floats-package.yaml"}
    for name in both.values():
        assert os.path.exists(os.path.join(os.path.dirname(_DOSINGNODE_YAML), name))


def test_dosingnode_floats_package_inputs_fail_safe_on_free_pins():
    text = open(_FLOATS_PACKAGE, encoding="utf-8").read()
    cfg = _load_yaml_text(text)
    assert set(cfg) == {"globals", "binary_sensor", "interval"}, "it must not replace a pump, script or switch"
    assert {b["name"]: int(b["pin"]["number"][4:]) for b in cfg["binary_sensor"]} == _FLOAT_ENTITIES
    for b in cfg["binary_sensor"]:
        # Pull-up and not inverted: an open contact (tripped, unplugged or cut) reads ON.
        assert b["platform"] == "gpio" and b["pin"]["mode"] == {"input": True, "pullup": True}
        assert "inverted" not in b["pin"] and b["device_class"] == "problem"
        assert b["filters"] == [{"delayed_on": "500ms"}, {"delayed_off": "5s"}]
    pins = set(_FLOAT_ENTITIES.values())
    ups = open(_UPS_PACKAGE, encoding="utf-8").read()
    assert not (pins & _gpios(ups)) and not (pins & _ZERO_STRAPPING) and all(1 <= p <= 13 for p in pins)
    reference = open(os.path.join(_ROOT, "docs", "manual", "awc-esphome-reference.yaml"), encoding="utf-8").read()
    for name in _FLOAT_ENTITIES:
        assert f'name: "{name}"' in reference, f"'{name}' should match the other AWC reference"


def test_dosingnode_design_doc_documents_the_floats_package():
    doc = open(_DOSINGNODE_DOC, encoding="utf-8").read()
    for needle in ("## 7. Optional: water-change floats", "dosingnode-awc-floats-package.yaml",
                   "*optional* | **9** |", "*optional* | **10** |", "closed while all is well",
                   "Never run 12 V", "180°", "about 10 s", *_FLOAT_ENTITIES):
        assert needle in doc, f"dosingnode-s3zero-design.md §7 should mention {needle!r}"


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