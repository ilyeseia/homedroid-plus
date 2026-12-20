"""Configurable stock X5 receiver and authenticated browser viewer."""

import argparse, ipaddress, os, asyncio, base64, functools, hashlib, hmac, json, operator, re, signal, socket, struct, threading, time
import secrets
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from collections import deque
from urllib.parse import urlsplit, parse_qs
from rtp_jpeg import JpegReceiver
from camera_recorder import Recorder
from telegram_upload import Uploader
from cameras import UID as UID_PATTERN, check_entry, check_unique, clean_name, load_cameras, next_id, save_config

BASE = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(
    description="Self-hosted receiver for compatible stock Z-IoT cameras"
)
parser.add_argument(
    "--config", type=Path, default=Path(os.environ.get("ZIOT_CONFIG", "config.json"))
)
args = parser.parse_args()
CONFIG = json.loads(args.config.read_text(encoding="utf-8"))
CAMERA_LIST = load_cameras(CONFIG)
ipaddress.IPv4Address(CONFIG["public_ip"])
for key, default in [
    ("signaling_port", 18882),
    ("stun_port", 18883),
    ("rtp_port", 18884),
    ("http_port", 18886),
]:
    CONFIG.setdefault(key, default)
    if type(CONFIG[key]) is not int or not 1 <= CONFIG[key] <= 65535:
        raise ValueError("Invalid " + key)
if CONFIG["stun_port"] == CONFIG["rtp_port"]:
    raise ValueError("STUN and RTP ports must differ")
url = urlsplit(CONFIG["public_url"])
if url.scheme not in ("http", "https") or not url.netloc or url.username or url.password:
    raise ValueError("Invalid public_url")
ORIGIN = url.scheme + "://" + url.netloc
VIEWER_PATH = url.path.rstrip("/") + "/"
SESSION_KEY = secrets.token_bytes(32)
SESSION_SECONDS = 12 * 60 * 60
if len(CONFIG["public_ip"].encode()) > 20:
    raise ValueError("Invalid advertised IP")
if not re.fullmatch("[0-9a-f]{64}", CONFIG["password_sha256"]):
    raise ValueError("Invalid password hash")
DATA = Path(CONFIG.get("data_dir", "data")).resolve()
DATA.mkdir(parents=True, exist_ok=True)
PUBLIC = CONFIG["public_ip"].encode()
LOOP = None
ENCODER = ThreadPoolExecutor(max_workers=1)


def log(event, **fields):
    print(json.dumps({"time": time.time(), "event": event, **fields}), flush=True)


class Camera:
    """One configured camera: its signaling connection, latest picture, audio, recorder and uploader."""

    def __init__(self, entry):
        self.entry = entry
        self.id = entry["id"]
        self.uid = entry["uid"].encode()
        self.ssrc = int(self.uid[-8:].decode(), 16)
        self.state = {
            "jpeg": None,
            "frame_time": 0,
            "frames": 0,
            "connected": False,
            "ip": None,
            "last_contact": 0,
            "audio_packets": 0,
            "audio_time": 0,
            "width": None,
            "height": None,
            "quantization": None,
            "properties": None,
            "firmware": None,
            "reported": {},  # setting id -> value, from the camera's property reports (cmd 4)
            "night_vision": None,  # confirmed by the camera's 0x1301 reply; unknown after it reconnects
        }
        self.audio = deque(maxlen=96)
        self.audio_lock = threading.Lock()
        self.streams = threading.BoundedSemaphore(4)  # each MJPEG client holds one HTTP thread
        self.active = None  # the signaling writer currently owning this camera
        self.command = None  # thread-safe sender for the active connection
        self.night_vision_sent = None
        self.receivers = {}
        self.log = functools.partial(log, camera=self.id)
        root = DATA / entry["dir"]
        self.recorder = Recorder(
            root, self.state, self.log, capacity=int(entry["storage_limit_gib"] * 1024**3), encoder=ENCODER
        )
        self.uploader = Uploader(root, CONFIG["tele2drive"], self.log).start() if CONFIG.get("tele2drive") else None

    @property
    def name(self):
        return self.entry["name"]

    def packet(self, cmd, seq, body=b""):
        data = (
            b"\x86\x86"
            + struct.pack(">HHHH", cmd, len(self.uid) + len(body), seq, len(self.uid))
            + self.uid
            + body
        )
        return data + bytes([functools.reduce(operator.xor, data, 0), 13])

    def report(self, body):
        """Cmd 4 body: count, then (id, value) as 2-byte big-endian pairs; partial reports update some ids."""
        if body and len(body) == 1 + 4 * body[0]:
            for offset in range(1, len(body), 4):
                setting, value = struct.unpack_from(">HH", body, offset)
                self.state["reported"][setting] = value

    def confirm(self, body):
        """0x1301 reply: sequence (2 bytes), selector, length 1, "0" (the vendor app's success response)."""
        if len(body) == 5 and body[2] == 7 and self.night_vision_sent is not None:
            self.state["night_vision"] = self.night_vision_sent

    def night_vision(self, value):
        # Vendor app IRLightMenu: 0 off, 1 on, 2 auto; sent as 0x8301 selector 7 (CameraCMDType IR).
        if type(value) is not int or value not in (0, 1, 2):
            raise ValueError("Night vision must be 0 (off), 1 (on) or 2 (auto)")
        command = self.command
        if command is None:
            raise ValueError("Camera offline")
        # Vendor cloud sends the app's text "content": selector, 2-byte length, ASCII value ("07 0001 31" = on).
        self.night_vision_sent = value
        command(0x8301, bytes([7]) + struct.pack(">H", 1) + str(value).encode())
        self.log("camera-command", selector=7, value=value)
        return {"sent": True, "night_vision": value}

    def receiving(self, ip):
        return ip == self.state["ip"] and time.time() - self.state["last_contact"] <= 180

    def summary(self):
        now = time.time()
        recording = self.recorder.status()
        return {
            "id": self.id,
            "name": self.name,
            "uid": self.entry["uid"],
            "connected": self.state["connected"],
            "live": bool(self.state["frame_time"]) and now - self.state["frame_time"] <= 3,
            "ip": self.state["ip"],
            "firmware": self.state["firmware"],
            "width": self.state["width"],
            "height": self.state["height"],
            "recording": recording["recording"],
            "night_vision": self.state["night_vision"],
            "motion": recording["settings"]["motion"],
            "noise": recording["settings"]["noise"],
            "error": recording["error"],
        }

    def disconnect(self):
        writer = self.active
        if writer is not None and LOOP is not None:
            LOOP.call_soon_threadsafe(writer.close)

    def close(self):
        self.disconnect()
        self.recorder.shutdown()
        if self.uploader:
            self.uploader.stop()


class Registry:
    """All cameras. Readers take a snapshot of the dicts; changes replace them under a lock."""

    def __init__(self, entries):
        self.lock = threading.Lock()
        self.items = {}
        self.unknown = {}  # devices that tried to sign in with an ID not in the config
        for entry in entries:
            self.items[entry["id"]] = Camera(entry)
        self.relabel()

    def all(self):
        return list(self.items.values())

    def default(self):
        return next(iter(self.items.values()))

    def get(self, camera_id):
        return self.items.get(camera_id)

    def by_uid(self, uid):
        uid = uid.lower()
        return next((c for c in self.all() if c.uid.lower() == uid), None)

    def by_ssrc(self, ssrc):
        return next((c for c in self.all() if c.ssrc == ssrc), None)

    def receiving(self, ip):
        return any(c.receiving(ip) for c in self.all())

    def seen(self, uid, ip, firmware):
        if not UID_PATTERN.fullmatch(uid) or self.by_uid(uid.encode()):
            return
        with self.lock:
            if uid not in self.unknown and len(self.unknown) >= 16:
                self.unknown.pop(next(iter(self.unknown)))
            self.unknown[uid] = {"uid": uid, "ip": ip, "firmware": firmware, "last_seen": time.time()}

    def relabel(self):
        several = len(self.items) > 1
        for camera in self.items.values():
            if camera.uploader:
                camera.uploader.label = camera.name if several else None

    def entries(self):
        return [c.entry for c in self.items.values()]

    def save(self, entries):
        check_unique(entries)
        save_config(args.config, CONFIG, entries)

    def add(self, uid, name):
        with self.lock:
            entries = self.entries()
            entry = check_entry(
                {"id": next_id(entries, DATA), "name": name, "uid": str(uid)}, CONFIG.get("storage_limit_gib", 2)
            )
            self.save(entries + [entry])
            self.items = {**self.items, entry["id"]: Camera(entry)}
            self.unknown.pop(entry["uid"], None)
            self.relabel()
        log("camera-added", camera=entry["id"], uid=entry["uid"], name=entry["name"])
        return entry

    def rename(self, camera, name):
        with self.lock:
            entry = {**camera.entry, "name": clean_name(name)}
            self.save([entry if e["id"] == camera.id else e for e in self.entries()])
            camera.entry = entry
            self.relabel()
        return entry

    def remove(self, camera):
        with self.lock:
            if len(self.items) == 1:
                raise ValueError("Keep at least one camera")
            self.save([e for e in self.entries() if e["id"] != camera.id])
            self.items = {k: v for k, v in self.items.items() if k != camera.id}
            self.relabel()
        # shortcut: saved files stay in the camera's folder and its uploader runs until restart, so pending clips still reach Telegram
        camera.disconnect()
        camera.recorder.shutdown()
        log("camera-removed", camera=camera.id)


cameras = None


HTML = (BASE / "viewer.html").read_bytes()


class Viewer(BaseHTTPRequestHandler):
    def valid_credentials(self, username, password):
        return hmac.compare_digest(username, CONFIG["username"].encode()) and hmac.compare_digest(
            hashlib.sha256(password).hexdigest(), CONFIG["password_sha256"]
        )

    def valid_session(self):
        try:
            header = self.headers.get("Cookie", "")
            if len(header) > 4096:
                return False
            cookie = SimpleCookie(header)
            value = cookie["open_ziot_session"].value
            payload, signature = value.rsplit(".", 1)
            expiry, nonce = payload.split(".", 1)
            if not re.fullmatch(r"[0-9a-f]{32}", nonce):
                return False
            now = time.time()
            return now < int(expiry) <= now + SESSION_SECONDS and hmac.compare_digest(
                signature, hmac.new(SESSION_KEY, payload.encode(), hashlib.sha256).hexdigest()
            )
        except (KeyError, ValueError, TypeError, CookieError):
            return False

    def authenticated(self):
        if self.valid_session():
            return True
        auth = self.headers.get("Authorization", "")
        try:
            if not auth.startswith("Basic ") or len(auth) > 2048:
                raise ValueError()
            credentials = base64.b64decode(auth[6:], validate=True)
            username, password = credentials.split(b":", 1)
            valid = self.valid_credentials(username, password)
        except (ValueError, TypeError):
            valid = False
        if not valid:
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Open ZIOT", charset="UTF-8"')
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
        return valid

    def login_page(self, failed=False):
        body = (
            """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="dark"><title>Sign in · Open ZIOT</title>
<style>*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b1016;color:#e8eef5;font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;padding:20px}main{width:100%;max-width:380px;background:#141b24;border:1px solid #273341;border-radius:14px;padding:28px}h1{display:flex;align-items:center;gap:10px;font-size:22px;margin:0 0 4px}h1 i{width:12px;height:12px;border-radius:50%;background:#4c9bf5;box-shadow:0 0 0 4px rgba(76,155,245,.2)}p{color:#8d9fb2;margin:0 0 20px}label{display:block;margin:16px 0;color:#8d9fb2;font-size:13px}input,button{width:100%;font:inherit;min-height:44px;padding:10px 12px;border-radius:10px;border:1px solid #273341}input{display:block;margin-top:6px;background:#1c2531;color:#e8eef5}input:focus,button:focus{outline:2px solid #4c9bf5;outline-offset:2px}button{margin-top:8px;background:#4c9bf5;border-color:#4c9bf5;color:#06121f;font-weight:700;cursor:pointer}.alert{color:#ffc35c;background:#2a2214;border:1px solid #5a4620;border-radius:10px;padding:9px 12px}</style>
<main><h1><i></i>Open ZIOT</h1><p>Sign in to view your cameras.</p>"""
            + ('<p class="alert" role="alert">Incorrect username or password.</p>' if failed else "")
            + """<form method="post"><label>Username<input name="username" autocomplete="username" autocapitalize="none" autofocus required maxlength="256"></label>
<label>Password<input name="password" type="password" autocomplete="current-password" required maxlength="1024"></label>
<button type="submit">Sign in</button></form></main></html>"""
        ).encode()
        self.send_response(403 if failed else 200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def login(self):
        if (
            self.headers.get("Origin") != ORIGIN
            or self.headers.get("Content-Type", "").split(";", 1)[0]
            != "application/x-www-form-urlencoded"
        ):
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError()
            form = parse_qs(self.rfile.read(length).decode(), max_num_fields=4)
            username = form.get("username", [""])[0].encode()
            password = form.get("password", [""])[0].encode()
            if not self.valid_credentials(username, password):
                return self.login_page(failed=True)
        except (ValueError, UnicodeError):
            self.send_error(400)
            return
        payload = str(int(time.time()) + SESSION_SECONDS) + "." + secrets.token_hex(16)
        value = payload + "." + hmac.new(SESSION_KEY, payload.encode(), hashlib.sha256).hexdigest()
        cookie = SimpleCookie()
        cookie["open_ziot_session"] = value
        cookie["open_ziot_session"]["path"] = VIEWER_PATH
        cookie["open_ziot_session"]["httponly"] = True
        cookie["open_ziot_session"]["secure"] = url.scheme == "https"
        cookie["open_ziot_session"]["samesite"] = "Strict"
        cookie["open_ziot_session"]["max-age"] = SESSION_SECONDS
        self.send_response(303)
        self.send_header("Location", VIEWER_PATH)
        self.send_header("Set-Cookie", cookie["open_ziot_session"].OutputString())
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def route(self):
        """'/cam/<id>/x' addresses camera <id>; plain '/x' is the first camera (Home Assistant, older apps)."""
        parsed = urlsplit(self.path)
        match = re.fullmatch(r"/cam/([a-z0-9-]{1,32})(/.*)?", parsed.path)
        if not match:
            return cameras.default(), parsed.path, parsed
        if match[2] is None:
            self.send_response(301)
            self.send_header("Location", match[1] + "/")  # relative: works behind a path prefix
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None, None, parsed
        camera = cameras.get(match[1])
        if camera is None:
            self.send_error(404, "Unknown camera")
        return camera, match[2], parsed

    def do_GET(self):
        if urlsplit(self.path).path == "/login":
            return self.login_page()
        if not self.authenticated():
            return
        camera, path, parsed = self.route()
        if camera is None:
            return
        state, recorder = camera.state, camera.recorder
        if path == "/":
            body = HTML
            kind = "text/html; charset=utf-8"
            code = 200
        elif path == "/status.json":
            body = json.dumps(
                {
                    "camera": camera.id,
                    "name": camera.name,
                    "connected": state["connected"],
                    "frames": state["frames"],
                    "frame_age_seconds": round(time.time() - state["frame_time"], 2)
                    if state["frame_time"]
                    else None,
                    "width": state["width"],
                    "height": state["height"],
                    "quantization_mean": state["quantization"],
                    "audio_packets": state["audio_packets"],
                    "audio_age_seconds": round(time.time() - state["audio_time"], 2)
                    if state["audio_time"]
                    else None,
                    "properties": state["properties"],
                    "night_vision": state["night_vision"],
                }
            ).encode()
            kind = "application/json"
            code = 200
        elif path == "/audio.json":
            try:
                after = max(0, int(parse_qs(parsed.query).get("after", ["0"])[0]))
            except ValueError:
                after = 0
            with camera.audio_lock:
                recent = [p for p in camera.audio if time.time() - p["received"] < 1]
                packets = recent[-4:] if after == 0 else [p for p in recent if p["id"] > after]
                body = json.dumps(
                    {
                        "packets": [
                            {k: v for k, v in p.items() if k != "received"} for p in packets
                        ],
                        "latest": state["audio_packets"],
                        "age_seconds": round(time.time() - state["audio_time"], 2)
                        if state["audio_time"]
                        else None,
                    }
                ).encode()
            kind = "application/json"
            code = 200
        elif path == "/snapshot.jpg":
            body = state["jpeg"]
            if body is None or time.time() - state["frame_time"] > 3:
                body = b"Camera offline"
                code = 503
                kind = "text/plain"
            else:
                code = 200
                kind = "image/jpeg"
        elif path == "/cameras.json":
            body = json.dumps(
                {
                    "current": camera.id,
                    "cameras": [c.summary() for c in cameras.all()],
                    "unknown": sorted(cameras.unknown.values(), key=lambda d: -d["last_seen"]),
                },
                ensure_ascii=False,
            ).encode()
            kind = "application/json"
            code = 200
        elif path == "/recording.json":
            body = json.dumps(recorder.status()).encode()
            kind = "application/json"
            code = 200
        elif path == "/files.json":
            body = json.dumps(recorder.files()).encode()
            kind = "application/json"
            code = 200
        elif path.startswith("/files/"):
            return self.media(recorder, path[7:])
        elif path == "/stream.mjpeg":
            return self.stream(camera)
        else:
            code = 404
            body = b"Not found"
            kind = "text/plain"
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' blob:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'",
        )
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def stream(self, camera):
        """MJPEG (multipart/x-mixed-replace) for Home Assistant, go2rtc, VLC."""
        state = camera.state
        if not camera.streams.acquire(blocking=False):
            self.send_error(503, "Too many streams")
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            sent = None
            idle_since = time.time()
            while time.time() - idle_since < 60:
                frame = state["jpeg"]
                if frame is None or frame is sent or time.time() - state["frame_time"] > 3:
                    time.sleep(0.05)
                    continue
                self.wfile.write(
                    b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                    + str(len(frame)).encode()
                    + b"\r\n\r\n"
                    + frame
                    + b"\r\n"
                )
                self.wfile.flush()
                sent = frame
                idle_since = time.time()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            camera.streams.release()

    def media(self, recorder, name):
        try:
            path = recorder.resolve(name)
            size = path.stat().st_size
        except (ValueError, FileNotFoundError):
            self.send_error(404)
            return
        start = 0
        end = size - 1
        code = 200
        requested = self.headers.get("Range")
        if requested:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested)
            if not match or not any(match.groups()):
                self.send_error(416)
                return
            left, right = match.groups()
            if left:
                start = int(left)
                end = min(int(right), end) if right else end
            else:
                start = max(0, size - int(right))
            if start > end or start >= size:
                self.send_error(416)
                return
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", "video/mp4" if path.suffix == ".mp4" else "image/jpeg")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with path.open("rb") as source:
                source.seek(start)
                remaining = end - start + 1
                while remaining:
                    chunk = source.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, FileNotFoundError):
            pass

    def do_POST(self):
        if self.path == "/login":
            return self.login()
        if not self.authenticated():
            return
        camera, path, _ = self.route()
        if camera is None:
            return
        recorder = camera.recorder
        if (
            path != "/control"
            or self.headers.get("X-Camera-Control") != "1"
            or self.headers.get("Origin") != ORIGIN
            or self.headers.get("Content-Type") != "application/json"
        ):
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError("Invalid request size")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("Invalid request")
            action = data.get("action")
            if action == "start":
                result = recorder.start()
            elif action == "stop":
                result = recorder.stop()
            elif action == "settings":
                result = recorder.configure(data.get("settings", {}))
            elif action == "photo":
                result = recorder.photo()
            elif action == "delete":
                recorder.delete(data.get("name", ""))
                result = {"deleted": True}
            elif action == "night_vision":
                result = camera.night_vision(data.get("value"))
            elif action == "add_camera":
                result = cameras.add(data.get("uid", ""), data.get("name", ""))
            elif action == "rename_camera":
                result = cameras.rename(camera, data.get("name", ""))
            elif action == "remove_camera":
                cameras.remove(camera)
                result = {"removed": camera.id}
            else:
                raise ValueError("Unknown action")
            body = json.dumps(result, ensure_ascii=False).encode()
            code = 200
        except (ValueError, TypeError, OSError) as error:
            body = json.dumps({"error": str(error)}).encode()
            code = 400
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Datagram(asyncio.DatagramProtocol):
    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        if len(data) >= 20 and data[:2] == b"\0\1":
            if not cameras.receiving(addr[0]):
                return
            mapped = (
                struct.pack(">HH", 1, 8)
                + b"\0\1"
                + struct.pack(">H", addr[1])
                + socket.inet_aton(addr[0])
            )
            if data[4:8] == bytes.fromhex("2112a442"):
                xip = bytes(
                    a ^ b for a, b in zip(socket.inet_aton(addr[0]), bytes.fromhex("2112a442"))
                )
                mapped += (
                    struct.pack(">HH", 0x20, 8)
                    + b"\0\1"
                    + struct.pack(">H", addr[1] ^ 0x2112)
                    + xip
                )
            self.transport.sendto(
                struct.pack(">HH", 0x101, len(mapped)) + data[4:20] + mapped, addr
            )
        elif len(data) >= 12 and data[0] >> 6 == 2:
            camera = cameras.by_ssrc(struct.unpack_from(">I", data, 8)[0])
            if camera is None or not camera.receiving(addr[0]):
                return
            state, audio = camera.state, camera.audio
            if data[1] & 127 == 0:
                cursor = 12 + 4 * (data[0] & 15)
                end = len(data)
                if data[0] & 16:
                    if end < cursor + 4:
                        return
                    cursor += 4 + 4 * struct.unpack_from(">H", data, cursor + 2)[0]
                if data[0] & 32:
                    padding = data[-1]
                    if not padding or padding > end - cursor:
                        return
                    end -= padding
                if end <= cursor or end - cursor > 2048:
                    return
                stamp = struct.unpack_from(">I", data, 4)[0]
                with camera.audio_lock:
                    if (
                        audio
                        and time.time() - state["audio_time"] < 2
                        and ((stamp - audio[-1]["timestamp"]) & 0xFFFFFFFF) > 0x7FFFFFFF
                    ):
                        return
                    if audio and stamp == audio[-1]["timestamp"]:
                        return
                    state["audio_packets"] += 1
                    state["audio_time"] = time.time()
                    audio.append(
                        {
                            "id": state["audio_packets"],
                            "timestamp": stamp,
                            "data": base64.b64encode(data[cursor:end]).decode(),
                            "received": state["audio_time"],
                        }
                    )
                camera.recorder.on_audio(data[cursor:end])
                return
            receivers = camera.receivers
            if addr not in receivers:
                if len(receivers) >= 4:
                    receivers.pop(next(iter(receivers)))
                receivers[addr] = JpegReceiver()
            receiver = receivers[addr]
            image = receiver.receive(data)
            if image:
                state["jpeg"] = image
                state["frame_time"] = time.time()
                state["frames"] += 1
                state["width"] = receiver.width
                state["height"] = receiver.height
                state["quantization"] = receiver.quantization
                camera.recorder.on_frame(image)
                if state["frames"] == 1 or state["frames"] % 500 == 0:
                    camera.log("video", frames=state["frames"], jpeg_bytes=len(image))


async def main():
    global cameras, LOOP
    LOOP = asyncio.get_running_loop()
    cameras = Registry(CAMERA_LIST)
    connections = set()

    async def signaling(reader, writer):
        connections.add(writer)
        peer = writer.get_extra_info("peername")
        buffer = b""
        seq = 0
        started = False
        maintenance = None
        camera = None  # known after the camera signs in with its ID

        def send(cmd, body=b""):
            nonlocal seq
            seq = (seq + 1) & 65535
            writer.write(camera.packet(cmd, seq, body))

        async def maintain():
            state = camera.state
            await asyncio.sleep(5)
            send(0x9003, PUBLIC.ljust(20, b"\0") + struct.pack(">H", CONFIG["rtp_port"]))
            await writer.drain()
            await asyncio.sleep(1)
            send(0x8005)
            await writer.drain()
            camera.log("relay-start")
            last_retry = time.time()
            while True:
                await asyncio.sleep(10)
                # Reference live timeout is 35 seconds; camera keepalives can be delayed.
                send(0x8002)
                await writer.drain()
                if time.time() - state["frame_time"] > 15 and time.time() - last_retry > 30:
                    send(0x8005)
                    await writer.drain()
                    last_retry = time.time()
                    camera.log("relay-retry")

        log("tcp-connect", source=peer[0] if peer else None)
        unknown_logged = 0
        try:
            while True:
                data = await asyncio.wait_for(reader.read(4096), 90)
                if not data:
                    break
                buffer += data
                while len(buffer) >= 10:
                    # TXW817_D firmware opens signaling with an HTTP request; record it whole.
                    if buffer[:4] in (b"GET ", b"POST", b"PUT ", b"HEAD"):
                        if b"\r\n\r\n" not in buffer and len(buffer) < 8192:
                            break
                        log("http-request", text=buffer[:4096].decode("latin-1"))
                        raise ValueError("HTTP request on signaling port")
                    # Rejections carry the raw bytes so other firmware variants can be diagnosed.
                    if not buffer.startswith(b"\x86\x86"):
                        raise ValueError("Invalid prefix: " + buffer[:64].hex())
                    cmd, length, cseq, uidlen = struct.unpack(">HHHH", buffer[2:10])
                    if length > 2048 or not 8 <= uidlen <= 32 or length < uidlen:
                        raise ValueError("Invalid length: " + buffer[:64].hex())
                    if len(buffer) < length + 12:
                        break
                    raw, buffer = buffer[: length + 12], buffer[length + 12 :]
                    if raw[-1] != 13 or functools.reduce(operator.xor, raw[:-2], 0) != raw[-2]:
                        raise ValueError("Bad checksum: " + raw[:64].hex())
                    uid = raw[10 : 10 + uidlen]
                    if camera is None:
                        camera = cameras.by_uid(uid)
                        if camera is None:
                            # Listed in the viewer so a newly provisioned camera can be added with one click.
                            cameras.seen(
                                uid.decode(errors="replace"),
                                peer[0] if peer else None,
                                raw[10 + uidlen : -2].rstrip(b"\0").decode(errors="replace") if cmd == 1 else None,
                            )
                            raise ValueError(
                                "Unexpected device id "
                                + uid.decode(errors="replace")
                                + " (not a configured camera; add it from the viewer)"
                            )
                    elif uid.lower() != camera.uid.lower():
                        raise ValueError("Device id changed during the connection")
                    elif cameras.get(camera.id) is not camera:
                        raise ValueError("Camera was removed")
                    state = camera.state
                    if cmd not in (1, 2, 4, 0x21, 0x1201, 0x1301) and unknown_logged < 50:
                        unknown_logged += 1
                        camera.log("unknown-command", command=hex(cmd), body=raw[10 + uidlen : -2][:256].hex())
                    if camera.active is not writer:
                        if cmd != 1:
                            raise ValueError("Login required")
                        if camera.active is not None and not camera.active.is_closing():
                            camera.active.close()
                        camera.active = writer
                        camera.command = lambda c, b, w=writer: LOOP.call_soon_threadsafe(
                            lambda: None if w.is_closing() else send(c, b)
                        )
                        state["ip"] = peer[0]
                        state["connected"] = True
                        state["firmware"] = raw[10 + uidlen : -2].rstrip(b"\0").decode(errors="replace")
                        state["night_vision"] = None
                        with camera.audio_lock:
                            camera.audio.clear()
                        camera.log("camera-connected", source=peer[0], firmware=state["firmware"])
                    state["last_contact"] = time.time()
                    if cmd == 4:
                        camera.report(raw[10 + uidlen : -2])
                        state["properties"] = raw[10 + uidlen : -2].hex()
                        camera.log("properties", body=state["properties"])
                    if cmd == 0x1301:
                        camera.confirm(raw[10 + uidlen : -2])
                    if cmd in (0x1301, 0x1201):
                        camera.log("control-response", command=hex(cmd), body=raw[10 + uidlen : -2].hex())
                    if cmd == 1:
                        send(
                            0x8000,
                            struct.pack(">H", cseq)
                            + PUBLIC.ljust(20, b"\0")
                            + b"\0\0"
                            + struct.pack(">H", CONFIG["rtp_port"])
                            + PUBLIC.ljust(32, b"\0")
                            + struct.pack(">H", CONFIG["stun_port"]),
                        )
                    elif cmd == 0x21:
                        send(0x8021, struct.pack(">I", int(time.time())))
                    elif cmd == 2:
                        send(0x8001, struct.pack(">HHB", cseq, cmd, 0))
                        send(0x8002)
                    elif cmd < 0x8000:
                        send(0x8001, struct.pack(">HHB", cseq, cmd, 0))
                    await writer.drain()
                    if cmd in (0x21, 2) and not started:
                        started = True
                        maintenance = asyncio.create_task(maintain())
        except (OSError, TimeoutError, ValueError) as exc:
            (camera.log if camera else log)("connection-ended", reason=str(exc))
        finally:
            connections.discard(writer)
            if maintenance:
                maintenance.cancel()
                await asyncio.gather(maintenance, return_exceptions=True)
            if camera and camera.active is writer:
                camera.active = None
                camera.command = None
                camera.state["connected"] = False
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    http = ThreadingHTTPServer((CONFIG.get("http_bind", "127.0.0.1"), CONFIG["http_port"]), Viewer)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    loop = asyncio.get_running_loop()
    transports = []
    for port in (CONFIG["stun_port"], CONFIG["rtp_port"]):
        transport, _ = await loop.create_datagram_endpoint(
            Datagram, local_addr=(CONFIG.get("ingest_bind", "0.0.0.0"), port)
        )
        transports.append(transport)
    server = await asyncio.start_server(
        signaling, CONFIG.get("ingest_bind", "0.0.0.0"), CONFIG["signaling_port"]
    )
    log("listening", viewer_port=CONFIG["http_port"], cameras=[c.id for c in cameras.all()])
    stopping = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stopping.set)
    try:
        async with server:
            await stopping.wait()
            server.close()
            for writer in tuple(connections):
                writer.close()
    finally:
        http.shutdown()
        for camera in cameras.all():
            await asyncio.to_thread(camera.close)
        await asyncio.to_thread(ENCODER.shutdown, wait=True)
        for transport in transports:
            transport.close()


if __name__ == "__main__":
    asyncio.run(main())
