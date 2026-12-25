# src/rhosocial/email_tracker/adapters/mcp/config.py

"""Runtime configuration of the mailbox MCP surface.

Everything is read from the branded ``<BRAND>_MAIL_*`` environment namespace
through one typed model, so a malformed port or an unknown scope fails at
startup with a message naming the variable -- not on the first request.  The
brand is not compiled in: ``APP_BRAND`` (default ``RHOSOCIAL``) is read once
by :class:`EnvironmentTable`, and every other name is composed from it.  The
``.env`` file convention of the sibling services is deliberately not copied:
nothing here loads a file behind the operator's back, and a deployment passes
its environment explicitly.

One deployment selects exactly one identity system for its whole lifetime,
through ``<BRAND>_MAIL_IDENTITY_SYSTEM``:

``local``
    The standalone system: accounts live in this deployment's identity
    database, browsers sign in at ``/auth/login`` with a username and a
    password, and machine callers present an opaque token this deployment
    issued (``rar-user token issue``).  It needs no central issuer, and it no
    longer reads a static operator token: a deployment-wide secret cannot be
    revoked per account, which is exactly what the standalone system exists to
    provide.

``agentplane``
    Keycloak JWTs, verified locally against the issuer's cached JWKS.  The
    issuer is required and the local identity coordinates are not read at all.

A process that could reach both would let a request pick its identity
system, so the selector is validated once, here, and neither branch reads the
other system's coordinates.

The pre-brand names (``EMAIL_TRACKER_<FIELD>``) are still accepted for one
release as an alias of every key: see :class:`EnvironmentTable`.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from enum import Enum
from typing import ClassVar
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

from rhosocial.email_tracker.adapters.mcp.scopes import APP_ID

log = logging.getLogger(__name__)


class EnvironmentTable:
    """Typed reads from one branded environment-variable namespace.

    The names are owned by the platform (rule 5 of the configuration policy):
    every variable is ``<BRAND>_MAIL_<FIELD>``, and ``<BRAND>`` is not
    compiled in.  It is the one bootstrap variable ``APP_BRAND`` (default
    ``RHOSOCIAL``), read once when the table is built; every other name is
    composed from it, so a deployment running as ``ACME`` names
    ``ACME_MAIL_TOKEN`` without patching code.  A brand is deployment-wide:
    every service must see the same ``APP_BRAND``, or the names stop matching.

    The pre-brand names (``EMAIL_TRACKER_<FIELD>``) remain readable for one
    release as an alias of every key.  The branded name always wins; a value
    that came from the alias is reported at WARNING so the operator knows to
    rename it before the alias is retired.
    """

    APP = APP_ID.upper()
    """The application segment of every name this table composes."""

    BRAND_VARIABLE = "APP_BRAND"
    """The one bootstrap variable: where the brand comes from."""

    DEFAULT_BRAND = "RHOSOCIAL"
    """The brand a deployment gets when it says nothing."""

    LEGACY_PREFIX = "EMAIL_TRACKER"
    """The pre-brand namespace, still read as an alias for one release."""

    def __init__(self, values: Mapping[str, str]) -> None:
        self.values = values
        self.brand = (values.get(self.BRAND_VARIABLE) or "").strip() or self.DEFAULT_BRAND

    def key(self, name: str) -> str:
        """The branded variable name, e.g. ``RHOSOCIAL_MAIL_BIND_PORT``."""
        return f"{self.brand}_{self.APP}_{name}"

    def alias(self, name: str) -> str:
        """The pre-brand name of the same key, accepted for one release."""
        return f"{self.LEGACY_PREFIX}_{name}"

    def lookup(self, name: str) -> tuple[str, str | None]:
        """The value of one key, with the variable that supplied it.

        The branded name wins whenever it is set; the alias is consulted only
        when it is absent or blank.  Every reader goes through here, which is
        what makes the alias cover every key rather than the ones someone
        remembered to duplicate.
        """
        branded = self.key(name)
        value = self.values.get(branded)
        if value:
            return branded, value
        legacy = self.alias(name)
        value = self.values.get(legacy)
        if value:
            log.warning(
                "%s is the pre-brand name of %s; rename it before the alias is retired",
                legacy,
                branded,
            )
            return legacy, value
        return branded, None

    def text(self, name: str, default: str | None = None) -> str | None:
        """A non-empty string value, or *default*."""
        _variable, value = self.lookup(name)
        return value or default

    def integer(self, name: str, default: int) -> int:
        """An integer value; a non-numeric one is a configuration error."""
        variable, value = self.lookup(name)
        if value is None:
            return default
        try:
            return int(value)
        except ValueError as error:
            raise ConfigurationError(f"{variable} must be an integer: {value!r}") from error

    def csv(self, name: str) -> tuple[str, ...]:
        """A comma- or semicolon-separated list."""
        raw = self.text(name, "") or ""
        return tuple(item.strip() for item in re.split(r"[,;]", raw) if item.strip())

    def words(self, name: str) -> tuple[str, ...]:
        """A whitespace- or comma-separated list, as scope headers are written."""
        raw = self.text(name, "") or ""
        return tuple(item for item in re.split(r"[\s,]+", raw) if item)

    def secret(self, name: str) -> SecretStr | None:
        """A secret value, or ``None`` when the key is unset or blank.

        The value is wrapped here, not at every call site: ``repr`` of the
        settings then never shows it, and a blank key is "unset" rather than a
        credential nobody can type.
        """
        _variable, value = self.lookup(name)
        return SecretStr(value) if value else None

    def boolean(self, name: str, default: bool) -> bool:
        """A boolean value; anything but a known spelling is a configuration error."""
        variable, value = self.lookup(name)
        if value is None:
            return default
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
        raise ConfigurationError(f"{variable} must be a boolean: {value!r}")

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
            f"IDENTITY_SYSTEM={value!r} is not a registered identity "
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
            raise ValueError(f"IDENTITY_OAUTH_ISSUER must be an absolute URL: {value!r}")
        if parts.scheme != "https" and not cls.is_loopback(parts.hostname):
            raise ValueError(
                "IDENTITY_OAUTH_ISSUER must be https; "
                "http is only accepted for localhost/127.0.0.1"
            )
        return text

    @field_validator("audience")
    @classmethod
    def check_audience(cls, value: str) -> str:
        """The audience is the application id, never blank."""
        text = value.strip()
        if not text:
            raise ValueError("IDENTITY_OAUTH_AUDIENCE must not be blank")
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
    """Everything the MCP surface needs to bind, authenticate and sign in."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    DEFAULT_SESSION_COOKIE: ClassVar[str] = "RHOSOCIAL_SESSION"
    """The session cookie's default name; every surface of one site agrees on it."""
    DEFAULT_CSRF_COOKIE: ClassVar[str] = "RHOSOCIAL_CSRF"
    """The double-submit CSRF cookie's default name."""
    DEFAULT_LOCALE_COOKIE: ClassVar[str] = "RHOSOCIAL_LOCALE"
    """Where the reader's language choice is remembered."""
    DEFAULT_SESSION_TTL_SECONDS: ClassVar[int] = 28800
    """Eight hours: one working day, then the cookie must be renewed."""

    identity_system: IdentitySystem = IdentitySystem.LOCAL
    identity_oauth: IdentityOAuthSettings | None = None
    bind_host: str = "127.0.0.1"
    bind_port: int = Field(default=8000, ge=1, le=65535)
    public_url: str = "http://127.0.0.1:8000"
    allowed_hosts: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    # -- the standalone identity system (local mode only) -----------------
    identity_session_secret: SecretStr | None = None
    identity_session_cookie: str = DEFAULT_SESSION_COOKIE
    identity_session_secure: bool = False
    identity_session_ttl_seconds: int = Field(default=DEFAULT_SESSION_TTL_SECONDS, ge=60)
    identity_csrf_cookie: str = DEFAULT_CSRF_COOKIE
    identity_locale_cookie: str = DEFAULT_LOCALE_COOKIE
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

    @field_validator("identity_session_secret")
    @classmethod
    def check_session_secret(cls, value: SecretStr | None) -> SecretStr | None:
        """A blank secret cannot sign anything; refuse it before it is used."""
        if value is None:
            return None
        if not value.get_secret_value().strip():
            raise ValueError("identity_session_secret must not be blank when it is set")
        return value

    @field_validator("identity_session_cookie", "identity_csrf_cookie", "identity_locale_cookie")
    @classmethod
    def check_cookie_name(cls, value: str) -> str:
        """Cookie names are HTTP tokens; a separator or a space is not one."""
        if not value.strip() or any(character in value for character in " ;,=\t"):
            raise ValueError(f"not a cookie name: {value!r}")
        return value

    @model_validator(mode="after")
    def check_identity_block(self) -> MailServerSettings:
        """Validate exactly the selected identity system's coordinates.

        ``agentplane`` requires the issuer and never requires (or reads) the
        local coordinates.  ``local`` requires the cookie signing secret: the
        login surface cannot sign a session without it, and there is no
        default, because a compiled-in signing key would let any deployment's
        cookie verify against another.  The resource identifier defaults to
        the public MCP URL, so it always names this deployment's own end.
        """
        oauth = self.identity_oauth
        if self.identity_system is IdentitySystem.AGENTPLANE:
            if oauth is None:
                raise ValueError(
                    "IDENTITY_OAUTH_ISSUER is required when IDENTITY_SYSTEM=agentplane"
                )
            return self
        if self.identity_session_secret is None:
            raise ValueError(
                "IDENTITY_SESSION_SECRET is required when IDENTITY_SYSTEM=local: the "
                "standalone sign-in has no other key to sign its session cookie with"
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
        """Read the settings from the branded ``<BRAND>_MAIL_*`` variables.

        The brand comes from ``APP_BRAND`` inside *environ* (default
        ``RHOSOCIAL``), so an ``ACME`` deployment is configured with
        ``ACME_MAIL_*`` names; the pre-brand ``EMAIL_TRACKER_*`` names are
        still read for one release.  Each system reads only its own block: in
        ``local`` the OAuth coordinates are not touched, and in ``agentplane``
        the session secret is not touched.  The retired static-token names are
        read in ``local`` **only to warn** -- see
        :meth:`warn_about_retired_static_token`.
        """
        env = EnvironmentTable(environ if environ is not None else os.environ)
        identity_system = IdentitySystem.parse(env.text("IDENTITY_SYSTEM", "local") or "local")
        is_agentplane = identity_system is IdentitySystem.AGENTPLANE
        public_url = env.text("PUBLIC_URL", "http://127.0.0.1:8000") or "http://127.0.0.1:8000"
        if not is_agentplane:
            cls.warn_about_retired_static_token(env)
        return cls(
            identity_system=identity_system,
            identity_oauth=cls.read_oauth(env) if is_agentplane else None,
            bind_host=env.text("BIND_HOST", "127.0.0.1") or "127.0.0.1",
            bind_port=env.integer("BIND_PORT", 8000),
            public_url=public_url,
            allowed_hosts=env.csv("ALLOWED_HOSTS"),
            allowed_origins=env.csv("ALLOWED_ORIGINS"),
            identity_session_secret=(
                None if is_agentplane else env.secret("IDENTITY_SESSION_SECRET")
            ),
            identity_session_cookie=(
                cls.DEFAULT_SESSION_COOKIE
                if is_agentplane
                else (
                    env.text("IDENTITY_SESSION_COOKIE", cls.DEFAULT_SESSION_COOKIE)
                    or cls.DEFAULT_SESSION_COOKIE
                )
            ),
            identity_session_secure=(
                False
                if is_agentplane
                else env.boolean("IDENTITY_SESSION_SECURE", urlsplit(public_url).scheme == "https")
            ),
            identity_session_ttl_seconds=(
                cls.DEFAULT_SESSION_TTL_SECONDS
                if is_agentplane
                else env.integer("IDENTITY_SESSION_TTL_SECONDS", cls.DEFAULT_SESSION_TTL_SECONDS)
            ),
            identity_csrf_cookie=(
                cls.DEFAULT_CSRF_COOKIE
                if is_agentplane
                else (
                    env.text("IDENTITY_CSRF_COOKIE", cls.DEFAULT_CSRF_COOKIE)
                    or cls.DEFAULT_CSRF_COOKIE
                )
            ),
            identity_locale_cookie=(
                cls.DEFAULT_LOCALE_COOKIE
                if is_agentplane
                else (
                    env.text("IDENTITY_LOCALE_COOKIE", cls.DEFAULT_LOCALE_COOKIE)
                    or cls.DEFAULT_LOCALE_COOKIE
                )
            ),
            log_level=env.log_level(),
        )

    @classmethod
    def read_oauth(cls, env: EnvironmentTable) -> IdentityOAuthSettings | None:
        """The issuer coordinates, or ``None`` when no issuer is named.

        Called only in ``agentplane`` mode, so ``local`` never reads an OAuth
        variable; a deployment that names no issuer fails the model validator
        rather than starting with a half-configured block.
        """
        issuer = env.text("IDENTITY_OAUTH_ISSUER", "") or ""
        if not issuer.strip():
            return None
        return IdentityOAuthSettings(
            issuer=issuer,
            audience=env.text("IDENTITY_OAUTH_AUDIENCE", APP_ID) or APP_ID,
            jwks_uri=env.text("IDENTITY_OAUTH_JWKS_URI", "") or "",
            resource=env.text("IDENTITY_RESOURCE", "") or "",
        )

    @classmethod
    def warn_about_retired_static_token(cls, env: EnvironmentTable) -> None:
        """Report a leftover static token, which ``local`` no longer authenticates.

        The value is read and dropped, never wrapped: the operator must see a
        warning rather than a credential the server silently stopped honouring.
        ``agentplane`` never calls this, so that branch still reads no static
        token at all.
        """
        for name in ("TOKEN_FILE", "TOKEN"):
            variable, value = env.lookup(name)
            if value:
                log.warning(
                    "%s is retired: local mode authenticates with opaque tokens issued by "
                    "the identity database; migrate with "
                    "`rar-user token issue --user <id> --scope <scope>` and unset it",
                    variable,
                )
                return
