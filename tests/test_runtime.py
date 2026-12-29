"""Exercise renderer timing, restoration, and live configuration together."""

import asyncio
from contextlib import asynccontextmanager, suppress
from itertools import pairwise

import pytest
from aiosendspin.models.visualizer import VisualizerFrame

from sendspin_zigbee_visualizer.lamp import Lamp
from sendspin_zigbee_visualizer.renderer import Envelope, Renderer
from sendspin_zigbee_visualizer.runtime import Engine
from sendspin_zigbee_visualizer.settings import Settings


def test_invalid_settings():
    settings = Settings()
    for payload in (
        {"angle": True},
        {"unknown": 1},
        {"master": 101},
        [],
        {"chroma": 0, "angle": -1},
        {"lights": ["light.a"] * 2},
        {"lights": [1]},
        {"lights": "light.a"},
    ):
        with pytest.raises((TypeError, ValueError)):
            settings.apply(payload)
    assert settings.variation.angle == 15


def test_smooth_and_beats():
    settings = Settings()
    lamps = {0: Lamp(level=0.3), 1: Lamp(level=0.7)}
    outputs = []
    for beats in [True, False]:
        renderer = Renderer(settings)
        if beats:
            for n in range(5):
                renderer.queue(VisualizerFrame(n * 500_000, is_downbeat=n == 0))
        renderer.queue(VisualizerFrame(0, spectrum=[0] * 17))
        renderer.queue(VisualizerFrame(90_000, peak_strength=255))
        renderer.queue(VisualizerFrame(100_000, spectrum=[65535] * 17))
        frames = [
            [c.red / 65535 for c in renderer.render(t, lamps)]
            for t in [0, 80_000, 90_000, 100_000, 120_000]
        ]
        assert frames[0] == pytest.approx([0.2, 0.6], abs=2e-5)
        assert frames[1] == frames[2] == frames[0]
        assert frames[3][0] == pytest.approx(0.2 + 0.15 * 5 / 9, abs=2e-5)
        assert frames[4] == pytest.approx([0.4, 0.8], abs=2e-5)
        outputs.append(frames)
    assert outputs[0] == outputs[1]


@pytest.mark.parametrize("period", [333_334, 500_000, 750_000, 1_000_000])
def test_tempo_envelope(period):
    """A single onset should return to the floor just before the next beat."""
    renderer = Renderer(Settings())
    lamps = {0: Lamp(level=0.5)}
    renderer.queue(VisualizerFrame(period, is_downbeat=False))
    renderer.queue(VisualizerFrame(0, is_downbeat=True))
    renderer.queue(VisualizerFrame(0, spectrum=[0] * 17, peak_strength=255))

    def brightness(t):
        return renderer.render(t, lamps)[0].red / 65535

    attack = round(period * 0.06)
    release = round(period * 0.80)
    floor = brightness(0)
    rising = brightness(attack // 2)
    crest = brightness(attack)
    assert floor == pytest.approx(0.4, abs=2e-5)
    assert crest == pytest.approx(0.55, abs=2e-5)
    assert (rising - floor) / (crest - floor) == pytest.approx(0.75, abs=0.001)
    tail = [brightness(attack + i * release // 4) for i in range(5)]
    assert tail[0] == crest
    assert tail[-1] == floor
    assert (tail[2] - floor) / (crest - floor) == pytest.approx(0.731, abs=0.001)
    drops = [a - b for a, b in pairwise(tail)]
    assert 0 < drops[0] < drops[1] < drops[2] < drops[3]
    assert brightness(period) == floor  # A scheduled beat alone never triggers brightness.


def test_local_tempo_and_schedule_reset():
    renderer = Renderer(Settings())
    for t in (1_150_000, 0, 750_000):
        renderer.queue(VisualizerFrame(t, is_downbeat=False))
    renderer.render(0, {})
    assert renderer.beat_interval(0) == 750_000
    renderer.render(750_000, {})
    assert renderer.beat_interval(750_000) == 400_000
    renderer.render(1_150_000, {})
    assert renderer.beat_interval(1_150_000) == 400_000
    assert renderer.beat_interval(1_550_000) == 500_000
    renderer.queue(VisualizerFrame(1_800_000, is_downbeat=False))
    renderer.queue(VisualizerFrame(1_800_000, peak_strength=255))
    renderer.clear_beats()
    renderer.render(1_800_000, {0: Lamp()})
    assert renderer.onsets == 1
    assert renderer.beat_interval(1_800_000) == 500_000


@pytest.mark.parametrize("interval", [1, 200_000, 5_000_000])
def test_invalid_beat_spacing_uses_default(interval):
    renderer = Renderer(Settings())
    for t in (0, interval):
        renderer.queue(VisualizerFrame(t, is_downbeat=False))
    renderer.render(0, {})
    assert renderer.beat_interval(0) == 500_000


def test_retrigger_and_tempo_change_are_continuous():
    env = Envelope()
    env.trigger(0, 1.5, 500_000)
    assert env.level(0) == 0
    before = env.level(130_000)
    env.trigger(130_000, 0.5, 750_000)
    assert env.level(130_000) == before
    assert env.release_us == 400_000
    env.trigger(130_000, 2, 750_000)
    assert env.level(130_000) == before
    assert env.level(175_000) == 2
    assert env.level(775_000) == 0


def test_spectrum_release_is_per_lamp():
    renderer = Renderer(Settings())
    lamps = {0: Lamp(), 1: Lamp()}
    renderer.queue(VisualizerFrame(0, spectrum=[65535] * 5 + [0] * 12))
    renderer.render(0, lamps)
    first, second = renderer.render(30_000, lamps)
    assert first.red > second.red
    renderer.queue(VisualizerFrame(50_000, spectrum=[0] * 17))
    renderer.render(50_000, lamps)
    tail, other = renderer.render(230_000, lamps)
    assert first.red > tail.red > other.red == second.red


def test_single_impulse_does_not_retrigger_on_the_spectrum_tail():
    renderer = Renderer(Settings())
    lamps = {0: Lamp(level=0.5)}
    renderer.queue(VisualizerFrame(0, peak_strength=255))
    for ts in range(0, 550_000, 50_000):
        renderer.queue(VisualizerFrame(ts, spectrum=[65535 if ts == 0 else 0] * 17))
    levels = [renderer.render(round(n * 1_000_000 / 30), lamps)[0].red for n in range(16)]
    assert levels[1] > levels[0]
    assert all(a >= b for a, b in pairwise(levels[1:]))
    assert levels[-1] == levels[0]


def test_colour_schedule_and_seek():
    settings = Settings()
    lamps = {0: Lamp.capture((255, 150, 95), 128)}
    renderer = Renderer(settings)
    for n in range(5):
        renderer.queue(VisualizerFrame(n * 500_000, is_downbeat=n == 0))
    renderer.queue(VisualizerFrame(600_000, peak_strength=255))
    before = renderer.render(499_999, lamps)[0]
    after = renderer.render(500_000, lamps)[0]
    assert before.red == after.red
    assert before.green != after.green
    renderer.clear_from(600_000)
    assert renderer.future_beats == 0
    assert renderer.render(600_000, lamps)[0].red == after.red


async def test_session_lifecycle():
    events = []

    class Light:
        def __init__(self):
            self.lamps = {0: Lamp(level=0.3)}

        def send(self, colors):
            events.append(colors[0].red)

    @asynccontextmanager
    async def output():
        events.append("start")
        try:
            yield Light()
        finally:
            events.append("restore")

    async def wait_for(predicate):
        async with asyncio.timeout(2):
            while not predicate():
                engine.tick.set()
                await asyncio.sleep(0.01)

    settings = Settings()
    engine = Engine(settings, output)
    engine.clock(lambda: 100_000)
    worker = asyncio.create_task(engine.run())
    try:
        engine.start()
        engine.frame(VisualizerFrame(140_000, spectrum=[0] * 17))
        await wait_for(lambda: engine.streaming)
        assert events == ["start"]
        settings.apply({"latency_ms": 50})
        await wait_for(lambda: len(events) > 1)
        assert events[1] / 65535 == pytest.approx(0.20, abs=2e-5)
        settings.apply({"master": 0})
        await wait_for(lambda: events[-1] == 0)
        engine.stop()
        await wait_for(lambda: events[-1] == "restore")
        assert events.count("start") == 1
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker


async def test_live_selection_changes():
    from types import SimpleNamespace

    settings = Settings()
    events = []

    @asynccontextmanager
    async def output():
        selection = settings.lights
        if selection:
            events.append(("start", selection))
        try:
            yield SimpleNamespace(
                lamps={i: Lamp(level=0.5) for i in range(len(selection))}, send=lambda _: None
            )
        finally:
            if selection:
                events.append(("restore", selection))

    async def until(count):
        async with asyncio.timeout(2):
            while len(events) < count:
                await asyncio.sleep(0.01)

    engine = Engine(settings, output)

    def select(ids):
        settings.apply({"lights": ids})
        engine.reselect()

    engine.clock(lambda: 100_000)
    worker = asyncio.create_task(engine.run())
    try:
        engine.start()
        engine.frame(VisualizerFrame(100_000, spectrum=[0] * 17))
        assert settings.lights == () and not engine.streaming
        select(["light.a"])
        await until(1)
        select(["light.b"])
        await until(3)
        select([])
        await until(4)
        assert events == [
            ("start", ("light.a",)),
            ("restore", ("light.a",)),
            ("start", ("light.b",)),
            ("restore", ("light.b",)),
        ]
        assert engine.active and not engine.streaming
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker
