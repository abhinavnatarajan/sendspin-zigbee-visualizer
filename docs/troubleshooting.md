# Troubleshoot Sendspin Zigbee Visualizer

[Back to the user guide](../README.md) · [Installation](installation.md) · [Lighting controls](lighting.md)

Start with one lamp. Stop playback, choose a colour and set the lamp to 40% brightness in Home Assistant. Check that the physical lamp responds. Then use the [one-lamp playback test](../README.md#try-one-lamp). Once that lamp works, add the other lamps one at a time.

## The plugin is missing from Settings

Check **Settings → Plugins** for an existing instance. Music Assistant allows one instance of Sendspin Zigbee Visualizer. To add an instance, open **Add a plugin**. An installation from source should appear there after the server starts.

If the plugin is missing, check the Music Assistant startup log for `sendspin_zigbee_visualizer`. A common cause is a mount that still points at an earlier Python version. In a container, [check the Python path](installation.md#docker-compose) and verify that the mounted directory contains `manifest.json`, `__init__.py`, `provider.py` and `renderer.py` together. Verify that Music Assistant can read all the files. Recreate the container after correcting a mount.

If the plugin still asks for a pairing code or a shared token, Music Assistant has loaded the old companion. Check for an updater that copied the companion over the new files. Follow the [standalone migration guide](installation.md#migrate-from-the-standalone-visualizer).

## The light picker is empty

Music Assistant asks Home Assistant for lamp information when you open the settings. That lookup can time out while Home Assistant is starting. The Zigbee connection to Ziggurat opens later during playback.

1. Check that Music Assistant's Home Assistant connection is online. In Home Assistant, verify that the ZHA integration owns the device and that the lamp has its own `light.*` entity.
2. Reopen the visualizer settings. If the list contains other lamps, compare the missing lamp's supported colour modes and Zigbee endpoints with a working lamp.
3. In the device's ZHA signature, look for On/Off, Level Control and Color Control together on one endpoint. When ZHA exposes multiple eligible endpoints, the entity must indicate which endpoint it controls. See [lamp requirements](installation.md#check-your-lamps).
4. If a saved lamp appears as **unavailable**, check whether its entity ID changed or the device left the network. Remove stale selections and select the current entity. An unavailable lamp can prevent the entire session from starting.

## The lamp stays still

Work through these checks in order.

1. **Power.** The lamp needs power at the wall and must be on in Home Assistant when playback starts. After turning on a previously skipped lamp, restart playback or reselect the lamp.
2. **Audio source.** Start a track in the Music Assistant web player. Confirm that you hear audio. Open the playing speaker's group menu and add the light player. Music playing directly on an ungrouped speaker gives the plugin no stream to follow.
3. **Selection.** Check the plugin's **Lights** list. Select just one entity for the test. Remove duplicate entities for the same physical lamp and remove unavailable lamps.
4. **Output.** Start with **Master brightness** at 100%, **Brightness variation** at 10 points and **Light output lead** at 20 ms. Choose a saturated colour for the first test. Neutral white will stay neutral.
5. **Ziggurat connection.** Check the [Ziggurat URL](installation.md#choose-the-ziggurat-address) and inspect the [Music Assistant log](#read-the-server-log). If the picker works but the session fails, the direct connection from Music Assistant to Ziggurat still needs checking.

## The speaker plays but I cannot group the lights

A light player appears in the grouping controls of a compatible Sendspin audio player. The light player cannot start an audio stream by itself. Open the group menu from the **playing** speaker or group in the player bar. Try the Music Assistant web player with Sendspin active to isolate speaker compatibility. If the web player works, check that the original speaker is playing through its Sendspin connection.

## The lights lag or move in steps

If the lights move smoothly but always look late, adjust the timing. If they skip parts of the fade, test whether fewer lamps give smoother results.

- Check the routing label in **Lights**. The plugin sends up to 12 lighting commands per second across all standard lamps combined. A single lamp may need two commands to change both brightness and colour. Entertainment lamps can share faster updates through one lamp that forwards the stream.
- Compare one lamp with the full selection. If one lamp looks smoother, reduce the number of standard lamps, set the colour variations to zero to test brightness alone, or try a longer attack and release.
- If all lamps move smoothly but consistently lag, [adjust Light output lead](lighting.md#line-up-the-lamps-with-the-speaker). Reduce the lead if lamps move ahead of the speaker.
- If a single flash produces several visible changes, reduce brightness variation, try a longer release and choose **S-curve**. A snare between kicks can trigger a second pulse. [How the plugin decides when to brighten](lighting.md#what-starts-a-pulse).

## One lamp blocks the group

A missing lamp, an ambiguous endpoint, an address conflict or a failed state read can stop a session for every selected lamp. The plugin needs the starting state to restore the lights afterwards. A standard lamp that advertises colour control but rejects XY commands can fail this check.

Clear the selection, select one working lamp, and add lamps one by one. Stop any other streaming application using a selected lamp. If a lamp has just rejoined ZHA, wait for Home Assistant to update its address. Check the log for a successful retry before changing settings again.

## The lamp stays in the wrong state after playback

1. Stop playback or ungroup the light player and wait a few seconds. The plugin attempts to restore the lamp settings that it read at the start of the session.
2. Check that Ziggurat and the lamp are reachable. Look for restoration errors or a missing acknowledgement in the server log. If another application took control of the lamp, stop that stream before testing again.
3. Use Home Assistant to restore the lamp manually or activate a saved scene. A forced shutdown, power loss or network failure can prevent the restoration commands from reaching the lamp.
4. For the next test, pause automations that adjust the same lights. If an automation changes the colour during playback, the plugin may restore the earlier colour when playback stops.

## Read the server log

Use Music Assistant's server logs, or open the logs of the container running Music Assistant. For example, run one of the following commands on the server and reproduce the problem. Replace the container or unit name with your own. Press Ctrl+C to stop watching.

```sh
# Docker
docker logs --since 5m --follow music-assistant
```

```sh
# System Quadlet
sudo journalctl -fu ha-music-assistant.service --since '5 min ago'
```

Search for `sendspin_zigbee_visualizer`. The log level determines which messages you see. Enable debug logging for the plugin briefly if you need to diagnose discovery, then return to the previous log level.

| Log message or clue | What it tells you | What to check |
| --- | --- | --- |
| ZHA discovery unavailable | The plugin could not fetch the list within the settings timeout. | Check the Home Assistant connection and reopen settings. |
| Lighting session failed | A device check, network connection or command failed. The plugin will retry during the active stream, with delays up to 30 seconds. | Check the exception type and the preceding log lines. Try one reachable lamp. |
| Missing Ziggurat Hello or expected protocol v2 | The WebSocket peer did not send the expected Ziggurat greeting. | Verify the server, protocol version, port and any reverse proxy in the path. |
| Zigbee stack not configured | Ziggurat is reachable but the Zigbee network is not ready. | Wait for ZHA to connect and confirm ordinary lamp control in Home Assistant. |
| Zigbee lamp routing | The plugin resolved each selected lamp and recorded the control method or the off state. | Compare the reported endpoint and method with the picker. |
| Spectrum stalled | Sendspin stopped supplying fresh spectrum data. The plugin releases the lamps. | Check the playing group and the audio source. Reset any unusually large output lead. |
| Visualizer stopped | The summary counts the spectrum frames, onsets, beats and lighting frames for the session. | A zero beat count can be normal. If the spectrum count is zero, check the audio stream and grouping first. |
| Restore failed or unacknowledged | A lamp may still be showing the last effect. | Check the lamp in person, then follow the [restoration steps](#the-lamp-stays-in-the-wrong-state-after-playback). |

## Report a problem

[Open a plugin issue](https://github.com/abhinavnatarajan/sendspin-zigbee-visualizer/issues/new) with the following details. The community maintainer supports this plugin. Reports about lamp behaviour are most useful when the maintainer can reproduce them with one lamp.

- Music Assistant version, plugin tag or commit, installation method and Ziggurat version.
- Lamp manufacturer and model, protocol and endpoint from the picker, and the number of lamps in the selection.
- Audio player type, starting colour and brightness, settings you changed, and the steps that reproduce the behaviour.
- What you expected, what you saw and whether the lamp returned to its starting state.
- A short log excerpt covering group creation, playback and stop. Redact credentials, URLs containing secrets, home addresses, entity names, Zigbee identifiers and personal listening details. Keep timestamps and error types. Avoid uploading the server configuration or a Zigbee network backup.

[Back to the user guide](../README.md)
