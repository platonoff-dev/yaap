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
