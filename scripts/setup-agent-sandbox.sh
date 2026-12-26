#!/usr/bin/env bash
set -euo pipefail

# shellcheck source=lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

require_cmd curl
require_cmd kubectl
require_cmd sha256sum

ensure_kubeconfig

install_agent_sandbox() {
  local tmpdir manifest
  tmpdir="$(mktemp -d)"
  trap 'rm -rf "${tmpdir}"' RETURN
  manifest="${tmpdir}/sandbox-with-extensions.yaml"

  log "Downloading agent-sandbox ${AGENT_SANDBOX_VERSION} (core + extensions)..."
  curl -fsSL "${AGENT_SANDBOX_MANIFEST_URL}" -o "${manifest}"

  log "Verifying manifest SHA256 checksum..."
  printf '%s  %s\n' "${AGENT_SANDBOX_MANIFEST_SHA256}" "${manifest}" | sha256sum -c -

  log "Applying agent-sandbox manifests (server-side apply)..."
  kubectl apply --server-side --force-conflicts -f "${manifest}"

  log "Waiting for Agent Sandbox CRDs to be Established..."
  local crd
  for crd in \
    sandboxes.agents.x-k8s.io \
    sandboxtemplates.extensions.agents.x-k8s.io \
    sandboxclaims.extensions.agents.x-k8s.io \
    sandboxwarmpools.extensions.agents.x-k8s.io; do
    kubectl wait --for=condition=Established "crd/${crd}" --timeout=120s
  done

  log "Waiting for agent-sandbox-controller rollout..."
  kubectl -n agent-sandbox-system rollout status deployment/agent-sandbox-controller --timeout=180s
}

install_default_namespace_and_template() {
  log "Ensuring experiment namespace '${YAAP_SANDBOX_NAMESPACE}' and starter SandboxTemplate..."
  kubectl create namespace "${YAAP_SANDBOX_NAMESPACE}" --dry-run=client -o yaml | kubectl apply -f -
  kubectl apply -f "${REPO_ROOT}/infra/agent-sandbox/examples/dev-sandbox-template.yaml"
}

main() {
  install_agent_sandbox
  install_default_namespace_and_template

  log "Agent Sandbox installation complete:"
  kubectl -n agent-sandbox-system get pods -o wide
  kubectl -n "${YAAP_SANDBOX_NAMESPACE}" get sandboxtemplates -o wide
}

main "$@"
