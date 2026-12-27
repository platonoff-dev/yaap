"""Measure actual hub line ingestion, indexed lookup and bounded trace replay."""

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path


def client(frames, output_bytes):
    from yaap.demo import running, until

    with tempfile.TemporaryDirectory() as tmp:
        profile = Path(tmp) / "provider.json"
        profile.write_text(
            json.dumps(
                {
                    "load": {
                        "argv": [
                            sys.executable,
                            str(Path(__file__).resolve()),
                            "--emit",
                            "--frames",
                            str(frames),
                            "--bytes",
                            str(output_bytes),
                        ]
                    }
                }
            )
        )
        with running(tmp, "--providers", str(profile)) as (c, p):
            start = time.perf_counter()
            run = c.call("runs", {"prompt": "exercise telemetry", "provider": "load"})["run"]
            until(c, run, "final", timeout=180)
            seconds = time.perf_counter() - start
            print(frames, "frames in", round(seconds, 3), "s,", round(frames / seconds), "per s")
            start = time.perf_counter()
            hits = c.call("events", run=run, q="needle", kind="tool_update")
            print("search ms", round(1000 * (time.perf_counter() - start), 2))
            assert len(hits) == 1
            after = count = 0
            total = 0
            with c.open("stream", run=run) as stream:
                for line in stream:
                    rec = json.loads(line)
                    assert rec["seq"] > after
                    after = rec["seq"]
                    count += rec["kind"] == "text"
                    total += len(line)
            assert count == frames
            print("replayed bytes", total)
            other = c.call(
                "runs",
                {"program": "analyst", "prompt": "Inspect the tool output", "target_run": run},
            )
            until(c, other["run"], "final", timeout=180)
            print("analyst reconstruction passed")
            print(
                next(
                    line
                    for line in Path(f"/proc/{p.pid}/status").read_text().splitlines()
                    if line.startswith("VmHWM:")
                )
            )


def emit(frames, n):
    def update(kind, **kwargs):
        print(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {"sessionId": "load", "update": {"sessionUpdate": kind, **kwargs}},
                }
            )
        )

    for line in sys.stdin:
        m = json.loads(line)
        if m["method"] == "session/prompt":
            for i in range(frames):
                update("agent_message_chunk", content={"type": "text", "text": f"step {i}\n"})
            for i in range(36):
                update(
                    "tool_call_update",
                    toolCallId=str(i),
                    status="completed",
                    rawOutput={"stdout": "x" * n, "stderr": "needle" if i == 21 else ""},
                )
        print(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": m["id"],
                    "result": {
                        "initialize": {"protocolVersion": 1},
                        "session/new": {"sessionId": "load"},
                        "session/prompt": {"stopReason": "end_turn"},
                    }[m["method"]],
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--emit", action="store_true")
    parser.add_argument("--frames", type=int, default=1000)
    parser.add_argument("--bytes", type=int, default=65536)
    args = parser.parse_args()
    (emit if args.emit else client)(args.frames, args.bytes)
