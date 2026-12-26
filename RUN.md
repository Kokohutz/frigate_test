# Running Argus

A longer setup than the [quick start](README.md#quick-start): where files go, which settings to choose before the first start, hardware, HTTPS and common problems. Everything about cameras, recording and detection is in the [documentation](docs/docs/configuration/config.md).

## 1. Folders

```bash
mkdir -p /opt/argus/config /opt/argus/media
```

| On your machine | In the container | What is in it |
|---|---|---|
| `/opt/argus/config` | `/config` | `config.yml`, the database, models, certificates. Small. |
| `/opt/argus/media` | `/media/frigate` | Recordings, clips and exports. Grows, so put it on your largest disk, or add a second one. |
| `/mnt/disk2` (optional) | `/media/second_disk` | Older recordings, which [move there by themselves](docs/docs/configuration/second_disk.md). |

You don't need to write a `config.yml` first. Argus creates one, and you can add cameras in the web interface.

The database must be on a local disk, because SQLite breaks on network shares. If `config` is on a share, add a Docker volume for the database, as in the example below.

## 2. Compose file

Build the image from this repository once with `make local`, which names it `frigate:latest`. Then save this as `docker-compose.yml` in `/opt/argus`:

```yaml
services:
  argus:
    image: frigate:latest
    container_name: argus
    restart: unless-stopped
    stop_grace_period: 30s # time to finish the current recordings
    shm_size: "256mb" # more for many or high resolution cameras, see below
    ports:
      - "8971:8971" # web interface and API over HTTPS, with login
      - "8555:8555/tcp" # WebRTC, for the fastest live view
      - "8555:8555/udp"
      # - "8554:8554" # RTSP, to use the cameras in other programs
    volumes:
      - /opt/argus/config:/config
      - /opt/argus/media:/media/frigate
      # - /mnt/disk2:/media/second_disk # a second disk for older recordings
      - /etc/localtime:/etc/localtime:ro
      # - argus-db:/data/db # when /opt/argus/config is a network share
      - type: tmpfs # keeps unfinished recordings in memory, which spares the disk
        target: /tmp/cache
        tmpfs:
          size: 1000000000
    # environment:
    #   FRIGATE_DB_PATH: /data/db/frigate.db # together with the argus-db volume
    #   FRIGATE_CAM_PASS: "..." # use it as {FRIGATE_CAM_PASS} in config.yml

# volumes:
#   argus-db:
```

```bash
cd /opt/argus && docker compose up -d
docker compose logs argus | grep -A1 "User: admin" # the first password
```

Three things to leave out:

- **Port 5000.** Whoever reaches it is an administrator, without a password. If a program on the same machine needs it, use `"127.0.0.1:5000:5000"`.
- **`FRIGATE_JWT_SECRET`.** Argus creates a strong secret on the first start and keeps it in `/config/.jwt_secret`. With a known one, anybody could sign in as administrator.
- **`privileged: true`.** Pass single devices instead, as in the next section.

[Installation](docs/docs/frigate/installation.md#calculating-required-shm-size) has a calculator for `shm_size`.

### MQTT broker

Only needed for Home Assistant and other programs. A broker without a password must not be reachable from your network, so don't publish its port, or only on `127.0.0.1`:

```yaml
  mqtt:
    image: eclipse-mosquitto:2.0
    restart: unless-stopped
    command: mosquitto -c /mosquitto-no-auth.conf
```

Argus reaches it as host `mqtt`:

```yaml
mqtt:
  enabled: true
  host: mqtt
```

## 3. Hardware

Without any extra hardware, Argus detects on the CPU with the [CPU saver](docs/docs/configuration/cpu_saver.md) on. To use an accelerator, pass its device to the container and choose it under **Settings**, or in `config.yml`:

| Hardware | Compose file | `config.yml` |
|---|---|---|
| Intel graphics | `devices: [/dev/dri:/dev/dri]` | `models: [{devices: ["openvino:GPU"]}]` and `ffmpeg: {hwaccel_args: preset-vaapi}` |
| Google Coral, USB | `devices: [/dev/bus/usb:/dev/bus/usb]` | `models: [{devices: ["edgetpu:usb"]}]` |
| Google Coral, PCIe or M.2 | `devices: [/dev/apex_0:/dev/apex_0]` | `models: [{devices: ["edgetpu:pci"]}]` |

NVIDIA, AMD, Hailo, Rockchip and others need a special image or driver. [Object detectors](docs/docs/configuration/object_detectors.md) and [video decoding](docs/docs/configuration/hardware_acceleration_video.md) explain each of them.

## 4. HTTPS certificate

Port 8971 uses a self-signed certificate, so browsers warn once. For your own certificate, mount the folder and Argus picks up renewals by itself:

```yaml
    volumes:
      - /etc/letsencrypt/live/argus.example.com:/etc/letsencrypt/live/frigate:ro
      - /etc/letsencrypt/archive/argus.example.com:/etc/letsencrypt/archive/argus.example.com:ro
```

More in [TLS](docs/docs/configuration/tls.md).

## 5. Problems

**The container stops right away.** `docker compose logs argus` names the reason, most often a mistake in `config.yml`.

**No recordings.** Open **System** and look at the health line at the top. *Recording* turns red when finished recordings can't be saved, and *Storage · recordings* when the folder is not writable. Argus runs as user 1000, not as root. [Running as a non-root user](docs/docs/configuration/non_root.md) explains how to change that.

**"Permission denied" for `/dev/dri` or a USB device.** Same page, section on hardware device access.

**No WebRTC live view.** Port 8555 must be reachable over TCP and UDP. Without it, the live view falls back to a slower method.

**"Database is locked" or a damaged database.** The database is on a network share. Move it to a local disk, as described under [Folders](#1-folders).

**Start again from zero.** This deletes the database, but keeps your settings and recordings:

```bash
docker compose down
rm /opt/argus/config/frigate.db*
docker compose up -d
```
