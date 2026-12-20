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

The mailbox MCP server runs over Streamable HTTP:

```bash
EMAIL_TRACKER_TOKEN=<bearer-token> rhosocial-email-tracker-mcp
```

Tools: `whoami`, `list_messages`, `get_message_summary`, `get_message_body`,
`append_message`, `delete_message`. Inputs and outputs are typed Pydantic
models; identity always comes from the bearer token, never from a tool
argument.

Configuration is read from `EMAIL_TRACKER_*` variables: `BIND_HOST`,
`BIND_PORT`, `PUBLIC_URL`, `TOKEN` / `TOKEN_FILE`, `TOKEN_SCOPES`,
`TOKEN_SUBJECT`, `ALLOWED_HOSTS`, `ALLOWED_ORIGINS`, `LOG_LEVEL`.

The same ASGI surface serves `/.well-known/agent-app.json` (the application
manifest), `/livez` (zero I/O) and `/readyz` (one store round trip).

## License

Apache-2.0
