"""Exercise a configured receiver with a synthetic stock-protocol camera."""

import base64, functools, hashlib, io, json, operator, socket, struct, subprocess, sys, tempfile, time, unittest
from pathlib import Path
import urllib.request, urllib.error
from http.client import HTTPConnection
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

UID = b"121212121212"


def cloud(command, sequence, body=b"", uid=UID):
    value = (
        b"\x86\x86"
        + struct.pack(">HHHH", command, len(uid) + len(body), sequence, len(uid))
        + uid
        + body
    )
    return value + bytes([functools.reduce(operator.xor, value, 0), 13])


def jpeg_rtp(uid=UID, size=(64, 48)):
    output = io.BytesIO()
    Image.new("RGB", size, "purple").save(output, "JPEG", quality=75, subsampling=2)
    jpeg = output.getvalue()
    cursor = 2
    tables = {}
    while cursor < len(jpeg):
        marker = jpeg[cursor + 1]
        length = struct.unpack_from(">H", jpeg, cursor + 2)[0]
        body = jpeg[cursor + 4 : cursor + 2 + length]
        if marker == 0xDB:
            for offset in range(0, len(body), 65):
                tables[body[offset]] = body[offset + 1 : offset + 65]
        if marker == 0xDA:
            entropy = jpeg[cursor + 2 + length : -2]
            break
        cursor += 2 + length
    for index, offset in enumerate(range(0, len(entropy), 1000)):
        chunk = entropy[offset : offset + 1000]
        last = offset + len(chunk) == len(entropy)
        header = bytes([0]) + offset.to_bytes(3, "big") + bytes([1, 255, size[0] // 8, size[1] // 8])
        if offset == 0:
            header += struct.pack(">BBH", 0, 0, 128) + tables[0] + tables[1]
        yield (
            struct.pack(">BBHII", 128, 26 | (128 if last else 0), index, 90000, int(uid[-8:], 16))
            + header
            + chunk
        )


def port(kind):
    with socket.socket(socket.AF_INET, kind) as value:
        value.bind(("127.0.0.1", 0))
        return value.getsockname()[1]


class ReceiverTest(unittest.TestCase):
    def test_configured_receiver(self):
        with tempfile.TemporaryDirectory(prefix="open-ziot-server-test-") as directory:
            root = Path(directory)
            http = port(socket.SOCK_STREAM)
            tcp = port(socket.SOCK_STREAM)
            rtp = port(socket.SOCK_DGRAM)
            stun = port(socket.SOCK_DGRAM)
            origin = "http://127.0.0.1:" + str(http)
            config = {
                "uid": UID.decode(),
                "public_ip": "127.0.0.1",
                "public_url": origin + "/",
                "username": "test",
                "password_sha256": hashlib.sha256(b"test-password").hexdigest(),
                "http_port": http,
                "signaling_port": tcp,
                "rtp_port": rtp,
                "stun_port": stun,
                "data_dir": str(root / "data"),
            }
            path = root / "config.json"
            path.write_text(json.dumps(config))
            with (root / "log.txt").open("w") as log:
                process = subprocess.Popen(
                    [sys.executable, str(ROOT / "server/camera_service.py"), "--config", str(path)],
                    stdout=log,
                    stderr=log,
                )
                try:
                    auth = "Basic " + base64.b64encode(b"test:test-password").decode()

                    def get(path, authenticated=True):
                        return urllib.request.urlopen(
                            urllib.request.Request(
                                origin + path,
                                headers={"Authorization": auth} if authenticated else {},
                            ),
                            timeout=3,
                        )

                    for _ in range(300):  # slow ARM boxes need >5 s to import Pillow
                        try:
                            with get("/status.json") as response:
                                json.load(response)
                            break
                        except OSError:
                            if process.poll() is not None:
                                raise AssertionError((root / "log.txt").read_text())
                            time.sleep(0.1)
                    else:
                        raise AssertionError("HTTP receiver did not start")
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        get("/audio.json", False)
                    self.assertEqual(error.exception.code, 401)
                    self.assertEqual(error.exception.headers["Content-Length"], "0")
                    self.assertEqual(error.exception.headers["Cache-Control"], "no-store")
                    self.assertEqual(error.exception.read(), b"")
                    with get("/login", False) as response:
                        self.assertIn(b'autocomplete="current-password"', response.read())

                    # Exercise the mobile form without HTTP Basic credentials.
                    connection = HTTPConnection("127.0.0.1", http, timeout=3)

                    def login(body, request_origin=origin):
                        connection.request(
                            "POST",
                            "/login",
                            body,
                            {
                                "Content-Type": "application/x-www-form-urlencoded",
                                "Origin": request_origin,
                            },
                        )
                        response = connection.getresponse()
                        response.read()
                        return response

                    self.assertEqual(login("username=test&password=wrong").status, 403)
                    self.assertEqual(
                        login(
                            "username=test&password=test-password", "https://wrong.example"
                        ).status,
                        403,
                    )
                    response = login("username=test&password=test-password")
                    self.assertEqual(response.status, 303)
                    self.assertEqual(response.getheader("Location"), "/")
                    cookie = response.getheader("Set-Cookie")
                    self.assertIn("HttpOnly", cookie)
                    self.assertIn("SameSite=Strict", cookie)
                    session = cookie.split(";", 1)[0]
                    for target in ("/", "/recording.json", "/files.json"):
                        connection.request("GET", target, headers={"Cookie": session})
                        response = connection.getresponse()
                        self.assertEqual(response.status, 200)
                        response.read()
                    connection.request("GET", "/", headers={"Cookie": session + "tampered"})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 401)
                    response.read()
                    connection.close()
                    with socket.create_connection(("127.0.0.1", tcp), timeout=3) as signaling:
                        signaling.sendall(cloud(1, 1, b"test-firmware\0"))
                        raw = signaling.recv(4096)
                        body = raw[10 + len(UID) : -2]
                        self.assertEqual(struct.unpack_from(">H", raw, 2)[0], 0x8000)
                        self.assertEqual(struct.unpack_from(">H", body, 24)[0], rtp)
                        self.assertEqual(struct.unpack_from(">H", body, 58)[0], stun)
                        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                            for packet in jpeg_rtp():
                                sender.sendto(packet, ("127.0.0.1", rtp))
                            sender.sendto(
                                struct.pack(">BBHII", 128, 0, 1, 256, int(UID[-8:], 16))
                                + bytes([128]) * 256,
                                ("127.0.0.1", rtp),
                            )
                        time.sleep(0.1)
                        with get("/snapshot.jpg") as response:
                            picture = Image.open(io.BytesIO(response.read()))
                            picture.load()
                            self.assertEqual(picture.size, (64, 48))
                        with self.assertRaises(urllib.error.HTTPError) as error:
                            get("/stream.mjpeg", False)
                        self.assertEqual(error.exception.code, 401)
                        with get("/stream.mjpeg") as response:
                            self.assertTrue(
                                response.headers["Content-Type"].startswith("multipart/x-mixed-replace")
                            )
                            part = response.read(len(b"--frame\r\n") + 200)
                            self.assertTrue(part.startswith(b"--frame\r\nContent-Type: image/jpeg"))
                            self.assertIn(b"\r\n\r\n\xff\xd8", part)
                        with get("/audio.json") as response:
                            self.assertTrue(json.load(response)["packets"])

                        def post(headers):
                            return urllib.request.urlopen(
                                urllib.request.Request(
                                    origin + "/control",
                                    data=b'{"action":"settings","settings":{"motion":true}}',
                                    headers={
                                        "Authorization": auth,
                                        "Content-Type": "application/json",
                                        "X-Camera-Control": "1",
                                        **headers,
                                    },
                                ),
                                timeout=3,
                            )

                        with self.assertRaises(urllib.error.HTTPError) as error:
                            post({"Origin": "https://wrong.example"})
                        self.assertEqual(error.exception.code, 403)
                        with post({"Origin": origin}) as response:
                            self.assertTrue(json.load(response)["settings"]["motion"])
                        # A camera announcing another ID is rejected, and the log names that ID.
                        other = b"999999999999"
                        frame = (
                            b"\x86\x86"
                            + struct.pack(">HHHH", 1, len(other) + 2, 1, len(other))
                            + other
                            + b"x\0"
                        )
                        frame += bytes([functools.reduce(operator.xor, frame, 0), 13])
                        with socket.create_connection(("127.0.0.1", tcp), timeout=3) as stranger:
                            stranger.sendall(frame)
                            self.assertEqual(stranger.recv(64), b"")
                        self.assertIn("Unexpected device id 999999999999", (root / "log.txt").read_text())
                        # The camera normally keeps signaling open indefinitely.
                        process.terminate()
                        process.wait(timeout=5)
                finally:
                    if process.poll() is None:
                        process.terminate()
                    process.wait(timeout=10)
                    self.assertEqual(process.returncode, 0, (root / "log.txt").read_text())


class MultiCameraTest(unittest.TestCase):
    """Two configured cameras on one receiver, plus adding, renaming and removing from the viewer."""

    def test_multiple_cameras(self):
        garden = b"343434343434"
        porch = b"565656565656"
        with tempfile.TemporaryDirectory(prefix="open-ziot-multi-test-") as directory:
            root = Path(directory)
            http, tcp = port(socket.SOCK_STREAM), port(socket.SOCK_STREAM)
            rtp, stun = port(socket.SOCK_DGRAM), port(socket.SOCK_DGRAM)
            origin = "http://127.0.0.1:" + str(http)
            path = root / "config.json"
            path.write_text(
                json.dumps(
                    {
                        "cameras": [
                            {"id": "cam1", "name": "Front", "uid": UID.decode(), "dir": "recordings"},
                            {"id": "garden", "name": "Garden", "uid": garden.decode()},
                        ],
                        "public_ip": "127.0.0.1",
                        "public_url": origin + "/",
                        "username": "test",
                        "password_sha256": hashlib.sha256(b"test-password").hexdigest(),
                        "http_port": http,
                        "signaling_port": tcp,
                        "rtp_port": rtp,
                        "stun_port": stun,
                        "data_dir": str(root / "data"),
                    }
                )
            )
            auth = "Basic " + base64.b64encode(b"test:test-password").decode()

            def get(target):
                return urllib.request.urlopen(
                    urllib.request.Request(origin + target, headers={"Authorization": auth}), timeout=3
                )

            def get_json(target):
                with get(target) as response:
                    return json.load(response)

            def control(target, body):
                request = urllib.request.Request(
                    origin + target,
                    data=json.dumps(body).encode(),
                    headers={
                        "Authorization": auth,
                        "Content-Type": "application/json",
                        "X-Camera-Control": "1",
                        "Origin": origin,
                    },
                )
                with urllib.request.urlopen(request, timeout=10) as response:
                    return json.load(response)

            def picture_size(target):
                with get(target) as response:
                    image = Image.open(io.BytesIO(response.read()))
                    image.load()
                    return image.size

            def sign_in(uid):
                connection = socket.create_connection(("127.0.0.1", tcp), timeout=3)
                connection.sendall(cloud(1, 1, b"fw-" + uid[-4:] + b"\0", uid))
                raw = connection.recv(4096)
                self.assertEqual(struct.unpack_from(">H", raw, 2)[0], 0x8000)
                self.assertEqual(raw[10 : 10 + len(uid)], uid)  # replies carry that camera's own ID
                return connection

            with (root / "log.txt").open("w") as log:
                process = subprocess.Popen(
                    [sys.executable, str(ROOT / "server/camera_service.py"), "--config", str(path)],
                    stdout=log,
                    stderr=log,
                )
                connections = []
                try:
                    for _ in range(300):
                        try:
                            get_json("/cameras.json")
                            break
                        except OSError:
                            if process.poll() is not None:
                                raise AssertionError((root / "log.txt").read_text())
                            time.sleep(0.1)
                    else:
                        raise AssertionError("HTTP receiver did not start")
                    connections += [sign_in(UID), sign_in(garden)]
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                        for uid, size in ((UID, (64, 48)), (garden, (48, 32))):
                            for packet in jpeg_rtp(uid, size):
                                sender.sendto(packet, ("127.0.0.1", rtp))
                        sender.sendto(
                            struct.pack(">BBHII", 128, 0, 1, 256, int(garden[-8:], 16)) + bytes([128]) * 256,
                            ("127.0.0.1", rtp),
                        )
                    time.sleep(0.2)
                    # Each camera keeps its own picture; plain paths stay on the first camera.
                    self.assertEqual(picture_size("/snapshot.jpg"), (64, 48))
                    self.assertEqual(picture_size("/cam/cam1/snapshot.jpg"), (64, 48))
                    self.assertEqual(picture_size("/cam/garden/snapshot.jpg"), (48, 32))
                    self.assertTrue(get_json("/cam/garden/audio.json")["packets"])
                    self.assertFalse(get_json("/audio.json")["packets"])
                    self.assertEqual(get_json("/cam/garden/status.json")["name"], "Garden")

                    # Night vision: the viewer sends 0x8301 07 0001 to that camera only; its 0x1301 reply confirms it.
                    camera = connections[1]
                    camera.sendall(cloud(4, 2, bytes.fromhex("0200070000000a0000"), garden))
                    time.sleep(0.2)
                    self.assertIsNone(get_json("/cam/garden/status.json")["night_vision"])
                    for bad in (5, "1", True):
                        with self.assertRaises(urllib.error.HTTPError) as error:
                            control("/cam/garden/control", {"action": "night_vision", "value": bad})
                        self.assertEqual(error.exception.code, 400)
                    self.assertEqual(
                        control("/cam/garden/control", {"action": "night_vision", "value": 1}),
                        {"sent": True, "night_vision": 1},
                    )
                    received = b""
                    deadline = time.time() + 3
                    while b"\x86\x86\x83\x01" not in received and time.time() < deadline:
                        received += camera.recv(4096)
                    start = received.index(b"\x86\x86\x83\x01")
                    frame = received[start : start + 12 + len(garden) + 4]
                    self.assertEqual(frame[10 : 10 + len(garden)], garden)
                    self.assertEqual(frame[10 + len(garden) : -2], b"\x07\x00\x01" + b"1")
                    self.assertEqual(frame[-2], functools.reduce(operator.xor, frame[:-2], 0))
                    camera.sendall(cloud(0x1301, 3, frame[6:8] + b"\x07\x01\x30", garden))
                    time.sleep(0.2)
                    self.assertEqual(get_json("/cam/garden/status.json")["night_vision"], 1)
                    self.assertIsNone(get_json("/status.json")["night_vision"])
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        get("/cam/nothing/snapshot.jpg")
                    self.assertEqual(error.exception.code, 404)
                    with get("/cam/garden/") as response:  # the viewer page per camera
                        self.assertIn(b"cameraBar", response.read())
                    listing = get_json("/cam/garden/cameras.json")
                    self.assertEqual(listing["current"], "garden")
                    self.assertEqual([c["id"] for c in listing["cameras"]], ["cam1", "garden"])
                    self.assertTrue(all(c["connected"] and c["live"] for c in listing["cameras"]))

                    # A camera that is not configured is refused, then offered in the listing.
                    with socket.create_connection(("127.0.0.1", tcp), timeout=3) as stranger:
                        stranger.sendall(cloud(1, 1, b"x\0", porch))
                        self.assertEqual(stranger.recv(64), b"")
                    self.assertEqual([d["uid"] for d in get_json("/cameras.json")["unknown"]], [porch.decode()])

                    with self.assertRaises(urllib.error.HTTPError) as error:
                        control("/control", {"action": "add_camera", "uid": garden.decode(), "name": "Twin"})
                    self.assertEqual(error.exception.code, 400)
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        control("/control", {"action": "add_camera", "uid": porch.decode(), "name": "a/b"})
                    self.assertEqual(error.exception.code, 400)
                    added = control("/control", {"action": "add_camera", "uid": porch.decode(), "name": "Porch"})
                    self.assertEqual(added["id"], "cam2")
                    self.assertEqual(control("/cam/garden/control", {"action": "rename_camera", "name": "حديقة"})["name"], "حديقة")
                    saved = json.loads(path.read_text(encoding="utf-8"))
                    self.assertNotIn("uid", saved)
                    self.assertEqual([c["name"] for c in saved["cameras"]], ["Front", "حديقة", "Porch"])
                    self.assertEqual(json.loads((root / "config.json.bak-multicam").read_text())["cameras"][1]["name"], "Garden")
                    listing = get_json("/cameras.json")
                    self.assertEqual(listing["unknown"], [])
                    connections.append(sign_in(porch))  # accepted without a restart

                    self.assertEqual(control("/cam/cam2/control", {"action": "remove_camera"}), {"removed": "cam2"})
                    self.assertEqual([c["id"] for c in get_json("/cameras.json")["cameras"]], ["cam1", "garden"])
                    self.assertEqual(connections[-1].recv(64), b"")  # its connection was closed
                    process.terminate()
                    process.wait(timeout=10)
                finally:
                    for connection in connections:
                        connection.close()
                    if process.poll() is None:
                        process.terminate()
                    process.wait(timeout=10)
                    self.assertEqual(process.returncode, 0, (root / "log.txt").read_text())
            # The saved file still loads, so the next start sees the same cameras.
            sys.path.insert(0, str(ROOT / "server"))
            from cameras import load_cameras

            self.assertEqual([c["id"] for c in load_cameras(json.loads(path.read_text(encoding="utf-8")))], ["cam1", "garden"])


if __name__ == "__main__":
    unittest.main()
