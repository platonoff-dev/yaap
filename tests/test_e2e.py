import json
import os
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError

import pytest

from yaap.demo import running, until


def test_peer_review_chat_and_analysis(tmp_path):
    with running(tmp_path) as (c, _):
        root = c.call("runs", {"program": "head", "prompt": "fix the total"})
        run = root["run"]
        done = until(c, run, "final", root["agent"])
        assert "Review passed" in done["data"]["text"]
        members = {m["name"]: m for m in c.call("agents", run=run)}
        worker, reviewer = members["worker"], members["reviewer"]
        assert root["pod"] != worker["pod"] == reviewer["pod"]
        repo = tmp_path / "pods" / worker["pod"]
        trees = subprocess.check_output(["git", "-C", repo / "repo", "worktree", "list"], text=True)
        assert worker["id"] in trees and reviewer["id"] in trees
        assert len(trees.splitlines()) == 3
        events = c.call("events", run=run)
        assert [e["kind"] for e in events].count("prompt") == 5
        assert [e["kind"] for e in events].count("result") == 2
        assert any("price * quantity" in e["data"]["patch"] for e in events if e["kind"] == "diff")
        tools = [e for e in events if e["kind"] == "tool_result"]
        assert len(tools) == sum(e["kind"] == "tool_call" for e in events)
        assert any("AssertionError" in e["data"]["stderr"] for e in tools)
        assert any(e["agent"] == reviewer["id"] and "OK" in e["data"]["stderr"] for e in tools)
        assert c.call("events", q="quantity", kind="diff", run=run)
        with c.open("stream", follow=1, agent=reviewer["id"], after=done["seq"]) as stream:
            c.call("chat", {"agent": reviewer["id"], "text": "status please"})
            for line in stream:
                event = json.loads(line)
                if event["kind"] == "text":
                    assert "status please" in event["data"]["text"]
                    break
            else:
                pytest.fail("stream ended early")
        until(c, run, "final", reviewer["id"], after=done["seq"])
        c.call("retire", {"run": run})
        assert not list((tmp_path / "pods").iterdir())
        assert not c.call("agents")
        assert c.call("events", run=run, kind="diff")
        analyst = c.call("runs", {"program": "analyst", "target_run": run, "prompt": "analyze"})
        report = until(c, analyst["run"], "analysis")["data"]
        assert len(report["agents"]) == 3 and report["diffs"] and len(report["failed_tools"]) == 1
        assert len(report["tools"]) >= len(tools)


def test_sigkill_wait_and_redaction(tmp_path):
    canary = "sk-proj-testcanary897234"
    with running(tmp_path) as (c, proc):
        run = c.call("runs", {"program": "approval", "prompt": "prepare " + canary})["run"]
        wait = until(c, run, "ask_human")["data"]["wait"]
        proc.kill()
        assert proc.wait() == -9
    with running(tmp_path) as (c, _):
        assert c.call("agents")[0]["wait_id"] == wait
        c.call("reply", {"wait": wait, "text": "go Bearer " + canary})
        final = until(c, run, "final")
        assert "Resumed" in final["data"]["text"]
        with pytest.raises(HTTPError, match="400"):
            c.call("reply", {"wait": wait, "text": "again"})
        rows = c.call("events", run=run)
        for kind in ("step", "human_reply", "ask_human", "final"):
            assert sum(e["kind"] == kind for e in rows) == 1
        assert sum(e["kind"] == "prompt" for e in rows) == 2
        assert canary not in json.dumps(rows)
        for path in tmp_path.glob("hub.db*"):
            assert canary.encode() not in path.read_bytes()
        assert not c.call("events", q="testcanary897234")


def test_failed_runs(tmp_path):
    with running(tmp_path) as (c, _):
        run = c.call("runs", {"program": "failure", "prompt": "fail test"})["run"]
        until(c, run, "error")
        assert [r["id"] for r in c.call("runs", failed=1)] == [run]
        other = c.call("runs", {"program": "analyst", "prompt": "why?", "target_run": run})
        result = until(c, other["run"], "analysis")["data"]
        assert "fixture failure" in result["errors"][0]
        assert result["failed_tools"]
        assert any("sys.exit" in cmd[-1] for cmd in result["tools"])
        assert (
            c.call("events", run=other["run"], kind="rpc_call")[0]["data"]["method"]
            == "get_run_trace"
        )


def test_churn(tmp_path):
    count = int(os.getenv("YAAP_CHURN", "12"))
    with running(tmp_path) as (c, _):

        def one(i):
            r = c.call("runs", {"prompt": str(i)})
            until(c, r["run"], "final")
            c.call("retire", {"run": r["run"]})

        with ThreadPoolExecutor(6) as pool:
            list(pool.map(one, range(count)))
        assert c.call("agents") == []
        assert not list((tmp_path / "pods").iterdir())
        with sqlite3.connect(tmp_path / "hub.db") as db:
            assert db.execute("select count(*) from inbox").fetchone() == (0,)
            assert db.execute("select count(*) from runs where status='retired'").fetchone() == (
                count,
            )
            assert db.execute("pragma integrity_check").fetchone() == ("ok",)


def test_operator_auth(tmp_path):
    with running(tmp_path) as (c, _):
        c.token = "wrong"
        with pytest.raises(HTTPError, match="401"):
            c.call("agents")


def test_release_handoff(tmp_path):
    with running(tmp_path) as (c, _):
        root = c.call("runs", {"prompt": "Verify release", "program": "release"})
        run = root["run"]
        final = until(c, run, "final", root["agent"])
        assert "QA passed" in final["data"]["text"]
        team = {a["name"]: a["pod"] for a in c.call("agents", run=run)}
        assert len(team) == 5 and len(set(team.values())) == 4
        (patch,) = c.call("events", run=run, kind="diff")
        (verified,) = c.call("events", run=run, kind="verified")
        assert patch["seq"] == verified["data"]["patch_seq"]
        assert patch["data"]["tree"] == verified["data"]["tree"]
        (report,) = c.call("events", run=run, kind="analysis")
        assert report["data"]["through"] < report["seq"]
        assert report["data"]["findings"][0]["evidence"] == report["data"]["failed_tools"]
        c.call("retire", {"run": run})


def test_detect_retries():
    from yaap.analysis import Retrospective

    events = [
        {"kind": "tool_result", "data": {"argv": ["test"], "code": 1}, "seq": i, "agent": "qa"}
        for i in (12, 17)
    ]
    report = Retrospective("r")
    report.consume(events)
    (finding,) = report.summarize()["findings"]
    assert finding["finding"] == "Repeated command failure" and finding["evidence"] == [12, 17]


def test_missing_workspace_restart_and_empty_retirement(tmp_path):
    import shutil

    with running(tmp_path) as (c, _):
        root = c.call("runs", {"prompt": "one"})
        until(c, root["run"], "final")
        with pytest.raises(HTTPError, match="400"):
            c.call("retire", {"run": ""})
        assert c.call("agents")[0]["id"] == root["agent"]
    path = tmp_path / "pods" / root["pod"]
    shutil.rmtree(path)
    with running(tmp_path) as (c, _):
        c.call("chat", {"agent": root["agent"], "text": "two"})
        error = until(c, root["run"], "error")
        assert "workspace lost" in error["data"]["message"]
        assert not path.exists()
        c.call("retire", {"run": root["run"]})
        assert not c.call("agents")


def test_parallel_conflict_survives_restart(tmp_path):
    with running(tmp_path) as (c, p):
        root = c.call("runs", {"program": "swarm", "prompt": "Compare competing fixes"})
        run = root["run"]
        wait = until(c, run, "ask_human")
        members = c.call("agents", run=run)
        assert len(members) == 3 and len({a["pod"] for a in members}) == 1
        (conflict,) = c.call("events", run=run, kind="conflict")
        assert "CONFLICT" in conflict["data"]["detail"]
        assert len(c.call("events", run=run, kind="diff")) == 2
        p.kill()
        p.wait()
    with running(tmp_path) as (c, _):
        c.call("reply", {"wait": wait["data"]["wait"], "text": "maybe"})
        new = until(c, run, "ask_human", after=wait["seq"])
        assert new["data"]["wait"] != wait["data"]["wait"]
        c.call("reply", {"wait": new["data"]["wait"], "text": "formula"})
        result = until(c, run, "final", root["agent"])
        assert conflict["data"]["commits"]["formula"] in result["data"]["text"]
        assert len(c.call("events", run=run, kind="conflict")) == 1
        path = tmp_path / "pods" / root["pod"] / root["agent"]
        assert "quantity * price" in (path / "billing.py").read_text()
        assert len(c.call("events", run=run, kind="result")) == 2
        c.call("retire", {"run": run})
        assert not list((tmp_path / "pods").iterdir())


def test_offline_timeline(tmp_path):
    from yaap.cli import export_timeline

    output = tmp_path / "view.html"
    attack = "</script><script>window.injected=true</script>"
    with running(tmp_path) as (c, _):
        r = c.call("runs", {"prompt": attack})
        until(c, r["run"], "final")
        export_timeline(c, r["run"], output)
        with pytest.raises(FileExistsError):
            export_timeline(c, r["run"], output)
        html = output.read_text()
        assert attack not in html and "__EVENTS__" not in html and c.token not in html
        assert output.stat().st_mode & 0o077 == 0
        assert r"\u003c/script>" in html


def test_ci_token_scoping_and_race(tmp_path, monkeypatch):
    import secrets
    from copy import copy

    key = secrets.token_urlsafe(32)
    monkeypatch.setenv("YAAP_CI_TOKEN", key)
    with running(tmp_path) as (c, p):
        r = c.call("runs", {"program": "ci", "prompt": "Verify build"})
        w = until(c, r["run"], "wait_ci")["data"]["wait"]
        h = c.call("runs", {"program": "approval", "prompt": "human"})
        human = until(c, h["run"], "ask_human")["data"]["wait"]
        p.kill()
        p.wait()
    with running(tmp_path) as (c, _):
        ci = copy(c)
        ci.token = key
        with pytest.raises(HTTPError, match="401"):
            ci.call("agents")
        with pytest.raises(HTTPError, match="401"):
            ci.call("reply", {"wait": human, "text": "yes"})
        with pytest.raises(HTTPError, match="400"):
            ci.call("signal", {"wait": human, "status": "passed"})
        with pytest.raises(HTTPError, match="400"):
            c.call("reply", {"wait": w, "text": "fake CI"})
        with pytest.raises(HTTPError, match="400"):
            ci.call("signal", {"wait": w, "status": "other"})

        def send(_):
            try:
                ci.call("signal", {"wait": w, "status": "passed"})
                return True
            except HTTPError as exc:
                assert exc.code == 400
                return False

        with ThreadPoolExecutor(8) as pool:
            assert sum(pool.map(send, range(16))) == 1
        assert until(c, r["run"], "final")["data"]["text"] == "CI result: passed"
        assert len(c.call("events", kind="ci_reply")) == 1
        assert key not in json.dumps(c.call("events"))


def test_ci_disabled_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("YAAP_CI_TOKEN", raising=False)
    with running(tmp_path) as (c, _):
        with pytest.raises(HTTPError, match="400"):
            c.call("runs", {"program": "ci", "prompt": "Verify build"})
        with pytest.raises(HTTPError, match="401"):
            c.call("signal", {"wait": "x", "status": "failed"})


def test_replace_live_members(tmp_path):
    with running(tmp_path) as (c, _):
        root = c.call("runs", {"prompt": "base"})
        run = root["run"]
        until(c, run, "final")
        pod = tmp_path / "pods" / root["pod"]
        for placement in ("same_pod", "new_pod") * 3:
            child = c.call(
                "spawn",
                {
                    "parent": root["agent"],
                    "name": "helper",
                    "prompt": "review",
                    "placement": placement,
                },
            )
            until(c, run, "final", child["agent"])
            with pytest.raises(HTTPError, match="400"):
                c.call("remove", {"agent": root["agent"]})
            c.call("remove", {"agent": child["agent"]})
            assert len(c.call("agents")) == 1
            assert list((tmp_path / "pods").iterdir()) == [pod]
            assert len(list((pod / "repo" / ".git" / "worktrees").iterdir())) == 1
            assert not (pod / child["agent"]).exists()
        assert len(c.call("events", kind="removed")) == 6
        c.call("retire", {"run": run})


def test_snapshot_is_pinned_across_restart(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    state = tmp_path / "hub"
    options = ("--repo", str(repo))

    def git(*args):
        return subprocess.check_output(
            [
                "git",
                "-C",
                repo,
                "-c",
                "user.name=yaap",
                "-c",
                "user.email=yaap@localhost",
                "-c",
                "commit.gpgSign=false",
                *args,
            ],
            text=True,
        ).strip()

    git("init", "-q")
    tracked = repo / "service"
    tracked.write_text("v1")
    tracked.chmod(0o755)
    git("add", "service")
    git("commit", "-qm", "first")
    first = git("rev-parse", "HEAD")
    tracked.write_text("unsaved")
    (repo / "untracked").write_text("private")
    with running(state, *options) as (c, _):
        root = c.call("runs", {"prompt": "approval", "program": "approval"})
        until(c, root["run"], "ask_human")
    tracked.write_text("v2")
    git("commit", "-qam", "second")
    with running(state, *options) as (c, _):
        child = c.call("spawn", {"parent": root["agent"], "prompt": "verify"})
        until(c, root["run"], "final", child["agent"])
        for agent in (root, child):
            workspace = state / "pods" / agent["pod"] / agent["agent"]
            assert (workspace / "service").read_text() == "v1"
            assert os.access(workspace / "service", os.X_OK)
            assert not (workspace / "untracked").exists()
        assert {e["data"]["source"] for e in c.call("events", kind="workspace")} == {first}
        c.call("retire", {"run": root["run"]})
    with running(state, *options) as (c, _):
        new = c.call("runs", {"prompt": "refresh"})
        until(c, new["run"], "final")
        assert (state / "pods" / new["pod"] / new["agent"] / "service").read_text() == "v2"
