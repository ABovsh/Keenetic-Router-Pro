"""Per-WAN role sensor behavior."""

from __future__ import annotations

from types import SimpleNamespace

from custom_components.keenetic_router_pro.sensor.network import KeeneticWanRoleSensor
from tests.fixtures.sensor_wan import WAN_INTERFACES_WITH_ROLES


def _entry() -> SimpleNamespace:
    return SimpleNamespace(entry_id="entry_123", title="Router", data={})


def _coordinator() -> SimpleNamespace:
    return SimpleNamespace(
        data={
            "wan_interfaces": WAN_INTERFACES_WITH_ROLES,
            "wan_by_id": {wan["id"]: wan for wan in WAN_INTERFACES_WITH_ROLES},
        }
    )


def test_wan_role_sensor_primary_connection_uses_default_label_and_priority() -> None:
    sensor = KeeneticWanRoleSensor(_coordinator(), _entry(), "PPPoE0")

    assert sensor.native_value == "Default connection"
    assert sensor.extra_state_attributes == {
        "priority": 100,
        "role_index": 0,
        "defaultgw": True,
    }


def test_wan_role_sensor_backup_connection_uses_ordered_backup_label() -> None:
    sensor = KeeneticWanRoleSensor(_coordinator(), _entry(), "Wireguard0")

    assert sensor.native_value == "Backup connection 1"


def test_wan_role_sensor_unused_connection_exposes_missing_priority() -> None:
    sensor = KeeneticWanRoleSensor(_coordinator(), _entry(), "UsbModem0")

    assert sensor.native_value == "Backup connection 2"
    assert sensor.extra_state_attributes["priority"] is None



def _route_interfaces(provider="GigabitEthernet0/Vlan5"):
    return {
        provider: {
            "type": "Vlan", "state": "up", "role": ["inet"], "priority": 100,
            "global": True, "address": "192.0.2.2", "defaultgw": False,
        },
        "Wireguard2": {
            "type": "Wireguard", "state": "up", "role": ["inet"], "priority": 50,
            "description": "PROTON", "defaultgw": True,
        },
    }


def _route_coordinator(interfaces, monkeypatch):
    from custom_components.keenetic_router_pro.api import KeeneticClient
    from custom_components.keenetic_router_pro.coordinator import KeeneticCoordinator
    from tests.test_coordinator_update_flow import FakeKeeneticClient

    client = FakeKeeneticClient()
    client.interfaces = interfaces
    for name in ("async_get_wan_status", "async_get_wan_interfaces"):
        monkeypatch.setattr(client, name, getattr(KeeneticClient, name).__get__(client))
    coordinator = KeeneticCoordinator(object(), client)
    coordinator.last_update_success = True
    return coordinator


async def _route_tick(coordinator):
    coordinator.data = await coordinator._async_update_data()


async def test_default_route_op_and_pppoe_keep_legacy_wan_outputs(monkeypatch):
    from custom_components.keenetic_router_pro.sensor import async_setup_entry

    provider = "GigabitEthernet0/Vlan5"
    coordinator = _route_coordinator(_route_interfaces(), monkeypatch)
    entry = _entry()
    entry.runtime_data = SimpleNamespace(coordinator=coordinator)
    entry.async_on_unload = lambda callback: None
    await _route_tick(coordinator)

    entities = []
    await async_setup_entry(None, entry, entities.extend)
    sensor = next((sensor for sensor in entities if sensor.unique_id == "entry_123_default_route"), None)
    assert sensor is not None
    assert sensor.unique_id == "entry_123_default_route"
    assert sensor.native_value == "Wireguard2"
    assert sensor.available
    assert getattr(sensor, "state_class", None) is None
    assert sensor.extra_state_attributes == {"kind": "tunnel", "label": "PROTON"}
    assert coordinator.data["wan_status"]["interface"] == provider
    assert coordinator.data["wan_status"]["status"] == "connected"
    assert coordinator.data["active_wan"] == "Wireguard2"
    assert coordinator.data["wan_failover"] is None
    assert KeeneticWanRoleSensor(coordinator, entry, "Wireguard2").native_value == "Default connection"

    other_ifaces = _route_interfaces()
    other_ifaces["PPPoE0"] = {**other_ifaces[provider], "type": "PPPoE"}
    other_ifaces["Wireguard2"]["underlying"] = "PPPoE0"
    other_ifaces["Wireguard2"]["description"] = "Other site"
    other = _route_coordinator(other_ifaces, monkeypatch)
    await _route_tick(other)
    other_entry = SimpleNamespace(entry_id="entry_other", title=entry.title, data={})
    other_sensor = type(sensor)(other, other_entry)
    assert other_sensor.unique_id == "entry_other_default_route"
    assert other_sensor.native_value == sensor.native_value
    assert other_sensor.extra_state_attributes == {
        "kind": "tunnel", "label": "Other site", "provider_id": "PPPoE0",
    }
    assert sensor.extra_state_attributes == {"kind": "tunnel", "label": "PROTON"}
    assert other.data["wan_status"]["interface"] == "PPPoE0"


async def test_default_route_publishes_only_changes_to_observed_route(monkeypatch):
    from unittest.mock import Mock

    from custom_components.keenetic_router_pro.sensor import network

    provider = "GigabitEthernet0/Vlan5"
    interfaces = _route_interfaces()
    interfaces["PPPoE0"] = {**interfaces[provider], "type": "PPPoE", "priority": 80}
    interfaces["Wireguard2"]["via"] = "TunnelNext"
    interfaces["TunnelNext"] = {"type": "OpenVPN", "via": provider}
    coordinator = _route_coordinator(interfaces, monkeypatch)
    await _route_tick(coordinator)
    sensor_class = getattr(network, "KeeneticDefaultRouteSensor", None)
    assert sensor_class is not None
    sensor = sensor_class(coordinator, _entry())
    assert sensor.extra_state_attributes["provider_id"] == provider
    writer = Mock()
    sensor.async_write_ha_state = writer
    await sensor.async_added_to_hass()

    coordinator.client.interfaces = dict(reversed(list(interfaces.items())))
    interfaces["Wireguard2"]["policy"] = "Custom client policy"
    await _route_tick(coordinator)
    sensor._handle_coordinator_update()
    writer.assert_not_called()

    interfaces["TunnelNext"]["via"] = "PPPoE0"
    await _route_tick(coordinator)
    sensor._handle_coordinator_update()
    sensor._handle_coordinator_update()
    writer.assert_called_once()
    assert sensor.native_value == "Wireguard2"
    assert sensor.extra_state_attributes["provider_id"] == "PPPoE0"
    assert coordinator.data["wan_failover"] is None

    interfaces["TunnelNext"]["via"] = "Wireguard2"
    await _route_tick(coordinator)
    sensor._handle_coordinator_update()
    assert "provider_id" not in sensor.extra_state_attributes
    assert writer.call_count == 2


async def test_default_route_distinguishes_absence_ambiguity_and_stale_evidence(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from custom_components.keenetic_router_pro.sensor import network

    provider = "GigabitEthernet0/Vlan5"
    interfaces = _route_interfaces()
    coordinator = _route_coordinator(interfaces, monkeypatch)
    await _route_tick(coordinator)
    sensor_class = getattr(network, "KeeneticDefaultRouteSensor", None)
    assert sensor_class is not None
    sensor = sensor_class(coordinator, _entry())
    writer = Mock()
    sensor.async_write_ha_state = writer
    await sensor.async_added_to_hass()

    interfaces[provider]["defaultgw"] = True
    await _route_tick(coordinator)
    sensor._handle_coordinator_update()
    assert sensor.available
    assert sensor.native_value == "multiple_defaults"
    assert coordinator.data["active_wan"] == provider
    assert coordinator.data["wan_failover"] == {"from": "Wireguard2", "to": provider}
    assert coordinator.data.get("wan_failover_classification") is None

    coordinator.client.interfaces = dict(reversed(list(interfaces.items())))
    await _route_tick(coordinator)
    sensor._handle_coordinator_update()
    assert writer.call_count == 1

    interfaces[provider]["defaultgw"] = interfaces["Wireguard2"]["defaultgw"] = False
    await _route_tick(coordinator)
    sensor._handle_coordinator_update()
    assert sensor.available
    assert sensor.native_value == "no_route"
    assert writer.call_count == 2

    del interfaces[provider]["defaultgw"], interfaces["Wireguard2"]["defaultgw"]
    await _route_tick(coordinator)
    sensor._handle_coordinator_update()
    assert not sensor.available
    assert KeeneticWanRoleSensor(coordinator, _entry(), provider).native_value == "Default connection"

    interfaces[provider]["defaultgw"] = interfaces["Wireguard2"]["defaultgw"] = False
    await _route_tick(coordinator)
    assert sensor.available
    sensor._handle_coordinator_update()
    monkeypatch.setattr(
        coordinator.client, "async_get_interfaces",
        AsyncMock(side_effect=TimeoutError()),
    )
    await _route_tick(coordinator)
    assert not sensor.available
    sensor._handle_coordinator_update()
    await _route_tick(coordinator)
    sensor._handle_coordinator_update()
    assert writer.call_count == 5
    assert coordinator.data["wan_failover"] is None


async def test_default_route_classifies_only_proven_legacy_transitions(monkeypatch):
    from unittest.mock import Mock

    from custom_components.keenetic_router_pro.sensor.network import KeeneticWanFailoverCountSensor

    provider = "GigabitEthernet0/Vlan5"
    interfaces = _route_interfaces()
    coordinator = _route_coordinator(interfaces, monkeypatch)
    await _route_tick(coordinator)
    counter = KeeneticWanFailoverCountSensor(coordinator, _entry())
    counter.async_write_ha_state = Mock()

    for index, (flags, previous, active, classification) in enumerate((
        ((True, False), "Wireguard2", provider, "switch"),
        ((False, False), provider, None, "loss"),
        ((False, True), None, "Wireguard2", "restoration"),
        ((False, None), "Wireguard2", None, None),
    ), start=1):
        for row, flag in zip(interfaces.values(), flags, strict=True):
            if flag is None:
                row.pop("defaultgw")
            else:
                row["defaultgw"] = flag
        await _route_tick(coordinator)
        assert coordinator.data["wan_failover"] == {"from": previous, "to": active}
        assert coordinator.data.get("wan_failover_classification") == classification
        counter._handle_coordinator_update()
        assert counter.native_value == index
