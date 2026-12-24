# tests/adapters/test_mcp_identity_mode.py

"""Identity-system selection and the coordinates each system requires.

One deployment runs one identity system for its whole lifetime: ``local`` keeps
the static bearer token, ``agentplane`` verifies Keycloak JWTs against the
issuer's cached JWKS.  No socket is opened and no token is minted here; the
verifier is exercised only on strings it refuses before any key lookup.
"""

from __future__ import annotations

from typing import Any

import jwt as pyjwt
import pytest
from pydantic import SecretStr, ValidationError
from rhosocial.agentplane.errors import ConfigurationError, Unauthenticated
from rhosocial.agentplane.security import JwtTokenVerifier

from rhosocial.email_tracker.adapters.mcp.auth import StaticBearerCredentialSource
from rhosocial.email_tracker.adapters.mcp.config import (
    IdentityOAuthSettings,
    IdentitySystem,
    MailServerSettings,
)
from rhosocial.email_tracker.adapters.mcp.scopes import APP_ID, MESSAGE_WRITE, SCOPES
from rhosocial.email_tracker.adapters.mcp.server import EmailTrackerServer
from rhosocial.email_tracker.core.mailbox.memory import AsyncInMemoryMailboxStore


class Deployments:
    """The canonical blocks, as environment mappings or as built settings."""

    ISSUER = "https://id.example.com/realms/rhosocial"
    PUBLIC_URL = "https://mail.example.com"
    TOKEN = "test-token"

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
            "EMAIL_TRACKER_TOKEN": cls.TOKEN,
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
    def server(cls, settings: MailServerSettings) -> EmailTrackerServer:
        return EmailTrackerServer(settings, AsyncInMemoryMailboxStore())


class UnreadStaticToken(dict):
    """An environment that fails the test when a static-token variable is read."""

    TOKEN_NAMES = ("EMAIL_TRACKER_TOKEN", "EMAIL_TRACKER_TOKEN_FILE")

    def get(self, name: str, default: Any = None) -> Any:
        if name in self.TOKEN_NAMES:
            raise AssertionError(f"{name} was read in agentplane mode")
        return super().get(name, default)


class TestModeSelection:
    def test_local_is_the_default_and_keeps_the_static_bearer_source(self) -> None:
        settings = MailServerSettings(bearer_token=SecretStr(Deployments.TOKEN))
        assert settings.identity_system is IdentitySystem.LOCAL
        assert settings.oauth is None
        source = Deployments.server(settings).credential_source
        assert isinstance(source, StaticBearerCredentialSource)
        assert source.metadata() is None

    def test_agentplane_selects_the_jwks_verifier(self) -> None:
        server = Deployments.server(Deployments.agentplane_settings())
        assert isinstance(server.credential_source, JwtTokenVerifier)
        assert server.credential_source.metadata() == {
            "authorization_servers": [Deployments.ISSUER],
            "jwks_uri": f"{Deployments.ISSUER}/protocol/openid-connect/certs",
        }

    def test_one_verifier_serves_the_sdk_and_the_metadata(self) -> None:
        """One object fills all three roles, so verification and discovery agree."""
        server = Deployments.server(Deployments.agentplane_settings())
        assert server.mcp_server._token_verifier is server.credential_source  # noqa: SLF001

    def test_agentplane_ignores_a_configured_static_token(self) -> None:
        settings = Deployments.agentplane_settings(bearer_token=SecretStr("unused"))
        server = Deployments.server(settings)
        assert isinstance(server.credential_source, JwtTokenVerifier)

    def test_local_mode_ignores_the_oauth_block(self) -> None:
        """One deployment selects one system; the other's coordinates never authenticate."""
        settings = MailServerSettings.from_env(
            Deployments.local_env(EMAIL_TRACKER_IDENTITY_OAUTH_ISSUER=Deployments.ISSUER)
        )
        assert settings.oauth is None
        source = Deployments.server(settings).credential_source
        assert isinstance(source, StaticBearerCredentialSource)

    def test_the_tool_scope_map_reaches_the_assembly(self) -> None:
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

    def test_a_local_deployment_still_needs_the_static_token(self) -> None:
        with pytest.raises(ValidationError, match="EMAIL_TRACKER_TOKEN"):
            MailServerSettings()

    def test_local_mode_keeps_its_own_coordinates(self) -> None:
        settings = MailServerSettings.from_env(Deployments.local_env())
        assert settings.identity_system is IdentitySystem.LOCAL
        assert settings.oauth is None
        assert settings.resource_url == f"{Deployments.PUBLIC_URL}/mcp"
        assert Deployments.server(settings).service_config.resource == (
            f"{Deployments.PUBLIC_URL}/mcp"
        )


class TestStaticTokenIsNotRead:
    def test_the_settings_never_read_it_in_agentplane_mode(self) -> None:
        settings = MailServerSettings.from_env(UnreadStaticToken(Deployments.agentplane_env()))
        assert settings.bearer_token is None

    def test_the_assembled_app_builds_without_one(self) -> None:
        settings = MailServerSettings.from_env(UnreadStaticToken(Deployments.agentplane_env()))
        server = Deployments.server(settings)
        assert isinstance(server.credential_source, JwtTokenVerifier)


class TestAsymmetricOnly:
    async def test_a_string_that_is_not_a_jwt_resolves_to_nobody(self) -> None:
        source = Deployments.server(Deployments.agentplane_settings()).credential_source
        assert not isinstance(source, StaticBearerCredentialSource)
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
