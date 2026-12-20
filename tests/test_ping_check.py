"""Regression tests for Keenetic ping-check parsing."""

from __future__ import annotations

from conftest import TEST_HOST, TEST_PASSWORD, TEST_USERNAME

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from custom_components.keenetic_router_pro.api import KeeneticClient
from custom_components.keenetic_router_pro.api.errors import KeeneticApiError
from custom_components.keenetic_router_pro.binary_sensor import KeeneticWanConnectedSensor
from custom_components.keenetic_router_pro.sensor.network import (
    KeeneticWanDowntimeSensor,
    KeeneticWanLinkDowntimeSensor,
)
from tests.test_refresh_request_log import _expected, _get, _router, _tick


_PING = "show/ping-check"
_WAN = "PPPoE0"
_BACKUP = "Wireguard0"


def _profile(status, *, name="main", host="probe.example"):
    return {"profile": name, "host": [host], "interface": {_WAN: {"status": status}}}


def test_webadmin_ping_check_profile_is_authoritative() -> None:
    """Persistent web UI ping-check profiles must drive WAN outage state."""
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)

    async def fake_rci_get(path: str):
        assert path == "show/ping-check"
        return {
            "pingcheck": [
                {
                    "profile": "_WEBADMIN_PPPoE0",
                    "host": ["captive.keenetic.net"],
                    "port": 80,
                    "mode": "icmp",
                    "update-interval": 30,
                    "max-fails": 3,
                    "interface": {
                        "PPPoE0": {
                            "status": "fail",
                            "successcount": 7,
                            "failcount": 3,
                            "ipcache": [
                                {
                                    "host": "captive.keenetic.net",
                                    "addresses": ["135.181.129.158"],
                                }
                            ],
                        }
                    },
                }
            ]
        }

    client._rci_get = fake_rci_get

    status = asyncio.run(client.async_get_ping_check_status())

    assert status["PPPoE0"]["passing"] is False
    assert status["PPPoE0"]["profile"] == "_WEBADMIN_PPPoE0"
    assert status["PPPoE0"]["check_addresses"] == ["135.181.129.158"]


def test_test_net_only_ping_check_profiles_are_ignored() -> None:
    """One-off TEST-NET probes should not create permanent false outages."""
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)

    async def fake_rci_get(path: str):
        return {
            "pingcheck": [
                {
                    "profile": "temporary-test",
                    "host": [TEST_HOST],
                    "interface": {
                        "GigabitEthernet0/Vlan5": {
                            "status": "fail",
                            "ipcache": [
                                {"host": "probe", "addresses": ["203.0.113.10"]}
                            ],
                        }
                    },
                }
            ]
        }

    client._rci_get = fake_rci_get

    status = asyncio.run(client.async_get_ping_check_status())

    assert status["GigabitEthernet0/Vlan5"]["passing"] is None
    assert status["GigabitEthernet0/Vlan5"]["ignored_profiles"] == ["temporary-test"]


def test_mixed_ping_check_profiles_fail_closed() -> None:
    """Any real failing profile should mark the interface as failing."""
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)

    async def fake_rci_get(path: str):
        return {
            "pingcheck": [
                {
                    "profile": "primary",
                    "host": ["captive.keenetic.net"],
                    "interface": {"PPPoE0": {"status": "pass"}},
                },
                {
                    "profile": "backup",
                    "host": ["1.1.1.1"],
                    "interface": {"PPPoE0": {"status": "fail"}},
                },
            ]
        }

    client._rci_get = fake_rci_get

    status = asyncio.run(client.async_get_ping_check_status())

    assert status["PPPoE0"]["status"] == "fail"
    assert status["PPPoE0"]["passing"] is False
    assert status["PPPoE0"]["profile"] == "backup"


@pytest.mark.parametrize("payload", [
    [], {"unexpected": []}, {"pingcheck": None}, {"pingcheck": "bad"},
    {"pingcheck": ["bad"]}, {"pingcheck": [{"profile": "main", "interface": []}]},
    {"pingcheck": [{"profile": "main", "interface": {_WAN: "bad"}}]},
    {"pingcheck": [{"unexpected": None}]}, {"pingcheck": [_profile(503)]},
])
async def test_strict_ping_check_rejects_malformed_success(payload) -> None:
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)
    client._rci_get = AsyncMock(return_value=payload)

    with pytest.raises(KeeneticApiError, match="ping-check"):
        await client.async_get_ping_check_status(raise_on_failure=True)
    assert client._ping_check_supported is None


@pytest.mark.parametrize("payload", [{}, {"pingcheck": []}, {"pingcheck": {}},
                                     {"pingcheck": {"profile": "unbound"}}])
async def test_strict_ping_check_accepts_no_bound_profiles(payload) -> None:
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)
    client._rci_get = AsyncMock(return_value=payload)

    assert await client.async_get_ping_check_status(raise_on_failure=True) == {}
    assert client._ping_check_supported is True


@pytest.mark.parametrize("error", [KeeneticApiError("not found", status=404),
                                   KeeneticApiError("not found")])
async def test_strict_ping_check_caches_explicit_unsupported(error) -> None:
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)
    client._rci_get = AsyncMock(side_effect=error)

    assert await client.async_get_ping_check_status(raise_on_failure=True) == {}
    assert await client.async_get_ping_check_status(raise_on_failure=True) == {}
    client._rci_get.assert_awaited_once_with(_PING)


@pytest.mark.parametrize("batch", [True, False], ids=["batch", "standalone"])
@pytest.mark.parametrize("backup_up", [True, False], ids=["backup-up", "backup-down"])
async def test_scheduled_ping_check_gaps_pause_only_affected_clocks(
    keenetic_entry, batch, backup_up
) -> None:
    coordinator, session = await _router(batch)
    session.payloads["show/interface"] = deepcopy(session.payloads["show/interface"])
    backup_rci = session.payloads["show/interface"][_BACKUP]
    backup_rci["state"] = "up" if backup_up else "down"
    session.payloads[_PING] = {"pingcheck": [_profile("fail")]}
    assert await _tick(coordinator, session) == _expected(batch, "startup", "startup")
    coordinator.last_update_success = True
    main = KeeneticWanConnectedSensor(coordinator, keenetic_entry, _WAN)
    backup = KeeneticWanConnectedSensor(coordinator, keenetic_entry, _BACKUP)
    main_down = KeeneticWanLinkDowntimeSensor(coordinator, keenetic_entry, _WAN)
    backup_down = KeeneticWanLinkDowntimeSensor(coordinator, keenetic_entry, _BACKUP)
    internet_down = KeeneticWanDowntimeSensor(coordinator, keenetic_entry)
    now = 0.0
    main_writes, backup_writes, internet_writes = [], [], []
    main.async_write_ha_state = lambda: main_writes.append(main.is_on if main.available else None)
    backup.async_write_ha_state = lambda: backup_writes.append(backup.is_on)
    internet_down.async_write_ha_state = lambda: internet_writes.append(internet_down.native_value)
    for sensor in (main_down, backup_down, internet_down):
        sensor._now = lambda: now

    def update_entities():
        for entity in (main, backup, main_down, backup_down, internet_down):
            entity._handle_coordinator_update()

    async def poll():
        nonlocal now
        now += 60
        coordinator._refresh_count = 7
        expected = _expected(batch, "fast")
        if batch and _PING in session.status:
            expected[_get(_PING)] += 1  # Existing fallback when the batch omitted a child.
        assert await _tick(coordinator, session) == expected
        update_entities()

    update_entities()
    initial_attrs = main.extra_state_attributes
    session.status[_PING] = 503
    session.payloads["show/interface"][_WAN]["address"] = "203.0.113.11/32"
    await poll()
    assert main.available
    assert main.is_on is False
    # Only the internet verdict is held; the address comes from this poll.
    assert main.extra_state_attributes == {**initial_attrs, "public_ip": "203.0.113.11"}
    assert main_down._down_since is None
    assert internet_down._down_since is None

    del session.status[_PING]
    session.payloads["show/interface"][_WAN]["address"] = "203.0.113.10/32"
    await poll()
    assert main_down._seconds == 0
    await poll()
    assert main_down._seconds == 60
    assert main_down.native_value == 0

    session.status[_PING] = 503
    for _ in range(3):
        await poll()
        assert main.available
        assert main.is_on is False
    assert main_down.native_value == 60
    await poll()
    assert not main.available
    # The address changed and changed back; the verdict did not.
    assert main_writes == [False, False, False, None]
    assert backup.available
    assert backup.is_on is backup_up

    del session.status[_PING]
    session.payloads[_PING] = {"pingcheck": [_profile("pass")]}
    await poll()
    await poll()
    assert main_writes == [False, False, False, None, True]
    assert backup_writes == [backup_up]
    assert main_down.native_value == 60
    assert backup_down._seconds == (0 if backup_up else 540)
    assert backup_down.native_value == (0 if backup_up else 300)
    assert internet_down.native_value == (0 if backup_up else 60)
    assert internet_writes == ([0] if backup_up else [0, 60])


@pytest.mark.parametrize("bad_payload", [False, True], ids=["timeout", "malformed-200"])
async def test_first_uncertain_read_has_no_connected_value(keenetic_entry, bad_payload) -> None:
    coordinator, session = await _router(False)
    if bad_payload:
        session.payloads[_PING] = {"pingcheck": "corrupt"}
    else:
        get = coordinator.client._rci_get

        async def get_with_timeout(path, **kwargs):
            if path == _PING:
                raise TimeoutError
            return await get(path, **kwargs)

        coordinator.client._rci_get = get_with_timeout

    await _tick(coordinator, session)
    assert not KeeneticWanConnectedSensor(coordinator, keenetic_entry, _WAN).available


@pytest.mark.parametrize("unsupported", [True, False], ids=["404", "profile-removed"])
async def test_confirmed_no_profile_uses_link_and_ip(keenetic_entry, unsupported) -> None:
    """A removed profile counts at once, a missing endpoint only when it stays missing."""
    coordinator, session = await _router(False)
    session.payloads[_PING] = {"pingcheck": [_profile("fail")]}
    await _tick(coordinator, session)
    sensor = KeeneticWanConnectedSensor(coordinator, keenetic_entry, _WAN)
    assert sensor.available
    assert sensor.is_on is False

    session.payloads[_PING] = {"pingcheck": []}
    if unsupported:
        session.status[_PING] = 404
        for _ in range(3):
            await _tick(coordinator, session)
            assert sensor.available
            assert sensor.is_on is False
    await _tick(coordinator, session)
    assert sensor.available
    assert sensor.is_on
    assert sensor.extra_state_attributes["source"] == "heuristic"
    reads = await _tick(coordinator, session)
    assert any(request[1].endswith(_PING) for request in reads) is not unsupported


async def test_pending_profile_is_uncertain_but_definitive_failure_wins(keenetic_entry) -> None:
    coordinator, session = await _router(True)
    pending = _profile("pending")
    ignored = _profile("fail", name="test", host="192.0.2.1")
    session.payloads[_PING] = {"pingcheck": [pending, ignored]}
    await _tick(coordinator, session)
    sensor = KeeneticWanConnectedSensor(coordinator, keenetic_entry, _WAN)
    assert not sensor.available

    session.payloads[_PING] = {"pingcheck": [pending, _profile("fail", name="live")]}
    await _tick(coordinator, session)
    assert sensor.available
    assert sensor.is_on is False
    assert sensor.extra_state_attributes["check_profile"] == "live"

    session.payloads[_PING] = {"pingcheck": [pending, ignored]}
    await _tick(coordinator, session)
    assert sensor.available
    assert sensor.is_on is False
    assert sensor.extra_state_attributes["check_profile"] == "live"

    session.payloads[_PING] = {"pingcheck": [ignored]}
    await _tick(coordinator, session)
    assert sensor.available
    assert sensor.is_on
    assert sensor.extra_state_attributes["source"] == "heuristic"
    assert coordinator.data["ping_check_status"][_WAN]["ignored_profiles"] == ["test"]


@pytest.mark.parametrize("confirm", [False, True], ids=["scheduled", "switch-confirmation"])
async def test_physical_link_loss_wins_during_ping_check_grace(
    keenetic_entry, confirm,
) -> None:
    from tests.test_switch_refresh_request_log import _confirming_reads, _warm, _write

    coordinator, session, switch = await _warm(False, "wan", keenetic_entry)
    sensor = KeeneticWanConnectedSensor(coordinator, keenetic_entry, _WAN)
    assert sensor.is_on
    session.status[_PING] = 503
    coordinator._refresh_count = 7
    assert await _tick(coordinator, session) == _expected(False, "fast")
    assert sensor.available
    assert sensor.is_on

    if confirm:
        await _write(switch, session, True)
    session.payloads["show/interface"][_WAN]["link"] = "down"
    coordinator._refresh_count = 7
    expected = _confirming_reads(False, "wan") if confirm else _expected(False, "fast")
    assert await _tick(coordinator, session) == expected
    assert sensor.available
    assert sensor.is_on is False
