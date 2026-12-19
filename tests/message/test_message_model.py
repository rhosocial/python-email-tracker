# tests/message/test_message_model.py

"""Unit tests for the typed message value objects."""

from datetime import datetime, timedelta, timezone

from rhosocial.email_tracker.core.message.address import EmailAddress
from rhosocial.email_tracker.core.message.envelope import Envelope
from rhosocial.email_tracker.core.message.headers import MailHeaders
from rhosocial.email_tracker.core.message.threading import (
    MessageIdParser,
    ThreadingHeaders,
)


class TestEmailAddress:
    def test_parse_list_reads_names_and_addresses(self) -> None:
        addresses = EmailAddress.parse_list("Alice <alice@example.com>, bob@example.com")
        assert addresses == (
            EmailAddress(address="alice@example.com", display_name="Alice"),
            EmailAddress(address="bob@example.com"),
        )

    def test_parse_list_of_empty_value_is_empty(self) -> None:
        assert EmailAddress.parse_list(None) == ()
        assert EmailAddress.parse_list("") == ()

    def test_parse_returns_first_address(self) -> None:
        address = EmailAddress.parse("Alice <alice@example.com>, bob@example.com")
        assert address.address == "alice@example.com"
        assert address.display_name == "Alice"

    def test_parse_falls_back_to_raw_text(self) -> None:
        address = EmailAddress.parse("not-an-address")
        assert address.address == "not-an-address"
        assert address.normalized == "not-an-address"

    def test_normalized_and_domain(self) -> None:
        address = EmailAddress(address=" Alice@Example.COM ")
        assert address.normalized == "alice@example.com"
        assert address.domain == "example.com"

    def test_domain_of_bare_local_part_is_empty(self) -> None:
        assert EmailAddress(address="postmaster").domain == ""

    def test_str_includes_display_name(self) -> None:
        assert str(EmailAddress(address="a@example.com", display_name="A")) == "A <a@example.com>"
        assert str(EmailAddress(address="a@example.com")) == "a@example.com"


class TestMailHeaders:
    def test_get_is_case_insensitive(self) -> None:
        headers = MailHeaders.from_pairs([("Subject", "Hello"), ("subject", "Second")])
        assert headers.get("SUBJECT") == "Hello"

    def test_get_all_preserves_order_and_duplicates(self) -> None:
        headers = MailHeaders.from_pairs([("X-Tag", "a"), ("X-Other", "z"), ("X-Tag", "b")])
        assert headers.get_all("x-tag") == ("a", "b")

    def test_missing_header_returns_default(self) -> None:
        headers = MailHeaders()
        assert headers.get("Subject") is None
        assert headers.get("Subject", "fallback") == "fallback"

    def test_contains_checks_presence(self) -> None:
        headers = MailHeaders.from_pairs([("Subject", "")])
        assert "subject" in headers
        assert "missing" not in headers
        assert 42 not in headers

    def test_as_mapping_groups_values(self) -> None:
        headers = MailHeaders.from_pairs([("Received", "one"), ("Received", "two")])
        assert headers.as_mapping() == {"Received": ("one", "two")}

    def test_len_names_and_iteration(self) -> None:
        headers = MailHeaders.from_pairs([("A", "1"), ("B", "2")])
        assert len(headers) == 2
        assert headers.names() == ("A", "B")
        assert tuple(headers) == (("A", "1"), ("B", "2"))


class TestEnvelope:
    def test_from_headers_projects_every_field(self) -> None:
        headers = MailHeaders.from_pairs(
            [
                ("Date", "Mon, 15 Jan 2024 10:30:00 +0000"),
                ("Subject", "Hello"),
                ("From", "Alice <alice@example.com>"),
                ("Sender", "agent@example.com"),
                ("Reply-To", "replies@example.com"),
                ("To", "Bob <bob@example.com>"),
                ("Cc", "carol@example.com"),
                ("Bcc", "dave@example.com"),
            ]
        )
        envelope = Envelope.from_headers(headers)
        assert envelope.subject == "Hello"
        assert envelope.author == EmailAddress("alice@example.com", "Alice")
        assert envelope.recipients == (
            EmailAddress("bob@example.com", "Bob"),
            EmailAddress("carol@example.com"),
            EmailAddress("dave@example.com"),
        )

    def test_author_falls_back_to_sender(self) -> None:
        headers = MailHeaders.from_pairs([("Sender", "agent@example.com")])
        assert Envelope.from_headers(headers).author == EmailAddress("agent@example.com")

    def test_author_is_none_without_originator(self) -> None:
        assert Envelope.empty().author is None

    def test_parse_date_keeps_timezone(self) -> None:
        parsed = Envelope.parse_date("Tue, 16 Jan 2024 08:00:00 +0800")
        assert parsed == datetime(2024, 1, 16, 8, 0, tzinfo=timezone(timedelta(hours=8)))

    def test_parse_date_assumes_utc_when_naive(self) -> None:
        parsed = Envelope.parse_date("15 Jan 2024 10:30:00")
        assert parsed == datetime(2024, 1, 15, 10, 30, tzinfo=timezone.utc)

    def test_parse_date_accepts_iso_fallback(self) -> None:
        assert Envelope.parse_date("2024-01-15T10:30:00") == datetime(
            2024, 1, 15, 10, 30, tzinfo=timezone.utc
        )

    def test_parse_date_rejects_malformed_values(self) -> None:
        assert Envelope.parse_date(None) is None
        assert Envelope.parse_date("") is None
        assert Envelope.parse_date("not a real date") is None


class TestThreadingHeaders:
    def test_from_headers_normalizes_angle_brackets(self) -> None:
        headers = MailHeaders.from_pairs(
            [
                ("Message-ID", "<child-3@example.com>"),
                ("In-Reply-To", "<parent-2@example.com>"),
                ("References", "<root-1@example.com> <parent-2@example.com>"),
            ]
        )
        threading = ThreadingHeaders.from_headers(headers)
        assert threading.message_id == "child-3@example.com"
        assert threading.in_reply_to == ("parent-2@example.com",)
        assert threading.references == ("root-1@example.com", "parent-2@example.com")

    def test_message_id_header_round_trips(self) -> None:
        threading = ThreadingHeaders(message_id="id@example.com")
        assert threading.message_id_header == "<id@example.com>"
        assert ThreadingHeaders.empty().message_id_header is None

    def test_parent_id_prefers_last_reference(self) -> None:
        threading = ThreadingHeaders(
            message_id="c@example.com",
            in_reply_to=("b@example.com",),
            references=("a@example.com", "b@example.com"),
        )
        assert threading.parent_id == "b@example.com"

    def test_thread_key_is_the_first_reference(self) -> None:
        threading = ThreadingHeaders(
            message_id="c@example.com",
            references=("a@example.com", "b@example.com"),
        )
        assert threading.thread_key == "a@example.com"

    def test_thread_key_falls_back_to_self(self) -> None:
        threading = ThreadingHeaders(message_id="solo@example.com")
        assert threading.thread_key == "solo@example.com"
        assert ThreadingHeaders.empty().thread_key is None

    def test_message_id_parser_accepts_bare_tokens(self) -> None:
        assert MessageIdParser.parse("bare-id@example.com") == ("bare-id@example.com",)
        assert MessageIdParser.parse(None) == ()
        assert MessageIdParser.format("id@example.com") == "<id@example.com>"
