"""Line details for the dashboard card: who uses which line right now."""

from __future__ import annotations

import sys
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from conftest import TEST_HOST, TEST_PASSWORD, TEST_USERNAME

from custom_components.keenetic_router_pro.api import KeeneticClient
from custom_components.keenetic_router_pro.card_lines import line_details, register_lines_command


def wan(wan_id: str, **extra):
    return {"id": wan_id, "enabled": True, "internet_access": True, "defaultgw": False, "underlying": None, "raw": {}, **extra}


def host(mac: str, policy: str | None = "", **extra):
    row = {"mac": mac, "active": True, "link": "up", **extra}
    if policy is not None:
        row["policy"] = policy
    return row


ROUTES = {
    "Policy0": {"lines": ["Wireguard2", "Fibre", "Lte"], "multipath": False},
    "Policy1": {"lines": ["Fibre", "Lte"], "multipath": True},
    "Policy2": {"lines": ["Lte", "Fibre"], "multipath": False},
}


def snapshot(hosts=(), wans=None, **extra):
    wans = wans or [
        wan("Fibre", defaultgw=True), wan("Lte"),
        wan("Wireguard2", raw={"wireguard": {"peer": [{"via": "Fibre"}]}}),
    ]
    return {
        "wan_by_id": {row["id"]: row for row in wans}, "clients": list(hosts), "clients_known": True,
        "host_policies": {}, "interface_stats": {}, **extra,
    }


def test_devices_are_counted_on_the_line_their_policy_uses() -> None:
    hosts = [host("02:00:00:00:00:01", "Policy0"), host("02:00:00:00:00:02", "Policy0"), host("02:00:00:00:00:03"),
             host("02:00:00:00:00:04", "Policy2")]
    lines = line_details(snapshot(hosts), ROUTES)["lines"]
    assert {key: row["devices"] for key, row in lines.items()} == {"Fibre": 1, "Lte": 1, "Wireguard2": 2}
    assert lines["Wireguard2"]["via"] == "Fibre"
    assert not any(row["shared"] for row in lines.values())


def test_absent_blocked_and_infrastructure_hosts_are_not_users() -> None:
    hosts = [
        host("02:00:00:00:00:01", link="down", active=False), host("02:00:00:00:00:02", access="deny"),
        host("02:00:00:00:00:03", **{"system-mode": "extender"}), host("02:00:00:00:00:04", **{"neighbour-only": True}),
    ]
    assert line_details(snapshot(hosts), ROUTES)["lines"]["Fibre"]["devices"] == 0


def test_the_saved_policy_is_used_when_the_live_row_has_none() -> None:
    data = snapshot([host("02:00:00:00:00:01", None)], host_policies={"02:00:00:00:00:01": {"policy": "Policy0"}})
    assert line_details(data, ROUTES)["lines"]["Wireguard2"]["devices"] == 1


def test_balancing_marks_every_working_line_of_the_policy() -> None:
    hosts = [host("02:00:00:00:00:01", "Policy1")]
    lines = line_details(snapshot(hosts), ROUTES)["lines"]
    assert (lines["Fibre"]["shared"], lines["Lte"]["shared"]) == (True, True)
    assert (lines["Fibre"]["devices"], lines["Lte"]["devices"]) == (1, 1)
    broken = [wan("Fibre", defaultgw=True), wan("Lte", internet_access=False)]
    lines = line_details(snapshot(hosts, broken), ROUTES)["lines"]
    assert (lines["Fibre"]["shared"], lines["Fibre"]["devices"], lines["Lte"]["devices"]) == (False, 1, 0)


def test_balancing_without_active_devices_is_not_shown() -> None:
    assert not line_details(snapshot(), ROUTES)["lines"]["Fibre"]["shared"]


def test_a_failed_vpn_tells_where_its_devices_went() -> None:
    wans = [wan("Fibre", defaultgw=True), wan("Lte"), wan("Wireguard2", internet_access=False)]
    hosts = [host("02:00:00:00:00:01", "Policy0"), host("02:00:00:00:00:02", "Policy0")]
    lines = line_details(snapshot(hosts, wans), ROUTES)["lines"]
    assert (lines["Wireguard2"]["moved"], lines["Wireguard2"]["to"], lines["Fibre"]["devices"]) == (2, "Fibre", 2)
    wans[2]["enabled"] = False
    assert line_details(snapshot(hosts, wans), ROUTES)["lines"]["Wireguard2"]["moved"] == 0


def test_unknown_clients_give_no_number() -> None:
    assert line_details(snapshot(clients_known=False), ROUTES)["lines"]["Fibre"]["devices"] is None


def test_errors_add_both_directions_and_stay_unknown_without_counters() -> None:
    data = snapshot(interface_stats={"Fibre": {"rxerrors": 2, "txerrors": "3"}, "Lte": {"rxbytes": 1}})
    lines = line_details(data, ROUTES)["lines"]
    assert (lines["Fibre"]["errors"], lines["Lte"]["errors"]) == (5, None)


def test_tunnels_that_are_not_uplinks_are_listed() -> None:
    data = snapshot(
        vpn_tunnels={"profiles": {
            "Wireguard2": {"id": "Wireguard2", "type": "Wireguard", "label": "uplink", "state": "up"},
            "OpenVPN0": {"id": "OpenVPN0", "type": "OpenVPN", "label": "Parents", "state": "up"},
            "Wireguard5": {"id": "Wireguard5", "type": "Wireguard", "label": "Old", "state": "down"},
            "Wireguard6": {"id": "Wireguard6", "type": "Wireguard", "label": "Broken", "state": "down"},
        }},
        interfaces={"Wireguard5": {"summary": {"layer": {"conf": "disabled"}}}, "Wireguard6": {"summary": {"layer": {"conf": "running"}}}},
    )
    assert [(t["name"], t["type"], t["up"]) for t in line_details(data, ROUTES)["tunnels"]] == [
        ("Parents", "OpenVPN", True), ("Old", "Wireguard", None), ("Broken", "Wireguard", False)]


@pytest.mark.parametrize(("description", "site"), [
    ("Lake house", "Lake house"), ("Keenetic Titan (KN-1811)", None), ("Titan (KN-1811)", None), (None, None), ("  ", None)])
def test_only_a_site_name_the_owner_chose_is_passed_on(description, site) -> None:
    system = {"description": description, "vendor": "Keenetic", "model": "Titan (KN-1811)"}
    assert line_details(snapshot(system=system), ROUTES)["site"] == site


def test_an_empty_snapshot_is_harmless() -> None:
    assert line_details({}, {}) == {"site": None, "lines": {}, "tunnels": []}


async def test_policy_read_keeps_the_order_and_balancing_of_lines() -> None:
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)
    assert client.policy_routes == {}
    client._rci_get = AsyncMock(return_value={
        "Policy0": {"description": "VPN", "permit": [
            {"enabled": True, "interface": "Wireguard2"}, {"enabled": True, "interface": "Fibre"}]},
        "Policy1": {"permit": [
            {"enabled": True, "interface": "Fibre"}, {"no": True, "enabled": False, "interface": "Lte"}], "multipath": True},
        "Policy2": {"permit": {"interface": "Lte"}},
        "Policy3": {"permit": "garbage"},
    })
    await client.async_get_policies()
    assert client.policy_routes == {
        "Policy0": {"lines": ["Wireguard2", "Fibre"], "multipath": False},
        "Policy1": {"lines": ["Fibre"], "multipath": True},
        "Policy2": {"lines": ["Lte"], "multipath": False},
        "Policy3": {"lines": [], "multipath": False},
    }


class Connection:
    def __init__(self) -> None:
        self.sent: list = []

    def send_result(self, msg_id, payload) -> None:
        self.sent.append((msg_id, payload))

    def send_error(self, msg_id, code, _text) -> None:
        self.sent.append((msg_id, code))


@pytest.fixture
def command(monkeypatch):
    handlers = []
    api = types.ModuleType("homeassistant.components.websocket_api")
    api.websocket_command = lambda schema: lambda func: func
    api.async_register_command = lambda _hass, func: handlers.append(func)
    monkeypatch.setitem(sys.modules, "homeassistant.components.websocket_api", api)
    monkeypatch.setattr(sys.modules["homeassistant.components"], "websocket_api", api, raising=False)
    register_lines_command(None)
    return handlers[0]


def hass_with(entry):
    return SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=lambda _id: entry))


def entry_of(coordinator, domain="keenetic_router_pro", state="loaded"):
    return SimpleNamespace(domain=domain, state=SimpleNamespace(value=state), runtime_data=SimpleNamespace(coordinator=coordinator))


def test_the_card_reads_the_latest_snapshot_without_polling_the_router(command) -> None:
    full = []
    coordinator = SimpleNamespace(data=snapshot(), client=SimpleNamespace(policy_routes=ROUTES), needs_policies=True,
                                  request_full_refresh=lambda: full.append(1))
    connection = Connection()
    command(hass_with(entry_of(coordinator)), connection, {"id": 7, "entry_id": "x"})
    assert connection.sent[0][0] == 7
    assert connection.sent[0][1]["lines"]["Fibre"]["devices"] == 0
    assert full == []


def test_a_card_turns_policy_reads_on_where_nothing_else_needs_them(command) -> None:
    full = []
    coordinator = SimpleNamespace(data=snapshot(), client=SimpleNamespace(policy_routes={}), needs_policies=False,
                                  request_full_refresh=lambda: full.append(1))
    for _ in range(2):
        command(hass_with(entry_of(coordinator)), Connection(), {"id": 1, "entry_id": "x"})
    assert coordinator.needs_policies is True
    assert full == [1]


@pytest.mark.parametrize("entry", [None, entry_of(None, domain="other"), entry_of(None, state="setup_retry")])
def test_an_unavailable_router_is_an_error(command, entry) -> None:
    connection = Connection()
    command(hass_with(entry), connection, {"id": 3, "entry_id": "x"})
    assert connection.sent == [(3, "not_found")]
