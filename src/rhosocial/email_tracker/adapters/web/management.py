# src/rhosocial/email_tracker/adapters/web/management.py

"""Browser management pages for mail accounts/servers.

Server-rendered pages (tracker-style): webui design system, plain HTML forms,
no JS required. Secrets are stored in DB and never returned to MCP.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from rhosocial.email_tracker.core.account.models import AuthMode, MailServer, OwnerKey, ProtocolRole
from rhosocial.email_tracker.core.account.service import AccountService
from rhosocial.email_tracker.providers.registry import ProviderRegistry


@dataclass(frozen=True, slots=True)
class WebIdentity:
    issuer: str
    subject: str


class MailManagementWeb:
    def __init__(self, *, account_service: AccountService, credential_store: Any = None, connectors: dict[str, Any] | None = None) -> None:
        self.account_service = account_service
        self.credential_store = credential_store
        self.connectors = connectors or {}

    def build_app(self) -> FastAPI:
        app = FastAPI(title="Email Tracker Mail Admin", docs_url=None, redoc_url=None)
        account_service = self.account_service
        credential_store = self.credential_store
        connectors = self.connectors

        async def owner(request: Request) -> OwnerKey | None:
            ident = request.scope.get("mail_identity")
            if not isinstance(ident, WebIdentity):
                return None
            return OwnerKey(issuer=ident.issuer, subject=ident.subject)

        def redirect_login(request: Request) -> RedirectResponse:
            next_target = str(request.url.path)
            if request.url.query:
                next_target = f"{next_target}?{request.url.query}"
            return RedirectResponse(f"/auth/login?next={quote(next_target, safe='')}", status_code=302)

        def render_page(*, title: str, body: str, owner_text: str = "", message: str = "", error: str = "") -> str:
            msg_html = f'<p class="badge badge--ok">{escape(message)}</p>' if message else ""
            err_html = f'<p class="badge badge--danger">{escape(error)}</p>' if error else ""
            return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(title)} · rhosocial email-tracker</title>
  <link rel="icon" href="data:,">
  <link rel="stylesheet" href="/static/webui/tokens.css">
  <link rel="stylesheet" href="/static/webui/base.css">
  <style>
    .form-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:12px; }}
    .field label {{ display:block; font-size:14px; margin-bottom:4px; color:var(--muted,#666); }}
    .field input,.field select {{ width:100%; }}
    .stack {{ display:grid; gap:16px; }}
    .toolbar {{ margin-top:14px; display:flex; gap:10px; align-items:center; }}
    pre.preset {{ background:var(--surface-2,#f7f7f7); border:1px solid var(--line,#e5e5e5); padding:12px; border-radius:8px; overflow:auto; margin:8px 0 0; }}
    code {{ word-break: break-all; }}
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar__inner">
      <a class="brand" href="/admin/mail" aria-label="rhosocial email-tracker">
        <span class="brand__mark" aria-hidden="true">r</span>
        <span class="brand__name">rhosocial <span>email-tracker</span></span>
      </a>
      <div class="topbar__tools"><div class="account"><span class="muted">{escape(owner_text)}</span></div></div>
    </div>
  </header>
  <main id="main" class="container">
    <div class="page-head">
      <div>
        <h1>{escape(title)}</h1>
        <p class="page-subtitle muted">选择服务商后使用预置连接参数；你只需填写邮箱地址和密码/授权码。凭据仅保存于数据库，不通过 MCP 暴露。</p>
      </div>
    </div>
    {msg_html}{err_html}
    <div class="stack">{body}</div>
  </main>
  <footer class="footer">
    <div class="footer__inner">
      <p><strong>rhosocial email-tracker</strong> <span class="muted">邮件连接配置</span></p>
      <p class="muted">连接凭据仅存储在服务端数据库 · MCP 不接触凭据</p>
    </div>
  </footer>
</body>
</html>"""

        async def render_index(request: Request, *, message: str = "", error: str = "", selected_provider: str = "qqmail") -> HTMLResponse:
            o = await owner(request)
            if o is None:
                return redirect_login(request)
            accounts = await account_service.list_accounts(o)
            servers = []
            for a in accounts:
                servers.extend(await account_service.list_servers(o, a.id))
            account_rows = "".join(
                f"<tr><td><strong>{escape(a.display_name or a.address)}</strong><br><span class='muted'>{escape(a.address)}</span></td>"
                f"<td>{escape(a.provider_id)}</td><td><code>{escape(str(a.id))}</code></td><td>{escape(a.status)}</td></tr>"
                for a in accounts
            ) or "<tr><td colspan='4' class='muted'>暂无账号</td></tr>"
            server_rows = "".join(
                f"<tr><td><code>{escape(s.role.value)}</code></td><td>{escape(s.display_name or s.host)}</td>"
                f"<td><code>{escape(s.host)}:{s.port}</code></td><td>{escape(s.username)}</td>"
                f"<td>{escape(s.tls_mode)}</td><td>{escape(s.status.value)}</td>"
                f"<td><code>{escape(str(s.id))}</code></td></tr>"
                for s in servers
            ) or "<tr><td colspan='7' class='muted'>暂无连接</td></tr>"
            provider_opts = "".join(
                f'<option value="{escape(p.id)}" {"selected" if p.id == selected_provider else ""}>{escape(p.name)} ({escape(p.region)})</option>'
                for p in ProviderRegistry.list()
            )
            presets = ProviderRegistry.presets(selected_provider)
            preset_lines = "\n".join(f"{p.role.upper()}  {p.host}:{p.port}  tls={p.tls_mode}  auth={p.auth_mode}" for p in presets) or "该服务商无预置，请联系管理员添加。"
            body = f"""
      <section class="card">
        <h2 class="card__title">已有账号</h2>
        <table class="table">
          <thead><tr><th>账号</th><th>服务商</th><th>ID</th><th>状态</th></tr></thead>
          <tbody>{account_rows}</tbody>
        </table>
      </section>

      <section class="card">
        <h2 class="card__title">已有连接</h2>
        <table class="table">
          <thead><tr><th>协议</th><th>名称</th><th>主机</th><th>用户名</th><th>TLS</th><th>状态</th><th>ID</th></tr></thead>
          <tbody>{server_rows}</tbody>
        </table>
      </section>

      <section class="card">
        <h2 class="card__title">添加邮箱</h2>
        <p class="muted">保存后会自动创建账号、写入凭据，并按预置连接逐个测试。</p>
        <form method="get" action="/admin/mail">
          <div class="form-grid">
            <div class="field">
              <label for="provider_id">服务商</label>
              <select id="provider_id" name="provider">{provider_opts}</select>
            </div>
          </div>
          <div class="toolbar"><button class="button button--quiet" type="submit">切换服务商</button></div>
        </form>
        <p class="muted" style="margin-top:12px">将使用的预置连接：</p>
        <pre class="preset">{escape(preset_lines)}</pre>
        <form method="post" action="/admin/mail/connect" style="margin-top:14px">
          <input type="hidden" name="provider_id" value="{escape(selected_provider)}">
          <div class="form-grid">
            <div class="field">
              <label for="display_name">显示名称（可选）</label>
              <input id="display_name" name="display_name" type="text" placeholder="如：QQ邮箱-个人">
            </div>
            <div class="field">
              <label for="address">邮箱地址</label>
              <input id="address" name="address" type="email" placeholder="name@example.com" required>
            </div>
            <div class="field">
              <label for="password">密码 / 授权码</label>
              <input id="password" name="password" type="password" autocomplete="off" required>
            </div>
          </div>
          <div class="toolbar"><button class="button" type="submit">保存并测试连接</button></div>
        </form>
      </section>"""
            return HTMLResponse(render_page(title="邮件账号管理", body=body, owner_text=str(o), message=message, error=error))

        @app.get("/admin/mail")
        async def index(request: Request, provider: str = "qqmail") -> Any:
            o = await owner(request)
            if o is None:
                return redirect_login(request)
            provider_id = provider if provider in {p.id for p in ProviderRegistry.list()} else "qqmail"
            return await render_index(request, selected_provider=provider_id)

        @app.post("/admin/mail/connect")
        async def connect_provider(
            request: Request,
            address: str = Form(),
            provider_id: str = Form(),
            password: str = Form(),
            display_name: str = Form(default=""),
        ) -> Any:
            o = await owner(request)
            if o is None:
                return redirect_login(request)
            if credential_store is None:
                return await render_index(request, error="Credential store not configured.", selected_provider=provider_id)
            presets = ProviderRegistry.presets(provider_id)
            if not presets:
                return await render_index(request, error="该服务商没有预置连接参数。", selected_provider=provider_id)
            account = await account_service.create_account(o, address=address, provider_id=provider_id, display_name=display_name)
            details: list[str] = []
            any_ok = False
            for preset in presets:
                role = ProtocolRole(preset.role)
                cred_id = await credential_store.save(owner_key=str(o), secret=password, label=f"{preset.role}:{address}@{preset.host}")
                server = MailServer(
                    account_id=account.id,
                    owner=o,
                    role=role,
                    host=preset.host,
                    port=preset.port,
                    username=address,
                    credential_ref=f"db:{cred_id}",
                    tls_mode=preset.tls_mode,
                    auth_mode=AuthMode(preset.auth_mode),
                    display_name=f"{provider_id.upper()} {preset.role.upper()}",
                )
                await account_service.add_server(o, server)
                connector = connectors.get(preset.role)
                if connector is None:
                    details.append(f"[{preset.role}] 已保存（无连接器，未测试） {preset.host}:{preset.port}")
                    continue
                try:
                    caps = await connector.probe(server, password)
                    any_ok = True
                    details.append(f"[{preset.role}] 连接成功 {preset.host}:{preset.port} 支持: {', '.join(caps.supported_actions) or preset.role}")
                except Exception as exc:
                    details.append(f"[{preset.role}] 已保存但连接失败 {preset.host}:{preset.port}：{exc}")
            message = ("账号已保存；连接测试结果：" if any_ok else "账号已保存，但连接测试未通过：") + " / ".join(details)
            return await render_index(request, message=message, selected_provider=provider_id)

        return app


def build_management_app(
    *,
    account_service: AccountService,
    login_url: str = "",
    delegations: Any = None,
    credential_store: Any = None,
    imap_connector: Any = None,
    smtp_connector: Any = None,
    pop3_connector: Any = None,
    **_: Any,
) -> FastAPI:
    """Build the browser management app (compat wrapper)."""
    connectors: dict[str, Any] = {}
    if imap_connector is not None:
        connectors["imap"] = imap_connector
    if smtp_connector is not None:
        connectors["smtp"] = smtp_connector
    if pop3_connector is not None:
        connectors["pop3"] = pop3_connector
    return MailManagementWeb(account_service=account_service, credential_store=credential_store, connectors=connectors).build_app()
