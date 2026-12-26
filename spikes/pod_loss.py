"""Delete a disposable team Pod mid-wait. Verify loss stays visible after a hub crash."""

import subprocess
import tempfile
import uuid

from yaap.demo import running, until

ns = "yaap-loss-" + uuid.uuid4().hex[:8]
opts = ("--driver", "k3s", "--namespace", ns)


def kubectl(*args):
    return subprocess.check_output(["kubectl", "-n", ns, *args], text=True, timeout=120)


kubectl("create", "ns", ns)
try:
    with tempfile.TemporaryDirectory() as tmp:
        with running(tmp, *opts) as (c, p):
            r = c.call("runs", {"program": "approval", "prompt": "test loss"})
            w = until(c, r["run"], "ask_human", timeout=240)
            kubectl("delete", "pod", r["pod"])
            p.kill()
            p.wait()
        with running(tmp, *opts) as (c, _):
            c.call("reply", {"wait": w["data"]["wait"], "text": "proceed"})
            failure = until(c, r["run"], "error")
            assert "workspace pod lost" in failure["data"]["message"], failure
            assert len(c.call("events", kind="step")) == 1
            assert not kubectl("get", "pod", "-o", "name")
            c.call("retire", {"run": r["run"]})
            assert not c.call("agents")
            print("Lost Pod interrupted the turn, no recreated checkout or replay")
finally:
    kubectl("delete", "ns", ns)
