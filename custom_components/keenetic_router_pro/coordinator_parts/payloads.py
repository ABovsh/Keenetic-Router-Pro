"""Payload shape helpers for the Keenetic coordinator."""

from __future__ import annotations

from typing import Any

from ..utils import coerce_bool, is_client_online, normalize_mac, usable_ip


def dict_or_empty(value: Any) -> dict[str, Any]:
    """Return a dict payload, or an empty dict for malformed endpoint data."""
    return value if isinstance(value, dict) else {}


def list_or_empty(value: Any) -> list[Any]:
    """Return a list payload, or an empty list for malformed endpoint data."""
    return value if isinstance(value, list) else []


def _neighbour_for(rows: list[dict[str, Any]], ip: Any = None) -> dict[str, Any]:
    """Pick the address record that describes a client with several of them."""
    matching = [row for row in rows if ip and row.get("address") == ip]
    live = [row for row in rows if not coerce_bool(row.get("expired"))]
    return (matching or live or rows)[-1]


def merge_clients_with_neighbours(
    clients: list[dict[str, Any]],
    neighbours: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Attach IP-neighbour discovery data to hotspot client records."""
    if not isinstance(neighbours, list):
        # Firmware shape drift (dict instead of list) must not silently
        # poison the merge — treat it as "no neighbour data".
        neighbours = []
    neighbours_by_mac: dict[str, list[dict[str, Any]]] = {}
    for row in neighbours:
        if isinstance(row, dict) and row.get("mac"):
            neighbours_by_mac.setdefault(normalize_mac(row["mac"]), []).append(row)
    merged: list[dict[str, Any]] = []
    seen_macs: set[str] = set()

    for client in clients:
        if not isinstance(client, dict):
            continue
        mac = normalize_mac(client.get("mac"))
        if not mac:
            merged.append(client)
            continue
        seen_macs.add(mac)
        if mac not in neighbours_by_mac:
            merged.append(client)
            continue

        neighbour = _neighbour_for(neighbours_by_mac[mac], usable_ip(client.get("ip")))
        item = dict(client)
        item["neighbour"] = neighbour
        if (
            not is_client_online(item)
            and neighbour.get("last-seen") not in (None, "")
        ):
            item["last-seen"] = neighbour.get("last-seen")
            item["last-seen-source"] = "neighbour"
        elif item.get("last-seen") in (None, "", 0, "0"):
            item["last-seen"] = neighbour.get("last-seen")
            item.setdefault("last-seen-source", "neighbour")
        else:
            item.setdefault("last-seen-source", "hotspot")
        if item.get("first-seen") in (None, ""):
            item["first-seen"] = neighbour.get("first-seen")
            item.setdefault("first-seen-source", "neighbour")
        else:
            item.setdefault("first-seen-source", "hotspot")
        if usable_ip(item.get("ip")) is None and neighbour.get("address-family") == "ipv4":
            item["ip"] = neighbour.get("address")
        item["neighbour-expired"] = neighbour.get("expired")
        item["neighbour-wireless"] = neighbour.get("wireless")
        item["neighbour-leasetime"] = neighbour.get("leasetime")
        merged.append(item)

    for mac, rows in neighbours_by_mac.items():
        if mac in seen_macs:
            continue
        neighbour = _neighbour_for(rows)
        merged.append(
            {
                "mac": mac,
                # Marks a record synthesized purely from the ARP/ND table —
                # excluded from new-device detection (see real_client_macs).
                "neighbour-only": True,
                "via": neighbour.get("via"),
                "ip": neighbour.get("address")
                if neighbour.get("address-family") == "ipv4"
                else None,
                "active": False,
                "last-seen": neighbour.get("last-seen"),
                "last-seen-source": "neighbour",
                "first-seen": neighbour.get("first-seen"),
                "first-seen-source": "neighbour",
                "neighbour": neighbour,
                "neighbour-expired": neighbour.get("expired"),
                "neighbour-wireless": neighbour.get("wireless"),
                "neighbour-leasetime": neighbour.get("leasetime"),
            }
        )

    return merged
