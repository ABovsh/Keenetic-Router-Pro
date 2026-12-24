"""Every planted defect still undoes a fix of the present code, and is a real edit."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests_sim.plant import INTEGRATION, lives, misfits, plants, put_back


@pytest.mark.parametrize("name", sorted(plants()))
def test_plant_fits_the_present_code(name: str, tmp_path: Path) -> None:
    edits = plants()[name]
    assert misfits(edits) == [], "the fix moved: move the plant with it"
    put_back(edits, tmp_path)
    for file, _now, planted in edits:
        text = (tmp_path / INTEGRATION / file).read_text(encoding="utf-8")
        assert planted in text
        ast.parse(text)


def test_every_plant_has_a_life() -> None:
    assert set(plants()) <= set(lives())
