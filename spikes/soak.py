"""Long duration local churn and restart probe. Use uv run python -m spikes.soak."""

import argparse
import concurrent.futures
import datetime as dt
import json
import os
import sqlite3
import tempfile
import time
from pathlib import Path

from yaap.demo import running, until


def log(**data):
    print(json.dumps({"utc": dt.datetime.now(dt.UTC).isoformat(), **data}), flush=True)


def health(root, pid):
    proc = Path(f"/proc/{pid}")
    with sqlite3.connect(root / "hub.db") as db:
        assert db.execute("pragma quick_check").fetchone() == ("ok",)
        assert not db.execute("select * from inbox").fetchall()
        assert db.execute("select count(*) from agents").fetchone() == (1,)
        count, seq = db.execute("select count(*),max(seq) from events").fetchone()
        assert count == seq
    assert len(list((root / "pods").iterdir())) == 1
    return {
        "events": count,
        "fds": len(list((proc / "fd").iterdir())),
        "rss_kib": int((proc / "statm").read_text().split()[1])
        * os.sysconf("SC_PAGE_SIZE")
        // 1024,
    }


def run(root, seconds, interval, burst, restart):
    started = time.monotonic()
    deadline = started + seconds
    rounds = 0
    completed = 0
    with running(root) as (client, hub):
        held = client.call(
            "runs", {"program": "approval", "prompt": "Keep this wait open until the end"}
        )
        wait = until(client, held["run"], "ask_human")["data"]["wait"]
        log(stage="waiting", pid=hub.pid)
        hub.kill()
        hub.wait()
    while True:
        with running(root) as (client, hub):
            for _ in range(restart):
                (agent,) = client.call("agents")
                assert agent["id"] == held["agent"]
                assert agent["wait_id"] == wait and agent["state"] == "waiting"
                if time.monotonic() >= deadline:
                    client.call("reply", {"wait": wait, "text": "finish"})
                    until(client, held["run"], "final")
                    for kind in ("step", "ask_human", "human_reply", "final"):
                        assert len(client.call("events", run=held["run"], kind=kind)) == 1
                    client.call("retire", {"run": held["run"]})
                    assert not client.call("agents") and not list((root / "pods").iterdir())
                    log(
                        stage="passed",
                        seconds=round(time.monotonic() - started),
                        rounds=rounds,
                        completed=completed,
                    )
                    return

                def task(program):
                    r = client.call("runs", {"program": program, "prompt": "Verify cart totals"})
                    result = until(client, r["run"], "final", r["agent"])
                    if program == "release":
                        assert "QA passed" in result["data"]["text"]
                    client.call("retire", {"run": r["run"]})
                    return result["data"]["duration_ms"]

                before = time.monotonic()
                with concurrent.futures.ThreadPoolExecutor(4) as pool:
                    times = list(pool.map(task, ["release", "head"] + ["echo"] * burst))
                completed += len(times)
                rounds += 1
                log(
                    stage="round",
                    rounds=rounds,
                    completed=completed,
                    pid=hub.pid,
                    wall_ms=round((time.monotonic() - before) * 1000),
                    **health(root, hub.pid),
                )
                # Deliberate idle time tests a long-lived wait without interaction.
                time.sleep(max(0, min(deadline, before + interval) - time.monotonic()))
            hub.kill()
            hub.wait()
            log(stage="killed", rounds=rounds)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=90)
    parser.add_argument("--interval", type=int, default=15)
    parser.add_argument("--burst", type=int, default=4)
    parser.add_argument("--restart", type=int, default=3)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="yaap-soak-") as folder:
        run(Path(folder), **vars(args))
