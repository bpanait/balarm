#!/usr/bin/env bash
# Installs or updates Balarm on this machine, next to whatever else runs here. It shows its plan
# and asks before changing anything (deploy/check.sh only looks). Running it again updates in place.
#
#   sudo deploy/install.sh DOMAIN [--yes]
#
# Never done: upgrading other packages, changing the firewall, restarting other services, or
# editing another site's configuration. A web server already on ports 80/443 gets one more site,
# checked before a graceful reload and put back as it was if the check fails.
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
require_root

DOMAIN=""; YES=0
for arg in "$@"; do
  case $arg in
    --yes) YES=1 ;;
    -*) die "unknown option: $arg" ;;
    *) DOMAIN=$arg ;;
  esac
done
[ -n "$DOMAIN" ] || die "usage: sudo $0 DOMAIN   (for example balarm.example.com)"
[[ $DOMAIN =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ && $DOMAIN == *.* ]] || die "not a domain name: $DOMAIN"
[ -f "$SRC/backend/pyproject.toml" ] || die "cannot find the Balarm backend at $SRC/backend"
KEY=$ETC/fcm-service-account.json

survey "$DOMAIN"
CADDY_ADDED=0
if [ -f "$INSTALL_CONF" ]; then CADDY_ADDED=$(sed -n 's/^CADDY_ADDED=//p' "$INSTALL_CONF"); fi
CADDY_ADDED=${CADDY_ADDED:-0}
report "$DOMAIN" || die "fix the [stop] items above first; nothing was changed"

# ---------------------------------------------------------------- plan

PACKAGES=()
[ "$VENV_OK" = 1 ] || PACKAGES+=(python3-venv)
[ "$WEB" = none ] && PACKAGES+=(caddy)
[ "$WEB" = nginx ] && ! command -v certbot > /dev/null && PACKAGES+=(certbot)

say ""
say "Plan (nothing has been changed yet):"
plan() { say "  - $*"; }
[ ${#PACKAGES[@]} -gt 0 ] && plan "install ${PACKAGES[*]} with apt; stops instead if that would upgrade anything already installed"
id balarm > /dev/null 2>&1 || plan "create the system user 'balarm' (cannot log in)"
plan "install the Balarm server into its own Python environment, $VENV"
plan "settings in $ETC, data and nightly backups in $STATE, web pages in $WWW"
plan "systemd: balarm.service on 127.0.0.1:$PORT (capped at 192 MB, lower CPU priority than other services) and a nightly backup timer"
case $WEB in
  caddy | none) plan "add $CADDY_SITE and one import line to $CADDY_MAIN, check the configuration, reload Caddy gracefully (a free Let's Encrypt certificate for $DOMAIN, under their terms)" ;;
  nginx) plan "add a site file for $DOMAIN to nginx, check with nginx -t, reload gracefully; a free Let's Encrypt certificate via certbot (you agree to their terms)" ;;
  unsupported) plan "no web server changes: add the forwarding printed at the end by hand" ;;
esac
plan "no firewall changes, no other services restarted, no other packages upgraded"
if [ "$YES" != 1 ]; then
  read -r -p "Go ahead? [y/N] " answer
  [[ $answer == [yY]* ]] || die "stopped; nothing was changed"
fi

# ---------------------------------------------------------------- packages (first, so a refusal changes nothing)

if [ ${#PACKAGES[@]} -gt 0 ]; then
  say "Installing ${PACKAGES[*]}"
  DEBIAN_FRONTEND=noninteractive apt-get update -qq
  # "Inst name [installed version] (new version)" marks an upgrade of something already installed.
  upgrades=$(apt-get install -s --no-install-recommends "${PACKAGES[@]}" | awk '/^Inst / && $3 ~ /^\[/ { print $2 }' | paste -sd' ' -)
  if [ -n "$upgrades" ]; then
    die "installing ${PACKAGES[*]} would also upgrade: $upgrades. Other programs may use those, so nothing was changed. They are usually security updates; apply them when it suits you (sudo apt-get install --only-upgrade $upgrades) and run this again."
  fi
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends "${PACKAGES[@]}" > /dev/null
  [[ " ${PACKAGES[*]} " == *" caddy "* ]] && CADDY_ADDED=1
fi

# ---------------------------------------------------------------- Balarm itself

id balarm > /dev/null 2>&1 || useradd --system --home-dir "$STATE" --no-create-home --shell /usr/sbin/nologin balarm
install -d -m 0750 -o root -g balarm "$ETC"
install -d -m 0750 -o balarm -g balarm "$STATE"
install -d -m 0755 /opt/balarm /srv/balarm "$WWW" "$WWW/download"

write_install_conf() {
  printf 'DOMAIN=%s\nWEB=%s\nCADDY_ADDED=%s\nSRC=%s\n' "$DOMAIN" "$WEB" "$CADDY_ADDED" "$SRC" > "$INSTALL_CONF"
}
write_install_conf  # early, so uninstall.sh knows what to undo even if a later step fails

say "Installing the Balarm server (a minute or two at low priority)"
[ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
pip_quiet() { nice -n 10 "$VENV/bin/pip" install -q --no-cache-dir --disable-pip-version-check "$@"; }
pip_quiet "$SRC/backend"
pip_quiet --no-deps --force-reinstall "$SRC/backend"  # same version number, newer code

if [ ! -f "$ETC/balarm.env" ]; then
  render "$DEPLOY_DIR/balarm.env.template" > "$ETC/balarm.env"
fi
sed -i "s|^BALARM_PUBLIC_URL=.*|BALARM_PUBLIC_URL=https://$DOMAIN|" "$ETC/balarm.env"
chown root:balarm "$ETC/balarm.env"; chmod 0640 "$ETC/balarm.env"
if [ -f "$KEY" ]; then chown root:balarm "$KEY"; chmod 0640 "$KEY"; fi

install -m 0644 "$DEPLOY_DIR"/www/*.html "$DEPLOY_DIR"/www/*.js "$DEPLOY_DIR"/www/*.css "$WWW/"
install -m 0755 "$DEPLOY_DIR/balarm-admin" /usr/local/bin/balarm-admin

for unit in balarm.service balarm-maintenance.service balarm-maintenance.timer; do
  install -m 0644 "$DEPLOY_DIR/systemd/$unit" "$UNITS/$unit"
done
systemctl daemon-reload
systemctl enable --quiet balarm.service balarm-maintenance.timer
systemctl start balarm-maintenance.timer

STARTED=0
if [ -f "$KEY" ]; then
  systemctl reset-failed balarm.service 2> /dev/null || true
  systemctl restart balarm.service
  for _ in $(seq 1 30); do health "http://127.0.0.1:$PORT" && { STARTED=1; break; }; sleep 1; done
  if [ "$STARTED" = 1 ]; then ok "Balarm is running on 127.0.0.1:$PORT"
  else warn "Balarm did not answer on 127.0.0.1:$PORT; see: sudo journalctl -u balarm -n 50"; fi
fi

# ---------------------------------------------------------------- web server

caddy_check() {  # validates the main Caddyfile without touching Caddy's own data
  local home rc=0
  home=$(mktemp -d)
  HOME=$home XDG_DATA_HOME=$home XDG_CONFIG_HOME=$home caddy validate --adapter caddyfile --config "$CADDY_MAIN" > "$home/log" 2>&1 || rc=$?
  [ $rc -eq 0 ] || tail -n 20 "$home/log" >&2
  rm -rf "$home"
  return $rc
}

setup_caddy() {
  local site
  site=$(render "$DEPLOY_DIR/web/balarm.caddy")
  if [ -f "$CADDY_SITE" ] && [ "$site" = "$(cat "$CADDY_SITE")" ] && grep -qxF "$CADDY_IMPORT" "$CADDY_MAIN"; then
    ok "Caddy already serves $DOMAIN (not reloaded)"
    return
  fi
  [ -f "$CADDY_MAIN.before-balarm" ] || cp -p "$CADDY_MAIN" "$CADDY_MAIN.before-balarm"
  cp -p "$CADDY_MAIN" "$CADDY_MAIN.balarm-rollback"
  local had_site=0
  [ -f "$CADDY_SITE" ] && { cp -p "$CADDY_SITE" "$CADDY_SITE.rollback"; had_site=1; }

  printf '%s\n' "$site" > "$CADDY_SITE"; chmod 0644 "$CADDY_SITE"
  if [ "$CADDY_ADDED" = 1 ] && ! grep -qxF "$CADDY_IMPORT" "$CADDY_MAIN"; then
    # Caddy was installed for Balarm: its packaged Caddyfile only served a placeholder page.
    printf '# Sites served by this Caddy. Add other sites below.\n%s\n' "$CADDY_IMPORT" > "$CADDY_MAIN"
  elif ! grep -qxF "$CADDY_IMPORT" "$CADDY_MAIN"; then
    printf '\n# Balarm (remove with deploy/uninstall.sh)\n%s\n' "$CADDY_IMPORT" >> "$CADDY_MAIN"
  fi

  if caddy_check; then
    systemctl reload caddy
    rm -f "$CADDY_MAIN.balarm-rollback" "$CADDY_SITE.rollback"
    ok "Caddy now also serves $DOMAIN (reloaded gracefully; other sites unchanged)"
  else
    mv "$CADDY_MAIN.balarm-rollback" "$CADDY_MAIN"
    if [ $had_site = 1 ]; then mv "$CADDY_SITE.rollback" "$CADDY_SITE"; else rm -f "$CADDY_SITE"; fi
    die "Caddy rejected the configuration with Balarm's site added (details above). Caddy's files were put back as they were and Caddy was not reloaded."
  fi
}

setup_nginx() {
  local dir conf link="" cert
  dir=$(nginx_conf_dir)
  conf=$dir/balarm.conf
  [ "$dir" = /etc/nginx/sites-available ] && link=/etc/nginx/sites-enabled/balarm.conf
  cert=/etc/letsencrypt/live/$DOMAIN/fullchain.pem

  nginx_apply() {  # template
    local new had=0
    new=$(render "$DEPLOY_DIR/web/$1")
    if [ -f "$conf" ] && [ "$new" = "$(cat "$conf")" ] && { [ -z "$link" ] || [ -L "$link" ]; }; then return 0; fi
    [ -f "$conf" ] && { cp -p "$conf" "$conf.rollback"; had=1; }
    printf '%s\n' "$new" > "$conf"; chmod 0644 "$conf"
    [ -n "$link" ] && ln -sfn "$conf" "$link"
    if nginx -t 2> /tmp/balarm-nginx-test.log; then
      systemctl reload nginx
      rm -f "$conf.rollback" /tmp/balarm-nginx-test.log
      return 0
    fi
    if [ $had = 1 ]; then mv "$conf.rollback" "$conf"; else rm -f "$conf"; [ -n "$link" ] && rm -f "$link"; fi
    cat /tmp/balarm-nginx-test.log >&2
    die "nginx rejected the configuration with Balarm's site added (details above). It was put back as it was and nginx was not reloaded."
  }

  if [ ! -f "$cert" ]; then
    nginx_apply balarm.nginx-bootstrap.conf
    if [ "$DNS_OK" != 1 ]; then
      warn "$DOMAIN does not point at this droplet yet, so no certificate was requested. Add the DNS record, wait a few minutes, then run this installer again."
      return
    fi
    say "Requesting a certificate for $DOMAIN from Let's Encrypt"
    if ! certbot certonly --webroot -w "$WWW" -d "$DOMAIN" --non-interactive --agree-tos \
      --register-unsafely-without-email --deploy-hook "systemctl reload nginx"; then
      warn "certbot could not get a certificate (details above). Check that $DOMAIN points here, then run this installer again."
      return
    fi
  fi
  nginx_apply balarm.nginx.conf
  ok "nginx now also serves $DOMAIN over HTTPS (reloaded gracefully; other sites unchanged)"
}

case $WEB in
  caddy | none) setup_caddy ;;
  nginx) setup_nginx ;;
  unsupported)
    say ""
    say "Your web server was not changed. Add a site for $DOMAIN (HTTPS) to it that:"
    say "  - forwards /health, /devices/... and /alarms... to http://127.0.0.1:$PORT, keeping the Host header"
    say "  - serves everything else from $WWW (try the path, then the path plus .html)"
    say "  deploy/web/balarm.nginx.conf shows the same thing for nginx."
    ;;
esac
write_install_conf

# ---------------------------------------------------------------- what's next

say ""
if [ "$STARTED" = 1 ] && [ "$WEB" != unsupported ]; then
  reached=0
  for _ in $(seq 1 12); do health "https://$DOMAIN" && { reached=1; break; }; sleep 5; done
  if [ "$reached" = 1 ]; then ok "https://$DOMAIN/health answers"
  else warn "https://$DOMAIN is not answering yet (the certificate can take a minute). Try: curl https://$DOMAIN/health"; fi
fi
if [ ! -f "$KEY" ]; then
  say "Last step: copy the Firebase service-account key here (see docs/deploy.md), then start Balarm:"
  say "  sudo install -m 0640 -o root -g balarm fcm-key.json $KEY"
  say "  sudo systemctl start balarm"
fi
say "Done. Download page: https://$DOMAIN/   Admin tool: sudo balarm-admin --help"
