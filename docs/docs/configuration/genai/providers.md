---
id: genai_providers
title: AI providers
---

import NavPath from "@site/src/components/NavPath";

Four jobs can be done by an AI provider such as Claude, Gemini, OpenAI or a model in your own network:

| Job                    | What it's for                                                                                    | What the model needs                                   |
| ---------------------- | ------------------------------------------------------------------------------------------------ | ------------------------------------------------------ |
| Describe what happened | [Descriptions](/configuration/genai/genai_objects) of people, cars and alerts                    | See pictures                                           |
| Chat                   | Answers questions, and looks things up in your recordings                                        | Use tools. Seeing pictures helps                       |
| Search by words        | [Semantic search](/configuration/semantic_search) finds pictures by a text                       | Turn texts into numbers (embeddings), and see pictures |
| Write down speech      | [Transcription](/configuration/audio_detectors#audio-transcription) of what's said near a camera | Hear                                                   |

Not every provider and model can do all of it. <NavPath path="Settings > Enrichments > Generative AI" /> shows what yours can do, and who does which job. Choose somebody else for a job, and Frigate saves that at once and tests whether it works.

## Who can do what

| Provider      | See pictures | Use tools | Embeddings | Hear |
| ------------- | :----------: | :-------: | :--------: | :--: |
| OpenAI        |      ✅      |    ✅     |   Texts    |  ✅  |
| Azure OpenAI  |      ✅      |    ✅     |   Texts    |  ✅  |
| Google Gemini |      ✅      |    ✅     |     ✅     |  ✅  |
| Claude        |      ✅      |    ✅     |     ❌     |  ❌  |
| Ollama        |      ✅      |    ✅     |     ✅     |  ❌  |
| llama.cpp     |      ✅      |    ✅     |     ✅     |  ✅  |
| GLM           |      ✅      |    ✅     |   Texts    |  ❌  |
| Qwen          |      ✅      |    ✅     |   Texts    |  ❌  |
| Z.AI          |      ✅      |    ✅     |     ❌     |  ❌  |

This is what Frigate can ask each provider for. The model has to be able to do it, too. "Texts" means that the provider has no way to send it a picture for the search, so another one has to [describe the pictures](#one-looks-at-pictures-for-another).

How Frigate finds out what a model can do:

1. A test has shown it.
2. The server that runs the model says so. Ollama, llama.cpp and Gemini do that.
3. The name of the model says it, such as `whisper-1`.
4. If none of these helps, there's a question mark, and Frigate just tries it.

## Test a provider

**Test** gives a model small tasks. It never gets anything from your cameras.

- **See**: read a number in a drawing. The number is a new one each time.
- **Look up**: use a tool to find out a temperature.
- **Search**: find out which two of three sentences belong together. A model that compares pictures has to match a red square with its description.
- **Hear**: write down a short spoken sentence.

If something fails, you get what the provider said, for example that a key is wrong. Outcomes are kept in `/config/.genai_abilities.json`, for each model and address, without names and keys. A wrong key or a lost connection isn't counted against a model.

## One looks at pictures for another

A model that can't see can still describe what happened, chat about your cameras, and find pictures. Another provider looks at the pictures, writes down what's there, and the first one works with that text:

> Pictures → `llava` describes them → `deepseek` writes → Description

Choose such a pair in the list of a job, under **Another one describes the pictures for it**. In the config file it's `pictures_by`:

```yaml
genai:
  eyes:
    provider: ollama
    base_url: http://192.168.1.20:11434
    model: llava
    roles: []
  writer:
    provider: openai
    base_url: https://api.deepseek.com
    api_key: "{FRIGATE_DEEPSEEK_KEY}"
    model: deepseek-chat
    # gets a text instead of each picture
    pictures_by: eyes
    roles:
      - descriptions
      - chat
```

This is also a way to **keep pictures at home**: a small model in your network looks at them, and a strong one on the internet only gets the text. Pairs like that are offered even if the second one could see for itself.

Good to know:

- `pictures_by` counts for all jobs of a provider.
- Each picture is looked at once, and then there's a second question to the other model. So it takes longer than with one model that does both.
- Details that the first model doesn't mention are lost. Descriptions are as good as the weaker one of the two.
- For the search, each picture gets a short description, and that is compared with your words. That's one more question for each object.
- If the one that looks can't be reached, there's no description. In a chat, the other one gets told that nobody could look at the picture.
- Nothing can hear for a model that can't. Writing down speech always needs a provider with a model for it.

## Another model of the same account

OpenAI, for example, has one model for descriptions, another one for speech, and another one for the search. Frigate finds these among the models of your account and offers them under **Other models of your accounts**. When you choose one, it becomes a provider of its own with the same key.

## Change who does the search or writes down speech

Without a provider, Frigate does these two itself with the processor of your server. On a weak server, give them to a provider, or leave them off.

- Changing between Frigate and a provider needs a restart.
- Each model compares in its own way. After you've changed who does the search, start **Reindex** under <NavPath path="Settings > Enrichments > Semantic search" />, or it won't find what's there already.

[Local mode](/configuration/local_mode) counts here, too: providers that aren't in your network aren't used, neither for a job nor to look at pictures for another one.
