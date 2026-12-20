#!/usr/bin/env bash
# Updates Balarm to the newest code of the branch this checkout follows, then reinstalls in place
# (only Balarm restarts, for a couple of seconds). Usage: sudo deploy/update.sh
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
require_root
[ -f "$INSTALL_CONF" ] || die "Balarm is not installed here yet; run install.sh first"
DOMAIN=$(sed -n 's/^DOMAIN=//p' "$INSTALL_CONF")

before=$(git -C "$SRC" rev-parse --short HEAD)
git -C "$SRC" pull --ff-only --quiet
after=$(git -C "$SRC" rev-parse --short HEAD)
if [ "$before" = "$after" ]; then say "Already at the newest code ($after); reinstalling anyway."
else say "Updated the code: $before -> $after"; fi
# Run the (possibly new) installer from the updated checkout.
exec "$SRC/deploy/install.sh" "$DOMAIN" --yes
