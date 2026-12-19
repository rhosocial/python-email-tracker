# tests/mime/test_mime_parser.py

"""Fixture-driven tests for MimeMessageParser."""

from datetime import datetime, timezone

from rhosocial.email_tracker.core.mime.parser import MimeMessageParser
from tests.support import EmlFixture


class TestSimpleText:
    def test_envelope(self) -> None:
        message = EmlFixture.message("simple_text.eml")
        assert message.subject == "Hello from Alice"
        assert message.author is not None
        assert message.author.address == "alice@example.com"
        assert message.envelope.to[0].address == "bob@example.com"
        assert message.envelope.cc[0].address == "carol@example.com"
        assert message.envelope.date == datetime(2024, 1, 15, 10, 30, tzinfo=timezone.utc)

    def test_message_id_and_headers(self) -> None:
        message = EmlFixture.message("simple_text.eml")
        assert message.message_id == "simple-1@example.com"
        assert message.threading.thread_key == "simple-1@example.com"
        assert message.headers.get("MIME-Version") == "1.0"

    def test_body(self) -> None:
        message = EmlFixture.message("simple_text.eml")
        assert message.body.content_type == "text/plain"
        assert message.body.is_multipart is False
        assert message.text_body == "Hello Bob,\nThis is a simple message.\n"
        assert message.html_body is None
        assert message.best_body == message.text_body

    def test_no_attachments_and_no_defects(self) -> None:
        message = EmlFixture.message("simple_text.eml")
        assert message.attachments == ()
        assert message.has_attachments is False
        assert message.defects == ()

    def test_size_is_raw_byte_length(self) -> None:
        raw = EmlFixture.bytes("simple_text.eml")
        assert EmlFixture.message("simple_text.eml").size == len(raw)


class TestEncodedWords:
    def test_subject_and_display_names(self) -> None:
        message = EmlFixture.message("encoded_words.eml")
        assert message.subject == "你好世界"
        assert message.author is not None
        assert message.author.display_name == "张三"
        assert message.envelope.to[0].display_name == 'Bob "The Builder"'

    def test_body_is_plain(self) -> None:
        message = EmlFixture.message("encoded_words.eml")
        assert message.text_body == "Encoded words everywhere.\n"


class TestMultipartAlternative:
    def test_tree_shape(self) -> None:
        message = EmlFixture.message("multipart_alternative.eml")
        assert message.body.content_type == "multipart/alternative"
        assert len(message.body.children) == 2
        assert [part.content_type for part in message.body.children] == [
            "text/plain",
            "text/html",
        ]

    def test_quoted_printable_charset_and_soft_break(self) -> None:
        message = EmlFixture.message("multipart_alternative.eml")
        assert message.text_body == ("Café au lait, naïve. A soft break follows: continued here.")

    def test_base64_html_part(self) -> None:
        message = EmlFixture.message("multipart_alternative.eml")
        assert message.html_body == "<b>Café</b>"

    def test_best_body_prefers_plain_text(self) -> None:
        message = EmlFixture.message("multipart_alternative.eml")
        assert message.best_body == message.text_body

    def test_no_attachments(self) -> None:
        assert EmlFixture.message("multipart_alternative.eml").attachments == ()


class TestMultipartMixedAttachments:
    def test_attachments_are_detected(self) -> None:
        message = EmlFixture.message("multipart_mixed_attachments.eml")
        assert len(message.attachments) == 3
        assert message.has_attachments is True

    def test_filenames_and_content_types(self) -> None:
        message = EmlFixture.message("multipart_mixed_attachments.eml")
        names = [attachment.filename for attachment in message.attachments]
        assert names == ["report.pdf", "logo.png", None]
        types = [attachment.content_type for attachment in message.attachments]
        assert types == ["application/pdf", "image/png", "application/octet-stream"]

    def test_inline_flags_and_content_ids(self) -> None:
        message = EmlFixture.message("multipart_mixed_attachments.eml")
        assert [attachment.inline for attachment in message.attachments] == [
            False,
            True,
            False,
        ]
        assert [attachment.content_id for attachment in message.attachments] == [
            None,
            "logo@example.com",
            None,
        ]

    def test_decoded_attachment_bytes(self) -> None:
        message = EmlFixture.message("multipart_mixed_attachments.eml")
        assert message.attachments[0].data.startswith(b"%PDF-1.4")
        assert message.attachments[0].size == len(message.attachments[0].data)
        assert message.attachments[2].data == b"\x00\x01\x02\x03\x04"

    def test_text_body_skips_attachments(self) -> None:
        message = EmlFixture.message("multipart_mixed_attachments.eml")
        assert message.text_body == "Please find the report attached.\n"


class TestNestedRelated:
    def test_tree_shape(self) -> None:
        message = EmlFixture.message("nested_related.eml")
        assert message.body.content_type == "multipart/related"
        assert [part.content_type for part in message.body.children] == [
            "multipart/alternative",
            "image/gif",
        ]
        alternative = message.body.children[0]
        assert [part.content_type for part in alternative.children] == [
            "text/plain",
            "text/html",
        ]

    def test_alternative_bodies(self) -> None:
        message = EmlFixture.message("nested_related.eml")
        assert message.text_body == "A plain fallback.\n"
        assert message.html_body is not None
        assert "cid:chart@example.com" in message.html_body

    def test_inline_image_attachment(self) -> None:
        message = EmlFixture.message("nested_related.eml")
        assert len(message.attachments) == 1
        attachment = message.attachments[0]
        assert attachment.filename == "chart.gif"
        assert attachment.inline is True
        assert attachment.content_id == "chart@example.com"
        assert attachment.data.startswith(b"GIF89a")


class TestParameterEncodings:
    def test_rfc2231_continuation_filename(self) -> None:
        message = EmlFixture.message("rfc2231_filename.eml")
        assert message.attachments[0].filename == "年报.pdf"

    def test_legacy_encoded_word_filename(self) -> None:
        message = EmlFixture.message("rfc2231_filename.eml")
        assert message.attachments[1].filename == "报告.txt"

    def test_attachment_payloads(self) -> None:
        message = EmlFixture.message("rfc2231_filename.eml")
        assert message.attachments[0].data == b"annual report"
        assert message.attachments[1].data == b"legacy filename"


class TestUtf8Headers:
    def test_raw_utf8_subject_and_display_name(self) -> None:
        message = EmlFixture.message("utf8_headers.eml")
        assert message.subject == "直接 UTF-8 主题"
        assert message.author is not None
        assert message.author.display_name == "李四"
        assert message.author.address == "lisi@example.com"

    def test_body(self) -> None:
        message = EmlFixture.message("utf8_headers.eml")
        assert message.text_body == "UTF-8 headers, no encoded words.\n"


class TestThreadingFixture:
    def test_thread_identifiers(self) -> None:
        message = EmlFixture.message("threading.eml")
        assert message.message_id == "child-3@example.com"
        assert message.threading.in_reply_to == ("parent-2@example.com",)
        assert message.threading.references == (
            "root-1@example.com",
            "parent-2@example.com",
        )
        assert message.threading.parent_id == "parent-2@example.com"
        assert message.threading.thread_key == "root-1@example.com"
        assert message.threading.message_id_header == "<child-3@example.com>"


class TestMalformed:
    def test_parsing_never_raises(self) -> None:
        message = EmlFixture.message("malformed.eml")
        assert message.subject is not None
        assert isinstance(message.subject, str)

    def test_defects_are_reported(self) -> None:
        message = EmlFixture.message("malformed.eml")
        assert message.defects
        assert any("Defect" in defect for defect in message.defects)

    def test_invalid_date_becomes_none(self) -> None:
        assert EmlFixture.message("malformed.eml").envelope.date is None

    def test_bare_message_id_is_kept(self) -> None:
        message = EmlFixture.message("malformed.eml")
        assert message.message_id == "no-angle-brackets@example.com"

    def test_unknown_charset_and_bad_base64_still_yield_text(self) -> None:
        message = EmlFixture.message("malformed.eml")
        assert isinstance(message.text_body, str)

    def test_no_attachments_are_invented(self) -> None:
        assert EmlFixture.message("malformed.eml").attachments == ()


class TestForwardedMessage:
    def test_embedded_message_is_an_attachment(self) -> None:
        message = EmlFixture.message("forwarded.eml")
        assert len(message.attachments) == 1
        attachment = message.attachments[0]
        assert attachment.content_type == "message/rfc822"
        assert attachment.filename == "forwarded.eml"
        assert b"Inner message" in attachment.data

    def test_outer_body_text(self) -> None:
        message = EmlFixture.message("forwarded.eml")
        assert message.text_body == "See the forwarded message below.\n"


class TestParserTotality:
    def test_empty_input(self) -> None:
        message = MimeMessageParser().parse_bytes(b"")
        assert message.subject == ""
        assert message.attachments == ()
        assert message.size == 0

    def test_binary_garbage_does_not_raise(self) -> None:
        message = MimeMessageParser().parse_bytes(b"\x00\xff\xfe garbage \r\n\r\n" * 50)
        assert message.size > 0

    def test_parse_string_matches_bytes(self) -> None:
        parser = MimeMessageParser()
        from_bytes = parser.parse_bytes(EmlFixture.bytes("simple_text.eml"))
        from_text = parser.parse_string(EmlFixture.text("simple_text.eml"))
        assert from_text.subject == from_bytes.subject
        assert from_text.text_body == from_bytes.text_body

    def test_parse_headers_ignores_the_body(self) -> None:
        headers = MimeMessageParser().parse_headers(EmlFixture.bytes("simple_text.eml"))
        assert headers.get("Subject") == "Hello from Alice"
        content_type = headers.get("Content-Type")
        assert content_type is not None
        assert "text/plain" in content_type
        assert "utf-8" in content_type

    def test_parse_headers_string(self) -> None:
        headers = MimeMessageParser().parse_headers_string(
            "Subject: Only headers\nX-Tag: a\n\nbody is ignored\n"
        )
        assert headers.get("Subject") == "Only headers"
        assert headers.get("X-Tag") == "a"

    def test_parse_headers_of_garbage_is_empty(self) -> None:
        headers = MimeMessageParser().parse_headers(b"\x00\xff")
        assert headers.get("Subject") is None
