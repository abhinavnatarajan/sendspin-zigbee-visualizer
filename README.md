# Sendspin Zigbee Visualizer

The visualizer follows a Sendspin player and drives ZHA lights through Ziggurat. It takes each lamp’s current colour and brightness as the starting point. Scheduled beats change the colour in OKLCH. Spectrum and onset data control brightness.

**[Published images](https://github.com/abhinavnatarajan/sendspin-zigbee-visualizer/pkgs/container/sendspin-zigbee-visualizer)** · **[Releases](https://github.com/abhinavnatarajan/sendspin-zigbee-visualizer/releases)** · **[Automatic updates](#automatic-updates)**

## Requirements

Use Linux with a host-networked Music Assistant server, its Home Assistant provider connected to ZHA, and Ziggurat v2. The examples use Sendspin on `127.0.0.1:8927` and Ziggurat on `127.0.0.1:9999`. The visualizer and [source companion](providers/README.md) must share loopback networking. No separate Home Assistant access token is required.

Clone the repository on the host once for the deployment files. The timer does not need a Git checkout or GitHub credentials after installation.

```sh
git clone https://github.com/abhinavnatarajan/sendspin-zigbee-visualizer.git
cd sendspin-zigbee-visualizer
```

Choose one deployment method. Both use `/srv/appdata/sendspin-zigbee-visualizer` for settings, local credentials and pairing identity. Keep this directory private and persistent. Never start two instances using the same identity.

```sh
sudo install -d -m 700 /srv/appdata/sendspin-zigbee-visualizer
```

## Docker Compose

From the repository root, start the service with [compose.yaml](compose.yaml).

```sh
sudo docker compose pull
sudo docker compose up -d
sudo docker compose logs --tail=50
```

Repeat pull and up to deploy a new image. For unattended updates schedule these commands from this checkout before the companion sync. Set `VISUALIZER_TAG` in `.env` to pin a release. Compose alone does not periodically pull images.

## Podman Quadlet

Choose one example. The standalone unit joins the host network directly. The pod example inherits networking, startup and restart policy from the existing Home Assistant pod and its shared drop-in.

### Standalone

For a new rootful installation with host networking, use the [standalone Quadlet](deploy/sendspin-zigbee-visualizer.container).

```sh
sudo install -Dm644 deploy/sendspin-zigbee-visualizer.container /etc/containers/systemd/sendspin-zigbee-visualizer.container
sudo systemctl daemon-reload
sudo systemctl start sendspin-zigbee-visualizer.service
sudo systemctl enable --now podman-auto-update.timer
sudo podman auto-update --dry-run
```

### Existing Home Assistant pod

Use the [pod member Quadlet](deploy/home-assistant/ha-sendspin-zigbee-visualizer.container) under `/etc/containers/systemd/home-assistant/`. It assumes `home-assistant.pod` uses `Network=host` and `ha-.container.d/10-options.conf` supplies `Pod=home-assistant.pod`, `StartWithPod=true` and the shared health and restart settings. Do not install the standalone unit alongside it.

The example orders startup after `ziggurat-server.service`. Check the actual name with `systemctl list-unit-files '*ziggurat*'`. Change both `Wants=` and `After=` if your unit name differs, or omit both when Ziggurat runs elsewhere. The example sets the player name to **Audio Visualizer with Zigbee Lights**. Adjust `--name` as desired.

When switching from a local build, remove `Pull=never` and any drop-in clearing `AutoUpdate=registry`, such as `20-local-image.conf`. Keep the current state mount to retain the Sendspin identity.

```sh
sudo install -Dm644 deploy/home-assistant/ha-sendspin-zigbee-visualizer.container /etc/containers/systemd/home-assistant/ha-sendspin-zigbee-visualizer.container
sudo systemctl daemon-reload
sudo systemctl restart ha-sendspin-zigbee-visualizer.service
sudo systemctl enable --now podman-auto-update.timer
sudo podman auto-update --dry-run
```

## Companion installation

For an existing companion with working read-only mounts, skip to [automatic updates](#automatic-updates) after switching to the GHCR image. For a fresh installation, start the visualizer first. To install directly from a matching Git checkout, copy the provider files once.

```sh
sudo install -d -m755 /opt/sendspin-zigbee-visualizer
sudo install -m644 providers/sendspin_zigbee_visualizer/*.py providers/sendspin_zigbee_visualizer/manifest.json /opt/sendspin-zigbee-visualizer/
```

Alternatively, copy the source from the running image using Python 3.11 or later. Add `--engine docker` for Compose.

```sh
sudo python3 deploy/sync_companion.py --install-only
```

The host should contain `/opt/sendspin-zigbee-visualizer/manifest.json` directly. The host directory uses hyphens. The destination in Music Assistant uses underscores. For an older nested installation, the updater preserves the nested directory when present. Keep the mount pointed at the directory containing the manifest. If you flatten the directory, replace any pre-existing sync helper with the current version before enabling the timer.

Find the provider directory in the Music Assistant container. Substitute `docker` for `podman` when appropriate.

```sh
sudo podman exec music-assistant /app/venv/bin/python -c 'import music_assistant.providers as p; print(list(p.__path__))'
```

Add these two read-only mounts to Music Assistant, adjusting the Python path to match. For Compose put each mapping under the Music Assistant service’s `volumes` list without `Volume=`. The settings token file is generated by the visualizer at first startup.

```ini
[Container]
Volume=/opt/sendspin-zigbee-visualizer:/app/venv/lib/python3.14/site-packages/music_assistant/providers/sendspin_zigbee_visualizer:ro
Volume=/srv/appdata/sendspin-zigbee-visualizer/settings-token:/run/secrets/sendspin_zigbee_visualizer_token:ro
```

For the pod example, see [95-sendspin-zigbee-visualizer.conf](deploy/home-assistant/ha-music-assistant.container.d/95-sendspin-zigbee-visualizer.conf). After installing or editing the drop-in, run `sudo systemctl daemon-reload` and `sudo systemctl restart ha-music-assistant.service`. For Compose, recreate Music Assistant to apply the mounts. This briefly interrupts playback. Check the provider destination after Music Assistant changes Python versions. This private installation does not require community catalog registration.

## Use the installed service

1. In Music Assistant, check that **Home Assistant** is connected and can access ZHA. Under **Settings → Plugins**, add **Sendspin Zigbee Visualizer** if missing. It uses the existing Home Assistant connection. You do not need a separate Home Assistant token.
2. Open **Sendspin Zigbee Visualizer → Lights** and choose the lamps. Each option shows the predicted backend and Zigbee endpoint. Reopen settings to refresh the list. Clear the selection to stop lighting while music continues.
3. Turn on the selected lamps and set their starting colour and brightness. Leave master brightness at 100% to keep each lamp’s brightness centred on its starting level.
4. In Sendspin players, find the player named by `--name` (default **Sendspin Zigbee Visualizer**). If pairing is requested, keep that dialog open. In another Music Assistant tab or on a second device, open **Settings → Plugins → Sendspin Zigbee Visualizer → Show pairing code**. Enter the six digits in the first dialog. Restart pairing if the request expires.
5. Group the visualizer with a playing Sendspin speaker. Changing the selection releases the previous lamps before acquiring the new group. Stopping playback triggers best-effort restoration.

## Automatic updates

Each successful main build publishes one image containing both the service and the Python companion source. Podman pulls the image on its auto-update schedule. The companion timer checks the **running** image every ten minutes, so it follows the exact revision Podman installed, including when rolling back. No server-side Git pull, SSH key, GitHub personal access token or PyPI package is needed. The companion runs with Music Assistant privileges. Restrict write access to the repository and protect the main branch.

After switching to the registry image and enabling the companion, install the timer once on the host. These defaults target rootful Podman and `ha-music-assistant.service`. If your unit has a different name, append `--ma-unit your-unit.service` to the sync unit’s ExecStart before installing it.

```sh
sudo install -Dm755 deploy/sync_companion.py /usr/local/libexec/sendspin-companion-sync.py
sudo install -m644 deploy/sendspin-companion-sync.service deploy/sendspin-companion-sync.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now podman-auto-update.timer sendspin-companion-sync.timer
sudo systemctl start sendspin-companion-sync.service
sudo journalctl -u sendspin-companion-sync.service -n 20
```

A service-only change leaves Music Assistant running. When provider files change, the updater replaces the provider directory and restarts Music Assistant, briefly interrupting playback. If the authenticated companion health check fails, it restores the previous files and retries the restart. That failed revision is skipped on later checks until a different revision arrives or you run `sudo python3 /usr/local/libexec/sendspin-companion-sync.py --retry`. A new service must tolerate the previous companion until the next check.

**Docker alternative.** Install the same Python helper. For a root cron job, adjust the checkout path and Docker CLI path as needed. This example assumes the Music Assistant container is named `music-assistant`. Use `--ma-container` to override it.

```cron
17 3 * * * cd /opt/visualizer-repo && docker compose pull && docker compose up -d && /usr/bin/python3 /usr/local/libexec/sendspin-companion-sync.py --engine docker
```

The host timer and sync helper are installed separately. Changes to those maintenance tools or to the Music Assistant provider mount require a host-side update. Routine service and companion source changes only require a push to main. For the alternative native update path, Music Assistant requires [community catalog admission](https://github.com/music-assistant/community-catalog#for-provider-maintainers). Do not install the provider twice.

## Streaming compatibility

The service opens one Ziggurat v2 WebSocket per active group. Both backends send background unicast traffic over it. Home Assistant supplies the ZHA device signatures and starting colours. The radio is queried directly for state restoration. A changed network address invalidates the session and triggers rediscovery.

Each selected light must have a Home Automation endpoint exposing On/Off, Level Control and Color Control as input clusters. Discovery uses the entity endpoint ID when available and refuses ambiguous matches. Select one light per physical device.

| Backend | Selection | Output |
| --- | --- | --- |
| Entertainment | Cluster `0xFC01` and manufacturer code `0x100B`, with a manufacturer name fallback when the code is absent | Up to 25 updates per second through a proxy selected by signal strength. Up to ten records per frame. |
| Standard | Other eligible endpoints reporting XY support in ColorCapabilities | Separate level and XY commands with 100 ms transitions. The group shares a limit of 12 standard updates per second. Small colour changes and unchanged levels are suppressed. |

A group can use both backends. Live startup checks power, capabilities and restorable state. A busy entertainment session or failed validation aborts the group without falling back to another protocol. Lights reported off by Home Assistant are excluded. If an endpoint is unsupported, remove that entity from the selection. Restoration is best effort and requires connectivity. An initial saturation and colour angle setting is restored as equivalent XY, which can change the reported colour mode.

## Operation

The examples enable physical lighting with `--live`. Omit that argument for probe mode, which renders to a simulated lamp. Use `--name`, `--url` and `--ziggurat-url` to override the displayed name and service addresses. A healthy container can be waiting for a companion or playback.

## Releases and development

The service and companion share the semantic version in `pyproject.toml`. On pull requests, pushes to `main` and version tags, CI runs the tests and the [official community catalog checks](https://github.com/music-assistant/community-catalog/blob/main/.github/workflows/check-provider.yml) for Music Assistant 2.11, 2.12, beta and nightly. All must pass before the image is published. The checks validate the provider manifest, dependencies and import. They do not exercise a live ZHA network or install the companion in the Marketplace. Successful pushes to `main` publish `latest` and `sha-<full commit>` to GHCR. A tag such as `v0.5.1` must match the project version and publishes the image tag `0.5.1`. GitHub release source archives include the matching companion. No PyPI publishing is involved.

Use Python 3.14 and uv. Run `uv sync --locked`, `uv run pytest -q` and `uv run ruff check src providers tests deploy`. Run `PYTHONPATH=src python -m pytest -q tests/test_companion.py` in a Music Assistant 2.11.1 environment with pytest-aiohttp and pytest-asyncio. The standalone environment skips that module. Hardware is simulated in tests.

To build locally use `podman build -f Containerfile -t localhost/sendspin-zigbee-visualizer .` or the equivalent Docker command. For a new release, update the project version and `uv.lock`, push main, wait for CI and publish a matching GitHub release.

Licensed under [Apache 2.0](LICENSE). See [NOTICE](NOTICE) for attribution.
