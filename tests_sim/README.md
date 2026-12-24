# Simulated lives

The real integration in a real Home Assistant, a router that keeps its own
truth, and a clock that jumps. A day takes about a second, so hundreds of days
of lost lines, reboots, half-answered requests, restarts and settings run on
every push. At every moment Home Assistant must show what the router knows.

```bash
python -m tests_sim gate                    # what every push must pass
python -m tests_sim run --lives 200         # random lives, 200 per router family
python -m tests_sim run --grid              # every read broken in every way
python -m tests_sim run --start 5000 --shrink   # other lives, failures shortened
python -m tests_sim run --plan life.json    # one life, step by step
python -m tests_sim run --revision v2.2.0   # the same lives on a release
python -m tests_sim run --remix --lives 200 # two past bugs in one life, varied
python -m tests_sim compare                 # what changed since the last release
python -m tests_sim verify                  # past bugs, on the release that had them
python -m tests_sim score                   # past bugs a push finds unaided
python -m tests_sim plant                   # defects put back into this code
```

A stored life may name entities to print as they change: `"follow": ["default_route"]`,
or `["*"]` for all. `gate`, `compare`, `verify` and `score` need the release tags.
`requirements_sim.txt` lists what to install, on Python 3.13 or newer.

## What the lives are made of

Every second life is written by chance. The others are scenes, because most bugs
users met had one shape: something happened (`events`) while something was wrong
(`troubles`), from a certain state (`prelude`). The scenes go through every pair
of trouble and event in turn. A new line in one of the three tables of `plans.py`
meets all the others by itself, so when a whole kind of situation is missing, add
the line there.

The grid is the third source: each table the integration reads, failing in each
way (HTTP 503, an error inside a good answer, "not found", empty, garbage), for
one poll, for two and for half an hour.

## The rules

They are in `life.py` and rest on `truth()`, what each entity ought to show:

- the integration runs whenever the router answers;
- what is shown was true a moment ago, or says that it does not know;
- what has been true for a while, with nothing broken, is shown;
- a failover, an arrival, a departure and a new device are announced once, and
  only if they happened;
- what a person set stays set, also after a reboot, and nothing is set without one;
- downtime lies between what a perfect observer of the same polls could count;
- the password is asked for when it is wrong, and only then;
- an hour in which nothing happens writes next to nothing;
- what happens to one router does not concern the other.

## When a life fails

`--shrink` cuts it to the few steps that matter. Then decide which of the two is
wrong: the integration, or a belief of the simulator. The simulator may be
changed only with a recording, a field report or a documented limit that says so.

These are decisions, not bugs, and the rules allow them:

- an empty `show/system` or `show/interface` ends the refresh at once;
- an empty device table, or a missing ping check, is believed once it lasts;
- where the device table has no `link`, a device that left may be called back when
  the neighbour table stays unreadable: the device table is then believed alone;
- a router that closed its RCI address at the start is not tried again by itself:
  Repairs says so, and the entry is reloaded by a person;
- the first rate after silence is 0, before there is a second sample;
- saved settings that were not sent look like settings nobody made.

A rare failure usually lives in the second around a poll. The steps `before_poll`
and `mid_poll` aim there; a longer run of random waits does not.

## How good it is

`known_bugs.json` lists bugs that users met, from the changelog. One with a `life`
is noticed by the rules, and `verify` replays it on the release that had it and
on the one that cured it. One without is a known gap. `score` counts how many the
lives of a push find with no hint. `plants.txt` holds past defects as edits of the
present code; `plant` puts them back one by one and checks that a life breaks.
Without it nobody knows whether a green gate would have turned red. Raise these
numbers, not coverage.

## When a user reports a bug

1. Run the lives on the release that has it. If they find it, the shortened life
   is the failing test.
2. If they do not, something is missing: an event in `plans.py`, a trait of the
   router in `router.py`, or a rule in `life.py`. Add that, never a test of this
   one bug, until the old release fails.
3. Fix the integration and add the bug with its life to `known_bugs.json`.
4. Undo the fix in `plants.txt`, so that `plant` proves the gate would stop it.

## When the gate reports a difference

The same life gives another result than on the last release. If that is wanted,
add the entities (`client_*_last_seen` names many) and the reason to
`intended.json` under that release; the entry expires with the next release.
Otherwise it is a regression. Lives in which the release itself broke a rule are
not compared, nor is what turns unavailable during trouble: the rules hold both.

## Files

| File | Holds |
|---|---|
| `router.py` | Three router families: `office`, `home` and `small` (older firmware) |
| `recordings/` | The fields real routers send; `test_router.py` holds the simulated ones to it |
| `life.py` | The steps of a life and the rules that must hold |
| `plans.py` | The author of random lives, and the grid |
| `known_bugs.json` | Bugs of past releases, each with a short life that shows it |
| `plants.txt` | Past defects as edits of the present code |
| `intended.json` | Wanted differences from the last release |
| `world.py`, `fleet.py`, `worker.py` | Virtual time, and many lives at once |
