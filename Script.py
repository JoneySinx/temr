"""Telegram message templates. Command descriptions live in bot_commands."""
class script:
    START_TXT = """<b>YourX  ·  Library</b>

{}, {}
Search by title or tag in the Mini App. Tap a result to watch, save to a playlist or download.

<b>In groups</b>
Send a title to find matching files. Reply to media with /link to share it."""

    NEW_GROUP_TXT = """<b>#NewGroup 👥\n\n• Title: {}\n• ID: <code>{}</code>\n• Username: {}\n• Total Members: <code>{}</code></b>"""

    NEW_USER_TXT = """<b>#NewUser 👤\n\n• Name: {}\n• ID: <code>{}</code></b>"""

    NOT_FILE_TXT = """<b>{}, no results for “{}”.</b>
Check the spelling or search for the title without the year, season or video quality."""

    FILE_CAPTION = """<b>{file_name}</b>"""

    HELP_TXT = """<b>YourX  ·  Help</b>
{}, choose a command list."""

    LOG_INDEX_TXT = """📊 <b>#Indexing_Report</b>
📢 <b>{title}</b> · <code>{chat_id}</code>

{report}"""
