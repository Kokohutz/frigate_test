---
id: people
title: People
---

import NavPath from "@site/src/components/NavPath";

On the page **People**, you say who somebody is. From then on, their name is on everything that was recorded of them: in the review, in the history, in Explore, and in the [paths](/usage/paths).

It shows the pictures of people that Frigate has saved anyway, so it works on the weakest server. If you like, Frigate can also [recognize people](#recognize): name somebody once, and they get their name by themselves the next time.

## Open the page

Select **People** in the sidebar, or on a phone in the bar at the bottom. On a computer, `Ctrl+K` and "People" works, too.

It starts with everybody who has **no name yet**, the newest ones first. Scroll down to go back in time.

## Say who somebody is

1. Select a picture. It gets larger, and with the button in its middle, you can play the recording.
2. Type in a name, or choose somebody who has one already.
3. The next picture comes by itself. So you can go through many of them, one after the other. If you don't know somebody, go on with the arrow.

There are two quicker ways:

- **Several at once**: select **Name several**, tap every picture of the same person, and say who it is. On a phone, you can also press on a picture for a moment, and on a computer hold `Ctrl` while you click. Hold `Shift` to choose everything in between, too.
- **On a computer, drag a picture** onto somebody in the list. If you have chosen several, they all go along.

You've made a mistake? The message that shows up has an **Undo** button for a few seconds.

You can also give names in other places: **Who is this?** is next to people in the [history](/usage/history), in [Explore](/usage/explore), in the [paths](/usage/paths#say-who-they-are), on the page of a camera on a phone, and on a box in the live view that you tap.

## Let Frigate recognize people {#recognize}

Turn it on with **Let Frigate recognize people** at the top of the page, or later with **Recognition is off** in the upper right corner. It's also in the settings, under <NavPath path="Settings > Enrichments > Recognizing people" />.

From then on:

- **It asks you who somebody is, but only once for many pictures.** Pictures of the same person are put together: "Who is this?" if nobody knows them, and "Is this Anna?" if they look like somebody with a name. Give them all a name with one click. If one of them is somebody else, open the pictures and tap them first, and they're left out. **Don't ask again** is for those who don't matter to you, such as the mail carrier.
- **They get their name by themselves** the next time their face can be seen well. It shows up in the history, in Explore, in the paths, and while you watch a camera live, at the box around them.
- **[Messages](/configuration/messages) can be about somebody**, such as "Tell me when Anna comes", or about [everybody you don't know](/configuration/messages#strangers).

If you'd rather decide each time, turn off **Give names without asking**. Then you're asked "Is this Anna?" instead.

### Who does the work

Not your server. It only compares numbers, which takes it a fraction of a second for each person.

- **Open devices of admins** look at the pictures. A computer that's plugged in does that wherever you are in Frigate. Phones, and laptops on battery, only do it while the page **People** is open, to save the battery. While you watch a camera live, every device also looks at the people in front of you.
- **[Modal](/configuration/modal)** does it when nobody watches, if you've set it up. It stays within the limit for each month that you've chosen.

If you turn it on for the first time, there may be thousands of pictures. The latest ones come first, up to 30 days back. How far it has got, and who is at work, is behind **Recognition is on**.

### What it goes by

- **The face decides.** Somebody only gets a name by themselves if their face fits for certain. From behind, from far away, or in the dark, nobody can tell, so they stay without a name.
- **Clothes only lead to a question.** Whoever wears the same clothes on the same day may be the same person, so you're asked. If somebody looks entirely different than earlier that day, even a similar face only leads to a question.
- **It learns from what you say.** Each picture that you name helps, best from the front and in good light. If you say that somebody isn't Anna, that counts for others who look like them, too.

### Check the names

The page of a person says how many pictures got the name by themselves. Select **Check them** to see only those. Tap everybody who is somebody else, and confirm the rest.

It's not perfect:

- **People who look very much alike** can be mixed up, such as twins, or people with the same uniform and sunglasses. Name both of them, as then it knows that there are two.
- **In a crowd**, the box around somebody can go over to somebody else who walks past. In the live view, a name can be at the wrong person for a moment. If it stays there, tap them and tell who it is. The history is checked again with the recordings.

So don't let anything depend on it that matters, such as opening a door.

### What it saves, and who gets to see it

- **Numbers about the face and the clothes** of each person, in the database on your server. No other pictures are saved than those that are there anyway. The numbers are deleted together with the picture that they're from. Only those of people whom you have named yourself stay, so that they are still known after a long holiday.
- **Pictures leave your server** only for your own open devices, and for Modal if you've set that up. Modal gets no names, and [doesn't keep the pictures](/configuration/modal#what-leaves-your-network). While [local mode](/configuration/local_mode) is on, nothing is sent to Modal.
- **To delete what it has learned**, turn it off, and then select **Delete it**. Names and pictures stay as they are.

:::note

In many places, there are laws about recognizing people by their face, also with your own cameras. Ask the people you want to name, and find out what applies where you live before you turn it on.

:::

## Look somebody up

Select somebody in the list to see all pictures of them, day by day. Above them is when and where they were seen the last time. **Paths** shows where they went.

If one of the pictures shows somebody else, select it, and then **That's somebody else**. If it shows them especially well, select **Use as profile picture**.

## Change or remove a name

Select the pencil next to a name.

- **Correct it**: the new name shows up everywhere, also on old recordings. [Messages](/configuration/messages) that wait for this person know them by the new name.
- **Two names for the same person**: choose the other one from the list. All pictures are under that name then. This can't be undone.
- **Remove the name**: the pictures and recordings stay, but have no name again.

## Good to know

- **Names stay, pictures don't.** Pictures are there for as long as Frigate keeps the [snapshots](/configuration/snapshots#snapshot-retention) and [recordings](/configuration/record#configuring-recording-retention). Somebody who wasn't seen for longer than that stays in the list with their name and profile picture.
- **Animals and vehicles** can have names, too. Give them one in the history or the paths, and they are in the list below the people. Vehicles can be recognized by their [license plates](/usage/plates).
- **Only admins can give and change names.** Everybody else can look, but only at the cameras that they may see.
- **There's a second way to recognize faces**, which works on the server itself: [face recognition](/configuration/face_recognition). It needs a much stronger server, but no open devices. You don't need both.
