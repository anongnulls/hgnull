"""Exercise the local browser helper on synthetic recording data."""

import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit


PACKAGE = Path(__file__).resolve().parents[2] / "packages" / "browser-harness-gnull"


class HelperPackageTests(unittest.TestCase):
    def test_all_modules_compile_and_resources_ship(self):
        source = PACKAGE / "browser_harness"
        for module in source.rglob("*.py"):
            with self.subTest(module=module.name):
                compile(module.read_bytes(), str(module), "exec")
        config = tomllib.loads((PACKAGE / "pyproject.toml").read_text(encoding="utf-8"))
        included = config["tool"]["setuptools"]["package-data"]["browser_harness"]
        for name in ("SKILL.md", "video-template.html"):
            self.assertIn(name, included)
            self.assertTrue((source / name).is_file())


@unittest.skipUnless(sys.version_info >= (3, 14), "the project installs the helper on Python 3.14+")
class VideoTests(unittest.TestCase):
    def setUp(self):
        from PIL import Image

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.recording = Path(tmp.name)
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": tmp.name,
            "HGNULL_HOME": str(self.recording / "profile"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        for name in ("0001.jpg", "0002.jpg"):
            Image.new("RGB", (160, 90), (42, 84, 220)).save(self.recording / name)
        event = {"frame": "0001.jpg", "w": 160, "h": 90, "helper": "click_at_xy", "x": 80, "y": 45}
        (self.recording / "events.jsonl").write_text(json.dumps(event), encoding="utf-8")
        self.brief = {
            "task": "Change the view",
            "plan": ["Open settings", "Select a view"],
            "actions": [{"event": 1, "chapter": 0, "route": "Settings"}],
            "outcomes": ["View selected"],
            "privacy": {
                "reviewedFrames": ["0001.jpg"],
                "redact": {"0001.jpg": [{"x": 32, "y": 15, "w": 6, "h": 10}]},
            },
        }

    def command(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "browser_harness.run", *args],
            cwd=self.recording, env=self.env, check=True, text=True, capture_output=True, timeout=15,
        ).stdout

    def initialize(self):
        from browser_harness import video_render

        self.command("video", "init", str(self.recording))
        (self.recording / "edit-brief.json").write_text(json.dumps(self.brief), encoding="utf-8")
        return video_render.compile_recording(self.recording, write=True)

    def test_cli_and_compiled_preview(self):
        from browser_harness import video, video_render

        self.assertIn("video review", self.command("--help"))
        self.assertIn("export", self.command("video", "--help"))
        comp = self.initialize()
        self.assertEqual(video_render.load_composition(self.recording), comp)
        self.assertEqual((self.recording / "video.html").read_bytes(), video.TEMPLATE.read_bytes())
        self.assertEqual(len(video_render.review_samples(comp)), 3)
        frame = video_render.masked_frame(self.recording, comp, "0001.jpg")
        self.assertEqual(frame.getpixel((34, 20)), (255, 255, 255))
        self.assertGreater(frame.getpixel((90, 50))[2], 200)
        with self.assertRaisesRegex(RuntimeError, "--reviewed"):
            video_render.export(self.recording, "result.mp4", reviewed=False)

    def test_preview_serves_only_selected_assets_to_its_tab(self):
        from browser_harness import video_render

        comp = self.initialize()
        with video_render.serve(self.recording, comp) as (url, authorization):
            server = urlsplit(url)

            def request(path, headers):
                client = HTTPConnection(server.hostname, server.port, timeout=3)
                try:
                    client.request("GET", path, headers=headers)
                    response = client.getresponse()
                    response.read()
                    return response.status
                finally:
                    client.close()

            headers = {"Authorization": authorization}
            for name in ("video.html", "composition.js", "0001.jpg"):
                self.assertEqual(request("/" + name, {}), 403)
                self.assertEqual(request("/" + name, headers), 200)
            for name in ("", "events.jsonl", "0002.jpg", "edit-brief.json"):
                self.assertEqual(request("/" + name, headers), 404)
            for key, value in (("Host", "other.invalid"), ("Origin", "null"), ("Sec-Fetch-Site", "cross-site")):
                self.assertEqual(request("/video.html", {**headers, key: value}), 403)

    def test_review_and_source_requirements(self):
        from browser_harness import video, video_render

        self.brief["privacy"] = {"reviewedFrames": []}
        with self.assertRaisesRegex(video.BriefError, "privacy review missing"):
            self.initialize()
        (self.recording / "0001.jpg").write_bytes(b"changed")
        with self.assertRaisesRegex(video.BriefError, "source changed"):
            video_render.compile_recording(self.recording, write=False)


if __name__ == "__main__":
    unittest.main()
