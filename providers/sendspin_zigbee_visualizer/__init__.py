"""In-process ZHA light player for Music Assistant."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from music_assistant.mass import MusicAssistant
    from music_assistant_models.config_entries import ProviderConfig
    from music_assistant_models.provider import ProviderManifest

    from .provider import LightingProvider


async def setup(
    mass: MusicAssistant, manifest: ProviderManifest, config: ProviderConfig
) -> LightingProvider:
    # Sendspin's dependencies are installed by the parent provider before setup.
    from .provider import LightingProvider

    return LightingProvider(mass, manifest, config)
