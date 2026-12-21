# tests/mailbox/test_memory_store.py

"""Tests for the mailbox store contract and in-memory implementations."""

from datetime import datetime, timezone

import pytest

from rhosocial.email_tracker.core.mailbox.memory import (
    AsyncInMemoryMailboxStore,
    InMemoryMailboxStore,
)
from rhosocial.email_tracker.core.mailbox.store import MailboxQuery
from tests.support import EmlFixture

FIXED_DATE = datetime(2024, 6, 1, 12, 0, tzinfo=timezone.utc)


class TestInMemoryMailboxStore:
    def test_append_assigns_sequential_uids(self) -> None:
        store = InMemoryMailboxStore()
        first = store.append(EmlFixture.bytes("simple_text.eml"))
        second = store.append(EmlFixture.bytes("encoded_words.eml"))
        assert (first, second) == ("1", "2")
        assert store.count() == 2

    def test_get_returns_the_parsed_message(self) -> None:
        store = InMemoryMailboxStore()
        uid = store.append(EmlFixture.bytes("simple_text.eml"))
        message = store.get(uid)
        assert message is not None
        assert message.subject == "Hello from Alice"

    def test_get_missing_uid_returns_none(self) -> None:
        assert InMemoryMailboxStore().get("404") is None

    def test_list_returns_summaries_in_uid_order(self) -> None:
        store = InMemoryMailboxStore()
        store.append(EmlFixture.bytes("simple_text.eml"))
        store.append(EmlFixture.bytes("encoded_words.eml"))
        summaries = store.list()
        assert [summary.uid for summary in summaries] == ["1", "2"]
        assert [summary.subject for summary in summaries] == [
            "Hello from Alice",
            "你好世界",
        ]
        assert summaries[0].message_id == "simple-1@example.com"
        assert summaries[0].sender is not None
        assert summaries[0].sender.address == "alice@example.com"

    def test_append_keeps_flags_and_internal_date(self) -> None:
        store = InMemoryMailboxStore()
        uid = store.append(
            EmlFixture.bytes("simple_text.eml"),
            flags=["\\Seen", "\\Flagged"],
            internal_date=FIXED_DATE,
        )
        summary = store.list()[0]
        assert summary.uid == uid
        assert summary.flags == frozenset({"\\Seen", "\\Flagged"})
        assert summary.internal_date == FIXED_DATE

    def test_append_accepts_a_bare_flag_string(self) -> None:
        store = InMemoryMailboxStore()
        store.append(EmlFixture.bytes("simple_text.eml"), flags="\\Seen")
        assert store.list()[0].flags == frozenset({"\\Seen"})

    def test_delete_removes_the_message(self) -> None:
        store = InMemoryMailboxStore()
        uid = store.append(EmlFixture.bytes("simple_text.eml"))
        assert store.delete(uid) is True
        assert store.get(uid) is None
        assert store.count() == 0
        assert store.delete(uid) is False

    def test_query_filters_by_subject(self) -> None:
        store = InMemoryMailboxStore()
        store.append(EmlFixture.bytes("simple_text.eml"))
        store.append(EmlFixture.bytes("threading.eml"))
        summaries = store.list(MailboxQuery(subject="thread"))
        assert [summary.message_id for summary in summaries] == ["child-3@example.com"]

    def test_query_filters_by_sender(self) -> None:
        store = InMemoryMailboxStore()
        store.append(EmlFixture.bytes("simple_text.eml"))
        store.append(EmlFixture.bytes("encoded_words.eml"))
        summaries = store.list(MailboxQuery(sender="ALICE@example.com"))
        assert len(summaries) == 1
        assert summaries[0].uid == "1"

    def test_query_filters_by_flags_case_insensitively(self) -> None:
        store = InMemoryMailboxStore()
        store.append(EmlFixture.bytes("simple_text.eml"), flags=["\\Seen"])
        store.append(EmlFixture.bytes("threading.eml"))
        summaries = store.list(MailboxQuery(flags=frozenset({"\\seen"})))
        assert [summary.uid for summary in summaries] == ["1"]

    def test_query_filters_by_date_window(self) -> None:
        store = InMemoryMailboxStore()
        store.append(EmlFixture.bytes("simple_text.eml"))
        inside = MailboxQuery(
            since=datetime(2024, 1, 1, tzinfo=timezone.utc),
            until=datetime(2024, 2, 1, tzinfo=timezone.utc),
        )
        outside = MailboxQuery(since=datetime(2025, 1, 1, tzinfo=timezone.utc))
        assert len(store.list(inside)) == 1
        assert store.list(outside) == ()

    def test_query_applies_offset_and_limit(self) -> None:
        store = InMemoryMailboxStore()
        for name in ("simple_text.eml", "encoded_words.eml", "threading.eml"):
            store.append(EmlFixture.bytes(name))
        assert [summary.uid for summary in store.list(MailboxQuery(limit=2))] == ["1", "2"]
        assert [summary.uid for summary in store.list(MailboxQuery(offset=1, limit=1))] == ["2"]
        assert [summary.uid for summary in store.list(MailboxQuery(offset=5))] == []

    def test_query_is_bounded_by_default(self) -> None:
        assert MailboxQuery().limit == MailboxQuery.MAX_PAGE_SIZE

    @pytest.mark.parametrize("limit", [0, 101])
    def test_query_refuses_a_page_size_outside_the_cap(self, limit: int) -> None:
        with pytest.raises(ValueError):
            MailboxQuery(limit=limit)

    def test_count_matches_ignores_the_window(self) -> None:
        store = InMemoryMailboxStore()
        for name in ("simple_text.eml", "encoded_words.eml", "threading.eml"):
            store.append(EmlFixture.bytes(name))
        assert store.count_matches(MailboxQuery(offset=1, limit=1)) == 3
        assert store.count_matches(MailboxQuery(subject="thread")) == 1

    def test_query_without_match_is_empty(self) -> None:
        store = InMemoryMailboxStore()
        store.append(EmlFixture.bytes("simple_text.eml"))
        assert store.list(MailboxQuery(subject="no such subject")) == ()


class TestAsyncInMemoryMailboxStore:
    async def test_async_store_mirrors_operations(self) -> None:
        store = AsyncInMemoryMailboxStore()
        uid = await store.append(EmlFixture.bytes("simple_text.eml"))
        assert await store.count() == 1
        message = await store.get(uid)
        assert message is not None
        assert message.subject == "Hello from Alice"
        summaries = await store.list(MailboxQuery(subject="alice"))
        assert [summary.uid for summary in summaries] == [uid]
        assert await store.delete(uid) is True
        assert await store.get(uid) is None
