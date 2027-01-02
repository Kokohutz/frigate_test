---
id: modal
title: GPUs at Modal
---

import ConfigTabs from "@site/src/components/ConfigTabs";
import TabItem from "@theme/TabItem";
import NavPath from "@site/src/components/NavPath";

[Modal](https://modal.com) rents out GPUs by the second. Frigate can wake one up while somebody watches or when recordings are waiting, and lets it fall asleep right after. Your server keeps the light work: it notices motion, and only sends the pictures that are worth a look.

That's for small servers without a GPU, a Coral, or another accelerator. The free plan at Modal comes with $30 of credit every month, and Frigate stops before that is used up. With [several accounts](#accounts), it shares the work between them.

| When                                                                     | Who detects                                                                                                               |
| ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------- |
| Somebody opens the live view                                             | [The device that shows it](browser_detection.md#live-on-the-device-that-shows-it), and the server, while the GPU wakes up |
| Some seconds later                                                       | The GPU at Modal                                                                                                          |
| Nobody watches                                                           | The server, kept light by the [CPU saver](cpu_saver.md)                                                                   |
| Nobody watches, and [you want to know at once](#when-nobody-is-watching) | The GPU at Modal, about half a minute after something moves                                                               |
| Nobody watches, and something sounds unusual                             | A small machine at Modal without a GPU [listens to the recording](#sounds), about a minute later                          |
| Every hour or two                                                        | The GPU at Modal goes over the new recordings with motion in one batch, and saves whoever was missed                      |

If you let Frigate [recognize people](/usage/people#recognize), the GPU also describes them at the end of each batch. Your server only compares the numbers. It's the same with [license plates](/usage/plates), which the GPU reads if you've turned that on, with [packages](/usage/packages) that somebody has left or taken, and with saved pictures that you want to [find by words](/usage/search).

Recording, tracking, zones, alerts, and notifications always stay on your server. If Modal is slow, down, or out of money, viewing devices and the server take over without a gap.

To save credit, you can also [let the devices go first](browser_detection.md#order). Then a GPU only wakes up if they can't keep up.

If your server is too weak to detect anything itself, you can [turn that off](browser_detection.md#weak-servers). Then only viewing devices and Modal detect.

## What leaves your network

This is off until you set it up, because it sends pictures from your cameras to the internet:

- **Live** are the parts of the picture in which something moves, shrunk to the size that the model works with. The video as a whole is never sent.
- **From recordings** are single pictures from those with motion.
- **To [recognize people](/usage/people#recognize)** are up to six pictures of each person: the one that was saved of them, and some from recordings. Names stay on your server, and Modal never gets to know who somebody is.
- **To [read license plates](/usage/plates)** are up to six pictures of each vehicle, cut out of recordings.
- **To [notice packages](/usage/packages)** are up to ten whole pictures from before and after somebody was there.
- **To [find pictures by words](/usage/search)** it's the small picture of each tracked object that Explore shows. What you search for is never sent.
- **To [recognize sounds](#sounds)** it's the sound of recordings in which something is unusual, which is about every second one. What people say near the microphone can be heard in it, too. If you don't want that, turn off **Listen to recordings**.
- **For [smooth copies](#smooth-copies)** it's the whole video of a clip, without its sound.
- **None of them has the name of a camera or a time.** A clock that the camera itself writes into the picture can be read, of course.
- **Nothing is stored there.** The program keeps pictures and sound in its memory until it has answered. The video of a clip, and its copy, are gone when the GPU falls asleep. Only your Frigate can send it any, with a key that Modal checks.

In [local mode](local_mode.md), Frigate never contacts Modal.

## Set it up

1. Create an account at [modal.com](https://modal.com), and make a token in [its settings](https://modal.com/settings/tokens). It has two parts, an ID and a secret.
2. In Frigate, open <NavPath path="Settings > System > GPUs at Modal" />, and turn on **Use GPUs at Modal**.
3. Add an [account](#accounts), paste both parts of the token, and save.
4. Select **Set up** next to the account. That puts a program with the large model into your account at Modal, and makes a key for it. The first time, this can take ten minutes. You can leave the page.

Then open a camera. Under <NavPath path="System > Detection" />, you can see the GPU wake up and take over.

:::tip

Set a budget at Modal, too, in the settings for usage and billing. Then nothing can cost more than you want, not even a mistake in Frigate.

:::

## How it stays within the limit

Frigate asks Modal what the account has used since the first of the month, and shows how much is left. That includes whatever else runs in the account. It asks when you set the account up, about every six hours, and every ten minutes while you look at it.

Modal can be some hours behind. So Frigate also counts every second that a GPU is awake, by the list prices, including the time it takes to start and to fall asleep. It adds what Modal may not know about yet, and goes on with its own count if Modal doesn't answer.

- **The limit counts from the first of a month to the last**, because that's when Modal gives new credit. All days are in UTC.
- **What's left is spread evenly over the remaining days.** What a quiet day doesn't use, all others get. A busy day can take up to one and a half shares, so one long evening doesn't use up the rest of the month.
- **Batches get their share little by little** over the day, so they don't use up at night what you need in the evening. If you start one yourself with **Start now** under <NavPath path="System > Detection" />, it uses at most half of what is left for the day.
- **Before the GPU wakes up**, Frigate checks whether the money is enough for the start as well. If not, it stays asleep until the next day.
- **The last 5% stay unused**, for costs that nobody has thought of.

With the T4 and $30, that's about one hour a day, and one and a half on a busy one. If Modal also [listens to recordings](#sounds), up to a quarter of that is kept for it. The GPU is only awake while something moves, so an hour lasts longer than it sounds.

### A limit for each day {#daily-limit}

After a quiet month, a lot of the credit is left for the last days, and the very last one may use all of it. If no day should cost more than a certain amount, turn on **Daily limit ($)** in the settings. It's for all accounts together. The monthly limits still count, so a day never costs more than the lower one of the two allows.

- **Something is always left for when you watch.** Batches, and help while nobody is watching, get at most two thirds of it, little by little over the day.
- **When it's reached, the GPU stays asleep until the next day.** Viewing devices and the server go on. As at Modal, a day begins at midnight in UTC. The page tells you what time that is for you.
- **Setting up an account always works**, even if the limit is reached. That costs about 5 cents, which count for the day. After an update of Frigate, the program is only published again if there's enough left.

With the T4, a dollar is enough for 65 minutes, or for 49 if Modal also [listens to recordings](#sounds). What today has cost is shown under <NavPath path="System > Detection" />.

### When batches are sent

Only recordings in which something moved are sent, and of those only the pictures worth a look. If there are none, and nothing else waits, the GPU stays asleep.

If both wait, recordings come first. They leave a fifth of the batch's time to describe people, to read license plates, to look for packages, and to get saved pictures ready for the search, so that none of them has to wait for days.

Every batch has to wake up the GPU first, which costs about 2 cents without doing anything useful. So Frigate sends batches as often as the credit allows, with at most a quarter of the day's money for waking up. With one account of $30, that's every two or three hours. With three, it's every hour, or more often if you set **Least minutes between batches** to less.

If the file with these numbers gets damaged, Frigate uses nothing until you select **Set up** again. It doesn't guess.

The prices are part of Frigate, and are from December 2026. If Modal raises them, lower the limit until there's an update.

## When nobody is watching

While nobody has a live view open, the GPU sleeps, and goes over the recordings later. That's the cheapest way, but it's too late for [messages](messages.md) and [Home Assistant](/integrations/home_assistant_devices) if your server doesn't detect anything itself.

Turn on **Help when nobody is watching, too**, and the GPU wakes up whenever something moves. That takes about half a minute, so it doesn't see those who only pass by. The batches still find them afterwards.

The money for this becomes available little by little over the day, and it shares it with the batches. What you use while you watch counts, too. If trees or cars keep a camera busy all day, draw [motion masks](masks.md) first. Otherwise, there may be nothing left when somebody comes.

## Listening to recordings {#sounds}

If you let Frigate [recognize sounds](/usage/sounds), somebody has to listen to what was recorded while no device of an admin is open. That doesn't need a GPU. So Frigate has a second, much smaller program in your account, with half a processor core. It wakes up, listens to what's waiting, and is asleep again two seconds later.

- **It doesn't wait for the next batch.** What stands out clearly is sent after half a minute at the earliest. What's only a bit unusual may wait for up to five minutes, until there's more of it. With three cameras and $30, a sound is known after about one minute, and nearly always within two.
- **It only gets what sounds unusual**, compared with the ten minutes before. Your server finds that out by itself, which takes hardly any time. In a quiet street, steady rain isn't worth a look, but a dog that starts to bark is.
- **Up to a quarter of each day's money is kept for it.** What it doesn't need is there for the days that follow. If its share is used up, recordings wait until the next day, or until you open Frigate.
- **The upload is small:** about half a gigabyte a day for three cameras with sound like a telephone's, such as those of Tapo, and three to four times as much with the best sound.

The numbers are calculated for a normal day, as each place sounds different.

It's on as soon as you use Modal and a camera [listens for sounds](/usage/sounds). To turn it off, use the switch **Listen to recordings**. Then only open devices do that.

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

You can add as many accounts as you like. Each has its own token and its own limit, and needs **Set up** once. The page then shows what is left on each of them, and what all of them together are enough for.

- **The one with the most money left for the day is next.** So all of them get used evenly, and all last until the next credit.
- **A batch goes on with the next account** when the share of the first one is used up.
- **Only one GPU works at a time.** Two wouldn't be done sooner, since your server and its connection to the internet can't send pictures any faster. It already sends the next ones while the GPU works.
- **If an account has a problem**, such as a token that was deleted, it rests for a while and the others take over.
- **If two entries belong to the same workspace** at Modal, they share one limit.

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

| Field                                 | Description                                                                                                                                                                                                                                                                                                                                               |
| ------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Use GPUs at Modal**                 | Turn it on or off.                                                                                                                                                                                                                                                                                                                                        |
| **Help while somebody is watching**   | The GPU looks at live pictures while a live view is open.                                                                                                                                                                                                                                                                                                 |
| **Help when nobody is watching, too** | The GPU also wakes up for motion [while no live view is open](#when-nobody-is-watching).                                                                                                                                                                                                                                                                  |
| **Go over recordings in batches**     | When nobody is watching, the GPU takes the [second look](browser_detection.md#second-look) at recordings, describes people so that they can be [recognized](/usage/people#recognize), reads [license plates](/usage/plates), and looks for [packages](/usage/packages), and tells what saved pictures show, so that [words](/usage/search) can find them. |
| **Listen to recordings**              | A small machine without a GPU [recognizes sounds](#sounds) while no device does.                                                                                                                                                                                                                                                                          |
| **Smooth copies of automatic clips**  | Makes a [copy with 60 pictures per second](#smooth-copies) of each clip that a rule saves.                                                                                                                                                                                                                                                                |
| **Share for smooth copies (%)**       | How much of each day's money they may use at most.                                                                                                                                                                                                                                                                                                        |
| **Least minutes between batches**     | They are further apart if the [credit is low](#when-batches-are-sent).                                                                                                                                                                                                                                                                                    |
| **Daily limit ($)**                   | The most that one [day may cost](#daily-limit), with all accounts together.                                                                                                                                                                                                                                                                               |
| **GPU**                               | The T4 is the cheapest, and quick enough for some cameras. The L4 and the A10 answer sooner.                                                                                                                                                                                                                                                              |
| **Region**                            | Where the pictures enter Modal's network.                                                                                                                                                                                                                                                                                                                 |
| **Accounts**                          | The [accounts](#accounts) with their tokens and limits.                                                                                                                                                                                                                                                                                                   |

</TabItem>
<TabItem value="yaml">

```yaml
modal:
  enabled: true
  live: true
  unwatched: false
  recordings: true
  sounds: true
  smooth_clips: false
  smooth_share: 20
  batch_minutes: 60
  daily_limit: 1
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

- **"Counted by Frigate, as Modal hasn't told yet what was used."** Frigate asks again by itself. Until then, it doesn't know what else runs in your account.
- **The GPU never wakes up while you watch.** It only does when something moves that the server wants to have looked at. A quiet camera costs nothing.
- **It fell asleep while you watch.** Today's share of all accounts is used up, or your [daily limit](#daily-limit) is reached. The devices that show Frigate go on with the detection.
- **"Modal doesn't accept the token or the key."** Make a new token, save it, and select **Set up again**.
- **It's awake, but the server still does a part.** Answers that take too long to be of use live are given up. A closer region or a faster GPU helps.
