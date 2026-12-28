# src/rhosocial/email_tracker/adapters/web/permissions.py
"""The permission declaration page: what this service can be asked to do.

One page, generated from the same tables the tools are registered under: the
scope vocabulary, each scope's declaration (what it allows, who should hold it,
the risk and the tools that enforce it), the machine-readable manifest labels and
the systems this deployment depends on.

The page is read-only: it answers a person (or an administrator) rather than a
model, and it never displays a secret, performs a database lookup, or calls the
console back. Other applications in the deployment are shown only when the
deployment publishes a registry; this application does not announce them itself.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..mcp.catalog import declarations
from ..mcp.scopes import APP_ID, SCOPES
from .i18n import DEFAULT_LOCALE, LOCALE_COOKIE, resolve_locale, translations

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

# The effective access rule, shown on the page and documented in AGENTS.md.
# No admin/operator scope exists in this service; the rule is therefore
# "any signed-in session", not a permission grant.
ACCESS_RULE = "any signed-in session"
ACCESS_RULE_DETAIL = (
    "No admin/operator scope exists in this service. /admin/permissions requires "
    "an authenticated browser session (local mode sign-in). In agentplane "
    "deployments this service does not issue a browser session, so the page is "
    "not reachable via browser sign-in; the machine-readable manifest remains "
    "available at /.well-known/agent-app.json."
)


def _environment(locale: str) -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
        extensions=["jinja2.ext.i18n"],
    )
    env.install_gettext_translations(translations(locale), newstyle=True)  # type: ignore[attr-defined]
    return env


def _render(locale: str, template: str, **context: Any) -> str:
    env = _environment(locale)
    gettext = translations(locale).gettext
    return env.get_template(template).render(
        locale=locale,
        direction="rtl" if locale == "ar" else "ltr",
        gettext=gettext,
        **context,
    )


def build_permissions_web_app(
    *,
    manifest: Any,
    login_url: str = "",
    identity_system: str = "local",
) -> FastAPI:
    """Assemble ``/admin/permissions``: the human-readable declaration.

    Args:
        manifest: The built :class:`AppManifestDocument` (machine-readable source).
        login_url: Where an anonymous browser is sent in local mode. Empty means
            no browser login is available (agentplane mode).
        identity_system: The selected identity mode name, shown on the page.
    """
    app = FastAPI(title="Email Tracker permissions", docs_url=None, redoc_url=None)

    async def _index(request: Request) -> Response:
        locale = resolve_locale(
            request.cookies.get(LOCALE_COOKIE), request.headers.get("accept-language")
        )
        state = request.scope.get("state", {})
        session = state.get("mail_local_session") or state.get("mail_oidc_session")
        if session is None:
            if login_url:
                target = str(request.url.path)
                if request.url.query:
                    target = f"{target}?{request.url.query}"
                separator = "&" if "?" in login_url else "?"
                return RedirectResponse(
                    f"{login_url}{separator}next={quote(target, safe='')}",
                    status_code=303,
                )
            body = _render(
                locale,
                "permissions_denied.html",
                page_title=translations(locale).gettext("Permissions"),
                access_rule=ACCESS_RULE,
                access_rule_detail=ACCESS_RULE_DETAIL,
                login_available=False,
            )
            return HTMLResponse(body, status_code=401)

        rows = []
        for declared in declarations():
            label = manifest.label_for_locale(declared.scope, locale)
            rows.append(
                {
                    "scope": declared.scope,
                    "label": label or declared.scope,
                    "allows": declared.allows,
                    "holder": declared.holder,
                    "risk": declared.risk,
                    "enforced": declared.enforced_on,
                    "surfaces": declared.surfaces,
                }
            )

        related = manifest.related_systems(login_url=login_url, identity_system=identity_system)
        body = _render(
            locale,
            "permissions.html",
            page_title=translations(locale).gettext("Permissions"),
            rows=rows,
            application={
                "id": APP_ID,
                "purpose": (
                    "Track, cache and retrieve email for LLM coding agents over "
                    "a bounded MCP surface."
                ),
                "base": manifest.entry_points.get("mcp", "").rsplit("/mcp", 1)[0],
                "scopes": len(SCOPES),
            },
            related=related,
            other_apps=None,
            access_rule=ACCESS_RULE,
            access_rule_detail=ACCESS_RULE_DETAIL,
            identity_system=identity_system,
        )
        return HTMLResponse(body)

    # The app is mounted behind a PathBranch that does not strip the prefix,
    # so register both the bare root (direct use/tests) and the full prefix.
    for path in ("/", "/admin/permissions", "/admin/permissions/"):
        app.add_api_route(
            path,
            _index,
            methods=["GET"],
            response_class=HTMLResponse,
            response_model=None,
        )

    return app


def render_permissions_page(
    *,
    manifest: Any,
    locale: str = DEFAULT_LOCALE,
    login_url: str = "",
    identity_system: str = "local",
) -> str:
    """Render the permissions page to HTML (no HTTP, no DB). Used by tests."""
    rows = []
    for declared in declarations():
        label = manifest.label_for_locale(declared.scope, locale)
        rows.append(
            {
                "scope": declared.scope,
                "label": label or declared.scope,
                "allows": declared.allows,
                "holder": declared.holder,
                "risk": declared.risk,
                "enforced": declared.enforced_on,
                "surfaces": declared.surfaces,
            }
        )
    related = manifest.related_systems(login_url=login_url, identity_system=identity_system)
    return _render(
        locale,
        "permissions.html",
        page_title=translations(locale).gettext("Permissions"),
        rows=rows,
        application={
            "id": APP_ID,
            "purpose": (
                "Track, cache and retrieve email for LLM coding agents over "
                "a bounded MCP surface."
            ),
            "base": manifest.entry_points.get("mcp", "").rsplit("/mcp", 1)[0],
            "scopes": len(SCOPES),
        },
        related=related,
        other_apps=None,
        access_rule=ACCESS_RULE,
        access_rule_detail=ACCESS_RULE_DETAIL,
        identity_system=identity_system,
    )


__all__ = [
    "ACCESS_RULE",
    "ACCESS_RULE_DETAIL",
    "build_permissions_web_app",
    "render_permissions_page",
]
