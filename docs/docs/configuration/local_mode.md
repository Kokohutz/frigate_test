---
id: local_mode
title: Local Mode
---

import ConfigTabs from "@site/src/components/ConfigTabs";
import TabItem from "@theme/TabItem";
import NavPath from "@site/src/components/NavPath";

With local mode, nothing your cameras see or hear is sent to a service on the internet. It's one switch, it takes effect at once, and it leaves everything alone that runs at your home.

## Turn it on

<ConfigTabs>
<TabItem value="ui">

Open <NavPath path="Settings > General > Local mode" /> and turn on **Local mode**.

The page lists whom Frigate talks to with your settings, and what that means for each of them. You can look at that before you turn it on.

</TabItem>
<TabItem value="yaml">

```yaml
local_mode: true
```

</TabItem>
</ConfigTabs>

Your settings stay as they are. When you turn it off again, everything goes on as before.

## What it blocks

| What                                                         | What it means                                                                                                |
| ------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------ |
| AI models on the internet, such as OpenAI, Claude, or Gemini | What they're used for stops: descriptions, chat, transcription, search by text, and checks by the assistants |
| Frigate+                                                     | You can't send pictures there for training. Your Frigate+ models keep working                                |
| Kaggle                                                       | The [second look](browser_detection.md) doesn't use a computer at Kaggle                                     |
| Modal                                                        | The [GPUs there](modal.md) stay asleep, live and for recordings                                              |
| Telegram, Discord, and Slack                                 | No [messages](messages.md) are sent there. The same goes for ntfy and webhooks on the internet               |
| An MQTT broker on the internet                               | Frigate says goodbye to it, and connects again when local mode is off                                        |
| A detector on the internet, such as a rented GPU             | It gets no pictures, so it finds nothing on the cameras that use it. Frigate tells you about it              |
| Anonymous analytics                                          | The daily report makes a pause                                                                               |

In a [pool of AI accounts](/configuration/genai/genai_router), only the accounts on the internet are left out. The ones at your home take over.

## What keeps working

- **Everything on your server**: detection, recordings, live view, face recognition, license plates, and search with one of the built-in models.
- **AI models in your own network**, such as Ollama or llama.cpp.
- **Detectors in your own network**, such as a [Mac with Apple Silicon](object_detectors.md#apple-silicon-detector).
- **MQTT, ntfy, and webhooks in your own network.** Home Assistant gets everything as usual.
- **Push notifications**, also those of [messages](messages.md). They pass through a service of your browser's maker, but they are encrypted, so only your devices can read them. The picture isn't in them. Your device gets it from Frigate.
- **Downloads.** If you turn on a feature that needs a model, Frigate downloads it once. It also asks GitHub for the newest version. Neither sends anything about your cameras. To do without that, too, see [Running Frigate offline](../frigate/network_requirements.md#running-frigate-offline).

## What counts as your own network

Frigate goes by the address:

- **Private addresses are yours**, such as `192.168.1.20`, `10.0.0.5`, `localhost`, or the ones that Tailscale gives out.
- **Names are looked up.** `ollama.lan` is fine if it leads to an address like the ones above. As long as a name can't be found, it's blocked. Frigate looks for it again after a minute.
- **Everything else is the internet.**

A model that Ollama passes on to its cloud is blocked, too, even if your Ollama is at home. Their names end in `cloud`.

:::tip

If something in your own network is blocked, enter its address in that network instead of a public name. A name like `home.example.com` often leads to your router's address on the internet, even if the computer is right next to it.

:::

## What it can't do

Local mode is about what Frigate itself sends. It doesn't change what others do with what they get from you:

- Live video that go2rtc publishes, for example to YouTube, if you've set that up in the `go2rtc` settings
- An [AI agent](../integrations/mcp.md) that you've given access to your cameras, and that uses a model on the internet
- Home Assistant, or any other program that reads Frigate's messages and passes them on
- What was sent before you turned it on
