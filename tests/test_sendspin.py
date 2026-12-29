"""Exercise actual encrypted Sendspin connections on loopback, with synthetic impulses."""

import asyncio
from contextlib import suppress
from unittest.mock import Mock

import pytest
from aiohttp import web
from aiosendspin.clock import RawMonotonicClock
from aiosendspin.models.types import PairingCodeFormat, PairMethod
from aiosendspin.models.visualizer import BeatTiming
from aiosendspin.noise import Identity, InMemoryServerPairingStore, PskCategory
from aiosendspin.noise.pairing import PairingAttempt
from aiosendspin.server import AudioFormat, SendspinServer

from sendspin_zigbee_visualizer.runtime import Engine
from sendspin_zigbee_visualizer.sendspin import run
from sendspin_zigbee_visualizer.settings import Settings, application


async def _wait_for(check):
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_loopback(tmp_path, aiohttp_server, aiohttp_client):
    class OffsetClock:
        def now_us(self):
            return RawMonotonicClock().now_us() + 15_000_000

    server = SendspinServer(
        asyncio.get_running_loop(),
        Identity.generate(),
        "test",
        pairing_store=InMemoryServerPairingStore(),
        clock=OffsetClock(),
    )
    app = web.Application()
    app.router.add_get("/sendspin", server.on_client_connect)
    listener = await aiohttp_server(app)
    url = str(listener.make_url("/sendspin").with_scheme("ws"))
    engine = Engine(Settings(tmp_path / "settings.json"))
    render = asyncio.create_task(engine.run())
    sink = Mock(wraps=engine)
    session = asyncio.create_task(run(url, "Sendspin Zigbee Visualizer", tmp_path, sink))
    code = tmp_path / "sendspin" / "pairing-code"

    token = "x" * 48
    headers = {"Authorization": f"Bearer {token}"}
    client = await aiohttp_client(
        application(engine.settings, token, engine.status, pairing_code=lambda: sink.pairing_code)
    )

    async def get_code():
        await _wait_for(code.exists)
        assert code.stat().st_mode & 0o077 == 0
        assert (await client.post("/pairing-code")).status == 401
        response = await client.post("/pairing-code", headers=headers)
        assert response.headers["Cache-Control"] == "no-store"
        digits = (await response.json())["code"]
        assert digits == code.read_text().strip() and len(digits) == 6 and digits.isdigit()
        for path in ("/settings", "/status"):
            assert digits not in await (await client.get(path, headers=headers)).text()
        return digits

    try:
        await _wait_for(lambda: server.connected_clients)
        await _wait_for(lambda: sink.connected is True)
        peer = server.connected_clients[0]
        assert peer.negotiated_role_ids == ["visualizer@v1"]
        await server.initiate_pairing(
            peer.client_id,
            PairingAttempt(
                method=PairMethod.DYNAMIC_PAIRING_CODE,
                pairing_format=PairingCodeFormat.DIGITS,
                pairing_code_provider=get_code,
            ),
        )
        await _wait_for(lambda: peer.available and "visualizer@v1" in peer.active_role_ids)
        await _wait_for(lambda: not code.exists())
        assert await (await client.post("/pairing-code", headers=headers)).json() == {"code": None}
        group = peer.group
        visualizer = group.group_role("visualizer")
        await _wait_for(lambda: visualizer.beats_wanted)
        stream = group.start_stream()
        clock = sink.clock.call_args.args[0]
        await _wait_for(lambda: abs(clock() - server.clock.now_us()) < 20_000)
        ts = server.clock.now_us() + 800_000
        peer.role("visualizer@v1").set_tracks_downbeats(tracks=True)
        visualizer.append_beat_schedule([BeatTiming(timestamp_us=ts + 300_000, is_downbeat=True)])
        stream.prepare_audio(
            bytes(48000) + b"\xff\x7f" * 1000 + bytes(46000), AudioFormat(48000, 16, 1)
        )
        await stream.commit_audio(play_start_us=ts)
        await _wait_for(lambda: sink.start.called)

        def features():
            return [args.args[0] for args in sink.frame.call_args_list]

        await _wait_for(lambda: any(f.spectrum for f in features()))
        await _wait_for(lambda: any(f.is_downbeat for f in features()))
        assert any(len(f.spectrum or []) == 17 for f in features())
        await _wait_for(lambda: any(f.peak_strength for f in features()))
        sink.start.assert_called_once()
        await _wait_for(lambda: engine.counts["rendered"] > 2)
        assert engine.counts["beat"] > 0
        stream.clear()
        await _wait_for(lambda: sink.clear.called)
        group.stop_stream()
        await _wait_for(lambda: sink.stop.called)
        session.cancel()
        with suppress(asyncio.CancelledError):
            await session
        assert sink.connected is False
        await _wait_for(lambda: not server.connected_clients)
        session = asyncio.create_task(run(url, "Sendspin Zigbee Visualizer", tmp_path, sink))
        await _wait_for(lambda: server.connected_clients)
        restored = server.connected_clients[0]
        assert restored.client_id == peer.client_id
        assert restored.connection_security.psk_category == PskCategory.LONG_TERM
        previous = restored.connection
        await previous.disconnect(retry_connection=False)
        await _wait_for(lambda: sink.connected is False)
        await _wait_for(lambda: any(c.connection is not previous for c in server.connected_clients))
        await _wait_for(lambda: sink.connected is True)
        assert server.connected_clients[0].connection_security.psk_category == PskCategory.LONG_TERM
    finally:
        session.cancel()
        with suppress(asyncio.CancelledError):
            await session
        render.cancel()
        with suppress(asyncio.CancelledError):
            await render
        await server.close()
