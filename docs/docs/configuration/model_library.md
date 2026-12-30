---
id: model_library
title: Model library
---

import ConfigTabs from "@site/src/components/ConfigTabs";
import TabItem from "@theme/TabItem";
import NavPath from "@site/src/components/NavPath";

Frigate looks for people and vehicles. For anything else, such as fire, hard hats, or packages, others have trained models and share them on the internet. The model library finds them, tries them on your own cameras, and lets them look along with the usual detection.

Your server only stores the files. The models run in the [browsers that show a camera](browser_detection.md), or on a [GPU at Modal](modal.md).

:::warning

This is no smoke alarm, and it doesn't replace any other safety device. It only looks while a browser or Modal is there to do it and something moves, and nobody has checked how good these models are. A real smoke detector costs less than most cameras.

:::

## Find a model

1. Open <NavPath path="Settings > System > Model library" />.
2. Choose a site, and enter what should be found. English words find the most.
3. Select a model to see what it finds, how large its file is, and which license it has. Then select **Download**.

| Site                                               | What it needs                                                                                                                         |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| [Hugging Face](https://huggingface.co/models)      | Nothing for most models. Some want you to agree to conditions first, and then a token from your account                               |
| [Kaggle](https://www.kaggle.com/models)            | Nothing for most models, else a token. It's the same one as for the [second look](browser_detection.md#second-look)                   |
| [Roboflow Universe](https://universe.roboflow.com) | An API key, even to search. Whether you can download the weights of a model depends on your plan and on what its makers have allowed |

You can also drop a file of your own onto the page, for example a model that you have trained yourself.

### Which ones work

It has to be a model that **detects objects**, which means that it says where they are. Those that only say what a whole picture shows can't be used, and neither can those that draw outlines or poses.

| File                                           | What happens                                                                                        |
| ---------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| `.onnx`                                        | It's ready right away                                                                               |
| `.pt`, made with Ultralytics (YOLO or RT-DETR) | [Modal converts it](#converting)                                                                    |
| Hugging Face Transformers                      | [Modal converts it](#converting), if it's D-FINE, RT-DETR, DETR, or YOLOS                           |

Files can have up to 600 MB, but smaller is better: phones don't run anything larger than 60 MB, and a computer without a GPU can take seconds for each picture with a large one.

### Converting

Files that were made with PyTorch can contain programs, so your server never opens them. Modal converts them in a place that has no access to the internet or to anything of yours, and only the result comes back. That takes some minutes and at most 10 cents of your credit. It needs an [account at Modal that is set up](modal.md#set-it-up).

## Try it

Select **Try it and turn it on**. This device downloads the model and looks at what a camera sees, again and again.

- **Own picture** is for what is rarely in front of a camera. Drop a photo of a fire, and see whether it's found.
- **How sure it has to be** changes the boxes at once. Set it so that what's right stays and what's wrong disappears.
- **What to look for** has everything that the model knows and Frigate doesn't. What it finds anyway, like people, isn't offered again.

Some files don't say what the things are called. Then the boxes have numbers, and you can give those a name that you want to use.

Choose on which cameras it should look, and whether what it finds is an alert. It works as soon as you select **Turn on**, without a restart.

## What it does then

What a model finds is an object like any other: it's saved with a picture, appears in Review and Explore, can start [messages](messages.md), and goes to MQTT and Home Assistant. Zones and masks count for it, too.

To save power, a model only looks when something moves in front of the camera, and then once per second. It looks a bit more often while something new is there, and every 20 seconds at things that stand still.

If nobody can run a model right now, its entry in the list says so. That's the case while no browser shows a camera and Modal isn't allowed to [detect when nobody is watching](modal.md#when-nobody-is-watching). The batches at Modal and the second look don't use these models, so nothing is found afterward.

## In the config file

<ConfigTabs>
<TabItem value="ui">

Everything can be set at <NavPath path="Settings > System > Model library" />.

</TabItem>
<TabItem value="yaml">

```yaml
model_library:
  # Optional: for models that want to know who downloads them
  huggingface_token: "{FRIGATE_HUGGINGFACE_TOKEN}"
  # Optional: needed to search at Roboflow
  roboflow_key: "{FRIGATE_ROBOFLOW_KEY}"
  models:
    # the name of its directory in /config/model_library
    fire-and-smoke:
      # Optional: turn it off without removing it (default: shown below)
      enabled: true
      things:
        # the number that the model has for it, and what you want to call it
        - number: 0
          label: fire
        - number: 1
          label: smoke
      # Optional: where to look (default: all cameras)
      cameras:
        - garage
      # Optional: how sure it has to be (default: shown below)
      min_score: 0.5
      # Optional: whether it's an alert, or else only a detection (default: shown below)
      alerts: true
```

</TabItem>
</ConfigTabs>

In [local mode](local_mode.md), nothing is searched, downloaded, or converted. Models that are already there go on working in your browsers.
