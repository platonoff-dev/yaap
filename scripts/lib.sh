#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# shellcheck source=../infra/versions.env
source "${REPO_ROOT}/infra/versions.env"

log() {
  printf '[yaap] %s\n' "$*"
}

warn() {
  printf '[yaap][warn] %s\n' "$*" >&2
}

die() {
  printf '[yaap][error] %s\n' "$*" >&2
  exit 1
}

require_cmd() {
  local cmd="$1"
  command -v "${cmd}" >/dev/null 2>&1 || die "Required command not found: ${cmd}"
}

# Run a command with root privileges.
# Supports interactive sudo as well as non-interactive execution when
# SUDO_PASSWORD_FILE points to a file containing the sudo password.
run_sudo() {
  if [[ "${EUID}" -eq 0 ]]; then
    "$@"
  elif sudo -n true 2>/dev/null; then
    sudo -n "$@"
  elif [[ -n "${SUDO_PASSWORD_FILE:-}" && -r "${SUDO_PASSWORD_FILE}" ]]; then
    if awk 'NR==1 { print; exit }' "${SUDO_PASSWORD_FILE}" | sudo -S -p '' -v 2>/dev/null && sudo -n true 2>/dev/null; then
      sudo -n "$@"
    else
      awk 'NR==1 { print; exit }' "${SUDO_PASSWORD_FILE}" | sudo -S -p '' "$@"
    fi
  else
    sudo "$@"
  fi
}

ensure_kubeconfig() {
  if [[ -z "${KUBECONFIG:-}" && -r "${HOME}/.kube/config" ]]; then
    export KUBECONFIG="${HOME}/.kube/config"
  fi
}

_YAAP_TMPDIRS=()

_cleanup_tmpdirs() {
  local dir
  for dir in "${_YAAP_TMPDIRS[@]+"${_YAAP_TMPDIRS[@]}"}"; do
    [[ -n "${dir}" ]] && rm -rf "${dir}"
  done
}

register_tmpdir() {
  _YAAP_TMPDIRS+=("$1")
  trap _cleanup_tmpdirs EXIT
}
