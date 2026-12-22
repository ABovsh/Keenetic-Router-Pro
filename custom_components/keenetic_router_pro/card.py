"""Serve the dashboard card that ships with the integration."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

CARD_FILE = "keenetic-router-pro-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_FILE}"
CARD_PATH = Path(__file__).parent / "frontend" / CARD_FILE
_SERVED = f"{DOMAIN}_card_served"
_REMOVED = f"{DOMAIN}_card_removed"


def _listen_once(hass: HomeAssistant, action: Callable[[Any], Awaitable[None]]) -> None:
    from homeassistant.const import EVENT_HOMEASSISTANT_STARTED

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, action)


async def async_setup_card(hass: HomeAssistant) -> None:
    """Register the card now, or once Lovelace has its resources after a start."""

    async def register(_event: Any = None) -> None:
        await async_register_card(hass)

    if hass.is_running:
        await register()
    else:
        _listen_once(hass, register)


async def async_register_card(hass: HomeAssistant) -> None:
    """Register the card; a dashboard problem must never stop the integration."""
    try:
        await _async_register(hass)
    # The card is optional, the routers are not.
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("The dashboard card was not registered: %s", type(err).__name__)


def _our_items(resources: Any) -> list[dict[str, Any]]:
    return [
        item for item in resources.async_items()
        if str(item.get("url", "")).split("?")[0] == CARD_URL
    ]


async def _async_register(hass: HomeAssistant) -> None:
    """Serve the file and have dashboards load it, with a hash against stale caches.

    Storage-mode dashboards list it as a Lovelace resource, like any HACS card:
    resources load once the frontend is ready, while an extra module can load
    before it and lose its element. YAML-mode resources cannot be written, so
    those dashboards get the extra module.
    """
    if getattr(hass, "http", None) is None or "frontend" not in hass.config.components:
        return
    from homeassistant.components.frontend import add_extra_js_url
    from homeassistant.components.http import StaticPathConfig

    digest = await hass.async_add_executor_job(
        lambda: hashlib.sha256(CARD_PATH.read_bytes()).hexdigest()[:8]
    )
    if not hass.data.get(_SERVED):
        await hass.http.async_register_static_paths(
            [StaticPathConfig(CARD_URL, str(CARD_PATH), True)]
        )
        hass.data[_SERVED] = True
    url = f"{CARD_URL}?v={digest}"
    lovelace = hass.data.get("lovelace")
    resources = getattr(lovelace, "resources", None)
    # Older Home Assistant versions call this attribute "mode".
    mode = getattr(lovelace, "resource_mode", None) or getattr(lovelace, "mode", None)
    if mode != "storage" or not hasattr(resources, "async_create_item"):
        add_extra_js_url(hass, url)
        return
    await resources.async_get_info()  # loads the collection on first use
    ours = _our_items(resources)
    if not ours:
        await resources.async_create_item({"res_type": "module", "url": url})
    elif ours[0]["url"] != url:
        await resources.async_update_item(ours[0]["id"], {"res_type": "module", "url": url})


async def async_restore_card(hass: HomeAssistant) -> None:
    """Bring the card back for a router added after the last one was removed.

    Home Assistant sets the integration up once per start, so a new entry
    alone would leave dashboards without the card until the next restart.
    """
    if getattr(hass, "data", {}).pop(_REMOVED, False):
        await async_setup_card(hass)


async def async_unregister_card(hass: HomeAssistant, entry_id: str) -> None:
    """Drop the dashboard resource together with the last router."""
    if any(entry.entry_id != entry_id for entry in hass.config_entries.async_entries(DOMAIN)):
        return
    resources = getattr(hass.data.get("lovelace"), "resources", None)
    if not hasattr(resources, "async_delete_item"):
        return
    hass.data[_REMOVED] = True
    try:
        for item in _our_items(resources):
            await resources.async_delete_item(item["id"])
    # Leftovers must not block removing a router.
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("The dashboard card resource was not removed: %s", type(err).__name__)
