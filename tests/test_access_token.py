"""Stateless token authentication and capability detection."""

from __future__ import annotations

import json
import traceback
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
import pytest
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from multidict import CIMultiDict

from conftest import TEST_HOST
from custom_components.keenetic_router_pro.api import (
    KeeneticApiError,
    KeeneticAuthError,
    KeeneticClient,
    KeeneticRciBlockedError,
    _response_summary,
)
from custom_components.keenetic_router_pro.coordinator import KeeneticCoordinator
from custom_components.keenetic_router_pro.diagnostics import async_get_config_entry_diagnostics
from test_api_lifecycle import FakeResponse, FakeSession

TOKEN = "fake-token-for-tests"
HEADER = {"X-NDMA-TKN": TOKEN}


class TokenSession(FakeSession):
    async def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)


def token_client():
    return KeeneticClient(TEST_HOST, port=443, ssl=True, access_token=TOKEN)


@pytest.mark.parametrize(
    ("status", "scheme", "expected"),
    [
        (401, "X-NDW4-Interactive", True),
        (401, "x-ndw2-interactive", False),
        (200, "x-ndw4-interactive", False),
        (404, "", False),
    ],
)
async def test_probe_reads_all_challenges(status, scheme, expected):
    headers = CIMultiDict({"WWW-Authenticate": "x-ndw2-interactive"})
    headers.add("www-authenticate", f'{scheme} endpoint="/auth"')
    response = FakeResponse(status, headers=headers)
    session = FakeSession([response])
    client = KeeneticClient(TEST_HOST, "user", "password")
    assert await client.async_supports_access_token(session) is expected
    assert session.calls == [("GET", f"http://{TEST_HOST}:100/auth", {"allow_redirects": False})]
    assert response.closed


@pytest.mark.parametrize("host,ssl", [(TEST_HOST, False), ("http://router.example", True)])
def test_http_token_refused(host, ssl):
    with pytest.raises(KeeneticApiError, match="HTTPS"):
        KeeneticClient(host, ssl=ssl, access_token=TOKEN)


@pytest.mark.parametrize("token", ["", " ", "bad\r\nheader"])
def test_invalid_token_cannot_select_password_auth(token):
    with pytest.raises(KeeneticApiError):
        KeeneticClient(TEST_HOST, ssl=True, access_token=token)


async def test_token_on_each_request_without_login_or_cookie():
    client = token_client()
    session = TokenSession(
        [
            FakeResponse(headers={"Set-Cookie": "session=unused"}, json_data={"uptime": 123}),
            FakeResponse(json_data={"ok": True}),
        ]
    )
    await client.async_start(session)
    assert await client.async_get_system_info() == {"uptime": 123}
    assert await client._rci_post("parse", "show system") == {"ok": True}
    assert [method for method, _, _ in session.calls] == ["GET", "POST"]
    for _, url, kwargs in session.calls:
        assert url.startswith(f"https://{TEST_HOST}:443/rci/")
        assert TOKEN not in url
        assert kwargs["headers"] == HEADER
        assert kwargs["allow_redirects"] is False
        assert kwargs.get("ssl", True) is True


@pytest.mark.parametrize("status", [401, 403])
async def test_rejected_token_starts_reauth_without_retry(status):
    client = token_client()
    response = FakeResponse(status, text=TOKEN)
    session = TokenSession([response, FakeResponse(status)])
    await client.async_start(session)
    coordinator = KeeneticCoordinator(SimpleNamespace(), client)
    with pytest.raises(ConfigEntryAuthFailed) as exc:
        await coordinator._async_update_data()
    assert isinstance(exc.value.__cause__, KeeneticAuthError)
    assert exc.value.__cause__.status == status
    assert TOKEN not in "".join(traceback.format_exception(exc.value))
    # One request plus one probe that confirms the rejection.
    assert len(session.calls) == 2
    assert session.calls[1][1].endswith("/rci/show/version")
    assert response.closed


@pytest.mark.parametrize("status", [307, 401, 403, 502])
async def test_token_error_does_not_leak_response(status, caplog):
    client = token_client()
    probe = [FakeResponse(status, text=f"echo {TOKEN}")] if status in (401, 403) else []
    session = TokenSession([FakeResponse(status, text=f"echo {TOKEN}"), *probe])
    await client.async_start(session)
    with caplog.at_level("DEBUG"), pytest.raises(KeeneticApiError) as exc:
        await client.async_get_interfaces()
    assert isinstance(exc.value, KeeneticAuthError) == (status in (401, 403))
    assert TOKEN not in str(exc.value)
    assert TOKEN not in caplog.text
    assert len(session.calls) == 1 + len(probe)


async def test_token_403_lockdown_stays_distinct():
    client = token_client()
    response = FakeResponse(403, headers={"X-Detail": "0x1237, rci-local only"})
    await client.async_start(TokenSession([response]))
    with pytest.raises(KeeneticRciBlockedError):
        await client.async_get_interfaces()


async def test_token_connection_error_hides_request_headers():
    client = token_client()
    session = AsyncMock()
    session.request.side_effect = aiohttp.ClientError(str(HEADER))
    await client.async_start(session)
    with pytest.raises(KeeneticApiError) as exc:
        await client.async_get_interfaces()
    assert TOKEN not in "".join(traceback.format_exception(exc.value))


@pytest.mark.parametrize("status", [204, 400, 401, 403])
async def test_mesh_token_dispatch_only_to_controller(status):
    client = token_client()
    probe = [FakeResponse(status)] if status in (401, 403) else []
    session = TokenSession([FakeResponse(status, text="refused"), *probe])
    await client.async_start(session)
    client._authenticate_to_node = AsyncMock()
    if status == 204:
        assert await client.async_start_node_firmware_update("192.0.2.5", node_cid="member")
    else:
        with pytest.raises(HomeAssistantError):
            await client.async_start_node_firmware_update("192.0.2.5", node_cid="member")
    client._authenticate_to_node.assert_not_awaited()
    assert len(session.calls) == 1 + len(probe)
    method, url, kwargs = session.calls[0]
    assert method == "POST"
    assert url == f"https://{TEST_HOST}:443/rci/parse"
    assert kwargs["headers"] == HEADER
    assert kwargs["allow_redirects"] is False


async def test_token_redaction_in_diagnostics_and_summaries():
    entry = SimpleNamespace(
        title="Router",
        version=1,
        domain="keenetic_router_pro",
        source="user",
        data={"access_token": TOKEN},
        options={},
        runtime_data=SimpleNamespace(
            client=token_client(),
            coordinator=SimpleNamespace(data={"headers": HEADER}),
        ),
    )
    assert TOKEN not in repr(entry.runtime_data.client)
    assert TOKEN not in json.dumps(await async_get_config_entry_diagnostics(None, entry))
    for key in ("access_token", "X-NDMA-TKN"):
        assert TOKEN not in _response_summary(f"{key}: {TOKEN}")


@pytest.mark.parametrize("operation", ["read", "parse", "timeout", "staging"])
async def test_errors_never_expose_echoed_token(operation):
    client = token_client()
    response = FakeResponse(
        json_data={"status": [{"status": "error", "message": f"error: {TOKEN}"}]}
    )
    session = TokenSession([response])
    await client.async_start(session)
    with pytest.raises((KeeneticApiError, HomeAssistantError)) as exc:
        if operation == "read":
            await client.async_get_system_info()
        elif operation == "parse":
            response.headers["Content-Type"] = "application/json"
            await client._rci_parse("system reboot")
        elif operation == "timeout":
            session.request = AsyncMock(side_effect=TimeoutError(TOKEN))
            await client.async_get_system_info()
        else:
            client.async_get_current_version_info = AsyncMock(
                return_value={"ndw": {"components": "base"}}
            )
            session.post = AsyncMock(side_effect=aiohttp.ClientError(str(HEADER)))
            await client.async_start_firmware_update()
    assert TOKEN not in "".join(traceback.format_exception(exc.value))


async def test_direct_node_auth_without_password_never_makes_a_request():
    client = token_client()
    session = TokenSession([])
    await client.async_start(session)
    assert await client._authenticate_to_node("192.0.2.5") is None
    assert session.calls == []


async def test_probe_client_cannot_send_empty_basic_credentials():
    client = KeeneticClient(TEST_HOST)
    session = TokenSession([])
    with pytest.raises(KeeneticAuthError):
        await client.async_start(session)
    assert not session.calls


@pytest.mark.parametrize("status", [307, 403])
async def test_controller_redirect_or_lockdown_does_not_blame_token(status):
    client = token_client()
    response = FakeResponse(status, headers={"X-Detail": "0x1237, rci-local only"})
    session = TokenSession([response])
    await client.async_start(session)
    with pytest.raises(HomeAssistantError) as exc:
        await client.async_start_node_firmware_update("192.0.2.5", node_cid="member")
    assert "authentication rejected" not in str(exc.value)
    assert len(session.calls) == 1


@pytest.mark.parametrize("status", [401, 403])
async def test_unbatched_refresh_stops_sending_rejected_token(status):
    client = token_client()
    client._rci_batch_supported = False
    session = TokenSession([FakeResponse(status) for _ in range(20)])
    await client.async_start(session)
    coordinator = KeeneticCoordinator(SimpleNamespace(), client)

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()
    assert len(session.calls) == 2  # the request and the confirming probe

    with pytest.raises(KeeneticAuthError) as exc:
        await client.async_get_interfaces()
    assert exc.value.status == status
    with pytest.raises(HomeAssistantError):
        await client.async_start_node_firmware_update("192.0.2.5", node_cid="member")
    assert len(session.calls) == 2


@pytest.mark.parametrize("read", ["async_get_update_progress", "async_get_mesh_nodes"])
async def test_firmware_reads_propagate_token_rejection(read):
    client = token_client()
    await client.async_start(TokenSession([FakeResponse(401), FakeResponse(401)]))
    with pytest.raises(KeeneticAuthError):
        await getattr(client, read)()


@pytest.mark.parametrize("status", [401, 403])
async def test_refused_command_with_working_token_is_not_a_rejection(status):
    """Invalid tokens get 403 from KeeneticOS 5.2.2, so a 403 alone proves nothing."""
    client = token_client()
    session = TokenSession(
        [FakeResponse(status), FakeResponse(json_data={"release": "5.2.2"}), FakeResponse(json_data={"ok": 1})]
    )
    await client.async_start(session)
    with pytest.raises(KeeneticApiError) as exc:
        await client.async_get_interfaces()
    assert not isinstance(exc.value, KeeneticAuthError)
    assert exc.value.status == status
    assert await client._rci_post("parse", "show system") == {"ok": 1}
    assert len(session.calls) == 3


async def test_unanswered_probe_does_not_reject_the_token():
    client = token_client()

    class Session(TokenSession):
        async def request(self, method, url, **kwargs):
            if url.endswith("/rci/show/version"):
                self.calls.append((method, url, kwargs))
                raise aiohttp.ClientError("router rebooting")
            return await super().request(method, url, **kwargs)

    session = Session([FakeResponse(403), FakeResponse(json_data={"ok": 1})])
    await client.async_start(session)
    with pytest.raises(KeeneticApiError) as exc:
        await client.async_get_interfaces()
    assert not isinstance(exc.value, KeeneticAuthError)
    assert await client._rci_post("parse", "show system") == {"ok": 1}
