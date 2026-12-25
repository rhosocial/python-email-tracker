# rhosocial-email-tracker

Email tracking, caching and retrieval service for LLM coding agents — inspired by
[`python-github-actions-tracker`](https://github.com/rhosocial/python-github-actions-tracker)
(token-efficient retrieval, async task flows via MCP), extended to the email domain:
multiple providers, multiple accounts, incremental synchronization, a searchable
local cache, and first-class draft/send capabilities.

## Positioning

- **MCP** is the primary interface, designed for coding agents: bounded output,
  headers-first pagination, delta queries — not raw mail dumps.
- **REST** covers operations (accounts, sync, maintenance) plus the privacy channel:
  message bodies and attachments flagged as sensitive are served only over REST.
- **CLI** is an ops convenience shell, deliberately not a primary mail-access path.

## Architecture in one line

```
MCP / REST / CLI adapters → controllers → providers (protocol-family contracts ×
provider modules with capability toggles) → PostgreSQL cache (bodies, statuses,
history, outbox, search index)
```

Single repository. Protocol families (IMAP / POP3 / SMTP) are the contracts; each
provider (`gmail`, `qqmail`, `netease163`, `tencent_exmail`, `aliyun_exmail`,
`netease_qiye`, …) is an independent module that selectively implements them, so
callers interact by protocol and know exactly what a given provider supports.

Status: planning. See `AGENTS.md` for working rules and the design documents.

## MCP surface

The mailbox MCP server runs over Streamable HTTP in one of two identity modes:

```bash
# local (default): the standalone identity system, on the app's own database
RHOSOCIAL_MAIL_DB_HOST=db.example.com \
RHOSOCIAL_MAIL_DB_NAME=mail \
RHOSOCIAL_MAIL_DB_USER=mail \
RHOSOCIAL_MAIL_DB_PASSWORD=<db-password> \
RHOSOCIAL_MAIL_IDENTITY_SESSION_SECRET=<cookie-signing-secret> \
RHOSOCIAL_MAIL_IDENTITY_SYSTEM=local \
rhosocial-email-tracker-mcp

# agentplane: Keycloak JWTs, verified locally against the issuer's JWKS
RHOSOCIAL_MAIL_IDENTITY_SYSTEM=agentplane \
RHOSOCIAL_MAIL_IDENTITY_OAUTH_ISSUER=https://id.example.com/realms/rhosocial \
rhosocial-email-tracker-mcp
```

Tools: `whoami`, `list_messages`, `get_message_summary`, `get_message_body`,
`append_message`, `delete_message`. Inputs and outputs are typed Pydantic
models; identity always comes from the credential, never from a tool argument.

Configuration is read from `RHOSOCIAL_MAIL_*` variables: `IDENTITY_SYSTEM`,
`PUBLIC_URL`, `BIND_HOST`, `BIND_PORT`, `ALLOWED_HOSTS`, `ALLOWED_ORIGINS`,
`LOG_LEVEL`, the deployment database block

- `DB_HOST` (required), `DB_NAME` (required), `DB_USER` (required),
  `DB_PORT` (default `5432`), `DB_PASSWORD` (optional), `DB_SCHEMA`
  (default `mail`), `DB_POOL_MIN` / `DB_POOL_MAX` (default `1` / `8`);

and for the selected identity system either

- `local`: `IDENTITY_SESSION_SECRET` (required),
  `IDENTITY_SESSION_COOKIE` (default `RHOSOCIAL_SESSION`),
  `IDENTITY_SESSION_SECURE` (default: derived from the public URL's scheme),
  `IDENTITY_SESSION_TTL_SECONDS` (default `28800`),
  `IDENTITY_CSRF_COOKIE` (default `RHOSOCIAL_CSRF`) and
  `IDENTITY_LOCALE_COOKIE` (default `RHOSOCIAL_LOCALE`);
- `agentplane`: `IDENTITY_OAUTH_ISSUER` with `IDENTITY_OAUTH_AUDIENCE`
  (default `mail`), `IDENTITY_OAUTH_JWKS_URI` (default the issuer's
  `protocol/openid-connect/certs`) and `IDENTITY_RESOURCE` (default
  `<PUBLIC_URL>/mcp`).

The pre-brand `EMAIL_TRACKER_*` names are accepted as aliases for one release;
the branded name wins when both are set, and a read alias is logged.

The same ASGI surface serves `/.well-known/agent-app.json` (the application
manifest), `/.well-known/oauth-protected-resource` (the PRM document in
`agentplane` mode, a 404 in `local` mode), `/livez` (zero I/O) and `/readyz`
(one store round trip).  In `local` mode it also serves the library's sign-in
form at `/auth/login` (and `POST /auth/logout`) with the shared design system's
stylesheets at `/static/webui`.

### Standalone (`local`) identity

`local` is the identity library's standalone system, not a static operator
secret:

- accounts live in this deployment's identity tables (`users`, `user_infos`,
  `password_auths`, `local_tokens`); a profile's `username` is the sign-in name
  and its `status` (`active` / `disabled`) is the switch every check re-reads;
- a browser signs in with a username and a password; the session is one
  host-only HMAC-signed cookie (`sub`, `issued_at`, `expires_at`,
  `session_epoch`), re-checked against the account row on every request, so a
  password change or a deactivation revokes it;
- a machine client presents an opaque token whose SHA-256 digest is the only
  stored form; expiry and revocation are re-read on every call.  Issue one with
  `rar-user token issue --user <id> --scope mail.messages:read`.

**The static operator token was dropped.**  `TOKEN` / `TOKEN_FILE`
(pre-brand `MAIL_TOKEN`) are no longer read as credentials in `local`: a
deployment-wide secret cannot be revoked for one account, survives the user
directory, and would leave two identity paths in one mode.  A leftover value is
reported at startup and ignored; migrate by creating a user and issuing a
token as above.  `agentplane` never read it and still does not.

**No application pages.**  This service has no Web surface of its own yet; the
mounted sign-in page is the library's, and the shell it extends exists only to
satisfy that page.  The session gate verifies the cookie per request and
publishes it for the pages that will land later; none are invented here.

**Database and provisioning.**  A `local` deployment owns a PostgreSQL database
named by `DB_*`; the identity tables live in the configured schema (`mail` by
default).  The ASGI lifespan's startup opens the pool and applies
`LocalIdentitySchema` -- the library's named queries for `users`, `user_infos`,
`password_auths` and `local_tokens` -- idempotently (`CREATE SCHEMA IF NOT
EXISTS` on dialects with schemas, `CREATE TABLE/INDEX IF NOT EXISTS`), with the
schema qualifying each table *and* every foreign key it references.  Missing
coordinates stop the assembly with a message naming the variables; an
unreachable server or a role that cannot create the schema fails startup, never
a request.  The ASGI server must run its lifespan (uvicorn's default): that is
where the database is opened and the tables provisioned.  Tests run the same
path against a real SQLite database.

**What the mailbox still lacks.**  The mailbox cache is still the in-memory
store: messages do not survive a restart, there is no search index, no status
history, no outbox and no multi-instance sharing.  Authentication does not
depend on it -- the identity tables are real rows in the deployment database --
and the mailbox storage layer will join the same database and schema when it
lands.

## License

Apache-2.0
