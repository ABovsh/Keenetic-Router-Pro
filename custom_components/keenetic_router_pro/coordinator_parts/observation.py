"""Entry-scoped monitoring of critical router reads."""

from __future__ import annotations

from asyncio import TimerHandle, get_running_loop
from collections.abc import Callable
from typing import Any

from aiohttp import ClientConnectionError

from ..api import KeeneticApiError, KeeneticAuthError, KeeneticConnectionError
from ..const import ROUTER_OBSERVATION_CURRENT, ROUTER_OBSERVATION_DELAYED, ROUTER_OBSERVATION_UNREACHABLE
from .fetching import BACKOFF_INTERVAL_SECONDS, CRITICAL_FETCH_GRACE_TICKS

_SYSTEM_FIELDS = {
    "hostname", "uptime", "version", "model", "hw_id", "cpuload", "cpu_load",
    "cpu", "cpu-utilization", "memory", "mem", "memtotal", "memfree",
}
_INTERFACE_FIELDS = {"id", "interface-name", "type", "state", "link"}


def _lost_transport(error: Any) -> bool:
    """Recognize missing transport evidence without inspecting error text."""
    if isinstance(error, KeeneticConnectionError):
        return True
    if isinstance(error, KeeneticApiError):
        if error.status is not None:
            return False
        error = error.__cause__
    return isinstance(error, (TimeoutError, ClientConnectionError))


def _valid_interfaces(value: Any) -> bool:
    if isinstance(value, dict):
        value = value.values()
    elif not isinstance(value, list):
        return False
    return any(isinstance(row, dict) and _INTERFACE_FIELDS.intersection(row) for row in value)


class RouterObservation:
    """Publish entry-local observation changes independently of snapshot delivery."""

    def __init__(self, request_timeout: int) -> None:
        # Allow the longest poll interval plus time for batch fallback and
        # authentication/retry windows before calling a refresh stalled.
        self._expiry_delay = max(BACKOFF_INTERVAL_SECONDS) + 6 * request_timeout
        self._last_fresh: float | None = None
        self._expiry: TimerHandle | None = None
        self._listeners: set[Callable[[], None]] = set()
        self.state: str | None = None
        self.reason: str | None = None

    def observe(self, system: Any, interfaces: Any, failure_streak: int) -> None:
        """Update from critical reads before optional work or grace can mask them."""
        if isinstance(system, KeeneticAuthError) or isinstance(interfaces, KeeneticAuthError):
            self._cancel_expiry()
            self._set_state(None, "credentials_rejected")
        elif (
            isinstance(system, dict) and _SYSTEM_FIELDS.intersection(system)
            and _valid_interfaces(interfaces)
        ):
            self._last_fresh = get_running_loop().time()
            self._set_state(ROUTER_OBSERVATION_CURRENT, None)
            self._schedule_expiry()
        elif _lost_transport(system) and _lost_transport(interfaces):
            if failure_streak >= CRITICAL_FETCH_GRACE_TICKS:
                self._set_state(ROUTER_OBSERVATION_UNREACHABLE, "transport_loss")
            else:
                self._set_state(ROUTER_OBSERVATION_DELAYED, "transport_loss")
        else:
            reason = "invalid_response"
            if _lost_transport(system) or _lost_transport(interfaces):
                reason = "incomplete_read"
            self._set_state(ROUTER_OBSERVATION_DELAYED, reason)

    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Watch enum changes and keep the local deadline armed while observed."""
        self._listeners.add(listener)
        if self.state == ROUTER_OBSERVATION_CURRENT and self._expiry is None:
            self._schedule_expiry()

        def remove() -> None:
            self._listeners.discard(listener)
            if not self._listeners:
                self._cancel_expiry()

        return remove

    def _set_state(self, state: str | None, reason: str | None) -> None:
        self.reason = reason
        if state == self.state:
            return
        self.state = state
        for listener in tuple(self._listeners):
            listener()

    def _cancel_expiry(self) -> None:
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None

    def _schedule_expiry(self) -> None:
        self._cancel_expiry()
        if self._last_fresh is None or not self._listeners:
            return

        def expire() -> None:
            if self._expiry is not handle:
                return
            self._expiry = None
            # A stalled refresh establishes stale evidence, but only a
            # completed set of transport failures can establish unreachable.
            if self.state == ROUTER_OBSERVATION_CURRENT:
                self._set_state(ROUTER_OBSERVATION_DELAYED, "refresh_expired")

        handle = get_running_loop().call_at(self._last_fresh + self._expiry_delay, expire)
        self._expiry = handle
