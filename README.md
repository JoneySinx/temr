# temr

Run commands from the repository root so Pyrogram can discover the plugin files.
Use Python 3.11 with FFmpeg and ffprobe on PATH.

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
python -m unittest discover -s tests -v
```

The offline suite uses local test data. For live development, supply
`API_ID`, `API_HASH`, `BOT_TOKEN`, `ADMINS` (space-separated numeric IDs),
`LOG_CHANNEL`, `DATABASE_URL` and `URL` (public HTTPS base URL) through
the process environment. Use a development bot and database.

Start with `python -O -m temr`. The Docker entry point `python -O bot.py`
also works. Check `GET /health` on port 8080 or the configured `PORT`
for `{"status":"alive"}`. Check startup logs separately for Telegram and MongoDB.

## Code layout

- `temr/runtime.py` handles startup, shutdown and restart.
- `temr/telegram/` contains handlers, menus, keyboards and messages.
- `temr/database/` contains MongoDB operations and search ranking.
- `temr/media/` contains format parsers, probing, queues and stream security.
- `temr/web/app.py` assembles the aiohttp app. Bundled HTML fragments,
  CSS and JavaScript live in `temr/web/templates/`.
- `tests/routes.txt` records method and path order from the original app.
  Review changes to this snapshot when routes or hashed assets change.

## Integration and performance checks

Run `TEMR_TEST_LOCAL_MONGO=1 python -m unittest discover -s tests -v`
with a disposable MongoDB server on 127.0.0.1 port 27029. This test creates
and drops its own randomly named database. It covers group restoration,
registration with simulated OTP delivery, password verification, session
reload and logout. The default suite skips this one test.

Run `python scripts/check_live.py` with the deployment environment to check
MongoDB ping and collection read access, Telegram Bot API identity, and
Pyrogram authentication separately. The script uses an in-memory Telegram
session, sends no messages and exits unsuccessfully if any check fails.
Atlas SRV URLs require SRV and TXT DNS resolution and direct database
connectivity. Pyrogram requires MTProto connectivity even when HTTPS works.

The web login forms accept up to 16 KiB and emails up to 320 characters.
Login attempts count against process-local limits while verification is
pending. A successful login releases its IP reservation. The session cache
holds at most 5,000 entries and reloads evicted sessions from MongoDB.
Group restoration uses MongoDB expression projections (MongoDB 4.4+).

Streaming uses the smaller of STREAM_PREFETCH and STREAM_FETCH_CONCURRENCY
as the per-stream block window, including the block being written. Both
default to two. The offline stream tests simulate Telegram reads and check
byte ranges and overlapping requests. They do not measure network throughput.
