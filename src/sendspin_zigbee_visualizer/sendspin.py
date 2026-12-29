"""Sendspin visualizer transport. No audio player or audio sink is registered."""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from aiohttp import ClientError, ClientSession
from aiosendspin.client import PairingSupport, SendspinClient
from aiosendspin.models.core import StreamClearMessage, StreamStartMessage
from aiosendspin.models.types import Roles
from aiosendspin.models.visualizer import (
    ClientHelloVisualizerSupport,
    VisualizerFrame,
    VisualizerSpectrum,
    VisualizerStatePayload,
)
from aiosendspin.noise import FileClientPairingStore, HandshakeAbortedError, Identity, PairingError

_LOG = logging.getLogger(__name__)


class Sink(Protocol):
    """The renderer queues timestamped features and samples them on the server clock."""

    connected: bool
    pairing_code: str | None

    def clock(self, now_us: Callable[[], int]) -> None: ...
    def start(self) -> None: ...
    def clear(self) -> None: ...
    def frame(self, frame: VisualizerFrame) -> None: ...
    def stop(self) -> None: ...


def _private_file(path: Path, value: bytes) -> None:
    """Publish a complete, owner-only file even if the host has a permissive umask."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(value)
    os.replace(stream.name, path)


def _identity(directory: Path) -> Identity:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / "identity"
    if path.exists():
        return Identity.from_private_bytes(path.read_bytes())
    identity = Identity.generate()
    _private_file(path, identity.private_bytes)
    return identity


async def run(url: str, name: str, data_dir: Path, sink: Sink) -> None:
    """Connect to the configured Music Assistant endpoint until cancelled."""
    sink.connected = False
    sink.pairing_code = None
    directory = data_dir / "sendspin"
    identity = await asyncio.to_thread(_identity, directory)
    store = await FileClientPairingStore.open(directory / "pairings.json")
    code_file = directory / "pairing-code"
    code_file.unlink(missing_ok=True)

    async def display(pairing_code: str | None, *, grouped: str | None) -> None:
        sink.pairing_code = pairing_code
        if pairing_code is None:
            code_file.unlink(missing_ok=True)
        else:
            _private_file(code_file, (pairing_code + "\n").encode("ascii"))
            _LOG.info("Temporary code available through the companion pairing action")

    async with ClientSession() as session:
        client = SendspinClient(
            identity=identity,
            client_name=name,
            roles=[Roles.VISUALIZER],
            session=session,
            pairing_store=store,
            pairing_support=PairingSupport(
                pairing_code_display=display,
                offer_static_pairing_code=False,
                pair_pending_message="Create sendspin/open-pairing in the service data directory",
            ),
            visualizer_support=ClientHelloVisualizerSupport(buffer_capacity=8192),
            visualizer_state=VisualizerStatePayload(
                rate_max=20,
                types=["beat", "peak", "spectrum"],
                spectrum=VisualizerSpectrum(n_disp_bins=17, scale="mel", f_min=20, f_max=20000),
            ),
        )
        disconnected = asyncio.Event()
        active = False

        def start(message: StreamStartMessage) -> None:
            nonlocal active
            # Beat availability changes can reissue stream/start mid-song.
            if message.payload.visualizer is not None and not active:
                active = True
                sink.start()

        def end(roles: list[str] | None = None) -> None:
            nonlocal active
            if active and (roles is None or "visualizer" in roles):
                active = False
                sink.stop()

        def clear(message: StreamClearMessage) -> None:
            roles = message.payload.roles
            if active and (roles is None or "visualizer" in roles):
                timestamp = message.payload.from_timestamp
                partial_clear = getattr(sink, "clear_from", None)
                if timestamp is not None and partial_clear is not None:
                    partial_clear(timestamp)
                else:
                    sink.clear()

        def frames(batch: list[VisualizerFrame]) -> None:
            if active:
                for frame in batch:
                    sink.frame(frame)

        client.add_stream_start_listener(start)
        client.add_stream_end_listener(end)
        client.add_stream_clear_listener(clear)
        client.add_visualizer_listener(frames)
        client.add_disconnect_listener(disconnected.set)
        sink.clock(lambda: client.compute_server_time(client.now_us()))

        delay = 1
        while True:
            disconnected.clear()
            try:
                async with asyncio.timeout(30):
                    await client.connect(url)
                sink.connected = True
                _LOG.info("Connected to Sendspin as %s (%s)", name, identity.peer_id)
                connected_at = asyncio.get_running_loop().time()
                while not disconnected.is_set():
                    # Operator gesture to unblock the SDK after too many pairing attempts.
                    window = directory / "open-pairing"
                    if window.exists():
                        window.unlink()
                        client.open_pairing_window()
                    try:
                        await asyncio.wait_for(disconnected.wait(), timeout=1)
                    except TimeoutError:
                        pass
                if asyncio.get_running_loop().time() - connected_at > 30:
                    delay = 1
            except (ClientError, OSError, RuntimeError, HandshakeAbortedError, PairingError) as exc:
                _LOG.warning("Sendspin connection failed (%s)", type(exc).__name__)
            finally:
                sink.connected = False
                sink.pairing_code = None
                end()
                code_file.unlink(missing_ok=True)
                await client.disconnect()
            _LOG.info("Reconnecting to Sendspin in %s s", delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)
