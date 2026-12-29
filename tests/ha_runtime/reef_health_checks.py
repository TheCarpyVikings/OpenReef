"""Reef Health in a real Home Assistant with a real recorder, and what it costs.

Run in the Home Assistant image, with no network:
    docker run --rm --network none -v "$PWD:/repo:ro" --entrypoint python3 \
        ghcr.io/home-assistant/home-assistant:2026.10.4 /repo/tests/ha_runtime/reef_health_checks.py [sensors] [raw]

Everything lives in a temporary config folder with made-up sensors. A week of
history is seeded for each one: hourly statistics, or raw rows every 30 seconds
for a sensor Home Assistant keeps no statistics for.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import sqlite3
import sys
import tempfile
import time
import traceback
from pathlib import Path

from homeassistant import bootstrap
from homeassistant.helpers import entity_registry as er
from homeassistant.runner import RuntimeConfig
from homeassistant.util import dt as dt_util

REPO = Path(__file__).resolve().parents[2]
WEEK = 7 * 24
SENSORS = ["temp", "ph", "salinity", "alkalinity", "calcium", "magnesium", "nitrate", "phosphate",
           "dissolved_oxygen", "orp", "flow", "par", "sump_temp", "room_temp", "co2", "humidity"]


def config(count: int) -> dict:
    """``count`` mapped sensors: OpenReef's own ids first, then made-up extra ones."""
    ids = (SENSORS + [f"extra_{n}" for n in range(count)])[:count]
    return {"sensors": {sid: {"label": sid, "enabled": True, "entity_id": f"sensor.t_{sid}", "min": 0, "max": 20,
                              "group": "tank", "unit": ""} for sid in ids}}


def prepare(folder: Path, count: int) -> None:
    (folder / "custom_components").mkdir(parents=True)
    (folder / "custom_components" / "openreef").symlink_to(REPO / "custom_components" / "openreef")
    (folder / "configuration.yaml").write_text(
        "recorder:\n  commit_interval: 1\nhttp:\n  server_host: 127.0.0.1\n  server_port: 8399\nconfig:\n")
    (folder / ".storage").mkdir()
    entry = {"created_at": "2026-01-01T00:00:00+00:00", "modified_at": "2026-01-01T00:00:00+00:00",
             "data": {}, "disabled_by": None, "discovery_keys": {}, "domain": "openreef", "entry_id": "reefentry",
             "minor_version": 1, "options": {"settings": config(count)}, "pref_disable_new_entities": False,
             "pref_disable_polling": False, "source": "user", "subentries": [], "title": "OpenReef",
             "unique_id": "openreef", "version": 1}
    (folder / ".storage" / "core.config_entries").write_text(json.dumps(
        {"version": 1, "minor_version": 5, "key": "core.config_entries", "data": {"entries": [entry]}}))


def seed(path: str, count: int, raw: bool) -> None:
    """Written straight into the database: the recorder works its own queue only
    after Home Assistant has started, and the history has to be there by then."""
    end = dt_util.utcnow().replace(minute=0, second=0, microsecond=0).timestamp()
    base = sqlite3.connect(path, timeout=30)
    for sensor in config(count)["sensors"].values():
        entity = sensor["entity_id"]
        if raw:
            meta = base.execute("insert into states_meta(entity_id) values (?)", (entity,)).lastrowid
            base.executemany(
                "insert into states(metadata_id, state, last_updated_ts, origin_idx) values (?,?,?,0)",
                ((meta, f"{8 + math.sin(n / 500) / 20:.3f}", end - n * 30) for n in range(WEEK * 120, 0, -1)))
        else:
            meta = base.execute("insert into statistics_meta(statistic_id, source, has_mean, has_sum, mean_type) "
                                "values (?, 'recorder', 1, 0, 1)", (entity,)).lastrowid
            base.executemany(
                "insert into statistics(metadata_id, created_ts, start_ts, mean, min, max) values (?,?,?,?,7.9,8.1)",
                ((meta, end, end - h * 3600, 8 + math.sin(h / 4) / 20) for h in range(WEEK, 0, -1)))
    base.commit()
    base.close()


async def check(folder: Path, count: int, raw: bool) -> None:
    prepare(folder, count)
    hass = await bootstrap.async_setup_hass(RuntimeConfig(config_dir=str(folder), skip_pip=True))
    assert hass is not None and hass.config_entries.async_get_entry("reefentry").state.name == "LOADED"
    from custom_components.openreef import health_monitor  # noqa: PLC0415

    starting = hass.states.get("sensor.openreef_reef_health")
    assert starting.state == "unknown" and starting.attributes["status"] == "starting", starting
    await hass.async_add_executor_job(seed, hass.config.path("home-assistant_v2.db"), count, raw)
    reads: list[float] = []
    plain = health_monitor._read_history

    def timed(*args):
        began = time.thread_time()
        found = plain(*args)
        reads.append(time.thread_time() - began)
        assert len(found[0]) >= 160 and found[2] is raw, (len(found[0]), found[1:])
        return found
    health_monitor._read_history = timed

    for sensor in config(count)["sensors"].values():
        hass.states.async_set(sensor["entity_id"], "8.0")
    lag, going = [0.0], True

    async def watch_the_loop() -> None:
        while going:
            began = time.perf_counter()
            await asyncio.sleep(0.005)
            lag[0] = max(lag[0], time.perf_counter() - began - 0.005)
    await hass.async_start()
    watcher = asyncio.create_task(watch_the_loop())
    began = time.perf_counter()
    while hass.states.get("sensor.openreef_reef_health").state == "unknown":
        assert time.perf_counter() - began < 45, hass.states.get("sensor.openreef_reef_health")
        await asyncio.sleep(0.1)
    took = time.perf_counter() - began
    going = False
    await watcher
    state = hass.states.get("sensor.openreef_reef_health")
    assert 0 <= int(state.state) <= 100 and state.attributes["trends_learning"] == 0, state
    assert not [word for word in ("entity_id", "notes") if word in state.attributes]

    monitor = hass.data["openreef"][health_monitor.KEY]
    first = len(reads)
    for _ in range(2):  # beats with nothing due must not stop the next hour's reading
        monitor._beat()
        await asyncio.sleep(0.05)
    monitor._history = {entity: (*row[:2], 0) for entity, row in monitor._history.items()}
    monitor._beat()
    began = time.perf_counter()
    while len(reads) < 2 * first:
        assert time.perf_counter() - began < 15, f"history was never read again: {len(reads)} reads"
        await asyncio.sleep(0.05)
    scoring = []
    for _ in range(30):
        began = time.thread_time()
        monitor._scored_at = float("-inf")
        monitor._score(dt_util.now())
        scoring.append(time.thread_time() - began)
    entry = hass.config_entries.async_get_entry("reefentry")
    today = dt_util.now().date().isoformat()
    assert [r["date"] for r in entry.options["settings"]["reports"]["scoreLog"]] == [today]

    assert await hass.config_entries.async_unload("reefentry")
    assert hass.states.get("sensor.openreef_reef_health").state == "unavailable"
    assert health_monitor.KEY not in hass.data["openreef"]
    assert not hass.data["openreef"].get(health_monitor.KEY) and not entry.update_listeners
    assert await hass.config_entries.async_setup("reefentry")
    own = [e.entity_id for e in er.async_get(hass).entities.values() if e.platform == "openreef"]
    assert own == ["sensor.openreef_reef_health"], own
    await hass.async_stop(force=True)
    kind = "raw rows every 30 s" if raw else "hourly statistics"
    print(f"{count:>2} sensors, {kind}: first score after {took:.1f} s; reading history {sum(reads[:first]) * 1000:.0f} ms "
          f"in all, {max(reads) * 1000:.1f} ms the longest; one score {sorted(scoring)[15] * 1000:.1f} ms; "
          f"longest wait on the main loop {lag[0] * 1000:.0f} ms", flush=True)


if __name__ == "__main__":
    many = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    with tempfile.TemporaryDirectory(prefix="openreef-health-", ignore_cleanup_errors=True) as tmp:
        try:
            asyncio.run(asyncio.wait_for(check(Path(tmp) / "config", many, sys.argv[2:] == ["raw"]), 60))
        except BaseException:
            traceback.print_exc()
            sys.stderr.flush()
            os._exit(1)  # the recorder's thread would keep a failed check alive
