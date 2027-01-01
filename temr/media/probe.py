import asyncio
from contextlib import aclosing
import json
import logging
import shutil
from .mp4 import parse_mp4, parse_mp4_tail
from .matroska import parse_mkv
from .avi import parse_avi
import subprocess
import tempfile

logger = logging.getLogger(__name__)

HEAD_MB = 2
TAIL_MB = 4
FETCH_TIMEOUT = 30
FFPROBE_TIMEOUT = 20

_MIN_W, _MAX_W = 16, 7680
_MIN_H, _MAX_H = 16, 4320
_MAX_DURATION_SEC = 2 * 86400

VIDEO_EXTS = frozenset(
    {
        ".mkv",
        ".mp4",
        ".m4v",
        ".mov",
        ".avi",
        ".webm",
        ".ts",
        ".m2ts",
        ".flv",
        ".wmv",
        ".mpg",
        ".mpeg",
    }
)


def _name_ext(file_name):
    name = str(file_name or "").strip().lower()
    if not name:
        return ""
    if "." in name:
        ext = name.rsplit(".", 1)[-1].strip()
        if ext and " " not in ext:
            return ext
    last = name.rsplit(None, 1)[-1] if name.split() else ""
    return last if ("." + last) in VIDEO_EXTS else ""


def should_probe_media(media, file_name=""):
    if media is None:
        return False
    obj_type = type(media).__name__.lower()
    if obj_type in ("video", "animation", "videonote", "video_note"):
        return True
    if obj_type != "document":
        return False
    mime = (getattr(media, "mime_type", None) or "").lower()
    if mime.startswith("video/"):
        return True
    ext = _name_ext(file_name or getattr(media, "file_name", "") or "")
    if ext and ("." + ext) in VIDEO_EXTS:
        return True
    return False


def _sane_wh(w, h):
    try:
        w, h = int(w), int(h)
    except (TypeError, ValueError):
        return (0, 0)
    if _MIN_W <= w <= _MAX_W and _MIN_H <= h <= _MAX_H:
        return (w, h)
    return (0, 0)


def _sane_dur(dur):
    try:
        d = float(dur)
    except (TypeError, ValueError):
        return None
    if 0 < d <= _MAX_DURATION_SEC:
        return int(round(d))
    return None


def _probe_mp4_with_tail(head, tail):
    w, h, duration = parse_mp4(head)
    if (w <= 0 or h <= 0) and tail and len(tail) >= 64:
        w2, h2, duration2 = parse_mp4_tail(tail)
        if w2 > 0 and h2 > 0:
            w, h = w2, h2
        if duration is None:
            duration = duration2
    return w, h, duration


def probe_bytes(head, tail=None, file_name=""):
    try:
        if not head or len(head) < 12:
            return {}
        w = h = 0
        dur = None
        if bytes(head[0:4]) == b"RIFF" and bytes(head[8:12]) == b"AVI ":
            w, h, dur = parse_avi(head)
        elif bytes(head[0:4]) == b"\x1a\x45\xdf\xa3":
            w, h, dur = parse_mkv(head)
        elif bytes(head[4:8]) == b"ftyp":
            w, h, dur = _probe_mp4_with_tail(head, tail)
        else:
            ext = _name_ext(file_name)
            if ext in ("mp4", "m4v", "mov"):
                w, h, dur = _probe_mp4_with_tail(head, tail)
            elif ext in ("mkv", "webm"):
                w, h, dur = parse_mkv(head)
            elif ext == "avi":
                w, h, dur = parse_avi(head)
            else:
                return {}
    except Exception:
        return {}
    out = {}
    w, h = _sane_wh(w, h)
    if w and h:
        out["w"], out["h"] = w, h
    dur = _sane_dur(dur)
    if dur:
        out["duration"] = dur
    return out


async def fetch_file_range(
    client,
    file_ref,
    file_size,
    offset_mb,
    chunks_mb,
    timeout=FETCH_TIMEOUT,
    *,
    diagnostics=None,
):
    if not client or not file_ref or chunks_mb <= 0:
        return b""
    try:
        from pyrogram.file_id import FileId
        from pyrogram.errors import FloodWait
    except Exception:
        return b""
    try:
        fid = FileId.decode(file_ref)
    except Exception:
        if diagnostics is not None:
            diagnostics["reason"] = "The Telegram media reference is invalid."
        return b""
    out = bytearray()
    cap = chunks_mb * 1024 * 1024
    try:

        async def _collect():
            async with aclosing(
                client.get_file(
                    fid,
                    file_size=file_size or 0,
                    limit=chunks_mb,
                    offset=offset_mb,
                )
            ) as chunks:
                async for chunk in chunks:
                    if not chunk:
                        break
                    out.extend(chunk)
                    if len(out) >= cap:
                        break

        await asyncio.wait_for(_collect(), timeout=timeout)
    except FloodWait:
        raise
    except Exception as e:
        if diagnostics is not None:
            part = "end" if offset_mb else "start"
            diagnostics["reason"] = (
                f"Could not read the {part} of the video ({type(e).__name__})."
            )
        logger.debug(f"[PROBE] range fetch fail (offset={offset_mb}MB): {str(e)[:80]}")
    return bytes(out)


def _ffprobe_available():
    try:
        return shutil.which("ffprobe") is not None
    except Exception:
        return False


def ffprobe_head(head):
    if not head or len(head) < 1024 or not _ffprobe_available():
        return {}
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                "-probesize",
                str(len(head)),
                "-analyzeduration",
                "2000000",
                "-i",
                "pipe:0",
            ],
            input=bytes(head),
            capture_output=True,
            timeout=FFPROBE_TIMEOUT,
        )
    except Exception:
        return {}
    try:
        if proc.returncode != 0 or not proc.stdout:
            return {}
        info = json.loads(proc.stdout.decode("utf-8", "replace"))
    except Exception:
        return {}
    out = {}
    try:
        for stream in info.get("streams", []) or []:
            if stream.get("codec_type") != "video":
                continue
            w = int(stream.get("width") or 0)
            h = int(stream.get("height") or 0)
            try:
                rot = int(float((stream.get("tags") or {}).get("rotate", 0)))
            except (TypeError, ValueError):
                rot = 0
            if rot in (90, 270):
                w, h = h, w
            w, h = _sane_wh(w, h)
            if w and h:
                out["w"], out["h"] = w, h
            break
        dur = (info.get("format") or {}).get("duration")
        dur = _sane_dur(dur)
        if dur:
            out["duration"] = dur
    except Exception:
        pass
    return out


async def probe_telegram_file(
    client,
    file_ref,
    file_size=0,
    file_name="",
    head_mb=HEAD_MB,
    tail_mb=TAIL_MB,
    *,
    diagnostics=None,
    samples=None,
):
    if not client or not file_ref:
        return {}
    try:
        from pyrogram.errors import FloodWait
    except Exception:
        FloodWait = ()
    opts = {"diagnostics": diagnostics} if diagnostics is not None else {}
    try:
        head = await fetch_file_range(client, file_ref, file_size, 0, head_mb, **opts)
    except FloodWait:
        raise
    except Exception:
        return {}
    if not head:
        if diagnostics is not None:
            diagnostics.setdefault("reason", "Telegram returned no video data.")
        return {}
    if samples is not None:
        samples[0] = head
    out = probe_bytes(head, None, file_name)
    if out.get("w") and out.get("h"):
        return out
    tail = None
    try:
        is_mp4 = len(head) >= 12 and bytes(head[4:8]) == b"ftyp"
        if not is_mp4 and file_name:
            is_mp4 = _name_ext(file_name) in ("mp4", "m4v", "mov")
        if is_mp4 and file_size and file_size > head_mb * 1024 * 1024:
            # Include the final partial MiB: MP4 moov metadata is often at
            # the very end of the file, after the last whole MiB boundary.
            total_mb = max((int(file_size) + 1024 * 1024 - 1) // (1024 * 1024), 1)
            tail_off = max(0, total_mb - tail_mb)
            try:
                tail = await fetch_file_range(
                    client, file_ref, file_size, tail_off, tail_mb, **opts
                )
            except FloodWait:
                raise
            except Exception:
                tail = None
            if tail:
                if samples is not None:
                    samples[tail_off] = tail
                out2 = probe_bytes(head, tail, file_name)
                if out2.get("w") and out2.get("h"):
                    return out2
                if out2.get("duration") and not out.get("duration"):
                    out["duration"] = out2["duration"]
    except FloodWait:
        raise
    except Exception as e:
        logger.debug(f"[PROBE] tail pass fail: {str(e)[:80]}")
    if out.get("w") and out.get("h"):
        return out
    try:
        fb = await asyncio.get_running_loop().run_in_executor(None, ffprobe_head, head)
    except Exception:
        fb = {}
    if fb.get("w") and fb.get("h"):
        if out.get("duration") and not fb.get("duration"):
            fb["duration"] = out["duration"]
        return fb
    if fb.get("duration") and not out.get("duration"):
        out["duration"] = fb["duration"]
    return out


def _decode_thumbnail(samples):
    """Keep the original MP4 offsets without downloading the intervening video."""
    with tempfile.NamedTemporaryFile() as video:
        for offset_mb, data in samples.items():
            video.seek(offset_mb * 1024 * 1024)
            video.write(data)
        video.flush()
        proc = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-format_whitelist",
                "mov,matroska,webm,avi,mpegts,mpeg,flv,asf",
                "-threads",
                "1",
                "-max_pixels",
                "33177600",
                "-i",
                video.name,
                "-map",
                "0:V:0",
                "-frames:v",
                "1",
                "-vf",
                "scale=640:640:force_original_aspect_ratio=decrease",
                "-threads",
                "1",
                "-q:v",
                "4",
                "-f",
                "image2pipe",
                "-c:v",
                "mjpeg",
                "pipe:1",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=FFPROBE_TIMEOUT,
        )
    if (
        proc.returncode == 0
        and proc.stdout.startswith(b"\xff\xd8")
        and proc.stdout.endswith(b"\xff\xd9")
    ):
        return proc.stdout
    return None


async def video_thumbnail(client, file_ref, file_size, samples):
    """Reuse the resolution probe's bounded samples, even for end-indexed MP4s."""
    size = int(file_size or 0)
    if not samples:
        samples[0] = await fetch_file_range(client, file_ref, size, 0, HEAD_MB)
    head = samples.get(0)
    if not head:
        return None
    if (
        len(samples) == 1
        and head[4:8] == b"ftyp"
        and b"moov" not in head
        and size > len(head)
    ):
        offset = max(HEAD_MB, (size + 1048575) // 1048576 - TAIL_MB)
        samples[offset] = await fetch_file_range(
            client, file_ref, size, offset, TAIL_MB
        )
    return await asyncio.to_thread(_decode_thumbnail, samples)
