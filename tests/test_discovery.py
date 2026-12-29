"""Exercise the direct Home Assistant adapter."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from sendspin_zigbee_visualizer.discovery import Discovery


async def test_reconnect():
    mass = Mock()
    adapter = Discovery(mass)
    mass.get_provider.return_value = None
    with pytest.raises(ConnectionError):
        await adapter.snapshot()
    mass.get_provider.return_value = SimpleNamespace(
        hass=SimpleNamespace(connected=True, send_command=AsyncMock(return_value=[]))
    )
    assert await adapter.snapshot() == ([], {})


async def test_filtered_snapshot():
    mass = Mock()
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
    devices, filtered = await Discovery(mass).snapshot()
    assert "private" not in str((devices, filtered))
    hass.send_command.assert_awaited_once_with("zha/devices")
    provider.get_states.assert_awaited_once_with(entity_ids=["light.lamp"])
    (device,) = devices
    assert device["entities"] == [{"entity_id": "light.lamp", "endpoint_id": 9}]
    assert device["signature"]["node_descriptor"] == {"manufacturer_code": 4107}
    assert device["signature"]["endpoints"]["9"]["input_clusters"] == [6, 8, 768, 64513]
    assert filtered == {
        "light.lamp": {
            "s": "on",
            "a": {"brightness": 50, "friendly_name": "Test lamp", "rgb_color": [255, 1, 0]},
        }
    }
