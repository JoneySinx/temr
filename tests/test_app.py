"""Offline checks against the production routes and middleware."""
import os
import re
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp.test_utils import TestClient, TestServer

with patch.dict(os.environ, API_ID="1", API_HASH="local", BOT_TOKEN="1:local", ADMINS="1",
                LOG_CHANNEL="-1001", DATABASE_URL="mongodb://127.0.0.1:27117",
                URL="https://example.test"):
    from bot_commands import BOT_COMMANDS, command_help
    from database import statistics
    from plugins import check_db, repair_library
    from utils import temp
    from web import (
        actor_routes,
        create_app,
        file_routes,
        group_routes,
        identity,
        search,
        search_cache,
    )
    from web.assets import tag
    from web.cursor import _GroupCursorStorageError
    from web.stream_routes import parse_range

PROFILE = "6578192390f11770417996f4"


class AppTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = TestClient(TestServer(create_app()))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.session = {"tg_id": 1, "expiry": time.time() + 600}
        sessions = patch.dict(temp.USER_SESSIONS, {"test": self.session, "media:video": self.session})
        sessions.start()
        self.addCleanup(sessions.stop)

    def get(self, path):
        return self.client.get(path, cookies={"user_session": "test"}, allow_redirects=False)

    def post(self, path, data):
        return self.client.post(path, json=data, cookies={"user_session": "test"})

    async def test_entry_and_anonymous_access(self):
        response = await self.client.get("/health")
        self.assertEqual(await response.json(), {"status": "alive"})
        response = await self.client.get("/dashboard", allow_redirects=False)
        self.assertEqual((response.status, response.headers["Location"]), (302, "/login"))
        for path in ("/api/search", "/api/playlists", "/api/group/list", "/setup_stream"):
            with self.subTest(path=path):
                self.assertEqual((await self.client.get(path)).status, 403)

    async def test_media_cookie_cannot_authorize_catalog(self):
        for cookies in ({"admin_media": "video"}, {"user_session": "media:video"}):
            response = await self.client.get("/api/playlists", cookies=cookies)
            self.assertEqual(response.status, 403)

    async def test_invalid_telegram_header_rejects_cookie_fallback(self):
        response = await self.client.get("/api/search?col=unknown", cookies={"user_session": "test"},
                                         headers={"X-Telegram-Init-Data": "invalid"})
        self.assertEqual(response.status, 403)

    async def test_telegram_identity_grants_api_access_but_not_browser_session(self):
        headers = {"X-Telegram-Init-Data": "mock"}
        with patch.object(identity, "verify_telegram_init_data", return_value={"id": 1}) as verify:
            response = await self.client.get("/api/search?col=unknown", headers=headers)
            self.assertEqual(response.status, 400)
            verify.assert_called_once_with("mock")
            response = await self.client.get("/api/actor/search", headers=headers)
            self.assertEqual(response.status, 403)

    async def test_unsigned_public_media_is_rejected(self):
        for path in ("/share/watch/42", "/share/download/42"):
            response = await self.client.get(path)
            self.assertEqual(response.status, 403)

    async def test_expired_session(self):
        self.session["expiry"] = 0
        self.assertEqual((await self.get("/api/search")).status, 403)
        self.assertNotIn("test", temp.USER_SESSIONS)

    async def test_shared_controls_and_public_assets(self):
        with patch.object(actor_routes, "actors", Mock(find_one=AsyncMock(return_value={
                "name": "Casey", "bio": "Profile", "gallery": [], "tags": []}))):
            for path in ("/dashboard", "/actor/" + PROFILE + "?tab=videos", "/miniapp"):
                response = await self.get(path)
                self.assertEqual(response.status, 200)
                body = await response.text()
                self.assertIn(tag("mini.js" if path == "/miniapp" else "workspace.js"), body)
                self.assertIn('aria-label="Poster view"', body)
                if path != "/miniapp":
                    self.assertIn(tag("browse.js"), body)
                urls = re.findall(r'(?:href|src)="(/assets/[^"]+)"', body)
                self.assertEqual(len(urls), len(set(urls)))
                for url in urls:
                    asset = await self.client.get(url)
                    self.assertEqual(asset.status, 200)
                    self.assertIn("immutable", asset.headers["Cache-Control"])
                    self.assertTrue(await asset.read())
        for path in ("/assets/editor.html", "/assets/unknown.js", "/assets/identity.py"):
            self.assertEqual((await self.client.get(path)).status, 404)

    async def test_grouped_cards_leave_cached_rows_untouched(self):
        rows = [{"group": True, "variants": [{"file_id": "1", "watch": "private", "name": "Test"}]}]
        with patch.object(search, "_catalog_page", return_value=(rows, "next")):
            response = await self.get("/api/search?group=1&fields=cards&q=test")
            data = await response.json()
        self.assertEqual(data["next_offset"], "next")
        self.assertEqual(data["results"][0]["variants"], [{"file_id": "1", "name": "Test"}])
        self.assertIn("watch", rows[0]["variants"][0])

    async def test_search_validation_and_cursor_errors(self):
        self.assertEqual((await self.get("/api/search?col=unknown")).status, 400)
        self.assertEqual((await self.get("/api/actor/search?id=bad")).status, 400)
        for error, expected in ((ValueError(), 400), (_GroupCursorStorageError(), 503)):
            with patch.object(search, "_catalog_page", side_effect=error):
                response = await self.get("/api/search?group=1")
                self.assertEqual(response.status, expected)
                self.assertIn("error", await response.json())

    async def test_actor_search_uses_profile_tags_until_a_query_is_entered(self):
        profile = {"name": "Casey", "tags": [" Casey Jones ", "CJ"]}
        with patch.object(actor_routes, "actors", Mock(find_one=AsyncMock(return_value=profile))), \
                patch.object(actor_routes, "actor_search_page", return_value=([], "")) as page:
            for query, term, tags in (("", "Casey Jones", ["Casey Jones", "CJ"]), ("coast", "coast", [])):
                response = await self.get(f"/api/actor/search?id={PROFILE}&q={query}")
                self.assertEqual(response.status, 200)
                self.assertEqual(page.await_args.args[:3], (PROFILE, term, tags))

    async def test_changed_group_preview_blocks_write(self):
        original = {"_id": "8", "file_ids": ["a", "b"], "name": "Original"}
        target = dict(original, name="Changed")
        collection = Mock(find_one=AsyncMock(return_value=target), update_one=AsyncMock())
        with patch.object(group_routes, "groups", collection):
            response = await self.post("/api/group/save", {
                "group_id": "8", "items": [{"id": "c"}],
                "expected_target": group_routes._group_preview_signature(original),
            })
        self.assertEqual(response.status, 409)
        self.assertEqual((await response.json())["code"], "target_changed")
        collection.update_one.assert_not_awaited()

    async def test_shared_request_validation(self):
        for path in ("/api/delete", "/api/edit_name", "/api/group/update", "/api/actor/gallery_delete",
                     "/api/post/delete", "/api/post/bulk/publish", "/api/recycle/active-execute",
                     "/api/watch/switch", "/setup_stream", "/api/playlists"):
            with self.subTest(path=path):
                response = await self.post(path, [])
                self.assertEqual(response.status, 400)
                self.assertIn("error", await response.json())
                self.assertIn("no-store", response.headers["Cache-Control"])

    async def test_group_validation_precedes_database_writes(self):
        for data in ([], "invalid", {"items": [False]}, {"items": [{"id": "1"}], "name": "One"}):
            response = await self.post("/api/group/save", data)
            self.assertEqual(response.status, 400)
            self.assertIn("error", await response.json())

    async def test_group_edit_saves_clean_actor_names_and_invalidates_cache(self):
        collection = Mock(delete_many=AsyncMock(), find_one=AsyncMock(return_value={"_id": "8", "file_ids": ["a", "b"]}),
                          update_one=AsyncMock(return_value=Mock(matched_count=1)))
        before = search_cache.epoch
        with patch.object(group_routes, "groups", collection), patch.object(file_routes, "groups", collection):
            response = await self.post("/api/group/update", {"group_id": "8", "actors": [" Ada ", "", "Ada", "Jo"]})
        self.assertEqual(response.status, 200)
        self.assertEqual(collection.update_one.await_args.args[1]["$set"]["actors"], ["Ada", "Jo"])
        self.assertGreater(search_cache.epoch, before)

    async def test_playlist_rejects_empty_names_and_invalid_versions(self):
        response = await self.post("/api/playlists", {"name": " "})
        self.assertEqual(response.status, 400)
        self.assertIn("no-store", response.headers["Cache-Control"])
        for version in (True, 0, "1", None):
            response = await self.client.patch("/api/playlists/" + PROFILE, json={"version": version},
                                               cookies={"user_session": "test"})
            self.assertEqual(response.status, 400)

    async def test_counter_failure_is_isolated(self):
        with patch.multiple(statistics, db_count_documents=AsyncMock(return_value={"total": 23}),
                            get_directory_counts=AsyncMock(return_value=(1, 1, 0, 0)),
                            get_post_category_counts=AsyncMock(return_value=(0,) * 5),
                            recycle_file_count=AsyncMock(side_effect=TimeoutError),
                            db=Mock(total_users_count=AsyncMock(return_value=7))), self.assertLogs(statistics.logger):
            counts = await statistics.snapshot()
        self.assertIsNone(counts.deleted)
        self.assertEqual((counts.users, counts.files["total"]), (7, 23))


class BotAndMediaTest(unittest.TestCase):
    def test_menu_matches_help_and_maintenance_plugins_register(self):
        help_text = [command_help(admin) for admin in (True, False)]
        for name, _ in BOT_COMMANDS:
            self.assertIn("/" + name + " —", "\n".join(help_text))
        self.assertLess(max(map(len, help_text)), 1024)
        for plugin in (check_db, repair_library):
            self.assertTrue(any(callable(f) and hasattr(f, "handlers") for f in vars(plugin).values()))

    def test_stream_ranges(self):
        self.assertEqual(parse_range(None, 100), (0, 99, 100, False))
        self.assertEqual(parse_range("bytes=-10", 100), (90, 99, 10, True))
        self.assertEqual(parse_range("bytes=5-150", 100), (5, 99, 95, True))
        self.assertIsNone(parse_range("bytes=100-", 100))
