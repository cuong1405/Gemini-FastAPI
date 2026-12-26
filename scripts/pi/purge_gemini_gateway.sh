#!/usr/bin/env bash
# Remove only this standalone deployment. Keep system journals and Google account data.
set -euo pipefail
cd /
if (( EUID != 0 )); then echo "Run with sudo." >&2; exit 1; fi
app=/opt/gemini-fastapi
config=/etc/gemini-fastapi
unit=/etc/systemd/system/gemini-fastapi.service
[[ -f $config/.pi-setup-owned && ! -L $config && ! -L $app ]] || {
    echo "Missing deployment marker or unexpected symlink. Refusing purge." >&2
    exit 1
}
if [[ -e $unit ]]; then
    [[ ! -L $unit ]] && rg -qx '# Managed by pi-setup standalone Gemini gateway' "$unit" || exit 1
    systemctl disable --now gemini-fastapi.service
    systemctl reset-failed gemini-fastapi.service 2>/dev/null || true
    rm -- "$unit"
    systemctl daemon-reload
fi
# DynamicUser puts StateDirectory under /var/lib/private with a public symlink.
rm -rf --one-file-system -- /var/lib/gemini-fastapi /var/lib/private/gemini-fastapi "$config" "$app"
echo "Standalone Gemini gateway purged."
