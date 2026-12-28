# src/rhosocial/email_tracker/adapters/mcp/scopes.py

"""The permission vocabulary of the mailbox MCP surface.

Every scope follows the platform shape ``<app_id>.<resource>:<action>``, with
``mail`` as the stable application id.  The vocabulary and the tool map are
declared once and read everywhere: the static token verifier grants from the
vocabulary, the scope-enforcement middleware checks the tool map, and the
manifest publishes both.  Keeping them apart is how a service ends up
advertising one scope while enforcing another -- a mismatch that only shows up
when a real client gets an inexplicable 403.
"""

from __future__ import annotations

from rhosocial.agentplane.security import NO_SCOPE

#: The stable application id: the manifest's ``app_id`` and the prefix of
#: every permission this service can judge.  Changing it is changing the
#: application's identity, so it is a constant, not a setting.
APP_ID = "mail"

#: Read message summaries, bodies and attachment metadata.
MESSAGE_READ = f"{APP_ID}.messages:read"
#: Append, move, classify or draft a message.
MESSAGE_WRITE = f"{APP_ID}.messages:write"
#: Send a message to external recipients (real-world side effect).
MESSAGE_SEND = f"{APP_ID}.messages:send"

#: The closed vocabulary.  A token carrying anything else never satisfies a
#: check, because the tool set is fixed and every tool names its scope here.
SCOPES: tuple[str, ...] = (MESSAGE_READ, MESSAGE_SEND, MESSAGE_WRITE)

#: Tool to scope mapping.  Every registered tool must appear here; a tool
#: missing from this table is refused by the enforcement middleware rather
#: than served without a scope check.  ``whoami`` reports the caller's own
#: identity and reveals nothing else, so it needs no scope at all.
TOOL_SCOPES: dict[str, str] = {
    "whoami": NO_SCOPE,
    "list_accounts": MESSAGE_READ,
    "create_account": MESSAGE_WRITE,
    "list_servers": MESSAGE_READ,
    "add_server": MESSAGE_WRITE,
    "create_management_link": MESSAGE_WRITE,
    "search_messages": MESSAGE_READ,
    "list_messages": MESSAGE_READ,
    "get_message_summary": MESSAGE_READ,
    "get_message_body": MESSAGE_READ,
    "reclassify_message": MESSAGE_WRITE,
    "create_draft": MESSAGE_WRITE,
    "append_message": MESSAGE_WRITE,
    "delete_message": MESSAGE_WRITE,
    "send_message": MESSAGE_SEND,
}
