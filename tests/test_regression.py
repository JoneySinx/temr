import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer
from temr.database import spelling
from temr.media.probe import ffprobe_head, probe_bytes


class LibraryTests(unittest.TestCase):
    def test_search(self):
        words = spelling.tokenize("Ｍovie.Title 2025", 2)
        self.assertEqual(words, ["movie", "title"])
        self.assertEqual(spelling.score(words, "Movie Title 2025"), 1)
        self.assertEqual(spelling.score(words, "Different film"), 0)

    def test_media(self):
        with tempfile.TemporaryDirectory() as folder:
            for ext in ("mp4", "mkv", "avi"):
                with self.subTest(ext=ext):
                    file = Path(folder) / ("clip." + ext)
                    subprocess.run(
                        [
                            "ffmpeg",
                            "-loglevel",
                            "error",
                            "-f",
                            "lavfi",
                            "-i",
                            "color=size=320x180:duration=3",
                            "-c:v",
                            "mpeg4",
                            str(file),
                        ],
                        check=True,
                    )
                    data = file.read_bytes()
                    for result in (
                        probe_bytes(data, file_name=file.name),
                        ffprobe_head(data),
                    ):
                        self.assertEqual(
                            (result["w"], result["h"], result["duration"]),
                            (320, 180, 3),
                        )


class WebTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(
            os.environ,
            API_ID="1",
            API_HASH="test",
            BOT_TOKEN="1:test",
            ADMINS="1",
            LOG_CHANNEL="-1001",
            DATABASE_URL="mongodb://127.0.0.1:27017",
            URL="https://example.invalid",
            clear=True,
        ):
            from temr.web.app import create_app

            cls.factory = staticmethod(create_app)

    async def test_routes(self):
        expected = Path(__file__).with_name("routes.txt").read_text().splitlines()
        actual = [
            r.method + " " + r.resource.canonical
            for r in self.factory().router.routes()
        ]
        self.assertEqual(actual, expected)

    async def test_public_endpoints(self):
        async with TestClient(TestServer(self.factory())) as client:
            response = await client.get("/health")
            self.assertEqual(await response.json(), {"status": "alive"})
            icon = await client.get("/brand-icon-32.png")
            self.assertTrue((await icon.read()).startswith(b"\x89PNG"))

    async def test_plugins(self):
        from importlib import import_module

        for path in Path("temr/telegram/plugins").rglob("*.py"):
            module = import_module(".".join(path.with_suffix("").parts))
            self.assertTrue(
                any(
                    isinstance(getattr(f, "handlers", None), list)
                    for f in vars(module).values()
                ),
                path,
            )
