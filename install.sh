#!/usr/bin/env bash
# Stacks one-step installer.
#
#   sudo ./install.sh                  # install or upgrade in place
#   sudo ./install.sh --data /srv/stacks --port 8765
#   sudo ./install.sh --uninstall      # keep documents
#   sudo ./install.sh --uninstall --purge
#
# Tested on Debian/Ubuntu and RHEL-family hosts with systemd.
set -euo pipefail

PREFIX=/opt/stacks
DATA=/var/lib/stacks
CONF=/etc/stacks
LOGS=/var/log/stacks
PORT=8765
BIND=0.0.0.0
SERVICE_USER=stacks
TOKEN_NAME=admin
ENABLE_SERVICE=1
DO_UNINSTALL=0
PURGE=0
SOURCE_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

usage() {
    cat <<'EOF'
Stacks installer

  --data DIR        library root (default /var/lib/stacks)
  --port N          HTTP port (default 8765)
  --bind ADDR       listen address (default 0.0.0.0)
  --user NAME       service account (default: create system user 'stacks')
  --token-name NAME name for the first token (default admin)
  --no-service      install files but do not touch systemd
  --uninstall       stop and remove the program, keep documents
  --purge           with --uninstall, remove documents too
  -h, --help        this text
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --data) DATA=$2; shift 2 ;;
        --port) PORT=$2; shift 2 ;;
        --bind) BIND=$2; shift 2 ;;
        --user) SERVICE_USER=$2; shift 2 ;;
        --token-name) TOKEN_NAME=$2; shift 2 ;;
        --no-service) ENABLE_SERVICE=0; shift ;;
        --uninstall) DO_UNINSTALL=1; shift ;;
        --purge) PURGE=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown option: $1" >&2; usage; exit 1 ;;
    esac
done

[ "$(id -u)" = 0 ] || { echo "run as root: sudo $0" >&2; exit 1; }

# ---------------------------------------------------------------- uninstall
if [ "$DO_UNINSTALL" = 1 ]; then
    systemctl disable --now stacks.service 2>/dev/null || true
    rm -f /etc/systemd/system/stacks.service \
          /usr/local/bin/lib /usr/local/bin/lib-remote /usr/local/bin/stacks-token
    systemctl daemon-reload 2>/dev/null || true
    rm -rf "$PREFIX"
    if [ "$PURGE" = 1 ]; then
        rm -rf "$DATA" "$LOGS" "$CONF"
        echo "Removed Stacks, documents and configuration."
    else
        echo "Removed Stacks. Documents kept in $DATA (use --purge to delete)."
    fi
    exit 0
fi

# ------------------------------------------------------------- dependencies
pm_install() {
    if command -v apt-get >/dev/null 2>&1; then
        apt-get update -qq
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$@"
    elif command -v dnf >/dev/null 2>&1; then
        dnf install -y -q "$@"
    elif command -v yum >/dev/null 2>&1; then
        yum install -y -q "$@"
    elif command -v zypper >/dev/null 2>&1; then
        zypper --non-interactive install "$@"
    else
        echo "no supported package manager; install python3 and python3-venv by hand" >&2
        exit 1
    fi
}

need=()
command -v python3 >/dev/null 2>&1 || need+=(python3)
python3 -c 'import venv, ensurepip' >/dev/null 2>&1 || need+=(python3-venv)
if [ ${#need[@]} -gt 0 ]; then
    echo "installing: ${need[*]}"
    pm_install "${need[@]}"
fi

# ------------------------------------------------------------------- account
if ! id "$SERVICE_USER" >/dev/null 2>&1; then
    useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin "$SERVICE_USER"
    echo "created system user $SERVICE_USER"
fi

# Let the invoking human run the CLI without sudo.
if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
    usermod -aG "$SERVICE_USER" "$SUDO_USER" 2>/dev/null || true
fi

# ------------------------------------------------------------------ layout
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 2775 "$DATA"
for sub in originals text meta index; do
    install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 2775 "$DATA/$sub"
done
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 2750 "$LOGS" "$CONF"
install -d -o root -g root -m 755 "$PREFIX" "$PREFIX/bin"

for f in lib lib-remote stacks-token; do
    install -o root -g root -m 755 "$SOURCE_DIR/bin/$f" "$PREFIX/bin/$f"
done
for f in libcore.py libserver.py; do
    install -o root -g root -m 644 "$SOURCE_DIR/bin/$f" "$PREFIX/bin/$f"
done

# --------------------------------------------------------------------- venv
if [ ! -x "$PREFIX/venv/bin/python" ]; then
    if python3 -c 'import pymupdf' >/dev/null 2>&1; then
        python3 -m venv --system-site-packages "$PREFIX/venv"
    else
        python3 -m venv "$PREFIX/venv"
    fi
fi
"$PREFIX/venv/bin/pip" install --quiet --upgrade pip >/dev/null 2>&1 || true

# Prefer wheels. On a Python release newer than PyMuPDF's wheel builds, pip would
# compile MuPDF from source, which takes far longer than an install should.
if ! "$PREFIX/venv/bin/pip" install --quiet --only-binary=:all: -r "$SOURCE_DIR/requirements.txt"; then
    echo "no prebuilt PyMuPDF for this Python; using the distribution package"
    if command -v apt-get >/dev/null 2>&1; then
        pm_install python3-pymupdf || true
    fi
    rm -rf "$PREFIX/venv"
    python3 -m venv --system-site-packages "$PREFIX/venv"
    "$PREFIX/venv/bin/pip" install --quiet --upgrade pip >/dev/null 2>&1 || true
    "$PREFIX/venv/bin/pip" install --quiet --only-binary=:all: \
        "mcp>=2.3,<3" "starlette>=1.0,<2" "uvicorn>=0.30,<1"
fi

"$PREFIX/venv/bin/python" - <<'PY' || { echo "dependency check failed" >&2; exit 1; }
import importlib.util
missing = [m for m in ("pymupdf", "mcp", "starlette", "uvicorn") if not importlib.util.find_spec(m)]
if missing:
    raise SystemExit("missing: " + ", ".join(missing))
PY

# ------------------------------------------------------------------- tokens
FRESH_TOKEN=""
if [ ! -s "$CONF/tokens.json" ]; then
    FRESH_TOKEN=$(STACKS_TOKENS="$CONF/tokens.json" \
        "$PREFIX/venv/bin/python" "$PREFIX/bin/stacks-token" add "$TOKEN_NAME")
    chown "$SERVICE_USER:$SERVICE_USER" "$CONF/tokens.json"
    chmod 600 "$CONF/tokens.json"
fi

# ----------------------------------------------------------------- wrappers
cat > /usr/local/bin/lib <<EOF
#!/bin/sh
LIBRARY_ROOT="\${LIBRARY_ROOT:-$DATA}" exec "$PREFIX/venv/bin/python" "$PREFIX/bin/lib" "\$@"
EOF
cat > /usr/local/bin/lib-remote <<EOF
#!/bin/sh
STACKS_URL="\${STACKS_URL:-http://127.0.0.1:$PORT}" exec "$PREFIX/venv/bin/python" "$PREFIX/bin/lib-remote" "\$@"
EOF
cat > /usr/local/bin/stacks-token <<EOF
#!/bin/sh
STACKS_TOKENS="\${STACKS_TOKENS:-$CONF/tokens.json}" exec "$PREFIX/venv/bin/python" "$PREFIX/bin/stacks-token" "\$@"
EOF
chmod 755 /usr/local/bin/lib /usr/local/bin/lib-remote /usr/local/bin/stacks-token

# ------------------------------------------------------------------- systemd
if [ "$ENABLE_SERVICE" = 1 ] && command -v systemctl >/dev/null 2>&1; then
    cat > /etc/systemd/system/stacks.service <<EOF
[Unit]
Description=Stacks document library (REST + MCP)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$SERVICE_USER
Group=$SERVICE_USER
WorkingDirectory=$PREFIX/bin
Environment=LIBRARY_ROOT=$DATA
Environment=STACKS_TOKENS=$CONF/tokens.json
Environment=STACKS_AUDIT=$LOGS/ingest.jsonl
Environment=STACKS_PORT=$PORT
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONDONTWRITEBYTECODE=1
EnvironmentFile=-$CONF/stacks.env
ExecStart=$PREFIX/venv/bin/uvicorn libserver:app --host $BIND --port $PORT --workers 1
Restart=always
RestartSec=3
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectHome=yes
ProtectSystem=strict
ReadWritePaths=$DATA $LOGS
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable stacks.service >/dev/null 2>&1 || true
    systemctl restart stacks.service

    ok=0
    for _ in $(seq 1 25); do
        if "$PREFIX/venv/bin/python" - "$PORT" <<'PY' >/dev/null 2>&1
import sys, urllib.request
urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/healthz", timeout=2).read()
PY
        then ok=1; break; fi
        sleep 1
    done
    if [ "$ok" != 1 ]; then
        echo "service did not answer on port $PORT; last log lines:" >&2
        journalctl -u stacks.service -n 20 --no-pager >&2 || true
        exit 1
    fi
    SERVICE_STATE="running on port $PORT"
else
    SERVICE_STATE="not started (--no-service)"
fi

# ------------------------------------------------------------------ summary
ip=$(hostname -I 2>/dev/null | awk '{print $1}')
[ -n "$ip" ] || ip=127.0.0.1

cat <<EOF

Stacks is installed.

  service   $SERVICE_STATE
  library   $DATA
  config    $CONF/tokens.json
  logs      $LOGS/ingest.jsonl
  URL       http://$ip:$PORT
  MCP       http://$ip:$PORT/mcp

  commands  lib stats | lib search "..." | lib ingest FILE --domain NAME
            stacks-token add NAME --scopes read,write   (prints the new token)

EOF

if [ -n "$FRESH_TOKEN" ]; then
    cat <<EOF
  Your first token ($TOKEN_NAME):

    $FRESH_TOKEN

  It is shown once and stored only in $CONF/tokens.json.
  For Hermes, see "Hermes integration" in README.md.

EOF
else
    echo "  Existing tokens were left untouched. List them with: stacks-token list"
    echo
fi
