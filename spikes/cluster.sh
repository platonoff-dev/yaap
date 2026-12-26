#!/usr/bin/env bash
# Dedicated throwaway namespace. Run only on a test cluster.
set -euo pipefail
ns=yaap-spike-$$
kubectl create namespace "$ns"
trap 'kubectl delete ns "$ns" --timeout=120s' EXIT
k() { kubectl -n "$ns" "$@"; }
timer() { echo "$1 $(( $(date +%s%3N) - start )) ms"; }
start=$(date +%s%3N)
k run direct --image=alpine:3.21 --restart=Never --overrides='{"spec":{"automountServiceAccountToken":false}}' --command -- sleep 300
k wait pod/direct --for=condition=Ready --timeout=90s
timer direct
start=$(date +%s%3N)
k apply -f - <<'YAML'
apiVersion: extensions.agents.x-k8s.io/v1beta1
kind: SandboxTemplate
metadata:
  name: tiny
spec:
  podTemplate:
    spec:
      automountServiceAccountToken: false
      containers:
        - name: workspace
          image: alpine:3.21
          command: ["sleep","300"]
---
apiVersion: extensions.agents.x-k8s.io/v1beta1
kind: SandboxWarmPool
metadata:
  name: ready
spec:
  replicas: 1
  sandboxTemplateRef:
    name: tiny
YAML
k wait sandboxwarmpool/ready --for=jsonpath='{.status.readyReplicas}'=1 --timeout=90s
timer pool
start=$(date +%s%3N)
k apply -f - <<'YAML'
apiVersion: extensions.agents.x-k8s.io/v1beta1
kind: SandboxClaim
metadata:
  name: test
spec:
  warmPoolRef:
    name: ready
YAML
k wait sandboxclaim/test --for=condition=Ready --timeout=90s
timer claim
k get sandboxclaims,sandboxes,pods,pvc
k delete sandboxclaim/test sandboxwarmpool/ready
