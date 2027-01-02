---
id: packages
title: Packages
---

import NavPath from "@site/src/components/NavPath";

Frigate can notice when somebody has left a package or a bag, and when somebody has taken one away. You get a message with a picture, and can look up later who it was.

The AI for it doesn't run on your server. A computer that has [Frigate open](#who-looks) does it, or [Modal](/configuration/modal) while none has.

:::warning

This is a help for everyday life, and doesn't replace an alarm system. It can miss a package, and it always tells you **after** somebody has gone.

:::

## Turn it on {#settings}

Open <NavPath path="Settings > Global configuration > Packages" />, and turn on **Notice packages**. Select **One camera** to only have it at the front door, for example, or to leave out a busy street.

Two things have to be on at the camera, and both are from the start: it has to [look for people](/configuration/objects), and it has to [record](/configuration/record).

In the config file, it looks like this:

```yaml
cameras:
  front_door:
    packages:
      # Optional: Notice what somebody has left or taken (default: shown below)
      enabled: False
```

To turn it on for all cameras, put `packages` at the top level of the file instead.

## How it works

After somebody has left the picture, Frigate takes up to five pictures from the recording of the minute before they came, and five of the minute after. Whatever stands in another place than before, close to where they were, is looked at more closely: is that a package or a bag?

So it doesn't matter whether anybody saw how it was put down. And something that has been there all along, such as a flower pot, is never taken for a package.

## What it can see {#limits}

We've measured it with 22 videos in which people leave or take bags and boxes, or just walk past. In 15 places, something really was left or taken. All 15 were noticed as changed, and 13 of them as a package or a bag for certain. Frigate only tells you about those. In the 14 videos in which nobody leaves anything, it never claimed that somebody did. That's a small test, so your camera may do better or worse.

- **Size:** a box has to measure at least about an eighth of a person's height on each side, so letters and small envelopes don't count. What's almost as large as a person isn't taken for a package either.
- **Distance:** a box far away that's only a few pixels wide is often missed.
- **What's behind it:** a dark bag right beside something dark is hard to tell apart.
- **Time:** it has to stay there. If somebody else takes it within a few seconds, Frigate doesn't see it.
- **Long visits:** if somebody was there for more than half an hour, it isn't checked. By then, the light has changed, and so have many other things.
- **Cameras that turn** show something else afterwards, so they can't be compared.

## Where you see it

- **In [Explore](explore.md)**, as **Package left** and **Package taken**, with a picture. Choose one of them among the labels to see only those. **View in History** shows who it was.
- **In the [history](history.md)** of the camera.
- **In [messages](/configuration/messages)**, see below.
- **In [Home Assistant](/integrations/home_assistant_devices)**, each camera has two sensors, which tell when a package was last left and last taken.

## Be told about it {#messages}

Select **Tell me when one is left or taken** on the page of the settings. Or make a [rule for messages](/configuration/messages), and choose **A package is left or taken**. To only hear about packages that disappear, leave only **Package taken** selected.

The message comes as soon as somebody has checked it, which is about two minutes after the person has gone if Frigate is open on a computer. If that happens more than three hours later, there's no message any more, but you still find it in Explore.

## Who looks {#who-looks}

| When                                          | What happens                                                                    |
| --------------------------------------------- | ------------------------------------------------------------------------------- |
| An admin has Frigate open on a computer       | Each visit is checked about two minutes after somebody has gone                 |
| Nobody has it open, but you have set up Modal | They are checked with the [next batch](/configuration/modal)                    |
| Nobody has it open                            | Nothing yet. Visits wait for up to 3 days until somebody opens it on a computer |

Phones, and laptops on battery, don't help with this. A computer has to download the model for it once, which has 97 MB. It only does so once something has changed in a picture.

## What leaves your server {#privacy}

Pictures of the whole camera go to your own open devices, and to Modal if you've set that up. Modal [doesn't keep them](/configuration/modal#what-leaves-your-network), and doesn't get to know which camera or what time they're from. While [local mode](/configuration/local_mode) is on, nothing is sent there.
