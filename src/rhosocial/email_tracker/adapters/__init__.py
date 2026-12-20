# src/rhosocial/email_tracker/adapters/__init__.py

"""Protocol adapters: one package per surface (MCP, REST, CLI).

Each adapter is a thin translation layer -- protocol in, typed tool models,
core API out.  Business logic belongs to ``core/``; an adapter must not grow
its own copy of it.
"""
