# src/rhosocial/email_tracker/adapters/web/mail_view.py

"""Owner-bound, time-limited delegation view for sensitive mail content."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

from rhosocial.email_tracker.adapters.web.oidc import OidcSession
from rhosocial.email_tracker.core.account.models import OwnerKey
from rhosocial.email_tracker.core.delegation.store import AsyncDelegationStore
from rhosocial.email_tracker.core.mailbox.store import AsyncMailboxStore


def _owner_key_from_state(state: dict[str, Any]) -> str | None:
    local = state.get("mail_local_session")
    if local is not None:
        subject = local.subject
        if subject:
            return str(OwnerKey.local(str(subject)))
    oidc = state.get("mail_oidc_session")
    if isinstance(oidc, OidcSession):
        return str(OwnerKey.agentplane(oidc.issuer, oidc.subject))
    return None


def build_mail_view_app(*, store: AsyncMailboxStore, delegations: AsyncDelegationStore) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None)

    @app.get("/mail/messages/{uid}")
    async def view_message(uid: str, request: Request) -> Any:
        owner_key = _owner_key_from_state(request.scope.get("state", {}))
        if owner_key is None:
            return HTMLResponse("Authentication required", status_code=401)
        ticket = request.query_params.get("ticket")
        if not ticket:
            return JSONResponse({"code": "missing_ticket", "message": "Delegation ticket required"}, status_code=400)
        delegation = await delegations.resolve(ticket, owner_key=owner_key)
        if delegation is None:
            return JSONResponse({"code": "delegation_invalid_or_expired", "message": "Link expired or not authorized"}, status_code=410)
        if delegation.resource_id != uid:
            return JSONResponse({"code": "delegation_mismatch", "message": "Ticket does not match resource"}, status_code=403)
        message = await store.get(uid)
        if message is None:
            return JSONResponse({"code": "not_found", "message": "Message not found"}, status_code=404)
        return JSONResponse({
            "uid": uid,
            "subject": message.subject,
            "message_id": message.message_id,
            "text": message.text_body,
            "html": message.html_body,
            "attachments": [
                {"filename": a.filename, "content_type": a.content_type, "size": a.size, "inline": a.inline, "content_id": a.content_id}
                for a in message.attachments
            ],
            "delegation_expires_at": delegation.expires_at.isoformat(),
        })

    return app
