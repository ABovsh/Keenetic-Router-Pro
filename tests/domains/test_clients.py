"""Clients domain parser behavior."""

from __future__ import annotations

from conftest import TEST_HOST, TEST_PASSWORD, TEST_USERNAME

import asyncio
from unittest.mock import AsyncMock

import aiohttp
import pytest

from custom_components.keenetic_router_pro.api import KeeneticApiError, KeeneticClient
from custom_components.keenetic_router_pro.const import RCI_HOTSPOT_HOST_PATHS


def _client() -> KeeneticClient:
    return KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"host": [{"mac": "AA:BB:CC:00:00:01", "active": "yes"}]}, 1),
        ({"host": {"mac": "AA:BB:CC:00:00:01", "active": "yes"}}, 1),
        ({}, 0),
    ],
)
async def test_async_get_clients_accepts_list_dict_and_blank_payloads(
    payload: object, expected: int
) -> None:
    client = _client()
    client._rci_get = AsyncMock(return_value=payload)

    assert len(await client.async_get_clients()) == expected


async def test_async_get_clients_rejects_an_answer_that_is_no_table() -> None:
    client = _client()
    client._rci_get = AsyncMock(return_value="bad")

    with pytest.raises(KeeneticApiError):
        await client.async_get_clients()


async def test_async_get_ip_neighbours_filters_malformed_rows_and_requires_mac() -> None:
    client = _client()
    client._rci_get = AsyncMock(return_value={"neighbour": ["bad", {"mac": "AA-BB-CC-00-00-01", "address": "192.0.2.5"}, {"address": "192.0.2.6"}]})

    assert await client.async_get_ip_neighbours() == [
        {"mac": "AA-BB-CC-00-00-01", "address": "192.0.2.5"}
    ]


async def test_async_get_policies_handles_string_booleans_and_missing_keys() -> None:
    client = _client()
    client._rci_get = AsyncMock(return_value={"Policy0": {"description": "VPN"}, "Policy1": {}})

    assert await client.async_get_policies() == {"Policy0": "VPN", "Policy1": "Policy1"}


@pytest.mark.parametrize("exc", [KeeneticApiError("HTTP 503"), aiohttp.ClientError("boom"), asyncio.TimeoutError(), ValueError("bad json")])
async def test_host_policies_transient_errors_propagate(exc: Exception) -> None:
    """Transient failures must reach the coordinator so it can keep the
    previous snapshot instead of silently collapsing to {} (which blanked
    every policy select to Default until the next slow-tier refetch)."""
    client = _client()
    client._rci_get = AsyncMock(side_effect=exc)

    with pytest.raises(type(exc)):
        await client.async_get_host_policies()


async def test_host_policies_missing_endpoint_returns_empty() -> None:
    client = _client()
    client._rci_get = AsyncMock(side_effect=KeeneticApiError("HTTP 404: no such node"))

    assert await client.async_get_host_policies() == {}


async def test_async_get_policies_propagates_transient_api_failure() -> None:
    client = _client()
    client._rci_get = AsyncMock(side_effect=KeeneticApiError("HTTP 503"))

    with pytest.raises(KeeneticApiError):
        await client.async_get_policies()



async def test_async_get_clients_asks_for_the_live_table_first_every_time() -> None:
    """Saved settings have no presence, so one empty live answer must not promote them."""
    client = _client()
    live, saved = RCI_HOTSPOT_HOST_PATHS
    phone = {"mac": "AA:BB:CC:00:00:01", "active": "yes"}
    client._rci_get = AsyncMock(
        side_effect=[{"host": []}, {"host": [{"mac": phone["mac"], "policy": "Policy0"}]}, {"host": [phone]}]
    )

    assert await client.async_get_clients() == [{"mac": phone["mac"], "policy": "Policy0"}]
    assert await client.async_get_clients() == [phone]
    assert [call.args for call in client._rci_get.await_args_list] == [(live,), (saved,), (live,)]


async def test_async_get_clients_raises_after_all_transient_subpath_failures() -> None:
    client = _client()
    client._rci_get = AsyncMock(side_effect=KeeneticApiError("HTTP 503"))

    with pytest.raises(KeeneticApiError, match="503"):
        await client.async_get_clients()


async def test_async_get_clients_stops_on_transient_error() -> None:
    client = _client()
    error = KeeneticApiError("HTTP 503")
    client._rci_get = AsyncMock(side_effect=[error, {"host": []}])

    with pytest.raises(KeeneticApiError, match="503") as raised:
        await client.async_get_clients()

    assert raised.value is error
    client._rci_get.assert_awaited_once_with(RCI_HOTSPOT_HOST_PATHS[0])


@pytest.mark.parametrize(
    "first_response", [KeeneticApiError("HTTP 404"), {"host": []}], ids=["404", "empty-200"]
)
async def test_async_get_clients_uses_fallback_after_missing_or_empty(first_response: object) -> None:
    client = _client()
    first, fallback = RCI_HOTSPOT_HOST_PATHS
    item = {"mac": "AA:BB:CC:00:00:01"}
    client._rci_get = AsyncMock(side_effect=[first_response, {"host": [item]}])

    assert await client.async_get_clients() == [item]
    assert [call.args for call in client._rci_get.await_args_list] == [(first,), (fallback,)]
    assert (first in client._hotspot_subpath_skip) == isinstance(first_response, KeeneticApiError)
