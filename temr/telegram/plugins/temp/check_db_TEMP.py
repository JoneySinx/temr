import asyncio
import time
import html
import secrets
from pymongo import AsyncMongoClient
from pyrogram import Client, ContinuePropagation, filters
from temr.telegram.keyboards import ui_button, ui_keyboard
from temr.config import ADMINS, DATABASE_URL, DATABASE_NAME

BATCH_SIZE = 500
STATUS_EDIT_INTERVAL = 4
DECISION_TIMEOUT = 300

PENDING = {}
ACTIVE = {}
SOURCE = {}
DECISION_FUTURES = {}


def _size_fmt(num_bytes):
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if num_bytes < 1024:
            return f"{num_bytes:.2f} {unit}"
        num_bytes /= 1024
    return f"{num_bytes:.2f} PB"


def _progress_bar(done, total, width=12):
    pct = 0 if total <= 0 else min(100, int(done * 100 / total))
    filled = int(width * pct / 100)
    return "▓" * filled + "░" * (width - filled) + f" {pct}%"


@Client.on_message(filters.private & filters.user(ADMINS) & filters.command("check_db"))
async def check_db_cmd(bot, message):
    if len(message.command) > 1:
        check_url = message.command[1]
        check_db_name = (
            message.command[2] if len(message.command) > 2 else DATABASE_NAME
        )
    else:
        check_url = DATABASE_URL
        check_db_name = DATABASE_NAME

    uid = message.from_user.id
    status = await message.reply("🔎 Checking DB info...")
    if len(message.command) > 1:
        await _forget_uri(message)
    if uid in ACTIVE:
        return await status.edit("Copy running. Use /cancel first.")
    _clear(uid)
    token = secrets.token_hex(6)
    SOURCE[uid] = {"token": token}
    old_client = None
    try:
        old_client = AsyncMongoClient(check_url, serverSelectionTimeoutMS=12000)
        old_db = old_client[check_db_name]
        await old_client.admin.command("ping")
    except Exception:
        _expire(uid, token)
        if old_client is not None:
            await old_client.close()
        return await status.edit("❌ Could not connect. Check credentials and network.")

    try:
        names = sorted(
            c
            for c in await old_db.list_collection_names()
            if not c.startswith(("system.", "_yourx_stage_"))
        )
        slots = asyncio.Semaphore(6)

        async def summary(c):
            async with slots:
                try:
                    count = format(await old_db[c].estimated_document_count(), ",")
                except Exception:
                    count = "unavailable"
                return f"📁 {html.escape(c)} · {count}"

        lines = await asyncio.gather(*(summary(c) for c in names))
        try:
            storage = _size_fmt((await old_db.command("dbStats"))["storageSize"])
        except Exception:
            storage = "unavailable"
        text = (
            f"✅ MongoDB · {html.escape(check_db_name)}\nCollections: {len(names)} · Storage: {storage}"
            "\n\nEstimated document counts\n"
        )
        for i, line in enumerate(lines):
            if len(text) + len(line) > 3400:
                text += f"… {len(lines) - i} more"
                break
            text += line + "\n"
        if SOURCE.get(uid, {}).get("token") != token:
            return await status.edit("Check superseded or cancelled.")
        SOURCE[uid] = dict(
            url=check_url, db_name=check_db_name, token=token, names=names
        )
        asyncio.get_running_loop().call_later(DECISION_TIMEOUT, _expire, uid, token)
        panel = [
            [
                ui_button(label, callback_data=f"dbop:{token}:{action}")
                for label, action in [
                    ("📦 Copy", "copy_db"),
                    ("📁 Select", "page0"),
                    ("🔁 Migrate", "migrate"),
                ]
            ],
            [ui_button("Cancel", callback_data=f"dbop:{token}:cancel")],
        ]
        await status.edit(text, reply_markup=ui_keyboard(panel))
    except Exception:
        _expire(uid, token)
        await status.edit("Could not read database information. Check permissions.")
    finally:
        await old_client.close()


@Client.on_callback_query(filters.user(ADMINS) & filters.regex(r"^dbop:"))
async def dbop_callback(bot, cq):
    uid = cq.from_user.id
    src = SOURCE.get(uid)
    parts = cq.data.split(":")
    if (
        not src
        or "names" not in src
        or len(parts) != 3
        or parts[1] != src["token"]
        or uid in ACTIVE
    ):
        return await cq.answer("Expired. Run /check_db again.", show_alert=True)
    _, token, action = parts
    await cq.answer()
    if SOURCE.get(uid) is not src:
        return
    PENDING.pop(uid, None)
    if action == "cancel":
        _clear(uid)
        return await cq.message.edit("Cancelled.")
    names = src["names"]
    if action.startswith("page") and action[4:].isdigit():
        start = int(action[4:])
        rows = [
            [ui_button(c[:60], callback_data=f"dbop:{token}:col{i}")]
            for i, c in enumerate(names[start : start + 12], start)
        ]
        rows.append(
            [
                ui_button(title, callback_data=f"dbop:{token}:page{offset}")
                for title, offset in [("Previous", start - 12), ("Next", start + 12)]
                if 0 <= offset < len(names)
            ]
            + [ui_button("Cancel", callback_data=f"dbop:{token}:cancel")]
        )
        return await cq.message.edit(
            "Select a collection", reply_markup=ui_keyboard(rows)
        )
    collection = None
    if (
        action.startswith("col")
        and action[3:].isdigit()
        and int(action[3:]) < len(names)
    ):
        collection = names[int(action[3:])]
        action = "copy_collection"
    elif action not in ("copy_db", "migrate"):
        return
    PENDING[uid] = dict(action=action, collection=collection)
    label = html.escape(collection or src["db_name"])
    await cq.message.edit(
        f"Source: {label}\nSend the destination MongoDB URI and optional database name "
        f"(default {html.escape(DATABASE_NAME)}).\nUse /cancel to stop."
    )


async def _forget_uri(message):
    try:
        await message.delete()
    except Exception:
        await message.reply("Please delete the message containing the database URI.")


def _clear(uid):
    PENDING.pop(uid, None)
    SOURCE.pop(uid, None)


def _expire(uid, token):
    if SOURCE.get(uid, {}).get("token") == token:
        _clear(uid)


async def _report(status, text):
    try:
        await status.edit(text)
    except Exception:
        pass


@Client.on_message(filters.private & filters.user(ADMINS) & filters.command("cancel"))
async def cancel_pending(bot, message):
    uid = message.from_user.id
    if uid not in ACTIVE and uid not in SOURCE and uid not in PENDING:
        raise ContinuePropagation
    _clear(uid)
    if uid in ACTIVE:
        ACTIVE[uid].set()
        if uid in DECISION_FUTURES:
            _, future = DECISION_FUTURES[uid]
            if not future.done():
                future.set_result("cancel")
        return await message.reply("Stopping after the current database request.")
    await message.reply("Cancelled.")


@Client.on_callback_query(filters.user(ADMINS) & filters.regex(r"^existwarn:"))
async def existing_collection_decision(bot, cq):
    token, future = DECISION_FUTURES.get(cq.from_user.id, (None, None))
    fields = cq.data.split(":")
    if (
        len(fields) != 3
        or fields[1] != token
        or future.done()
        or fields[2] not in ("resume", "replace", "skip", "cancel")
    ):
        return await cq.answer("This decision expired.", show_alert=True)
    future.set_result(fields[2])
    await cq.answer()
    await cq.message.edit("Selected " + fields[2])


async def _decision(bot, message, name, count):
    uid = message.from_user.id
    token = secrets.token_hex(6)
    future = asyncio.get_running_loop().create_future()
    DECISION_FUTURES[uid] = token, future
    try:
        rows = [
            [ui_button(a.title(), callback_data=f"existwarn:{token}:{a}") for a in pair]
            for pair in (("resume", "replace"), ("skip", "cancel"))
        ]
        await bot.send_message(
            message.chat.id,
            f"{html.escape(name)} contains {count:,} documents.\nResume adds missing IDs only. "
            "Replace overwrites the destination collection after copying and checking counts. "
            "Destination-only data and custom options will be lost.",
            reply_markup=ui_keyboard(rows),
        )
        return await asyncio.wait_for(future, DECISION_TIMEOUT)
    except asyncio.TimeoutError:
        return "cancel"
    finally:
        DECISION_FUTURES.pop(uid, None)


async def _insert_batch(dest, batch, fresh=False):
    if fresh:
        missing = batch
    else:
        ids = [doc["_id"] for doc in batch]
        present = {
            doc["_id"] async for doc in dest.find({"_id": {"$in": ids}}, {"_id": 1})
        }
        missing = [doc for doc in batch if doc["_id"] not in present]
    if not missing:
        return 0
    result = await dest.insert_many(missing, ordered=False)
    if not result.acknowledged or len(result.inserted_ids) != len(missing):
        raise RuntimeError("Incomplete batch")
    return len(missing)


async def _indexes(source, dest, stop):
    async for index in await source.list_indexes():
        if stop.is_set():
            return
        if index["name"] == "_id_":
            continue
        opts = {
            k: v for k, v in index.items() if k not in ("key", "v", "ns", "background")
        }
        keys = []
        for field, kind in index["key"].items():
            if field == "_fts" and kind == "text":
                keys.extend((k, "text") for k in opts["weights"])
            elif field != "_ftsx" or "weights" not in opts:
                keys.append((field, kind))
        await dest.create_index(keys, **opts)


async def _copy(source, database, name, replace, stop, status, stats):
    stage = "_yourx_stage_" + secrets.token_hex(12) if replace else None
    total = await source.count_documents({})
    if stop.is_set():
        return
    if stage:
        dest = await database.create_collection(stage)
    else:
        dest = database[name]
        if total == 0 and name not in await database.list_collection_names():
            dest = await database.create_collection(name)
    try:
        scanned = copied = 0
        last = time.monotonic()
        cursor = source.find({}, batch_size=BATCH_SIZE)
        try:
            while not stop.is_set():
                batch = await cursor.to_list(length=BATCH_SIZE)
                if not batch or stop.is_set():
                    break
                copied += await _insert_batch(dest, batch, bool(stage))
                scanned += len(batch)
                if time.monotonic() - last > STATUS_EDIT_INTERVAL:
                    last = time.monotonic()
                    await _report(
                        status,
                        f"📁 {html.escape(name)} · Checked {scanned:,}/{total:,} · Copied {copied:,}\n{_progress_bar(scanned, total)}",
                    )
        finally:
            await cursor.close()
        if stop.is_set():
            return
        if scanned != total or await source.count_documents({}) != total:
            raise RuntimeError("Source changed")
        await _indexes(source, dest, stop)
        if stop.is_set():
            return
        if stage:
            if await dest.count_documents({}) != total:
                raise RuntimeError("Staging count mismatch")
            if stop.is_set():
                return
            await dest.rename(name, dropTarget=True)
            stage = None
        stats["copied"] += copied
        stats["existing"] += scanned - copied
        stats["done"] += 1
    finally:
        if stage:
            await database.drop_collection(stage)


async def _collection_id(database, col):
    cursor = await database.list_collections(filter={"name": col})
    entries = await cursor.to_list(length=1)
    return entries[0]["info"]["uuid"]


@Client.on_message(
    filters.private
    & filters.user(ADMINS)
    & filters.text
    & ~filters.command(["check_db", "cancel"])
)
async def receive_new_url(bot, message):
    uid = message.from_user.id
    pending = PENDING.get(uid)
    if not pending or message.text.startswith("/"):
        raise ContinuePropagation
    parts = message.text.strip().split()
    if (
        not parts
        or len(parts) > 2
        or not parts[0].startswith(("mongodb://", "mongodb+srv://"))
    ):
        if parts and parts[0].startswith("mongodb"):
            await _forget_uri(message)
        return await message.reply("Send a MongoDB URI or /cancel.")
    src = SOURCE.get(uid, {"url": DATABASE_URL, "db_name": DATABASE_NAME})
    name = parts[1] if len(parts) > 1 else DATABASE_NAME
    _clear(uid)
    stop = ACTIVE[uid] = asyncio.Event()
    old = new = None
    status = None
    try:
        status = await message.reply("Connecting to the destination…")
        if hasattr(message, "delete"):
            await _forget_uri(message)
        old = AsyncMongoClient(src["url"], serverSelectionTimeoutMS=12000)
        new = AsyncMongoClient(parts[0], serverSelectionTimeoutMS=12000)
        await asyncio.gather(old.admin.command("ping"), new.admin.command("ping"))
        source, dest = old[src["db_name"]], new[name]
        names = [
            c
            for c in await source.list_collection_names()
            if not c.startswith(("system.", "_yourx_stage_"))
        ]
        if not names:
            return await status.edit("No collections found in the source DB.")
        if name == src["db_name"] and (src["url"] == parts[0] or old.nodes & new.nodes):
            return await status.edit(
                "Source and destination must be different databases."
            )
        if pending["action"] == "copy_collection":
            if pending["collection"] not in names:
                return await status.edit("Selected collection is unavailable.")
            names = [pending["collection"]]
        stats = dict(done=0, copied=0, existing=0, skipped=0)
        for col in names:
            if stop.is_set():
                break
            count = await dest[col].count_documents({})
            if stop.is_set():
                break
            choice = await _decision(bot, message, col, count) if count else "resume"
            if choice == "cancel" or stop.is_set():
                stop.set()
                break
            if choice == "skip":
                stats["skipped"] += 1
                continue
            if choice == "replace" and name == src["db_name"]:
                # Separate host aliases can still refer to the same collection.
                if await _collection_id(source, col) == await _collection_id(dest, col):
                    return await status.edit(
                        "Stopped. Source and destination are the same collection."
                    )
            await _copy(
                source[col], dest, col, choice == "replace", stop, status, stats
            )
        heading = (
            "Stopped"
            if stop.is_set()
            else "Finished with skipped collections"
            if stats["skipped"]
            else "Copy complete"
        )
        text = (
            f"{heading}\nCollections completed: {stats['done']}/{len(names)}"
            f"\nCopied in completed collections: {stats['copied']:,}"
            f"\nExisting IDs retained: {stats['existing']:,}\nSkipped: {stats['skipped']}"
        )
        if (
            pending["action"] == "migrate"
            and stats["done"] == len(names)
            and not stop.is_set()
        ):
            text += "\nVerify the destination before changing DATABASE_URL and DATABASE_NAME."
        await status.edit(text)
    except Exception as exc:
        if status is not None:
            await _report(
                status,
                f"Copy incomplete ({type(exc).__name__}). Check the destination and resume. "
                "Existing IDs are retained on Resume.",
            )
    finally:
        ACTIVE.pop(uid, None)
        await asyncio.gather(
            *(c.close() for c in (old, new) if c is not None), return_exceptions=True
        )
