"""Transport primitives for the Keenetic API client."""

from __future__ import annotations

from typing import Any, Optional, Dict

import aiohttp
import asyncio
import base64
import logging

from ..const import CAPABILITY_BOOT_GRACE_S, DEFAULT_REQUEST_TIMEOUT, DOMAIN
from ..utils import mask_identifier
from .auth import _AuthGeneration
from .constants import RCI_ROOT, _RCI_PARSE_ERROR_RE
from .errors import (
    KeeneticApiError,
    KeeneticAuthError,
    KeeneticConnectionError,
    KeeneticRciBlockedError,
)
from .helpers import (
    _extract_command_messages,
    _inline_error,
    _is_endpoint_missing,
    _is_rci_lockdown,
    _payload_summary,
    _response_summary,
)
from .target import normalize_connection_target

_LOGGER = logging.getLogger(f"custom_components.{DOMAIN}.api.transport")


# Idempotent reads that several consumers of one refresh may issue.
_SHARED_TICK_READS = frozenset({"ip/hotspot/host"})
# "Not found" answers to read as a gap before a path that worked counts as gone.
_PATH_MISSES = 3
# Unanswered requests of one refresh, none answered, after which it stops asking.
_TICK_LOSSES = 2


def _is_read(method: str, json: Any) -> bool:
    """A composite POST and a ``show`` command read; other commands change."""
    return method == "GET" or isinstance(json, dict) or str(json).startswith("show ")


class _Transport:

    def __init__(
        self,
        host: str,
        username: str | None = None,
        password: str | None = None,
        port: int = 100,
        ssl: bool = False,
        request_timeout: int = DEFAULT_REQUEST_TIMEOUT,
        use_challenge_auth: bool = False,
        *,
        access_token: str | None = None,
    ) -> None:
        target = normalize_connection_target(host, port, ssl)

        if access_token is not None:
            if not ssl or not target.ssl:
                raise KeeneticApiError("Access tokens require HTTPS")
            if not access_token or not access_token.isprintable() or access_token.strip() != access_token:
                raise KeeneticAuthError("Invalid access token")
            if username is not None or password is not None:
                raise KeeneticApiError("Choose a single authentication method")

        self._access_token = access_token
        self._token_rejection_status: int | None = None
        self._token_supported: bool | None = None
        self._host = target.host
        self._username = username
        self._password = password
        self._port = target.port
        self._ssl = target.ssl
        self._request_timeout = request_timeout
        self._use_challenge_auth = use_challenge_auth

        self._base = target.base_url

        self._session: Optional[aiohttp.ClientSession] = None
        self._auth_header: Optional[Dict[str, str]] = None
        self._authenticated: bool = False
        self._auth_generation = _AuthGeneration()
        self._auth_task: asyncio.Task[None] | None = None
        self._node_auth_headers: dict[tuple[str, int], Dict[str, str]] = {}

        # NOTE: __repr__ is overridden below so that any accidental log of
        # repr(client) / f"{client}" never exposes credentials.

        # Capability caches. None -> unknown, False -> endpoint not on this
        # device/firmware (skip future calls to avoid router-side log spam),
        # True -> endpoint works. Pattern mirrors `_mws_member_supported`.
        self._mws_member_supported: bool | None = None
        # Session fact, not a capability latch (a router reboot must not clear
        # it): the controller has listed its mesh members by CID before.
        self._mws_members_seen: bool = False
        self._crypto_map_supported: bool | None = None
        self._ping_check_supported: bool | None = None
        # Paths that have answered (a session fact: a reboot must not clear
        # it), and their consecutive "not found" answers since.
        self._paths_seen: set[str] = set()
        self._path_misses: dict[str, int] = {}
        # Empty answers in a row from a device table that had registered rows.
        self._host_rows_registered = False
        self._empty_host_tables = 0
        self._ndns_supported: bool | None = None
        # Hotspot host RCI subpaths that have responded "not found" — skip
        # them on subsequent polls so we stop spamming the router log.
        self._hotspot_subpath_skip: set[str] = set()
        # Read result survives capability reset during the same refresh tick.
        self._hotspot_read_unsupported: bool = False
        # Latched per-interface stat fetch mode. None -> probe both, True ->
        # GET path works (skip the parse-mode attempt on every call),
        # False -> parse-mode needed.
        self._iface_stat_get_only: bool | None = None
        # RCI tree-batching capability. None -> never tried, True -> batch
        # POST succeeded, False -> batch POST failed once and we've latched
        # back to per-call mode for the rest of the session.
        self._rci_batch_supported: bool | None = None
        # Firmware version identity (release/title) last observed by
        # ``async_get_current_version_info``. Used to detect firmware
        # updates and re-probe capability caches below.
        self._last_seen_fw_version: str | None = None
        # Router uptime from the last ``show/system``; a drop means a reboot.
        self._last_seen_uptime: int | None = None
        # Tick-scoped cache populated by ``prefetch_tick`` at the top of a
        # coordinator refresh. ``_rci_get`` walks this tree (segment by
        # segment) before issuing an HTTP request, so many params-less GETs
        # collapse into a single composite POST. Cleared at end of tick.
        self._tick_cache: Dict[str, Any] | None = None
        # In-flight reads shared by concurrent consumers within one refresh;
        # None outside a refresh so commands and flows always read afresh.
        self._tick_reads: Dict[str, asyncio.Task] | None = None
        # Requests without a reply in this refresh; None outside a refresh and
        # from its first reply on.
        self._tick_losses: int | None = None
        # Serialise authentication refreshes so concurrent RCI calls do not
        # race on `_auth_header` / `_authenticated`.
        self._auth_lock: asyncio.Lock = asyncio.Lock()

    def reset_capability_caches(self) -> None:
        """Reset all latched endpoint-capability caches to their defaults.

        Does NOT touch auth state, the tick cache, or
        ``_last_seen_fw_version`` — only the "does this endpoint exist on
        this firmware" latches, so that a firmware update which adds or
        repairs an endpoint gets re-probed instead of staying latched off
        for the rest of the HA session.
        """
        self._mws_member_supported = None
        self._crypto_map_supported = None
        self._ping_check_supported = None
        self._path_misses = {}
        self._ndns_supported = None
        self._hotspot_subpath_skip = set()
        self._iface_stat_get_only = None
        self._rci_batch_supported = None

    def _path_answered(self, path: str) -> None:
        self._paths_seen.add(path)
        self._path_misses.pop(path, None)

    def _path_absent(self, path: str, err: BaseException) -> bool:
        """Whether ``err`` says that this router has no such path.

        A path that has worked may be gone for a moment, as while the router
        starts its services; only a lasting absence counts.
        """
        if not _is_endpoint_missing(err):
            return False
        misses = self._path_misses[path] = self._path_misses.get(path, 0) + 1
        return path not in self._paths_seen or misses > _PATH_MISSES

    def _core_path_absent(self, path: str, err: BaseException) -> bool:
        """The same for a part of the system that nobody can remove.

        Once it has answered it exists, and right after a boot it may only be
        late.
        """
        return _is_endpoint_missing(err) and path not in self._paths_seen and not self._booting

    @property
    def _booting(self) -> bool:
        """Right after a boot a missing answer may only be a late one."""
        return self._last_seen_uptime is not None and self._last_seen_uptime < CAPABILITY_BOOT_GRACE_S

    @property
    def host(self) -> str:
        return self._host

    @property
    def ssl(self) -> bool:
        return self._ssl

    def __repr__(self) -> str:
        """Redacted repr — never expose credentials in logs or tracebacks."""
        return (
            f"KeeneticClient(host='<redacted>', port={self._port}, "
            f"ssl={self._ssl}, username='<redacted>', password='<redacted>', "
            f"challenge_auth={self._use_challenge_auth})"
        )

    __str__ = __repr__

    def _basic_auth_headers(self) -> Dict[str, str]:
        """Return Basic auth headers without exposing credentials to logs."""
        auth_string = base64.b64encode(
            f"{self._username}:{self._password}".encode()
        ).decode()
        return {"Authorization": f"Basic {auth_string}"}

    async def async_start(self, session: aiohttp.ClientSession) -> None:
        """Attach an aiohttp session and authenticate."""
        self._session = session
        self._authenticated = False
        # Via _ensure_auth so setup and the config flow get the same
        # Basic <-> challenge fallback the RCI call path has.
        await self._ensure_auth()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Dict[str, Any] | None = None,
        json: Any | None = None,
        allow_text: bool = False,
    ) -> Any:
        """Perform a raw HTTP request to Keenetic."""
        if self._session is None:
            raise KeeneticApiError("ClientSession is not set")
        if (self._tick_losses or 0) >= _TICK_LOSSES and _is_read(method, json):
            # Waiting out every timeout would keep old values up for minutes.
            raise KeeneticConnectionError(f"No reply from the router; {path} was not asked for")

        await self._ensure_auth()

        url = f"{self._base}{path}"
        headers: Dict[str, str] = dict(self._auth_header or {})
        generation = self._auth_generation

        _LOGGER.debug(
            "Keenetic request: %s %s on %s params=%s json=%s",
            method,
            path,
            mask_identifier(self._host),
            params,
            _payload_summary(json),
        )

        try:
            async with asyncio.timeout(self._request_timeout):
                resp = await self._session.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    headers=headers,
                    allow_redirects=self._access_token is None,
                )
                self._tick_losses = None
                async with resp:
                    if self._access_token is not None:
                        await self._check_token_response(resp)
                    needs_retry = resp.status == 401
                    if needs_retry:
                        # Auth cookies can expire. Retry once after a fresh
                        # handshake before surfacing a real auth failure to
                        # HA. The response is drained/released here; the
                        # re-auth call and retry request get their own
                        # fresh timeout window below so a slow first
                        # attempt can't starve a recoverable retry.
                        await resp.read()
                    else:
                        return await self._handle_response(
                            resp, path, allow_text=allow_text
                        )

            # Falls through only when the first attempt returned 401.
            async with asyncio.timeout(self._request_timeout):
                await self._ensure_auth(generation)
                retry_headers: Dict[str, str] = dict(self._auth_header or {})
                retry_generation = self._auth_generation
                resp = await self._session.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    headers=retry_headers,
                )
                async with resp:
                    return await self._handle_response(
                        resp, path, allow_text=allow_text, generation=retry_generation
                    )
        except asyncio.TimeoutError:
            if self._tick_losses is not None:
                self._tick_losses += 1
            raise KeeneticConnectionError(f"Timeout for {path}") from None
        except aiohttp.ClientError as err:
            # aiohttp errors can include request_info with the full headers.
            kind = KeeneticConnectionError if isinstance(err, aiohttp.ClientConnectionError) else KeeneticApiError
            raise kind(f"Connection error: {type(err).__name__}") from None

    def _redact_token(self, text: str) -> str:
        """A router or proxy may echo a credential in an unlabelled error."""
        if self._access_token is None:
            return text
        return text.replace(self._access_token, "<redacted>")

    async def _handle_response(
        self,
        resp: aiohttp.ClientResponse,
        path: str,
        *,
        allow_text: bool = False,
        generation: _AuthGeneration | None = None,
    ) -> Any:
        """Normalize an aiohttp response into JSON/text or a domain error."""
        if resp.status == 401:
            text = await resp.text()
            if not await self._invalidate_auth(generation or self._auth_generation):
                raise KeeneticApiError(f"Superseded session rejected for {path}", status=401)
            raise KeeneticAuthError(
                f"Authentication rejected for {path}: {_response_summary(text)}",
                status=401,
            )

        if _is_rci_lockdown(resp):
            raise KeeneticRciBlockedError("The router closed this RCI address", status=403)

        if resp.status >= 400:
            text = self._redact_token(await resp.text())
            if resp.status == 502:
                raise KeeneticApiError(
                    "HTTP error 502 for "
                    f"{path}: KeenDNS protected web app was reached, but its "
                    "internal published application/upstream is unavailable or "
                    f"misconfigured: {_response_summary(text)}",
                    status=resp.status,
                )
            raise KeeneticApiError(
                f"HTTP error {resp.status} for {path}: {_response_summary(text)}",
                status=resp.status,
            )

        if allow_text:
            ctype = resp.headers.get("Content-Type", "")
            if "application/json" in ctype:
                return await resp.json()
            return await resp.text()

        return await resp.json()

    async def _rci_get(
        self,
        subpath: str,
        *,
        params: Dict[str, Any] | None = None,
    ) -> Any:
        """GET /rci/<subpath>, served from the tick cache when possible.

        An error the router puts inside a successful reply is raised: read as
        data it would look like an empty network, route table or tunnel list.
        """
        data = await self._rci_read(subpath, params)
        if (message := _inline_error(data)) is not None:
            raise KeeneticApiError(f"RCI error for {subpath}: {_response_summary(self._redact_token(message))}")
        return data

    async def _rci_read(self, subpath: str, params: Dict[str, Any] | None) -> Any:
        """Read one leaf from the tick cache, a shared read or the router."""
        if params is None and self._tick_cache is not None:
            cached = self._lookup_tick_cache(subpath)
            if cached is not None:
                return cached
        path = f"{RCI_ROOT}/{subpath.lstrip('/')}"
        if params is None and self._tick_reads is not None and subpath in _SHARED_TICK_READS:
            task = self._tick_reads.get(subpath)
            if task is None:
                task = asyncio.ensure_future(self._request("GET", path))
                self._tick_reads[subpath] = task
            # Shield: one consumer being cancelled must not cancel the read
            # another consumer of the same refresh is still awaiting.
            return await asyncio.shield(task)
        return await self._request("GET", path, params=params)

    def _lookup_tick_cache(self, subpath: str) -> Any | None:
        """Walk the prefetched batch tree by subpath segments."""
        node: Any = self._tick_cache
        for seg in subpath.strip("/").split("/"):
            if not isinstance(node, dict) or seg not in node:
                return None
            node = node[seg]
        return node

    async def prefetch_tick(self, tree: Dict[str, Any]) -> bool:
        """Prefetch ``tree`` into the tick cache via one composite POST.

        Returns True if the cache was populated, False on any failure
        (callers then proceed with per-call ``_rci_get`` as before).
        """
        result = await self._rci_batch(tree)
        if result is None:
            self._tick_cache = None
            return False
        self._tick_cache = result
        return True

    def begin_tick(self) -> None:
        """Start a refresh: no prefetched tree yet, reads shared from here."""
        self._tick_cache = None
        self._tick_reads = {}
        self._tick_losses = 0

    def clear_tick_cache(self) -> None:
        """Drop the prefetched tree and shared reads at the end of a refresh."""
        self._tick_cache = None
        self._tick_losses = None
        self._clear_tick_reads()

    def _clear_tick_reads(self) -> None:
        reads, self._tick_reads = self._tick_reads, None
        for task in (reads or {}).values():
            if task.done() and not task.cancelled():
                task.exception()  # retrieved: a failure was already raised to its consumers
            else:
                task.cancel()

    async def _rci_post(
        self,
        subpath: str,
        json: Any,
        *,
        allow_text: bool = False,
    ) -> Any:
        """POST /rci/<subpath>."""
        path = f"{RCI_ROOT}/{subpath.lstrip('/')}"
        return await self._request("POST", path, json=json, allow_text=allow_text)

    async def _rci_parse(self, command: str) -> Any:
        """Execute a CLI-like command via /rci/parse."""
        # The parse endpoint expects a JSON string containing the command.
        result = await self._rci_post("parse", command, allow_text=True)
        normalized_command = str(command).strip().lower()
        if not normalized_command.startswith(("show ", "ip ping ")):
            if isinstance(result, dict) and (
                result.get("status") in ("ok", "started", "accepted", "success", True)
                or result.get("result") in ("ok", "started", "accepted", "success", True)
            ):
                return result
            error_marker = next(
                (
                    message
                    for message in _extract_command_messages(result)
                    if _RCI_PARSE_ERROR_RE.search(message)
                ),
                None,
            )
            if error_marker:
                raise KeeneticApiError(self._redact_token(error_marker))
        return result

    async def _async_save_configuration(self, change: str) -> None:
        """Persist the running config so a change survives a router reboot.

        Best effort: the change itself already took effect, so a failed save
        is logged rather than reported as a failed command.
        """
        try:
            await self._rci_parse("system configuration save")
        except asyncio.CancelledError:
            raise
        except (KeeneticApiError, aiohttp.ClientError, asyncio.TimeoutError) as err:
            _LOGGER.warning(
                "%s applied, but saving the router configuration failed: %s — "
                "the change will be lost on the next reboot",
                change,
                err,
            )

    async def _rci_batch(self, tree: Dict[str, Any]) -> Dict[str, Any] | None:
        """Send a composite RCI tree request in a single HTTP round-trip.

        Keenetic's RCI accepts a JSON tree at ``POST /rci/`` where each
        top-level key corresponds to a subtree command (e.g. ``{"show":
        {"system": {}, "interface": {}}}``) and the response mirrors the
        structure. One POST can replace up to a dozen individual GETs.

        This helper is **deliberately conservative**:

        * It returns ``None`` on any failure, so callers can transparently
          fall back to per-call ``_rci_get`` mode. Only a rejected sign-in is
          raised: every fallback read would repeat it and use up the router's
          login attempts.
        * The first failure latches ``_rci_batch_supported = False`` for
          the rest of the session, so a router that doesn't support the
          composite endpoint isn't probed every coordinator tick.
        * A successful response latches ``_rci_batch_supported = True``.

        Wiring it into the coordinator is opt-in; the helper exists so
        a future release can flip the switch after empirical
        per-firmware verification.
        """
        if not tree or not isinstance(tree, dict):
            return None
        if self._rci_batch_supported is False:
            return None
        # The tree endpoint is ``/rci/``: KeeneticOS answers ``POST /rci``
        # with 405, and behind a KeenDNS proxy with ``auth`` each 405 also
        # logs a Lockout "invalid address '127.0.0.1'" record.
        path = f"{RCI_ROOT}/"
        try:
            result = await self._request("POST", path, json=tree)
        except asyncio.CancelledError:
            raise
        except KeeneticApiError as err:
            # A token rejection is final. A password session may still
            # work on individual endpoints after a batch-only 401.
            if isinstance(err, KeeneticAuthError) and (
                self._access_token is not None or err.status is None
            ):
                raise
            _LOGGER.debug(
                "RCI batch POST failed: %s", err
            )
            if _is_endpoint_missing(err) or getattr(err, "status", None) == 405:
                self._rci_batch_supported = False
            return None
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            _LOGGER.debug("RCI batch transport failed; will retry next tick: %s", err)
            return None
        if not isinstance(result, dict):
            self._rci_batch_supported = False
            return None
        self._rci_batch_supported = True
        return result
