"""Native provider configuration, light discovery and playback lifecycle."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from music_assistant.models.plugin import PluginProvider
from music_assistant_models.config_entries import ConfigEntry, ConfigValueOption
from music_assistant_models.enums import ConfigEntryType
from music_assistant_models.errors import SetupFailedError
from yarl import URL

from .bridge import ZigbeeBridge
from .discovery import Discovery
from .lamps import Lights
from .runtime import Engine
from .settings import DEFAULT_CURVE, FIELDS, RELEASE_CURVES, Settings

if TYPE_CHECKING:
    from music_assistant_models.config_entries import ProviderConfig

_DEFAULT = "ws://127.0.0.1:9999"
_URL = "ziggurat_url"
_CONTROLS = {"lights", "release_curve", *(f.key for f in FIELDS)}


def _endpoint(value: str) -> str:
    try:
        url = URL(value)
        if url.scheme in ("ws", "wss") and url.host and url.user is None and not url.fragment:
            return str(url)
    except ValueError, TypeError:
        pass
    raise SetupFailedError("Enter a Ziggurat WebSocket address such as ws://127.0.0.1:9999")


class LightingProvider(PluginProvider):
    _bridge: ZigbeeBridge | None = None

    async def get_config_entries(self) -> tuple[ConfigEntry, ...]:
        selected = (
            self.mass.config.get_raw_provider_config_value(self.instance_id, "lights", []) or []
        )
        entries = [
            ConfigEntry(
                key=_URL,
                label="Ziggurat WebSocket URL",
                type=ConfigEntryType.STRING,
                default_value=_DEFAULT,
                category="settings",
                description=(
                    "Enter the Ziggurat v2 WebSocket URL. Use an address the Music Assistant server can reach."
                ),
            )
        ]
        try:
            async with asyncio.timeout(3):
                options = await Lights(Discovery(self.mass), _DEFAULT, []).options()
        except Exception as exc:  # noqa: BLE001 - HA may be unavailable during startup
            self.logger.debug("ZHA discovery unavailable (%s)", type(exc).__name__)
            options = {}
        if not options:
            entries.append(
                ConfigEntry(
                    key="light_notice",
                    type=ConfigEntryType.LABEL,
                    label=(
                        "Music Assistant found no ZHA colour lights. Check Home Assistant and reopen "
                        "the light picker."
                    ),
                    required=False,
                    category="settings",
                )
            )
        # Retain offline selections during startup and after Home Assistant reconnects.
        labels = {key: label for key, (label, _) in options.items()}
        for key in selected:
            labels.setdefault(key, f"{key} (unavailable)")
        if labels:
            entries.append(
                ConfigEntry(
                    key="lights",
                    label="Lights",
                    type=ConfigEntryType.STRING,
                    multi_value=True,
                    required=False,
                    default_value=[],
                    immediate_apply=True,
                    category="settings",
                    options=[ConfigValueOption(value=k, title=v) for k, v in labels.items()],
                    description=(
                        "Choose one entity per lamp. Turn lamps on before playback. Clear all to stop the effect."
                    ),
                )
            )
        for field in FIELDS:
            entries.append(
                ConfigEntry(
                    key=field.key,
                    type=ConfigEntryType.INTEGER,
                    label=field.label,
                    description=field.description,
                    default_value=field.default,
                    range=(field.min, field.max),
                    immediate_apply=True,
                    category="settings",
                )
            )
        entries.append(
            ConfigEntry(
                key="release_curve",
                label="Release curve",
                type=ConfigEntryType.STRING,
                default_value=DEFAULT_CURVE,
                options=[
                    ConfigValueOption(value=value, title=label)
                    for value, label in RELEASE_CURVES.items()
                ],
                immediate_apply=True,
                category="settings",
                description=("Choose how each pulse fades. Try the S-curve for a gentle finish."),
            )
        )
        return tuple(entries)

    async def handle_async_init(self) -> None:
        sendspin = self.mass.get_provider("sendspin")
        if not sendspin:
            raise SetupFailedError("Enable the Sendspin provider first")
        url = _endpoint(self.config.get_value(_URL, _DEFAULT))
        settings = Settings(
            {f.key: self.config.get_value(f.key, f.default) for f in FIELDS}
            | {
                "lights": self.config.get_value("lights", []) or [],
                "release_curve": self.config.get_value("release_curve", DEFAULT_CURVE),
            }
        )
        discovery = Discovery(self.mass)
        engine = Engine(settings, lambda: Lights(discovery, url, list(settings.lights)))
        bridge = ZigbeeBridge(self, sendspin, engine)
        await bridge.start()
        self._bridge = bridge

    async def unload(self, is_removed: bool = False) -> None:
        if self._bridge:
            await self._bridge.stop()
            self._bridge = None
        await super().unload(is_removed)

    async def update_config(self, config: ProviderConfig, changed_keys: set[str]) -> None:
        if f"values/{_URL}" in changed_keys:
            _endpoint(config.get_value(_URL, _DEFAULT))
        controls = changed_keys & {f"values/{k}" for k in _CONTROLS}
        if self._bridge and controls:
            engine = self._bridge.engine
            keys = [k.removeprefix("values/") for k in controls]
            changes = {key: config.get_value(key) for key in keys}
            if "lights" in changes and changes["lights"] is None:
                changes["lights"] = []
            previous = engine.settings.lights
            engine.settings.apply(changes)
            if previous != engine.settings.lights:
                engine.reselect()
        await super().update_config(config, changed_keys - controls)
