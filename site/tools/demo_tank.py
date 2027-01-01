"""The made-up tank the demo fixtures are recorded from.

Loads the real integration on the fake Home Assistant in tests/, on a clock the
generator controls. Handlers, water changes, doses and stop timers then happen
when the story says they do, so every ledger the backend writes agrees with
every other one.
"""

from __future__ import annotations

import asyncio
import copy
import importlib
import importlib.abc
import importlib.machinery
import inspect
import json
import marshal
import math
import os
import random
import sys
import traceback
import time
import types
import uuid
from datetime import datetime as real_datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["TZ"] = "UTC"
time.tzset()


class Clock:
    now = real_datetime.now(timezone.utc)


class _ShowroomMeta(type):
    def __instancecheck__(cls, value):
        return isinstance(value, real_datetime)


class ShowroomDatetime(real_datetime, metaclass=_ShowroomMeta):
    """``datetime`` as the integration sees it: ``now`` is the story's time."""

    @classmethod
    def now(cls, tz=None):
        return Clock.now.astimezone(tz) if tz else Clock.now.replace(tzinfo=None)

    @classmethod
    def utcnow(cls):
        return Clock.now.replace(tzinfo=None)


class _Command:
    """What ``vol.Required("type")`` leaves behind, so a schema can be read back."""

    required = False

    def __init__(self, name, default=None):
        self.name = name


class _Required(_Command):
    required = True


class Command:
    def __init__(self, handler, schema):
        self.handler = handler
        self.required = sorted(k.name for k in schema if k.required and k.name != "type")
        self.where = f"{inspect.getsourcefile(handler)}:{handler.__code__.co_firstlineno}"


COMMANDS: dict[str, Command] = {}


def _websocket_command(schema):
    def register(handler):
        kind = next(value for key, value in schema.items() if key.name == "type")
        COMMANDS[kind] = Command(handler, schema)
        return handler
    return register


class _LenientHomeAssistant(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Any ``homeassistant.*`` module tests/_ha_stubs.py does not name yet. The
    recorder stays missing: with none, the backend says so instead of guessing."""

    def find_spec(self, name, path=None, target=None):
        if name.startswith("homeassistant.") and "recorder" not in name:
            return importlib.machinery.ModuleSpec(name, self, is_package=True)
        return None

    def create_module(self, spec):
        import _ha_stubs
        module = _ha_stubs._LenientModule(spec.name)
        parent, _, child = spec.name.rpartition(".")
        setattr(sys.modules[parent], child, module)
        return module

    def exec_module(self, module):
        pass


class _MemoryStore:
    def __init__(self, *_args, **_kwargs):
        pass

    async def async_load(self):
        return None

    async def async_save(self, _data):
        pass

    def async_delay_save(self, *_args):
        pass


def _copy(value):
    """``deepcopy`` for the plain data a config is made of, about ten times faster."""
    if value is None or type(value) in (str, int, float, bool):
        return value
    try:
        return marshal.loads(marshal.dumps(value))
    except ValueError:
        return copy.deepcopy(value)


def _remember_last_config(module):
    """One save asks for the same config some 25 times over. It depends on the
    stored settings and the time, so ask the backend once for each pair."""
    read = module._config_from_entry
    last = {}

    def config_from_entry(entry):
        key = (marshal.dumps(entry.options.get(module.CONF_SETTINGS)), Clock.now)
        if last.get("key") != key:
            last.update(key=key, config=marshal.dumps(read(entry)))
        return marshal.loads(last["config"])

    module._config_from_entry = config_from_entry


def _drop_interval_timers(module):
    """Every save re-arms Home Assistant's repeating timers. The story calls the
    ticks it needs itself, so re-arming them is only time spent."""
    async def nothing(*_args, **_kwargs):
        pass

    for name in ("mode_schedule", "ato_duty_cycle", "wavemaker_reminders", "maintenance_reminders", "report",
                 "timelapse", "watchdog", "awc_scheduler", "dosing_tick", "spawning_tick", "cooling_tick",
                 "cultures_tick"):
        if hasattr(module, f"_async_schedule_{name}"):
            setattr(module, f"_async_schedule_{name}", nothing)


def _load_integration():
    sys.path.insert(0, os.path.join(ROOT, "tests"))
    import _ha_stubs
    _ha_stubs.install()
    _ha_stubs.datetime = ShowroomDatetime
    for name in ("homeassistant", "homeassistant.components", "homeassistant.helpers"):
        sys.modules[name].__path__ = []
    sys.meta_path.append(_LenientHomeAssistant())
    storage = types.ModuleType("homeassistant.helpers.storage")
    storage.Store = _MemoryStore
    sys.modules[storage.__name__] = storage
    sys.modules["voluptuous"].Required = _Required
    sys.modules["voluptuous"].Optional = _Command
    sys.modules["homeassistant.components.websocket_api"].websocket_command = _websocket_command
    sys.path.insert(0, os.path.join(ROOT, "custom_components"))
    module = importlib.import_module("openreef")
    for name, loaded in list(sys.modules.items()):
        if name.split(".")[0] != "openreef":
            continue
        if getattr(loaded, "datetime", None) is real_datetime:
            loaded.datetime = ShowroomDatetime
        if getattr(loaded, "deepcopy", None) is copy.deepcopy:
            loaded.deepcopy = _copy
    _remember_last_config(module)
    _drop_interval_timers(module)
    module.AWC_EXCHANGE_TICK_SECONDS = 60  # nothing can go wrong with a pump here, so look at it less often
    return module


integration = _load_integration()

from _fake_ha import FakeConnection, FakeEntry, FakeHass, FakeState, install_scheduler  # noqa: E402

_real_sleep = asyncio.sleep


async def _story_sleep(delay, result=None):
    Clock.now += timedelta(seconds=max(0, delay or 0))
    await _real_sleep(0)
    return result


class StoryRefused(Exception):
    """The backend turned down a step of the story, or a read the demo needs."""


class _Hass(FakeHass):
    """FakeHass closes background tasks unrun; the story needs them to happen."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.background = []

    def async_create_task(self, coro, name=None, **kwargs):
        self.tasks.append(name)
        self.background.append(coro)
        return types.SimpleNamespace(done=lambda: False, cancel=lambda: None, add_done_callback=lambda _cb: None)

    async_create_background_task = async_create_task


class Tank:
    def __init__(self, config, states, curves, start):
        Clock.now = start
        asyncio.sleep = _story_sleep
        ids = random.Random(52)
        uuid.uuid4 = lambda: uuid.UUID(int=ids.getrandbits(128), version=4)
        self.curves = curves
        self.entry = FakeEntry(options={integration.CONF_SETTINGS: config}, entry_id="demo_entry")
        self.hass = _Hass(entries=[self.entry])
        self.attributes = {entity: state["attributes"] for entity, state in states.items()}
        for entity, state in states.items():
            self.set(entity, state["state"])
        self.hass.states.get = self.state
        self.timers = install_scheduler(integration)
        self.loop = asyncio.new_event_loop()
        integration._report_recorder_readings = self._recorder
        self.run(integration.small_screens.async_start(self.hass))  # setting up the integration starts these

    # -- time ------------------------------------------------------------- #

    def reading(self, entity, at):
        """The one definition of a sensor's history. The browser draws the same
        curve from the same numbers (site/src/demo/shim.ts, ``valueAt``)."""
        curve = self.curves[entity]
        seconds = at.timestamp()
        value = curve["base"]
        for amp, period_s, phase in curve["waves"]:
            value += amp * math.sin(2 * math.pi * seconds / period_s + phase)
        for amp, peak, width_s in curve.get("bumps", ()):
            value += amp * math.exp(-(((seconds - real_datetime.fromisoformat(peak).timestamp()) / width_s) ** 2))
        return round(value, curve["dp"])

    def set(self, entity, value):
        self.hass.states.set(entity, FakeState(value, last_changed=Clock.now))

    def state(self, entity):
        """What Home Assistant would say right now: a sensor reads its curve
        unless something set it this very moment, and everything is fresh."""
        held = self.hass.states._states.get(entity)
        if held is None:
            return None
        value = held.state
        if entity in self.curves and held.last_changed != Clock.now:
            value = str(self.reading(entity, Clock.now))
        return FakeState(value, self.attributes.get(entity), last_changed=Clock.now)

    def advance(self, to):
        """Move the clock on, firing the stop timers that fall due on the way."""
        while True:
            due = [r for r in self.timers.pending() if r["run_at"] <= to]
            if not due:
                break
            timer = min(due, key=lambda r: r["run_at"])
            timer["cancelled"] = True
            Clock.now = max(Clock.now, timer["run_at"])
            self.run(timer["callback"](Clock.now))
        self.timers.scheduled = self.timers.pending()
        Clock.now = max(Clock.now, to)

    async def _recorder(self, _hass, config, params, start, end, cap=240):
        readings = {}
        for param in params:
            entity = ((config.get("sensors") or {}).get(param) or {}).get("entity_id")
            if entity in self.curves:
                stop = min(end, Clock.now)
                step = (stop - start) / cap
                readings[param] = [{"t": (start + step * i).isoformat(), "v": self.reading(entity, start + step * i)}
                                   for i in range(cap)]
        return readings

    # -- the backend ------------------------------------------------------ #

    def run(self, coro):
        async def drain():
            result = await coro if inspect.isawaitable(coro) else coro
            while self.hass.background:
                await self.hass.background.pop(0)
            return result
        return self.loop.run_until_complete(drain())

    def ask(self, command, **params):
        """Send one command the way the panel does. Returns (payload, error)."""
        connection = FakeConnection()
        try:
            self.run(COMMANDS[command].handler(self.hass, connection, {"id": 1, "type": command, **params}))
        except Exception as crash:  # any crash at all: whoever reads the gate needs the command's name
            traceback.print_exc()
            return None, f"it crashed with {crash!r}"
        if connection.errors:
            return None, f"{connection.errors[-1].code}: {connection.errors[-1].message}"
        if not connection.results:
            return None, "it sent no answer"
        return connection.results[-1].payload, None

    def do(self, command, **params):
        payload, error = self.ask(f"openreef/{command}", **params)
        if error:
            raise StoryRefused(f"openreef/{command} {params} at {Clock.now:%Y-%m-%d %H:%M} was refused: {error}")
        return payload

    def fingerprint(self):
        """Everything a write could have touched."""
        return (json.dumps(self.config, sort_keys=True), len(self.hass.services.calls), len(self.hass.tasks),
                len(self.hass.bus.events), {entity: self.hass.states.get(entity).state for entity in self.attributes})

    def snapshot(self):
        stamp = Clock.now.isoformat()
        return {entity: {"state": self.hass.states.get(entity).state, "attributes": attributes,
                         "last_changed": stamp, "last_updated": stamp}
                for entity, attributes in self.attributes.items()}

    @property
    def config(self):
        return self.entry.options[integration.CONF_SETTINGS]
