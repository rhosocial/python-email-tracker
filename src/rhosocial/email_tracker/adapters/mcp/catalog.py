# src/rhosocial/email_tracker/adapters/mcp/catalog.py
"""The human-readable half of the permission declaration.

Each scope the service defines is declared once here: what holding it lets a
caller do, who should normally hold it, how much damage a mistake can do, and
which tools enforce it. The enforcement list is derived from the same
``TOOL_SCOPES`` table the tools are registered under, so a new tool cannot
appear without a declaration and a declaration cannot name a nonexistent
scope.

The machine-readable declaration is ``AppManifest.permissions``; this module
adds the sentences that do not fit in a label. The declaration page renders
both, and the guard tests assert they cover the vocabulary exactly.
"""

from __future__ import annotations

from dataclasses import dataclass

from .scopes import SCOPES, TOOL_SCOPES

#: Scopes that are not permissions a person or a role grants. None today; kept
#: so the guard shape matches the family pattern.
INTERNAL_SCOPES: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ScopeDeclaration:
    """One declared permission: the sentence behind the scope name."""

    scope: str
    allows: str
    holder: str
    risk: str
    #: Web surfaces that enforce this scope outside the MCP tools (a page
    #: action has no tool mapping, but the scope is still checked there).
    surfaces: tuple[str, ...] = ()

    @property
    def enforced_on(self) -> tuple[str, ...]:
        """The tools this scope gates, in declaration order."""
        return tuple(tool for tool, scope in TOOL_SCOPES.items() if scope == self.scope)


#: Every declared permission, in the vocabulary's order.
_DECLARATIONS: dict[str, ScopeDeclaration] = {
    "mail.messages:read": ScopeDeclaration(
        scope="mail.messages:read",
        allows=(
            "List accounts and message summaries, search messages, read one message's "
            "header summary, and read one message's structured body or delegation view "
            "reference and attachment metadata."
        ),
        holder="user",
        risk="low",
    ),
    "mail.messages:write": ScopeDeclaration(
        scope="mail.messages:write",
        allows=(
            "Append a raw RFC 5322 message, create a draft, reclassify or move a message, "
            "or delete one message by UID."
        ),
        holder="operator",
        risk="medium",
    ),
    "mail.messages:send": ScopeDeclaration(
        scope="mail.messages:send",
        allows=(
            "Send an outbox draft to external recipients through a configured SMTP server. "
            "This is a real-world side effect and is audited."
        ),
        holder="operator",
        risk="high",
    ),
}


def declared_scopes() -> tuple[str, ...]:
    """The scopes a person may hold, in the vocabulary's order."""
    return tuple(scope for scope in SCOPES if scope not in INTERNAL_SCOPES)


def declarations() -> tuple[ScopeDeclaration, ...]:
    """Every declaration, in the vocabulary's order.

    A scope with no declaration is a programming error: the guard test fails
    rather than rendering a page that silently omits a permission.
    """
    return tuple(_DECLARATIONS[scope] for scope in declared_scopes())


def declaration(scope: str) -> ScopeDeclaration | None:
    """One scope's declaration, or ``None`` for an internal or unknown scope."""
    return _DECLARATIONS.get(scope)


__all__ = [
    "INTERNAL_SCOPES",
    "ScopeDeclaration",
    "declaration",
    "declarations",
    "declared_scopes",
]
