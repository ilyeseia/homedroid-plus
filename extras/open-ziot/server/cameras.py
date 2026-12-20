"""Camera list in the configuration: validation, legacy single-camera configs, and safe saving."""

import json, os, re
from pathlib import Path

CAMERA_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
UID = re.compile(r"[0-9A-Fa-f]{8,32}")


def clean_name(name):
    """Names appear in Telegram file names and the page: no slashes or control characters."""
    if not isinstance(name, str):
        raise ValueError("Camera name must be text")
    name = " ".join(name.split())
    if not 1 <= len(name) <= 40 or "/" in name or "\\" in name or any(ord(c) < 32 for c in name):
        raise ValueError("Camera name must be 1-40 characters without slashes")
    return name


def check_entry(entry, default_limit):
    if not isinstance(entry, dict) or set(entry) - {"id", "name", "uid", "dir", "storage_limit_gib"}:
        raise ValueError("Invalid camera entry")
    if not isinstance(entry.get("id"), str) or not CAMERA_ID.fullmatch(entry["id"]):
        raise ValueError("Camera id must be lowercase letters, digits or '-' (max 32)")
    if not isinstance(entry.get("uid"), str) or not UID.fullmatch(entry["uid"]):
        raise ValueError("uid must be 8-32 hexadecimal characters")
    result = {
        "id": entry["id"],
        "name": clean_name(entry.get("name", entry["id"])),
        "uid": entry["uid"],
        "dir": entry.get("dir", "recordings-" + entry["id"]),
        "storage_limit_gib": entry.get("storage_limit_gib", default_limit),
    }
    if not isinstance(result["dir"], str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", result["dir"]) or result["dir"] in (".", ".."):
        raise ValueError("Invalid camera dir")
    limit = result["storage_limit_gib"]
    if type(limit) not in (int, float) or limit * 1024**3 < 100 * 1024**2:
        raise ValueError("Storage quota must be at least 100 MiB")
    return result


def load_cameras(config):
    """Returns the validated camera list. A legacy config with one "uid" keeps its "recordings" folder."""
    default_limit = config.get("storage_limit_gib", 2)
    if "cameras" in config:
        if "uid" in config:
            raise ValueError("Use either uid or cameras, not both")
        entries = config["cameras"]
        if not isinstance(entries, list) or not entries:
            raise ValueError("cameras must be a non-empty list")
    else:
        entries = [{"id": "cam1", "name": "Camera 1", "uid": config["uid"], "dir": "recordings"}]
    cameras = [check_entry(entry, default_limit) for entry in entries]
    check_unique(cameras)
    return cameras


def check_unique(cameras):
    for key, label in (("id", "camera id"), ("dir", "camera dir")):
        values = [c[key] for c in cameras]
        if len(set(values)) != len(values):
            raise ValueError("Duplicate " + label)
    uids = [c["uid"].lower() for c in cameras]
    if len(set(uids)) != len(uids):
        raise ValueError("Duplicate camera uid")
    # Video packets are matched to a camera by the last 8 digits of its ID (the RTP SSRC).
    ssrcs = [u[-8:] for u in uids]
    if len(set(ssrcs)) != len(ssrcs):
        raise ValueError("Two cameras share the last 8 digits of their ID")


def next_id(cameras, data_dir=None):
    """Skips ids whose default folder exists: a removed camera's clips may still be uploading from it."""
    taken = {c["id"] for c in cameras}
    number = 1
    while "cam" + str(number) in taken or (data_dir and (Path(data_dir) / ("recordings-cam" + str(number))).exists()):
        number += 1
    return "cam" + str(number)


def save_config(path, config, cameras):
    """Writes the config atomically (mode 600); the first rewrite of a file keeps a .bak-multicam copy."""
    path = Path(path)
    data = {k: v for k, v in config.items() if k not in ("uid", "cameras")}
    data["cameras"] = cameras
    backup = path.with_name(path.name + ".bak-multicam")
    if not backup.exists():
        fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(path.read_bytes())
    temporary = path.with_name(path.name + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(data, out, indent=2, ensure_ascii=False)
    os.replace(temporary, path)
