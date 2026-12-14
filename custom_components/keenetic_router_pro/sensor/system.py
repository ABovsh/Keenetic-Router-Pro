"""System sensors for CPU, memory, uptime and firmware."""

from __future__ import annotations


from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory

from ..const import (
    ROUTER_OBSERVATION_CURRENT,
    ROUTER_OBSERVATION_DELAYED,
    ROUTER_OBSERVATION_UNREACHABLE,
)
from ..coordinator import KeeneticCoordinator
from ..entity import ControllerEntity, DeadbandMixin, UptimeMixin, _FingerprintedCoordinatorEntity
from ..utils import coerce_float, coerce_seconds, parse_memory_fraction


class KeeneticRouterObservationSensor(_FingerprintedCoordinatorEntity, ControllerEntity, SensorEntity):
    """Report the freshness of Home Assistant's observations of the router."""

    _attr_has_entity_name = True
    _attr_translation_key = "router_observation"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_options = [
        ROUTER_OBSERVATION_CURRENT, ROUTER_OBSERVATION_DELAYED, ROUTER_OBSERVATION_UNREACHABLE,
    ]
    _removed = False

    def __init__(self, coordinator: KeeneticCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry.entry_id, entry.title)

    @property
    def unique_id(self) -> str:
        return f"{self._entry_id}_router_observation"

    @property
    def native_value(self) -> str | None:
        return None if self._removed else self.coordinator.router_observation.state

    @property
    def available(self) -> bool:
        return self.native_value is not None

    @property
    def _fingerprint_source(self) -> dict:
        return {"state": self.native_value}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._removed = False
        self._last_fingerprint = self._fingerprint_source
        self._last_available = self.available
        self._remove_observation_listener = self.coordinator.router_observation.async_add_listener(
            self._handle_coordinator_update
        )

    async def async_will_remove_from_hass(self) -> None:
        self._removed = True
        self._remove_observation_listener()
        await super().async_will_remove_from_hass()


class KeeneticCpuLoadSensor(DeadbandMixin, ControllerEntity, SensorEntity):
    """CPU load sensor."""
    _attr_has_entity_name = True
    _attr_translation_key = "cpu_load"
    _attr_icon = "mdi:cpu-64-bit"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = None
    # An idle router flips between 0 % and 1 % on every poll; only a move worth
    # noticing should cost a row.
    _DEADBAND = 3.0

    def __init__(self, coordinator: KeeneticCoordinator, entry: ConfigEntry) -> None:
        ControllerEntity.__init__(self, coordinator, entry.entry_id, entry.title)

    @property
    def unique_id(self) -> str:
        return f"{self._entry_id}_cpu_load"

    @property
    def native_unit_of_measurement(self) -> str:
        return PERCENTAGE

    @property
    def native_value(self) -> float | None:
        sys = self.coordinator.data.get("system", {}) or {}
        for key in ("cpu_load", "cpuload", "cpu", "cpu-utilization"):
            if key in sys:
                value = coerce_float(sys[key])
                # A percentage outside 0-100 is firmware garbage, not load.
                if value is not None and 0 <= value <= 100:
                    return self._apply_deadband(value)
        return self._apply_deadband(None)


class KeeneticMemoryUsageSensor(DeadbandMixin, ControllerEntity, SensorEntity):
    """RAM usage percentage sensor."""
    _attr_has_entity_name = True
    _attr_translation_key = "memory_usage"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = None
    _attr_icon = "mdi:memory"
    # Same band as the mesh-node memory sensor: measured live, the main router
    # flipped between two adjacent whole percents 187 times a day.
    _DEADBAND = 2.0

    def __init__(self, coordinator: KeeneticCoordinator, entry: ConfigEntry) -> None:
        ControllerEntity.__init__(self, coordinator, entry.entry_id, entry.title)

    @property
    def unique_id(self) -> str:
        return f"{self._entry_id}_mem_usage"

    @property
    def native_unit_of_measurement(self) -> str:
        return PERCENTAGE

    @property
    def native_value(self) -> float | None:
        return self._apply_deadband(self._memory_percent())

    def _memory_percent(self) -> float | None:
        sys = self.coordinator.data.get("system", {}) or {}
        mem = sys.get("memory") or sys.get("mem")
        memtotal = sys.get("memtotal")
        memfree = sys.get("memfree")

        # Whole percent only (``parse_memory_fraction`` rounds): the 0.1 %
        # decimal jittered on every poll and made this one of the integration's
        # top recorder writers, while telling a user nothing about router RAM.
        parsed_fraction = parse_memory_fraction(mem)
        if parsed_fraction is not None:
            return parsed_fraction

        total = coerce_float(memtotal)
        free = coerce_float(memfree)
        if total and total > 0 and free is not None:
            used = total - free
            # Clamp to [0, 100] — when memfree is briefly larger than
            # memtotal in transient firmware payloads the raw division
            # produces a negative percentage that breaks HA statistics.
            pct = max(0.0, min(100.0, used * 100.0 / total))
            return round(pct)

        for key in ("mem_used_percent", "memory_usage", "memusage"):
            if key in sys:
                value = coerce_float(sys[key])
                if value is not None:
                    # Clamp to [0, 100] — a fallback percentage field is still
                    # a percentage and must not publish an out-of-range value —
                    # and round like the paths above, or this firmware shape
                    # keeps the per-poll decimal jitter.
                    return round(max(0.0, min(100.0, value)))

        return None


class KeeneticUptimeSensor(UptimeMixin, ControllerEntity, SensorEntity):
    """Router uptime, as the time it started (see ``UptimeMixin``)."""
    _attr_has_entity_name = True
    _attr_translation_key = "uptime"
    _attr_icon = "mdi:timer-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: KeeneticCoordinator, entry: ConfigEntry) -> None:
        ControllerEntity.__init__(self, coordinator, entry.entry_id, entry.title)

    @property
    def unique_id(self) -> str:
        return f"{self._entry_id}_uptime"

    @property
    def native_value(self) -> int | None:
        sys = self.coordinator.data.get("system", {}) or {}
        candidates = []

        for key in ("uptime", "uptime_sec", "uptime_seconds"):
            if key in sys:
                candidates.append(sys.get(key))

        nested = sys.get("system")
        if isinstance(nested, dict):
            for key in ("uptime", "uptime_sec", "uptime_seconds"):
                if key in nested:
                    candidates.append(nested.get(key))

        for value in candidates:
            seconds = coerce_seconds(value, default=None)
            if seconds is not None:
                return self._publish_uptime(seconds)

        # Unknown, not 0: a fake 0 would read as a reboot.
        return self._publish_uptime(None)
