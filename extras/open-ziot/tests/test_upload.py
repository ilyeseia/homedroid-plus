"""Uploader against a fake Tele2Drive WebDAV server: no Telegram involved."""

import os, sys, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from telegram_upload import Uploader


class FakeDav(BaseHTTPRequestHandler):
    status = 201
    received = []

    def do_PUT(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        type(self).received.append((self.path, self.headers["Authorization"], body))
        self.send_response(type(self).status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


class UploadTest(unittest.TestCase):
    def test_upload_and_retry(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeDav)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "rec"
            root.mkdir()
            token = Path(directory) / "token"
            token.write_text("secret-token\n")
            old = time.time() - 60
            clip = root / "20261217T101500Z-0123abcd.mp4"
            clip.write_bytes(b"video")
            (root / "20261217T101500Z-0123abcd.json").write_text("{}")
            fresh = root / "20261217T101600Z-89abcdef.jpg"  # still being written
            fresh.write_bytes(b"photo")
            partial = root / "20261217T101700Z-00000000.part.mp4"
            partial.write_bytes(b"x")
            os.utime(clip, (old, old))
            os.utime(partial, (old, old))
            logs = []
            uploader = Uploader(
                root,
                {"url": f"http://127.0.0.1:{server.server_port}", "token_file": str(token)},
                lambda event, **fields: logs.append(event),
            )

            FakeDav.status = 500  # Tele2Drive down: the file stays for the next scan
            for _ in range(2):
                with self.assertRaises(OSError):
                    for path, remote in uploader.pending():
                        uploader.upload(path, remote)
            self.assertTrue(clip.exists())

            FakeDav.status = 201
            FakeDav.received.clear()
            for path, remote in uploader.pending():
                uploader.upload(path, remote)
            # Local (Algiers) date and time in a readable name; the failed attempts did not use up a number.
            self.assertEqual(
                FakeDav.received,
                [("/Camera/2026-12-17/" + quote("تسجيل رقم 1 - 17-12-2026 - 11h15.mp4"), "Bearer secret-token", b"video")],
            )
            self.assertFalse(clip.exists())
            self.assertFalse((root / "20261217T101500Z-0123abcd.json").exists())
            self.assertTrue(fresh.exists() and partial.exists())
            self.assertEqual(logs, ["telegram-uploaded"])

            # Numbers go on per day and per kind; 23:30 UTC is already the next day in Algiers.
            FakeDav.received.clear()
            for name in ("20261217T120000Z-11111111.mp4", "20261217T233000Z-22222222.mp4"):
                (root / name).write_bytes(b"v")
                os.utime(root / name, (old, old))
            os.utime(fresh, (old, old))
            for path, remote in uploader.pending():
                uploader.upload(path, remote)
            self.assertEqual(
                [unquote(p) for p, _, _ in FakeDav.received],
                [
                    "/Camera/2026-12-17/صورة رقم 1 - 17-12-2026 - 11h16.jpg",
                    "/Camera/2026-12-17/تسجيل رقم 2 - 17-12-2026 - 13h00.mp4",
                    "/Camera/2026-12-18/تسجيل رقم 1 - 18-12-2026 - 00h30.mp4",
                ],
            )

            # With several cameras the camera name goes into the file name.
            FakeDav.received.clear()
            uploader.label = "حديقة"
            (root / "20261218T120000Z-33333333.mp4").write_bytes(b"v")
            os.utime(root / "20261218T120000Z-33333333.mp4", (old, old))
            for path, remote in uploader.pending():
                uploader.upload(path, remote)
            self.assertEqual(
                [unquote(p) for p, _, _ in FakeDav.received],
                ["/Camera/2026-12-18/تسجيل رقم 2 - حديقة - 18-12-2026 - 13h00.mp4"],
            )
        server.shutdown()


if __name__ == "__main__":
    unittest.main()
