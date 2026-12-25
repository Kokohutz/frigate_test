---
id: unusual
title: Unusual activity
---

import NavPath from "@site/src/components/NavPath";

Most of what a camera sees is the same every day. Frigate learns what that is, for each camera on its own, and points out **what hardly ever happens there**: somebody at the door at three in the morning, a person along the back fence, or a car that waits for much longer than all others.

There is no AI model involved, and nothing leaves your server. Frigate only counts on how many days something happened, which costs next to no CPU time.

## What stands out

| Mark               | What it means                                                                                         |
| ------------------ | ----------------------------------------------------------------------------------------------------- |
| **Rarely here**    | There is hardly ever one of these in front of this camera, such as a dog in the yard.                 |
| **Unusual time**   | There is hardly ever one here at this time of the day, or not at this spot.                           |
| **Unusual place**  | It goes where others don't go.                                                                        |
| **Unusually long** | It stays for more than a minute, and more than three times as long as nearly all others.              |

"Hardly ever" means on none of the days before, or on only one day of the last four weeks.

## Where you see it

- **In Review**, the tab **Unusual** has only these items. It shows up as soon as there is one to review. On the pictures in the other tabs, a white mark tells the reason. Select the mark to watch the recording together with the explanation.
- **In Explore**, the pictures have the same mark, and the details explain it. Under **More Filters**, choose **Only what's unusual**, or type `unusual:yes` in the search.
- **On the Live page**, the mark is next to the icons of what is there right now.
- **The [auto view](/usage/auto_view)** brings it to the front first, and tells the reason.
- **Among the [paths](/usage/paths)**, select **Unusual** to see only those.
- **The [daily recap](/integrations/assistants)** of the assistants mentions it, and the [AI summaries of review items](/configuration/genai/genai_review) take it into account.

Everybody who may see a camera sees its marks, too.

## Only be notified about what's unusual

A phone that buzzes for every person soon gets ignored. In <NavPath path="Settings > Notifications" />, turn on **Only what's unusual**, for all cameras or for single ones. Then Frigate only sends the alerts in which something stands out.

As long as Frigate doesn't know yet what is usual, it still sends every alert, so nothing gets lost. Alerts for sounds are always sent.

## When it's normal after all

Did you hire a gardener, or does the new neighbor come home late? Open the explanation, in the recording or in Explore, and select **That's normal here**. The mark disappears, and others like it don't stand out for the next four weeks. By then, it has happened often enough to be usual, or it is unusual again.

**Undo** takes that back. Only admins can do both, because it applies to everybody.

## What Frigate has learned

<NavPath path="Settings > Camera configuration > Review" /> shows for each camera at which hours there usually is somebody or something: the stronger the color, the more often. Point at an hour, or tap it, to see on how many days that was. Below that is what you've called normal.

After you've moved a camera, select **Learn anew**, because its places have changed.

To turn all of this off, use the switch **Point out what's unusual**, for all cameras or for single ones:

```yaml
review:
  unusual:
    enabled: False # default: True
```

## How it learns

- **It takes a week.** Frigate has to know at least 7 days before it points anything out. If it was running before, it reads what it has saved over the last four weeks right after the start, so it often knows enough at once.
- **After four weeks, it forgets.** So it gets used to a new season by itself.
- **An hour earlier or later is the same time.** Somebody who comes home at 6 pm instead of 5 pm doesn't stand out.
- **It doesn't tell weekdays from weekends.** Somebody who comes once a week stands out the first one or two times, and is usual from then on.
- **Who has a name is never unusual**, whether it's from [face recognition](/configuration/face_recognition) or from a [known license plate](/configuration/license_plate_recognition).
- **It keeps quiet where everything differs.** If people wander about in a park, everyone goes a new way. Frigate notices that it would have to point out too many of them, and leaves it.
- **Vehicles, animals, and things only count once they have moved.** Otherwise, a parked car would stand out each time something was in front of it.
- **On a camera that [follows objects with its motor](/configuration/autotracking)**, only the time and the duration count, because its picture shows another place each time.

## Good to know

- **It's a hint, not an alarm system.** Not everything unusual is bad, and not everything bad is unusual. A burglar who walks to the front door at noon does the same as the mail carrier.
- **Expect some ordinary things among it**, about one every few days for each camera. That gets less over the first weeks.
- **Frigate can only learn from objects that it [tracks](/configuration/objects)** and saves. The longer it keeps [snapshots](/configuration/snapshots#snapshot-retention) or [recordings](/configuration/record#configuring-recording-retention), the more it knows after the first start.
- **What it has learned is in the file `/config/habits.npz`**, which only Frigate can read. You can delete it while Frigate is stopped. Then it starts from what's in the database.
- **Other systems get it, too**: as `unusual` in the [MQTT messages](/integrations/mqtt#frigateevents) about objects and review items, and from the API.
