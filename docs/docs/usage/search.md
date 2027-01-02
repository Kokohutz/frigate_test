---
id: search
title: Search by words
---

import NavPath from "@site/src/components/NavPath";

Say what you're looking for, like "red pickup" or "person with a backpack", and [Explore](explore.md) shows the saved pictures that fit. It also finds others that look like a picture you already have.

The AI for it doesn't run on your server. Computers that have [Frigate open](#who-looks) tell once for every saved picture what it shows, or [Modal](/configuration/modal) does. Your words are got ready by the device on which you search. The server only compares numbers, which takes it a fraction of a second.

## Turn it on {#settings}

Open <NavPath path="Settings > Enrichments > Search by words" />, and turn on **Search by words**. Below it, you see how many pictures can be found already, and how many still wait.

In the config file, it looks like this:

```yaml
picture_search:
  # Optional: Look at every saved picture once (default: shown below)
  enabled: False
```

Pictures from before you turned it on are looked at as well, the latest ones first.

## Search {#search}

Type into the field at the top of Explore, and press Enter. You can add [filters](explore.md#filter-reference) for the camera, the time, or the label, and that helps: with the label **Car**, "red" is enough.

- **Describe what's in the picture**, in English: "blue jacket", "white van", "person with a dog". The model doesn't know names, places or times.
- **The first time takes longer**, as your device downloads 54 MB. After that, it only takes about a second. Words that somebody has searched for before are known already.
- **Nothing fits** is a real answer. Frigate doesn't show you the least bad pictures if there's no fox in any of them.

To find others that look like a picture, open its menu, and choose **Find similar**. That's not a way to recognize somebody, only what looks alike. For that, there's [People](people.md).

In **Settings** on the same page, you choose whether to search in the pictures, in the [descriptions](/configuration/genai/genai_objects), or in both. What's found by its description has a small sign.

## Colors, types and animals {#looks}

Once a picture of a vehicle or an animal has been looked at, Frigate also writes down what it's sure about, like **Red pickup** or **Fox**. You see that on the picture and in its details, without searching for anything.

- **Find all of them:** in Explore, open **More Filters**, and choose under **Looks like**. Red, blue and pickup together mean a pickup that's red or blue.
- **Hear about the next one:** in a [message](/configuration/messages#looks) about cars or animals, choose what they have to look like.

| What    | What Frigate can tell                                                                                                                                                                     |
| ------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Color   | Black, white, gray, red, blue, green, yellow, orange, brown, purple, pink. Only in daylight, as most cameras only show gray at night                                                      |
| Vehicle | Car, pickup, van, bus, truck. From the front, a pickup may look like a car                                                                                                                |
| Animal  | Dog, cat, fox, coyote, bear, bobcat, deer, wild boar, raccoon, skunk, opossum, groundhog, squirrel, chipmunk, rabbit, rat, hedgehog, bird, duck, chicken, turkey, horse, cow, sheep, goat |

It only says something if it's certain enough. In our test with 1,737 pictures of vehicles, it named the color of 62 in 100, and 92 in 100 of these were right. For the type, these were 71 and 95 in 100, and for animals, most of them at night, 40 and 95. An animal has to be detected first: cameras only look for the kinds you've chosen, such as dog, cat or bird, but what's taken for a dog may turn out to be a fox.

## How well it works {#limits}

It looks at the small picture that Explore shows, so it can only find what you can make out there, too. We've tried it with 2,500 pictures of people in streets, and looked at the first 20 results for each of many searches: about two in three fit.

| Works well                                                     | Often goes wrong                                  |
| -------------------------------------------------------------- | ------------------------------------------------- |
| Backpacks, shorts, patterns, and black, white or blue tops     | The color of trousers, handbags, phones, and hats |
| Vehicles and their color, pickups, vans, trucks, and minibuses | The make of a car, and letters or numbers on it   |
| Whether there's an animal, such as a dog or a deer             | How many there are, and who is doing what to whom |

Telling animals apart is harder: in 515 pictures, most of them taken at night by wildlife cameras, it was right about two in three. So it only [names one](#looks) if it's certain.

Colors at night are a guess, as many cameras only show gray then.

## Who looks {#who-looks}

| When                                          | What happens                                                      |
| --------------------------------------------- | ----------------------------------------------------------------- |
| An admin has Frigate open on a computer       | New pictures are looked at soon after they're saved               |
| Nobody has it open, but you have set up Modal | They are looked at with the [next batch](/configuration/modal)    |
| Nobody has it open                            | Nothing yet. They wait until an admin opens Frigate on a computer |

Phones, and laptops on battery, don't help with this. A computer has to download the model for it once, which has 97 MB. It's the same one that [notices packages](packages.md).

Everybody can search, on phones as well, and only sees what they may see anyway.

## Or let the server do it {#server}

[Semantic search](/configuration/semantic_search) does the same on the server, all the time, and can also [trigger](/configuration/semantic_search#triggers) something when a picture looks like another one. That takes at least 8 GB of memory and a processor with AVX, so it's not for weak servers. If both are on, Explore searches with what the devices have found out.

## What leaves your server {#privacy}

The small pictures go to your own open devices, and to Modal if you've set that up. Modal [doesn't keep them](/configuration/modal#what-leaves-your-network), and doesn't get to know which camera or what time they're from. What you search for never leaves your own network. While [local mode](/configuration/local_mode) is on, nothing is sent to Modal.
