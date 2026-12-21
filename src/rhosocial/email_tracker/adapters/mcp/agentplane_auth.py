# src/rhosocial/email_tracker/adapters/mcp/agentplane_auth.py

"""Keycloak JWT verification for the agentplane identity system.

The verifier is ``rhosocial.mcpserver``'s ``JwtTokenVerifier``: the token's
signature is checked against the issuer's JWKS, and its ``iss``, ``aud`` and
``exp`` are checked locally.  The subject it yields is the Keycloak ``sub``
verbatim -- no prefix, no mapping table -- which is why the canonical subject
is a string in every mode.

Nothing here reads a header or a tool argument to decide who the caller is:
the settings are fixed at assembly, and the only per-request input is the
bearer token itself.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from mcp.server.auth.provider import AccessToken
from rhosocial.mcpserver import (
    ConfigurationError,
    JwksCache,
    JwtTokenVerifier,
    Principal,
    ScopeSet,
)

from rhosocial.email_tracker.adapters.mcp.scopes import SCOPES


class AgentplaneTokenSource:
    """A configured ``rhosocial.mcpserver`` JWT verifier.

    Composition rather than subclassing: the library is an editable sibling
    without a ``py.typed`` marker, so its class is ``Any`` to the type checker
    and inheriting from it would erase this class's own surface.  Delegation
    keeps every method typed here and the verifier replaceable in a test.

    :param issuer: the Keycloak realm issuer, compared exactly
    :param jwks_uri: where the realm publishes its signing keys
    :param resource: this service's RFC 8707 resource identifier
    :param audience: accepted ``aud`` values; empty means the resource
    :param scopes: the closed scope vocabulary carried scopes are filtered to
    :param jwks_cache: injectable for tests; built from *jwks_uri* otherwise
    """

    def __init__(
        self,
        *,
        issuer: str,
        jwks_uri: str,
        resource: str,
        audience: Sequence[str] = (),
        scopes: Sequence[str] = SCOPES,
        jwks_cache: Any | None = None,
    ) -> None:
        cache = jwks_cache if jwks_cache is not None else JwksCache(jwks_uri)
        self.verifier = JwtTokenVerifier(
            cache,
            issuer=issuer,
            resource=resource,
            audience=tuple(audience) or None,
            scope_set=ScopeSet(scopes),
        )

    @property
    def issuer(self) -> str:
        value: str = self.verifier.issuer
        return value

    @property
    def resource(self) -> str:
        value: str = self.verifier.resource
        return value

    @property
    def audience(self) -> tuple[str, ...]:
        value: tuple[str, ...] = self.verifier.audience
        return value

    def metadata(self) -> dict[str, Any]:
        """The OAuth half of the discovery document, from the verifier."""
        resolved: dict[str, Any] = self.verifier.metadata()
        return resolved

    async def verify(self, token: str) -> Principal | None:
        """The Keycloak principal behind *token*, or ``None``."""
        resolved: Principal | None = await self.verifier.verify(token)
        return resolved

    async def verify_token(self, token: str) -> AccessToken | None:
        """The SDK's view of :meth:`verify`; ``None`` means "answer 401"."""
        resolved: AccessToken | None = await self.verifier.verify_token(token)
        return resolved

    @classmethod
    def from_settings(cls, settings: Any) -> AgentplaneTokenSource:
        """Build the verifier from validated settings."""
        if not settings.identity_issuer or not settings.identity_jwks_uri:
            raise ConfigurationError(
                "the agentplane identity system requires EMAIL_TRACKER_IDENTITY_ISSUER "
                "and EMAIL_TRACKER_IDENTITY_JWKS_URI"
            )
        return cls(
            issuer=settings.identity_issuer,
            jwks_uri=settings.identity_jwks_uri,
            resource=settings.mcp_url,
            audience=settings.identity_audience,
        )
