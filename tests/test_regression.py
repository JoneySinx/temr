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

    async def test_stream_overlap(self):
        import asyncio
        from unittest.mock import AsyncMock
        from temr.web.utils.custom_dl import TGCustomYield

        stream = TGCustomYield()
        props = object()
        block = bytes(range(256)) * 4096
        stream._get_chunk = AsyncMock(return_value=block)

        async def read(pos, size):
            return await stream._read_chunk(props, None, None, pos, size, len(block))

        full, part = await asyncio.gather(read(0, len(block)), read(4096, 4096))
        self.assertEqual(part, block[4096:8192])
        self.assertIs(part.obj, full.obj)
        self.assertEqual(await read(8192, 4096), block[8192:12288])
        stream._get_chunk.assert_awaited_once()
        self.assertFalse(stream._chunk_reads)

    async def test_stream_ranges(self):
        from unittest.mock import AsyncMock
        from temr.web.utils.custom_dl import TGCustomYield

        stream = TGCustomYield()
        stream.generate_media_session = AsyncMock()
        stream.get_location = AsyncMock()
        data = bytes(range(251)) * 11000

        async def fetch(ms, loc, offset, limit):
            return data[offset : offset + limit]

        stream._get_chunk = fetch
        props = object()
        for start, end in [
            (0, len(data)),
            (103, 9000),
            (524290, 2200000),
            (len(data) - 9, len(data)),
        ]:
            output = b"".join(
                [
                    chunk
                    async for chunk in stream.yield_file(
                        props, start, end - start, len(data)
                    )
                ]
            )
            self.assertEqual(output, data[start:end])

    async def test_access(self):
        async with TestClient(TestServer(self.factory())) as client:
            page = await client.get("/login")
            self.assertEqual(page.headers["Cache-Control"], "no-store")
            self.assertEqual(page.headers["X-Content-Type-Options"], "nosniff")
            protected = await client.get("/dashboard", allow_redirects=False)
            self.assertEqual(protected.status, 302)
            self.assertEqual(protected.headers["Location"], "/login")

    @unittest.skipUnless(
        os.getenv("TEMR_TEST_LOCAL_MONGO") == "1", "requires loopback mongod on 27029"
    )
    async def test_local_mongo(self):
        from pymongo import AsyncMongoClient
        from unittest.mock import AsyncMock
        from uuid import uuid4
        from temr.database.membership import available_members
        from temr.database.users_chats_db import WebAuthDB
        from temr.web import login_routes
        from temr.common import temp

        async with AsyncMongoClient(
            "mongodb://127.0.0.1:27029", serverSelectionTimeoutMS=3000
        ) as conn:
            db = conn["temr_test_" + uuid4().hex]
            try:
                await db.groups.insert_one({"file_ids": ["1"]})
                await db.primary.insert_many([{"_id": str(i)} for i in range(600)])
                await db.cloud.insert_one({"_id": "2", "group_auto_excluded": True})
                result = await available_members(
                    db.groups, [db.primary, db.cloud], list(map(str, range(601))), "0"
                )
                self.assertEqual(result, {"0"} | {str(i) for i in range(3, 600)})
                auth = WebAuthDB(db)
                with (
                    patch.object(login_routes, "web_db", auth),
                    patch("temr.web.dashboard_routes.web_db", auth),
                    patch("temr.web.web_assets.web_db", auth),
                    patch.object(temp, "BOT", AsyncMock()),
                    patch.object(temp, "REG_PENDING", {}),
                ):
                    async with TestClient(TestServer(self.factory())) as client:
                        fields = {
                            "tg_id": "1",
                            "email": "test@example.invalid",
                            "password": "test-only-password",
                        }
                        response = await client.post(
                            "/api/register_step1", data=fields, allow_redirects=False
                        )
                        self.assertEqual(response.status, 302)
                        pending = temp.REG_PENDING[1]
                        self.assertNotIn("password", pending)
                        response = await client.post(
                            "/api/register_step2",
                            data={"tg_id": "1", "otp": pending["otp"]},
                            allow_redirects=False,
                        )
                        self.assertTrue(
                            response.headers["Location"].startswith("/login?")
                        )
                        self.assertFalse(temp.REG_PENDING)
                        self.assertIsNotNone(
                            await auth.verify_login(fields["email"], fields["password"])
                        )
                        self.assertIsNone(
                            await auth.verify_login(fields["email"], "wrong")
                        )
                        login = await client.post(
                            "/api/login", data=fields, allow_redirects=False
                        )
                        self.assertEqual(login.headers["Location"], "/dashboard")
                        cookie = login.cookies["user_session"]
                        self.assertTrue(cookie["httponly"])
                        self.assertEqual(cookie["samesite"], "Lax")
                        self.assertEqual(
                            (await auth.get_session(cookie.value))["tg_id"], 1
                        )
                        temp.USER_SESSIONS.pop(cookie.value, None)
                        dashboard = await client.get(
                            "/dashboard", allow_redirects=False
                        )
                        self.assertEqual(dashboard.status, 200)
                        logout = await client.get("/logout", allow_redirects=False)
                        self.assertEqual(logout.status, 302)
                        self.assertIsNone(await auth.get_session(cookie.value))
                        self.assertNotIn(cookie.value, temp.USER_SESSIONS)
            finally:
                await conn.drop_database(db.name)

    async def test_file_coalescing(self):
        import asyncio
        from unittest.mock import AsyncMock
        from temr.database import ia_filterdb as catalog

        lookup = AsyncMock(return_value={"_id": "example"})
        with patch.object(catalog, "_find_file", lookup):
            results = await asyncio.gather(
                *(catalog.get_file_details("example") for _ in range(40))
            )
            lookup.assert_awaited_once()
            self.assertEqual(results[0]["file_id"], "example")
            self.assertIsNot(results[0], results[1])
            await catalog.get_file_details("example")
            self.assertEqual(lookup.await_count, 2)

    async def test_queue(self):
        import asyncio
        from temr.media.queue import MediaQueue, background_send

        queue = MediaQueue()
        queue.next_send = float("inf")
        calls = []

        async def invoke():
            calls.append("sent")

        background = asyncio.create_task(
            background_send(queue.send, peer=1, invoke=invoke)
        )
        foreground = asyncio.create_task(queue.send(2, invoke))
        await asyncio.sleep(0)
        queue.next_send = 0
        queue._dispatch()
        self.assertEqual(queue.busy, {2})
        foreground.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await foreground
        await asyncio.wait_for(background, 2)
        self.assertEqual(calls, ["sent"])
        self.assertFalse(queue.pending or queue.busy or queue.timer)

    async def test_limits(self):
        from temr.web.limits import AttemptLimits

        now = 0
        limits = AttemptLimits(2, lambda: now)
        keys = {"ip": 2, "user": 1}
        token = limits.reserve(10, keys)
        self.assertIsNone(limits.reserve(10, keys))
        limits.login_success("ip", "user", token)
        self.assertIsNotNone(limits.reserve(10, keys))
        self.assertIsNone(limits.reserve(10, {"other": 1}))
        now = 10
        self.assertIsNotNone(limits.reserve(10, {"other": 1}))

    async def test_form_size(self):
        async with TestClient(TestServer(self.factory())) as client:
            res = await client.post(
                "/api/login", data={"email": "x" * 18000}, allow_redirects=False
            )
            self.assertEqual(res.status, 413)

    async def test_json(self):
        import json
        from datetime import datetime
        from temr.web.web_assets import fast_json_response, script_json

        data = {"title": "हिंदी </script>", "date": datetime(2026, 1, 2)}
        inline = script_json(data)
        self.assertNotIn("<", inline)
        self.assertEqual(json.loads(inline), json.loads(fast_json_response(data).body))
        self.assertEqual(json.loads(inline)["date"], "2026-01-02T00:00:00")

    async def test_queue_concurrency(self):
        import asyncio
        from temr.media.queue import MediaQueue

        queue = MediaQueue()
        queue.interval = 0.001
        queue.chat_interval = 0.002
        active = set()

        async def submit(peer):
            async def work():
                self.assertNotIn(peer, active)
                active.add(peer)
                self.assertLessEqual(len(active), 4)
                await asyncio.sleep(0.01)
                active.remove(peer)

            await queue.acquire(peer)
            try:
                await work()
            finally:
                queue.busy.remove(peer)
                queue._dispatch()

        await asyncio.wait_for(asyncio.gather(*(submit(i % 6) for i in range(36))), 3)
        self.assertFalse(queue.pending or queue.busy or queue.timer)
