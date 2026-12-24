"""What changed since the last release, over the same lives.

Every difference between the released integration and the working tree must be
either wanted and written down in ``intended.json``, or fixed. Lives that break a
rule on the release itself are left out: there the difference is the cure.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections import Counter, defaultdict
from datetime import datetime
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from .fleet import REPO, run_lives

INTENDED = Path(__file__).with_name("intended.json")
RELEASE = re.compile(r"v(\d+)\.(\d+)\.(\d+)$")
# Two versions may poll at slightly different moments of a running download,
# and a byte counter is published in steps.
RELATIVE, ABSOLUTE, SECONDS, STEP = 0.03, 0.4, 180, 1.1e8


def last_release() -> str:
    """The newest stable tag this commit is built on, or the newest there is."""
    for extra in (["--merged", "HEAD"], []):
        tags = subprocess.run(
            ["git", "tag", *extra], cwd=REPO, check=True, capture_output=True, text=True
        ).stdout.split()
        stable = [(tuple(map(int, match.groups())), tag) for tag in tags if (match := RELEASE.match(tag))]
        if stable:
            return max(stable)[1]
    raise RuntimeError("no release tag; fetch the tags first")


def intended(release: str) -> list[dict[str, Any]]:
    """Declared differences from this release. Those from older ones have expired."""
    entries = json.loads(INTENDED.read_text(encoding="utf-8"))
    return [entry for entry in entries if entry["since"] == release]


def alike(name: str, old: str | None, new: str | None) -> bool:
    if old == new or name.endswith("cpu_load"):
        return True  # the load of a processor is another one a second later
    if old is None or new is None:
        return False
    try:
        before, after = float(old), float(new)
    except ValueError:
        try:
            gap = datetime.fromisoformat(old) - datetime.fromisoformat(new)
        except (ValueError, TypeError):
            return False
        return abs(gap.total_seconds()) <= SECONDS
    if name.endswith("_bytes"):
        return abs(before - after) <= STEP
    if name.endswith("_throughput"):
        return (before > 0) == (after > 0)  # the rules hold the size of it
    return abs(before - after) <= max(ABSOLUTE, RELATIVE * abs(before))


def moved(events: list[list[str]]) -> Counter:
    """Where each device ended up, and what was announced as new.

    A short outage is seen by one version and missed by the other, whose polls
    fall a second apart. Whether each event was true is a matter for the rules.
    """
    step = {"client_connected": 1, "client_disconnected": -1, "new_device": 1}
    total: Counter = Counter()
    for name, whose in events:
        total[name == "new_device", whose] += step.get(name, 0)
    return total


def first_difference(old: dict[str, Any], new: dict[str, Any]) -> list[tuple[str, Any, Any, float]]:
    """The differences at the first check where the two lives part.

    Later ones mostly follow from the first, so they would only add noise. How
    soon trouble makes a thing unavailable depends on the second of the poll,
    and the rules hold the limits of it.
    """
    earlier: set[str] = set()
    pairs = list(zip(old["snapshots"], new["snapshots"], strict=False))
    for index, (before, after) in enumerate(pairs):
        calm = before["calm"] and after["calm"]
        found = [
            (name, before["states"].get(name), after["states"].get(name), after["minute"])
            for name in sorted(before["states"].keys() | after["states"].keys())
            if not alike(name, before["states"].get(name), after["states"].get(name))
            and (calm or "unavailable" not in (before["states"].get(name), after["states"].get(name)))
        ]
        # Seen once, it is the same news a poll apart; a life ends in calm.
        if lasting := [row for row in found if row[0] in earlier or index == len(pairs) - 1]:
            return lasting
        earlier = {row[0] for row in found}
    for before, after in zip(old["commands"] + [None], new["commands"] + [None], strict=False):
        if before != after:
            return [("commands", before, after, 0.0)]
    before, after = moved(old["events"]), moved(new["events"])
    return [
        ("events", f"{whose[1]} {before[whose]:+}", f"{whose[1]} {after[whose]:+}", 0.0)
        for whose in sorted(before.keys() | after.keys()) if before[whose] != after[whose]
    ]


def compare(
    plans: list[dict[str, Any]], release: str, results: list[dict[str, Any]] | None = None, *, jobs: int | None = None
) -> dict[str, list[dict[str, Any]]]:
    """Undeclared differences by entity, with the lives that show them.

    ``results`` are the same lives on this code, when they were run already.
    """
    declared = [name for entry in intended(release) for name in entry["entities"]]
    found: dict[str, list[dict[str, Any]]] = defaultdict(list)
    pairs = zip(
        plans, run_lives(plans, release, jobs=jobs), results or run_lives(plans, jobs=jobs), strict=True
    )
    for plan, old, new in pairs:
        if old["failures"]:
            continue  # the release was wrong here, so its life is no measure
        old, new = without(old, declared), without(new, declared)
        for name, before, after, minute in first_difference(old, new):
            found[name].append({"plan": plan, "minute": minute, "old": before, "new": after})
    return dict(found)


def without(result: dict[str, Any], names: list[str]) -> dict[str, Any]:
    snapshots = [
        {**shot, "states": {
            k: v for k, v in shot["states"].items() if not any(fnmatchcase(k, name) for name in names)
        }}
        for shot in result["snapshots"]
    ]
    kept = {what: [] if what in names else result[what] for what in ("commands", "events")}
    return {**result, **kept, "snapshots": snapshots}


def describe(found: dict[str, list[dict[str, Any]]]) -> str:
    lines = []
    for name, cases in sorted(found.items(), key=lambda item: -len(item[1])):
        pairs = Counter((str(case["old"]), str(case["new"])) for case in cases)
        shown = ", ".join(f"{old} → {new} (×{count})" for (old, new), count in pairs.most_common(3))
        lines.append(f"{name}: {len(cases)} lives, {shown}")
    return "\n".join(lines)
