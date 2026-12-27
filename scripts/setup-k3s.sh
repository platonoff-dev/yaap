#!/usr/bin/env bash
set -euo pipefail

# shellcheck source=lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

require_cmd curl
require_cmd systemctl

configure_kernel() {
  local tmpdir
  tmpdir="$(mktemp -d)"
  register_tmpdir "${tmpdir}"

  cat > "${tmpdir}/yaap-k3s.conf" <<'EOF'
overlay
br_netfilter
EOF
  run_sudo install -D -m 0644 "${tmpdir}/yaap-k3s.conf" /etc/modules-load.d/yaap-k3s.conf
  run_sudo modprobe overlay
  run_sudo modprobe br_netfilter

  cat > "${tmpdir}/99-yaap-k3s.conf" <<'EOF'
net.ipv4.ip_forward = 1
net.bridge.bridge-nf-call-iptables = 1
net.bridge.bridge-nf-call-ip6tables = 1
EOF
  run_sudo install -D -m 0644 "${tmpdir}/99-yaap-k3s.conf" /etc/sysctl.d/99-yaap-k3s.conf
  run_sudo sysctl --system >/dev/null
}

configure_ufw_if_active() {
  if ! command -v ufw >/dev/null 2>&1; then
    return 0
  fi

  if ! run_sudo ufw status | grep -q '^Status: active'; then
    log "UFW is inactive; skipping firewall rules."
    return 0
  fi

  log "UFW is active; ensuring local k3s pod/service CIDR rules exist..."
  # Allow pod and service traffic to reach local node services (apiserver, DNS, kubelet)
  # without exposing port 6443 externally on LAN interfaces.
  run_sudo ufw allow from 10.42.0.0/16 to any comment 'yaap-k3s-pods' >/dev/null
  run_sudo ufw allow from 10.43.0.0/16 to any comment 'yaap-k3s-services' >/dev/null
  run_sudo ufw route allow from 10.42.0.0/16 to any comment 'yaap-k3s-pod-egress' >/dev/null
  run_sudo ufw route allow from any to 10.42.0.0/16 comment 'yaap-k3s-pod-ingress' >/dev/null
  run_sudo ufw route allow from 10.42.0.0/16 to 10.43.0.0/16 comment 'yaap-k3s-pod-to-svc' >/dev/null
}

K3S_CONFIG_CHANGED=0

install_k3s_config() {
  local src="${REPO_ROOT}/infra/k3s/config.yaml"
  local dst="/etc/rancher/k3s/config.yaml"
  K3S_CONFIG_CHANGED=0

  if ! run_sudo test -f "${dst}" || ! run_sudo cmp -s "${src}" "${dst}"; then
    log "Installing k3s configuration to ${dst}..."
    run_sudo install -D -m 0644 "${src}" "${dst}"
    K3S_CONFIG_CHANGED=1
  else
    log "k3s configuration at ${dst} is already up to date."
  fi
}

install_k3s() {
  local config_changed="$1"
  local installed_version=""

  if command -v k3s >/dev/null 2>&1; then
    installed_version="$(k3s --version 2>/dev/null | awk 'NR==1 {print $3}')"
  fi

  if [[ "${installed_version}" == "${K3S_VERSION}" ]]; then
    log "k3s ${K3S_VERSION} is already installed."
    if [[ "${config_changed}" -eq 1 ]]; then
      log "Restarting k3s service to pick up config changes..."
      run_sudo systemctl restart k3s
    elif ! systemctl is-active --quiet k3s; then
      log "Starting k3s service..."
      run_sudo systemctl start k3s
    fi
    return 0
  fi

  local tmpdir
  tmpdir="$(mktemp -d)"
  register_tmpdir "${tmpdir}"

  log "Downloading k3s installer and installing k3s ${K3S_VERSION}..."
  curl -fsSL https://get.k3s.io -o "${tmpdir}/install-k3s.sh"
  chmod 0755 "${tmpdir}/install-k3s.sh"
  run_sudo env \
    INSTALL_K3S_VERSION="${K3S_VERSION}" \
    INSTALL_K3S_EXEC="server" \
    "${tmpdir}/install-k3s.sh"
}

setup_user_kubeconfig() {
  local target_user target_group kube_dir kube_file
  target_user="$(id -un)"
  target_group="$(id -gn)"
  kube_dir="${HOME}/.kube"
  kube_file="${kube_dir}/config"

  mkdir -p "${kube_dir}"
  chmod 0700 "${kube_dir}"

  if [[ -f "${kube_file}" ]] && ! grep -q 'server: https://127.0.0.1:6443' "${kube_file}"; then
    local backup
    backup="${kube_file}.bak.$(date +%Y%m%d%H%M%S)"
    warn "Backing up existing ${kube_file} to ${backup}"
    cp "${kube_file}" "${backup}"
  fi

  log "Writing user-owned kubeconfig to ${kube_file}..."
  run_sudo install -o "${target_user}" -g "${target_group}" -m 0600 /etc/rancher/k3s/k3s.yaml "${kube_file}"
  export KUBECONFIG="${kube_file}"
}

wait_for_cluster() {
  ensure_kubeconfig
  log "Waiting for k3s API server and node readiness..."

  local attempt
  for attempt in $(seq 1 60); do
    if [[ -n "$(kubectl get nodes -o name 2>/dev/null || true)" ]]; then
      break
    fi
    if [[ "${attempt}" -eq 60 ]]; then
      die "Timed out waiting for k3s API server and node registration"
    fi
    sleep 2
  done

  kubectl wait --for=condition=Ready node --all --timeout=180s

  local deploy
  for deploy in coredns local-path-provisioner; do
    for attempt in $(seq 1 60); do
      if kubectl -n kube-system get "deployment/${deploy}" >/dev/null 2>&1; then
        break
      fi
      if [[ "${attempt}" -eq 60 ]]; then
        die "Timed out waiting for kube-system deployment/${deploy} to be created"
      fi
      sleep 2
    done
    kubectl -n kube-system rollout status "deployment/${deploy}" --timeout=180s
  done

  log "k3s cluster is Ready:"
  kubectl get nodes -o wide
}

main() {
  configure_kernel
  configure_ufw_if_active
  install_k3s_config
  install_k3s "${K3S_CONFIG_CHANGED}"
  setup_user_kubeconfig
  wait_for_cluster
}

main "$@"
