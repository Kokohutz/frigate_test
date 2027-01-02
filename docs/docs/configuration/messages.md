---
id: messages
title: Messages
---

import NavPath from "@site/src/components/NavPath";

**Tell me when…** somebody comes at night, a car stops in the driveway, the smoke alarm goes off, or the kids aren't home from school by three. You choose what you want to know about, and Frigate sends you a message with a picture when it happens: as a push notification, or in Telegram, Discord, Slack, or ntfy.

[Notifications](notifications.md) are the quick way to hear about every alert. Messages are for something specific. You can use both at the same time.

## Make a rule

1. **Open <NavPath path="Settings > Notifications > Messages" />**, and choose what comes closest, such as **Somebody comes at night**. You need to be an admin for that.
2. **Say who, where, and when.** All of that is optional. A rule without any of it is about everything that Frigate [tracks](objects.md).
3. **Look at what it would have sent** in the last 7 days. That's beside the settings, or below them on a phone, and changes right away while you try things out. So you don't have to wait for days to find out that it's far too much.
4. **Choose where to send it.** If you haven't used that messenger before, set it up right there.

### From the paths

It's even easier on the page [Paths](/usage/paths). Draw a line or an area on the picture, see who was there, and if that's what you want to know about, select **Tell me next time**.

### Who or what

Choose people, cars, or whatever else your cameras look for. With **Only these people or vehicles**, it has to be somebody with a name, or a certain [license plate](/usage/plates). Such a message comes as soon as they are recognized, which can take a few seconds.

People get their name by themselves if you let Frigate [recognize them](/usage/people#recognize). That takes an open device, or a GPU at Modal, so it may only happen after they have left. The message then tells when they were there. If that's more than 3 hours ago, there's none any more.

**Only if it's unusual** leaves out what's normal on this camera at this hour, see [unusual activity](/usage/unusual).

### When a package is left or taken {#packages}

**A package is left or taken** is a ready-made rule about [packages and bags](/usage/packages). It's there once a camera notices them. It takes Frigate open on a computer, or a GPU at Modal, and the message comes after whoever it was has gone. Rules about everybody and everything don't tell you about packages, only those in which you've chosen them.

### When somebody unknown comes {#strangers}

**Somebody unknown comes** is a ready-made rule for everybody you gave no name. In other rules, it's the switch **Only strangers**. It needs [recognition](/usage/people#recognize), and at least one person with a name whose face Frigate knows.

- **People:** there's only a message if their face could be seen well, and isn't like that of anybody with a name. Whoever wears the clothes that somebody with a name wears that day isn't a stranger either. From behind, from far away, or in the dark, nobody can tell, so there's no message. To hear about everybody, use a rule without this switch.
- **Vehicles:** there's a message about each clear [license plate](/usage/plates) without a name.

It takes an open device or Modal to look, so the message may come after they have left, like those about somebody with a name.

Now and then, somebody you know is taken for a stranger. In our test with photos from different days, as cameras would show them, that happened in about 4 of 100 visits if somebody was known from four pictures, and in about 12 if it was only one. So give the people at home a name in several pictures. About 8 of 10 strangers whose face could be seen that well were noticed.

This is a help for everyday life, and doesn't replace an alarm system.

### When something looks like this {#looks}

If a rule is about vehicles or animals, you can choose what they have to look like, such as a **red** or **blue** **pickup**, or a **fox**. It's part of the [search by words](/usage/search#looks), so that has to be on.

It takes Frigate open on a computer, or Modal, to tell, and only after it has left. So the message comes a little later than others. Frigate often isn't certain, above all about colors at night, and then there's no message. To hear about every car, use a rule without it.

### Where

| Part of the picture | What it tells you about                                                                                             |
| ------------------- | ------------------------------------------------------------------------------------------------------------------- |
| **All of it**       | Everybody who comes into the picture.                                                                               |
| **Zones**           | Who gets into one of your [zones](zones.md).                                                                        |
| **Line**            | Who crosses a line that you draw, in both directions or only in one. For example only who comes in, not who leaves. |
| **Area**            | Who gets into an area that you draw. It's only for this rule, so it changes nothing else, as a new zone would.      |

Draw lines and areas on the ground: what counts is where somebody stands. The faint lines on the picture show where everybody went in the last 24 hours, so you can see at once where a line belongs.

### When

Rules can apply at any time, or between two times of the day, on all days or only on some. The time may go on after midnight. The hours after midnight then belong to the day before, so Friday from 22:00 to 06:00 ends on Saturday morning.

Instead of telling you right away, a rule can also wait for a while. Then it's only about those who stay for that long, such as somebody who stands in front of the door for a minute, and doesn't just walk past.

### Not too often

After each message, a rule **pauses** for 5 minutes on this camera, unless you choose something else. What happens meanwhile is only counted, and the next message says how many more there were. No rule sends more than 30 messages in an hour.

Each [sound](#sounds) has a pause of its own, so a siren in the street doesn't keep back the smoke alarm. It's the same with packages: if one is taken right after it was left, you hear about both.

### When it can be heard {#sounds}

A rule can also be about [sounds](/usage/sounds), such as a barking dog or breaking glass. Choose **When it can be heard**, and then what. As nobody knows where a sound comes from, such a rule is always about whole cameras, without zones, lines, or names. The picture shows what the camera saw at that moment.

**An alarm goes off** is the quickest way: a ready-made rule for smoke and CO alarms, and breaking glass, on all cameras.

There's only a message if somebody recognizes the sound within ten minutes. While nobody has Frigate open, and you haven't set up [Modal](modal.md#sounds), that's only so for the beeps of smoke and CO alarms. The rule tells you if that's the case.

### When nobody comes

It also works the other way round. Choose **When nobody comes**, and a time such as 13:00 to 15:00. If nobody has come by the end of it, you get a message. If the camera was off for a part of that time, the message says so. If you wait for somebody with a name, they have to be recognized by then. Otherwise, the message comes even if they were there. So it also tells you if people without a name were there, how often, and when the last one came: "Alex wasn't recognized at Front Door between 13:00 and 15:00. Somebody without a name was there, at 14:10."

This is a help for everyday life, not a safety device. If something can happen to somebody because a message doesn't come, please don't rely on it.

## Set up where messages go

Frigate always sends a test before it saves. If that doesn't work, it tells you why.

### Push notifications

They need no other app. Open Frigate on the phone or computer that should get them, and select **Get messages on this device**. On the first device, Frigate asks for an e-mail address, because the makers of the browsers want one in case something is wrong with the messages.

- Your browser only allows this if Frigate's address starts with `https://`, with a certificate that your device trusts.
- On an iPhone or iPad, add Frigate to the home screen first, and open it from there.
- Everybody can register their own devices under <NavPath path="Settings > Notifications" />. They only get messages about cameras that they may see.
- The picture comes from Frigate itself. If your phone can't reach Frigate at that moment, there's only the text.

### Telegram

1. In Telegram, write `/newbot` to [@BotFather](https://t.me/BotFather), and follow the steps. It gives you a token. Paste it into Frigate.
2. Write anything to your new bot, or add it to a group.
3. Select **Find chats** in Frigate, and choose the chat.

### Discord

Open the settings of a channel in Discord, then **Integrations**, **Webhooks**, and **New Webhook**. Copy its URL, and paste it into Frigate.

### Slack

Create an app at [api.slack.com/apps](https://api.slack.com/apps), turn on **Incoming Webhooks**, and add one for a channel. Copy its URL, and paste it into Frigate. Slack only gets the text, because pictures aren't possible this way.

### ntfy

[ntfy](https://ntfy.sh) is a free app for phones that needs no account. Messages go to a topic, and **everybody who knows its name can read along**. So let Frigate make one up. Then subscribe to the same topic in the app.

If you run a server of your own, enter its address, and an access token if it wants one.

### Webhook

For programs of your own, Frigate sends each message as JSON by `POST` to an address that you choose:

```json
{
  "source": "frigate",
  "kind": "rule",
  "title": "Somebody in the driveway at night",
  "message": "Person at Driveway, 23:14",
  "camera": "driveway",
  "time": 1766704440.2,
  "url": "https://frigate.example.com/moment?camera=driveway&time=1766704440&id=1766704431.5-abcdef",
  "rule": "Somebody in the driveway at night",
  "object_id": "1766704431.5-abcdef",
  "label": "person",
  "name": null,
  "plate": null,
  "zones": [],
  "unusual": null,
  "more": 0,
  "picture": "data:image/jpeg;base64,…"
}
```

`more` is how many others there were during the pause. If a rule is about nobody coming, `nobody` is `true`, and `start` and `end` tell when that was. The `kind` is `problem` for problems with Frigate, and `test` for a test. The [assistants](/integrations/assistants) send other kinds. Your program should answer with a status from 200 to 299. If there's no answer, or a status from 500 on, Frigate tries again later. With any other one, it doesn't.

## Links in messages

A message can take you to the moment that it's about: to the live picture if it has just happened, or else to the recording. For that, Frigate has to know the address that you open it with on your phone. Enter it under **Links and times**. Push notifications work without it.

Who follows the link has to log in, and only sees the cameras that they are allowed to see.

## Pause everything

If you have a party, select **Pause** at the top of the page: for an hour, until tomorrow morning, or until you turn the messages on again. What happens meanwhile isn't sent later.

If you suspend the notifications of a camera under <NavPath path="Settings > Notifications" />, messages about it don't come as push notifications during that time. They still go everywhere else.

## Problems with Frigate

Turn on **Tell me about problems, too** to hear about it when a camera is offline or a disk is full, and again when it's solved. These are the same as the notices in <NavPath path="System > Health" />. Several at once come in one message, and you don't get one if you've hidden the notice there.

## If a message doesn't arrive

**Sent lately** on the settings page shows the last messages, and whether they have arrived everywhere. If not, it says why.

Without a connection, messages wait: Frigate tries again after 10 seconds, and then less and less often. After a restart, it goes on with them. What's still waiting after 6 hours is dropped, and so are the oldest ones if there are more than 50.

If a messenger refuses a message, for example because its token isn't valid any more, Frigate doesn't try that one again. You get a notice in <NavPath path="System > Health" />, and see on the settings page what the messenger says about it.

If nothing is sent at all, check these:

- **Object detection has to be on** for the camera, and it has to [track](objects.md) this kind of object. The list of your rules has a warning if that's not so.
- **Somebody has to listen** if it's about sounds, and the camera has to send some. See [if something isn't heard](/usage/sounds#not-heard).
- **It has to move.** A car that has been parked there for hours doesn't set off a message when the time of a rule begins, but it does when it leaves. Each object only sets off a rule once.
- **Replays don't count**, and neither do objects that Frigate wasn't sure about.

## What leaves your network

A message contains the name of the rule, who or what it was, the camera with its zones, the time, and the picture. This is who gets it:

- **Push notifications** are encrypted all the way to your device. The makers of the browsers, such as Google, Apple, and Mozilla, only pass them on. They never get the picture.
- **Telegram, Discord, Slack, and ntfy** can read the messages, and get the pictures, apart from Slack.
- **Your own webhook or ntfy server** gets them directly.

Turn off **With a picture** in a rule if you don't want to send any. In [local mode](local_mode.md), messages only go to ntfy and webhooks in your own network, and to push notifications.

Tokens and secret addresses never show up in the logs or in the web app. In the config file, you can use variables for them, as below.

## In the config file

```yaml
messages:
  rules:
    # Required: messages start with it. Each rule needs another one
    - name: Somebody in the driveway at night
      # Optional: labels (default: everything that's tracked)
      objects:
        - person
      # Optional: only sounds, such as fire_alarm, co_alarm, shatter, or bark. Then, the
      # rule can't have objects, names, zones, line, area, stays, only_unusual, nobody,
      # strangers, or looks
      sounds: []
      # Optional: names of faces and license plates (default: everybody)
      names: []
      # Optional: only people and vehicles that are nobody with a name (default: False).
      # Then, the rule can't have names or nobody
      strangers: False
      # Optional: only vehicles and animals that look like this (default: all of them).
      # Red, blue and pickup mean a pickup that's red or blue. Then, the rule can't have
      # nobody
      looks: []
      # Optional: (default: all cameras)
      cameras:
        - driveway
      # Optional: only in these zones
      zones: []
      # Optional: only who crosses this line, as x1,y1,x2,y2 in shares of the picture,
      # and to which side, seen from its first end: any, left, or right.
      # It's easier to draw it in the web app
      line: 0.2,0.7,0.8,0.7
      direction: any
      # Optional: only in this area, given by its corners. A rule can only have one of
      # zones, line, and area
      area: ""
      # Optional: only who stays for this many seconds (default: 0)
      stays: 0
      # Optional: only what hardly ever happens there (default: False)
      only_unusual: False
      # Optional: tell if nobody came between start and end (default: False)
      nobody: False
      # Optional: only between these times (default: at any time)
      start: "22:00"
      end: "06:00"
      # Optional: only on these days (default: every day)
      days:
        - friday
        - saturday
      # Optional: minutes without another message about this camera (default: 5)
      pause: 5
      # Optional: with a picture (default: True)
      picture: True
      # Optional: push, telegram, discord, slack, ntfy, and webhook (default: push)
      channels:
        - push
        - telegram
  # Optional: messages about Frigate itself
  problems:
    enabled: True
    channels:
      - push
  # Optional: where messages go. Push notifications need nothing here
  channels:
    telegram:
      bot_token: "{FRIGATE_TELEGRAM_TOKEN}"
      chat_id: "123456789"
    discord:
      webhook_url: "{FRIGATE_DISCORD_URL}"
    slack:
      webhook_url: "{FRIGATE_SLACK_URL}"
    ntfy:
      # Optional: (default: shown below)
      url: https://ntfy.sh
      topic: "{FRIGATE_NTFY_TOPIC}"
      # Optional: only for topics that need one
      token: "{FRIGATE_NTFY_TOKEN}"
    webhook:
      url: http://192.168.1.10:8080/frigate
  # Optional: links in messages lead there (default: no links)
  address: https://frigate.example.com
  # Optional: the one that the times above are in (default: the one of the web app,
  # or else the server's)
  timezone: Europe/Berlin
```

The [assistants](/integrations/assistants) send their recaps and answers through the same messengers.

## What it costs

Next to nothing: Frigate only compares places that it notes anyway. Eleven rules for three busy cameras took less than a tenth of a percent of one CPU core, and a picture takes about three thousandths of a second. Pictures of the last 50 messages are kept in `/media/frigate/clips/messages`.

:::note

This replaces `event_router` in the config file, and its environment variables that start with `EVENT_ROUTER_`. If you have used one of them, Frigate takes the messengers from there, unless you set them up here. It used to send a text about every single detection. Now it only sends what your rules are about, so make one to get messages again. For MQTT, use Frigate's own [connection](/integrations/mqtt).

:::
