"""Let a live k3s workspace sit idle, crash the control plane and answer after restart."""

import argparse
import json
import subprocess
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from yaap.demo import running, until


def main(seconds):
    ns = "yaap-idle-" + uuid.uuid4().hex[:8]
    opts = ("--driver", "k3s", "--namespace", ns)

    def k(*args):
        return subprocess.check_output(["kubectl", "-n", ns, *args], text=True, timeout=120)

    k("create", "ns", ns)
    print("namespace", ns, flush=True)
    try:
        k("label", "ns", ns, "pod-security.kubernetes.io/enforce=restricted")
        with tempfile.TemporaryDirectory() as root:
            with running(root, *opts) as (c, p):
                run = c.call("runs", {"program": "approval", "prompt": "Prepare and wait"})
                wait = until(c, run["run"], "ask_human", timeout=240)
                pod = run["pod"]
                uid = k("get", "pod", pod, "-o", "jsonpath={.metadata.uid}")
                start = time.monotonic()
                print("waiting", pod, uid, flush=True)
                time.sleep(seconds / 2)
                p.kill()
                p.wait()
            with running(root, *opts) as (c, p):
                assert c.call("agents")[0]["state"] == "waiting"
                with c.open(
                    "stream", follow=1, run=run["run"], after=wait["seq"], timeout=seconds + 60
                ) as stream:
                    with ThreadPoolExecutor(1) as pool:
                        first = pool.submit(stream.readline)
                        time.sleep(seconds / 2)
                        assert not first.done(), "unexpected activity during wait"
                        c.call("reply", {"wait": wait["data"]["wait"], "text": "confirmed"})
                        assert json.loads(first.result(timeout=20))["kind"] == "human_reply"
                until(c, run["run"], "final")
                assert len(c.call("events", kind="step")) == 1
                assert uid == k("get", "pod", pod, "-o", "jsonpath={.metadata.uid}")
                print(
                    "same UID, no duplicate step, silent wait seconds",
                    round(time.monotonic() - start),
                    flush=True,
                )
                c.call("retire", {"run": run["run"]})
                assert not k("get", "pods", "-o", "name")
    finally:
        subprocess.run(["kubectl", "delete", "ns", ns, "--timeout=120s"], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=30)
    main(parser.parse_args().seconds)
