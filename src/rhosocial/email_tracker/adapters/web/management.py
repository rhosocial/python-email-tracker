# src/rhosocial/email_tracker/adapters/web/management.py

"""Browser management page for mail accounts/servers (session-protected).

This is the human configuration channel. Secrets are entered here and stored
in the deployment DB; MCP only ever sees credential references.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from rhosocial.email_tracker.adapters.web.oidc import OidcSession
from rhosocial.email_tracker.core.account.models import AuthMode, MailAccount, MailServer, OwnerKey, ProtocolRole
from rhosocial.email_tracker.core.account.service import AsyncAccountService
from rhosocial.email_tracker.providers.registry import ProviderRegistry


@dataclass(frozen=True, slots=True)
class ProbeOutcome:
    ok: bool
    message: str
    supported: tuple[str, ...] = ()


def _owner_key_from_state(state: dict[str, Any]) -> OwnerKey | None:
    local = state.get("mail_local_session")
    if local is not None:
        subject = local.subject
        if subject:
            return OwnerKey.local(str(subject))
    oidc = state.get("mail_oidc_session")
    if isinstance(oidc, OidcSession):
        return OwnerKey.agentplane(oidc.issuer, oidc.subject)
    return None


def build_management_app(
    *,
    account_service: AsyncAccountService,
    login_url: str = "",
    delegations: Any = None,
    credential_store: Any = None,
    imap_connector: Any = None,
    smtp_connector: Any = None,
) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None)

    async def owner(request: Request) -> OwnerKey | None:
        return _owner_key_from_state(request.scope.get("state", {}))

    async def probe_server(server: MailServer) -> ProbeOutcome:
        connector = imap_connector if server.role is ProtocolRole.IMAP else smtp_connector
        if connector is None:
            return ProbeOutcome(ok=False, message="No connector configured for this role")
        snap = await connector.probe(server)
        if snap.error:
            return ProbeOutcome(ok=False, message=snap.error, supported=snap.supported)
        return ProbeOutcome(ok=True, message="Connection established", supported=snap.supported)

    @app.get("/admin/mail")
    async def index(request: Request, ticket: str | None = None) -> Any:
        o = await owner(request)
        if o is None:
            if login_url:
                next_url = str(request.url)
                # keep path+query only
                next_path = request.url.path
                if request.url.query:
                    next_path = next_path + "?" + request.url.query
                sep = "&" if "?" in login_url else "?"
                return RedirectResponse(f"{login_url}{sep}next={next_path}", status_code=303)
            return HTMLResponse("Authentication required", status_code=401)
        if ticket and delegations is not None:
            d = await delegations.resolve(ticket, owner_key=str(o))
            if d is None or d.resource_type != "management":
                return HTMLResponse("Delegation link invalid or expired", status_code=410)
        accounts = await account_service.list_accounts(o)
        servers = await account_service.list_servers(o)
        providers = ProviderRegistry.list()
        account_rows = "".join(
            f"<li><b>{a.display_name or a.address}</b> &lt;{a.address}&gt; ({a.provider_id}) <code>{a.id}</code></li>"
            for a in accounts
        ) or "<li>(none)</li>"
        server_rows = "".join(
            f"<li>[{s.role.value}] {s.display_name or s.host} {s.host}:{s.port} user={s.username} status={s.status.value} <code>{s.id}</code> account=<code>{s.account_id}</code></li>"
            for s in servers
        ) or "<li>(none)</li>"
        provider_opts = "".join(f'<option value="{p.id}">{p.name} ({p.region})</option>' for p in providers)
        account_opts = "".join(f'<option value="{a.id}">{a.display_name or a.address} ({a.address})</option>' for a in accounts)
        html = f"""<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>Mail Management</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:960px;margin:24px auto;padding:0 16px;line-height:1.4}}
.card{{border:1px solid #ddd;border-radius:10px;padding:16px;margin:16px 0}}
label{{display:block;margin:8px 0 4px;font-size:14px}}
input,select,button{{padding:8px;font-size:14px}} input,select{{width:100%;max-width:420px}}
.row{{display:flex;gap:12px;flex-wrap:wrap}} .row>div{{flex:1;min-width:220px}}
button{{cursor:pointer}} .muted{{color:#666;font-size:13px}} code{{font-size:12px}}
#result{{white-space:pre-wrap;padding:10px;border-radius:8px;margin-top:10px;display:none}}
.ok{{background:#eefaf0;border:1px solid #9ad0a8}} .err{{background:#fff3f3;border:1px solid #e3a5a5}}
</style></head><body>
<h1>邮件账号 / 连接配置</h1>
<p class='muted'>Owner: {o}</p>
<div class='card'><h2>已有账号</h2><ul>{account_rows}</ul></div>
<div class='card'><h2>已有连接</h2><ul>{server_rows}</ul></div>
<div class='card'><h2>添加账号</h2>
<form id='accountForm'>
  <div class='row'><div><label>邮箱地址</label><input name='address' placeholder='name@example.com' required></div>
  <div><label>服务商</label><select name='provider_id'>{provider_opts}</select></div></div>
  <label>显示名（可选）</label><input name='display_name' placeholder='如：QQ邮箱-个人'>
  <p><button type='submit'>保存账号</button></p>
</form><div id='accountResult' class='muted'></div></div>
<div class='card'><h2>添加连接配置（保存后自动测试连接）</h2>
<p class='muted'>密码/授权码会保存到数据库（仅供本服务连接邮件服务器使用），不会通过 MCP 暴露。</p>
<form id='serverForm'>
  <label>账号</label><select name='account_id' required>{account_opts}</select>
  <div class='row'><div><label>协议</label><select name='role'><option value='imap'>IMAP</option><option value='smtp'>SMTP</option><option value='pop3'>POP3</option></select></div>
  <div><label>连接名称</label><input name='name' placeholder='如：QQMail IMAP-主'></div></div>
  <div class='row'><div><label>主机</label><input name='host' placeholder='imap.qq.com' required></div>
  <div><label>端口</label><input name='port' type='number' placeholder='993' required></div></div>
  <div class='row'><div><label>用户名</label><input name='username' placeholder='i@vistart.me' required></div>
  <div><label>密码/授权码</label><input name='password' type='password' required></div></div>
  <div class='row'><div><label>TLS</label><select name='tls_mode'><option value='ssl'>SSL</option><option value='starttls'>STARTTLS</option><option value='plain'>PLAIN</option></select></div>
  <div><label>认证方式</label><select name='auth_mode'><option value='app_password'>app_password</option><option value='password'>password</option><option value='oauth2'>oauth2</option></select></div></div>
  <p><button type='submit'>保存并测试连接</button></p>
</form>
<div id='result'></div></div>
<script>
async function postForm(formId, url, resultId) {{
  const form = document.getElementById(formId);
  const out = document.getElementById(resultId);
  form.addEventListener('submit', async (e) => {{
    e.preventDefault();
    out.style.display='block'; out.className=''; out.textContent='处理中...';
    const fd = new FormData(form);
    const resp = await fetch(url, {{method:'POST', body: fd}});
    const data = await resp.json();
    out.className = data.ok ? 'ok' : 'err';
    out.textContent = data.message + (data.supported && data.supported.length ? '\\n支持能力: ' + data.supported.join(', ') : '') + (data.server_id ? '\\nserver_id: ' + data.server_id : '') + (data.account_id ? '\\naccount_id: ' + data.account_id : '');
    if (data.ok && data.reload) setTimeout(() => location.reload(), 800);
  }});
}}
postForm('accountForm', '/admin/mail/accounts', 'accountResult');
postForm('serverForm', '/admin/mail/servers', 'result');
</script>
</body></html>"""
        return HTMLResponse(html)

    @app.post("/admin/mail/accounts")
    async def add_account(request: Request, address: str = Form(), provider_id: str = Form(), display_name: str = Form(default="")) -> Any:
        o = await owner(request)
        if o is None:
            return JSONResponse({"ok": False, "message": "Authentication required"}, status_code=401)
        saved = await account_service.create_account(o, address=address, provider_id=provider_id, display_name=display_name)
        return JSONResponse({"ok": True, "message": "账号已保存", "account_id": str(saved.id), "reload": True})

    @app.post("/admin/mail/servers")
    async def add_server(
        request: Request,
        account_id: str = Form(),
        role: str = Form(),
        host: str = Form(),
        port: int = Form(),
        username: str = Form(),
        password: str = Form(),
        name: str = Form(default=""),
        tls_mode: str = Form(default="ssl"),
        auth_mode: str = Form(default="app_password"),
    ) -> Any:
        o = await owner(request)
        if o is None:
            return JSONResponse({"ok": False, "message": "Authentication required"}, status_code=401)
        if credential_store is None:
            return JSONResponse({"ok": False, "message": "Credential store not configured"}, status_code=500)
        try:
            account_uuid = UUID(account_id)
        except ValueError:
            return JSONResponse({"ok": False, "message": "account_id 无效"}, status_code=400)
        cred_id = await credential_store.save(owner_key=str(o), secret=password, label=f"{role}:{username}@{host}")
        server = MailServer(
            id=uuid4(),
            account_id=account_uuid,
            owner=o,
            role=ProtocolRole(role),
            host=host,
            port=int(port),
            username=username,
            credential_ref=f"db:{cred_id}",
            tls_mode=tls_mode,
            auth_mode=AuthMode(auth_mode),
            display_name=name,
        )
        saved = await account_service.add_server(o, server)
        probe = await probe_server(saved)
        return JSONResponse({
            "ok": probe.ok,
            "message": ("连接配置已保存。 " + probe.message) if probe.ok else ("连接配置已保存，但连接测试失败： " + probe.message),
            "supported": list(probe.supported),
            "server_id": str(saved.id),
            "reload": True,
        })

    @app.post("/admin/mail/servers/detach")
    async def detach(request: Request, server_id: str = Form()) -> Any:
        o = await owner(request)
        if o is None:
            return HTMLResponse("Authentication required", status_code=401)
        await account_service.detach_server(o, server_id)
        return RedirectResponse("/admin/mail", status_code=303)

    @app.post("/admin/mail/servers/purge")
    async def purge(request: Request, server_id: str = Form()) -> Any:
        o = await owner(request)
        if o is None:
            return HTMLResponse("Authentication required", status_code=401)
        await account_service.purge_server(o, server_id)
        return RedirectResponse("/admin/mail", status_code=303)

    return app