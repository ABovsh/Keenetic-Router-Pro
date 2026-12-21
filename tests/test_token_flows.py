"""Token forms, migration and entry lifecycle with a fake router."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.const import CONF_ACCESS_TOKEN

import custom_components.keenetic_router_pro as integration
from custom_components.keenetic_router_pro import config_flow
from custom_components.keenetic_router_pro.api import KeeneticClient
from custom_components.keenetic_router_pro.const import CONF_USE_CHALLENGE_AUTH, DOMAIN
from conftest import TEST_HOST
from test_access_token import HEADER, TOKEN, TokenSession
from test_api_lifecycle import FakeResponse
from test_config_flow_reauth import ConfigEntries, _entry
from test_config_flow_user_step import _flow
from test_integration_lifecycle import _FakeCoordinator, _FakeEntry, _hass

HTTPS = {"host": TEST_HOST, "ssl": True, "port": 443}
TOKEN_DATA = {**HTTPS, CONF_ACCESS_TOKEN: TOKEN}
SYSTEM = {"device": "Router", "hostname": "router"}
INTERFACES = {"Bridge0": {"mac": "aa:bb:cc:00:00:01"}}
CAPABLE = {"WWW-Authenticate": "x-ndw2-interactive, x-ndw4-interactive"}


def _fields(result):
    return {key.schema: value for key, value in result["data_schema"].schema.items()}


def _assert_token_form(result):
    assert list(_fields(result)) == [CONF_ACCESS_TOKEN]
    assert _fields(result)[CONF_ACCESS_TOKEN].args[0].kwargs["type"] == "password"
    assert TOKEN not in str(result)


def _session(monkeypatch, *responses):
    session = TokenSession(list(responses))
    monkeypatch.setattr(config_flow, "async_get_keenetic_session", lambda hass: session)
    monkeypatch.setattr(integration, "async_get_keenetic_session", lambda hass: session)
    return session


async def test_setup_probes_before_asking_only_for_token(monkeypatch):
    session = _session(
        monkeypatch,
        FakeResponse(401, headers=CAPABLE),
        FakeResponse(401),
        FakeResponse(401),  # the probe confirms that the token is rejected
        FakeResponse(json_data=SYSTEM),
        FakeResponse(json_data=INTERFACES),
    )
    monkeypatch.setattr(KeeneticClient, "async_get_clients", AsyncMock(return_value=[]))
    flow = _flow()
    assert set(_fields(await flow.async_step_connection())) == set(HTTPS)
    form = await flow.async_step_connection(HTTPS)
    assert form["step_id"] == "token"
    _assert_token_form(form)
    assert len(session.calls) == 1
    assert session.calls[0][1].endswith("/auth")
    bad = await flow.async_step_token({CONF_ACCESS_TOKEN: "bad"})
    assert bad["errors"] == {"base": "invalid_auth"}
    _assert_token_form(bad)
    result = await flow.async_step_token({CONF_ACCESS_TOKEN: f" {TOKEN} "})
    assert result["type"] == "create_entry"
    assert result["data"] == {**TOKEN_DATA, "connection_mode": "direct", "tracked_clients": []}
    assert session.calls[-1][2]["headers"] == HEADER


@pytest.mark.parametrize(
    "status,expected", [(401, "token_requires_https"), (503, "cannot_connect")]
)
async def test_probe_errors_keep_connection_form(monkeypatch, status, expected):
    session = _session(monkeypatch, FakeResponse(status, headers=CAPABLE))
    result = await _flow().async_step_connection({**HTTPS, "ssl": False})
    assert result["step_id"] == "connection"
    assert result["errors"] == {"base": expected}
    assert len(session.calls) == 1


async def test_older_router_still_uses_password(monkeypatch):
    _session(monkeypatch, FakeResponse(401, headers={"WWW-Authenticate": "x-ndw2-interactive"}))
    flow = _flow()
    result = await flow.async_step_connection(HTTPS)
    assert result["step_id"] == "credentials"
    assert set(_fields(result)) == {"username", "password", CONF_USE_CHALLENGE_AUTH}
    assert _fields(result)["password"].args[0].kwargs["type"] == "password"


@pytest.mark.parametrize("step", ["reauth_confirm", "reconfigure_connection"])
async def test_token_replacement(monkeypatch, step):
    entry = _entry()
    entry.data = dict(TOKEN_DATA)
    flow = _flow()
    flow.context = {"entry_id": entry.entry_id}
    flow.hass.config_entries = ConfigEntries(entry)
    session = _session(
        monkeypatch, FakeResponse(json_data=SYSTEM), FakeResponse(json_data=INTERFACES)
    )
    handler = getattr(flow, "async_step_" + step)
    form = await handler()
    if step == "reauth_confirm":
        _assert_token_form(form)
        data = {}
    else:
        assert set(_fields(form)) == set(TOKEN_DATA)
        assert TOKEN not in str(form)
        invalid = await handler({**TOKEN_DATA, "ssl": False})
        assert invalid["errors"] == {"base": "token_requires_https"}
        assert not session.calls
        data = HTTPS
    result = await handler({**data, CONF_ACCESS_TOKEN: "new-token"})
    assert result["reason"].endswith("_successful")
    assert entry.data[CONF_ACCESS_TOKEN] == "new-token"
    assert "password" not in entry.data
    assert session.calls[0][2]["headers"] == {"X-NDMA-TKN": "new-token"}


async def test_options_fallback_uses_token(monkeypatch):
    entry = _entry()
    entry.data = dict(TOKEN_DATA)
    entry.options = {}
    _session(monkeypatch)
    clients = AsyncMock(return_value=[])
    monkeypatch.setattr(KeeneticClient, "async_get_clients", clients)
    flow = config_flow.KeeneticOptionsFlow(entry)
    flow.hass = SimpleNamespace()
    await flow.async_step_init()
    clients.assert_awaited_once()


@pytest.mark.parametrize("mode", ["token", "challenge", "basic", "offline", "legacy", "ip"])
async def test_runtime_raises_one_fixable_issue_for_password_only(monkeypatch, mode):
    data = dict(TOKEN_DATA) if mode == "token" else {**_entry().data, **HTTPS}
    if mode == "ip":
        # Older entries stored the address under "ip" instead of "host".
        data["ip"] = data.pop("host")
    entry = _FakeEntry(data)
    hass = _hass()
    responses = []
    if mode == "challenge":
        data[CONF_USE_CHALLENGE_AUTH] = True
        responses = [
            FakeResponse(
                401, headers={**CAPABLE, "X-NDM-Challenge": "test", "Set-Cookie": "session=test"}
            ),
            FakeResponse(),
        ]
    elif mode != "token":
        responses = [
            FakeResponse(),
            FakeResponse(
                503 if mode == "offline" else 401, headers={} if mode == "legacy" else CAPABLE
            ),
        ]
    session = _session(monkeypatch, *responses)
    monkeypatch.setattr(integration, "KeeneticCoordinator", _FakeCoordinator)
    create = Mock()
    delete = Mock()
    monkeypatch.setattr(integration.ir, "async_create_issue", create)
    monkeypatch.setattr(integration.ir, "async_delete_issue", delete)
    assert await integration.async_setup_entry(hass, entry)
    if mode == "token":
        assert session.calls == []
        assert entry.runtime_data.client._auth_header == HEADER
    elif mode in ("challenge", "basic", "ip"):
        create.assert_called_once()
        assert create.call_args.args[2] == f"switch_to_token_{entry.entry_id}"
        assert create.call_args.kwargs["is_fixable"] is True
        assert create.call_args.kwargs["data"] == {"entry_id": entry.entry_id}
        # Entries often share a title, so the Repair names the router's host too.
        assert create.call_args.kwargs["translation_placeholders"] == {
            "title": entry.title,
            "host": entry.data.get("host") or entry.data["ip"],
        }
        assert len(session.calls) == 2
    else:
        create.assert_not_called()
    if mode in ("token", "legacy"):
        delete.assert_any_call(hass, DOMAIN, f"switch_to_token_{entry.entry_id}")


@pytest.mark.parametrize("outcome", ["valid", "invalid", "wrong_router", "http", "missing"])
async def test_one_paste_repair(monkeypatch, outcome):
    from custom_components.keenetic_router_pro import repairs

    entry = _entry()
    if outcome != "http":
        entry.data.update(HTTPS)
    entry.data.update(
        {CONF_USE_CHALLENGE_AUTH: True, "tracked_clients": [{"mac": "aa:bb:cc:dd:ee:ff"}]}
    )
    entry.domain = DOMAIN
    entries = ConfigEntries(entry)
    entries.async_reload = AsyncMock(return_value=True)
    hass = SimpleNamespace(config_entries=entries)
    session = _session(
        monkeypatch,
        FakeResponse(403 if outcome == "invalid" else 200, json_data=SYSTEM),
        *([FakeResponse(403)] if outcome == "invalid" else []),  # confirming probe
        FakeResponse(
            json_data={
                "Bridge0": {
                    "mac": "aa:bb:cc:00:00:02" if outcome == "wrong_router" else "aa:bb:cc:00:00:01"
                }
            }
        ),
    )
    entry_id = "removed" if outcome == "missing" else entry.entry_id
    flow = await repairs.async_create_fix_flow(
        hass, f"switch_to_token_{entry_id}", {"entry_id": entry_id}
    )
    flow.hass = hass
    form = await flow.async_step_init({"issue_id": f"switch_to_token_{entry_id}"})
    if outcome == "missing":
        assert form["type"] == "abort"
        assert not session.calls
        return
    _assert_token_form(form)
    result = await flow.async_step_token({CONF_ACCESS_TOKEN: TOKEN})
    if outcome == "valid":
        assert result["type"] == "create_entry"
        assert result["data"] == {}
        assert entry.data == {
            **TOKEN_DATA,
            "connection_mode": "direct",
            "tracked_clients": [{"mac": "aa:bb:cc:dd:ee:ff"}],
        }
        entries.async_reload.assert_awaited_once_with(entry_id)
    else:
        assert not entries.updated
        entries.async_reload.assert_not_awaited()
        assert (
            result["errors"]["base"]
            == {
                "http": "token_requires_https",
                "invalid": "invalid_auth",
                "wrong_router": "wrong_router",
            }[outcome]
        )
    if outcome == "http":
        assert not session.calls
    else:
        assert session.calls[0][2]["headers"] == HEADER


@pytest.mark.parametrize("step", ["setup", "repair", "reauth_confirm", "reconfigure_connection"])
@pytest.mark.parametrize(
    "system,interfaces",
    [({}, {}), ({}, INTERFACES), (SYSTEM, {}), (SYSTEM, ["bad"])],
)
async def test_token_requires_both_critical_reads(monkeypatch, step, system, interfaces):
    from custom_components.keenetic_router_pro.repairs import SwitchToTokenFlow

    entry = _entry()
    entry.domain = DOMAIN
    entry.data.update(HTTPS)
    if step in ("reauth_confirm", "reconfigure_connection"):
        entry.data = dict(TOKEN_DATA)
    original = entry.data.copy()
    entries = ConfigEntries(entry)
    entries.async_reload = AsyncMock()
    _session(monkeypatch, FakeResponse(json_data=system), FakeResponse(json_data=interfaces))
    monkeypatch.setattr(KeeneticClient, "async_get_clients", AsyncMock(return_value=[]))
    flow = _flow()
    flow.context = {"entry_id": entry.entry_id}
    flow.hass.config_entries = entries
    token = {CONF_ACCESS_TOKEN: "replacement"}
    if step == "repair":
        repair = SwitchToTokenFlow(entry.entry_id)
        repair.hass = flow.hass
        result = await repair.async_step_token(token)
    elif step == "setup":
        flow._user_input = dict(HTTPS)
        result = await flow.async_step_token(token)
    elif step == "reauth_confirm":
        result = await flow.async_step_reauth_confirm(token)
    else:
        result = await flow.async_step_reconfigure_connection({**HTTPS, **token})

    assert entry.data == original
    assert entries.updated == []
    entries.async_reload.assert_not_awaited()
    assert result["type"] == "form"
    assert result["errors"] == {"base": "token_no_data"}


async def test_token_must_confirm_existing_router_mac(monkeypatch):
    entry = _entry()
    entry.data = dict(TOKEN_DATA)
    flow = _flow()
    flow.context = {"entry_id": entry.entry_id}
    flow.hass.config_entries = ConfigEntries(entry)
    _session(
        monkeypatch,
        FakeResponse(json_data=SYSTEM),
        FakeResponse(json_data={"Bridge0": {"mac": "00:00:00:00:00:00"}}),
    )
    result = await flow.async_step_reauth_confirm({CONF_ACCESS_TOKEN: "replacement"})
    assert flow.hass.config_entries.updated == []
    assert result["reason"] == "wrong_router"
