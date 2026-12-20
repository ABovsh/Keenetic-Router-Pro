"""Who uses which line right now, for the dashboard card.

Device counts move all day, so they are not entities or attributes: the card
asks for them over the WebSocket API and nothing reaches the recorder. The
answer is worked out from the latest snapshot, without polling the router.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

from .const import DOMAIN, INTERFACE_CONF_DISABLED, LINK_STATE_UP
from .utils import coerce_byte_count, is_client_online, normalize_mac

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


def _site_name(system: dict[str, Any]) -> str | None:
    """Return the router's own description unless it is the factory one."""
    name = str(system.get("description") or "").strip()
    model = str(system.get("model") or "").strip()
    factory = {"", model, f"{system.get('vendor') or 'Keenetic'} {model}"}
    return None if name in factory else name


def _client_policies(data: dict[str, Any]) -> Counter[str]:
    """Count the devices online now by the policy that routes them."""
    saved = data.get("host_policies") or {}
    counts: Counter[str] = Counter()
    for client in data.get("clients") or []:
        if not is_client_online(client) or client.get("neighbour-only") or client.get("access") == "deny":
            continue
        if str(client.get("system-mode") or "").lower() in ("extender", "repeater"):
            continue
        if "policy" in client:
            policy = client["policy"]
        else:
            policy = (saved.get(normalize_mac(client.get("mac"))) or {}).get("policy")
        counts[str(policy or "")] += 1
    return counts


def _carrier(wan: dict[str, Any]) -> str | None:
    """Return the uplink a tunnel runs over, where the router names one."""
    if wan.get("underlying"):
        return wan["underlying"]
    peers = ((wan.get("raw") or {}).get("wireguard") or {}).get("peer")
    peers = [peers] if isinstance(peers, dict) else peers or []
    carriers = {peer["via"] for peer in peers if isinstance(peer, dict) and peer.get("via")}
    return carriers.pop() if len(carriers) == 1 else None


def _errors(stats: Any) -> int | None:
    if not isinstance(stats, dict):
        return None
    counts = [coerce_byte_count(stats.get(key)) for key in ("rxerrors", "txerrors")]
    known = [int(count) for count in counts if count is not None]
    return sum(known) if known else None


def _tunnels(data: dict[str, Any], wans: dict[str, Any]) -> list[dict[str, Any]]:
    """List VPN interfaces that are not uplinks and so have no Connected sensor."""
    found = []
    interfaces = data.get("interfaces") or {}
    for tunnel_id, tunnel in ((data.get("vpn_tunnels") or {}).get("profiles") or {}).items():
        if tunnel_id in wans:
            continue
        summary = (interfaces.get(tunnel_id) or {}).get("summary")
        layers = summary.get("layer") if isinstance(summary, dict) else None
        off = isinstance(layers, dict) and layers.get("conf") == INTERFACE_CONF_DISABLED
        up = str(tunnel.get("state") or "").lower() == LINK_STATE_UP
        found.append(
            {"id": tunnel_id, "name": tunnel.get("label"), "type": tunnel.get("type"), "up": None if off else up}
        )
    return found


def line_details(data: dict[str, Any], routes: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Describe the use of every line; ``routes`` holds the lines of each policy in order."""
    wans = data.get("wan_by_id") or {}
    known = bool(data.get("clients_known"))
    working = {
        key for key, wan in wans.items()
        if wan.get("enabled") is not False and wan.get("internet_access") is not False
    }
    default = [key for key, wan in wans.items() if wan.get("defaultgw")]
    stats = data.get("interface_stats") or {}
    lines: dict[str, dict[str, Any]] = {
        key: {
            "devices": 0 if known else None, "shared": False, "via": _carrier(wan),
            "moved": 0, "to": None, "errors": _errors(stats.get(key)),
        }
        for key, wan in wans.items()
    }
    for policy, count in (_client_policies(data) if known else Counter()).items():
        route = routes.get(policy)
        if route is None:
            used = default
        else:
            # The router sends a policy through its first working line, or
            # through all of them when the policy balances.
            wanted = [key for key in route["lines"] if key in wans]
            able = [key for key in wanted if key in working]
            used = able if route["multipath"] else able[:1]
            first = wanted[0] if wanted else None
            if first and used and first not in working and wans[first].get("enabled") is not False:
                lines[first]["moved"] += count
                lines[first]["to"] = used[0]
        for key in used:
            lines[key]["devices"] += count
            lines[key]["shared"] = lines[key]["shared"] or len(used) > 1
    return {"site": _site_name(data.get("system") or {}), "lines": lines, "tunnels": _tunnels(data, wans)}


def register_lines_command(hass: HomeAssistant) -> None:
    """Let the card read the line details of one router."""
    import voluptuous as vol
    from homeassistant.components import websocket_api
    from homeassistant.core import callback

    @websocket_api.websocket_command(
        {vol.Required("type"): f"{DOMAIN}/lines", vol.Required("entry_id"): str}
    )
    @callback
    def read_lines(hass: HomeAssistant, connection: Any, msg: dict[str, Any]) -> None:
        entry = hass.config_entries.async_get_entry(msg["entry_id"])
        if entry is None or entry.domain != DOMAIN or entry.state.value != "loaded":
            connection.send_error(msg["id"], "not_found", "Router is not available")
            return
        coordinator = entry.runtime_data.coordinator
        if not coordinator.needs_policies:
            # Nothing else here needs the policies, so they have not been read yet.
            coordinator.needs_policies = True
            coordinator.request_full_refresh()
        connection.send_result(msg["id"], line_details(coordinator.data or {}, coordinator.client.policy_routes))

    websocket_api.async_register_command(hass, read_lines)
