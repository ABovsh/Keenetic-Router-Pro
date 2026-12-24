"""One life: a list of plain steps, and the rules that must hold at every moment.

A life is JSON, so it can be stored, shortened, run against an old release or
compared between two versions. A step that makes no sense at its moment is
skipped, so any part of a life is a life again.

The rules rest on one idea. ``truth()`` says what every entity ought to show,
from the router's own state. Then:

* whatever is shown must have been true a moment ago (or say it does not know);
* what has been true for a while, with nothing broken, must be shown;
* what happened must be announced once, and nothing else;
* what a person set stays set, and nothing is set without a person.
"""

from __future__ import annotations

import signal
from collections import Counter, deque
from datetime import datetime
from typing import Any

from .router import HOST, FAMILIES, Client, Router, make_router, second_router
from .world import DOMAIN, Clock, World, run_world

CHUNK = 20.0
# Seconds of processor time that a few virtual ones may take.
STUCK = 60.0
# A poll a minute, its answer, and the moment between two looks of ours.
FAST = 135.0
# Mesh, IPsec and policies are read on every third poll.
SLOW = 280.0
# The firmware check runs once a day.
DAILY = 86400.0 + 1800.0
# The longest pause between two polls after an outage, and the first full one.
RECOVERY = 330.0
# Trouble this short is a hiccup, not an outage.
HICCUP = 100.0
# Trouble this long leaves nothing to show.
OUTAGE = 900.0
# Home Assistant writes its restore data every 15 minutes; a crash loses the rest.
SAVED = 960.0
BOOT_GRACE = 300.0
DEADBAND = 1e8
SILENT = ("unavailable", "unknown", None)
OUTAGE_LOGS = ("Error fetching", "Timeout fetching", "Error communicating", "Unexpected error fetching",
               "Authentication failed", "The router refuses RCI on this address")

CRITICAL = ("show/system", "show/interface", "batch")
# Which reads an entity stands on, besides the critical ones.
SOURCES = {
    "client_": ("show/ip/hotspot/host", "show/ip/neighbour"),
    "connected_clients": ("show/ip/hotspot/host", "show/ip/neighbour"),
    "router_clients": ("show/ip/hotspot/host", "show/ip/neighbour", "show/mws/member"),
    "policy": ("ip/hotspot/host", "ip/policy", "show/ip/hotspot/host", "show/ip/neighbour"),
    "mesh_": ("show/mws/member", "show/ip/hotspot/host"),
    "cmap_": ("show/ipsec", "crypto/map"),
    "connected": ("show/ping-check",),
    "bytes": ("show/interface/stat",),
    "throughput": ("show/interface/stat",),
    "controller_update": ("components/check-update", "show/version"),
    "firmware_update": ("components/check-update", "show/version"),
}


def sources(name: str) -> tuple[str, ...]:
    if name.endswith("_policy"):
        return SOURCES["policy"]
    if name.startswith("wan_"):
        for ending in ("connected", "throughput", "bytes"):
            if name.endswith(ending):
                return SOURCES[ending]
        return ()
    for start, leaves in SOURCES.items():
        if name.startswith(start):
            return leaves
    return ()


class Truth:
    """What one entity ought to show: a set of words, a number or a moment."""

    __slots__ = ("kind", "value", "room", "lag")

    def __init__(self, value: Any, *, kind: str = "word", room: float = 0.0, lag: float = FAST) -> None:
        self.kind, self.value, self.room, self.lag = kind, value, room, lag

    def fits(self, shown: str | None) -> bool:
        if self.kind == "any":
            return True
        if self.value is None:
            return shown in SILENT
        if self.kind == "word":
            return shown == self.value or isinstance(self.value, tuple) and shown in self.value
        try:
            if self.kind == "moment":
                return abs(datetime.fromisoformat(shown).timestamp() - self.value) <= self.room
            return abs(float(shown) - self.value) <= self.room
        except (TypeError, ValueError):
            return False

    def __eq__(self, other) -> bool:
        if not isinstance(other, Truth) or self.kind != other.kind:
            return False
        if self.kind == "word" or self.value is None or other.value is None:
            return self.value == other.value
        # The start of a session, worked out twice, is one value.
        return self.value == other.value or self.kind == "moment" and abs(self.value - other.value) <= 2


def on(value: bool) -> str:
    return "on" if value else "off"


class Trouble:
    """The latest stretch in which one source could not be trusted."""

    def __init__(self, now: float) -> None:
        # Starting up is trouble too: nothing has been read yet.
        self.began, self.ended = now - 1, now

        # Without one good answer since.
        self.solid: float | None = None

    def note(self, now: float, bad: bool) -> None:
        if not bad:
            self.solid = None
            return
        self.solid = self.solid or now
        if now - self.ended > RECOVERY:
            self.began = now
        self.ended = now


class Life:
    """Runs the steps of one life and collects every broken rule."""

    def __init__(self, world: World, plan: dict[str, Any]) -> None:
        self.world, self.plan = world, plan
        self.router: Router = world.router
        self.clock: Clock = world.clock
        self.failures: list[dict[str, Any]] = []
        self.trace: list[list[Any]] = []
        self.snapshots: list[dict[str, Any]] = []
        self.at = -1
        now = self.clock.monotonic()
        self.history: dict[str, deque] = {}
        self.troubles: dict[str, Trouble] = {}
        self.no_answer = Trouble(now)
        self.started = now
        self.seen_changes = self.seen_events = self.seen_commands = 0
        self.shown: dict[str, str] = {}
        self.last: dict[str, str] = {}
        self.known: dict[str, str] = {}
        self.reported: set[tuple[str, str]] = set()
        # Settings a person made, by the router's own name for them.
        self.wanted: dict[tuple[str, str], Any] = {}
        self.held: dict[str, tuple[str, float]] = {}
        # What Home Assistant has been told of, or would tell next.
        self.told_default: Any = "nothing"
        self.told_home: set[str] | None = None
        self.told_new: Counter = Counter()
        self.met: set[str] = set()
        # Bounds of the true outage time Home Assistant could have measured.
        self.down_low: Counter = Counter()
        self.down_high: Counter = Counter()
        self.down_since: dict[str, float | None] = {}
        self.down_lately: dict[str, float] = {}
        self.down_shown: dict[str, float] = {}
        self.outages: Counter = Counter()
        self.crashes = 0
        self.first_name = now
        self.writes: dict[str, deque] = {}
        self.quiet_from = now
        self.signed_in = self.router.sign_ins
        self.expired_at: float | None = None

    # -- notes

    def say(self, *what: Any) -> None:
        self.trace.append([self.clock.minutes, *what])

    def fail(self, kind: str, *detail: Any) -> None:
        # The same rule broken by the same thing is told once.
        key = (kind, str(detail[0]) if detail else "")
        if key in self.reported:
            return
        self.reported.add(key)
        self.failures.append({
            "kind": kind, "minute": self.clock.minutes, "step": self.at, "detail": list(detail),
        })
        self.say("FAIL", kind, *detail)

    # -- the truth, entity by entity

    def truth(self) -> dict[str, Truth]:
        router = self.router
        up = router.services
        default = router.default
        home = {mac for mac in router.present}
        found: dict[str, Truth] = {
            "default_route": Truth(default or "no_route"),
            "uptime": Truth(self.at_time(router.power_from), kind="moment", room=90),
            "connected_clients_v2": Truth(len(home), kind="number"),
            "controller_update": Truth(on(router.offer is not None), lag=DAILY),
            "firmware_update": Truth(on(router.offer is not None), lag=DAILY),
        }
        for line in router.lines.values():
            found |= self.line_truth(line, up, default)
        for ap in list(router.aps)[:2]:
            found[f"wifi_{ap}"] = Truth(on(router.is_up(ap)))
        for name in router.vpns:
            found[f"vpn_{name}"] = Truth(on(router.is_up(name)))
        for mac in self.plan["tracked"]:
            found |= self.client_truth(mac, up)
        if self.plan.get("sensors", "full") != "full":
            found = {name: truth for name, truth in found.items()
                     if not (name.startswith("client_") and name.endswith("_ip"))}
        if not self.reads_clients:
            del found["connected_clients_v2"]
        for tunnel in router.tunnels.values():
            name, works = f"cmap_{tunnel.name}_", router.tunnel_up(tunnel)
            found[name + "connected"] = Truth(on(works), lag=SLOW)
            found[name + "enabled"] = Truth(on(tunnel.name not in router.running["tunnels_off"]), lag=SLOW)
            state = "PHASE2_ESTABLISHED" if works else ("CONNECTING", "UNDEFINED", "DOWN")
            found[name + "state"] = Truth(state, lag=SLOW)
        for node in router.nodes.values():
            name = f"mesh_{node.cid.replace('-', '_')}_"
            found[name + "connect_v2"] = Truth(on(node.online and default is not None), lag=SLOW)
            found[name + "update_v2"] = Truth(on(node.firmware != node.offered), lag=SLOW)
            found[name + "firmware_update_v2"] = Truth(on(node.firmware != node.offered), lag=SLOW)
            settled = node.online and self.clock.monotonic() - node.booted > 600
            found[name + "uptime_v2"] = Truth(
                self.at_time(node.booted), kind="moment" if settled else "any", room=120, lag=SLOW,
            )
        return found

    @property
    def reads_clients(self) -> bool:
        """Nobody tracked and no sensors asked for: the devices are not read at all."""
        return bool(self.plan["tracked"]) or self.plan.get("sensors", "full") != "off"

    def at_time(self, monotonic: float) -> float:
        return self.clock.time() - (self.clock.monotonic() - monotonic)

    def line_truth(self, line, up: bool, default: str | None) -> dict[str, Truth]:
        router, name = self.router, f"wan_{line.id}_"
        passing = router.passing(line)
        if not (up and line.linked):
            works: Any = "off"
        elif not line.checked:
            works = on(line.addressed)
        elif passing is None:
            works = ("on", "off", *SILENT)  # the router has no verdict yet
        else:
            works = on(passing and line.addressed)
        if line.addressed and up:
            rate = line.rate * 8 if line.id == default and line.provider else 0.0
            counters = {
                "rx_bytes": Truth(line.rx, kind="number", room=DEADBAND + 1e6 + line.rate * FAST),
                "tx_bytes": Truth(line.tx, kind="number", room=DEADBAND + 1e6 + line.rate * FAST),
                "rx_throughput": Truth(rate, kind="number", room=max(520_000.0, 0.15 * rate)),
                "uptime": Truth(self.at_time(line.up_since or self.clock.monotonic()), kind="moment", room=90),
                "public_ip": Truth(line.address),
            }
        else:
            counters = {"public_ip": Truth(None), "uptime": Truth(None)}
            still = Truth(0, kind="any") if line.linked else Truth(None)  # after a boot: a true 0
            counters |= dict.fromkeys(("rx_bytes", "tx_bytes", "rx_throughput"), still)
        found = {name + key: value for key, value in counters.items()}
        found[name + "connected"] = Truth(works)
        found[name + "enabled_switch"] = Truth(on(router.is_up(line.id)))
        return found

    def client_truth(self, mac: str, up: bool) -> dict[str, Truth]:
        router, name = self.router, f"client_{mac}"
        client = router.clients[mac]
        policy = router.policy(mac)
        chosen = "Blocked" if router.blocked(mac) else (
            router.running["policies"].get(policy, policy) if policy else "Default"
        )
        return {
            name: Truth("home" if client.here else "not_home"),
            f"{name}_ip": Truth(client.ip),
            f"{name}_policy": Truth("Deny (Blocked)" if chosen == "Blocked" else chosen, lag=SLOW),
            f"{name}_rate_limit": Truth(router.running["shapes"].get(mac, 0), kind="number"),
        }

    # -- what is broken now

    def note_troubles(self) -> None:
        now, router = self.clock.monotonic(), self.router
        self.note_shut()
        everything = (
            not self.world.loaded or not router.answers or not router.services or router.latency > 5
            or router.lost_replies or router.locked_down or router.password_changed
            or any(leaf in router.broken for leaf in CRITICAL)
        )
        self.troubles.setdefault("all", Trouble(now)).note(now, everything)
        self.no_answer.note(now, not router.answers or router.lost_replies)
        for leaf in {leaf for leaves in SOURCES.values() for leaf in leaves}:
            broken = leaf in router.broken or (
                leaf == "show/ip/hotspot/host" and "ip/hotspot/host" in router.broken
            )
            self.troubles.setdefault(leaf, Trouble(now)).note(now, broken)

    def trouble(self, name: str) -> tuple[float, float]:
        """(began, ended) of the last trouble that concerns this entity."""
        own = [self.troubles["all"], *(self.troubles[leaf] for leaf in sources(name))]
        ended = max(trouble.ended for trouble in own)
        began = min(trouble.began for trouble in own if ended - trouble.ended <= RECOVERY)
        return began, ended

    # -- time

    async def run(self, seconds: float) -> None:
        end = self.clock.monotonic() + seconds
        while self.clock.monotonic() < end - 1e-6:
            # Seconds that take no time here; an endless loop would never end.
            signal.setitimer(signal.ITIMER_PROF, STUCK)
            await self.world.sleep(min(CHUNK, end - self.clock.monotonic()))
            self.observe()

    def remember(self) -> None:
        now = self.clock.monotonic()
        for name, truth in self.truth().items():
            past = self.history.setdefault(name, deque())
            if not past or past[-1][1] != truth:
                past.append((now, truth))
            while len(past) > 2 and past[1][0] < now - 7200:
                past.popleft()

    def observe(self) -> None:
        self.note_troubles()
        self.remember()
        self.watch_downtime()
        self.watch_writes()
        self.watch_events()
        self.watch_commands()
        if self.world.loaded:
            self.watch_states()
            self.watch_sign_in()

    # -- rules

    def recently(self, name: str, back: float) -> list[Truth]:
        """Everything that was true at some moment since ``back``."""
        past = self.history.get(name, ())
        found = []
        for index, (since, truth) in enumerate(past):
            until = past[index + 1][0] if index + 1 < len(past) else float("inf")
            if until >= back:
                found.append(truth)
        return found

    def watch_writes(self) -> None:
        """Whatever is shown was true a moment ago; a wrong moment starts automations."""
        changes = self.world.changes[self.seen_changes:]
        self.seen_changes = len(self.world.changes)
        for when, name, state in changes:
            if name in self.plan.get("follow", ()) or "*" in self.plan.get("follow", ()):
                self.say("shows", name, state and state.state)
            if state is None or name.startswith("second:"):
                continue
            shown = state.state
            self.count_write(name, when)
            was, self.last[name] = self.last.get(name), shown
            if state.attributes.get("restored") or shown in SILENT:
                continue
            before, self.shown[name] = self.shown.get(name), shown
            if name.endswith("_throughput") and shown == "0.0" and was in SILENT:
                continue  # by design: no rate before the second sample
            if name in ("controller_update", "firmware_update"):
                self.watch_offer(name, before, shown)
                continue
            if name not in self.history:
                continue
            began, ended = self.trouble(name)
            lag = self.history[name][-1][1].lag
            # During trouble and just after it, what held before it may still show.
            back = began - lag if when - ended <= RECOVERY else when - lag
            truths = self.recently(name, back)
            if not any(truth.fits(shown) for truth in truths) and not self.between(name, truths, shown):
                self.fail(f"never true: {self.kind_of(name)}", name, shown, self.tell(truths[-1]))

    @staticmethod
    def between(name: str, truths: list[Truth], shown: str) -> bool:
        """A rate or counter measured across a change lies between the two."""
        numbers = [truth for truth in truths if truth.kind == "number" and truth.value is not None]
        if name.endswith("_throughput") and len(truths) > 1:
            numbers.append(Truth(0.0, kind="number"))  # the line was up for a part of the time
        try:
            value = float(shown)
        except ValueError:
            return False
        return len(numbers) > 1 and (
            min(t.value - t.room for t in numbers) <= value <= max(t.value + t.room for t in numbers)
        )

    @staticmethod
    def tell(truth: Truth) -> Any:
        return truth.value if truth.kind != "moment" or truth.value is None else round(truth.value)

    def kind_of(self, name: str) -> str:
        """The entity without its owner, so one bug is one kind of failure."""
        for owner in (
            *(f"wan_{line}_" for line in self.router.lines), *(f"client_{mac}_" for mac in self.router.clients),
        ):
            if name.startswith(owner):
                return owner.split("_", 1)[0] + " " + name.removeprefix(owner)
        if name.startswith("client_"):
            return "presence"
        for start in ("cmap_", "mesh_"):
            if name.startswith(start):
                for owner in (*self.router.tunnels, *(cid.replace("-", "_") for cid in self.router.nodes)):
                    name = name.replace(f"{start}{owner}_", start[:-1] + " ")
                return name
        return name.split("_", 1)[0] + " switch" if name.startswith(("wifi_", "vpn_")) else name

    def watch_offer(self, name: str, before: str | None, shown: str) -> None:
        """A firmware offer, once known, stands until it is installed."""
        if shown == "off" and before == "on" and self.router.offer is not None:
            self.fail("a known firmware offer was forgotten", name)
        if shown == "on" and not any(truth.fits("on") for truth in self.recently(name, self.clock.monotonic() - DAILY)):
            self.fail("offered a firmware that does not exist", name)

    def watch_states(self) -> None:
        now = self.clock.monotonic()
        entities = self.world.entities()
        for name, past in self.history.items():
            since, truth = past[-1]
            began, ended = self.trouble(name)
            state = entities.get(name)
            shown = state.state if state else None
            silent = shown in SILENT
            fits = truth.fits(shown)
            calm = now - ended
            if name.startswith("mesh_") and self.extenders_unread:
                continue
            if calm > truth.lag and calm > RECOVERY and now - since > truth.lag:
                if truth.kind != "word" and truth.value is not None and not fits and not silent:
                    # A steady clock or counter: compare with a moment ago too.
                    fits = any(t.fits(shown) for t in self.recently(name, now - truth.lag))
                if not fits:
                    kind = "missing" if state is None else "silent though all is well" if silent else "wrong"
                    self.fail(f"{kind}: {self.kind_of(name)}", name, shown, self.tell(truth))
            elif silent and now - began < HICCUP and not self.shut_out and self.router.uptime > 600 and name != "default_route" and began - self.started > RECOVERY and (
                state is not None and self.spoke_before(name, began) and not name.startswith("client_")
                and not name.endswith(("bytes", "throughput", "clients_v2")) and not truth.fits(None)
            ):
                self.fail(f"silent after one missed answer: {self.kind_of(name)}", name)
            elif not silent and self.deaf_for(name) > OUTAGE and now - self.started > OUTAGE:
                self.fail(f"old news after an outage: {self.kind_of(name)}", name, shown)
        self.watch_observation(entities)
        self.watch_strangers(entities)
        self.watch_second(entities)
        self.watch_held(entities)

    def spoke_before(self, name: str, began: float) -> bool:
        """It had a value to lose, true before the trouble as well."""
        return name in self.shown and all(not t.fits(None) for t in self.recently(name, began - SLOW))

    def deaf_for(self, name: str) -> float:
        """How long there has been nothing at all to show for this entity."""
        since = [self.no_answer.solid]
        # A setting or an offer seen once stands; a measurement does not.
        if not name.endswith(("_policy", "_update", "_enabled")):
            since += [
                self.troubles[leaf].solid for leaf in sources(name)[:1]
                if self.router.broken.get(leaf) in ("503", "inline")
            ]
        if name.endswith("_connected") and any(
            name == f"wan_{line.id}_connected" and not (line.checked and line.addressed)
            for line in self.router.lines.values()
        ):
            since = since[:1]
        began = min((moment for moment in since if moment is not None), default=None)
        return 0.0 if began is None else self.clock.monotonic() - began

    def watch_observation(self, entities: dict) -> None:
        """How the router is doing is said even when nothing else can be."""
        state = entities.get("router_observation")
        if state is None:
            return
        trouble, now = self.troubles["all"], self.clock.monotonic()
        away = not self.router.answers
        self.gone_since = (self.gone_since or now) if away else None
        if away and now - self.gone_since > OUTAGE and state.state != "unreachable" and now - self.started > OUTAGE:
            self.fail("a router that is gone is not called unreachable", state.state)
        if now - trouble.ended > RECOVERY and state.state != "current":
            self.fail("a router that answers is not called current", state.state)

    gone_since: float | None = None

    @property
    def shut_out(self) -> bool:
        """An answer that says there is nothing to show: it is not waited out."""
        return self.clock.monotonic() - self.shut_lately < FAST

    def note_shut(self) -> None:
        router = self.router
        if router.password_changed or router.locked_down or any(
            # By design: an empty system or interface table ends the refresh.
            router.broken.get(leaf) in ("empty", "garbage") for leaf in ("show/system", "show/interface")
        ):
            self.shut_lately = self.clock.monotonic()

    shut_lately = float("-inf")

    def watch_strangers(self, entities: dict) -> None:
        """One extender is one device, whatever the router calls it for a moment."""
        if self.extenders_unread:
            return
        nodes = tuple(f"mesh_{cid.replace('-', '_')}_" for cid in self.router.nodes)
        for name in entities:
            if name.startswith("mesh_") and name != "mesh_system_state" and not name.startswith(nodes):
                self.fail("an extender appeared twice", name)

    def watch_second(self, entities: dict) -> None:
        """Nothing that happens to one router concerns the other."""
        if len(self.world.routers) < 2 or self.clock.monotonic() - self.started < RECOVERY:
            return
        shown = [state.state for name, state in entities.items() if name.startswith("second:wan_") and name.endswith("_connected")]
        if shown != ["on"]:
            self.fail("the other router suffered", *shown)

    def watch_events(self) -> None:
        """What is announced has happened, once."""
        now = self.clock.monotonic()
        events = self.world.events[self.seen_events:]
        self.seen_events = len(self.world.events)
        for when, name, data in events:
            self.say("event", name, *(str(data.get(k)) for k in ("mac", "from", "to") if k in data))
            if name == "wan_failover":
                self.watch_failover(when, data)
            elif name == "new_device":
                self.told_new[data["mac"]] += 1
                if self.told_new[data["mac"]] > 1 or data["mac"] in self.met:
                    self.fail("an old device announced as new", data["mac"])
            else:
                self.watch_move(when, name, data["mac"])
        began, ended = self.trouble("client_")
        calm = min(now - ended, now - self.troubles["all"].ended)
        if not self.world.loaded or calm < RECOVERY:
            return
        if self.told_default == "nothing":
            self.told_default = self.router.default
        steady = self.history["default_route"][-1]
        if now - steady[0] > FAST and self.told_default != self.router.default:
            self.fail("a failover went unannounced", str(self.told_default), str(self.router.default))
            self.told_default = self.router.default
        if self.reads_clients:
            self.watch_missed_moves(now)

    @property
    def move_lag(self) -> float:
        """Without a use for the devices they are read only with the extenders."""
        return FAST if self.reads_clients else SLOW

    def watch_failover(self, when: float, data: dict[str, Any]) -> None:
        origin, to = data["from"], data["to"]
        began, ended = self.troubles["all"].began, self.troubles["all"].ended
        back = (began if when - ended <= RECOVERY else when) - FAST
        past = self.router.default_history
        held = [
            line for index, (since, line) in enumerate(past)
            if (past[index + 1][0] if index + 1 < len(past) else when) >= back and since <= when
        ]
        if to not in held or origin == to:
            self.fail("announced a failover that never was", origin, to)
        elif self.told_default not in ("nothing", origin):
            self.fail("announced a failover from the wrong line", origin, self.told_default)
        self.told_default = to

    def watch_move(self, when: float, name: str, mac: str) -> None:
        home = name == "client_connected"
        if self.told_home is None:
            self.told_home = set()
        client = self.router.clients.get(mac)
        if client is None:
            return  # an extender
        began, ended = self.trouble("client_")
        back = (began if when - ended <= RECOVERY else when) - self.move_lag
        moved = any(m == mac and h == home and since >= back for since, m, h in self.router.moves)
        if not moved:
            self.fail(f"announced a device {'arriving' if home else 'leaving'} that never did", mac)
        (self.told_home.add if home else self.told_home.discard)(mac)

    def watch_missed_moves(self, now: float) -> None:
        """Whoever has been here, or gone, for a while was announced so."""
        home = self.router.present
        if self.told_home is None or self.told_since < self.troubles["all"].ended:
            if now - max([since for since, *_ in self.router.moves] or [0.0]) > FAST:
                # The first readable moment of this life: known without a word.
                self.told_home, self.told_since = set(home), now
                self.met |= {mac for mac, c in self.router.clients.items() if c.here or c.registered}
            return
        for mac, client in self.router.clients.items():
            if now - client.since > FAST and (mac in home) != (mac in self.told_home):
                self.fail(f"a device {'arrived' if mac in home else 'left'} unannounced", mac)
                (self.told_home.add if mac in home else self.told_home.discard)(mac)
            if mac not in self.met and mac in home and now - client.since > FAST:
                if not self.told_new[mac]:
                    self.fail("a new device went unannounced", mac)
                self.met.add(mac)

    told_since = float("-inf")

    def watch_commands(self, *, by_person: bool = False) -> None:
        commands = self.router.commands[self.seen_commands:]
        self.seen_commands = len(self.router.commands)
        for _when, command in commands:
            self.say("command", command)
            if not by_person:
                self.fail("uninvited command", command)

    def watch_held(self, entities: dict) -> None:
        """A control just used stays where it was put."""
        now = self.clock.monotonic()
        for name, (value, when) in list(self.held.items()):
            truth = self.history[name][-1][1] if name in self.history else None
            if now - when > 400 or truth is None or not truth.fits(value) or self.trouble(name)[1] >= when - 1:
                del self.held[name]
                continue
            state = entities.get(name)
            if state is not None and not truth.fits(state.state):
                del self.held[name]
                self.fail(f"jumped back: {self.kind_of(name)}", name, state.state, value)

    def watch_sign_in(self) -> None:
        """The password is asked for when it is wrong, and only then."""
        router, now = self.router, self.clock.monotonic()
        asking = any(
            flow["context"].get("source") == "reauth" and flow["context"].get("entry_id") == "sim"
            for flow in self.world.hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        )
        if asking and not router.password_changed:
            self.fail("asked for a password that is right")
        self.wrong_from = (self.wrong_from or now) if router.password_changed and router.answers else None
        if self.wrong_from and now - self.wrong_from > RECOVERY + 120 and not asking:
            self.fail("never asked for the new password")
        lately = [when for when in router.refusals if now - when < 180]
        if len(lately) > 4:
            self.fail("too many refused sign-ins", len(lately))
        if self.expired_at is not None and now - self.expired_at > FAST:
            if router.sign_ins - self.signed_in > 1:
                self.fail("signed in more than once for one expired session", router.sign_ins - self.signed_in)
            self.expired_at = None

    wrong_from: float | None = None
    extenders_unread = False

    def count_write(self, name: str, when: float) -> None:
        self.writes.setdefault(name, deque()).append(when)

    def watch_noise(self) -> None:
        """An hour in which nothing happens writes next to nothing."""
        now = self.clock.monotonic()
        if now - max(self.quiet_from, max(t.ended for t in self.troubles.values()) + RECOVERY) < 3600:
            return
        for name, times in self.writes.items():
            count = sum(when > now - 3600 for when in times)
            if count > 14:
                self.fail(f"writes on every poll: {self.kind_of(name)}", name, count)

    # -- downtime: a total people compare providers by

    def watch_downtime(self) -> None:
        """Bound what a perfect observer of the same polls would have counted."""
        now, router = self.clock.monotonic(), self.router
        trouble = self.troubles["all"], self.troubles["show/ping-check"]
        readable = self.world.loaded and all(now - t.ended > 30 for t in trouble)
        up = router.uptime >= BOOT_GRACE
        down = {}
        for line in router.lines.values():
            verdict = router.passing(line) if line.addressed else False
            down[line.id] = line.enabled and verdict is False
        eligible = [line for line in router.lines.values() if line.enabled]
        down["all"] = bool(eligible) and all(down[line.id] for line in eligible)
        step = now - self.measured
        self.measured = now
        for name, is_down in down.items():
            if is_down and self.down_since.get(name) is None:
                self.down_since[name] = now
                self.outages[name] += 1
            elif not is_down:
                self.down_since[name] = None
            if is_down:
                self.down_lately[name] = now
            settled = all(now - t.ended > RECOVERY for t in trouble)
            if is_down and settled and up and router.uptime > BOOT_GRACE + FAST and now - self.down_since[name] > FAST:
                self.down_low[name] += step
            if self.world.loaded and now - self.down_lately.get(name, -1e9) <= FAST and (
                router.uptime >= BOOT_GRACE - 30 or router.uptime <= FAST  # the poll that spans the reboot
            ):
                self.down_high[name] += step
        if self.world.loaded and readable:
            self.compare_downtime(now)

    measured = 0.0

    def compare_downtime(self, now: float) -> None:
        for name in (*self.router.lines, "all"):
            entity = "wan_downtime" if name == "all" else f"wan_{name}_downtime"
            state = self.world.entities().get(entity)
            try:
                seconds = float(state.state) * {"h": 3600, "min": 60, "s": 1}[state.attributes["unit_of_measurement"]]
            except (AttributeError, KeyError, ValueError):
                continue
            running = self.down_since.get(name) is not None or now - self.down_lately.get(name, -1e9) < RECOVERY
            lost = self.crashes * (SAVED + FAST)
            if seconds > self.down_high[name] + 30:
                self.fail("counted downtime that never was", entity, round(seconds), round(self.down_high[name]))
            elif not running and seconds < self.down_low[name] - lost - 30:
                self.fail("lost downtime", entity, round(seconds), round(self.down_low[name]))
            elif seconds < self.down_shown.get(name, 0) - lost - 30:
                self.fail("downtime went back", entity, round(seconds), round(self.down_shown[name]))
            self.down_shown[name] = seconds

    # -- steps

    async def step(self, name: str, *args: Any) -> None:
        action = getattr(self, f"do_{name}")
        self.say(name, *args)
        if name not in ("wait", "before_poll", "mid_poll"):
            self.quiet_from = self.clock.monotonic()
        await action(*args)
        self.router.tick()
        self.note_troubles()
        self.remember()

    async def do_wait(self, seconds: float) -> None:
        await self.run(seconds)
        if self.world.loaded:
            self.watch_noise()

    async def do_before_poll(self) -> None:
        """Until a second before the next poll: what happens now is seen at once."""
        if self.world.loaded:
            await self.world.until_polled()
            self.observe()
            await self.run(57)

    async def do_mid_poll(self) -> None:
        """Into the middle of a poll: half of it sees the old world."""
        if self.world.loaded:
            await self.world.until_polled()

    # The lines.

    def line(self, index: int):
        lines = list(self.router.lines.values())
        return lines[index % len(lines)]

    async def do_cable(self, index: int, there: bool) -> None:
        self.line(index).cable = there

    async def do_lease(self, index: int, there: bool) -> None:
        self.line(index).lease = there

    async def do_provider(self, index: int, works: bool) -> None:
        self.line(index).provider = works

    async def do_rate(self, index: int, rate: float) -> None:
        self.line(index).rate = float(rate)

    async def do_peer(self, there: bool) -> None:
        for tunnel in self.router.tunnels.values():
            tunnel.peer_up = there

    # The devices.

    def mac(self, index: int) -> str:
        return list(self.router.clients)[index % len(self.router.clients)]

    async def do_arrive(self, index: int) -> None:
        self.router.move(self.mac(index), True)

    async def do_leave(self, index: int) -> None:
        self.router.move(self.mac(index), False)

    async def do_visitor(self, number: int) -> None:
        """Someone new, or the same visitor again."""
        mac = f"02:00:00:00:01:{number:02x}"
        if mac not in self.router.clients:
            self.router.clients[mac] = Client(
                mac, f"visitor{number}", f"192.0.2.{30 + number}", home=False, registered=False,
            )
        self.router.move(mac, True)

    async def do_roam(self, index: int) -> None:
        client = self.router.clients[self.mac(index)]
        other = {"WifiMaster0/AccessPoint0": "WifiMaster1/AccessPoint0"}
        client.ap = other.get(client.ap, "WifiMaster0/AccessPoint0")

    async def do_second_address(self, index: int, there: bool) -> None:
        self.router.clients[self.mac(index)].old_address = there

    # The extender.

    def node(self):
        return next(iter(self.router.nodes.values()), None)

    async def do_node(self, online: bool) -> None:
        if self.node():
            self.node().online = online

    async def do_node_boots(self) -> None:
        if self.node():
            self.node().booted = self.clock.monotonic()

    async def do_node_offer(self) -> None:
        if self.node():
            self.node().offered = "5.2.9"

    async def do_node_install(self) -> None:
        if self.node() and self.node().offered != self.node().firmware:
            await self.press(f"mesh_{self.node().cid.replace('-', '_')}_firmware_update_v2")

    # Settings, from Home Assistant and from the router's own page.

    def controls(self) -> list[tuple[str, str]]:
        """(entity, the router's name) of every switch."""
        router = self.router
        return [
            *((f"wan_{line}_enabled_switch", line) for line in router.lines),
            *((f"wifi_{ap}", ap) for ap in list(router.aps)[:2]),
            *((f"vpn_{vpn}", vpn) for vpn in router.vpns),
            *((f"cmap_{tunnel}_enabled", tunnel) for tunnel in router.tunnels),
        ]

    def set_running(self, own: str, value: bool) -> None:
        where = "tunnels_off" if own in self.router.tunnels else "down"
        kept = [name for name in self.router.running[where] if name != own]
        self.router.running[where] = kept if value else [*kept, own]
        self.router.saved[where] = list(self.router.running[where])

    async def do_web_switch(self, index: int, value: bool) -> None:
        entity, own = self.controls()[index % len(self.controls())]
        self.set_running(own, value)
        self.held.pop(entity, None)
        self.wanted[("switch", own)] = value

    async def do_switch(self, index: int, value: bool) -> None:
        entity, own = self.controls()[index % len(self.controls())]
        await self.use(entity, value, ("switch", own), value)

    POLICIES = ("Default", "Work", "Kids", "Blocked")

    async def do_policy(self, index: int, option: str) -> None:
        mac = self.plan["tracked"][index % len(self.plan["tracked"])] if self.plan["tracked"] else None
        if mac is None or mac not in self.router.clients:
            return
        entity = f"client_{mac}_policy"
        state = self.world.entities().get(entity)
        if state is None:
            return
        label = option
        if option == "Blocked":
            label = next((o for o in state.attributes.get("options", ()) if o.startswith("Deny")), None)
        if label not in state.attributes.get("options", ()):
            return
        before = self.router.blocked(mac)
        # A device that is away has no row to choose for on some firmware.
        said = await self.use(entity, label, ("policy", mac), option)
        if said and before and not self.router.blocked(mac):
            self.fail("a blocked device was let in", mac, option)

    async def do_web_policy(self, index: int, option: str) -> None:
        if not self.plan["tracked"]:
            return
        mac = self.plan["tracked"][index % len(self.plan["tracked"])]
        host = {"access": "deny"} if option == "Blocked" else {"access": "permit"}
        if option in ("Work", "Kids"):
            host["policy"] = {"Work": "Policy0", "Kids": "Policy1"}[option]
        for config in (self.router.running, self.router.saved):
            config["hosts"][mac] = dict(host)
        self.held.pop(f"client_{mac}_policy", None)
        self.wanted[("policy", mac)] = option

    async def do_limit(self, index: int, kbps: int) -> None:
        if self.plan["tracked"]:
            mac = self.plan["tracked"][index % len(self.plan["tracked"])]
            await self.use(f"client_{mac}_rate_limit", kbps, ("limit", mac), kbps)

    async def do_web_limit(self, index: int, kbps: int) -> None:
        if self.plan["tracked"]:
            mac = self.plan["tracked"][index % len(self.plan["tracked"])]
            for config in (self.router.running, self.router.saved):
                config["shapes"].pop(mac, None)
                if kbps:
                    config["shapes"][mac] = kbps
            self.held.pop(f"client_{mac}_rate_limit", None)
            self.wanted[("limit", mac)] = kbps

    def setting(self, key: tuple[str, str]) -> Any:
        """What the router runs with now."""
        kind, own = key
        router = self.router
        if kind == "switch":
            return own not in router.running["tunnels_off" if own in router.tunnels else "down"]
        if kind == "limit":
            return router.running["shapes"].get(own, 0)
        policy = router.policy(own)
        return "Blocked" if router.blocked(own) else router.running["policies"].get(policy, "Default")

    async def use(self, entity: str, value: Any, key: tuple[str, str], wanted: Any) -> str | None:
        """One control used by a person, and whether it did what it says."""
        router, before = self.router, self.setting(key)
        healthy = self.clock.monotonic() - self.trouble(entity)[1] > RECOVERY and router.refuse_commands is None
        said = await self.world.call(entity, value)
        self.router.tick()
        self.note_troubles()
        self.watch_commands(by_person=True)
        self.say("used", entity, value, said)
        if said is None and router.refuse_commands is None:
            if self.setting(key) != wanted:
                self.fail(f"accepted and not done: {self.kind_of(entity)}", entity, wanted, self.setting(key))
            self.wanted[key] = wanted
            self.held[entity] = (str(value) if not isinstance(value, bool) else on(value), self.clock.monotonic())
        elif said is None and router.refuse_commands != "save" and self.setting(key) != wanted:
            self.fail(f"a refusal went unsaid: {self.kind_of(entity)}", entity, wanted)
        elif healthy and said != "unavailable":
            self.fail(f"refused though all is well: {self.kind_of(entity)}", entity, said)
        if said is not None:
            self.wanted.pop(key, None)
        del before
        return said

    async def press(self, entity: str) -> str | None:
        said = await self.world.call(entity)
        self.router.tick()
        self.watch_commands(by_person=True)
        self.say("used", entity, said)
        return said

    # Firmware.

    async def do_offer(self) -> None:
        self.router.offer = "5.2.9"

    async def do_install(self) -> None:
        """The person waits for the end of it, as the dialog does."""
        router = self.router
        if router.offer is None or self.world.value("firmware_update") != "on":
            return
        version = router.offer
        said = await self.press("firmware_update")
        self.troubles["all"].note(self.clock.monotonic(), True)  # it was rebooting meanwhile
        if said is None and router.title != version:
            self.fail("called an installation finished before it was", version, router.title)
        elif said and router.title == version and "unavailable" not in said:
            self.fail("called a finished installation failed", said)

    # Trouble.

    async def do_break(self, leaf: str, how: str) -> None:
        self.router.broken[leaf] = how
        self.router.broken_from[leaf] = self.clock.monotonic()

    async def do_mend(self) -> None:
        self.router.broken.clear()

    async def do_net(self, there: bool) -> None:
        self.router.net = there

    async def do_power(self, there: bool) -> None:
        if self.router.powered and not there:
            self.router.powered = False
        elif there and not self.router.powered:
            self.router.powered = True
            self.router.reboot()
            self.after_boot()

    async def do_reboot(self) -> None:
        self.router.reboot()
        self.after_boot()

    async def do_reboot_button(self) -> None:
        if await self.press("reboot_button") is None:
            self.after_boot()

    def after_boot(self) -> None:
        """What a person set is there after a reboot too."""
        for key, value in self.wanted.items():
            if self.setting(key) != value:
                self.fail(f"a reboot lost a setting: {key[0]}", key[1], value, self.setting(key))
        self.wanted.clear()
        self.held.clear()

    async def do_slow(self, seconds: float) -> None:
        self.router.latency = seconds

    async def do_lose_replies(self, lost: bool) -> None:
        self.router.lost_replies = lost

    async def do_expire(self) -> None:
        """The router forgets its sessions, as after an idle hour."""
        self.router.sessions.clear()
        self.expired_at, self.signed_in = self.clock.monotonic(), self.router.sign_ins

    async def do_refuse(self, what: str | None) -> None:
        self.router.refuse_commands = what

    async def do_batch(self, works: bool) -> None:
        self.router.model.batch = works

    async def do_lockdown(self, closed: bool) -> None:
        self.router.locked_down = closed

    async def do_password(self, right: bool) -> None:
        """Changed on the router, or put back."""
        self.router.password_changed = not right
        if not right:
            self.router.sessions.clear()
        elif self.world.hass is not None:
            await self.world.stop()
            await self.do_start()

    # Home Assistant itself.

    async def do_reload(self) -> None:
        if self.world.hass is not None:
            await self.world.reload()
            self.new_life()

    async def do_reload_second(self) -> None:
        if self.world.hass is not None and len(self.world.entries) > 1:
            await self.world.reload(1)

    async def do_restart(self, away: float = 30.0) -> None:
        await self.do_stop()
        await self.run(away)
        await self.do_start()

    async def do_crash(self, away: float = 30.0) -> None:
        await self.do_stop(crash=True)
        await self.run(away)
        await self.do_start()

    async def do_stop(self, crash: bool = False) -> None:
        if self.world.hass is not None:
            self.observe()
            await self.world.stop(crash=crash)
            self.crashes += crash
            self.note_troubles()

    async def do_start(self) -> None:
        if self.world.hass is None:
            await self.world.start()
            self.new_life()

    def new_life(self) -> None:
        """A fresh start has announced nothing and knows nobody."""
        now = self.clock.monotonic()
        self.started = now
        # Nothing tells it from firmware that has no table of extenders.
        self.extenders_unread = self.router.broken.get("show/mws/member") in ("404", "empty")
        self.troubles["all"].note(now, True)
        self.troubles["all"].began = min(self.troubles["all"].began, now)
        self.told_default, self.told_home, self.told_since = "nothing", None, float("-inf")
        self.told_new.clear()
        self.met = set()
        self.shown.clear()
        self.last.clear()
        self.held.clear()
        self.expired_at = None
        self.seen_events = len(self.world.events)

    # -- the whole life

    async def live(self) -> dict[str, Any]:
        self.measured = self.clock.monotonic()
        self.note_troubles()
        self.remember()
        await self.world.start()
        self.new_life()
        for self.at, step in enumerate(self.plan["steps"]):
            await self.step(*step)
            if step[0] == "wait":
                self.snapshots.append(self.snapshot())
        self.watch_log()
        return self.result()

    def snapshot(self) -> dict[str, Any]:
        states = {name: state.state for name, state in self.world.entities().items()}
        return {"minute": self.clock.minutes, "states": states}

    def watch_log(self) -> None:
        for level, text in self.world.log.rows:
            if level in ("ERROR", "CRITICAL") and not any(known in text for known in OUTAGE_LOGS):
                self.fail("an error in the log", text[:120] + " ... " + text[-700:])

    def result(self) -> dict[str, Any]:
        return {
            "failures": self.failures, "trace": self.trace, "snapshots": self.snapshots,
            "commands": [command for _when, command in self.router.commands],
            "events": [[name, data.get("mac") or f"{data.get('from')} > {data.get('to')}"]
                       for _when, name, data in self.world.events],
            "writes": {name: len(times) for name, times in self.writes.items()},
        }


def run_life(plan: dict[str, Any]) -> dict[str, Any]:
    """Run one plan from its first second; the same plan gives the same life."""

    def routers(clock: Clock) -> list[Router]:
        first = make_router(plan["family"], clock, plan.get("seed", 0))
        assert first.host == HOST
        return [first, second_router(clock)] if plan.get("second") else [first]

    held: list[Life] = []

    async def scenario(world: World) -> dict[str, Any]:
        held.append(Life(world, plan))
        return await held[0].live()

    def stuck(_signal, _frame) -> None:
        raise RuntimeError("busy for ever")

    signal.signal(signal.SIGPROF, stuck)
    try:
        return run_world(
            scenario, routers, tracked=plan["tracked"],
            options={"client_sensors": plan.get("sensors", "full")}, access=plan.get("access", "password"),
        )
    except Exception as err:  # noqa: BLE001 - a crash is a finding like any other
        failures = held[0].failures if held else []
        trace = held[0].trace if held else []
        crash = {"kind": "crashed", "minute": 0, "step": held[0].at if held else 0, "detail": [repr(err)[:300]]}
        return {
            "failures": [*failures, crash], "trace": trace, "snapshots": [],
            "commands": [], "events": [], "writes": {},
        }
    finally:
        signal.setitimer(signal.ITIMER_PROF, 0)


__all__ = ["FAMILIES", "Life", "run_life"]
