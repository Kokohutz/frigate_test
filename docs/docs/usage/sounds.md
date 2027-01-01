---
id: sounds
title: Sounds
---

import NavPath from "@site/src/components/NavPath";

Frigate can tell you when a smoke alarm beeps, glass breaks, a dog barks, or a baby cries. That works with every camera that has a microphone, and it's on from the start.

The AI for it doesn't run on your server. Your [open devices](#who-listens) listen, or a small machine at [Modal](/configuration/modal#sounds) while none is open.

:::warning

This is a help for everyday life, and doesn't replace an alarm system. It can miss a sound, especially a quiet one far away from the camera. So keep your smoke and CO alarms, and don't let anything that matters depend on Frigate.

:::

## What it recognizes

| Sound                                      | From the start | Of ten clips, so many are recognized |
| ------------------------------------------ | -------------- | ------------------------------------ |
| **Smoke alarm**                            | Yes, as alert  | 8                                    |
| **CO alarm**                               | Yes, as alert  | Only by its [rhythm](#rhythm)        |
| **Breaking glass**                         | Yes, as alert  | 5                                    |
| **Siren**                                  | Yes            | 9                                    |
| **Car alarm**, **crying baby**             | Yes            | 7                                    |
| **Barking dog**                            | Yes            | 8                                    |
| **Car horn**                               | No             | 8                                    |
| **Meowing cat**, **doorbell**, **gunshot** | No             | 6                                    |
| **Knocking**, **shouting**                 | No             | 4                                    |
| **Talking**                                | No             | Not measured                         |

We've measured that with 4,609 short clips from videos on the web, made to sound like a telephone, as many cameras do. Most of them have other noise, too. With a better microphone, it's a little more, and from far away, it's less, most of all for breaking glass and shouting.

What you don't want to know about can be [turned off](#settings), for all cameras or for single ones.

### Smoke and CO alarms {#rhythm}

Most smoke alarms in North America, and many elsewhere, beep three times, pause, and start again. CO alarms do the same with four beeps. Frigate knows both by their rhythm, **even if no device is open**. That takes no AI, just a little arithmetic on your server. It needs the alarm to go on for about 10 to 20 seconds, and to be about as loud as everything else at the camera.

Alarms that beep in another way need somebody who listens. Press the test button of yours to see whether Frigate hears it. Hold it for as long as it takes, as some only go through the whole rhythm once.

## Where you see it

- **At the live video**, the name of the sound shows up for 15 seconds, in red if it's an alarm. That also works while the video is muted.
- **In the [review](/usage/review) and the [history](/usage/history).** Smoke alarms, CO alarms, and breaking glass are always alerts. Everything else is a detection, unless you make it an alert in the [review settings](/configuration/review#restricting-alerts-to-specific-labels). The list under **Detail**, beside a recording, tells when each sound began. Select one to hear it.
- **In [Explore](/usage/explore)**, with a picture of what the camera saw at that moment. Choose a sound among the labels to see only those. **View in History** in the menu of a sound plays what was recorded then.
- **The [auto view](/usage/auto_view)** brings the camera to the front.
- **[Messages](/configuration/messages#sounds)** tell you when it's heard, for example "Tell me when a dog barks at night". [Notifications](/configuration/notifications) come with every alert. Both need somebody who recognizes the sound within ten minutes.
- **In [Home Assistant](/integrations/home_assistant_devices)**, each camera that sends sound has a sensor for everything that it listens for.

## Who listens

| When                                          | What's recognized                                                                           |
| --------------------------------------------- | ------------------------------------------------------------------------------------------- |
| An admin watches a camera live                | What can be heard there, after a few seconds                                                |
| An admin has Frigate open on a computer       | Everything on all cameras, within about half a minute                                       |
| Nobody has it open, but you have set up Modal | What sounds unusual, after about a minute                                                   |
| Nobody has it open                            | The [beeps of smoke and CO alarms](#rhythm). The rest is found when somebody opens it later |

### While you watch

Every device on which an admin watches a camera listens to it, and tells your server what it hears. The sound is already part of the live video, so that takes no extra connection and no work for the server. Of the sounds that are recognized at all, about half are known after 2 seconds, and most after 5 to 8.

To be quick, a device only gets to hear a few seconds. So it only says what it's sure about, and leaves the rest to the recording.

It can't listen while the live view uses WebRTC, or has switched to low-bandwidth mode. Then only the recordings are left.

### To recordings

What isn't recognized live is found in the recording. The camera has to [record](/configuration/record) for that, with its sound.

- **Open devices of admins** listen to what was just recorded, on all cameras. A computer that's plugged in also catches up on what happened in the last two days, wherever you are in Frigate. Phones, and laptops on battery, only listen to what stands out the most.
- **[Modal](/configuration/modal#sounds)** does it while no device is open, if you've set it up.

Your server finds out which recordings sound unusual, compared with the ten minutes before, so that nobody has to listen to everything. In our tests, that took it about a thousandth of one processor core per camera, and 45 MB of memory for all of them together.

## Choose what you want to know about {#settings}

Open <NavPath path="Settings > Global configuration > Sound recognition" />, and turn each sound on or off. Select **One camera** to change it only there. For example, you may want to know about the barking dog in the living room, but not about the one of your neighbor.

Below the list, you see which cameras send sound, who is listening at the moment, and what happens while nobody has Frigate open. Cameras without a microphone need no setting. Nothing of theirs shows up in Home Assistant.

In the config file, it looks like this:

```yaml
sounds:
  # Optional: Recognize sounds (default: shown below)
  enabled: True
  # Optional: What to tell about (default: shown below)
  # Also possible: meow, yell, honk, gunshot, doorbell, knock, speech
  listen:
    - fire_alarm
    - co_alarm
    - shatter
    - siren
    - car_alarm
    - crying
    - bark

cameras:
  garden:
    sounds:
      # only these on this camera
      listen:
        - shatter
        - siren
```

## If something isn't heard {#not-heard}

1. **Does the camera send sound?** Open it, and select **Check the sound** in the settings of the live view. See [finding out why there's no sound](/usage/live#check-the-sound).
2. **Is the sound recorded?** Play a recording, and turn up the volume. If it's silent, the camera may use [settings for recording](/configuration/ffmpeg_presets#output-args-presets) that leave it out, or you record another video of the camera than the one with sound.
3. **Is anybody listening?** See [above](#who-listens). The page with the settings tells you who does at the moment.
4. **Is it loud enough?** A sound that you can hardly hear in the recording isn't recognized either.

If something is taken for a sound that it isn't, such as a toy for a siren, turn that sound off for this camera. In a living room with children, it happens a few times an hour, mostly with **crying baby** and **barking dog**. On streets, it's rare.

## What happens with the sound

- **It stays on your server**, apart from your own open devices, and Modal if you've set that up. Modal gets no names of cameras, and [doesn't keep anything](/configuration/modal#what-leaves-your-network). In [local mode](/configuration/local_mode), nothing is sent there.
- **Nobody writes down what is said.** **Talking** only tells that somebody talks. Turning speech into text is [something else](/configuration/audio_detectors#audio-transcription), and off unless you turn it on.

:::note

In many places, you may not record what others say, even with your own cameras. If that applies to you, turn off the microphone in the camera's own app, or [leave the sound out of recordings](/configuration/ffmpeg_presets#output-args-presets).

:::

## The server's own way {#on-the-server}

Frigate also has [audio detectors](/configuration/audio_detectors), which run on the server all the time, with a smaller model. They know hundreds of sounds, and need no open device, but a processor that has time for it. They're off at first. You find them on the same page, under **On the server**.

You can use both. If both hear the same dog, it's only saved once.
