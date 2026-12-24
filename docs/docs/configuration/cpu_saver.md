---
id: cpu_saver
title: CPU Saver
---

import ConfigTabs from "@site/src/components/ConfigTabs";
import TabItem from "@theme/TabItem";
import NavPath from "@site/src/components/NavPath";

The CPU saver makes object detection light enough to run on a small system without a GPU, a Coral, or another accelerator. It is on by default for every camera whose model runs on the CPU.

## How it works

Without it, Frigate runs the model on every moving object and every area with motion, in every frame, each time on an image of the same size. Most of those runs only repeat the previous answer. With the CPU saver, Frigate:

- **looks only where something changed.** A person who stands still, or a parked car, is only checked now and then until something moves there.
- **looks at no more than it needs to.** An image is fitted to each object, and enlarged where the object is small, so that the model sees it at the size it recognizes best. In the tests below, half of the looks needed a quarter of the usual pixels or less.
- **gives up on movement that is never anything.** Where a tree or a flag keeps moving and nothing is ever found, it checks less and less often, down to once per [longest delay](#settings). New movement anywhere else is still checked right away.
- **takes a second look** when an object that should be there isn't found, before the object counts as gone.

It also uses a lighter version of the default CPU model. That has the same training, but is stored in a form that current CPUs calculate faster, and it accepts images of any size.

## How much it saves

These are the results for a street scene at 5 frames per second, with several people walking through the picture all the time, and for darker, windier, and larger or smaller variants of it:

|                                                        | Without    | With the CPU saver |
| ------------------------------------------------------ | ---------- | ------------------ |
| Full size images the model looks at per frame          | 2.5 to 6.3 | 1.3 to 2.1         |
| CPU time for the model, recent CPU (Intel N100 class)  | 100%       | 12 to 24%          |
| CPU time for the model, older CPU (AVX2 or SSE4)       | 100%       | 25 to 50%          |
| Share of the time that people in the picture are found | 90 to 97%  | 91 to 97%          |

Both columns use the default CPU model. The CPU times were measured on a server that was limited to the instructions these CPUs have, so expect yours to differ somewhat. A camera with less going on saves more.

The CPU saver only makes object detection cheaper. Decoding the video still takes its own share of the CPU, which is often the larger one after this. See [High CPU Usage](../troubleshooting/cpu.md) for how to reduce that.

To see what it does on your system, look at <NavPath path="Settings > Global configuration > Object detection" /> or at the cameras in <NavPath path="System > Cameras" />. Both show how much detection work was avoided over the last few minutes.

:::note

The detections per second in the system metrics count every look as one, no matter how small it is. They can go up while the CPU usage goes down.

:::

## Settings

<ConfigTabs>
<TabItem value="ui">

Navigate to <NavPath path="Settings > Global configuration > Object detection" /> for all cameras, or to <NavPath path="Settings > Camera configuration > Object detection" /> for one of them, and expand **CPU saver**.

| Field                | Description                                                                                                                                                                                                   |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Enable CPU saver** | Turn it on or off. Changes apply right away, without a restart.                                                                                                                                               |
| **Longest delay**    | Longest time in seconds before checking again in a place where movement keeps turning out to be nothing new. A higher value saves more in windy scenes, but someone who walks up to that tree is noticed later. |

</TabItem>
<TabItem value="yaml">

```yaml
detect:
  cpu_saver:
    enabled: true
    max_delay: 1.0

cameras:
  street:
    detect:
      cpu_saver:
        enabled: false # <- not for this camera
```

</TabItem>
</ConfigTabs>

When `enabled` isn't set, the CPU saver is on for cameras whose model runs on the device `cpu` or `openvino:CPU`, and off for all others. It can also be turned on for a camera that uses an accelerator, for example when a Coral has to serve more cameras than it can keep up with.

## Choosing the model

How much the CPU saver can do depends on the model:

- **The default CPU model** can look at images of any size, which is where most of the savings come from. This is what a new installation uses, and it is the lightest choice without an accelerator:

  ```yaml
  models:
    - devices:
        - cpu
  ```

- **Every other model** takes images of one size only. This includes models from Frigate+, your own model mounted at `/cpu_model.tflite`, and models that run with OpenVINO. The CPU saver still skips looks that would only repeat the last answer, but can't make them smaller. In the street scene above, that saved about a quarter of the work instead of 60%.

If you still use the OpenVINO model that Frigate used to set up by default, switch to the CPU model by selecting **CPU** under <NavPath path="Settings > System > Detection models" />. In the scenes above, the CPU model with the CPU saver took 20 to 40% of the CPU time that the OpenVINO model takes without it on a recent CPU, and 30 to 90% on an older one. With the CPU saver turned off, the OpenVINO model is the cheaper of the two.

## Tips for small systems

- Set the [detect resolution](../frigate/camera_setup.md#choosing-a-detect-resolution) to `640x360` and use a substream of the camera with that size. It takes far less CPU to decode than the main stream.
- Keep `detect -> fps` at 5 if you can. In the street scene above, 2 frames per second took a third less work, but people were found 92% of the time instead of 97%.
- Use [hardware acceleration](./hardware_acceleration_video.md) for decoding if there is an integrated GPU, even if detection runs on the CPU.
- Leave the number of devices for the model at one. More of them only help with many cameras.
- Let the devices that show Frigate [help with the detection](./browser_detection.md). They do so on their own while an admin has it open.
- Turn off detection for cameras that only need to record.
