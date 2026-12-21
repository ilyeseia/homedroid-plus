#!/bin/sh
# Homedroid deployment entry for Open ZIOT (franciszekzak/open-ziot + MJPEG stream, protocol logging, several cameras).
# The camera connects OUT to this box on the LAN (TCP 18882, UDP 18883-18884); the viewer listens on
# 127.0.0.1:$PORT only, reachable over Tailscale. Config is generated once, then edited by hand.
set -eu
umask 077
# Off switch (Home Assistant -> service-power): stay idle, using no memory, while this file exists.
while [ -e /etc/open-ziot/disabled ]; do sleep 10; done
cd "$(dirname "$0")"

ETC=/etc/open-ziot
CONF=$ETC/config.json
mkdir -p "$ETC" /var/lib/open-ziot
chmod 700 "$ETC"
if [ ! -s "$CONF" ]; then
  : "${ZIOT_UID:?set ZIOT_UID to the camera ID (shown in the camera app or in the server log)}"
  : "${ZIOT_PUBLIC_IP:?set ZIOT_PUBLIC_IP to this box's LAN address, which the camera connects to}"
  PASSWORD=$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')
  printf '%s' "$PASSWORD" > "$ETC/viewer-password"
  PORT="${PORT:-18886}" PASSWORD="$PASSWORD" python3 - "$CONF" <<'PY'
import hashlib, json, os, sys
port = int(os.environ["PORT"])
json.dump({
    "uid": os.environ["ZIOT_UID"],
    "public_ip": os.environ["ZIOT_PUBLIC_IP"],
    "public_url": os.environ.get("ZIOT_PUBLIC_URL", f"http://127.0.0.1:{port}/"),
    "username": "camera",
    "password_sha256": hashlib.sha256(os.environ["PASSWORD"].encode()).hexdigest(),
    "signaling_port": 18882, "stun_port": 18883, "rtp_port": 18884,
    "http_port": port, "http_bind": "127.0.0.1", "ingest_bind": "0.0.0.0",
    "data_dir": "/var/lib/open-ziot", "storage_limit_gib": 1,
}, open(sys.argv[1], "w"), indent=2)
PY
  echo "=== Open ZIOT viewer login (shown once; also in $ETC/viewer-password) ==="
  echo "user: camera   password: $PASSWORD"
  unset PASSWORD
fi
# Send finished clips/photos to Telegram via the tele2drive deployment (WebDAV 127.0.0.1:8098), then free
# the disk. Added once to existing configs; set "tele2drive": null in the config to turn it off.
python3 - "$CONF" <<'PY'
import json, os, sys
path = sys.argv[1]
config = json.load(open(path))
if "tele2drive" not in config:
    config["tele2drive"] = {"url": "http://127.0.0.1:8098", "token_file": "/etc/tele2drive/token",
                            "folder": "Camera", "delete_after_upload": True}
    with open(path + ".tmp", "w") as out:
        json.dump(config, out, indent=2)
    os.replace(path + ".tmp", path)
PY
exec python3 -u server/camera_service.py --config "$CONF"
