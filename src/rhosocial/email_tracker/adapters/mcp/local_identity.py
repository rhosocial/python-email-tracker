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
    the library's :class:`~rhosocial.user.models.identity.token.AsyncLocalTokenVerifier`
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

The identity tables live in the deployment's **own** database
(``<BRAND>_MAIL_DB_*``, PostgreSQL in a deployment, SQLite in tests), in the
schema the deployment names (``mail`` by default).  They are the library's
declarations, applied through :class:`LocalIdentitySchema` -- the same named
queries a deployment step would run -- with the schema qualifying every table
*and* every foreign key it references.  The database is opened and the tables
are created idempotently in the ASGI lifespan's startup
(:class:`LocalIdentityLifespan`), so a malformed or unreachable identity
database fails startup with an explicit error instead of surfacing on the first
request.  The mailbox cache is still in memory; authentication does not depend
on it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractAsyncContextManager
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from rhosocial.activerecord.backend.expression import CreateSchemaStatement
from rhosocial.activerecord.backend.expression.objects import Schema
from rhosocial.activerecord.backend.named_expression import resolve_named_expression
from rhosocial.activerecord.backend.options import ExecutionOptions
from rhosocial.activerecord.backend.schema import StatementType
from rhosocial.activerecord.connection.pool import AsyncBackendPool, PoolConfig
from rhosocial.user.models.impl.postgres.schema import NamedStatements
from rhosocial.user.models.identity.models import AsyncUser
from rhosocial.user.models.identity.password import AsyncPasswordAuth
from rhosocial.user.models.identity.profile import AsyncUserInfo
from rhosocial.user.identity.session import (
    AsyncLocalSessionVerifier,
    AsyncUserAccountSource,
    LocalSession,
)
from rhosocial.user.models.identity.token import AsyncLocalToken, AsyncLocalTokenVerifier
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
    MailDatabaseSettings,
    MailServerSettings,
)
from rhosocial.email_tracker.adapters.mcp.surface import Receive, Send

log = logging.getLogger(__name__)

__all__ = [
    "IDENTITY_MODELS",
    "LocalIdentity",
    "LocalIdentityDatabase",
    "LocalIdentityLifespan",
    "LocalIdentitySchema",
    "LocalIdentityScope",
    "LocalIdentitySessionGate",
    "PathBranch",
    "SessionCookie",
    "create_identity_schema",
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


def create_identity_schema(dialect: Any, schema: str) -> CreateSchemaStatement:
    """Named query: ``CREATE SCHEMA IF NOT EXISTS`` for the deployment's schema.

    A named query is the framework's one allowed module-level function form:
    the provisioning plan names it by dotted path, exactly like the library's
    table queries, and a backend CLI can resolve it.
    """
    return CreateSchemaStatement(dialect, Schema(dialect, schema), if_not_exists=True)


class LocalIdentityDatabase:
    """A deployment's pooled connection to its own database.

    The pool is what makes one credential check cost one connection and lets
    concurrent requests keep their own: the acquired backend is published on
    the framework's ``ContextVar``, which the identity models read, so nothing
    here mutates a model class attribute.

    Two ways in:

    * :meth:`from_settings` is what a deployment uses: the PostgreSQL
      coordinates come from ``<BRAND>_MAIL_DB_*`` and the pool is opened lazily
      by :meth:`start` in the ASGI lifespan's startup, which also provisions
      the identity tables.
    * :meth:`open` is for a process that already has a factory (the tests hand
      it an SQLite backend); it creates the pool immediately, and :meth:`start`
      still provisions.

    ``start`` is idempotent, so a test that prepared the database and an
    application that opens it in its lifespan can share one instance.
    """

    def __init__(
        self,
        *,
        pool: AsyncBackendPool | None = None,
        settings: MailDatabaseSettings | None = None,
        schema: str | None = None,
    ) -> None:
        if (pool is None) == (settings is None):
            raise ValueError("a local identity database is built from a pool or from settings")
        self._pool = pool
        self._settings = settings
        self._schema = settings.schema_name if settings is not None else schema
        self._owns_lifecycle = settings is not None
        self._started = False
        self._closed = False
        self._start_lock = asyncio.Lock()

    @classmethod
    async def open(
        cls,
        backend_factory: Callable[[], Any],
        *,
        min_size: int,
        max_size: int,
        schema: str | None = None,
    ) -> LocalIdentityDatabase:
        """Build and warm the pool from a caller-supplied backend factory."""
        pool = await AsyncBackendPool.create(
            PoolConfig(
                min_size=min_size,
                max_size=max_size,
                backend_factory=backend_factory,
            )
        )
        return cls(pool=pool, schema=schema)

    @classmethod
    def from_settings(cls, settings: MailDatabaseSettings) -> LocalIdentityDatabase:
        """The deployment's own PostgreSQL database, not yet opened."""
        return cls(settings=settings)

    @property
    def pool(self) -> AsyncBackendPool | None:
        """The underlying pool, once :meth:`start` created it (tests reach it)."""
        return self._pool

    @property
    def schema(self) -> str | None:
        """The schema every identity statement is qualified with, when the dialect has one."""
        return self._schema

    @property
    def owns_lifecycle(self) -> bool:
        """Whether this object opened its own pool, and must close it.

        The application owns the pool it built from ``<BRAND>_MAIL_DB_*``; a
        pool handed in by an embedding (tests, another process holding the
        connection) is the caller's to close, and the app must not pull it out
        from under them when its own lifespan ends.
        """
        return self._owns_lifecycle

    async def start(self) -> None:
        """Open the pool (when needed) and make the identity tables exist.

        Called from the ASGI lifespan's startup.  Idempotent: a second call is
        a no-op, and provisioning itself is re-runnable (``IF NOT EXISTS`` on
        the schema, tables and indexes), so a restarted process or a replica
        joining a live deployment does not fail on already-created objects.
        """
        async with self._start_lock:
            if self._started:
                return
            if self._pool is None:
                if self._settings is None:  # defensive: the constructor guarantees one
                    raise RuntimeError("the identity database has neither a pool nor settings")
                self._pool = await AsyncBackendPool.create(
                    PoolConfig(
                        min_size=self._settings.pool_min,
                        max_size=self._settings.pool_max,
                        backend_factory=self.backend_factory,
                    )
                )
            await self.provision()
            self._started = True

    def backend_factory(self) -> Any:
        """A fresh PostgreSQL backend for one pooled connection."""
        from rhosocial.activerecord.backend.impl.postgres.backend import (
            AsyncPostgresBackend,
        )

        if self._settings is None:  # defensive: only the settings path needs a factory
            raise RuntimeError("the identity database has no PostgreSQL settings")
        return AsyncPostgresBackend(connection_config=self._settings.connection_config())

    async def provision(self) -> None:
        """Apply the identity plan to the deployment's schema, idempotently."""
        pool = self._pool
        if pool is None:
            raise RuntimeError("the identity database must be started before it is provisioned")
        async with pool.connection() as backend:
            options = ExecutionOptions(stmt_type=StatementType.DDL)
            for path, params in LocalIdentitySchema.steps(backend.dialect, schema=self._schema):
                statement = resolve_named_expression(path, backend.dialect, params)
                sql, binds = statement.to_sql()
                await backend.execute(sql, binds, options=options)
        log.info(
            "identity schema ready: schema=%s tables=%s",
            self._schema or "(dialect default)",
            ", ".join(LocalIdentitySchema.TABLES),
        )

    def connection(self) -> AbstractAsyncContextManager[Any]:
        """One pooled connection for the duration of one unit of work."""
        if self._pool is None:
            raise RuntimeError("the identity database is not started; open it in the ASGI lifespan")
        return self._pool.connection()

    async def close(self) -> None:
        """Close the pool and every connection it holds (idempotent).

        Only the owner closes: an injected pool stays the caller's, and the
        application's lifespan therefore calls :attr:`owns_lifecycle` first.
        """
        if self._pool is None or self._closed:
            return
        self._closed = True
        self._started = False
        pool = self._pool
        self._pool = None
        await pool.close()


class LocalIdentitySchema:
    """Which identity tables this deployment owns, as the library's named queries.

    There is no second schema definition: the tables are the registered library
    models, and every statement is the library's named query rendered on the
    deployment dialect.  The schema qualifies the table **and every table its
    foreign keys reference**, so a reference cannot bind to another application's
    ``users`` table through ``search_path``; a dialect without a schema namespace
    (SQLite, which the tests run on) would refuse a qualified name, so there the
    name stays unqualified and the database itself is the namespace.

    Every table and index statement is requested with ``IF NOT EXISTS``: this
    plan is re-runnable, which is what lets startup provisioning run on every
    boot and on more than one replica.  The schema statement is emitted only on
    a dialect that has schemas.
    """

    TABLES: tuple[str, ...] = tuple(model.table_name() for model in IDENTITY_MODELS)
    INDEXES: tuple[tuple[str, str], ...] = (
        ("user_infos", "idx_user_infos_status"),
        ("local_tokens", "idx_local_tokens_user"),
    )
    SCHEMA_QUERY = f"{__name__}.create_identity_schema"

    @classmethod
    def qualification(cls, dialect: Any, schema: str | None) -> str | None:
        """The schema *dialect* can qualify names with, or ``None``."""
        if schema is None or not dialect.supports_schema():
            return None
        return schema

    @classmethod
    def steps(
        cls, dialect: Any, *, schema: str | None = None
    ) -> tuple[tuple[str, dict[str, Any]], ...]:
        """``((named query path, parameters), ...)`` in provisioning order."""
        qualified = cls.qualification(dialect, schema)
        steps: list[tuple[str, dict[str, Any]]] = []
        if qualified is not None:
            steps.append((cls.SCHEMA_QUERY, {"schema": qualified}))
        for table in cls.TABLES:
            params: dict[str, Any] = {"table": table, "if_not_exists": True}
            if qualified is not None:
                params["schema"] = qualified
            steps.append((NamedStatements.CREATE_TABLE, params))
        for table, index in cls.INDEXES:
            params = {"table": table, "index": index, "if_not_exists": True}
            if qualified is not None:
                params["schema"] = qualified
            steps.append((NamedStatements.CREATE_INDEX, params))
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


class LocalIdentityLifespan:
    """Open the identity database during startup, and compose the app's lifespan.

    The pool is created and the identity tables are provisioned before the
    server announces itself ready, so an unreachable database or a role that
    cannot create the schema fails startup with an explicit message instead of
    surfacing as a 500 on the first sign-in.  The wrapped application (the MCP
    endpoint) has its own lifespan -- the SDK's session manager starts there --
    and Starlette runs no sub-application lifespan on its own, so this object
    drives the inner protocol while keeping the turn-taking of a single ASGI
    lifespan.

    Non-lifespan scopes are delegated untouched: this layer owns startup only.
    """

    def __init__(self, app: Any, database: LocalIdentityDatabase) -> None:
        self._app = app
        self._database = database

    async def __call__(self, scope: dict[str, Any], receive: Receive, send: Send) -> None:
        if scope.get("type") != "lifespan":
            await self._app(scope, receive, send)
            return
        to_app: asyncio.Queue[Mapping[str, Any]] = asyncio.Queue()
        from_app: asyncio.Queue[Mapping[str, Any]] = asyncio.Queue()

        async def inner_receive() -> Mapping[str, Any]:
            return await to_app.get()

        async def inner_send(message: Mapping[str, Any]) -> None:
            await from_app.put(message)

        task = asyncio.create_task(self._app(scope, inner_receive, inner_send))
        try:
            startup = await receive()
            await to_app.put(startup)
            answered = await from_app.get()
            if answered.get("type") == "lifespan.startup.failed":
                await send(answered)
                return
            try:
                await self._database.start()
            except Exception as error:  # noqa: BLE001 - reported as a startup failure
                log.exception("the identity database could not be opened")
                if self._database.owns_lifecycle:
                    await self._database.close()
                await send(
                    {
                        "type": "lifespan.startup.failed",
                        "message": f"identity database unavailable: {error}",
                    }
                )
                await to_app.put({"type": "lifespan.shutdown"})
                await from_app.get()
                return
            await send({"type": "lifespan.startup.complete"})
            shutdown = await receive()
            await to_app.put(shutdown)
            answered = await from_app.get()
            if self._database.owns_lifecycle:
                await self._database.close()
            await send(answered)
        finally:
            if not task.done():
                task.cancel()
            try:
                await task
            except BaseException:  # noqa: BLE001 - the lifespan answer already carries it
                log.debug("the wrapped application's lifespan ended abnormally", exc_info=True)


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
