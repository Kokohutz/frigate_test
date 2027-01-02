---
id: live
title: Live View
---

import NavPath from "@site/src/components/NavPath";

**Live view** is Frigate's real-time dashboard and the page you land on by default. It shows all of your cameras at a glance, streams your most recent alerts across the top, and lets you open any camera in a full-resolution single-camera view with audio, two-way talk, PTZ, and on-demand recording controls.

This page describes how to _use_ the Live view. For how to _configure_ live streaming (go2rtc, stream selection, smart streaming, WebRTC, and audio), see the [Live View configuration](/configuration/live) docs.

## The dashboard at a glance

The default **All Cameras** dashboard shows every camera, with a filmstrip of recent **alerts** scrolling across the top. Clicking an alert opens it in [Review](/usage/review); if you [tick off what you've watched](/usage/review#marking-items-as-reviewed), each card also has a check button that takes it off the dashboard. Only **alerts** appear in the filmstrip. To suppress a label or zone from showing there, configure it as a detection instead (see [Alerts and Detections](/configuration/review#alerts-and-detections)).

By default Frigate uses **smart streaming**: a camera's image updates roughly once per minute while nothing is happening, and switches to a full live stream the moment activity is detected. This conserves bandwidth and resources. You can change this for each camera when using a camera group (see [Streaming settings](#streaming-settings-and-the-right-click-menu) below), and the behavior is explained in detail under [Live view technologies](/configuration/live#live-view-technologies).

On mobile, a toggle in the header switches between a **grid** layout and a single-column **list** layout. On desktop a **fullscreen** button is available in the lower-right corner.

## Switching dashboards and camera groups

The icon rail (top-left on desktop, a horizontal strip on mobile) switches between dashboards:

- The **home** icon is the **All Cameras** dashboard, which shows every camera enabled for the dashboard.
- Each **camera group** you create appears as its own icon. Selecting a group shows only that group's cameras.

Camera groups are useful for organizing cameras by location (for example, _Front of House_ or _Backyard_) and for giving each group its own dashboard layout and camera streaming preferences.

You can also view [Birdseye](/configuration/birdseye) on the dashboard, or open it directly at `http://<frigate_host>:5000/#birdseye`. Clicking a camera inside the Birdseye view jumps to that camera's live feed.

## A screen that nobody operates

For a tablet at the wall or a TV, there is the [auto view](/usage/auto_view). It shows all cameras, and brings a camera to the front when something happens there.

## Creating and editing camera groups

Admins can manage groups from the pencil icon next to the group rail, which opens the **Camera Groups** dialog. From there you can add a group, or edit and delete existing ones. When creating a group you choose:

- a **Name** (spaces are converted to underscores),
- the **cameras** to include (each camera has a toggle and a gear that opens its [streaming settings](#streaming-settings-and-the-right-click-menu)), and
- an **icon** used for the group's button in the rail.

Deleting a group also clears any custom layout you saved for it.

## Rearranging a camera group layout

On desktop and tablet, each camera group has its own freely-arrangeable grid. Enter **Edit Layout** mode from the layout button in the lower-right corner: camera tiles gain a drag handle and corner resize handles. Drag a tile to reposition it and drag a corner to resize it (the aspect ratio is preserved). Exit edit mode to save. The layout is stored in your browser per device, so each device can have its own arrangement, and layouts can be exported to a file and imported on another device.

The default **All Cameras** dashboard is not manually arrangeable. It automatically sizes tiles based on each camera's aspect ratio (wide cameras span two columns, tall cameras span two rows).

## Reading the tile indicators

Each camera tile surfaces its current state with a few overlays:

- A **pulsing red dot** in the corner means **motion is currently detected** on that camera.
- A **red outline** around the tile means an **active tracked object** is on that camera.
- A small **label chip** lists the object types currently detected (for example, _Person_, _Car_).
- **What can be heard** is next to it for 15 seconds (for example, _Barking Dog_), in red if it's an alarm. See [Sounds](/usage/sounds).
- A **camera-name label** appears when you have enabled always-on camera names, or when a camera is offline or disabled.
- A **Stream Offline** or **Camera is off** placeholder appears when no frames are being received or the camera has been turned off.

You can optionally overlay live streaming statistics (stream type, bandwidth, latency, and frame counts) on a tile to diagnose playback issues.

## Streaming settings and the right-click menu

Right-clicking (or long-pressing) a camera tile opens a context menu with quick controls: an **audio volume** control for streams that support audio, **Mute / Unmute all cameras**, **show or hide streaming statistics**, the **debug view**, **notification** options, and, for admins, turning the camera on or off. If the audio control doesn't appear, see [Audio Support](/configuration/live#audio-support). Audio requires go2rtc configured with a compatible codec.

A **Low-bandwidth mode** notice may also appear in the context menu with a **Reset** option when Frigate has fallen back to the lower-quality jsmpeg stream. Frigate tries the better stream again by itself later. See the [Live view FAQ](/configuration/live#live-view-faq) for why this happens.

For non-default groups, the context menu also exposes **Streaming Settings** for that camera, which let you choose:

- the **stream** to display (the dropdown lists the streams you configured under [`live -> streams`](/configuration/live#setting-streams-for-live-ui), and indicates whether audio is available),
- the **streaming method**: **No Streaming**, **Smart Streaming** (recommended), or **Continuous Streaming** (higher bandwidth), and
- **compatibility mode**, for devices that have trouble rendering the default player.

These settings are saved per group and per device in your browser, not in your config file, and can be exported to a file and imported on another device.

## The single-camera view

Clicking a camera tile opens its full-resolution single-camera view. The top bar provides:

- **Back** (also the `Esc` key) to return to the dashboard,
- **History** to jump to the [recordings](/usage/history) for this camera, starting about 30 seconds in the past,
- **Paths** to see [where people and vehicles moved](/usage/paths) in front of this camera,
- **Fullscreen** and **Picture-in-Picture** (if supported by your browser),
- **Camera remote** to [move the camera and talk through it](#ptz-controls), if it can do that, and
- **Camera audio muting** (the speaker button; keyboard shortcut `m`).

You can pinch or scroll to [zoom in](/usage/zoom), and your device draws that part sharper. A **settings** gear provides a **stream** selector (with audio and two-way-talk availability indicators), **Play in background**, **Show stats**, and a **Debug view** that overlays Frigate's detection regions and bounding boxes.

:::tip

Two-way talk and camera audio have specific codec and port requirements. See [Audio Support](/configuration/live#audio-support) and [WebRTC](/configuration/live#webrtc-extra-configuration) for setup details.

:::

## Camera controls

Admins get a row of toggles in the single-camera view (a settings drawer on mobile) to turn camera features on and off in real time:

- **Camera** on/off,
- **Object detection**,
- **Recording** (only available when recording is enabled in the camera's config),
- **Snapshots**,
- **Audio detection**,
- **Live audio transcription** (when audio detection is enabled), and
- **Autotracking** (for [autotracking-capable PTZ cameras](/configuration/autotracking)).

These toggles change runtime behavior immediately. Whether a change persists across a restart depends on the feature. See the relevant configuration page.

## On-demand recording and snapshots

The single-camera view can capture footage on demand:

- **Start on-demand recording** begins a manual recording based on the camera's recording retention settings (the button pulses while active). If recording is disabled for the camera, only a snapshot is saved. Use **End on-demand recording** to stop.
- **Download instant snapshot** saves a still image of the current frame.

See [Recording](/configuration/record) and [Snapshots](/configuration/snapshots) for how retention is configured, and [Exports](/usage/exports) for keeping a clip permanently.

## Moving a camera and talking through it {#ptz-controls}

The remote of a camera is on its live picture, or below it on a phone. It only has the buttons for what the camera can do. The button with the remote in the top bar hides it and brings it back.

| What                                    | Button                                                                                                                         | Key                         |
| --------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ | --------------------------- |
| Turn the camera                         | Hold an arrow. It stops when you let go, wherever your finger or mouse is by then.                                             | Hold an arrow key           |
| Zoom                                    | Hold **+** or **−**                                                                                                            | Hold `+` or `-`             |
| Focus                                   | Hold **+** or **−** next to the focus symbol                                                                                   | Hold `Shift` and `+` or `-` |
| Go to a place that the camera has saved | **Saved places**                                                                                                               | `1` to `9`                  |
| Talk                                    | Hold **Hold to talk**, wait for **Speak now**, and let go when you're done. Tap it instead to keep talking until the next tap. | Hold `t`, or tap it         |
| Say a typed sentence                    | The round button next to **Hold to talk**                                                                                      |                             |

While you hold the button to talk, the sound of the camera is off, so that it doesn't hear itself. The button fills from the left as your microphone hears something. The video goes on as it is, whatever its format. The camera stays ready for your next sentence for 20 seconds after you let go, and then your microphone is free again.

With cameras that can move by an exact amount, there's also a button in the middle of the arrows. With it on, click a point in the picture to center the camera there, or drag a box to move and zoom to that area. Drag from the top left to the bottom right to zoom in, and the other way to zoom out.

### Typing what the camera says {#say-a-sentence}

If you can't or don't want to speak, let a voice do it: select the round button next to **Hold to talk**, type a sentence and press `Enter`. **Listen here first** plays it on your own device instead, without the camera. The sentences below the text are said with a single click.

- **The voice is made on your own device**, not on the server and not on the internet. The camera gets the finished sound the same way as that of a microphone. The first time, your device gets the voice from Frigate, which is about 24 MB.
- **It speaks English.** It can read numbers, times, dates and prices, and guesses how names are spoken. It says nothing if a text is in another script, such as Cyrillic.
- **Talking yourself always goes first.** **Hold to talk** and the `t` key stop the voice at once, and work exactly as before.
- Your microphone isn't used for it.

Admins can select **Edit** to add what they've typed to the sentences, remove some, and choose one of four voices: Edith, Iris, Otis and Danny. That's the same for all cameras and for everybody. In the configuration file it looks like this:

```yaml
speaking:
  voice: otis
  sentences:
    - Please leave the package at the door. Thank you!
    - The side door is open.
```

Think about the neighbors before you let a camera talk at night, and tell people that they are being recorded where the law asks for it.

### Turning it on

When an admin opens a camera, Frigate asks the camera over ONVIF what it can do, with the login of its video. If it can turn, zoom or play sound and that isn't set up, Frigate says so on the picture. Select **Set up** and **Turn on**, and the remote is there without a restart. If you've chosen **Not now**, use the button with the remote in the top bar instead (on a computer or tablet, or with the phone held sideways).

| What Frigate says                                          | What to do                                                                                                                                                                                              |
| ---------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| The camera wants a different login                         | Some cameras have a separate user for ONVIF, in their own settings. Enter that one. Frigate doesn't try a wrong password again by itself, because many cameras lock everybody out after a few attempts. |
| The camera doesn't answer over ONVIF                       | Turn ONVIF on in the settings or the app of the camera. TP-Link Tapo cameras need a [camera account](/configuration/cameras#tp-link-tapo) for it.                                                       |
| Password of your TP-Link account                           | Tapo cameras only let their own app talk, so Frigate needs the password that you use in that app. It's saved in the configuration file.                                                                 |
| The camera has a speaker, but only lets its own app use it | In the Tapo app, open **Me > Tapo Lab** and turn on **Third-Party Compatibility**. Restart the camera, and select **Ask again**.                                                                        |
| The camera doesn't take this password                      | Use the password of your TP-Link account, not the one of the camera account. If you've changed it, open the camera once in the Tapo app, so that it learns the new one.                                 |

Frigate can talk through cameras that offer it over ONVIF, and through those of TP-Link (Tapo and VIGI) and Hikvision that only offer it in a way of their own. If a camera is behind a VPN or firewall, its port has to be reachable: 8800 for Tapo and VIGI, and 80 for Hikvision.

Talking needs two more things: an address of Frigate that starts with `https`, as browsers don't allow the microphone otherwise, and a [WebRTC connection](/configuration/live#webrtc-extra-configuration). Without WebRTC, the button to talk is grayed out.

Everybody who may watch a camera may also move it and talk through it. To set it up by hand, see [camera PTZ controls](/configuration/cameras#setting-up-camera-ptz-controls) and [two-way talk](/configuration/live#two-way-talk).

### Finding out why there's no sound {#check-the-sound}

If you can't hear a camera, select the speaker that's crossed out in the top bar, or **Check the sound** in the settings of the live view. Frigate listens to the camera for ten seconds, and shows how loud it is while you say something near it.

| What Frigate says                     | What to do                                                                                                                                             |
| ------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| This camera has sound                 | The camera is fine. If you still can't hear it, select **Use one connection** below, as the live view needs [go2rtc](/configuration/go2rtc) for sound. |
| Sound arrives, but it's almost silent | The microphone of the camera is turned off or down. Look for it in the camera's own app.                                                               |
| This camera sends no sound            | Turn on the microphone or the recording of audio in the camera's own app. Some cameras have none.                                                      |

For continuous, automatic tracking of a moving object, see [Autotracking](/configuration/autotracking).
