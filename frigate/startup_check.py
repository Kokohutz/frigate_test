"""Startup self-tests for Argus.

Runs a battery of lightweight checks at server startup and on every
GET /api/health request.  Results are returned as a dict of CheckResult so
the caller can decide how to surface them (log, API response, UI badge).
"""

import logging
import os
import time
from collections import Counter
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from frigate.const import CACHE_DIR, MAX_SEGMENTS_IN_CACHE, RECORD_DIR
from frigate.second_disk import get_second_disk

if TYPE_CHECKING:
    from frigate.config import FrigateConfig
    from frigate.second_disk.disk import SecondDisk

logger = logging.getLogger(__name__)

# metrics port of every optional Rust daemon, by check key
RUST_DAEMON_PORTS: dict[str, int] = {
    "rust_storage_daemon": 9091,
    "rust_comms_dispatcher": 9092,
    "rust_event_router": 9095,
}

EVENT_ROUTER_SINK_VARS = (
    "EVENT_ROUTER_WEBHOOK_URL",
    "EVENT_ROUTER_DISCORD_URL",
    "EVENT_ROUTER_SLACK_URL",
    "EVENT_ROUTER_TELEGRAM_TOKEN",
    "EVENT_ROUTER_MQTT_HOST",
)

# Timeout for Rust daemon TCP probe (seconds)
DAEMON_PROBE_TIMEOUT = 2.0


def enabled_daemons() -> list[str]:
    """Check keys of the daemons that the start scripts of the container start."""
    env = os.environ
    enabled = {
        "rust_storage_daemon": env.get("FRIGATE_RUST_SHADOW") == "1",
        "rust_comms_dispatcher": env.get("FRIGATE_RUST_DISPATCHER") == "1",
        "rust_event_router": any(env.get(name) for name in EVENT_ROUTER_SINK_VARS),
    }
    return [key for key in RUST_DAEMON_PORTS if enabled[key]]


class CheckStatus(str, Enum):
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"


@dataclass
class CheckResult:
    status: CheckStatus
    message: str
    duration_ms: int = 0

    def as_dict(self) -> dict:
        return {
            "status": self.status.value,
            "message": self.message,
            "duration_ms": self.duration_ms,
        }


class StartupChecker:
    def __init__(self, config: "FrigateConfig", db: Any) -> None:
        self.config = config
        self.db = db

    # ------------------------------------------------------------------
    # Synchronous checks
    # ------------------------------------------------------------------

    def check_database(self) -> CheckResult:
        t0 = time.monotonic()
        try:
            if self.db.is_closed():
                self.db.connect()
            self.db.execute_sql("SELECT 1")
            ms = int((time.monotonic() - t0) * 1000)
            return CheckResult(CheckStatus.PASS, "SQLite WAL accessible", ms)
        except Exception as exc:
            ms = int((time.monotonic() - t0) * 1000)
            logger.warning("Startup DB check failed: %s", exc)
            return CheckResult(CheckStatus.FAIL, f"DB error: {exc}", ms)

    def check_config(self) -> CheckResult:
        t0 = time.monotonic()
        try:
            cam_count = len(self.config.cameras)
            model_count = len(self.config.models)
            det_count = sum(
                len(self.config.devices_for_model(m)) for m in self.config.models
            )
            ms = int((time.monotonic() - t0) * 1000)
            return CheckResult(
                CheckStatus.PASS,
                f"{cam_count} camera(s), {model_count} model(s) on "
                f"{det_count} detector(s) loaded",
                ms,
            )
        except Exception as exc:
            ms = int((time.monotonic() - t0) * 1000)
            return CheckResult(CheckStatus.FAIL, f"Config error: {exc}", ms)

    def check_storage_path(self, path: str, label: str) -> CheckResult:
        t0 = time.monotonic()
        p = Path(path)
        if not p.exists():
            ms = int((time.monotonic() - t0) * 1000)
            return CheckResult(
                CheckStatus.WARN, f"{label}: {path} — directory not found", ms
            )
        if not os.access(path, os.W_OK):
            ms = int((time.monotonic() - t0) * 1000)
            return CheckResult(CheckStatus.WARN, f"{label}: {path} — not writable", ms)
        try:
            stat = os.statvfs(path)
            free_gb = stat.f_bavail * stat.f_frsize / (1024**3)
            total_gb = stat.f_blocks * stat.f_frsize / (1024**3)
            ms = int((time.monotonic() - t0) * 1000)
            if free_gb < 1.0:
                return CheckResult(
                    CheckStatus.WARN,
                    f"{label}: {path} — only {free_gb:.1f} GB free",
                    ms,
                )
            return CheckResult(
                CheckStatus.PASS,
                f"{label}: {path} — {free_gb:.0f} GB free of {total_gb:.0f} GB",
                ms,
            )
        except Exception as exc:
            ms = int((time.monotonic() - t0) * 1000)
            return CheckResult(CheckStatus.WARN, f"{label}: {path} — {exc}", ms)

    def check_second_disk(self, second_disk: "SecondDisk") -> CheckResult:
        """What it has found out by itself. Asking the disk could take a while."""
        name = f"second disk: {second_disk.folder or '(no folder)'}"
        problem, space = second_disk.problem, second_disk.space
        if problem or not space:
            reason = problem.value.replace("_", " ") if problem else "unknown"
            return CheckResult(CheckStatus.WARN, f"{name} — {reason}")
        return CheckResult(
            CheckStatus.PASS,
            f"{name} — {space.free / 1024:.0f} GB free of {space.total / 1024:.0f} GB",
        )

    # ------------------------------------------------------------------
    # Async checks
    # ------------------------------------------------------------------

    def check_recording(self) -> CheckResult:
        """Finished segments wait in the cache until the recorder saves them.

        It never leaves more than MAX_SEGMENTS_IN_CACHE of a stream behind, so a
        longer queue means that nothing is being recorded.
        """
        t0 = time.monotonic()
        waiting = Counter(
            path.name.rsplit("@", 1)[0]
            for path in Path(CACHE_DIR).glob("*@*.mp4")
            if not path.name.startswith("preview_")
        )
        stuck = sorted(
            name for name, count in waiting.items() if count > 2 * MAX_SEGMENTS_IN_CACHE
        )
        ms = int((time.monotonic() - t0) * 1000)
        if stuck:
            return CheckResult(
                CheckStatus.FAIL,
                f"recordings are not being saved: {', '.join(stuck)}",
                ms,
            )
        return CheckResult(
            CheckStatus.PASS, f"{waiting.total()} segment(s) in progress", ms
        )

    async def check_rust_daemon(self, key: str, port: int) -> CheckResult:
        import asyncio

        t0 = time.monotonic()
        writer = None
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection("127.0.0.1", port),
                timeout=DAEMON_PROBE_TIMEOUT,
            )
            writer.write(b"GET /metrics HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
            await writer.drain()
            data = await asyncio.wait_for(
                reader.read(512), timeout=DAEMON_PROBE_TIMEOUT
            )
            ms = int((time.monotonic() - t0) * 1000)
            # Check the status line only, not an arbitrary "200" in the body.
            status_parts = data.split(b"\r\n", 1)[0].split()
            if len(status_parts) >= 2 and status_parts[1] == b"200":
                return CheckResult(CheckStatus.PASS, f"metrics OK (port {port})", ms)
            return CheckResult(
                CheckStatus.WARN, f"unexpected response from port {port}", ms
            )
        except TimeoutError:
            ms = int((time.monotonic() - t0) * 1000)
            return CheckResult(
                CheckStatus.FAIL,
                f"no response on port {port} — daemon may not be running",
                ms,
            )
        except Exception as exc:
            ms = int((time.monotonic() - t0) * 1000)
            return CheckResult(CheckStatus.FAIL, f"port {port}: {exc}", ms)
        finally:
            # Close on every path — previously a timeout or error after the
            # connection opened leaked the socket on each /health call.
            if writer is not None:
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Run all checks
    # ------------------------------------------------------------------

    async def run_all(self) -> dict[str, CheckResult]:
        import asyncio

        results: dict[str, CheckResult] = {}

        # --- synchronous ---
        results["database"] = self.check_database()
        results["config"] = self.check_config()
        results["storage_recordings"] = self.check_storage_path(
            RECORD_DIR, "recordings"
        )
        results["storage_cache"] = self.check_storage_path(CACHE_DIR, "cache")
        results["recording"] = self.check_recording()

        second_disk = get_second_disk()
        if (
            second_disk
            and second_disk.is_in_use()
            # known a few seconds after the start
            and (second_disk.problem or second_disk.space)
        ):
            results["storage_second_disk"] = self.check_second_disk(second_disk)

        if os.environ.get("STORAGE_ENCRYPTION_KEY"):
            results["encryption"] = CheckResult(
                CheckStatus.WARN,
                "STORAGE_ENCRYPTION_KEY has no effect: recordings are saved without encryption",
            )

        # --- Rust daemon probes (concurrent) ---
        daemons = enabled_daemons()
        probes = [self.check_rust_daemon(k, RUST_DAEMON_PORTS[k]) for k in daemons]
        results.update(zip(daemons, await asyncio.gather(*probes), strict=True))

        return results


def overall_status(checks: dict[str, dict]) -> str:
    statuses = {c["status"] for c in checks.values()}
    if "fail" in statuses:
        return "critical"
    if "warn" in statuses:
        return "degraded"
    return "healthy"
