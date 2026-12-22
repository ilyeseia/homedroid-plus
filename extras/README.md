# Homedroid extras

Add-ons built and run on a Homedroid box (an Android TV box, arm64, Alpine rootfs). Each one is a
Homedroid **custom deployment**: a folder (or `.tar.gz`) with a `homedroid-start.sh` that Homedroid's
supervisor runs and restarts. Nothing here changes the Homedroid app itself.

| Folder | What it is |
|---|---|
| [`open-ziot/`](open-ziot/) | Local receiver for Z-IoT Wi-Fi cameras (TXW817_D and similar): live view, audio, motion/noise recording, Telegram upload, **several cameras**, night-vision control |
| [`camwatch-android/`](camwatch-android/) | Android app (phone + Android TV) for open-ziot: motion alerts on every device, live view and recordings, home Wi-Fi first then Tailscale |
| [`deployments/go2rtc-odm/`](deployments/go2rtc-odm/) | Separate go2rtc instance that re-publishes the open-ziot camera as ONVIF + RTSP (for ONVIF Device Manager), without touching Home Assistant's go2rtc |
| [`deployments/freellmapi/`](deployments/freellmapi/) | Start script for FreeLLMAPI (official linux/arm64 image contents) with keys kept outside the deployment env |
| [`deployments/omniroute/`](deployments/omniroute/) | Start script for OmniRoute 3.8.55 + `t2d-backup.mjs`, an hourly AES-256-GCM encrypted database backup to a WebDAV store |
| [`deployments/searxng/`](deployments/searxng/) | Start script for SearXNG, Python wheels installed offline |
| [`deployments/teldra/`](deployments/teldra/) | Start script and packaging steps for Teldra 3.15.0 (Telegram and Google Drive web panel) |
| [`deployments/service-power/`](deployments/service-power/) | On/off switches in Home Assistant for OmniRoute, FreeLLMAPI, ESPHome, open-ziot, Teldra, n8n, OpenCode and Node-RED, to free memory; "off" survives restarts |
| [`deployments/onvif-specs/`](deployments/onvif-specs/) | Small server for reading the ONVIF specifications (renders the DocBook XML with lxml) |

## Conventions shared by all deployments

- **Secrets never live in the deployment's environment** (the dashboard shows it): each script generates its
  keys once into a `0600` file under `/etc/<name>/` and reads them at start.
- **Data lives outside the deployment folder** (`/var/lib/<name>`), so a redeploy never wipes it.
- **Loopback binds by default.** Tailscale in userspace mode still reaches `127.0.0.1` services; the Wi-Fi LAN
  does not. Only open-ziot's camera ports (TCP 18882, UDP 18883-18884) listen on the LAN, because the camera
  connects out to the box.

## open-ziot

Fork of [franciszekzak/open-ziot](https://github.com/franciszekzak/open-ziot) (MIT, see
[`open-ziot/LICENSE`](open-ziot/LICENSE)). Changes in this copy:

- **Several cameras** on one server: `"cameras": [...]` in the config (a legacy single `"uid"` still works),
  per-camera pages at `/cam/<id>/`, an "All cameras" grid, add/rename/remove from the viewer, unknown cameras
  listed so they can be added with one click. Plain URLs keep serving the first camera (Home Assistant, apps).
- **Night vision** (infrared) off / on / auto. Command `0x8301` carries the vendor app's text content:
  selector, 2-byte big-endian length, ASCII value — IR is `07 00 01 30|31|32`.
- **Viewer redesign**: one MJPEG connection instead of 5 snapshot requests a second (falls back to snapshots
  if the 4-stream limit is reached), LIVE/fps/REC badges, toolbar, motion and noise meters with the trigger
  level marked, no requests while the page is hidden. Matching sign-in page.
- **Steadier motion detection**: compares with a slowly updated background after removing whole-picture
  brightness changes, so lamps and night-vision switching no longer start recordings.
- Empty captures are discarded instead of left on disk.

Package for Homedroid (from `open-ziot/`):

```sh
mkdir -p pkg/wheels && cp -r server tests LICENSE homedroid/homedroid-start.sh homedroid/requirements.txt pkg/
pip download --only-binary=:all: --platform musllinux_1_2_aarch64 --python-version 3.14 -d pkg/wheels pillow==12.3.0
tar czf homedroid-open-ziot.tar.gz -C pkg .
```

First start needs `ZIOT_UID` (camera ID) and `ZIOT_PUBLIC_IP` (the box's LAN address) in the deployment
environment; it then writes `/etc/open-ziot/config.json` and prints the viewer password once.
Tests: `python3 tests/test_server.py` etc. (need Pillow and ffmpeg), `node tests/test_viewer.cjs`.

## camwatch-android

Plain Java, no libraries. Build with `./gradlew assembleDebug` (Android SDK required). On first launch enter
the open-ziot addresses (home network and Tailscale), user `camera` and the viewer password.
