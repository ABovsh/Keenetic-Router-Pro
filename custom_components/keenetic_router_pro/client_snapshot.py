"""Admin-only read access to the coordinator's latest hotspot observation."""
from __future__ import annotations

from typing import Any

from .const import DOMAIN


def project_hosts(hosts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return only identity, registration and presence fields."""
    fields = ("mac", "active", "registered", "name", "ip")
    return [{key: row[key] for key in fields if key in row}
            for row in hosts if isinstance(row, dict) and row.get("mac")]


def register_snapshot_service(hass):
    """Register a response-only action without polling the router."""
    import voluptuous as vol
    from homeassistant.core import SupportsResponse
    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.helpers.service import async_register_admin_service

    async def read_snapshot(call):
        entry = hass.config_entries.async_get_entry(call.data["config_entry_id"])
        if entry is None or entry.domain != DOMAIN or entry.state.value != "loaded":
            raise HomeAssistantError("Router entry is unavailable")
        observation = entry.runtime_data.coordinator.hotspot_observation
        if observation is None:
            raise HomeAssistantError("No successful hotspot observation yet")
        observed_at, hosts = observation
        return {"observed_at": observed_at, "hosts": project_hosts(hosts)}

    async_register_admin_service(
        hass, DOMAIN, "get_client_snapshot", read_snapshot,
        schema=vol.Schema({vol.Required("config_entry_id"): str}),
        supports_response=SupportsResponse.ONLY,
    )
