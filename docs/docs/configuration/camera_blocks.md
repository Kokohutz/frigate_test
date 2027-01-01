---
id: camera_blocks
title: What cameras do
---

import NavPath from "@site/src/components/NavPath";

What should a camera look for, where, and what happens then? You set that by putting blocks onto its picture. Each block is tried out right away, with the real camera, and saved once it works. So you never have to guess whether a setting does what you want.

<NavPath path="Settings > Global configuration > What cameras do" /> is what the settings open with. You need to be an admin for it.

## Put a block in place

1. **Choose a camera** above the picture, or **All cameras** for a setting that counts everywhere.
2. **Drag a block onto the picture.** Pressing it is enough, too. With a zone, let go where you want it.
3. **Watch the test.** The block goes from **Building** over **Testing** to **Working**, and the picture tells you what's going on.
4. **That's it.** What works is saved at once, and counts right away. If it wasn't what you wanted, select **Undo**.

The sentence next to the picture says what the camera does by now, such as _Looks for people and cars. When somebody comes into the zone, you get a message by Telegram._ Select a word in it to change that part.

## What the tests do

| Block                             | How it's tested                                                                                                                                                             |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **People**, **Cars**, **Animals** | The device in front of you looks at ten live pictures, and tells you what it has found. If nothing is there right now, it counts what was found in the last 24 hours.       |
| **Sounds**                        | Frigate checks whether the camera sends any sound with the video that's recorded, and tells you who [listens](../usage/sounds.md#who-listens) to it.                        |
| **Zone**                          | Everybody's way through the picture in the last 24 hours is compared with it. A zone that nobody came through isn't saved, but Frigate can put it where they walk.          |
| **Ignore an area**                | Frigate tells you how much of all movement was in there, and warns you if you'd no longer see some of the people.                                                           |
| **Record**                        | The camera records for a moment until there's a real file. From its size, Frigate knows how many days fit on your disk. If that's too many, it offers the number that does. |
| **Tell me**                       | You get a real message with a picture from this camera, and say whether it has arrived.                                                                                     |

**Known people** leads to the page where you turn on [recognizing people](../usage/people.md#recognize), as they need a name first.

### When a test fails

Then nothing is saved. The block says what's wrong, and offers what helps most often, for example **Use 3 days** or **Put it where they walk**. If you know better, for example as nobody was at home yesterday, select **Save anyway**.

### Zones by hand

Drag a corner to change a zone, or drag the whole of it. While you do, you see how many people would have come through. The arrow keys work as well. While somebody stands in a zone, it lights up.

A new zone also decides what's an [alert](review.md): **Only what comes in here is an alert** can be turned off on its card. There's more about zones on [their own page](zones.md).

## Ready-made setups

**Somebody comes to the door**, **A car drives in**, and **Pets and wild animals** put several blocks in place, one after the other. Each is tested on its own, and you see all of it happen.

## One camera or all of them

A block that's set for all cameras counts for each camera that has nothing of its own. The bottom line of each card says where its setting comes from:

- **Set for all cameras**: change it here, and this camera gets a setting of its own. The others stay as they are.
- **Own setting of this camera**: **Same as all cameras** takes it away again.
- **Only on this camera**: that's always so for zones and ignored areas.

## The config file

The blocks change nothing but `config.yml`, and only the lines that they're about. **What stands in config.yml** shows you these lines. If you change the file by hand instead, the blocks show that as well. **Undo** puts back exactly what was there before.

```yaml
cameras:
  front_door:
    objects:
      track:
        - person
        - car
    zones:
      zone_1:
        friendly_name: Zone
        coordinates: 0.31,0.69,0.49,0.69,0.49,0.99,0.31,0.99
    review:
      alerts:
        required_zones:
          - zone_1
```

Everything else about a camera, such as its video, is on the pages under **More for cameras**.

## If something doesn't work

- **Nobody could look for it**: neither this device nor anything else can look for objects right now. See [who detects](browser_detection.md).
- **Model can't**: the model that Frigate uses doesn't know this kind of object.
- **No video is meant for recording**: give one of the camera's streams the role `record`, see [cameras](cameras.md).
- **No sound**: most cameras have a switch for their microphone in their own app. If only another video of the camera has sound, record that one.
