"""Test the companion's read-only HA adapter independent of Music Assistant startup."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

PATH = Path(__file__).resolve().parents[1] / "providers/sendspin_zigbee_visualizer/discovery.py"
SPEC = spec_from_file_location("discovery", PATH)
discovery = module_from_spec(SPEC)
SPEC.loader.exec_module(discovery)
TOKEN = "x" * 48
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
async def peer(aiohttp_client):
    mass = Mock()
    mass.get_provider.return_value = None
    client = await aiohttp_client(discovery.application(mass, TOKEN))
    return mass, client


async def test_auth_and_reconnect(peer):
    mass, client = peer
    for path in ("/health", "/snapshot"):
        assert (await client.get(path)).status == 401
        assert (await client.get(path, headers={"Authorization": "Bearer bad"})).status == 401
    mass.get_provider.assert_not_called()
    assert await (await client.get("/health", headers=AUTH)).json() == {"ha_connected": False}
    assert (await client.get("/snapshot", headers=AUTH)).status == 503
    hass = SimpleNamespace(connected=True, send_command=AsyncMock(return_value=[]))
    provider = SimpleNamespace(hass=hass, get_states=AsyncMock())
    mass.get_provider.return_value = provider
    assert await (await client.get("/health", headers=AUTH)).json() == {"ha_connected": True}
    hass.send_command.assert_not_awaited()
    assert await (await client.get("/snapshot", headers=AUTH)).json() == {
        "devices": [],
        "states": {},
    }
    provider.get_states.assert_not_awaited()
    hass.send_command.side_effect = RuntimeError("private")
    failure = await client.get("/snapshot", headers=AUTH)
    assert failure.status == 503 and "private" not in await failure.text()
    mass.get_provider.assert_called_with("hass")


async def test_filtered_snapshot(peer):
    mass, client = peer
    light = {
        "ieee": "00:17:88:01:0c:bf:17:c8",
        "nwk": 11,
        "network_key": "private",
        "entities": [
            {"entity_id": "light.lamp", "endpoint_id": 9, "extra": "private"},
            {"entity_id": "switch.private"},
        ],
        "signature": {
            "node_descriptor": {"manufacturer_code": 4107, "other": "private"},
            "endpoints": {
                9: {"input_clusters": [6, 8, 768, 64513], "profile_id": 260, "key": "private"}
            },
        },
    }
    states = [
        {
            "entity_id": "light.lamp",
            "state": "on",
            "attributes": {
                "rgb_color": [255, 1, 0],
                "brightness": 50,
                "friendly_name": "Test lamp",
                "entity_picture": "private",
            },
        },
        {"entity_id": "light.private", "state": "on"},
    ]
    hass = SimpleNamespace(
        connected=True,
        send_command=AsyncMock(
            return_value=[light, {"entities": [{"entity_id": "sensor.private"}]}]
        ),
    )
    provider = SimpleNamespace(hass=hass, get_states=AsyncMock(return_value=states))
    mass.get_provider.return_value = provider
    response = await client.get("/snapshot", headers=AUTH)
    hass.send_command.assert_awaited_once_with("zha/devices")
    provider.get_states.assert_awaited_once_with(entity_ids=["light.lamp"])
    assert "private" not in await response.text()
    data = await response.json()
    (device,) = data["devices"]
    assert device["entities"] == [{"entity_id": "light.lamp", "endpoint_id": 9}]
    assert device["signature"]["node_descriptor"] == {"manufacturer_code": 4107}
    assert device["signature"]["endpoints"]["9"]["input_clusters"] == [6, 8, 768, 64513]
    assert data["states"] == {
        "light.lamp": {
            "s": "on",
            "a": {"brightness": 50, "friendly_name": "Test lamp", "rgb_color": [255, 1, 0]},
        }
    }


async def test_periodic_monitor_recovers_without_playback(aiohttp_server):
    import asyncio
    from contextlib import suppress

    from aiohttp import web

    from sendspin_zigbee_visualizer.companion import Companion

    ready = asyncio.Event()
    states = iter([None, False, True, None, True])
    calls = []

    async def health(request):
        assert request.headers["Authorization"] == AUTH["Authorization"]
        state = next(states, True)
        calls.append(state)
        if state is None:
            raise web.HTTPServiceUnavailable()
        return web.json_response({"ha_connected": state})

    app = web.Application()
    app.router.add_get("/health", health)
    server = await aiohttp_server(app)
    client = Companion(str(server.make_url("/")), TOKEN)
    task = asyncio.create_task(client.monitor(ready, 0.02))
    try:
        for _ in range(2):
            await asyncio.wait_for(ready.wait(), timeout=2)
            assert client.available and client.ha_connected
            ready.clear()
        assert calls[:5] == [None, False, True, None, True]
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
