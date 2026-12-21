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
from enum import Enum
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from rhosocial.mcpserver import ConfigurationError

from rhosocial.email_tracker.adapters.mcp.scopes import SCOPES

#: The backend configuration used when the identity database is described by
#: ``EMAIL_TRACKER_IDENTITY_DB_*`` rather than by a named connection.
DEFAULT_IDENTITY_DB_BACKEND = "rhosocial.activerecord.backend.impl.postgres.config"


class IdentitySystem(str, Enum):
    """The one identity system a deployment runs.

    Chosen once at assembly and never switched per request: a caller cannot
    select the system that will judge it, and the service never runs two user
    directories at the same time.
    """

    #: The legacy operator token: one credential, one principal.
    STATIC = "static"
    #: The bundled rhosocial-user application; opaque access tokens.
    LOCAL = "local"
    #: Keycloak-issued JWTs, verified locally through rhosocial.mcpserver.
    AGENTPLANE = "agentplane"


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

    def choice(self, name: str, choices: tuple[str, ...], default: str) -> str:
        """One of *choices*; anything else names the variable, not the field."""
        raw = self.text(name, default) or default
        if raw not in choices:
            raise ConfigurationError(f"{self.key(name)} must be one of {list(choices)}: {raw!r}")
        return raw

    def csv(self, name: str) -> tuple[str, ...]:
        """A comma- or semicolon-separated list."""
        raw = self.text(name, "") or ""
        return tuple(item.strip() for item in re.split(r"[,;]", raw) if item.strip())

    def words(self, name: str) -> tuple[str, ...]:
        """A whitespace- or comma-separated list, as scope headers are written."""
        raw = self.text(name, "") or ""
        return tuple(item for item in re.split(r"[\s,]+", raw) if item)

    def token(self, *, required: bool = True) -> SecretStr | None:
        """The bearer credential: a file first, then the inline variable.

        The file wins because it can be permission-restricted, while an
        exported variable is readable by anything that can read the process
        environment.  When *required* is false (an identity system that does
        not use the operator token) an absent credential is ``None``, while a
        *present* one is still returned so the caller can refuse it as
        contradictory rather than silently ignore it.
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
        if inline:
            return SecretStr(inline)
        if not required:
            return None
        raise ConfigurationError(
            f"{self.key('TOKEN')} or {self.key('TOKEN_FILE')} is required: "
            "the MCP surface refuses to start without a bearer credential"
        )

    def log_level(self) -> str:
        """A logging level name, uppercased; unknown names fall back to WARNING."""
        raw = (self.text("LOG_LEVEL", "WARNING") or "WARNING").upper()
        return raw if raw in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"} else "WARNING"


class MailServerSettings(BaseModel):
    """Everything the MCP surface needs to bind and authenticate.

    ``identity_system`` selects exactly one way a caller is identified:
    ``static`` (the operator token, the historical behaviour and the default
    when the variable is unset), ``local`` (opaque access tokens of the bundled
    rhosocial-user application) or ``agentplane`` (Keycloak JWTs verified
    locally).  The validator refuses a mixture -- a static token beside an
    identity database, a Keycloak issuer without a JWKS -- because a deployment
    that carries two identity configurations has not decided which one judges.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    bind_host: str = "127.0.0.1"
    bind_port: int = Field(default=8000, ge=1, le=65535)
    public_url: str = "http://127.0.0.1:8000"
    allowed_hosts: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    identity_system: IdentitySystem = IdentitySystem.STATIC
    bearer_token: SecretStr | None = None
    token_subject: str = "operator"
    token_scopes: tuple[str, ...] = SCOPES
    # -- local identity database ------------------------------------------
    #: A named activerecord connection (or callable FQN) for the identity DB.
    identity_connection: str | None = None
    #: The application's own connection selector.  The storage layer has not
    #: landed, so nothing else reads it yet; the identity database falls back
    #: to it when no identity-specific setting is given.
    app_connection: str | None = None
    identity_db_backend: str = DEFAULT_IDENTITY_DB_BACKEND
    identity_db_host: str = "127.0.0.1"
    identity_db_port: int = Field(default=5432, ge=1, le=65535)
    identity_db_name: str | None = None
    identity_db_user: str | None = None
    identity_db_password: SecretStr | None = None
    identity_db_sqlite_path: str | None = None
    # -- agentplane (Keycloak JWT) ----------------------------------------
    identity_issuer: str | None = None
    identity_jwks_uri: str | None = None
    identity_audience: tuple[str, ...] = ()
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
    def identity_database_selector(self) -> bool:
        """Whether an identity-specific database setting is present at all."""
        return bool(
            self.identity_connection or self.identity_db_name or self.identity_db_sqlite_path
        )

    @property
    def resolves_identity_database(self) -> bool:
        """Whether the identity database can be resolved, app connection included."""
        return self.identity_database_selector or bool(self.app_connection)

    @model_validator(mode="after")
    def check_identity_configuration(self) -> MailServerSettings:
        """Refuse a deployment that carries two identity configurations.

        Each branch checks both directions: the settings its system needs are
        required, and the settings of the other systems are refused.  Silence
        is not enough -- an operator who pasted a static token into a local
        deployment would otherwise get a server that ignores it, or worse,
        picks it up in a later refactor.
        """
        system = self.identity_system
        if system is IdentitySystem.STATIC:
            if self.bearer_token is None:
                raise ValueError(
                    "the static identity system requires EMAIL_TRACKER_TOKEN or "
                    "EMAIL_TRACKER_TOKEN_FILE"
                )
            if self.identity_database_selector:
                raise ValueError(
                    "EMAIL_TRACKER_IDENTITY_* database settings contradict the static "
                    "identity system; set EMAIL_TRACKER_IDENTITY_SYSTEM=local"
                )
            if self.identity_issuer or self.identity_jwks_uri or self.identity_audience:
                raise ValueError(
                    "EMAIL_TRACKER_IDENTITY_ISSUER/JWKS_URI/AUDIENCE contradict the "
                    "static identity system; set EMAIL_TRACKER_IDENTITY_SYSTEM=agentplane"
                )
        elif system is IdentitySystem.LOCAL:
            if self.bearer_token is not None:
                raise ValueError(
                    "EMAIL_TRACKER_TOKEN contradicts the local identity system: local "
                    "callers present rhosocial-user access tokens"
                )
            if self.identity_issuer or self.identity_jwks_uri or self.identity_audience:
                raise ValueError(
                    "EMAIL_TRACKER_IDENTITY_ISSUER/JWKS_URI/AUDIENCE belong to the "
                    "agentplane identity system, not the local one"
                )
            if not self.resolves_identity_database:
                raise ValueError(
                    "the local identity system requires an identity database: "
                    "EMAIL_TRACKER_IDENTITY_CONNECTION, EMAIL_TRACKER_IDENTITY_DB_*, "
                    "or EMAIL_TRACKER_CONNECTION"
                )
            selectors = [
                value
                for value in (
                    self.identity_connection,
                    self.identity_db_name,
                    self.identity_db_sqlite_path,
                )
                if value
            ]
            if len(selectors) > 1:
                raise ValueError(
                    "the identity database is ambiguous: set only one of "
                    "EMAIL_TRACKER_IDENTITY_CONNECTION, EMAIL_TRACKER_IDENTITY_DB_NAME "
                    "and EMAIL_TRACKER_IDENTITY_DB_SQLITE_PATH"
                )
        else:
            if self.bearer_token is not None:
                raise ValueError(
                    "EMAIL_TRACKER_TOKEN contradicts the agentplane identity system: "
                    "Keycloak issues the tokens"
                )
            if self.identity_database_selector:
                raise ValueError(
                    "EMAIL_TRACKER_IDENTITY_* database settings belong to the local "
                    "identity system, not the agentplane one"
                )
            if not self.identity_issuer:
                raise ValueError(
                    "the agentplane identity system requires EMAIL_TRACKER_IDENTITY_ISSUER"
                )
            if not self.identity_jwks_uri:
                raise ValueError(
                    "the agentplane identity system requires " "EMAIL_TRACKER_IDENTITY_JWKS_URI"
                )
            if self.scheme == "http" and not self.is_loopback:
                raise ValueError(
                    "the agentplane identity system requires an https public_url "
                    "outside loopback: a JWT audience bound to an http resource "
                    "can be swapped in transit"
                )
        return self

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
        system = IdentitySystem(
            env.choice(
                "IDENTITY_SYSTEM",
                tuple(member.value for member in IdentitySystem),
                IdentitySystem.STATIC.value,
            )
        )
        password = env.text("IDENTITY_DB_PASSWORD")
        return cls(
            bind_host=env.text("BIND_HOST", "127.0.0.1") or "127.0.0.1",
            bind_port=env.integer("BIND_PORT", 8000),
            public_url=env.text("PUBLIC_URL", "http://127.0.0.1:8000") or "http://127.0.0.1:8000",
            allowed_hosts=env.csv("ALLOWED_HOSTS"),
            allowed_origins=env.csv("ALLOWED_ORIGINS"),
            identity_system=system,
            bearer_token=env.token(required=system is IdentitySystem.STATIC),
            token_subject=env.text("TOKEN_SUBJECT", "operator") or "operator",
            token_scopes=env.words("TOKEN_SCOPES") or SCOPES,
            identity_connection=env.text("IDENTITY_CONNECTION"),
            app_connection=env.text("CONNECTION"),
            identity_db_backend=env.text("IDENTITY_DB_BACKEND", DEFAULT_IDENTITY_DB_BACKEND)
            or DEFAULT_IDENTITY_DB_BACKEND,
            identity_db_host=env.text("IDENTITY_DB_HOST", "127.0.0.1") or "127.0.0.1",
            identity_db_port=env.integer("IDENTITY_DB_PORT", 5432),
            identity_db_name=env.text("IDENTITY_DB_NAME"),
            identity_db_user=env.text("IDENTITY_DB_USER"),
            identity_db_password=SecretStr(password) if password else None,
            identity_db_sqlite_path=env.text("IDENTITY_DB_SQLITE_PATH"),
            identity_issuer=env.text("IDENTITY_ISSUER"),
            identity_jwks_uri=env.text("IDENTITY_JWKS_URI"),
            identity_audience=env.csv("IDENTITY_AUDIENCE"),
            log_level=env.log_level(),
        )
