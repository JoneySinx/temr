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
