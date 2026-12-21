# Shared by check.sh, install.sh, update.sh and uninstall.sh. Source it; do not run it.
#
# The survey only reads: it never changes the machine. It fills these variables:
#   OS_NAME OS_OK  PY_VERSION PY_OK VENV_OK  MEM_TOTAL_MB MEM_AVAIL_MB SWAP_MB DISK_FREE_MB CPUS
#   WEB (caddy|nginx|none|unsupported) WEB_DETAIL  PORT  PUBLIC_IP DNS_IPS DNS_OK  INSTALLED UFW_ACTIVE
# shellcheck shell=bash disable=SC2034,SC2153  # variables are used by the scripts that source this

DEPLOY_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
SRC=$(dirname "$DEPLOY_DIR")  # the Balarm repository this script came from
VENV=/opt/balarm/venv
ETC=/etc/balarm
STATE=/var/lib/balarm
WWW=/srv/balarm/www
UNITS=/etc/systemd/system
CADDY_MAIN=/etc/caddy/Caddyfile
CADDY_SITE=/etc/caddy/balarm.caddy
CADDY_IMPORT="import $CADDY_SITE"
INSTALL_CONF=$ETC/install.conf
MIN_FREE_MB=500

# Never stop silently: name the command that failed.
set -E
trap 'printf "error: \"%s\" failed (%s line %s); nothing after it was done\n" "$BASH_COMMAND" "${BASH_SOURCE[0]##*/}" "$LINENO" >&2' ERR

say() { printf '%s\n' "$*"; }
ok() { printf '  [ok]   %s\n' "$*"; }
warn() { printf '  [warn] %s\n' "$*"; }
bad() { printf '  [stop] %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

require_root() { [ "$(id -u)" -eq 0 ] || die "run this with sudo"; }

# Ports in use: "port process" lines for TCP listeners.
listeners() {
  ss -ltnpH 2> /dev/null | awk '{
    n = split($4, a, ":"); port = a[n]; proc = "?"
    if (match($0, /users:\(\("[^"]+"/)) proc = substr($0, RSTART + 9, RLENGTH - 10)
    print port, proc
  }' | sort -u || true
}

port_owner() { listeners | awk -v p="$1" '$1 == p { print $2 }' | sort -u | paste -sd, - || true; }

survey() {
  local domain=${1:-}
  # shellcheck disable=SC1091
  OS_NAME=$(. /etc/os-release 2> /dev/null && echo "${PRETTY_NAME:-unknown}")
  OS_OK=0; command -v systemctl > /dev/null && command -v apt-get > /dev/null && OS_OK=1

  PY_VERSION=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2> /dev/null || echo none)
  PY_OK=0; python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2> /dev/null && PY_OK=1
  VENV_OK=0; python3 -c 'import ensurepip, venv' 2> /dev/null && VENV_OK=1

  MEM_TOTAL_MB=$(awk '/^MemTotal:/ { print int($2 / 1024) }' /proc/meminfo)
  MEM_AVAIL_MB=$(awk '/^MemAvailable:/ { print int($2 / 1024) }' /proc/meminfo)
  SWAP_MB=$(awk '/^SwapTotal:/ { print int($2 / 1024) }' /proc/meminfo)
  DISK_FREE_MB=$(df -Pm / | awk 'NR == 2 { print $4 }')
  CPUS=$(nproc)

  local web80 web443
  web80=$(port_owner 80); web443=$(port_owner 443)
  WEB_DETAIL="port 80: ${web80:-free}; port 443: ${web443:-free}"
  if [ -z "$web80$web443" ]; then
    WEB=none
  elif [[ ",$web80,$web443," == *",caddy,"* ]]; then
    if systemctl is-active --quiet caddy && [ -f "$CADDY_MAIN" ] \
      && systemctl show -p ExecStart caddy | grep -q -- "--config $CADDY_MAIN"; then
      WEB=caddy
    else
      WEB=unsupported; WEB_DETAIL="$WEB_DETAIL (Caddy, but not the packaged service using $CADDY_MAIN)"
    fi
  elif [[ ",$web80,$web443," == *",nginx,"* ]]; then
    if systemctl is-active --quiet nginx && nginx_conf_dir > /dev/null; then
      WEB=nginx
    else
      WEB=unsupported; WEB_DETAIL="$WEB_DETAIL (nginx, but not the packaged service layout)"
    fi
  else
    WEB=unsupported
  fi

  PORT=""
  if [ -f "$ETC/balarm.env" ]; then  # keep the port of an earlier install
    PORT=$(sed -n 's/^BALARM_PORT=//p' "$ETC/balarm.env")
  fi
  if [ -z "$PORT" ]; then
    local p
    for p in $(seq 8100 8199); do
      [ -z "$(port_owner "$p")" ] && { PORT=$p; break; }
    done
  fi

  INSTALLED=0; [ -f "$UNITS/balarm.service" ] && INSTALLED=1
  UFW_ACTIVE=0; command -v ufw > /dev/null && ufw status 2> /dev/null | grep -q "^Status: active" && UFW_ACTIVE=1

  PUBLIC_IP=$(curl -fsS -m 3 http://169.254.169.254/metadata/v1/interfaces/public/0/ipv4/address 2> /dev/null || true)
  DNS_IPS=""; DNS_OK=0
  if [ -n "$domain" ]; then
    DNS_IPS=$(getent ahostsv4 "$domain" 2> /dev/null | awk '{ print $1 }' | sort -u | paste -sd, - || true)
    if [ -n "$PUBLIC_IP" ] && [[ ",$DNS_IPS," == *",$PUBLIC_IP,"* ]]; then DNS_OK=1; fi
  fi
}

# Where nginx reads extra site files from (prints the directory), or fails.
nginx_conf_dir() {
  if [ -d /etc/nginx/sites-enabled ] && grep -Rqs "sites-enabled" /etc/nginx/nginx.conf; then
    echo /etc/nginx/sites-available
  elif [ -d /etc/nginx/conf.d ] && grep -Rqs "conf.d/\*.conf" /etc/nginx/nginx.conf; then
    echo /etc/nginx/conf.d
  else
    return 1
  fi
}

# Prints the findings; returns 1 if something blocks an install.
report() {
  local domain=${1:-} blocked=0
  say "Machine"
  say "  $OS_NAME, $CPUS CPU, ${MEM_TOTAL_MB} MB RAM (${MEM_AVAIL_MB} MB available), ${SWAP_MB} MB swap, ${DISK_FREE_MB} MB free disk"
  if [ "$OS_OK" = 1 ]; then ok "systemd and apt are available"; else bad "needs a Debian or Ubuntu system with systemd"; blocked=1; fi
  if [ "$PY_OK" = 1 ]; then ok "Python $PY_VERSION (3.11 or newer needed)"
  else bad "Python $PY_VERSION is too old: Balarm needs 3.11+ (Ubuntu 24.04 or Debian 12 have it). Nothing else's Python is changed."; blocked=1; fi
  if [ "$VENV_OK" = 1 ]; then ok "Python can make private environments"; else warn "python3-venv is missing; the installer adds it (no other package is upgraded)"; fi
  if [ "$MEM_AVAIL_MB" -lt 200 ]; then warn "only ${MEM_AVAIL_MB} MB RAM available; Balarm typically uses about 80 MB and is capped at 192 MB"
  else ok "memory: Balarm typically uses about 80 MB and is capped at 192 MB"; fi
  if [ "$DISK_FREE_MB" -lt "$MIN_FREE_MB" ]; then bad "only ${DISK_FREE_MB} MB free disk; needs ${MIN_FREE_MB} MB"; blocked=1
  else ok "disk: about 50 MB for the program, a few MB of data, 14 nightly backups"; fi

  say "Web traffic ($WEB_DETAIL)"
  case $WEB in
    caddy) ok "Caddy already serves this machine: Balarm is added as one more site (one import line in $CADDY_MAIN, checked before a graceful reload)";;
    nginx) ok "nginx already serves this machine: Balarm is added as one more site file (checked with nginx -t before a graceful reload); HTTPS via certbot";;
    none)
      ok "nothing listens on ports 80/443: the installer adds Caddy (from the system's own packages) for HTTPS"
      if [ "$UFW_ACTIVE" = 1 ]; then warn "the ufw firewall is on: allow web traffic yourself with 'sudo ufw allow 80,443/tcp' (the installer leaves the firewall alone)"; fi
      ;;
    unsupported) warn "an unrecognised program serves ports 80/443; the installer will not touch it and prints what to add by hand";;
  esac
  if [ -n "$PORT" ]; then ok "Balarm listens on 127.0.0.1:$PORT only (not reachable from outside directly)"
  else bad "no free port between 8100 and 8199"; blocked=1; fi

  if [ -n "$domain" ]; then
    say "Domain $domain"
    if [ "$DNS_OK" = 1 ]; then ok "points at this droplet ($PUBLIC_IP)"
    elif [ -z "$DNS_IPS" ]; then warn "does not resolve yet: add a DNS A record for it pointing at ${PUBLIC_IP:-the droplet IP}"
    else warn "resolves to $DNS_IPS, but this droplet is ${PUBLIC_IP:-unknown}; HTTPS certificates need it to point here"; fi
  fi
  [ "$INSTALLED" = 1 ] && say "Balarm is already installed here: installing again updates it in place."
  return $blocked
}

render() {  # template -> stdout, replacing @DOMAIN@ @PORT@
  # Without IPv6 in the kernel, nginx refuses "listen [::]:..." lines, so leave them out.
  local no_ipv6='/^$/!b'
  [ -e /proc/net/if_inet6 ] || no_ipv6='/^[[:space:]]*listen \[::\]/d'
  sed -e "s|@DOMAIN@|$DOMAIN|g" -e "s|@PORT@|$PORT|g" -e "$no_ipv6" "$1"
}

health() {  # url -> 0 when /health answers ok
  curl -fsS -m 5 "$1/health" 2> /dev/null | grep -q '"status":"ok"'
}
