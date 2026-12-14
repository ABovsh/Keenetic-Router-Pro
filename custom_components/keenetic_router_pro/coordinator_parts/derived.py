"""Derived coordinator data helpers."""

from __future__ import annotations

from typing import Any

from ..api.helpers import iface_label
from ..api.parsers.wan import is_ranked_wan_interface
from ..const import TRUTHY_STRINGS, VPN_INTERFACE_TYPES
from ..utils import coerce_byte_count, coerce_int, is_client_online, normalize_mac


def _default_flag(value: Any) -> bool | None:
    """Keep a missing or malformed default flag distinct from explicit false."""
    if isinstance(value, str):
        token = value.strip().lower()
        if token in TRUTHY_STRINGS:
            return True
        if token in ("false", "no", "0", "off", "down", "offline"):
            return False
    elif isinstance(value, (bool, int)) and value in (0, 1):
        return bool(value)
    return None


def resolve_default_route(interfaces: list[dict[str, Any]]) -> dict[str, str]:
    """Describe the default route from the raw interface observation."""
    by_id = {}
    defaults = set()
    seen_negative = incomplete = False
    for row in interfaces:
        flag = _default_flag(row.get("defaultgw"))
        iface_id = row.get("id") or row.get("interface-name")
        if isinstance(iface_id, str) and iface_id:
            if iface_id in by_id and row != by_id[iface_id]:
                return {}
            by_id[iface_id] = row
        elif flag is True:
            return {}
        if flag is True:
            defaults.add(iface_id)
        elif flag is False:
            seen_negative = True
        elif "defaultgw" in row or is_ranked_wan_interface(row):
            incomplete = True

    if len(defaults) > 1:
        return {"state": "multiple_defaults"}
    if not defaults:
        return {"state": "no_route"} if seen_negative and not incomplete else {}

    iface_id = defaults.pop()
    row = by_id[iface_id]
    is_tunnel = str(row.get("type") or "").lower() in VPN_INTERFACE_TYPES
    route = {
        "state": iface_id,
        "kind": "tunnel" if is_tunnel else "provider",
        "label": iface_label(row, iface_id)[:80],
    }
    if not is_tunnel:
        route["provider_id"] = iface_id
        return route

    visited = {iface_id}
    underlying = row.get("underlying") or row.get("via")
    while isinstance(underlying, str) and underlying not in visited:
        row = by_id.get(underlying)
        if row is None:
            break
        if is_ranked_wan_interface(row) and (
            str(row.get("type") or "").lower() not in VPN_INTERFACE_TYPES
        ):
            route["provider_id"] = underlying
            break
        visited.add(underlying)
        underlying = row.get("underlying") or row.get("via")
    return route


def classify_wan_failover(
    failover: dict[str, str | None] | None,
    previous: dict[str, str],
    current: dict[str, str],
) -> str | None:
    """Classify an existing event only when both its endpoints are observed."""
    if failover is None:
        return None
    for key, route in (("from", previous), ("to", current)):
        endpoint = failover[key]
        if endpoint is None:
            if route != {"state": "no_route"}:
                return None
        elif not route.get("kind") or route.get("state") != endpoint:
            return None

    if failover["from"] is None:
        return "restoration"
    if failover["to"] is None:
        return "loss"
    return "switch"


def counter_rate_bytes_per_second(
    current: Any,
    previous: Any,
    elapsed_seconds: float,
) -> float:
    """Calculate a monotonic byte-counter rate, clamping resets to zero."""
    if elapsed_seconds <= 0:
        return 0.0
    # A missing/garbage sample on either side must not fabricate a delta:
    # coerce_byte_count rejects None/bool/negative/non-finite values, so a
    # malformed previous can't read as 0 (massive spike) and a huge current
    # can't raise OverflowError out of the refresh.
    cur = coerce_byte_count(current)
    prev = coerce_byte_count(previous)
    if cur is None or prev is None:
        return 0.0
    delta = cur - prev
    if delta < 0:
        return 0.0
    try:
        return max(0.0, delta / elapsed_seconds)
    except OverflowError:
        return 0.0


def mesh_associations(mesh_nodes: Any) -> dict[str, Any]:
    """Return total and per-node mesh client association counts."""
    by_node: dict[str, int] = {}
    total = 0
    for node in mesh_nodes or []:
        if not isinstance(node, dict):
            continue
        node_id = node.get("cid") or node.get("id")
        if not node_id:
            continue
        associations = node.get("associations")
        if isinstance(associations, (list, dict)):
            # Some firmwares expose the associated stations themselves
            # instead of a count.
            count = len(associations)
        else:
            count = coerce_int(associations, 0)
        by_node[str(node_id)] = count
        total += count
    return {"total": total, "by_node": by_node}


def carry_firmware_available(
    nodes: list[Any], previous_nodes: list[Any] | None
) -> list[Any]:
    """Keep a mesh node's known available firmware through a blank poll.

    The controller intermittently reports ``fw-available`` as empty for one
    poll, which blanked the update entity's version and wrote two rows. A
    blank only stands once the node runs the version it had been offered.
    """
    known = {
        node.get("cid") or node.get("id"): node.get("firmware_available")
        for node in previous_nodes or []
        if isinstance(node, dict)
    }
    carried: list[Any] = []
    for node in nodes:
        if isinstance(node, dict) and not node.get("firmware_available"):
            offered = known.get(node.get("cid") or node.get("id"))
            if offered and offered != node.get("firmware"):
                node = {**node, "firmware_available": offered}
        carried.append(node)
    return carried


def real_client_macs(clients_by_mac: dict[str, dict[str, Any]]) -> set[str]:
    """Return MACs of genuine hotspot clients, excluding neighbour-only ghosts.

    Synthetic records built from the IP-neighbour (ARP/ND) table alone must
    not participate in new-device detection — a host that was merely pinged
    once is not a "new device connected".
    """
    return {
        mac
        for mac, client in clients_by_mac.items()
        if isinstance(client, dict) and not client.get("neighbour-only")
    }


def build_clients_by_mac(clients: list[Any]) -> dict[str, dict[str, Any]]:
    """Build a normalized MAC address index for hotspot clients."""
    clients_by_mac: dict[str, dict[str, Any]] = {}
    for client in clients:
        if not isinstance(client, dict):
            continue
        mac = normalize_mac(client.get("mac"))
        if not mac:
            continue
        existing = clients_by_mac.get(mac)
        if existing is not None and is_client_online(existing) and not is_client_online(client):
            # A roaming client can appear twice (once per mesh node); keep
            # the online record instead of last-entry-wins.
            continue
        clients_by_mac[mac] = client
    return clients_by_mac


def order_wan_interfaces(
    wan_interfaces: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Order WANs by role and assign role labels in place."""
    default_idx: int | None = None
    for i, wan in enumerate(wan_interfaces):
        if wan.get("defaultgw"):
            default_idx = i
            break

    def _prio_key(wan: dict[str, Any]) -> int:
        return -coerce_int(wan.get("priority"))

    if default_idx is not None:
        default = wan_interfaces[default_idx]
        backups = [w for i, w in enumerate(wan_interfaces) if i != default_idx]
        backups.sort(key=_prio_key)
        ordered = [default] + backups
    else:
        ordered = sorted(wan_interfaces, key=_prio_key)

    for position, wan in enumerate(ordered):
        if position == 0 and (wan.get("defaultgw") or default_idx is None):
            wan["role_label"] = "Default connection"
            wan["role_index"] = 0
        else:
            wan["role_label"] = f"Backup connection {position}"
            wan["role_index"] = position
    return ordered
