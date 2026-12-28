# src/rhosocial/email_tracker/core/rate_limit.py

"""Per-server rate limit / backoff state (no fake quota)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class RateLimitState:
    server_id: str
    min_interval_ms: int = 500
    last_request_at: datetime | None = None
    failure_count: int = 0
    next_retry_at: datetime | None = None
    last_error: str | None = None

    def note_success(self) -> None:
        self.failure_count = 0
        self.next_retry_at = None
        self.last_error = None
        self.last_request_at = _utc_now()

    def note_failure(self, error: str, *, retry_after_seconds: int | None = None) -> None:
        self.failure_count += 1
        delay = retry_after_seconds if retry_after_seconds is not None else min(2 ** min(self.failure_count, 6), 60)
        self.next_retry_at = _utc_now() + timedelta(seconds=delay)
        self.last_error = error
        self.last_request_at = _utc_now()

    def can_attempt(self, now: datetime | None = None) -> bool:
        moment = now or _utc_now()
        if self.next_retry_at is None:
            return True
        return moment >= self.next_retry_at
