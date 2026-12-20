#!/usr/bin/env bash
# Puts an app file on the download page. Usage: sudo deploy/publish-apk.sh path/to/balarm.apk [VERSION]
# The version defaults to the part of the file name after "balarm-" (balarm-1.2.0.apk -> 1.2.0).
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
require_root
apk=${1:-}; [ -f "$apk" ] || die "usage: sudo $0 path/to/balarm.apk [VERSION]"
[ "$(head -c 2 "$apk")" = PK ] || die "$apk is not an app file"
version=${2:-$(basename "$apk" .apk | sed -n 's/^balarm-//p')}
version=${version:-unknown}
[[ $version =~ ^[A-Za-z0-9._+-]+$ ]] || die "unusable version: $version"
[ -d "$WWW/download" ] || die "install Balarm first (install.sh)"

sha=$(sha256sum "$apk" | cut -d' ' -f1)
bytes=$(stat -c %s "$apk")
install -m 0644 "$apk" "$WWW/download/balarm.apk.new"
mv "$WWW/download/balarm.apk.new" "$WWW/download/balarm.apk"
printf '{"version": "%s", "published": "%s", "bytes": %s, "sha256": "%s"}\n' \
  "$version" "$(date -u +%Y-%m-%d)" "$bytes" "$sha" > "$WWW/download/balarm.json"
chmod 0644 "$WWW/download/balarm.json"
say "Published version $version ($bytes bytes, SHA-256 $sha)"
