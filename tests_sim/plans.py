"""Where lives come from: half are drawn step by step, half are scenes.

A scene puts one trouble and one event close together, in a chosen order and
from a chosen state, because that is where the bugs of past releases lived. The
pairs are walked through by seed, so no pair waits for luck. Everything here is
a list of plain steps; the rules are in ``life.py``.
"""

from __future__ import annotations

import itertools
import json
import random
from pathlib import Path
from typing import Any

from .router import BRIEF, FAMILIES

Step = list[Any]
PHONE, TABLET = "02:00:00:00:00:01", "02:00:00:00:00:04"
LEAVES = (
    "show/ip/hotspot/host", "show/ip/neighbour", "show/ping-check", "show/ipsec", "crypto/map",
    "show/mws/member", "ip/policy", "ip/hotspot/host", "components/check-update", "show/interface/stat", "one stat",
    "show/interface", "show/system", "show/version",
)
HOW = ("503", "inline", "404", "empty", "garbage")
# Nothing tells saved settings that were not sent from settings nobody made.
BELIEVED = {("ip/hotspot/host", "empty"), ("ip/policy", "empty")}


# Every kind of trouble, as the steps around an event: (before it, after it).
def troubles(rng: random.Random) -> dict[str, tuple[list[Step], list[Step]]]:
    short, long = rng.choice((50, 70, 130)), rng.choice((400, 1300, 2400))
    found: dict[str, tuple[list[Step], list[Step]]] = {
        "nothing": ([], []),
        "net blinks": ([["net", False]], [["wait", short], ["net", True]]),
        "net is gone": ([["net", False]], [["wait", long], ["net", True]]),
        "power is out": ([["power", False]], [["wait", long], ["power", True]]),
        "reboot": ([["reboot"]], []),
        "restart": ([["stop"]], [["wait", 40], ["start"]]),
        "long restart": ([["stop"]], [["wait", long], ["start"]]),
        "crash": ([["crash"]], []),
        "reload": ([["reload"]], []),
        "slow": ([["slow", 12]], [["wait", 200], ["slow", 0.05]]),
        "replies lost": ([["lose_replies", True]], [["wait", short], ["lose_replies", False]]),
        "command replies lost": ([["lose_command", True]], [["wait", short], ["lose_command", False]]),
        "session expires": ([["expire"]], []),
        "refusals": ([["refuse", "policy|traffic-shape|interface|crypto"]], [["refuse", None]]),
        "nothing is saved": ([["refuse", "save"]], [["refuse", None]]),
        "restart in an outage": ([["net", False], ["wait", long], ["stop"], ["wait", 40], ["start"]],
                                 [["wait", 400], ["net", True]]),
        "start before the router": ([["power", False], ["stop"], ["wait", 60], ["start"]],
                                    [["wait", 200], ["power", True]]),
        "second reloads": ([["reload_second"]], []),
        "commands ignored": ([["ignore", "policy|traffic-shape|interface|crypto"]], [["ignore", None]]),
        "replies overtake": ([["uneven", True]], [["wait", short], ["uneven", False]]),
        "one request each": ([["batch", False]], [["wait", long], ["batch", True]]),
        "batch breaks": ([["break", "batch", "503"]], [["wait", short], ["mend"]]),
    }
    for leaf in LEAVES:
        for how in HOW:
            if (leaf, how) in BELIEVED or leaf == "one stat" and how != "404":
                continue
            seconds = rng.choice((50, 50, 130, 500, 1200))
            found[f"{leaf} {how}"] = ([["break", leaf, how]], [["wait", seconds], ["mend"]])
    return found


def events(rng: random.Random) -> dict[str, list[Step]]:
    """What happens to a network, each with the way back."""
    away, line = rng.choice((90, 400, 1500)), rng.choice((0, 0, 1))
    option = rng.choice(("Work", "Kids", "Blocked"))
    control = rng.randrange(6)
    return {
        "nothing": [],
        "cable": [["cable", line, False], ["wait", away], ["cable", line, True]],
        "lease": [["lease", line, False], ["wait", away], ["lease", line, True]],
        "provider": [["provider", line, False], ["wait", away], ["provider", line, True]],
        "no internet at all": [["provider", 0, False], ["cable", 1, False], ["wait", away],
                               ["provider", 0, True], ["cable", 1, True]],
        "phone leaves": [["leave", 0], ["wait", away], ["arrive", 0]],
        "tablet arrives": [["arrive", 3], ["wait", away], ["leave", 3]],
        "visitor": [["visitor", 1], ["wait", away]],
        "visitor twice": [["visitor", 2], ["wait", 400], ["leave", 4], ["wait", away], ["visitor", 2]],
        "roam": [["roam", 0]],
        "second address": [["second_address", 0, True], ["wait", away], ["second_address", 0, False]],
        "tunnel": [["peer", False], ["wait", away], ["peer", True]],
        "switch": [["switch", control, False], ["wait", away], ["switch", control, True]],
        "switch stays": [["switch", control, False], ["wait", 300], ["reboot"], ["wait", 700],
                         ["switch", control, True]],
        "web switch": [["web_switch", control, False], ["wait", away], ["web_switch", control, True]],
        "policy": [["policy", 0, option], ["wait", away], ["policy", 0, "Default"]],
        "blocked, then a policy": [["policy", 0, "Blocked"], ["wait", 300], ["refuse", "policy"],
                                   ["policy", 0, "Work"], ["wait", away], ["refuse", None]],
        "web policy": [["web_policy", 0, option], ["wait", away], ["web_policy", 0, "Default"]],
        "limit": [["limit", 0, 2048], ["wait", away], ["limit", 0, 0]],
        "web limit": [["limit", 0, 4096], ["wait", 30], ["web_limit", 0, 1024], ["wait", away]],
        "node drops": [["node", False], ["wait", away], ["node", True]],
        "node reboots": [["node_boots"]],
        "node firmware": [["node_offer"], ["wait", 400], ["node_install"]],
        "offer": [["offer"], ["wait", 87000]],
        "install": [["offer"], ["wait", 87000], ["install"]],
        "install by itself": [["offer"], ["wait", 87000], ["web_install"], ["wait", away], ["offer"], ["wait", 87000]],
        "traffic": [["rate", 0, 900_000], ["wait", away], ["rate", 0, 60_000]],
        "lockdown": [["lockdown", True], ["wait", away], ["lockdown", False]],
        "password": [["password", False], ["wait", 700], ["password", True]],
    }


def prelude(rng: random.Random) -> list[Step]:
    """The state a scene starts from."""
    return rng.choice((
        [], [], [["cable", 0, False]], [["provider", 0, False]], [["policy", 0, "Kids"]],
        [["policy", 0, "Blocked"]], [["leave", 0]], [["visitor", 1]], [["switch", 2, False]],
        [["offer"], ["wait", 87000]], [["peer", False]], [["provider", 0, False], ["provider", 1, False]],
    ))


def grid(family: str) -> list[dict[str, Any]]:
    """Every read, broken in every way, for a moment, for a while and for long."""
    return [
        {
            "family": family, "tracked": [PHONE, TABLET],
            "steps": [["wait", 700], *align, ["break", leaf, how], ["wait", seconds], ["mend"], ["wait", 900]],
        }
        for leaf in LEAVES for how in HOW
        if (leaf, how) not in BELIEVED and (leaf != "one stat" or how == "404")
        for seconds, align in ((50, [["before_poll"]]), (200, []), (1500, []))
        if seconds < 1000 or (leaf, how) not in BRIEF
    ]


ALIGN = ([], [], [["before_poll"]], [["mid_poll"]])


def scene(seed: int, rng: random.Random) -> list[Step]:
    """The pair that belongs to this seed, woven in one of three orders."""
    all_troubles, all_events = troubles(rng), events(rng)
    pairs = list(itertools.product(sorted(all_troubles), sorted(all_events)))
    # A stride with no common factor visits every pair before any comes again.
    trouble, event = pairs[seed * 389 % len(pairs)]
    (before, after), happens = all_troubles[trouble], all_events[event]
    align = rng.choice(ALIGN)
    cut = rng.randrange(len(happens) + 1)
    order = rng.randrange(3)
    if order == 0:
        body = [*align, *before, *happens, *after]
    elif order == 1:
        body = [*happens[:cut], *align, *before, ["wait", rng.choice((30, 75, 300))], *after, *happens[cut:]]
    else:
        body = [*before, *align, *happens[:cut], *after, *happens[cut:]]
    return [["wait", 1200], *prelude(rng), ["wait", 700], *body, ["wait", 1800], ["wait", 400]]


def wander(rng: random.Random) -> list[Step]:
    """Many things in a row, with nobody choosing them."""
    steps: list[Step] = [["wait", 700]]
    for _ in range(rng.randrange(6, 14)):
        if rng.random() < 0.55:
            chosen = events(rng)
            # A firmware check comes once a day; the scenes and the past bugs wait for it.
            name = rng.choice([name for name, steps in chosen.items() if ["wait", 87000] not in steps])
            steps += [*rng.choice(ALIGN), *chosen[name]]
        else:
            before, after = rng.choice(list(troubles(rng).values()))
            steps += [*rng.choice(ALIGN), *before, ["wait", rng.choice((20, 70, 200))], *after]
        steps.append(["wait", rng.choice((40, 200, 700, 1500))])
    return [*steps, ["mend"], ["net", True], ["power", True], ["start"], ["wait", 1800]]


def random_life(seed: int, family: str) -> dict[str, Any]:
    rng = random.Random(f"{family} {seed}")
    steps = scene(seed + sorted(FAMILIES).index(family) * 131, rng) if seed % 2 else wander(rng)
    return {
        "family": family, "tracked": [] if rng.random() < 0.15 else [PHONE, TABLET],
        "sensors": rng.choice(("full", "full", "full", "basic", "off")),
        "second": rng.random() < 0.3,
        "access": "token" if rng.random() < 0.3 else "password",
        "steps": steps,
    }


KNOWN = Path(__file__).with_name("known_bugs.json")


def remixed_life(seed: int, family: str) -> dict[str, Any]:
    """Past bugs told again with other moments, or two of them in one life."""
    rng = random.Random(f"remix {family} {seed}")
    lives = [bug["life"] for bug in json.loads(KNOWN.read_text(encoding="utf-8")) if "life" in bug]
    first, second = rng.choice(lives), rng.choice(lives)
    steps = [list(step) for step in (*first["steps"], ["mend"], ["wait", 700], *second["steps"])]
    for index, step in enumerate(steps):
        if step[0] == "wait" and rng.random() < 0.5:
            steps[index] = ["wait", max(5, round(step[1] * rng.choice((0.3, 0.6, 1.5, 3))))]
    if rng.random() < 0.4:
        steps.insert(rng.randrange(1, len(steps)), rng.choice((["restart"], ["reboot"], ["reload"], ["crash"], ["expire"])))
    return {**first, "family": family, "steps": [*steps, ["mend"], ["wait", 1800]]}
