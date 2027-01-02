---
id: home_assistant_devices
title: Cameras in Home Assistant
---

import ConfigTabs from "@site/src/components/ConfigTabs";
import TabItem from "@theme/TabItem";
import NavPath from "@site/src/components/NavPath";

Your cameras can appear in [Home Assistant](https://www.home-assistant.io) by themselves. You don't have to install anything there apart from an MQTT broker, which many already have. Home Assistant then knows who is in front of a camera and for how long, so it can turn on a light or send a message.

## Set it up

You need Home Assistant 2024.11 or later.

1. In Home Assistant, install the app **Mosquitto broker**, and start it. Older versions call apps add-ons. Home Assistant then suggests the integration **MQTT** under **Settings > Devices & services**. Add it.
2. Add a user for Frigate under **Settings > People > Users**. The broker accepts all users of Home Assistant.
3. In Frigate, open <NavPath path="Settings > System > Home Assistant" />, and select **Find it in my network**. Enter the name and the password of the new user, and select **Connect**.

Frigate tries the connection before it saves it, and tells you what's wrong otherwise. Nothing has to be restarted. A few seconds later, each camera is a device in Home Assistant.

:::note

The compose files of this version start a broker of their own, which only the computer that Frigate runs on can reach. It has no password, so don't open it to your network. Use the broker of Home Assistant instead.

:::

## What appears there

There's a device for each camera, and one for Frigate itself.

| In Home Assistant                             | What it is                                                                                                                   |
| --------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| **The camera**                                | A picture, new every minute and with every alert. For video, see [live video](#live-video).                                  |
| **Person**                                    | On while somebody is there. The same for every other object that the camera looks for.                                       |
| **Person there for**                          | [For how long](#when-somebody-stays) the one who has been there the longest is there, in seconds.                            |
| **Person stays**                              | On as soon as somebody has been there for longer than you say.                                                               |
| **Person count**                              | How many are there.                                                                                                          |
| **Last person**                               | The best picture of the last one.                                                                                            |
| **Alert**                                     | An event with each alert and each detection, with a link to the moment.                                                      |
| **Motion**, **Online**                        | Whether something moves, and whether the camera sends video.                                                                 |
| **Smoke alarm heard**                         | On while Frigate hears it, and for at least 10 seconds. The same for every other [sound](/usage/sounds) that it listens for. |
| **Last known face**, **Last number plate**    | Who it was, if [people](/usage/people#recognize) are recognized or [license plates](/usage/plates) are read.                 |
| **Last package left**, **Last package taken** | When that was, if [packages](/usage/packages) are noticed.                                                                   |
| **Switches**                                  | Turn the camera, detection, recording, snapshots, alerts, and messages on and off.                                           |

Each [zone](/configuration/zones) has its own values for the objects that count there. So "somebody is in the driveway for more than two minutes" doesn't depend on who passes by on the street.

The device for Frigate shows the load of the CPU, the memory, the space on the disk, and since when it runs. A button to restart Frigate is there, too, but turned off at first.

## When somebody stays

**There for** counts from the moment when somebody comes. If there's more than one, it's about the one who has been there the longest. Being out of sight for up to 5 seconds doesn't end it. It's updated every 5 seconds in the first minute, and less and less often after that.

**Stays** turns on after the time that you choose under **Somebody stays after**. Use it for simple automations, or on a dashboard. For different times on different cameras, use **There for**, as the automation below does.

On a busy street, somebody is always there. Draw a zone around the place that matters, such as the path to your door, and use the values of the zone.

### It needs somebody who looks

Home Assistant only knows what Frigate has found. If you have turned off [detection on the server](/configuration/browser_detection#weak-servers), this depends on who else looks:

| Who looks                                                                                              | When Home Assistant learns about it                                                    |
| ------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------- |
| A phone or a computer that shows the live view                                                         | At once, but only while it's open                                                      |
| A [GPU at Modal](/configuration/modal), with batches of recordings only                                | With the next batch, which is too late for automations                                 |
| A GPU at Modal that also [helps when nobody is watching](/configuration/modal#when-nobody-is-watching) | About half a minute after something moves, while the GPU wakes up. After that, at once |

The page in the settings tells you if that's the case, and can turn on the last one.

It's the same with names, license plates, and packages. If it takes more than three hours to find out, the sensors don't show them any more.

It's the same with sounds, too, see [who listens](/usage/sounds#who-listens). The sensors for them are only there for cameras that send sound.

## Ready-made automations

Under <NavPath path="Settings > System > Home Assistant" />, select **Add to Home Assistant** next to an automation. Home Assistant imports it as a blueprint, and asks you for the rest.

- **Do something when somebody stays:** choose the camera or the zone, for how long, and your phone. You get a message with a picture when the time is up. Under **What else to do**, you can add anything, such as turning on a light. After that, there's a pause, so you don't get a message every minute.
- **Send every alert to a phone:** with a picture. A tap opens the moment in Frigate, if you have set the [address](#settings).

For messages on the phone, you need the Home Assistant app there. Frigate can also send [messages](/configuration/messages) by itself, without Home Assistant.

If the button doesn't work, download the file, and save it in the folder `blueprints/automation/frigate` of Home Assistant's configuration.

## Live video

What goes through the broker are pictures, not video. For video:

1. Add your cameras as [go2rtc streams](/configuration/restream), if they aren't there yet.
2. Under <NavPath path="Settings > System > Home Assistant" />, copy the address of a camera.
3. In Home Assistant, add the integration **Generic Camera**, and enter it as the stream source.

Frigate passes the video on as it is, so this needs hardly any CPU. Port 8554 has to be reachable from Home Assistant. Unless you have set a password for it in go2rtc, everybody in your network can see the video there.

## Settings

<ConfigTabs>
<TabItem value="ui">

Navigate to <NavPath path="Settings > System > Home Assistant" />.

| Field                                  | Description                                                                    |
| -------------------------------------- | ------------------------------------------------------------------------------ |
| **Show the cameras in Home Assistant** | When it's turned off, the devices disappear there.                             |
| **Cameras**                            | Which ones appear. If all are chosen, new ones do, too.                        |
| **Pictures**                           | How often there's a new one. Everybody who can use the broker can see them.    |
| **Address of Frigate**                 | Where links in Home Assistant lead. Empty means the address that messages use. |
| **Somebody stays after**               | When **Stays** turns on.                                                       |

</TabItem>
<TabItem value="yaml">

```yaml
mqtt:
  enabled: true
  host: 192.168.1.20
  user: frigate
  password: "{FRIGATE_MQTT_PASSWORD}"

home_assistant:
  enabled: true
  cameras: []
  stays: 30
  pictures: true
  picture_interval: 60
  address: https://192.168.1.30:8971
```

</TabItem>
</ConfigTabs>

## With the Frigate integration from HACS

The [integration](home-assistant.md) that you can install with HACS connects to Frigate directly, and brings recordings into the media browser of Home Assistant. It works with this version, too. But it doesn't know for how long somebody has been there.

If you use both, the values that both know are there twice. Either turn this one off, or the ones that you don't need in Home Assistant.

## If something doesn't work

- **"Doesn't accept this user and password."** Check them by signing in to Home Assistant with them. The broker has to be restarted if it has settings of its own for logins.
- **Frigate is connected, but nothing appears.** Home Assistant has to use the same broker. Check the integration **MQTT** under **Settings > Devices & services** there.
- **Everything is unavailable.** Frigate is off, or can't reach the broker.
- **Something is still there that's gone in Frigate.** If Home Assistant was off when it was removed, delete it there.
- **A message comes without a picture.** The phone has to reach Home Assistant from where it is, for example through Home Assistant Cloud.
