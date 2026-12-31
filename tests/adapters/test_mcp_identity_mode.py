# tests/adapters/test_mcp_identity_mode.py

"""Identity-system selection and the coordinates each system requires.

One deployment runs one identity system for its whole lifetime: ``local``
authenticates with opaque tokens in the deployment's identity tables (and
mounts the library's sign-in surface), ``agentplane`` verifies Keycloak JWTs
against the issuer's cached JWKS.  No socket is opened and no token is minted
here; the ``agentplane`` verifier is exercised only on strings it refuses
before any key lookup.
"""

from __future__ import annotations

from typing import Any

import jwt as pyjwt
import pytest
from pydantic import SecretStr, ValidationError
from rhosocial.agentplane.errors import ConfigurationError, Unauthenticated
from rhosocial.agentplane.security import JwtTokenVerifier
from rhosocial.user.models.identity.token import AsyncLocalTokenVerifier

from rhosocial.email_tracker.adapters.mcp.config import (
    IdentityOAuthSettings,
    IdentitySystem,
    MailServerSettings,
)
from rhosocial.email_tracker.adapters.mcp.local_identity import LocalIdentityDatabase
from rhosocial.email_tracker.adapters.mcp.scopes import APP_ID, MESSAGE_WRITE, SCOPES
from rhosocial.email_tracker.adapters.mcp.server import EmailTrackerServer
from rhosocial.email_tracker.core.mailbox.memory import AsyncInMemoryMailboxStore
from tests.adapters.identity_support import IdentityEnvironment, LocalDeployment


class Deployments:
    """The canonical blocks, as environment mappings or as built settings."""

    ISSUER = LocalDeployment.ISSUER
    PUBLIC_URL = "https://mail.example.com"
    SECRET = "the-standalone-session-secret"

    @classmethod
    def agentplane_env(cls, **overrides: str) -> dict[str, str]:
        """Every variable an ``agentplane`` deployment names."""
        values = {
            "EMAIL_TRACKER_IDENTITY_SYSTEM": "agentplane",
            "EMAIL_TRACKER_IDENTITY_OAUTH_ISSUER": cls.ISSUER,
            "EMAIL_TRACKER_PUBLIC_URL": cls.PUBLIC_URL,
        }
        values.update(overrides)
        return values

    @classmethod
    def local_env(cls, **overrides: str) -> dict[str, str]:
        """Every variable a ``local`` deployment names."""
        values = {
            "EMAIL_TRACKER_IDENTITY_SYSTEM": "local",
            "EMAIL_TRACKER_IDENTITY_SESSION_SECRET": cls.SECRET,
            "EMAIL_TRACKER_PUBLIC_URL": cls.PUBLIC_URL,
        }
        values.update(overrides)
        return values

    @classmethod
    def agentplane_settings(cls, **overrides: Any) -> MailServerSettings:
        """The ``agentplane`` block without an environment involved."""
        values: dict[str, Any] = {
            "identity_system": IdentitySystem.AGENTPLANE,
            "identity_oauth": IdentityOAuthSettings(issuer=cls.ISSUER),
            "public_url": cls.PUBLIC_URL,
        }
        values.update(overrides)
        return MailServerSettings(**values)

    @classmethod
    def server(cls, settings: MailServerSettings, identity: Any = None) -> EmailTrackerServer:
        return EmailTrackerServer(settings, AsyncInMemoryMailboxStore(), identity)


class UnreadNames(dict):
    """An environment that fails the test when a variable it must not read is read."""

    def __init__(self, names: tuple[str, ...], values: dict[str, str]) -> None:
        super().__init__(values)
        self.names = names

    def get(self, name: str, default: Any = None) -> Any:
        if name in self.names:
            raise AssertionError(f"{name} was read by the other identity system")
        return super().get(name, default)


class TestModeSelection:
    async def test_local_uses_the_library_token_verifier(
        self, identity: IdentityEnvironment
    ) -> None:
        settings = LocalDeployment.local()
        server = Deployments.server(settings, identity.database)
        source = server.credential_source
        assert isinstance(source, AsyncLocalTokenVerifier)
        assert source.metadata() is None
        assert source.resource == f"{LocalDeployment.PUBLIC_URL}/mcp"

    async def test_agentplane_selects_the_jwks_verifier(self) -> None:
        server = Deployments.server(Deployments.agentplane_settings())
        assert isinstance(server.credential_source, JwtTokenVerifier)
        assert server.credential_source.metadata() == {
            "authorization_servers": [Deployments.ISSUER],
            "jwks_uri": f"{Deployments.ISSUER}/protocol/openid-connect/certs",
        }

    async def test_one_verifier_serves_the_sdk_and_the_metadata(
        self, identity: IdentityEnvironment
    ) -> None:
        """One object fills all three roles, so verification and discovery agree."""
        server = Deployments.server(LocalDeployment.local(), identity.database)
        assert server.mcp_server._token_verifier is server.credential_source  # noqa: SLF001

    async def test_local_mode_ignores_the_oauth_block(self, identity: IdentityEnvironment) -> None:
        """One deployment selects one system; the other's coordinates never authenticate."""
        settings = MailServerSettings.from_env(
            Deployments.local_env(EMAIL_TRACKER_IDENTITY_OAUTH_ISSUER=Deployments.ISSUER)
        )
        assert settings.oauth is None
        server = Deployments.server(settings, identity.database)
        assert isinstance(server.credential_source, AsyncLocalTokenVerifier)

    async def test_agentplane_refuses_a_local_identity_database(
        self, identity: IdentityEnvironment
    ) -> None:
        """A process that could reach both would let a request choose its system."""
        with pytest.raises(ConfigurationError, match="one identity system"):
            Deployments.server(Deployments.agentplane_settings(), identity.database)

    async def test_local_refuses_to_start_without_database_coordinates(self) -> None:
        """Missing coordinates are a configuration error at assembly, not a fake table."""
        settings = LocalDeployment.local()
        assert settings.identity_db is None
        with pytest.raises(ConfigurationError, match="DB_HOST"):
            Deployments.server(settings)

    async def test_local_uses_the_configured_database_when_none_is_injected(self) -> None:
        server = Deployments.server(LocalDeployment.local(identity_db=LocalDeployment.database()))
        assert server.identity is not None
        assert isinstance(server.identity.database, LocalIdentityDatabase)
        assert server.identity.database.pool is None  # opened by the lifespan

    async def test_the_tool_scope_map_reaches_the_assembly(self) -> None:
        """Per-tool enforcement reads the one declared map, whichever system verifies."""
        server = Deployments.server(Deployments.agentplane_settings())
        assert server.service_config.scopes_supported == SCOPES
        assert server.service_config.require_scope_for("append_message") == MESSAGE_WRITE

    def test_an_unknown_identity_system_is_refused(self) -> None:
        with pytest.raises(ConfigurationError, match="IDENTITY_SYSTEM"):
            MailServerSettings.from_env({"EMAIL_TRACKER_IDENTITY_SYSTEM": "keycloak"})


class TestAgentplaneSettings:
    def test_the_issuer_is_required_by_the_model(self) -> None:
        with pytest.raises(ValidationError, match="IDENTITY_OAUTH_ISSUER"):
            MailServerSettings(identity_system=IdentitySystem.AGENTPLANE)

    def test_the_issuer_is_required_from_the_environment(self) -> None:
        with pytest.raises(ValidationError, match="IDENTITY_OAUTH_ISSUER"):
            MailServerSettings.from_env({"EMAIL_TRACKER_IDENTITY_SYSTEM": "agentplane"})

    def test_the_issuer_must_be_https_off_loopback(self) -> None:
        with pytest.raises(ValidationError, match="must be https"):
            IdentityOAuthSettings(issuer="http://id.example.com/realms/rhosocial")

    def test_the_canonical_defaults_are_derived_not_restated(self) -> None:
        settings = MailServerSettings.from_env(Deployments.agentplane_env())
        oauth = settings.identity_oauth
        assert oauth is not None
        assert oauth.audience == APP_ID
        assert oauth.keys_url == f"{Deployments.ISSUER}/protocol/openid-connect/certs"
        assert settings.resource_url == f"{Deployments.PUBLIC_URL}/mcp"

    def test_the_jwks_uri_and_resource_can_be_configured(self) -> None:
        settings = MailServerSettings.from_env(
            Deployments.agentplane_env(
                EMAIL_TRACKER_IDENTITY_OAUTH_JWKS_URI="https://keys.example.com/jwks",
                EMAIL_TRACKER_IDENTITY_RESOURCE="https://api.example.com/mail",
            )
        )
        oauth = settings.identity_oauth
        assert oauth is not None
        assert oauth.keys_url == "https://keys.example.com/jwks"
        assert settings.resource_url == "https://api.example.com/mail"
        assert Deployments.server(settings).service_config.resource == (
            "https://api.example.com/mail"
        )

    def test_the_resource_feeds_the_sdk_auth_settings(self) -> None:
        server = Deployments.server(Deployments.agentplane_settings())
        auth = server.mcp_server.settings.auth
        assert str(auth.issuer_url).rstrip("/") == Deployments.ISSUER
        assert str(auth.resource_server_url).rstrip("/") == f"{Deployments.PUBLIC_URL}/mcp"

    def test_agentplane_needs_no_local_coordinates(self) -> None:
        """The JWKS deployment never requires (or reads) the cookie signing key."""
        settings = Deployments.agentplane_settings()
        assert settings.identity_session_secret is None
        assert settings.identity_session_cookie == MailServerSettings.DEFAULT_SESSION_COOKIE
        assert settings.identity_session_ttl_seconds == (
            MailServerSettings.DEFAULT_SESSION_TTL_SECONDS
        )


class TestLocalSettings:
    def test_local_needs_a_session_secret(self) -> None:
        with pytest.raises(ValidationError, match="IDENTITY_SESSION_SECRET"):
            MailServerSettings()

    def test_a_blank_secret_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="must not be blank"):
            MailServerSettings(identity_session_secret=SecretStr("  "))

    def test_local_mode_keeps_its_own_coordinates(self) -> None:
        settings = MailServerSettings.from_env(Deployments.local_env())
        assert settings.identity_system is IdentitySystem.LOCAL
        assert settings.oauth is None
        assert settings.identity_session_secret is not None
        assert settings.resource_url == f"{Deployments.PUBLIC_URL}/mcp"


class TestEachSystemReadsOnlyItsBlock:
    LOCAL_NAMES = (
        "EMAIL_TRACKER_IDENTITY_SESSION_SECRET",
        "RHOSOCIAL_MAIL_IDENTITY_SESSION_SECRET",
        "EMAIL_TRACKER_IDENTITY_SESSION_COOKIE",
        "RHOSOCIAL_MAIL_IDENTITY_SESSION_COOKIE",
    )
    OAUTH_NAMES = (
        "EMAIL_TRACKER_IDENTITY_OAUTH_ISSUER",
        "RHOSOCIAL_MAIL_IDENTITY_OAUTH_ISSUER",
        "EMAIL_TRACKER_IDENTITY_OAUTH_AUDIENCE",
        "RHOSOCIAL_MAIL_IDENTITY_OAUTH_AUDIENCE",
    )

    def test_agentplane_never_reads_the_local_block(self) -> None:
        settings = MailServerSettings.from_env(
            UnreadNames(self.LOCAL_NAMES, Deployments.agentplane_env())
        )
        assert settings.identity_session_secret is None

    def test_local_never_reads_the_oauth_block(self) -> None:
        settings = MailServerSettings.from_env(
            UnreadNames(self.OAUTH_NAMES, Deployments.local_env())
        )
        assert settings.oauth is None


class TestAsymmetricOnly:
    async def test_a_string_that_is_not_a_jwt_resolves_to_nobody(self) -> None:
        source = Deployments.server(Deployments.agentplane_settings()).credential_source
        assert not isinstance(source, AsyncLocalTokenVerifier)
        assert await source.verify("not-a-jwt") is None

    async def test_a_symmetric_token_is_refused_before_any_key_lookup(self) -> None:
        """A JWKS publishes public keys, so an ``HS*`` token is a forgery by construction."""
        source = Deployments.server(Deployments.agentplane_settings()).credential_source
        forged = pyjwt.encode(
            {
                "iss": Deployments.ISSUER,
                "aud": APP_ID,
                "sub": "mallory",
                "exp": 4_000_000_000,
            },
            "a-shared-secret-of-at-least-32-bytes",
            algorithm="HS256",
        )
        with pytest.raises(Unauthenticated, match="algorithm"):
            await source.verify(forged)
        assert await source.verify_token(forged) is None
