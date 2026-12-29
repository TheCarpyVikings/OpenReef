"""First tests for OpenReef config migration / normalisation.

These exercise the REAL `_normalise_core_config` from the integration (with Home
Assistant + voluptuous stubbed out — see `_ha_stubs.py`), because that function is
what runs against a beta tester's existing config on every update. A regression
here could silently wipe mappings or crash setup.

Run standalone (no pytest needed):   python3 tests/test_config_migration.py
Or with pytest if installed:          pytest tests/
"""

from __future__ import annotations

import copy
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

sys.path.insert(0, _HERE)
import _ha_stubs  # noqa: E402

_ha_stubs.install()

sys.path.insert(0, os.path.join(_ROOT, "custom_components"))
import openreef as integration  # noqa: E402  (runs __init__.py with stubs installed)

normalise = integration._normalise_core_config
DEFAULTS = integration.DEFAULT_CORE_CONFIG
CURRENT_SCHEMA = integration.const.CORE_SCHEMA_VERSION
NAME = integration.NAME
TANK_PROFILES = set(integration.TANK_PROFILE_CHOICES)
SEARCH_LIMIT = integration.SEARCH_LIMIT


# --- structural sanity (catches a malformed default that would crash migration) ---

def test_schema_version_is_int_and_matches_defaults():
    assert isinstance(CURRENT_SCHEMA, int)
    assert DEFAULTS["schemaVersion"] == CURRENT_SCHEMA


def test_defaults_have_core_blocks():
    for key in ("tank", "sensors", "equipment", "dosing"):
        assert key in DEFAULTS, f"DEFAULT_CORE_CONFIG missing {key!r}"
    assert isinstance(DEFAULTS["sensors"], dict)


def test_entity_search_is_capped():
    # Targeted, capped entity search is a hard product rule.
    assert SEARCH_LIMIT == 10


# --- migration behaviour ---

def test_none_returns_full_defaults():
    result = normalise(None)
    assert isinstance(result, dict)
    assert result["schemaVersion"] == CURRENT_SCHEMA
    assert set(DEFAULTS).issubset(set(result))


def test_non_dict_returns_full_defaults():
    for junk in ("a string", 42, [1, 2, 3], True):
        result = normalise(junk)
        assert isinstance(result, dict)
        assert result["schemaVersion"] == CURRENT_SCHEMA


def test_empty_dict_gets_defaults_and_schema_version():
    result = normalise({})
    assert result["schemaVersion"] == CURRENT_SCHEMA
    # Additive deep-merge: every default top-level key is present.
    assert set(DEFAULTS).issubset(set(result))
    assert isinstance(result.get("dosing"), dict)


def test_old_config_migrates_and_preserves_data():
    old = {
        "schemaVersion": 24,  # pre-dosing/manual-tests era
        "tank": {"name": "  My Reef  ", "owner": "Reece", "profile": "sps"},
        "sensors": {"temp": {"entity_id": "sensor.tank_temp", "enabled": True}},
    }
    result = normalise(old)
    # Schema bumped to current...
    assert result["schemaVersion"] == CURRENT_SCHEMA
    # ...new blocks added without touching old data.
    assert "dosing" in result
    # User data preserved (name trimmed + capped, profile + mapping kept).
    assert result["tank"]["name"] == "My Reef"
    assert result["tank"]["owner"] == "Reece"
    assert result["tank"]["profile"] == "sps"
    assert result["sensors"]["temp"]["entity_id"] == "sensor.tank_temp"
    assert result["sensors"]["temp"]["enabled"] is True


def test_garbage_values_coerced_without_crashing():
    bad = {
        "schemaVersion": "not a number",
        "tank": {"name": 12345, "owner": ["nope"], "profile": "not_a_profile"},
        "sensors": "totally not a dict",
        "dosing": {"enabled": "yeah", "parameters": "broken"},
    }
    result = normalise(bad)  # must not raise
    assert isinstance(result, dict)
    assert result["schemaVersion"] == CURRENT_SCHEMA
    # Non-string name falls back to the product name.
    assert result["tank"]["name"] == NAME
    # Invalid profile normalised to a real choice.
    assert result["tank"]["profile"] in TANK_PROFILES
    # Sensors rebuilt into a dict regardless of the junk input.
    assert isinstance(result["sensors"], dict)
    assert isinstance(result.get("dosing"), dict)


def test_no_data_loss_for_mapped_enabled_sensor():
    cfg = {"sensors": {"alkalinity": {"entity_id": "sensor.trident_alk", "enabled": True}}}
    result = normalise(cfg)
    assert result["sensors"]["alkalinity"]["entity_id"] == "sensor.trident_alk"
    assert result["sensors"]["alkalinity"]["enabled"] is True


def test_disarmed_by_default_after_migration():
    # Safety: nothing should come out of migration armed unless explicitly set.
    result = normalise({"equipment": {"heater": {"label": "Heater"}}})
    heater = result["equipment"].get("heater", {})
    assert heater.get("armed", False) is False


def test_air_pump_profile_survives_migration():
    result = normalise({"equipment": {"air_pump": {"label": "Air Pump", "type": "air_pump"}}})
    pump = result["equipment"].get("air_pump", {})
    assert pump.get("type") == "air_pump"
    assert pump.get("armed", False) is False


def test_camera_mapping_survives_migration():
    cfg = {"cameras": {"display": {"label": "Display Tank", "entity_id": "camera.reef_display"}}}
    result = normalise(cfg)
    assert isinstance(result.get("cameras"), dict)
    cam = result["cameras"]["display"]
    assert cam["entity_id"] == "camera.reef_display"
    assert cam["label"] == "Display Tank"


def test_garbage_cameras_block_coerced():
    for junk in ("not a dict", 7, ["x"]):
        result = normalise({"cameras": junk})
        assert isinstance(result.get("cameras"), dict)  # never crashes / never a scalar
    # A non-dict camera entry is dropped, a label-less one is labelled by id.
    result = normalise({"cameras": {"a": "broken", "b": {"entity_id": "camera.x"}}})
    assert "a" not in result["cameras"]
    assert result["cameras"]["b"]["label"] == "b"
    assert result["cameras"]["b"]["entity_id"] == "camera.x"


def test_capture_block_defaults_injected():
    # A pre-camera-V2 config gains the capture block + empty captures list on migration.
    result = normalise({"schemaVersion": 32, "tank": {"name": "Reef"}})
    assert result["schemaVersion"] == CURRENT_SCHEMA
    capture = result.get("capture")
    assert isinstance(capture, dict)
    assert capture["enabled"] is False
    assert isinstance(capture["triggers"], dict)
    # Critical alerts default on; the noisier triggers default off.
    assert capture["triggers"]["criticalAlerts"] is True
    assert capture["triggers"]["modeChanges"] is False
    assert isinstance(result.get("captures"), list)


def test_capture_garbage_coerced_and_clamped():
    bad = {
        "capture": {
            "enabled": "yes",
            "durationSeconds": 99999,
            "lookbackSeconds": -5,
            "retention": 0,
            "cooldownSeconds": "nope",
            "cameraIds": "not a list",
            "triggers": "broken",
        },
        "captures": "totally not a list",
    }
    result = normalise(bad)  # must not raise
    capture = result["capture"]
    assert isinstance(capture, dict)
    assert capture["enabled"] is True
    # Numerics clamped into their valid ranges.
    assert 3 <= capture["durationSeconds"] <= 60
    assert capture["lookbackSeconds"] >= 0
    assert capture["retention"] >= 1
    assert isinstance(capture["cooldownSeconds"], int)
    assert capture["cameraIds"] == []
    assert isinstance(capture["triggers"], dict)
    assert isinstance(result["captures"], list)


def test_capture_camera_ids_filtered_to_real_cameras():
    cfg = {
        "cameras": {"display": {"entity_id": "camera.reef_display"}},
        "capture": {"cameraIds": ["display", "ghost_camera", 42]},
    }
    result = normalise(cfg)
    assert result["capture"]["cameraIds"] == ["display"]


def test_captures_list_truncated_to_max():
    MAX = integration.const.CAPTURE_MAX_RECORDS
    cfg = {"captures": [{"id": str(i)} for i in range(MAX + 25)]}
    result = normalise(cfg)
    assert len(result["captures"]) == MAX
    # Non-dict capture records are dropped without crashing.
    result2 = normalise({"captures": [{"id": "a"}, "junk", 7, {"id": "b"}]})
    assert [rec["id"] for rec in result2["captures"]] == ["a", "b"]


def test_idempotent():
    sample = {
        "schemaVersion": 24,
        "tank": {"name": "Reef", "profile": "mixed_reef"},
        "sensors": {"ph": {"entity_id": "sensor.ph", "enabled": True}},
    }
    once = normalise(copy.deepcopy(sample))
    twice = normalise(copy.deepcopy(once))
    assert once == twice, "normalisation is not stable across repeated runs"


def test_legacy_labs_config_routes_without_crash():
    # Old Labs-style configs go through the legacy converter.
    for legacy in ({"general": {}}, {"entities": {}}):
        result = normalise(legacy)
        assert isinstance(result, dict)
        assert "schemaVersion" in result


def test_timelapse_defaults_injected():
    result = normalise({})
    tl = result.get("timelapse")
    assert isinstance(tl, dict)
    assert tl["enabled"] is False
    assert tl["cadenceMinutes"] == 30
    assert isinstance(tl.get("retention"), dict)
    for key in ("detailDays", "dailyUntilDays", "weeklyUntilDays", "monthlyUntilDays"):
        assert key in tl["retention"]


def test_timelapse_garbage_coerced_and_clamped():
    bad = {
        "timelapse": {
            "enabled": "yes",
            "cadenceMinutes": 999999,
            "windowStart": "nope",
            "cameraId": 123,
            "retention": "broken",
        }
    }
    result = normalise(bad)  # must not raise
    tl = result["timelapse"]
    assert isinstance(tl, dict)
    assert tl["cadenceMinutes"] <= 1440          # clamped to the max cadence
    assert tl["windowStart"] == "08:00"          # invalid time falls back to default
    assert tl["cameraId"] == ""                  # non-str / unknown camera dropped
    assert isinstance(tl["retention"], dict)
    assert all(isinstance(v, int) for v in tl["retention"].values())


def test_timelapse_non_dict_block_coerced():
    for junk in ("a string", 7, ["x"], None):
        result = normalise({"timelapse": junk})
        assert isinstance(result.get("timelapse"), dict)


def test_overlay_defaults_injected():
    result = normalise({})
    overlay = result.get("overlay")
    assert isinstance(overlay, dict)
    assert overlay["enabled"] is False
    assert isinstance(overlay["stats"], list)
    assert "temp" in overlay["stats"]  # default survives the MVP-sensor filter
    assert overlay["position"] in ("top-left", "top-right", "bottom-left", "bottom-right")
    for key in ("showReefHealth", "showTankName", "showQuip"):
        assert isinstance(overlay[key], bool)


def test_overlay_garbage_coerced_and_filtered():
    bad = {
        "overlay": {
            "enabled": "yes",
            "stats": ["temp", "not_a_sensor", 5, "ph"],
            "position": "middle",
            "showAvatar": "nah",  # removed feature: stale key must be dropped
        }
    }
    result = normalise(bad)  # must not raise
    overlay = result["overlay"]
    assert overlay["enabled"] is True            # "yes" coerced to bool
    assert "not_a_sensor" not in overlay["stats"]  # unknown sensor dropped
    assert 5 not in overlay["stats"]               # non-str dropped
    assert overlay["stats"] == ["temp", "ph"]      # only real sensor ids, order kept
    assert overlay["position"] == "bottom-left"    # invalid corner -> default
    assert "showAvatar" not in overlay           # Reef Buddy avatar was removed


def test_overlay_non_dict_block_coerced():
    for junk in ("a string", 7, ["x"], None):
        result = normalise({"overlay": junk})
        assert isinstance(result.get("overlay"), dict)


def test_feedwatch_defaults_injected():
    result = normalise({})
    fw = result.get("feedWatch")
    assert isinstance(fw, dict)
    assert fw["enabled"] is False
    assert fw["cadenceSeconds"] == 10
    assert fw["retentionSessions"] == 25
    assert isinstance(result.get("feedSessions"), list)


def test_feedwatch_garbage_coerced_and_clamped():
    bad = {
        "feedWatch": {
            "enabled": "y",
            "cameraId": 1,
            "cadenceSeconds": 999,
            "retentionSessions": -5,
        }
    }
    result = normalise(bad)  # must not raise
    fw = result["feedWatch"]
    assert fw["enabled"] is True
    assert fw["cameraId"] == ""           # non-str / unknown camera dropped
    assert fw["cadenceSeconds"] == 60     # clamped to max
    assert fw["retentionSessions"] == 1   # clamped to min


def test_feedwatch_non_dict_and_sessions_truncated():
    for junk in ("a string", 7, ["x"], None):
        result = normalise({"feedWatch": junk})
        assert isinstance(result.get("feedWatch"), dict)
    sessions = [{"id": str(i)} for i in range(10)] + ["junk", 5]
    result = normalise({"feedWatch": {"retentionSessions": 3}, "feedSessions": sessions})
    assert len(result["feedSessions"]) == 3
    assert all(isinstance(s, dict) for s in result["feedSessions"])


def test_maintenance_defaults_seeded():
    result = normalise({})
    maintenance = result.get("maintenance")
    assert isinstance(maintenance, dict)
    assert maintenance["enabled"] is True
    assert maintenance["seeded"] is True
    assert len(maintenance["tasks"]) >= 10
    wc = maintenance["tasks"]["water_change"]
    assert wc["enabled"] is False and wc["builtin"] is True
    assert wc["cadenceDays"] == 7 and wc["criticalAfterDays"] == 14


def test_maintenance_deleted_builtin_stays_gone():
    # seeded already True + a list missing most builtins -> they're NOT re-added.
    cfg = {"maintenance": {"seeded": True, "tasks": {"water_change": {"label": "WC", "cadenceDays": 5, "enabled": True}}}}
    maintenance = normalise(cfg)["maintenance"]
    assert set(maintenance["tasks"].keys()) == {"water_change"}
    assert maintenance["tasks"]["water_change"]["cadenceDays"] == 5


def test_maintenance_custom_task_survives_and_clamps():
    cfg = {"maintenance": {"seeded": True, "tasks": {
        "uv": {"label": "UV bulb", "cadenceDays": 9999, "criticalAfterDays": 1, "enabled": True, "builtin": False},
    }}}
    task = normalise(cfg)["maintenance"]["tasks"]["uv"]
    assert task["label"] == "UV bulb" and task["builtin"] is False
    assert task["cadenceDays"] == 365            # clamped to max
    assert task["criticalAfterDays"] == 365      # forced >= cadence


def test_maintenance_completions_restricted_and_truncated():
    cap = integration.const.MAINTENANCE_COMPLETIONS_MAX
    cfg = {"maintenance": {"seeded": True,
        "tasks": {"wc": {"label": "WC", "enabled": True}},
        "completions": {
            "wc": [{"timestamp": f"2026-01-{(i % 28) + 1:02d}T00:00:00Z", "notes": "x"} for i in range(cap + 30)],
            "ghost": [{"timestamp": "2026-01-01T00:00:00Z"}],
        }}}
    completions = normalise(cfg)["maintenance"]["completions"]
    assert "ghost" not in completions        # completions for unknown tasks dropped
    assert len(completions["wc"]) == cap      # capped at MAINTENANCE_COMPLETIONS_MAX


def test_maintenance_garbage_block_coerced():
    for junk in ("a string", 7, ["x"], None):
        assert isinstance(normalise({"maintenance": junk}).get("maintenance"), dict)


# --- V2: reminders block + per-task schedule/notify/volume fields ------------

def test_maintenance_reminders_defaults_injected():
    reminders = normalise({})["maintenance"]["reminders"]
    assert reminders["enabled"] is True
    assert reminders["time"] == "09:00"
    assert reminders["notifyTarget"] == ""
    assert reminders["persistent"] is True


def test_maintenance_reminders_bad_time_defaults_and_trims():
    cfg = {"maintenance": {"seeded": True, "tasks": {}, "reminders": {
        "time": "9am", "notifyTarget": "  mobile_app_x  ", "persistent": False}}}
    reminders = normalise(cfg)["maintenance"]["reminders"]
    assert reminders["time"] == "09:00"                  # invalid HH:MM -> default
    assert reminders["notifyTarget"] == "mobile_app_x"   # trimmed
    assert reminders["persistent"] is False


def test_maintenance_task_schedule_fields_coerced():
    cfg = {"maintenance": {"seeded": True, "tasks": {"wc": {
        "label": "WC", "enabled": True,
        "scheduleMode": "weird",                # -> interval
        "scheduleDays": [5, 5, 9, "1", -2],     # dedup + clamp 0..6 -> [1, 5]
        "scheduleMonthDays": [1, 40, 15, 15],   # clamp 1..31 -> [1, 15]
        "notify": 0, "logsVolume": 1,
        "snoozedUntil": "not-a-date",           # -> None
    }}}}
    task = normalise(cfg)["maintenance"]["tasks"]["wc"]
    assert task["scheduleMode"] == "interval"
    assert task["scheduleDays"] == [1, 5]
    assert task["scheduleMonthDays"] == [1, 15]
    assert task["notify"] is False and task["logsVolume"] is True
    assert task["snoozedUntil"] is None


def test_maintenance_fixed_schedule_and_snooze_round_trip():
    when = "2026-06-10T09:00:00+00:00"
    cfg = {"maintenance": {"seeded": True, "tasks": {"wc": {
        "label": "WC", "enabled": True, "scheduleMode": "fixed", "scheduleDays": [5], "snoozedUntil": when}}}}
    task = normalise(cfg)["maintenance"]["tasks"]["wc"]
    assert task["scheduleMode"] == "fixed"
    assert task["scheduleDays"] == [5]
    assert task["snoozedUntil"] == when          # valid ISO kept


def test_maintenance_completion_volume_and_skip():
    cfg = {"maintenance": {"seeded": True,
        "tasks": {"wc": {"label": "WC", "enabled": True}},
        "completions": {"wc": [
            {"timestamp": "2026-01-01T00:00:00Z", "volume": 20.5, "volumeUnit": "L"},
            {"timestamp": "2026-01-02T00:00:00Z", "skipped": True},
            {"timestamp": "2026-01-03T00:00:00Z", "volume": "bad"},   # non-number -> dropped
        ]}}}
    entries = normalise(cfg)["maintenance"]["completions"]["wc"]
    assert entries[0]["volume"] == 20.5 and entries[0]["volumeUnit"] == "L"
    assert entries[1]["skipped"] is True
    assert "volume" not in entries[2]


def test_maintenance_completion_source_kept_only_for_awc():
    """The auto/manual distinction the panel renders is this one field surviving."""
    cfg = {"maintenance": {"seeded": True,
        "tasks": {"wc": {"label": "WC", "enabled": True}},
        "completions": {"wc": [
            {"timestamp": "2026-01-01T00:00:00Z", "volume": 5, "volumeUnit": "L", "source": "awc"},
            {"timestamp": "2026-01-02T00:00:00Z", "volume": 5, "volumeUnit": "L"},
            {"timestamp": "2026-01-03T00:00:00Z", "source": "made-up"},   # unknown -> dropped
        ]}}}
    entries = normalise(cfg)["maintenance"]["completions"]["wc"]
    assert entries[0]["source"] == "awc"
    assert "source" not in entries[1]      # hand-logged entries carry no source
    assert "source" not in entries[2]


def test_maintenance_log_awc_changes_defaults_on_and_coerces():
    assert normalise({})["maintenance"]["logAwcChanges"] is True
    cfg = {"maintenance": {"seeded": True, "tasks": {}, "logAwcChanges": False}}
    assert normalise(cfg)["maintenance"]["logAwcChanges"] is False


def test_maintenance_water_change_logs_volume_default():
    seeded = normalise({})["maintenance"]["tasks"]
    assert seeded["water_change"]["logsVolume"] is True
    assert seeded["clean_glass"]["logsVolume"] is False


# --- Reef Pulse (presentation/kiosk mode) ------------------------------------

def test_pulse_defaults_injected():
    pulse = normalise({})["pulse"]
    assert pulse["enabled"] is True
    assert pulse["showHealthRing"] is True
    assert pulse["showStats"] is True
    assert pulse["showTicker"] is True
    assert pulse["showMode"] is True
    assert pulse["showQuip"] is True
    assert pulse["showClock"] is True
    assert pulse["kioskAutoStart"] is False   # kiosk must be opt-in
    assert pulse["cameraId"] == ""


def test_pulse_garbage_block_coerced():
    for junk in ("a string", 7, ["x"], None):
        assert isinstance(normalise({"pulse": junk}).get("pulse"), dict)


def test_pulse_booleans_coerced_and_unknown_camera_cleared():
    cfg = {
        "pulse": {"enabled": 0, "showTicker": "", "kioskAutoStart": 1, "cameraId": "ghost"},
        "cameras": {"display": {"entity_id": "camera.tank", "label": "Display"}},
    }
    pulse = normalise(cfg)["pulse"]
    assert pulse["enabled"] is False
    assert pulse["showTicker"] is False
    assert pulse["kioskAutoStart"] is True
    assert pulse["cameraId"] == ""          # unknown camera id dropped


def test_pulse_known_camera_kept():
    cfg = {
        "pulse": {"cameraId": "display"},
        "cameras": {"display": {"entity_id": "camera.tank", "label": "Display"}},
    }
    assert normalise(cfg)["pulse"]["cameraId"] == "display"


def test_pulse_wall_defaults_injected():
    pulse = normalise({})["pulse"]
    assert pulse["backdrop"] == "auto"
    assert pulse["graphRange"] == "24h"
    assert pulse["showSparklines"] is True
    assert pulse["showCategories"] is True
    assert pulse["showEquipment"] is True
    assert pulse["showToday"] is True


def test_pulse_enums_validated():
    pulse = normalise({"pulse": {"backdrop": "hologram", "graphRange": "1y"}})["pulse"]
    assert pulse["backdrop"] == "auto"        # unknown -> default
    assert pulse["graphRange"] == "24h"
    pulse = normalise({"pulse": {"backdrop": "wall", "graphRange": "7d", "showToday": 0}})["pulse"]
    assert pulse["backdrop"] == "wall"        # valid values kept
    assert pulse["graphRange"] == "7d"
    assert pulse["showToday"] is False


def test_pulse_timelapse_backdrop_survives_save():
    # Regression: 0.7.7 shipped the Timelapse backdrop in the panel while this
    # whitelist still said auto/camera/wall — every save silently reverted the
    # user's choice to "auto".
    pulse = normalise({"pulse": {"backdrop": "timelapse", "timelapseStyle": "day"}})["pulse"]
    assert pulse["backdrop"] == "timelapse"
    assert pulse["timelapseStyle"] == "day"
    pulse = normalise({"pulse": {"timelapseStyle": "reverse"}})["pulse"]
    assert pulse["timelapseStyle"] == "growth"  # unknown -> default


def test_pulse_kiosk_fields_normalised():
    pulse = normalise({})["pulse"]
    assert pulse["showInsights"] is True
    assert pulse["showShare"] is True
    assert pulse["keepAwake"] is True
    assert pulse["nightDim"] is False         # dimming must be opt-in
    assert pulse["nightDimFrom"] == "22:00"
    assert pulse["nightDimTo"] == "07:00"
    assert pulse["nightDimLuxEntity"] == ""
    assert pulse["nightDimLuxThreshold"] == 10
    assert pulse["sizePreset"] == "normal"
    garbage = normalise({"pulse": {
        "nightDimFrom": "late", "nightDimTo": "7pm",
        "nightDimLuxEntity": 42, "nightDimLuxThreshold": -5,
        "sizePreset": "huge",
    }})["pulse"]
    assert garbage["nightDimFrom"] == "22:00"  # malformed time -> default
    assert garbage["nightDimTo"] == "07:00"
    assert garbage["nightDimLuxEntity"] == ""
    assert garbage["nightDimLuxThreshold"] == 10.0
    assert garbage["sizePreset"] == "normal"


def test_vision_defaults_added_to_older_config():
    """A v45 tester config gains the vision block, disabled, on upgrade."""
    config = normalise({"tank": {"name": "Ragnar"}})
    assert config["schemaVersion"] == DEFAULTS["schemaVersion"]
    vision = config["vision"]
    assert vision["enabled"] is False
    assert vision["topicPrefix"] == "frigate"
    assert vision["cameraName"] == ""
    assert vision["species"] == [] and vision["zones"] == []
    assert vision["surfaceZone"] == "surface"
    assert vision["alerts"] == {"missingFishHours": 0, "surfaceDistress": False}
    assert vision["feedReport"]["enabled"] is False
    assert config["visionReports"] == []
    assert config["visionSummary"] == {}


def test_vision_garbage_clamped():
    """Corrupted vision values normalise to safe defaults instead of crashing."""
    config = normalise({"vision": "corrupt", "visionReports": "nope", "visionSummary": 7})
    assert config["vision"]["enabled"] is False
    assert config["visionReports"] == [] and config["visionSummary"] == {}
    config = normalise(
        {
            "vision": {
                "enabled": 1,
                "topicPrefix": "  /frigate/  ",
                "cameraName": 42,
                "species": ["clownfish", "clownfish", 3, "  wrasse  ", ""],
                "zones": "anemone",
                "surfaceZone": 42,
                "alerts": {"missingFishHours": 99999, "surfaceDistress": "yes"},
                "feedReport": {"windowSeconds": 5, "enabled": "on"},
            },
            "visionReports": [{"ok": True}, "junk", {"ok": 2}],
        }
    )
    vision = config["vision"]
    assert vision["enabled"] is True
    assert vision["topicPrefix"] == "frigate"          # stripped of slashes/space
    assert vision["cameraName"] == ""                  # non-string dropped
    assert vision["species"] == ["clownfish", "wrasse"]  # deduped, trimmed, non-strings out
    assert vision["zones"] == []                       # non-list -> empty
    assert vision["surfaceZone"] == "surface"          # non-string -> default
    assert vision["alerts"]["missingFishHours"] == 168  # clamped to a week
    assert vision["alerts"]["surfaceDistress"] is True
    assert vision["feedReport"]["windowSeconds"] == 30  # clamped to minimum
    assert config["visionReports"] == [{"ok": True}, {"ok": 2}]  # dicts only


# --- living tank diagram block ---

def test_diagram_defaults_injected():
    config = normalise({})
    assert config["diagram"] == {
        "systemType": "sump", "allowControls": True, "layout": {},
        "scape": "island", "showAlerts": True, "showReadings": True,
    }


def test_diagram_scape_whitelisted():
    config = normalise({"diagram": {"scape": "arch"}})
    assert config["diagram"]["scape"] == "arch"
    config = normalise({"diagram": {"scape": "twinpeaks"}})
    assert config["diagram"]["scape"] == "twinpeaks"
    config = normalise({"diagram": {"scape": "atlantis"}})
    assert config["diagram"]["scape"] == "island"


def test_diagram_garbage_coerced():
    """Corrupted diagram values normalise to safe defaults instead of crashing."""
    config = normalise({"diagram": "corrupt"})
    assert config["diagram"]["systemType"] == "sump"
    config = normalise({"diagram": {"systemType": "hob", "allowControls": 0, "layout": []}})
    diagram = config["diagram"]
    assert diagram["systemType"] == "sump"            # unknown type -> default
    assert diagram["allowControls"] is False          # truthiness coerced to bool
    assert diagram["layout"] == {}                    # non-dict -> empty


def test_diagram_layout_filtered_to_safe_slugs():
    config = normalise({"diagram": {"systemType": "aio", "layout": {
        "wm:wave_l": "glassC",                        # good
        "heater": "weir",                             # good
        "<script>": "glassL",                         # bad key out
        "doser": "right shelf",                       # space in value -> out
        "x" * 80: "glassL",                           # oversized key -> out
        42: "glassL",                                 # non-string key -> out
    }}})
    layout = config["diagram"]["layout"]
    assert layout == {"wm:wave_l": "glassC", "heater": "weir"}
    assert config["diagram"]["systemType"] == "aio"


def test_pulse_allow_modes_survives_a_save():
    """Changing mode from the wall is opt-OUT, and the choice must persist.

    The panel and this whitelist have to stay in lockstep: a pulse field the
    normaliser does not know about is dropped on every save, which is exactly
    how the timelapse backdrop used to revert the moment you pressed Save.
    """
    assert normalise({})["pulse"]["allowModes"] is True
    off = normalise({"pulse": {"allowModes": False}})["pulse"]
    assert off["allowModes"] is False, "turning wall mode changes off must survive a save"
    # Re-normalising a stored config must not resurrect the default.
    assert normalise({"pulse": off})["pulse"]["allowModes"] is False
    assert normalise({"pulse": {"allowModes": "yes"}})["pulse"]["allowModes"] is True


def test_pulse_backdrop_accepts_diagram():
    config = normalise({"pulse": {"backdrop": "diagram"}})
    assert config["pulse"]["backdrop"] == "diagram"
    config = normalise({"pulse": {"backdrop": "hologram"}})
    assert config["pulse"]["backdrop"] == "auto"


# --- Reef Layer livestock block ---

def test_livestock_defaults_injected():
    config = normalise({})
    live = config["livestock"]
    assert live["corals"] == {} and live["checkins"] == {} and live["feeds"] == {}
    # The coral diary's knobs (0.7.192) come clamped, and the one-shot NPS
    # tick-list migration is marked done on an empty config.
    assert live["settings"] == {"remind": True, "feedRemind": True, "arrivalDays": 30,
                                "arrivalCadenceDays": 3, "photoCap": 24}
    assert live["npsMigrated"] is True


def test_livestock_entries_kept_and_coerced():
    """Good corals survive intact; unknown species/colours coerce to defaults."""
    config = normalise({"livestock": {"corals": {
        "torchy": {"name": "Golden torch", "species": "torch", "colour": "gold", "addedAt": "2026-07-06"},
        "mystery": {"name": "X" * 90, "species": "kraken", "colour": "octarine", "addedAt": 12345},
    }}})
    corals = config["livestock"]["corals"]
    torchy = corals["torchy"]
    assert {k: torchy[k] for k in ("name", "species", "colour", "addedAt", "notes", "photoUrl")} == {
        "name": "Golden torch", "species": "torch", "colour": "gold", "addedAt": "2026-07-06",
        "notes": "", "photoUrl": "",
    }
    # The diary fields (0.7.192) arrive with their honest defaults: active,
    # no override on either cadence, no baseline until the first look.
    assert torchy["status"] == "active" and torchy["npsId"] == "" and torchy["taxon"] == ""
    assert torchy["checkCadenceDays"] is None and torchy["feedCadenceDays"] is None
    assert torchy["baseline"] == {"colour": None, "extension": None, "notes": ""}
    assert torchy["photos"] == [] and torchy["paid"] is None
    assert corals["mystery"]["species"] == "zoa"          # unknown species -> default
    assert corals["mystery"]["colour"] == "purple"        # unknown colour -> default
    assert len(corals["mystery"]["name"]) == 48           # name truncated
    assert corals["mystery"]["addedAt"] == "12345"        # stringified, bounded


def test_livestock_new_species_and_notes_photo():
    """Slice-3 species pass the whitelist; notes truncate; photo URLs must be
    a local path or http(s) — javascript: and friends are stripped."""
    config = normalise({"livestock": {"corals": {
        "ham": {"species": "hammer", "colour": "green", "notes": "N" * 900, "photoUrl": "/local/corals/ham.jpg"},
        "xen": {"species": "xenia", "photoUrl": "https://example.org/x.jpg"},
        "bad": {"species": "toadstool", "photoUrl": "javascript:alert(1)"},
    }}})
    corals = config["livestock"]["corals"]
    assert corals["ham"]["species"] == "hammer"
    assert len(corals["ham"]["notes"]) == 500
    assert corals["ham"]["photoUrl"] == "/local/corals/ham.jpg"
    assert corals["xen"]["species"] == "xenia"
    assert corals["xen"]["photoUrl"] == "https://example.org/x.jpg"
    assert corals["bad"]["photoUrl"] == ""


def test_livestock_garbage_dropped():
    """Corrupt shapes and hostile ids never crash and never survive."""
    config = normalise({"livestock": "corrupt"})
    assert config["livestock"]["corals"] == {}
    config = normalise({"livestock": {"corals": {
        "<script>": {"species": "zoa"},                   # bad id out
        "ok": "not-a-dict",                               # non-dict entry out
        "fine": {"species": "brain", "colour": "red"},
    }}})
    corals = config["livestock"]["corals"]
    assert set(corals) == {"fine"}
    assert corals["fine"]["species"] == "brain"


def test_livestock_capped_at_sixty():
    """The registry (the diary) holds 60; the rockwork still draws 16 —
    that cap is the panel's (_diagramCorals), pinned in test_panel_corals."""
    raw = {f"c{i}": {"species": "zoa"} for i in range(80)}
    config = normalise({"livestock": {"corals": raw}})
    assert len(config["livestock"]["corals"]) == 60


def test_livestock_diary_fields_clamped_and_ledgers_follow_their_coral():
    """Status words, cadence overrides, the baseline and both ledgers are
    clamped; a ledger whose coral is gone goes with it (0.7.192)."""
    config = normalise({"livestock": {
        "corals": {
            "sc": {"species": "scoly", "status": "lost", "statusAt": "2026-09-01T10:00:00+00:00",
                   "statusNote": "N" * 400, "checkCadenceDays": "9", "feedCadenceDays": 0,
                   "baseline": {"colour": 9, "extension": 2, "notes": "x"}, "paid": "45.5",
                   "npsId": "not-a-species", "taxon": "T" * 100},
            "bad": {"species": "zoa", "status": "eaten", "checkCadenceDays": "lots"},
        },
        "checkins": {
            "sc": [{"at": "2026-09-10T12:00:00+00:00", "extension": 7, "tissue": "melting", "colour": 3,
                    "pests": "confirmed", "neighbours": ["stung", "bogus"], "sizeMm": "40", "score": 250},
                   {"at": "not a stamp"}, "junk"],
            "ghost": [{"at": "2026-09-10T12:00:00+00:00"}],
        },
        "feeds": {"sc": [{"at": "2026-09-11T18:00:00+00:00", "ml": "2", "response": "took", "food": "mysis"}]},
    }})
    live = config["livestock"]
    sc = live["corals"]["sc"]
    assert sc["status"] == "lost" and sc["statusAt"] == "2026-09-01T10:00:00+00:00" and len(sc["statusNote"]) == 300
    assert sc["checkCadenceDays"] == 9 and sc["feedCadenceDays"] == 0
    assert sc["baseline"] == {"colour": None, "extension": 2, "notes": "x"}
    assert sc["paid"] == 45.5 and sc["npsId"] == "" and len(sc["taxon"]) == 80
    assert live["corals"]["bad"]["status"] == "active" and live["corals"]["bad"]["checkCadenceDays"] is None
    assert list(live["checkins"]) == ["sc"] and len(live["checkins"]["sc"]) == 1
    row = live["checkins"]["sc"][0]
    assert row["extension"] is None and row["tissue"] == "intact" and row["colour"] == 3
    assert row["pests"] == "confirmed" and row["neighbours"] == ["stung"] and row["sizeMm"] == 40.0 and row["score"] is None
    assert live["feeds"]["sc"][0] == {"at": "2026-09-11T18:00:00+00:00", "productId": "", "food": "mysis",
                                      "ml": 2.0, "response": "took", "undoneAt": None}
    assert "ghost" not in live["checkins"]


def test_livestock_migrates_the_nps_tick_list_once_and_derives_it_after():
    """The NPS species tick-list becomes one diary entry per id (npsId), once;
    from then on nps.species is READ from the registry — removing the coral
    unticks the species, and a stale list can never resurrect it."""
    config = normalise({"nps": {"enabled": True, "species": ["tubastraea", "gorgonian_easy", "nope"]}})
    corals = config["livestock"]["corals"]
    assert {c["npsId"] for c in corals.values()} == {"tubastraea", "gorgonian_easy"}
    sun = corals["nps_tubastraea"]
    # 0.7.193: the library id is itself a catalogue species (drawn as a sun coral).
    assert sun["species"] == "tubastraea" and sun["name"].startswith("Sun coral") and sun["status"] == "active"
    assert config["nps"]["species"] == ["tubastraea", "gorgonian_easy"]
    assert config["livestock"]["npsMigrated"] is True
    # Idempotent: a second pass adds nothing.
    again = normalise(config)
    assert set(again["livestock"]["corals"]) == set(corals)
    # Remove the sun coral: the species is gone, and the stale list stays gone.
    del again["livestock"]["corals"]["nps_tubastraea"]
    third = normalise(again)
    assert third["nps"]["species"] == ["gorgonian_easy"]
    assert "nps_tubastraea" not in third["livestock"]["corals"]
    # A lost coral is no longer a ticked species either.
    third["livestock"]["corals"]["nps_gorgonian_easy"]["status"] = "lost"
    assert normalise(third)["nps"]["species"] == []


# --- test results: a full history lets the oldest go, never the newest ---------

def _results(count, start="2026-01-01"):
    from datetime import date, timedelta
    first = date.fromisoformat(start)
    return [{"id": f"r{n}", "timestamp": f"{(first + timedelta(days=n)).isoformat()}T09:00:00+00:00",
             "value": 8.0} for n in range(count)]


def _kept_ids(readings):
    kept = normalise({"manualReadings": {"alkalinity": readings}})["manualReadings"]["alkalinity"]
    return [entry["id"] for entry in kept]


def test_a_new_result_is_kept_when_the_history_is_full():
    # The panel and the record_manual_reading service both add the new result
    # at the end. The first 250 were kept, so the 251st was thrown away.
    new = {"id": "new", "timestamp": "2027-06-01T09:00:00+00:00", "value": 8.4}
    full = _results(250)
    kept = _kept_ids([*full, new])
    assert len(kept) == 250 and "new" in kept
    assert "r0" not in kept and "r1" in kept                    # the oldest one went
    # The panel saves its own list newest first, then adds the new one.
    kept = _kept_ids([*reversed(full), new])
    assert len(kept) == 250 and "new" in kept and "r0" not in kept


def test_results_under_the_limit_keep_their_order():
    rows = _results(3)
    assert _kept_ids([rows[2], rows[0], rows[1]]) == ["r2", "r0", "r1"]


def test_full_history_sorts_by_time_not_by_text():
    # A bare date, a Z stamp and an offset stamp are all real inputs, and an
    # unreadable one must be the first to go rather than stop the load.
    full = _results(248)
    odd = [{"id": "date", "timestamp": "2027-06-01", "value": 8.0},
           {"id": "zulu", "timestamp": "2027-06-02T09:00:00Z", "value": 8.0},
           {"id": "junk", "timestamp": "zzz", "value": 8.0},
           {"id": "edge", "timestamp": "0001-01-01T00:00:00+05:00", "value": 8.0}]
    kept = _kept_ids([*odd, *full])
    assert len(kept) == 250
    assert "date" in kept and "zulu" in kept
    assert "junk" not in kept and "edge" not in kept


def test_a_result_that_cannot_be_read_takes_no_place():
    full = _results(250)
    assert _kept_ids([{"id": "bad", "timestamp": "2027-01-01", "value": "?"}, *full]) == [
        entry["id"] for entry in full]


# --- tiny standalone runner (so this works without pytest installed) ---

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
        except Exception as exc:  # noqa: BLE001 - report everything
            failed.append(name)
            print(f"  FAIL  {name}: {type(exc).__name__}: {exc}")
    print(f"\n{passed}/{len(tests)} passed", "" if not failed else f"— FAILED: {', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(_main())
