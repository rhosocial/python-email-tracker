# src/rhosocial/email_tracker/core/errors.py

"""Typed domain errors for mail operations."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MailError(Exception):
    code: str
    message: str
    retryable: bool = False

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


class AuthError(MailError):
    pass


class CapabilityUnsupportedError(MailError):
    pass


class RateLimitedError(MailError):
    retry_after_seconds: int | None = None


class TemporaryNetworkError(MailError):
    pass


class RemoteConflictError(MailError):
    pass


class PolicyDeniedError(MailError):
    pass
