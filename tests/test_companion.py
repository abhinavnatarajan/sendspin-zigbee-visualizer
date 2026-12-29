"""Exercise the private adapter against Music Assistant's real provider and config models."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import aiohttp
import pytest
from aiohttp import web

pytest.importorskip("music_assistant", reason="run in the Music Assistant test environment")

import music_assistant.providers
from music_assistant_models.config_entries import ProviderConfig
from music_assistant_models.errors import ProviderUnavailableError
from music_assistant_models.provider import ProviderManifest

COMPANION = Path(__file__).resolve().parents[1] / "providers"


@pytest.fixture
async def provider(monkeypatch, tmp_path, aiohttp_server):
    from importlib import import_module

    monkeypatch.setattr(
        music_assistant.providers, "__path__", [*music_assistant.providers.__path__, str(COMPANION)]
    )
    module = import_module("music_assistant.providers.sendspin_zigbee_visualizer")
    manifest = ProviderManifest.from_dict(
        json.loads((COMPANION / "sendspin_zigbee_visualizer/manifest.json").read_text())
    )
    state = {
        "fields": [
            {
                "key": "angle",
                "label": "Colour angle variation",
                "description": "Rotation",
                "min": 0,
                "max": 180,
                "default": 15,
            }
        ],
        "values": {"angle": 40},
    }
    patches = []

    async def settings(request):
        if request.headers.get("Authorization") != "Bearer sample-token":
            raise web.HTTPUnauthorized()
        if request.method == "PATCH":
            changes = await request.json()
            patches.append(changes)
            state["values"].update(changes)
        return web.json_response(state)

    app = web.Application()
    app.router.add_route("*", "/settings", settings)
    server = await aiohttp_server(app)
    token = tmp_path / "credential"
    token.write_text("sample-token\n")
    monkeypatch.setenv("SENDSPIN_ZIGBEE_VISUALIZER_TOKEN_FILE", str(token))
    monkeypatch.setenv("SENDSPIN_ZIGBEE_VISUALIZER_SETTINGS_URL", str(server.make_url("/settings")))
    async with aiohttp.ClientSession() as session:
        mass = SimpleNamespace(cache=None, config=Mock(), http_session=session)
        raw = {"domain": manifest.domain, "instance_id": manifest.domain, "type": "plugin"}
        instance = await module.setup(mass, manifest, ProviderConfig.parse([], raw))
        yield instance, raw, state, patches, token


async def test_live_settings(provider):
    instance, raw, state, patches, _ = provider
    entries = await instance.get_config_entries()
    config = ProviderConfig.parse(entries, raw)
    config.validate()
    entry = config.values["sendspin_zigbee_visualizer_angle"]
    assert entry.range == (0, 180) and entry.immediate_apply
    assert entry.to_dict()["label"] == "Colour angle variation"
    assert entry.value == 40
    changed = config.update({"sendspin_zigbee_visualizer_angle": 0})
    await instance.update_config(config, changed)
    assert patches == [{"angle": 0}]
    instance.mass.config.remove.assert_called_once_with(
        "providers/sendspin_zigbee_visualizer/values/sendspin_zigbee_visualizer_angle"
    )
    assert "sample-token" not in str(config.to_dict())
    state["values"]["angle"] = 13
    fresh = ProviderConfig.parse(await instance.get_config_entries(), raw)
    assert fresh.get_value("sendspin_zigbee_visualizer_angle") == 13


async def test_reject_remote_and_invalid_schema(provider, monkeypatch):
    instance, _, state, _, _ = provider
    state["fields"][0]["key"] = "invalid/key"
    with pytest.raises(ProviderUnavailableError, match="ValueError"):
        await instance.get_config_entries()
    monkeypatch.setenv("SENDSPIN_ZIGBEE_VISUALIZER_SETTINGS_URL", "http://example.invalid/settings")
    with pytest.raises(ProviderUnavailableError, match="ValueError"):
        await instance.get_config_entries()


async def test_failed_patch_does_not_mask_state(provider):
    instance, raw, state, _, token = provider
    config = ProviderConfig.parse(await instance.get_config_entries(), raw)
    token.write_text("bad-token")
    with pytest.raises(ProviderUnavailableError, match="HTTP 401"):
        await instance.update_config(config, config.update({"sendspin_zigbee_visualizer_angle": 7}))
    instance.mass.config.remove.assert_called_once()
    assert state["values"]["angle"] == 40


async def test_standalone_persistence(provider, monkeypatch, tmp_path, aiohttp_server):
    """Save a zero and a nonzero value via MA, then reload the service from disk."""
    from sendspin_zigbee_visualizer.settings import FIELDS, Settings, application

    instance, raw, _, _, token = provider
    path = tmp_path / "settings.json"
    settings = Settings(path)
    token.write_text("x" * 48)
    server = await aiohttp_server(application(settings, token.read_text(), dict))
    monkeypatch.setenv("SENDSPIN_ZIGBEE_VISUALIZER_SETTINGS_URL", str(server.make_url("/settings")))

    config = ProviderConfig.parse(await instance.get_config_entries(), raw)
    assert set(config.values) == {f"sendspin_zigbee_visualizer_{field.key}" for field in FIELDS} | {
        "show_sendspin_pairing_code",
        "zigbee_light_notice",
    }
    changes = config.update(
        {"sendspin_zigbee_visualizer_angle": 0, "sendspin_zigbee_visualizer_master": 75}
    )
    await instance.update_config(config, changes)
    assert settings.master == 0.75
    restarted = Settings(path)
    assert restarted.values == settings.values
    assert restarted.variation.angle == 0


async def test_light_picker(provider, monkeypatch, tmp_path, aiohttp_server):
    from sendspin_zigbee_visualizer.settings import Settings, application

    instance, raw, _, _, token = provider
    path = tmp_path / "lights.json"
    settings = Settings(path)
    token.write_text("x" * 48)
    options = {"light.first": ("Reading lamp", "abc"), "light.second": ("Desk", "def")}

    async def discover():
        return options

    changed = Mock()
    server = await aiohttp_server(application(settings, token.read_text(), dict, discover, changed))
    monkeypatch.setenv("SENDSPIN_ZIGBEE_VISUALIZER_SETTINGS_URL", str(server.make_url("/settings")))
    key = "sendspin_zigbee_visualizer_lights"

    async def reload():
        config = ProviderConfig.parse(await instance.get_config_entries(), raw)
        config.validate()
        return config

    config = await reload()
    entry = config.values[key]
    assert entry.multi_value and not entry.required and entry.immediate_apply
    assert entry.to_dict()["options"][0]["title"] == "Reading lamp"
    assert config.get_value(key) == []
    await instance.update_config(config, config.update({key: list(options)}))
    assert Settings(path).lights == tuple(options)
    changed.assert_called_once()
    del options["light.first"]
    config = await reload()
    assert config.get_value(key) == ["light.first", "light.second"]
    await instance.update_config(config, config.update({key: []}))
    assert (await reload()).get_value(key) == []
    assert Settings(path).lights == ()
    assert changed.call_count == 2


async def test_discovery_lifecycle(provider, monkeypatch):
    from unittest.mock import AsyncMock

    from sendspin_zigbee_visualizer.companion import Companion

    instance, _, _, _, _ = provider
    hass = SimpleNamespace(connected=True, send_command=AsyncMock(return_value=[]))
    instance.mass.get_provider = Mock(return_value=SimpleNamespace(hass=hass))
    # Let the OS choose the loopback port in tests.
    site = web.TCPSite
    monkeypatch.setattr(web, "TCPSite", lambda runner, host, port: site(runner, host, 0))
    await instance.handle_async_init()
    try:
        host, port = instance._runner.addresses[0]
        client = Companion(f"http://{host}:{port}", "sample-token")
        assert await client.snapshot() == ([], {})
        hass.send_command.assert_awaited_once_with("zha/devices")
    finally:
        await instance.unload()
    assert instance._runner is None


async def test_pairing_button(provider, monkeypatch, tmp_path, aiohttp_server):
    from sendspin_zigbee_visualizer.settings import Settings, application

    instance, raw, _, _, token = provider
    settings = Settings(tmp_path / "settings.json")
    token.write_text("x" * 48)
    current = Mock(return_value=None)
    server = await aiohttp_server(
        application(settings, token.read_text(), dict, pairing_code=current)
    )
    monkeypatch.setenv("SENDSPIN_ZIGBEE_VISUALIZER_SETTINGS_URL", str(server.make_url("/settings")))
    entries = await instance.get_config_entries()
    button = entries[0]
    assert button.action_label == "Show pairing code"
    assert button.action == "show_sendspin_pairing_code"
    assert "No pairing request" in (await instance.handle_config_action(button.action)).message
    current.return_value = "012345"
    config = ProviderConfig.parse(await instance.get_config_entries(), raw)
    assert "012345" not in str(config.to_dict())
    current.assert_called_once()
    result = await instance.handle_config_action(button.action)
    assert "012345" in result.to_dict()["message"]
    current.return_value = None
    assert "012345" not in (await instance.handle_config_action(button.action)).message
    assert not settings.path.exists()
    token.write_text("wrong-token")
    with pytest.raises(ProviderUnavailableError):
        await instance.handle_config_action(button.action)
    assert current.call_count == 3
