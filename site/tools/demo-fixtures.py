#!/usr/bin/env python3
"""Generate the marketing site's live demo (/demo/) from the real backend.

Plays the made-up tank in demo_story.py through the integration's own websocket
handlers on the fake Home Assistant in tests/, records what the panel's read
commands answer, and pins the panel that goes with them. No Home Assistant is
involved and no answer is written by hand.

A read command is recorded without anybody listing it when the panel sends it,
its name says it is a read, it needs no parameters, and running it leaves the
tank exactly as it was. Anything else needs a line in ``ASK`` (a read with
parameters) or an answer in site/src/demo/shim.ts (a button).

    python3 site/tools/demo-fixtures.py
    DEMO_DATE=2027-02-01 python3 site/tools/demo-fixtures.py   # as another day's refresh would
Output: site/public/demo/fixtures.json and site/public/demo/openreef-panel.js
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sys
import traceback

import demo_story
from demo_tank import COMMANDS, ROOT, StoryRefused, Tank

PANEL = os.path.join(ROOT, "custom_components", "openreef", "frontend", "openreef-panel.js")
DEMO = os.path.join(ROOT, "site", "public", "demo")

READ_NAME = re.compile(r"^openreef/(get|list)_|_(summary|status|list|dashboard|presets|window|health)$")

# Reads somebody has vouched for, and how to ask them: one recorded answer each.
# The ones with nothing to ask are here because they also tidy their own bookkeeping.
ASK: dict[str, list[dict]] = {
    "openreef/get_config": [{}],
    "openreef/feeding_summary": [{"days": days} for days in (1, 7, 30)],
    "openreef/nps_summary": [{"log_days": days} for days in (1, 7, 30)],
    "openreef/report_compile": [{"period": period, "which": which}
                                for period in ("week", "month") for which in ("previous", "current")],
    "openreef/generate_spawning_program": [{}],
    "openreef/validate_config": [{}],
}
# Parts of a question that never change the answer the demo shows.
IGNORE = {
    "openreef/icp_dashboard": ["settings"],  # the ICP display settings the tank already carries
    "openreef/report_compile": ["which"],  # a stored report is asked for by its date
}
# Named like reads, and not: one sets a coral's status, one lists pictures the demo has none of.
NOT_READS = {"openreef/coral_status", "openreef/list_feed_frames"}


class NeedsADecision(Exception):
    """Something only a person can settle, with the file to settle it in."""


def panel_commands() -> set[str]:
    with open(PANEL, encoding="utf-8") as fh:
        return set(re.findall(r'"(openreef/[a-z_]+)"', fh.read()))


def reads_to_record() -> dict[str, list[dict]]:
    sent = panel_commands()
    for command in ASK:
        if command not in COMMANDS:
            raise NeedsADecision(f"{command} is gone from the backend. Take it out of ASK in site/tools/demo-fixtures.py.")
    reads = dict(ASK)
    for command in sorted(sent & COMMANDS.keys() - ASK.keys() - NOT_READS):
        if not READ_NAME.search(command):
            continue
        if COMMANDS[command].required:
            raise NeedsADecision(
                f"{command} looks like a read but needs {', '.join(COMMANDS[command].required)}. "
                "Say what to ask it in ASK in site/tools/demo-fixtures.py, or add it to NOT_READS there if it is a button.")
        reads[command] = [{}]
    return reads


def record(tank: Tank, command: str, params: dict) -> object:
    before, settings = tank.fingerprint(), copy.deepcopy(tank.entry.options)
    answer, error = tank.ask(command, **params)
    asked = f"{command} {params}" if params else command
    if error:
        raise NeedsADecision(f"{asked} was refused ({error}). Give the tank what it needs in "
                             f"site/tools/demo_story.py. The handler is {COMMANDS[command].where}.")
    if command in ASK:
        tank.entry.options = settings
    elif tank.fingerprint() != before:
        raise NeedsADecision(f"{asked} is named like a read but changed the tank. Add it to NOT_READS in "
                             "site/tools/demo-fixtures.py and answer it in site/src/demo/shim.ts.")
    return answer


def main() -> int:
    reads = reads_to_record()
    states = demo_story.seed_states()
    curves = demo_story.curves()
    tank = Tank(demo_story.seed_config(), states, curves, demo_story.at(demo_story.HISTORY_DAYS, "10:55"))
    demo_story.play(tank)

    ws: dict[str, object] = {}
    asked: list[dict] = []
    for command, questions in reads.items():
        for params in questions:
            answer = record(tank, command, params)
            if params:
                asked.append({"type": command, "params": params, "payload": answer})
            else:
                ws[command] = answer
    for item in ws["openreef/report_list"]["items"]:
        params = {"period": item["kind"], "anchor": item["id"].split(":")[1]}
        asked.append({"type": "openreef/report_compile", "params": params,
                      "payload": record(tank, "openreef/report_compile", params)})
    for preset in ws["openreef/list_reef_presets"]["presets"]:
        params = {"reefPreset": preset["id"], "offsetMonths": 0, "solarNoonHour": 13, "tempUnit": "C", "tempProbe": "Tmp"}
        asked.append({"type": "openreef/generate_spawning_program", "params": params,
                      "payload": record(tank, "openreef/generate_spawning_program", params)})
    del ws["openreef/get_config"]["settings"]  # the config again; the shim sends both from one copy

    os.makedirs(DEMO, exist_ok=True)
    dest = os.path.join(DEMO, "fixtures.json")
    with open(dest, "w", encoding="utf-8") as fh:
        json.dump({
            "generatedAt": demo_story.iso(demo_story.NOW),
            "source": "seeded",
            "ws": ws,
            "asked": asked,
            "ignore": IGNORE,
            "states": tank.snapshot(),
            "curves": curves,
        }, fh, separators=(",", ":"), ensure_ascii=False)
    print(f"wrote {dest} ({os.path.getsize(dest) / 1024:.0f} KB)")
    print(f"recorded {len(ws)} reads and {len(asked)} questions: {', '.join(sorted(reads))}")
    pinned = shutil.copyfile(PANEL, os.path.join(DEMO, "openreef-panel.js"))
    print(f"pinned the panel at {pinned} ({os.path.getsize(pinned) / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except NeedsADecision as need:
        sys.exit(f"DEMO FIXTURES: {need}")
    except Exception as crash:
        if not isinstance(crash, StoryRefused):
            traceback.print_exc()
            last = traceback.extract_tb(crash.__traceback__)[-1]
            crash = f"{crash!r} at {os.path.relpath(last.filename, ROOT)}:{last.lineno}."
        sys.exit(f"DEMO FIXTURES: the made-up tank's story no longer plays. {crash} The story is site/tools/demo_story.py.")
