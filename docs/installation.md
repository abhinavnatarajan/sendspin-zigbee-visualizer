# Install Sendspin Zigbee Visualizer

[Back to the user guide](../README.md) · [First playback](../README.md#try-one-lamp) · [Troubleshooting](troubleshooting.md)

The visualizer runs inside the **Music Assistant server**. Install the provider on the computer that runs Music Assistant. A browser, phone or Home Assistant dashboard can control the plugin after installation.

The manual installation uses Music Assistant 2.11.1 as a reference. Check the [validation runs](https://github.com/abhinavnatarajan/sendspin-zigbee-visualizer/actions/workflows/validate.yml) for the revision you plan to install.

## Check the Zigbee network

1. In Home Assistant, open **Settings → Devices & services → Zigbee Home Automation**. Zigbee Home Automation is usually abbreviated to **ZHA**. Confirm that ZHA manages the lamps you want to use.
2. Open the ZHA radio settings. Check that the radio type is **Ziggurat** and that ZHA connects to a server that supports protocol v2. ZHA configures the Zigbee network through Ziggurat. The plugin sends lighting commands to the same server.
3. In Music Assistant, open **Settings → System → Home Assistant**. Connect Music Assistant to the Home Assistant instance that runs ZHA. If you need help, follow the [Home Assistant plugin guide](https://www.music-assistant.io/ha-plugin/).
4. Confirm that Music Assistant can play audio through a [Sendspin player](https://www.music-assistant.io/player-support/sendspin/). The web player is a convenient first test.

If you are setting up Ziggurat for the first time, read the [Ziggurat installation guide](https://github.com/zigpy/addons/blob/dev/ziggurat/DOCS.md) and back up your Zigbee network before changing the coordinator. Installing this plugin on a working Ziggurat network requires no changes to the radio firmware or lamp pairing.

### Choose the Ziggurat address

Choose an address that **Music Assistant can reach**. The same WebSocket service can have different addresses from Home Assistant and Music Assistant.

| Where Ziggurat runs | Example URL | What must be true |
| --- | --- | --- |
| On the same host network or in Music Assistant's pod | `ws://127.0.0.1:9999` (default) | Both processes share the same loopback interface. |
| In another container on the same private network | `ws://ziggurat:9999` | The name `ziggurat` resolves to that container and the service listens on the container network. |
| On a different machine on the LAN | `ws://192.168.1.25:9999` | Replace the example IP with the Ziggurat host's address. Allow connections from the Music Assistant server. |

In a container with its own network, `127.0.0.1` means the container itself. If Ziggurat listens only on the host's loopback interface, a container on a separate bridge network cannot reach that address. The visualizer opens an outgoing connection. You need no port mapping for the visualizer.

Use `ws://` on a trusted private network or `wss://` with a certificate the server trusts. Omit usernames, passwords and URL fragments. The plugin expects Ziggurat's binary protocol on the configured URL. A Home Assistant dashboard URL or a Zigbee serial port will fail this check.

**You can check lamp discovery and radio access separately.** Opening the lamp picker tests the Home Assistant connection. Starting playback with one selected lamp turned on tests the direct connection to Ziggurat. The picker can list lamps even when Music Assistant cannot reach Ziggurat.

### Check your lamps

A Home Assistant entity such as `light.desk` identifies a lamp. A Zigbee **endpoint** is the part of the device that accepts a set of commands. The plugin reads ZHA's device description to find the endpoint for each entity. When you open **Lights**, each option shows the lamp name, the control method and the detected endpoint.

- **Standard** uses ordinary Zigbee level and colour commands. The lamp must report support for XY colour. The lamp receives a pair of coordinates that identify a colour. A lamp that can only dim or change white temperature cannot display the effect.
- **Entertainment** uses a faster streaming protocol on compatible Philips or Signify devices. The lamp must report support for entertainment streaming. The plugin checks whether another client is streaming before taking control.

Both types can play together. Select one entity per physical device. The plugin can skip lamps with ambiguous endpoints during discovery. Some lamps appear in the list but fail the additional checks at playback, when the plugin first reads the device directly.

## Install the integrated provider

You need access to the Music Assistant server or permission to change its container mounts. If you manage Music Assistant only through the Home Assistant app settings, the app cannot mount the source folder using the instructions below. You can try the beta on a separate server you manage yourself.

The plugin runs with Music Assistant's permissions. Review the source and back up your server configuration before installing.

### Get the source

Run the following commands on the machine that runs Music Assistant. Keep the branch name in the command. Earlier releases put the standalone companion in the same directory.

```sh
git clone --branch integrated-provider --single-branch https://github.com/abhinavnatarajan/sendspin-zigbee-visualizer.git
cd sendspin-zigbee-visualizer
git rev-parse --short HEAD
ls providers/sendspin_zigbee_visualizer/manifest.json
```

Record the commit ID for rollback. The examples assume you cloned the repository under `/opt`. Substitute the absolute path to your checkout if you chose a different directory. Choose **one** of the following methods so Music Assistant loads only one copy of the plugin.

### Docker Compose

1. Find the path that your running Music Assistant image uses for its built-in providers. Replace `music-assistant` with your container name. The second command prints the absolute source directory on the host.

   ```sh
   docker exec music-assistant python -c 'import music_assistant.providers as p; print(next(iter(p.__path__)))'
   realpath providers/sendspin_zigbee_visualizer
   ```

2. Add one read-only mount to the existing Music Assistant service. Use the host directory from step 1 on the left. On the right, append `/sendspin_zigbee_visualizer` to the Python path from step 1. Keep your existing data and configuration mounts. For example, a Python 3.14 image might use this mapping.

   ```yaml
   volumes:
     - /opt/sendspin-zigbee-visualizer/providers/sendspin_zigbee_visualizer:/app/venv/lib/python3.14/site-packages/music_assistant/providers/sendspin_zigbee_visualizer:ro
   ```

3. From the directory containing your Compose file, run `docker compose up -d music-assistant` using your service name. Recreating the service applies the new mount and interrupts playback briefly.
4. Open **Settings → Plugins → Add a plugin** and choose **Sendspin Zigbee Visualizer**. [Choose your first lamp](../README.md#try-one-lamp).

### Podman Quadlet

Run the same path check with `podman exec` in the account that owns the Music Assistant container. For a system service, use `sudo podman exec`. Add the following line under the existing `[Container]` section, or include the section header in a drop-in. Substitute the host and container paths you verified.

```ini
[Container]
Volume=/opt/sendspin-zigbee-visualizer/providers/sendspin_zigbee_visualizer:/app/venv/lib/python3.14/site-packages/music_assistant/providers/sendspin_zigbee_visualizer:ro
```

For a system Quadlet named `ha-music-assistant.container`, run the following commands. Replace the service name if your Quadlet has a different name. For a rootless service, use `systemctl --user` in place of `sudo systemctl`.

```sh
sudo systemctl daemon-reload
sudo systemctl restart ha-music-assistant.service
sudo systemctl is-active ha-music-assistant.service
```

After Music Assistant starts, [add the plugin and group the light player](../README.md#try-one-lamp).

### Music Assistant development server

If you run Music Assistant from a source checkout in development mode, add `--dev-providers-dir /absolute/path/to/sendspin-zigbee-visualizer/providers` to your server launch arguments. Music Assistant scans that directory for provider folders. Restart the development server and [configure one lamp](../README.md#try-one-lamp).

## Update or remove a manual installation

**To update**, stop playback and record the working commit. In your source checkout, run `git fetch origin integrated-provider`, review the changes with `git diff HEAD..origin/integrated-provider -- providers`, then run `git merge --ff-only origin/integrated-provider`. If you copied the files to a separate directory, replace the contents of that directory with the complete provider from the new revision. Include the manifest and English settings file. Restart Music Assistant and test one lamp. Music Assistant stores your configuration in its data directory.

A source mount follows the files on the host. Updating the Music Assistant image alone leaves the mounted source at the version you installed. Check the Python directory again after a server upgrade. If a mounted directory has been replaced or its destination has changed, recreate the container to apply the correct mount.

**To roll back**, stop playback. In a clean, dedicated checkout, run `git switch --detach SAVED_COMMIT`. Replace `SAVED_COMMIT` with the commit ID you recorded. Update any separate copy and restart Music Assistant. Run `git switch integrated-provider` to resume following the development branch later.

**To uninstall**, stop playback and let the lamps settle. Remove the light player from the group, then remove the plugin under **Settings → Plugins**. Remove the source mount or development flag and recreate the container or restart the server. The lamps remain paired with ZHA.

## Migrate from the standalone visualizer

The [v0.5.1 service and companion](https://github.com/abhinavnatarajan/sendspin-zigbee-visualizer/blob/v0.5.1/README.md) used a separate container, a shared token and a paired Sendspin client. The integrated plugin uses the same provider identifier. Plan a single cutover to prevent both versions from sending commands to the same lamps.

1. Record your selected entities, colour and brightness controls, timing and Ziggurat address. Save the old provider files, service data, pairing identity, mount configuration and update policy until you have tested the new setup.
2. Stop playback and ungroup the old visualizer. Stop its container and the companion updater, including any scheduled job that could copy the old files back. For a Quadlet installation, remove the standalone Quadlet from the active search path and reload systemd.
3. Replace the companion mount with the entire integrated provider directory. Remove the old settings-token mount from Music Assistant. Recreate or restart Music Assistant to load the new provider.
4. Open the existing plugin instance, or add it if necessary. Re-enter the saved settings. The integrated provider starts with an empty light selection. Group the **new** light player with the audio player. The new light player registers with Sendspin automatically.
5. Test playback, stop and verify restoration. Once you are satisfied, retire the old service data, shared token and updater files.

If you need the standalone version again, stop playback, restore the previous provider files and token mount, recreate Music Assistant and start the original service with its saved data. Restore the updater schedule if you used one.

## Data and access

- **Music Assistant** stores your plugin settings, including selected entity IDs and the Ziggurat address. Music Assistant gives the plugin spectrum, onset and beat data for the grouped player inside the server.
- **Home Assistant** supplies the list of ZHA devices and the states of ZHA light entities. The plugin needs this information to populate the picker and resolve addresses and starting colours at playback. The plugin uses Music Assistant's existing Home Assistant credentials.
- **Ziggurat** receives Zigbee addresses, state requests, lamp commands and restoration commands for the selected lights. The plugin talks to Ziggurat directly. Keep the WebSocket private and restrict access to trusted clients. Anyone with access to that socket can potentially control Zigbee devices.
- **Logs** can include light entity IDs, selected protocols and endpoints. The plugin has no external analytics service. Review logs before posting them to a public issue.

[Return to the first playback steps](../README.md#try-one-lamp)
