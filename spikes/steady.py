"""Long-lived hub, overlapping CI and conflict waits, disconnected trace readers."""

import argparse
import json
import os
import secrets
import tempfile
import time
from copy import copy
from pathlib import Path

from spikes.soak import health, log
from yaap.demo import running, until


def run(root, seconds, interval):
    os.environ["YAAP_CI_TOKEN"] = secrets.token_urlsafe(32)
    with running(root) as (client, hub):
        ci = copy(client)
        ci.token = os.environ["YAAP_CI_TOKEN"]
        held = client.call("runs", {"program": "ci", "prompt": "Wait for release verification"})
        wait = until(client, held["run"], "wait_ci")
        started = time.monotonic()
        end = started + seconds
        cursor = 0
        rounds = 0
        log(stage="held", pid=hub.pid)
        while time.monotonic() < end:
            before = time.monotonic()
            team = client.call("runs", {"program": "swarm", "prompt": "Compare clean fixes"})
            run_id = team["run"]
            question = until(client, run_id, "ask_human")
            # Disconnect a follower while blocked, then reconnect using the global cursor.
            with client.open("stream", run=run_id, follow=1, after=question["seq"]):
                pass
            choice = ("multiply", "formula")[rounds % 2]
            client.call("reply", {"wait": question["data"]["wait"], "text": choice})
            done = until(client, run_id, "final", team["agent"], after=question["seq"])
            assert choice in done["data"]["text"]
            client.call("retire", {"run": run_id})
            with client.open("stream", after=cursor) as response:
                for line in response:
                    row = json.loads(line)
                    assert row["seq"] == cursor + 1
                    cursor = row["seq"]
            begin = time.perf_counter()
            hits = client.call("events", q="billing", run=run_id, kind="diff")
            search_ms = round((time.perf_counter() - begin) * 1000, 2)
            assert len(hits) == 2
            assert client.call("agents")[0]["wait_id"] == wait["data"]["wait"]
            rounds += 1
            log(
                stage="round",
                rounds=rounds,
                wall_ms=round((time.monotonic() - before) * 1000),
                search_ms=search_ms,
                **health(root, hub.pid),
            )
            time.sleep(max(0, min(end, before + interval) - time.monotonic()))

        ci.call("signal", {"wait": wait["data"]["wait"], "status": "passed"})
        done = until(client, held["run"], "final")
        assert done["data"]["text"] == "CI result: passed"
        assert len(client.call("events", run=held["run"], kind="ci_reply")) == 1
        client.call("retire", {"run": held["run"]})
        assert not client.call("agents") and not list((root / "pods").iterdir())
        log(stage="passed", rounds=rounds, seconds=round(time.monotonic() - started))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--interval", type=int, default=5)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="yaap-steady-") as tmp:
        run(Path(tmp), **vars(args))
