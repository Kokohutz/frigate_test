"""Startup self-tests for Argus.

Runs a battery of lightweight checks at server startup and on every
GET /api/health request.  Results are returned as a dict of CheckResult so
the caller can decide how to surface them (log, API response, UI badge).
"""

import logging
import os
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from frigate.const import CACHE_DIR, RECORD_DIR

if TYPE_CHECKING:
    from frigate.config import FrigateConfig

logger = logging.getLogger(__name__)

# Mapping: check-key → (metrics port, env-var that enables the daemon).
# A daemon only runs when its env-var is set (non-empty / "1"); the probe
# is skipped and reported as "disabled" otherwise so it never shows up as
# a critical failure for optional/unconfigured daemons.
RUST_DAEMON_PORTS: dict[str, tuple[int, str]] = {
    "rust_storage_daemon": (9091, "FRIGATE_RUST_RECORD"),
    "rust_comms_dispatcher": (9092, "FRIGATE_RUST_DISPATCHER"),
    "rust_encrypted_storage": (9093, "STORAGE_ENCRYPTION_KEY"),
    "rust_tiered_storage": (9094, "COLD_PATH"),
    "rust_event_router": (9095, "FRIGATE_RUST_EVENT_ROUTER"),
}

# Timeout for Rust daemon TCP probe (seconds)
DAEMON_PROBE_TIMEOUT = 2.0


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

    # ------------------------------------------------------------------
    # Async checks
    # ------------------------------------------------------------------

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
        except (TimeoutError, asyncio.TimeoutError):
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

        # --- configured storage tiers (optional) ---
        storage_tiers = getattr(self.config, "storage_tiers", None)
        if storage_tiers and getattr(storage_tiers, "enabled", False):
            hot = getattr(storage_tiers, "hot", None)
            cold = getattr(storage_tiers, "cold", None)
            if hot and getattr(hot, "path", None):
                results["storage_hot"] = self.check_storage_path(hot.path, "hot tier")
            if cold and getattr(cold, "path", None):
                results["storage_cold"] = self.check_storage_path(
                    cold.path, "cold tier"
                )

        # --- Rust daemon probes (concurrent, skipped when daemon not enabled) ---
        daemon_tasks = []
        for key, (port, env_var) in RUST_DAEMON_PORTS.items():
            if not os.environ.get(env_var):
                results[key] = CheckResult(
                    CheckStatus.PASS, "disabled (not configured)", 0
                )
                continue
            daemon_tasks.append(
                (key, asyncio.create_task(self.check_rust_daemon(key, port)))
            )
        for key, task in daemon_tasks:
            results[key] = await task

        return results


def overall_status(checks: dict[str, dict]) -> str:
    statuses = {c["status"] for c in checks.values()}
    if "fail" in statuses:
        return "critical"
    if "warn" in statuses:
        return "degraded"
    return "healthy"
