"""CPU-only WAN/crypto-map enrichment for coordinator ticks.

These are pure transforms of already-fetched data — no RCI calls — extracted
from ``KeeneticCoordinator._async_update_data_unlocked`` so the two blocks
can be unit-tested directly.
"""

from __future__ import annotations

from typing import Any

from ..utils import coerce_byte_count, first_present, usable_ip, wan_link_is_up
from .derived import counter_rate_bytes_per_second, order_wan_interfaces
from .fetching import OPTIONAL_FETCH_GRACE_ATTEMPTS


def _first_stat_int(stats: dict[str, Any], *keys: str) -> int | None:
    """Return the first usable integer stat, or None for absent/garbage values.

    Booleans are rejected (``int(False) == 0`` would look like a counter
    reset and fabricate a throughput spike on the next real sample).
    """
    value = first_present(stats, *keys, default=None)
    if value is None or isinstance(value, bool):
        return None
    # A non-numeric/garbled sample must stay None (sensor unavailable), NOT
    # collapse to 0 — a fake 0 reads as a TOTAL_INCREASING counter reset and
    # corrupts long-term traffic statistics.
    try:
        return int(value)
    except (OverflowError, TypeError, ValueError):
        return None


def _stamp_ping_check(wan: dict[str, Any], pc: dict[str, Any] | None) -> None:
    """Let the router's ping check, where configured, decide internet access."""
    if pc is not None:
        wan["ping_check"] = pc
        passing = pc.get("passing")
        if passing is True or passing is False:
            wan["internet_access"] = passing
            wan["internet_access_source"] = "ping_check"
        else:
            wan["internet_access_source"] = "heuristic"
    else:
        wan["ping_check"] = None
        wan["internet_access_source"] = "heuristic"


# The only part of a line that a ping-check gap makes uncertain. Route, role
# and address come from the same poll and stay current.
_VERDICT_KEYS = ("internet_access", "internet_access_source", "ping_check")


def resolve_wan_observations(
    wan_by_id: dict[str, dict[str, Any]],
    previous: dict[str, Any],
    *,
    ping_check_failed: bool,
    interfaces_fresh: bool,
) -> dict[str, Any]:
    """Resolve current evidence and carry the last internet verdicts."""
    previous_wans = previous.get("wan_by_id", {})
    previous_gaps = previous.get("_wan_ping_check_gaps", {})
    unmonitored = (
        set(previous.get("_wan_ping_check_unmonitored", ())) if ping_check_failed else set()
    )
    gaps = {}
    fresh_by_id = {}
    for wan_id, wan in wan_by_id.items():
        pc = wan.get("ping_check") or {}
        passing = pc.get("passing")
        if not ping_check_failed and passing is None and pc.get("profile") is None:
            # A successful inventory can establish no binding, including when
            # the only profiles on a line are ignored one-off tests.
            unmonitored.add(wan_id)

        fresh = interfaces_fresh
        if interfaces_fresh and not wan_link_is_up(wan):
            wan["internet_access"] = False
            if wan_id not in unmonitored and (ping_check_failed or passing is not False):
                _stamp_ping_check(wan, None)
        elif interfaces_fresh and not ping_check_failed and passing is None and not usable_ip(wan.get("ip")):
            # The router checks nothing on a line without an address: that is
            # no internet, not a missing verdict.
            wan["internet_access"] = False
        elif wan_id not in unmonitored and (ping_check_failed or passing is None):
            fresh = False
            wan["internet_access"] = None
            prior_gap = previous_gaps.get(wan_id, {})
            held = prior_gap.get("verdict", previous_wans.get(wan_id)) or {}
            gaps[wan_id] = {
                "attempts": min(
                    prior_gap.get("attempts", 0) + 1, OPTIONAL_FETCH_GRACE_ATTEMPTS + 1
                ),
                "verdict": {key: held.get(key) for key in _VERDICT_KEYS}
                if held.get("internet_access") is not None else None,
            }
        fresh_by_id[wan_id] = fresh

    eligible = [wan_id for wan_id, wan in wan_by_id.items() if wan.get("enabled") is not False]
    aggregate_fresh = interfaces_fresh and (
        all(fresh_by_id[wan_id] for wan_id in eligible)
        or any(
            fresh_by_id[wan_id] and wan_by_id[wan_id].get("internet_access") is True
            for wan_id in eligible
        )
    )
    return {
        "wan_observation_fresh": aggregate_fresh,
        "wan_observation_fresh_by_id": fresh_by_id,
        "_wan_ping_check_unmonitored": sorted(unmonitored.intersection(wan_by_id)),
        "_wan_ping_check_gaps": gaps,
    }


# Per-WAN fields that come from ``show/interface/stat`` (medium tier).
_WAN_SAMPLE_KEYS = (
    "rx_bytes",
    "tx_bytes",
    "rx_packets",
    "tx_packets",
    "rx_speed_raw",
    "tx_speed_raw",
    "stats_interface",
    "stats_timestamp",
    "_sample_ts",
    "_rx_bytes_base",
    "_tx_bytes_base",
    "rx_throughput",
    "tx_throughput",
)


def carry_wan_samples(
    wan_interfaces: list[dict[str, Any]],
    ping_check_status: dict[str, Any],
    prev_wan_interfaces: list[dict[str, Any]] | None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Refresh WAN state on a tick that did not re-read interface counters.

    Link, address, default route and ping check are current; counters and
    rates are carried from the previous sample so the next medium tick
    computes its rate over the real interval.
    """
    prev_wan_by_id = {
        prev.get("id"): prev
        for prev in prev_wan_interfaces or []
        if isinstance(prev, dict) and prev.get("id")
    }
    carried: list[dict[str, Any]] = []
    for wan in wan_interfaces:
        wan = dict(wan)
        prev = prev_wan_by_id.get(wan.get("id")) or {}
        for key in _WAN_SAMPLE_KEYS:
            if key in prev:
                wan[key] = prev[key]
        _stamp_ping_check(wan, ping_check_status.get(wan.get("id")))
        carried.append(wan)
    ordered = order_wan_interfaces(carried)
    return ordered, {
        w.get("id"): w for w in ordered if isinstance(w, dict) and w.get("id")
    }


def _rate_from_last_sample(
    wan: dict[str, Any], prev: dict[str, Any], key: str, now_ts: float
) -> float | None:
    """Return the byte rate since the last readable counter.

    A poll may omit one interface while its siblings are readable. The last
    counter then stays as the baseline: a missing one is not an idle line.
    """
    if not prev.get("_sample_ts"):
        base = None
    elif prev.get(key) is not None:
        base = (prev[key], float(prev["_sample_ts"]))
    else:
        base = prev.get(f"_{key}_base")
    if wan[key] is None:
        wan[f"_{key}_base"] = base
        return None
    if base is None:
        return None if prev.get("_sample_ts") else 0.0
    return counter_rate_bytes_per_second(wan[key], base[0], now_ts - base[1])


def enrich_wan_interfaces(
    wan_interfaces: list[dict[str, Any]],
    interface_stats: dict[str, Any] | None,
    ping_check_status: dict[str, Any],
    prev_wan_interfaces: list[dict[str, Any]] | None,
    now_ts: float,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Stamp per-tick stats/throughput/ping-check onto WAN interfaces.

    Mutates each dict in ``wan_interfaces`` in place (matching the previous
    inline behavior) and returns the ordered list plus an id-keyed index.
    """
    prev_wan_by_id: dict[str, dict[str, Any]] = {}
    for prev in prev_wan_interfaces or []:
        pid = prev.get("id")
        if pid:
            prev_wan_by_id[pid] = prev

    for wan in wan_interfaces:
        wan_id = wan.get("id")
        stats = (interface_stats or {}).get(wan_id) or {}
        rx_bytes = coerce_byte_count(_first_stat_int(
            stats,
            "rxbytes",
            "rx-bytes",
            "rx_bytes",
        ))
        tx_bytes = coerce_byte_count(_first_stat_int(
            stats,
            "txbytes",
            "tx-bytes",
            "tx_bytes",
        ))
        wan["rx_bytes"] = rx_bytes
        wan["tx_bytes"] = tx_bytes
        wan["rx_packets"] = _first_stat_int(
            stats,
            "rxpackets",
            "rx-packets",
        )
        wan["tx_packets"] = _first_stat_int(
            stats,
            "txpackets",
            "tx-packets",
        )
        wan["rx_speed_raw"] = _first_stat_int(
            stats,
            "rxspeed",
            "rx-speed",
            "rx_rate",
        )
        wan["tx_speed_raw"] = _first_stat_int(
            stats,
            "txspeed",
            "tx-speed",
            "tx_rate",
        )
        wan["stats_interface"] = stats.get("interface_name") or wan_id
        wan["stats_timestamp"] = stats.get("timestamp")
        wan["_sample_ts"] = now_ts

        # Pending checks and link evidence are resolved together after enrichment.
        _stamp_ping_check(wan, ping_check_status.get(wan_id))

        prev = prev_wan_by_id.get(wan_id) or {}
        wan["rx_throughput"] = _rate_from_last_sample(wan, prev, "rx_bytes", now_ts)
        wan["tx_throughput"] = _rate_from_last_sample(wan, prev, "tx_bytes", now_ts)

    ordered = order_wan_interfaces(wan_interfaces)
    wan_by_id = {
        w.get("id"): w
        for w in ordered
        if isinstance(w, dict) and w.get("id")
    }
    return ordered, wan_by_id


def enrich_crypto_maps(
    crypto_maps: dict[str, dict[str, Any]],
    prev_crypto_maps: dict[str, Any] | None,
    now_ts: float,
    ipsec_status_refresh: bool,
) -> None:
    """Stamp per-tick throughput deltas onto crypto maps, in place.

    Same delta pattern as ``enrich_wan_interfaces``. Counters reset to zero
    whenever a phase2 SA rekeys or the tunnel bounces — the negative-delta
    clamp (in ``counter_rate_bytes_per_second``) keeps throughput sensors
    from spiking to absurd negative values on those events.
    """
    prev_cmap_by_name: dict[str, dict[str, Any]] = {}
    for pname, pentry in (prev_crypto_maps or {}).items():
        if isinstance(pentry, dict):
            prev_cmap_by_name[pname] = dict(pentry)

    for cmap_name, cmap in crypto_maps.items():
        prev_cmap = prev_cmap_by_name.get(cmap_name)
        if not ipsec_status_refresh and prev_cmap:
            cmap["_sample_ts"] = prev_cmap.get("_sample_ts")
            cmap["rx_throughput"] = prev_cmap.get("rx_throughput", 0.0)
            cmap["tx_throughput"] = prev_cmap.get("tx_throughput", 0.0)
            continue

        cmap["_sample_ts"] = now_ts
        if prev_cmap and prev_cmap.get("_sample_ts"):
            dt = now_ts - float(prev_cmap.get("_sample_ts") or 0)
            # Pass raw values: counter_rate rejects None/bool
            # samples itself; pre-coercing None to 0 would
            # fabricate a reset + spike pair.
            cmap["rx_throughput"] = counter_rate_bytes_per_second(
                cmap.get("rx_bytes"),
                prev_cmap.get("rx_bytes"),
                dt,
            )
            cmap["tx_throughput"] = counter_rate_bytes_per_second(
                cmap.get("tx_bytes"),
                prev_cmap.get("tx_bytes"),
                dt,
            )
        else:
            cmap["rx_throughput"] = 0.0
            cmap["tx_throughput"] = 0.0
