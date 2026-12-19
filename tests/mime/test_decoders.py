# tests/mime/test_decoders.py

"""Unit tests for the charset, header, parameter and transfer decoders."""

from rhosocial.email_tracker.core.mime.charset import CharsetDecoder
from rhosocial.email_tracker.core.mime.header import HeaderDecoder
from rhosocial.email_tracker.core.mime.parameter import MimeParameter
from rhosocial.email_tracker.core.mime.parser import TransferDecoder


class TestCharsetDecoder:
    def test_normalize_strips_quotes_and_lowercases(self) -> None:
        assert CharsetDecoder.normalize(' "UTF-8" ') == "utf-8"
        assert CharsetDecoder.normalize(None) is None
        assert CharsetDecoder.normalize("  ") is None

    def test_normalize_applies_real_world_aliases(self) -> None:
        assert CharsetDecoder.normalize("GB2312") == "gb18030"
        assert CharsetDecoder.normalize("ks_c_5601-1987") == "cp949"

    def test_decode_uses_declared_charset(self) -> None:
        assert CharsetDecoder.decode("Café".encode("iso-8859-1"), "iso-8859-1") == "Café"

    def test_decode_gb2312_alias_reads_gb18030_bytes(self) -> None:
        data = "中文邮件".encode("gb18030")
        assert CharsetDecoder.decode(data, "gb2312") == "中文邮件"

    def test_decode_falls_back_for_unknown_charset(self) -> None:
        assert CharsetDecoder.decode("héllo".encode(), "x-made-up") == "héllo"

    def test_decode_never_raises_on_invalid_bytes(self) -> None:
        decoded = CharsetDecoder.decode(b"ok \xff\xfe", "utf-8")
        assert isinstance(decoded, str)
        assert decoded.startswith("ok ")

    def test_decode_strips_utf8_bom(self) -> None:
        assert CharsetDecoder.decode(b"\xef\xbb\xbfhello", "utf-8") == "hello"


class TestHeaderDecoder:
    def test_decodes_base64_encoded_words(self) -> None:
        assert HeaderDecoder.decode("=?UTF-8?B?5L2g5aW9?=") == "你好"

    def test_joins_adjacent_encoded_words(self) -> None:
        value = "=?UTF-8?B?5L2g5aW9?= =?UTF-8?B?5LiW55WM?="
        assert HeaderDecoder.decode(value) == "你好世界"

    def test_decodes_q_encoding(self) -> None:
        assert HeaderDecoder.decode("=?utf-8?q?Bob_=22The_Builder=22?=") == 'Bob "The Builder"'

    def test_unfolds_continuation_lines(self) -> None:
        assert HeaderDecoder.unfold("first\r\n second\nthird") == "first second third"

    def test_repairs_raw_utf8_from_surrogates(self) -> None:
        original = "直接 UTF-8 主题"
        surrogated = original.encode("utf-8").decode("ascii", "surrogateescape")
        assert HeaderDecoder.repair_raw_bytes(surrogated) == original

    def test_repairs_invalid_utf8_as_latin1(self) -> None:
        surrogated = b"\xff\xfe".decode("ascii", "surrogateescape")
        assert HeaderDecoder.repair_raw_bytes(surrogated) == "ÿþ"

    def test_malformed_encoded_word_does_not_raise(self) -> None:
        decoded = HeaderDecoder.decode("=?UTF-8?B?not-valid-base64!!?=")
        assert isinstance(decoded, str)

    def test_empty_value_is_empty_string(self) -> None:
        assert HeaderDecoder.decode(None) == ""
        assert HeaderDecoder.decode("") == ""


class TestMimeParameter:
    def test_decodes_rfc2231_extended_value(self) -> None:
        assert MimeParameter.decode("utf-8''%E5%B9%B4%E6%8A%A5.pdf") == "年报.pdf"

    def test_decodes_quoted_plain_value(self) -> None:
        assert MimeParameter.decode('"report.pdf"') == "report.pdf"

    def test_decodes_legacy_encoded_word(self) -> None:
        assert MimeParameter.decode("=?UTF-8?B?5oql5ZGKLnR4dA==?=") == "报告.txt"

    def test_invalid_percent_escapes_stay_literal(self) -> None:
        assert MimeParameter.decode("utf-8''100%ZZ") is not None

    def test_empty_values_become_none(self) -> None:
        assert MimeParameter.decode(None) is None
        assert MimeParameter.decode("") is None
        assert MimeParameter.decode('""') is None


class TestTransferDecoder:
    def test_decodes_base64_with_whitespace(self) -> None:
        payload = b"SGVsbG8s\nIHdvcmxkIQ=="
        assert TransferDecoder.decode(payload, "base64") == b"Hello, world!"

    def test_decodes_base64_without_padding(self) -> None:
        assert TransferDecoder.decode(b"SGVsbG8", "base64") == b"Hello"

    def test_decodes_quoted_printable(self) -> None:
        assert TransferDecoder.decode(b"Caf=E9", "quoted-printable") == b"Caf\xe9"

    def test_passes_plain_encodings_through(self) -> None:
        assert TransferDecoder.decode(b"plain", "7bit") == b"plain"
        assert TransferDecoder.decode(b"plain", None) == b"plain"

    def test_malformed_base64_does_not_raise(self) -> None:
        assert isinstance(TransferDecoder.decode(b"!!!not base64!!!", "base64"), bytes)

    def test_empty_base64_is_empty(self) -> None:
        assert TransferDecoder.decode(b"   ", "base64") == b""
