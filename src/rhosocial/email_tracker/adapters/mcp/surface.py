# src/rhosocial/email_tracker/adapters/mcp/surface.py

"""The ASGI access surface around the MCP application.

Three unauthenticated routes have to exist outside the MCP protocol itself:

- ``/.well-known/agent-app.json``: the manifest the management plane reads
  (see :mod:`rhosocial.email_tracker.adapters.mcp.manifest`);
- ``/livez``: liveness, **zero I/O** -- it answers whether the process and its
  event loop are alive, and a failure means "restart", never "drain";
- ``/readyz``: readiness, **one store round trip** -- a failure means "take
  this instance out of rotation", never "restart".

Keeping the two probes different is the point: a process that is alive but
cannot reach its mailbox must not be restarted, and one that is dead must not
be kept in rotation.  Everything else is delegated to the wrapped application
untouched: in ``local`` identity mode that application is the composed
sign-in/asset/identity-scope/session-gate stack in front of the MCP endpoint
(see :mod:`rhosocial.email_tracker.adapters.mcp.local_identity`), and in
``agentplane`` mode it is the MCP endpoint alone.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from rhosocial.email_tracker.adapters.mcp.manifest import AppManifestDocument
from rhosocial.email_tracker.core.mailbox.store import AsyncMailboxStore

log = logging.getLogger(__name__)

#: The two callables every ASGI application receives.  Typed structurally so
#: this module carries no framework dependency of its own.
Receive = Callable[[], Awaitable[Mapping[str, Any]]]
Send = Callable[[Mapping[str, Any]], Awaitable[None]]


class MailSurface:
    """Serve the manifest and the two probes, delegate the rest."""

    MANIFEST_PATH = "/.well-known/agent-app.json"
    LIVE_PATH = "/livez"
    READY_PATH = "/readyz"

    def __init__(
        self,
        app: Any,
        manifest: AppManifestDocument,
        store: AsyncMailboxStore,
    ) -> None:
        self.app = app
        self.manifest = manifest
        self.store = store

    async def __call__(self, scope: Mapping[str, Any], receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        method = scope.get("method")
        path = scope.get("path", "")
        if method == "GET" and path == self.MANIFEST_PATH:
            await self.send_json(
                send,
                200,
                self.manifest.model_dump(mode="json"),
                cache_control="max-age=60",
            )
            return
        if method == "GET" and path == self.LIVE_PATH:
            await self.send_json(send, 200, {"status": "ok"}, cache_control="no-store")
            return
        if method == "GET" and path == self.READY_PATH:
            await self.send_readiness(send)
            return
        await self.app(scope, receive, send)

    async def send_readiness(self, send: Send) -> None:
        """Probe the store once and report whether this instance can serve."""
        try:
            size = await self.store.count()
        except Exception as error:  # noqa: BLE001 - a probe must answer, not raise
            log.warning("readiness probe failed: %s", error)
            await self.send_json(send, 503, {"status": "unavailable"}, cache_control="no-store")
            return
        await self.send_json(
            send,
            200,
            {"status": "ok", "messages": size},
            cache_control="no-store",
        )

    async def send_json(
        self,
        send: Send,
        status: int,
        payload: Mapping[str, Any],
        cache_control: str = "no-store",
    ) -> None:
        """Emit one complete JSON response."""
        raw = json.dumps(payload).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(raw)).encode()),
                    (b"cache-control", cache_control.encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": raw})
