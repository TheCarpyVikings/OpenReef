"""Reef Health: the 0-100 score as plain maths, with no Home Assistant imports.

The panel works the same score out in JavaScript (``_reefHealthScore`` in
``frontend/openreef-panel.js``). The two must always agree, so this is a port
and not a second opinion: the order losses are booked in, the wording, and
JavaScript's rounding are all kept. ``tests/test_health.py`` runs both over the
same tanks. Change one and you have to change the other.

``health_monitor.py`` reads the states and the history that go in.
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterator, Mapping
from datetime import date, datetime, timezone, tzinfo
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

CATEGORIES = ("life", "stability", "chemistry", "equipment", "maintenance", "confidence")
DEFAULT_PROFILE = "mixed_reef"
WEIGHTS = {
    "fish_only_fowlr": {"life": 0.35, "stability": 0.15, "chemistry": 0.10, "equipment": 0.25, "maintenance": 0.08, "confidence": 0.07},
    "soft_coral": {"life": 0.32, "stability": 0.18, "chemistry": 0.14, "equipment": 0.20, "maintenance": 0.08, "confidence": 0.08},
    "lps": {"life": 0.30, "stability": 0.20, "chemistry": 0.18, "equipment": 0.18, "maintenance": 0.07, "confidence": 0.07},
    "sps": {"life": 0.25, "stability": 0.28, "chemistry": 0.25, "equipment": 0.12, "maintenance": 0.05, "confidence": 0.05},
    "mixed_reef": {"life": 0.28, "stability": 0.22, "chemistry": 0.20, "equipment": 0.18, "maintenance": 0.07, "confidence": 0.05},
    "anemone_dominant": {"life": 0.32, "stability": 0.24, "chemistry": 0.12, "equipment": 0.20, "maintenance": 0.06, "confidence": 0.06},
}
TREND_MULTIPLIER = {
    "fish_only_fowlr": 1.25, "soft_coral": 1.15, "lps": 1, "mixed_reef": 1, "anemone_dominant": 0.9, "sps": 0.75,
}
# kind, category, warning/critical limits, points lost. A sensor with no rule
# is context: worth showing, never scored.
TREND_RULES: dict[str, dict[str, Any]] = {
    "temp": {"kind": "temperature", "category": "stability", "swing": (1.5, 2.5), "delta": (0.8, 1.5), "points": (5, 12)},
    "ph": {"kind": "envelope", "category": "chemistry", "avg": (0.12, 0.25), "envelope": (0.18, 0.35), "points": (5, 10)},
    "salinity": {"kind": "baseline", "category": "chemistry", "avg": (0.7, 1.5), "points": (8, 18)},
    "alkalinity": {"kind": "baseline", "category": "chemistry", "avg": (0.35, 0.7), "points": (10, 20)},
    "calcium": {"kind": "baseline", "category": "chemistry", "avg": (30, 60), "points": (5, 10)},
    "magnesium": {"kind": "baseline", "category": "chemistry", "avg": (60, 120), "points": (5, 10)},
    "nitrate": {"kind": "slow", "category": "chemistry", "avg": (5, 10), "relative": (0.5, 1), "points": (4, 8)},
    "phosphate": {"kind": "slow", "category": "chemistry", "avg": (0.05, 0.1), "relative": (0.75, 1.5), "points": (4, 8)},
    "dissolved_oxygen": {"kind": "baseline", "category": "life", "avg": (1, 2), "points": (8, 16)},
}
EQUIPMENT_PROFILES = ("return_pump", "display_wavemaker", "flow_pump", "air_pump", "heater", "skimmer", "ato",
                      "lighting", "doser", "filtration", "uv", "ozone", "other")
EQUIPMENT_WORDS = (
    ("display_wavemaker", ("wave", "wavemaker", "powerhead", "gyre")),
    ("air_pump", ("air pump", "airpump", "aerator")),
    ("return_pump", ("return",)),
    ("heater", ("heater", "chiller")),
    ("skimmer", ("skimmer",)),
    ("ato", ("ato", "top off", "rodi")),
    ("lighting", ("light", "kessil", "hydra")),
    ("doser", ("doser", "dosing")),
    ("filtration", ("filter", "reactor")),
    ("flow_pump", ("pump",)),
)
BINARY_ACTIVE = frozenset(("on", "wet", "detected", "leaking", "leak", "flood", "problem", "unsafe", "active",
                           "high", "low", "1", "true"))
BINARY_CLEAR = frozenset(("off", "dry", "clear", "safe", "ok", "normal", "inactive", "closed", "0", "false"))
MODES = {"running": "Running", "feed": "Feed", "maintenance": "Maintenance"}
MANUAL_TESTS = {
    "alkalinity": "Alkalinity", "calcium": "Calcium", "magnesium": "Magnesium", "nitrate": "Nitrate",
    "phosphate": "Phosphate", "salinity": "Salinity", "ph": "pH Level", "temp": "Display Tank Temperature",
}
MANUAL_CADENCE_DAYS = {
    "fish_only_fowlr": {"alkalinity": 30, "calcium": 30, "magnesium": 60, "nitrate": 14, "phosphate": 30, "salinity": 14, "ph": 30, "temp": 7},
    "soft_coral": {"alkalinity": 7, "calcium": 21, "magnesium": 30, "nitrate": 14, "phosphate": 14, "salinity": 7, "ph": 30, "temp": 7},
    "lps": {"alkalinity": 7, "calcium": 14, "magnesium": 30, "nitrate": 7, "phosphate": 7, "salinity": 7, "ph": 21, "temp": 7},
    "sps": {"alkalinity": 3, "calcium": 7, "magnesium": 14, "nitrate": 7, "phosphate": 7, "salinity": 7, "ph": 14, "temp": 7},
    "mixed_reef": {"alkalinity": 4, "calcium": 14, "magnesium": 21, "nitrate": 7, "phosphate": 7, "salinity": 7, "ph": 21, "temp": 7},
    "anemone_dominant": {"alkalinity": 14, "calcium": 21, "magnesium": 30, "nitrate": 7, "phosphate": 7, "salinity": 7, "ph": 14, "temp": 7},
}
HISTORY_POINTS_MAX = 180
STATISTICS_POINTS_MAX = 220


# --- JavaScript's numbers ----------------------------------------------------

_FLOAT = re.compile(r"\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)")


def js_round(value: float) -> int:
    """``Math.round``: a half goes up. Python's ``round`` sends it to the even number."""
    whole = math.floor(value)
    return whole + 1 if value - whole >= 0.5 else whole


def fixed(value: float, digits: int) -> str:
    """``Number.toFixed``: a half goes away from zero, judged on the exact binary value."""
    if not math.isfinite(value):
        return "--"
    return str(Decimal(value or 0.0).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))


def parse_float(value: Any) -> float | None:
    """``Number.parseFloat``: the leading number of a state, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    match = _FLOAT.match(value) if isinstance(value, str) else None
    number = float(match.group(1)) if match else math.nan
    return number if math.isfinite(number) else None


def to_number(value: Any) -> float:
    """``Number(value)`` for the settings a keeper can type. NaN when it isn't one."""
    if value is None or value == "":
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


def _text(value: Any) -> str:
    """A setting inside a sentence, the way a template string prints it."""
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    return str(value)


def _entries(items: Any) -> list[tuple[str, dict[str, Any]]]:
    """``Object.entries``: whole-number keys come first, in order."""
    if not isinstance(items, Mapping):
        return []
    rows = [(str(key), item) for key, item in items.items() if isinstance(item, Mapping)]
    numeric = [row for row in rows if re.fullmatch(r"0|[1-9]\d{0,8}", row[0])]
    if not numeric:
        return rows
    return sorted(numeric, key=lambda row: int(row[0])) + [row for row in rows if row not in numeric]


def parse_time(value: Any, tz: tzinfo) -> datetime | None:
    """``Date.parse``: a bare date is UTC, a time without an offset is local."""
    if not isinstance(value, str) or not value:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=tz)


# --- what the settings say ---------------------------------------------------

def tank_profile(config: Mapping[str, Any]) -> str:
    profile = (config.get("tank") or {}).get("profile")
    return profile if profile in WEIGHTS else DEFAULT_PROFILE


def equipment_profile(item_id: str, item: Mapping[str, Any]) -> str:
    if item.get("type") in EQUIPMENT_PROFILES:
        return item["type"]
    if item.get("displayWavemaker"):
        return "display_wavemaker"
    text = f"{item_id} {item.get('label') or ''}".lower()
    return next((profile for profile, words in EQUIPMENT_WORDS if any(word in text for word in words)), "other")


def _mode(config: Mapping[str, Any]) -> tuple[str, str]:
    """The active mode and its name. An id nobody defines any more is Running."""
    active = (config.get("mode") or {}).get("active") or "running"
    custom = config.get("customModes")
    known = {**MODES, **{mode["id"]: mode["id"] for mode in (custom if isinstance(custom, list) else [])
                         if isinstance(mode, Mapping) and isinstance(mode.get("id"), str) and mode["id"] not in MODES}}
    if active not in known:
        active = "running"
    label = ((config.get("modeSettings") or {}).get(active) or {}).get("label")
    return active, label.strip() if isinstance(label, str) and label.strip() else known[active]


def mode_name(config: Mapping[str, Any]) -> str:
    return _mode(config)[1]


def sensor_digits(sensor_id: str) -> int:
    """The decimals the panel shows."""
    if sensor_id in ("ph", "alkalinity", "nitrate", "dissolved_oxygen"):
        return 2
    if sensor_id == "phosphate":
        return 3
    return 0 if sensor_id in ("orp", "calcium", "magnesium", "co2", "flow", "par") else 1


def _sensor_category(sensor_id: str, sensor: Mapping[str, Any]) -> str:
    if sensor_id in ("temp", "dissolved_oxygen"):
        return "life"
    group = sensor.get("group")
    if group == "chemistry":
        return "chemistry"
    return "stability" if group in ("flow", "lighting", "room", "sump", "water") else "confidence"


# --- trends ------------------------------------------------------------------

def _row_time(row: Mapping[str, Any]) -> float | None:
    """A recorder row's time in milliseconds."""
    raw = next((row[key] for key in ("start", "end", "last_updated", "last_changed", "lu", "lc")
                if row.get(key) is not None), None)
    if isinstance(raw, datetime):
        return raw.timestamp() * 1000
    if isinstance(raw, str):
        parsed = parse_time(raw, timezone.utc)
        return parsed.timestamp() * 1000 if parsed else None
    if isinstance(raw, (int, float)):
        return raw * 1000 if raw < 100000000000 else raw
    return None


def _points(rows: Any, fields: tuple[str, ...], limit: int) -> list[dict[str, float]]:
    points = []
    for row in rows or []:
        at = _row_time(row)
        value = parse_float(next((row[key] for key in fields if row.get(key) is not None), None))
        if at is not None and value is not None:
            points.append({"time": at, "value": value})
    points.sort(key=lambda point: point["time"])
    if len(points) <= limit:
        return points
    step = (len(points) - 1) / (limit - 1)
    return [points[js_round(index * step)] for index in range(limit)]


def statistics_points(rows: Any) -> list[dict[str, float]]:
    return _points(rows, ("mean", "state", "max", "min"), STATISTICS_POINTS_MAX)


def history_points(rows: Any) -> list[dict[str, float]]:
    return _points(rows, ("state", "s"), HISTORY_POINTS_MAX)


def trend_days(points: list[dict[str, float]]) -> list[dict[str, float]]:
    """Average, low and high for each UTC day, oldest first."""
    buckets: dict[str, list[float]] = {}
    for point in points:
        day = datetime.fromtimestamp(point["time"] / 1000, timezone.utc).date().isoformat()
        buckets.setdefault(day, []).append(point["value"])
    return [{"avg": _average(values), "low": min(values), "high": max(values)}
            for _day, values in sorted(buckets.items())]


def _average(values: list[float]) -> float:
    total = 0.0
    for value in values:        # not sum(): it corrects rounding error that JavaScript keeps
        total += value
    return total / len(values) if values else 0.0


def learning(sensor_id: str, sensor: Mapping[str, Any],
             detail: str = "OpenReef needs more history before judging this trend.") -> dict[str, Any]:
    return {"status": "learning", "group": "learning", "category": _sensor_category(sensor_id, sensor),
            "penalty": 0, "affectsScore": False,
            "label": f"{sensor.get('label') or sensor_id} trend learning", "detail": detail}


def _grade_drift(checks: tuple[tuple[float, tuple[float, float]], ...], scale: float) -> str:
    if any(value >= limits[1] * scale for value, limits in checks):
        return "critical"
    return "warning" if any(value >= limits[0] * scale for value, limits in checks) else "ok"


def analyse_trend(sensor_id: str, sensor: Mapping[str, Any], points: list[dict[str, float]],
                  days_read: str, profile: str) -> dict[str, Any]:
    """Judge one sensor's history. ``days_read`` is "24h" or "7d"."""
    if len(points) < 4:
        return learning(sensor_id, sensor)
    rule = TREND_RULES.get(sensor_id)
    unit = f" {sensor['unit']}" if sensor.get("unit") else ""
    digits = sensor_digits(sensor_id)
    values = [point["value"] for point in points]
    delta = abs(values[-1] - values[0])
    swing = max(values) - min(values)
    direction = "up" if values[-1] >= values[0] else "down"
    prefix = "7 days" if days_read == "7d" else "24 hours"

    def say(value: float) -> str:
        return f"{fixed(value, digits)}{unit}"

    def result(status: str, detail: str) -> dict[str, Any]:
        name = sensor.get("label") or sensor_id
        if rule is None or status == "ok":
            return {"status": "context", "group": "context", "category": _sensor_category(sensor_id, sensor),
                    "penalty": 0, "affectsScore": False, "label": f"{name} context", "detail": detail}
        critical = status == "critical"
        return {"status": status, "group": "action" if critical else "watch", "category": rule["category"],
                "penalty": rule["points"][critical], "affectsScore": True,
                "label": f"{name} trend needs attention", "detail": detail}

    if rule is None:
        return result("ok", f"{prefix} {direction} {say(delta)}; swing {say(swing)}. Context only: useful for "
                            "troubleshooting wider patterns, not scored by itself.")
    scale = TREND_MULTIPLIER[profile]
    days = trend_days(points)
    latest, earlier = days[-1], days[:-1]
    baseline = _average([day["avg"] for day in earlier])

    if rule["kind"] == "temperature":
        if days_read == "7d":
            baseline = baseline if earlier else latest["avg"]
            delta, swing = abs(latest["avg"] - baseline), latest["high"] - latest["low"]
            direction = "up" if latest["avg"] >= baseline else "down"
            prefix = "Latest day"
        status = _grade_drift(((swing, rule["swing"]), (delta, rule["delta"])), scale)
        return result(status, f"{prefix} {direction} {say(delta)}; swing {say(swing)}.")

    if days_read != "7d" or len(days) < 4:
        return learning(sensor_id, sensor, "OpenReef needs several days of history before comparing this tank "
                                           "against its own normal pattern.")
    drift = abs(latest["avg"] - baseline)
    if rule["kind"] == "envelope":
        envelope = max(abs(latest[side] - _average([day[side] for day in earlier])) for side in ("low", "high"))
        status = _grade_drift(((drift, rule["avg"]), (envelope, rule["envelope"])), scale)
        return result(status, f"Today avg {say(latest['avg'])}; baseline {say(baseline)}; envelope shift "
                              f"{say(envelope)}. Normal day/night swing is expected.")
    checks, word = ((drift, rule["avg"]),), "drift"
    if rule["kind"] == "slow":
        checks, word = (*checks, (drift / max(abs(baseline), 0.01), rule["relative"])), "slow drift"
    return result(_grade_drift(checks, scale), f"Latest daily avg {say(latest['avg'])}; baseline {say(baseline)}; "
                                               f"{word} {say(drift)}.")


# --- one sensor right now ----------------------------------------------------

def sensor_status(sensor_id: str, sensor: Mapping[str, Any], state: str | None, config: Mapping[str, Any],
                  now: datetime, *, low_expected: bool = False) -> str:
    """ok, warning, critical, unknown, muted or disabled, as the panel colours it."""
    if not sensor.get("enabled"):
        return "disabled"
    alerts = config.get("alerts") or {}
    muted_until = parse_time((alerts.get("muteUntil") or {}).get(sensor_id), now.tzinfo or timezone.utc)
    if (muted_until and muted_until > now) or sensor.get("alertsEnabled") is False:
        return "muted"
    if sensor.get("kind") == "binary":
        if not sensor.get("entity_id") or state in (None, "unknown", "unavailable"):
            return "unknown"
        word = str(state).strip().lower()
        return "critical" if word in BINARY_ACTIVE else "ok" if word in BINARY_CLEAR else "warning"
    value = parse_float(state)
    if value is None:
        return "unknown"
    low, high = (to_number(sensor.get(key, math.nan)) for key in ("min", "max"))
    if value > high:
        return "critical"
    if value < low:
        return "ok" if low_expected else "critical"

    def share(raw: Any, ceiling: float) -> float:
        percent = to_number(raw)
        return math.nan if math.isnan(percent) else (high - low) * (max(0.0, min(percent, ceiling)) / 100)

    buffer = share(sensor.get("warningBuffer") if sensor.get("warningBuffer") is not None else 10, 50)
    hold = share(alerts.get("hysteresisPercent") if alerts.get("hysteresisPercent") is not None else 2, 20)
    was_alerting = (alerts.get("lastStates") or {}).get(sensor_id) in ("warning", "critical")
    near_low = not low_expected and (value < low + buffer or (was_alerting and value < low + buffer + hold))
    near_high = value > high - buffer or (was_alerting and value > high - buffer - hold)
    return "warning" if near_low or near_high else "ok"


def _sensor_alert(sensor_id: str, sensor: Mapping[str, Any], status: str, state: str | None) -> tuple[str, str]:
    label = sensor.get("label")
    entity = sensor.get("entity_id")
    if status == "unknown":
        return f"{label} is not reporting", entity or "No entity mapped"
    if sensor.get("kind") == "binary":
        return f"{label} active", f"{entity or 'Sensor'} reports {str(state).replace('_', ' ')}"
    unit = sensor.get("unit") or ""
    reading = fixed(parse_float(state) or 0.0, sensor_digits(sensor_id))
    span = f"{_text(sensor.get('min'))} - {_text(sensor.get('max'))} {unit}".strip()
    return (f"{label} {'outside range' if status == 'critical' else 'near threshold'}",
            f"{reading} {unit} · target {span}")


def _alert_cost(sensor_id: str, sensor: Mapping[str, Any], status: str) -> tuple[str, int]:
    """(category, points). No points means the reading is context, not a loss."""
    critical = status == "critical"
    if status == "unknown":
        return "confidence", 8
    if sensor_id in ("room_temp", "co2", "humidity", "orp", "par", "sump_temp"):
        return _sensor_category(sensor_id, sensor), 0
    if sensor_id == "flow":
        return "stability", 10 if critical else 4
    if sensor_id in ("leak", "high_water", "low_water", "temp", "dissolved_oxygen"):
        return "life", 22 if critical else 9
    if sensor.get("group") == "chemistry":
        return "chemistry", 18 if critical else 6
    return _sensor_category(sensor_id, sensor), 12 if critical else 4


# --- tests and jobs ----------------------------------------------------------

def _manual_tests(config: Mapping[str, Any], now: datetime) -> Iterator[tuple[str, int, str, str, str]]:
    """(category, points, label, detail, status) for each hand test on a schedule."""
    settings = config.get("manualTests") or {"enabled": True}
    if not settings.get("enabled"):
        return
    tz = now.tzinfo or timezone.utc
    cadences = MANUAL_CADENCE_DAYS[tank_profile(config)]
    for test_id, fallback in MANUAL_TESTS.items():
        schedule = (settings.get("schedules") or {}).get(test_id) or {}
        if schedule.get("enabled") is not True:
            continue
        cadence = max(1.0, min(365.0, to_number(schedule.get("cadenceDays")) or cadences[test_id]))
        limit = max(cadence, min(730.0, to_number(schedule.get("criticalAfterDays")) or cadence * 2))
        label = ((config.get("sensors") or {}).get(test_id) or {}).get("label") or fallback
        category = "confidence" if test_id == "temp" else "chemistry"
        rows = (config.get("manualReadings") or {}).get(test_id)
        rows = [row for row in (rows if isinstance(rows, list) else [])
                if isinstance(row, Mapping) and math.isfinite(to_number(row.get("value", math.nan)))]
        every, after = _text(cadence), _text(limit)
        if not rows:
            yield (category, 4, f"{label} manual test not logged",
                   f"{label} is on a {every}-day schedule but has no manual entry yet. Critical after {after} days.",
                   "warning")
            continue
        stamps = [at for at in (parse_time(row.get("timestamp") or row.get("date"), tz) for row in rows) if at]
        age = max(0.0, (now - max(stamps)).total_seconds() / 86400) if stamps else math.inf
        ago = fixed(age, 0)
        if age > limit:
            yield (category, 10, f"{label} manual test overdue",
                   f"{label} was last logged {ago} days ago; critical threshold is {after} days.", "critical")
        elif age > cadence:
            yield (category, 4, f"{label} manual test due",
                   f"{label} is due. Last logged {ago} days ago; target cadence is every {every} days. "
                   f"Critical after {after} days.", "warning")
        else:
            yield category, 0, f"{label} manual test fresh", "", "ok"


def job_state(task: Mapping[str, Any], status: str, last_done: datetime | None, now: datetime,
              clock: str = "", scheduled: tuple[date | None, date | None] = (None, None)) -> dict[str, str]:
    """Put a due or overdue job in the panel's words. The integration's own due
    evaluator has already decided ``status``, and ``clock`` says whose clock ran."""
    label = str(task.get("label"))
    if status not in ("warning", "critical"):
        return {"status": status, "word": "done", "detail": ""}
    critical = status == "critical"
    word = "overdue" if critical else "due"
    if clock == "culture":
        return {"status": status, "word": "due", "detail": "Due on the culture’s own clock."}
    if clock == "shelf":
        return {"status": status, "word": word, "detail": "Due on the food shelf's clock."}
    if clock == "hatchery":
        return {"status": status, "word": word, "detail": f"{label} is {word} on the hatchery's clock."}
    if task.get("scheduleMode") == "fixed":
        last, missed = scheduled
        detail = (f"{label} missed {missed:%a %-d %b}; due again {last:%a %-d %b}." if critical and last and missed
                  else f"{label} is due for {last:%a %-d %b}." if last else f"{label} is due.")
        return {"status": status, "word": word, "detail": detail}
    hours = to_number(task.get("cadenceHours")) if task.get("cadenceHours") else 0.0
    every = f"{fixed(hours, 1 if hours % 1 else 0)}" if hours else _text(task.get("cadenceDays", 7))
    if last_done is None:
        return {"status": status, "word": "never done",
                "detail": f"{label} is on a {every}-{'hour' if hours else 'day'} cadence but hasn't been logged yet."}
    age = max(0.0, (now - last_done).total_seconds() / 3600)
    if hours:
        def clock(value: float) -> str:
            return fixed(value, 1 if value < 10 else 0)
        detail = (f"{label} last done {clock(age)} h ago; overdue past {clock(to_number(task['criticalAfterHours']))} h."
                  if critical else f"{label} is due. Last done {clock(age)} h ago; every {every} h.")
    else:
        ago = fixed(age / 24, 0)
        detail = (f"{label} last done {ago} days ago; overdue past {_text(task.get('criticalAfterDays'))} days."
                  if critical else f"{label} is due. Last done {ago} days ago; every {every} days.")
    return {"status": status, "word": word, "detail": detail}


# --- the score ---------------------------------------------------------------

class _Book:
    """What costs points, what sets a ceiling, and what is only worth saying."""

    def __init__(self) -> None:
        self.lost = dict.fromkeys(CATEGORIES, 0)
        self.caps: list[tuple[float, str, str, str]] = []
        self.said: dict[str, list[tuple[str, str]]] = {"action": [], "watch": [], "context": [], "learning": []}

    def note(self, group: str, label: str, detail: str) -> None:
        self.said[group if group in self.said else "context"].append((label, detail))

    def loss(self, category: str, points: float, label: str, detail: str, status: str = "warning") -> None:
        self.lost[category if category in self.lost else "confidence"] += points
        self.note("action" if status == "critical" else "watch", label, detail)

    def cap(self, limit: int, label: str, detail: str, status: str = "critical") -> None:
        self.caps.append((limit, label, detail, status))
        self.note("action" if status == "critical" else "watch", label, detail)


def _interlock_warnings(config: Mapping[str, Any], states: Mapping[str, str],
                        armed: dict[str, list[tuple[str, Mapping[str, Any]]]],
                        stopped_returns: list[str]) -> list[tuple[str, str]]:
    rules = config.get("interlocks") or {}
    out: list[tuple[str, str]] = []
    if rules.get("heaterRequiresTankTemp") is not False and armed["heater"]:
        temp = (config.get("sensors") or {}).get("temp") or {}
        entity = temp.get("entity_id")
        if not temp.get("enabled"):
            out.append(("Heater interlock cannot verify tank temperature",
                        "A heater is armed, but Tank Temperature is disabled."))
        elif not entity:
            out.append(("Heater interlock needs a tank temperature sensor",
                        "Map Tank Temperature before relying on armed heater controls."))
        elif states.get(entity) in (None, "unknown", "unavailable"):
            out.append(("Heater interlock has no live temperature reading",
                        f"{entity} is {states.get(entity) or 'not available'}."))
    atos = [row for row in armed["ato"] if row[1].get("switch_entity_id")]
    if rules.get("atoDutyCycleEnabled") is True and not atos:
        out.append(("ATO safety schedule has no armed ATO", "Enable an ATO equipment item, map its switch, and arm it "
                    "before the duty-cycle safety schedule can run."))
    blocks = rules.get("atoBlockWhenReturnPumpOff") is True
    if atos and stopped_returns and (rules.get("atoReturnPumpWarning") is not False or blocks):
        pumps = ", ".join(stopped_returns)
        out.append(("ATO held by return pump safety",
                    f"OpenReef will block ATO power-on while return flow is not confirmed: {pumps}.") if blocks else
                   ("ATO can run while return pump is off", f"Return flow is not confirmed: {pumps}. Consider enabling "
                    "the ATO return-pump block before unattended use."))
    if rules.get("returnPumpSkimmerWarning") is not False:
        if armed["skimmer"] and not armed["return_pump"]:
            out.append(("Skimmer has no armed return pump relationship", "Arm or map the return pump so future skimmer "
                        "safety rules can prevent dry or overflow scenarios."))
        return_off = any(states.get(pump.get("switch_entity_id")) == "off" for _id, pump in armed["return_pump"])
        for item_id, item in armed["skimmer"]:
            if return_off and states.get(item.get("switch_entity_id")) == "on":
                out.append(("Skimmer is on while an armed return pump is off",
                            f"{item.get('label') or item_id} is running. Check return flow before leaving the system "
                            "unattended."))
    return out


def evaluate(config: Mapping[str, Any], states: Mapping[str, str], *, now: datetime,
             missing: int, unavailable: list[str], low_expected: set[str],
             trends: Mapping[str, Mapping[str, Any]], jobs: list[Mapping[str, str]]) -> dict[str, Any]:
    """Reef Health for one moment.

    ``states`` holds the state text of every mapped entity Home Assistant knows.
    ``missing`` and ``unavailable`` come from the integration's own mapping
    check, ``low_expected`` names light-gated sensors while the lights are off,
    ``trends`` holds :func:`analyse_trend` results and ``jobs`` holds
    :func:`job_state` results with the job's label.
    """
    book = _Book()
    profile = tank_profile(config)
    all_sensors = config.get("sensors") or {}
    sensors = [(sensor_id, sensor) for sensor_id, sensor in _entries(all_sensors) if sensor.get("enabled")]
    equipment = _entries(config.get("equipment"))
    armed: dict[str, list[tuple[str, Mapping[str, Any]]]] = {name: [] for name in EQUIPMENT_PROFILES}
    for item_id, item in equipment:
        if item.get("armed"):
            armed[equipment_profile(item_id, item)].append((item_id, item))

    def status_of(sensor_id: str, sensor: Mapping[str, Any]) -> str:
        return sensor_status(sensor_id, sensor, states.get(sensor.get("entity_id")), config, now,
                             low_expected=sensor_id in low_expected)

    status = {sensor_id: status_of(sensor_id, sensor) for sensor_id, sensor in sensors}
    mode, mode_label = _mode(config)
    running = mode == "running"

    # A tank OpenReef cannot see gets a ceiling and no grade, never a healthy score.
    if not any(sensor.get("entity_id") and status[sensor_id] != "unknown" for sensor_id, sensor in sensors):
        book.cap(50, "OpenReef cannot see this tank yet",
                 "No enabled sensor is reporting a reading. Check the mappings in Settings → Sensors." if sensors else
                 "Enable the sensors you own and map them, then Reef Health can grade this tank.", "unknown")
    if not sensors:
        book.loss("confidence", 30, "No enabled sensors", "Enable the sensors you actually own.")
    for _sensor_id, sensor in sensors:
        if not sensor.get("entity_id"):
            book.loss("confidence", 12, f"{sensor.get('label') or 'Sensor'} is enabled but unmapped",
                      "Disabled sensors are ignored; enabled sensors should be mapped.")
    if missing:
        book.loss("confidence", missing * 8, f"{missing} mapped entity missing",
                  "Update mappings or remove stale entities.", "critical")
    if unavailable:
        book.loss("equipment", len(unavailable) * 18, f"{len(unavailable)} armed device unavailable",
                  "Disarm or remap unavailable equipment before relying on controls.", "critical")

    for sensor_id, sensor in sensors:
        if status[sensor_id] not in ("critical", "warning", "unknown"):
            continue
        title, detail = _sensor_alert(sensor_id, sensor, status[sensor_id], states.get(sensor.get("entity_id")))
        category, points = _alert_cost(sensor_id, sensor, status[sensor_id])
        if points:
            book.loss(category, points, title, detail, "critical" if status[sensor_id] == "critical" else "warning")
        else:
            book.note("context", title, detail)

    temp = all_sensors.get("temp") or {}
    temp_status = status.get("temp", "disabled")
    if temp_status == "critical":
        book.cap(65, "Tank temperature outside range", "Temperature is a life-support reading.")
    if armed["heater"] and (not temp.get("enabled") or not temp.get("entity_id")
                            or temp_status in ("unknown", "muted")):
        book.cap(60, "Heater armed without verified tank temperature",
                 "OpenReef cannot confidently supervise temperature equipment.")
        book.loss("life", 24, "Heater interlock cannot verify temperature",
                  "Map a live display temperature sensor before relying on armed heaters.", "critical")

    for sensor_id, sensor in sensors:
        if sensor.get("kind") == "binary" and status[sensor_id] == "critical":
            if sensor_id == "leak":
                book.cap(35, "Leak detector active", "Treat this as a physical water safety issue.")
            if sensor_id == "high_water":
                book.cap(45, "High water level active", "Overflow or sump/rear chamber level may be unsafe.")

    for item_id, item in equipment:
        if (running and item.get("armed") and item.get("switch_entity_id") in unavailable
                and equipment_profile(item_id, item) in ("heater", "return_pump", "ato")):
            book.cap(70, f"{item.get('label') or item_id} unavailable",
                     "An armed life-support control entity is unavailable.")

    stopped_returns = [str(item.get("label") or item_id) for item_id, item in armed["return_pump"]
                       if item.get("switch_entity_id") and states.get(item["switch_entity_id"]) != "on"]
    if running and stopped_returns and (config.get("interlocks") or {}).get("atoBlockWhenReturnPumpOff") is True:
        book.cap(60, "ATO held by return pump safety", "Top-off is blocked until return flow is confirmed.")
        book.loss("life", 16, "ATO return-pump safety active", ", ".join(stopped_returns), "critical")

    wavemakers = [item["switch_entity_id"] for _id, item in armed["display_wavemaker"] if item.get("switch_entity_id")]
    still = [entity for entity in wavemakers if states.get(entity) != "on"] if running else []
    if still:
        book.loss("equipment", 15, "Display wavemaker off in Running", "Inspect before restarting; fish can enter "
                  "stopped wavemakers and flow is critical for corals.", "critical")
        book.loss("stability", 10, "Display flow reduced", "Corals can suffer when display flow is left off.")
        if len(still) == len(wavemakers):
            book.cap(75, "All mapped display wavemakers are off",
                     "Restore display flow manually after inspecting the tank.", "warning")

    for title, detail in _interlock_warnings(config, states, armed, stopped_returns):
        book.loss("maintenance", 8, title, detail)
    mode_state = config.get("mode") or {}
    expires = parse_time(mode_state.get("expiresAt"), now.tzinfo or timezone.utc)
    if not running and expires and expires <= now and not mode_state.get("autoReturn"):
        book.loss("maintenance", 12, f"{mode_label} timer expired", "Return to Running when the work is complete.")

    for sensor_id, trend in _entries(trends):
        sensor = all_sensors.get(sensor_id) or {}
        if not sensor.get("enabled") or not sensor.get("entity_id"):
            continue
        if trend["affectsScore"]:
            book.loss(trend["category"], trend["penalty"], trend["label"], trend["detail"], trend["status"])
        else:
            book.note(trend["group"], trend["label"], trend["detail"])
    for category, points, label, detail, item_status in _manual_tests(config, now):
        if points:
            book.loss(category, points, label, detail, item_status)
        else:
            book.note("context", label, detail)
    for job in jobs:
        label = f"{job['label']} {job['word']}"
        points = {"critical": 6, "warning": 2}.get(job["status"], 0)
        if points:
            book.loss("maintenance", points, label, job["detail"], job["status"])
        else:
            book.note("context", label, job["detail"])

    categories = {name: js_round(100 - min(book.lost[name], 100)) for name in CATEGORIES}
    weighted = 0.0
    for name in CATEGORIES:
        weighted += categories[name] * WEIGHTS[profile][name]
    score = max(0, min(100, js_round(weighted)))
    cap = min(book.caps, key=lambda row: row[0]) if book.caps else None
    if cap:
        score = min(score, cap[0])
    seen = all(row[3] != "unknown" for row in book.caps)
    if not seen:
        verdict = "unknown"
    elif any(row[3] == "critical" for row in book.caps) or score < 70:
        verdict = "critical"
    else:
        verdict = "warning" if book.caps or score < 90 else "ok"
    top = next(iter(book.said["action"] or book.said["watch"]), None)
    if cap:
        reason, action = cap[1], cap[2]
    elif top:
        reason, action = top
    else:
        reason = "All scoring checks look steady"
        action = (
            "No action needed. OpenReef is still learning one or more normal trend patterns; current safety checks "
            "are still active." if book.said["learning"] else
            "No action needed. Context notes are there for troubleshooting and do not affect the score by themselves."
            if book.said["context"] else
            "Keep monitoring and refresh health after the next meaningful tank change.")
    return {
        "seen": seen,
        "score": score,
        "grade": next((letter for letter, floor in (("A", 90), ("B", 80), ("C", 70), ("D", 60)) if score >= floor), "E")
        if seen else "—",
        "status": verdict,
        "topReason": reason,
        "nextAction": action,
        "cap": cap[0] if cap else None,
        "categories": categories,
        "learning": len(book.said["learning"]),
    }
