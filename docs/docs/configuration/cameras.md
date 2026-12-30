---
id: cameras
title: Camera Configuration
---

import ConfigTabs from "@site/src/components/ConfigTabs";
import TabItem from "@theme/TabItem";
import NavPath from "@site/src/components/NavPath";

## Adding a camera with the Add Camera Wizard

The Add Camera Wizard is the recommended way to add a camera. Click **Add Camera** in <NavPath path="Settings > Global configuration > Camera management" />, or use it from the [setup wizard](../guides/getting_started.md#configuring-frigate) on a new install. The wizard connects to your camera, tests each stream, and writes the camera's configuration for you, including the [go2rtc](go2rtc.md) restream and the live view stream mapping, so a standard setup needs no hand-written YAML.

### Step 1: Name and connection

Click **Look for cameras**, and pick yours from the list. That fills in its address and everything else that Frigate has found out about it. You only add a name and the login. After the first camera, **Same login as** fills in the login of the last one. See [Finding cameras in your network](#finding-cameras-in-your-network) for what it finds and what it doesn't.

If you'd rather type it, enter a name for the camera, its IP address, and its login. If the camera has its video on an unusual port, add it, such as `192.168.1.100:8554`. If you know the whole address of a stream, such as `rtsp://192.168.1.100/live`, you can enter that instead of the IP address.

There's nothing else to choose. The next step finds out how to get the video.

The name you enter is lowercased and spaces become underscores. If the result still isn't a valid config key, the wizard generates a safe name and stores what you typed as `friendly_name`.

### Finding cameras in your network

**Look for cameras** asks every address in your network whether it's a camera. That takes a few seconds, and works from inside a Docker container without any changes to it. Frigate knows your network from the address that you open it with, and from the cameras that you have already. It looks in up to four networks of 254 addresses each.

It finds cameras that speak ONVIF, as most do, and those that only offer their video over RTSP. **It never tries a password**, and only looks when somebody with admin rights clicks the button.

- **Your cameras are in a network of their own:** click **Search another network** below the list, and enter the address of any device there. Frigate has to be able to reach that network.
- **Your cameras are behind a [VPN tunnel](vpn.md):** pick the tunnel first, and Frigate looks on the other side of it.
- **Several cameras behind one recorder** show up as the recorder. Pick it, and choose one of its streams in the next step.

Some cameras only let their own app in at first. Frigate still recognizes two of these makes, and says what to do:

#### TP-Link Tapo

1. In the Tapo app, open the settings of the camera, and make a **Camera Account** under **Advanced Settings**. This is the login that the wizard asks for, not the one of your Tapo app.
2. If Frigate still can't connect, turn on **Third-Party Compatibility** in the Tapo app. Depending on its version, that's under **Me > Third-Party Services** or **Me > Tapo Lab**.
3. Click **Look again**.

Tapo cameras offer ONVIF on port 2020 and their video under `/stream1` and `/stream2`. The wizard knows both. Talking through a Tapo uses port 8800 as well, see [talking through it](/usage/live#ptz-controls). Models with a battery, such as the C420 and the D230 doorbell, can't be used, since they don't offer their video to other programs.

#### Reolink

In the Reolink app, open the settings of the camera, then the advanced network settings with the server settings or ports. Turn on **HTTP**, **RTSP**, and **ONVIF**, and click **Look again**. See [Reolink cameras](camera_specific.md#reolink-cameras) for the best settings.

#### What can't be found

Cameras that only work through the cloud of their maker don't offer anything in your network. That's true for most cameras with a battery, and for makes such as Ring, Blink, and Nest. [go2rtc](go2rtc.md) can bring in some of them.

### Step 2: Finding the video

Frigate tries every way there is, and shows what it's doing:

1. It asks the camera itself over ONVIF, on all ports that cameras use for it.
2. It tries the addresses that the make of the camera uses, such as TP-Link, Hikvision, Dahua, Reolink, Axis, Foscam, or Ubiquiti.
3. If that isn't enough, it tries the addresses of all other makes, and those that many cameras without a name use.

Each stream that works is opened to measure its size, frame rate, and sound. Then Frigate chooses:

- **Recording** gets the sharpest stream.
- **Detection** gets a smaller one, the closest to 1280 x 720. That's enough to detect people and things, and takes far less computing power than a 4K stream. If there's only one stream, it's used for both.

A picture from the camera shows that it's the right one. You can still change the choice in the next step.

| What Frigate says                          | What to do                                                                                                                                                                                                               |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Nobody answers at this address             | Check the address and whether the camera is on. A camera in another network needs a [VPN](vpn.md).                                                                                                                       |
| The camera wants its username and password | Enter the login of the camera. For a Tapo, that's the [camera account](#tp-link-tapo).                                                                                                                                   |
| The camera doesn't take this login         | Check it. Frigate stops after two refused tries, because some cameras lock everybody out after a few. If the camera is locked, wait for half an hour or restart it.                                                      |
| Its video wasn't found                     | Turn on RTSP in the camera's own app or web page. If that's on, look up the address of the stream in the manual, go back, and enter it. Other kinds of streams must be [configured manually](#setting-up-camera-inputs). |

### Step 3: Stream configuration

The streams that Frigate has chosen are filled in with their [roles](#setting-up-camera-inputs), so you can usually go on. Use **Add Another Stream** if you want another one, for example a second recording in lower quality. At least one stream must have the `detect` role before you can continue.

**Reduce connections to camera** is on. The video is fetched once, and recordings, detection, and the live view share it through the go2rtc [restream](restream.md). Cheap cameras only allow a few connections, and every connection costs bandwidth, above all behind a VPN. For cameras that you already have, see [one connection for each camera](#one-connection).

### Step 4: Validation and testing

Connect each stream to get a live preview, an estimated bandwidth figure, and a list of validation results. The wizard checks for the most common misconfigurations, including:

- A detect resolution that is too high (increased resource usage) or too low for reliable detection, or one it could not probe at all
- A stream marked `record` that has no audio at all. Sound that is not AAC is fine, as recordings turn it into AAC, unless your [FFmpeg settings](ffmpeg_presets.md#output-args-presets) copy it as it is
- A stream marked `audio` that carries no audio stream
- Brand-specific issues, such as an RTSP stream on a Reolink camera that should use http-flv, or a Dahua/Hikvision substream selected for `detect`

**Use stream compatibility mode** passes the stream through go2rtc's ffmpeg module. Enable it if a stream fails to load after several attempts. Note that this also prevents [two way talk](/configuration/live#two-way-talk) from being detected for that stream.

**Save New Camera** writes the configuration and starts the camera right away. No restart is required.

Other features, including [hardware acceleration](hardware_acceleration_video.md), [two way talk](/configuration/live#two-way-talk), and audio transcoding, is configured after the camera has been added. For camera model specific quirks, see the [camera specific](camera_specific.md) docs.

## One connection for each camera {#one-connection}

Recording, detecting, and watching each open a connection to the camera unless they share one. If yours don't, **Connections** in <NavPath path="Settings > Global configuration > Camera management" /> lists these cameras. Click **Use one connection** next to a camera.

Frigate first tries whether the video arrives that way. Only then it changes the configuration file and starts the camera again, without a restart of Frigate. If no video comes through, everything stays as it was.

## Replacing a camera {#replacing-a-camera}

When a new camera takes the place of an old one, the old one's history can move to it. You then find everything in one timeline, although the cameras may differ in everything: model, resolution, video codec, with or without sound.

1. Add the new camera, and check that it records.
2. Set the old camera to **Off** in <NavPath path="Settings > Global configuration > Camera management" />. What it records later stays with it.
3. Click **Move history** on the same page, and choose both cameras. You can also choose an old camera that you have already removed from the config file, as long as its recordings are still there.
4. Frigate shows how much would move, and what to know before. Click **Move history**.

It goes on in the background and leaves half of the time to other work, so a long history can take a while. You can stop it at any time and move the rest later. Even if Frigate is stopped in the middle of it, nothing gets lost.

This moves recordings on all disks, tracked objects with their pictures, review items, previews, exports, and saved license plates. Some things stay:

- **Times at which both cameras have recorded.** One camera can only have one recording at a time, so the new camera's counts. That also goes for breaks of up to an hour between recordings.
- **Objects and review items that aren't over yet.**
- **Recordings on a disk that isn't connected.** Connect it, and move the history again.
- **What belongs to the old camera's view**, such as zones, masks, triggers, and what Frigate has learned about usual activity.

:::warning

From then on, the new camera's settings say for how long everything is kept. If it keeps recordings for 3 days and the old camera had 30, most of what has moved will be deleted soon. Frigate tells you before. Raise the days in the [recording settings](record.md) of the new camera first.

:::

A clip or an export can contain both cameras. If their resolutions differ, the picture changes its size where one takes over from the other. If their video codecs differ, too, Frigate encodes such an export anew, which takes longer.

Once everything has moved, you can [delete the old camera](#deleting-a-camera).

## Deleting a camera

Click **Delete Camera** in <NavPath path="Settings > Global configuration > Camera management" />, choose the camera, and confirm. Deleting a camera requires the `admin` role and cannot be undone.

:::warning

Deleting a camera permanently removes its recordings, tracked objects, and configuration. If you only want to stop processing a camera, set its state to **Off** or **Disabled** in <NavPath path="Settings > Global configuration > Camera management" /> instead. See [camera state](/configuration/live#camera-state).

:::

Deleting a camera removes:

- The camera's section of your config file, along with its entries in any [role](authentication.md#user-roles) camera list. A custom role left with no cameras is removed as well.
- Every database record for the camera: tracked objects, review items, recordings, previews, timeline entries, the saved region grid, and [triggers](semantic_search.md#triggers).
- Every media file for the camera: recordings, snapshots, thumbnails, and preview clips.

[Exports](/usage/exports) are kept by default, so saved footage survives the deletion of the camera it came from. Turn on **Also delete exports for this camera** in the confirmation step to remove those too.

The camera's processes are stopped and the change takes effect immediately, so no restart is required. If the resulting config cannot be parsed, Frigate restores the previous config and reports an error instead of leaving Frigate in a broken state.

Two things are not cleaned up for you:

- **go2rtc streams.** Frigate makes a best effort to stop a running [go2rtc](go2rtc.md) stream named after the camera, but stream entries in your config file remain and are recreated on the next restart. Remove them in <NavPath path="Settings > System > go2rtc streams" /> or in your config file.
- **Camera groups.** A deleted camera stays listed in any [camera group](#setting-up-camera-groups) that referenced it. The group skips the missing camera, so this is harmless, but you can edit the group to drop the stale entry.

## Setting Up Camera Inputs

Several inputs can be configured for each camera and the role of each input can be mixed and matched based on your needs. This allows you to use a lower resolution stream for object detection, but create recordings from a higher resolution stream, or vice versa.

A camera is enabled by default but can be disabled by using `enabled: False`. Cameras that are disabled through the configuration file will not appear in the Frigate UI and will not consume system resources.

Each role can only be assigned to one input per camera. The options for roles are as follows:

| Role         | Description                                                                                                     |
| ------------ | --------------------------------------------------------------------------------------------------------------- |
| `detect`     | Main feed for object detection. [docs](object_detectors.md)                                                     |
| `record`     | Saves segments of the video feed based on configuration settings. [docs](record.md)                             |
| `record_sub` | Saves segments of a second, lower quality stream with its own retention. [docs](record.md#sub-stream-recording) |
| `audio`      | Feed for audio based detection. [docs](audio_detectors.md)                                                      |

<ConfigTabs>
<TabItem value="ui">

Navigate to <NavPath path="Settings > Camera configuration > Streams (FFmpeg)" />.

| Field             | Description                                                         |
| ----------------- | ------------------------------------------------------------------- |
| **Camera inputs** | List of input stream definitions (paths and roles) for this camera. |

For each input you can choose its source: select **Restream (go2rtc)** to pick an existing [go2rtc stream](restream.md) from a dropdown (Frigate uses the `rtsp://127.0.0.1:8554/<stream>` path and `preset-rtsp-restream` input args for that input automatically), or **Manual input path** to type the stream URL directly.

Navigate to <NavPath path="Settings > Camera configuration > Object detection" />.

| Field             | Description                                                                                            |
| ----------------- | ------------------------------------------------------------------------------------------------------ |
| **Detect width**  | Width (pixels) of frames used for the detect stream; leave empty to use the native stream resolution.  |
| **Detect height** | Height (pixels) of frames used for the detect stream; leave empty to use the native stream resolution. |

</TabItem>
<TabItem value="yaml">

```yaml
mqtt:
  host: mqtt.server.com
cameras:
  back:
    enabled: True
    ffmpeg:
      inputs:
        - path: rtsp://viewer:{FRIGATE_RTSP_PASSWORD}@10.0.10.10:554/cam/realmonitor?channel=1&subtype=2
          roles:
            - detect
        - path: rtsp://viewer:{FRIGATE_RTSP_PASSWORD}@10.0.10.10:554/live
          roles:
            - record
    detect:
      width: 1280 # <- optional, by default Frigate tries to automatically detect resolution
      height: 720 # <- optional, by default Frigate tries to automatically detect resolution
```

</TabItem>
</ConfigTabs>

Additional cameras are simply added under the camera configuration section.

<ConfigTabs>
<TabItem value="ui">

Navigate to <NavPath path="Settings > Global configuration > Camera management" /> and use the [Add Camera Wizard](#adding-a-camera-with-the-add-camera-wizard) to configure each additional camera.

</TabItem>
<TabItem value="yaml">

```yaml
mqtt: ...
cameras:
  back: ...
  front: ...
  side: ...
```

</TabItem>
</ConfigTabs>

:::note

If you only define one stream in your `inputs` and do not assign a `detect` role to it, Frigate will automatically assign it the `detect` role. Frigate will always decode a stream to support motion detection, Birdseye, the API image endpoints, and other features, even if you have disabled object detection with `enabled: False` in your config's `detect` section.

If you plan to use Frigate for recording only, it is still recommended to define a `detect` role for a low resolution stream to minimize resource usage from the required stream decoding.

Setting the `detect` `width` and `height` explicitly is recommended. When they are unset, Frigate probes the detect stream at every startup, which can add several seconds per camera. Cameras added with the [Add Camera Wizard](#adding-a-camera-with-the-add-camera-wizard) have them set automatically.

:::

For camera model specific settings check the [camera specific](camera_specific.md) infos.

## Setting up camera PTZ controls

:::warning

Not every PTZ supports ONVIF, which is the standard protocol Frigate uses to communicate with your camera. Check the [official list of ONVIF conformant products](https://www.onvif.org/conformant-products/), your camera documentation, or camera manufacturer's website to ensure your PTZ supports ONVIF. Also, ensure your camera is running the latest firmware.

:::

Usually, you don't have to do any of this: when you open a camera that can move, Frigate offers to [set it up](/usage/live#ptz-controls). To do it by hand, configure the ONVIF connection for your camera.

<ConfigTabs>
<TabItem value="ui">

1. Navigate to <NavPath path="Settings > Camera configuration > ONVIF" /> and select your camera.
   - Set **ONVIF host** to your camera's IP address, e.g.: `10.0.10.10`
   - Set **ONVIF port** to your camera's ONVIF port, e.g.: `8000`
   - Set **ONVIF username** to your camera's ONVIF username, e.g.: `admin`
   - Set **ONVIF password** to your camera's ONVIF password, e.g.: `password`

</TabItem>
<TabItem value="yaml">

```yaml {4-8}
cameras:
  back:
    ffmpeg: ...
    onvif:
      host: 10.0.10.10
      port: 8000
      user: admin
      password: password
```

</TabItem>
</ConfigTabs>

If the ONVIF connection is successful, PTZ controls will be available in the camera's WebUI.

:::note

Some cameras use a separate ONVIF/service account that is distinct from the device administrator credentials. If ONVIF authentication fails with the admin account, try creating or using an ONVIF/service user in the camera's firmware. Refer to your camera manufacturer's documentation for more.

:::

:::tip

If your ONVIF camera does not require authentication credentials, you may still need to specify an empty string for `user` and `password`, eg: `user: ""` and `password: ""`.

:::

If a camera connects but fails to authenticate, two optional fields can help:

- `tls_insecure`: Skips TLS certificate verification and sends the ONVIF password as plaintext (`PasswordText`) instead of a hashed digest (`PasswordDigest`). Some cameras reject the digest token and only accept plaintext. This weakens connection security, so only enable it on a trusted local network.
- `ignore_time_mismatch`: ONVIF authentication tokens include a timestamp, and a camera will reject the token if its clock differs too much from Frigate's. Enabling this makes Frigate compensate for the time offset so authentication can still succeed. Running NTP on both the camera and the Frigate host is the recommended fix; only use this in a "safe" environment, as it slightly weakens token validation.

If your camera has multiple ONVIF profiles, you can specify which one to use for PTZ control with the `profile` option, matched by token or name. When not set, Frigate selects the first profile with a valid PTZ configuration. Check the Frigate debug logs (`frigate.ptz.onvif: debug`) to see available profile names and tokens for your camera.

An ONVIF-capable camera that supports relative movement within the field of view (FOV) can also be configured to automatically track moving objects and keep them in the center of the frame. For autotracking setup, see the [autotracking](autotracking.md) docs.

## ONVIF PTZ camera recommendations

Before buying a PTZ camera, check its ONVIF support. The [ONVIF Conformant Products Database](https://www.onvif.org/conformant-products/) is the most reliable source. Look at a camera's FeatureList for `PTZRelative`, `PTZRelativePanTilt` and/or `PTZRelativeZoom`. Autotracking requires these features. If they are missing, autotracking will not work, though basic PTZ in the WebUI might. Some cameras still fail to respond even when they claim support. Avoid cameras with no database entry.

The [CCTV Camera Database](https://www.cctv-database.com/) is an open database of IP camera specifications and is useful for researching a specific model.

## Setting up camera groups

Camera groups let you organize cameras together with a shared name and icon, making it easier to review and filter them. A default group for all cameras is always available.

<ConfigTabs>
<TabItem value="ui">

On the Live dashboard, press the **pencil icon** in the main navigation to add a new camera group. Configure the group name, select which cameras to include, choose an icon, and set the display order.

</TabItem>
<TabItem value="yaml">

```yaml
camera_groups:
  front:
    cameras:
      - driveway_cam
      - garage_cam
    icon: LuCar
    order: 0
```

</TabItem>
</ConfigTabs>

## Two-Way Audio

See the guide [here](/configuration/live/#two-way-talk)
