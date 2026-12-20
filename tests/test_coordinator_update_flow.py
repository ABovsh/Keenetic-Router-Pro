"""Coordinator update-flow tests with a lightweight fake Keenetic client."""

from __future__ import annotations

from conftest import TEST_HOST_ALT

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.keenetic_router_pro.api import KeeneticAuthError, KeeneticClient
from custom_components.keenetic_router_pro.coordinator import (
    KeeneticCoordinator,
    _merge_clients_with_neighbours,
)
from custom_components.keenetic_router_pro.device_tracker import KeeneticClientTracker


class FakeKeeneticClient:
    """Small async fake covering the coordinator's staged fetch contract."""

    def __init__(self) -> None:
        self.interfaces = {
            "PPPoE0": {
                "id": "PPPoE0",
                "type": "PPPoE",
                "state": "up",
                "global": True,
                "defaultgw": True,
                "priority": 100,
                "role": ["inet"],
                "address": "203.0.113.10/32",
                "summary": {"layer": {"conf": "running", "ipv4": "running"}},
            },
            "Wireguard0": {
                "id": "Wireguard0",
                "type": "WireGuard",
                "state": "up",
                "global": True,
                "priority": 50,
                "role": ["inet"],
                "address": "10.10.10.2/32",
                "summary": {"layer": {"conf": "running", "ipv4": "running"}},
            },
        }
        self.clients = [
            {
                "mac": "AA:BB:CC:DD:EE:FF",
                "active": True,
                "ssid": "Main",
                "ip": "0.0.0.0",
            }
        ]
        self.ip_neighbours = [
            {
                "mac": "AA:BB:CC:DD:EE:FF",
                "address-family": "ipv4",
                "address": "192.0.2.55",
                "first-seen": 277971,
                "last-seen": 1,
                "leasetime": 129,
                "expired": False,
                "wireless": True,
            }
        ]
        self.mesh_nodes = [{"cid": "node-1", "ip": "192.0.2.20"}]
        self.mesh_clients_args: list[list[dict[str, Any]] | None] = []
        self.interface_stats = {
            "PPPoE0": {"rxbytes": "1000", "txbytes": "2000"},
            "Wireguard0": {"rxbytes": "3000", "txbytes": "4000"},
        }
        self._rci_batch_supported: bool | None = False
        self.ping_check = {
            "PPPoE0": {"passing": False, "status": "fail", "profile": "default"}
        }

    def begin_tick(self) -> None:
        pass

    def clear_tick_cache(self) -> None:
        pass

    async def prefetch_tick(self, tree: dict) -> bool:
        return False

    async def async_get_system_info(self) -> dict[str, Any]:
        return {"hostname": "router", "uptime": 100}

    async def async_get_current_version_info(self) -> dict[str, Any]:
        return {"title": "4.2.0", "release": "4.2.0"}

    async def async_get_available_version_info(self) -> dict[str, Any]:
        return {"title": "4.3.0", "sandbox": "stable", "update-available": True}

    async def async_get_interfaces(self) -> dict[str, Any]:
        return self.interfaces

    async def async_get_clients(self) -> list[dict[str, Any]]:
        return self.clients

    async def async_get_ip_neighbours(self) -> list[dict[str, Any]]:
        return self.ip_neighbours

    async def async_get_host_policies(self) -> dict[str, Any]:
        return {"aa:bb:cc:dd:ee:ff": {"policy": "Policy0"}}

    async def async_get_policies(self) -> dict[str, Any]:
        return {"Policy0": "Default VPN"}

    async def async_get_ndns_info(self) -> dict[str, Any]:
        return {"name": "router", "domain": "keenetic.pro"}

    async def async_get_ping_check_status(self, *, raise_on_failure: bool = False) -> dict[str, Any]:
        return self.ping_check

    async def async_get_ipsec_status(self) -> dict[str, Any]:
        return {
            "SITE": {
                "rx_bytes": 100,
                "tx_bytes": 200,
                "connected": True,
            }
        }


    async def async_get_mesh_nodes(
        self, clients: list[dict[str, Any]] | None = None, *, clients_stale: bool = False
    ) -> list[dict[str, Any]]:
        self.mesh_clients_args.append(clients)
        assert clients == self.clients
        return self.mesh_nodes

    async def async_get_wifi_networks(self, **kwargs: Any) -> list[dict[str, Any]]:
        assert kwargs["interfaces"] is self.interfaces
        assert kwargs["iface_list"]
        return [{"id": "WifiMaster0/AccessPoint0", "ssid": "Main"}]

    async def async_get_wireguard_status(self, **kwargs: Any) -> dict[str, Any]:
        return {"profiles": {"Wireguard0": {"enabled": True}}}

    async def async_get_vpn_tunnels(self, **kwargs: Any) -> dict[str, Any]:
        return {"profiles": {"Wireguard0": {"enabled": True}}}

    async def async_get_wan_status(self, **kwargs: Any) -> dict[str, Any]:
        return {"status": "connected", "interface": "PPPoE0"}

    async def async_get_wan_interfaces(self, **kwargs: Any) -> list[dict[str, Any]]:
        return [
            {
                "id": "PPPoE0",
                "defaultgw": True,
                "priority": 100,
                "internet_access": True,
            },
            {
                "id": "Wireguard0",
                "defaultgw": False,
                "priority": 50,
                "internet_access": True,
            },
        ]

    async def async_get_traffic_stats(self, **kwargs: Any) -> dict[str, Any]:
        return {"download_speed": 1.0, "upload_speed": 2.0}

    async def async_get_port_info(self, **kwargs: Any) -> list[dict[str, Any]]:
        return [{"label": "0", "link": "up"}]

    async def async_get_all_interface_stats(self, **kwargs: Any) -> dict[str, Any]:
        assert kwargs.get("wan_interfaces") is not None
        return self.interface_stats

    @staticmethod
    def summarize_client_stats(clients: list[dict[str, Any]]) -> dict[str, Any]:
        return KeeneticClient.summarize_client_stats(clients)


def test_coordinator_first_refresh_builds_enriched_payload() -> None:
    """The staged coordinator update assembles the runtime payload consistently."""
    client = FakeKeeneticClient()
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    data = asyncio.run(coordinator._async_update_data())

    assert data["system"]["title"] == "4.2.0"
    assert data["system"]["release-available"] == "4.3.0"
    assert data["clients_by_mac"] == {
        "aa:bb:cc:dd:ee:ff": {
            **client.clients[0],
            "ip": "192.0.2.55",
            "neighbour": client.ip_neighbours[0],
            "last-seen": 1,
            "last-seen-source": "neighbour",
            "first-seen": 277971,
            "first-seen-source": "neighbour",
            "neighbour-expired": False,
            "neighbour-wireless": True,
            "neighbour-leasetime": 129,
        },
    }
    assert data["new_clients"] == set()
    assert data["mesh_nodes"] == client.mesh_nodes
    assert data["wan_interfaces"][0]["id"] == "PPPoE0"
    assert data["wan_interfaces"][0]["internet_access"] is False
    assert data["wan_interfaces"][0]["internet_access_source"] == "ping_check"
    assert data["wan_interfaces"][0]["rx_bytes"] == 1000
    assert data["wan_interfaces"][0]["tx_bytes"] == 2000
    assert data["wan_interfaces"][0]["rx_throughput"] == pytest.approx(0.0)
    assert data["wan_interfaces"][0]["role_label"] == "Default connection"
    assert data["wan_interfaces"][1]["role_label"] == "Backup connection 1"
    assert data["crypto_maps"]["SITE"]["rx_throughput"] == pytest.approx(0.0)


def test_coordinator_refreshes_wan_uptime_when_iface_set_unchanged() -> None:
    """WAN uptime must advance every medium tick even when the link set is stable.

    Regression guard for the freeze where ``wan_interfaces`` (which carries
    each interface's ``uptime``) was reused verbatim whenever the
    ``(id, type, link, state)`` fingerprint matched. The router's interface
    uptime ticks every second, but the fingerprint only changes on a link
    flap, so the WAN uptime sensor stuck at its value from the last flap for
    hours/days. The per-interface payload must be rebuilt every medium tick so
    uptime (and ip) stay fresh.
    """
    client = FakeKeeneticClient()

    calls = {"n": 0}

    async def wan_interfaces(**kwargs: Any) -> list[dict[str, Any]]:
        calls["n"] += 1
        uptime = calls["n"] * 100  # 100 on first tick, 200 on the next, ...
        return [
            {"id": "PPPoE0", "defaultgw": True, "priority": 100, "uptime": uptime},
            {"id": "Wireguard0", "defaultgw": False, "priority": 50, "uptime": uptime},
        ]

    client.async_get_wan_interfaces = wan_interfaces  # type: ignore[assignment]
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    first = asyncio.run(coordinator._async_update_data())
    assert first["wan_by_id"]["PPPoE0"]["uptime"] == 100

    coordinator.data = first
    coordinator._refresh_count = 2  # next tick is a medium refresh (count % 2 == 0)

    second = asyncio.run(coordinator._async_update_data())

    # The interface fingerprint is unchanged across both ticks, so the bug
    # reused the cached payload and froze uptime at 100. It must advance.
    assert second["wan_by_id"]["PPPoE0"]["uptime"] == 200
    assert second["wan_by_id"]["Wireguard0"]["uptime"] == 200


def test_coordinator_mesh_fetch_failure_falls_back_to_empty_mesh() -> None:
    """Optional mesh discovery must not fail the whole coordinator tick."""
    client = FakeKeeneticClient()

    async def fail_mesh_nodes(
        clients: list[dict[str, Any]] | None = None, *, clients_stale: bool = False,
    ) -> list[dict[str, Any]]:
        raise RuntimeError("mesh endpoint unavailable")

    client.async_get_mesh_nodes = fail_mesh_nodes  # type: ignore[assignment]
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    data = asyncio.run(coordinator._async_update_data())

    assert data["mesh_nodes"] == []
    assert data["clients_by_mac"]["aa:bb:cc:dd:ee:ff"]["ip"] == "192.0.2.55"


def test_coordinator_backup_order_handles_string_priorities() -> None:
    """RCI commonly returns numbers as strings; WAN ordering must still work."""
    client = FakeKeeneticClient()

    async def wan_interfaces(**kwargs: Any) -> list[dict[str, Any]]:
        return [
            {"id": "BackupLow", "defaultgw": False, "priority": "10"},
            {"id": "Default", "defaultgw": True, "priority": "100"},
            {"id": "BackupHigh", "defaultgw": False, "priority": "80"},
        ]

    client.async_get_wan_interfaces = wan_interfaces  # type: ignore[assignment]
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    data = asyncio.run(coordinator._async_update_data())

    assert [wan["id"] for wan in data["wan_interfaces"]] == [
        "Default",
        "BackupHigh",
        "BackupLow",
    ]
    assert [wan["role_label"] for wan in data["wan_interfaces"]] == [
        "Default connection",
        "Backup connection 1",
        "Backup connection 2",
    ]


def test_neighbour_merge_keeps_offline_last_seen_and_ip() -> None:
    """Offline registered hotspot rows should get their stale timestamp from neighbours."""
    clients = [
        {
            "mac": "80:07:94:46:ab:ab",
            "ip": "0.0.0.0",
            "active": False,
            "uptime": 0,
        }
    ]
    neighbours = [
        {
            "mac": "80:07:94:46:ab:ab",
            "address-family": "ipv4",
            "address": TEST_HOST_ALT,
            "first-seen": 277668,
            "last-seen": 672,
            "leasetime": 1122,
            "expired": True,
            "wireless": False,
        }
    ]

    merged = _merge_clients_with_neighbours(clients, neighbours)

    assert merged == [
        {
            **clients[0],
            "ip": TEST_HOST_ALT,
            "neighbour": neighbours[0],
            "last-seen": 672,
            "last-seen-source": "neighbour",
            "first-seen": 277668,
            "first-seen-source": "neighbour",
            "neighbour-expired": True,
            "neighbour-wireless": False,
            "neighbour-leasetime": 1122,
        }
    ]


def test_neighbour_merge_prefers_neighbour_last_seen_for_offline_hotspot_row() -> None:
    """Offline hotspot rows may report zero-ish seen data; neighbour is authoritative."""
    clients = [
        {
            "mac": "80:07:94:46:ab:ab",
            "ip": "0.0.0.0",
            "active": False,
            "last-seen": 0,
        }
    ]
    neighbours = [
        {
            "mac": "80:07:94:46:ab:ab",
            "address-family": "ipv4",
            "address": TEST_HOST_ALT,
            "last-seen": 672,
            "expired": True,
        }
    ]

    merged = _merge_clients_with_neighbours(clients, neighbours)

    assert merged[0]["last-seen"] == 672
    assert merged[0]["last-seen-source"] == "neighbour"


def test_neighbour_merge_prefers_live_hotspot_last_seen() -> None:
    """Online hotspot timestamps are fresher than the neighbour fallback."""
    clients = [
        {
            "mac": "80:07:94:46:ab:ab",
            "ip": TEST_HOST_ALT,
            "active": True,
            "last-seen": 1,
            "first-seen": 276710,
        }
    ]
    neighbours = [
        {
            "mac": "80:07:94:46:ab:ab",
            "address-family": "ipv4",
            "address": TEST_HOST_ALT,
            "first-seen": 277971,
            "last-seen": 20,
            "expired": False,
            "wireless": True,
        }
    ]

    merged = _merge_clients_with_neighbours(clients, neighbours)

    assert merged[0]["last-seen"] == 1
    assert merged[0]["last-seen-source"] == "hotspot"
    assert merged[0]["first-seen"] == 276710
    assert merged[0]["first-seen-source"] == "hotspot"
    assert merged[0]["neighbour-expired"] is False


def test_coordinator_fast_refresh_reuses_slow_cached_data_and_rates() -> None:
    """Fast ticks reuse slow data and preserve cached WAN/crypto throughput."""
    client = FakeKeeneticClient()
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    first = asyncio.run(coordinator._async_update_data())
    first["wan_interfaces"][0]["_sample_ts"] = 1.0
    first["wan_interfaces"][0]["rx_bytes"] = 100
    first["wan_interfaces"][0]["tx_bytes"] = 500
    first["wan_interfaces"][0]["rx_throughput"] = 9.0
    first["wan_interfaces"][0]["tx_throughput"] = 11.0
    first["crypto_maps"]["SITE"]["_sample_ts"] = 1.0
    first["crypto_maps"]["SITE"]["rx_bytes"] = 10
    first["crypto_maps"]["SITE"]["tx_bytes"] = 20
    first["crypto_maps"]["SITE"]["rx_throughput"] = 7.0
    first["crypto_maps"]["SITE"]["tx_throughput"] = 8.0
    first["host_policies"] = {"cached": {"policy": "Policy1"}}
    first["ndns"] = {"cached": True}
    coordinator.data = first
    coordinator._refresh_count = 1

    second = asyncio.run(coordinator._async_update_data())

    assert second["host_policies"] == {"cached": {"policy": "Policy1"}}
    assert second["ndns"] == {"cached": True}
    assert second["new_clients"] == set()
    assert second["wan_interfaces"][0]["rx_throughput"] == pytest.approx(9.0)
    assert second["wan_interfaces"][0]["tx_throughput"] == pytest.approx(11.0)
    assert second["crypto_maps"]["SITE"]["_sample_ts"] == pytest.approx(1.0)
    assert second["crypto_maps"]["SITE"]["rx_throughput"] == pytest.approx(7.0)
    assert second["crypto_maps"]["SITE"]["tx_throughput"] == pytest.approx(8.0)


def test_coordinator_fast_tick_fetches_host_policies_when_requested() -> None:
    """request_host_policies_refresh() must force a live host_policies fetch
    on the next tick even when the slow tier is skipped (policy select fix)."""
    client = FakeKeeneticClient()
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    first = asyncio.run(coordinator._async_update_data())
    first["host_policies"] = {"stale": {"policy": "PolicyOld"}}
    coordinator.data = first
    coordinator._refresh_count = 1  # fast tick: 1 % 3 != 0

    # Without the request the fast tick must keep the cached snapshot.
    second = asyncio.run(coordinator._async_update_data())
    assert second["host_policies"] == {"stale": {"policy": "PolicyOld"}}

    coordinator.data = second
    coordinator._refresh_count = 5  # still a fast tick (5 % 3 != 0)
    coordinator.request_host_policies_refresh()

    third = asyncio.run(coordinator._async_update_data())
    assert third["host_policies"] == {"aa:bb:cc:dd:ee:ff": {"policy": "Policy0"}}

    # The forced fetch is one-shot: the next fast tick caches again.
    coordinator.data = third
    coordinator._refresh_count = 7
    third["host_policies"] = {"cached-again": {"policy": "PolicyX"}}

    fourth = asyncio.run(coordinator._async_update_data())
    assert fourth["host_policies"] == {"cached-again": {"policy": "PolicyX"}}


def test_coordinator_keeps_previous_host_policies_on_fetch_failure() -> None:
    """A transient host_policies fetch failure must not blank every client's
    policy select to Default for the whole slow-tier interval."""
    client = FakeKeeneticClient()
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    first = asyncio.run(coordinator._async_update_data())
    assert first["host_policies"] == {"aa:bb:cc:dd:ee:ff": {"policy": "Policy0"}}

    async def failing_host_policies() -> dict[str, Any]:
        raise asyncio.TimeoutError("transient")

    client.async_get_host_policies = failing_host_policies  # type: ignore[assignment]
    coordinator.data = first
    coordinator._refresh_count = 6  # slow tick: refetch attempted

    second = asyncio.run(coordinator._async_update_data())
    assert second["host_policies"] == {"aa:bb:cc:dd:ee:ff": {"policy": "Policy0"}}


def test_coordinator_fast_refresh_does_not_mutate_cached_crypto_maps() -> None:
    """Fast ticks should copy cached slow data before enrichment."""
    client = FakeKeeneticClient()
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    first = asyncio.run(coordinator._async_update_data())
    first["crypto_maps"]["SITE"]["_sample_ts"] = 1.0
    first["crypto_maps"]["SITE"]["rx_throughput"] = 7.0
    first["crypto_maps"]["SITE"]["tx_throughput"] = 8.0
    coordinator.data = first
    coordinator._refresh_count = 1

    second = asyncio.run(coordinator._async_update_data())

    assert second["crypto_maps"] is first["crypto_maps"]
    assert second["crypto_maps"]["SITE"] is first["crypto_maps"]["SITE"]
    assert first["crypto_maps"]["SITE"]["rx_throughput"] == pytest.approx(7.0)
    assert first["crypto_maps"]["SITE"]["tx_throughput"] == pytest.approx(8.0)


def test_coordinator_tolerates_malformed_optional_dict_payloads() -> None:
    """Optional diagnostic endpoints should not break the whole refresh."""
    client = FakeKeeneticClient()
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    async def malformed_crypto_maps() -> dict[str, Any]:
        return {
            "BROKEN": {"connected": False},
            "SKIP": "not-a-map",
        }

    async def malformed_ping_check_status(*, raise_on_failure: bool = False) -> list[Any]:
        return ["not-a-dict"]

    client.async_get_ipsec_status = malformed_crypto_maps  # type: ignore[assignment]
    client.async_get_ping_check_status = malformed_ping_check_status  # type: ignore[assignment]

    data = asyncio.run(coordinator._async_update_data())

    assert data["crypto_maps"]["BROKEN"]["rx_throughput"] == pytest.approx(0.0)
    assert data["crypto_maps"]["BROKEN"]["tx_throughput"] == pytest.approx(0.0)
    assert "SKIP" not in data["crypto_maps"]
    assert data["wan_interfaces"][0]["ping_check"] is None


def test_coordinator_preserves_tracked_client_presence_on_fetch_failure() -> None:
    """A transient client-table failure must not emit false away events."""
    client = FakeKeeneticClient()
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    first = asyncio.run(coordinator._async_update_data())
    coordinator.data = first

    async def fail_clients() -> list[dict[str, Any]]:
        raise RuntimeError("hotspot table unavailable")

    client.async_get_clients = fail_clients  # type: ignore[assignment]

    tracker = KeeneticClientTracker(
        coordinator=coordinator,
        entry=SimpleNamespace(entry_id="entry_123", title="Router"),
        mac="aa:bb:cc:dd:ee:ff",
        label="Kitchen tablet",
        initial_ip="192.0.2.10",
    )
    assert tracker.is_connected is True

    second = asyncio.run(coordinator._async_update_data())
    coordinator.data = second

    assert second["clients_stale"] is True
    assert second["clients"] == first["clients"]
    assert second["clients_by_mac"] == first["clients_by_mac"]
    assert tracker.is_connected is True
    assert tracker.extra_state_attributes["presence_source"] == "active"


def test_coordinator_new_client_detection_normalizes_mac_formats() -> None:
    """A MAC separator/case change must not fire a duplicate new-device event."""
    client = FakeKeeneticClient()
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    client.clients = [{"mac": "AA-BB-CC-DD-EE-FF"}]
    coordinator.data = asyncio.run(coordinator._async_update_data())

    client.clients = [{"mac": "aa:bb:cc:dd:ee:ff", "active": True}]

    second = asyncio.run(coordinator._async_update_data())

    assert second["new_clients"] == set()


def test_coordinator_new_client_detection_rejects_non_mac_tokens() -> None:
    """IPv6/link-local neighbour tokens and blanks must not become client IDs."""
    client = FakeKeeneticClient()
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]
    client.clients = []
    coordinator.data = asyncio.run(coordinator._async_update_data())

    client.clients = [
        {"mac": "fe80::1", "active": True},
        {"mac": "", "active": True},
        {"mac": "AA-BB-CC-DD-EE-FF", "active": True},
    ]
    client.ip_neighbours = [
        {"mac": "fe80::2", "address": "fe80::2"},
        {"mac": "aa.bb.cc.dd.ee.ff", "address": "192.0.2.55"},
    ]
    data = asyncio.run(coordinator._async_update_data())

    assert set(data["clients_by_mac"]) == {"aa:bb:cc:dd:ee:ff"}
    assert data["new_clients"] == {"aa:bb:cc:dd:ee:ff"}


def test_coordinator_new_client_detection_uses_history_beyond_the_previous_snapshot() -> None:
    """A missing previous index entry must not cause a duplicate event."""
    client = FakeKeeneticClient()
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]
    first = asyncio.run(coordinator._async_update_data())
    first["clients_by_mac"] = {}
    first["clients"] = []
    coordinator.data = first

    client.clients = [{"mac": "aa:bb:cc:dd:ee:ff", "active": True}]

    second = asyncio.run(coordinator._async_update_data())

    assert second["new_clients"] == set()



def test_coordinator_reuses_preserved_clients_for_mesh_on_fetch_failure() -> None:
    """Mesh fallback should not see an empty list during transient client failures."""
    client = FakeKeeneticClient()
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    first = asyncio.run(coordinator._async_update_data())
    coordinator.data = first
    coordinator._refresh_count = 6
    client.mesh_clients_args.clear()

    async def fail_clients() -> list[dict[str, Any]]:
        raise RuntimeError("hotspot table unavailable")

    async def mesh_from_clients(
        clients: list[dict[str, Any]] | None = None, *, clients_stale: bool = False,
    ) -> list[dict[str, Any]]:
        client.mesh_clients_args.append(clients)
        return [{"cid": "node-from-stale-clients"}] if clients else []

    client.async_get_clients = fail_clients  # type: ignore[assignment]
    client.async_get_mesh_nodes = mesh_from_clients  # type: ignore[assignment]

    second = asyncio.run(coordinator._async_update_data())

    assert second["clients_stale"] is True
    assert client.mesh_clients_args == [first["clients"]]
    assert second["mesh_nodes"] == [{"cid": "node-from-stale-clients"}]


def test_coordinator_propagates_gathered_cancelled_error() -> None:
    """A gathered child cancellation must cancel the update, not become empty data."""
    client = FakeKeeneticClient()

    async def cancel_clients() -> list[dict[str, Any]]:
        raise asyncio.CancelledError()

    client.async_get_clients = cancel_clients  # type: ignore[assignment]
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(coordinator._async_update_data())


@pytest.mark.parametrize(
    ("exception", "expected"),
    [
        (KeeneticAuthError("bad password"), ConfigEntryAuthFailed),
        (RuntimeError("router offline"), UpdateFailed),
    ],
)
def test_coordinator_critical_fetch_failures_raise_ha_errors(
    exception: Exception,
    expected: type[Exception],
) -> None:
    """Critical system/interface failures should mark the config entry unavailable."""
    client = FakeKeeneticClient()

    async def fail_system_info() -> dict[str, Any]:
        raise exception

    client.async_get_system_info = fail_system_info  # type: ignore[assignment]
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    with pytest.raises(expected):
        asyncio.run(coordinator._async_update_data())


def test_coordinator_tolerates_transient_system_timeout_keeping_last_data() -> None:
    """A single system_info timeout after a good tick keeps the last snapshot."""
    from custom_components.keenetic_router_pro.api import KeeneticApiError

    client = FakeKeeneticClient()
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]

    first = asyncio.run(coordinator._async_update_data())
    coordinator.data = first
    assert first["system"]["hostname"] == "router"

    async def timeout_system_info() -> dict[str, Any]:
        raise KeeneticApiError("Timeout for /rci/show/system")

    client.async_get_system_info = timeout_system_info  # type: ignore[assignment]

    # Within the grace window the tick succeeds and preserves the last system.
    second = asyncio.run(coordinator._async_update_data())
    assert second["system"]["hostname"] == "router"
    assert coordinator._critical_fail_streak == 1


def test_coordinator_fails_after_sustained_system_timeouts() -> None:
    """Repeated system_info timeouts exhaust the grace window and then fail."""
    from custom_components.keenetic_router_pro.api import KeeneticApiError
    from custom_components.keenetic_router_pro.coordinator_parts.fetching import (
        CRITICAL_FETCH_GRACE_TICKS,
    )

    client = FakeKeeneticClient()
    coordinator = KeeneticCoordinator(object(), client)  # type: ignore[arg-type]
    coordinator.data = asyncio.run(coordinator._async_update_data())

    async def timeout_system_info() -> dict[str, Any]:
        raise KeeneticApiError("Timeout for /rci/show/system")

    client.async_get_system_info = timeout_system_info  # type: ignore[assignment]

    for _ in range(CRITICAL_FETCH_GRACE_TICKS):
        coordinator.data = asyncio.run(coordinator._async_update_data())

    with pytest.raises(UpdateFailed):
        asyncio.run(coordinator._async_update_data())


async def test_router_observation_tracks_critical_evidence_and_preserves_backoff(monkeypatch, caplog):
    from datetime import timedelta
    from unittest.mock import AsyncMock, Mock

    from custom_components.keenetic_router_pro.api import KeeneticApiError
    from custom_components.keenetic_router_pro.diagnostics import _health
    from custom_components.keenetic_router_pro.sensor import system

    client = FakeKeeneticClient()
    coordinator = KeeneticCoordinator(object(), client)
    coordinator.update_interval = timedelta(seconds=60)
    entry = SimpleNamespace(entry_id="site_a", title="Same site")
    coordinator.data = await coordinator._async_update_data()
    other = KeeneticCoordinator(object(), FakeKeeneticClient())
    other.data = await other._async_update_data()
    sensor_class = getattr(system, "KeeneticRouterObservationSensor", None)
    assert sensor_class is not None
    sensor = sensor_class(coordinator, entry)
    other_sensor = sensor_class(other, SimpleNamespace(entry_id="site_b", title=entry.title))
    writes = Mock(side_effect=lambda: changes.append(sensor.native_value))
    changes = []
    sensor.async_write_ha_state = writes
    await sensor.async_added_to_hass()
    assert sensor.native_value == "current"
    assert other_sensor.unique_id != sensor.unique_id

    get_interfaces = client.async_get_interfaces
    get_system = client.async_get_system_info

    async def no_reply():
        try:
            raise TimeoutError
        except TimeoutError as error:
            raise KeeneticApiError("timeout") from error

    monkeypatch.setattr(client, "async_get_interfaces", AsyncMock(side_effect=no_reply))
    coordinator.data = await coordinator._async_update_data()
    assert sensor.native_value == "delayed"
    assert coordinator.data["interfaces"] == client.interfaces
    assert coordinator._critical_fail_streak == 1

    monkeypatch.setattr(client, "async_get_system_info", AsyncMock(side_effect=no_reply))
    for _ in range(2):
        coordinator.data = await coordinator._async_update_data()
        assert sensor.native_value == "delayed"
        assert coordinator.update_interval.total_seconds() == 60
    previous = coordinator.data
    for expected in (60, 120, 120):
        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()
        coordinator.last_update_success = False
        assert coordinator.update_interval.total_seconds() == expected
        assert coordinator.data is previous
        assert sensor.available
        assert sensor.native_value == "unreachable"
        assert other_sensor.native_value == "current"
    assert [
        record.message.split(";", 1)[0] for record in caplog.records
        if record.message.startswith("Transient critical router fetch failure")
    ] == [f"Transient critical router fetch failure {streak}/3" for streak in (1, 2, 3)]

    monkeypatch.setattr(client, "async_get_system_info", get_system)
    monkeypatch.setattr(client, "async_get_interfaces", get_interfaces)
    coordinator.data = await coordinator._async_update_data()
    assert sensor.native_value == "current"
    assert coordinator.update_interval.total_seconds() == 60
    assert changes == ["delayed", "unreachable", "current"]

    monkeypatch.setattr(client, "async_get_system_info", AsyncMock(return_value={}))
    with pytest.raises(UpdateFailed, match="Critical router payload empty"):
        await coordinator._async_update_data()
    assert sensor.native_value == "delayed"
    assert _health(coordinator, client)["router_observation"]["reason"] == "invalid_response"
    monkeypatch.setattr(client, "async_get_system_info", AsyncMock(return_value={"invalid": []}))
    coordinator.data = await coordinator._async_update_data()
    assert sensor.native_value == "delayed"

    monkeypatch.setattr(client, "async_get_system_info", AsyncMock(
        side_effect=KeeneticAuthError("rejected"),
    ))
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()
    assert not sensor.available
    assert sensor.native_value is None

    monkeypatch.setattr(client, "async_get_system_info", get_system)
    coordinator._refresh_count = 6
    monkeypatch.setattr(client, "async_get_mesh_nodes", AsyncMock(side_effect=TimeoutError))
    client.interfaces["PPPoE0"]["state"] = "down"
    coordinator.data = await coordinator._async_update_data()
    assert sensor.native_value == "current"
    assert coordinator.data["wan_by_id"]["PPPoE0"]["internet_access"] is False
    client.async_get_mesh_nodes.assert_awaited_once()
    assert changes == ["delayed", "unreachable", "current", "delayed", None, "current"]
    await sensor.async_will_remove_from_hass()
