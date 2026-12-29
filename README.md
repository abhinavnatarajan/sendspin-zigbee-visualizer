# Sendspin Zigbee Visualizer

A Music Assistant plugin that turns selected ZHA colour lamps into one groupable Sendspin light player. The plugin runs inside Music Assistant. It needs no visualizer container, pairing code, separate Home Assistant token or additional listening ports.

**Development version 0.6.0.** This plugin has not been submitted to the Music Assistant community catalog. For the previous standalone deployment, see the [v0.5.1 guide](https://github.com/abhinavnatarajan/sendspin-zigbee-visualizer/blob/v0.5.1/README.md).

## Requirements

- Music Assistant with its Sendspin provider enabled. The integration uses the same in-process light bridge as Music Assistant's built-in lighting plugins. The reference server version is 2.11.1.
- The Music Assistant Home Assistant provider connected to a Home Assistant instance running ZHA.
- Ziggurat v2 serving the same Zigbee network as ZHA. Music Assistant must be able to reach its WebSocket endpoint.
- ZHA colour lights exposing On/Off, Level Control and Color Control on a single identifiable endpoint. The plugin selects the vendor entertainment protocol on supported devices and standard Zigbee commands on other compatible lights.

## Install from source

Use a development Music Assistant server with the absolute path to this checkout's `providers` directory passed via `--dev-providers-dir`. For a container installation, an alternative is to mount the **whole** provider folder read-only into the server's providers directory. For example, add this volume to the existing Music Assistant service using the Python 3.14 image.

```yaml
volumes:
  - ./providers/sendspin_zigbee_visualizer:/app/venv/lib/python3.14/site-packages/music_assistant/providers/sendspin_zigbee_visualizer:ro
```

Verify the Python path for your image. Restart Music Assistant and add **Sendspin Zigbee Visualizer** under plugins. Use only one installation of this domain. A manually mounted plugin runs with the server's privileges. Review the source before installation.

## Configure and play

1. Open the plugin settings and enter the Ziggurat URL. The default `ws://127.0.0.1:9999` works when Ziggurat is reachable through Music Assistant's loopback interface. On a private container network use a reachable address such as `ws://ziggurat:9999`.
2. Select one entity per lamp. The picker shows the detected protocol and endpoint. If it is empty, check the Home Assistant connection and ZHA, then reopen settings.
3. Turn on the selected lamps and set their starting colours and brightness. Group the new light player with the audio player in Music Assistant and start playback.
4. Adjust the controls during playback. Clear the lamp selection to stop the lighting effect. Stopping playback or disabling the plugin releases the lamps and attempts to restore their prior state. A radio failure or forced shutdown can prevent restoration.

The renderer uses each lamp's starting colour and brightness. Scheduled beats drive OKLCH colour movement. Spectrum and onset data drive brightness, with onset timing as a fallback for missing beat schedules. Album artwork is unused.

### Brightness envelope

In the plugin settings, adjust **Attack**, **Release** and **Release curve** while music plays. Each lamp finishes its current pulse with the settings it started with. The next pulse uses the new values. A stronger hit can start another rise from the current level. A weaker hit below that level lets the fade continue.

Both times are independent percentages of the interval between adjacent scheduled beats. At 120 BPM one beat lasts 500 ms, so a 6% attack takes 30 ms and an 80% release takes 400 ms. The release starts at the peak. When the percentages add up to more than 100%, successive pulses can overlap. To keep the lamps moving smoothly between kicks, try **8% attack, 90% release and S-curve**.

The renderer accepts 40–240 BPM. It uses the last interval for one beat when a schedule ends, then uses 500 ms per beat until a usable schedule arrives. Spectrum changes and onsets determine the strength of each pulse.

| Release curve | How the brightness falls | Pulse remaining halfway through release |
| --- | --- | ---: |
| Accelerating exponential (default) | Lingers near the peak, then drops faster | 73% |
| Exponential | Drops quickly, then trails off | 27% |
| Linear | Falls at a constant rate | 50% |
| Two-stage | Drops sharply at first, then settles into a gentle tail | 19% |
| S-curve | Starts gently, falls fastest in the middle and eases into the resting level | 50% |

These percentages refer to the pulse above the quiet level. All curves reach that level at the selected release time unless another hit interrupts them.

### Controls

| Setting | Default | Effect |
| --- | --- | --- |
| Colour angle | ±15° | Rotates around the lamp's current colour |
| Lightness | ±0 points | Varies perceptual lightness |
| Chroma | ±0% | Scales colour intensity relative to the starting chroma |
| Brightness | ±10 points | Varies output around each lamp's current brightness |
| Master brightness | 100% | Scales the final brightness |
| Attack | 6% | Time to rise to the peak, from 0 to 100% of a beat |
| Release | 80% | Time to fade from the peak, from 1 to 200% of a beat |
| Release curve | Accelerating exponential | Shapes the fade while preserving its duration |
| Light output lead | 20 ms | Compensates for lighting delay |

The plugin reads ZHA device descriptors and light states through Music Assistant for discovery and playback. It sends lighting commands to the configured Ziggurat endpoint. Keep that endpoint on a trusted network. Standard Zigbee lights may respond more slowly than entertainment-capable lights.

## Migrate from the standalone service

1. Record the selected lights and variation settings from the old plugin. Keep the old service data, provider directory and deployment files for rollback. The integrated plugin stores settings in Music Assistant and starts with an empty selection.
2. Stop playback, ungroup the old visualizer and stop its container and any companion sync timer. Prevent either from restarting during the trial.
3. Replace the old provider mount with the complete new folder and remove the settings-token mount. Restart Music Assistant. If the existing plugin instance is still configured, open it directly.
4. Reapply the settings and group the new light player. The old paired player identity is separate. Do not run both implementations against the same lights.

To roll back, stop playback, restore the previous provider directory and token mount, restart Music Assistant and resume the v0.5.1 service with its original data and update policy.

## Development

Run `uv sync --locked`, `uv run ruff check providers tests` and `uv run pytest -q` with Python 3.14. The lightweight environment skips the two Music Assistant test modules. CI also runs the full suite in Music Assistant images with synthetic audio and simulated lights, plus the [official catalog checks](https://github.com/music-assistant/community-catalog/blob/main/.github/workflows/check-provider.yml) for 2.11, 2.12, beta and nightly.

The plugin lives in [providers/sendspin_zigbee_visualizer](providers/sendspin_zigbee_visualizer). Sendspin supplies its own runtime dependencies. Release versions in `pyproject.toml` correspond to GitHub tags of the form `vMAJOR.MINOR.PATCH`. This branch publishes no container image or Python package.
