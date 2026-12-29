---
id: smooth_motion
title: Smooth Motion
---

import ConfigTabs from "@site/src/components/ConfigTabs";
import TabItem from "@theme/TabItem";
import NavPath from "@site/src/components/NavPath";

Many cameras send 10 or 15 pictures per second, which looks choppy when something moves fast. Frigate can show the live view and recordings with up to 60 pictures per second. A model, [RIFE](https://github.com/hzwer/ECCV2022-RIFE), calculates the pictures in between.

**The device that shows the video does the work**, on its own GPU. Your server only sends the video, as always, and nothing leaves your network.

## Turn it on

Open a camera, or a recording, and select the **60 FPS** button:

- **On a computer**, it's at the top right of the live view, and in the bar of the player for recordings.
- **On a phone or a tablet**, it's below the picture in the live view, and in the bar of the player for recordings.

Your device remembers that. Point at the button to see how many pictures per second you get.

To turn it on for everybody whose device has a GPU, or to remove the button, open <NavPath path="Settings > System > Smooth motion" />. Everybody can still decide otherwise for their own device.

<ConfigTabs>
<TabItem value="ui">

Navigate to <NavPath path="Settings > System > Smooth motion" />.

- Set **Offer smooth motion** to on
- Set **On from the start** to on, if you want it everywhere

</TabItem>
<TabItem value="yaml">

```yaml
smooth_video:
  enabled: True
  # Optional: on for every device with a GPU, until somebody turns it off there
  by_default: False
```

</TabItem>
</ConfigTabs>

## What to know about it

- **The added pictures are calculated, not seen.** They can't show anything that the camera has missed. If a face or a license plate isn't readable, it won't be in the smooth video either, and fast or hidden things can look smeared for a moment.
- **Pause the video to see what the camera saw.** The original picture appears as soon as you do. Recordings, snapshots, downloads, and exports always stay as the camera has sent them. For a smooth video that you can download, a GPU at Modal can make a [copy of an export](modal.md#smooth-copies).
- **The live view is a little later**, by a bit more than the time between two pictures of the camera. With 10 pictures per second, that's about 0.15 seconds.
- **While nothing moves, nothing is calculated.** The same goes for a paused video, and for a tab that you don't look at.
- **On phones, it takes battery**, like a game does.

If your camera can send more pictures per second itself, that's better than any calculated one. It costs more bandwidth and storage, though.

## What a device needs

- **A GPU that the browser can use**, through WebGPU. Current versions of Chrome, Edge, and Safari have it on Windows, macOS, iOS, and most Android phones, and Firefox on some. **On Linux, most computers need [a setting](browser_detection.md#if-the-gpu-isnt-used) for it.** If it doesn't work, the message says why, and **What helps** shows what to do.
- **A secure page.** Browsers only allow it with `https`, which is port `8971`.

Frigate measures how fast the GPU is. If it's too slow for a video, it works with smaller pictures to find out what moves where, which is a bit less exact at the edges. If that's not enough either, it says so and leaves the video as it is. A stream with fewer pixels helps then.

If you also let the device [detect objects](browser_detection.md), both share its GPU.

## Where it isn't used

In the grid with all cameras, and in the [auto view](../usage/auto_view.md), videos stay as they are. Those would be too many at once for most devices.
