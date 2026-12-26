# k3s lab

Use a disposable cluster. The operator can create and exec into Pods in the worker namespace. Give it a dedicated namespace with no other workloads or Secrets. Start with a trusted repository. A Kubernetes namespace alone is insufficient isolation for hostile code.

## Fastest live path

The hub can use a developer's existing kubectl context. The standard Python image includes git. The worker is a small zipapp sent over stdin. The demo creates and retires its own Pods.

```sh
kubectl apply -f deploy/namespaces.yaml
uv run python -m yaap.demo --driver k3s --namespace yaap-workers
kubectl -n yaap-workers get pods
```

For a persistent operator session use `uv run yaap serve --driver k3s --namespace yaap-workers`. Use a dedicated state directory per driver, cluster, repository and namespace. Keep that configuration stable across restarts. Without the policies in hub.yaml the namespace only enforces the restricted Pod security profile. Verify network enforcement on your CNI.

## In-cluster control plane

```sh
docker build -f deploy/Hub.Dockerfile -t yaap-hub:dev .
docker build -f deploy/Workspace.Dockerfile -t yaap-worker:dev .
# A single node with k3s containerd
docker save yaap-hub:dev yaap-worker:dev | sudo k3s ctr images import -
./deploy/smoke.sh yaap-hub:dev
```

The smoke script creates two uniquely named namespaces, runs peer review through the in-cluster hub, restarts the Deployment during an escalation, verifies PVC recovery and removes both namespaces. For multiple nodes, use a private registry and pin an immutable image digest. The CLI image is optional and large. Review third-party distribution terms before publishing images. For a persistent deployment after loading the images run

```sh
kubectl apply -f deploy/namespaces.yaml
kubectl apply -f deploy/hub.yaml
kubectl -n yaap-system rollout status deploy/yaap
kubectl -n yaap-system exec deploy/yaap -- /app/.venv/bin/yaap --state /data run --program head 'Fix billing'
kubectl -n yaap-system exec deploy/yaap -- /app/.venv/bin/yaap --state /data agents
```

The hub generates a private token on its PVC. Prefer the in-container CLI or a loopback port forward with an authenticated client. Keep the Service private. The sample denies ingress and worker egress, including DNS. The kubelet exec channel needs no workload egress. For live inference configure narrowly allowed DNS and provider gateway traffic. Never expose this HTTP API directly to the internet.

The hub uses one writer, a Recreate deployment and one ReadWriteOnce volume. Use local POSIX locking and SQLite-compatible storage. Back up with SQLite's backup API. A local-path PVC ties recovery to its node. Coordinate shutdown before changing storage. A worker has an emptyDir. Commit or export changes before retiring it. Retire all runs before removing the hub. Removing the PVC destroys all traces and pending waits.

## Provider and isolation switches

- The default hub loads only mock. Add `--image yaap-worker:dev --providers /app/providers.json` to the Deployment args for the tool image. The image includes Claude and Codex ACP packages with their runtime dependencies, Gemini CLI and OpenCode. The hub never copies its HOME, environment keys or kubeconfig into a worker. An authenticated runtime requires independent provisioning. A dedicated CLI account may sign in inside its own Pod where provider terms allow. This is ephemeral and every agent in that Pod shares a trust boundary.
- In API mode prefer scoped gateway credentials with quotas, short expiry and provider keys retained in the gateway. A gateway such as LiteLLM is optional. Configure provider-specific base URLs and client auth in a trusted worker profile. There is no credential broker here. Avoid mounting one developer's writable OAuth store in multiple Pods. Never put key material into argv, manifests, prompts or git.
- Install the runtime handler on every eligible node and verify `kubectl get runtimeclass`. Add `--runtime-class gvisor` or `--runtime-class kata` with your actual class name. This sets spec.runtimeClassName on direct Pods. For the optional template put runtimeClassName in spec.podTemplate.spec. No implicit fallback. gVisor is a sandboxed kernel and Kata can run a VM. Neither was exercised locally.
- Optional Agent Sandbox trial with the v1beta1 extensions installed. Apply `deploy/sandbox.yaml` then `deploy/claim.yaml`, wait for the claim's Ready condition and inspect status.sandbox. Delete the claim then the pool and template after testing. The active driver uses direct Pods. A pool keeps extra idle compute alive.
