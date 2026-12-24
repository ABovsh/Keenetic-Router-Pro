"""Regression tests for defects found by the simulated lives in ``tests_sim``."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import aiohttp
import pytest
from conftest import TEST_HOST, TEST_PASSWORD, TEST_USERNAME
from homeassistant.exceptions import ConfigEntryAuthFailed
from tests.test_hardening_rc_2026_12_20 import (
    ENTRY,
    HOSTS,
    INTERFACES,
    PHONE,
    REFUSED,
    _started,
)
from tests.test_ipsec_merge import _ESTABLISHED
from tests.test_ping_check import _PING, _WAN, _profile
from tests.test_refresh_request_log import _tick

from custom_components.keenetic_router_pro.api import (
    KeeneticApiError,
    KeeneticAuthError,
    KeeneticClient,
)
from custom_components.keenetic_router_pro.binary_sensor import (
    KeeneticCryptoMapConnectedSensor,
    KeeneticWanConnectedSensor,
)
from custom_components.keenetic_router_pro.device_tracker import KeeneticClientTracker
from custom_components.keenetic_router_pro.entity import UptimeMixin
from custom_components.keenetic_router_pro.number import KeeneticClientRateLimitNumber
from custom_components.keenetic_router_pro.select import (
    DENY_POLICY_OPTION,
    KeeneticClientPolicySelect,
)
from custom_components.keenetic_router_pro.sensor.client import (
    KeeneticClientLastSeenSensor,
    KeeneticClientUptimeSensor,
)
from custom_components.keenetic_router_pro.sensor.clients import KeeneticConnectedClientsSensor
from custom_components.keenetic_router_pro.sensor.mesh import KeeneticMeshSystemStateSensor
from custom_components.keenetic_router_pro.sensor.network import (
    KeeneticWanLinkDowntimeSensor,
    KeeneticWanPublicIpSensor,
)
from test_api_lifecycle import FakeResponse, FakeSession

SETTINGS = "ip/hotspot/host"
POLICIES = "ip/policy"


# --- A router that is gone ---


@pytest.mark.parametrize("lost", [TimeoutError(), aiohttp.ClientConnectionError("gone")])
async def test_a_router_that_is_gone_is_called_unreachable(lost) -> None:
    """The real transport hides the cause of an error, so it must say it itself."""
    coordinator, session = await _started(True)
    await _tick(coordinator, session)

    async def no_reply(*_args, **_kwargs):
        raise lost

    session.request = session.get = no_reply
    for _ in range(3):
        await _tick(coordinator, session)
        assert coordinator.router_observation.state == "delayed"
        assert coordinator.router_observation.reason == "transport_loss"
    with pytest.raises(Exception, match="Critical router fetch failed"):
        await _tick(coordinator, session)
    assert coordinator.router_observation.state == "unreachable"


# --- Answers of the wrong shape ---


@pytest.mark.parametrize("answer", ["busy", ["busy"], 7])
async def test_nonsense_instead_of_interfaces_is_a_failed_read(answer) -> None:
    """Published, it broke the entities and with them every later poll."""
    coordinator, session = await _started()
    await _tick(coordinator, session)
    known = coordinator.data["interfaces"]
    session.payloads[INTERFACES] = answer
    await _tick(coordinator, session)
    assert coordinator.data["interfaces"] == known
    assert coordinator.data["wan_failover"] is None


# --- A wrong password on firmware that knows only Basic ---


@pytest.mark.parametrize("status", [404, 405])
async def test_wrong_password_without_a_challenge_page_is_a_rejection(status) -> None:
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, use_challenge_auth=False)
    client._session = FakeSession([
        FakeResponse(401, text="denied"),  # Basic
        FakeResponse(status, text="Not Found"),  # there is no /auth to try
    ])
    with pytest.raises(KeeneticAuthError):
        await client._ensure_auth()
    assert client._use_challenge_auth is False


async def test_a_sick_challenge_page_is_not_a_rejection() -> None:
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, use_challenge_auth=False)
    client._session = FakeSession([FakeResponse(401, text="denied"), FakeResponse(503, text="busy")])
    with pytest.raises(KeeneticApiError) as error:
        await client._ensure_auth()
    assert not isinstance(error.value, KeeneticAuthError)


async def test_wrong_password_on_basic_firmware_asks_for_a_new_one() -> None:
    coordinator, session = await _started()
    await _tick(coordinator, session)

    class Refusing:
        async def get(self, url, **_kwargs):
            return FakeResponse(404 if url.endswith("/auth") else 401, text="no")

        async def request(self, *_args, **_kwargs):
            return FakeResponse(401, text="no")

    coordinator.client._session = Refusing()
    with pytest.raises(ConfigEntryAuthFailed):
        await _tick(coordinator, session)


# --- "Not found" from a path that has worked ---


async def test_one_missing_answer_does_not_unblock_a_client() -> None:
    coordinator, session = await _started()
    session.payloads[SETTINGS] = {"host": [{"mac": PHONE, "access": "deny"}]}
    await _tick(coordinator, session)
    policy = KeeneticClientPolicySelect(coordinator, ENTRY, coordinator.client, PHONE, "Phone", None, {})
    assert policy.current_option == DENY_POLICY_OPTION
    session.status[SETTINGS] = 404
    for _ in range(3):
        await _tick(coordinator, session)
        assert policy.current_option == DENY_POLICY_OPTION


async def test_policy_names_survive_a_booting_router() -> None:
    coordinator, session = await _started()
    session.payloads[SETTINGS] = {"host": [{"mac": PHONE, "policy": "Kids", "access": "permit"}]}
    await _tick(coordinator, session)
    policy = KeeneticClientPolicySelect(coordinator, ENTRY, coordinator.client, PHONE, "Phone", None, {})
    session.status[POLICIES] = 404
    coordinator._refresh_count = 15
    await _tick(coordinator, session)
    assert policy.current_option == "Kids"


async def test_policy_names_missed_at_the_start_are_read_again_soon() -> None:
    """Both start after a power cut: the router answers before its services do."""
    coordinator, session = await _started()
    session.payloads["show/system"] = {**session.payloads["show/system"], "uptime": 50}
    session.payloads[SETTINGS] = {"host": [{"mac": PHONE, "policy": "Kids", "access": "permit"}]}
    session.status[POLICIES] = 404
    await _tick(coordinator, session)
    session.status.clear()
    await _tick(coordinator, session)
    policy = KeeneticClientPolicySelect(coordinator, ENTRY, coordinator.client, PHONE, "Phone", None, {})
    assert policy.current_option == "Kids"


async def test_settings_that_stay_away_are_not_read_as_defaults() -> None:
    coordinator, session = await _started()
    session.payloads[SETTINGS] = {"host": [{"mac": PHONE, "access": "deny"}]}
    await _tick(coordinator, session)
    policy = KeeneticClientPolicySelect(coordinator, ENTRY, coordinator.client, PHONE, "Phone", None, {})
    session.status[SETTINGS] = 404
    for _ in range(8):
        coordinator._refresh_count = 3
        await _tick(coordinator, session)
        assert policy.current_option == DENY_POLICY_OPTION


@pytest.mark.parametrize("path", ["show/ipsec", "crypto/map"])
async def test_one_missing_ipsec_answer_does_not_take_the_tunnel_down(path) -> None:
    coordinator, session = await _started()
    session.payloads["crypto/map"] = {"s2s": {"enable": True}}
    session.payloads["show/ipsec"] = {"ipsec_statusall": _ESTABLISHED}
    await _tick(coordinator, session)
    tunnel = KeeneticCryptoMapConnectedSensor(coordinator, ENTRY, "s2s")
    session.status[path] = 404
    coordinator._refresh_count = 3
    await _tick(coordinator, session)
    assert tunnel.available
    assert tunnel.is_on


@pytest.mark.parametrize("batch", [True, False])
@pytest.mark.parametrize("answer", ["missing", "busy", 7])
async def test_device_table_that_stays_away_does_not_send_everybody_away(batch, answer) -> None:
    """The saved settings behind it know no presence, so they never replace it."""
    coordinator, session = await _started(batch)
    known = session.payloads[HOSTS]
    await _tick(coordinator, session)
    tracker = KeeneticClientTracker(coordinator, ENTRY, PHONE, "Phone")
    count = KeeneticConnectedClientsSensor(coordinator, ENTRY)
    online = count.native_value
    assert tracker.is_connected
    for path in (HOSTS, "show/ip/hotspot"):
        if answer == "missing":
            session.status[path] = 404
        else:
            session.payloads[path] = answer
    for poll in range(8):
        await _tick(coordinator, session)
        assert not tracker.available
        assert PHONE not in coordinator.data["disconnected_clients"]
        # The number stands for a while, then it is unknown.
        assert count.available is (poll < 3)
        assert count.native_value == online
    session.status.clear()
    session.payloads[HOSTS] = known
    session.payloads["show/ip/hotspot"] = {"host": known}
    await _tick(coordinator, session)
    assert tracker.available
    assert tracker.is_connected
    assert count.available


async def test_an_empty_device_table_is_believed_only_when_it_stays_empty() -> None:
    coordinator, session = await _started()
    session.payloads[HOSTS] = {"host": [{"mac": PHONE, "registered": True, "active": True}]}
    await _tick(coordinator, session)
    session.payloads[HOSTS] = {"host": []}
    for _ in range(3):
        await _tick(coordinator, session)
        assert PHONE not in coordinator.data["disconnected_clients"]
        assert coordinator.data["clients_stale"]
    await _tick(coordinator, session)
    assert not coordinator.data["clients_stale"]
    assert PHONE in coordinator.data["disconnected_clients"]


# --- A line without an address ---


async def test_a_line_that_lost_its_lease_is_down_not_unknown() -> None:
    """The router checks nothing on a line without an address."""
    coordinator, session = await _started()
    row = {**session.payloads[INTERFACES][_WAN], "link": "up", "address": "192.0.2.2/24"}
    session.payloads[INTERFACES] = {_WAN: row}
    session.payloads[_PING] = {"pingcheck": [_profile("pass")]}
    await _tick(coordinator, session)
    connected = KeeneticWanConnectedSensor(coordinator, ENTRY, _WAN)
    address = KeeneticWanPublicIpSensor(coordinator, ENTRY, _WAN)
    clock = KeeneticWanLinkDowntimeSensor(coordinator, ENTRY, _WAN)
    assert connected.is_on
    assert address.native_value == "192.0.2.2"

    row["address"] = "0.0.0.0"
    session.payloads[_PING] = {"pingcheck": [_profile("not ready")]}
    for now in (0, 60, 120):
        await _tick(coordinator, session)
        clock._now = lambda now=now: now
        clock._handle_coordinator_update()
        assert connected.available
        assert connected.is_on is False
        assert address.native_value is None
    assert clock._seconds == 120


# --- The bandwidth limit of a device that is away ---


async def test_limit_of_an_absent_device_is_the_last_one_read() -> None:
    row = {"mac": PHONE, "traffic-shape": {"tx": 0}}
    coordinator = SimpleNamespace(data={"clients_by_mac": {PHONE: row}}, last_update_success=True)

    class Api:
        async def async_set_client_rate_limit(self, _mac, value):
            row["traffic-shape"] = {"tx": value}

    entity = KeeneticClientRateLimitNumber(coordinator, ENTRY, Api(), PHONE, "Phone")
    entity.async_write_ha_state = lambda: None
    await entity.async_set_native_value(4096)
    entity._handle_coordinator_update()
    row["traffic-shape"] = {"tx": 1024}  # changed on the router itself
    entity._handle_coordinator_update()
    assert entity.native_value == 1024
    coordinator.data["clients_by_mac"] = {}
    entity._handle_coordinator_update()
    assert entity.native_value == 1024


# --- A router that swallows requests ---


async def test_a_refresh_stops_asking_a_router_that_is_silent(monkeypatch) -> None:
    """Each timeout costs 25 seconds; all of them in a row kept old values up for a quarter of an hour."""
    coordinator, session = await _started(True)
    await _tick(coordinator, session)
    coordinator.client._request_timeout = 0.01
    asked = []

    async def silent(method, url, **kwargs):
        asked.append((method, url, kwargs.get("json")))
        await asyncio.sleep(3600)

    real, session.request = session.request, silent
    for _ in range(3):
        asked.clear()
        coordinator._refresh_count = 3
        await _tick(coordinator, session)
        # The batch, then the first four single reads.
        assert len(asked) <= 5

    # A command of a person is always tried.
    asked.clear()
    with pytest.raises(KeeneticApiError):
        await coordinator.client._rci_parse("interface PPPoE0 up")
    assert len(asked) == 1

    session.request = real
    await _tick(coordinator, session)
    assert coordinator.router_observation.state == "current"


async def test_two_silent_paths_do_not_stop_a_refresh_that_gets_answers() -> None:
    coordinator, session = await _started()
    await _tick(coordinator, session)
    coordinator.client._request_timeout = 0.01
    real, answered = session.request, []

    async def partly(method, url, **kwargs):
        if url.endswith(("/show/ping-check", "/show/ip/neighbour", "/show/ndns")):
            await asyncio.sleep(3600)
        answered.append(url)
        return await real(method, url, **kwargs)

    session.request = partly
    await _tick(coordinator, session)
    assert any(url.endswith("/rci/parse") or "interface/stat" in url for url in answered)


# --- Answers with a hole in them ---


async def test_ipsec_status_without_its_report_does_not_take_the_tunnel_down() -> None:
    coordinator, session = await _started()
    session.payloads["crypto/map"] = {"s2s": {"enable": True}}
    session.payloads["show/ipsec"] = {"ipsec_statusall": _ESTABLISHED}
    await _tick(coordinator, session)
    tunnel = KeeneticCryptoMapConnectedSensor(coordinator, ENTRY, "s2s")
    session.payloads["show/ipsec"] = {}
    coordinator._refresh_count = 3
    await _tick(coordinator, session)
    assert tunnel.is_on

    # With every tunnel switched off there is nothing to report.
    session.payloads["crypto/map"] = {"s2s": {"enable": False}}
    coordinator._refresh_count = 3
    await _tick(coordinator, session)
    assert tunnel.is_on is False


async def test_blocked_client_stays_blocked_when_its_settings_are_missing() -> None:
    """The live table says it is denied, whatever the settings read left out."""
    coordinator, session = await _started()
    session.payloads[SETTINGS] = {}
    session.payloads[HOSTS] = {"host": [{"mac": PHONE, "ip": "192.0.2.5", "active": True, "access": "deny"}]}
    await _tick(coordinator, session)
    asked = []

    async def write(_mac, policy, *, blocked=False):
        asked.append((policy, blocked))

    coordinator.client.async_set_client_policy = write
    policy = KeeneticClientPolicySelect(
        coordinator, ENTRY, coordinator.client, PHONE, "Phone", None, {"Kids": "Kids"}
    )
    policy.async_write_ha_state = lambda: None
    await policy._write_option("Kids")
    assert asked == [("Kids", True)]


@pytest.mark.parametrize("answer", ["missing", "busy", []])
async def test_ipsec_status_that_stays_away_is_unknown_not_down(answer) -> None:
    """The settings still list a tunnel that is switched on: its state is not known."""
    coordinator, session = await _started()
    session.payloads["crypto/map"] = {"s2s": {"enable": True}}
    session.payloads["show/ipsec"] = {"ipsec_statusall": _ESTABLISHED}
    await _tick(coordinator, session)
    tunnel = KeeneticCryptoMapConnectedSensor(coordinator, ENTRY, "s2s")
    if answer == "missing":
        session.status["show/ipsec"] = 404
    else:
        session.payloads["show/ipsec"] = answer
    for _ in range(8):
        coordinator._refresh_count = 3
        await _tick(coordinator, session)
        assert tunnel.is_on or not tunnel.available
    assert not tunnel.available


@pytest.mark.parametrize("how", ["http", "inline", "empty"])
async def test_one_missed_version_keeps_the_installed_firmware(how) -> None:
    coordinator, session = await _started()
    await _tick(coordinator, session)
    installed = coordinator.data["system"]["release"]
    assert installed
    if how == "http":
        session.status["show/version"] = 503
    else:
        session.payloads["show/version"] = REFUSED if how == "inline" else {}
    coordinator._refresh_count = 15
    await _tick(coordinator, session)
    assert coordinator.data["system"]["release"] == installed


async def test_one_empty_ping_check_does_not_restore_the_internet() -> None:
    coordinator, session = await _started()
    session.payloads[INTERFACES] = {_WAN: session.payloads[INTERFACES][_WAN]}
    session.payloads[_PING] = {"pingcheck": [_profile("fail")]}
    await _tick(coordinator, session)
    connected = KeeneticWanConnectedSensor(coordinator, ENTRY, _WAN)
    assert connected.is_on is False
    session.payloads[_PING] = {}
    for _ in range(3):
        await _tick(coordinator, session)
        assert not connected.is_on


@pytest.mark.parametrize("answer", ["missing", []])
async def test_an_extender_is_not_doubled_while_the_router_starts(answer) -> None:
    """Its table comes up after the device list, which knows it only by its MAC."""
    client = KeeneticClient("192.0.2.1", "user", "pass")
    client._last_seen_uptime = 90
    extender = {"mac": "02:00:00:00:00:a1", "system-mode": "extender", "active": True}

    async def read(_path, **_kwargs):
        if answer == "missing":
            raise KeeneticApiError('not found: "member"')
        return answer

    client._rci_get = read
    with pytest.raises(KeeneticApiError):
        await client.async_get_mesh_nodes([extender])
    client._last_seen_uptime = 90_000
    assert [node["id"] for node in await client.async_get_mesh_nodes([extender])] == [extender["mac"]]


async def test_an_unreadable_neighbour_table_is_not_an_empty_one() -> None:
    """Without a link field only this table tells that a device has left."""
    client = KeeneticClient("192.0.2.1", "user", "pass")

    async def read(_path, **_kwargs):
        return "busy"

    client._rci_get = client._rci_parse = read
    with pytest.raises(KeeneticApiError):
        await client.async_get_ip_neighbours()


def test_last_seen_is_the_latest_departure_not_the_first() -> None:
    """While the device is home the entity is unavailable, so nobody reads its value."""
    away = {"mac": PHONE, "active": False, "link": "down", "last-seen": 4000}
    coordinator = SimpleNamespace(data={"clients_by_mac": {PHONE: away}}, last_update_success=True)
    sensor = KeeneticClientLastSeenSensor(coordinator, ENTRY, PHONE, "Phone")
    sensor.async_write_ha_state = lambda: None
    first = sensor.native_value
    coordinator.data = {"clients_by_mac": {PHONE: {"mac": PHONE, "active": True, "link": "up", "last-seen": 1}}}
    sensor._handle_coordinator_update()
    assert not sensor.available
    coordinator.data = {"clients_by_mac": {PHONE: {**away, "last-seen": 30}}}
    sensor._handle_coordinator_update()
    assert (sensor.native_value - first).total_seconds() > 3900


async def test_nobody_arrives_when_the_first_device_table_is_late() -> None:
    """The devices that were there all along are met, not announced."""
    coordinator, session = await _started()
    session.status[HOSTS] = session.status["show/ip/hotspot"] = 503
    await _tick(coordinator, session)
    mesh = KeeneticMeshSystemStateSensor(coordinator, ENTRY)
    assert not mesh.available  # rather than "no_nodes"
    session.status.clear()
    session.payloads[HOSTS] = {"host": [{"mac": PHONE, "active": True, "link": "up"}]}
    await _tick(coordinator, session)
    assert coordinator.data["online_clients"]
    assert not coordinator.data["connected_clients"]


async def test_a_policy_is_unknown_until_the_saved_settings_are_read() -> None:
    coordinator, session = await _started()
    saved = "ip/hotspot/host"
    session.payloads[HOSTS] = {"host": [{"mac": PHONE, "active": True, "link": "up", "access": "permit"}]}
    session.payloads[saved] = {"host": [{"mac": PHONE, "access": "permit"}]}
    session.status[saved] = 503
    await _tick(coordinator, session)
    policy = KeeneticClientPolicySelect(
        coordinator, ENTRY, coordinator.client, PHONE, "Phone", None, {}
    )
    assert policy.current_option is None
    session.payloads[HOSTS]["host"][0]["access"] = "deny"
    await _tick(coordinator, session)
    assert policy.current_option == DENY_POLICY_OPTION
    session.payloads[HOSTS]["host"][0]["access"] = "permit"
    session.status.clear()
    await _tick(coordinator, session)
    assert policy.current_option == "Default"


async def test_extenders_are_looked_for_in_the_first_device_table_that_comes() -> None:
    """A late table brought them as devices, and for two minutes there were "no nodes"."""
    coordinator, session = await _started()
    session.status[HOSTS] = session.status["show/ip/hotspot"] = 503
    await _tick(coordinator, session)
    session.status.clear()
    extender = {"mac": "02:00:00:00:00:a1", "system-mode": "extender", "active": True, "link": "up"}
    session.payloads[HOSTS] = {"host": [extender]}
    await _tick(coordinator, session)
    assert coordinator.data["mesh_nodes"]


class _Uptime(UptimeMixin):
    def _now(self) -> datetime:
        return datetime(2026, 12, 24, tzinfo=timezone.utc) + timedelta(seconds=time.monotonic())


def _shown_starts(monkeypatch, readings) -> list[int]:
    """The start shown, as seconds of the test, after each (moment, uptime)."""
    sensor, shown = _Uptime(), []
    for moment, seconds in readings:
        monkeypatch.setattr(time, "monotonic", lambda moment=moment: float(moment))
        start = sensor._publish_uptime(seconds)
        shown.append(round((start - datetime(2026, 12, 24, tzinfo=timezone.utc)).total_seconds()))
    return shown


def test_a_reboot_hidden_by_an_outage_moves_the_start(monkeypatch) -> None:
    """The counter is ahead of the last one read, but time is further ahead."""
    assert _shown_starts(monkeypatch, [(1000, 300), (1060, 360), (2100, 400), (2160, 460)]) == [
        700, 700, 1700, 1700,
    ]


def test_two_reboots_in_a_row_are_told_apart(monkeypatch) -> None:
    assert _shown_starts(monkeypatch, [(1000, 60), (1200, 140), (1260, 200)]) == [940, 1060, 1060]


def test_a_slow_or_repeated_counter_does_not_move_the_start(monkeypatch) -> None:
    """Some counters run a few percent slow; an old reading may be shown again."""
    slow = [(1000 + 60 * n, 600 + 57 * n) for n in range(600)]
    assert set(_shown_starts(monkeypatch, slow)) == {400}
    kept = [(1000, 600), *((1000 + 60 * n, 600) for n in range(1, 9)), (1540, 1140)]
    assert set(_shown_starts(monkeypatch, kept)) == {400}
    # A long outage without a reboot, on the same slow counter.
    assert set(_shown_starts(monkeypatch, [(1000, 600), (37_000, 35_000)])) == {400}


def test_a_device_session_hidden_by_an_outage_moves_the_start(monkeypatch) -> None:
    row = {"mac": PHONE, "active": True, "link": "up", "uptime": 300}
    coordinator = SimpleNamespace(data={"clients_by_mac": {PHONE: row}}, last_update_success=True)
    sensor = KeeneticClientUptimeSensor(coordinator, ENTRY, PHONE, "Phone")
    monkeypatch.setattr(time, "monotonic", lambda: 1000.0)
    first = sensor.native_value
    coordinator.data = {"clients_by_mac": {PHONE: {**row, "uptime": 320}}}
    assert sensor.native_value == first
    monkeypatch.setattr(time, "monotonic", lambda: 2000.0)
    coordinator.data = {"clients_by_mac": {PHONE: {**row, "uptime": 340}}}
    assert sensor.native_value != first
