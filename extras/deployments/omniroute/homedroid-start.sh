#!/bin/sh
# Homedroid deployment entry for OmniRoute (npm "omniroute" 3.8.55, prebuilt for linux-arm64-musl).
# The app tree (1.2 GB, 75k files) lives at $APP, outside the checkout: unpacking it takes ~30 min on this
# box, so a redeploy only replaces this script. Upgrade = unpack a new tree to /opt/omniroute/<version>.
# Live data stays on internal storage; an encrypted copy of the DB goes to Tele2Drive when it is installed.
set -eu
umask 077
# Off switch (Home Assistant -> service-power): stay idle, using no memory, while this file exists.
while [ -e /etc/omniroute/disabled ]; do sleep 10; done
APP=/opt/omniroute/3.8.55
cd "$APP"

DATA=/var/lib/omniroute   # SQLite DB + OmniRoute's local backups, outside the checkout
KEYS=/etc/omniroute       # 0600 key files, never in the deployment's env (the dashboard shows env)
mkdir -p "$DATA" "$KEYS"
chmod 700 "$DATA" "$KEYS"

newkey() { [ -s "$1" ] || node -e 'process.stdout.write(require("crypto").randomBytes(32).toString("hex"))' > "$1"; chmod 600 "$1"; }
for k in jwt api-key storage backup; do newkey "$KEYS/$k.key"; done   # storage.key must never change

JWT_SECRET=$(cat "$KEYS/jwt.key")
API_KEY_SECRET=$(cat "$KEYS/api-key.key")
STORAGE_ENCRYPTION_KEY=$(cat "$KEYS/storage.key")
export JWT_SECRET API_KEY_SECRET STORAGE_ENCRYPTION_KEY
export NODE_ENV=production DATA_DIR="$DATA" PORT="${PORT:-20128}"
# Loopback only: Tailscale (userspace) still reaches it, the Wi-Fi LAN does not.
export OMNIROUTE_SERVER_HOST="${OMNIROUTE_SERVER_HOST:-127.0.0.1}" REQUIRE_API_KEY=true
# Empty, not the template's public CHANGEME: the dashboard's first-run wizard sets the password.
export INITIAL_PASSWORD=""
export OMNIROUTE_MEMORY_MB="${OMNIROUTE_MEMORY_MB:-512}" OMNIROUTE_NO_UPDATE_NOTIFIER=1

T2D_TOKEN=/etc/tele2drive/token
if [ -s "$T2D_TOKEN" ] && [ "${OMNIROUTE_TELE2DRIVE_BACKUP:-on}" != off ]; then
  # $$ becomes OmniRoute's pid after exec; the loop exits when that process is gone.
  node t2d-backup.mjs loop "$$" &
else
  echo "homedroid-start: Tele2Drive backup off (no token at $T2D_TOKEN or OMNIROUTE_TELE2DRIVE_BACKUP=off)"
fi

exec node node_modules/omniroute/bin/omniroute.mjs serve --no-open
