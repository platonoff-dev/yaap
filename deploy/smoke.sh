#!/usr/bin/env bash
# In-cluster exercise with a pre-loaded or pullable hub image.
# Run from repository root on a disposable cluster with a default storage class.
set -euo pipefail
system=yaap-system-$RANDOM-$$
workers=yaap-workers-$RANDOM-$$
image=${1:-yaap-hub:dev}
render() {
  sed "s/yaap-system/$system/g;s/yaap-workers/$workers/g;s|yaap-hub:dev|$image|g" "$1"
}
kubectl create namespace "$system"
trap 'kubectl delete ns "$system" --timeout=120s' EXIT
kubectl create namespace "$workers"
trap 'kubectl delete ns "$system" "$workers" --timeout=120s' EXIT
kubectl label ns "$workers" pod-security.kubernetes.io/enforce=restricted
render deploy/hub.yaml | kubectl apply -f -
k() { kubectl -n "$system" "$@"; }
cli() { k exec deploy/yaap -- /app/.venv/bin/yaap --state /data "$@"; }
ready() { k rollout status deploy/yaap --timeout=180s; }
ready
cli run --program head 'Fix billing'
# Read the authenticated stream inside the hub without exporting its token.
k exec -i deploy/yaap -- /app/.venv/bin/python - <<'PY'
from yaap.cli import Client
from yaap.demo import until
c=Client("/data")
r=c.call("runs")[0]
assert "Review passed" in until(c,r["id"],"final",r["root"],timeout=240)["data"]["text"]
r=c.call("runs",{"prompt":"confirm","program":"approval"})
until(c,r["run"],"ask_human",timeout=240)
print("review passed, wait saved")
PY
kubectl -n "$workers" get pods
k get pvc
k rollout restart deploy/yaap
ready
k exec -i deploy/yaap -- /app/.venv/bin/python - <<'PY'
from yaap.cli import Client
from yaap.demo import until
c=Client("/data")
a=next(a for a in c.call("agents") if a["wait_id"])
c.call("reply",{"wait":a["wait_id"],"text":"yes"})
assert "Resumed" in until(c,a["run"],"final")["data"]["text"]
assert len(c.call("events",kind="step"))==1
for run in c.call("runs"):
    c.call("retire",{"run":run["id"]},timeout=180)
assert not c.call("agents")
print("PVC restart and retirement passed")
PY
test -z "$(kubectl -n "$workers" get pods -o name)"
