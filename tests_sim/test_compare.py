"""What the comparison with a release calls a difference."""

from __future__ import annotations

from tests_sim.compare import first_difference


def life(*shown: str, calm: bool = True, events: tuple = ()) -> dict:
    return {
        "snapshots": [
            {"minute": minute, "calm": calm, "states": {"default_route": state}} for minute, state in enumerate(shown)
        ],
        "commands": [], "events": [list(event) for event in events],
    }


def test_a_lasting_difference_is_one() -> None:
    assert first_difference(life("a", "a", "a"), life("a", "b", "b"))[0][:3] == ("default_route", "a", "b")
    assert first_difference(life("a", "a"), life("a", "b"))


def test_the_same_news_a_poll_later_is_none() -> None:
    assert not first_difference(life("a", "a", "b", "b"), life("a", "b", "b", "b"))


def test_silence_in_trouble_is_left_to_the_rules() -> None:
    old, new = life("a", "a", calm=False), life("unavailable", "unavailable", calm=False)
    assert not first_difference(old, new)
    assert first_difference(old, life("b", "b", calm=False))
    assert first_difference(life("a", "a"), life("unavailable", "unavailable"))


def test_events_count_by_where_they_end() -> None:
    left, back = ("client_disconnected", "x"), ("client_connected", "x")
    assert not first_difference(life("a", events=(left, back)), life("a"))
    assert first_difference(life("a", events=(left,)), life("a"))
