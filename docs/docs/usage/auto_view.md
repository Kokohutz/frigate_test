---
id: auto_view
title: Auto View
---

import NavPath from "@site/src/components/NavPath";

The **auto view** shows all your cameras on one screen, and brings a camera to the front when something happens there. It is made for screens that nobody operates, such as a tablet at the wall, a TV, or a second monitor.

## Open the auto view

- **On a computer**, use the button in the lower right corner of the Live page, or press `Ctrl+K` and search for "Auto view".
- **On a tablet**, use the button at the top of the Live page.
- **On a phone**, open the menu with the gear. **Auto view** is under **Features**.

The page also has its own address, `https://<frigate_host>:8971/auto-view`, which you can set as the start page of a tablet. To show only the cameras of a [camera group](/usage/live#switching-dashboards-and-camera-groups), add the name of the group, like `/auto-view?group=outdoor`.

## What comes to the front

| What happens                     | What you see                                                                      |
| -------------------------------- | --------------------------------------------------------------------------------- |
| Nothing                          | All cameras at a similar size, and below them what was the last thing.            |
| Somebody or something shows up   | That camera comes to the front, and tells who or what is there, and for how long. |
| Something happens elsewhere, too | Up to four cameras are in front, or two on a phone.                               |
| It's over                        | The camera stays in front for 10 more seconds, because people often come back.    |

The other cameras are still on the screen, only smaller.

- **Alerts go first.** Detections only come to the front while there is no alert. What is an alert and what is a detection depends on your [review settings](/configuration/review#alerts-and-detections).
- **[What's unusual](/usage/unusual) goes before other alerts**, even if it's only a detection. The picture tells the reason, such as "Unusual time".
- **The latest goes first** if there is more than fits on the screen. Each camera stays for at least 5 seconds, so that you can follow what happens on a busy day.
- **Parked cars make room.** Vehicles and things only count while they move. People and animals also count while they stand still, for up to a minute.
- **Sounds count as well**, such as a bark or a scream, if [audio detection](/configuration/audio_detectors) is on for a camera. So does what [another system reports to Frigate](/configuration/review#categorizing-manual-events), such as a doorbell.

## How much detail you see {#detail}

The small cameras play their small stream, the one for finding objects, like [on the dashboard](/configuration/live#4k-cameras). A camera that comes to the front starts with that one, too. As soon as the stream with the most detail plays, which is the first in the list of live streams, it takes over without a gap. When the camera goes back, it gets its small stream again.

A camera keeps its small stream in front as well if

- you have chosen a stream for it in the [streaming settings](/usage/live#streaming-settings-and-the-right-click-menu) of the group. The auto view always keeps to that.
- the browser is set to save data.
- this device or its connection can't play the large one. The auto view tries again after a minute, and then less and less often. If the browser can't play that kind of video at all, such as H.265 in some browsers, it leaves it at that.

If you have turned on [60 FPS](/configuration/smooth_motion) on this device, a camera is made smooth while it's the only one in front. What [auto zoom](#settings) enlarges is [drawn sharper](/usage/zoom#sharper) if the device has a GPU for that.

## Use the auto view

- **Tap a small camera** to bring it to the front yourself. After two minutes without a touch, it goes back by itself. **Back to automatic** or `Esc` do the same at once.
- **Select the name in a large picture** to open that camera with all its controls.
- **Select the line at the bottom** that tells what was the last thing to open it in Review.
- **Press `f`**, or use the button, to fill the whole screen.

The buttons in the lower right corner disappear after a few seconds. Touch the screen or move the mouse to get them back.

## Settings

The button with the sliders opens the settings. They apply to the user who is logged in, on this device only.

| Setting               | What it does                                                                                                                                                                                                          |
| --------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Cameras               | Shows all cameras, or only those of a group. This is only there if you have groups.                                                                                                                                   |
| While nothing happens | Shows all cameras, or a dark screen with a clock. The dark screen suits a bedroom or a hallway, and plays no video. It wakes up when something happens, or when you touch it.                                         |
| Bring to the front    | Alerts and detections, or alerts only.                                                                                                                                                                                |
| Auto zoom             | Zooms in on what moves in the cameras in front. This device finds it in the picture itself, as described in [Auto zoom](/configuration/browser_detection#auto-zoom). Turn it off on an old tablet that gets too slow. |
| Sound                 | Plays a soft chime when a camera comes to the front, at most every 10 seconds.                                                                                                                                        |

## Set up a screen at the wall

1. **Create a user for the screen** in <NavPath path="Settings > Users > Users" />, with the role **viewer**. Then nobody can change anything there. With a [custom role](/configuration/authentication#custom-roles-and-camera-access), the screen only gets the cameras that every guest may see.
2. **Open the page over HTTPS**, on port `8971` or through your reverse proxy. Then the screen stays on, and the device can use its GPU for auto zoom. Without HTTPS, somebody has to touch the page each time it has loaded to keep the screen on.
3. **Choose the settings.** Browsers only let a page play sounds after somebody has touched it. **Allow sound** appears if that's the case.
4. **Fill the screen.** iPhones can't do that with a web page. On phones and tablets, you can also [install Frigate as an app](/configuration/pwa), which has no address bar.

After that, the screen looks after itself:

- It stays logged in as long as the page is open.
- When Frigate restarts or the network is gone, it tells since when there is no connection, and goes on as soon as Frigate is back.
- After an update of Frigate, it loads the new version at the next quiet moment.
- If the video of a camera fails, it shows a simpler one, and tries again after a minute.

## What it costs

The auto view plays the cameras like the Live page does. While nothing moves in front of a camera, it only gets a new picture about once a minute, and the video starts when something moves. So a screen that is on all day asks little of the server.

Only the cameras in front ask for their large stream, so at most four at a time, or two on a phone. The server passes it on as it comes from the camera, which takes little of its CPU, but more of the network. On a slow connection, choose the small stream in the [streaming settings](/usage/live#streaming-settings-and-the-right-click-menu) of a group, and show that group.

If you have set a camera to continuous streaming there, its video plays all the time here as well.
