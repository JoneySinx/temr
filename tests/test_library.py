"""Offline regression checks. Run with python -m unittest discover -s tests."""
import asyncio
import io
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from pymongo.errors import CursorNotFound, OperationFailure, ServerSelectionTimeoutError
from pyrogram.errors import FloodWait
from pyrogram.file_id import FileId, FileType

import library_maintenance as repair
from media_queue import flood_wait_seconds

# Import the application with local settings. All I/O below uses test doubles.
with patch.dict(os.environ, API_ID="1", API_HASH="test", BOT_TOKEN="1:test", ADMINS="42",
                LOG_CHANNEL="-1", DATABASE_URL="mongodb://127.0.0.1", URL="https://test.invalid"):
    from database import ia_filterdb as db
    from plugins.temp import repair_library_TEMP as worker
    from web.grouping import duration_seconds
    from web.recycle_routes import _failure_details
    from web.stream_routes import parse_range
    from utils import temp
    from web.utils.custom_dl import TGCustomYield, range_blocks
    from web.utils.telegram import TelegramConnecting, download_image, require_bot, upload_photo


class LibraryTests(unittest.TestCase):
    def test_incomplete_failures_are_reviewable(self):
        for error in [None, "old message", {}, {"stage": [], "reason": {}, "at": []}]:
            with self.subTest(error=error):
                doc = {repair.ERROR_FIELD: error}
                issue, = _failure_details({"primary": doc, "master": doc})
                self.assertEqual(issue["copies"], ["primary", "master"])
                self.assertEqual(issue["stage"], "Incomplete repair")
                self.assertNotIn("old message", issue["reason"])
                self.assertIsNone(issue["at"])

    def test_failed_probe_and_partial_error(self):
        doc = {repair.RESOLUTION_FAILURE_FIELD: True, repair.PROBE_ERROR_FIELD: "old",
               repair.ERROR_FIELD: {"stage": "Thumbnail", "at": 123}}
        probe, thumb = repair.failure_details(doc)
        self.assertEqual(probe["stage"], "Resolution")
        self.assertEqual((thumb["stage"], thumb["at"]), ("Thumbnail", 123))
        self.assertTrue(thumb["reason"])

    def test_duration(self):
        self.assertEqual(duration_seconds({"duration_seconds": 0, "duration": "1：02：03"}), 3723)
        self.assertEqual(duration_seconds("90:04"), 5404)
        for invalid in ("1:²", "00:61:04", "1:60", None, False):
            self.assertEqual(duration_seconds(invalid), 0)

    def test_index_uses_largest_valid_telegram_preview(self):
        small = SimpleNamespace(file_id="a" * 32, width=50, height=50)
        large = SimpleNamespace(file_id="b" * 32, width=320, height=180)
        media = SimpleNamespace(file_id="video", file_name="clip.mp4", mime_type="video/mp4",
                                thumbs=[None, small, large], file_size=512, duration=53)
        fields, _ = db._prepare_file_fields(media)
        self.assertEqual(fields["thumb_url"], "TG_ID:" + large.file_id)
        self.assertEqual(fields["file_ref"], "video")

    def test_flood_wait(self):
        for value, expected in [(13, 13), ("7", 7), (None, 1), ("unknown", 1)]:
            self.assertEqual(flood_wait_seconds(FloodWait(value)), expected)

    def test_seek_ranges(self):
        size = 3 * 1024 * 1024 + 11
        self.assertIsNone(parse_range(f"bytes={size}-", size))
        self.assertIsNone(parse_range("bytes=9-8", size))
        for header, start, length in [(None, 0, size), ("bytes=-10", size-10, 10),
                                      ("bytes=65535-1048576", 65535, 983042),
                                      ("bytes=123-", 123, size-123)]:
            parsed = parse_range(header, size)
            if parsed is None:
                self.fail(f"Valid range was rejected: {header}")
            first, last, count, partial = parsed
            self.assertEqual((first, count, partial), (start, length, bool(header)))
            pos = first
            for offset, limit, left, right in range_blocks(first, count):
                self.assertEqual(offset % limit, 0)
                self.assertEqual(offset + left, pos)
                self.assertLess(left, right)
                self.assertLessEqual(right, limit)
                pos = offset + right
            self.assertEqual(pos, last + 1)


class MediaTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_text_index_keeps_filename_filter_and_limit(self):
        collection = Mock()
        cursor = collection.find.return_value
        cursor.max_time_ms.return_value = cursor.limit.return_value = cursor
        cursor.to_list = AsyncMock(side_effect=[OperationFailure("missing index", 27), [{"_id": "a"}]])
        with patch.object(db, "_master_cols_for_groups", return_value=[collection]):
            rows = await db.find_phrase_files("Blue Sky", limit=4)
        initial, fallback = [call.args[0] for call in collection.find.call_args_list]
        self.assertIn("$text", initial)
        self.assertEqual(fallback, {"file_name": initial["file_name"]})
        cursor.limit.assert_called_with(4)
        self.assertEqual(rows[0]["file_id"], "a")

    async def test_preview_before_video_decode(self):
        fresh, cached = "a" * 32, "b" * 32
        media = SimpleNamespace(thumbs=[SimpleNamespace(file_id=fresh)])
        doc = {"file_type": "video", "thumb_url": "TG_ID:" + cached}
        client = SimpleNamespace(download_media=AsyncMock(side_effect=[None, io.BytesIO(b"preview")]))
        with patch.object(worker, "video_thumbnail", new_callable=AsyncMock) as decode:
            data = await worker._thumbnail_bytes(client, doc, media, "video", {})
        self.assertEqual(data, b"preview")
        self.assertEqual([call.args[0] for call in client.download_media.await_args_list], [fresh, cached])
        decode.assert_not_awaited()

    async def test_invalid_preview_falls_back_to_video(self):
        media = SimpleNamespace(thumbs=[None, SimpleNamespace(file_id="NO_THUMB")])
        doc = {"file_type": "video", "file_size": 8192}
        with patch.object(worker, "video_thumbnail", new_callable=AsyncMock) as decode:
            decode.return_value = b"frame"
            self.assertEqual(await worker._thumbnail_bytes(None, doc, media, "video", {}), b"frame")
            decode.assert_awaited_once_with(None, "video", 8192, {})

    async def test_grouped_previews_close_all_buffers(self):
        previews = [io.BytesIO(), io.BytesIO(b"image"), io.BytesIO(b"another")]
        client = SimpleNamespace(download_media=AsyncMock(return_value=previews))
        with patch.object(temp, "BOT", client):
            self.assertEqual(await download_image(require_bot(), "preview"), b"image")
        self.assertTrue(all(buf.closed for buf in previews))

    async def test_photo_upload_accepts_current_and_legacy_sizes(self):
        photo = SimpleNamespace(file_id="main")
        legacy = SimpleNamespace(file_id="small", sizes=[SimpleNamespace(file_id="large")])
        for result, expected in [(photo, "main"), (legacy, "large"), (None, None)]:
            send = AsyncMock(return_value=SimpleNamespace(photo=result))
            with patch.object(temp, "BOT", SimpleNamespace(send_photo=send)):
                self.assertEqual(await upload_photo(b"photo", "cover.jpg"), expected)
            send.assert_awaited_once()
            self.assertTrue(send.await_args_list[0].kwargs["photo"].closed)

    async def test_disconnected_bot(self):
        with patch.object(temp, "BOT", None):
            with self.assertRaises(TelegramConnecting):
                require_bot()
            self.assertIsNone(await upload_photo(b"photo", "cover.jpg"))

    async def test_incomplete_file_references(self):
        for file_id in (
            FileId(file_type=FileType.VIDEO, dc_id=2),
            FileId(file_type=FileType.PHOTO, dc_id=2, media_id=11),
            FileId(file_type=FileType.CHAT_PHOTO, dc_id=2, media_id=11, chat_id=-42),
        ):
            with self.assertRaises(ValueError):
                await TGCustomYield.get_location(file_id)
        # Zero identifies a basic group and must not be treated as a missing hash.
        group = FileId(file_type=FileType.CHAT_PHOTO, dc_id=2, media_id=11,
                       chat_id=-42, chat_access_hash=0)
        location = await TGCustomYield.get_location(group)
        self.assertEqual(getattr(location, "photo_id", None), 11)

    async def test_cancel_one_of_two_readers(self):
        reader = TGCustomYield()
        file_id = FileId(file_type=FileType.VIDEO, dc_id=2, media_id=1, access_hash=2)
        started, release = asyncio.Event(), asyncio.Event()

        async def fetch(*args):
            started.set()
            await release.wait()
            return b"data"

        with patch.object(reader, "_get_chunk", side_effect=fetch) as fetch_chunk:
            first = asyncio.create_task(reader._read_chunk(file_id, None, None, 0, 4))
            second = asyncio.create_task(reader._read_chunk(file_id, None, None, 0, 4))
            await asyncio.wait_for(started.wait(), 2)
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            release.set()
            self.assertEqual(await asyncio.wait_for(second, 2), b"data")
            fetch_chunk.assert_awaited_once()
        self.assertNotIn((file_id, 0, 4), reader._chunk_reads)


class MongoRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.run_state = worker.RepairRun()
        self.collection = Mock()
        self.cursor = self.collection.find.return_value
        self.cursor.sort.return_value = self.cursor.limit.return_value = self.cursor
        self.cursor.close = AsyncMock()
        self.cursor.to_list = AsyncMock(side_effect=ServerSelectionTimeoutError("no primary"))

    async def test_resume_same_page_after_primary_returns(self):
        self.cursor.to_list.side_effect = [
            [{"_id": "a"}], *[ServerSelectionTimeoutError("no primary") for _ in range(4)],
            [{"_id": "b"}], [], [],
        ]
        with (patch.object(worker, "FILE_COLLECTIONS", {"primary": self.collection}),
              patch.object(worker, "_pause") as pause, patch.object(worker, "_show") as status):
            files = await worker._pending_files({}, self.run_state)
        self.assertEqual(files, {"a": ["primary"], "b": ["primary"]})
        reads = [call.args[0] for call in self.collection.find.call_args_list]
        self.assertEqual(reads[1]["$and"][-1], {"_id": {"$gt": "a"}})
        self.assertEqual(reads[1:6], [reads[1]] * 5)
        self.assertEqual(self.cursor.close.await_count, len(reads))
        self.assertEqual([call.args[1] for call in pause.await_args_list], [1, 2, 4, 8])
        self.assertEqual(status.await_count, 2)

    async def test_cancel_while_waiting_for_primary(self):
        with patch.object(worker, "_show", side_effect=lambda *_: self.run_state.stop.set()):
            page = await worker._read_repair_page(self.collection, {}, self.run_state)
        self.assertEqual(page, [])
        self.cursor.to_list.assert_awaited_once()
        self.cursor.close.assert_awaited_once()

    async def test_outage_stops_scan_without_flagging_files(self):
        with (patch.object(worker, "FILE_COLLECTIONS", {"primary": self.collection}),
              patch.object(worker, "_pause") as pause, patch.object(worker, "_show") as status):
            await worker.run_repair(AsyncMock(), self.run_state)
        self.assertEqual(self.cursor.close.await_count, worker.REPAIR_DB_ATTEMPTS)
        self.assertEqual(pause.await_count, worker.REPAIR_DB_ATTEMPTS - 1)
        self.assertEqual(pause.await_args_list[-1].args[1], 30)
        self.assertIn("MongoDB unavailable", status.await_args_list[-1].args[1])
        self.assertEqual(self.run_state.errors, 0)
        self.collection.find_one_and_update.assert_not_called()

    async def test_expired_cursors_keep_short_retry_limit(self):
        self.cursor.to_list.side_effect = CursorNotFound("expired")
        with patch.object(worker, "_pause"), self.assertRaises(CursorNotFound):
            await worker._read_repair_page(self.collection, {}, self.run_state)
        self.assertEqual(self.cursor.close.await_count, 3)

    async def test_auto_delete_resets_poll_delay_after_recovery(self):
        with patch("asyncio.set_event_loop_policy"), patch("logging.basicConfig"):
            import bot
        results = [ServerSelectionTimeoutError("no primary") for _ in range(4)]
        with (patch.object(bot, "process_expired_delete_tasks", side_effect=[*results, None]),
              patch.object(bot.asyncio, "sleep", side_effect=[None] * 4 + [asyncio.CancelledError]) as sleep,
              self.assertLogs(bot.logger, "INFO") as logs, self.assertRaises(asyncio.CancelledError)):
            await bot.auto_delete_worker(None)
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [15, 30, 60, 60, 15])
        self.assertEqual([entry.levelname for entry in logs.records], ["WARNING", "INFO"])
