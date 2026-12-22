"""Usage bookkeeping for GenAI router pools.

Several Frigate processes call models (the main process for chat and the
assistants, the embeddings process for descriptions), so per-process counters
would let each of them spend an account's whole limit. Usage lives in one small
JSON file guarded by an exclusive lock, and every pick reserves its request
before the call is made.

Accounts are keyed by a hash of provider, endpoint, model and key, so the same
real account listed in two pools shares one set of counters, and the key itself
is never written to disk.
"""

import datetime
import fcntl
import hashlib
import json
import logging
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from frigate.config.camera.genai import (
    GenAIAccountConfig,
    GenAIRouterConfig,
    GenAIRouterStrategyEnum,
)
from frigate.const import CONFIG_DIR

logger = logging.getLogger(__name__)

USAGE_FILE = os.path.join(CONFIG_DIR, ".genai_router_usage.json")
MAX_COOLDOWN = 3600.0
MINUTE = 60.0


def account_key(account: GenAIAccountConfig) -> str:
    raw = "|".join(
        [
            account.provider.value,
            account.base_url or "",
            account.model,
            account.api_key or "",
        ]
    )
    return hashlib.sha256(raw.encode()).hexdigest()[:20]


def _today() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d")


class UsageStore:
    """Cross-process request counts, cooldowns and turn order for router pools."""

    def __init__(self, path: str = USAGE_FILE) -> None:
        self.path = path

    @contextmanager
    def _locked(self) -> Iterator[dict[str, Any]]:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(self.path + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                try:
                    with open(self.path) as f:
                        data = json.load(f)
                    if not isinstance(data, dict):
                        data = {}
                except (FileNotFoundError, json.JSONDecodeError):
                    data = {}

                data.setdefault("accounts", {})
                data.setdefault("turns", {})
                yield data

                tmp = f"{self.path}.{os.getpid()}.tmp"
                with open(tmp, "w") as f:
                    json.dump(data, f)
                os.replace(tmp, self.path)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    @staticmethod
    def _entry(data: dict[str, Any], key: str, now: float) -> dict[str, Any]:
        entry: dict[str, Any] = data["accounts"].setdefault(key, {})
        if entry.get("day") != _today():
            entry["day"] = _today()
            entry["day_count"] = 0
        entry["minute"] = [t for t in entry.get("minute", []) if now - t < MINUTE]
        entry.setdefault("failures", 0)
        entry.setdefault("cooldown_until", 0.0)
        return entry

    @staticmethod
    def _blocked_reason(
        account: GenAIAccountConfig, entry: dict[str, Any], now: float
    ) -> str | None:
        if not account.enabled:
            return "turned off"
        if entry["cooldown_until"] > now:
            return "cooling down after errors"
        limits = account.limits
        if limits.requests_per_day and entry["day_count"] >= limits.requests_per_day:
            return "daily limit reached"
        if (
            limits.requests_per_minute
            and len(entry["minute"]) >= limits.requests_per_minute
        ):
            return "per-minute limit reached"
        return None

    def reserve(
        self,
        pool_id: str,
        router: GenAIRouterConfig,
        exclude: set[str],
        allowed: set[str] | None = None,
    ) -> GenAIAccountConfig | None:
        """Pick an account with room left and count one request against it.

        exclude holds account names already tried for this request; allowed,
        when given, limits the pick to those names.
        """
        now = time.time()
        with self._locked() as data:
            candidates: list[tuple[int, GenAIAccountConfig, dict[str, Any]]] = []
            for index, account in enumerate(router.accounts):
                if account.name in exclude:
                    continue
                if allowed is not None and account.name not in allowed:
                    continue
                entry = self._entry(data, account_key(account), now)
                if self._blocked_reason(account, entry, now) is None:
                    candidates.append((index, account, entry))

            if not candidates:
                return None

            strategy = router.strategy
            if strategy == GenAIRouterStrategyEnum.round_robin:
                last = int(data["turns"].get(pool_id, -1))
                after = [c for c in candidates if c[0] > last]
                chosen = after[0] if after else candidates[0]
                data["turns"][pool_id] = chosen[0]
            elif strategy == GenAIRouterStrategyEnum.least_used:

                def share_used(c: tuple[int, GenAIAccountConfig, dict]) -> float:
                    per_day = c[1].limits.requests_per_day
                    used = float(c[2]["day_count"])
                    # accounts without a daily limit count as nearly empty
                    return used / per_day if per_day else used / 1_000_000

                chosen = min(candidates, key=lambda c: (share_used(c), c[0]))
            else:
                chosen = candidates[0]

            _, account, entry = chosen
            entry["day_count"] += 1
            entry["minute"].append(now)
            entry["last_used"] = now
            return account

    def release(self, account: GenAIAccountConfig) -> None:
        """Return a reservation that was never used for a call."""
        now = time.time()
        with self._locked() as data:
            entry = self._entry(data, account_key(account), now)
            entry["day_count"] = max(0, entry["day_count"] - 1)
            if entry["minute"]:
                entry["minute"].pop()

    def record(
        self,
        account: GenAIAccountConfig,
        router: GenAIRouterConfig,
        ok: bool,
        error: str = "",
    ) -> None:
        now = time.time()
        with self._locked() as data:
            entry = self._entry(data, account_key(account), now)
            if ok:
                entry["failures"] = 0
                entry["cooldown_until"] = 0.0
                entry["successes"] = int(entry.get("successes", 0)) + 1
                entry["last_error"] = ""
                return

            entry["failures"] += 1
            cooldown = min(
                router.cooldown_seconds * (2 ** (entry["failures"] - 1)), MAX_COOLDOWN
            )
            entry["cooldown_until"] = now + cooldown
            entry["last_error"] = error[:120]
            logger.info(
                "GenAI router: account %s failed (%s), skipping it for %ds",
                account.name,
                error or "no response",
                cooldown,
            )

    def status(self, router: GenAIRouterConfig) -> list[dict[str, Any]]:
        now = time.time()
        with self._locked() as data:
            rows = []
            for account in router.accounts:
                entry = self._entry(data, account_key(account), now)
                blocked = self._blocked_reason(account, entry, now)
                rows.append(
                    {
                        "name": account.name,
                        "provider": account.provider.value,
                        "model": account.model,
                        "enabled": account.enabled,
                        "available": blocked is None,
                        "reason": blocked or "",
                        "requests_today": entry["day_count"],
                        "requests_last_minute": len(entry["minute"]),
                        "requests_per_day": account.limits.requests_per_day,
                        "requests_per_minute": account.limits.requests_per_minute,
                        "failures": entry["failures"],
                        "cooldown_until": entry["cooldown_until"] or None,
                        "last_error": entry.get("last_error", ""),
                        "last_used": entry.get("last_used"),
                    }
                )
            return rows
