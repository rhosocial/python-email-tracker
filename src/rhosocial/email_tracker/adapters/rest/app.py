# src/rhosocial/email_tracker/adapters/rest/app.py

"""Limited REST API (read/query/stats). No send, no connection management."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from rhosocial.agentplane.security.identity import reset_current_principal, set_current_principal

from rhosocial.email_tracker.adapters.mcp.schemas import MailboxQueryInput, SearchMessagesInput


def build_rest_app(*, service_factory: Any, verifier: Any, account_service: Any = None) -> FastAPI:
    """Build REST app. service_factory() returns an AsyncMailboxService."""
    app = FastAPI(title="Email Tracker REST", docs_url=None, redoc_url=None)

    async def actor(authorization: str | None = Header(default=None)) -> Any:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="missing_bearer_token")
        token = authorization.split(" ", 1)[1].strip()
        principal = await verifier.verify(token)
        if principal is None:
            raise HTTPException(status_code=401, detail="invalid_token")
        token_ctx = set_current_principal(principal)
        try:
            yield principal
        finally:
            reset_current_principal(token_ctx)

    @app.get("/api/whoami")
    async def whoami(_principal: Any = Depends(actor)) -> dict[str, Any]:
        svc = service_factory()
        result = await svc.whoami()
        return result.model_dump(mode="json")

    @app.get("/api/messages")
    async def list_messages(
        limit: int = Query(default=25, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        subject: str | None = None,
        sender: str | None = None,
        _principal: Any = Depends(actor),
    ) -> dict[str, Any]:
        svc = service_factory()
        result = await svc.list_messages(MailboxQueryInput(limit=limit, offset=offset, subject=subject, sender=sender))
        return result.model_dump(mode="json")

    @app.get("/api/search")
    async def search_messages(
        q: str | None = None,
        subject: str | None = None,
        sender: str | None = None,
        source: str = Query(default="local", pattern="^(local|remote|hybrid)$"),
        limit: int = Query(default=25, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        _principal: Any = Depends(actor),
    ) -> dict[str, Any]:
        svc = service_factory()
        result = await svc.search_messages(SearchMessagesInput(subject=subject or q, sender=sender, source=source, limit=limit, offset=offset))
        return result.model_dump(mode="json")

    @app.get("/api/stats")
    async def stats(_principal: Any = Depends(actor)) -> dict[str, Any]:
        svc = service_factory()
        who = await svc.whoami()
        return {"mailbox_size": who.mailbox_size, "actor": who.actor.model_dump(mode="json")}

    @app.get("/api/accounts")
    async def accounts(_principal: Any = Depends(actor)) -> dict[str, Any]:
        # Read-only summary; full owner mapping is provided by MCP/web management.
        svc = service_factory()
        result = await svc.list_accounts()
        return result.model_dump(mode="json")

    return app
