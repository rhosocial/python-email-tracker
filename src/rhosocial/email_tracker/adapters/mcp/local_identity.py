# src/rhosocial/email_tracker/adapters/mcp/local_identity.py

"""The standalone (``local``) identity system of one deployment.

``local`` means there is no authorization server: accounts live in this
deployment's identity database (through ``rhosocial-user``), browsers sign in
with a username and a password on this application's own origin, and machine
callers present an opaque token the deployment issued.  The account row, the
login profile (``user_infos``: username, email, display name and status), the
password credential, the signed session cookie and the opaque token are the
identity library's; what this module adds is only what the library cannot know:
*where* those rows live (this deployment's connection) and *what a local caller
may do* (this application's closed scope vocabulary).

One object answers every identity question of a local deployment:

``LocalIdentity.token_verifier``
    the library's :class:`~rhosocial.user.identity.token.AsyncLocalTokenVerifier`
    itself -- the SDK's ``token_verifier`` and the framework's ``verifier`` are
    the same instance, so verification and discovery cannot drift;
``LocalIdentity.session_verifier``
    the login surface's own signed-cookie verifier, re-reading ``status`` and
    ``session_epoch`` on every call;
``LocalIdentity.app``
    the library's mountable sign-in surface (``GET/POST /auth/login``,
    ``POST /auth/logout``) on a FastAPI app, with the shared design system's
    stylesheets mounted at ``/static/webui``.

The login name is the profile's ``username``, never the numeric account id,
and a ``disabled`` profile refuses a sign-in, a live session cookie and an
issued token in the same read.  ``metadata()`` is ``None``, so the RFC 9728
document is a 404: this deployment issues its own credentials and there is no
authorization server to discover.

The identity tables are **not** created by this application: the mailbox store
is still in memory, so the application has no database to hold them.  The
library's declaration of which tables exist is exposed here
(:class:`LocalIdentitySchema`) so the mailbox storage layer can apply the same
named queries when it lands; tests apply them to a real, throwaway SQLite
database.  A deployment that cannot provide the identity connection refuses to
start instead of inventing an in-process token table.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractAsyncContextManager
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from rhosocial.activerecord.connection.pool import AsyncBackendPool, PoolConfig
from rhosocial.user.ddl.queries import NamedStatements
from rhosocial.user.identity.models import AsyncUser
from rhosocial.user.identity.password import AsyncPasswordAuth
from rhosocial.user.identity.profile import AsyncUserInfo
from rhosocial.user.identity.session import (
    AsyncLocalSessionVerifier,
    AsyncUserAccountSource,
    LocalSession,
)
from rhosocial.user.identity.token import AsyncLocalToken, AsyncLocalTokenVerifier
from rhosocial.user.identity.web import (
    LocalLoginCookie,
    LocalLoginCsrf,
    LocalLoginLocale,
    LocalLoginSurface,
    LocalPasswordCheck,
    LocalProfileUsernameLookup,
)

from rhosocial.email_tracker.adapters.mcp.config import (
    IdentitySystem,
    MailServerSettings,
)
from rhosocial.email_tracker.adapters.mcp.surface import Receive, Send

log = logging.getLogger(__name__)

__all__ = [
    "IDENTITY_MODELS",
    "LocalIdentity",
    "LocalIdentityDatabase",
    "LocalIdentitySchema",
    "LocalIdentityScope",
    "LocalIdentitySessionGate",
    "PathBranch",
    "SessionCookie",
]

#: The library models the standalone identity reads -- exactly these.
#:
#: ``users`` is the account anchor and carries ``session_epoch``; ``user_infos``
#: is the profile the sign-in form resolves a username on and the status every
#: verifier re-reads; ``password_auths`` is the credential the form checks;
#: ``local_tokens`` is the opaque credential the MCP surface verifies.  Roles
#: and permissions are not part of a credential check and are not bound here.
IDENTITY_MODELS: tuple[Any, ...] = (
    AsyncUser,
    AsyncUserInfo,
    AsyncPasswordAuth,
    AsyncLocalToken,
)


class LocalIdentityDatabase:
    """A deployment's pooled connection to its identity tables.

    The pool is what makes one credential check cost one connection and lets
    concurrent requests keep their own: the acquired backend is published on
    the framework's ``ContextVar``, which the identity models read, so nothing
    here mutates a model class attribute.  The tables belong to the mailbox
    storage layer (not present yet); this object only opens connections to
    them.
    """

    def __init__(self, pool: AsyncBackendPool) -> None:
        self._pool = pool

    @classmethod
    async def open(
        cls,
        backend_factory: Callable[[], Any],
        *,
        min_size: int,
        max_size: int,
    ) -> LocalIdentityDatabase:
        """Build and warm the pool this process will use."""
        pool = await AsyncBackendPool.create(
            PoolConfig(
                min_size=min_size,
                max_size=max_size,
                backend_factory=backend_factory,
            )
        )
        return cls(pool)

    @property
    def pool(self) -> AsyncBackendPool:
        """The underlying pool (readiness probes and tests reach it)."""
        return self._pool

    def connection(self) -> AbstractAsyncContextManager[Any]:
        """One pooled connection for the duration of one unit of work."""
        return self._pool.connection()

    async def close(self) -> None:
        """Close the pool and every connection it holds."""
        await self._pool.close()


class LocalIdentitySchema:
    """Which identity tables this deployment owns, as the library's named queries.

    There is no second schema definition: the tables are the registered library
    models, and every statement is the library's ``NamedStatements.create_steps``
    rendered on the deployment dialect with the deployment schema -- which
    qualifies the table *and every table its foreign keys reference*, so a
    reference cannot bind to another schema through ``search_path``.

    **Nothing here runs at application startup.**  The mailbox storage layer
    owns provisioning; until it exists this class is the single place a future
    deployment step (or a test) reads the statements from.
    """

    TABLES: tuple[str, ...] = tuple(model.table_name() for model in IDENTITY_MODELS)

    @classmethod
    def steps(
        cls, dialect: Any, *, schema: str | None = None
    ) -> tuple[tuple[str, dict[str, Any]], ...]:
        """``((named query path, parameters), ...)`` for every identity table."""
        steps: list[tuple[str, dict[str, Any]]] = []
        for table in cls.TABLES:
            steps.extend(NamedStatements.create_steps(table, dialect, schema=schema))
        return tuple(steps)


class SessionCookie:
    """The session cookie as it arrives on a request, or nothing.

    A malformed ``Cookie`` header is anonymous, not a 500: the bytes come from
    the client, so a parser error is an answer ("no credential"), never a bug.
    """

    @staticmethod
    def read(headers: Iterable[tuple[bytes, bytes]]) -> dict[str, str]:
        """Every cookie of the request's ``Cookie`` header(s)."""
        raw = "; ".join(
            value.decode("latin-1") for name, value in headers if name.lower() == b"cookie"
        )
        if not raw:
            return {}
        parsed = SimpleCookie()
        try:
            parsed.load(raw)
        except CookieError:
            return {}
        return {name: morsel.value for name, morsel in parsed.items()}

    @classmethod
    def value(cls, headers: Iterable[tuple[bytes, bytes]], name: str) -> str:
        """One cookie's value, or the empty string."""
        return cls.read(headers).get(name, "")


class LocalIdentity:
    """Everything ``local`` mode needs beyond configuration.

    ``agentplane`` mode never constructs this object: its one verifier is the
    JWKS-backed one and the local tables are not part of that deployment at
    all.
    """

    AUTH_PREFIX = "/auth"
    LOGIN_PATH = "/auth/login"
    LOGOUT_PATH = "/auth/logout"
    ASSET_PREFIX = "/static/webui"
    TEMPLATE_DIRECTORY = Path(__file__).resolve().parent / "templates"
    BASE_TEMPLATE = "base.html"

    def __init__(self, settings: MailServerSettings, database: LocalIdentityDatabase) -> None:
        if settings.identity_system is not IdentitySystem.LOCAL:
            raise ValueError("the local identity system is only built when IDENTITY_SYSTEM=local")
        secret = settings.identity_session_secret
        if secret is None:
            raise ValueError("local identity needs the deployment's session secret")
        self._settings = settings
        self._database = database
        self._accounts = AsyncUserAccountSource(status_model=AsyncUserInfo)
        self._tokens = AsyncLocalTokenVerifier(self._accounts, resource=settings.resource_url)
        self._surface = self.build_surface(secret.get_secret_value())
        self._app = self.build_app()

    @property
    def settings(self) -> MailServerSettings:
        """The deployment values this object was built from."""
        return self._settings

    @property
    def database(self) -> LocalIdentityDatabase:
        """The connection the seams and verifiers read through."""
        return self._database

    @property
    def token_verifier(self) -> AsyncLocalTokenVerifier:
        """The one credential verifier MCP (and a future REST) wires in."""
        return self._tokens

    @property
    def session_verifier(self) -> AsyncLocalSessionVerifier:
        """The signed-cookie verifier the login surface itself uses."""
        return self._surface.verifier

    @property
    def login_path(self) -> str:
        """Where the form and its submission live."""
        return str(self._surface.login_path)

    @property
    def logout_path(self) -> str:
        """Where the CSRF-protected sign-out lives."""
        return str(self._surface.logout_path)

    @property
    def cookie_name(self) -> str:
        """The session cookie this deployment writes and reads."""
        return self._settings.identity_session_cookie

    @property
    def app(self) -> Any:
        """The ASGI app serving the sign-in form and the shared stylesheets."""
        return self._app

    def build_surface(self, secret: str) -> LocalLoginSurface:
        """Assemble the library's surface from this deployment's values.

        Every deployment value comes from the settings module; the library
        defaults none of them.  The cookie is host-only (empty domain): each
        application serves its own origin and shares no parent-domain jar.
        """
        secure = self._settings.identity_session_secure
        return LocalLoginSurface(
            usernames=LocalProfileUsernameLookup(),
            passwords=LocalPasswordCheck(),
            accounts=self._accounts,
            secret=secret,
            cookie=LocalLoginCookie(
                name=self._settings.identity_session_cookie,
                secure=secure,
                samesite="lax",
                path="/",
                max_age=self._settings.identity_session_ttl_seconds,
                domain="",
            ),
            csrf=LocalLoginCsrf(
                cookie_name=self._settings.identity_csrf_cookie,
                form_field="csrf_token",
                same_site="lax",
                secure=secure,
                domain="",
            ),
            templates=str(self.TEMPLATE_DIRECTORY),
            base_template=self.BASE_TEMPLATE,
            locale=LocalLoginLocale(cookie_name=self._settings.identity_locale_cookie),
            login_path=self.LOGIN_PATH,
            logout_path=self.LOGOUT_PATH,
            # There is no application home page to return to, so a completed
            # sign-out lands on the form; sending the browser to "/" would
            # answer 404 and look like a failure.
            logout_redirect=self.LOGIN_PATH,
            extra_to_clear=(),
        )

    def build_app(self) -> FastAPI:
        """Mount the form's routes and the stylesheets the page links."""
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        self._surface.mount_assets(app, self.ASSET_PREFIX)
        app.include_router(self._surface.router)
        return app

    async def verify_session(self, token: str) -> LocalSession | None:
        """The account *token* names, re-read from the database, or ``None``."""
        return await self.session_verifier.verify(token)


class PathBranch:
    """Delegate by URL path prefix; everything else goes to *default*.

    A plain ASGI object (no framework): the sign-in app, the session gate and
    the MCP app have different needs around the identity connection, and a
    branch is the smallest thing that expresses "these paths are that app's".
    """

    def __init__(self, routes: Mapping[str, Any], default: Any) -> None:
        self._routes = tuple((prefix.rstrip("/"), branch) for prefix, branch in routes.items())
        self._default = default

    async def __call__(self, scope: dict[str, Any], receive: Receive, send: Send) -> None:
        if scope.get("type") == "http":
            path = scope.get("path", "")
            for prefix, branch in self._routes:
                if path == prefix or path.startswith(prefix + "/"):
                    await branch(scope, receive, send)
                    return
        await self._default(scope, receive, send)


class LocalIdentityScope:
    """Open one pooled identity connection around every HTTP request.

    The identity models read the backend the pool publishes on a ``ContextVar``,
    so the seams, the verifiers and the login form all see the same connection
    without any of them acquiring a second one.  Liveness and readiness are
    handled before this wrapper, so a probe never holds an identity connection.
    """

    def __init__(self, app: Any, database: LocalIdentityDatabase) -> None:
        self._app = app
        self._database = database

    async def __call__(self, scope: dict[str, Any], receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return
        async with self._database.connection():
            await self._app(scope, receive, send)


class LocalIdentitySessionGate:
    """Verify the signed session cookie once per request and publish it.

    There is no application page to guard yet: this is the reusable seam a
    future Web surface reads instead of inventing a second session check.  A
    request without the cookie does no database work at all; a request with an
    expired, revoked or disabled one is anonymous (no principal is published)
    and keeps whatever credential it presented to the surface it addressed,
    such as an MCP bearer token.
    """

    #: Where the verified session is published on the ASGI scope.
    STATE_KEY = "mail_local_session"

    def __init__(self, app: Any, identity: LocalIdentity) -> None:
        self._app = app
        self._identity = identity

    async def __call__(self, scope: dict[str, Any], receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return
        cookie = SessionCookie.value(scope.get("headers", ()), self._identity.cookie_name)
        if cookie:
            session = await self._identity.verify_session(cookie)
            if session is not None:
                scope.setdefault("state", {})[self.STATE_KEY] = session
        await self._app(scope, receive, send)
