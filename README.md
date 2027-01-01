<div align="center">

# Argus

**A network video recorder for your own cameras, built on [Frigate](https://github.com/blakeblackshear/frigate).**

<img src="docs/images/readme/demo.webp" alt="The auto view brings the front door to the front when a courier arrives, and the garden when somebody plays there with a dog. Then somebody draws a line across the gate, sees who crossed it today, and asks for a message the next time. At last, the pipeline page shows the way from the cameras to the messages." width="100%">

</div>

Argus records your cameras, recognizes people, cars and animals in them, and shows you what matters. It runs on your own machine, and a small one is enough. It is Frigate with extra features on top, so an existing `config.yml`, database and recordings keep working.

**[Quick start](#quick-start)** · [What it adds to Frigate](#what-argus-adds-to-frigate) · [Coming from Frigate](#coming-from-frigate) · [Development](#development)

## What Argus adds to Frigate

### Set it up without a manual

| | |
|---|---|
| **[Blocks for each camera](docs/docs/configuration/camera_blocks.md)** | Drag "People", "Zone" or "Tell me" onto the live picture. Each block is tried out with the real camera right away, and saved once it works. One press takes it back, and `config.yml` stays the place where everything is kept. |

### See what happens

| | |
|---|---|
| **[Auto view](docs/docs/usage/auto_view.md)** | All cameras on one screen. When somebody shows up, that camera comes to the front, zooms in and follows them. Made for a tablet on the wall. |
| **[Boxes on the video](docs/docs/configuration/browser_detection.md)** | Live and in recordings, drawn by the device in your hand. Tap somebody to see how long they have been there. In a recording, you can also save somebody the server has missed. |
| **[Paths](docs/docs/usage/paths.md)** | Where everybody went in the picture. Draw a line or an area to find out who was there, today or on any day before. Give people names, and see where each of them went. |
| **[People](docs/docs/usage/people.md)** | Name somebody once, and they get their name by themselves from then on: live at their box, in the history, and in messages. Pictures of the same person are put together, so that you name them all with one click. Your open devices or a GPU at Modal look at the faces, not the server. |
| **[Sounds](docs/docs/usage/sounds.md)** | Hears smoke alarms, breaking glass, sirens, barking dogs, and crying babies. Your open devices or a small machine at Modal listen, not the server. That one knows smoke and CO alarms by their beeps, even when nobody else is there. |
| **[Unusual activity](docs/docs/usage/unusual.md)** | Learns what is normal in front of each camera, and points out the rest, such as somebody at the door at three in the morning. |
| **[Messages](docs/docs/configuration/messages.md)** | "Tell me when…" somebody comes at night, a car stops in the driveway, or the kids aren't home by three. With a picture, as a push notification or in Telegram, Discord, Slack or ntfy. |
| **[Home Assistant](docs/docs/integrations/home_assistant_devices.md)** | Your cameras appear there by themselves, with who is in front of them and for how long. Comes with automations for "somebody stays at the door". |

<table>
<tr>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/live-dark.webp"><img src="docs/images/readme/live-light.webp" alt="Live view of a front door with a box around a courier"></picture><br><sub><b>Live view.</b> Your phone or computer finds people itself, and draws the boxes.</sub></td>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/line-dark.webp"><img src="docs/images/readme/line-light.webp" alt="Paths of a day with a line across the garden gate"></picture><br><sub><b>Paths.</b> A line across the gate: 9 times somebody left, 4 times somebody came.</sub></td>
</tr>
</table>

<table>
<tr>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/unusual-dark.webp"><img src="docs/images/readme/unusual-light.webp" alt="Review page with a person at night that is marked as unusual"></picture><br><sub><b>Review.</b> What is unusual has a mark that tells why.</sub></td>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/messages-dark.webp"><img src="docs/images/readme/messages-light.webp" alt="Settings with four rules for messages"></picture><br><sub><b>Messages.</b> Rules in plain words, with a preview of what they would have sent.</sub></td>
</tr>
</table>

### Runs on a small CPU

No GPU and no accelerator needed. Three busy cameras (640×480, 5 pictures a second) used to take 185% of a core on our test server, for everything from decoding to recording. Now it is about 60%, and it can go down to about 6% while nothing moves.

| | |
|---|---|
| **[CPU saver](docs/docs/configuration/cpu_saver.md)** | Looks only where something changed, with a model that adapts to the size of that spot, and lets cameras rest while nothing moves, or while a device that shows them does the watching. By default, all cameras can rest, and the other two are on where the CPU does the detection. |
| **[Your devices help](docs/docs/configuration/browser_detection.md)** | While you have Argus open, your phone, tablet or computer looks for people, too, on its GPU if it can. The server has less to do then, and is told what it missed. |
| **[Who does the AI](docs/docs/configuration/browser_detection.md#order)** | Your devices, a GPU at Modal, or the server: drag them into the order you want, and test each with the same picture. It says in words what happens then. |
| **[Second look](docs/docs/configuration/browser_detection.md#second-look)** | A computer that has Argus open checks recordings again with a better model, and saves what was missed. If you connect your own Kaggle account, a GPU there does it at night. |
| **[Smooth motion](docs/docs/configuration/smooth_motion.md)** | Live view and recordings with up to 60 pictures per second. The device that shows them calculates the pictures in between on its own GPU, the server has no work with it. |
| **[GPUs at Modal](docs/docs/configuration/modal.md)** | A rented GPU wakes up while somebody watches, and goes over recordings in batches when nobody does. It can also make copies of clips with 60 pictures per second. It asks Modal how much credit is left, spreads that over the month, and stays below your limits for a month and a day, such as the $30 of free credit. Several accounts share the work. A server that is too weak for AI can leave all detection to it and to the browsers. |
| **[Model library](docs/docs/configuration/model_library.md)** | Search Hugging Face, Kaggle, and Roboflow for models that find something else, such as fire or hard hats. Try them on your cameras with one click, and turn them on without a restart. They run in your browsers or at Modal, and Modal converts PyTorch files. |
| **[AI providers](docs/docs/configuration/genai/providers.md)** | See what Claude, Gemini, OpenAI, Ollama and others can do: see pictures, chat, search and hear. Choose who does which job, test it with one click, and let one model look at pictures for another that can't, or to keep pictures at home. |
| **[Tune-up](docs/docs/configuration/cpu_saver.md#tune-up)** | Shows what each camera costs, and what to change. One click applies it, another one takes it back. |
| **[A good neighbor](docs/docs/configuration/cpu_saver.md#when-the-server-is-short-of-cpu)** | When other programs need the CPU, Argus records on without gaps and skips what is over already. A part that the system ends comes back within seconds. |

<table>
<tr>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/tune-up-dark.webp"><img src="docs/images/readme/tune-up-light.webp" alt="Tune-up page with the CPU time of each camera"></picture><br><sub><b>Tune-up.</b> What each camera costs, and what a change has brought.</sub></td>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/pipeline-dark.webp"><img src="docs/images/readme/pipeline-light.webp" alt="Pipeline page with cameras, detection, recordings and messages"></picture><br><sub><b>Pipeline.</b> Live, from the cameras to the messages. What doesn't work stands out.</sub></td>
</tr>
</table>

### Keeps what you need

| | |
|---|---|
| **[Storage limits](docs/docs/configuration/record.md#limiting-how-much-is-kept)** | Records all cameras by default. Set how many days to keep, and how many GB Frigate may use at most. The oldest footage makes room for the new. |
| **[Where footage is saved](docs/docs/configuration/storage_location.md)** | Choose the disk or folder for new footage in the app. If that disk is ever missing, Frigate records to the standard folder instead and tells you. |
| **[Second disk](docs/docs/configuration/second_disk.md)** | Records to a fast disk, and moves older recordings to a large one by itself, such as a hard disk or a NAS. They still play from there. |
| **[Automatic clips](docs/docs/integrations/assistants.md#automatic-clips)** | Saves a clip whenever somebody or something you choose shows up, within a limit that you set. |

<table>
<tr>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/second-disk-dark.webp"><img src="docs/images/readme/second-disk-light.webp" alt="Settings of the second disk"></picture><br><sub><b>Second disk.</b> A week on the fast disk, the month before on the large one.</sub></td>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/clips-dark.webp"><img src="docs/images/readme/clips-light.webp" alt="Folder with automatic clips of a day"></picture><br><sub><b>Automatic clips.</b> Who came today, one clip each. The ones you keep are never deleted.</sub></td>
</tr>
</table>

### Easy to set up

| | |
|---|---|
| **[Finds your cameras](docs/docs/configuration/cameras.md#finding-cameras-in-your-network)** | Searches your network for cameras of any make, also from inside Docker, and fills in what it finds out. Tells what a Tapo or a Reolink needs to let Frigate in. |
| **Cameras without a config file** | Add, edit, copy and delete cameras in the app, also with several people editing at once. |
| **[Cameras in other places](docs/docs/configuration/vpn.md)** | Reach them through a WireGuard, OpenVPN or IPsec tunnel, straight from the camera wizard. |
| **Guides in the app** | The guides for the version you run are part of the app, so they also work without internet. |
| **Sign-in** | Two-factor codes with recovery codes, and passkeys. |

### AI, if you want it

| | |
|---|---|
| **[Providers](docs/docs/configuration/genai/config.md)** | Anthropic, OpenAI, Azure, Gemini, GLM, Z.AI, Qwen, Ollama and llama.cpp. |
| **[Account pools](docs/docs/configuration/genai/router.md)** | Several accounts or computers as one provider. When one is busy, down or out of quota, the next one answers. |
| **[Assistants](docs/docs/integrations/assistants.md)** | A daily recap, a check of each alert, and questions such as "Is the garage door open?" on a schedule. |
| **[MCP server](docs/docs/integrations/mcp.md)** | Lets Claude Code or your own agents use Argus. |
| **[Local mode](docs/docs/configuration/local_mode.md)** | One switch, and nothing your cameras see or hear goes to a service on the internet. AI in your own network goes on working. |

<table>
<tr>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/accounts-dark.webp"><img src="docs/images/readme/accounts-light.webp" alt="Settings of an account pool"></picture><br><sub><b>Account pool.</b> The computer at home answers first, the others when it's busy.</sub></td>
<td width="50%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/local-mode-dark.webp"><img src="docs/images/readme/local-mode-light.webp" alt="Settings of the local mode, with what it blocks and what keeps working"></picture><br><sub><b>Local mode.</b> Tells who is blocked in your setup, and what keeps working.</sub></td>
</tr>
</table>

### On the phone

<table>
<tr>
<td width="25%" valign="top" align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/phone-auto-view-dark.webp"><img src="docs/images/readme/phone-auto-view-light.webp" alt="Auto view on a phone"></picture><br><sub>Auto view</sub></td>
<td width="25%" valign="top" align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/phone-line-dark.webp"><img src="docs/images/readme/phone-line-light.webp" alt="Paths on a phone"></picture><br><sub>Paths</sub></td>
<td width="25%" valign="top" align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/phone-messages-dark.webp"><img src="docs/images/readme/phone-messages-light.webp" alt="Messages on a phone"></picture><br><sub>Messages</sub></td>
<td width="25%" valign="top" align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/phone-pipeline-dark.webp"><img src="docs/images/readme/phone-pipeline-light.webp" alt="Pipeline page on a phone"></picture><br><sub>Pipeline</sub></td>
</tr>
</table>

The home in these pictures is made up, and so is everybody in it.

## Quick start

You need Docker with the compose plugin. The first build downloads and compiles a lot, so give it some time on a small machine.

```bash
git clone -b dev https://github.com/kokohutz/frigate_test.git argus
cd argus
mkdir -p config media
docker compose -f docker-compose.local.yml up --build -d

# about a minute later: the password of the first user
docker compose -f docker-compose.local.yml logs argus | grep -A1 "User: admin"
```

Open **https://localhost:8971** and sign in as `admin` with the password from the last command. The browser warns about the self-signed certificate once. Then choose **Add camera**.

Recordings are kept in `./media/recordings`. [RUN.md](RUN.md) covers a longer setup: hardware acceleration, HTTPS certificates, network storage and troubleshooting.

> Never publish port 5000. Everything that reaches it is treated as an administrator, without a password.

### Coming from Frigate

1. Stop Frigate and make a copy of its `config` folder.
2. Point the two volumes in `docker-compose.local.yml` at your existing `config` and `media` folders. If your database is in the `config` folder, also remove the `FRIGATE_DB_PATH` line.
3. Start Argus as shown above.

### Coming from an older Argus compose file

Remove `FRIGATE_RUST_RECORD`, `FRIGATE_RUST_CLEANUP` and `STORAGE_ENCRYPTION_KEY`. Earlier versions of this page recommended them, but the services behind them don't record, clean up or encrypt anything, and **with the first one set nothing was recorded**. Argus now ignores them and says so in its log.

## What runs in the container

Argus itself (Python), nginx, go2rtc and ffmpeg do the work. A few small Rust services in [`rust/`](rust) are optional, and stay off until you configure them:

| Service | Starts when | What it does |
|---|---|---|
| `comms-dispatcher` | `FRIGATE_RUST_DISPATCHER=1` | Writes recordings and review items to the database instead of Python. |
| `storage-daemon` | `FRIGATE_RUST_SHADOW=1` | Experiment. Logs what it would do with each recording, to compare it with the real recorder. |

Not finished yet, and therefore without any effect:

- **Encryption of recordings.** `encrypted-storage` can encrypt and decrypt files, but nothing uses it. Keep recordings on an encrypted disk instead.
- **Several models in a row.** `detection-bridge` is built without a model runtime and returns no detections. Use the [`models` setting](docs/docs/configuration/object_detectors.md) to run different models on different cameras.

## Development

```bash
# Python: tests, types, lint
python3 -u -m unittest
python3 -u -m mypy --config-file frigate/mypy.ini frigate
ruff format frigate/ && ruff check frigate/

# Rust (1.88 or newer)
cd rust && cargo test --all && cargo clippy --all-targets --all-features -- -D warnings

# Web UI
cd web && npm ci && npm run dev

# Docker image
make local
```

`docker-compose.yml` in the root folder is the VS Code dev container. It does not start Argus.

## Security

Please report vulnerabilities as described in [SECURITY.md](SECURITY.md), not in a public issue.

## Credits

Argus is a fork of [Frigate](https://github.com/blakeblackshear/frigate) by Blake Blackshear and its contributors, and owes them nearly everything. MIT licensed, see [LICENSE](LICENSE).
