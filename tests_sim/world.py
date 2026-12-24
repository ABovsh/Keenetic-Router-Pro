"""Virtual time, and Home Assistant lives around one or two routers.

The real integration runs in a real Home Assistant with its real HTTP sessions.
Only the wire is replaced: a request reaches a router from ``router.py`` that
keeps its own truth. The event loop jumps to its next timer whenever nothing
else can run, so polls, retries, timeouts and backoff all happen, and a day
takes seconds.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import logging
import sys
import time
import traceback
from datetime import UTC, datetime
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any

import aiohttp
from homeassistant import bootstrap, loader
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import CoreState, callback
from homeassistant.helpers import (
    aiohttp_client,
    area_registry,
    category_registry,
    device_registry,
    entity,
    entity_registry,
    event,
    floor_registry,
    frame,
    issue_registry,
    label_registry,
    restore_state,
)
from homeassistant.helpers.entity_component import DATA_INSTANCES
from homeassistant.util import dt as dt_util
from multidict import CIMultiDict
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_test_home_assistant,
    mock_storage,
)
from yarl import URL

from .router import LOGIN, SECRET, TOKEN, Router

DOMAIN = "keenetic_router_pro"
PACKAGE = f"custom_components.{DOMAIN}"
ENTRY_ID, SECOND_ID = "sim", "neighbour"
START = 1_800_000_000.0
_REGISTRIES = (
    area_registry, category_registry, device_registry, entity_registry,
    floor_registry, issue_registry, label_registry,
)
_SERVICES = {"number": ("set_value", "value"), "select": ("select_option", "option")}
EVENTS = ("new_device", "client_connected", "client_disconnected", "wan_failover")


class Clock:
    """The one clock: Home Assistant, the integration and the routers read it."""

    def __init__(self, start: float = START) -> None:
        self.start, self.offset = start, 0.0

    def monotonic(self) -> float:
        return 1_000_000.0 + self.offset

    def time(self) -> float:
        return self.start + self.offset

    @property
    def minutes(self) -> float:
        return round(self.offset / 60, 1)


class VirtualLoop(asyncio.SelectorEventLoop):
    """Jumps to the next timer when idle, but waits for real executor jobs."""

    def __init__(self, clock: Clock) -> None:
        self._clock, self._jobs = clock, 0
        super().__init__()
        real_select = self._selector.select

        def select(timeout: float | None = None):
            if timeout is not None and timeout <= 0:
                return real_select(timeout)
            if self._jobs or timeout is None:
                return real_select(0.05)
            events = real_select(0)
            if not events:
                clock.offset += timeout
            return events

        self._selector.select = select

    def time(self) -> float:
        return self._clock.monotonic()

    def run_in_executor(self, executor, func, *args):
        self._jobs += 1
        future = super().run_in_executor(executor, func, *args)
        future.add_done_callback(self._job_done)
        return future

    def _job_done(self, _future) -> None:
        self._jobs -= 1


class LogRecorder(logging.Handler):
    """Everything the integration logs at warning or above, and every error."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.rows: list[tuple[str, str]] = []

    def emit(self, record: logging.LogRecord) -> None:
        if record.levelno >= logging.ERROR or DOMAIN in record.name:
            text = record.getMessage()
            if record.exc_info:
                frames = traceback.extract_tb(record.exc_info[2])[-4:]
                where = " > ".join(f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in frames)
                text += f" | {record.exc_info[1]!r} at {where}"
            self.rows.append((record.levelname, text))


class Reply:
    """What the integration needs of an aiohttp response."""

    def __init__(self, status: int, body: Any, headers: list[tuple[str, str]]) -> None:
        self.status, self._body = status, body
        kind = "text/plain" if isinstance(body, str) else "application/json"
        self.headers = CIMultiDict([("Content-Type", kind), *headers])
        self.cookies = SimpleCookie()
        for name, value in headers:
            if name == "Set-Cookie":
                self.cookies.load(value)

    async def text(self, *_a, **_k) -> str:
        return self._body if isinstance(self._body, str) else json.dumps(self._body)

    async def read(self) -> bytes:
        return (await self.text()).encode()

    async def json(self, *_a, **_k) -> Any:
        # A copy: the integration may write into what it received.
        return json.loads(await self.text())

    @property
    def ok(self) -> bool:
        return self.status < 400

    def raise_for_status(self) -> None:
        if not self.ok:
            raise aiohttp.ClientError(self.status)

    def release(self) -> None:
        """Nothing to give back."""

    close = release

    async def wait_for_close(self) -> None:
        """Nothing to wait for."""

    async def __aenter__(self) -> Reply:
        return self

    async def __aexit__(self, *_exc) -> None:
        """Nothing to close."""


class World:
    """One router under test, perhaps a second one, any number of Home Assistant lives."""

    def __init__(
        self, routers: list[Router], clock: Clock, *, tracked: list[str], options: dict, access: str
    ) -> None:
        self.router, self.clock = routers[0], clock
        self.routers = {router.host: router for router in routers}
        self.access = access
        self.data = [self._entry_data(router, tracked if not index else []) for index, router in enumerate(routers)]
        self.options = [options, {"client_sensors": "off"}]
        self.store: dict[str, Any] = {}
        self.hass = self._context = None
        self.entries: list[Any] = []
        self.log = LogRecorder()
        self.events: list[tuple[float, str, dict]] = []
        self.changes: list[tuple[float, str, Any]] = []
        self.names: dict[str, str] = {}
        self.heard = asyncio.Event()

    def _entry_data(self, router: Router, tracked: list[str]) -> dict[str, Any]:
        data = {
            "host": router.host, "port": 80, "username": LOGIN, "password": SECRET, "ssl": False,
            "use_challenge_auth": router.model.challenge, "connection_mode": "direct",
            "tracked_clients": [
                {"mac": mac, "name": router.clients[mac].name, "ip": router.clients[mac].ip} for mac in tracked
            ],
        }
        if self.access == "token" and router.model.tokens and self._knows_tokens():
            data |= {"access_token": TOKEN, "ssl": True, "port": 443}
            # As the setup form stores it: a token takes the place of the password.
            for name in ("username", "password", "use_challenge_auth"):
                del data[name]
        return data

    @staticmethod
    def _knows_tokens() -> bool:
        return hasattr(sys.modules.get(f"{PACKAGE}.config_flow"), "CONF_ACCESS_TOKEN")

    # -- Home Assistant lives

    @property
    def entry(self):
        return self.entries[0]

    async def start(self) -> None:
        self._context = async_test_home_assistant(load_registries=False, initial_state=CoreState.not_running)
        hass = self.hass = await self._context.__aenter__()
        for registry in _REGISTRIES:
            await registry.async_load(hass)
        await restore_state.async_load(hass)
        hass.data[bootstrap.DATA_REGISTRIES_LOADED] = None
        frame.async_setup(hass)
        await hass.config.async_set_time_zone("Europe/Kyiv")
        hass.data.pop(loader.DATA_CUSTOM_COMPONENTS, None)
        for name in EVENTS:
            hass.bus.async_listen(f"{DOMAIN}_{name}", self._on_event)
        hass.bus.async_listen("state_changed", self._on_change)
        self.names = {}
        self.entries = [
            MockConfigEntry(
                domain=DOMAIN, unique_id=data["host"], entry_id=entry_id, title=title,
                data=data, options=options, version=1,
            )
            for data, options, entry_id, title in zip(
                self.data, self.options, (ENTRY_ID, SECOND_ID), ("Router", "Neighbour"), strict=False
            )
        ]
        for entry in self.entries:
            entry.add_to_hass(hass)
        await asyncio.gather(*(
            hass.config_entries.async_setup(entry.entry_id) for entry in self.entries
        ))
        hass.set_state(CoreState.running)
        hass.bus.async_fire("homeassistant_start")
        hass.bus.async_fire("homeassistant_started")
        await asyncio.sleep(1)

    async def stop(self, *, crash: bool = False) -> None:
        """End this life; a crash keeps only what storage already held."""
        saved = copy.deepcopy(self.store) if crash else None
        self.data = [dict(entry.data) for entry in self.entries]
        self.options = [dict(entry.options) for entry in self.entries]
        await self.hass.async_stop(force=True)
        await self._context.__aexit__(None, None, None)
        if saved is not None:
            self.store.clear()
            self.store.update(saved)
        self.hass = None
        # A process that ended keeps no timers and no tasks.
        loop = asyncio.get_running_loop()
        for handle in list(loop._scheduled):
            handle.cancel()
        for task in asyncio.all_tasks():
            if task is not asyncio.current_task():
                task.cancel()
        await asyncio.sleep(0)

    async def reload(self, which: int = 0) -> bool:
        return await self.hass.config_entries.async_reload(self.entries[which].entry_id)

    @callback
    def _on_event(self, heard) -> None:
        data = dict(heard.data)
        if data.get("entry_id", ENTRY_ID) == ENTRY_ID:
            name = heard.event_type.removeprefix(f"{DOMAIN}_")
            self.events.append((self.clock.monotonic(), name, data))

    @callback
    def _on_change(self, heard) -> None:
        name = self.name_of(heard.data["entity_id"])
        if name is not None:
            self.changes.append((self.clock.monotonic(), name, heard.data["new_state"]))

    # -- time

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
        for router in self.routers.values():
            router.tick()

    async def until_polled(self) -> None:
        """Wait for the next request to the router under test, and stop in the middle of it."""
        self.heard.clear()
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(200):
                await self.heard.wait()

    # -- the wire

    async def request(self, session, method: str, url: Any, **options: Any) -> Reply:
        """One request as the network carries it, sessions and cookie jars included."""
        if session.closed:
            raise RuntimeError("Session is closed")
        url = URL(str(url))
        headers = {**session.headers, **(options.get("headers") or {})}
        if "Cookie" not in headers:
            jar = session.cookie_jar.filter_cookies(url)
            if jar:
                headers["Cookie"] = "; ".join(f"{name}={morsel.value}" for name, morsel in jar.items())
        router = self.routers.get(url.host)
        if router is None:
            await asyncio.sleep(0.2)
            return Reply(404, "Not Found", [])
        router.tick()
        if router is self.router:
            self.heard.set()
        slow = router.latency
        if router.broken.get(url.path.removeprefix("/rci/")) == "slow":
            slow = 40.0
        await asyncio.sleep(slow)
        router.tick()
        if session.closed:
            raise aiohttp.ClientConnectionError("Connector is closed")
        if not router.net:
            await asyncio.sleep(3600)
        if not router.powered or not router.answers:
            raise aiohttp.ClientConnectionError("Connect call failed")
        status, body, extra = router.answer(method, url.path, headers, options.get("params"), options.get("json"))
        if router.lost_replies or router.lose_command_reply and method == "POST" and (
            router.commands and router.commands[-1][0] >= self.clock.monotonic() - 1
        ):
            await asyncio.sleep(3600)
        if router.uneven:
            await asyncio.sleep(router.random.choice((0.0, 0.1, 0.4, 1.5)))
        reply = Reply(status, body, extra)
        session.cookie_jar.update_cookies(reply.cookies, url)
        return reply

    # -- what a person sees and does

    @property
    def loaded(self) -> bool:
        return self.hass is not None and self.entry.state is ConfigEntryState.LOADED

    def name_of(self, entity_id: str) -> str | None:
        """The name inside the integration of one entity of the router under test."""
        if entity_id not in self.names:
            row = entity_registry.async_get(self.hass).async_get(entity_id)
            if row is None:
                return None
            unique = str(row.unique_id)
            if row.config_entry_id == ENTRY_ID:
                self.names[entity_id] = unique.removeprefix(f"{ENTRY_ID}_")
            elif row.config_entry_id == SECOND_ID:
                self.names[entity_id] = "second:" + unique.removeprefix(f"{SECOND_ID}_")
            else:
                return None
        return self.names[entity_id]

    def entities(self) -> dict[str, Any]:
        """Every entity by its short name; those of the second router start with ``second:``."""
        if self.hass is None:
            return {}
        known = self.names.get
        named = {
            known(state.entity_id) or self.name_of(state.entity_id): state for state in self.hass.states.async_all()
        }
        named.pop(None, None)
        return named

    def value(self, name: str) -> str | None:
        state = self.entities().get(name)
        return None if state is None else state.state

    async def call(self, name: str, value: Any = None) -> str | None:
        """Use a control as a person would; the refusal text, or None."""
        state = self.entities().get(name)
        if state is None or state.state == "unavailable":
            return "unavailable"
        found = self.hass.data[DATA_INSTANCES][state.domain].get_entity(state.entity_id)
        if found is None or not found.available:
            return "unavailable"
        if state.domain == "switch":
            service, data = "turn_on" if value else "turn_off", {}
        elif state.domain == "button":
            service, data = "press", {}
        elif state.domain == "update":
            service, data = "install", {}
        else:
            service, key = _SERVICES[state.domain]
            data = {key: value}
        try:
            await self.hass.services.async_call(
                state.domain, service, {"entity_id": state.entity_id, **data}, blocking=True
            )
        except Exception as err:  # noqa: BLE001 - every refusal is an answer
            return repr(err)
        return None


class _AnyDatetime(type):
    def __instancecheck__(cls, thing) -> bool:
        return isinstance(thing, datetime)


@contextlib.contextmanager
def virtual_time(clock: Clock):
    """Every clock Home Assistant and the integration read, private copies included."""

    def utcnow() -> datetime:
        return datetime.fromtimestamp(clock.time(), UTC)

    def now(zone=None) -> datetime:
        return datetime.fromtimestamp(clock.time(), zone or dt_util.get_default_time_zone())

    class VirtualDatetime(datetime, metaclass=_AnyDatetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(clock.time(), tz)

        @classmethod
        def utcnow(cls):
            return datetime.fromtimestamp(clock.time(), UTC).replace(tzinfo=None)

    copies = {
        time.time: clock.time, time.monotonic: clock.monotonic,
        dt_util.utcnow: utcnow, dt_util.now: now, datetime: VirtualDatetime,
    }
    places = [
        (time, "time", clock.time), (time, "monotonic", clock.monotonic),
        (dt_util, "utcnow", utcnow), (dt_util, "now", now),
        (entity, "timer", clock.time),
        (event, "time_tracker_utcnow", utcnow), (event, "time_tracker_timestamp", clock.time),
    ]
    for name, module in list(sys.modules.items()):
        if name.startswith(PACKAGE):
            for attribute, value in list(vars(module).items()):
                with contextlib.suppress(TypeError):
                    if value in copies:
                        places.append((module, attribute, copies[value]))
    real = [(place, name, getattr(place, name)) for place, name, _ in places]
    for place, name, virtual in places:
        setattr(place, name, virtual)
    try:
        yield
    finally:
        for place, name, value in real:
            setattr(place, name, value)


@contextlib.contextmanager
def virtual_wire(world: World):
    """Real sessions, connectors that never dial, requests that reach the world."""

    async def request(session, method, url, **options):
        return await world.request(session, method, url, **options)

    real = (
        aiohttp.ClientSession._request, aiohttp_client._async_get_connector,
        entity.Entity.entity_registry_enabled_default,
    )
    aiohttp.ClientSession._request = request
    aiohttp_client._async_get_connector = lambda *_a, **_k: aiohttp.TCPConnector(
        resolver=aiohttp.ThreadedResolver()
    )
    # What starts disabled works too, and hides its bugs longest.
    entity.Entity.entity_registry_enabled_default = property(lambda _self: True)
    try:
        yield
    finally:
        (
            aiohttp.ClientSession._request, aiohttp_client._async_get_connector,
            entity.Entity.entity_registry_enabled_default,
        ) = real


def run_world(scenario, make_routers, **world_options):
    """Run ``await scenario(world)`` in virtual time and return its result."""
    clock = Clock()
    loop = VirtualLoop(clock)
    asyncio.set_event_loop(loop)
    world = World(make_routers(clock), clock, **world_options)
    root, level = logging.getLogger(), logging.getLogger().level
    root.addHandler(world.log)
    root.setLevel(logging.WARNING)

    async def main():
        with mock_storage(world.store):
            try:
                return await scenario(world)
            finally:
                if world.hass is not None:
                    with contextlib.suppress(Exception):
                        await world.stop()

    try:
        with virtual_time(clock), virtual_wire(world):
            return loop.run_until_complete(main())
    finally:
        root.removeHandler(world.log)
        root.setLevel(level)
        for task in asyncio.all_tasks(loop):
            task.cancel()
        with contextlib.suppress(Exception):
            loop.run_until_complete(asyncio.sleep(0))
        loop.close()
        asyncio.set_event_loop(None)
