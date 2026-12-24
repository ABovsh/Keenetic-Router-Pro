"""Authentication mixin for the Keenetic API client."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

import aiohttp
import asyncio
import hashlib
import logging

from ..const import DOMAIN
from ..utils import mask_identifier
from .constants import RCI_ROOT
from .errors import KeeneticApiError, KeeneticAuthError, KeeneticRciBlockedError
from .helpers import (
    _cookie_header_from_response,
    _is_rci_lockdown,
    _response_summary,
)

_LOGGER = logging.getLogger(f"custom_components.{DOMAIN}.api.auth")

_RCI_BLOCKED_MESSAGE = (
    "The router refuses RCI on this address and port (KeeneticOS 5.1.9+ "
    "closed access through 127.0.0.1:79); use the router web address instead"
)


@dataclass(slots=True)
class _AuthGeneration:
    """A session and its shared renewal outcome, retained by requests using it."""

    number: int = 0
    renewal: asyncio.Task[None] | None = None


def _consume_auth_exception(task: asyncio.Task[None]) -> None:
    """Collect an auth error even if every waiter has been cancelled."""
    if not task.cancelled():
        task.exception()


def _advertises_tokens(response: aiohttp.ClientResponse) -> bool:
    """KeeneticOS may send multiple WWW-Authenticate fields."""
    return response.status == 401 and any(
        "x-ndw4-interactive" in value.lower()
        for key, value in response.headers.items()
        if key.lower() == "www-authenticate"
    )


class _AuthMixin:

    async def async_supports_access_token(self, session: aiohttp.ClientSession) -> bool:
        """Probe once, reusing the challenge GET when password login already ran."""
        if self._token_supported is None:
            try:
                async with asyncio.timeout(self._request_timeout):
                    probe = await session.get(f"{self._base}/auth", allow_redirects=False)
                    async with probe as response:
                        if _is_rci_lockdown(response):
                            raise KeeneticRciBlockedError(_RCI_BLOCKED_MESSAGE)
                        if response.status >= 500:
                            raise KeeneticApiError("Authentication probe failed")
                        self._token_supported = _advertises_tokens(response)
            except (TimeoutError, aiohttp.ClientError) as err:
                raise KeeneticApiError("Authentication probe failed") from err
        return self._token_supported

    async def _async_authenticate(self) -> None:
        """Perform Basic auth against /rci/, like original ha_keenetic."""
        if self._session is None:
            raise KeeneticAuthError("ClientSession is not set")

        headers = self._basic_auth_headers()
        url = f"{self._base}{RCI_ROOT}/"

        _LOGGER.debug(
            "Authenticating to Keenetic router %s",
            mask_identifier(self._host),
        )

        # Only an explicit credential rejection (401/403) may raise
        # KeeneticAuthError — that is what HA turns into a reauth flow.
        # Timeouts, connection errors and 5xx mean the router is
        # unreachable/rebooting and must stay KeeneticApiError, otherwise
        # every router outage pops a spurious "re-enter password" repair.
        try:
            async with asyncio.timeout(self._request_timeout):
                resp = await self._session.get(url, headers=headers)
                async with resp:
                    if _is_rci_lockdown(resp):
                        raise KeeneticRciBlockedError(_RCI_BLOCKED_MESSAGE)
                    if resp.status in (401, 403):
                        text = await resp.text()
                        raise KeeneticAuthError(
                            f"Auth failed (status {resp.status}): "
                            f"{_response_summary(text)}"
                        )
                    if resp.status != 200:
                        text = await resp.text()
                        raise KeeneticApiError(
                            f"Auth endpoint returned status {resp.status}: "
                            f"{_response_summary(text)}"
                        )
        except asyncio.TimeoutError as err:
            raise KeeneticApiError("Auth connection timed out") from err
        except aiohttp.ClientError as err:
            raise KeeneticApiError(f"Auth connection failed: {type(err).__name__}") from err

        self._auth_header = headers
        self._authenticated = True
        _LOGGER.debug(
            "Authenticated to Keenetic router at %s:%s",
            mask_identifier(self._host),
            self._port,
        )

    async def _async_authenticate_challenge(self) -> None:
        """Perform NDW2 challenge-response auth used by newer Keenetic models (e.g. Hero).

        Handshake:
          1. GET /auth  → 401 with X-NDM-Challenge + X-NDM-Realm headers + Set-Cookie
          2. Compute:
               ha1      = md5(username:realm:password)
               response = sha256(challenge + ha1)
          3. POST /auth  with JSON {login, password: response}  and the session cookie
          4. 200 → authenticated; subsequent requests use only the session cookie.
        """
        if self._session is None:
            raise KeeneticAuthError("ClientSession is not set")

        auth_url = f"{self._base}/auth"

        # --- Step 1: GET /auth to obtain challenge & session cookie ---
        _LOGGER.debug(
            "NDW2 challenge auth: GET /auth on %s",
            mask_identifier(self._host),
        )
        try:
            async with asyncio.timeout(self._request_timeout):
                get_resp = await self._session.get(auth_url, allow_redirects=False)
        except asyncio.TimeoutError as err:
            raise KeeneticApiError("Challenge GET timed out") from err
        except aiohttp.ClientError as err:
            raise KeeneticApiError(f"Challenge GET failed: {type(err).__name__}") from err

        # Same contract as the POST leg below: a router that sends headers and
        # then stalls on the body must surface as a retryable connection
        # error, not a raw asyncio.TimeoutError that escapes setup's error
        # handling. KeeneticAuthError/KeeneticApiError are neither
        # TimeoutError nor ClientError, so they propagate unchanged.
        try:
            async with asyncio.timeout(self._request_timeout), get_resp:
                _LOGGER.debug(
                    "NDW2 challenge GET response: status=%s has_challenge=%s has_cookie=%s",
                    get_resp.status,
                    bool(get_resp.headers.get("X-NDM-Challenge")),
                    bool(get_resp.headers.get("Set-Cookie")),
                )

                self._token_supported = _advertises_tokens(get_resp)
                if _is_rci_lockdown(get_resp):
                    raise KeeneticRciBlockedError(_RCI_BLOCKED_MESSAGE)
                if get_resp.status == 403:
                    # This GET carries no credentials, so a refusal cannot be
                    # a wrong password — the host simply has no /auth
                    # endpoint. Auth-class so the caller falls back to Basic.
                    raise KeeneticAuthError(
                        "Router refused the challenge-auth endpoint (403); "
                        "it does not support Challenge Auth"
                    )
                if get_resp.status not in (200, 401):
                    # 5xx / odd statuses here mean a sick or rebooting router,
                    # not bad credentials — keep it a connectivity error.
                    text = await get_resp.text()
                    raise KeeneticApiError(
                        f"Unexpected status during challenge GET ({get_resp.status}): "
                        f"{_response_summary(text)}",
                        status=get_resp.status,
                    )

                challenge = get_resp.headers.get("X-NDM-Challenge")
                realm = get_resp.headers.get("X-NDM-Realm", "")

                if not challenge:
                    raise KeeneticAuthError(
                        "Router did not return X-NDM-Challenge header. "
                        "This model may not support Challenge Auth — "
                        "try disabling 'Challenge Auth' and use Basic Auth instead."
                    )

                _LOGGER.debug("NDW2 challenge received for realm=%s", realm)

                # Extract session cookie manually — HA's shared CookieJar(unsafe=False)
                # silently ignores cookies from bare IP addresses.
                session_cookie = _cookie_header_from_response(get_resp)
        except asyncio.TimeoutError as err:
            raise KeeneticApiError("Challenge GET response read timed out") from err
        except aiohttp.ClientError as err:
            raise KeeneticApiError(
                f"Challenge GET response read failed: {type(err).__name__}"
            ) from err

        # --- Step 2: Compute NDW2 hashes ---
        # ha1      = md5(username:realm:password)   [hex digest]
        # response = sha256(challenge + ha1)         [hex digest]
        ha1 = hashlib.md5(
            f"{self._username}:{realm}:{self._password}".encode(),
            usedforsecurity=False,
        ).hexdigest()
        response_hash = hashlib.sha256((challenge + ha1).encode()).hexdigest()

        # --- Step 3: POST /auth with credentials + explicit Cookie header ---
        payload = {"login": self._username, "password": response_hash}
        post_headers: Dict[str, str] = {}
        if session_cookie:
            post_headers["Cookie"] = session_cookie

        _LOGGER.debug(
            "NDW2 challenge: POST /auth on %s payload_login_set=%s",
            mask_identifier(self._host),
            bool(self._username),
        )

        try:
            async with asyncio.timeout(self._request_timeout):
                post_resp = await self._session.post(
                    auth_url,
                    json=payload,
                    headers=post_headers,
                    allow_redirects=False,
                )
        except asyncio.TimeoutError as err:
            raise KeeneticApiError("Challenge POST timed out") from err
        except aiohttp.ClientError as err:
            raise KeeneticApiError(f"Challenge POST failed: {type(err).__name__}") from err

        # A router that accepts the request but stalls before returning the
        # body must surface as a retryable connection error, not a raw
        # asyncio.TimeoutError that escapes setup's error handling. The
        # KeeneticAuthError/KeeneticApiError raised below are not
        # TimeoutError/ClientError, so they propagate unchanged.
        try:
            async with asyncio.timeout(self._request_timeout), post_resp:
                if 300 <= post_resp.status < 400:
                    _LOGGER.debug(
                        "NDW2 challenge POST response: status=%s", post_resp.status
                    )
                    raise KeeneticApiError(
                        f"Challenge auth failed (status={post_resp.status})"
                    )
                post_text = await post_resp.text()
                _LOGGER.debug(
                    "NDW2 challenge POST response: status=%s body_length=%s",
                    post_resp.status,
                    len(post_text),
                )

                if post_resp.status in (401, 403):
                    raise KeeneticAuthError(
                        "Challenge auth rejected. Check the username, password and "
                        "challenge-auth setting."
                    )
                if post_resp.status not in (200, 204):
                    # Non-auth failure: router-side problem, not rejected creds.
                    raise KeeneticApiError(
                        "Challenge auth failed "
                        f"(status={post_resp.status}, body={_response_summary(post_text)!r})"
                    )
                session_cookie = _cookie_header_from_response(post_resp) or session_cookie
        except asyncio.TimeoutError as err:
            raise KeeneticApiError("Challenge auth response read timed out") from err
        except aiohttp.ClientError as err:
            raise KeeneticApiError(
                f"Challenge auth response read failed: {type(err).__name__}"
            ) from err

        if not session_cookie:
            # A 200/204 with no session cookie would mark us "authenticated"
            # with an empty auth header — every RCI call then 401s and loops
            # back here. Surface it as a connectivity-class failure instead.
            raise KeeneticApiError(
                "Challenge auth succeeded but the router returned no session cookie"
            )

        # Store cookie in _auth_header so every subsequent RCI request includes it.
        self._auth_header = {"Cookie": session_cookie}
        self._authenticated = True

        _LOGGER.debug(
            "Authenticated to Keenetic router at %s:%s (NDW2 challenge OK)",
            mask_identifier(self._host),
            self._port,
        )

    async def _ensure_auth(self, rejected: _AuthGeneration | None = None) -> None:
        """Authenticate or share the renewal for a rejected session."""
        if rejected is None and self._authenticated:
            return
        if self._access_token is not None:
            # Replacing credentials creates a new client. This one cannot renew a token.
            if self._token_rejection_status is not None:
                raise KeeneticAuthError("Access token rejected", status=self._token_rejection_status)
            self._auth_header = {"X-NDMA-TKN": self._access_token}
            self._authenticated = True
            return
        if self._username is None or self._password is None:
            raise KeeneticAuthError("Missing credentials")
        async with self._auth_lock:
            if rejected is self._auth_generation:
                self._authenticated = False
                if rejected.renewal is None:
                    rejected.renewal = self._start_auth_task()
                task = rejected.renewal
            elif self._authenticated:
                return
            else:
                task = self._start_auth_task()
        await asyncio.shield(task)

    async def _check_token_response(self, response: aiohttp.ClientResponse) -> None:
        """A token cannot be renewed with a password or a session cookie."""
        if _is_rci_lockdown(response):
            raise KeeneticRciBlockedError(_RCI_BLOCKED_MESSAGE, status=403)
        if response.status in (401, 403):
            # KeeneticOS answers an invalid token with 403, the same status as a
            # refused command, so one cheap read decides which this was.
            valid = await self._token_probe()
            if valid is None:
                raise KeeneticApiError("Router did not confirm the token", status=response.status)
            if valid:
                raise KeeneticApiError("Router refused this request", status=response.status)
            self._authenticated = False
            self._token_rejection_status = response.status
            raise KeeneticAuthError("Access token rejected", status=response.status)
        if 300 <= response.status < 400:
            raise KeeneticApiError("Refused a redirect with an access token", status=response.status)

    async def _token_probe(self) -> bool | None:
        """True if the token reads ``show version``, False if refused, None if unknown."""
        try:
            async with asyncio.timeout(self._request_timeout):
                probe = await self._session.request(
                    "GET",
                    f"{self._base}/rci/show/version",
                    headers={"X-NDMA-TKN": self._access_token},
                    allow_redirects=False,
                )
                async with probe:
                    await probe.read()
        except (aiohttp.ClientError, TimeoutError):
            return None
        if probe.status == 200:
            return True
        if probe.status in (401, 403) and not _is_rci_lockdown(probe):
            return False
        return None

    def _start_auth_task(self) -> asyncio.Task[None]:
        """Join or start the handshake under the auth lock."""
        task = self._auth_task
        if task is None or task.done():
            task = asyncio.create_task(self._authenticate_and_advance())
            task.add_done_callback(_consume_auth_exception)
            self._auth_task = task
        return task

    async def _invalidate_auth(self, generation: _AuthGeneration) -> bool:
        """Invalidate a rejected session only while it is still current."""
        async with self._auth_lock:
            if generation is not self._auth_generation:
                return False
            self._authenticated = False
            return True

    async def _authenticate_and_advance(self) -> None:
        try:
            await self._async_authenticate_configured()
        except KeeneticAuthError as rejection:
            # KeeneticOS 5.2 can reject Basic on the router's own web port
            # while a KeenDNS RCI alias still needs it. Try the other
            # scheme once before treating this as a credential rejection.
            self._use_challenge_auth = not self._use_challenge_auth
            try:
                await self._async_authenticate_configured()
            except (KeeneticApiError, asyncio.CancelledError) as err:
                self._use_challenge_auth = not self._use_challenge_auth
                if not self._use_challenge_auth and getattr(err, "status", None) in (404, 405):
                    # Older firmware has no challenge page to ask, so its
                    # answer to Basic stands: the password is wrong.
                    raise rejection from None
                raise
        self._auth_generation = _AuthGeneration(self._auth_generation.number + 1)

    async def _async_authenticate_configured(self) -> None:
        """Authenticate using the scheme currently selected for this session."""
        if self._use_challenge_auth:
            await self._async_authenticate_challenge()
        else:
            await self._async_authenticate()
