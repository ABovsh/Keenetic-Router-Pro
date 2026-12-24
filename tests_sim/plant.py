"""Proof that the gate blocks: past defects put back into the present code.

A stored life shows that a rule noticed a bug on an old release. Whether it
would notice the same mistake made today is another question, and this answers
it: ``plants.txt`` undoes one fix at a time, and a life has to break.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from collections import defaultdict
from pathlib import Path

from .fleet import REPO, Fleet, Plan, run_lives
from .score import known_bugs
from .shrink import kinds

PLANTS = Path(__file__).with_name("plants.txt")
INTEGRATION = Path("custom_components/keenetic_router_pro")
BLOCK = re.compile(r"^== (\S+) (\S+)\n<<<\n(.*?)\n---\n(.*?)\n>>>$", re.S | re.M)
LIFE = re.compile(r"^life (\S+) (\{.*\})$", re.M)

Edits = list[tuple[str, str, str]]


def plants() -> dict[str, Edits]:
    """The edits of each defect: file, text now, text with the defect."""
    found: dict[str, Edits] = defaultdict(list)
    for name, file, now, planted in BLOCK.findall(PLANTS.read_text(encoding="utf-8")):
        found[name].append((file, now, planted))
    return dict(found)


def lives() -> dict[str, Plan]:
    """The short life that notices each defect: its own, or that of the bug."""
    of_bugs = {bug["id"]: bug["life"] for bug in known_bugs() if "life" in bug}
    own = LIFE.findall(PLANTS.read_text(encoding="utf-8"))
    return of_bugs | {name: json.loads(life) for name, life in own}


def misfits(edits: Edits) -> list[str]:
    """Files whose text the plant no longer knows: the fix moved or is gone."""
    return [
        file for file, now, _planted in edits
        if (REPO / INTEGRATION / file).read_text(encoding="utf-8").count(now) != 1
    ]


def put_back(edits: Edits, folder: Path) -> None:
    """A copy of the integration with one defect in it."""
    shutil.copytree(
        REPO / "custom_components", folder / "custom_components", ignore=shutil.ignore_patterns("__pycache__")
    )
    for file, now, planted in edits:
        path = folder / INTEGRATION / file
        path.write_text(path.read_text(encoding="utf-8").replace(now, planted), encoding="utf-8")


def plant(plans: list[Plan], *, only: set[str], blind: bool, jobs: int | None) -> int:
    """How each defect is noticed: by its stored life, or else by the lives of the gate."""
    stored = lives()
    missed = []
    chosen = {name: edits for name, edits in plants().items() if not only or name in only}
    held = run_lives([stored[name] for name in chosen if name in stored], jobs=jobs)
    if broken := [result for result in held if result["failures"]]:
        print(f"the code without a defect breaks {len(broken)} of these lives: {broken[0]['failures'][0]}")
        return 1
    for name, edits in chosen.items():
        if moved := misfits(edits):
            missed.append(name)
            print(f"MOVED  {name}: {', '.join(moved)}", flush=True)
            continue
        with tempfile.TemporaryDirectory(prefix="keenetic-plant-") as folder:
            put_back(edits, Path(folder))
            with Fleet(jobs=jobs, folder=Path(folder)) as fleet:
                by = None
                if name in stored and not blind:
                    result = fleet.run([stored[name]])[0]
                    by = ("its life", sorted(kinds(result))) if result["failures"] else None
                if by is None:
                    results = fleet.run(plans, enough=lambda result: bool(result["failures"]))
                    seen = [result for result in results if result]
                    broken = [result for result in seen if result["failures"]]
                    by = (f"life {len(seen)}", sorted(kinds(broken[0]))) if broken else None
        if by is None:
            missed.append(name)
            print(f"MISSED {name}", flush=True)
        else:
            print(f"seen   {name}: {by[0]}, {', '.join(by[1])}", flush=True)
    print(f"\n{len(chosen) - len(missed)} of {len(chosen)} planted defects noticed")
    return 1 if missed else 0


__all__ = ["lives", "misfits", "plant", "plants", "put_back"]
