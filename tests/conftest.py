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


@pytest.fixture
async def radio(aiohttp_server):
    """Simulate a configured Ziggurat v2 radio with two different device endpoints."""
    import struct

    from aiohttp import web

    from sendspin_zigbee_visualizer import frames

    connections = []
    writes = []
    attrs = {
        6: "0000 00 10 01",
        8: "0000 00 20 44",
        768: "0a40 00 19 0800 0800 00 30 01 0300 00 21 1234 0400 00 21 5678",
        0xFC01: "0100 00 10 00 0500 00 20 fe",
        0xFC03: "0200 86",
    }

    async def socket(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        connections.append(ws)
        await ws.send_bytes(bytes([0, 3, 0, 2, 1]))
        async for msg in ws:
            _, word, ack, nwk, _, _, cluster, src, ep, _, _, _, _, size = struct.unpack_from(
                "<BHBH8sHHBBBBbBH", msg.data
            )
            assert ep == {77: 3, 0x1234: 17}[nwk]
            header, payload = frames.parse_zcl(msg.data[-size:])
            await ws.send_bytes(struct.pack("<BHB", 0x30, word | 1, 0))
            await ws.send_bytes(struct.pack("<BHB", 0x11, word | 3, 0))
            if ack:
                await ws.send_bytes(struct.pack("<BHB", 0x12, word | 3, 0))
            if header.cluster_specific:
                writes.append((nwk, cluster, header.command, payload, ack))
                continue
            prefix = bytes.fromhex("0c 0b10") if cluster >= 0xFC00 else bytes([8])
            reply = prefix + bytes([header.tsn, 1]) + bytes.fromhex(attrs[cluster])
            await ws.send_bytes(
                struct.pack(
                    "<BHHHBHHHBBBbH",
                    0x10,
                    3,
                    nwk,
                    0,
                    0,
                    0,
                    260,
                    cluster,
                    ep,
                    src,
                    121,
                    -50,
                    len(reply),
                )
                + reply
            )
        return ws

    app = web.Application()
    app.router.add_get("/", socket)
    peer = await aiohttp_server(app)
    url = str(peer.make_url("/").with_scheme("ws"))
    return url, connections, writes
