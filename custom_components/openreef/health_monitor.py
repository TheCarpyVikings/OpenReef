"""Works Reef Health out inside Home Assistant, panel open or not.

Reads states and history and nothing else: no service is called and no
equipment moves. ``health.py`` holds the maths and ``sensor.py`` shows the answer.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from . import health
from .const import DOMAIN

KEY = "reef_health"
LOGGER = logging.getLogger(__name__)

SCORE_EVERY = 60            # seconds between two scores, at the very least
GATHER = 2                  # let a burst of changes land first
BEAT = 300                  # tests, jobs and mutes fall due without any state changing
TRENDS_EVERY = 3600
RAW_TRENDS_EVERY = 6 * 3600  # a sensor without statistics costs a week of raw rows to read
TRENDS_AT_ONCE = 2
SETTLE = 300                # after a start, how long a slow device may take to turn up
REPEAT_AFTER = 600          # the same answer again: refresh its time this often, not every minute
SILENT = (None, "unknown", "unavailable")

monotonic = time.monotonic


def _say(status: str, reason: str, action: str) -> dict[str, Any]:
    return {"score": None, "grade": None, "status": status, "top_reason": reason, "next_action": action,
            "cap": None, "categories": None, "trends_learning": None, "worked_out_at": None}


def _read_history(hass: HomeAssistant, entity_id: str, end: datetime) -> tuple[list[dict[str, float]], str, bool]:
    """(points, days read, whether raw rows were needed). Runs in the recorder's
    own executor and asks in the panel's order: hourly statistics for a week,
    then a week of states, then a day of them."""
    from homeassistant.components.recorder import history, statistics  # noqa: PLC0415

    week = end - timedelta(days=7)
    rows = statistics.statistics_during_period(
        hass, week, end, {entity_id}, "hour", None, {"mean", "state", "min", "max"})
    hourly = health.statistics_points(rows.get(entity_id))
    if len(hourly) >= 8 and len(health.trend_days(hourly)) >= 4:
        return hourly, "7d", False

    def states(since: datetime) -> list[dict[str, float]]:
        found = history.get_significant_states(
            hass, since, end, [entity_id], significant_changes_only=False, minimal_response=True,
            no_attributes=True, compressed_state_format=True)
        return health.history_points(found.get(entity_id))

    points = states(week)
    if len(points) >= 8 and len(health.trend_days(points)) >= 2:
        return points, "7d", True
    points = states(end - timedelta(days=1))
    return (points, "24h", True) if points else (hourly, "7d", True)


class Monitor:
    """One config entry's Reef Health, from setup to unload."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, settings_key: str,
                 normalise: Callable[[], dict[str, Any]],
                 answer: Callable[[dict[str, Any], dict[str, Any], datetime], dict[str, Any]],
                 record: Callable[[dict[str, Any], datetime], None]) -> None:
        self.hass, self.entry = hass, entry
        self.current = _say("starting", "Home Assistant is still starting",
                            "Reef Health appears once your sensors have reported.")
        self.listeners: set[Callable[[], None]] = set()
        self._settings_key, self._normalise = settings_key, normalise
        self._answer, self._record = answer, record
        self._cached: tuple[Any, dict[str, Any]] | None = None
        self._watched: tuple[list[str], Callable[[], None] | None] = ([], None)
        self._unsubs: list[Callable[[], None]] = []
        self._timer: Callable[[], None] | None = None
        self._reading: asyncio.Task[None] | None = None
        # entity -> (points, days read, when to read it again)
        self._history: dict[str, tuple[list[dict[str, float]], str, float]] = {}
        self._history_read = False
        self._settle_until: float | None = None     # None until Home Assistant has started
        self._settled = False
        self._scored_at = self._shown_at = float("-inf")

    @callback
    def start(self) -> None:
        self._unsubs.append(self.entry.add_update_listener(self._settings_changed))
        self._unsubs.append(async_at_started(self.hass, self._started))

    @callback
    def stop(self) -> None:
        for unsub in (*self._unsubs, self._watched[1], self._timer):
            if unsub:
                unsub()
        self._unsubs, self._watched, self._timer = [], ([], None), None
        self._settle_until = None
        if self._reading:
            self._reading.cancel()

    @callback
    def _started(self, _hass: HomeAssistant) -> None:
        self._settle_until = monotonic() + SETTLE
        self._unsubs.append(async_track_time_interval(self.hass, self._beat, timedelta(seconds=BEAT)))
        self._unsubs.append(async_call_later(self.hass, SETTLE + 1, self._beat))
        self._beat()

    @callback
    def _beat(self, _now: datetime | None = None) -> None:
        self._watch()
        self._refresh_trends()
        self._request()

    async def _settings_changed(self, _hass: HomeAssistant, _entry: ConfigEntry) -> None:
        if self._settle_until is not None:
            self._beat()

    def config(self) -> dict[str, Any]:
        """The settings as they stand, worked out once per change. Not to be altered."""
        raw = self.entry.options.get(self._settings_key)
        if self._cached is None or self._cached[0] is not raw:
            self._cached = (raw, self._normalise())
        return self._cached[1]

    def _sensors(self) -> dict[str, Mapping[str, Any]]:
        return {sensor_id: sensor for sensor_id, sensor in self.config()["sensors"].items()
                if sensor.get("enabled") and sensor.get("entity_id")}

    def _switches(self) -> set[str]:
        return {item["switch_entity_id"] for item in self.config()["equipment"].values()
                if item.get("armed") and item.get("switch_entity_id")}

    @callback
    def _watch(self) -> None:
        entities = sorted({sensor["entity_id"] for sensor in self._sensors().values()} | self._switches())
        if entities == self._watched[0]:
            return
        if self._watched[1]:
            self._watched[1]()
        self._watched = (entities, async_track_state_change_event(self.hass, entities, self._state_changed)
                         if entities else None)

    @callback
    def _state_changed(self, event: Any) -> None:
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if old is None or new is None or old.state != new.state:
            self._request()

    @callback
    def _request(self) -> None:
        """Ask for a score. Requests that arrive close together share one."""
        if self._timer is None and self._settle_until is not None:
            wait = max(GATHER, self._scored_at + SCORE_EVERY - monotonic())
            self._timer = async_call_later(self.hass, wait, self._score)

    def _still_arriving(self) -> bool:
        if self._settled:
            return False
        expected = {sensor["entity_id"] for sensor in self._sensors().values()} | self._switches()
        silent = any(getattr(self.hass.states.get(entity), "state", None) in SILENT for entity in expected)
        self._settled = monotonic() >= self._settle_until or (self._history_read and not silent)
        return not self._settled

    @callback
    def _score(self, _now: datetime) -> None:
        self._timer = None
        # Entities drop out one by one while Home Assistant shuts down.
        if not self.hass.is_running or self._still_arriving():
            return
        self._scored_at = monotonic()
        now = dt_util.now()
        try:
            answer = self._answer(self.config(), self._trends(), now)
            if answer["seen"]:
                self._record(answer, now)
        except Exception:
            if self.current["status"] != "error":
                LOGGER.exception("Could not work out Reef Health")
            self._show(_say("error", "OpenReef could not work out Reef Health", "See the Home Assistant log."), now)
            return
        shown = ({"score": answer["score"], "grade": answer["grade"], "status": answer["status"],
                  "top_reason": answer["topReason"], "next_action": answer["nextAction"], "cap": answer["cap"],
                  "categories": answer["categories"], "trends_learning": answer["learning"]}
                 if answer["seen"] else _say("unknown", answer["topReason"], answer["nextAction"]))
        self._show(shown, now)

    @callback
    def _show(self, answer: dict[str, Any], now: datetime) -> None:
        answer = {**answer, "worked_out_at": None}
        same = answer == {**self.current, "worked_out_at": None}
        if same and monotonic() - self._shown_at < REPEAT_AFTER:
            return
        self._shown_at = monotonic()
        self.current = {**answer, "worked_out_at": now.isoformat(timespec="seconds")}
        for listener in tuple(self.listeners):
            listener()

    # --- trends --------------------------------------------------------------

    def _trend_sensors(self) -> dict[str, Mapping[str, Any]]:
        return {sensor_id: sensor for sensor_id, sensor in self._sensors().items() if sensor.get("kind") != "binary"}

    def _trends(self) -> dict[str, dict[str, Any]]:
        profile = health.tank_profile(self.config())
        return {sensor_id: health.analyse_trend(sensor_id, sensor, *self._history[sensor["entity_id"]][:2], profile)
                for sensor_id, sensor in self._trend_sensors().items() if sensor["entity_id"] in self._history}

    @callback
    def _refresh_trends(self) -> None:
        if self._reading is None:
            # Started eagerly, a round with nothing due ends before it is kept here and blocks every later one.
            self._reading = self.entry.async_create_background_task(
                self.hass, self._read_trends(), "openreef reef health trends", eager_start=False)

    async def _read_trends(self) -> None:
        try:
            mapped = sorted({sensor["entity_id"] for sensor in self._trend_sensors().values()})
            due = [entity for entity in mapped
                   if entity not in self._history or monotonic() >= self._history[entity][2]]
            for index in range(0, len(due), TRENDS_AT_ONCE):
                await asyncio.gather(*(self._read_trend(entity) for entity in due[index:index + TRENDS_AT_ONCE]))
            self._history = {entity: row for entity, row in self._history.items() if entity in mapped}
        finally:
            self._reading = None
        if due or not self._history_read:
            self._history_read = True
            self._request()

    async def _read_trend(self, entity_id: str) -> None:
        points, days, raw = [], "7d", False
        if "recorder" in self.hass.config.components:
            from homeassistant.components.recorder import get_instance  # noqa: PLC0415

            try:
                points, days, raw = await get_instance(self.hass).async_add_executor_job(
                    _read_history, self.hass, entity_id, dt_util.utcnow())
            except Exception:  # noqa: BLE001
                LOGGER.debug("Could not read the history of %s", entity_id, exc_info=True)
                points, days = self._history.get(entity_id, (points, days))[:2]
        self._history[entity_id] = (points, days, monotonic() + (RAW_TRENDS_EVERY if raw else TRENDS_EVERY))


@callback
def start(hass: HomeAssistant, entry: ConfigEntry, *args: Any) -> Monitor:
    stop(hass)
    monitor = hass.data.setdefault(DOMAIN, {})[KEY] = Monitor(hass, entry, *args)
    monitor.start()
    return monitor


@callback
def stop(hass: HomeAssistant) -> None:
    monitor = hass.data.setdefault(DOMAIN, {}).pop(KEY, None)
    if monitor is not None:
        monitor.stop()
