---
id: paths
title: Paths
---

The **paths** show where people, vehicles, and animals went in the picture of a camera. Draw a line or an area on it to find out who was there, today or on any day that Frigate still remembers.

This costs the server next to nothing. It notes the places while it tracks an object anyway, and the device in front of you does the drawing and searching.

## Open the paths

- **On a computer**, select **Paths** in the sidebar, or press `Ctrl+K` and search for "Paths".
- **On a phone or tablet**, open the menu with the gear. **Paths** is under **Features**.
- **From a camera on the Live page**, use the button next to **History**.
- **While you watch a recording**, open the menu **Actions**, or on a phone the one with the gear at the top. This shows the day of that recording.

Everybody who may see a camera may see its paths, too.

## Read the picture

Each line is the way of one object, from where it was seen first to where it was seen last.

| Color  | What it was                       |
| ------ | --------------------------------- |
| Blue   | People                            |
| Orange | Vehicles, from bicycles to trucks |
| Green  | Animals                           |
| Gray   | Everything else, such as packages |

- **Who is there right now** has a dot where they are. Their line grows while they move.
- **Point at a line**, or tap it, to see who that was and when. Another click plays the recording. It starts 3 seconds earlier, with the path on top of it.
- **On a busy day**, single lines would hide each other. Then the picture shows how many went the same way: the brighter, the more.

Below the picture, the bars tell when it was. Click a bar, or drag the ends of the time, to see only a part of the day. With the calendar, you can choose another day, or several days at once. If there was more than one kind of object, such as people and cars, you can choose which ones to see. If some of them did what [hardly ever happens there](/usage/unusual), **Unusual** shows only those.

## Say who they are

Select somebody in the list, then **Who is this?**, and enter their name or pick one that you have used before. From then on, that name is on everything of that person: here, in the review, and in Explore.

To do that for many at once, use **Name several** above the list. Tap everybody who is the same person, or **All** if you have already narrowed it down, for example to those who crossed a line in the morning. Then tell who it is.

As soon as there are names, you can choose them below the kinds of objects. That shows only where Sam went, or only those who have **no name yet**. This is in the address of the page, too.

The page [People](/usage/people) shows everybody who has a name, and pictures of all those who have none yet. Only admins can give names. It works for pets, cars and everything else, too. If you let Frigate [recognize people](/usage/people#recognize), they get their name by themselves the next time.

## Find out who crossed a line

1. Select **Line**. Frigate puts the line across the path that is used most.
2. Drag the line, or one of its ends, to where you need it. **Draw it on the ground**: what counts is where somebody stands, which is the middle of the lower edge of their box.
3. The numbers at the line tell how many went to each side. Select one to see only those.

Who goes there and back crosses the line twice, and is in the list twice.

## Find out who was in an area

Select **Area**, and drag the area or its corners. The list tells how long each of them stayed. Who leaves for less than 3 seconds is still on the same visit.

## Be told next time

If you want to know when somebody crosses this line, or gets into this area, select **Tell me next time** below the picture. It shows how many [messages](/configuration/messages) that would have been in the last 7 days. Choose the hours and where to send it, and that's it. Only admins can do that.

## Watch them one after the other

**Play all** plays what everybody in the list did, the newest first. It goes on to the next one 5 seconds after somebody has crossed the line, or when they have left the area, but after 20 seconds at the latest.

Some ideas:

- **What happened to the parcel?** Draw an area around the place where it was, and play all.
- **How many cars left, and when?** Draw a line across the driveway, choose **Car**, and select the number at the side of the street.
- **Who walks past, and who comes to the door?** Look at the lines of a whole week, then draw an area in front of the door.

Frigate remembers your last line and your last area for each camera, on this device only. They are also in the address of the page, so you can bookmark it, or send it to somebody else who may see that camera.

## Good to know

- **There are only paths of [tracked objects](/usage/explore) that were saved**, and only as long as Frigate keeps their snapshot or recording. You choose how long that is with the retention of [snapshots](/configuration/snapshots#snapshot-retention) and [recordings](/configuration/record#configuring-recording-retention).
- **A path is a bit simpler than the real way.** Frigate notes a new place when somebody has moved by about a twentieth of the picture. So the last step before they left can be missing. Draw a line a bit away from the edge of the picture.
- **Somebody can have more than one path.** Whoever disappears behind a tree for a while is a new object afterwards.
- **On a camera that turns**, the paths don't match the picture, because each place is noted the way the picture was at that time.
- **To be told when somebody is in a place**, set up a [zone](/configuration/zones) there instead. Paths look back, zones look ahead.
