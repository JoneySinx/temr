"""Telegram media helpers shared by the catalog, player and repair worker."""
from io import BytesIO

from pyrogram import Client

from info import MEDIA_STORAGE_CHANNEL
from utils import temp


class TelegramConnecting(RuntimeError):
    def __init__(self):
        super().__init__("Telegram client is still connecting. Please retry in a few seconds.")


def require_bot() -> Client:
    client = temp.BOT
    if client is None:
        raise TelegramConnecting()
    return client


async def upload_photo(data: bytes | bytearray, filename: str) -> str | None:
    """Upload one web image and return its Telegram ID, if available."""
    client = temp.BOT
    if client is None:
        return None
    with BytesIO(data) as photo:
        photo.name = filename
        message = await client.send_photo(chat_id=MEDIA_STORAGE_CHANNEL, photo=photo)
    if not message or not message.photo:
        return None
    # Older clients expose sizes. Kurigram puts the largest ID on the photo.
    sizes = getattr(message.photo, "sizes", None)
    largest = getattr(sizes[-1], "file_id", None) if sizes else None
    return largest or message.photo.file_id


async def download_image(client: Client, file_id: str) -> bytes | None:
    """Read one preview and close every in-memory buffer, including grouped results."""
    result = await client.download_media(file_id, in_memory=True)
    if not result:
        return None
    buffers = result if isinstance(result, list) else [result]
    try:
        for buffer in buffers:
            data = buffer.getvalue()
            if data:
                return data
        return None
    finally:
        for buffer in buffers:
            buffer.close()
