#!/bin/sh
# Homedroid deployment entry for SearXNG (searxng/searxng @ 24d2ed53, Python deps from ./wheels, installed
# offline by Homedroid's pip). SearXNG keeps no database: the only state is the secret key below.
set -eu
umask 077
cd "$(dirname "$0")"

KEYS=/etc/searxng   # 0600 key file, never in the deployment's env (the dashboard shows env)
mkdir -p "$KEYS"
chmod 700 "$KEYS"
[ -s "$KEYS/secret.key" ] || python3 -c 'import secrets; print(secrets.token_hex(32), end="")' > "$KEYS/secret.key"
chmod 600 "$KEYS/secret.key"

# Local overrides on top of the packaged defaults; written once, then edited by hand (a redeploy keeps it).
SETTINGS="$KEYS/settings.yml"
[ -s "$SETTINGS" ] || cat > "$SETTINGS" <<'EOF'
use_default_settings: true
general:
  # Wikipedia/Wikidata need an operator contact (Wikimedia user-agent policy), e.g. "mailto:you@example.org"
  contact_url: false
search:
  formats: [html, json]   # json: for n8n / AI tools over Tailscale
outgoing:
  # the box's link is slow: the default 3 s timeout made every engine time out
  request_timeout: 8.0
  max_request_timeout: 15.0
EOF

SEARXNG_SECRET=$(cat "$KEYS/secret.key")
# Loopback only: Tailscale (userspace) still reaches it, the Wi-Fi LAN does not.
export SEARXNG_SECRET SEARXNG_PORT="${PORT:-8888}" SEARXNG_BIND_ADDRESS=127.0.0.1 SEARXNG_SETTINGS_PATH="$SETTINGS"

exec .venv/bin/granian --interface wsgi --host 127.0.0.1 --port "$SEARXNG_PORT" --workers 1 searx.webapp:app
