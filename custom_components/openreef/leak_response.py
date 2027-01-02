"""When there's a leak: which sensors count, what is held off, and for how long.

An owner turns this on and ticks what switches off. Once a leak sensor has been wet
for the wait they chose, those plugs go off and stay off until somebody clears it.
The record of that is the *hold*. It is kept by plug, not by piece of equipment, so
renaming, unticking or removing the equipment cannot let go of a plug. Only
``_save_leak_hold`` in ``__init__`` writes it.

It works only while Home Assistant, the network and the plugs do.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping
from copy import deepcopy
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event

from .health import BINARY_ACTIVE, BINARY_CLEAR

LOGGER = logging.getLogger(__name__)

WAIT_DEFAULT = 10
WAIT_MAX = 300
CHECK_EVERY = 30        # seconds between looks at plugs that should be off
LATE_ORDER = 10         # an order already on its way can still land this long after the stop
SILENT = ("unavailable", "unknown", "")
WET = BINARY_ACTIVE | {"open"}
DRY = BINARY_CLEAR | {"closed"}


def normalise(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, Mapping) else {}
    try:
        wait = int(raw.get("waitSeconds", WAIT_DEFAULT))
    except (TypeError, ValueError, OverflowError):
        wait = WAIT_DEFAULT
    ticked = raw.get("equipment") if isinstance(raw.get("equipment"), Mapping) else {}
    return {
        "enabled": raw.get("enabled") is True,
        "waitSeconds": max(0, min(wait, WAIT_MAX)),
        # id -> the name it had, so that a removed one can still be named
        "equipment": {str(key)[:120]: str(label or key)[:120] for key, label in list(ticked.items())[:200]},
        "stopMixing": raw.get("stopMixing") is True,
        "stopDosing": raw.get("stopDosing") is True,
        "hold": _normalise_hold(raw.get("hold")),
    }


def _normalise_hold(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping) or not raw.get("since"):
        return None
    items = raw.get("items") if isinstance(raw.get("items"), Mapping) else {}
    wet = raw.get("wet") if isinstance(raw.get("wet"), list) else []
    return {
        "since": str(raw["since"])[:40],
        "wet": [{**{key: str(row.get(key) or "")[:255] for key in ("id", "label", "entityId", "at")},
                 "dried": row.get("dried") is True}
                for row in wet[:10] if isinstance(row, Mapping)],
        "items": {str(entity)[:255]: {
            "id": str(item.get("id") or "")[:120],
            "label": str(item.get("label") or entity)[:120],
            "wasOn": item.get("wasOn") is True,
            "offAt": str(item.get("offAt") or "")[:40],
            "firstOffAt": str(item.get("firstOffAt") or item.get("offAt") or "")[:40],
            "byHand": item.get("byHand") is True,
        } for entity, item in list(items.items())[:200] if isinstance(item, Mapping)},
        "mixing": raw.get("mixing") is True,
        "dosing": raw.get("dosing") is True,
        "waterChange": raw.get("waterChange") is True,
    }


def sensors(config: Mapping[str, Any]) -> list[dict[str, str]]:
    """The leak sensors an owner has bound. One sensor bound in both places is one."""
    awc = config.get("automaticWaterChange") or {}
    own = (config.get("sensors") or {}).get("leak") or {}
    found = [
        {"id": "water", "label": "Water change leak sensor",
         "entityId": str((awc.get("safety") or {}).get("leakEntity") or "")},
        {"id": "own", "label": str(own.get("label") or "Leak sensor"),
         "entityId": str(own.get("entity_id") or "") if own.get("enabled") else ""},
    ]
    seen: set[str] = set()
    return [row for row in found
            if row["entityId"] and not (row["entityId"] in seen or seen.add(row["entityId"]))]


def reading(state: Any) -> str:
    """``wet``, ``dry``, ``silent`` (no answer) or ``unclear`` (an answer that is neither)."""
    value = str(getattr(state, "state", state) or "").strip().lower()
    if value in SILENT:
        return "silent"
    return "wet" if value in WET else "dry" if value in DRY else "unclear"


def targets(config: Mapping[str, Any], state_of: Callable[[str], Any],
            station: Iterable[Mapping[str, str]] = (),
            follow: Iterable[str] = ()) -> list[dict[str, Any]]:
    """What a leak would do to each ticked piece of equipment now, and why not if not.
    The leak itself and "Try it" both read this, so they cannot disagree. ``station``
    is the mixing station's own plugs, when the owner ticked it. ``follow`` is equipment
    that goes off with something ticked."""
    equipment = config.get("equipment") or {}
    rows = []
    ticked = (config.get("leakResponse") or {}).get("equipment", {})
    for equipment_id, label in {**ticked, **{key: key for key in follow if key not in ticked}}.items():
        mapped = equipment.get(equipment_id)
        row = {"id": equipment_id, "label": label, "entityId": "", "kind": "", "would": "gone"}
        if isinstance(mapped, Mapping):
            entity = str(mapped.get("switch_entity_id") or "")
            state = state_of(entity) if entity else None
            row.update(
                label=str(mapped.get("label") or equipment_id), entityId=entity,
                kind=str(mapped.get("type") or ""),
                would=("no_switch" if not entity
                       else "not_armed" if not mapped.get("armed")
                       else "missing" if state is None
                       else "unavailable" if reading(state) == "silent"
                       else "already_off" if state.state == "off"
                       else "switch_off"))
        rows.append(row)
    for plug in station:
        state = state_of(plug["entityId"])
        rows.append({**plug, "would": ("missing" if state is None
                                       else "unavailable" if reading(state) == "silent"
                                       else "already_off" if state.state == "off"
                                       else "switch_off")})
    return rows


# A plug that is not answering is still sent its order, and is held off when it does.
_ACTED_ON = ("switch_off", "already_off", "unavailable", "missing")


def take(config: Mapping[str, Any], wet: Iterable[Mapping[str, str]], rows: Iterable[Mapping[str, Any]],
         now: datetime) -> dict[str, Any]:
    """The hold once these sensors are wet. A second leak adds to the first, and takes
    back what somebody had switched on by hand since."""
    response = config["leakResponse"]
    hold = deepcopy(response["hold"]) or {
        "since": now.isoformat(), "wet": [], "items": {}, "mixing": False, "dosing": False,
        "waterChange": False}
    known = {row["entityId"]: row for row in hold["wet"]}
    for sensor in wet:
        if row := known.get(sensor["entityId"]):
            row["dried"] = False
        else:
            hold["wet"].append({**sensor, "at": now.isoformat(), "dried": False})
    for item in hold["items"].values():
        if item["byHand"]:
            item.update(byHand=False, offAt="", firstOffAt="", wasOn=True)
    return _with(hold, response, rows, now)


def dried(hold: Mapping[str, Any] | None, entity: str) -> bool:
    """Note on the hold that this sensor has read dry since. True if that is news. Without
    it a restart could not tell a floor that is still wet from one that is wet again."""
    news = False
    for row in (hold or {}).get("wet", ()):
        if row["entityId"] == entity and not row["dried"]:
            row["dried"] = news = True
    return news


def same_leak(hold: Mapping[str, Any], had: Mapping[str, Any] | None) -> bool:
    """Nothing to do or to say: the same sensors, and nothing has come on since."""
    def plain(value: Mapping[str, Any]) -> dict[str, Any]:
        return {**value, "wet": [{**row, "dried": False} for row in value["wet"]]}
    return had is not None and plain(hold) == plain(had)


def join(config: Mapping[str, Any], rows: Iterable[Mapping[str, Any]], now: datetime) -> dict[str, Any] | None:
    """The hold with what was ticked, armed or moved to another plug since. None if nothing was."""
    response = config["leakResponse"]
    if not response["enabled"] or not response["hold"]:
        return None
    hold = _with(deepcopy(response["hold"]), response, rows, now)
    return None if hold == response["hold"] else hold


def _with(hold: dict[str, Any], response: Mapping[str, Any], rows: Iterable[Mapping[str, Any]],
          now: datetime) -> dict[str, Any]:
    for row in rows:
        if row["would"] in _ACTED_ON and row["entityId"] not in hold["items"]:
            item = hold["items"][row["entityId"]] = {
                "id": row["id"], "label": row["label"], "wasOn": row["would"] != "already_off",
                "offAt": "", "firstOffAt": "", "byHand": False}
            if row["would"] == "already_off":
                seen_off(item, now)
    hold["mixing"] = hold["mixing"] or response["stopMixing"]
    hold["dosing"] = hold["dosing"] or response["stopDosing"]
    return hold


def seen_off(item: dict[str, Any], now: datetime) -> None:
    item["offAt"] = now.isoformat()
    item["firstOffAt"] = item["firstOffAt"] or item["offAt"]


def still_on(hold: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The held plugs that have not been seen off."""
    return {entity: item for entity, item in (hold or {}).get("items", {}).items()
            if not item["offAt"] and not item["byHand"]}


def names(labels: Iterable[str]) -> str:
    labels = list(labels)
    return labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} and {labels[-1]}" if labels else ""


def switched_by_hand(item: Mapping[str, Any], old: Any, context: Any, now: datetime) -> bool:
    """A held plug has come on. Did a person do it? Coming back from no answer is the
    plug's own doing, and straight after the stop it is an order that was on its way.
    Counted from the first stop, so that an automation which answers every one of them
    wins after that, and doesn't work the plug on and off for ever."""
    if str(getattr(old, "state", "")) != "off":
        return False
    if getattr(context, "user_id", None):
        return True
    return bool(item["firstOffAt"]) and now - datetime.fromisoformat(item["firstOffAt"]) > timedelta(seconds=LATE_ORDER)


class Watch:
    """Listens to the leak sensors, and to the plugs a leak holds off."""

    def __init__(self, hass: HomeAssistant, entry: Any, config: Callable[[], dict[str, Any]],
                 act: Callable[[list[dict[str, str]]], Awaitable[None]],
                 settings_changed: Callable[[], Awaitable[None]],
                 plug_changed: Callable[[str, Any, Any], Awaitable[bool]],
                 check: Callable[[], Awaitable[bool]],
                 dry: Callable[[str], None]) -> None:
        self.hass, self.entry, self._normalise = hass, entry, config
        self._act, self._joined = act, settings_changed
        self._plug_changed, self._check, self._dry = plug_changed, check, dry
        self._cached: tuple[Any, dict[str, Any]] | None = None
        self._watched: tuple[frozenset[str], Callable[[], None] | None] = (frozenset(), None)
        self._waits: dict[str, Callable[[], None]] = {}
        self._last: dict[str, str] = {}     # each sensor's last reading that meant something
        self._acted: set[str] = set()       # the sensors whose present wet spell is dealt with
        self._checking: Callable[[], None] | None = None
        self._unsub: Callable[[], None] | None = None

    def _config(self) -> dict[str, Any]:
        """The settings, worked out once per change. Not to be altered."""
        raw = self.entry.options
        if self._cached is None or self._cached[0] is not raw:
            self._cached = (raw, self._normalise())
        return self._cached[1]

    async def start(self) -> None:
        self._unsub = self.entry.add_update_listener(self._options_changed)
        hold = self._config()["leakResponse"]["hold"]
        if hold:
            # Wet all along: that is the leak on record, not another one.
            self._acted = {row["entityId"] for row in hold["wet"] if not row["dried"]}
            self.check_soon(0)
        await self.refresh()

    @callback
    def stop(self) -> None:
        for unsub in (self._unsub, self._watched[1], self._checking, *self._waits.values()):
            if unsub:
                unsub()
        self._unsub, self._watched, self._checking, self._waits = None, (frozenset(), None), None, {}

    async def _options_changed(self, _hass: HomeAssistant, _entry: Any) -> None:
        await self.refresh()

    def _sensors(self) -> list[dict[str, str]]:
        config = self._config()
        return sensors(config) if config["leakResponse"]["enabled"] else []

    async def refresh(self) -> None:
        """Listen to what the settings name now, and look at it: a sensor can be wet
        already when this is turned on, and a plug can be armed while a leak stands."""
        if self._unsub is None:
            return
        hold = self._config()["leakResponse"]["hold"]
        wanted = frozenset(row["entityId"] for row in self._sensors())
        for entity in set(self._waits) - wanted:
            self._waits.pop(entity)()
        if not hold:
            self._acted &= wanted
        self._listen(wanted | frozenset((hold or {}).get("items", ())))
        for entity in wanted:
            self._look(entity)
        await self._joined()

    @callback
    def _listen(self, entities: frozenset[str]) -> None:
        if entities == self._watched[0]:
            return
        if self._watched[1]:
            self._watched[1]()
        self._watched = (entities, async_track_state_change_event(
            self.hass, sorted(entities), self._changed) if entities else None)

    async def _changed(self, event: Any) -> None:
        entity = event.data["entity_id"]
        if any(row["entityId"] == entity for row in self._sensors()):
            self._look(entity)
        if entity in (self._config()["leakResponse"]["hold"] or {}).get("items", {}):
            if await self._plug_changed(entity, event.data.get("old_state"), event.data.get("new_state")):
                self.check_soon(0)

    @callback
    def _look(self, entity: str) -> None:
        now = reading(self.hass.states.get(entity))
        if now == "silent":
            return
        self._last[entity] = now
        if now != "wet":
            self._acted.discard(entity)
            self._dry(entity)
        elif entity not in self._acted and entity not in self._waits:
            self._waits[entity] = async_call_later(
                self.hass, self._config()["leakResponse"]["waitSeconds"], self._wait_over(entity))

    def _wait_over(self, entity: str) -> Callable[[datetime], Awaitable[None]]:
        async def over(_now: datetime) -> None:
            self._waits.pop(entity, None)
            wet = [row for row in self._sensors() if row["entityId"] == entity]
            if not wet or self._last.get(entity) != "wet":
                return  # a splash: it has dried again
            self._acted.add(entity)
            try:
                await self._act(wet)
            except Exception:  # noqa: BLE001 - a leak that was not dealt with is looked at again
                self._acted.discard(entity)
                LOGGER.exception("Could not finish acting on a leak; trying again")
            self.check_soon(CHECK_EVERY)
        return over

    @callback
    def check_soon(self, seconds: float) -> None:
        if self._checking:
            self._checking()
        self._checking = async_call_later(self.hass, seconds, self._check_now) if self._unsub else None

    async def _check_now(self, _now: datetime) -> None:
        self._checking = None
        for row in self._sensors():
            self._look(row["entityId"])
        again = True
        try:
            again = await self._check()
        except Exception:  # noqa: BLE001 - keep looking
            LOGGER.exception("Could not check the plugs a leak holds off; trying again")
        if again and self._checking is None:
            self.check_soon(CHECK_EVERY)
