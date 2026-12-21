"""Regression tests: one missing or refused answer must not rewrite what is known."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from conftest import TEST_HOST, TEST_PASSWORD, TEST_USERNAME
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from tests.test_aiohttp_lifecycle import _Response
from tests.test_firmware_update_outcomes import NEW_VERSION, OLD_VERSION, Clock, FirmwareSession
from tests.test_integration_lifecycle import _FakeEntry, _hass
from tests.test_ipsec_merge import _ESTABLISHED
from tests.test_ping_check import _PING, _WAN, _profile
from tests.test_refresh_request_log import RecordingSession, _router, _tick

import custom_components.keenetic_router_pro as integration
from custom_components.keenetic_router_pro import update
from custom_components.keenetic_router_pro.api import KeeneticApiError, KeeneticClient
from custom_components.keenetic_router_pro.api.parsers.ipsec import parse_ipsec_statusall
from custom_components.keenetic_router_pro.binary_sensor import (
    KeeneticControllerUpdateSensor,
    KeeneticCryptoMapConnectedSensor,
    KeeneticMeshNodeSensor,
    KeeneticWanConnectedSensor,
    _add_mesh_binary_sensors,
)
from custom_components.keenetic_router_pro.client_snapshot import project_hosts
from custom_components.keenetic_router_pro.coordinator import KeeneticCoordinator
from custom_components.keenetic_router_pro.coordinator_parts.enrichment import (
    resolve_wan_observations,
)
from custom_components.keenetic_router_pro.device_tracker import KeeneticClientTracker
from custom_components.keenetic_router_pro.diagnostics import _strip_mac_keyed_indexes
from custom_components.keenetic_router_pro.select import (
    DENY_POLICY_OPTION,
    KeeneticClientPolicySelect,
)
from custom_components.keenetic_router_pro.sensor.client import KeeneticClientIpSensor
from custom_components.keenetic_router_pro.sensor.clients import (
    KeeneticConnectedClientsSensor,
    KeeneticRouterClientsSensor,
)
from custom_components.keenetic_router_pro.sensor.mesh import (
    KeeneticMeshClientsSensor,
    KeeneticMeshSystemStateSensor,
)
from custom_components.keenetic_router_pro.sensor.network import (
    KeeneticWanDowntimeSensor,
    KeeneticWanFailoverCountSensor,
    KeeneticWanLinkDowntimeSensor,
    KeeneticWanRxThroughputSensor,
    KeeneticWanStatusSensor,
)

ENTRY = SimpleNamespace(entry_id="one", title="Router")
PHONE = "aa:bb:cc:dd:ee:ff"
HOSTS = "show/ip/hotspot/host"
MEMBERS = "show/mws/member"
INTERFACES = "show/interface"
REFUSED = {"status": [{"status": "error"}]}


async def _started(batch: bool = False):
    """A running router whose answers the test may change freely."""
    coordinator, session = await _router(batch)
    session.payloads = deepcopy(session.payloads)
    coordinator.last_update_success = True
    return coordinator, session


def _refuse(session, path: str, how: str) -> None:
    if how == "inline":
        session.payloads[path] = REFUSED
    else:
        session.status[path] = 503


# --- A refusal inside a successful answer is a failed read ---


@pytest.mark.parametrize("how", ["http", "inline"])
async def test_refused_firmware_check_keeps_the_known_update(how) -> None:
    coordinator, session = await _started(True)
    path = "components/check-update"
    answer = session.payloads[path]
    await _tick(coordinator, session)
    entity = update.KeeneticFirmwareUpdate(coordinator, ENTRY, coordinator.client)
    assert entity.latest_version == "4.3.0"

    coordinator._refresh_count = 1440
    _refuse(session, path, how)
    await _tick(coordinator, session)
    assert entity.latest_version == "4.3.0"

    # A failed check is repeated soon, not a day later.
    session.status.clear()
    session.payloads[path] = answer
    coordinator._refresh_count = 1455
    log = await _tick(coordinator, session)
    assert any(path in request[3] for request in log)


@pytest.mark.parametrize("how", ["http", "inline"])
async def test_refused_interface_read_is_neither_outage_nor_failover(how) -> None:
    coordinator, session = await _started(True)
    answer = session.payloads[INTERFACES]
    await _tick(coordinator, session)
    count = KeeneticWanFailoverCountSensor(coordinator, ENTRY)
    downtime = KeeneticWanDowntimeSensor(coordinator, ENTRY)
    now = 0
    downtime._now = lambda: now
    for now in (0, 60, 120):
        if now == 60:
            _refuse(session, INTERFACES, how)
        if now:
            await _tick(coordinator, session)
        assert coordinator.data["wan_failover"] is None
        assert coordinator.data["active_wan"] == "PPPoE0"
        count._handle_coordinator_update()
        downtime._handle_coordinator_update()
        session.status.clear()
        session.payloads[INTERFACES] = answer
    assert (count.native_value, downtime.native_value) == (0, 0)


@pytest.mark.parametrize("how", ["http", "inline"])
async def test_refused_ipsec_status_keeps_the_tunnel_connected(how) -> None:
    coordinator, session = await _started(True)
    established = {"ipsec_statusall": _ESTABLISHED}
    session.payloads["crypto/map"] = {"s2s": {"enable": True}}
    session.payloads["show/ipsec"] = established
    await _tick(coordinator, session)
    tunnel = KeeneticCryptoMapConnectedSensor(coordinator, ENTRY, "s2s")
    assert tunnel.is_on
    for tick in range(1, 7):
        if tick == 3:
            _refuse(session, "show/ipsec", how)
        await _tick(coordinator, session)
        assert tunnel.available
        assert tunnel.is_on
        session.status.clear()
        session.payloads["show/ipsec"] = established


# --- Uplinks ---


async def test_unmonitored_uplink_without_cable_is_down() -> None:
    coordinator, session = await _started(True)
    wan = "GigabitEthernet1"
    row = {
        **session.payloads[INTERFACES]["PPPoE0"],
        "id": wan,
        "type": "GigabitEthernet",
        "address": "192.0.2.2/24",
        "link": "up",
    }
    session.payloads[INTERFACES] = {wan: row}
    await _tick(coordinator, session)
    connected = KeeneticWanConnectedSensor(coordinator, ENTRY, wan)
    clocks = [
        KeeneticWanDowntimeSensor(coordinator, ENTRY),
        KeeneticWanLinkDowntimeSensor(coordinator, ENTRY, wan),
    ]
    assert connected.is_on
    for now, link in ((0, "down"), (60, "up")):
        row["link"] = link
        await _tick(coordinator, session)
        assert connected.available
        assert connected.is_on is (link == "up")
        for clock in clocks:
            clock._now = lambda now=now: now
            clock._handle_coordinator_update()
    assert [clock.native_value for clock in clocks] == [60, 60]


def test_verdict_gap_keeps_the_current_default_route() -> None:
    """Only the internet verdict is carried over, not the rest of the old row."""

    def wan(wan_id, gateway, passing):
        return {
            "id": wan_id, "enabled": True, "link_state": "up", "link": "up", "state": "up",
            "connected": True, "ip": "192.0.2.1", "defaultgw": gateway, "internet_access": passing,
            "ping_check": {"profile": "p", "passing": passing, "status": "pass" if passing else None},
        }

    previous = {"wan_by_id": {"A": wan("A", True, True), "B": wan("B", False, True)}}
    now = {"A": wan("A", False, None), "B": wan("B", True, True)}
    resolved = resolve_wan_observations(now, previous, ping_check_failed=False, interfaces_fresh=True)
    coordinator = SimpleNamespace(data={"wan_by_id": now, **resolved}, last_update_success=True)
    sensor = KeeneticWanConnectedSensor(coordinator, ENTRY, "A")
    assert sensor.available
    assert sensor.is_on
    assert sensor.extra_state_attributes["defaultgw"] is False


async def test_order_of_several_default_routes_is_not_a_failover() -> None:
    coordinator, session = await _started()
    rows = session.payloads[INTERFACES]
    rows["Wireguard0"]["defaultgw"] = True
    await _tick(coordinator, session)
    count = KeeneticWanFailoverCountSensor(coordinator, ENTRY)
    for answer in (dict(reversed(list(rows.items()))), rows):
        session.payloads[INTERFACES] = answer
        await _tick(coordinator, session)
        assert coordinator.data["default_route"] == {"state": "multiple_defaults"}
        assert coordinator.data["wan_failover"] is None
        count._handle_coordinator_update()
    assert count.native_value == 0

    rows["Wireguard0"]["defaultgw"] = False
    await _tick(coordinator, session)
    count._handle_coordinator_update()
    before = count.native_value
    rows["Wireguard0"]["defaultgw"] = True
    rows["PPPoE0"]["defaultgw"] = False
    await _tick(coordinator, session)
    count._handle_coordinator_update()
    assert count.native_value == before + 1


async def test_one_missing_ping_check_answer_does_not_retire_monitoring() -> None:
    coordinator, session = await _started()
    session.payloads[INTERFACES] = {_WAN: session.payloads[INTERFACES][_WAN]}
    session.payloads[_PING] = {"pingcheck": [_profile("fail")]}
    await _tick(coordinator, session)
    sensor = KeeneticWanConnectedSensor(coordinator, ENTRY, _WAN)
    clocks = [
        KeeneticWanLinkDowntimeSensor(coordinator, ENTRY, _WAN),
        KeeneticWanDowntimeSensor(coordinator, ENTRY),
    ]
    session.status[_PING] = 404
    await _tick(coordinator, session)
    session.status.clear()
    for now in range(60, 421, 60):
        await _tick(coordinator, session)
        for clock in clocks:
            clock._now = lambda now=now: now
            clock._handle_coordinator_update()
    assert sensor.available
    assert sensor.is_on is False
    assert [clock.native_value for clock in clocks] == [300, 300]


async def test_placeholder_address_is_not_a_connected_wan() -> None:
    coordinator, session = await _started(True)
    name = "GigabitEthernet0"
    wan = {
        "id": name, "type": "GigabitEthernet", "role": ["inet"], "state": "up", "link": "up",
        "priority": 100, "global": True, "security-level": "public", "address": "0.0.0.0",
    }
    session.payloads[INTERFACES] = {name: wan}
    request = session.request

    async def with_stats(method, url, **kwargs):
        if kwargs.get("json") == f"show interface {name} stat":
            return _Response({"rxbytes": 1024, "txbytes": 512})
        return await request(method, url, **kwargs)

    session.request = with_stats
    await _tick(coordinator, session)
    status = KeeneticWanStatusSensor(coordinator, ENTRY)
    assert status.native_value == "link_up"
    assert status.extra_state_attributes.get("ip") is None

    wan["address"] = "192.0.2.44/24"
    await _tick(coordinator, session)
    await _tick(coordinator, session)
    assert status.native_value == "connected"
    assert status.extra_state_attributes["ip"] == "192.0.2.44"


@pytest.mark.parametrize("gap", [False, True])
async def test_rate_after_a_missed_sample_spans_the_whole_gap(monkeypatch, gap) -> None:
    class Samples(RecordingSession):
        rx = 0
        missed = False

        async def request(self, method, url, **kwargs):
            if kwargs.get("json") == "show interface PPPoE0 stat" or (
                url.endswith("/show/interface/stat")
                and (kwargs.get("params") or {}).get("name") == "PPPoE0"
            ):
                if self.missed:
                    return _Response(status=503)
                return _Response({"rxbytes": self.rx, "txbytes": 1000})
            return await super().request(method, url, **kwargs)

    session = Samples(batch=False)
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)
    await client.async_start(session)
    coordinator = KeeneticCoordinator(object(), client)
    sensor = KeeneticWanRxThroughputSensor(coordinator, ENTRY, "PPPoE0")
    loop = asyncio.get_running_loop()
    start = loop.time()
    trace = []
    with monkeypatch.context() as patched:
        for i in range(11):
            patched.setattr(loop, "time", lambda i=i: start + 60 * i, raising=False)
            session.rx = 1000 + min(i, 8) * 60_000_000
            session.missed = gap and i == 4
            await _tick(coordinator, session)
            trace.append(sensor.native_value if sensor.available else None)
    rate = 8_000_000
    # Interface counters are sampled every tick; the sample after a missed one
    # divides the bytes by the whole two-minute gap, so it is not a spike.
    assert trace[1:4] == [rate] * 3
    assert trace[4] == (None if gap else rate)
    assert trace[5:9] == [rate] * 4
    assert trace[9:] == [0, 0]


# --- Clients ---


async def test_one_empty_live_table_does_not_lose_presence() -> None:
    coordinator, session = await _started(True)
    root = "show/ip/hotspot"
    live = {"host": {"host": [session.payloads[root]["host"]["host"][0]]}}
    session.payloads[root] = live
    await _tick(coordinator, session)
    tracker = KeeneticClientTracker(coordinator, ENTRY, PHONE, "Phone")
    assert tracker.is_connected
    session.payloads[root] = {"host": {"host": []}}
    await _tick(coordinator, session)
    session.payloads[root] = live
    for _ in range(3):
        await _tick(coordinator, session)
        assert tracker.available
        assert tracker.is_connected


async def test_failed_neighbour_read_does_not_bring_a_client_home() -> None:
    coordinator, session = await _started()
    path = "show/ip/neighbour"
    session.payloads[path]["neighbour"][0]["expired"] = True
    tracker = KeeneticClientTracker(coordinator, ENTRY, PHONE, "Phone")
    for tick in range(3):
        if tick == 1:
            session.status[path] = 503
        await _tick(coordinator, session)
        session.status.clear()
        assert not tracker.is_connected
        assert PHONE not in coordinator.data["connected_clients"]
        assert PHONE not in coordinator.data["disconnected_clients"]


async def test_a_lost_neighbour_table_does_not_keep_a_returned_client_away() -> None:
    coordinator, session = await _started()
    path = "show/ip/neighbour"
    session.payloads[path]["neighbour"][0]["expired"] = True
    tracker = KeeneticClientTracker(coordinator, ENTRY, PHONE, "Phone")
    await _tick(coordinator, session)
    session.status[path] = 503
    seen = []
    for _ in range(5):
        await _tick(coordinator, session)
        seen.append(tracker.is_connected)
    assert seen == [False, False, False, True, True]


async def test_order_of_neighbour_rows_does_not_move_a_client() -> None:
    coordinator, session = await _started()
    phone = session.payloads[HOSTS]["host"][0]
    neighbours = session.payloads["show/ip/neighbour"]["neighbour"]
    current = neighbours[0]
    current["id"] = 36
    phone["ip"] = current["address"]
    old = {**current, "id": 35, "address": "192.0.2.99", "expired": True, "last-seen": 672,
           "first-seen": 2000, "leasetime": 0}
    neighbours.insert(0, old)
    tracker = KeeneticClientTracker(coordinator, ENTRY, phone["mac"], "Phone")
    for _ in range(3):
        await _tick(coordinator, session)
        assert tracker.is_connected
        assert tracker.ip_address == current["address"]
        assert tracker.mac_address not in coordinator.data["disconnected_clients"]
        neighbours.reverse()
    current["expired"] = True
    await _tick(coordinator, session)
    assert not tracker.is_connected


async def test_confirmed_empty_client_list_clears_the_observation() -> None:
    coordinator, session = await _started()
    row = {"mac": PHONE, "registered": False, "active": True}
    session.payloads[HOSTS] = {"host": [row]}
    session.payloads["ip/hotspot/host"] = {"host": []}
    await _tick(coordinator, session)
    assert project_hosts(coordinator.hotspot_observation[1]) == [row]
    session.status[HOSTS] = 503
    await _tick(coordinator, session)
    assert project_hosts(coordinator.hotspot_observation[1]) == [row]
    session.status.clear()
    session.payloads[HOSTS] = {"host": []}
    await _tick(coordinator, session)
    assert project_hosts(coordinator.hotspot_observation[1]) == []


async def test_client_counts_wait_for_the_first_list() -> None:
    coordinator, session = await _started()
    phone = session.payloads[HOSTS]["host"][0]
    session.payloads[HOSTS]["host"] = [phone]
    session.status[HOSTS] = 503
    await _tick(coordinator, session)
    counts = [
        KeeneticConnectedClientsSensor(coordinator, ENTRY),
        KeeneticRouterClientsSensor(coordinator, ENTRY),
    ]
    assert all(not item.available or item.native_value is None for item in counts)
    session.status.clear()
    await _tick(coordinator, session)
    assert [(item.available, item.native_value) for item in counts] == [(True, 1)] * 2
    # A real zero stays a value.
    phone["active"] = False
    await _tick(coordinator, session)
    assert [(item.available, item.native_value) for item in counts] == [(True, 0)] * 2


async def test_absent_client_is_written_once() -> None:
    coordinator, session = await _started()
    hosts = session.payloads[HOSTS]["host"]
    phone = hosts[0]
    phone["ip"] = "192.0.2.55"
    session.payloads["show/ip/neighbour"]["neighbour"][0].update(
        mac=hosts[1]["mac"], address=hosts[1]["ip"]
    )
    await _tick(coordinator, session)
    sensor = KeeneticClientIpSensor(coordinator, ENTRY, phone["mac"], "Phone")
    sensor._handle_coordinator_update()
    writes = []
    sensor.async_write_ha_state = lambda: writes.append((sensor.available, sensor.native_value))
    hosts.pop(0)
    for _ in range(5):
        await _tick(coordinator, session)
        sensor._handle_coordinator_update()
    assert writes == [(False, None)]
    hosts.insert(0, phone)
    await _tick(coordinator, session)
    sensor._handle_coordinator_update()
    assert writes == [(False, None), (True, "192.0.2.55")]


async def test_policy_without_a_loaded_list_is_unknown_not_default() -> None:
    coordinator, session = await _started()
    session.status["ip/policy"] = 503
    await _tick(coordinator, session)
    entity = KeeneticClientPolicySelect(
        coordinator, ENTRY, coordinator.client, PHONE, "Phone", None, coordinator.data["policies"]
    )
    assert entity.extra_state_attributes["policy_id"] == "Kids"
    assert entity.current_option is None
    session.status.clear()
    for _ in range(15):
        await _tick(coordinator, session)
        assert entity.current_option in (None, "Kids")
    assert entity.current_option == "Kids"


async def test_rejected_policy_leaves_a_blocked_client_blocked() -> None:
    host = f"ip hotspot host {PHONE} "

    class Router(RecordingSession):
        async def request(self, method, url, **kwargs):
            if method != "POST" or not url.endswith("/rci/parse"):
                return await super().request(method, url, **kwargs)
            command = kwargs["json"]
            if command == f"{host}policy Policy1":
                return _Response(status=400, text="invalid policy")
            if command.startswith(host):
                self.payloads["ip/hotspot/host"]["host"][0]["access"] = command.split()[-1]
            return _Response({"status": "ok"})

    session = Router(batch=True)
    session.payloads["ip/hotspot/host"] = {"host": [{"mac": PHONE, "access": "deny"}]}
    session.payloads["ip/policy"] = {"Policy1": {"description": "VPN"}}
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)
    await client.async_start(session)
    coordinator = KeeneticCoordinator(object(), client)
    await _tick(coordinator, session)
    entity = KeeneticClientPolicySelect(
        coordinator, ENTRY, client, PHONE, "Phone", None, coordinator.data["policies"]
    )
    assert entity.current_option == DENY_POLICY_OPTION
    with pytest.raises(KeeneticApiError):
        await entity.async_select_option("VPN")
    await _tick(coordinator, session)
    assert session.payloads["ip/hotspot/host"]["host"][0]["access"] == "deny"
    assert entity.current_option == DENY_POLICY_OPTION


# --- Mesh ---


@pytest.mark.parametrize("status", [404, 503])
async def test_missing_member_list_creates_no_second_set_of_nodes(status) -> None:
    coordinator, session = await _started()
    session.payloads[MEMBERS] = {
        "member": [{"cid": "extender-1", "mac": "aa:bb:cc:00:00:01", "state": "up"}]
    }
    entities, known = [], set()
    await _tick(coordinator, session)
    _add_mesh_binary_sensors(entities, coordinator, ENTRY, known)
    before = [entity.unique_id for entity in entities]
    session.status[MEMBERS] = status
    for _ in range(2):
        coordinator.request_mesh_refresh()
        await _tick(coordinator, session)
        _add_mesh_binary_sensors(entities, coordinator, ENTRY, known)
        session.status.clear()
    assert [entity.unique_id for entity in entities] == before
    assert entities[0].available


async def test_mesh_summary_goes_stale_with_its_nodes() -> None:
    coordinator, session = await _started()
    for row in session.payloads[MEMBERS]["member"]:
        row["internet-available"] = True
    await _tick(coordinator, session)
    summary = KeeneticMeshSystemStateSensor(coordinator, ENTRY)
    node = KeeneticMeshNodeSensor(coordinator, ENTRY, "extender-1")
    assert (summary.available, summary.native_value) == (True, "ok")
    session.status[MEMBERS] = 503
    for _ in range(12):
        await _tick(coordinator, session)
    assert not node.available
    assert not summary.available
    session.status.clear()
    for _ in range(3):
        await _tick(coordinator, session)
    assert node.available
    assert (summary.available, summary.native_value) == (True, "ok")


async def test_nodes_found_through_clients_go_stale_with_the_client_list() -> None:
    coordinator, session = await _started()
    session.status[MEMBERS] = 404
    await _tick(coordinator, session)
    mac = session.payloads[HOSTS]["host"][-1]["mac"]
    node = KeeneticMeshNodeSensor(coordinator, ENTRY, mac)
    assert node.available
    assert node.is_on
    session.status[HOSTS] = 503
    for _ in range(12):
        await _tick(coordinator, session)
    assert not node.available
    del session.status[HOSTS]
    for _ in range(3):
        await _tick(coordinator, session)
    assert node.available
    assert node.is_on


async def test_router_clients_need_a_current_mesh_to_be_counted() -> None:
    coordinator, session = await _started()
    extender = session.payloads[MEMBERS]["member"][-1]
    extender["internet-available"] = True
    session.payloads[MEMBERS]["member"] = [extender]
    phone = session.payloads[HOSTS]["host"][0]
    phone["mws"] = {"ap": "WifiMaster1/AccessPoint0"}
    await _tick(coordinator, session)
    direct = KeeneticRouterClientsSensor(coordinator, ENTRY)
    total = KeeneticConnectedClientsSensor(coordinator, ENTRY)
    node = KeeneticMeshClientsSensor(coordinator, ENTRY, extender["cid"])
    assert (total.native_value, node.native_value, direct.native_value) == (1, 1, 0)
    session.status[MEMBERS] = 503
    for _ in range(12):
        await _tick(coordinator, session)
    phone["ap"] = phone.pop("mws")["ap"]
    extender["associations"] = 0
    await _tick(coordinator, session)
    assert (total.available, total.native_value) == (True, 1)
    assert not direct.available
    session.status.clear()
    for _ in range(3):
        await _tick(coordinator, session)
    assert (node.native_value, direct.native_value) == (0, 1)


# --- Firmware, tunnels, sign-in ---


async def test_update_available_is_unknown_before_the_first_check() -> None:
    coordinator, session = await _started()
    path = "components/check-update"
    session.status[path] = 503
    await _tick(coordinator, session)
    sensor = KeeneticControllerUpdateSensor(coordinator, ENTRY)
    assert sensor.is_on is None
    session.status.clear()
    coordinator.request_update_check()
    await _tick(coordinator, session)
    assert sensor.is_on is True
    session.payloads[path]["update-available"] = False
    coordinator.request_update_check()
    await _tick(coordinator, session)
    assert sensor.is_on is False


@pytest.mark.parametrize("published", [OLD_VERSION, "5.0"], ids=["current", "outdated"])
async def test_update_starts_from_the_version_the_router_runs(monkeypatch, published) -> None:
    """An outdated published version must not pass for a finished update."""
    coordinator, startup = await _started()
    startup.payloads["show/version"] = {"title": published, "release": published}
    startup.payloads["components/check-update"] = {"title": NEW_VERSION, "update-available": True}
    await _tick(coordinator, startup)
    entity = update.KeeneticFirmwareUpdate(coordinator, ENTRY, coordinator.client)
    assert entity.installed_version == published
    clock = Clock()
    session = FirmwareSession(clock, "progress-before-success")
    coordinator.client._session = session
    monkeypatch.setattr(update, "monotonic", lambda: clock.now)
    monkeypatch.setattr(update.asyncio, "sleep", clock.sleep)
    await entity.async_install(None, False)
    assert session.events[0][1] == OLD_VERSION
    assert session.events[-1][1] == NEW_VERSION


def test_half_open_connection_is_not_a_tunnel() -> None:
    text = (
        "Security Associations (1 up, 1 connecting):\n"
        "        OP[7]: ESTABLISHED 2 hours ago, 192.0.2.1[a]...198.51.100.2[b]\n"
        "   (unnamed)[12]: CONNECTING, 192.0.2.1[%any]...203.0.113.5[%any]\n"
        "   (unnamed)[12]: IKE proposal: AES_CBC_256/HMAC_SHA2_256_128/PRF_HMAC_SHA2_256/MODP_2048\n"
    )
    assert set(parse_ipsec_statusall(text)) == {"OP"}


async def test_rejected_sign_in_is_tried_once_per_refresh() -> None:
    class Session(RecordingSession):
        rejected = False
        handshakes = 0

        async def request(self, method, url, **kwargs):
            if self.rejected:
                self.handshakes += url.endswith("/auth")
                return _Response(status=401, headers={"Content-Type": "text/plain"})
            return await super().request(method, url, **kwargs)

    session = Session(batch=True)
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)
    await client.async_start(session)
    coordinator = KeeneticCoordinator(object(), client)
    await _tick(coordinator, session)
    coordinator.request_full_refresh()
    session.rejected = True
    with pytest.raises(ConfigEntryAuthFailed):
        await _tick(coordinator, session)
    assert session.handshakes == 1
    assert coordinator.router_observation.reason == "credentials_rejected"


@pytest.mark.parametrize("outage", [0, 6], ids=["at once", "after a long restart"])
async def test_command_access_lost_while_running_raises_the_repair(outage) -> None:
    class Session(RecordingSession):
        closed = False
        blocked = False
        down = False

        async def request(self, method, url, **kwargs):
            if url.endswith("/auth"):
                return _Response(status=401)
            if self.down:
                return _Response(status=503, text="starting")
            if self.blocked:
                return _Response(
                    status=403, text="Forbidden", headers={"X-Detail": "0x1237, rci-local only"}
                )
            return await super().request(method, url, **kwargs)

    session = Session(batch=True)
    hass = _hass()
    hass.data = {"keenetic_router_pro_http_session": session}
    entry = _FakeEntry(
        {"host": TEST_HOST, "username": TEST_USERNAME, "password": TEST_PASSWORD, "port": 100}
    )
    issues, listeners = set(), []

    def listen(_coordinator, callback):
        listeners.append(callback)
        return lambda: listeners.remove(callback)

    async def first(coordinator):
        await _tick(coordinator, session)
        coordinator.last_update_success = True

    async def poll(times: int) -> None:
        for _ in range(times):
            before = coordinator.last_update_success
            try:
                await _tick(coordinator, session)
                coordinator.last_update_success = True
            except UpdateFailed:
                coordinator.last_update_success = False
            if not before and not coordinator.last_update_success:
                continue  # Home Assistant tells listeners about the first failure only
            for callback in list(listeners):
                callback()

    issue = f"rci_blocked_{entry.entry_id}"
    with (
        patch.object(integration.ir, "async_create_issue", lambda _h, _d, key, **_k: issues.add(key)),
        patch.object(integration.ir, "async_delete_issue", lambda _h, _d, key: issues.discard(key)),
        patch.object(DataUpdateCoordinator, "async_config_entry_first_refresh", first),
        patch.object(DataUpdateCoordinator, "async_add_listener", listen),
    ):
        await integration.async_setup_entry(hass, entry)
        coordinator = entry.runtime_data.coordinator
        assert issue not in issues
        session.down = True
        await poll(outage)
        assert issue not in issues
        session.down, session.blocked = False, True
        await poll(5)
        assert issue in issues
        session.blocked = False
        await poll(2)
        assert issue not in issues


def test_diagnostics_count_the_address_table() -> None:
    table = [{"mac": PHONE, "address": "192.0.2.55"}]
    assert _strip_mac_keyed_indexes({"_ip_neighbours": table}) == {"_ip_neighbours": {"<rows>": 1}}
