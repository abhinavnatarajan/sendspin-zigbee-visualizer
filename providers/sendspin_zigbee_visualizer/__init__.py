"""Native Music Assistant controls for a local, independently running Sendspin Zigbee Visualizer service."""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import ClientConnectionError, ClientError, ClientTimeout, web
from music_assistant.models.plugin import PluginProvider
from music_assistant_models.config_entries import ConfigActionResult, ConfigEntry, ConfigValueOption
from music_assistant_models.enums import ConfigEntryType
from music_assistant_models.errors import ProviderUnavailableError
from yarl import URL

from .discovery import application

if TYPE_CHECKING:
    from music_assistant.mass import MusicAssistant
    from music_assistant_models.config_entries import ProviderConfig
    from music_assistant_models.provider import ProviderManifest

_PREFIX = "sendspin_zigbee_visualizer_"
_DEFAULT_URL = "http://127.0.0.1:8965/settings"


_SHOW_CODE = "show_sendspin_pairing_code"


def _service_url() -> URL:
    url = URL(os.environ.get("SENDSPIN_ZIGBEE_VISUALIZER_SETTINGS_URL", _DEFAULT_URL))
    if (
        url.scheme != "http"
        or url.host not in {"127.0.0.1", "::1"}
        or url.user is not None
        or url.path != "/settings"
        or url.query_string
        or url.fragment
    ):
        raise ValueError("Expected a loopback settings endpoint")
    return url


async def _credential() -> str:
    path = Path(
        os.environ.get(
            "SENDSPIN_ZIGBEE_VISUALIZER_TOKEN_FILE",
            "/run/secrets/sendspin_zigbee_visualizer_token",
        )
    )
    token = (await asyncio.to_thread(path.read_text, encoding="utf-8")).strip()
    if not token or not token.isascii() or not token.isprintable():
        raise ValueError("Invalid token file")
    return token


async def setup(
    mass: MusicAssistant, manifest: ProviderManifest, config: ProviderConfig
) -> LightingProvider:
    """MA calls get_config_entries during setup, including the first connection check."""
    return LightingProvider(mass, manifest, config)


def _entries(data: dict[str, Any]) -> tuple[ConfigEntry, ...]:
    """Map the live settings to native sliders, rejecting unsafe keys and malformed values."""
    entries = {}
    options = data.get("light_options", {})
    if options:
        selected = data["values"]["lights"]
        if not isinstance(selected, list) or any(key not in options for key in selected):
            raise ValueError("Invalid light selection")
        entries["lights"] = ConfigEntry(
            key=_PREFIX + "lights",
            label="Lights",
            type=ConfigEntryType.STRING,
            multi_value=True,
            required=False,
            options=[
                ConfigValueOption(value=entity, title=name) for entity, name in options.items()
            ],
            default_value=selected,
            description="Select ZHA colour lights. Clear all to stop lighting. Lights that are off stay off.",
            immediate_apply=True,
            category="settings",
        )
    elif data.get("light_notice"):
        entries["notice"] = ConfigEntry(
            key="zigbee_light_notice",
            type=ConfigEntryType.LABEL,
            label=data["light_notice"],
            required=False,
            category="settings",
        )
    for field in data["fields"]:
        key = field["key"]
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", key) or key in entries:
            raise ValueError("Invalid control key")
        low, high = field["min"], field["max"]
        value = data["values"][key]
        if not all(type(v) is int for v in (low, high, value)) or not low <= value <= high:
            raise ValueError("Invalid control range")
        if not isinstance(field["label"], str) or not isinstance(field["description"], str):
            raise TypeError("Invalid control text")
        # The visualizer owns persistence. MA fills unspecified values from default_value.
        entries[key] = ConfigEntry(
            key=_PREFIX + key,
            type=ConfigEntryType.INTEGER,
            label=field["label"],
            description=field["description"],
            default_value=value,
            range=(low, high),
            immediate_apply=True,
            category="settings",
        )
    if not entries:
        raise ValueError("Missing lighting controls")
    button = ConfigEntry(
        key=_SHOW_CODE,
        type=ConfigEntryType.ACTION,
        label="Sendspin pairing",
        action=_SHOW_CODE,
        action_label="Show pairing code",
        description="Start pairing the visualizer in another tab, leave the prompt open, then press this button.",
        category="settings",
        required=False,
    )
    return (button, *entries.values())


class LightingProvider(PluginProvider):
    """Local settings and discovery. No audio or radio traffic passes here."""

    _runner: web.AppRunner | None = None

    async def handle_async_init(self) -> None:
        runner = web.AppRunner(application(self.mass, await _credential()), access_log=None)
        await runner.setup()
        try:
            await web.TCPSite(runner, "127.0.0.1", 8966).start()
        except BaseException:
            await runner.cleanup()
            raise
        self._runner = runner

    async def unload(self, is_removed: bool = False) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
        await super().unload(is_removed)

    async def _request(
        self, changes: dict[str, int | list[str]] | None = None
    ) -> tuple[ConfigEntry, ...]:
        """Never forward the service credential outside loopback or across redirects."""
        try:
            url = _service_url()
            token = await _credential()
            async with self.mass.http_session.request(
                "GET" if changes is None else "PATCH",
                url,
                json=changes,
                headers={"Authorization": f"Bearer {token}"},
                timeout=ClientTimeout(total=4),
                allow_redirects=False,
            ) as response:
                if response.status == 400 and changes and "lights" in changes:
                    raise ProviderUnavailableError(
                        "Select one entity per lamp. Reopen settings to refresh available lights."
                    )
                if response.status != 200:
                    raise ProviderUnavailableError(
                        f"Sendspin Zigbee Visualizer returned HTTP {response.status}. Check the service and token."
                    )
                return _entries(await response.json())
        except (ClientConnectionError, TimeoutError) as error:
            # MA resolves settings before starting the plugin. Either container can start first.
            if changes is None:
                return (
                    ConfigEntry(
                        key="zigbee_service_notice",
                        type=ConfigEntryType.LABEL,
                        label="Waiting for the visualizer. Reopen settings when it is running.",
                        required=False,
                        category="settings",
                    ),
                )
            raise ProviderUnavailableError("Visualizer is unavailable") from error
        except (ClientError, OSError, ValueError, KeyError, TypeError) as error:
            # Do not include incoming HTTP headers, token bytes or response content in errors.
            raise ProviderUnavailableError(
                f"Cannot read Sendspin Zigbee Visualizer settings ({type(error).__name__}). "
                "Check the running service, loopback endpoint and shared token file."
            ) from None

    async def handle_config_action(self, action: str):
        """Only retrieve a code on an explicit provider-management action."""
        if action != _SHOW_CODE:
            return await super().handle_config_action(action)
        try:
            token = await _credential()
            async with self.mass.http_session.post(
                _service_url().with_path("/pairing-code"),
                headers={"Authorization": f"Bearer {token}"},
                timeout=ClientTimeout(total=4),
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise ProviderUnavailableError(
                        "Cannot retrieve the pairing code. Check the visualizer version and connection."
                    )
                code = (await response.json())["code"]
            if code is None:
                return ConfigActionResult(
                    message=(
                        "No pairing request is active. Start pairing the visualizer in another tab "
                        "and leave the prompt open, then try again."
                    )
                )
            if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
                raise ValueError("Invalid pairing response")
            return ConfigActionResult(message=f"Sendspin pairing code  {code}")
        except ClientError, OSError, ValueError, KeyError, TypeError:
            raise ProviderUnavailableError("Could not read the temporary pairing code.") from None

    async def get_config_entries(self) -> tuple[ConfigEntry, ...]:
        """Discover the service's current schema and values when opening settings."""
        return await self._request()

    async def update_config(self, config: ProviderConfig, changed_keys: set[str]) -> None:
        """Apply just the edited fields, leaving core options to the base provider."""
        controls = {key for key in changed_keys if key.startswith(f"values/{_PREFIX}")}
        if controls:
            changes = {}
            for key in controls:
                entry_key = key.removeprefix("values/")
                value = config.get_value(entry_key)
                # MA 2.11 stores edits before calling update_config. Remove this temporary
                # copy so even a failed PATCH cannot mask the service's actual value.
                self.mass.config.remove(f"providers/{self.instance_id}/{key}")
                if entry_key == _PREFIX + "lights":
                    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                        raise ValueError("Expected a list of lights")
                elif type(value) is not int:
                    raise ValueError("Expected an integer lighting setting")
                changes[entry_key.removeprefix(_PREFIX)] = value
            await self._request(changes)
        await super().update_config(config, changed_keys - controls)
