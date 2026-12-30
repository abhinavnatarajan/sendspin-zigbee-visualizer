# Sendspin Zigbee Visualizer

Sendspin Zigbee Visualizer makes your Zigbee lamps brighten, fade and change colour in time with music playing in Music Assistant. Choose a starting colour and brightness for each lamp. A kick drum can make the lights pulse together. A bass line can brighten one lamp more than another.

The plugin runs inside Music Assistant and adds one **light player** for all the lamps you select. Group the light player with a Sendspin speaker to choose which music the lamps follow. Your speaker continues to play the audio.

**Beta version 0.6.0** is available for [manual installation](docs/installation.md#install-the-integrated-provider) on the `integrated-provider` branch. If you use the older standalone container, see the [v0.5.1 guide](https://github.com/abhinavnatarajan/sendspin-zigbee-visualizer/blob/v0.5.1/README.md) or [migrate to the integrated plugin](docs/installation.md#migrate-from-the-standalone-visualizer).

[Installation and updates](docs/installation.md) · [Settings and examples](docs/lighting.md) · [Troubleshooting](docs/troubleshooting.md) · [Development and review](CONTRIBUTING.md)

## Will it work with my setup?

Check these four requirements before installing the plugin.

| You need | How to check |
| --- | --- |
| **Music Assistant** with Sendspin | Play a track through Music Assistant's web player. You can use the web player for the first test even if you normally listen on another speaker. |
| **Home Assistant** connected to Music Assistant | In Music Assistant, open **Settings → System → Home Assistant**. Check that Music Assistant can reach the Home Assistant server that manages the lamps. |
| **Zigbee Home Automation (ZHA)** using **Ziggurat v2** | Check which radio connection ZHA uses. The visualizer sends lighting commands through the Ziggurat server that runs your Zigbee network. |
| At least one **ZHA colour light** | In Home Assistant, check that ZHA manages the lamp and that you can change its colour and brightness. For a standard Zigbee lamp, the lamp must support XY colour commands. [Check lamp compatibility](docs/installation.md#check-your-lamps). |

**If ZHA connects directly to a USB radio**, read the [Zigbee network requirements](docs/installation.md#check-the-zigbee-network) before installing. The visualizer depends on Ziggurat for lamp control. The lamp picker lists colour lights that ZHA manages.

## Try one lamp

1. [Install the plugin](docs/installation.md#install-the-integrated-provider) and start Music Assistant.
2. In Music Assistant, open **Settings → Plugins → Add a plugin** and choose **Sendspin Zigbee Visualizer**. If you already added the plugin, open its settings.
3. Enter the **Ziggurat WebSocket URL**. Use the default `ws://127.0.0.1:9999` if Music Assistant and Ziggurat run in the same pod or both use host networking on the same computer. If they run in separate containers, see [Choosing the address](docs/installation.md#choose-the-ziggurat-address).
4. Under **Lights**, select one lamp and save. A label such as `Desk lamp (standard, endpoint 3)` tells you how the plugin will control the lamp. The plugin finds the endpoint automatically.
5. Turn the lamp on and set a colour you like at about 40% brightness. Start with modest brightness changes. Rapid light changes can be uncomfortable for people who are sensitive to flashing lights.
6. Start a track on a Sendspin audio player. In the player bar, open the **group** control for the playing speaker and add **Sendspin Zigbee Visualizer**. Look for the light in the grouping menu. Music Assistant lists audio destinations separately.

You should see the lamp brighten on musical accents and shift colour around the shade you chose. Stop playback and check that the lamp returns to its starting state. If the lamp stays still, follow the [first playback checks](docs/troubleshooting.md#the-lamp-stays-still).

## Keep control of your lights

- **Choose the starting look before playback.** The plugin reads the lamps when a lighting session starts. Lamps that are off stay off. To change the starting colour, stop playback, adjust the lamp in Home Assistant and start again.
- **Change the effect while listening.** Open the plugin settings to edit colour, brightness and timing. Changing the lamp selection ends the current lighting session and starts a new one with the selected lamps.
- **Stop the effect while music continues.** Remove the light player from the group. Clearing **Lights** also stops the effect and clears your saved selection.
- **Let the plugin restore the lamps.** When the stream ends, the plugin tries to restore the brightness and colour it read from the lamps. A lost connection or forced shutdown can interrupt restoration. Another automation that changes the same lamps during playback can also interfere. [Recover a lamp after playback](docs/troubleshooting.md#the-lamp-stays-in-the-wrong-state-after-playback).

## Tune the effect

With the defaults, a lamp that starts at **40% brightness** can move between **30% and 50%**. At 120 beats per minute, the rise takes 30 ms and the fade takes 400 ms. A stronger hit can interrupt the fade and start the next rise from the current brightness.

| If you want… | Try this first |
| --- | --- |
| A smoother pulse between kicks | Set **Attack** to 8%, **Release** to 90% and **Release curve** to **S-curve**. |
| A subtler response | Reduce **Brightness variation** from 10 to 4 points. Keep **Master brightness** at 100% to preserve the centre of the range. |
| Brightness changes with a steady colour | Set **Colour angle variation**, **Lightness variation** and **Chroma variation** to zero. |
| Colour changes with steady brightness | Start with a coloured lamp and set **Brightness variation** to zero. |
| A closer match to the speaker | Increase **Light output lead** in small steps if the lights lag. Decrease the lead if the lights react early. |

The [settings guide](docs/lighting.md) explains every control, the five release curves and how to tell a timing issue from a lamp that updates slowly.

## How the plugin uses your network

Music Assistant sends the plugin a description of the music, including the energy at different frequencies and the timing of the beat. The plugin reads Zigbee device information and light states through Music Assistant's Home Assistant connection. It opens a WebSocket to the configured Ziggurat server to read lamp settings and send Zigbee commands. Anyone who can reach an unprotected Ziggurat endpoint may be able to control devices on your network. Keep the endpoint private.

Music Assistant registers the light player and handles the Home Assistant connection. You can start without a pairing code or a separate access token. See [Data and access](docs/installation.md#data-and-access) for what the plugin reads, sends and logs.

## Support and project information

For help, follow the [troubleshooting guide](docs/troubleshooting.md) and [report a problem to the plugin maintainer](https://github.com/abhinavnatarajan/sendspin-zigbee-visualizer/issues). Include the Music Assistant version, plugin revision, lamp model and the steps that reproduce the problem. Remove credentials and device identifiers from logs before sharing them.

The project uses the [Apache License 2.0](LICENSE). [NOTICE](NOTICE) credits the upstream projects. The [contributor guide](CONTRIBUTING.md) covers the implementation, tests and release checks.
