"""Verify Music Assistant setup, config persistence and unloading."""

import pytest

pytest.importorskip("music_assistant")
from music_assistant_models.config_entries import ProviderConfig
from music_assistant_models.errors import SetupFailedError

from sendspin_zigbee_visualizer.provider import _endpoint


@pytest.mark.parametrize(
    "url", ["http://localhost", "ws://", "ws://user:secret@host", "ws://host/#fragment"]
)
def test_invalid_endpoint(url):
    with pytest.raises(SetupFailedError):
        _endpoint(url)


async def test_config(host):
    instance, sendspin = host
    assert instance.config.get_value("ziggurat_url") == "ws://127.0.0.1:9999"
    await instance.handle_async_init()
    bridge = instance._bridge
    config = instance.config
    changed = config.update({"angle": 0, "master": 75})
    await instance.update_config(config, changed)
    assert instance._bridge is bridge
    assert bridge.engine.settings.variation.angle == 0
    assert bridge.engine.settings.master == 0.75
    assert config.get_value("angle") == 0
    assert not hasattr(instance, "_runner")
    sendspin.register_bridge_player_type.assert_called_once()
    await instance.unload()
    assert bridge._worker is None
    assert not sendspin.server_api.is_external_player(bridge.client_id)


async def test_live_envelope_controls(host):
    instance, _ = host
    config = instance.config
    entries = {e.key: e for e in await instance.get_config_entries()}
    assert entries["attack_percent"].range == (0, 100)
    assert entries["release_percent"].range == (1, 200)
    assert {o.value for o in entries["release_curve"].options} == {
        "accelerating",
        "linear",
        "smooth",
        "two_stage",
        "exponential",
    }
    await instance.handle_async_init()
    bridge = instance._bridge
    engine = bridge.engine
    settings = engine.settings
    assert (settings.attack, settings.release, settings.release_curve) == (
        0.06,
        0.8,
        "accelerating",
    )
    changes = {"attack_percent": 0, "release_percent": 120, "release_curve": "smooth"}
    await instance.update_config(config, config.update(changes))
    assert instance._bridge is bridge
    assert engine.renderer.settings is settings
    assert (settings.attack, settings.release, settings.release_curve) == (0, 1.2, "smooth")
    saved = ProviderConfig.parse(
        list(entries.values()),
        {
            "domain": instance.domain,
            "instance_id": instance.instance_id,
            "type": "plugin",
            "values": {key: config.get_value(key) for key in changes},
        },
    )
    saved.validate()
    await instance.unload()
    instance.config = saved
    await instance.handle_async_init()
    restored = instance._bridge.engine.settings
    assert (restored.attack, restored.release, restored.release_curve) == (0, 1.2, "smooth")


async def test_offline_selection(host):
    instance, _ = host
    instance.mass.config.get_raw_provider_config_value.return_value = ["light.test"]
    entries = await instance.get_config_entries()
    config = ProviderConfig.parse(
        entries,
        {
            "domain": instance.domain,
            "instance_id": instance.instance_id,
            "type": "plugin",
            "values": {"lights": ["light.test"], "brightness": 0},
        },
    )
    config.validate()
    instance.config = config
    await instance.handle_async_init()
    settings = instance._bridge.engine.settings
    assert settings.lights == ("light.test",)
    assert settings.variation.brightness == 0
    await instance.update_config(config, config.update({"lights": []}))
    assert not settings.lights


async def test_picker_and_direct_state_lookup(host):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    instance, sendspin = host
    device = {
        "ieee": "00:11:22:33:44:55:66:77",
        "nwk": 5,
        "entities": [{"entity_id": "light.desk", "endpoint_id": 7}],
        "signature": {"endpoints": {"7": {"profile_id": 260, "input_clusters": [6, 8, 768]}}},
    }
    hass = SimpleNamespace(connected=True, send_command=AsyncMock(return_value=[device]))
    provider = SimpleNamespace(
        hass=hass,
        get_states=AsyncMock(
            return_value=[
                {
                    "entity_id": "light.desk",
                    "state": "off",
                    "attributes": {"friendly_name": "Desk", "supported_color_modes": ["xy"]},
                }
            ]
        ),
    )
    instance.mass.get_provider.side_effect = {"hass": provider, "sendspin": sendspin}.get
    entries = await instance.get_config_entries()
    picker = next(e for e in entries if e.key == "lights")
    assert picker.options[0].value == "light.desk"
    assert "endpoint 7" in picker.options[0].title
    instance.config = ProviderConfig.parse(
        entries, {"domain": instance.domain, "instance_id": instance.instance_id, "type": "plugin"}
    )
    await instance.handle_async_init()
    changed = instance.config.update({"lights": ["light.desk"]})
    await instance.update_config(instance.config, changed)
    engine = instance._bridge.engine
    async with engine.output() as lights:
        assert lights.routes["light.desk"] == {"endpoint": 7, "backend": "off"}
    assert hass.send_command.await_count == 2
