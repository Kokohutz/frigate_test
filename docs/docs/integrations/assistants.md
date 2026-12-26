---
id: assistants
title: Assistants
---

import NavPath from "@site/src/components/NavPath";

Assistants are small jobs that run inside Frigate and tell you about your cameras:

| Assistant | What it does | Needs a model |
| --- | --- | --- |
| Daily recap | A short summary of the last 24 hours and [what was unusual](/usage/unusual) in them, sent at a set time | Optional (plain counts without one) |
| Summary when you get back | Turn on away mode when you leave; when it turns off you get everything that happened since | Optional |
| Alert check | A vision model looks at each new alert and says whether it is real or a false alarm | Vision |
| Watches | A yes or no question about a camera on a schedule, such as "Is the garage door open?" | Vision |
| [Automatic clips](#automatic-clips) | Saves a clip of every tracked object that matches a rule, within a limit that you set | No |

Everything is off until you turn it on, and each assistant can be switched on its own. Set them up in <NavPath path="Settings > Enrichments > Assistants" />. Changes take effect immediately, without a restart.

## Models

Assistants use the [Generative AI](/configuration/genai/genai_config) providers you already set up:

- Image tasks (watches, alert checks) use the provider with the `descriptions` role if it can read images, otherwise the `chat` provider.
- Text tasks (recaps) use the `chat` provider, otherwise the `descriptions` provider.

This lets you give the frequent image checks a small, cheap vision model on the `descriptions` role and keep a larger model for chat.

## Running on a small machine

The assistants are built to stay light on a low-power PC or NAS:

- **Off means off.** With the master switch off nothing runs and no model is called. Each assistant also has its own switch.
- **Low power mode** (on by default) sends 384 pixel images instead of 640, skips the second live frame on alert checks, and pauses camera checks while CPU use is above a threshold (85% by default).
- **Skip when nothing changed** (on by default for watches) compares a tiny 32×18 copy of the image with the last check and keeps the previous answer when the scene looks the same. On a quiet camera this saves most model calls.
- **Daily limit** caps model calls across all assistants (200 by default). When it is reached, recaps send plain counts and checks wait for the next day. Set it to 0 to never call a model.
- **One at a time.** Model calls run one after another on a single worker thread, never in parallel.
- **Quiet periods cost nothing.** A recap with no activity, or with model use turned off, is built from the database without a model.
- **Cloud models** put almost no load on this machine. If you run the model locally (for example with Ollama), keep low power mode on and use a small vision model.

## Automatic clips

A rule says of which objects, on which cameras and in which zones you want to have clips. About a minute after such an object has left, Frigate saves a clip of its whole visit, with a few seconds before and after. No model is used.

The clips have a folder of their own on the <NavPath path="Export" /> page, **Automatic clips**, and there are two limits, so that they can't fill the disk:

| Setting | What happens | Default |
| --- | --- | --- |
| **Use at most** | When all clips together need more, the oldest are deleted | 10 GB |
| **Keep each clip for** | Clips older than this are deleted | As long as there's room |

**To have a clip for good, choose Keep.** It moves out of the folder to your other [exports](/usage/exports), and Frigate never deletes those. The same happens when you rename a clip or add it to a case of your own.

Good to know:

- Clips are cut out of the recordings, so [recording](/configuration/record) has to be on. When nothing was recorded, you'll see that in the list of recent activity.
- Up to 30 clips an hour are saved.
- What stays for longer than ten minutes, such as a parked car, gets two clips of five minutes: how it arrives, and how it leaves.
- While automatic clips are off, nothing is saved, and nothing is deleted either.
- Clips that a version before this one saved aren't in the folder. They're among the other exports, and stay until you delete them.

## Where messages go

Results are always published to MQTT. Notifications can also go to:

| Channel | Setup |
| --- | --- |
| Browser and phone notifications | [Register the devices](/configuration/messages#push-notifications). Each person only gets messages about cameras they are allowed to see. |
| Telegram, Discord, Slack, ntfy, webhook | [Set them up](/configuration/messages#set-up-where-messages-go) in <NavPath path="Settings > Notifications > Messages" />, where you can also send a test. |

## Configuration

```yaml
assistants:
  enabled: true
  low_power: true
  busy_cpu_percent: 85
  max_model_calls_per_day: 200
  channels: [push, telegram]
  home_assistant_discovery: true

  daily_recap:
    enabled: true
    time: "07:30"
    cameras: [] # empty = all cameras
    use_model: true

  away_summary:
    enabled: true
    use_model: true

  alert_review:
    enabled: true
    labels: [person] # empty = every alert
    notify_real: false
    auto_mark_reviewed: false
    min_confidence: 0.8

  watches:
    - name: garage_door
      camera: driveway
      question: Is the garage door open?
      interval_minutes: 15
      skip_unchanged: true
      notify: change # change, yes or never
      active_from: "22:00" # optional; can wrap past midnight
      active_to: "06:00"

  auto_clips:
    enabled: true
    rules:
      - name: parcels
        cameras: [front_door]
        labels: [person]
        zones: []
        padding_seconds: 5
    max_gb: 10 # the oldest clips are deleted when all of them need more
    keep_days: 30 # leave it out to keep clips as long as there is room
```

## Home Assistant

With MQTT set up and `home_assistant_discovery` on, Frigate publishes [MQTT discovery](https://www.home-assistant.io/integrations/mqtt/#mqtt-discovery) so these entities show up in Home Assistant on their own, under one "Frigate assistants" device:

| Entity | Type | Topic |
| --- | --- | --- |
| Away mode | switch | command `frigate/assistant_away/set`, state `frigate/assistants/away/state` (`ON` / `OFF`) |
| Send recap now | button | `frigate/assistant_recap/set` |
| Last recap | sensor | `frigate/assistants/recap/state`, full text in `.../attributes` |
| Last away summary | sensor | `frigate/assistants/away_summary/state`, full text in `.../attributes` |
| AI model calls today | sensor | `frigate/assistants/status` |
| One per watch | binary sensor | `frigate/assistants/watch/<name>/state` (`ON` = yes), with the reason in `.../attributes` |

`frigate` is your MQTT `topic_prefix`. Entity ids start with `frigate_assistants_`, for example `binary_sensor.frigate_assistants_watch_garage_door`.

Alert checks are published to `frigate/assistants/alert_review` with the camera, review id, `real`, `confidence` and the model's description. Entities for deleted watches are removed automatically.

This works alongside the official [Frigate integration](https://github.com/blakeblackshear/frigate-hass-integration); nothing extra needs to be installed.

### Example automations

Turn on away mode when everyone leaves:

```yaml
automation:
  - alias: Frigate away mode follows presence
    triggers:
      - trigger: state
        entity_id: group.family
    actions:
      - action: mqtt.publish
        data:
          topic: frigate/assistant_away/set
          payload: "{{ 'OFF' if trigger.to_state.state == 'home' else 'ON' }}"
```

Close the garage door at night if a watch says it is open:

```yaml
automation:
  - alias: Close the garage at night
    triggers:
      - trigger: state
        entity_id: binary_sensor.frigate_assistants_watch_garage_door
        to: "on"
    conditions:
      - condition: time
        after: "22:00:00"
        before: "06:00:00"
    actions:
      - action: cover.close_cover
        target:
          entity_id: cover.garage_door
```

## API

All endpoints need an admin.

| Endpoint | |
| --- | --- |
| `GET /api/assistants/status` | Model calls today, models in use, channel readiness, watch answers and recent activity |
| `POST /api/assistants/run` | `{"kind": "recap"}` or `{"kind": "watch", "name": "garage_door"}` |
| `POST /api/assistants/away` | `{"away": true}` |
| `POST /api/messages/test` | `{"channel": "telegram"}` sends a test message |

To let an AI agent such as Claude Code or one built with the Claude Agent SDK use Frigate, see [AI agents (MCP)](/integrations/mcp).
