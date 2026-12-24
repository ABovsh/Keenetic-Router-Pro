"""Per-client bandwidth limit (router traffic-shape)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfDataRate
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .api import KeeneticClient
from .coordinator import KeeneticCoordinator
from .entity import ClientEntity
from .utils import coerce_float, iter_tracked_clients

# Writes go straight to the router's config; never send two at once.
PARALLEL_UPDATES = 1

# 1 Gbit/s in kbit/s — above any rate a Keenetic will shape.
_MAX_KBPS = 1_000_000


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one bandwidth-limit control per tracked client."""
    runtime = entry.runtime_data
    coordinator: KeeneticCoordinator = runtime.coordinator
    client: KeeneticClient = runtime.client

    async_add_entities(
        KeeneticClientRateLimitNumber(coordinator, entry, client, mac, label)
        for mac, label, _initial_ip in iter_tracked_clients(entry)
    )


class KeeneticClientRateLimitNumber(ClientEntity, NumberEntity, RestoreEntity):
    """Cap one client's download rate via ``ip traffic-shape host``.

    The value shown is the router's own: ``show ip hotspot`` reports each
    host's shape, with the download cap as ``tx`` (router to client), so a
    limit set or removed in the router's web UI shows up here too. The value
    this entity last wrote is the fallback for firmware that does not report
    the shape.
    """

    _attr_has_entity_name = True
    _attr_icon = "mdi:speedometer-slow"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = _MAX_KBPS
    _attr_native_step = 64
    _attr_native_unit_of_measurement = UnitOfDataRate.KILOBITS_PER_SECOND
    # A control, not telemetry: nothing here should ever reach the recorder on
    # a poll, and most people will never set a limit at all.
    _attr_entity_registry_enabled_default = False

    def __init__(
        self,
        coordinator: KeeneticCoordinator,
        entry: ConfigEntry,
        client: KeeneticClient,
        mac: str,
        label: str,
    ) -> None:
        ClientEntity.__init__(self, coordinator, entry.entry_id, entry.title, mac, label)
        self._api_client = client
        self._limit_kbps: float = 0
        # Polls left before the router's value wins over a write. A tick
        # already in flight during the write still carries the old shape, so
        # wait for the router to echo the value, or for two polls at most.
        self._pending_polls = 0

    @property
    def unique_id(self) -> str:
        return f"{self._entry_id}_client_{self._mac}_rate_limit"

    @property
    def name(self) -> str:
        return "Bandwidth Limit"

    @property
    def _router_limit(self) -> int | None:
        client = self._client or {}
        shape = client.get("traffic-shape")
        if not isinstance(shape, dict):
            return None
        try:
            return int(shape.get("tx"))
        except (TypeError, ValueError):
            return None

    @property
    def _fingerprint_source(self) -> dict[str, Any] | None:
        # The shown value also depends on the write grace, so an idle client's
        # identical row must not suppress the switch back to the router value.
        client = self._client
        if client is None:
            return None
        return {**client, "_shown_limit": self.native_value}

    @property
    def native_value(self) -> float:
        router = self._router_limit
        if router is None or self._pending_polls:
            return self._limit_kbps
        return router

    def _handle_coordinator_update(self) -> None:
        if self._pending_polls:
            if self._router_limit == self._limit_kbps:
                self._pending_polls = 0
            else:
                self._pending_polls -= 1
        if not self._pending_polls and self._router_limit is not None:
            # A device that is away has no row: keep what the router said last.
            self._limit_kbps = self._router_limit
        super()._handle_coordinator_update()

    async def async_added_to_hass(self) -> None:
        """Restore the limit we last wrote to the router."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is None:
            return
        restored = coerce_float(last_state.state)
        self._limit_kbps = (
            restored if restored is not None and 0 <= restored <= _MAX_KBPS else 0
        )

    async def async_set_native_value(self, value: float) -> None:
        """Apply the limit, or remove the shape entry when set to 0."""
        kbps = int(value)
        await self._api_client.async_set_client_rate_limit(self._mac, kbps)
        self._limit_kbps = kbps
        self._pending_polls = 2
        self.async_write_ha_state()
