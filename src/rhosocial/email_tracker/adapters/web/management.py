# src/rhosocial/email_tracker/adapters/web/management.py

"""Browser management pages for mail accounts/servers.

Server-rendered, self-contained styling (no external webui dependency).
Secrets are stored in DB and never returned to MCP.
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
            return OwnerKey.agentplane(ident.issuer, ident.subject)

        def current_user_label(request: Request) -> str:
            session = request.scope.get("state", {}).get("mail_oidc_session")
            if session is None:
                return ""
            name = str(getattr(session, "name", "") or "").strip()
            email = str(getattr(session, "email", "") or "").strip()
            return name or email or str(getattr(session, "subject", "") or "")

        def redirect_login(request: Request) -> RedirectResponse:
            next_target = str(request.url.path)
            if request.url.query:
                next_target = f"{next_target}?{request.url.query}"
            return RedirectResponse(f"/auth/login?next={quote(next_target, safe='')}", status_code=302)

        def render_page(*, title: str, body: str, owner_text: str = "", message: str = "", error: str = "", details: tuple[str, ...] = ()) -> str:
            msg_html = f'<div class="notice notice--ok">{escape(message)}</div>' if message else ""
            err_html = f'<div class="notice notice--err">{escape(error)}</div>' if error else ""
            detail_html = ""
            if details:
                items = "".join(f"<li>{escape(d)}</li>" for d in details)
                detail_html = f'<ul class="details">{"".join([items])}</ul>'
            return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(title)} · rhosocial email-tracker</title>
  <style>
    :root {{
      --bg:#f6f7f9; --surface:#ffffff; --line:#d9dde3; --text:#1f2937; --muted:#6b7280;
      --brand:#1f6feb; --brand-ink:#ffffff; --ok-bg:#ecfdf3; --ok-line:#a7d7b8; --ok-text:#166534;
      --err-bg:#fef2f2; --err-line:#f2b8b5; --err-text:#991b1b; --radius:10px;
      --mono: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace;
      --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, "Noto Sans", "PingFang SC", "Microsoft YaHei", sans-serif;
    }}
    * {{ box-sizing: border-box; }}
    body {{ margin:0; font-family:var(--sans); color:var(--text); background:var(--bg); line-height:1.45; }}
    a {{ color:var(--brand); text-decoration:none; }}
    code {{ font-family:var(--mono); font-size:0.92em; }}
    .topbar {{ background:#fff; border-bottom:1px solid var(--line); }}
    .topbar__inner {{ max-width:1100px; margin:0 auto; padding:14px 20px; display:flex; align-items:center; justify-content:space-between; gap:16px; }}
    .brand {{ display:flex; align-items:center; gap:10px; color:var(--text); font-weight:700; }}
    .brand__mark {{ width:32px; height:32px; border-radius:8px; background:#111827; color:#fff; display:inline-flex; align-items:center; justify-content:center; font-size:18px; }}
    .brand__name span {{ color:var(--muted); font-weight:600; }}
    .muted {{ color:var(--muted); }}
    .container {{ max-width:1100px; margin:0 auto; padding:24px 20px 40px; }}
    .page-head {{ margin-bottom:18px; }}
    .page-head h1 {{ margin:0 0 6px; font-size:28px; }}
    .page-subtitle {{ margin:0; }}
    .stack {{ display:grid; gap:16px; }}
    .card {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--radius); padding:18px; }}
    .card__title {{ margin:0 0 12px; font-size:18px; }}
    .table-wrap {{ overflow:auto; }}
    table {{ width:100%; border-collapse:collapse; }}
    th, td {{ text-align:left; padding:10px 8px; border-bottom:1px solid #eceff3; vertical-align:top; font-size:14px; }}
    th {{ color:var(--muted); font-weight:600; font-size:13px; }}
    .form-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(240px,1fr)); gap:14px; }}
    .field label {{ display:block; margin-bottom:6px; font-size:14px; color:var(--muted); }}
    .field input, .field select {{
      width:100%; padding:10px 12px; border:1px solid #cfd6df; border-radius:8px; font-size:14px; background:#fff; color:var(--text);
    }}
    .field input:focus, .field select:focus {{ outline:2px solid #dbeafe; border-color:#93c5fd; }}
    .toolbar {{ margin-top:16px; display:flex; gap:10px; align-items:center; flex-wrap:wrap; }}
    .button {{
      appearance:none; border:1px solid var(--brand); background:var(--brand); color:var(--brand-ink);
      padding:10px 16px; border-radius:8px; font-size:14px; font-weight:600; cursor:pointer;
    }}
    .button:hover {{ filter:brightness(0.96); }}
    .button--quiet {{ background:#fff; color:var(--text); border-color:#cfd6df; }}
    .notice {{ padding:12px 14px; border-radius:8px; margin-bottom:16px; border:1px solid; }}
    .notice--ok {{ background:var(--ok-bg); border-color:var(--ok-line); color:var(--ok-text); }}
    .notice--err {{ background:var(--err-bg); border-color:var(--err-line); color:var(--err-text); }}
    .details {{ margin:8px 0 0; padding-left:20px; }}
    pre.preset {{ margin:10px 0 0; padding:12px; background:#f8fafc; border:1px solid #e5e7eb; border-radius:8px; overflow:auto; font-family:var(--mono); font-size:13px; }}
    .footer {{ border-top:1px solid var(--line); background:#fff; }}
    .footer__inner {{ max-width:1100px; margin:0 auto; padding:16px 20px; display:flex; justify-content:space-between; gap:16px; flex-wrap:wrap; font-size:14px; }}
    .account__menu {{ position:relative; }}
    .account__summary {{ list-style:none; cursor:pointer; padding:8px 12px; border:1px solid #d1d5db; border-radius:8px; background:#fff; font-size:14px; font-weight:600; }}
    .account__summary::-webkit-details-marker {{ display:none; }}
    .account__dropdown {{ position:absolute; right:0; top:calc(100% + 8px); min-width:220px; background:#fff; border:1px solid var(--line); border-radius:10px; box-shadow:0 8px 24px rgba(0,0,0,.08); padding:12px; z-index:20; }}
    .account__meta {{ font-size:13px; margin-bottom:10px; word-break:break-word; }}
    .account__logout {{ width:100%; padding:9px 12px; border:1px solid #d1d5db; border-radius:8px; background:#fff; cursor:pointer; font-size:14px; }}
    .account__logout:hover {{ background:#f9fafb; }}
    @media (max-width: 700px) {{ .topbar__inner {{ flex-direction:column; align-items:flex-start; }} .account__dropdown {{ right:auto; left:0; }} }}
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar__inner">
      <a class="brand" href="/admin/mail" aria-label="rhosocial email-tracker">
        <span class="brand__mark" aria-hidden="true">r</span>
        <span class="brand__name">rhosocial <span>email-tracker</span></span>
      </a>
      <div class="account">
        <details class="account__menu">
          <summary class="account__summary">{escape(owner_text)} ?</summary>
          <div class="account__dropdown">
            <div class="account__meta muted">?????{escape(owner_text)}</div>
            <form method="post" action="/auth/logout">
              <button class="account__logout" type="submit">????</button>
            </form>
          </div>
        </details>
      </div>
    </div>
  </header>
  <main class="container">
    <div class="page-head">
      <h1>{escape(title)}</h1>
      <p class="page-subtitle muted">选择服务商后使用预置连接参数；你只需填写邮箱地址和密码/授权码。凭据仅保存在服务端数据库，不会通过 MCP 暴露。</p>
    </div>
    {msg_html}{err_html}{detail_html}
    <div class="stack">
      {body}
    </div>
  </main>
  <footer class="footer">
    <div class="footer__inner">
      <div><strong>rhosocial email-tracker</strong> <span class="muted">邮件连接配置</span></div>
      <div class="muted">服务端保存凭据 · MCP 不接触凭据</div>
    </div>
  </footer>
</body>
</html>"""

        async def render_index(request: Request, *, message: str = "", error: str = "", details: tuple[str, ...] = (), selected_provider: str = "qqmail") -> HTMLResponse:
            o = await owner(request)
            if o is None:
                return redirect_login(request)
            accounts = await account_service.list_accounts(o)
            servers: list[Any] = []
            for a in accounts:
                servers.extend(await account_service.list_servers(o, a.id))
            account_rows = "".join(
                f"<tr><td><strong>{escape(a.display_name or a.address)}</strong><div class='muted'>{escape(a.address)}</div></td>"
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
            preset_lines = "\n".join(
                f"{p.role.upper():<5} {p.host}:{p.port}  TLS={p.tls_mode}  AUTH={p.auth_mode}" for p in presets
            ) or "该服务商无预置，请联系管理员添加。"
            body = f"""
      <section class="card">
        <h2 class="card__title">已有账号</h2>
        <div class="table-wrap">
          <table>
            <thead><tr><th>账号</th><th>服务商</th><th>ID</th><th>状态</th></tr></thead>
            <tbody>{account_rows}</tbody>
          </table>
        </div>
      </section>

      <section class="card">
        <h2 class="card__title">已有连接</h2>
        <div class="table-wrap">
          <table>
            <thead><tr><th>协议</th><th>名称</th><th>主机</th><th>用户名</th><th>TLS</th><th>状态</th><th>ID</th></tr></thead>
            <tbody>{server_rows}</tbody>
          </table>
        </div>
      </section>

      <section class="card">
        <h2 class="card__title">添加邮箱</h2>
        <p class="muted" style="margin:0 0 14px">保存后会自动创建账号、写入凭据，并按预置连接逐个测试。</p>

        <form method="get" action="/admin/mail" style="margin-bottom:14px">
          <div class="form-grid">
            <div class="field">
              <label for="provider">服务商</label>
              <select id="provider" name="provider">{provider_opts}</select>
            </div>
          </div>
          <div class="toolbar">
            <button class="button button--quiet" type="submit">切换服务商</button>
          </div>
        </form>

        <div class="field">
          <label>将使用的预置连接</label>
          <pre class="preset">{escape(preset_lines)}</pre>
        </div>

        <form method="post" action="/admin/mail/connect" style="margin-top:16px">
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
          <div class="toolbar">
            <button class="button" type="submit">保存并测试连接</button>
          </div>
        </form>
      </section>"""
            return HTMLResponse(render_page(title="邮件账号管理", body=body, owner_text=str(o), message=message, error=error, details=details))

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
            message = "账号已保存，连接测试结果如下。" if any_ok else "账号已保存，但连接测试未通过。"
            return await render_index(request, message=message, details=tuple(details), selected_provider=provider_id)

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
