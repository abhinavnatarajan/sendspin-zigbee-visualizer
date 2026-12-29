"""A native Sendspin server and a minimal Music Assistant host."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture
async def host():
    from aiosendspin.noise import Identity, InMemoryServerPairingStore
    from aiosendspin.server import SendspinServer
    from music_assistant_models.config_entries import ProviderConfig
    from music_assistant_models.provider import ProviderManifest
    from sendspin_zigbee_visualizer import setup

    server = SendspinServer(
        asyncio.get_running_loop(),
        Identity.generate(),
        "test",
        pairing_store=InMemoryServerPairingStore(),
    )
    sendspin = SimpleNamespace(server_api=server, register_bridge_player_type=Mock())
    mass = SimpleNamespace(
        loop=asyncio.get_running_loop(),
        cache=None,
        config=Mock(),
        get_provider=Mock(side_effect=lambda domain: sendspin if domain == "sendspin" else None),
    )
    mass.config.get.return_value = {}
    mass.config.get_raw_provider_config_value.return_value = []
    path = (
        Path(__file__).resolve().parents[1] / "providers/sendspin_zigbee_visualizer/manifest.json"
    )
    manifest = ProviderManifest.from_dict(json.loads(path.read_text()))
    raw = {"domain": manifest.domain, "instance_id": manifest.domain, "type": "plugin"}
    instance = await setup(mass, manifest, ProviderConfig.parse([], raw))
    instance.config = ProviderConfig.parse(await instance.get_config_entries(), raw)
    instance.config.validate()
    try:
        yield instance, sendspin
    finally:
        await instance.unload()
        await server.close()
