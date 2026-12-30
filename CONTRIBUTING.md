# Contributing to Sendspin Zigbee Visualizer

Start with the [user guide](README.md) for the intended experience. The integrated provider lives in [providers/sendspin_zigbee_visualizer](providers/sendspin_zigbee_visualizer). Music Assistant imports that directory as one plugin. Changes to the repository's tests or guides do not require a running Zigbee network.

## Run the checks locally

Use Python 3.14, [uv](https://docs.astral.sh/uv/) and a checkout of the `integrated-provider` branch. From the repository root, run the following commands.

```sh
uv sync --locked
uv run --locked ruff check providers tests
uv run --locked ruff format --check providers tests
uv run --locked pytest -q
```

The local development environment includes the Sendspin models. Two test modules need Music Assistant itself and skip automatically when the server package is absent. To exercise individual components, pass the relevant test file to pytest. For example, `uv run --locked pytest -q tests/test_runtime.py` checks pulse timing without a coordinator.

To run the full suite, use a disposable Music Assistant image. The example below mounts this checkout read-only. The test process installs test tools inside the temporary container and uses simulated devices. The container exits when the suite finishes.

```sh
docker run --rm --user 0 -v "$PWD:/project:ro" -w /project \
  --entrypoint /bin/sh ghcr.io/music-assistant/server:2.11.1 -ec '
    uv pip install --python /app/venv/bin/python pytest pytest-asyncio pytest-aiohttp
    /app/venv/bin/python -c "import music_assistant"
    /app/venv/bin/python -m pytest -p no:cacheprovider -q tests
  '
```

Check the current [validation workflow](.github/workflows/validate.yml) for the server image, interpreter path and channel matrix. It runs the full suite on the reference image, beta and nightly. The [official catalog workflow](https://github.com/music-assistant/community-catalog/blob/main/.github/workflows/check-provider.yml) separately checks the manifest, dependency compatibility and provider import against each configured channel.

## Follow a lighting session through the code

A **stream** begins when Sendspin starts delivering audio analysis data. A **lighting session** is the period in which the plugin owns a set of lamps. A single stream can contain several lighting sessions, for example when the user changes the lamp selection during playback.

```mermaid
flowchart TD
    S[Music Assistant Sendspin] -->|Timed spectrum, onsets and beats| B[Light bridge]
    B --> E[Playback engine]
    E --> R[Per-lamp brightness and colour]
    R --> L[Selected lamps]
    H[Home Assistant via Music Assistant] -->|ZHA devices and light states| L
    L --> A[Standard Zigbee commands]
    L --> C[Entertainment frames]
    A --> T[Shared Ziggurat WebSocket]
    C --> T
    T --> Z[Zigbee lamps]
```

The following table maps each responsibility to its source file. The links open the integrated provider in this checkout.

| File | Responsibility |
| --- | --- |
| [manifest.json](providers/sendspin_zigbee_visualizer/manifest.json) and [`__init__.py`](providers/sendspin_zigbee_visualizer/__init__.py) | Declare the single plugin instance and its Sendspin dependency. The setup entry point imports the provider after Music Assistant loads its dependencies. |
| [provider.py](providers/sendspin_zigbee_visualizer/provider.py) | Build the settings page and lamp picker, validate the URL, start the bridge and apply edits. A new lamp selection ends the old session before the plugin opens the next one. |
| [settings.py](providers/sendspin_zigbee_visualizer/settings.py) and [strings.json](providers/sendspin_zigbee_visualizer/strings.json) | Define control ranges, defaults and English help. Validate settings and convert percentages and milliseconds into the units used by the renderer. |
| [bridge.py](providers/sendspin_zigbee_visualizer/bridge.py) | Register one native Sendspin light player. Request beats, onsets and 17 spectrum bands at up to 20 spectrum frames per second. Pass callbacks to the engine and request a render 30 times per second. |
| [runtime.py](providers/sendspin_zigbee_visualizer/runtime.py) | Wait for the first spectrum frame before acquiring lamps. Use the Sendspin clock plus the configured lead. Release lamps on stream end, selection changes and spectrum stalls. Retry failed sessions with a delay that grows to 30 seconds. |
| [renderer.py](providers/sendspin_zigbee_visualizer/renderer.py) | Order scheduled beats and audio features by timestamp. Detect changes in band energy. Combine onsets and rising energy into one pulse per lamp. Keep the duration and shape of each pulse stable across live edits. |
| [lamp.py](providers/sendspin_zigbee_visualizer/lamp.py) and [models.py](providers/sendspin_zigbee_visualizer/models.py) | Convert each starting colour to OKLCH, a colour space with separate lightness, colour intensity and angle. Vary the colour, reduce intensity when needed to keep it in range, then scale the output and convert to Zigbee XY coordinates and level. |
| [discovery.py](providers/sendspin_zigbee_visualizer/discovery.py) | Ask the connected Home Assistant provider for ZHA devices and light states. Keep only the fields used for discovery and rendering. Resolve the provider again after reconnects. |
| [lamps.py](providers/sendspin_zigbee_visualizer/lamps.py) | Match each light entity to a single Zigbee endpoint, reserve active devices by their hardware address, open a shared connection and route the colours to each control method. |
| [standard.py](providers/sendspin_zigbee_visualizer/standard.py) | Read the current state of all standard lamps before writing. Share a budget of 12 commands per second across level and colour changes. Restore the attributes that the session changed. |
| [entertainment.py](providers/sendspin_zigbee_visualizer/entertainment.py) | Check for existing streams, save the supported lamp state, select the responding lamp with the best average signal, and send batches through that lamp at up to 25 updates per second. Stop the stream before attempting restoration. |
| [frames.py](providers/sendspin_zigbee_visualizer/frames.py) | Encode and decode Zigbee Cluster Library commands, device attributes, entertainment records and gradient data. |
| [transport.py](providers/sendspin_zigbee_visualizer/transport.py) | Check the Ziggurat v2 greeting and network state. Match radio delivery reports to sends and lamp responses to attribute requests. An address change forces a fresh lookup before reconnecting. |

### Design constraints

- Keep playback callbacks short. The bridge queues timestamped features and wakes a worker. The radio senders keep the newest colour for each lamp so an overloaded network can catch up.
- The picker reads ZHA metadata. Hardware checks happen when the stream starts. An endpoint must expose the On/Off, Level Control and Color Control input clusters together. When ZHA supplies an endpoint ID, use that ID. If multiple endpoints remain possible, skip the ambiguous lamp.
- The entertainment protocol requires both the vendor match (manufacturer code `0x100B`, with a name fallback for older device descriptions) and the entertainment cluster `0xFC01`. A different manufacturer may reuse that cluster number. Standard lamps report XY support before the session sends any standard lighting writes.
- The Home Assistant snapshot supplies the starting palette. The radio reads supply the restoration state. Close both lamp groups before closing the shared WebSocket. A power loss or radio failure can interrupt restoration.
- Treat the beat schedule and the spectrum as independent inputs. A schedule may arrive before the first spectrum frame or change during a seek. Clearing the schedule must preserve pending audio features. Clearing the stream resets analysis state.
- Keep changes to the integrated provider inside its folder. A catalog installation contains the provider directory. Runtime code must work with read-only source files and the dependencies supplied by Music Assistant.

## Test a change

| When you change… | Start with… |
| --- | --- |
| Lamp eligibility or Home Assistant data | [Discovery tests](tests/test_discovery.py) and [lamp selection tests](tests/test_lamps.py) |
| Colour, timing, pulse shapes or restoration across stream transitions | [Renderer and session tests](tests/test_runtime.py) |
| Commands, acknowledgements or restoration | [Transport tests](tests/test_transport.py), [standard lights](tests/test_standard.py), [entertainment lights](tests/test_entertainment.py) and the mixed group in [test_lamps.py](tests/test_lamps.py) |
| Settings or setup | [Provider tests](tests/test_provider.py) in a Music Assistant image. Keep the English strings, fallback labels and [settings guide](docs/lighting.md) in sync. |
| Sendspin integration | [Native playback tests](tests/test_bridge.py). These tests run a Sendspin server with synthetic audio. The end-to-end test checks the commands sent to a simulated radio and the restoration commands on unload. |

### Check a physical installation

A reviewer can run the automated checks with simulated lamps. Use the [source installation guide](docs/installation.md) for an additional hardware test. Record the server version, plugin commit, Ziggurat version, lamp models and the protocols you tested.

1. Set a moderate scene. Select an on lamp and an off lamp. Group the light player with a playing Sendspin speaker. Verify that the powered-on lamp reacts and the other stays off.
2. During playback, reduce brightness variation to zero and then restore the default. Switch release curves and confirm a new pulse picks up the edit. Reopen the settings to check that Music Assistant saved the values.
3. Seek within the track, remove a lamp from the selection and ungroup the light player. Check that the original state comes back when the lamp leaves the session. Test a mixed selection if you have both lamp types.
4. Stop playback before restarting Music Assistant. After the restart, verify the selected entities, control values, grouping and restoration again. Include any failures in your test report.

## Contribute or publish a release

Send documentation fixes and code changes to the branch that contains the integrated provider. Include enough information for a reviewer to reproduce any user-visible change. See [what to include in a report](docs/troubleshooting.md#report-a-problem).

The repository owner handles releases. The development branch and the last standalone release have different installation instructions. Before a first catalog submission, verify the following items.

- Merge the reviewed plugin and documentation into the default branch. Update the manifest's documentation link, clone command, update instructions and CI branch names to follow the default branch. Check the rendered guide from the plugin's documentation link.
- Check the version in `pyproject.toml` and lock file. Run the tests and review the [community catalog rules](https://github.com/music-assistant/.github/blob/main/COMMUNITY_CATALOG_RULES.md). Confirm that the catalog's [active channels](https://github.com/music-assistant/community-catalog/blob/main/channels.json) match the workflow matrix.
- Tag the reviewed commit as `vMAJOR.MINOR.PATCH`. Wait for the tag checks and publish a GitHub release with user-facing changes, compatibility notes and upgrade instructions. The validation workflow runs checks only. The release source archive must include the complete provider folder, including its manifest and English texts.
- The [catalog submission form](https://github.com/music-assistant/community-catalog/issues/new?template=submit-provider.yml) asks for the public repository and the folder `providers/sendspin_zigbee_visualizer`. Leave the tag prefix empty for this single provider. Keep the manual installation guide available until users can install the plugin from the catalog.

This project uses the [Apache License 2.0](LICENSE). Preserve the existing headers and [attributions](NOTICE) when modifying adapted code.
