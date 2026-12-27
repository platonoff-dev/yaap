"""Replace agents while keeping the same coordinator alive on local k3s."""

import argparse
import subprocess
import tempfile
import time
import uuid

from yaap.demo import running, until


def rotate(ns, cycles):
    def k(*args):
        return subprocess.check_output(["kubectl", "-n", ns, *args], text=True, timeout=90)

    with (
        tempfile.TemporaryDirectory() as d,
        running(d, "--driver", "k3s", "--namespace", ns) as (c, _),
    ):
        root = c.call("runs", {"prompt": "coordinate"})
        run = root["run"]
        until(c, run, "final", timeout=240)
        pod = root["pod"]
        uid = k("get", "pod", pod, "-o", "jsonpath={.metadata.uid}")
        for i in range(cycles):
            start = time.monotonic()
            for placement in ("new_pod", "same_pod"):
                child = c.call(
                    "spawn",
                    {
                        "parent": root["agent"],
                        "name": "helper",
                        "prompt": "review",
                        "placement": placement,
                    },
                )
                until(c, run, "final", child["agent"], timeout=240)
                c.call("remove", {"agent": child["agent"]}, timeout=120)
            assert k("get", "pods", "-o", "name").strip() == "pod/" + pod
            assert (
                len(k("exec", pod, "--", "git", "-C", "repo", "worktree", "list").splitlines()) == 2
            )
            assert len(c.call("agents", run=run)) == 1
            print("cycle", i + 1, round(time.monotonic() - start, 2), "s", flush=True)
        assert uid == k("get", "pod", pod, "-o", "jsonpath={.metadata.uid}")
        c.call("retire", {"run": run})
        assert not k("get", "pods", "-o", "name")
        print("coordinator UID stable, no residual Pods")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cycles", type=int, default=3)
    args = parser.parse_args()
    ns = "yaap-rotate-" + uuid.uuid4().hex[:8]
    subprocess.run(["kubectl", "create", "ns", ns], check=True)
    try:
        subprocess.run(
            ["kubectl", "label", "ns", ns, "pod-security.kubernetes.io/enforce=restricted"],
            check=True,
        )
        rotate(ns, args.cycles)
    finally:
        subprocess.run(["kubectl", "delete", "ns", ns, "--timeout=120s"], check=True)
