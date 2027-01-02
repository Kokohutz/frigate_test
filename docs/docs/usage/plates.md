---
id: plates
title: License plates
---

import NavPath from "@site/src/components/NavPath";

Frigate can read the license plates of cars, trucks, buses, and motorcycles. You see which vehicle was there and when, and once you've said whose it is, it gets that name every time it comes back.

The AI for it doesn't run on your server. Your [open devices](#who-reads) read the plates, or [Modal](/configuration/modal) while none is open. Your server only compares what they've read.

:::note

In many places, there are laws about reading license plates, above all those of strangers on public streets. Find out what applies where you live before you turn it on, and only point it at places where you may use it.

:::

## Turn it on {#settings}

Open **People** in the menu, and then **License plates**. Select **Turn on**. That's all it takes: if no camera looks for vehicles yet, all of them do from then on.

You can also do it under <NavPath path="Settings > Global configuration > License plates" />. Select **One camera** to leave out a camera, for example one that mostly sees the street. The page also tells you who reads the plates at the moment, and what happens while nobody has Frigate open.

In the config file, it looks like this:

```yaml
plates:
  # Optional: Read license plates (default: shown below)
  enabled: True

cameras:
  street:
    plates:
      # not on this camera
      enabled: False
```

## Does your camera see them well enough? {#camera}

A plate has to be **about 60 pixels wide** in the picture of the camera. Seen from the front or the back, a plate takes up about a seventh to a fifth of the width of a car. So the car should be 300 to 450 pixels wide, which is about a quarter of a Full HD picture.

| Width of the plate | Of ten plates in single pictures, so many are read right |
| ------------------ | -------------------------------------------------------- |
| 60 pixels or more  | 9 or 10                                                  |
| 50 to 60 pixels    | 8 or 9                                                   |
| 40 to 50 pixels    | 6 or 7. Frigate always calls them unclear                |

We've measured that with photos from Europe, the United States, and Brazil. Frigate looks at several pictures of each vehicle and lets them vote, which makes it better: in 184 tests with five pictures each of moving cars, it got 97 of 100 plates right. It said so itself for 92 of them, and was wrong about none of those.

What helps:

- **Record the best video that the camera has.** Plates are looked for in the [recordings](/configuration/record), which are often much sharper than the small picture for detection.
- **Get closer, or zoom in** to where vehicles have to slow down, such as a gate or a driveway.
- **Look along the way, not across it.** From the side, a plate is too narrow.
- **Mind the night.** Headlights and a plate that reflects the camera's own light make the picture too bright around it. A shorter exposure time in the camera's own app helps.

It knows the digits and the letters from A to Z. We've tried plates from 30 countries. Most are read well, but the ones from the United Arab Emirates and Saudi Arabia hardly ever are.

## What you see {#page}

**People** > **License plates** lists the vehicles, the latest one first, with a picture of the plate.

- **Search** for a part of a plate. As some characters look the same from a distance, O, Q, D and 0 count as the same, and so do I and 1, and B and 8.
- **Unclear** means that not every character could be read for certain. Select **Only unclear ones** to go through them.
- **Correct a plate** by selecting the vehicle. If nobody can read it, say so, and Frigate forgets it.

The plate also shows up wherever the vehicle does: at its box in the live view, in the [history](history.md), and in [Explore](explore.md), where you can also filter by it.

## Say whose it is {#names}

Select a vehicle, and enter a name, such as "Anna's car". From then on:

- Every vehicle with this plate gets the name, also those from before.
- It's in the list on the page **People**, with everything that was seen of it, day by day.
- The live view shows the name at the box, a few seconds after the vehicle has come close enough.

A vehicle can have more than one plate, for example a different one in the front, or a new one. Open its page, and select **Add a license plate**. There, you can also enter the plate of somebody who hasn't been there yet.

When a vehicle without a name has been there on three days or more, Frigate asks: **Whose are these?** Give it a name, or select **Don't ask again**.

If you've entered [known plates](/configuration/license_plate_recognition#matching) in the config file, their names count here as well.

## Be told about it {#messages}

On the page of a vehicle, select **Tell me next time**. Or make a [rule for messages](/configuration/messages), and enter a name or a plate under **Only these people or vehicles**. It doesn't matter whether you type spaces. To be told when somebody does **not** come, choose that in the rule. For every vehicle whose plate has no name, select **Tell me about unknown ones** at the top of the page with the license plates.

In [Home Assistant](/integrations/home_assistant_devices), each camera has a sensor with the last license plate, or the name of the vehicle.

Don't let anything depend on it that matters, such as opening a gate. Anybody can print a plate.

## Who reads them {#who-reads}

| When                                          | What's read                                                             |
| --------------------------------------------- | ----------------------------------------------------------------------- |
| An admin watches a camera live                | The plates in that picture, a few seconds after they are close enough   |
| An admin has Frigate open on a computer       | Everything on all cameras, from recordings, soon after the vehicle left |
| Nobody has it open, but you have set up Modal | Everything, with the [next batch](/configuration/modal)                 |
| Nobody has it open                            | Nothing yet. Vehicles wait for up to 30 days until somebody opens it    |

Phones, and laptops on battery, read what you watch live. For the recordings, they only take the time while the page **People** is open.

## What it saves, and who gets to see it {#privacy}

- **What the plate says**, with the vehicle, for as long as Frigate keeps it. Plates that you've given a name stay until you remove them.
- **A small picture of the plate**, so that you can check it. Frigate keeps the latest 5,000.
- **Pictures leave your server** only for your own open devices, and for Modal if you've set that up. It gets pictures of the vehicle and [doesn't keep them](/configuration/modal#what-leaves-your-network), nor does it get to know where they're from or whose vehicle it is. While [local mode](/configuration/local_mode) is on, nothing is sent there.
- **Only admins** see the page with the plates. But everybody who may see a camera can see the plates of its vehicles in the history and in Explore.
- **To delete the pictures of plates**, turn it off, and then select **Delete them**.

## The server's own way {#on-the-server}

Frigate also has [license plate recognition](/configuration/license_plate_recognition) on the server itself. It needs no open device, but a much stronger server, with at least AVX2. It's off at first. You find it on the same page of the settings, under **The server itself**. You don't need both.
