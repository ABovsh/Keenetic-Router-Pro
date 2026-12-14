"""aiohttp response lifecycle regression tests."""

from __future__ import annotations

from conftest import TEST_HOST, TEST_PASSWORD, TEST_USERNAME

import asyncio
from collections import deque
from typing import Any
from urllib.parse import urlsplit
from unittest.mock import AsyncMock

import pytest

from custom_components.keenetic_router_pro.api import KeeneticApiError, KeeneticAuthError, KeeneticClient


class _Response:
    def __init__(self, payload: Any = None, *, status: int = 200, headers: dict[str, str] | None = None, text: str = "ok") -> None:
        self.payload = payload if payload is not None else {}
        self.status = status
        self.headers = headers or {"Content-Type": "application/json"}
        self._text = text
        self.closed = False
        self.read_called = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.closed = True
        return False

    async def json(self):
        return self.payload

    async def text(self) -> str:
        return self._text

    async def read(self) -> bytes:
        self.read_called = True
        return self._text.encode()


class _Session:
    def __init__(self, responses: list[_Response]) -> None:
        self.responses = deque(responses)
        self.seen: list[_Response] = []

    async def request(self, *_args, **_kwargs):
        return self._next()

    async def get(self, *_args, **_kwargs):
        return self._next()

    async def post(self, *_args, **_kwargs):
        return self._next()

    def _next(self) -> _Response:
        response = self.responses.popleft()
        self.seen.append(response)
        return response

    @property
    def open_responses(self) -> list[_Response]:
        return [response for response in self.seen if not response.closed]


async def _started_client(*responses: _Response) -> tuple[KeeneticClient, _Session]:
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)
    session = _Session([_Response({}), *responses])
    await client.async_start(session)  # auth response must be closed too
    assert session.open_responses == []
    return client, session


@pytest.mark.parametrize(
    ("method_name", "responses", "args"),
    [
        ("async_get_system_info", [_Response({"hostname": "router"})], ()),
        ("async_get_clients", [_Response({"host": [{"mac": "aa:bb:cc:00:00:01"}]})], ()),
        ("async_get_ping_check_status", [_Response({"pingcheck": []})], ()),
        ("async_start_firmware_update", [_Response({"ndw": {"components": "base"}}), _Response({}), _Response({}, status=204)], ()),
    ],
)
async def test_public_methods_release_transport_responses(
    method_name: str,
    responses: list[_Response],
    args: tuple[object, ...],
) -> None:
    client, session = await _started_client(*responses)

    await getattr(client, method_name)(*args)

    assert session.open_responses == []


async def test_401_retry_releases_original_and_retry_response() -> None:
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)
    session = _Session([
        _Response({}),  # initial auth
        _Response({}, status=401),
        _Response({}),  # retry auth
        _Response({"hostname": "router"}),
    ])
    await client.async_start(session)

    assert await client.async_get_system_info() == {"hostname": "router"}
    assert session.open_responses == []


async def test_401_retries_then_raises_auth_error() -> None:
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)
    session = _Session([
        _Response({}),  # initial auth
        _Response({}, status=401),
        _Response({}),  # retry auth
        _Response({}, status=401),
    ])
    await client.async_start(session)

    with pytest.raises(KeeneticAuthError):
        await client.async_get_system_info()

    assert session.open_responses == []


async def test_403_is_authorization_error_without_reauth_retry() -> None:
    from custom_components.keenetic_router_pro.api import KeeneticApiError

    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)
    session = _Session([_Response({}), _Response({}, status=403)])
    await client.async_start(session)

    with pytest.raises(KeeneticApiError) as excinfo:
        await client.async_get_system_info()

    assert not isinstance(excinfo.value, KeeneticAuthError)
    assert not session.responses


async def test_start_node_firmware_update_releases_node_responses() -> None:
    client = KeeneticClient(TEST_HOST, TEST_USERNAME, TEST_PASSWORD)
    session = _Session([
        _Response({}),  # initial auth
        _Response({"ndw": {"components": "base"}}),
        _Response({}, status=204),
        _Response({}, status=204),
    ])
    await client.async_start(session)
    client._authenticate_to_node = AsyncMock(return_value={"Cookie": "session=node"})

    assert await client.async_start_node_firmware_update("192.0.2.2", "Kitchen") is True
    assert session.open_responses == []


class _HeldResponse(_Response):
    def __init__(self, *, hold_on_entry=True, **kwargs):
        super().__init__(**kwargs)
        self.hold_on_entry = hold_on_entry
        self.entered = asyncio.Event()
        self.resume = asyncio.Event()
        self.drained = asyncio.Event()

    async def __aenter__(self):
        self.entered.set()
        if self.hold_on_entry:
            await self.resume.wait()
        return self

    async def read(self):
        await self.resume.wait()
        self.drained.set()
        return await super().read()

    async def text(self):
        await self.resume.wait()
        return await super().text()


class _ChallengeSession(_Session):
    """A scripted challenge session with a distinct cookie per handshake."""

    def __init__(self, **responses):
        super().__init__([])
        self.routes = {f"/rci/{name}": deque(queue) for name, queue in responses.items()}
        self.authentications = 0
        self.requests = []
        self.auth_responses = deque()

    async def request(self, method, url, *, headers=None, **kwargs):
        path = urlsplit(url).path
        if path == "/auth" and method == "GET":
            self.authentications += 1
            response = _Response(status=401, headers={
                "X-NDM-Challenge": "challenge",
                "X-NDM-Realm": "Keenetic",
                "Set-Cookie": f"session=gen-{self.authentications}; Path=/",
            })
        elif path == "/auth":
            response = self.auth_responses.popleft() if self.auth_responses else _Response()
        else:
            self.requests.append((method, path, dict(headers or {})))
            response = self.routes[path].popleft()
        self.seen.append(response)
        return response

    async def get(self, url, **kwargs):
        return await self.request("GET", url, **kwargs)

    async def post(self, url, **kwargs):
        return await self.request("POST", url, **kwargs)


async def _challenge_client(session):
    client = KeeneticClient(
        TEST_HOST, TEST_USERNAME, TEST_PASSWORD, use_challenge_auth=True,
    )
    await client.async_start(session)
    return client


@pytest.mark.parametrize("firmware", [False, True], ids=["rci", "firmware"])
async def test_delayed_401_reuses_session_already_renewed_by_another_request(firmware):
    late_401 = _HeldResponse(status=401)
    path = "components/commit" if firmware else "b"
    session = _ChallengeSession(
        a=[_Response(status=401), _Response({"request": "a"})],
        **{path: [late_401, _Response({"request": "b"}, status=204 if firmware else 200)]},
    )
    client = await _challenge_client(session)
    delayed = (
        client._post_firmware_command(path, {})
        if firmware else client._rci_get(path)
    )
    async with asyncio.timeout(2), asyncio.TaskGroup() as tasks:
        pending = tasks.create_task(delayed)
        await late_401.entered.wait()
        assert await client._rci_get("a") == {"request": "a"}
        late_401.resume.set()

    assert pending.result() == (None if firmware else {"request": "b"})
    assert session.open_responses == []
    assert session.authentications == 2  # startup plus exactly one renewal
    assert session.requests == [
        ("POST" if firmware else "GET", f"/rci/{path}", {"Cookie": "session=gen-1"}),
        ("GET", "/rci/a", {"Cookie": "session=gen-1"}),
        ("GET", "/rci/a", {"Cookie": "session=gen-2"}),
        ("POST" if firmware else "GET", f"/rci/{path}", {"Cookie": "session=gen-2"}),
    ]
    if not firmware:
        assert late_401.read_called


async def test_late_retry_401_keeps_newer_session_and_avoids_reauth_prompt():
    late_retry = _HeldResponse(status=401)
    session = _ChallengeSession(
        a=[_Response(status=401), late_retry],
        b=[_Response(status=401), _Response({"request": "b"})],
        c=[_Response({"request": "c"})],
    )
    client = await _challenge_client(session)

    async def rejected_request():
        with pytest.raises(KeeneticApiError) as rejected:
            await client._rci_get("a")
        assert not isinstance(rejected.value, KeeneticAuthError)

    async with asyncio.timeout(2), asyncio.TaskGroup() as tasks:
        tasks.create_task(rejected_request())
        await late_retry.entered.wait()
        assert await client._rci_get("b") == {"request": "b"}
        late_retry.resume.set()

    assert await client._rci_get("c") == {"request": "c"}
    assert session.requests[-1] == ("GET", "/rci/c", {"Cookie": "session=gen-3"})
    assert session.authentications == 3
    assert session.open_responses == []


async def test_old_requests_share_failed_renewal_and_other_router_is_independent():
    late_401 = _HeldResponse(status=401)
    denied = _HeldResponse(status=503)
    session = _ChallengeSession(
        a=[_Response(status=401)], b=[late_401, _Response()],
        recovery=[_Response({"recovered": True})],
    )
    other_session = _ChallengeSession(
        check=[_Response(status=401), _Response({"other": True})],
    )
    client = await _challenge_client(session)
    other = await _challenge_client(other_session)
    session.auth_responses.append(denied)

    async def rejected_request(path):
        with pytest.raises(KeeneticApiError, match="503") as rejected:
            await client._rci_get(path)
        assert not isinstance(rejected.value, KeeneticAuthError)

    async with asyncio.timeout(2), asyncio.TaskGroup() as tasks:
        tasks.create_task(rejected_request("b"))
        await late_401.entered.wait()
        first = tasks.create_task(rejected_request("a"))
        await denied.entered.wait()
        assert await other._rci_get("check") == {"other": True}
        denied.resume.set()
        await first
        late_401.resume.set()

    assert session.authentications == other_session.authentications == 2
    assert session.open_responses == other_session.open_responses == []
    assert await client._rci_get("recovery") == {"recovered": True}
    assert session.authentications == 3


async def test_cancelling_first_waiter_preserves_shared_renewal():
    expired = _HeldResponse(status=401, hold_on_entry=False)
    renewal = _HeldResponse(status=200, hold_on_entry=False)
    session = _ChallengeSession(
        a=[_Response(status=401)], b=[expired, _Response({"request": "b"})],
    )
    client = await _challenge_client(session)
    session.auth_responses.append(renewal)

    async with asyncio.timeout(2), asyncio.TaskGroup() as tasks:
        pending = tasks.create_task(client._rci_get("b"))
        await expired.entered.wait()
        first = tasks.create_task(client._rci_get("a"))
        await renewal.entered.wait()
        expired.resume.set()
        await expired.drained.wait()
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        renewal.resume.set()

    assert pending.result() == {"request": "b"}
    assert session.authentications == 2
    assert session.requests[-1] == ("GET", "/rci/b", {"Cookie": "session=gen-2"})
    assert session.open_responses == []
