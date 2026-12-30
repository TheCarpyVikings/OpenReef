"""A small screen talking to a real Home Assistant over HTTP, and what looking costs.

Run in the Home Assistant image, with no network:
    docker run --rm --network none -v "$PWD:/repo:ro" --entrypoint python3 \
        ghcr.io/home-assistant/home-assistant:2026.10.4 /repo/tests/ha_runtime/small_screens_checks.py

Everything lives in a temporary config folder with made-up sensors and a full
history: every list is at the longest OpenReef keeps.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback
from unittest.mock import patch

from aiohttp import ClientSession
from homeassistant import bootstrap
from homeassistant.runner import RuntimeConfig
from homeassistant.util import dt as dt_util

sys.path.insert(0, str(Path(__file__).parent))
import reef_health_checks  # noqa: E402

JOBS, DONE_EACH, TESTS_EACH, LOOKS = 40, 200, 250, 300
TESTS = ("alkalinity", "calcium", "magnesium", "nitrate", "phosphate", "salinity", "ph", "temp")
URL = "http://127.0.0.1:8399/api/openreef/screen/v1/"


def big_config() -> dict:
    def ago(hours: float) -> str:
        return (dt_util.utcnow() - timedelta(hours=hours)).isoformat()

    return {
        **reef_health_checks.config(16),
        "maintenance": {
            "tasks": {f"job_{n}": {"label": f"Job {n}", "enabled": True, "cadenceDays": 1 + n % 14} for n in range(JOBS)},
            "completions": {f"job_{n}": [{"id": f"{n}:{i}", "timestamp": ago(24 * i + n), "notes": "x" * 80}
                                         for i in range(DONE_EACH)] for n in range(JOBS)}},
        "manualReadings": {test: [{"id": f"{test}:{i}", "timestamp": ago(24 * i), "value": 8} for i in range(TESTS_EACH)]
                           for test in TESTS},
        "activity": [{"timestamp": ago(n), "message": f"Something happened {n}", "type": "info"} for n in range(200)],
        "alerts": {"history": [{"timestamp": ago(n), "sensor_id": "ph", "label": "pH", "state": "warning", "title": "pH",
                                "message": "x"} for n in range(50)]},
    }


def middle(times: list[float]) -> str:
    times = sorted(times)
    return f"{times[len(times) // 2] * 1000:.1f} ms (95 in 100 within {times[int(len(times) * .95)] * 1000:.1f} ms)"


async def check(folder: Path) -> None:
    big = big_config()
    with patch.object(reef_health_checks, "config", lambda _count: big):
        reef_health_checks.prepare(folder, 0)
    hass = await bootstrap.async_setup_hass(RuntimeConfig(config_dir=str(folder), skip_pip=True))
    assert hass is not None and hass.config_entries.async_get_entry("reefentry").state.name == "LOADED"
    from custom_components.openreef import SCREEN_ACTIONS, _config_from_entry, small_screens  # noqa: PLC0415

    for sensor in big["sensors"].values():
        hass.states.async_set(sensor["entity_id"], "8.0")
    await hass.async_start()
    entry = hass.config_entries.async_get_entry("reefentry")
    _row, key = await small_screens.ready(hass).async_create("Desk clock")
    mine = {small_screens.HEADER: key}
    # The day's Reef Health is written once; let that pass before watching for writes.
    for _ in range(300):
        if (entry.options["settings"].get("reports") or {}).get("scoreLog"):
            break
        await asyncio.sleep(0.1)
    else:
        raise AssertionError("no Reef Health")
    await hass.async_block_till_done()

    options, events, calls = entry.options["settings"], [], []
    for kind, into in (("call_service", calls), ("openreef_config_updated", events), ("openreef_records_updated", events)):
        hass.bus.async_listen(kind, into.append)
    store = folder / ".storage" / "openreef.small_screens"
    written = store.read_bytes()

    async with ClientSession() as web:
        async with web.get(URL + "look", headers=mine) as answer:
            look, size = await answer.json(), len(await answer.read())
            assert answer.status == 200 and "Access-Control-Allow-Origin" not in answer.headers
        assert len(look["jobs"]) == JOBS and len(look["readings"]) == 16 and look["health"]["score"] is not None, look

        async def no_body(_most: int) -> bytes:
            return b""
        warm, began = [], time.monotonic()
        for _ in range(LOOKS):
            started = time.thread_time()
            status, _answer = await small_screens.async_answer(hass, SCREEN_ACTIONS, "GET", "look", key, no_body, None)
            warm.append(time.thread_time() - started)
            assert status == 200
        looked = time.monotonic() - began
        cold = []
        for _ in range(5):
            started = time.thread_time()
            _config_from_entry(entry)
            cold.append(time.thread_time() - started)
        assert entry.options["settings"] is options and not events and not calls and store.read_bytes() == written

        # An old screen asks once a second for a minute's worth: no ban, no notification, one line in the log.
        for bad in ("guess", ""):
            async with web.get(URL + "look", headers={small_screens.HEADER: bad}) as answer:
                assert answer.status == 401, answer.status
        job = {"request": "request-1", "job": "job_1"}
        async with web.post(URL + "job", headers=mine, json=job) as answer:
            saved = await answer.json()
            assert answer.status == 200 and saved["repeat"] is False, saved
        async with web.post(URL + "job", headers=mine, json=job) as answer:
            assert (await answer.json())["repeat"] is True
        assert {call.data["domain"] for call in calls} <= {"persistent_notification"}, calls
        assert [event.event_type for event in events] == ["openreef_records_updated"]

        # Keys made and removed at the same moment are all written down.
        keys = small_screens.ready(hass)
        for n in range(200):
            old, _key = await keys.async_create("Old")
            pair = [keys.async_remove(old["id"]), keys.async_create("New")]
            await asyncio.gather(*(pair if n % 2 else pair[::-1]))
            kept = json.loads(store.read_text())["data"]["keys"]
            assert [row["name"] for row in kept] == ["Desk clock", "New"], (n, kept)
            await keys.async_remove(kept[1]["id"])

        assert await hass.config_entries.async_unload("reefentry")
        async with web.get(URL + "look", headers=mine) as answer:
            assert answer.status == 503 and (await answer.json())["error"] == "not_ready"
        assert await hass.config_entries.async_setup("reefentry")
        async with web.get(URL + "look", headers=mine) as answer:
            assert answer.status == 200
        async with web.post(URL + "job", headers=mine, json=job) as answer:
            assert (await answer.json())["repeat"] is True, "remembered across a reload"
        await hass.config_entries.async_remove("reefentry")
        assert not store.exists()
        async with web.get(URL + "look", headers=mine) as answer:
            assert answer.status == 503
    await hass.async_stop(force=True)
    print(f"{JOBS} jobs done {DONE_EACH} times each, 8 tests with {TESTS_EACH} results, 16 sensors: "
          f"one look takes {middle(warm)} of processor time and answers {size / 1000:.1f} kB; "
          f"{LOOKS} in a row took {looked:.1f} s and wrote nothing. "
          f"Reading the whole config afresh, which a look avoids, takes {middle(cold)}.", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="openreef-screens-", ignore_cleanup_errors=True) as tmp:
        try:
            asyncio.run(asyncio.wait_for(check(Path(tmp) / "config"), 90))
        except BaseException:
            traceback.print_exc()
            sys.stderr.flush()
            os._exit(1)  # the recorder's thread would keep a failed check alive
