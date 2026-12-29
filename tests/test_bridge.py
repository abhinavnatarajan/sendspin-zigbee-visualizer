"""Drive the real in-process Sendspin bridge with synthetic impulses and a fake lamp."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

pytest.importorskip("music_assistant")
from aiosendspin.models.visualizer import BeatTiming
from aiosendspin.server import AudioFormat
from sendspin_zigbee_visualizer.lamp import Lamp


async def wait_for(check):
    async with asyncio.timeout(4):
        while not check():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("unload", [True, False])
async def test_native_playback(host, unload):
    instance, sendspin = host
    await instance.handle_async_init()
    bridge = instance._bridge
    engine = bridge.engine
    sent = []
    restored = []

    @asynccontextmanager
    async def output():
        try:
            yield SimpleNamespace(lamps={0: Lamp(level=0.4)}, send=sent.append)
        finally:
            restored.append(True)

    engine.output = output
    server = sendspin.server_api
    assert server.is_external_player(bridge.client_id)
    peer = bridge._sendspin_client
    group = peer.group
    viz = group.group_role("visualizer")
    stream = group.start_stream()
    ts = server.clock.now_us() + 400_000
    stream.prepare_audio(
        bytes(48000) + b"\xff\x7f" * 2000 + bytes(46000), AudioFormat(48000, 16, 1)
    )
    await stream.commit_audio(play_start_us=ts)
    await wait_for(lambda: engine.active)
    viz.append_beat_schedule([BeatTiming(timestamp_us=ts + 300_000, is_downbeat=True)])
    await wait_for(lambda: len(sent) > 2)
    assert engine.counts["beat"] > 0
    assert engine.counts["spectrum"] > 0
    assert len(engine.renderer.smoothed) == 17
    bridge._on_beats_clear()
    assert engine.renderer.future_beats == 0
    assert engine.renderer.last_beat is None
    if unload:
        await instance.unload()
    else:
        stream.clear()
        await wait_for(lambda: engine.first_us is None)
        group.stop_stream()
    await wait_for(lambda: restored)
    assert restored == [True]
    assert bridge._render_handle is None
