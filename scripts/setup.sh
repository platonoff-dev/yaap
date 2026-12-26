#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

"${SCRIPT_DIR}/install-tools.sh"
"${SCRIPT_DIR}/setup-k3s.sh"
"${SCRIPT_DIR}/setup-agent-sandbox.sh"
"${SCRIPT_DIR}/verify-setup.sh"
