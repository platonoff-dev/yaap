#!/usr/bin/env bash
set -euo pipefail

# shellcheck source=lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

main() {
  if [[ -x /usr/local/bin/k3s-uninstall.sh ]]; then
    log "Running /usr/local/bin/k3s-uninstall.sh..."
    run_sudo /usr/local/bin/k3s-uninstall.sh
  else
    warn "/usr/local/bin/k3s-uninstall.sh not found; k3s may already be uninstalled."
  fi

  run_sudo rm -f /etc/rancher/k3s/config.yaml
  run_sudo rm -f /etc/modules-load.d/yaap-k3s.conf
  run_sudo rm -f /etc/sysctl.d/99-yaap-k3s.conf

  if [[ -f "${HOME}/.kube/config" ]] && grep -q 'server: https://127.0.0.1:6443' "${HOME}/.kube/config"; then
    log "Removing local k3s kubeconfig at ${HOME}/.kube/config..."
    rm -f "${HOME}/.kube/config"
  fi

  if command -v ufw >/dev/null 2>&1 && run_sudo ufw status | grep -q '^Status: active'; then
    log "Removing yaap-k3s UFW rules (if present)..."
    run_sudo ufw delete allow from 10.42.0.0/16 to any >/dev/null 2>&1 || true
    run_sudo ufw delete allow from 10.43.0.0/16 to any >/dev/null 2>&1 || true
    run_sudo ufw route delete allow from 10.42.0.0/16 to any >/dev/null 2>&1 || true
    run_sudo ufw route delete allow from any to 10.42.0.0/16 >/dev/null 2>&1 || true
    run_sudo ufw route delete allow from 10.42.0.0/16 to 10.43.0.0/16 >/dev/null 2>&1 || true
  fi

  log "k3s teardown complete."
}

main "$@"
