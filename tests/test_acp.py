import json
import os
import sys
import time
from pathlib import Path
from urllib.error import HTTPError

import pytest

from yaap.demo import running, until


def options(tmp):
    config = tmp / "test.json"
    config.write_text(
        json.dumps(
            {"fake": {"argv": [sys.executable, str(Path(__file__).with_name("fixture_acp.py"))]}}
        )
    )
    return ("--providers", str(config))


def test_full_protocol(tmp_path):
    with running(tmp_path, *options(tmp_path)) as (c, _):
        run = c.call("runs", {"provider": "fake", "prompt": "ask"})["run"]
        wait = until(c, run, "ask_human")
        assert wait["data"]["question"] == "Ship?"
        c.call("reply", {"wait": wait["data"]["wait"], "text": "yes"})
        assert until(c, run, "final")["data"]["text"] == "OK"
        trace = c.call("events", run=run)
        assert {
            "text",
            "usage",
            "thought",
            "tool_update",
            "stderr",
            "permission",
            "provider_prompt",
        } <= {e["kind"] for e in trace}
        raw = next(e for e in trace if e["kind"] == "tool_update")["data"]["packet"]["params"][
            "update"
        ]
        assert raw["rawOutput"]["stdout"] == "done" and raw["content"][0]["type"] == "diff"
        assert "fake-canary" not in json.dumps(trace)
        other = c.call("runs", {"provider": "fake", "prompt": "spawn"})
        child = until(c, other["run"], "spawn", after=trace[-1]["seq"] + 1)["data"]["child"]
        assert until(c, other["run"], "final", child)["data"]["text"] == "Echo: do work"


@pytest.mark.parametrize("mode", ["die", "malformed"])
def test_broken_acp(tmp_path, mode):
    with running(tmp_path, *options(tmp_path)) as (c, _):
        run = c.call("runs", {"provider": "fake", "prompt": mode})["run"]
        until(c, run, "error")
        assert c.call("agents")[0]["state"] == "interrupted"
        assert not c.call("events", kind="final")


def test_mid_tool_hub_death(tmp_path):
    opts = options(tmp_path)
    with running(tmp_path, *opts) as (c, proc):
        root = c.call("runs", {"provider": "fake", "prompt": "hang"})
        event = until(c, root["run"], "tool_call", after=until(c, root["run"], "workspace")["seq"])
        event = until(c, root["run"], "tool_call", after=event["seq"])
        pid = event["data"]["packet"]["params"]["update"]["rawInput"]["pid"]
        proc.kill()
        proc.wait()
    with running(tmp_path, *opts) as (c, _):
        until(c, root["run"], "error")
        assert len(c.call("events", kind="prompt")) == 1
        assert c.call("agents")[0]["state"] == "interrupted"
        c.call("resume", {"agent": root["agent"], "text": "recover"})
        until(c, root["run"], "final", after=c.call("events", kind="error")[0]["seq"])
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.02)
    else:
        pytest.fail("orphaned provider")


def test_split_redaction_at_ingest(tmp_path):
    with running(tmp_path, *options(tmp_path)) as (c, _):
        run = c.call("runs", {"provider": "fake", "prompt": "split"})["run"]
        done = until(c, run, "final")
        assert done["data"]["text"] == "first [REDACTED] last"
        chunks = c.call("events", run=run, kind="text")
        assert len(chunks) == 3
        assert "canaryxyz" not in json.dumps(chunks)
        assert c.call("events", run=run, kind="diff")[0]["data"]["change"]["newText"] == "bar"
        for path in tmp_path.glob("hub.db*"):
            assert b"canaryxyz" not in path.read_bytes()


def test_mcp_ci_callback(tmp_path, monkeypatch):
    import secrets
    from copy import copy

    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("YAAP_CI_TOKEN", token)
    with running(tmp_path, *options(tmp_path)) as (c, _):
        run = c.call("runs", {"prompt": "ci", "provider": "fake"})["run"]
        w = until(c, run, "wait_ci")
        ci = copy(c)
        ci.token = token
        ci.call("signal", {"wait": w["data"]["wait"], "status": "passed"})
        assert until(c, run, "final")["data"]["text"] == "OK"


def test_mcp_wait_is_durable_before_provider_exits(tmp_path):
    opts = options(tmp_path)
    with running(tmp_path, *opts) as (c, p):
        r = c.call("runs", {"prompt": "ask-hang", "provider": "fake"})
        w = until(c, r["run"], "ask_human", timeout=5)
        p.kill()
        p.wait()
    with running(tmp_path, *opts) as (c, _):
        c.call("reply", {"wait": w["data"]["wait"], "text": "yes"})
        until(c, r["run"], "final", timeout=5)
        assert len(c.call("events", kind="ask_human")) == 1
        assert not c.call("events", kind="error")
        c.call("retire", {"run": r["run"]})
        assert not list((tmp_path / "pods").iterdir())


def test_stalled_provider_releases_mailbox_on_early_reply(tmp_path):
    with running(tmp_path, *options(tmp_path)) as (c, _):
        r = c.call("runs", {"prompt": "ask-hang", "provider": "fake"})
        w = until(c, r["run"], "ask_human", timeout=5)
        c.call("reply", {"wait": w["data"]["wait"], "text": "yes"})
        until(c, r["run"], "final", timeout=7)
        assert len(c.call("events", kind="human_reply")) == 1
        assert not c.call("events", kind="error")
        c.call("retire", {"run": r["run"]})
        assert not list((tmp_path / "pods").iterdir())


def test_single_use_operator_permissions(tmp_path):
    opts = options(tmp_path)
    path = Path(opts[1])
    cfg = json.loads(path.read_text())
    cfg["fake"]["permissions"] = "manual"
    path.write_text(json.dumps(cfg))
    with running(tmp_path, *opts) as (c, _):
        for text, decision in [("manual", "allow_once"), ("deny", "cancel")]:
            r = c.call("runs", {"provider": "fake", "prompt": text})
            req = until(c, r["run"], "permission_request", timeout=5)
            (pending,) = c.call("permissions")
            assert pending == req["data"] and "fake-canary" not in json.dumps(pending)
            with pytest.raises(HTTPError, match="400"):
                c.call("decide", {"id": pending["id"], "decision": "allow_always"})
            body = {"id": pending["id"], "decision": decision}
            c.call("decide", body)
            until(c, r["run"], "final")
            with pytest.raises(HTTPError, match="400"):
                c.call("decide", body)
            assert not c.call("permissions")


def test_authenticate_uses_env_without_logging_key(tmp_path, monkeypatch):
    import secrets

    key = secrets.token_urlsafe(32)
    monkeypatch.setenv("FAKE_PROVIDER_KEY", key)
    opts = options(tmp_path)
    path = Path(opts[1])
    cfg = json.loads(path.read_text())
    cfg["fake"].update(auth="key", auth_method="api-key", env=["FAKE_PROVIDER_KEY"])
    path.write_text(json.dumps(cfg))
    with running(tmp_path, *opts) as (c, _):
        run = c.call("runs", {"provider": "fake", "prompt": "test auth"})["run"]
        until(c, run, "final")
        assert [e["data"]["method"] for e in c.call("events", kind="acp_response")] == [
            "initialize",
            "authenticate",
            "session/new",
            "session/prompt",
        ]
        assert key not in json.dumps(c.call("events"))
        for file in tmp_path.glob("hub.db*"):
            assert key.encode() not in file.read_bytes()
