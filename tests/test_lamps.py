"""Exercise HA discovery over loopback, simulating only the Zigbee hardware."""

import asyncio
import struct
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import web

from sendspin_zigbee_visualizer import frames, lamps
from sendspin_zigbee_visualizer.companion import Companion
from sendspin_zigbee_visualizer.lamp import Lamp
from sendspin_zigbee_visualizer.lamps import Lights
from sendspin_zigbee_visualizer.models import LightColor, Target

IEEE = "00:17:88:01:0c:bf:17:c8"
ENTITIES = ["light.first", "light.second"]
ZIGGURAT = "ws://127.0.0.1:9999"


def device(entity, ieee, nwk):
    return {
        "signature": {
            "node_descriptor": {"manufacturer_code": "0x100b" if nwk != 77 else 123},
            "endpoints": {
                ("17" if nwk != 77 else "3"): {"input_clusters": [6, 8, "0x0300", "0xFC01"]}
            },
        },
        "ieee": ieee,
        "nwk": nwk,
        "entities": [{"entity_id": entity}],
    }


@pytest.fixture
def states():
    return {
        "light.second": {"s": "on", "a": {"rgb_color": [255, 105, 95], "brightness": 75}},
        "light.first": {"s": "off", "a": {"brightness": 120}},
    }


@pytest.fixture
async def ha(aiohttp_server, states):
    async def snapshot(request):
        if request.headers.get("Authorization") != "Bearer test-token":
            raise web.HTTPUnauthorized()
        data = [
            device("light.second", IEEE.upper(), "0x1234"),
            device("light.first", IEEE[:-1] + "9", 77),
        ]
        return web.json_response({"devices": data, "states": states})

    app = web.Application()
    app.router.add_get("/snapshot", snapshot)
    server = await aiohttp_server(app)
    return Companion(str(server.make_url("/")), "test-token")


@pytest.fixture
def sessions(monkeypatch):
    session = MagicMock(is_streaming=True, start=AsyncMock(), aclose=AsyncMock())
    factory = MagicMock(return_value=session)
    transport = MagicMock(connect=AsyncMock(), close=AsyncMock())
    monkeypatch.setattr(lamps, "Transport", MagicMock(return_value=transport))
    monkeypatch.setattr(lamps, "Entertainment", factory)
    return factory


async def test_snapshot_mapping_and_restore_on_loss(ha, sessions):
    lights = Lights(ha, ZIGGURAT, ENTITIES)
    session = sessions.return_value
    with pytest.raises(ConnectionError, match="lost"):
        async with lights as stream:
            assert stream.lamps == {0: Lamp(level=0), 1: Lamp.capture((255, 105, 95), 75)}
            sessions.assert_called_once_with(
                lamps.Transport.return_value, [Target(1, IEEE, 0x1234, 17, "light.second")]
            )
            session.start.assert_awaited_once()
            stream.send([LightColor(0, 1, 2, 3), LightColor(1, 4, 5, 6)])
            session.send.assert_called_once_with([LightColor(1, 4, 5, 6)])
            session.is_streaming = False
            stream.send([])
    session.aclose.assert_awaited_once()
    with pytest.raises(RuntimeError, match="No active"):
        lights.send([])


async def test_all_off_no_stream(ha, states, sessions):
    states["light.second"]["s"] = "off"
    async with Lights(ha, ZIGGURAT, ENTITIES) as stream:
        assert all(l.level == 0 for l in stream.lamps.values())
        stream.send([LightColor(0, 1, 2, 3)])
    sessions.assert_not_called()


async def test_auth_and_unavailable_are_fail_closed(ha, states, sessions):
    with pytest.raises(RuntimeError, match="rejected"):
        async with Lights(Companion(str(ha.url), "incorrect"), ZIGGURAT, ENTITIES):
            pytest.fail()
    states["light.first"]["s"] = "unavailable"
    with pytest.raises(RuntimeError, match="unavailable"):
        async with Lights(ha, ZIGGURAT, ENTITIES):
            pytest.fail()
    sessions.assert_not_called()


async def test_busy_lamp_and_claim_release(ha, sessions):
    lights = Lights(ha, ZIGGURAT, ENTITIES)
    session = sessions.return_value
    session.start.side_effect = RuntimeError("busy")
    with pytest.raises(RuntimeError, match="busy"):
        async with lights:
            pytest.fail()
    session.aclose.assert_awaited_once()
    session.start.side_effect = None
    async with lights:
        with pytest.raises(RuntimeError, match="already in use"):
            async with Lights(ha, ZIGGURAT, ENTITIES):
                pytest.fail()
    assert sessions.call_count == 2
    assert session.aclose.await_count == 2


async def test_restore_on_cancel(ha, sessions):
    ready = asyncio.Event()

    async def run():
        async with Lights(ha, ZIGGURAT, ENTITIES):
            ready.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(run())
    await asyncio.wait_for(ready.wait(), timeout=3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    sessions.return_value.aclose.assert_awaited_once()


def test_discovery():
    d = device("light.second", IEEE, 32)
    sig = d["signature"]
    sig["endpoints"] = {
        1: {"input_clusters": [6, 8, 768, 64513]},
        242: {"input_clusters": [6, 8, 768]},
    }
    assert lamps.resolve(d, "light.second", 1) == (
        Target(1, IEEE, 32, 1, "light.second"),
        "entertainment",
    )
    d["manufacturer"] = "Signify Netherlands B.V."
    sig["node_descriptor"]["manufacturer_code"] = 123
    assert lamps.resolve(d, "light.second", 1)[1] == "standard"
    del sig["node_descriptor"]
    assert lamps.resolve(d, "light.second", 1)[1] == "entertainment"
    sig["endpoints"][4] = {"input_clusters": [6, 8, 768]}
    with pytest.raises(ValueError, match="ambiguous"):
        lamps.resolve(d, "light.second", 1)
    d["entities"][0]["endpoint_id"] = "4"
    assert lamps.resolve(d, "light.second", 1)[0].endpoint == 4
    sig["endpoints"][4] = {"input_clusters": [6, 8], "output_clusters": [768]}
    with pytest.raises(ValueError, match="Color Control"):
        lamps.resolve(d, "light.second", 1)


async def test_mixed_failure_unwinds_both(ha, states, sessions, monkeypatch):
    states["light.first"]["s"] = "on"
    standard = MagicMock(start=AsyncMock(), aclose=AsyncMock())
    monkeypatch.setattr(lamps, "Standard", MagicMock(return_value=standard))
    sessions.return_value.start.side_effect = RuntimeError("busy")
    with pytest.raises(RuntimeError, match="busy"):
        async with Lights(ha, ZIGGURAT, ENTITIES):
            pytest.fail()
    standard.aclose.assert_awaited_once()
    sessions.return_value.aclose.assert_awaited_once()
    lamps.Transport.return_value.close.assert_awaited_once()
    assert not Lights._claimed


async def test_mixed_group_over_one_socket(ha, states, aiohttp_server):
    """Exercise both real backends from ZHA discovery to acknowledged restoration."""
    states["light.first"]["s"] = "on"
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
    async with asyncio.timeout(5):
        async with Lights(ha, url, ENTITIES) as lights:
            assert lights.routes == {
                "light.first": {"endpoint": 3, "backend": "standard"},
                "light.second": {"endpoint": 17, "backend": "entertainment"},
            }
            lights.send([LightColor(0, 65535, 0, 0), LightColor(1, 0, 65535, 0)])
            while len([w for w in writes if not w[-1]]) < 3:
                await asyncio.sleep(0.01)
    assert len(connections) == 1
    assert {(n, c, k) for n, c, k, _, ack in writes if not ack} == {
        (77, 8, 0),
        (77, 768, 7),
        (0x1234, 0xFC01, 1),
    }
    for nwk in (77, 0x1234):
        assert (nwk, 768, 7, bytes.fromhex("1234 5678 0400"), 2) in writes
        assert any(n == nwk and c == 8 and a and p[0] == 0x44 for n, c, _, p, a in writes)


async def test_options_from_zha(ha, states):
    lights = Lights(ha, ZIGGURAT, [])
    states["light.first"]["a"]["friendly_name"] = "Reading lamp"
    options = await lights.options()
    assert options["light.first"][0] == "Reading lamp (standard, endpoint 3)"
    assert options["light.second"][0] == "light.second (entertainment, endpoint 17)"
    states["light.first"]["a"]["supported_color_modes"] = ["color_temp"]
    assert list(await lights.options()) == ["light.second"]
