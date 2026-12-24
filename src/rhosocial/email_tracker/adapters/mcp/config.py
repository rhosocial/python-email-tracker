# src/rhosocial/email_tracker/adapters/mcp/config.py

"""Runtime configuration of the mailbox MCP surface.

Everything is read from ``EMAIL_TRACKER_*`` environment variables through one
typed model, so a malformed port or an unknown scope fails at startup with a
message naming the variable -- not on the first request.  The ``.env`` file
convention of the sibling services is deliberately not copied: nothing here
loads a file behind the operator's back, and a deployment passes its
environment explicitly.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from rhosocial.agentplane.errors import ConfigurationError

from rhosocial.email_tracker.adapters.mcp.scopes import SCOPES


class EnvironmentTable:
    """Typed reads from one environment-variable namespace."""

    def __init__(self, values: Mapping[str, str], prefix: str = "EMAIL_TRACKER") -> None:
        self.values = values
        self.prefix = prefix.rstrip("_").upper()

    def key(self, name: str) -> str:
        """The full variable name, e.g. ``EMAIL_TRACKER_BIND_PORT``."""
        return f"{self.prefix}_{name}"

    def text(self, name: str, default: str | None = None) -> str | None:
        """A non-empty string value, or *default*."""
        return self.values.get(self.key(name)) or default

    def integer(self, name: str, default: int) -> int:
        """An integer value; a non-numeric one is a configuration error."""
        raw = self.text(name)
        if raw is None:
            return default
        try:
            return int(raw)
        except ValueError as error:
            raise ConfigurationError(f"{self.key(name)} must be an integer: {raw!r}") from error

    def csv(self, name: str) -> tuple[str, ...]:
        """A comma- or semicolon-separated list."""
        raw = self.text(name, "") or ""
        return tuple(item.strip() for item in re.split(r"[,;]", raw) if item.strip())

    def words(self, name: str) -> tuple[str, ...]:
        """A whitespace- or comma-separated list, as scope headers are written."""
        raw = self.text(name, "") or ""
        return tuple(item for item in re.split(r"[\s,]+", raw) if item)

    def token(self) -> SecretStr:
        """The bearer credential: a file first, then the inline variable.

        The file wins because it can be permission-restricted, while an
        exported variable is readable by anything that can read the process
        environment.
        """
        path = self.text("TOKEN_FILE")
        if path:
            resolved = Path(path).expanduser()
            if not resolved.exists():
                raise ConfigurationError(
                    f"{self.key('TOKEN_FILE')} points at a missing file: {resolved}"
                )
            token = resolved.read_text(encoding="utf-8").strip()
            if not token:
                raise ConfigurationError(f"{self.key('TOKEN_FILE')} is empty: {resolved}")
            return SecretStr(token)
        inline = self.text("TOKEN")
        if not inline:
            raise ConfigurationError(
                f"{self.key('TOKEN')} or {self.key('TOKEN_FILE')} is required: "
                "the MCP surface refuses to start without a bearer credential"
            )
        return SecretStr(inline)

    def log_level(self) -> str:
        """A logging level name, uppercased; unknown names fall back to WARNING."""
        raw = (self.text("LOG_LEVEL", "WARNING") or "WARNING").upper()
        return raw if raw in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"} else "WARNING"


class MailServerSettings(BaseModel):
    """Everything the MCP surface needs to bind and authenticate."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    bind_host: str = "127.0.0.1"
    bind_port: int = Field(default=8000, ge=1, le=65535)
    public_url: str = "http://127.0.0.1:8000"
    allowed_hosts: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    bearer_token: SecretStr
    token_subject: str = "operator"
    token_scopes: tuple[str, ...] = SCOPES
    log_level: str = "WARNING"

    @field_validator("public_url")
    @classmethod
    def check_public_url(cls, value: str) -> str:
        """Require an absolute http(s) URL with a host, without a trailing slash."""
        text = value.strip().rstrip("/")
        parts = urlsplit(text)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError(f"public_url must be an absolute http(s) URL: {value!r}")
        return text

    @field_validator("log_level")
    @classmethod
    def check_log_level(cls, value: str) -> str:
        """Normalize to the names uvicorn and ``logging`` both accept."""
        text = value.upper()
        if text not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"not a logging level: {value!r}")
        return text

    @field_validator("token_scopes")
    @classmethod
    def check_token_scopes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Reject scopes outside the closed vocabulary -- they are typos."""
        unknown = sorted(set(value) - set(SCOPES))
        if unknown:
            raise ValueError(f"unknown scope(s): {unknown}; declared: {list(SCOPES)}")
        return tuple(dict.fromkeys(value))

    @property
    def mcp_url(self) -> str:
        """The public URL of the MCP endpoint."""
        return f"{self.public_url}/mcp"

    @property
    def hostname(self) -> str:
        """Host component of :attr:`public_url`, without the port."""
        return urlsplit(self.public_url).hostname or "127.0.0.1"

    @property
    def scheme(self) -> str:
        """Scheme component of :attr:`public_url`."""
        return urlsplit(self.public_url).scheme or "http"

    @property
    def is_loopback(self) -> bool:
        """Whether the published host is a loopback name."""
        return self.hostname in {"127.0.0.1", "localhost", "::1"}

    def effective_allowed_hosts(self) -> list[str]:
        """Host allowlist for DNS-rebinding protection.

        The SDK matches entries exactly, except for a trailing ``:*`` meaning
        "any port"; a bare ``*`` is not a wildcard.
        """
        if self.allowed_hosts:
            return list(self.allowed_hosts)
        return [f"{self.hostname}:*", "localhost:*", "127.0.0.1:*"]

    def effective_allowed_origins(self) -> list[str]:
        """Origin allowlist; an absent Origin header is allowed regardless."""
        if self.allowed_origins:
            return list(self.allowed_origins)
        return [f"{self.scheme}://{self.hostname}:*"]

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> MailServerSettings:
        """Read the settings from ``EMAIL_TRACKER_*`` variables."""
        env = EnvironmentTable(environ if environ is not None else os.environ)
        return cls(
            bind_host=env.text("BIND_HOST", "127.0.0.1") or "127.0.0.1",
            bind_port=env.integer("BIND_PORT", 8000),
            public_url=env.text("PUBLIC_URL", "http://127.0.0.1:8000") or "http://127.0.0.1:8000",
            allowed_hosts=env.csv("ALLOWED_HOSTS"),
            allowed_origins=env.csv("ALLOWED_ORIGINS"),
            bearer_token=env.token(),
            token_subject=env.text("TOKEN_SUBJECT", "operator") or "operator",
            token_scopes=env.words("TOKEN_SCOPES") or SCOPES,
            log_level=env.log_level(),
        )
