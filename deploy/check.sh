#!/usr/bin/env bash
# Looks at this machine and reports whether and how Balarm would be installed. Changes nothing.
# Usage: sudo deploy/check.sh [DOMAIN]
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
require_root
survey "${1:-}"
if report "${1:-}"; then
  say ""
  say "Nothing was changed. To install: sudo $DEPLOY_DIR/install.sh ${1:-DOMAIN}"
else
  say ""
  say "Nothing was changed. Fix the [stop] items above before installing."
  exit 1
fi
