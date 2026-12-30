# Tune the lights to the music

[Back to the user guide](../README.md) · [Troubleshooting](troubleshooting.md)

Start with one lamp and a track you know well. Turn the lamp on, pick a colour and set a comfortable brightness before playback. A coloured lamp near 40% makes it easy to see both the rise and the fall. Open **Settings → Plugins → Sendspin Zigbee Visualizer** while the light player is in the playing group.

## Three starting points

Try changing one setting at a time. Listen for a few bars before adjusting again. These examples use the same beat detection as the defaults.

| Effect | Attack | Release | Release curve | Brightness variation |
| --- | ---: | ---: | --- | ---: |
| Smooth movement between kicks | 8% | 90% | S-curve | ±6 points |
| A short, distinct accent | 2% | 45% | Exponential | ±10 points |
| A glow that carries into the next beat | 10% | 120% | Accelerating exponential | ±4 points |

If only the brightness feels too busy, first reduce **Brightness variation**. A longer release helps bridge the gaps between hits. If colour changes are distracting, reduce **Colour angle variation** separately.

## What starts a pulse?

The visualizer uses three signals that Music Assistant supplies through Sendspin.

- **Onsets** mark sudden increases in sound energy. A kick drum can brighten all the lamps at once. A snare between kicks can also start a pulse.
- **Spectrum** describes the energy in different frequency ranges. With one lamp, the plugin uses the whole requested range. With multiple lamps, it divides the lower part of the spectrum into bands. Each lamp responds to changes in its own band, so two lamps can move differently. Music Assistant supplies the lamp order. The first lamp gets the lowest frequencies. Each additional lamp responds to a higher range.
- **Scheduled beats** give the plugin the time between beats. The gap between beats sets the length of each pulse. The colour pattern advances on each scheduled beat. If the audio stays quiet on a scheduled beat, the lamp stays at its quiet level. The plugin uses onset timing for colour movement if the schedule is missing.

To hear the difference between a beat and an onset, play a track with a steady kick and a snare that falls between kicks. A light can respond to both sounds even though the tempo stays constant. Brief bursts can also come from the high frequencies in a single lamp's full spectrum.

## Attack and release

Each pulse has a rise (**attack**) and a fade (**release**). Both controls use a percentage of one beat. At any tempo a value of 50% lasts half a beat. The attack rises fastest at the beginning and eases into its peak. The release curve controls the shape of the fade.

| Control | Range | Default | When to change it |
| --- | --- | --- | --- |
| Attack | 0–100% | 6% | Raise the value to soften a sharp flash. Set it to 0 to reach the target on the first rendered frame. |
| Release | 1–200% | 80% | Raise the value to keep lamps bright between hits. Shorten the fade if successive hits blend together. |
| Release curve | Five choices | Accelerating exponential | Choose how quickly the lamp gives up brightness during the fade. |

For a track at a steady tempo, multiply the beat length in milliseconds by the setting divided by 100. One beat lasts 60,000 milliseconds divided by the tempo in beats per minute (BPM).

| Tempo | Beat length | Attack at 6% | Release at 80% | Time from the hit to the end of the pulse |
| ---: | ---: | ---: | ---: | ---: |
| 80 BPM | 750 ms | 45 ms | 600 ms | 645 ms |
| 120 BPM | 500 ms | 30 ms | 400 ms | 430 ms |
| 180 BPM | 333 ms | 20 ms | 267 ms | 287 ms |

**Release starts at the peak.** For example, 10% attack and 90% release use exactly one beat. A 120% release can still be in progress at the next beat. Each lamp follows one pulse at a time. A stronger hit during a fade starts a new rise from the current level. A weaker hit below the current level lets the fade continue. During the rise, a stronger hit can raise the target while keeping the original peak time.

The plugin reads the gap between the current beat and the next scheduled beat. It accepts intervals of 250–1,500 ms (40–240 BPM). It can reuse the last interval for one beat when the schedule ends. In the absence of a usable interval the plugin uses 500 ms per beat, so your percentages still work. A change to timing or curve takes effect on the next new pulse. The current pulse keeps its timing and shape.

### Pick a release curve

The quiet level is the lowest brightness the pulse can reach. The table shows how much of the rise **above that quiet level** remains during the fade. For example, if the lamp peaks at 50% and would settle at 30%, halfway through a linear release the lamp is at 40%. All five curves reach the quiet level at the chosen release time unless a new hit interrupts them.

| Curve | How the fade looks | After ¼ | Halfway | After ¾ |
| --- | --- | ---: | ---: | ---: |
| Accelerating exponential (default) | The lamp stays bright, then falls faster near the end. Try this for a pronounced pumping effect. | 90% | 73% | 46% |
| Exponential | The lamp drops quickly and spends the rest of the fade near the quiet level. This separates successive hits. | 54% | 27% | 10% |
| Linear | The lamp fades at a steady rate. Use this as a reference. | 75% | 50% | 25% |
| Two-stage | A quick initial dip gives way to a slower tail. This keeps the initial hit distinct while softening the last part of the fade. | 37% | 19% | 8% |
| S-curve | The fade starts and ends gently. Most of the change happens in the middle. Try this if the end of the fade looks abrupt. | 84% | 50% | 16% |

The lamp's hardware and Zigbee connection affect how many intermediate levels you see. A short attack may complete between two radio updates. A group of standard lamps shares a limited number of commands per second, so changes of a few milliseconds can be hard to see.

## Brightness and colour

Music Assistant reads the starting colour and brightness of each selected lamp through Home Assistant when the lighting session begins. To capture a different starting scene, stop playback, set the lamps in Home Assistant and start playing again. Avoid running another lighting effect on those lamps during playback.

| Control | Range | Default | What you will see |
| --- | --- | --- | --- |
| Brightness variation | 0–100 points | ±10 points | Sets how far brightness can move above and below the starting value. At 40%, a variation of 10 gives a quiet level of 30% and a maximum of 50%. Set to 0 to keep brightness steady. |
| Master brightness | 0–100% | 100% | Scales the whole range after the plugin limits the level to 0–100%. A master setting of 50% turns the 30–50% example into 15–25%. |
| Colour angle variation | 0–180° | ±15° | Moves the colour around the colour wheel on both sides of the starting shade. Small values keep the palette close to the colour you chose. |
| Lightness variation | 0–100 points | ±0 points | Changes the mix of red, green and blue used to make a colour appear lighter or darker. The brightness controls still determine the output level. |
| Chroma variation | 0–100% | ±0% | Varies the intensity of the starting colour. A value of 50% lets the colour move between half and one and a half times its original intensity, within the lamp's limits. |

A neutral white lamp will pulse in brightness while staying white. Choose a colour before playback if you want visible colour movement. If Home Assistant reports no usable RGB value, the plugin starts from white. If the brightness reading is missing, the plugin assumes about 50%.

Colour motion advances gradually with time and steps forward with beats. Lamps start at different points in the motion. The plugin keeps the colour near each lamp's starting shade and reduces colour intensity when the requested colour goes outside the range it can represent.

## Line up the lamps with the speaker

**Light output lead** ranges from 0 to 3,000 ms and defaults to 20 ms. The plugin sends commands early to compensate for the time the lamp takes to show the change. The lead applies to the whole selection.

1. Use a single lamp, set Attack to 0% temporarily and listen to a track with a distinct kick.
2. If the lamp flashes **late**, raise the lead by 10–20 ms at a time. If it flashes **early**, reduce the lead. Leave a few beats between adjustments.
3. Restore your preferred attack and add the other lamps. If one lamp lags while another is on time, [check the control method and network load](troubleshooting.md#the-lights-lag-or-move-in-steps).

Sendspin can supply only the frames it has already buffered. A very large lead can put the visualizer ahead of the available data. Return to 20 ms if the lamps freeze or stop responding after a timing change.

## Which settings can I change during playback?

- **Lights** starts empty. Each selection change releases the current lamps, reads the new selection and starts a new session. Clearing the selection stops all lighting output.
- **Colour, brightness, lead and pulse controls** apply during playback. Music Assistant keeps the saved settings across restarts. Attack, release and curve edits apply when a new pulse starts.
- **Ziggurat WebSocket URL** sets the connection for the provider. Stop playback before changing the address. Save the setting and allow Music Assistant to reload the plugin before trying playback again. See [network examples](installation.md#choose-the-ziggurat-address).
