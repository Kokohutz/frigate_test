<div align="center">

# Argus

**A network video recorder for your own cameras, built on [Frigate](https://github.com/blakeblackshear/frigate).**

![Argus UI demo](docs/images/demo.gif)

</div>

Argus records your cameras, recognises people, cars and animals in them, and shows you what matters. Everything runs on your own machine. It is Frigate with extra features on top, so an existing `config.yml`, database and recordings keep working.

## What Argus adds to Frigate

| | |
|---|---|
| **Runs on a small CPU** | The [CPU saver](docs/docs/configuration/cpu_saver.md) looks only where something changed, with a model that adapts to the size of that spot. It is on by default when detection runs on the CPU. |
| **Cameras in other places** | Add cameras behind a [WireGuard or OpenVPN tunnel](docs/docs/configuration/vpn.md) straight from the camera wizard. |
| **Second disk** | Record to a fast disk, and let [older recordings move to a large one](docs/docs/configuration/second_disk.md) by themselves, such as a hard disk or a NAS. |
| **Camera management in the UI** | Add, edit, copy and delete cameras without opening the config file, also with several people editing at once. |
| **Pipeline page** | A live graph of cameras, detectors, AI providers and storage. Click a node to change its settings. |
| **AI providers** | Anthropic, OpenAI, Azure, Gemini, GLM, Z.AI, Qwen, Ollama and llama.cpp, plus [account pools](docs/docs/configuration/genai) that move to the next account when one is busy or down. |
| **Assistants** | [Daily recap, a second look at alerts, watches and automatic clips](docs/docs/integrations/assistants.md), delivered by push, Telegram, Slack, Discord, webhook or MQTT. |
| **MCP server** | [Control Argus from Claude Code or your own agents](docs/docs/integrations/mcp.md). |
| **Local mode** | One switch that blocks every cloud AI provider. |
| **Sign-in** | Two-factor codes with recovery codes, and passkeys. |
| **Model converter** | Turns `.pt`, `.onnx`, `.tflite`, `.h5` and `.pb` models into the format your detector needs. |

## Quick start

You need Docker with the compose plugin. The first build takes about 10 to 20 minutes.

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

## Screenshots

| Pipeline | AI providers |
|:---:|:---:|
| ![Pipeline](docs/images/v2/pipeline-tiered-dark.png) | ![Add an AI provider](docs/images/v2/genai-zai-dark.png) |

| Model converter | Local mode |
|:---:|:---:|
| ![Model converter](docs/images/v2/model-converter-dark.png) | ![Local mode](docs/images/v2/localmode-on-dark.png) |

| Phone: sign-in | Two-factor code | Pipeline |
|:---:|:---:|:---:|
| ![Phone sign-in](docs/images/v2/mobile-login-dark.png) | ![Phone two-factor code](docs/images/v2/mobile-login-2fa-dark.png) | ![Phone pipeline](docs/images/v2/mobile-pipeline-dark.png) |

## What runs in the container

Argus itself (Python), nginx, go2rtc and ffmpeg do the work. A few small Rust services in [`rust/`](rust) are optional, and stay off until you configure them:

| Service | Starts when | What it does |
|---|---|---|
| `event-router` | an `EVENT_ROUTER_*` destination is set | Forwards every detection event to a webhook, MQTT, Discord, Slack or Telegram. |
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
