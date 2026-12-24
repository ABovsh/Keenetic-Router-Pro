"""A Keenetic router with a truth of its own, answering RCI like the real ones.

The router keeps what really is (cables, leases, providers, devices, settings)
and answers from it. Rules compare Home Assistant with that truth, never with
what the integration was told. Payload shapes come from KeeneticOS 4.3 and 5.2
devices; ``test_router.py`` pins them.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import random
import re
from dataclasses import dataclass, field
from typing import Any

LOGIN = "homeassistant"
SECRET = "sim-router"
TOKEN = "sim-access"
HOST = "192.0.2.1"
# By name, as over KeenDNS: only then does a cookie jar keep cookies.
NAMED_HOST = "router.example"
SECOND_HOST = "192.0.2.65"
# After a boot the web server answers before the services behind it do.
POWER_ON = 45.0
SERVICES_UP = 75.0
CHECK_EVERY, CHECK_FAILS = 10.0, 3
# Some services come up later still; the extender table is first missing, then empty.
LATE = {"show/ping-check": 15.0, "ip/policy": 20.0, "show/ipsec": 40.0, "show/mws/member": 130.0}
EMPTY_FROM = 60.0
# An empty device table or a missing ping check that lasts is believed, by design,
# so as a trouble it is a short one.
BRIEF = {("show/ip/hotspot/host", "empty"), ("show/ping-check", "empty"), ("show/ping-check", "404")}
BRIEFLY = 130.0


class Missing(Exception):
    """This firmware has no such leaf, or its service is not running yet."""


def not_found(path: str) -> dict[str, Any]:
    return {"status": [{
        "status": "error", "code": "1179781", "ident": "Core::Configurator",
        "message": f'not found: "{path}" [http/rci].',
    }]}


def refused(path: str) -> dict[str, Any]:
    return {"status": [{
        "status": "error", "code": "7208996", "ident": "Core::Configurator",
        "message": f'"{path}" failed: resource busy.',
    }]}


@dataclass
class Line:
    """One uplink. ``provider`` is whether the internet answers behind it."""

    id: str
    type: str
    description: str
    priority: int
    address: str
    checked: bool = True
    # A fixed address stays on the interface when the cable is out.
    fixed: bool = False
    name: str | None = None
    enabled: bool = True
    cable: bool = True
    lease: bool = True
    provider: bool = True
    rate: float = 200_000.0
    rx: float = 5e9
    tx: float = 1e9
    up_since: float | None = None
    # What the ping check has seen: failures in a row, and whether it ever ran.
    fails: int = 0
    passes: int = 0
    checking_from: float | None = None

    @property
    def linked(self) -> bool:
        return self.enabled and self.cable

    @property
    def addressed(self) -> bool:
        return self.linked and self.lease

    @property
    def online(self) -> bool:
        """The truth: a packet sent this way comes back."""
        return self.addressed and self.provider


@dataclass
class Client:
    mac: str
    name: str
    ip: str
    home: bool = True
    wireless: bool = True
    registered: bool = True
    since: float = 0.0
    seen: float = 0.0
    rx: float = 0.0
    tx: float = 0.0
    ap: str = "WifiMaster0/AccessPoint0"
    old_address: bool = False
    # Whether the router has it connected: after a boot devices come back one by one.
    joined: bool = True

    @property
    def here(self) -> bool:
        return self.home and self.joined


@dataclass
class Node:
    """A mesh extender."""

    cid: str
    mac: str
    name: str
    ip: str
    online: bool = True
    booted: float = 0.0
    firmware: str = "5.2.1"
    offered: str = "5.2.1"
    updating_until: float | None = None


@dataclass
class Tunnel:
    """A site-to-site IPsec map."""

    name: str
    peer_up: bool = True
    since: float = 0.0
    rx: float = 0.0
    tx: float = 0.0


@dataclass
class Model:
    """What differs between router families."""

    release: str
    title: str
    hw: str
    challenge: bool
    missing: tuple[str, ...] = ()
    batch: bool = True
    # Some firmware lists a present device without a link field.
    link_field: bool = True
    tokens: bool = False
    options: dict[str, Any] = field(default_factory=dict)


class Router:
    def __init__(self, clock, model: Model, *, seed: int = 0, host: str = HOST) -> None:
        self.clock, self.model, self.host = clock, model, host
        self.random = random.Random(seed)
        self.lines: dict[str, Line] = {}
        self.clients: dict[str, Client] = {}
        self.nodes: dict[str, Node] = {}
        self.tunnels: dict[str, Tunnel] = {}
        self.vpns: dict[str, dict[str, Any]] = {}
        self.aps: dict[str, str] = {}
        # Settings live twice: a reboot goes back to the saved ones.
        self.running: dict[str, Any] = {
            "down": [], "tunnels_off": [], "hosts": {}, "shapes": {},
            "policies": {"Policy0": "Work", "Policy1": "Kids"},
        }
        self.saved = copy.deepcopy(self.running)
        self.release, self.title = model.release, model.title
        self.offer: str | None = None
        self.installs_until: float | None = None
        # The ways to be unreachable or half-broken.
        self.power_from = -100_000.0
        self.powered = self.net = True
        self.latency, self.lost_replies = 0.05, False
        # Whether replies overtake each other.
        self.uneven = False
        self.broken: dict[str, str] = {}
        self.broken_from: dict[str, float] = {}
        self.locked_down = False
        self.refuse_commands: str | None = None
        # Commands it says yes to and does not carry out.
        self.ignore_commands: str | None = None
        self.lose_command_reply = False
        self.sessions: dict[str, tuple[str, bool]] = {}
        self.password_changed = False
        # The record the rules read.
        self.commands: list[tuple[float, str]] = []
        self.requests: list[tuple[float, str, str]] = []
        self.sign_ins = 0
        self.default_history: list[tuple[float, str | None]] = []
        self.moves: list[tuple[float, str, bool]] = []
        self.ticked = clock.monotonic()
        # Refused credentials: the router locks an address out after a few.
        self.refusals: list[float] = []

    # -- the truth

    def now(self) -> float:
        return self.clock.monotonic()

    @property
    def uptime(self) -> float:
        return self.now() - self.power_from

    def uptime_at(self, moment: float) -> float:
        return moment - self.power_from

    @property
    def answers(self) -> bool:
        return self.powered and self.net and self.uptime >= POWER_ON

    @property
    def services(self) -> bool:
        return self.powered and self.uptime >= SERVICES_UP

    def passing(self, line: Line) -> bool | None:
        """The router's own verdict about a line, None before it has one."""
        if not line.checked:
            return None
        if line.fails >= CHECK_FAILS:
            return False
        return True if line.passes else None

    def usable(self, line: Line) -> bool:
        return line.addressed and self.passing(line) is not False

    @property
    def default(self) -> str | None:
        """The line that carries the traffic now."""
        if not self.services:
            return None
        best = max(
            (line for line in self.lines.values() if self.usable(line)),
            key=lambda line: line.priority, default=None,
        )
        return best.id if best else None

    @property
    def present(self) -> set[str]:
        """The devices this router has connected."""
        return {mac for mac, client in self.clients.items() if client.home and client.joined}

    def tunnel_up(self, tunnel: Tunnel) -> bool:
        return (
            self.services and tunnel.peer_up and self.default is not None
            and tunnel.name not in self.running["tunnels_off"]
        )

    def is_up(self, name: str) -> bool:
        return name not in self.running["down"]

    def blocked(self, mac: str) -> bool:
        return self.running["hosts"].get(mac, {}).get("access") == "deny"

    def policy(self, mac: str) -> str | None:
        return self.running["hosts"].get(mac, {}).get("policy")

    # -- time passes

    def tick(self) -> None:
        """Bring counters and checks up to now, in steps no check can hide in."""
        now = self.now()
        while self.ticked < now:
            step = min(5.0, now - self.ticked)
            self.ticked += step
            self._pass(step)
        for leaf, how in list(self.broken.items()):
            # Without a link field only the neighbours tell who left; for long
            # nothing does, and the device table is believed alone.
            alone = leaf == "show/ip/neighbour" and not self.model.link_field
            if ((leaf, how) in BRIEF or alone) and now - self.broken_from.get(leaf, now) >= BRIEFLY:
                del self.broken[leaf]

    def _pass(self, step: float) -> None:
        if self.installs_until is not None and self.ticked >= self.installs_until:
            self.installs_until = None
            self.release, self.title, self.offer = self.offer + "-0", self.offer, None
            self.reboot()
        for node in self.nodes.values():
            if node.updating_until is not None and self.ticked >= node.updating_until:
                node.updating_until, node.firmware, node.booted = None, node.offered, self.ticked
        if not self.powered:
            return
        for line in self.lines.values():
            line.enabled = self.is_up(line.id)
            if not line.addressed:
                line.up_since, line.checking_from = None, None
                line.fails = line.passes = 0
                continue
            if line.up_since is None:
                line.up_since = self.ticked
            if line.checked:
                if line.checking_from is None:
                    line.checking_from = self.ticked
                elif self.ticked - line.checking_from >= CHECK_EVERY:
                    line.checking_from = self.ticked
                    if line.provider:
                        line.fails, line.passes = 0, line.passes + 1
                    else:
                        line.fails += 1
        default = self.default
        if default is not None and self.lines[default].provider:
            line = self.lines[default]
            line.rx += line.rate * step
            line.tx += line.rate * step / 5
        for index, (mac, client) in enumerate(self.clients.items()):
            if client.home and not client.joined and self.uptime_at(self.ticked) > SERVICES_UP + 7 * index:
                client.joined, client.since = True, self.ticked
                self.moves.append((self.ticked, mac, True))
            if client.home and client.joined and self.services:
                client.rx += 1000 * step
                client.tx += 300 * step
                client.seen = self.ticked
        for tunnel in self.tunnels.values():
            if self.tunnel_up(tunnel):
                tunnel.rx += 3000 * step
                tunnel.tx += 2000 * step
            else:
                tunnel.rx = tunnel.tx = 0.0
                tunnel.since = self.ticked
        last = self.default_history[-1][1] if self.default_history else "never"
        if default != last:
            self.default_history.append((self.ticked, default))

    # -- things that happen to it

    def reboot(self) -> None:
        """Everything unsaved is lost, sessions too; counters start again."""
        self.power_from = self.ticked
        self.running = copy.deepcopy(self.saved)
        self.sessions.clear()
        for line in self.lines.values():
            line.rx = line.tx = 0.0
            line.up_since = line.checking_from = None
            line.fails = line.passes = 0
        for mac, client in self.clients.items():
            if client.home and client.joined:
                self.moves.append((self.ticked, mac, False))
                client.since = self.ticked
            client.joined = False
            client.rx = client.tx = 0.0

    def move(self, mac: str, home: bool) -> None:
        client = self.clients[mac]
        if client.home != home:
            client.home = home
            client.joined = home and self.services
            client.since = self.now()
            client.rx = client.tx = 0.0
            if client.joined or not home:
                self.moves.append((self.now(), mac, home))

    # -- HTTP, as aiohttp would deliver it

    def answer(
        self, method: str, path: str, headers: dict[str, str], params: Any, body: Any
    ) -> tuple[int, Any, list[tuple[str, str]]]:
        """(status, body, headers) of one request, or an exception for a broken one."""
        self.requests.append((self.now(), method, path))
        if self.locked_down:
            return 403, "Forbidden", [("X-Detail", "0x1237, rci-local only")]
        if path == "/auth":
            return self._auth(method, headers, body)
        if not self._signed_in(headers):
            if "Authorization" in headers and not self.model.challenge or "X-NDMA-TKN" in headers:
                self.refusals.append(self.now())
            if "X-NDMA-TKN" in headers:
                return 403, "Forbidden", []
            return 401, "Unauthorized", self._welcome()
        if path == "/rci" and method == "POST":
            return 405, "Method Not Allowed", []
        subpath = path.removeprefix("/rci").strip("/")
        if method == "GET":
            return self._get(subpath, dict(params or {}))
        if subpath == "parse":
            return self._parse(str(body))
        if subpath == "" and isinstance(body, list):
            return 200, [{"components": {"install": {}}}], []
        if subpath in ("components/commit", "system/update"):
            return self._install()
        if subpath == "":
            if not self.model.batch:
                return 404, "Not Found", []
            if self.broken.get("batch"):
                return 503, "Service Unavailable", []
            return 200, self._tree(body, ""), []
        return 404, "Not Found", []

    def _welcome(self) -> list[tuple[str, str]]:
        kept = [("WWW-Authenticate", "x-ndw2-interactive")]
        if self.model.tokens:
            kept.append(("WWW-Authenticate", "x-ndw4-interactive"))
        return kept

    def _signed_in(self, headers: dict[str, str]) -> bool:
        if "X-NDMA-TKN" in headers:
            return self.model.tokens and headers["X-NDMA-TKN"] == TOKEN and not self.password_changed
        if self.model.challenge:
            cookie = headers.get("Cookie", "").partition("=")[2]
            return self.sessions.get(cookie, ("", False))[1]
        want = base64.b64encode(f"{LOGIN}:{SECRET}".encode()).decode()
        return headers.get("Authorization") == f"Basic {want}" and not self.password_changed

    def _auth(self, method: str, headers: dict[str, str], body: Any):
        if not self.model.challenge:
            return 404, "Not Found", []
        cookie = headers.get("Cookie", "").partition("=")[2]
        if method == "GET":
            if self.sessions.get(cookie, ("", False))[1]:
                return 200, "", []  # signed in already: no challenge to answer
            cookie = f"{self.random.getrandbits(64):016x}"
            challenge = f"{self.random.getrandbits(64):016x}"
            self.sessions[cookie] = (challenge, False)
            return 401, "", [
                *self._welcome(), ("X-NDM-Challenge", challenge), ("X-NDM-Realm", "Keenetic"),
                ("Set-Cookie", f"SIM={cookie}; Path=/; HttpOnly"),
            ]
        challenge = self.sessions.get(cookie, ("", False))[0]
        inner = hashlib.md5(f"{LOGIN}:Keenetic:{SECRET}".encode(), usedforsecurity=False).hexdigest()
        want = hashlib.sha256((challenge + inner).encode()).hexdigest()
        if not challenge or body.get("password") != want or self.password_changed:
            self.refusals.append(self.now())
            return 401, "", []
        self.sessions[cookie] = (challenge, True)
        self.sign_ins += 1
        return 200, "", []

    # -- reads

    def _leaf(self, path: str) -> Any:
        """One leaf, or its way of being broken."""
        # The whole hotspot tree is the same table asked for one step higher.
        mode = self.how_broken(path)
        if mode == "404" or path in self.model.missing:
            raise Missing(path)
        if mode == "inline":
            return refused(path)
        if mode == "empty":
            return {}
        if mode == "garbage":
            return "\x00busy"
        boot_only = path in ("show/system", "show/version", "show/interface", "components/check-update")
        if not self.services and not boot_only:
            raise Missing(path)
        up = self.uptime - SERVICES_UP
        if up < LATE.get(path, 0.0):
            if path == "show/mws/member" and up >= EMPTY_FROM:
                return []
            raise Missing(path)
        reader = self.LEAVES.get(path)
        if reader is None:
            raise Missing(path)
        return reader(self)

    def how_broken(self, path: str) -> str | None:
        return self.broken.get("show/ip/hotspot/host" if path == "show/ip/hotspot" else path)

    def _get(self, path: str, params: dict[str, Any]):
        if self.broken.get(path) == "503":
            return 503, "Service Unavailable", []
        if path == "show/interface/stat":
            stat = self._stat(params.get("name", ""))
            return (200, stat, []) if stat else (404, "Not Found", [])
        if path == "":
            return 200, {}, []
        try:
            return 200, self._leaf(path), []
        except Missing:
            return 404, json.dumps(not_found(path)), []

    def _tree(self, tree: Any, path: str) -> Any:
        if path == "show/interface" and isinstance(tree, dict) and "stat" in tree:
            return {"stat": [
                self._stat(row["name"]) or not_found(f"show/interface/{row['name']}/stat")
                for row in tree["stat"]
            ]}
        if tree in ({}, None):
            if self.how_broken(path) == "503":
                return None
            try:
                return self._leaf(path)
            except Missing:
                return not_found(path)
        answer = {
            name: self._tree(child, f"{path}/{name}".strip("/")) for name, child in tree.items()
        }
        return {name: value for name, value in answer.items() if value is not None}

    def _stat(self, name: str) -> dict[str, Any] | None:
        if self.broken.get("show/interface/stat") in ("inline", "garbage"):
            return refused("show/interface/stat")
        if self.broken.get("show/interface/stat") == "empty":
            return {}
        if self.broken.get("show/interface/stat") in ("503", "404"):
            return None
        if self.broken.get("one stat") and name == next(iter(self.lines)):
            return None
        if (line := self.lines.get(name)) is not None:
            rx, tx, rate = line.rx, line.tx, line.rate if name == self.default else 0
        elif name in self.vpns:
            rx, tx, rate = 1e6, 1e6, 0
        elif name in ("GigabitEthernet0", "WifiMaster0", "WifiMaster1") or re.fullmatch(r"GigabitEthernet0/\d", name):
            rx, tx, rate = 1e8, 2e8, 0
        else:
            return None
        return {
            "rxpackets": int(rx / 900), "rxbytes": int(rx), "rxerrors": 0, "rxdropped": 0,
            "txpackets": int(tx / 900), "txbytes": int(tx), "txerrors": 0, "txdropped": 0,
            "timestamp": f"{self.uptime:.6f}", "rxspeed": int(rate * 8), "txspeed": int(rate * 8 / 5),
        }

    def _system(self) -> dict[str, Any]:
        return {
            "hostname": "Router", "domainname": "WORKGROUP", "cpuload": 4 + int(self.now() / 600) % 9,
            "memory": "263940/524288", "swap": "0/0", "memtotal": 524288, "memfree": 187976,
            "membuffers": 15868, "memcache": 56504, "swaptotal": 0, "swapfree": 0,
            "uptime": str(int(self.uptime)), "conntotal": 63488, "connfree": 63285,
        }

    def _version(self) -> dict[str, Any]:
        return {
            "release": self.release, "sandbox": "stable", "title": self.title, "arch": "aarch64",
            "ndw": {"components": "base,dhcpd,ipsec,wireguard"}, "manufacturer": "Keenetic Ltd.",
            "vendor": "Keenetic", "model": f"Sim ({self.model.hw})", "hw_id": self.model.hw,
            "device": "Sim", "region": "EU", "description": "Keenetic Sim",
        }

    def _check_update(self) -> dict[str, Any]:
        offered = self.offer or self.title
        return {
            "title": offered, "release": offered, "sandbox": "stable",
            "update-available": self.offer is not None,
        }

    def _layers(self, *, on: bool, link: bool, ipv4: bool) -> dict[str, Any]:
        def layer(works: bool) -> str:
            return "disabled" if not on else "running" if works else "pending"
        return {"layer": {
            "conf": "running" if on else "disabled", "link": layer(link), "ipv4": layer(ipv4),
            "ipv6": "disabled", "ctrl": layer(link),
        }}

    def _interfaces(self) -> dict[str, Any]:
        up = self.services
        rows: dict[str, Any] = {
            "GigabitEthernet0": {
                "id": "GigabitEthernet0", "index": 0, "type": "GigabitEthernet", "link": "up",
                "connected": "yes", "state": "up", "port": {
                    str(port): self._port(port) for port in range(1, 5)
                }, "summary": self._layers(on=True, link=True, ipv4=True),
            },
        }
        rows |= {str(port): self._port(port) for port in range(1, 5)}
        for index, temperature in enumerate((58, 61)):
            radio = f"WifiMaster{index}"
            rows[radio] = {
                "id": radio, "index": index, "type": "WifiMaster", "link": "up", "connected": "yes",
                "state": "up", "hwstate": "on", "channel": 6, "temperature": temperature,
                "summary": {"layer": {"conf": "running", "link": "running"}},
            }
        for ap, ssid in self.aps.items():
            on = self.is_up(ap)
            rows[ap] = {
                "id": ap, "index": 0, "interface-name": ap, "type": "AccessPoint", "description": ssid,
                "link": "up" if on else "down", "connected": "yes" if on else "no",
                "state": "up" if on else "down", "group": "Bridge0", "usedby": ["Bridge0"],
                "ssid": ssid, "encryption": "wpa3", "summary": self._layers(on=on, link=on, ipv4=on),
            }
        rows["Bridge0"] = {
            "id": "Bridge0", "index": 0, "interface-name": "Home", "type": "Bridge", "link": "up",
            "connected": "yes", "state": "up", "address": "192.0.2.1", "mask": "255.255.255.192",
            "uptime": int(self.uptime), "global": False, "security-level": "private",
            "summary": self._layers(on=True, link=True, ipv4=True),
        }
        for line in self.lines.values():
            rows[line.id] = self._line(line, up)
        for name, vpn in self.vpns.items():
            on = self.is_up(name)
            rows[name] = {
                "id": name, "index": 0, "interface-name": name, "type": vpn["type"],
                "description": vpn["description"], "link": "up" if on else "down",
                "connected": "yes" if on else "no", "state": "up" if on else "down", "global": False,
                "security-level": "private", "summary": self._layers(on=on, link=on, ipv4=on),
            }
            if on:
                rows[name] |= {"address": "198.51.100.129", "uptime": int(self.uptime)}
            if vpn["type"] == "Wireguard":
                rows[name]["wireguard"] = {"status": "up" if on else "down", "peer": [
                    {"rxbytes": 1000000, "txbytes": 1000000, "online": on, "enabled": True}
                ]}
        return rows

    def _port(self, port: int) -> dict[str, Any]:
        used = port <= 2
        row = {
            "id": f"GigabitEthernet0/{port - 1}", "index": port - 1, "interface-name": str(port),
            "label": str(port), "type": "Port", "link": "up" if used else "down",
        }
        return row | ({"speed": "1000", "duplex": "full"} if used else {})

    def _line(self, line: Line, up: bool) -> dict[str, Any]:
        """An unplugged line stays ``state: up``: only its link and address go."""
        linked, addressed = line.linked and up, line.addressed and up
        row = {
            "id": line.id, "index": 1, "interface-name": line.name or line.id, "type": line.type,
            "description": line.description, "link": "up" if linked else "down",
            "connected": "yes" if linked else "no", "state": "up" if line.enabled else "down",
            "mtu": 1500, "global": True, "defaultgw": up and line.id == self.default,
            "priority": line.priority, "security-level": "public",
            "summary": self._layers(on=line.enabled, link=linked, ipv4=addressed),
        }
        if line.type == "PPPoE":
            # A session, not a wire: without its carrier there is none.
            row |= {"state": "up" if linked else "down"}
        if addressed:
            row |= {"address": line.address, "mask": "255.255.255.0",
                    "uptime": int(self.now() - (line.up_since or self.now()))}
        elif line.fixed and line.enabled:
            row |= {"address": line.address, "mask": "255.255.255.0"}
        elif linked:
            row |= {"address": "0.0.0.0", "mask": "0.0.0.0"}
        return row

    def _hosts(self) -> dict[str, Any]:
        rows = []
        for node in self.nodes.values():
            rows.append({
                "mac": node.mac, "via": node.mac, "ip": node.ip, "hostname": node.name, "name": node.name,
                "system-mode": "extender", "registered": True, "access": "permit", "active": node.online,
                "link": "up" if node.online else "down", "uptime": int(self.now() - node.booted),
                "firmware": node.firmware, "rxbytes": 0, "txbytes": 0,
            })
        for mac, client in self.clients.items():
            if not (client.here or client.registered):
                continue
            blocked = self.blocked(mac)
            row = {
                "mac": mac, "via": mac, "ip": client.ip if client.here else "0.0.0.0", "ip6": [],
                "hostname": client.name, "name": client.name, "registered": client.registered,
                "interface": {"id": "Bridge0", "name": "Home", "description": "Home"},
                "access": "deny" if blocked else "permit", "schedule": "",
                "policy": self.policy(mac) or "", "priority": 6, "active": client.here,
                "rxbytes": int(client.rx), "txbytes": int(client.tx),
                "uptime": int(self.now() - client.since) if client.here else 0,
                "traffic-shape": {
                    "rx": self.running["shapes"].get(mac, 0), "tx": self.running["shapes"].get(mac, 0),
                    "mode": "mac", "schedule": "",
                },
            }
            if self.model.link_field:
                row["link"] = "up" if client.here else "down"
            elif not client.here and client.registered:
                # Without the link field a device that left stays "active" a while;
                # only the neighbour table tells that it is gone. A boot forgets it.
                row["active"] = self.now() - client.since < 1800 and client.since > self.power_from
                row["ip"] = client.ip if row["active"] else "0.0.0.0"
            if client.here:
                row |= {"first-seen": int(self.now() - client.since), "last-seen": 3}
                if client.wireless:
                    row |= {"ssid": self.aps.get(client.ap), "ap": client.ap, "rssi": -61,
                            "txrate": 432, "mode": "11ax", "ht": 80, "security": "wpa3-psk"}
                else:
                    row |= {"speed": 1000, "duplex": True, "port": "1"}
            rows.append(row)
        return {"host": rows}

    def _neighbours(self) -> dict[str, Any]:
        rows, away = [], []
        for mac, client in self.clients.items():
            row = {
                "via": mac, "mac": mac, "address-family": "ipv4", "address": client.ip,
                "interface": "Bridge0", "first-seen": int(self.now() - client.since) + 5,
                "last-seen": 3 if client.here else int(self.now() - client.since) + 3,
                "leasetime": 25200, "expired": not client.here, "wireless": client.wireless,
            }
            if client.here:
                rows.append(row)
                if client.old_address:
                    away.append({**row, "address": "192.0.2.250", "expired": True, "last-seen": 4000})
            elif self.now() - client.since < 7200 and client.since > self.power_from:
                rows.append(row)
        return {str(index): {"id": index, **row} for index, row in enumerate(rows + away, 1)}

    def _ping_check(self) -> dict[str, Any]:
        profiles: list[dict[str, Any]] = [{"profile": "default"}]
        for line in self.lines.values():
            if not line.checked:
                continue
            passing = self.passing(line) if line.addressed else None
            profiles.append({
                "profile": f"_WEBADMIN_{line.id}", "host": ["probe.example"], "update-interval": 10,
                "max-fails": CHECK_FAILS, "mode": "icmp", "interface": {line.id: {
                    "ignore-fail": False, "successcount": line.passes if passing else 0,
                    "failcount": line.fails,
                    "status": {True: "pass", False: "fail", None: "not ready"}[passing],
                    "ipcache": [{"host": "probe.example", "addresses": ["1.1.1.1"]}],
                }},
            })
        return {"pingcheck": profiles}

    def _ipsec(self) -> dict[str, Any]:
        on = [t for t in self.tunnels.values() if t.name not in self.running["tunnels_off"]]
        up = [t for t in on if self.tunnel_up(t)]
        lines = ["Connections:"]
        for tunnel in on:
            lines += [
                f" {tunnel.name}:  %any...198.51.100.200  IKEv2, dpddelay=30s",
                f" {tunnel.name}:   child:  0.0.0.0/0 === 0.0.0.0/0 TUNNEL, dpdaction=start",
            ]
        lines.append(f"Security Associations ({len(up)} up, {len(on) - len(up)} connecting):")
        for index, tunnel in enumerate(on, 1):
            tag, sa = f" {tunnel.name}[{index}]:", f" {tunnel.name}{{{index}}}: "
            if tunnel in up:
                age = int(self.now() - tunnel.since)
                lines += [
                    f"{tag} ESTABLISHED {age} seconds ago, 198.51.100.10[a]...198.51.100.200[b]",
                    f"{tag} IKEv2 SPIs: aaaa_i* bbbb_r, rekeying in 23 hours",
                    f"{sa} INSTALLED, TUNNEL, reqid 1, ESP SPIs: cccc_i dddd_o",
                    f"{sa} AES_GCM_16_128, {int(tunnel.rx)} bytes_i, {int(tunnel.tx)} bytes_o",
                ]
            else:
                lines.append(f"{tag} CONNECTING, 198.51.100.10[%any]...198.51.100.200[%any]")
        return {"ipsec_statusall": "\n".join(lines) + "\n"}

    def _crypto_config(self) -> dict[str, Any]:
        return {
            name: {"set-peer": {"remote-ip": "198.51.100.200"},
                   "enable": name not in self.running["tunnels_off"]}
            for name in self.tunnels
        }

    def _members(self) -> list[dict[str, Any]]:
        rows = []
        for node in self.nodes.values():
            rows.append({
                "cid": node.cid, "model": "Sim (KN-3710)", "mac": node.mac, "known-host": node.name,
                "port": [{"label": "0", "appearance": "blue-rj45", "link": "up", "speed": "1000",
                          "duplex": "full"}],
                "ip": node.ip, "mode": "extender", "hw_id": "KN-3710", "region": "EU",
                "internet-available": node.online and self.default is not None,
                "fw": node.firmware, "fw-available": node.offered, "fw-update-sandbox": "stable",
                "associations": 1 if node.online else 0,
                "system": {"cpuload": 1, "memory": "94948/262144",
                           "uptime": str(int(self.now() - node.booted))},
                "rci": {"errors": 0 if node.online else 3},
            })
        return rows

    def _policies(self) -> dict[str, Any]:
        return {
            name: {"description": text, "permit": [{"interface": line} for line in self.lines]}
            for name, text in self.running["policies"].items()
        }

    def _host_config(self) -> dict[str, Any]:
        rows = []
        for mac, client in self.clients.items():
            if client.registered:
                kept = self.running["hosts"].get(mac, {})
                row = {"mac": mac, "access": kept.get("access", "permit")}
                rows.append(row | ({"policy": kept["policy"]} if kept.get("policy") else {}))
        return {"host": rows}

    LEAVES = {
        "show/system": _system, "show/version": _version, "show/interface": _interfaces,
        "show/ip/hotspot": lambda self: {"host": self._hosts()["host"]},
        "show/ip/hotspot/host": lambda self: self._hosts()["host"],
        "show/ip/neighbour": _neighbours, "show/ping-check": _ping_check, "show/ipsec": _ipsec,
        "show/mws/member": _members, "ip/hotspot/host": lambda self: self._host_config()["host"],
        "ip/policy": _policies, "crypto/map": _crypto_config,
        "components/check-update": _check_update,
        "show/ndns": lambda self: {"name": "sim", "domain": "sim.example", "address": "198.51.100.10",
                                   "updated": True, "access": "cloud"},
    }

    # -- commands

    def _parse(self, command: str):
        """One CLI line. The router answers 200 and puts a refusal in the text."""
        if command.startswith(("show ", "ip ping ")):
            if command == "show ip neighbour" and self.services:
                table = self._leaf("show/ip/neighbour")
                return 200, {**table, "prompt": "(config)"} if isinstance(table, dict) else table, []
            if found := re.fullmatch(r"show interface (\S+) stat", command):
                return 200, self._stat(found[1]) or not_found(command), []
            return 200, {"message": ["1 packets transmitted, 1 received"]}, []
        if self.refuse_commands and re.search(self.refuse_commands, command):
            return 200, {"prompt": "(config)", "status": [{
                "status": "error", "code": "7077891", "ident": "Command::Base",
                "message": f"failed to execute: {command.splitlines()[0]}.",
            }]}, []
        self.commands.append((self.now(), command))
        if not (self.ignore_commands and re.search(self.ignore_commands, command)):
            self._execute(command)
        return 200, {"prompt": "(config)", "status": [{
            "status": "message", "code": "72155137", "ident": "Command::Base", "message": "done.",
        }]}, []

    def _execute(self, command: str) -> None:
        run = self.running
        if command == "system configuration save":
            self.saved = copy.deepcopy(run)
        elif command == "system reboot":
            self.reboot()
        elif found := re.fullmatch(r"interface (\S+) (up|down)", command):
            kept = [name for name in run["down"] if name != found[1]]
            run["down"] = kept if found[2] == "up" else [*kept, found[1]]
        elif found := re.fullmatch(r"crypto map (\S+)\n(no )?enable", command):
            kept = [name for name in run["tunnels_off"] if name != found[1]]
            run["tunnels_off"] = [*kept, found[1]] if found[2] else kept
        elif found := re.fullmatch(r"(no )?ip hotspot host (\S+) (\S+)(?: (\S+))?", command):
            host = run["hosts"].setdefault(found[2], {})
            if found[1]:
                host.pop("policy", None)
            elif found[3] == "policy":
                host["policy"] = found[4]
            else:
                host["access"] = found[3]
        elif found := re.fullmatch(r"(no )?ip traffic-shape host (\S+)(?: rate (\d+))?", command):
            run["shapes"].pop(found[2], None)
            if not found[1]:
                run["shapes"][found[2]] = int(found[3])
        elif found := re.fullmatch(r"mws member (\S+) (reboot|update start)", command):
            node = self.nodes[found[1]]
            if found[2] == "reboot":
                node.booted = self.now()
            else:
                node.updating_until = self.now() + 150
        else:
            raise AssertionError(f"the router knows no such command: {command!r}")

    def update_itself(self) -> None:
        """Somebody pressed the button on the router's own page."""
        if self.offer is not None:
            self.installs_until = self.now() + 120

    def _install(self):
        self.commands.append((self.now(), "firmware install"))
        if self.offer is not None:
            self.installs_until = self.now() + 120
        return 200, {"status": [{"status": "message", "message": "started"}]}, []


# -- the families

def _office(clock, seed: int) -> Router:
    """Two checked providers under an optional VPN, an extender and IPsec."""
    router = Router(clock, Model("5.02.C.2.0-1", "5.2.2", "KN-1811", True, tokens=True), seed=seed)
    for line in (
        Line("GigabitEthernet0/Vlan5", "Vlan", "Fibre", 700, "198.51.100.10"),
        Line("GigabitEthernet0/Vlan6", "Vlan", "Radio", 600, "203.0.113.20", rate=90_000.0),
    ):
        router.lines[line.id] = line
    router.nodes["cid-one"] = Node("cid-one", "02:00:00:00:00:a1", "Hall extender", "192.0.2.3")
    router.tunnels["branch"] = Tunnel("branch")
    router.vpns["Wireguard1"] = {"type": "Wireguard", "description": "Phones"}
    return router


def _home(clock, seed: int) -> Router:
    """Fibre by PPPoE with a check, and an unchecked spare on its own port."""
    router = Router(clock, Model("5.01.C.9.0-0", "5.1.9", "KN-1812", True), seed=seed, host=NAMED_HOST)
    for line in (
        Line("PPPoE0", "PPPoE", "Fibre", 700, "198.51.100.10", name="ISP"),
        Line("GigabitEthernet2", "GigabitEthernet", "Spare", 500, "203.0.113.20", checked=False, fixed=True),
    ):
        router.lines[line.id] = line
    router.nodes["cid-one"] = Node("cid-one", "02:00:00:00:00:a1", "Hall extender", "192.0.2.3")
    router.vpns["OpenVPN0"] = {"type": "OpenVPN", "description": "Office"}
    return router


def _small(clock, seed: int) -> Router:
    """Older firmware: Basic sign-in, one unchecked line, no IPsec, no mesh."""
    model = Model(
        "4.03.C.11.0-0", "4.3.11", "KN-1713", False,
        missing=("show/ipsec", "crypto/map", "show/mws/member"), link_field=False,
    )
    router = Router(clock, model, seed=seed)
    line = Line("GigabitEthernet0/Vlan2", "Vlan", "Provider", 700, "198.51.100.10", checked=False, name="ISP")
    router.lines[line.id] = line
    return router


FAMILIES = {"office": _office, "home": _home, "small": _small}


def make_router(family: str, clock, seed: int = 0) -> Router:
    router = FAMILIES[family](clock, seed)
    router.aps = {"WifiMaster0/AccessPoint0": "Main", "WifiMaster1/AccessPoint0": "Main5",
                  "WifiMaster0/AccessPoint1": "Guest"}
    now = clock.monotonic()
    for index, name in enumerate(("phone", "laptop", "printer", "tablet"), 1):
        mac = f"02:00:00:00:00:{index:02x}"
        router.clients[mac] = Client(
            mac, name, f"192.0.2.{10 + index}", home=name != "tablet", wireless=name != "printer",
            since=now - 5000, registered=True,
        )
    router.power_from = now - 400_000
    for line in router.lines.values():
        line.up_since, line.passes = now - 390_000, 1000 if line.checked else 0
    for node in router.nodes.values():
        node.booted, node.firmware, node.offered = now - 300_000, router.title, router.title
    for tunnel in router.tunnels.values():
        tunnel.since, tunnel.rx, tunnel.tx = now - 3000, 9e6, 6e6
    router.ticked = now
    router.default_history.append((now, router.default))
    return router


def second_router(clock) -> Router:
    """A quiet neighbour in the same Home Assistant."""
    router = make_router("small", clock, 1)
    router.host = SECOND_HOST
    return router
