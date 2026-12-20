# src/rhosocial/email_tracker/__init__.py

"""Email tracking, caching and retrieval service for LLM coding agents.

Single repository, two-layer design borrowed from the rhosocial-activerecord
series:

- ``protocol/`` declares protocol-family contracts (IMAP / POP3 / SMTP) and
  capability toggles;
- ``providers/`` hosts one independent module per provider (gmail, qqmail,
  netease163, tencent_exmail, aliyun_exmail, netease_qiye, ...), each
  selectively implementing the families it actually supports;
- ``core/`` offers the protocol-agnostic unified API used by the MCP and REST
  adapters; the protocol-family API is the expert path (library callers, CLI).
"""

__version__ = "0.0.1.dev1"

__all__ = ["__version__"]
