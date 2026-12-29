"""Exercise the shared Ziggurat connection against a binary v2 WebSocket peer."""

import asyncio
import struct

import pytest
from aiohttp import web

from sendspin_zigbee_visualizer.transport import Reply, Transport, ZigguratError


def packet(command, word, data):
    return struct.pack("<BH", command, word) + data


def received(endpoint, data):
    body = struct.pack("<HHBHHHBBBbH", 123, 0, 0, 0, 0x0104, 6, endpoint, 1, 178, -71, len(data))
    return packet(0x10, 3, body + data)


@pytest.fixture
async def peer(aiohttp_server):
    connections = asyncio.Queue()
    outbound = asyncio.Queue()

    async def serve(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_bytes(packet(0, 3, bytes([2, 1])))
        connections.put_nowait(ws)
        async for frame in ws:
            outbound.put_nowait(frame.data)
        return ws

    app = web.Application()
    app.router.add_get("/", serve)
    server = await aiohttp_server(app)
    client = Transport(str(server.make_url("/").with_scheme("ws")))
    client.watch(123, "00:11:22:33:44:55:66:77")
    async with asyncio.timeout(5):
        await client.connect()
        ws = await connections.get()
    try:
        yield client, ws, outbound
    finally:
        await client.close()


async def test_endpoint_routing_and_early_replies(peer):
    client, ws, outbound = peer
    # Same source, cluster and sequence number on two different endpoints.
    request = bytes([0, client.next_tsn(), 0, 0, 0])
    async with asyncio.timeout(3):
        tasks = [asyncio.create_task(client.request(123, ep, 6, request, 1)) for ep in (2, 17)]
        frames = [await outbound.get(), await outbound.get()]
        for frame in reversed(frames):
            command, word = struct.unpack_from("<BH", frame)
            assert command == 0x30 and word & 3 == 0
            ep = frame[19]
            assert ep in (2, 17)
            assert (
                frame[3:]
                == struct.pack(
                    "<BH8sHHBBBBbBH", 0, 123, bytes(8), 0x0104, 6, 1, ep, 0, 30, -2, 0, len(request)
                )
                + request
            )
            # Ignore an unrelated manufacturer response with otherwise matching identifiers.
            await ws.send_bytes(received(ep, bytes([12, 1, 2, 0, 1, 255])))
            await ws.send_bytes(received(ep, bytes([8, 0, 1, ep])))
            await ws.send_bytes(packet(0x11, word | 3, bytes([0])))
            await ws.send_bytes(packet(0x30, word | 1, bytes([0])))
        assert await asyncio.gather(*tasks) == [Reply(bytes([ep]), -71) for ep in (2, 17)]


async def test_end_to_end_ack(peer):
    client, ws, outbound = peer
    async with asyncio.timeout(3):
        for status in (1, 0):
            task = asyncio.create_task(client.deliver(123, 3, 6, b"data", aps_ack=True))
            frame = await outbound.get()
            assert frame[3] == 2
            word = int.from_bytes(frame[1:3], "little")
            await ws.send_bytes(packet(0x30, word | 1, bytes([0])))
            await ws.send_bytes(packet(0x11, word | 3, bytes([0])))
            await ws.send_bytes(packet(0x12, word | 3, bytes([status])))
            assert await task == (status == 0)


async def test_address_change_fails_pending_sends(peer):
    client, ws, outbound = peer
    async with asyncio.timeout(3):
        task = asyncio.create_task(client.deliver(123, 3, 6, b"data", aps_ack=False))
        await outbound.get()
        joined = struct.pack("<H8sHB", 124, bytes.fromhex("7766554433221100"), 1, 0)
        await ws.send_bytes(packet(0x20, 3, joined))
        with pytest.raises(ZigguratError):
            await task
        assert not client.connected
        with pytest.raises(ZigguratError, match="Rediscover"):
            await client.connect()


@pytest.mark.parametrize(("nwk", "ep"), [(123, 0), (123, 255), (0xFFFC, 2)])
async def test_reject_broadcast_and_management(peer, nwk, ep):
    client, _, outbound = peer
    with pytest.raises(ValueError):
        await client.deliver(nwk, ep, 6, b"data", aps_ack=False)
    assert outbound.empty()


async def test_manufacturer_default_response_error(peer):
    client, ws, outbound = peer
    async with asyncio.timeout(3):
        task = asyncio.create_task(client.request(123, 5, 6, bytes([4, 1, 2, 42, 0]), 1))
        frame = await outbound.get()
        word = int.from_bytes(frame[1:3], "little")
        await ws.send_bytes(packet(0x30, word | 1, bytes([0])))
        await ws.send_bytes(packet(0x11, word | 3, bytes([0])))
        await ws.send_bytes(received(5, bytes([12, 1, 2, 42, 0x0B, 0, 0x86])))
        assert await task == Reply(bytes([0, 0x86]), -71, 0x86)
