"""Switch a password entry to an access token without changing its identity."""

from __future__ import annotations

from typing import Any

from homeassistant.components.repairs import RepairsFlow
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_SSL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult

from .config_flow import RouterValidation, token_schema, with_token
from .const import DOMAIN, ISSUE_SWITCH_AUTH


class SwitchToTokenFlow(RouterValidation, RepairsFlow):
    """Validate one pasted token against the configured router."""

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Home Assistant passes issue metadata here, before the first form."""
        return await self.async_step_token()

    async def async_step_token(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Keep the working password until both credentials and router match."""
        entries = self.hass.config_entries
        entry = entries.async_get_entry(self._entry_id)
        if entry is None or entry.domain != DOMAIN or CONF_ACCESS_TOKEN in entry.data:
            return self.async_abort(reason="entry_changed")

        errors = {}
        if not entry.data.get(CONF_SSL):
            errors["base"] = "token_requires_https"
        elif user_input is not None:
            original = entry.data
            data = with_token(dict(original), user_input[CONF_ACCESS_TOKEN])
            errors = await self._async_validate_and_update(entry, data, "repair") or {}
            if not errors:
                if entry.data != original or entries.async_get_entry(self._entry_id) is not entry:
                    return self.async_abort(reason="entry_changed")
                # Loaded entries already reload through their update listener.
                loaded = getattr(entry, "runtime_data", None) is not None
                entries.async_update_entry(entry, data=data)
                if not loaded:
                    await entries.async_reload(entry.entry_id)
                return self.async_create_entry(data={})

        return self.async_show_form(step_id="token", data_schema=token_schema(), errors=errors)


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Resolve the entry from issue data, never from user input."""
    entry_id = (data or {}).get("entry_id")
    if not entry_id or issue_id != f"{ISSUE_SWITCH_AUTH}_{entry_id}":
        raise ValueError("Unknown Keenetic repair")
    return SwitchToTokenFlow(entry_id)
