# src/rhosocial/email_tracker/core/__init__.py

"""Protocol-agnostic core shared by every adapter.

Subpackages:

- ``message``: the typed mail message model (headers, envelope, body tree,
  attachments, threading headers);
- ``mime``: RFC 5322 / MIME parsing and decoding;
- ``mailbox``: the mailbox store contract and its in-memory implementation.
"""
