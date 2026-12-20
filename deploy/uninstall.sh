#!/usr/bin/env bash
# Removes Balarm from this machine and takes its site out of the web server again. Keeps the
# database, backups and settings unless --purge is given. Asks before changing anything.
# Usage: sudo deploy/uninstall.sh [--purge] [--yes]
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
require_root

PURGE=0; YES=0
for arg in "$@"; do
  case $arg in
    --purge) PURGE=1 ;;
    --yes) YES=1 ;;
    *) die "unknown option: $arg" ;;
  esac
done
DOMAIN=""; WEB=""; CADDY_ADDED=0
if [ -f "$INSTALL_CONF" ]; then
  DOMAIN=$(sed -n 's/^DOMAIN=//p' "$INSTALL_CONF")
  WEB=$(sed -n 's/^WEB=//p' "$INSTALL_CONF")
  CADDY_ADDED=$(sed -n 's/^CADDY_ADDED=//p' "$INSTALL_CONF")
fi

say "This removes:"
say "  - the services balarm.service and balarm-maintenance.timer"
say "  - $VENV, $WWW and /usr/local/bin/balarm-admin"
case $WEB in
  caddy | none) say "  - Balarm's site from Caddy ($CADDY_SITE and its import line), with a graceful reload" ;;
  nginx) say "  - Balarm's site file from nginx, with a graceful reload" ;;
esac
if [ "$PURGE" = 1 ]; then say "  - ALL DATA: the database and backups in $STATE, settings and the Firebase key in $ETC, the user 'balarm'"
else say "Kept: the database and backups in $STATE, settings in $ETC (add --purge to delete them too)"; fi
if [ "$YES" != 1 ]; then
  read -r -p "Go ahead? [y/N] " answer
  [[ $answer == [yY]* ]] || die "stopped; nothing was changed"
fi

systemctl disable --now --quiet balarm.service balarm-maintenance.timer 2> /dev/null || true
rm -f "$UNITS/balarm.service" "$UNITS/balarm-maintenance.service" "$UNITS/balarm-maintenance.timer"
systemctl daemon-reload
systemctl reset-failed balarm.service balarm-maintenance.service 2> /dev/null || true

case $WEB in
  caddy | none)
    if [ -f "$CADDY_MAIN" ] && grep -qxF "$CADDY_IMPORT" "$CADDY_MAIN"; then
      cp -p "$CADDY_MAIN" "$CADDY_MAIN.balarm-rollback"
      # Drop Balarm's two lines and the blank lines they leave at the end of the file.
      grep -vxF -e "$CADDY_IMPORT" -e "# Balarm (remove with deploy/uninstall.sh)" "$CADDY_MAIN.balarm-rollback" \
        | awk '{ line[NR] = $0 } END { n = NR; while (n > 0 && line[n] ~ /^[[:space:]]*$/) n--; for (i = 1; i <= n; i++) print line[i] }' \
        > "$CADDY_MAIN"
      if [ "$CADDY_ADDED" = 1 ] && [ -f "$CADDY_MAIN.before-balarm" ] && ! grep -qv '^\s*\(#.*\)\?$' "$CADDY_MAIN"; then
        cp -p "$CADDY_MAIN.before-balarm" "$CADDY_MAIN"  # nothing else was added: back to the package's file
      fi
      if systemctl is-active --quiet caddy && ! caddy validate --adapter caddyfile --config "$CADDY_MAIN" > /dev/null 2>&1; then
        mv "$CADDY_MAIN.balarm-rollback" "$CADDY_MAIN"
        die "Caddy rejected its configuration without Balarm's site; it was left as it was. Remove the line '$CADDY_IMPORT' by hand."
      fi
      rm -f "$CADDY_MAIN.balarm-rollback" "$CADDY_SITE"
      if cmp -s "$CADDY_MAIN" "$CADDY_MAIN.before-balarm"; then rm -f "$CADDY_MAIN.before-balarm"; fi
      systemctl is-active --quiet caddy && systemctl reload caddy
      ok "Balarm's site was removed from Caddy"
      [ "$CADDY_ADDED" = 1 ] && say "Caddy was installed for Balarm. If nothing else uses it: sudo apt-get remove caddy"
    fi
    ;;
  nginx)
    rm -f /etc/nginx/sites-enabled/balarm.conf /etc/nginx/sites-available/balarm.conf /etc/nginx/conf.d/balarm.conf
    if nginx -t 2> /dev/null; then systemctl reload nginx; ok "Balarm's site was removed from nginx"
    else warn "nginx -t reports a problem unrelated to Balarm; nginx was not reloaded"; fi
    [ -n "$DOMAIN" ] && [ -d "/etc/letsencrypt/live/$DOMAIN" ] && say "The certificate for $DOMAIN is still there; to delete it: sudo certbot delete --cert-name $DOMAIN"
    ;;
esac

rm -rf "$VENV" "$WWW" /usr/local/bin/balarm-admin
rmdir /opt/balarm /srv/balarm 2> /dev/null || true
if [ "$PURGE" = 1 ]; then
  rm -rf "$STATE" "$ETC"
  userdel balarm 2> /dev/null || true
else
  rm -f "$INSTALL_CONF"
fi
say "Balarm was removed. The code checkout at $SRC was left in place."
