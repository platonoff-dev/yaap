# Local k3s + Agent Sandbox setup

This repository includes reproducible scripts and configuration for running a local single-node [k3s](https://k3s.io/) cluster with [Kubernetes Agent Sandbox](https://agent-sandbox.sigs.k8s.io/) (core + extensions).

## What gets installed

Versions and checksums are pinned in [infra/versions.env](../infra/versions.env):

- **CLI tools** ([scripts/install-tools.sh](../scripts/install-tools.sh)): `kubectl`, `helm`, and `jq` (via `pacman` on Arch/Omarchy, with a pinned binary fallback on other Linux distributions).
- **k3s** ([scripts/setup-k3s.sh](../scripts/setup-k3s.sh), [infra/k3s/config.yaml](../infra/k3s/config.yaml)):
  - Single-node server with `local-path-provisioner` and `CoreDNS`.
  - `traefik` disabled so host ports 80/443 (for example Tailscale Serve) remain free.
  - Kernel modules (`overlay`, `br_netfilter`) and sysctls configured under `/etc/modules-load.d/yaap-k3s.conf` and `/etc/sysctl.d/99-yaap-k3s.conf`.
  - If `ufw` is active, adds local pod/service CIDR rules (`10.42.0.0/16`, `10.43.0.0/16`) without exposing port `6443` externally.
  - Copies kubeconfig to `~/.kube/config` with `0600` permissions owned by your user.
- **Agent Sandbox** ([scripts/setup-agent-sandbox.sh](../scripts/setup-agent-sandbox.sh)):
  - Installs the pinned `sandbox-with-extensions.yaml` manifest after verifying its SHA256 checksum (`Sandbox`, `SandboxTemplate`, `SandboxClaim`, and `SandboxWarmPool` CRDs + `agent-sandbox-controller` in `agent-sandbox-system`).
  - Creates the `yaap-sandboxes` namespace and applies the starter [dev-workspace SandboxTemplate](../infra/agent-sandbox/examples/dev-sandbox-template.yaml) with a retained `/work` PVC.

## Quickstart

Run the full idempotent setup and smoke test:

```bash
./scripts/setup.sh
```

Or run individual stages:

```bash
./scripts/install-tools.sh
./scripts/setup-k3s.sh
./scripts/setup-agent-sandbox.sh
./scripts/verify-setup.sh
```

## Experimenting with Agent Sandbox

Create a `SandboxWarmPool` backed by the pre-installed `dev-workspace` template and claim a sandbox from it:

```bash
kubectl -n yaap-sandboxes apply -f - <<'EOF'
apiVersion: extensions.agents.x-k8s.io/v1beta1
kind: SandboxWarmPool
metadata:
  name: dev-workspace-pool
spec:
  replicas: 1
  sandboxTemplateRef:
    name: dev-workspace
---
apiVersion: extensions.agents.x-k8s.io/v1beta1
kind: SandboxClaim
metadata:
  name: my-first-workspace
spec:
  warmPoolRef:
    name: dev-workspace-pool
EOF

kubectl -n yaap-sandboxes get sandboxwarmpools,sandboxclaims,sandboxes,pods,pvc -o wide
```

Wait for the claim and open a shell in its assigned sandbox. A prewarmed sandbox keeps its pool-generated name.

```bash
kubectl -n yaap-sandboxes wait sandboxclaim/my-first-workspace --for=condition=Ready --timeout=180s
sandbox="$(kubectl -n yaap-sandboxes get sandboxclaim my-first-workspace -o jsonpath='{.status.sandbox.name}')"
kubectl -n yaap-sandboxes exec -it "$sandbox" -c workspace -- sh
```

Pause and resume a direct `Sandbox` while keeping `/work` intact:

```bash
kubectl -n yaap-sandboxes apply -f infra/agent-sandbox/examples/smoke-sandbox.yaml
kubectl -n yaap-sandboxes wait sandbox/smoke-workspace --for=condition=Ready --timeout=180s
kubectl -n yaap-sandboxes patch sandbox smoke-workspace --type=merge -p '{"spec":{"operatingMode":"Suspended"}}'
kubectl -n yaap-sandboxes wait pod/smoke-workspace --for=delete --timeout=120s
kubectl -n yaap-sandboxes patch sandbox smoke-workspace --type=merge -p '{"spec":{"operatingMode":"Running"}}'
kubectl -n yaap-sandboxes wait sandbox/smoke-workspace --for=condition=Ready --timeout=180s
```

## Teardown

Remove k3s, its system configuration, UFW rules, and local kubeconfig:

```bash
./scripts/teardown-k3s.sh
```
