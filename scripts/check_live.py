"""Read-only integration checks. Never print connection details or user records."""

import asyncio
import logging
import os
import sys

import aiohttp
from pymongo import AsyncMongoClient
from pyrogram import Client


async def mongo():
    async with AsyncMongoClient(
        os.environ["DATABASE_URL"], serverSelectionTimeoutMS=8000, connectTimeoutMS=5000
    ) as client:
        await client.admin.command("ping")
        await client[os.getenv("DATABASE_NAME", "Cluster0")]["web_users"].find_one(
            {}, {"_id": 1}
        )


async def bot_api():
    async with aiohttp.ClientSession(trust_env=True) as session:
        async with session.get(
            "https://api.telegram.org/bot" + os.environ["BOT_TOKEN"] + "/getMe",
            allow_redirects=False,
        ) as response:
            response.raise_for_status()
            if not (await response.json())["result"]["is_bot"]:
                raise ValueError("Expected a bot")


async def telegram():
    async with Client(
        "check",
        api_id=int(os.environ["API_ID"]),
        api_hash=os.environ["API_HASH"],
        bot_token=os.environ["BOT_TOKEN"],
        in_memory=True,
        no_updates=True,
    ) as app:
        me = await app.get_me()
        if not me.is_bot:
            raise ValueError("Expected a bot")


async def check(fn):
    try:
        await asyncio.wait_for(fn(), 25)
    except Exception as exc:
        print(fn.__name__, type(exc).__name__, flush=True)
        return False
    print(fn.__name__, "OK", flush=True)
    return True


async def main():
    logging.disable(logging.CRITICAL)
    return all(await asyncio.gather(check(mongo), check(telegram), check(bot_api)))


if __name__ == "__main__":
    sys.exit(int(not asyncio.run(main())))
