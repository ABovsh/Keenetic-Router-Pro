"""Base entity classes for Keenetic Router Pro."""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.core import callback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers.device_registry import DeviceInfo
from .coordinator import KeeneticCoordinator
from .utils import (
    apply_deadband,
    apply_relative_deadband,
    quantize_data_rate,
    lookup_client,
    find_mesh_node,
    get_main_device_info,
    get_mesh_device_info,
    get_client_device_info,
    get_wan_device_info,
    get_vpn_interface_device_info,
    get_crypto_map_device_info,
    is_client_online,
    mesh_unique_id,
    normalize_mac,
    usable_ip,
)


def _parent_device_id(coordinator: KeeneticCoordinator) -> str | None:
    """Return the setup-time-resolved router device id, when HA supports it."""
    return getattr(coordinator, "parent_device_id", None)


def _entity_fingerprint(
    data: dict[str, Any] | None,
    ignore: frozenset[str],
) -> dict[str, Any] | None:
    """Return a dict fingerprint with volatile fields removed."""
    if not data:
        return None
    return {k: v for k, v in data.items() if k not in ignore}


class DeadbandMixin:
    """Hold a gauge steady until it moves by ``_DEADBAND``.

    Router gauges dither: the Wi-Fi radio temperature alternates 59/61 °C
    forever, CPU load flips 0/1 all day. Each flip writes a recorder row that
    carries nothing. This was hand-rolled per sensor until three of them needed
    it and a fourth was missed; putting it on a mixin makes the next gauge
    correct by default.
    """

    _DEADBAND: float = 0.0

    def _apply_deadband(self, value: float | None) -> float | None:
        if value is None:
            # An unavailable reading must not leave a stale value latched, or
            # the sensor resumes from a baseline that is no longer true.
            self._deadband_published = None
            return None
        published = apply_deadband(
            value, getattr(self, "_deadband_published", None), self._DEADBAND
        )
        self._deadband_published = published
        return published


class CounterDeadbandMixin:
    """Deadband a cumulative counter while always exposing resets."""

    _COUNTER_DEADBAND: float = 0.0

    def _publish_counter(
        self, value: float | None, *, raw_value: float | None = None
    ) -> float | None:
        """Hold small increases but publish every raw counter decrease."""
        if value is None:
            self._counter_raw = None
            self._counter_published = None
            return None
        raw = value if raw_value is None else raw_value
        previous_raw = getattr(self, "_counter_raw", None)
        previous_published = getattr(self, "_counter_published", None)
        if previous_raw is None or raw < previous_raw:
            published = value
        else:
            published = apply_deadband(
                value, previous_published, self._COUNTER_DEADBAND
            )
        self._counter_raw = raw
        self._counter_published = published
        return published


class SourceFreshnessMixin:
    """Make an entity unavailable after its optional source goes stale."""

    _freshness_key: str

    @property
    def available(self) -> bool:
        return bool(getattr(super(), "available", True)) and bool(
            (self.coordinator.data or {}).get(self._freshness_key, True)
        ) and self.native_value is not None


class LinkActiveMixin:
    """Report a traffic counter unavailable while its link is not up.

    A down link's counter is not a measurement. Publishing its frozen value
    still buys a full long-term-statistics quota (a short-term row every five
    minutes, an hourly row forever) and hides the difference between "moved
    no bytes" and "there is no link"; ``unavailable`` records nothing. Gate on
    the link, never on the value: an idle standby uplink that is up reads a
    true zero and stays available.
    """

    def _link_active(self) -> bool:
        raise NotImplementedError

    @property
    def available(self) -> bool:
        return bool(getattr(super(), "available", True)) and self._link_active()


class UptimeMixin:
    """Uptime published as the moment it started, set once per session.

    The router reports elapsed seconds, which as a state is a clock: a row on
    every poll, or 24 a day even when held for an hour. The start time is the
    same fact in HA's native form (the frontend shows "3 days ago", like HA's
    own Uptime sensor) and costs one row per reboot or reconnect. It is worked
    out at the first reading and held: the router's counter and HA's clock
    drift apart (a client's by 90 s in 35 min, measured live), and following them would move it on every poll. A counter
    that went back is a new session and sets a new start. So does one that is
    far behind the time passed since the last reading: a restart during an
    outage can be over before the next answer, with the counter already ahead
    of the old one.
    """

    # Behind by more than this is a restart; a slow or cached counter is not.
    # Between two polls a minute apart even a stuck one is only 60 s behind.
    _UPTIME_BEHIND_S = 90
    _UPTIME_BEHIND_SHARE = 0.25

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_state_class = None

    @staticmethod
    def _now() -> datetime:
        return datetime.now().astimezone()

    def _publish_uptime(self, seconds: int | None) -> datetime | None:
        if seconds is not None and seconds <= 0:
            # A down tunnel reports 0: no session yet, not one starting now.
            seconds = None
        previous = getattr(self, "_uptime_seconds", None)
        self._uptime_seconds = seconds
        if seconds is None:
            self._up_since = None
            return None
        if seconds == previous and getattr(self, "_up_since", None) is not None:
            return self._up_since  # the same reading, shown again
        now = time.monotonic()
        passed = now - getattr(self, "_uptime_read_at", now)
        self._uptime_read_at = now
        if (
            getattr(self, "_up_since", None) is None
            or previous is None
            or seconds < previous
            or passed - (seconds - previous)
            > max(self._UPTIME_BEHIND_S, passed * self._UPTIME_BEHIND_SHARE)
        ):
            try:
                self._up_since = (self._now() - timedelta(seconds=seconds)).replace(
                    microsecond=0
                )
            except OverflowError:
                self._uptime_seconds = None
                self._up_since = None
        return self._up_since


class ThroughputDeadbandMixin:
    """Quantize a byte/s counter to bit/s and hold it until it really moves.

    Throughput spans six orders of magnitude, so a fixed step cannot serve it:
    the 10 kbit/s quantization that flattens idle noise still let a gigabit
    link write a row per poll. A 2 % band is finer than any graph can render,
    with the quantization step kept as the near-zero floor.

    This lived in the WAN sensor module until the site-to-site tunnel sensors
    turned out to need it too and had gone without — the same "the next
    instance gets missed" failure as the ping-check counters. It belongs here
    so a throughput sensor is damped by default.

Widened twice on measured data: 2 %/10 kbit to 5 %/100 kbit in 1.12.0,
    then to 10 %/500 kbit in 1.14.0 after 100 kbit turned out to still be
    crossed on almost every poll (live deltas between adjacent samples ran
    100-300 kbit). 500 kbit/s is 0.5 % of a 100 Mbit link — finer than a graph
    renders — and takes the throughput sensors from 2 942 to 1 642 rows/day.
    """

    _THROUGHPUT_DEADBAND = 0.10
    _THROUGHPUT_FLOOR = 500_000.0

    def _publish_throughput(self, bytes_per_second: Any) -> float | None:
        if bytes_per_second is None or isinstance(bytes_per_second, bool):
            return None
        try:
            rate = quantize_data_rate(float(bytes_per_second) * 8)
        except (TypeError, ValueError):
            return None
        self._published_rate = apply_relative_deadband(
            rate,
            getattr(self, "_published_rate", None),
            self._THROUGHPUT_DEADBAND,
            floor=self._THROUGHPUT_FLOOR,
        )
        return self._published_rate


class _FingerprintedCoordinatorEntity(CoordinatorEntity):
    """CoordinatorEntity that suppresses state writes when only volatile fields tick.

    Subclasses set ``_FINGERPRINT_IGNORE`` (a frozenset of field names that
    change every coordinator tick without semantic meaning) and override
    ``_fingerprint_source`` to return the dict whose fingerprint should be
    compared (e.g. the current client/WAN/mesh-node payload).
    """

    _FINGERPRINT_IGNORE: frozenset[str] = frozenset()
    # Volatile keys that must be stripped no matter how a subclass overrides
    # ``_FINGERPRINT_IGNORE`` (the dedicated uptime / last-seen sensors replace
    # it wholesale, which would otherwise drop these again).
    _NEIGHBOUR_VOLATILE: frozenset[str] = frozenset()
    _last_fingerprint: dict[str, Any] | None = None
    _last_available: bool | None = None

    @property
    def _fingerprint_source(self) -> dict[str, Any] | None:
        raise NotImplementedError

    @property
    def available(self) -> bool:
        """Become unavailable (not stale) once our source object disappears.

        Every per-instance entity (mesh node, WAN, crypto map, client) goes
        unavailable when its dict is removed from coordinator data — e.g. the
        user deletes the tunnel or the client ages out.
        """
        return (
            bool(getattr(super(), "available", True))
            and self._fingerprint_source is not None
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        fingerprint = _entity_fingerprint(
            self._fingerprint_source,
            self._FINGERPRINT_IGNORE | self._NEIGHBOUR_VOLATILE,
        )
        # Availability can change while the fingerprinted payload does not —
        # ``ClientEntity`` goes unavailable on a preserved (stale) client
        # snapshot, and that snapshot is byte-identical to the previous tick
        # by definition. Without availability in the dedup key the write is
        # suppressed and the entity stays published as available.
        available = self.available
        # A source that stays gone has nothing new to publish either.
        if (
            (fingerprint is not None or not available)
            and fingerprint == self._last_fingerprint
            and available == self._last_available
        ):
            return
        self._last_fingerprint = fingerprint
        self._last_available = available
        super()._handle_coordinator_update()


def _lookup_by_id(data: dict[str, Any], index_key: str, list_key: str, target: str) -> dict[str, Any] | None:
    """Return the entry matching ``target`` from a coordinator-published index.

    Falls back to a linear scan over ``list_key`` if the O(1) index is
    missing (e.g. first tick before coordinator data is populated, or an
    older test fixture that doesn't pre-populate the index).
    """
    index = data.get(index_key)
    if isinstance(index, dict):
        entry = index.get(target)
        if isinstance(entry, dict):
            return entry
    for item in data.get(list_key, []) or []:
        if isinstance(item, dict) and item.get("id") == target:
            return item
    return None


class ControllerEntity(CoordinatorEntity):
    """Base class for main-router entities."""

    def __init__(
        self,
        coordinator: KeeneticCoordinator,
        entry_id: str,
        title: str,
    ) -> None:
        super().__init__(coordinator)
        self._entry_id = entry_id
        self._title = title

    @property
    def _version_data(self) -> dict[str, Any]:
        return self.coordinator.data.get("system", {}) or {}

    @property
    def _firmware_version(self) -> str | None:
        version = self._version_data

        if version.get("title"):
            return str(version["title"])
        if version.get("release"):
            return str(version["release"])

        ndw4 = version.get("ndw4", {})
        if isinstance(ndw4, dict) and ndw4.get("version"):
            return str(ndw4["version"])

        return None

    @property
    def _model_name(self) -> str | None:
        version = self._version_data

        if version.get("model"):
            return str(version["model"])
        if version.get("description"):
            return str(version["description"])
        if version.get("device"):
            return str(version["device"])
        if version.get("hw_id"):
            return str(version["hw_id"])

        return None

    @property
    def device_info(self) -> DeviceInfo:
        ndns_info = self.coordinator.data.get("ndns", {})
        ndns_domain = None

        if ndns_info:
            name = ndns_info.get("name")
            domain = ndns_info.get("domain")
            if name and domain:
                ndns_domain = f"{name}.{domain}"

        return get_main_device_info(
            self._title,
            self._entry_id,
            self._firmware_version,
            self._model_name,
            host=getattr(self.coordinator.client, "host", None),
            ssl=bool(getattr(self.coordinator.client, "ssl", False)),
            ndns_domain=ndns_domain,
        )


class MeshEntity(_FingerprintedCoordinatorEntity):
    """Base class for Mesh node entities."""

    # These are the keys `api/domains/mesh.py` actually emits per node that
    # move on every poll. The set used to name hyphenated fields (`mem-free`,
    # `rx-bytes`, `last-seen`) that no mesh payload has ever carried, so the
    # one field that really does tick — `memory`, raw used/total bytes —
    # defeated the dedup and every mesh entity wrote state on every tick.
    # Sensors whose own value comes from one of these opt out with
    # `_FINGERPRINT_IGNORE = frozenset()`.
    _FINGERPRINT_IGNORE = frozenset({"uptime", "cpuload", "memory"})

    def __init__(
        self,
        coordinator: KeeneticCoordinator,
        entry_id: str,
        title: str,
        node_cid: str,
    ) -> None:
        super().__init__(coordinator)
        self._entry_id = entry_id
        self._title = title
        self._node_cid = node_cid

    def _mesh_unique_id(self, suffix: str) -> str:
        """Return the entry-scoped unique ID for this mesh entity."""
        return mesh_unique_id(self._entry_id, self._node_cid, suffix)

    @property
    def _fingerprint_source(self) -> dict[str, Any] | None:
        return self._node

    @property
    def _node(self) -> dict[str, Any] | None:
        return find_mesh_node(self.coordinator.data or {}, self._node_cid)

    @property
    def available(self) -> bool:
        return super().available and bool(
            (self.coordinator.data or {}).get("mesh_nodes_fresh", True)
        )

    @property
    def device_info(self) -> DeviceInfo:
        node = self._node
        node_ip = node.get("ip") if node else None

        return get_mesh_device_info(
            self._title,
            self._entry_id,
            self._node,
            self._node_cid,
            host=node_ip,
            ssl=bool(getattr(self.coordinator.client, "ssl", False)),
            fqdn=node.get("fqdn") if node else None,
            parent_device_id=_parent_device_id(self.coordinator),
        )

class WanEntity(_FingerprintedCoordinatorEntity):
    """Base class for per-WAN-interface entities.

    Each WAN is exposed in HA as its own sub-device under the main
    router, so all of its sensors (status, IP, uptime, throughput, ...)
    are grouped together in the UI.
    """

    _FINGERPRINT_IGNORE = frozenset(
        {
            "rx_bytes",
            "tx_bytes",
            "rx_packets",
            "tx_packets",
            "rx_speed_raw",
            "tx_speed_raw",
            "rx_throughput",
            "tx_throughput",
            "_sample_ts",
            "stats_timestamp",
            "uptime",
        }
    )

    def __init__(
        self,
        coordinator: KeeneticCoordinator,
        entry_id: str,
        title: str,
        wan_id: str,
    ) -> None:
        super().__init__(coordinator)
        self._entry_id = entry_id
        self._title = title
        self._wan_id = wan_id

    @property
    def _fingerprint_source(self) -> dict[str, Any] | None:
        return self._wan

    @property
    def _wan(self) -> dict[str, Any] | None:
        return _lookup_by_id(
            self.coordinator.data or {}, "wan_by_id", "wan_interfaces", self._wan_id
        )

    @property
    def device_info(self) -> DeviceInfo:
        wan = self._wan or {}
        return get_wan_device_info(
            title=self._title,
            entry_id=self._entry_id,
            wan_id=self._wan_id,
            description=wan.get("description"),
            iface_type=wan.get("type"),
            role_label=wan.get("role_label"),
            parent_device_id=_parent_device_id(self.coordinator),
        )


class InterfaceEntity(CoordinatorEntity):
    """Base class for generic router interface entities.

    If an interface is also present in ``wan_interfaces`` it is grouped
    under the existing WAN sub-device. Otherwise it gets a lightweight
    interface/VPN sub-device under the router.
    """

    def __init__(
        self,
        coordinator: KeeneticCoordinator,
        entry_id: str,
        title: str,
        iface_id: str,
        label: str | None = None,
        iface_type: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._entry_id = entry_id
        self._title = title
        self._iface_id = iface_id
        self._label = label or iface_id
        self._iface_type = iface_type

    @property
    def _wan(self) -> dict[str, Any] | None:
        return _lookup_by_id(
            self.coordinator.data or {}, "wan_by_id", "wan_interfaces", self._iface_id
        )

    @property
    def device_info(self) -> DeviceInfo:
        wan = self._wan
        if wan is not None:
            return get_wan_device_info(
                title=self._title,
                entry_id=self._entry_id,
                wan_id=self._iface_id,
                description=wan.get("description"),
                iface_type=wan.get("type"),
                role_label=wan.get("role_label"),
                parent_device_id=_parent_device_id(self.coordinator),
            )

        return get_vpn_interface_device_info(
            title=self._title,
            entry_id=self._entry_id,
            iface_id=self._iface_id,
            label=self._label,
            iface_type=self._iface_type,
            parent_device_id=_parent_device_id(self.coordinator),
        )


class CryptoMapEntity(_FingerprintedCoordinatorEntity):
    """Base class for per-`crypto map` site-to-site IPsec entities.

    Each configured crypto map is exposed in HA as its own sub-device
    under the main router, mirroring the per-WAN model.
    """

    _FINGERPRINT_IGNORE = frozenset(
        {
            "rx_bytes",
            "tx_bytes",
            "rx_throughput",
            "tx_throughput",
            "_sample_ts",
        }
    )

    def __init__(
        self,
        coordinator: KeeneticCoordinator,
        entry_id: str,
        title: str,
        cmap_name: str,
    ) -> None:
        super().__init__(coordinator)
        self._entry_id = entry_id
        self._title = title
        self._cmap_name = cmap_name

    @property
    def _fingerprint_source(self) -> dict[str, Any] | None:
        return self._cmap

    @property
    def available(self) -> bool:
        # Failed reads keep the last snapshot for a short grace window only;
        # after that the tunnel's state is unknown, not "as last seen".
        return super().available and bool(
            (self.coordinator.data or {}).get("crypto_maps_fresh", True)
        )

    @property
    def _cmap(self) -> dict[str, Any] | None:
        """Return the current dict for this crypto map, or None if it
        has been removed from the router config since we were created."""
        cmaps = self.coordinator.data.get("crypto_maps") or {}
        if not isinstance(cmaps, dict):
            return None
        entry = cmaps.get(self._cmap_name)
        return entry if isinstance(entry, dict) else None

    @property
    def device_info(self) -> DeviceInfo:
        cmap = self._cmap or {}
        return get_crypto_map_device_info(
            title=self._title,
            entry_id=self._entry_id,
            cmap_name=self._cmap_name,
            remote_peer=cmap.get("remote_peer"),
            parent_device_id=_parent_device_id(self.coordinator),
        )


class ClientEntity(_FingerprintedCoordinatorEntity):
    """Base class for tracked-client entities exposed as their own HA device."""

    # Keenetic's hotspot endpoint refreshes ``last-seen`` (and ``uptime`` for
    # currently-connected clients) on every poll even when nothing else
    # changed. Excluding these from the change-detection fingerprint lets
    # idle/sleeping clients skip the per-tick state-write storm. Both fields
    # are still surfaced on the dedicated uptime / last-seen sensors which
    # subscribe to ``_handle_coordinator_update`` of their own — those
    # sensors define their own native_value from the same coordinator data
    # and HA's own state-bus dedup handles them at the SQLite level.
    # Subclasses that DO surface one of these fields (the dedicated uptime /
    # last-seen sensors) override ``_FINGERPRINT_IGNORE`` directly — that is
    # the attribute the live dedup in ``_handle_coordinator_update`` reads.
    _FINGERPRINT_IGNORE = frozenset({"last-seen", "uptime"})

    def __init__(
        self,
        coordinator: KeeneticCoordinator,
        entry_id: str,
        title: str,
        mac: str,
        label: str,
        initial_ip: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._entry_id = entry_id
        self._title = title
        self._mac = normalize_mac(mac)
        self._label = label
        self._initial_ip = initial_ip

    # The neighbour merge attaches a fresh nested ``neighbour`` dict (with
    # its own last-seen/leasetime/expired counters) plus top-level copies on
    # every fast tick — without excluding them the fingerprint differs every
    # poll for any ARP/ND-known client and the write suppression above does
    # nothing. Meaningful neighbour-derived signals (ip, last-seen,
    # neighbour-wireless) are separate top-level keys and stay fingerprinted.
    _NEIGHBOUR_VOLATILE = frozenset(
        {"neighbour", "neighbour-expired", "neighbour-leasetime"}
    )

    @property
    def _fingerprint_source(self) -> dict[str, Any] | None:
        return self._client

    @property
    def _client(self) -> dict[str, Any] | None:
        return lookup_client(self.coordinator.data or {}, self._mac)

    @property
    def available(self) -> bool:
        """Do not publish preserved client snapshots as current data."""
        return super().available and not bool(
            (self.coordinator.data or {}).get("clients_stale")
        )

    @property
    def device_info(self) -> DeviceInfo:
        client = self._client
        return get_client_device_info(
            entry_id=self._entry_id,
            title=self._title,
            mac=self._mac,
            label=self._label,
            client=client,
            initial_ip=self._initial_ip,
            parent_device_id=_parent_device_id(self.coordinator),
        )

    @property
    def ip_address(self) -> str | None:
        client = self._client
        if client:
            ip = usable_ip(client.get("ip"))
            if ip:
                return ip
        return usable_ip(self._initial_ip)

    @property
    def hostname(self) -> str | None:
        # Precedence here is intentionally name-first; the device-card
        # label uses hostname-first via client_display_name. Keeping the
        # two precedences avoids silently renaming entity attributes for
        # existing users on upgrade.
        client = self._client
        if not client:
            return self._label
        name = client.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
        h = client.get("hostname")
        if isinstance(h, str) and h.strip():
            return h.strip()
        return self._label

    @property
    def is_connected(self) -> bool:
        return is_client_online(self._client)
