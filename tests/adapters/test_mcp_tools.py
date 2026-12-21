# tests/adapters/test_mcp_tools.py

"""Tool-layer tests over the in-memory mailbox store; no network."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from rhosocial.email_tracker.adapters.mcp.errors import MessageNotFoundError
from rhosocial.email_tracker.adapters.mcp.identity import Actor, FixedActorReader
from rhosocial.email_tracker.adapters.mcp.schemas import (
    AppendMessageInput,
    GetMessageBodyInput,
    MailboxQueryInput,
    MessageRef,
)
from rhosocial.email_tracker.adapters.mcp.service import (
    AsyncMailboxService,
    MailboxService,
)
from rhosocial.email_tracker.core.mailbox.memory import (
    AsyncInMemoryMailboxStore,
    InMemoryMailboxStore,
)
from tests.support import EmlFixture

ACTOR = Actor(
    subject="tester",
    client_id="self",
    scopes=("mail.messages:read", "mail.messages:write"),
)


class MailSamples:
    """Stores and raw messages shared by the sync and async cases."""

    NAMES = (
        "simple_text.eml",
        "encoded_words.eml",
        "threading.eml",
        "multipart_mixed_attachments.eml",
    )

    @classmethod
    def store(cls) -> InMemoryMailboxStore:
        store = InMemoryMailboxStore()
        for name in cls.NAMES:
            store.append(EmlFixture.bytes(name))
        return store

    @classmethod
    def reader(cls) -> FixedActorReader:
        return FixedActorReader(ACTOR)

    @classmethod
    def long_message(cls) -> str:
        return (
            "From: long@example.com\n"
            "To: reader@example.com\n"
            "Date: Mon, 15 Jan 2024 10:30:00 +0000\n"
            "Message-ID: <long-1@example.com>\n"
            "Subject: Long body\n"
            "MIME-Version: 1.0\n"
            "Content-Type: text/plain; charset=utf-8\n"
            "\n" + "x" * 5000 + "\n"
        )


class TestMailboxService:
    def test_whoami_reports_the_token_actor_and_size(self) -> None:
        service = MailboxService(MailSamples.store(), MailSamples.reader())
        result = service.whoami()
        assert result.actor.subject == "tester"
        assert result.actor.client_id == "self"
        assert result.actor.scopes == ("mail.messages:read", "mail.messages:write")
        assert result.mailbox_size == 4

    def test_list_returns_headers_only_with_total(self) -> None:
        service = MailboxService(MailSamples.store(), MailSamples.reader())
        result = service.list_messages(MailboxQueryInput())
        assert result.total == 4
        assert [item.uid for item in result.items] == ["1", "2", "3", "4"]
        assert result.items[0].subject == "Hello from Alice"
        assert result.items[0].sender is not None
        assert result.items[0].sender.address == "alice@example.com"
        assert result.has_more is False

    def test_list_filters_by_subject_and_sender(self) -> None:
        service = MailboxService(MailSamples.store(), MailSamples.reader())
        by_subject = service.list_messages(MailboxQueryInput(subject="thread"))
        assert [item.uid for item in by_subject.items] == ["3"]
        by_sender = service.list_messages(MailboxQueryInput(sender="ALICE@example.com"))
        assert [item.uid for item in by_sender.items] == ["1"]

    def test_list_windows_and_reports_has_more(self) -> None:
        service = MailboxService(MailSamples.store(), MailSamples.reader())
        result = service.list_messages(MailboxQueryInput(offset=1, limit=2))
        assert [item.uid for item in result.items] == ["2", "3"]
        assert result.total == 4
        assert result.offset == 1
        assert result.limit == 2
        assert result.has_more is True

    def test_list_defaults_to_a_bounded_page(self) -> None:
        service = MailboxService(MailSamples.store(), MailSamples.reader())
        result = service.list_messages(MailboxQueryInput(offset=2))
        assert [item.uid for item in result.items] == ["3", "4"]
        assert result.limit == 25
        assert result.has_more is False

    def test_get_summary_reads_one_message(self) -> None:
        service = MailboxService(MailSamples.store(), MailSamples.reader())
        summary = service.get_message_summary(MessageRef(uid="1"))
        assert summary.subject == "Hello from Alice"
        assert summary.message_id == "simple-1@example.com"
        assert summary.size > 0

    def test_get_summary_missing_uid_raises(self) -> None:
        service = MailboxService(MailSamples.store(), MailSamples.reader())
        with pytest.raises(MessageNotFoundError):
            service.get_message_summary(MessageRef(uid="404"))

    def test_get_body_projects_text_and_attachment_metadata(self) -> None:
        service = MailboxService(MailSamples.store(), MailSamples.reader())
        body = service.get_message_body(GetMessageBodyInput(uid="4"))
        assert body.subject == "With attachments"
        assert body.text is not None
        assert "Please find the report attached." in body.text
        assert body.text_truncated is False
        assert [item.filename for item in body.attachments] == [
            "report.pdf",
            "logo.png",
            None,
        ]
        assert body.attachments[1].inline is True
        assert body.attachments[1].content_id == "logo@example.com"

    def test_get_body_truncates_to_the_requested_budget(self) -> None:
        store = InMemoryMailboxStore()
        uid = store.append(MailSamples.long_message().encode("utf-8"))
        service = MailboxService(store, MailSamples.reader())
        body = service.get_message_body(GetMessageBodyInput(uid=uid, max_chars=1000))
        assert body.text is not None
        assert len(body.text) == 1000
        assert body.text_truncated is True

    def test_get_body_missing_uid_raises(self) -> None:
        service = MailboxService(MailSamples.store(), MailSamples.reader())
        with pytest.raises(MessageNotFoundError):
            service.get_message_body(GetMessageBodyInput(uid="404"))

    def test_append_assigns_uid_and_reports_actor(self) -> None:
        store = InMemoryMailboxStore()
        service = MailboxService(store, MailSamples.reader())
        request = AppendMessageInput(raw=EmlFixture.text("simple_text.eml"))
        result = service.append_message(request)
        assert result.uid == "1"
        assert result.size == len(request.raw_bytes())
        assert result.actor.subject == "tester"
        assert store.count() == 1

    def test_delete_reports_whether_the_uid_existed(self) -> None:
        store = InMemoryMailboxStore()
        uid = store.append(EmlFixture.bytes("simple_text.eml"))
        service = MailboxService(store, MailSamples.reader())
        first = service.delete_message(MessageRef(uid=uid))
        second = service.delete_message(MessageRef(uid=uid))
        assert (first.deleted, second.deleted) == (True, False)
        assert first.actor.subject == "tester"
        assert store.count() == 0


class TestAsyncMailboxService:
    async def test_the_async_twin_mirrors_every_operation(self) -> None:
        service = AsyncMailboxService(AsyncInMemoryMailboxStore(), MailSamples.reader())
        appended = await service.append_message(
            AppendMessageInput(raw=EmlFixture.text("multipart_mixed_attachments.eml"))
        )
        assert appended.uid == "1"
        listed = await service.list_messages(MailboxQueryInput(subject="attachments"))
        assert [item.uid for item in listed.items] == ["1"]
        summary = await service.get_message_summary(MessageRef(uid="1"))
        assert summary.subject == "With attachments"
        body = await service.get_message_body(GetMessageBodyInput(uid="1"))
        assert len(body.attachments) == 3
        who = await service.whoami()
        assert who.mailbox_size == 1
        deleted = await service.delete_message(MessageRef(uid="1"))
        assert deleted.deleted is True
        assert (await service.whoami()).mailbox_size == 0

    async def test_the_async_twin_raises_for_a_missing_uid(self) -> None:
        service = AsyncMailboxService(AsyncInMemoryMailboxStore(), MailSamples.reader())
        with pytest.raises(MessageNotFoundError):
            await service.get_message_summary(MessageRef(uid="404"))


class TestTypedInputs:
    @pytest.mark.parametrize(
        "payload",
        [
            {"user_id": "someone"},
            {"principal": "someone"},
            {"actor": "someone"},
        ],
    )
    def test_query_refuses_identity_fields(self, payload: dict) -> None:
        with pytest.raises(ValidationError):
            MailboxQueryInput(**payload)

    def test_message_ref_refuses_identity_fields(self) -> None:
        with pytest.raises(ValidationError):
            MessageRef(uid="1", user_id="someone")

    def test_append_refuses_identity_fields(self) -> None:
        with pytest.raises(ValidationError):
            AppendMessageInput(raw="From: a@example.com\n\nbody\n", actor="someone")

    def test_query_refuses_an_inverted_window(self) -> None:
        with pytest.raises(ValidationError):
            MailboxQueryInput(
                since="2024-02-01T00:00:00+00:00",
                until="2024-01-01T00:00:00+00:00",
            )

    @pytest.mark.parametrize("limit", [0, 101])
    def test_query_bounds_the_page_size(self, limit: int) -> None:
        with pytest.raises(ValidationError):
            MailboxQueryInput(limit=limit)

    def test_query_refuses_a_null_page_size(self) -> None:
        with pytest.raises(ValidationError):
            MailboxQueryInput(limit=None)

    def test_query_refuses_a_negative_offset(self) -> None:
        with pytest.raises(ValidationError):
            MailboxQueryInput(offset=-1)

    def test_body_refuses_a_budget_below_the_floor(self) -> None:
        with pytest.raises(ValidationError):
            GetMessageBodyInput(uid="1", max_chars=10)
