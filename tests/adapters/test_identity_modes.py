# tests/adapters/test_identity_modes.py

"""One identity system per deployment: selection, refusal, sources, manifest.

Everything is in process: the local source runs against fakes, the Keycloak
source signs a real RS256 token against an injected JWKS document, and no
database or socket is opened.
"""

from __future__ import annotations

import ast
import json
import re
import time
from pathlib import Path
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr, ValidationError
from rhosocial.mcpserver import ConfigurationError, JwksCache, Unauthenticated

from rhosocial.email_tracker.adapters.mcp.agentplane_auth import AgentplaneTokenSource
from rhosocial.email_tracker.adapters.mcp.auth import StaticBearerCredentialSource
from rhosocial.email_tracker.adapters.mcp.config import IdentitySystem, MailServerSettings
from rhosocial.email_tracker.adapters.mcp.identity_connection import IdentityConnection
from rhosocial.email_tracker.adapters.mcp.local_auth import LOCAL_ISSUER, LocalAccessTokenSource
from rhosocial.email_tracker.adapters.mcp.manifest import MailManifestBuilder
from rhosocial.email_tracker.adapters.mcp.scopes import MESSAGE_READ, MESSAGE_WRITE, SCOPES
from rhosocial.email_tracker.adapters.mcp.server import EmailTrackerServer
from rhosocial.email_tracker.core.mailbox.memory import AsyncInMemoryMailboxStore

SOURCE_ROOT = Path(__file__).resolve().parents[2] / "src" / "rhosocial" / "email_tracker"
ISS = "https://keycloak.example/realms/rhosocial"
JWKS_URI = f"{ISS}/protocol/openid-connect/certs"
AUDIENCE = "mail-api"


class FakeConnection:
    """The holder's bind(), counted; it binds nothing real."""

    def __init__(self) -> None:
        self.binds = 0

    async def bind(self) -> Any:
        self.binds += 1
        return None


class FakeRecord:
    def __init__(self, **values: Any) -> None:
        self.__dict__.update(values)


class FakeAuthenticated:
    """The shape authenticate_access_token_async returns: a user and a row."""

    def __init__(
        self,
        user_id: int = 42,
        scopes: str = "",
        expires_at: Any = None,
        token_id: Any = 7,
    ) -> None:
        self.user = FakeRecord(id=user_id)
        self.token = FakeRecord(scopes=scopes, expires_at=expires_at, id=token_id)


class FakeAuthenticator:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.presented: list[str] = []

    async def authenticate(self, raw_token: str) -> Any:
        self.presented.append(raw_token)
        return self.result


class TestModeSettings:
    def test_unset_variable_keeps_the_static_token(self) -> None:
        settings = MailServerSettings.from_env({"EMAIL_TRACKER_TOKEN": "token"})
        assert settings.identity_system is IdentitySystem.STATIC
        assert settings.bearer_token is not None
        assert settings.bearer_token.get_secret_value() == "token"

    def test_static_without_a_token_is_refused(self) -> None:
        with pytest.raises(ConfigurationError):
            MailServerSettings.from_env({})

    def test_static_refuses_an_identity_database(self) -> None:
        with pytest.raises(ValidationError):
            MailServerSettings.from_env(
                {
                    "EMAIL_TRACKER_TOKEN": "token",
                    "EMAIL_TRACKER_IDENTITY_DB_SQLITE_PATH": ":memory:",
                }
            )

    def test_static_refuses_a_keycloak_issuer(self) -> None:
        with pytest.raises(ValidationError):
            MailServerSettings.from_env(
                {"EMAIL_TRACKER_TOKEN": "token", "EMAIL_TRACKER_IDENTITY_ISSUER": ISS}
            )

    def test_local_refuses_a_static_token(self) -> None:
        with pytest.raises(ValidationError):
            MailServerSettings.from_env(
                {
                    "EMAIL_TRACKER_IDENTITY_SYSTEM": "local",
                    "EMAIL_TRACKER_TOKEN": "token",
                    "EMAIL_TRACKER_IDENTITY_DB_SQLITE_PATH": ":memory:",
                }
            )

    def test_local_requires_an_identity_database(self) -> None:
        with pytest.raises(ValidationError):
            MailServerSettings.from_env({"EMAIL_TRACKER_IDENTITY_SYSTEM": "local"})

    def test_local_refuses_keycloak_settings(self) -> None:
        with pytest.raises(ValidationError):
            MailServerSettings.from_env(
                {
                    "EMAIL_TRACKER_IDENTITY_SYSTEM": "local",
                    "EMAIL_TRACKER_IDENTITY_DB_SQLITE_PATH": ":memory:",
                    "EMAIL_TRACKER_IDENTITY_JWKS_URI": JWKS_URI,
                }
            )

    def test_local_accepts_one_database_selector(self) -> None:
        settings = MailServerSettings.from_env(
            {
                "EMAIL_TRACKER_IDENTITY_SYSTEM": "local",
                "EMAIL_TRACKER_IDENTITY_DB_SQLITE_PATH": ":memory:",
            }
        )
        assert settings.identity_system is IdentitySystem.LOCAL
        assert settings.bearer_token is None
        assert settings.identity_db_sqlite_path == ":memory:"

    def test_local_refuses_two_database_selectors(self) -> None:
        with pytest.raises(ValidationError):
            MailServerSettings.from_env(
                {
                    "EMAIL_TRACKER_IDENTITY_SYSTEM": "local",
                    "EMAIL_TRACKER_IDENTITY_DB_SQLITE_PATH": ":memory:",
                    "EMAIL_TRACKER_IDENTITY_DB_NAME": "identity",
                }
            )

    def test_local_falls_back_to_the_application_connection(self) -> None:
        settings = MailServerSettings.from_env(
            {
                "EMAIL_TRACKER_IDENTITY_SYSTEM": "local",
                "EMAIL_TRACKER_CONNECTION": "connections.identity",
            }
        )
        assert settings.app_connection == "connections.identity"
        assert settings.resolves_identity_database is True

    def test_agentplane_requires_an_issuer(self) -> None:
        with pytest.raises(ValidationError):
            MailServerSettings.from_env(
                {
                    "EMAIL_TRACKER_IDENTITY_SYSTEM": "agentplane",
                    "EMAIL_TRACKER_IDENTITY_JWKS_URI": JWKS_URI,
                }
            )

    def test_agentplane_requires_a_jwks(self) -> None:
        with pytest.raises(ValidationError):
            MailServerSettings.from_env(
                {
                    "EMAIL_TRACKER_IDENTITY_SYSTEM": "agentplane",
                    "EMAIL_TRACKER_IDENTITY_ISSUER": ISS,
                }
            )

    def test_agentplane_refuses_a_static_token(self) -> None:
        with pytest.raises(ValidationError):
            MailServerSettings.from_env(
                {
                    "EMAIL_TRACKER_IDENTITY_SYSTEM": "agentplane",
                    "EMAIL_TRACKER_IDENTITY_ISSUER": ISS,
                    "EMAIL_TRACKER_IDENTITY_JWKS_URI": JWKS_URI,
                    "EMAIL_TRACKER_TOKEN": "token",
                }
            )

    def test_agentplane_refuses_an_identity_database(self) -> None:
        with pytest.raises(ValidationError):
            MailServerSettings.from_env(
                {
                    "EMAIL_TRACKER_IDENTITY_SYSTEM": "agentplane",
                    "EMAIL_TRACKER_IDENTITY_ISSUER": ISS,
                    "EMAIL_TRACKER_IDENTITY_JWKS_URI": JWKS_URI,
                    "EMAIL_TRACKER_IDENTITY_DB_SQLITE_PATH": ":memory:",
                }
            )

    def test_agentplane_accepts_issuer_jwks_and_audience(self) -> None:
        settings = MailServerSettings.from_env(
            {
                "EMAIL_TRACKER_IDENTITY_SYSTEM": "agentplane",
                "EMAIL_TRACKER_IDENTITY_ISSUER": ISS,
                "EMAIL_TRACKER_IDENTITY_JWKS_URI": JWKS_URI,
                "EMAIL_TRACKER_IDENTITY_AUDIENCE": AUDIENCE,
            }
        )
        assert settings.identity_system is IdentitySystem.AGENTPLANE
        assert settings.identity_audience == (AUDIENCE,)

    def test_an_unknown_system_names_the_variable(self) -> None:
        with pytest.raises(ConfigurationError) as caught:
            MailServerSettings.from_env({"EMAIL_TRACKER_IDENTITY_SYSTEM": "keycloak"})
        assert "EMAIL_TRACKER_IDENTITY_SYSTEM" in str(caught.value)


class TestCredentialSourceSelection:
    def test_static_selects_the_operator_token(self) -> None:
        server = EmailTrackerServer(
            MailServerSettings(bearer_token=SecretStr("token")),
            AsyncInMemoryMailboxStore(),
        )
        assert isinstance(server.credential_source, StaticBearerCredentialSource)
        assert server.identity_connection is None

    def test_local_selects_the_access_token_source(self) -> None:
        server = EmailTrackerServer(
            MailServerSettings(
                identity_system=IdentitySystem.LOCAL,
                identity_db_sqlite_path=":memory:",
            ),
            AsyncInMemoryMailboxStore(),
        )
        assert isinstance(server.credential_source, LocalAccessTokenSource)
        assert isinstance(server.identity_connection, IdentityConnection)

    def test_agentplane_selects_the_jwt_verifier(self) -> None:
        server = EmailTrackerServer(
            MailServerSettings(
                identity_system=IdentitySystem.AGENTPLANE,
                identity_issuer=ISS,
                identity_jwks_uri=JWKS_URI,
                identity_audience=(AUDIENCE,),
            ),
            AsyncInMemoryMailboxStore(),
        )
        source = server.credential_source
        assert isinstance(source, AgentplaneTokenSource)
        assert source.issuer == ISS
        assert source.audience == (AUDIENCE,)


class TestLocalAccessTokenSource:
    async def test_subject_is_the_string_user_id(self) -> None:
        connection = FakeConnection()
        source = LocalAccessTokenSource(
            connection,
            resource="http://127.0.0.1:8000/mcp",
            authenticator=FakeAuthenticator(
                FakeAuthenticated(user_id=42, scopes=f"{MESSAGE_READ} {MESSAGE_WRITE}")
            ),
        )
        principal = await source.verify("rs_t_secret")
        assert principal is not None
        assert principal.central_user_id == "42"
        assert isinstance(principal.central_user_id, str)
        assert principal.scopes == frozenset({MESSAGE_READ, MESSAGE_WRITE})
        assert principal.issuer == LOCAL_ISSUER
        assert principal.resource == "http://127.0.0.1:8000/mcp"
        assert principal.token_id == "7"
        assert connection.binds == 1

    async def test_scopes_outside_the_vocabulary_are_dropped(self) -> None:
        source = LocalAccessTokenSource(
            FakeConnection(),
            resource="http://127.0.0.1:8000/mcp",
            authenticator=FakeAuthenticator(
                FakeAuthenticated(scopes=f"{MESSAGE_READ} user.users:read")
            ),
        )
        principal = await source.verify("rs_t_secret")
        assert principal is not None
        assert principal.scopes == frozenset({MESSAGE_READ})

    async def test_a_refused_token_is_none(self) -> None:
        source = LocalAccessTokenSource(
            FakeConnection(),
            resource="http://127.0.0.1:8000/mcp",
            authenticator=FakeAuthenticator(None),
        )
        assert await source.verify("rs_t_revoked") is None

    async def test_an_empty_token_does_not_touch_the_database(self) -> None:
        connection = FakeConnection()
        authenticator = FakeAuthenticator(FakeAuthenticated())
        source = LocalAccessTokenSource(
            connection, resource="http://127.0.0.1:8000/mcp", authenticator=authenticator
        )
        assert await source.verify("") is None
        assert connection.binds == 0
        assert authenticator.presented == []

    async def test_the_sdk_view_carries_the_subject(self) -> None:
        source = LocalAccessTokenSource(
            FakeConnection(),
            resource="http://127.0.0.1:8000/mcp",
            authenticator=FakeAuthenticator(FakeAuthenticated(user_id=9, scopes=MESSAGE_READ)),
        )
        accepted = await source.verify_token("rs_t_secret")
        assert accepted is not None
        assert accepted.subject == "9"
        assert accepted.scopes == [MESSAGE_READ]

    def test_there_is_no_authorization_server_to_advertise(self) -> None:
        source = LocalAccessTokenSource(FakeConnection(), resource="http://127.0.0.1:8000/mcp")
        assert source.metadata() is None


class SigningMaterial:
    """A throwaway RSA key and the JWKS document that publishes it."""

    KID = "test-key"

    def __init__(self) -> None:
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def jwks(self) -> dict[str, Any]:
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.private_key.public_key()))
        jwk.update({"kid": self.KID, "alg": "RS256", "use": "sig"})
        return {"keys": [jwk]}

    def cache(self) -> JwksCache:
        document = self.jwks()

        async def fetch(uri: str) -> str:
            return json.dumps(document)

        return JwksCache(JWKS_URI, fetch=fetch)

    def token(self, **overrides: Any) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "sub": "kc-subject-1",
            "iss": ISS,
            "aud": AUDIENCE,
            "exp": now + 300,
            "iat": now,
            "scope": f"{MESSAGE_READ} foreign.scope",
        }
        claims.update(overrides)
        return jwt.encode(
            claims,
            self.private_key,
            algorithm="RS256",
            headers={"kid": self.KID},
        )


class TestAgentplaneTokenSource:
    async def test_the_subject_is_the_keycloak_sub(self) -> None:
        material = SigningMaterial()
        source = AgentplaneTokenSource(
            issuer=ISS,
            jwks_uri=JWKS_URI,
            resource="https://mail.example.com/mcp",
            audience=(AUDIENCE,),
            jwks_cache=material.cache(),
        )
        principal = await source.verify(material.token())
        assert principal is not None
        assert principal.central_user_id == "kc-subject-1"
        assert principal.scopes == frozenset({MESSAGE_READ})
        assert principal.issuer == ISS

    async def test_a_foreign_audience_is_refused(self) -> None:
        material = SigningMaterial()
        source = AgentplaneTokenSource(
            issuer=ISS,
            jwks_uri=JWKS_URI,
            resource="https://mail.example.com/mcp",
            audience=(AUDIENCE,),
            jwks_cache=material.cache(),
        )
        with pytest.raises(Unauthenticated):
            await source.verify(material.token(aud="another-service"))

    async def test_a_foreign_issuer_is_refused(self) -> None:
        material = SigningMaterial()
        source = AgentplaneTokenSource(
            issuer=ISS,
            jwks_uri=JWKS_URI,
            resource="https://mail.example.com/mcp",
            jwks_cache=material.cache(),
        )
        with pytest.raises(Unauthenticated):
            await source.verify(material.token(iss="https://elsewhere.example"))

    async def test_the_sdk_view_answers_none_for_a_bad_token(self) -> None:
        material = SigningMaterial()
        source = AgentplaneTokenSource(
            issuer=ISS,
            jwks_uri=JWKS_URI,
            resource="https://mail.example.com/mcp",
            audience=(AUDIENCE,),
            jwks_cache=material.cache(),
        )
        assert await source.verify_token("not-a-jwt") is None
        accepted = await source.verify_token(material.token())
        assert accepted is not None
        assert accepted.subject == "kc-subject-1"


class TestModeDependentManifest:
    def test_static_keeps_the_service_token_view(self) -> None:
        manifest = MailManifestBuilder(MailServerSettings(bearer_token=SecretStr("token"))).build()
        assert manifest.identity.binding == "service_token"
        assert manifest.identity.audience == "mail"
        assert manifest.capabilities["identity_system"] == "static"

    def test_local_names_no_keycloak_audience(self) -> None:
        manifest = MailManifestBuilder(
            MailServerSettings(
                identity_system=IdentitySystem.LOCAL,
                identity_db_sqlite_path=":memory:",
            )
        ).build()
        assert manifest.identity.binding == "local_token"
        assert manifest.identity.audience == ""
        assert manifest.identity.scopes == SCOPES
        assert manifest.capabilities == {
            "directory_snapshot": False,
            "identity_system": "local",
            "browser_session": False,
        }

    def test_agentplane_publishes_the_token_audience(self) -> None:
        manifest = MailManifestBuilder(
            MailServerSettings(
                identity_system=IdentitySystem.AGENTPLANE,
                identity_issuer=ISS,
                identity_jwks_uri=JWKS_URI,
                identity_audience=(AUDIENCE,),
            )
        ).build()
        assert manifest.identity.binding == "token_claims"
        assert manifest.identity.audience == AUDIENCE
        assert manifest.capabilities["identity_system"] == "agentplane"

    def test_agentplane_without_an_explicit_audience_names_the_resource(self) -> None:
        manifest = MailManifestBuilder(
            MailServerSettings(
                identity_system=IdentitySystem.AGENTPLANE,
                identity_issuer=ISS,
                identity_jwks_uri=JWKS_URI,
            )
        ).build()
        assert manifest.identity.audience == "http://127.0.0.1:8000/mcp"


class TestNoSecondUserStore:
    """The domain app stores no credentials and defines no second user system."""

    IDENTITY_TABLES = (
        "users",
        "user_infos",
        "user_sessions",
        "user_access_tokens",
        "password_auths",
        "external_identities",
    )

    @classmethod
    def files(cls) -> list[Path]:
        return sorted(SOURCE_ROOT.rglob("*.py"))

    @classmethod
    def read(cls, path: Path) -> str:
        """Source text without a byte-order mark (some files carry one)."""
        return path.read_text(encoding="utf-8-sig")

    def test_no_source_defines_an_activerecord_model(self) -> None:
        pattern = re.compile(r"^class \w+\([^)]*(?:Async)?ActiveRecord[^)]*\)", re.MULTILINE)
        for path in self.files():
            assert not pattern.search(self.read(path)), path

    def test_no_source_names_an_identity_table(self) -> None:
        for path in self.files():
            text = self.read(path)
            for table in self.IDENTITY_TABLES:
                assert f'"{table}"' not in text, (path, table)
                assert f"'{table}'" not in text, (path, table)

    def test_no_source_contains_sql(self) -> None:
        pattern = re.compile(r"\b(?:SELECT|INSERT INTO|UPDATE|DELETE FROM|CREATE TABLE)\b")
        for path in self.files():
            assert not pattern.search(self.read(path)), path

    def test_rhosocial_user_is_imported_lazily_and_only_where_expected(self) -> None:
        importers: set[str] = set()
        for path in self.files():
            tree = ast.parse(self.read(path))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                elif isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                is_user = any(
                    name == "rhosocial.user" or name.startswith("rhosocial.user.") for name in names
                )
                if is_user:
                    importers.add(path.name)
                    assert node not in tree.body, (
                        f"{path} imports rhosocial.user at module level; "
                        "the identity systems are optional at runtime"
                    )
        assert importers == {"identity_connection.py", "local_auth.py"}
