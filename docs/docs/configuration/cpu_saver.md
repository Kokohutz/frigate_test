---
id: cpu_saver
title: CPU Saver
---

import ConfigTabs from "@site/src/components/ConfigTabs";
import TabItem from "@theme/TabItem";
import NavPath from "@site/src/components/NavPath";

The CPU saver makes object detection light enough to run on a small system without a GPU, a Coral, or another accelerator. It also saves most of the work of decoding the video while nothing moves, and [while somebody watches](#while-watching). It is on by default for every camera whose model runs on the CPU. All other cameras only [rest](#resting-while-nothing-moves).

## How it works

Without it, Frigate runs the model on every moving object and every area with motion, in every frame, each time on an image of the same size. Most of those runs only repeat the previous answer. With the CPU saver, Frigate:

- **looks only where something changed.** A person who stands still, or a parked car, is only checked now and then until something moves there.
- **looks at no more than it needs to.** An image is fitted to each object, and enlarged where the object is small, so that the model sees it at the size it recognizes best. In the tests below, half of the looks needed a quarter of the usual pixels or less.
- **gives up on movement that is never anything.** Where a tree or a flag keeps moving and nothing is ever found, it checks less and less often, down to once per [longest delay](#settings). New movement anywhere else is still checked right away.
- **takes a second look** when an object that should be there isn't found, before the object counts as gone.
- **rests while nothing moves**, and only decodes a small part of the video then. See [Resting while nothing moves](#resting-while-nothing-moves).

It also uses a lighter version of the default CPU model. That has the same training, but is stored in a form that current CPUs calculate faster, and it accepts images of any size.

## How much it saves

These are the results for a street scene at 5 frames per second, with several people walking through the picture all the time, and for darker, windier, and larger or smaller variants of it:

|                                                        | Without    | With the CPU saver |
| ------------------------------------------------------ | ---------- | ------------------ |
| Full size images the model looks at per frame          | 2.5 to 6.3 | 1.3 to 2.1         |
| CPU time for the model, recent CPU (Intel N100 class)  | 100%       | 12 to 24%          |
| CPU time for the model, older CPU (AVX2 or SSE4)       | 100%       | 25 to 50%          |
| Share of the time that people in the picture are found | 90 to 97%  | 90 to 97%          |

Both columns use the default CPU model. The CPU times were measured on a server that was limited to the instructions these CPUs have, so expect yours to differ somewhat. A camera with less going on saves more.

This is only about the detection. Decoding the video takes its own share of the CPU, which is often the larger one after this. How much of that the CPU saver avoids depends on how much is going on, see [below](#resting-while-nothing-moves).

To see what it does on your system, look at <NavPath path="Settings > Global configuration > Object detection" /> or at the cameras in <NavPath path="System > Cameras" />. Both show how much detection work was avoided over the last few minutes.

:::note

The detections per second in the system metrics count every look as one, no matter how small it is. They can go up while the CPU usage goes down.

:::

## Resting while nothing moves

A camera sends a complete picture once in a while, and in between only what changed since then. Showing a picture from in between takes all the work of the ones before it, but a complete picture can be decoded on its own. So while nothing new moves, Frigate decodes nothing but the complete pictures, one per [longest delay](#settings), and checks whether anything changed.

As soon as something did, the camera wakes up. Frigate then goes back and looks at everything since the last complete picture, so it still sees where somebody came from. The camera rests again once nothing new has moved for a few seconds. What only stands around doesn't keep it awake, even if the model isn't always sure about it, such as a coat on a rack. Recordings are not affected, they always contain the whole video.

Cameras do this no matter what their model runs on, so an accelerator or a GPU has quiet times as well.

| Video used for detection        | CPU time while resting, with a complete picture every second | Every two seconds |
| ------------------------------- | ------------------------------------------------------------ | ----------------- |
| 640x360, 15 frames per second   | 54%                                                          | 30%               |
| 1280x720, 15 frames per second  | 39%                                                          | 18%               |
| 1920x1080, 25 frames per second | 33%                                                          | 17%               |

This is the CPU time to receive and decode the video, compared to what it takes while something moves. With one camera of each kind, and somebody walking through one of the pictures a sixth of the time, all of Frigate took 10% of a core of the test server instead of 25%, with everything being recorded.

### What a camera needs for that

- **A complete picture at least once per longest delay.** Set the _I-frame interval_ (also called keyframe interval) in the settings of your camera to its frame rate, for example to 15 at 15 frames per second. That makes one per second, which is [best for the live view](./live.md#camera-settings-recommendations) too. If your camera only offers two seconds, set the longest delay to 2.
- **A stream that the CPU can decode.** Frigate only leaves streams to the GPU that [take too much CPU time](./hardware_acceleration_video.md#small-streams), and cameras with those can't rest. If your camera offers a smaller stream, use that one for detection.
- **No autotracking**, which needs every picture, and **no ffmpeg arguments of your own** for decoding or for the detect output.

<NavPath path="Settings > Camera configuration > Object detection" /> shows for each camera how much of the time it rested, or what keeps it from that.

### What to expect

- Somebody who comes into the picture is noticed up to one longest delay later than otherwise. Many cameras send more data as soon as something moves. Where that is the case, Frigate looks right away.
- Something that crosses the picture between two complete pictures, in less than a second, can be missed if the camera doesn't send noticeably more data for it.
- A camera stays awake while somebody watches it in Birdseye, in the debug view, or live with jsmpeg. The other ways to watch live don't need Frigate to decode the video.

## Resting while somebody watches {#while-watching}

A phone or computer that shows a camera live has to decode its video anyway, and [finds the objects in it](./browser_detection.md#live-on-the-device-that-shows-it). The server doesn't have to do the same work a second time. So a camera can also rest while something moves, as long as a device follows it:

- **The server still looks at complete pictures itself**, one every two to four seconds, and does everything else as always: tracks, zones, alerts, snapshots, and recordings.
- **The device tells it what happens in between**, which is where everybody was at each moment. If it sees somebody whom the server doesn't know, the camera wakes up, and the server looks for itself.
- **A device has to prove itself first.** The server compares what it tells with its own detections. If they don't agree, the camera wakes up as well.
- **When the device stops, nothing is left out.** The server goes over everything since the last complete picture that it has looked at. In our tests, it was back at work 0.4 seconds after the page was closed, and two seconds after a device had frozen without a word.

In a test with three small cameras, two of them with people walking by most of the time, all of Frigate took 39% of a core of the test server while a computer showed all three, instead of 59%.

<NavPath path="System > Detection" /> shows who watches each camera at the moment, and how much of the server's CPU time that saves. If you'd rather have the server go through every picture itself, turn off **Rest while somebody watches** in the [settings](#settings), for all cameras or only for one.

### What it takes

- **The device of an admin, with the live view in front.** It must be allowed to [save what it finds](./browser_detection.md#helping-the-server), which it is at first.
- **A camera that is on the screen.** A phone only helps with those that it shows at the moment.
- **A complete picture at least every four seconds**, even if that's more than the longest delay. Everything else that a camera [needs to rest](#what-a-camera-needs-for-that) counts here, too.
- **No [face recognition](./face_recognition.md) and no [license plate recognition](./license_plate_recognition.md)** on the server for this camera, since any picture could be the one in which it works. [Recognizing people](/usage/people#recognize) isn't in the way, because devices do that.

A [GPU at Modal](./modal.md) can't do this. It only gets the pictures that the server cuts out for it, never the video.

### What you may notice

- **It takes some seconds to start**, until something has moved that both have seen. Where hardly anything moves, it takes longer.
- **News comes about a second later**: that somebody has come, and which zone they are in.
- **Previews and thumbnails are made from fewer pictures**, one every two to four seconds.
- **In a dense crowd, people get mixed up a little more often**, if the device has to use its CPU because there's no graphics card for it.

## When the server is short of CPU

Other programs on the same server can leave Frigate with less CPU time than it needs. It then leaves out what matters least:

- **It looks at the newest picture**, not at those that have been waiting. Whatever it finds has just happened.
- **It looks first where something new moves**, then at what is on the move, and at what stands still when there is time for it.
- **It decodes fewer pictures** if there isn't even time for that, down to the complete ones that the camera sends about once a second.

Recording takes hardly any CPU time, so recordings stay complete. All of this ends by itself as soon as there is enough CPU time again.

These are the results for a server with two cores, where Frigate had to share them with 6 programs that take all they can get. All three cameras had something going on all the time:

|                                               | Frigate's share: enough | A sixth      | An eleventh  |
| --------------------------------------------- | ----------------------- | ------------ | ------------ |
| Pictures per second that detection looked at  | 5                       | 1.6 to 3.6   | 1 to 3       |
| Notice about somebody new after               | 0.1 seconds             | 0.9 seconds  | 0.9 seconds  |
| The slowest notice after                      | 0.3 seconds             | 2.7 seconds  | 5.6 seconds  |

With only one or two pictures per second, two people who walk close to each other are more often taken for one another, and somebody who hurries through a corner of the picture can be missed.

### On a single core

With the [AI on other devices](./browser_detection.md#weak-servers), even one core is enough. This is Frigate with four cameras (two with 640x360, two with 1280x720), all of them recording, held to one core with 2.1 GHz:

|                                                    | CPU time          | Memory | Pictures left out |
| -------------------------------------------------- | ----------------- | ------ | ----------------- |
| Nobody watches                                     | 26% of the core   | 0.9 GB | None              |
| Live view open, and that browser finds the objects | 24% of the core   | 0.9 GB | None              |
| The same, with 3 programs that take all they can get | 28% of the core | 1 GB   | None              |

It was ready 35 seconds after its start, and the pages opened within one to four seconds. Cameras with a higher resolution need more, so use their smaller stream for detection.

### Giving Frigate a larger share

When containers compete for the CPU, each of them gets the same share by default. Frigate gets twice as much as any other one with this line in your `docker-compose.yml`:

```yaml
services:
  frigate:
    cpu_shares: 2048 # <- 1024 is the default
```

This limits nothing as long as there is CPU time left. `cpus` is different: it's an upper limit for Frigate, even when nobody else needs the CPU.

## Tune-up

<NavPath path="System > Tune-up" /> shows where the CPU time of your server goes, and how to save some of it. All numbers there are percentages of the whole server.

- **This server's CPU** compares Frigate with other programs. If Frigate got less than it needed, this also says why, and what helps.
- **What Frigate uses it for** lists what each camera takes: for decoding its video, for the detection of objects, and for tracking them. A camera that stands out is a good one to start with.
- **Ways to save** are suggestions for your cameras, with an estimate from the last few minutes. Most of them take one click, and all of them say what you give up for it.
- **What it brought** compares what a camera took before a change with what it takes now, which is known after about two minutes. If a device [watches for the server](#while-watching) in the meantime, that time doesn't count. **Undo** brings the previous settings back.

These suggestions can show up:

| Suggestion                                         | For cameras                                                                                            | What you give up                                                                                                           |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------- |
| **Turn on the CPU saver**                          | that don't use it, although their model runs on the CPU                                                | Nothing that showed in the tests [above](#how-much-it-saves)                                                               |
| **Let cameras rest while nothing moves**           | that could, but may not                                                                                | See [What to expect](#what-to-expect)                                                                                      |
| **Allow a longer delay**                           | that send a complete picture less often than the longest delay allows, but at least every four seconds | Somebody who comes into the picture is noticed up to that much later                                                       |
| **Make cameras send complete pictures more often** | that send them even less often. Only the camera itself can change that                                 | A little more space for recordings                                                                                         |
| **Use a smaller stream for detection**             | that send at least twice as many pixels as detection works with                                        | Nothing, unless the smaller stream has fewer pixels than detection works with now. Far things get harder to recognize then |
| **Look at fewer pictures per second**              | whose detection looks at more than 5 per second                                                        | Hardly anything. Something that crosses the picture very quickly is seen fewer times                                       |
| **Make cameras send fewer pictures per second**    | that send many, but have no smaller stream. Only the camera itself can change that                     | Smooth recordings, if they are made from the same stream                                                                   |
| **Use the default CPU model**                      | whose model runs on the CPU, but takes images of one size only                                         | See [Choosing the model](#choosing-the-model)                                                                              |

To find a smaller stream, Frigate tries the addresses that cameras commonly use for it, with the login from your configuration. Nothing changes until you choose to use what it found. The detect resolution is adapted to that stream, together with your limits for the size of objects.

Cameras that read license plates or recognize faces keep their large stream, because both are read from the pictures for detection.

## Settings

<ConfigTabs>
<TabItem value="ui">

Navigate to <NavPath path="Settings > Global configuration > Object detection" /> for all cameras, or to <NavPath path="Settings > Camera configuration > Object detection" /> for one of them, and expand **CPU saver**.

| Field                           | Description                                                                                                                                                                                                                                                           |
| ------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Enable CPU saver**            | Turn it on or off. Changes apply right away, without a restart.                                                                                                                                                                                                       |
| **Longest delay**               | Longest time in seconds before looking again, both in places where movement keeps turning out to be nothing, and at a picture in which nothing moves. A higher value saves more, but someone who walks up to a swaying tree, or into an empty yard, is noticed later. |
| **Rest while nothing moves**    | Decode only the complete pictures of the video while nothing new moves. Turn it off if a camera has to notice even what is in view for less than a second.                                                                                                            |
| **Rest while somebody watches** | Do the same while something moves, as long as the device of an admin shows the camera and [follows it](#while-watching). This only works if the switch above is on.                                                                                                   |

</TabItem>
<TabItem value="yaml">

```yaml
detect:
  cpu_saver:
    enabled: true
    max_delay: 1.0
    rest: true
    rest_while_watched: true

cameras:
  street:
    detect:
      cpu_saver:
        enabled: false # <- not for this camera
```

</TabItem>
</ConfigTabs>

When `enabled` isn't set, the CPU saver is on for cameras whose model runs on the device `cpu` or `openvino:CPU`, and off for all others. It can also be turned on for a camera that uses an accelerator, for example when a Coral has to serve more cameras than it can keep up with.

`rest` and `rest_while_watched` are on for all cameras. Turning the CPU saver off turns both off as well, unless you set `rest` to `true` in the same place.

## Choosing the model

How much the CPU saver can do depends on the model:

- **The default CPU model** can look at images of any size, which is where most of the savings come from. This is what a new installation uses, and it is the lightest choice without an accelerator:

  ```yaml
  models:
    - devices:
        - cpu
  ```

- **Every other model** takes images of one size only. This includes models from Frigate+, your own model mounted at `/cpu_model.tflite`, and models that run with OpenVINO. The CPU saver still skips looks that would only repeat the last answer, but can't make them smaller. In the street scene above, that saved about a quarter of the work instead of 60%.

If you still use the OpenVINO model that Frigate used to set up by default, switch to the CPU model by selecting **CPU** under <NavPath path="Settings > System > Detection models" />. In the scenes above, the CPU model with the CPU saver took 20 to 40% of the CPU time that the OpenVINO model takes without it on a recent CPU, and 30 to 90% on an older one. With the CPU saver turned off, the OpenVINO model is the cheaper of the two.

## Tips for small systems

The [tune-up](#tune-up) finds most of these for you:

- Set the [detect resolution](../frigate/camera_setup.md#choosing-a-detect-resolution) to `640x360` and use a substream of the camera with that size. It takes far less CPU to decode than the main stream.
- Set the I-frame interval of that substream to its frame rate, so that the camera can [rest while nothing moves](#resting-while-nothing-moves).
- Keep `detect -> fps` at 5 if you can. In the street scene above, 2 frames per second took a third less work, but people were found 92% of the time instead of 97%.
- Set up [hardware acceleration](./hardware_acceleration_video.md) if there is an integrated GPU, even if detection runs on the CPU. Frigate uses it for the streams that are too much for the CPU.
- Leave the number of devices for the model at one. More of them only help with many cameras.
- Let the devices that show Frigate [help with the detection](./browser_detection.md). They do so on their own while an admin has it open.
- Turn off detection for cameras that only need to record.
