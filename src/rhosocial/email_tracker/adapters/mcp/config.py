# src/rhosocial/email_tracker/adapters/mcp/config.py

"""Runtime configuration of the mailbox MCP surface.

Everything is read from ``EMAIL_TRACKER_*`` environment variables through one
typed model, so a malformed port or an unknown scope fails at startup with a
message naming the variable -- not on the first request.  The ``.env`` file
convention of the sibling services is deliberately not copied: nothing here
loads a file behind the operator's back, and a deployment passes its
environment explicitly.

One deployment selects exactly one identity system for its whole lifetime,
through ``EMAIL_TRACKER_IDENTITY_SYSTEM``:

``local``
    One operator bearer token (``EMAIL_TRACKER_TOKEN`` or a file).  This is
    the default and needs no central issuer.

``agentplane``
    Keycloak JWTs, verified locally against the issuer's cached JWKS.  The
    issuer is required and the static token is not read at all.

A process that could reach both would let a request pick its identity
system, so the selector is validated once, here, and neither branch reads the
other system's coordinates.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from enum import Enum
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)
from rhosocial.agentplane.errors import ConfigurationError

from rhosocial.email_tracker.adapters.mcp.scopes import APP_ID, SCOPES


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


class IdentitySystem(str, Enum):
    """The identity system a deployment selected for its whole lifetime."""

    LOCAL = "local"
    AGENTPLANE = "agentplane"

    @classmethod
    def parse(cls, value: str) -> IdentitySystem:
        """One registered system name, refused unless it is in the vocabulary."""
        selected = (value or "").strip().lower()
        for member in cls:
            if member.value == selected:
                return member
        allowed = ", ".join(member.value for member in cls)
        raise ConfigurationError(
            f"EMAIL_TRACKER_IDENTITY_SYSTEM={value!r} is not a registered identity "
            f"system; choose one of: {allowed}"
        )

    def __str__(self) -> str:
        return self.value


class IdentityOAuthSettings(BaseModel):
    """What verifying a central-issuer JWT needs in ``agentplane`` mode.

    ``issuer`` is compared against the token's ``iss`` exactly, so it is
    normalized only by dropping a trailing slash -- never rewritten.  ``aud``
    is the logical application id (``mail``), because Keycloak binds it to a
    client scope rather than to the endpoint URL.  ``jwks_uri`` and
    ``resource`` are blank by default and read through :attr:`keys_url` and
    :attr:`MailServerSettings.resource_url`, so a deployment that names only
    the issuer cannot produce a half-configured block.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    issuer: str
    audience: str = APP_ID
    jwks_uri: str = ""
    resource: str = ""

    @field_validator("issuer")
    @classmethod
    def check_issuer(cls, value: str) -> str:
        """Require an absolute issuer: https everywhere, http on loopback only."""
        text = value.strip().rstrip("/")
        parts = urlsplit(text)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError(
                f"EMAIL_TRACKER_IDENTITY_OAUTH_ISSUER must be an absolute URL: {value!r}"
            )
        if parts.scheme != "https" and not cls.is_loopback(parts.hostname):
            raise ValueError(
                "EMAIL_TRACKER_IDENTITY_OAUTH_ISSUER must be https; "
                "http is only accepted for localhost/127.0.0.1"
            )
        return text

    @field_validator("audience")
    @classmethod
    def check_audience(cls, value: str) -> str:
        """The audience is the application id, never blank."""
        text = value.strip()
        if not text:
            raise ValueError("EMAIL_TRACKER_IDENTITY_OAUTH_AUDIENCE must not be blank")
        return text

    @field_validator("jwks_uri", "resource")
    @classmethod
    def check_endpoint(cls, value: str) -> str:
        """A blank value means "derive the default"; a value must be an absolute URL."""
        text = value.strip().rstrip("/")
        if not text:
            return ""
        parts = urlsplit(text)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError(f"not an absolute http(s) URL: {value!r}")
        return text

    @property
    def keys_url(self) -> str:
        """Where the issuer publishes its signing keys.

        Keycloak publishes them below the realm, which is the only layout a
        central-issuer deployment here uses; an explicit ``jwks_uri`` wins.
        """
        return self.jwks_uri or f"{self.issuer}/protocol/openid-connect/certs"

    @staticmethod
    def is_loopback(hostname: str | None) -> bool:
        """Whether a host name is a loopback name."""
        return (hostname or "").lower() in {"127.0.0.1", "localhost", "::1"}


class MailServerSettings(BaseModel):
    """Everything the MCP surface needs to bind and authenticate."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    identity_system: IdentitySystem = IdentitySystem.LOCAL
    identity_oauth: IdentityOAuthSettings | None = None
    bind_host: str = "127.0.0.1"
    bind_port: int = Field(default=8000, ge=1, le=65535)
    public_url: str = "http://127.0.0.1:8000"
    allowed_hosts: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    bearer_token: SecretStr | None = None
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

    @field_validator("bearer_token")
    @classmethod
    def check_bearer_token(cls, value: SecretStr | None) -> SecretStr | None:
        """A blank token is not a credential; refuse it before anything compares it."""
        if value is None:
            return None
        if not value.get_secret_value().strip():
            raise ValueError("EMAIL_TRACKER_TOKEN must not be blank when it is set")
        return value

    @model_validator(mode="after")
    def check_identity_block(self) -> MailServerSettings:
        """Validate exactly the selected identity system's coordinates.

        ``agentplane`` requires the issuer and never requires (or reads) the
        static token.  ``local`` requires the token, exactly as before the
        selector existed.  The resource identifier defaults to the public MCP
        URL, so it always names this deployment's own end.
        """
        oauth = self.identity_oauth
        if self.identity_system is IdentitySystem.AGENTPLANE:
            if oauth is None:
                raise ValueError(
                    "EMAIL_TRACKER_IDENTITY_OAUTH_ISSUER is required when "
                    "EMAIL_TRACKER_IDENTITY_SYSTEM=agentplane"
                )
            return self
        if self.bearer_token is None:
            raise ValueError(
                "EMAIL_TRACKER_TOKEN or EMAIL_TRACKER_TOKEN_FILE is required: the "
                "MCP surface refuses to start without a bearer credential"
            )
        return self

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
    def oauth(self) -> IdentityOAuthSettings | None:
        """The issuer coordinates when this deployment runs on agentplane, else ``None``.

        Holding the coordinates aside in ``local`` mode is what keeps a
        deployment from authenticating with one system while publishing the
        discovery document of the other.
        """
        if self.identity_system is IdentitySystem.AGENTPLANE:
            return self.identity_oauth
        return None

    @property
    def resource_url(self) -> str:
        """The RFC 8707 resource identifier the verifier and the PRM document use."""
        oauth = self.oauth
        if oauth is not None and oauth.resource:
            return oauth.resource
        return self.mcp_url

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
        """Read the settings from ``EMAIL_TRACKER_*`` variables.

        The static token is read **only** in ``local`` mode; under
        ``agentplane`` the branch returns ``None`` without touching the
        variable, which is what makes ``EMAIL_TRACKER_TOKEN`` genuinely
        optional rather than "required but ignored".
        """
        env = EnvironmentTable(environ if environ is not None else os.environ)
        identity_system = IdentitySystem.parse(env.text("IDENTITY_SYSTEM", "local") or "local")
        is_agentplane = identity_system is IdentitySystem.AGENTPLANE
        public_url = env.text("PUBLIC_URL", "http://127.0.0.1:8000") or "http://127.0.0.1:8000"
        issuer = env.text("IDENTITY_OAUTH_ISSUER", "") or ""
        return cls(
            identity_system=identity_system,
            identity_oauth=(
                IdentityOAuthSettings(
                    issuer=issuer,
                    audience=env.text("IDENTITY_OAUTH_AUDIENCE", APP_ID) or APP_ID,
                    jwks_uri=env.text("IDENTITY_OAUTH_JWKS_URI", "") or "",
                    resource=env.text("IDENTITY_RESOURCE", "") or "",
                )
                if is_agentplane and issuer.strip()
                else None
            ),
            bind_host=env.text("BIND_HOST", "127.0.0.1") or "127.0.0.1",
            bind_port=env.integer("BIND_PORT", 8000),
            public_url=public_url,
            allowed_hosts=env.csv("ALLOWED_HOSTS"),
            allowed_origins=env.csv("ALLOWED_ORIGINS"),
            bearer_token=None if is_agentplane else env.token(),
            token_subject=env.text("TOKEN_SUBJECT", "operator") or "operator",
            token_scopes=env.words("TOKEN_SCOPES") or SCOPES,
            log_level=env.log_level(),
        )
