"""The `record_manual_reading` action, from its form to the saved result.

Its form offered a unit, a test kit, notes and an exact time, and its rules
refused all four, so a result with any of them filled in was never saved. The
handler read them all along, which is why calling it directly showed nothing.

Run standalone (no pytest needed):   python3 tests/test_manual_reading_service.py
"""

from __future__ import annotations

import ast
import os
import re
import sys
import time
from types import SimpleNamespace

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_COMPONENT = os.path.join(_ROOT, "custom_components", "openreef")

# A Home Assistant that is two hours ahead of UTC, so local time and UTC differ.
os.environ["TZ"] = "Etc/GMT-2"
time.tzset()

sys.path.insert(0, _HERE)
import _ha_stubs  # noqa: E402

_ha_stubs.install()

sys.path.insert(0, os.path.join(_ROOT, "custom_components"))
import openreef as integration  # noqa: E402
from _fake_ha import FakeEntry, FakeHass, run  # noqa: E402

CONF_SETTINGS = integration.CONF_SETTINGS


def _read(name: str) -> str:
    with open(os.path.join(_COMPONENT, name), encoding="utf-8") as handle:
        return handle.read()


def _forms() -> dict[str, set[str]]:
    """What each action's form offers, from services.yaml (no YAML library here)."""
    forms: dict[str, set[str]] = {}
    action, in_fields = "", False
    for line in _read("services.yaml").splitlines():
        if top := re.match(r"([a-z_]+):", line):
            action, in_fields = top[1], False
            forms[action] = set()
        elif re.match(r"  \S", line):
            in_fields = line.startswith("  fields:")
        elif in_fields and (field := re.match(r"    ([a-z_]+):\s*$", line)):
            forms[action].add(field[1])
    return forms


def _rules() -> dict[str, set[str]]:
    """What each action takes, from the schema it is registered with."""
    source = _read("__init__.py")
    schemas = {
        node.targets[0].id: {
            call.args[0].value for call in ast.walk(node.value)
            if isinstance(call, ast.Call) and getattr(call.func, "attr", "") in ("Required", "Optional")
        }
        for node in ast.parse(source).body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "").endswith("_SCHEMA")
    }
    return {
        getattr(integration, constant): schemas[schema]
        for constant, schema in re.findall(r"\((SERVICE_[A-Z_]+), _handle_\w+, (\w+_SCHEMA)", source)
    }


def _save(data: dict, settings: dict | None = None) -> dict:
    entry = FakeEntry(options={CONF_SETTINGS: settings or {}})
    run(integration._handle_record_manual_reading(FakeHass(entries=[entry]), SimpleNamespace(data=data)))
    saved = entry.options[CONF_SETTINGS]["manualReadings"][data["parameter"]]
    assert len(saved) == 1, saved
    return saved[0]


def _refused(data: dict, settings: dict | None = None) -> str:
    entry = FakeEntry(options={CONF_SETTINGS: settings or {}})
    try:
        run(integration._handle_record_manual_reading(FakeHass(entries=[entry]), SimpleNamespace(data=data)))
    except integration.ServiceValidationError as err:
        assert not entry.options[CONF_SETTINGS].get("manualReadings"), "refused, but written all the same"
        return str(err)
    raise AssertionError(f"{data} was saved")


def test_every_form_offers_exactly_what_its_action_takes():
    forms, rules = _forms(), _rules()
    assert len(rules) >= 10 and set(forms) == set(rules), (sorted(forms), sorted(rules))
    wrong = {name: (sorted(forms[name] - rules[name]), sorted(rules[name] - forms[name]))
             for name in forms if forms[name] != rules[name]}
    assert not wrong, f"(offered and refused, taken and not offered): {wrong}"


def test_everything_filled_in_is_kept():
    saved = _save({"parameter": "nitrate", "value": 5.0, "unit": "ppm", "source": "Salifert",
                   "notes": "after the water change", "timestamp": "2026-06-01T19:30:00Z"})
    assert {k: saved[k] for k in ("value", "unit", "source", "notes")} == {
        "value": 5.0, "unit": "ppm", "source": "Salifert", "notes": "after the water change"}
    assert integration._parse_datetime(saved["timestamp"]).isoformat() == "2026-06-01T19:30:00+00:00"


def test_only_the_number_is_still_enough():
    saved = _save({"parameter": "alkalinity", "value": 8.2})
    assert (saved["value"], saved["unit"], saved["source"], saved["notes"]) == (8.2, "dKH", "", "")
    age = integration.datetime.now(integration.timezone.utc) - integration._parse_datetime(saved["timestamp"])
    assert 0 <= age.total_seconds() < 60


def test_a_unit_that_means_the_same_is_saved_as_openreefs_own():
    for parameter, given, kept in (("nitrate", "mg/L", "ppm"), ("phosphate", "PPM", "ppm"), ("alkalinity", "dkh", "dKH"),
                                   ("temp", "C", "°C"), ("ph", "pH", ""), ("salinity", "PPT", "ppt")):
        assert _save({"parameter": parameter, "value": 20.0, "unit": given})["unit"] == kept, (parameter, given)
    # A tank whose own sensor is in another unit keeps to that one.
    fahrenheit = {"sensors": {"temp": {"unit": "°F"}}}
    assert _save({"parameter": "temp", "value": 78.0, "unit": "F"}, fahrenheit)["unit"] == "°F"
    _refused({"parameter": "temp", "value": 25.5, "unit": "°C"}, fahrenheit)


def test_a_unit_that_would_make_the_number_wrong_is_refused():
    # 40 ppb is 0.04 ppm. Saved as it stands it would be read as 40 ppm.
    said = _refused({"parameter": "phosphate", "value": 40.0, "unit": "ppb"})
    assert "ppm" in said and "ppb" in said, said
    for parameter, unit in (("alkalinity", "meq/L"), ("temp", "°F"), ("nitrate", "SG"), ("ph", "ppm"), ("calcium", "dKH")):
        _refused({"parameter": parameter, "value": 9.0, "unit": unit})


def test_salinity_as_specific_gravity():
    for unit in ("SG", "sg", "specific gravity"):
        saved = _save({"parameter": "salinity", "value": 1.0264, "unit": unit})
        assert abs(saved["value"] - 35.0) < 0.001 and saved["unit"] == "ppt" and saved["displayUnit"] == "SG"
    # A probe in another unit changes nothing: results are kept in ppt.
    probe = {"sensors": {"salinity": {"unit": "mS/cm"}}}
    assert _save({"parameter": "salinity", "value": 35.0, "unit": "ppt"}, probe)["unit"] == "ppt"
    _refused({"parameter": "salinity", "value": 53.0, "unit": "mS/cm"}, probe)
    # The panel refuses this too: 35 is no specific gravity.
    assert "1.0264" in _refused({"parameter": "salinity", "value": 35.0, "unit": "SG"})


def test_a_time_with_no_zone_is_home_assistants_own():
    for given in ("2026-06-01T21:30:00", "2026-06-01 21:30"):
        for field in ("timestamp", "date"):
            saved = _save({"parameter": "ph", "value": 8.1, field: given})
            assert integration._parse_datetime(saved["timestamp"]).isoformat() == "2026-06-01T19:30:00+00:00", (field, given)
    # A day by itself stays that day.
    assert _save({"parameter": "ph", "value": 8.1, "date": "2026-06-01"})["timestamp"] == "2026-06-01"
    # The exact time is the one that counts when both are there.
    both = _save({"parameter": "ph", "value": 8.1, "date": "2026-05-01", "timestamp": "2026-06-01T19:30:00Z"})
    assert both["timestamp"].startswith("2026-06-01")


def test_a_time_nobody_can_read_is_refused():
    # Kept, it would count as the oldest result there is.
    for given in ("yesterday", "01/06/2026", "19:30"):
        assert given in _refused({"parameter": "ph", "value": 8.1, "timestamp": given})
        _refused({"parameter": "ph", "value": 8.1, "date": given})


def _main() -> int:
    tests = sorted((name, obj) for name, obj in globals().items() if name.startswith("test_") and callable(obj))
    failed = []
    for name, fn in tests:
        try:
            fn()
            print(f"  PASS  {name}")
        except Exception as exc:  # noqa: BLE001 - report everything
            failed.append(name)
            print(f"  FAIL  {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - len(failed)}/{len(tests)} passed", "" if not failed else f"— FAILED: {', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(_main())
