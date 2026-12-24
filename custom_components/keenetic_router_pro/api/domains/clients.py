"""Clients domain methods for KeeneticClient."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List

import aiohttp

from ...const import DOMAIN, FIELD_CONNECTED, RCI_HOTSPOT_HOST_PATHS
from ...utils import coerce_bool, is_client_online, normalize_mac
from ..errors import KeeneticApiError
from ..helpers import (
    _dict_items,
    _is_endpoint_missing,
    _nested_dict_items,
    _validate_cli_arg,
)

_LOGGER = logging.getLogger(f"custom_components.{DOMAIN}.api.clients")


def _permitted_lines(permit: Any) -> List[str]:
    """Return the lines a connection policy may use, in its order of preference."""
    if isinstance(permit, dict):
        rows = [permit]
    else:
        rows = permit if isinstance(permit, list) else []
    return [
        str(row["interface"]) for row in rows
        if isinstance(row, dict) and row.get("interface")
        and not coerce_bool(row.get("no")) and coerce_bool(row.get("enabled", True))
    ]


# Empty device tables to read as a glitch after one with rows.
_EMPTY_HOST_TABLES = 3


class ClientsMixin:
    # Lines and balancing of each policy, kept from the last policy read.
    policy_routes: Dict[str, Dict[str, Any]] = {}

    def _note_host_rows(self, items: List[Dict[str, Any]]) -> None:
        """Doubt an empty table for a few reads if it listed registered devices.

        Those keep their rows while they are away; only a visitor's row goes.
        """
        if items:
            self._host_rows_registered = any(coerce_bool(item.get("registered")) for item in items)
            self._empty_host_tables = 0
        elif self._host_rows_registered:
            self._empty_host_tables += 1
            if self._empty_host_tables <= _EMPTY_HOST_TABLES:
                raise KeeneticApiError("The device table came back empty")

    async def async_get_clients(self) -> List[Dict[str, Any]]:
        self._hotspot_read_unsupported = False
        last_data: Any = None
        successful_fetch = False

        # The live table always goes first. The saved settings behind it know
        # no presence, so one empty live answer must not make them preferred.
        for subpath in RCI_HOTSPOT_HOST_PATHS:
            if subpath in self._hotspot_subpath_skip:
                continue
            try:
                data = await self._rci_get(subpath)
                last_data = data
            except KeeneticApiError as err:
                _LOGGER.debug("hotspot subpath %s failed: %s", subpath, err)
                if subpath in self._paths_seen or not _is_endpoint_missing(err):
                    raise
                # Latch this subpath off so we stop hitting an endpoint
                # the firmware does not expose every coordinator tick.
                self._hotspot_subpath_skip.add(subpath)
                continue

            if data and not isinstance(data, (dict, list)):
                raise KeeneticApiError(f"Invalid {subpath} payload")
            self._path_answered(subpath)
            successful_fetch = True
            items = _nested_dict_items(data, "hosts", "host", "items")

            if subpath == RCI_HOTSPOT_HOST_PATHS[0]:
                self._note_host_rows(items)
            if items:
                return items

        self._hotspot_read_unsupported = not successful_fetch
        _LOGGER.debug(
            "No clients parsed from hotspot host response type=%s",
            type(last_data).__name__,
        )
        return []

    async def async_get_ip_neighbours(self) -> List[Dict[str, Any]]:
        """Return the router's discovered IP neighbours."""
        data = await self._rci_get("show/ip/neighbour")
        # KeeneticOS 5.1 answers with the table itself, keyed by row id
        # ({"1": {...}, "2": {...}}); only the CLI form wraps it in
        # "neighbour". Missing that shape cost a CLI parse every tick.
        neighbours = _nested_dict_items(
            data, "neighbour", "neighbours", "items"
        ) or _dict_items(data)
        if not neighbours:
            try:
                data = await self._rci_parse("show ip neighbour")
            except asyncio.CancelledError:
                raise
            except (KeeneticApiError, aiohttp.ClientError, asyncio.TimeoutError, ValueError, TypeError, KeyError) as err:
                _LOGGER.debug("Parse-style IP neighbour fetch failed: %s", err)
                return []
            neighbours = _nested_dict_items(
                data,
                "neighbour",
                "neighbours",
                "items",
            ) or _dict_items(data)
            if not neighbours and not isinstance(data, (dict, list)):
                raise KeeneticApiError("Invalid neighbour table")

        return [
            neighbour
            for neighbour in neighbours
            if normalize_mac(neighbour.get("mac"))
            and (
                neighbour.get("address") is not None
                or neighbour.get("last-seen") is not None
                or neighbour.get("first-seen") is not None
            )
        ]

    @staticmethod
    def summarize_client_stats(clients: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Summarize a pre-fetched Keenetic client list."""
        connected = 0
        disconnected = 0
        per_ap: Dict[str, int] = {}
        extenders: List[Dict[str, Any]] = []

        for client in clients:
            system_mode = str(client.get("system-mode") or "").lower()
            if system_mode in ("extender", "repeater"):
                extenders.append({
                    "mac": client.get("mac"),
                    "ip": client.get("ip"),
                    "name": client.get("name") or client.get("hostname") or client.get("mac"),
                    "mode": system_mode,
                    "active": client.get("active", False),
                    "uptime": client.get("uptime"),
                    "firmware": client.get("firmware"),
                    "description": client.get("description"),
                    "http_host": client.get("http-host"),
                })
                continue

            is_active = is_client_online(client)

            if is_active:
                connected += 1
            else:
                disconnected += 1

            iface = client.get("interface")
            if isinstance(iface, dict):
                ap_name = iface.get("name") or iface.get("id") or "Unknown"
            else:
                ap_name = str(iface) if iface else "Unknown"

            ssid = client.get("ssid")
            if ssid:
                ap_name = str(ssid)

            if is_active:
                per_ap[ap_name] = per_ap.get(ap_name, 0) + 1

        return {
            FIELD_CONNECTED: connected,
            "disconnected": disconnected,
            "total": connected + disconnected,
            "per_ap": per_ap,
            "extenders": extenders,
            "extender_count": len(extenders),
        }

    async def async_get_client_stats(self) -> Dict[str, Any]:
        """Get connected/disconnected client counts and per-AP stats.

        Client totals exclude extenders and repeaters.
        """
        return self.summarize_client_stats(await self.async_get_clients())

    async def async_get_policies(self) -> Dict[str, str]:
        """Get available connection policies.

        Returns:
            Dict mapping policy_id to description
            e.g. {"Policy0": "VPN", "Policy1": "Smart Home", ...}
        """
        try:
            data = await self._rci_get("ip/policy")
        except KeeneticApiError as err:
            if self._core_path_absent("ip/policy", err):
                return {}
            raise
        self._path_answered("ip/policy")
        if not data or not isinstance(data, dict):
            return {}

        policies = {}
        routes: Dict[str, Dict[str, Any]] = {}
        for policy_id, policy_data in data.items():
            if isinstance(policy_data, dict):
                desc = policy_data.get("description") or policy_id
                policies[policy_id] = str(desc)
                routes[policy_id] = {
                    "lines": _permitted_lines(policy_data.get("permit")),
                    "multipath": coerce_bool(policy_data.get("multipath")),
                }

        self.policy_routes = routes
        return policies

    async def async_get_host_policies(self) -> Dict[str, Dict[str, Any]]:
        """Get policy assignments for all hosts.

        Returns:
            Dict mapping MAC to policy info
            e.g. {"aa:bb:cc:dd:ee:ff": {"policy": "Policy1", "access": "permit"}, ...}
        """
        try:
            data = await self._rci_get("ip/hotspot/host")
        except KeeneticApiError as err:
            if self._core_path_absent("ip/hotspot/host", err):
                return {}
            # Transient failures must propagate so the coordinator keeps
            # the previous snapshot instead of collapsing to {} (which
            # would show "Default" on every client policy select).
            raise
        self._path_answered("ip/hotspot/host")
        if not data:
            return {}

        host_policies = {}
        for host in _nested_dict_items(data, "host", "hosts"):
            if not isinstance(host, dict):
                continue
            mac = normalize_mac(host.get("mac"))
            if mac:
                host_policies[mac] = {
                    "policy": host.get("policy"),
                    "access": host.get("access"),
                }

        return host_policies

    async def async_set_client_policy(
        self, mac: str, policy: str, *, blocked: bool = False
    ) -> None:
        """Set connection policy for a client.

        Args:
            mac: Client MAC address
            policy: Policy ID (e.g. "Policy0", "Policy1") or "deny"/"default"
            blocked: The client is blocked now; block it again if the router
                refuses the policy
        """
        mac_clean = _validate_cli_arg(
            str(mac or "").lower().replace("-", ":"), "MAC address"
        )
        policy = _validate_cli_arg(policy, "policy")

        if policy.lower() == "deny":
            cmd = f"ip hotspot host {mac_clean} deny"
            _LOGGER.debug("Blocking client (deny policy)")
            await self._rci_parse(cmd)
        elif policy.lower() in ("default", "permit", ""):

            cmd = f"no ip hotspot host {mac_clean} policy"
            _LOGGER.debug("Removing client policy")
            await self._rci_parse(cmd)

            cmd = f"ip hotspot host {mac_clean} permit"
            await self._rci_parse(cmd)
        else:
            # Restore access before assigning a policy to a blocked client.
            cmd = f"ip hotspot host {mac_clean} permit"
            await self._rci_parse(cmd)

            cmd = f"ip hotspot host {mac_clean} policy {policy}"
            _LOGGER.debug("Setting client policy to %s", policy)
            try:
                await self._rci_parse(cmd)
            except BaseException:
                if blocked:
                    # Access is already restored: without the policy the
                    # client would be online through the default route.
                    await self._rci_parse(f"ip hotspot host {mac_clean} deny")
                raise

        await self._rci_parse("system configuration save")

    async def async_set_client_rate_limit(self, mac: str, kbps: int) -> None:
        """Cap a client's throughput, or lift the cap when ``kbps`` is 0.

        The router's traffic-shape table is keyed by MAC, so removing the entry
        is a separate command rather than a rate of zero — a zero rate would
        block the host outright instead of leaving it unshaped.
        """
        mac_clean = _validate_cli_arg(
            str(mac or "").lower().replace("-", ":"), "MAC address"
        )
        rate = int(kbps)
        if rate < 0:
            raise ValueError("Rate limit must not be negative")

        if rate == 0:
            await self._rci_parse(f"no ip traffic-shape host {mac_clean}")
        else:
            await self._rci_parse(
                f"ip traffic-shape host {mac_clean} rate {rate}"
            )
        await self._rci_parse("system configuration save")
