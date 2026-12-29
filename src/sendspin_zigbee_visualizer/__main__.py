"""Run a visualizer with no lamp access unless --live is explicitly selected."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import secrets
import signal
from pathlib import Path

from aiohttp import web

from .companion import Companion
from .lamps import Lights
from .runtime import Engine, probe
from .sendspin import run
from .settings import Settings, application


async def serve(args: argparse.Namespace) -> None:
    data = args.data_dir
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    token = args.token_file or data / "settings-token"
    if not args.token_file and not token.exists():
        with token.open("x") as handle:
            handle.write(secrets.token_hex(32))
    settings = Settings(data / "settings.json")
    credential = token.read_text().strip()
    companion = Companion("http://127.0.0.1:8966", credential)
    discover = Lights(companion, args.ziggurat_url, []).options
    if args.live:

        def output():
            return Lights(companion, args.ziggurat_url, list(settings.lights))

    else:
        output = probe
    engine = Engine(settings, output)

    def status():
        return engine.status() | {
            "companion_available": companion.available,
            "ha_connected": companion.ha_connected,
        }

    runner = web.AppRunner(
        application(
            settings,
            credential,
            status,
            discover,
            engine.reselect,
            pairing_code=lambda: engine.pairing_code,
        ),
        access_log=None,
    )
    await runner.setup()
    done = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, done.set)
    try:
        await web.TCPSite(runner, "127.0.0.1", args.port).start()
        logging.getLogger(__name__).info(
            "Local settings on port %d. Output: %s", args.port, "live" if args.live else "probe"
        )
        async with asyncio.TaskGroup() as group:
            monitor = group.create_task(companion.monitor(engine.changed))
            render = group.create_task(engine.run())
            transport = group.create_task(run(args.url, args.name, data, engine))
            await done.wait()
            monitor.cancel()
            transport.cancel()
            render.cancel()
    finally:
        await runner.cleanup()


def main():
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="Sendspin Zigbee Visualizer")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--url", default="ws://127.0.0.1:8927/sendspin")
    parser.add_argument("--port", type=int, default=8965)
    parser.add_argument("--token-file", type=Path, help="Existing shared settings token file")
    parser.add_argument(
        "--live", action="store_true", help="Enable lamp output (default: probe only)"
    )
    parser.add_argument("--ziggurat-url", default="ws://127.0.0.1:9999")
    args = parser.parse_args()
    asyncio.run(serve(args))


if __name__ == "__main__":
    main()
