#!/bin/sh
# Homedroid deployment entry for FreeLLMAPI (official linux/arm64 image contents, no build on the box).
# Live data stays on internal storage; an encrypted copy of the DB goes to Tele2Drive when it is installed.
set -eu
umask 077
# Off switch (Home Assistant -> service-power): stay idle, using no memory, while this file exists.
while [ -e /etc/freellmapi/disabled ]; do sleep 10; done
cd "$(dirname "$0")/app"   # the image's /app; the root is left to Homedroid's npm install

DATA=/var/lib/freellmapi   # SQLite DB, outside the checkout: a redeploy cleans the project folder
KEYS=/etc/freellmapi       # 0600 key files, never in the deployment's env (the dashboard shows env)
mkdir -p "$DATA" "$KEYS"
chmod 700 "$DATA" "$KEYS"

newkey() { [ -s "$1" ] || node -e 'process.stdout.write(require("crypto").randomBytes(32).toString("hex"))' > "$1"; chmod 600 "$1"; }
newkey "$KEYS/encryption.key"   # encrypts provider API keys in the DB; must never change
newkey "$KEYS/backup.key"       # encrypts the Tele2Drive backup; keep a copy off the box

ENCRYPTION_KEY=$(cat "$KEYS/encryption.key")
FREEAPI_DB_BACKUP_KEY=$(cat "$KEYS/backup.key")
export ENCRYPTION_KEY FREEAPI_DB_BACKUP_KEY
export NODE_ENV=production PORT="${PORT:-3001}" FREEAPI_DB_PATH="$DATA/freeapi.db"
export FREELLMAPI_COMMIT_SHA=dc8228cd45f498ffe37f20920af480207cc3745e

# Tele2Drive WebDAV (same box). If the DB is missing, FreeLLMAPI restores it from here before starting,
# and refuses to start while the backup can't be read, so it never replaces a real backup with an empty DB.
T2D_TOKEN=/etc/tele2drive/token
if [ -s "$T2D_TOKEN" ] && [ "${FREELLMAPI_TELE2DRIVE_BACKUP:-on}" != off ]; then
  FREEAPI_DB_BACKUP_TOKEN=$(cat "$T2D_TOKEN")
  export FREEAPI_DB_BACKUP_TOKEN
  export FREEAPI_DB_BACKUP_URL="${FREELLMAPI_BACKUP_URL:-http://127.0.0.1:8098/backups/freellmapi/freeapi-db.enc}"
  export FREEAPI_DB_BACKUP_INTERVAL_MS="${FREEAPI_DB_BACKUP_INTERVAL_MS:-3600000}"   # hourly: each upload goes to Telegram
  echo "homedroid-start: encrypted DB backup -> Tele2Drive ($FREEAPI_DB_BACKUP_URL)"
else
  echo "homedroid-start: Tele2Drive backup off (no token at $T2D_TOKEN or FREELLMAPI_TELE2DRIVE_BACKUP=off)"
fi

exec node server/dist/index.js
