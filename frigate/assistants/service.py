"""Assistants: daily recap, away summary, alert second opinion, watches, auto clips.

Built to sit lightly on small machines:

* Nothing runs, and no model is called, while ``assistants.enabled`` is off.
* A scheduler thread only reads the clock and the database; every model call
  goes through one worker thread, so at most one runs at a time.
* Watches compare a 32x18 grey copy of the frame with the previous check and
  skip the model when the scene has not changed.
* Low power mode sends smaller images and pauses camera checks while the CPU
  is busy (which matters most when the model runs on the same machine).
* A daily cap on model calls bounds cost whatever the configuration.
"""

import json
import logging
import os
import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from multiprocessing.synchronize import Event as MpEvent
from typing import Any, cast

import cv2
import numpy as np
import psutil

from frigate.assistants.ha import discovery_entities, discovery_topic, encode
from frigate.assistants.recap import collect_activity, plain_recap, recap_prompt
from frigate.config import FrigateConfig
from frigate.config.assistants import WatchConfig
from frigate.config.messages import ChannelEnum
from frigate.const import CONFIG_DIR
from frigate.genai.manager import GenAIClientManager
from frigate.messages.channels import Message
from frigate.messages.messenger import Messenger
from frigate.models import Event, ReviewSegment, User, UserReviewStatus

logger = logging.getLogger(__name__)

STATE_FILE = os.path.join(CONFIG_DIR, "assistants_state.json")
TICK_SECONDS = 2.0
ALERT_POLL_SECONDS = 15
ALERT_SETTLE_SECONDS = 10
CLIP_POLL_SECONDS = 30
STATUS_PUBLISH_SECONDS = 60
BUSY_RETRY_SECONDS = 60
MAX_CLIPS_PER_HOUR = 30
ACTIVITY_LIMIT = 100
# fraction of the 32x18 thumbnail's pixels that must change by more than
# PIXEL_DELTA grey levels for a scene to count as changed
CHANGED_FRACTION = 0.02
PIXEL_DELTA = 25


def _parse_json_reply(text: str | None) -> dict[str, Any] | None:
    """Pull the first JSON object out of a model reply (tolerates code fences)."""
    if not text:
        return None
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _in_window(now: datetime, start: str, end: str) -> bool:
    """Whether local time is inside [start, end); windows may wrap midnight."""
    if not start or not end:
        return True
    current = now.strftime("%H:%M")
    if start <= end:
        return start <= current < end
    return current >= start or current < end


def tiny_signature(frame: np.ndarray) -> np.ndarray:
    grey = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return cv2.resize(grey, (32, 18), interpolation=cv2.INTER_AREA)


def scene_changed(previous: list[list[int]] | None, current: np.ndarray) -> bool:
    if previous is None:
        return True
    prev = np.asarray(previous, dtype=np.uint8)
    if prev.shape != current.shape:
        return True
    delta = cv2.absdiff(prev, current)
    return float((delta > PIXEL_DELTA).mean()) > CHANGED_FRACTION


@dataclass
class Task:
    kind: str
    name: str = ""
    args: dict[str, Any] | None = None


class AssistantsService(threading.Thread):
    def __init__(
        self,
        config_source: Callable[[], FrigateConfig],
        dispatcher: Any,
        messenger: Messenger,
        frame_processor: Any,
        stop_event: threading.Event | MpEvent,
        state_file: str = STATE_FILE,
        get_accepted: Callable[[], Collection[str]] = tuple,
    ) -> None:
        super().__init__(name="assistants", daemon=True)
        # the objects that users have called normal
        self._get_accepted = get_accepted
        self._config_source = config_source
        self.dispatcher = dispatcher
        self.messenger = messenger
        self.frames = frame_processor
        self.stop_event = stop_event
        self.state_file = state_file
        self.genai = GenAIClientManager(config_source())
        self._genai_config_id = id(config_source())
        self.tasks: queue.Queue[Task] = queue.Queue(maxsize=50)
        self.activity: deque[dict[str, Any]] = deque(maxlen=ACTIVITY_LIMIT)
        self._lock = threading.Lock()
        self._next_watch: dict[str, float] = {}
        self._queued: set[str] = set()
        self._last_alert_poll = 0.0
        self._last_clip_poll = 0.0
        self._last_status = 0.0
        self._discovery_key = ""
        self._clip_times: deque[float] = deque()
        self.state = self._load_state()
        self.worker = threading.Thread(
            target=self._work, name="assistants_worker", daemon=True
        )

        if dispatcher is not None:
            dispatcher.register_global_command("assistant_away", self._on_away_command)
            dispatcher.register_global_command(
                "assistant_recap", self._on_recap_command
            )

    # ----------------------------------------------------------------- state

    @property
    def config(self) -> FrigateConfig:
        return self._config_source()

    def _load_state(self) -> dict[str, Any]:
        state: dict[str, Any] = {
            "calls_date": "",
            "calls_today": 0,
            "last_recap_date": "",
            "away_since": None,
            "last_alert_ts": time.time(),
            "last_event_end": time.time(),
            "watches": {},
            "discovered": [],
        }
        try:
            with open(self.state_file) as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                state.update({k: saved[k] for k in state if k in saved})
        except FileNotFoundError:
            pass
        except (OSError, json.JSONDecodeError):
            logger.warning("Assistants state file unreadable, starting fresh")
        return state

    def _save_state(self) -> None:
        tmp = f"{self.state_file}.tmp"
        try:
            with self._lock:
                data = json.dumps(self.state)
            with open(tmp, "w") as f:
                f.write(data)
            os.replace(tmp, self.state_file)
        except OSError as e:
            logger.debug("Could not save assistants state: %s", e)

    def _record(
        self,
        kind: str,
        outcome: str,
        summary: str,
        name: str = "",
        camera: str | None = None,
        used_model: bool = False,
    ) -> None:
        now = time.time()
        what = {
            "kind": kind,
            "name": name,
            "camera": camera,
            "outcome": outcome,
            "summary": summary[:500],
            "used_model": used_model,
        }

        with self._lock:
            # What keeps a watch from working can last for hours and comes up again
            # every minute. It stays one line, or it would push out all the others
            last = next(
                (e for e in self.activity if (e["kind"], e["name"]) == (kind, name)),
                None,
            )
            since = now
            if (
                last
                and outcome != "ok"
                and all(last[key] == value for key, value in what.items())
            ):
                self.activity.remove(last)
                since = last["since"]

            self.activity.appendleft({"ts": now, "since": since, **what})

    # ------------------------------------------------------------ public API

    def status(self) -> dict[str, Any]:
        cfg = self.config.assistants
        vision = self._vision_client()
        text = self._text_client()
        with self._lock:
            watches = json.loads(json.dumps(self.state["watches"]))
            configured = {w.name for w in cfg.watches}
            watches = {n: w for n, w in watches.items() if n in configured}
            for w in watches.values():
                w.pop("signature", None)
                w.pop("identity", None)
            return {
                "enabled": cfg.enabled,
                "running": self.is_alive(),
                "calls_today": self._calls_today(),
                "max_calls": cfg.max_model_calls_per_day,
                "away_since": self.state["away_since"],
                "last_recap_date": self.state["last_recap_date"],
                "next_recap": (
                    next_recap_time(cfg.daily_recap.time).timestamp()
                    if cfg.enabled and cfg.daily_recap.enabled
                    else None
                ),
                "watches": watches,
                "activity": list(self.activity),
                "models": {
                    "vision": vision.genai_config.model if vision else None,
                    "text": text.genai_config.model if text else None,
                },
                "channels": {
                    channel.value: self.messenger.is_ready(channel)
                    for channel in ChannelEnum
                },
                "queue": self.tasks.qsize(),
            }

    def _prune_watches(self, names: set[str]) -> None:
        """Forget state for watches that were deleted from the config."""
        with self._lock:
            stale = [n for n in self.state["watches"] if n not in names]
            for name in stale:
                del self.state["watches"][name]
                self._next_watch.pop(name, None)
        if stale:
            self._save_state()

    def request(self, kind: str, name: str = "") -> bool:
        """Queue a run from the UI or API. Returns False if it cannot be queued."""
        if not self.config.assistants.enabled:
            return False
        if kind == "recap":
            now = time.time()
            return self._enqueue(Task("recap", args={"start": now - 86400, "end": now}))
        if kind == "watch":
            if not any(w.name == name for w in self.config.assistants.watches):
                return False
            return self._enqueue(Task("watch", name, {"force": True}))
        return False

    def set_away(self, away: bool) -> None:
        now = time.time()
        with self._lock:
            since = self.state["away_since"]
            if away and since is None:
                self.state["away_since"] = now
            elif not away and since is not None:
                self.state["away_since"] = None
            else:
                since = None
        self._save_state()
        self._publish("assistants/away/state", "ON" if away else "OFF", retain=True)

        if not away and since is not None and self.config.assistants.enabled:
            if self.config.assistants.away_summary.enabled:
                self._enqueue(Task("away", args={"start": since, "end": now}))
            self._record("away", "ok", "Away mode off")
        elif away:
            self._record("away", "ok", "Away mode on")

    # ------------------------------------------------------- command hooks

    def _on_away_command(self, payload: str) -> None:
        self.set_away(str(payload).strip().upper() in ("ON", "TRUE", "1"))

    def _on_recap_command(self, payload: str) -> None:
        self.request("recap")

    # --------------------------------------------------------------- helpers

    def _publish(self, topic: str, payload: Any, retain: bool = False) -> None:
        if self.dispatcher is None:
            return
        try:
            self.dispatcher.publish(topic, payload, retain)
        except Exception as e:  # noqa: BLE001
            logger.debug("Assistants publish failed: %s", e)

    def _enqueue(self, task: Task) -> bool:
        key = f"{task.kind}:{task.name}"
        if task.kind == "watch" and key in self._queued:
            return True
        try:
            self.tasks.put_nowait(task)
        except queue.Full:
            self._record(task.kind, "skipped", "Queue full", task.name)
            return False
        self._queued.add(key)
        return True

    def _calls_today(self) -> int:
        today = datetime.now().strftime("%Y-%m-%d")
        if self.state["calls_date"] != today:
            return 0
        return int(self.state["calls_today"])

    def _reserve_call(self) -> bool:
        cap = self.config.assistants.max_model_calls_per_day
        today = datetime.now().strftime("%Y-%m-%d")
        with self._lock:
            if self.state["calls_date"] != today:
                self.state["calls_date"] = today
                self.state["calls_today"] = 0
            if self.state["calls_today"] >= cap:
                return False
            self.state["calls_today"] += 1
            return True

    def _sync_genai(self) -> None:
        config = self.config
        if id(config) != self._genai_config_id:
            self._genai_config_id = id(config)
            self.genai.update_config(config)

    def _vision_client(self) -> Any:
        for client in (self.genai.description_client, self.genai.chat_client):
            if client is not None and client.supports_vision:
                return client
        return None

    def _text_client(self) -> Any:
        return self.genai.chat_client or self.genai.description_client

    def _busy(self) -> bool:
        cfg = self.config.assistants
        if not cfg.low_power:
            return False
        return bool(psutil.cpu_percent(interval=None) > cfg.busy_cpu_percent)

    def _encode(self, frame: np.ndarray) -> bytes:
        height = 384 if self.config.assistants.low_power else 640
        h, w = frame.shape[:2]
        if h > height:
            frame = cv2.resize(
                frame, (int(w * height / h), height), interpolation=cv2.INTER_AREA
            )
        quality = 70 if self.config.assistants.low_power else 82
        ok, enc = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
        return enc.tobytes() if ok else b""

    def _send(self, message: Message) -> list[str]:
        """Send a message, and get the names of the ways it goes."""
        channels = [
            channel
            for channel in self.config.assistants.channels
            if self.messenger.is_ready(channel)
        ]

        if channels:
            # webhooks tell them apart from the messages of rules that way
            facts = {"source": "frigate-assistants", **message.facts}
            self.messenger.send(replace(message, facts=facts), channels)

        return [channel.value for channel in channels]

    def _friendly(self, camera: str) -> str:
        cam = self.config.cameras.get(camera)
        name = getattr(cam, "friendly_name", None) if cam else None
        return name or camera.replace("_", " ").title()

    # ------------------------------------------------------------ main loop

    def run(self) -> None:
        self.worker.start()
        psutil.cpu_percent(interval=None)  # prime the counter

        while not self.stop_event.wait(TICK_SECONDS):
            try:
                self._tick()
            except Exception:
                logger.exception("Assistants scheduler error")

    def _tick(self) -> None:
        self._sync_genai()
        cfg = self.config.assistants
        self._sync_discovery()

        if not cfg.enabled:
            return

        now = time.time()
        local = datetime.now()

        # daily recap at the configured local time, once per day
        if cfg.daily_recap.enabled:
            today = local.strftime("%Y-%m-%d")
            if (
                local.strftime("%H:%M") >= cfg.daily_recap.time
                and self.state["last_recap_date"] != today
            ):
                with self._lock:
                    self.state["last_recap_date"] = today
                self._save_state()
                self._enqueue(Task("recap", args={"start": now - 86400, "end": now}))

        if (
            cfg.alert_review.enabled
            and now - self._last_alert_poll > ALERT_POLL_SECONDS
        ):
            self._last_alert_poll = now
            self._poll_alerts(now)

        if cfg.auto_clips.enabled and now - self._last_clip_poll > CLIP_POLL_SECONDS:
            self._last_clip_poll = now
            self._poll_clips()

        self._prune_watches({w.name for w in cfg.watches})
        for watch in cfg.watches:
            if not watch.enabled or watch.camera not in self.config.cameras:
                continue
            if not _in_window(local, watch.active_from, watch.active_to):
                continue
            if now >= self._next_watch.get(watch.name, 0):
                self._next_watch[watch.name] = now + watch.interval_minutes * 60
                self._enqueue(Task("watch", watch.name))

        if now - self._last_status > STATUS_PUBLISH_SECONDS:
            self._last_status = now
            self._publish(
                "assistants/status",
                json.dumps(
                    {
                        "calls_today": self._calls_today(),
                        "max_calls": cfg.max_model_calls_per_day,
                        "away": self.state["away_since"] is not None,
                    }
                ),
                retain=True,
            )

    def _sync_discovery(self) -> None:
        if self.dispatcher is None:
            return
        cfg = self.config.assistants
        prefix = self.config.mqtt.topic_prefix
        wanted = (
            discovery_entities(prefix, cfg)
            if cfg.enabled and cfg.home_assistant_discovery and self.config.mqtt.enabled
            else {}
        )
        key = encode({k: v for k, v in sorted(wanted.items())})
        if key == self._discovery_key:
            return
        self._discovery_key = key

        current = {f"{comp}/{oid}" for oid, (comp, _) in wanted.items()}
        for stale in set(self.state.get("discovered", [])) - current:
            comp, oid = stale.split("/", 1)
            self.dispatcher.publish_mqtt_absolute(
                discovery_topic(prefix, comp, oid), "", retain=True
            )
        for oid, (comp, payload) in wanted.items():
            self.dispatcher.publish_mqtt_absolute(
                discovery_topic(prefix, comp, oid), encode(payload), retain=True
            )
        if wanted:
            self._publish(
                "assistants/away/state",
                "ON" if self.state["away_since"] is not None else "OFF",
                retain=True,
            )
        with self._lock:
            self.state["discovered"] = sorted(current)
        self._save_state()

    # ---------------------------------------------------------------- polls

    def _poll_alerts(self, now: float) -> None:
        cutoff = now - ALERT_SETTLE_SECONDS
        rows = cast(
            list[dict[str, Any]],
            list(
                ReviewSegment.select(
                    ReviewSegment.id,
                    ReviewSegment.camera,
                    ReviewSegment.start_time,
                    ReviewSegment.thumb_path,
                    ReviewSegment.data,
                )
                .where(
                    (ReviewSegment.severity == "alert")
                    # after downtime, only look back an hour rather than spend the
                    # daily budget on alerts nobody will act on
                    & (
                        ReviewSegment.start_time
                        > max(self.state["last_alert_ts"], now - 3600)
                    )
                    & (ReviewSegment.start_time <= cutoff)
                )
                .order_by(ReviewSegment.start_time.asc())
                .limit(5)
                .dicts()
            ),
        )
        if not rows:
            return
        if self._busy():
            return  # picked up on a later poll

        labels_wanted = set(self.config.assistants.alert_review.labels)
        for row in rows:
            data = row.get("data") or {}
            labels = {str(o).replace("-verified", "") for o in data.get("objects", [])}
            if not labels_wanted or labels & labels_wanted:
                self._enqueue(
                    Task(
                        "alert",
                        row["id"],
                        {
                            "camera": row["camera"],
                            "thumb": row["thumb_path"],
                            "labels": sorted(labels),
                            "zones": data.get("zones", []),
                        },
                    )
                )
        with self._lock:
            self.state["last_alert_ts"] = float(rows[-1]["start_time"])
        self._save_state()

    def _poll_clips(self) -> None:
        rows = cast(
            list[dict[str, Any]],
            list(
                Event.select(
                    Event.id,
                    Event.camera,
                    Event.label,
                    Event.zones,
                    Event.start_time,
                    Event.end_time,
                )
                .where(
                    Event.end_time.is_null(False)
                    & (Event.end_time > self.state["last_event_end"])
                    & (Event.has_clip == True)  # noqa: E712
                )
                .order_by(Event.end_time.asc())
                .limit(20)
                .dicts()
            ),
        )
        if not rows:
            return

        rules = [r for r in self.config.assistants.auto_clips.rules if r.enabled]
        for row in rows:
            for rule in rules:
                if rule.cameras and row["camera"] not in rule.cameras:
                    continue
                if rule.labels and row["label"] not in rule.labels:
                    continue
                if rule.zones and not set(row.get("zones") or []) & set(rule.zones):
                    continue
                self._export_clip(rule.name, rule.padding_seconds, row)
                break
        with self._lock:
            self.state["last_event_end"] = float(rows[-1]["end_time"])
        self._save_state()

    def _export_clip(self, rule: str, padding: int, row: dict[str, Any]) -> None:
        now = time.time()
        while self._clip_times and now - self._clip_times[0] > 3600:
            self._clip_times.popleft()
        if len(self._clip_times) >= MAX_CLIPS_PER_HOUR:
            self._record("clip", "skipped", "Hourly clip limit reached", rule)
            return

        from frigate.api.export import _generate_export_id
        from frigate.jobs.export import ExportJob, start_export_job

        camera = row["camera"]
        when = datetime.fromtimestamp(float(row["start_time"])).strftime("%b %d %H:%M")
        name = f"{row['label'].title()} on {self._friendly(camera)}, {when}"
        job = ExportJob(
            id=_generate_export_id(camera),
            camera=camera,
            name=name,
            request_start_time=int(float(row["start_time"]) - padding),
            request_end_time=int(float(row["end_time"]) + padding),
        )
        try:
            start_export_job(self.config, job)
        except Exception as e:  # noqa: BLE001
            self._record("clip", "error", f"Export not started: {e}", rule, camera)
            return
        self._clip_times.append(now)
        self._record("clip", "ok", f"Saved clip: {name}", rule, camera)

    # --------------------------------------------------------------- worker

    def _work(self) -> None:
        while not self.stop_event.is_set():
            try:
                task = self.tasks.get(timeout=1)
            except queue.Empty:
                continue
            self._queued.discard(f"{task.kind}:{task.name}")
            if not self.config.assistants.enabled:
                continue
            try:
                handler = getattr(self, f"_run_{task.kind}")
                handler(task)
            except Exception as e:
                logger.exception("Assistant task %s failed", task.kind)
                self._record(task.kind, "error", type(e).__name__, task.name)
            self._save_state()

    def _run_recap(self, task: Task) -> None:
        self._summarize("recap", task, "in the last 24 hours")

    def _run_away(self, task: Task) -> None:
        start = (task.args or {})["start"]
        since = datetime.fromtimestamp(start).strftime("%a %H:%M")
        self._summarize("away", task, f"while you were away (since {since})")

    def _summarize(self, kind: str, task: Task, period: str) -> None:
        args = task.args or {}
        cfg = self.config.assistants
        section = cfg.daily_recap if kind == "recap" else cfg.away_summary
        cameras = [
            c
            for c in (getattr(section, "cameras", None) or self.config.cameras.keys())
            if c in self.config.cameras
        ]
        friendly = {c: self._friendly(c) for c in cameras}
        activity = collect_activity(
            args["start"], args["end"], cameras, friendly, self._get_accepted()
        )

        text = None
        used_model = False
        client = self._text_client()
        quiet = activity["alerts"] == 0 and activity["detections"] == 0
        if section.use_model and client is not None and not quiet:
            if self._reserve_call():
                used_model = True
                text = client.ask(recap_prompt(activity, period, "English"))
            else:
                self._record(kind, "skipped", "Daily model limit reached; sent counts")
        text = (text or "").strip() or plain_recap(activity, period)

        title = "Daily recap" if kind == "recap" else "While you were away"
        headline = text.splitlines()[0][:250]
        # away summaries get their own topic: assistants/away/state is the
        # away-mode switch state
        topic = "assistants/recap" if kind == "recap" else "assistants/away_summary"
        self._publish(f"{topic}/state", headline, retain=True)
        self._publish(
            f"{topic}/attributes",
            json.dumps(
                {
                    "text": text,
                    "start": args["start"],
                    "end": args["end"],
                    "alerts": activity["alerts"],
                    "detections": activity["detections"],
                }
            ),
            retain=True,
        )
        channels = self._send(
            Message(
                title,
                text,
                time.time(),
                kind=kind,
                cameras=tuple(cameras),
                page="/review",
            )
        )
        self._record(
            kind,
            "ok",
            f"{text} ({'sent to ' + ', '.join(channels) if channels else 'not sent'})",
            used_model=used_model,
        )

    def _run_watch(self, task: Task) -> None:
        watch: WatchConfig | None = next(
            (w for w in self.config.assistants.watches if w.name == task.name), None
        )
        if watch is None or watch.camera not in self.config.cameras:
            return
        forced = bool((task.args or {}).get("force"))

        if not forced and self._busy():
            self._next_watch[watch.name] = time.time() + BUSY_RETRY_SECONDS
            self._record("watch", "skipped", "CPU busy, retrying shortly", watch.name)
            return

        frame = self.frames.get_current_frame(watch.camera, {})
        if frame is None:
            self._record("watch", "skipped", "No frame from camera", watch.name)
            return

        # an edited question or camera starts over, so an old answer never
        # shows up under a new question
        identity = f"{watch.camera}|{watch.question}"
        with self._lock:
            ws = self.state["watches"].get(watch.name)
            if ws is None or ws.get("identity") != identity:
                ws = {
                    "identity": identity,
                    "answer": None,
                    "reason": "",
                    "checked_at": None,
                    "calls": 0,
                    "skipped": 0,
                }
                self.state["watches"][watch.name] = ws
        signature = tiny_signature(frame)
        if (
            not forced
            and watch.skip_unchanged
            and ws.get("answer") is not None
            and not scene_changed(ws.get("signature"), signature)
        ):
            with self._lock:
                ws["skipped"] = ws.get("skipped", 0) + 1
            return

        client = self._vision_client()
        if client is None:
            self._record("watch", "skipped", "No vision model set up", watch.name)
            return
        if not self._reserve_call():
            self._record("watch", "skipped", "Daily model limit reached", watch.name)
            return

        image = self._encode(frame)
        reply = client.ask(
            "You are checking a home security camera image. Answer this question "
            f'about what is visible right now: "{watch.question}"\n'
            'Reply with JSON only: {"answer": true or false, "confidence": 0 to 1, '
            '"reason": "<one short sentence>"}',
            [image],
        )
        parsed = _parse_json_reply(reply)
        if parsed is None or "answer" not in parsed:
            self._record("watch", "error", "Model reply was not understood", watch.name)
            return

        answer = bool(parsed.get("answer"))
        reason = str(parsed.get("reason", ""))[:300]
        with self._lock:
            previous = ws.get("answer")
            ws.update(
                {
                    "answer": answer,
                    "reason": reason,
                    "checked_at": time.time(),
                    "calls": ws.get("calls", 0) + 1,
                    "signature": signature.tolist(),
                }
            )

        base = f"assistants/watch/{watch.name}"
        self._publish(f"{base}/state", "ON" if answer else "OFF", retain=True)
        self._publish(
            f"{base}/attributes",
            json.dumps(
                {
                    "question": watch.question,
                    "reason": reason,
                    "camera": watch.camera,
                    "checked_at": ws["checked_at"],
                }
            ),
            retain=True,
        )

        notify = watch.notify.value == "yes" and answer
        notify = notify or (
            watch.notify.value == "change"
            and previous is not None
            and previous != answer
        )
        summary = f"{'Yes' if answer else 'No'}: {reason}"
        if notify:
            self._send(
                Message(
                    f"{self._friendly(watch.camera)}: {watch.question}",
                    summary,
                    time.time(),
                    kind="watch",
                    camera=watch.camera,
                    picture=image,
                    page=f"/#{watch.camera}",
                )
            )
        self._record("watch", "ok", summary, watch.name, watch.camera, used_model=True)

    def _run_alert(self, task: Task) -> None:
        args = task.args or {}
        camera = args["camera"]
        if camera not in self.config.cameras:
            return
        cfg = self.config.assistants.alert_review
        client = self._vision_client()
        if client is None:
            self._record(
                "alert", "skipped", "No vision model set up", task.name, camera
            )
            return

        images: list[bytes] = []
        thumb = cv2.imread(args.get("thumb") or "")
        if thumb is not None:
            images.append(self._encode(thumb))
        if not self.config.assistants.low_power or not images:
            frame = self.frames.get_current_frame(camera, {})
            if frame is not None:
                images.append(self._encode(frame))
        if not images:
            self._record("alert", "skipped", "No image for alert", task.name, camera)
            return
        if not self._reserve_call():
            self._record(
                "alert", "skipped", "Daily model limit reached", task.name, camera
            )
            return

        labels = ", ".join(args.get("labels") or ["object"])
        zones = ", ".join(args.get("zones") or []) or "none"
        reply = client.ask(
            f"A home security camera ({self._friendly(camera)}) raised an alert for: "
            f"{labels}. Zones: {zones}. Look at the image(s). Is this a real {labels}, "
            "or a false alarm such as shadows, reflections, rain, insects, plants, "
            "or an animal mistaken for a person?\n"
            'Reply with JSON only: {"real": true or false, "confidence": 0 to 1, '
            '"description": "<one short sentence about what is actually there>"}',
            images,
        )
        parsed = _parse_json_reply(reply)
        if parsed is None or "real" not in parsed:
            self._record(
                "alert", "error", "Model reply was not understood", task.name, camera
            )
            return

        real = bool(parsed.get("real"))
        try:
            confidence = float(parsed.get("confidence", 0))
        except (TypeError, ValueError):
            confidence = 0.0
        description = str(parsed.get("description", ""))[:300]

        self._publish(
            "assistants/alert_review",
            json.dumps(
                {
                    "review_id": task.name,
                    "camera": camera,
                    "real": real,
                    "confidence": confidence,
                    "description": description,
                }
            ),
        )

        marked = False
        if not real and cfg.auto_mark_reviewed and confidence >= cfg.min_confidence:
            for user in User.select(User.username):
                UserReviewStatus.insert(
                    user_id=user.username,
                    review_segment=task.name,
                    has_been_reviewed=True,
                ).on_conflict(
                    conflict_target=[
                        UserReviewStatus.user_id,
                        UserReviewStatus.review_segment,
                    ],
                    update={UserReviewStatus.has_been_reviewed: True},
                ).execute()
            marked = True

        if real and cfg.notify_real:
            self._send(
                Message(
                    f"{self._friendly(camera)}: {labels}",
                    description,
                    time.time(),
                    kind="alert",
                    camera=camera,
                    picture=images[0],
                    page=f"/review?id={task.name}",
                    facts={"review_id": task.name},
                )
            )

        verdict = "Real" if real else "False alarm"
        suffix = " (marked reviewed)" if marked else ""
        self._record(
            "alert",
            "ok",
            f"{verdict} ({confidence:.0%}): {description}{suffix}",
            task.name,
            camera,
            used_model=True,
        )


_service: AssistantsService | None = None


def set_service(service: AssistantsService | None) -> None:
    global _service
    _service = service


def get_service() -> AssistantsService | None:
    return _service


def next_recap_time(time_str: str) -> datetime:
    """Local datetime of the next daily recap (used by the UI)."""
    now = datetime.now()
    hour, minute = (int(p) for p in time_str.split(":"))
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return target if target > now else target + timedelta(days=1)
