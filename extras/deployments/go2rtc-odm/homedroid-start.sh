#!/bin/sh
# ONVIF + RTSP view of the open-ziot camera for OnvifDeviceManager.
# Separate go2rtc instance: Home Assistant's go2rtc (1984/8554) is left alone.
set -eu
umask 077
PORT="${PORT:-1985}"
RTSP_PORT="${RTSP_PORT:-8556}"
# Tailscale (userspace mode) forwards tailnet connections to 127.0.0.1 services; 127.0.0.2 stays box-only.
BIND=127.0.0.2
DIR=/etc/go2rtc-odm
mkdir -p "$DIR"
chmod 700 "$DIR"
[ -r /etc/open-ziot/viewer-password ] || { echo "open-ziot is not set up (no viewer password)" >&2; exit 1; }
[ -x /usr/local/bin/go2rtc ] || { echo "go2rtc binary missing at /usr/local/bin/go2rtc" >&2; exit 1; }
python3 -I - "$DIR/go2rtc.yaml" "$BIND" "$PORT" "$RTSP_PORT" <<'PY'
import os, sys, urllib.parse
path, bind, port, rtsp = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
secret = urllib.parse.quote(open("/etc/open-ziot/viewer-password").read().strip(), safe="")
mjpeg = f"http://camera:{secret}@127.0.0.1:18886/stream.mjpeg"
text = f"""# Generated at each start by homedroid-start.sh; edits are overwritten.
api:
  listen: {bind}:{port}
rtsp:
  listen: {bind}:{rtsp}
webrtc:
  listen: ""
srtp:
  listen: ""
streams:
  # go2rtc's own ffmpeg transcoding republishes via a hard-coded 127.0.0.1 RTSP address, which is not
  # used here (127.0.0.2 only), so ffmpeg pipes H.264 to go2rtc instead.
  # 1st source: H.264 for ODM's player (ultrafast+baseline: light, plays in every decoder; keyframe ~2 s).
  # 2nd source: the camera's own JPEGs, used directly for snapshots (no transcoding).
  ziot:
    - exec:/usr/bin/ffmpeg -hide_banner -loglevel error -fflags nobuffer -flags low_delay -i {mjpeg} -an -c:v libx264 -g 16 -preset ultrafast -tune zerolatency -profile:v baseline -pix_fmt yuv420p -f h264 -
    - {mjpeg}
"""
tmp = path + ".tmp"
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    f.write(text)
os.replace(tmp, path)
PY
echo "go2rtc-odm: ONVIF http://$BIND:$PORT/onvif/device_service  RTSP rtsp://$BIND:$RTSP_PORT/ziot"
exec /usr/local/bin/go2rtc -config "$DIR/go2rtc.yaml"
