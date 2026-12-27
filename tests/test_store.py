import json
import sqlite3

import pytest

from yaap.redact import MASK, Redactor
from yaap.store import Store


def test_redaction_keeps_usage():
    scrub = Redactor(["opaque-value"])
    payload = {
        "api_key": "private",
        "details": [{"authorization": "private", "accessToken": "private"}],
        "stderr": "token=private Basic private password='private data' https://private@server",
        "key": "-----BEGIN OPENSSH PRIVATE KEY-----\nprivate\n-----END OPENSSH PRIVATE KEY-----",
        "stdout": "opaque-value sk-proj-pretendtoken1234 ghp_pretendtoken1234",
        "input_tokens": 310,
    }
    result = scrub(payload)
    assert "private" not in json.dumps(result)
    assert result["stdout"] == " ".join([MASK] * 3)
    assert result["input_tokens"] == 310


def test_append_only_rollback_and_recovery(tmp_path):
    store = Store(tmp_path / "db", Redactor())
    with store.db:
        root = store.create("a", "mock", "echo", "work")
        store.begin(root["agent"], {})
    for sql in ("DELETE FROM events", "UPDATE events SET data='x'"):
        with pytest.raises(sqlite3.IntegrityError), store.db:
            store.db.execute(sql)
    store.recover()
    store.recover()
    assert len(store.query(kind="error")) == 1
    assert not store.ready()
    assert store.agent(root["agent"])["state"] == "interrupted"
    store.db.close()


def test_cross_team_denied(tmp_path):
    store = Store(tmp_path / "db", Redactor())
    with store.db:
        first = store.create("a", "mock", "echo", "test")
        second = store.create("b", "mock", "echo", "test")
    with pytest.raises(ValueError, match="outside team"), store.db:
        store.send(first["agent"], "oops", store.agent(second["agent"]))
    assert not store.query(kind="message")
    store.db.close()


def test_redaction_boundaries_and_idempotence():
    scrub = Redactor(["opaque-value"])
    for source in [
        "--password canary",
        "api-key=canary",
        "Authorization: Basic canary",
        "Cookie: session=canary; another=canary",
        "X-Amz-Signature=canary",
        "postgres://user:canary@host/db",
        "secret='two words canary'",
    ]:
        once = scrub(source)
        assert "canary" not in once
        assert scrub(once) == once
    assert scrub(["cli", "--token", "canary"]) == ["cli", "--token", MASK]
    for secret in ["opaque-value", "sk-proj-canary123456789", "Bearer canary"]:
        for offset in range(1, len(secret)):
            chunks = scrub.fragments(["before " + secret[:offset], secret[offset:] + " after"])
            assert chunks == ["before " + MASK, MASK + " after"]


def test_cleanup_failure_is_retryable_and_does_not_block_start(tmp_path):
    import asyncio

    from yaap.hub import Hub
    from yaap.workspace import Local

    class FailingLocal(Local):
        async def delete(self, pod):
            raise RuntimeError("lost connection, token=canary")

    async def exercise():
        store = Store(tmp_path / "db", Redactor())
        with store.db:
            root = store.create("a", "mock", "echo", "work")
            store.db.execute("UPDATE runs SET status='deleting'")
        hub = Hub(store, FailingLocal(tmp_path, b""), {})
        await hub.start()
        assert store.runs()[0]["status"] == "deleting"
        assert "canary" not in json.dumps(store.query(kind="cleanup_error"))
        assert len(store.query(kind="cleanup_error")) == 1
        assert not hub.active
        hub.driver = Local(tmp_path, b"")
        await hub.retire(root["run"])
        assert store.runs()[0]["status"] == "retired"
        assert not store.team()
        await hub.close()

    asyncio.run(exercise())


def test_byte_bounded_trace_pages_preserve_large_events(tmp_path):
    store = Store(tmp_path / "db", Redactor())
    with store.db:
        root = store.create("a", "mock", "echo", "test")
        agent = store.agent(root["agent"])
        for n in [1200000, 1200000, 2300000, 5]:
            store.event(agent, "text", {"text": "x" * n})
    after = 0
    lengths = []
    while rows := store.query(kind="text", after=after):
        assert len(rows) == 1
        lengths.append(len(rows[0]["data"]["text"]))
        after = rows[0]["seq"]
    assert lengths == [1200000, 1200000, 2300000, 5]
    store.db.close()
