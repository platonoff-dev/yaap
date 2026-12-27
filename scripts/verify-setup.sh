#!/usr/bin/env bash
set -euo pipefail

# shellcheck source=lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

require_cmd kubectl
ensure_kubeconfig

SMOKE_NS="yaap-smoke-test"
SMOKE_NAME="smoke-workspace"

cleanup() {
  kubectl delete namespace "${SMOKE_NS}" --ignore-not-found --wait=false >/dev/null 2>&1 || true
}

main() {
  log "Checking k3s node status..."
  kubectl wait --for=condition=Ready node --all --timeout=60s

  log "Checking default StorageClass..."
  kubectl get storageclass local-path >/dev/null

  log "Checking agent-sandbox-controller..."
  kubectl -n agent-sandbox-system rollout status deployment/agent-sandbox-controller --timeout=60s

  log "Running end-to-end Sandbox lifecycle smoke test in namespace '${SMOKE_NS}'..."
  trap cleanup EXIT
  kubectl delete namespace "${SMOKE_NS}" --ignore-not-found --wait=true >/dev/null 2>&1 || true
  kubectl create namespace "${SMOKE_NS}"

  kubectl -n "${SMOKE_NS}" apply -f "${REPO_ROOT}/infra/agent-sandbox/examples/smoke-sandbox.yaml"
  kubectl -n "${SMOKE_NS}" wait --for=condition=Ready "sandbox/${SMOKE_NAME}" --timeout=180s

  local pod_name
  pod_name="$(kubectl -n "${SMOKE_NS}" get sandbox "${SMOKE_NAME}" -o jsonpath='{.metadata.annotations.agents\.x-k8s\.io/pod-name}')"
  if [[ -z "${pod_name}" ]]; then
    pod_name="${SMOKE_NAME}"
  fi

  log "Writing marker file inside Sandbox pod '${pod_name}' and checking DNS..."
  kubectl -n "${SMOKE_NS}" exec "${pod_name}" -c workspace -- sh -c 'echo "yaap-persisted-ok" > /work/marker.txt && nslookup kubernetes.default.svc.cluster.local >/dev/null'

  log "Pausing Sandbox (operatingMode=Suspended) while preserving PVC..."
  kubectl -n "${SMOKE_NS}" patch sandbox "${SMOKE_NAME}" --type=merge -p '{"spec":{"operatingMode":"Suspended"}}'
  kubectl -n "${SMOKE_NS}" wait --for=delete "pod/${pod_name}" --timeout=120s

  log "Resuming Sandbox (operatingMode=Running) and verifying /work persistence..."
  kubectl -n "${SMOKE_NS}" patch sandbox "${SMOKE_NAME}" --type=merge -p '{"spec":{"operatingMode":"Running"}}'
  kubectl -n "${SMOKE_NS}" wait --for=condition=Ready "sandbox/${SMOKE_NAME}" --timeout=180s

  local marker
  marker="$(kubectl -n "${SMOKE_NS}" exec "${pod_name}" -c workspace -- cat /work/marker.txt)"
  [[ "${marker}" == "yaap-persisted-ok" ]] || die "Expected persisted marker 'yaap-persisted-ok', got '${marker}'"
  log "Verified /work marker persisted across pause/resume: ${marker}"

  log "Deleting smoke Sandbox and verifying cleanup..."
  kubectl -n "${SMOKE_NS}" delete sandbox "${SMOKE_NAME}" --wait=true --timeout=120s
  kubectl delete namespace "${SMOKE_NS}" --wait=true --timeout=120s
  trap - EXIT

  log "All verification checks passed!"
}

main "$@"
