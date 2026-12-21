"""The dashboard card: its own test suite, and how Home Assistant gets to load it."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

import custom_components.keenetic_router_pro as integration
from custom_components.keenetic_router_pro import card
from custom_components.keenetic_router_pro.http_session import _SESSION_KEY
from test_integration_lifecycle import _FakeClient, _FakeConfigEntries, _FakeCoordinator, _FakeEntry

ROOT = Path(__file__).parents[1]


class FakeResources:
    """Lovelace's storage-mode resource collection."""

    def __init__(self, items=()):
        self.items = list(items)
        self.loaded = False

    async def async_get_info(self):
        self.loaded = True

    def async_items(self):
        assert self.loaded, "the collection is read before it is loaded"
        return list(self.items)

    async def async_create_item(self, data):
        self.items.append({"id": f"new{len(self.items)}", **data})

    async def async_update_item(self, item_id, data):
        next(item for item in self.items if item["id"] == item_id).update(data)

    async def async_delete_item(self, item_id):
        self.items = [item for item in self.items if item["id"] != item_id]


@pytest.fixture
def frontend(monkeypatch):
    """Stand-ins for the frontend and http components; returns the extra modules."""
    modules = []
    components = types.ModuleType("homeassistant.components.frontend")
    components.add_extra_js_url = lambda _hass, url: modules.append(url)
    http = types.ModuleType("homeassistant.components.http")
    http.StaticPathConfig = lambda url, path, cache: SimpleNamespace(url=url, path=path, cache=cache)
    monkeypatch.setitem(sys.modules, "homeassistant.components.frontend", components)
    monkeypatch.setitem(sys.modules, "homeassistant.components.http", http)
    return modules


def make_hass(resources=None, mode="storage", entries=(), running=True):
    paths = []

    async def register(configs):
        paths.extend(configs)

    async def run(func, *args):
        return func(*args)

    return SimpleNamespace(
        is_running=running,
        config=SimpleNamespace(components={"frontend"}),
        http=SimpleNamespace(async_register_static_paths=register),
        paths=paths,
        data={"lovelace": SimpleNamespace(resources=resources, resource_mode=mode)},
        async_add_executor_job=run,
        bus=SimpleNamespace(listeners=[]),
        config_entries=SimpleNamespace(async_entries=lambda _domain: list(entries)),
    )


def test_card_is_served_and_listed_once(frontend):
    resources = FakeResources([{"id": "a", "res_type": "module", "url": "/local/other.js"}])
    hass = make_hass(resources)
    asyncio.run(card.async_register_card(hass))
    asyncio.run(card.async_register_card(hass))
    ours = [item for item in resources.items if item["url"].startswith(card.CARD_URL)]
    assert len(ours) == 1
    assert ours[0]["res_type"] == "module"
    assert "?v=" in ours[0]["url"]
    assert hass.paths[0].url == card.CARD_URL
    assert Path(hass.paths[0].path).is_file()
    assert frontend == []


def test_an_updated_card_replaces_the_old_address(frontend):
    resources = FakeResources([{"id": "a", "res_type": "module", "url": f"{card.CARD_URL}?v=old"}])
    asyncio.run(card.async_register_card(make_hass(resources)))
    assert len(resources.items) == 1
    assert resources.items[0]["id"] == "a"
    assert not resources.items[0]["url"].endswith("?v=old")


def test_yaml_dashboards_load_the_card_as_an_extra_module(frontend):
    asyncio.run(card.async_register_card(make_hass(FakeResources(), mode="yaml")))
    assert len(frontend) == 1
    assert frontend[0].startswith(f"{card.CARD_URL}?v=")


def test_no_frontend_means_no_card(frontend):
    hass = make_hass(FakeResources())
    hass.config.components = set()
    asyncio.run(card.async_register_card(hass))
    assert hass.paths == []


def test_a_failing_dashboard_never_stops_the_integration(frontend):
    resources = FakeResources()

    async def broken():
        raise OSError("storage")

    resources.async_get_info = broken
    asyncio.run(card.async_register_card(make_hass(resources)))
    assert resources.items == []


def test_card_waits_for_home_assistant_to_start(frontend, monkeypatch):
    waiting = []
    monkeypatch.setattr(card, "_listen_once", lambda _hass, action: waiting.append(action))
    resources = FakeResources()
    hass = make_hass(resources, running=False)
    asyncio.run(card.async_setup_card(hass))
    assert resources.items == []
    asyncio.run(waiting[0](None))
    assert len(resources.items) == 1


def test_resource_goes_with_the_last_router_only(frontend):
    mine = SimpleNamespace(entry_id="one")
    other = SimpleNamespace(entry_id="two")
    for entries, left in (([mine, other], 1), ([mine], 0), ([], 0)):
        resources = FakeResources([{"id": "a", "url": f"{card.CARD_URL}?v=1"}])
        resources.loaded = True
        hass = make_hass(resources, entries=entries)
        asyncio.run(integration.async_remove_entry(hass, mine))
        assert len(resources.items) == left


def test_a_router_added_after_the_last_one_was_removed_brings_the_card_back(frontend, monkeypatch):
    resources = FakeResources()
    hass = make_hass(resources)
    hass.config_entries = _FakeConfigEntries()
    hass.config_entries.async_entries = lambda _domain: []
    hass.data[_SESSION_KEY] = SimpleNamespace(closed=False)
    monkeypatch.setattr(integration, "KeeneticClient", _FakeClient)
    monkeypatch.setattr(_FakeClient, "start_error", None)
    monkeypatch.setattr(integration, "KeeneticCoordinator", _FakeCoordinator)
    asyncio.run(card.async_setup_card(hass))
    entry = _FakeEntry({"host": "192.0.2.1", "username": "u", "password": "p"})  # nosec B105
    asyncio.run(integration.async_remove_entry(hass, entry))
    assert resources.items == []
    # Home Assistant calls async_setup once per start, so only the entry setup runs again.
    assert asyncio.run(integration.async_setup_entry(hass, entry))
    assert [item["url"].split("?")[0] for item in resources.items] == [card.CARD_URL]


def test_removing_a_router_clears_its_refused_access_repair(frontend, monkeypatch):
    deleted = []
    monkeypatch.setattr(integration.ir, "async_delete_issue", lambda _h, _d, key: deleted.append(key))
    entry = _FakeEntry({})
    asyncio.run(integration.async_remove_entry(make_hass(FakeResources()), entry))
    assert f"rci_blocked_{entry.entry_id}" in deleted


def test_manifest_lets_the_frontend_load_first():
    manifest = json.loads((ROOT / "custom_components/keenetic_router_pro/manifest.json").read_text())
    assert manifest["after_dependencies"] == ["frontend", "http", "lovelace"]


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_card_behaviour():
    result = subprocess.run(
        ["node", "--test", "tests/card/card.test.mjs"],
        cwd=ROOT, capture_output=True, text=True, timeout=120, check=False,
    )
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-2000:]
