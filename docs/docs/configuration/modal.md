---
id: modal
title: GPUs at Modal
---

import ConfigTabs from "@site/src/components/ConfigTabs";
import TabItem from "@theme/TabItem";
import NavPath from "@site/src/components/NavPath";

[Modal](https://modal.com) rents out GPUs by the second. Frigate can wake one up while somebody watches or when recordings are waiting, and lets it fall asleep right after. Your server keeps the light work: it notices motion, and only sends the pictures that are worth a look.

That's for small servers without a GPU, a Coral, or another accelerator. The free plan at Modal comes with $30 of credit every month, and Frigate stops before that is used up.

| When                                                                     | Who detects                                                                                                               |
| ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------- |
| Somebody opens the live view                                             | [The device that shows it](browser_detection.md#live-on-the-device-that-shows-it), and the server, while the GPU wakes up |
| Some seconds later                                                       | The GPU at Modal                                                                                                          |
| Nobody watches                                                           | The server, kept light by the [CPU saver](cpu_saver.md)                                                                   |
| Nobody watches, and [you want to know at once](#when-nobody-is-watching) | The GPU at Modal, about half a minute after something moves                                                               |
| Every hour or so                                                         | The GPU at Modal goes over the new recordings in one batch, and saves whoever was missed                                  |

Recording, tracking, zones, alerts, and notifications always stay on your server. If Modal is slow, down, or out of money, viewing devices and the server take over without a gap.

If your server is too weak to detect anything itself, you can [turn that off](browser_detection.md#weak-servers). Then only viewing devices and Modal detect.

## What leaves your network

This is off until you set it up, because it sends pictures from your cameras to the internet:

- **Live** are the parts of the picture in which something moves, shrunk to the size that the model works with.
- **From recordings** are single pictures from those with motion.
- **For [smooth copies](#smooth-copies)** it's the whole video of a clip, without its sound.
- **None of them has the name of a camera or a time.** A clock that the camera itself writes into the picture can be read, of course.
- **Nothing is stored there.** The program keeps the pictures in its memory until it has answered. The video of a clip, and its copy, are gone when the GPU falls asleep. Only your Frigate can send it any, with a key that Modal checks.

In [local mode](local_mode.md), Frigate never contacts Modal.

## Set it up

1. Create an account at [modal.com](https://modal.com), and make a token in [its settings](https://modal.com/settings/tokens). It has two parts, an ID and a secret.
2. In Frigate, open <NavPath path="Settings > System > GPUs at Modal" />, and turn on **Use GPUs at Modal**.
3. Add an [account](#accounts), paste both parts of the token, and save.
4. Select **Set up** next to the account. That puts a program with the large model into your account at Modal, and makes a key for it. The first time, this can take ten minutes. You can leave the page.

Then open a camera. Under <NavPath path="System > Detection" />, you can see the GPU wake up and take over.

:::tip

Set a budget at Modal, too, in the settings for usage and billing. Frigate only knows what it has used itself, not what else runs in your account.

:::

## How it stays within the limit

Frigate counts every second that a GPU is awake, by the list prices, including the time it takes to start and to fall asleep.

- **The limit counts for any 31 days**, not from the first of a month to the next. So it doesn't matter on which day Modal starts to count.
- **Every day gets the same share.** A busy day can take up to one and a half shares, if the day before was quiet. So one long evening doesn't use up the rest of the month.
- **Batches get their share little by little** over the day, so they don't use up at night what you need in the evening. If you start one yourself with **Start now** under <NavPath path="System > Detection" />, it uses at most half of what is left for the day.
- **Before the GPU wakes up**, Frigate checks whether the money is enough for the start as well. If not, it stays asleep until the next day.

With the T4 and $30, that's about one hour a day, and one and a half on a busy one. The GPU is only awake while something moves, so an hour lasts longer than it sounds.

If the file with these numbers gets damaged, Frigate uses nothing until you select **Set up** again. It doesn't guess.

The prices are part of Frigate, and are from December 2026. If Modal raises them, lower the limit until there's an update.

## When nobody is watching

While nobody has a live view open, the GPU sleeps, and goes over the recordings later. That's the cheapest way, but it's too late for [messages](messages.md) and [Home Assistant](/integrations/home_assistant_devices) if your server doesn't detect anything itself.

Turn on **Help when nobody is watching, too**, and the GPU wakes up whenever something moves. That takes about half a minute, so it doesn't see those who only pass by. The batches still find them afterwards.

The money for this becomes available little by little over the day, and it shares it with the batches. What you use while you watch counts, too. If trees or cars keep a camera busy all day, draw [motion masks](masks.md) first. Otherwise, there may be nothing left when somebody comes.

## Smooth copies

Most cameras send 10 or 15 pictures per second. The GPU at Modal can make a copy of a clip with 60, which can be downloaded and shared. The original always stays, and the copy is an export of its own, marked with **60 FPS**.

- **Of any export:** open <NavPath path="Export" />, and choose **Make a 60 FPS copy** in the menu of an export. It's made right away, if at most half of what is left for today is enough. Otherwise it waits, and you can cancel it in the same menu.
- **Of every [automatic clip](/integrations/assistants#automatic-clips):** turn on **Smooth copies of automatic clips**. They're made together with the batches, the newest first. The copies are in the same case, and count for its limits.

Automatic copies have a share of the money of their own, 20% of each day unless you change it. So they never use up what detection needs. As a rough guide, a clip of 30 seconds costs about one cent with the T4, so that share is enough for 15 to 20 of them a day. Frigate measures how long they really take, and plans with that.

A clip can have up to 5 minutes and 250 MB. If a camera already sends 45 pictures per second or more, there's no copy.

:::note

The added pictures are calculated, not seen. They make motion smooth, but don't show anything that the camera has missed. If it matters what exactly happened, use the original.

:::

To see recordings smoothly without a copy, use [smooth motion](smooth_motion.md) on the device that you watch with. That costs nothing. **All footage of a camera can't be converted at Modal** with the free credit: a single camera would keep the GPU busy all day, and $30 are enough for about one hour a day.

## Accounts

You can add more than one account. Each has its own token and its own limit. Frigate uses the first one in the list that has money left for the day, and only one GPU at a time. If two entries belong to the same workspace at Modal, they share one limit.

:::warning

Look at Modal's [terms](https://modal.com/legal/terms) first, or ask their support, whether you may have several accounts. The free credit is meant for one each.

:::

**Remove from Modal** stops the program and deletes its key at Modal. Do that before you delete an account here.

## Region

Choose the region closest to you, since live pictures travel there and back. This decides where they enter Modal's network. After a change, Frigate publishes the program again before it's used the next time.

## Settings

<ConfigTabs>
<TabItem value="ui">

Navigate to <NavPath path="Settings > System > GPUs at Modal" />.

| Field                                 | Description                                                                                              |
| ------------------------------------- | -------------------------------------------------------------------------------------------------------- |
| **Use GPUs at Modal**                 | Turn it on or off.                                                                                       |
| **Help while somebody is watching**   | The GPU looks at live pictures while a live view is open.                                                |
| **Help when nobody is watching, too** | The GPU also wakes up for motion [while no live view is open](#when-nobody-is-watching).                 |
| **Go over recordings in batches**     | The GPU takes the [second look](browser_detection.md#second-look) at recordings when nobody is watching. |
| **Smooth copies of automatic clips**  | Makes a [copy with 60 pictures per second](#smooth-copies) of each clip that a rule saves.               |
| **Share for smooth copies (%)**       | How much of each day's money they may use at most.                                                       |
| **Minutes between batches**           | Fewer batches cost less, since every start of the GPU has to be paid.                                    |
| **GPU**                               | The T4 is the cheapest, and quick enough for some cameras. The L4 and the A10 answer sooner.             |
| **Region**                            | Where the pictures enter Modal's network.                                                                |
| **Accounts**                          | The [accounts](#accounts) with their tokens and limits.                                                  |

</TabItem>
<TabItem value="yaml">

```yaml
modal:
  enabled: true
  live: true
  unwatched: false
  recordings: true
  smooth_clips: false
  smooth_share: 20
  batch_minutes: 60
  gpu: T4
  region: eu-west
  accounts:
    - name: home
      token_id: "{FRIGATE_MODAL_TOKEN_ID}"
      token_secret: "{FRIGATE_MODAL_TOKEN_SECRET}"
      monthly_limit: 30
```

The setup itself is only possible in the web app, under **Set up** next to the account.

</TabItem>
</ConfigTabs>

## If something doesn't work

- **The GPU never wakes up while you watch.** It only does when something moves that the server wants to have looked at. A quiet camera costs nothing.
- **It fell asleep while you watch.** Today's share is used up. The devices that show Frigate go on with the detection.
- **"Modal doesn't accept the token or the key."** Make a new token, save it, and select **Set up again**.
- **It's awake, but the server still does a part.** Answers that take too long to be of use live are given up. A closer region or a faster GPU helps.
