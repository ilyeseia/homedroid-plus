"""Moves finished clips/photos to Telegram through a Tele2Drive WebDAV server (PUT), then frees the disk."""

import http.client, json, os, re, threading, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

FINISHED = re.compile(r"(\d{8}T\d{6})Z-[0-9a-f]{8}\.(mp4|jpg)")
KINDS = {"mp4": "تسجيل", "jpg": "صورة"}  # Telegram shows the file name: "تسجيل رقم 3 - 18-12-2026 - 17h05.mp4"


class Uploader:
    busy = threading.Lock()  # one upload at a time across all cameras: the Telegram link is slow

    def __init__(self, root, options, logger):
        self.root = Path(root)
        url = urlsplit(options.get("url", "http://127.0.0.1:8098"))
        if url.scheme != "http" or not url.hostname:
            raise ValueError("tele2drive.url must be http://host:port")
        self.host, self.port = url.hostname, url.port or 80
        self.token_file = Path(options.get("token_file", "/etc/tele2drive/token"))
        self.folder = options.get("folder", "Camera").strip("/")
        self.delete = options.get("delete_after_upload", True)
        self.interval = options.get("scan_seconds", 15)
        self.zone = ZoneInfo(options.get("timezone", "Africa/Algiers"))
        self.counter_file = self.root / "telegram-counter.json"  # per-day numbers, kept across restarts
        self.log = logger
        self.stopping = threading.Event()
        self.failing = False
        self.label = None  # camera name added to file names when several cameras upload to one folder
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.stopping.set()
        self.thread.join(timeout=5)

    def pending(self):
        now = time.time()
        for path in sorted(self.root.iterdir()):
            match = FINISHED.fullmatch(path.name)
            # Photos are written in place: wait until the file has been quiet for a few seconds.
            if match and not (self.root / (path.name + ".uploaded")).exists():
                try:
                    if now - path.stat().st_mtime > 5:
                        yield path, self.remote_name(match)
                except FileNotFoundError:
                    pass

    def counters(self):
        try:
            return json.loads(self.counter_file.read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def remote_name(self, match):
        # Local date/time of the clip start; the number is only taken once the upload succeeds.
        stamp = datetime.strptime(match.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc).astimezone(self.zone)
        kind = KINDS[match.group(2)]
        number = self.counters().get(f"{stamp:%Y-%m-%d} {kind}", 0) + 1
        label = f" - {self.label}" if self.label else ""
        name = f"{kind} رقم {number}{label} - {stamp:%d-%m-%Y} - {stamp:%Hh%M}.{match.group(2)}"
        return "/".join((self.folder, f"{stamp:%Y-%m-%d}", name))

    def count(self, remote):
        day, name = remote.split("/")[-2:]
        key = f"{day} {name.split(' ', 1)[0]}"
        counters = {k: v for k, v in self.counters().items() if k[:10] >= day[:8] + "01"}  # keep this month only
        counters[key] = counters.get(key, 0) + 1
        tmp = self.counter_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(counters))
        os.replace(tmp, self.counter_file)

    def put(self, path, remote):
        token = self.token_file.read_text().strip()
        size = path.stat().st_size
        connection = http.client.HTTPConnection(self.host, self.port, timeout=1800)  # Telegram from this box can be slow; a timeout restarts the whole upload
        try:
            with path.open("rb") as body:
                connection.request(
                    "PUT",
                    "/" + quote(remote),
                    body=body,
                    headers={
                        "Authorization": "Bearer " + token,
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(size),
                    },
                )
                response = connection.getresponse()
                detail = response.read(300)
            if not 200 <= response.status < 300:
                raise OSError(f"Tele2Drive answered HTTP {response.status} {detail[:120]!r}")
        finally:
            connection.close()
        return size

    def upload(self, path, remote):
        with Uploader.busy:
            size = self.put(path, remote)
            self.count(remote)
        if self.delete:
            path.unlink(missing_ok=True)
            path.with_suffix(".json").unlink(missing_ok=True)
        else:
            (self.root / (path.name + ".uploaded")).touch()
        self.log("telegram-uploaded", file=remote, bytes=size, local_deleted=self.delete)

    def run(self):
        while not self.stopping.wait(self.interval):
            try:
                for path, remote in self.pending():
                    if self.stopping.is_set():
                        return
                    self.upload(path, remote)
                    self.failing = False
            except (OSError, http.client.HTTPException) as error:
                if not self.failing:  # one log line per outage, then retry quietly
                    self.log("telegram-upload-error", reason=str(error))
                self.failing = True
