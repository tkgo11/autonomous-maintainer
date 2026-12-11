#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(CDPATH='' cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
# CI lints the wrapper without following sourced files.
# shellcheck disable=SC1091 source=scripts/installer_common.sh
source "$SCRIPT_DIR/scripts/installer_common.sh"
run_installer uninstall "$@"
