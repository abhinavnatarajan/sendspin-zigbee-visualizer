"""Receive native Sendspin light callbacks without a socket or a pairing identity."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import TYPE_CHECKING

from aiosendspin.models.visualizer import (
    VisualizerFrame,
    VisualizerSpectrum,
    VisualizerStatePayload,
)
from music_assistant.providers.sendspin_lights.base import SendspinLightBridge

from .runtime import Engine

if TYPE_CHECKING:
    from aiosendspin.models.visualizer import BeatTiming
    from aiosendspin.server.roles.visualizer.features import ExtractedFrame
    from music_assistant.providers.sendspin.provider import SendspinProvider

    from .provider import LightingProvider


class ZigbeeBridge(SendspinLightBridge):
    def __init__(self, provider: LightingProvider, sendspin: SendspinProvider, engine: Engine):
        super().__init__(
            provider,
            sendspin,
            client_id=f"zigbee-{provider.instance_id}",
            name=provider.name,
            manufacturer="Sendspin Zigbee Visualizer",
            product_name="ZHA light group",
            visualizer_request=VisualizerStatePayload(
                rate_max=20,
                types=["beat", "peak", "spectrum"],
                spectrum=VisualizerSpectrum(n_disp_bins=17, scale="mel", f_min=20, f_max=20000),
            ),
            buffer_capacity=8192,
            render_rate_hz=30,
        )
        self.engine = engine
        self.engine.clock(self.sendspin_server.clock.now_us)
        self._worker: asyncio.Task | None = None

    async def start(self) -> None:
        try:
            self.register_client()
            self._worker = asyncio.create_task(self.engine.run(), name=self.client_id)
        except BaseException:
            await self.stop()
            raise

    async def stop(self) -> None:
        self._on_stream_end()
        try:
            await self.unregister_client()
        finally:
            if self._worker is not None:
                self._worker.cancel()
                with suppress(asyncio.CancelledError):
                    await self._worker
                self._worker = None

    def _on_stream_start(self) -> None:
        self.engine.start()
        self._is_streaming = True
        self._start_render_loop()

    def _on_stream_end(self) -> None:
        self._is_streaming = False
        self._cancel_render_loop()
        self.engine.stop()

    def _on_stream_clear(self) -> None:
        self.engine.clear()

    def _on_frame(self, frame: ExtractedFrame) -> None:
        self.engine.frame(
            VisualizerFrame(
                frame.timestamp_us,
                peak_strength=frame.peak,
                spectrum=frame.spectrum.tolist() if frame.spectrum is not None else None,
            )
        )

    def _on_beats(self, beats: list[BeatTiming]) -> None:
        for beat in beats:
            self.engine.frame(VisualizerFrame(beat.timestamp_us, is_downbeat=beat.is_downbeat))

    def _on_beats_clear(self) -> None:
        self.engine.renderer.clear_beats()

    def _render(self) -> None:
        # Coalesce ticks while Zigbee is busy. Never await the radio in a playback callback.
        self.engine.tick.set()
