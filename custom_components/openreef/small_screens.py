"""Keys for small screens, and the door they open.

A key belongs to OpenReef, not to Home Assistant. It is kept only as a hash, in
its own store, away from the config that panels, backups and reports can read.
What a request does is handed in by the integration, so nothing here can reach
a device.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import logging
import math
import re
import secrets
from time import monotonic
from typing import Any

from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import HomeAssistant

from .const import DOMAIN

KEY = "small_screens"
STORE_KEY = f"{DOMAIN}.small_screens"
HEADER = "X-OpenReef-Key"
KEY_PREFIX = "openreef_"
KEYS_MAX = 8
NAME_MAX = 40
BODY_MAX = 4096
BODY_SECONDS = 10
WRONG_KEY_SECONDS = 1.0
WRONG_KEY_LOG_SECONDS = 3600
SAVES_PER_HOUR = 30
# A tap by mistake is noticed in this time, and a lost screen can't undo yesterday.
TAKE_BACK_FOR = timedelta(minutes=10)
OLDEST = timedelta(days=7)
CLOCK_SLACK = timedelta(minutes=2)

LOGGER = logging.getLogger(__name__)

Key = dict[str, Any]
Action = Callable[[HomeAssistant, Key, dict[str, Any]], Awaitable[dict[str, Any]]]


class Refused(Exception):
    """A request that is turned down, with the sentence the screen can show."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    @property
    def answer(self) -> tuple[int, dict[str, Any]]:
        return self.status, {"error": self.code, "message": self.message}


def _not_ready() -> Refused:
    return Refused(503, "not_ready", "OpenReef isn't ready yet.")


def _not_accepted() -> Refused:
    return Refused(401, "key_not_accepted", "OpenReef doesn't accept this key.")


# --- the keys ----------------------------------------------------------------

def _hash(key: str) -> str:
    """Plain SHA-256 is enough: a key is 256 random bits, not a password."""
    return hashlib.sha256(key.encode("utf-8", "surrogateescape")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _store(hass: HomeAssistant) -> Any:
    from homeassistant.helpers.storage import Store  # noqa: PLC0415

    return Store(hass, 1, STORE_KEY, private=True, atomic_writes=True)


class Keys:
    """The owner's keys, from setup to unload."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._keys: dict[str, Key] = {}
        self._store = _store(hass)
        self._writing = asyncio.Lock()
        self._saves: dict[str, dict[str, float]] = {}  # by key: what it saved in the last hour, and when
        self._unsub: Callable[[], None] | None = None
        self._used = False
        self.told_at = float("-inf")

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        for row in (stored or {}).get("keys") or []:
            if isinstance(row, dict) and all(isinstance(row.get(k), str) and row[k] for k in ("id", "name", "hash", "madeAt")):
                self._keys[row["id"]] = {k: str(row.get(k) or "") for k in ("id", "name", "hash", "madeAt", "usedAt")}
        self._unsub = self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_FINAL_WRITE, self._last_write)

    async def _last_write(self, _event: Any) -> None:
        self._unsub = None
        await self.async_save_used()

    def used(self, row: Key) -> None:
        """Noted in memory and written with the next change, on unload or at shutdown: a look saves nothing."""
        row["usedAt"] = _now()
        self._used = True

    async def async_save_used(self) -> None:
        if self._used:
            await self.async_save()

    def stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None

    async def async_save(self) -> None:
        async with self._writing:
            await self._async_write()

    async def _async_write(self) -> None:
        self._used = False
        await self._store.async_save({"keys": [dict(row) for row in self._keys.values()]})

    def listed(self) -> list[dict[str, str]]:
        return [{k: row[k] for k in ("id", "name", "madeAt", "usedAt")} for row in self._keys.values()]

    def held(self, key_id: str) -> bool:
        return key_id in self._keys

    def find(self, given: str) -> Key | None:
        """Every key is compared, so the time taken says nothing about which came close."""
        digest, found = _hash(given), None
        for row in self._keys.values():
            if hmac.compare_digest(row["hash"], digest):
                found = row
        return found

    async def async_create(self, name: str) -> tuple[dict[str, str], str]:
        name = " ".join(name.split())
        if not name or len(name) > NAME_MAX or not name.isprintable():
            raise Refused(422, "bad_name", f"Give the screen a name of up to {NAME_MAX} letters.")
        if any(row["name"].casefold() == name.casefold() for row in self._keys.values()):
            raise Refused(409, "name_taken", "Another screen already has that name.")
        if len(self._keys) >= KEYS_MAX:
            raise Refused(409, "too_many", f"You can have {KEYS_MAX} screens. Remove one first.")
        key = KEY_PREFIX + secrets.token_urlsafe(32)
        row = {"id": secrets.token_hex(6), "name": name, "hash": _hash(key), "madeAt": _now(), "usedAt": ""}
        self._keys[row["id"]] = row
        await self.async_save()
        return {k: row[k] for k in ("id", "name", "madeAt", "usedAt")}, key

    async def async_remove(self, key_id: str) -> None:
        if self._keys.pop(key_id, None) is None:
            raise Refused(404, "unknown_screen", "That screen was already removed.")
        self._saves.pop(key_id, None)
        async with self._writing:
            await self._async_write()
            # Home Assistant only logs a write that failed, and the key would be back after a restart.
            kept = await self._store.async_load()
        if any(row.get("id") == key_id for row in (kept or {}).get("keys") or []):
            raise Refused(500, "not_written", "The key has stopped working, but Home Assistant couldn't write that "
                                              "down. Check its disk, restart it and remove the screen again.")

    def check_room(self, key_id: str) -> None:
        """A lost or looping screen must not push the owner's own records out of the lists."""
        now = monotonic()
        saves = self._saves[key_id] = {what: at for what, at in self._saves.get(key_id, {}).items() if now - at <= 3600}
        if len(saves) >= SAVES_PER_HOUR:
            raise Refused(429, "too_many_saves", "This screen has saved too much in the last hour.")

    def saved(self, key_id: str, what: str) -> None:
        self._saves.setdefault(key_id, {})[what] = monotonic()

    def has_saved(self, key_id: str, what: str) -> bool:
        return what in self._saves.get(key_id, {})


async def async_start(hass: HomeAssistant) -> None:
    keys = Keys(hass)
    try:
        await keys.async_load()
    except Exception:  # noqa: BLE001 - the reef must start without its screens
        LOGGER.exception("Could not read the small screens' keys, so no small screen can connect")
        return
    hass.data.setdefault(DOMAIN, {})[KEY] = keys


async def async_stop(hass: HomeAssistant, *, save: bool = True) -> None:
    keys = hass.data.get(DOMAIN, {}).pop(KEY, None)
    if keys is not None:
        keys.stop()
        if save:
            await keys.async_save_used()


async def async_forget(hass: HomeAssistant) -> None:
    """The integration was removed, and its keys go with it."""
    await async_stop(hass, save=False)
    await _store(hass).async_remove()


def ready(hass: HomeAssistant) -> Keys:
    data = hass.data.get(DOMAIN, {})
    if data.get(KEY) is None or data.get("unloading"):
        raise _not_ready()
    return data[KEY]


def still_held(hass: HomeAssistant, key: Key) -> Keys:
    """Ask again once the locks are held: a key removed while its request waited saves nothing."""
    keys = ready(hass)
    if not keys.held(key["id"]):
        raise _not_accepted()
    return keys


# --- the door ----------------------------------------------------------------

async def async_answer(hass: HomeAssistant, actions: Mapping[str, tuple[str, Action]], method: str, name: str,
                       given: str, read_body: Callable[[int], Awaitable[bytes]], remote: str | None
                       ) -> tuple[int, dict[str, Any]]:
    """(status, answer) for one request. A refusal is answered, never raised:
    Home Assistant counts a raised 401 as a failed login, tells the owner about
    it and can ban the address, and an old screen would do that all day."""
    try:
        keys = ready(hass)
        key = keys.find(given)
        if key is None:
            if monotonic() - keys.told_at > WRONG_KEY_LOG_SECONDS:
                keys.told_at = monotonic()
                LOGGER.warning("A small screen at %s asked with a key OpenReef doesn't accept. "
                               "This is said at most once an hour.", remote or "an unknown address")
            await asyncio.sleep(WRONG_KEY_SECONDS)
            raise _not_accepted()
        keys.used(key)
        if name not in actions:
            raise Refused(404, "unknown_request", "OpenReef has no such request.")
        wanted, action = actions[name]
        if method != wanted:
            raise Refused(405, "wrong_method", f"Send this request with {wanted}.")
        body = _object(await _whole_body(read_body)) if wanted == "POST" else {}
        return 200, await action(hass, {"id": key["id"], "name": key["name"]}, body)
    except Refused as refusal:
        return refusal.answer
    except Exception:  # noqa: BLE001 - a small screen can show a sentence, not a stack trace
        LOGGER.exception("Could not answer a small screen's '%s' request", name if name in actions else "unknown")
        return 500, {"error": "failed", "message": "OpenReef couldn't do that."}


async def _whole_body(read_body: Callable[[int], Awaitable[bytes]]) -> bytes:
    body = b""
    try:
        async with asyncio.timeout(BODY_SECONDS):
            while chunk := await read_body(BODY_MAX + 1 - len(body)):
                body += chunk
                if len(body) > BODY_MAX:
                    raise Refused(413, "too_big", "That request is too big.")
    except TimeoutError:
        raise Refused(408, "too_slow", "The request took too long to arrive.") from None
    return body


def _object(body: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        parsed = None
    if not isinstance(parsed, dict):
        raise Refused(400, "not_json", "That request isn't a JSON object.")
    return parsed


# --- checks at the door --------------------------------------------------------

def only(body: Mapping[str, Any], *allowed: str) -> None:
    if set(body) - set(allowed):
        raise Refused(422, "unknown_field", f"This request takes only {', '.join(allowed)}.")


def request_id(key: Key, body: Mapping[str, Any]) -> str:
    """The id its entry is saved under. The saved entry is what remembers the
    request, so asking again finds it, after a restart too."""
    given = body.get("request")
    if not isinstance(given, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", given):
        raise Refused(422, "bad_request_id", "Send a request id of 8 to 64 letters, digits, - or _.")
    return f"{entry_prefix(key)}{given}"


def entry_prefix(key: Key) -> str:
    return f"screen:{key['id']}:"


def number(raw: Any, what: str) -> float:
    try:
        value = float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else math.nan
    except OverflowError:
        value = math.nan
    if not math.isfinite(value):
        raise Refused(422, "not_a_number", f"The {what} has to be a number.")
    return value


def text(raw: Any, what: str, longest: int) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str) or len(raw) > longest or not raw.isprintable():
        raise Refused(422, "bad_text", f"The {what} has to be plain text of up to {longest} letters.")
    return raw.strip()


def when(raw: Any, as_utc: Callable[[datetime], datetime]) -> datetime:
    """The time given, or now. ``as_utc`` reads a time with no zone as Home Assistant's own."""
    now = datetime.now(timezone.utc)
    if raw is None:
        return now
    try:
        if not isinstance(raw, str) or not 16 <= len(raw) <= 40:
            raise ValueError
        at = as_utc(datetime.fromisoformat(raw))
    except (ValueError, OverflowError):
        raise Refused(422, "bad_time", "Write the time like 2026-06-01T19:30.") from None
    if at > now + CLOCK_SLACK:
        raise Refused(422, "in_the_future", "That time hasn't come yet.")
    if at < now - OLDEST:
        raise Refused(422, "too_long_ago", f"That was more than {OLDEST.days} days ago, so log it in OpenReef.")
    return min(at, now)
