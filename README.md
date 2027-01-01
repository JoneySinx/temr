# YourX

A Telegram media library with an aiohttp admin dashboard, Telegram Mini App and streaming player.

## Run locally

Use Python 3.11, MongoDB and FFmpeg with `ffprobe` on the executable path. Install the dependencies in a virtual environment with `python -m pip install -r requirements.txt`.

Supply `API_ID`, `API_HASH`, `BOT_TOKEN`, `ADMINS`, `LOG_CHANNEL`, `DATABASE_URL` and `URL` through the environment. Use a space-separated list of Telegram user IDs for `ADMINS` and a reachable HTTPS address for `URL`. See `info.py` for optional settings. Keep credentials outside the repository.

Start both services with `python -O bot.py`. The default HTTP port is 8080. Check `/health` for HTTP availability. The Dockerfile includes the Python dependencies, FFmpeg and timezone data.

## Where to make changes

| Feature | Files |
| --- | --- |
| Bot commands, help and callbacks | `bot_commands.py`, `plugins/commands.py`, `keyboards.py` |
| Indexing and data changes | `database/store.py`, `indexing.py`, `metadata.py`, `files.py`, `deletion.py` and `recycle.py` in the same directory |
| Search and pagination | `database/search.py`, `database/group_search.py`, `web/search.py`, `web/cursor.py` |
| File and group operations | `web/file_routes.py`, `web/group_routes.py`, `web/membership.py` |
| Application routes and identity | `web/__init__.py`, `web/access.py`, `web/identity.py` |
| Navigation and layout | `web/ui.py`, `web/controls.py`, `web/static/tokens.css`, `web/static/shell.css` |
| Home, actor videos and the Mini App | `web/static/media.js` and `controls.css`. Home and actor profiles also share `browse.js` and `groups.js`. |
| Posts and actors | `web/catalog_ui.py`, `web/catalog_search.py`, `web/catalog_cards.py` |
| Streaming and player | `web/playback.py`, `web/stream_routes.py`, `web/player.py`, `web/static/player.js` |
| Web and Telegram statistics | `database/statistics.py` |

Edit the source files in `web/static/`. At startup `web/assets.py` combines related files and generates content-based URLs. Restart the server after edits. No frontend build step is required. Only public CSS and JavaScript belong in these bundles. Keep user data in authenticated responses.

## Checks

Run `python -m unittest discover -s tests -v` from the repository root after installing the Python dependencies. These tests use a local HTTP server, fake identities and mocked database calls. They need no live bot or MongoDB instance.

Before release, exercise sign-in and OTP, playback and seeking, file edits, group changes, playlist updates, recycling and restoration on a test deployment connected to Telegram and a test database.
