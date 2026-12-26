#!/usr/bin/env bash
set -euo pipefail

# shellcheck source=lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

require_cmd curl

install_arch_packages() {
  local missing=()
  command -v kubectl >/dev/null 2>&1 || missing+=(kubectl)
  command -v helm >/dev/null 2>&1 || missing+=(helm)
  command -v jq >/dev/null 2>&1 || missing+=(jq)

  if [[ "${#missing[@]}" -eq 0 ]]; then
    log "CLI tools already installed (kubectl, helm, jq)."
    return 0
  fi

  log "Installing missing packages via pacman: ${missing[*]}"
  run_sudo pacman -S --needed --noconfirm "${missing[@]}"
}

install_generic_linux_tools() {
  local arch
  case "$(uname -m)" in
    x86_64) arch="amd64" ;;
    aarch64|arm64) arch="arm64" ;;
    *) die "Unsupported architecture: $(uname -m)" ;;
  esac

  local tmpdir
  tmpdir="$(mktemp -d)"
  trap 'rm -rf "${tmpdir}"' RETURN

  if ! command -v kubectl >/dev/null 2>&1; then
    log "Installing kubectl ${KUBECTL_FALLBACK_VERSION} (${arch})..."
    curl -fsSL "https://dl.k8s.io/release/${KUBECTL_FALLBACK_VERSION}/bin/linux/${arch}/kubectl" -o "${tmpdir}/kubectl"
    curl -fsSL "https://dl.k8s.io/release/${KUBECTL_FALLBACK_VERSION}/bin/linux/${arch}/kubectl.sha256" -o "${tmpdir}/kubectl.sha256"
    printf '%s  %s\n' "$(cat "${tmpdir}/kubectl.sha256")" "${tmpdir}/kubectl" | sha256sum -c -
    run_sudo install -m 0755 "${tmpdir}/kubectl" /usr/local/bin/kubectl
  fi

  if ! command -v helm >/dev/null 2>&1; then
    log "Installing helm ${HELM_FALLBACK_VERSION} (${arch})..."
    curl -fsSL "https://get.helm.sh/helm-${HELM_FALLBACK_VERSION}-linux-${arch}.tar.gz" -o "${tmpdir}/helm.tar.gz"
    tar -xzf "${tmpdir}/helm.tar.gz" -C "${tmpdir}"
    run_sudo install -m 0755 "${tmpdir}/linux-${arch}/helm" /usr/local/bin/helm
  fi
}

main() {
  if command -v pacman >/dev/null 2>&1; then
    install_arch_packages
  else
    install_generic_linux_tools
  fi

  log "Installed tool versions:"
  kubectl version --client --output=yaml | grep -E 'gitVersion:' || true
  helm version --short || true
}

main "$@"
