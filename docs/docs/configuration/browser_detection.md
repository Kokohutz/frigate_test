---
id: browser_detection
title: Viewing Devices and Second Look
---

import ConfigTabs from "@site/src/components/ConfigTabs";
import TabItem from "@theme/TabItem";
import NavPath from "@site/src/components/NavPath";

The phones, tablets, and computers that show Frigate can do some of the object detection. Most of them have a GPU with nothing to do. That helps the most on a small server without a GPU, a Coral, or another accelerator.

| When                      | Who detects                                                                | What you get                                                                                                        |
| ------------------------- | -------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| Somebody has Frigate open | [The device that shows it](#live-on-the-device-that-shows-it)              | Boxes on the live video and on [recordings](#in-recordings). The server has less to do, and is told what it missed. |
| Nobody has Frigate open   | The server                                                                 | The same detection as always, kept light by the [CPU saver](./cpu_saver.md) if it runs on the CPU.                  |
| Later, when there is time | [A device with time to spare](#second-look), or [a GPU at Kaggle](#kaggle) | Recordings are checked again, and whoever was missed live is saved.                                                 |

If you have an account at Modal, [a GPU there](modal.md) can do both. It takes over from the devices as soon as it's awake. With both, the server [doesn't have to detect at all](#weak-servers).

Recording, tracking, zones, alerts, and notifications always stay on the server. It never waits for a device, so you can close Frigate or lock your phone at any time.

## Live, on the device that shows it

Open a camera, and your device starts to look for people, cars, and everything else that the camera tracks. It draws a box around each of them that moves along with the video. Tap a box to see what it is, how sure the device is, how long it has been there, and whether the server has saved it.

Admins can do two more things there:

- **Who is this?** gives a person a name, as soon as the server has saved them.
- **Not a person** is for something that is taken for one, such as clothes on a rack. From then on, people are ignored whose feet are at this spot. **Undo** takes that back, and later you find the spot with the other object masks of the camera, under <NavPath path="Settings > Camera configuration > Masks / Zones" />.

Clothes, statues and posters often look like people. So if the device isn't sure, it only draws a box around a person or an animal once they have moved at least a little. Even somebody who stands still does that within a few seconds. The server [does the same](./object_filters.md#people-and-animals-have-to-move) before it saves them.

The label in the corner of the video says what does the work, such as **Apple GPU**, and how long it takes for one picture. Tap it for the details, or to turn it off on this device.

- **With a GPU**, the device runs a model that is much better than what a CPU can handle. This works in current versions of Chrome, Edge, and Safari on Windows, macOS, iOS, and most Android phones, no matter who made the GPU. **On Linux, most computers need [a setting](#if-the-gpu-isnt-used) for it.**
- **Without a GPU**, or in a browser that can't use it for this, the CPU of the device runs the same light model that the server uses on its CPU. The quicker the device, the more detail it looks at: in pictures that are 320 pixels wide on a slow one, and up to 960 on a quick one.

The models come from your Frigate server, between 8 and 80 MB the first time, depending on your GPU. No pictures leave your network.

#### How often a device looks

A device only looks as often as it takes, which saves battery. While nothing is in the picture, that's 3 to 5 times a second. As soon as somebody shows up, it looks up to 12 times a second on a phone and up to 15 times on a computer. The details behind the label tell how many looks the device **can do**, and how many it does **right now**. At most half the time of a phone's GPU goes into this.

#### People far away

A model sees every picture in the same small size. In the picture of a Full HD camera, somebody at the other end of the yard is then only a few pixels high, and easily missed. So a device with a GPU also takes **close-ups**: after a look at the whole picture, it looks at one or two quarters of it, one after the other, and most often at those where somebody small is. Pictures from 4K cameras are divided into nine parts.

This is what that changes in a test with 20 to 50 people on screen, all of them far away:

| Model  | In the picture | Found without close-ups | Found with one close-up per look |
| ------ | -------------- | ----------------------- | -------------------------------- |
| Strong | 1/16           | 72%                     | 94%                              |
| Medium | 1/16           | 48%                     | 90%                              |
| Medium | 1/10           | 84%                     | 96%                              |
| Light  | 1/10           | 49%                     | 87%                              |

The second column says which share of the picture's height the people take up. More close-ups also mean a few more wrong boxes, about one more for every 10 to 20 people. A slow GPU only takes one with every third look, a quick one up to two with each.

Nothing has to be set for this. It needs a picture that is larger than what the model sees, so it helps with the main stream of a camera, and not with a small sub stream such as the one on the dashboard.

#### 4K cameras

A 4K picture has more than 30 times the pixels that a model looks at. So your device scales it down before it does anything else with it:

- **With a GPU**, it reads only the pixels that it needs, right where the video was decoded. Otherwise, each look and each close-up would start with a copy of 33 MB. The first picture shows whether that works in your browser. If it doesn't, the device makes copies.
- **Without a GPU**, it picks these pixels from the decoded video, and only turns them into red, green and blue. A look at a 4K picture then takes about a tenth longer than one at a 720p picture, instead of half as long again.

That means you don't have to choose a smaller stream when you open a camera, and the close-ups find more people far away in 4K. The server is different: it should always detect with the small stream of a camera, since decoding 4K takes far more computing power than detecting. The [tune-up](./cpu_saver.md#tune-up) tells you about cameras where it doesn't, and usually changes that with one click.

#### Which model a device gets

There are four models for GPUs. The stronger ones see more, above all what's small or far away, and are wrong less often:

| Model     | Looks at         | Finds | Wrong boxes | Download    |
| --------- | ---------------- | ----- | ----------- | ----------- |
| Strongest | 640 × 384 pixels | 98%   | 16%         | 39 to 78 MB |
| Strong    | 640 × 384 pixels | 94%   | 20%         | 21 to 42 MB |
| Medium    | 640 × 384 pixels | 84%   | 29%         | 8 to 15 MB  |
| Light     | 512 × 288 pixels | 70%   | 36%         | 8 to 15 MB  |

These numbers come from 20 busy photos with hundreds of often tiny objects, compared with a much larger model, and with every box that is at least 50% certain. Your cameras' [filters](./object_filters.md) and the check that something is there more than once keep most wrong boxes away from you.

Computers start with the medium model and phones with the light one, so that there are boxes right away. After a few seconds, Frigate knows how quick the GPU is. If it has the time for a stronger model and close-ups, the stronger one gets ready in the background and takes over without a gap. If it turns out to be too slow, the device goes back to a lighter one. Your device remembers the result. The label in the corner of the video tells which model it has.

If a browser tab crashes while the GPU looks for objects, the device goes on with a lighter model when the page opens again.

:::note

Browsers only allow a page to use the GPU over HTTPS. Open Frigate on port `8971`, or through your own reverse proxy with a certificate. Over plain HTTP, the CPU does the work.

:::

#### If the GPU isn't used

Tap the label in the corner of the video. If the CPU does the work, it says why the GPU doesn't, and **What helps** shows what to do on this device.

| What it says                                                            | What helps                                                                                                                                                           |
| ----------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Browsers only let pages calculate on the GPU over HTTPS                 | Open Frigate with `https`, on port `8971` or through your own reverse proxy                                                                                          |
| The browser draws this page with your GPU, but doesn't let pages use it | On Linux, see below. Elsewhere, update the browser and the driver of the GPU                                                                                         |
| The browser doesn't use a GPU at all                                    | Turn on graphics acceleration in the settings of the browser, and check that the driver of the GPU is installed                                                      |
| The GPU gave wrong answers in a test, or takes too long                 | Update the driver, then select **Try again**. Frigate tests each GPU with a known picture before it relies on it, and the CPU takes over if the answers aren't right |

##### Chrome on Linux

WebGPU, which this needs, is only on by default for some computers with Linux: with Intel GPUs from the 12th generation on since Chrome 144, and with NVIDIA GPUs since Chrome 147 **if you use Wayland**, with the driver 535.183.01 or newer. The WebGPU project keeps [a list](https://github.com/gpuweb/gpuweb/wiki/Implementation-Status) of that. With X11, or with a GPU from AMD, you have to turn it on yourself. There are two ways:

- **Log in with Wayland**, if your GPU is from NVIDIA. Most login screens let you choose between Wayland and X11 (Xorg) before you enter your password. In a terminal, `echo $XDG_SESSION_TYPE` tells which one you have.
- **Turn it on in Chrome.** Open these addresses, set each of them to **Enabled**, and select **Relaunch**:
  - `chrome://flags/#enable-vulkan`
  - `chrome://flags/#default-angle-vulkan`
  - `chrome://flags/#vulkan-from-angle`

To see first whether that helps, close all windows of Chrome, and start it in a terminal:

```bash
google-chrome --use-angle=vulkan --enable-features=Vulkan
```

That was tested with Chrome 151, X11, and an NVIDIA RTX 2070 SUPER. Chrome calls these settings experiments. If videos stutter or pages look wrong afterwards, set them back to **Default**.

You don't need **Unsafe WebGPU Support**. On its own, it only gave a GPU that the CPU simulates in that test, which Frigate doesn't use, and Chrome warns that it can be a risk on other websites.

Firefox can only do it on Linux in its Nightly version so far.

:::note Why there's no way around it with WebGL

Web pages can also reach a GPU through WebGL, which works almost everywhere. But the runtime for these models can't do some of their steps with it, such as looking up pictures at places that the model has calculated. A model without those steps would find about as much as the one for CPUs, so Frigate uses that one right away.

:::

On mobile data, or when the battery is low, a device only starts with this if you turn it on there.

### Auto zoom

Turn on **Auto zoom**, and the live view zooms in on whoever moves, and follows them. When the picture is empty again, it goes back to the whole view. A small map shows the whole picture in the meantime, so you don't miss what happens elsewhere.

- **To follow only one**, tap their box, and select **Follow**.
- **To look around yourself**, zoom or drag as usual. The view then stays where you put it until you turn on **Auto zoom** again.
- **To see the whole picture again**, tap the map, or turn off **Auto zoom**.

The button is above the video on a computer, and next to the label that says what does the work on a phone and in full screen. Each camera remembers on its own whether you want it. Parked cars don't count, only what moves, and people even while they stand still for a while.

This only enlarges the picture that the camera sends anyway. Your device draws that part [sharper](../usage/zoom.md#sharper), and takes [a closer look](../usage/zoom.md#closer-look) at it. The camera itself doesn't move, and the recordings always show everything. For cameras that can turn, there is [autotracking](./autotracking.md).

### Helping the server

While an admin has Frigate open, the device also looks at pictures from the server, with up to a third of the time of its GPU, or half of one CPU core. The server still decides where to look, follows the objects, and saves them. So everything ends up in Review and Explore just like without help, and the CPU of the server has less to do. In a test with three cameras on two CPU cores, the detector used about half as much CPU time while one computer helped.

- **If a device answers too late, the server looks itself.** A device that turns out to be too slow is only asked again after a while.
- **Devices are checked.** Now and then, the server compares their answers with its own. A device that doesn't see what the server is certain about is left alone for some minutes.
- **What the server missed is saved as well.** If the device sees somebody in the live view whom the server doesn't know, it points the server there. The server then looks closer and starts to track them.
- **The server can rest meanwhile.** While a device follows everything that moves at a camera, the server only decodes [a small part of its video](./cpu_saver.md#while-watching), and the device tells it what happens in between.
- **Phones only help while they show a live view**, and with less of their time, so that they don't get hot.

Only devices of admins help, because the pictures can come from any camera. Everybody else still gets the boxes for the cameras that they may see.

### Settings

<ConfigTabs>
<TabItem value="ui">

Navigate to <NavPath path="Settings > System > Who does the AI" />.

| Field                      | Description                                                                                                                                        |
| -------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| **This device**            | Lets devices show boxes in the live view, and help the server. Everybody can still turn it off for their own device.                               |
| **This server**            | Turn it off if it's [too weak](#weak-servers). This one needs a restart.                                                                           |
| **Save what devices find** | Lets the devices of admins look at pictures for the server, and point it to what it missed. When this is off, the boxes are only there to look at. |

</TabItem>
<TabItem value="yaml">

```yaml
browser_detection:
  enabled: true
  save: true
  on_server: true
  order:
    - modal
    - device
    - server
```

</TabItem>
</ConfigTabs>

### Who goes first {#order}

<NavPath path="Settings > System > Who does the AI" /> has everybody who can find objects in one list: this device, [Modal](modal.md), and the server. Drag them into the order you want, or use the arrows. The first one that can do it, does it. Next to the list, it says in words what happens while somebody watches, and while nobody does.

- **Modal, then devices** is how it is at first. The devices only help until a GPU at Modal is awake.
- **Devices, then Modal** saves credit. A GPU at Modal only wakes up if the devices haven't kept up for about ten seconds, and falls asleep again when they do.
- **Whoever comes after the server has nothing to do**, because the server can always do it. That's different if it [doesn't detect](#weak-servers): then its place doesn't matter.

**Test** shows everybody the same picture with two people on it. It tells you whether they were found, how long that took, and draws the boxes onto the picture:

- **This device** is the one in front of you. It says whether its GPU or its CPU did it. If it was the CPU, **Why not the graphics card?** explains that.
- **Modal** has to wake up a GPU for the test, which can take a minute, and costs up to two cents.
- **The server** can be tried even if it doesn't detect. It loads the model for the test only, and tells you how much of its CPU one camera with movement would need. If it's more than a quarter, it's better to leave it off.

A new order counts at once. Only to turn the server on or off, Frigate has to restart.

### Weak servers

Some servers are too weak for any AI, or share their CPU with too much else. Turn off **This server** under <NavPath path="Settings > System > Who does the AI" />, and restart Frigate. It then loads no detection model at all. The server only records, notices motion, and cuts out the pictures that others look at:

| When                          | Who detects                                                                                           |
| ----------------------------- | ----------------------------------------------------------------------------------------------------- |
| An admin opens the live view  | Their device, right away                                                                              |
| Some seconds later            | [A GPU at Modal](modal.md), if you have set one up                                                    |
| Nobody has Frigate open       | Nobody. The server records, and only decodes the video now and then to notice motion.                 |
| At the next batch, or earlier | The GPU at Modal goes over the recordings, or a device of an admin [with time to spare](#second-look) |

So nothing is lost, but it's found later:

- **There are no alerts and notifications while nobody watches.** Whoever comes by then shows up in Review and Explore after the next batch, by default within about an hour. If you need to know at once, leave detection on the server on.
- **The recordings have to be there.** Turn on [recording](record.md), and keep recordings with motion for at least one day. The same page tells you if a camera doesn't do that.
- **While an admin watches, all cameras are looked at**, not only the one on the screen, and alerts and notifications work as usual.
- **If nobody answers for a moment**, for example because the device has lost its connection, objects are kept for up to ten seconds.

Other AI is turned on or off separately, such as [semantic search](semantic_search.md), [faces](face_recognition.md), [license plates](license_plate_recognition.md), and [audio detectors](audio_detectors.md). All of it runs on the server, so leave it off if the server is weak. Recognizing [people](/usage/people#recognize), [their vehicles' plates](/usage/plates), [packages](/usage/packages), [searching by words](/usage/search), and [sounds](/usage/sounds) is different: that's done by open devices and by Modal.

### Who is detecting right now?

<NavPath path="System > Detection" /> shows who looks at the pictures at the moment, how much each device takes over, and how the work was shared during the last 20 minutes. It also counts what the server missed and others have found.

**Who watches each camera** says for every camera whether the server goes through each picture itself, or rests because nothing moves or because a device [does the watching](./cpu_saver.md#while-watching). It also tells how much of the server's CPU time that saves.

## In recordings

When you play a recording, your device finds the objects in it as well, and draws the same boxes. A red dot marks those that the server has saved. Tap a box to see what it is, how long it had been there, and for a saved one the link to Explore. If the server has recognized a face or a license plate, the box carries that name.

**To save somebody the server missed**, tap their box, and select **Save**. They get their own entry in Review and Explore, with a snapshot. Keep watching, and what they do next becomes part of it. Only admins can do that, and only for what the camera [tracks](./objects.md).

Two buttons in the player's bar change the view, and stay as you left them:

- **Show boxes around objects** turns the boxes on or off.
- **Zoom in on what moves** is the same [auto zoom](#auto-zoom) as in the live view. To follow only one, tap their box, and select **Follow**.

What to expect:

- **At higher speeds**, the device has less time for each moment. If it falls behind, the boxes disappear until you play slower or stop, instead of being drawn in the wrong place. Auto zoom works at up to twice the normal speed.
- **When people walk close together**, a box can get the name or the entry of the one beside it.
- **The browser has to understand the video**, just like for the [second look](#what-it-can-and-cant-find).

## Second look

Live detection has to keep up with the cameras, so it works with small pictures, and there is no second chance. A recording has the full resolution, and it can wait until somebody has time.

So Frigate goes over the recordings of the last days once more. It starts with those in which something moved that nobody recognized. Whoever was missed is saved as a tracked object with a snapshot, and shows up in Review and Explore as if they had been noticed live. If they were noticed, but not for the whole time, their entry gets longer. Under **Found by**, Explore tells what was only found later. There are no notifications for that, since it is long over.

Who takes the second look:

- **Computers of admins that show Frigate** do it on their own, in a quarter of their time, as long as the page is visible and they don't run on battery.
- **Any device of an admin**, if you select **Check now** under <NavPath path="System > Detection" />. It works at full speed for as long as the page stays open. This way, you can put an old tablet to good use, for example.
- **[Kaggle](#kaggle)**, if you set it up.
- **[A GPU at Modal](modal.md)**, if you set it up, in batches while nobody is watching.

The server only hands out the pictures, which costs it next to nothing.

### What it can and can't find

- **The recordings have to be there.** If a camera only keeps recordings of what was detected, there is nothing left to find anybody in. Keep the ones with [motion](./record.md) for some days as well.
- **It looks at one picture every one to four seconds**, depending on how often the camera sends a complete picture. That is the _I-frame interval_ in the settings of most cameras. With one per second, it also finds those who only pass by quickly.
- **Something has to move.** What always stands in the same place isn't saved, since it is probably a mistake.
- **Your filters count.** Only what the camera [tracks](./objects.md) is saved, and [filters](./object_filters.md), masks, and zones apply as always. There is one exception: whoever is followed through at least five pictures, and further than their own size, may be 0.15 less certain than the `threshold` asks for. Hardly any mistake walks through the picture like that.
- **It knows the [common objects](./objects.md)** such as people, cars, and dogs, but not the additional ones of Frigate+ or your own model.
- **The browser has to understand the video.** For cameras that record in H.265, use Safari, or Chrome on a computer that can decode it. H.264 works everywhere.

### Settings

<ConfigTabs>
<TabItem value="ui">

Navigate to <NavPath path="Settings > System > Second look" />.

| Field                  | Description                                                        |
| ---------------------- | ------------------------------------------------------------------ |
| **Take a second look** | Turn it on or off.                                                 |
| **Days to go back**    | Older recordings are left as they are. The newest ones come first. |

</TabItem>
<TabItem value="yaml">

```yaml
second_look:
  enabled: true
  days: 7
```

</TabItem>
</ConfigTabs>

## Kaggle

[Kaggle](https://www.kaggle.com) is a website for data science that belongs to Google. Every account with a verified phone number can use a GPU there for about 30 hours a week, free of charge. Frigate can use some of that at night to take the second look with a large model, which finds more than anything that runs in a browser. No device has to stay open for it.

It can't be used for live detection. Nothing can connect to a script that runs at Kaggle, it takes minutes to start, and 30 hours are not even two days of a week.

### What leaves your network

This is off until you set it up, because it sends pictures from your cameras to the internet:

- **Uploaded** are single pictures from recordings with motion, as they were recorded. They go to _your_ account, as a private dataset. Neither the names of the cameras nor the times are uploaded, but a clock that the camera itself writes into the picture can be read, of course.
- **Afterwards**, Frigate deletes the dataset, the script, and its results at Kaggle. If that fails, it tries again every hour, and tells you so under <NavPath path="System > Detection" />.
- **While they are there**, Kaggle can access them like everything else in an account. If you don't want that, leave this off. A computer or a tablet can take the second look at home.

In [local mode](local_mode.md), Frigate never contacts Kaggle.

### Set it up

1. Create an account at [kaggle.com](https://www.kaggle.com), and verify your phone number in [its settings](https://www.kaggle.com/settings). Without that, there is no GPU.
2. Select **Generate New Token** in the [API settings](https://www.kaggle.com/settings/api), and copy the token.
3. In Frigate, open <NavPath path="Settings > System > Second look" />, turn on **Use Kaggle at night**, and paste the token. **Test** tells you whether it works and how many hours are left this week.
4. Save. To see it work right away, select **Start now** under <NavPath path="System > Detection" />. Otherwise, it starts the next night.

:::warning

Use your own account, and only one. Kaggle's [terms](https://www.kaggle.com/terms) are for personal, non-commercial use, and it [doesn't allow](https://www.kaggle.com/aup) several accounts to get around its limits. You could lose access to all of them.

:::

### Settings

<ConfigTabs>
<TabItem value="ui">

Navigate to <NavPath path="Settings > System > Second look" />.

| Field                   | Description                                                                                                                             |
| ----------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| **Use Kaggle at night** | Turn it on or off.                                                                                                                      |
| **API token**           | The token from Kaggle. It is never shown again after you have saved it.                                                                 |
| **Start hour**          | When the upload starts, by the clock of the server.                                                                                     |
| **Upload limit (MB)**   | How much may be uploaded each night. This is what limits how much gets checked: a picture has about 0.1 MB in Full HD and 0.4 MB in 4K. |
| **GPU hours per week**  | How much of the free GPU time Frigate may use. Every night gets an equal share, so there is some left at the end of the week.           |

</TabItem>
<TabItem value="yaml">

```yaml
second_look:
  kaggle:
    enabled: true
    token: "{FRIGATE_KAGGLE_TOKEN}"
    start_hour: 2
    max_upload: 500
    hours_per_week: 28
```

`{FRIGATE_KAGGLE_TOKEN}` stands for a variable that is [set elsewhere](./advanced/system.md#substitution-sources-and-precedence), for example in the environment of the container, so that the token doesn't have to be in the config file.

</TabItem>
</ConfigTabs>

With the default limit of 500 MB, one night is enough for roughly 5,000 pictures in Full HD. That is an hour and a half to several hours of motion, depending on how often your cameras send a complete picture. What doesn't fit is up the next night, and devices that show Frigate go on with it in the meantime.
