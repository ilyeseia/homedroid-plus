"""Exercise real recording/encoding and event triggers using synthetic media."""

import io, json, subprocess, tempfile, time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from PIL import Image
from camera_recorder import Recorder, decode_mulaw

decoded = decode_mulaw(bytes(range(256)))
reference = subprocess.run(
    [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "mulaw",
        "-ar",
        "8000",
        "-ac",
        "1",
        "-i",
        "pipe:0",
        "-f",
        "s16le",
        "pipe:1",
    ],
    input=bytes(range(256)),
    capture_output=True,
    check=True,
).stdout
assert decoded == reference
print("PCMU decoder matches ffmpeg for all 256 codewords", flush=True)


def picture(value, block=False):
    """Plain grey frame; block=True adds a white square over a quarter of it (something moving in)."""
    image = Image.new("RGB", (640, 480), (value, value, value))
    if block:
        image.paste((255, 255, 255), (0, 0, 320, 240))
    stream = io.BytesIO()
    image.save(stream, format="JPEG")
    return stream.getvalue()


with tempfile.TemporaryDirectory(prefix="x5-recorder-test-") as folder:
    state = {"jpeg": picture(0), "frame_time": time.time()}
    recorder = Recorder(folder, state, lambda event, **fields: print(event, fields, flush=True))

    def feed(seconds, changing=False, loud=False):
        stop = time.time() + seconds
        count = 0
        while time.time() < stop:
            state["frame_time"] = time.time()
            if changing:
                state["jpeg"] = picture(80, block=count >= 5)  # something walks in after 0.5 s and stays
            recorder.on_frame(state["jpeg"])  # the camera service hands over every frame (~10 fps here)
            for _ in range(3):
                recorder.on_audio(bytes([128 if loud else 255]) * 256)
            time.sleep(0.1)
            count += 1

    recorder.start()
    feed(1.2)
    recorder.stop()
    recorder.configure({"motion": True, "motion_percent": 5, "tail_seconds": 3})
    recorder.cooldown = 0
    feed(2.5, changing=True)
    assert recorder.active and recorder.active["reason"] == "motion", recorder.status()
    recorder.stop()

    # A lamp switched on (or night vision) brightens the whole picture: that is not motion.
    recorder.cooldown = 0
    recorder.background = None
    state["jpeg"] = picture(60)
    feed(1.5)
    state["jpeg"] = picture(140)
    feed(1.5)
    state["jpeg"] = picture(150)  # the camera's exposure settles a little afterwards
    feed(1.5)
    assert not recorder.active and recorder.motion_hits == 0, recorder.status()
    assert recorder.measure_motion(picture(150)) == 0
    assert recorder.measure_motion(picture(150, block=True)) >= 20  # a real change still counts
    recorder.background = None
    recorder.configure({"motion": False, "noise": True})
    recorder.cooldown = 0
    feed(1.2, loud=True)
    assert recorder.active and recorder.active["reason"] == "noise", recorder.status()
    recorder.stop()
    # Video stalled while audio goes on: no automatic clip starts, and a clip with no frame is dropped.
    recorder.cooldown = 0
    state["frame_time"] = time.time() - 1.5
    for _ in range(4):
        recorder.on_audio(bytes([128]) * 256)
    assert not recorder.active, recorder.status()
    for _ in range(300):  # at most 3 clips may wait for encoding
        if recorder.pending < 3:
            break
        time.sleep(0.2)
    state["frame_time"] = time.time()
    recorder.start()
    empty = recorder.active["id"]
    recorder.stop()
    assert not list(Path(folder).glob(empty + "*")), list(Path(folder).glob(empty + "*"))
    recorder.configure({"noise": False, "interval": True, "interval_seconds": 1})
    feed(1.3)
    recorder.configure({"interval": False})
    recorder.shutdown()
    files = recorder.files()
    videos = [f for f in files if f["name"].endswith(".mp4")]
    photos = [f for f in files if f["name"].endswith(".jpg")]
    assert len(videos) == 3 and len(photos) >= 2, files
    for video in videos:
        info = json.loads(
            subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_streams",
                    "-show_format",
                    "-of",
                    "json",
                    str(Path(folder) / video["name"]),
                ],
                capture_output=True,
                check=True,
            ).stdout
        )
        assert {s["codec_type"] for s in info["streams"]} == {"video", "audio"}, info
        assert float(info["format"]["duration"]) >= 0.8
        video_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
        num, den = map(int, video_stream["avg_frame_rate"].split("/"))
        assert 6 <= num / den <= 12, video_stream["avg_frame_rate"]  # every fed frame kept, not 5 fps
    try:
        recorder.resolve("../config.json")
        raise AssertionError("Traversal accepted")
    except ValueError:
        pass
    try:
        recorder.configure({"interval_seconds": 0})
        raise AssertionError("Invalid interval accepted")
    except ValueError:
        pass
    # Leftovers of an empty capture from an older version are removed at start-up.
    (Path(folder) / "20261219T130837Z-1e016163.mjpeg").write_bytes(b"")
    (Path(folder) / "20261219T130837Z-1e016163.s16le").write_bytes(b"\0" * 3200)
    (Path(folder) / "20261219T130837Z-1e016163.pending.json").write_text('{"id": "20261219T130837Z-1e016163", "frames": 0}')
    Recorder(folder, state, lambda event, **fields: None).shutdown()
    assert not list(Path(folder).glob("20261219T130837Z-1e016163*"))
    print("Manual, motion, noise, timed photos, MP4 video+audio, empty-clip cleanup and bounds passed", flush=True)
