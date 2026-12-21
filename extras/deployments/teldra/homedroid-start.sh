#!/bin/sh
# Homedroid deployment entry for Teldra 3.15.0 (upstream commit 1c24d79, code unchanged).
# No drive mount: Android keeps /dev/fuse for root, so Teldra is used from the browser (and WebDAV).
set -eu
umask 077
ETC="${TELDRA_ETC:-/etc/teldra}"
export TELDRA_DIR="${TELDRA_DIR:-/var/lib/teldra}"   # Telegram/Google sessions and index, outside the checkout
mkdir -p "$ETC" "$TELDRA_DIR"
# Off switch (Home Assistant -> service-power): stay idle, using no memory, while this file exists.
while [ -e "$ETC/disabled" ]; do sleep 10; done

# Teldra makes a new access token at every start; a kept one lets the bookmarked link survive restarts.
if ! grep -qE '^[0-9a-f]{48}$' "$ETC/token" 2>/dev/null; then
  node -e 'process.stdout.write(require("crypto").randomBytes(24).toString("hex"))' > "$ETC/token.tmp"
  mv "$ETC/token.tmp" "$ETC/token"
  echo "homedroid-start: first access link (shown once): http://<box address>:${PORT:-8388}/?token=$(cat "$ETC/token")"
fi
TELDRA_TOKEN_REINICIO="$(cat "$ETC/token")"
export TELDRA_TOKEN_REINICIO
export INVOCATION_ID=homedroid                  # "Restart" in the panel exits; Homedroid starts it again
export HOME="$TELDRA_DIR" XDG_DATA_HOME="$TELDRA_DIR/xdg"

# Teldra listens on 127.0.0.1 only: Tailscale reaches it, the Wi-Fi LAN does not.
exec node server.js serve --porta "${PORT:-8388}" --sem-montar
