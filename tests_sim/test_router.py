"""The simulated routers must answer with the fields real ones were seen to send.

``recordings/shapes.json`` holds field names and kinds of values from routers on
KeeneticOS 4.3 to 5.2, and no values. Rows of ``show interface`` are kept by type.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests_sim.router import FAMILIES, make_router
from tests_sim.world import Clock

SHAPES = json.loads((Path(__file__).parent / "recordings/shapes.json").read_text(encoding="utf-8"))
# Tables whose keys are names somebody chose, not fields.
NAMED = ("show/ping-check.pingcheck[].interface", "show/interface.*.port")


def kind(value: Any) -> str:
    kinds = {bool: "flag", int: "number", float: "number", str: "text", type(None): "nothing"}
    return kinds[type(value)]


def fields(value: Any, path: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for key, inner in value.items():
            yield from fields(inner, f"{path}.*" if path in NAMED else f"{path}.{key}")
    elif isinstance(value, list):
        for inner in value:
            yield from fields(inner, f"{path}[]")
    else:
        yield path, kind(value)


def known(recorded: dict[str, list[str]], path: str) -> set[str]:
    """What was seen in this field; a type nobody recorded is held to all the others."""
    if path in recorded or not path.startswith("show/interface."):
        return set(recorded.get(path, ()))
    _, own, rest = path.split(".", 2)
    if any(name.startswith(f"show/interface.{own}.") for name in recorded):
        return set()
    return {what for name, kinds in recorded.items() if name.split(".", 2)[2] == rest for what in kinds}


def shape(leaf: str, answer: Any) -> dict[str, set[str]]:
    found: dict[str, set[str]] = defaultdict(set)
    if leaf == "show/interface":
        for row in answer.values():
            for path, what in fields(row, f"{leaf}.*"):
                found[path.replace(".*", f".{row['type']}", 1)].add(what)
    else:
        for path, what in fields(answer, leaf):
            found[path].add(what)
    return found


def moments(family: str) -> Iterator[Any]:
    """The same router well, with everything pulled out, and switched off."""
    clock = Clock()
    router = make_router(family, clock, 0)
    yield router
    for line in router.lines.values():
        line.cable = False
    for mac in router.clients:
        router.move(mac, False)
    for node in router.nodes.values():
        node.online = False
    clock.offset += 300
    router.tick()
    yield router
    router.running["down"] = [*router.lines, *router.aps, *router.vpns]
    clock.offset += 300
    router.tick()
    yield router


@pytest.mark.parametrize("leaf", sorted(SHAPES))
@pytest.mark.parametrize("family", sorted(FAMILIES))
def test_simulated_router_sends_the_fields_of_real_ones(family: str, leaf: str) -> None:
    if leaf in FAMILIES[family](Clock(), 0).model.missing:
        pytest.skip("this firmware has no such table")
    recorded = SHAPES[leaf]
    for router in moments(family):
        answer = router._stat(next(iter(router.lines))) if leaf == "show/interface/stat" else router._leaf(leaf)
        strange = {
            path: sorted(kinds) for path, kinds in shape(leaf, answer).items()
            if not kinds <= known(recorded, path)
        }
        assert not strange
