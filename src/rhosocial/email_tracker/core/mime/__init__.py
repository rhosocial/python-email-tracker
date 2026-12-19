# src/rhosocial/email_tracker/core/mime/__init__.py

"""RFC 5322 / MIME parsing and decoding.

Modules:

- ``charset``: tolerant charset decoding;
- ``header``: header repair and RFC 2047 encoded words;
- ``parameter``: RFC 2231 parameter decoding;
- ``parser``: the message parser and transfer decoding.

Import from the concrete modules: re-exporting ``parser`` here would create
an import cycle with the message model.
"""
