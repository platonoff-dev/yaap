"""Disposable demo and process harness for crash/restart exercises."""

import json
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .cli import Client


@contextmanager
def running(state, *options):
    server = subprocess.Popen(
        [sys.executable, "-m", "yaap", "--state", str(state), "serve", "--port", "0", *options],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert server.stdout
        if "listening" not in server.stdout.readline():
            raise RuntimeError("Hub did not start")
        yield Client(state, local=True), server
    finally:
        if server.poll() is None:
            server.send_signal(2)
        try:
            server.wait(10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()


def until(client, run, kind, agent=None, after=0, timeout=30):
    with client.open("stream", run=run, after=after, follow=1, timeout=timeout) as stream:
        for line in stream:
            event = json.loads(line)
            if event["kind"] == "error" and kind != "error":
                raise RuntimeError(event["data"]["message"])
            if event["kind"] == kind and (agent is None or agent == event["agent"]):
                return event
    raise EOFError("hub disconnected")


def demo(state, *options):
    with running(state, *options) as (client, process):
        review = client.call("runs", {"program": "head", "prompt": "Fix the billing total"})
        result = until(client, review["run"], "final", review["agent"], timeout=240)
        print(result["data"]["text"], flush=True)
        reviewer = next(a for a in client.call("agents") if a["name"] == "reviewer")
        client.call("chat", {"agent": reviewer["id"], "text": "Review status?"})
        print(until(client, review["run"], "text", reviewer["id"], result["seq"])["data"]["text"])
        approval = client.call("runs", {"program": "approval", "prompt": "Ask before release"})
        wait = until(client, approval["run"], "ask_human", timeout=240)
        process.kill()
        process.wait()
        print("Hub killed while waiting. Restarting.", flush=True)
    with running(state, *options) as (client, _):
        client.call("reply", {"wait": wait["data"]["wait"], "text": "approved"})
        print(until(client, approval["run"], "final")["data"]["text"])
        failed = client.call("runs", {"program": "failure", "prompt": "Exercise a broken tool"})
        until(client, failed["run"], "error", timeout=240)
        analysis = client.call(
            "runs",
            {"program": "analyst", "prompt": "Explain the failure", "target_run": failed["run"]},
        )
        report = until(client, analysis["run"], "analysis", timeout=240)
        print("Analyst found", report["data"]["errors"], "at", report["data"]["failed_tools"])
        until(client, analysis["run"], "final")
        for run in client.call("runs"):
            client.call("retire", {"run": run["id"]}, timeout=180)
        assert not client.call("agents")
        print("All workspaces retired")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        demo(Path(tmp), *sys.argv[1:])
