#!/usr/bin/env bash
# Run as the VPS user. Start with guest access unless a cookie is supplied privately later.
set -euo pipefail
revision=e55b49cab7dc8e95c4584f719a7b3a92c1980abe
app=/opt/gemini-fastapi
config=/etc/gemini-fastapi
unit=/etc/systemd/system/gemini-fastapi.service
purge=$(dirname "$(realpath "$0")")/purge_gemini_gateway.sh
login=$(dirname "$(realpath "$0")")/login_gemini_gateway.py
smoke=$(dirname "$(realpath "$0")")/test_gemini_gateway.sh
export PATH="$HOME/.local/bin:$PATH"
[[ $EUID != 0 && -f $purge && -f $login && -f $smoke ]]
for cmd in git uv rg curl nano python3 systemctl ss; do command -v "$cmd" >/dev/null; done
sudo -n true || sudo -v
for path in "$app" "$config" "$unit" /var/lib/{,private/}gemini-fastapi; do
    if sudo test -e "$path" || sudo test -L "$path"; then echo "Already exists: $path" >&2; exit 1; fi
done
[[ $(systemctl show -p LoadState --value gemini-fastapi.service) == not-found ]]
if getent passwd gemini-fastapi || getent group gemini-fastapi || [[ -n $(ss -Hlt 'sport = :8000') ]]; then
    echo "Service name or port already used." >&2; exit 1
fi
sudo install -d -m 700 "$config"
sudo touch "$config/.pi-setup-owned"
sudo install -d -m 755 "$app"
sudo install -m 755 "$purge" "$app/purge.sh"
sudo install -m 755 "$login" "$app/login.py"
sudo install -m 755 "$smoke" "$app/smoke.sh"
echo "Rollback: sudo $app/purge.sh"
sudo install -d -o "$(id -u)" -g "$(id -g)" -m 755 "$app/src"
cd "$app/src"
git init -q
git remote add -t pi-gateway origin https://github.com/cuong1405/Gemini-FastAPI.git
git fetch --quiet --depth=1 origin "$revision"
git checkout -q --detach FETCH_HEAD
[[ $(git rev-parse HEAD) == "$revision" ]]
uv sync --locked --no-dev --no-cache --link-mode=copy --python /usr/bin/python3 --no-python-downloads
sudo chown -R root:root "$app/src"
sudo python3 - "$config/config.yaml" <<'PY'
import json, os, secrets, sys
os.umask(0o077)
with open(sys.argv[1], "x") as out:
    json.dump({
        "server": {"host": "127.0.0.1", "port": 8000, "api_key": secrets.token_hex(32)},
        "cors": {"enabled": False},
        "gemini": {"clients": [{"id": "standalone"}], "guest_mode": "strict",
                   "chat_mode": "auto_delete", "auto_delete_ttl": 86400, "verbose": False},
        "logging": {"level": "INFO"}
    }, out, indent=2)
PY
sudo tee "$unit" >/dev/null <<'UNIT'
# Managed by pi-setup standalone Gemini gateway
[Unit]
Description=Standalone Gemini Web gateway
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=600
StartLimitBurst=4

[Service]
DynamicUser=yes
StateDirectory=gemini-fastapi
StateDirectoryMode=0700
WorkingDirectory=/var/lib/gemini-fastapi
LoadCredential=config.yaml:/etc/gemini-fastapi/config.yaml
Environment=CONFIG_PATH=%d/config.yaml
Environment=GEMINI_PI_TOOLS=1
Environment=GEMINI_COOKIE_PATH=/var/lib/gemini-fastapi/cache
Environment=HOME=/var/lib/gemini-fastapi
ExecStart=/opt/gemini-fastapi/src/.venv/bin/python -B /opt/gemini-fastapi/src/run.py
Restart=on-failure
RestartSec=15
UMask=0077
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
NoNewPrivileges=yes
CapabilityBoundingSet=
RestrictSUIDSGID=yes

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now gemini-fastapi.service
for attempt in {1..60}; do
    if curl --max-time 3 -fs http://127.0.0.1:8000/health >/dev/null; then
        echo 'Ready at http://127.0.0.1:8000/v1'
        exit 0
    fi
    sleep 2
done
echo "Health check failed. Inspect sudo journalctl -u gemini-fastapi.service" >&2
exit 1
