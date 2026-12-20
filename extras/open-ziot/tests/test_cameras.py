"""Camera list validation and the legacy single-camera config."""

import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from cameras import load_cameras, next_id, save_config


class CamerasTest(unittest.TestCase):
    def test_legacy_config_keeps_its_folder(self):
        [camera] = load_cameras({"uid": "a1b2c3d4e5f6", "storage_limit_gib": 1})
        self.assertEqual(camera, {"id": "cam1", "name": "Camera 1", "uid": "a1b2c3d4e5f6", "dir": "recordings", "storage_limit_gib": 1})

    def test_rejects_ambiguous_lists(self):
        for cameras in (
            [],
            [{"id": "a", "uid": "1111111111"}, {"id": "a", "uid": "2222222222"}],
            [{"id": "a", "uid": "1111111111"}, {"id": "b", "uid": "1111111111"}],
            [{"id": "a", "uid": "0011111111"}, {"id": "b", "uid": "9911111111"}],  # same RTP SSRC
            [{"id": "A b", "uid": "1111111111"}],
            [{"id": "a", "uid": "xyz11111111"}],
            [{"id": "a", "uid": "1111111111", "dir": "../etc"}],
            [{"id": "a", "uid": "1111111111", "storage_limit_gib": 0.01}],
        ):
            with self.subTest(cameras=cameras), self.assertRaises(ValueError):
                load_cameras({"cameras": cameras})
        with self.assertRaises(ValueError):
            load_cameras({"uid": "1111111111", "cameras": [{"id": "a", "uid": "2222222222"}]})

    def test_next_id_and_save(self):
        cameras = load_cameras({"cameras": [{"id": "cam1", "uid": "1111111111"}, {"id": "cam3", "uid": "2222222222"}]})
        self.assertEqual(next_id(cameras), "cam2")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps({"uid": "1111111111", "http_port": 1}))
            save_config(path, json.loads(path.read_text()), cameras)
            saved = json.loads(path.read_text())
            self.assertEqual((saved["http_port"], "uid" in saved, len(saved["cameras"])), (1, False, 2))
            self.assertEqual(json.loads((Path(directory) / "config.json.bak-multicam").read_text())["uid"], "1111111111")


if __name__ == "__main__":
    unittest.main()
