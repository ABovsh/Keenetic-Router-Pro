"""Runs lives against one copy of the integration. Started by ``fleet.py``.

Reads one plan per line on standard input and prints one result per line. The
copy under test comes first on ``sys.path``, so any release can be tested by
the simulator of today.
"""

from __future__ import annotations

import importlib
import json
import logging
import pkgutil
import sys
import warnings
from pathlib import Path


def main() -> None:
    integration = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(integration))
    warnings.simplefilter("ignore")
    logging.basicConfig(handlers=[logging.NullHandler()])
    import custom_components.keenetic_router_pro as package  # noqa: PLC0415

    # Every module at once: the virtual clock replaces the clocks they import.
    for found in pkgutil.walk_packages(package.__path__, f"{package.__name__}."):
        importlib.import_module(found.name)

    assert Path(package.__path__[0]).parents[1] == integration
    from tests_sim.life import run_life  # noqa: PLC0415

    results = sys.stdout
    sys.stdout = sys.stderr
    for line in sys.stdin:
        print(json.dumps(run_life(json.loads(line))), file=results, flush=True)


if __name__ == "__main__":
    main()
