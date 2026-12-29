"""Taking back a logged maintenance job: once, honestly about the water, and for good.

Run standalone:  python3 tests/test_take_back.py
"""

from __future__ import annotations

import os
import sys
from copy import deepcopy
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_mixing import (  # noqa: E402 - brings the Home Assistant stubs and a salted 40 L vessel
    CONF_SETTINGS, FakeConnection, _awc_station_entry, _stored_batch, install_scheduler, integration, run)

TASK = "water_change"
WHEN = "2026-08-30T18:40:00+00:00"


class Tank:
    def __init__(self, **kw):
        install_scheduler(integration)
        self.hass, self.entry = _awc_station_entry(**{"guard": "warn", "batch": _stored_batch(), **kw})

    @property
    def settings(self):
        return self.entry.options[CONF_SETTINGS]

    @property
    def litres(self):
        return self.settings["mixingStation"]["vessels"]["mix"]["estimatedLitres"]

    @property
    def jobs(self):
        return self.settings["maintenance"]["completions"].get(TASK, [])

    @property
    def said(self):
        return self.settings["activity"][0]["message"]

    @property
    def done_events(self):
        return [e for e in self.hass.bus.events if e.event_type == integration.MAINTENANCE_DONE_EVENT]

    def call(self, handler, answer=True, **data):
        return run(handler(self.hass, SimpleNamespace(data=data, return_response=answer)))

    def record(self, volume=17.5, answer=True, **data):
        return self.call(integration._handle_record_task_completion, answer,
                         task_id=TASK, volume=volume, volume_unit="L", **data)

    def take_back(self, entry_id, answer=True):
        return self.call(integration._handle_take_back_task_completion, answer, entry_id=entry_id)

    def save(self, config):
        conn = FakeConnection()
        run(integration.websocket_save_config(self.hass, conn, {"id": 1, "config": config}))
        assert not conn.errors, conn.errors
        return conn.results[0].payload["config"]

    def panel_logs(self, *volumes):
        """The panel's way in: a whole save with new rows at the top."""
        config = deepcopy(self.settings)
        rows = config["maintenance"]["completions"].setdefault(TASK, [])
        for index, volume in enumerate(volumes):
            rows.insert(0, {"id": f"panel:{len(rows)}:{index}", "timestamp": WHEN, "notes": "", "volume": volume, "volumeUnit": "L"})
        return self.save(config)

    def mixing(self, handler, **msg):
        conn = FakeConnection()
        run(handler(self.hass, conn, {"id": 1, **msg}))
        assert not conn.errors, conn.errors


def refused(func, *args):
    try:
        func(*args)
    except integration.ServiceValidationError as err:
        return str(err)
    raise AssertionError("it was not refused")


def test_recording_answers_with_what_it_logged():
    tank = Tank()
    answer = tank.record(date=WHEN)
    assert answer == {"entry_id": tank.jobs[0]["id"], "label": "Water change", "timestamp": WHEN, "litres_from_batch": 17.5}
    dry = Tank(batch=None).record()
    assert dry["litres_from_batch"] == 0


def test_recording_the_old_way_answers_nothing():
    tank = Tank()
    assert tank.record(answer=False) is None
    assert tank.litres == 22.5 and len(tank.done_events) == 1


def test_only_what_the_vessel_really_held_is_kept_as_drawn():
    tank = Tank()
    assert tank.record(volume=60)["litres_from_batch"] == 40


def test_taking_it_back_removes_the_job_and_returns_the_litres():
    tank = Tank()
    entry_id = tank.record()["entry_id"]
    answer = tank.take_back(entry_id)
    assert tank.jobs == [] and tank.litres == 40
    assert answer["taken_back"] is True and answer["litres_returned"] == 17.5
    assert answer["label"] == "Water change" and answer["entry_id"] == entry_id
    assert "17.5 L put back" in tank.said and "Water change" in tank.said


def test_twice_is_harmless():
    tank = Tank()
    entry_id = tank.record()["entry_id"]
    tank.take_back(entry_id)
    before = deepcopy(tank.settings["activity"])
    again = tank.take_back(entry_id)
    assert again["taken_back"] is False and again["litres_returned"] == 0
    assert "already" in again["message"]
    assert tank.litres == 40 and tank.settings["activity"] == before


def test_the_old_way_of_calling_it_answers_nothing():
    tank = Tank()
    entry_id = tank.record()["entry_id"]
    assert tank.take_back(entry_id, answer=False) is None
    assert tank.jobs == []


def test_an_unknown_id_and_an_automatic_entry_are_refused():
    tank = Tank()
    assert "nothing" in refused(tank.take_back, "nope").lower()
    config = deepcopy(tank.settings)
    config["maintenance"]["completions"][TASK] = [
        {"id": "auto", "timestamp": WHEN, "volume": 5, "volumeUnit": "L", "source": "awc"}]
    tank.save(config)
    assert "itself" in refused(tank.take_back, "auto")
    assert len(tank.jobs) == 1


def test_a_batch_closed_used_up_or_refilled_since_is_left_alone():
    def used_up(tank):
        tank.record(volume=22.5)

    def discarded(tank):
        tank.mixing(integration.websocket_mixing_mark_used, litres=1000)

    def topped_up(tank):
        tank.settings["mixingStation"]["vessels"]["rodi"]["estimatedLitres"] = 50
        tank.mixing(integration.websocket_mixing_transfer, litres=5, topUp=True)

    def corrected(tank):
        tank.mixing(integration.websocket_mixing_set_level, vessel="mix", litres=20)

    def replaced(tank):
        tank.mixing(integration.websocket_mixing_mark_used, litres=1000)
        mix = tank.settings["mixingStation"]
        mix["vessels"]["mix"].update(estimatedLitres=30, contents="salt")
        mix["batch"] = _stored_batch(litres=30)

    def diluted(tank):
        mix = tank.settings["mixingStation"]
        mix["vessels"]["rodi"]["estimatedLitres"] = 50
        mix["batch"]["state"] = "salting"
        tank.mixing(integration.websocket_mixing_transfer, litres=5, topUp=False)
        assert tank.litres == 27.5

    def swapped_for_a_smaller_vessel(tank):
        tank.settings["mixingStation"]["vessels"]["mix"]["volumeLitres"] = 30

    for change in (used_up, discarded, topped_up, diluted, corrected, replaced, swapped_for_a_smaller_vessel):
        tank = Tank()
        entry_id = tank.record()["entry_id"]
        change(tank)
        held = tank.litres
        answer = tank.take_back(entry_id)
        name = change.__name__
        assert answer["taken_back"] is True and answer["litres_returned"] == 0, name
        assert tank.litres == held, f"{name}: the vessel was touched"
        assert "17.5 L" in answer["message"] and "not put back" in answer["message"], (name, answer)
        assert "not put back" in tank.said, name


def test_water_drawn_by_others_since_does_not_stop_it():
    tank = Tank()
    first = tank.record(volume=10)["entry_id"]
    tank.record(volume=5)
    assert tank.litres == 25
    assert tank.take_back(first)["litres_returned"] == 10
    assert tank.litres == 35


def test_a_job_that_drew_nothing_gives_nothing_back():
    tank = Tank(maintenance_from_vessel=False)
    entry_id = tank.record()["entry_id"]
    answer = tank.take_back(entry_id)
    assert answer["litres_returned"] == 0 and "put back" not in answer["message"]
    assert tank.litres == 40


def test_a_stale_panel_cannot_bring_it_back():
    tank = Tank()
    entry_id = tank.record()["entry_id"]
    stale = deepcopy(tank.settings)         # a panel opened now, with the job in it
    events = len(tank.done_events)
    tank.take_back(entry_id)
    for _ in range(2):
        shown = tank.save(deepcopy(stale))
        assert shown["maintenance"]["completions"].get(TASK, []) == [] and tank.jobs == []
        assert tank.litres == 40, "the litres were taken a second time"
        assert len(tank.done_events) == events, "the job was announced as done again"
    # and one from before the update, which never heard of taking back
    stale["maintenance"].pop("takenBack", None)
    tank.save(stale)
    assert tank.jobs == [] and tank.litres == 40


def test_the_older_save_door_cannot_bring_it_back_either():
    tank = Tank()
    entry_id = tank.record()["entry_id"]
    stale = deepcopy(tank.settings)
    tank.take_back(entry_id)
    conn = FakeConnection()
    run(integration.websocket_update_config_alias(tank.hass, conn, {"id": 1, "settings": stale}))
    assert not conn.errors and tank.jobs == [] and tank.litres == 40


def test_work_already_under_way_cannot_bring_it_back():
    tank = Tank()
    entry_id = tank.record()["entry_id"]
    held = deepcopy(tank.settings)          # a tick that read the settings, then waited on something
    tank.take_back(entry_id)
    integration._persist_entry_config(tank.hass, tank.entry, held)
    assert tank.jobs == [] and tank.litres == 40
    assert tank.take_back(entry_id)["taken_back"] is False, "and it is still known as taken back"


def test_a_panel_cannot_take_jobs_back_by_posting_a_list():
    tank = Tank()
    entry_id = tank.record()["entry_id"]
    config = deepcopy(tank.settings)
    config["maintenance"]["takenBack"] = [{"id": entry_id, "at": WHEN}]
    tank.save(config)
    assert len(tank.jobs) == 1


def test_a_job_logged_in_the_panel_keeps_its_draw_too():
    tank = Tank()
    tank.panel_logs(10, 7.5)
    assert tank.litres == 22.5
    assert sum(job["draw"]["litres"] for job in tank.jobs) == 17.5
    ten = next(job for job in tank.jobs if job["volume"] == 10)
    assert tank.take_back(ten["id"])["litres_returned"] == 10
    assert tank.litres == 32.5


def test_a_panel_cannot_rewrite_what_was_drawn():
    tank = Tank()
    entry_id = tank.record(volume=5)["entry_id"]
    config = deepcopy(tank.settings)
    config["maintenance"]["completions"][TASK][0]["draw"]["litres"] = 35
    config["maintenance"]["completions"][TASK].append(
        {"id": "made-up", "timestamp": "2026-08-01T10:00:00+00:00", "draw": {"litres": 3, "batch": tank.jobs[0]["draw"]["batch"]}})
    tank.save(config)
    assert tank.take_back("made-up")["litres_returned"] == 0
    assert tank.take_back(entry_id)["litres_returned"] == 5
    assert tank.litres == 40


def test_the_panels_own_way_in_answers_with_the_settings():
    tank = Tank()
    entry_id = tank.record()["entry_id"]
    conn = FakeConnection()
    run(integration.websocket_maintenance_take_back(tank.hass, conn, {"id": 4, "entryId": entry_id}))
    payload = conn.results[0].payload
    assert payload["result"]["litres_returned"] == 17.5
    assert payload["config"]["maintenance"]["completions"].get(TASK, []) == []
    run(integration.websocket_maintenance_take_back(tank.hass, conn, {"id": 5, "entryId": "nope"}))
    assert conn.errors[0].id == 5


def test_two_jobs_never_share_an_id_again_and_stored_ids_stay():
    tank = Tank()
    first = tank.record(volume=1, date=WHEN)["entry_id"]
    second = tank.record(volume=1, date=WHEN)["entry_id"]
    tank.take_back(first)
    third = tank.record(volume=1, date=WHEN)["entry_id"]
    assert len({first, second, third}) == 3
    assert [job["id"] for job in tank.jobs] == [third, second], "the new job was not mistaken for the one taken back"
    config = deepcopy(tank.settings)
    config["maintenance"]["completions"][TASK].append({"id": f"{TASK}:{WHEN}:0", "timestamp": WHEN, "notes": ""})
    tank.save(config)
    assert tank.jobs[-1]["id"] == f"{TASK}:{WHEN}:0"


def test_an_id_stays_whole_however_long_the_task_name_is():
    entry_id = integration._maintenance_entry_id("x" * 200, WHEN)
    assert len(entry_id) <= 120 and entry_id != integration._maintenance_entry_id("x" * 200, WHEN)


def test_it_moves_no_equipment():
    tank = Tank()
    tank.take_back(tank.record()["entry_id"])
    assert [c for c in tank.hass.services.calls if c.domain == "switch"] == []


def main() -> int:
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = []
    for name, fn in tests:
        try:
            fn()
            print(f"  PASS  {name}")
        except Exception as err:  # noqa: BLE001
            failed.append(name)
            print(f"  FAIL  {name}: {type(err).__name__}: {err}")
    print(f"\n{len(tests) - len(failed)}/{len(tests)} passed", "" if not failed else f"— FAILED: {', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
