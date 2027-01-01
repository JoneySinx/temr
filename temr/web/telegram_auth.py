import hashlib, hmac, json, os, time, urllib.parse
from temr.config import BOT_TOKEN

INIT_DATA_MAX_AGE = max(60, int(os.environ.get("INIT_DATA_TTL", "86400")))


def verify_telegram_init_data(init_data: str) -> dict | None:
    try:
        parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", None)
        if not received_hash:
            return None
        try:
            auth_date = int(parsed.get("auth_date", 0))
        except (TypeError, ValueError):
            return None
        now = time.time()
        if (
            auth_date <= 0
            or (now - auth_date) > INIT_DATA_MAX_AGE
            or (auth_date - now) > 300
        ):
            return None
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
        secret_key = hmac.new(
            b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256
        ).digest()
        expected_hash = hmac.new(
            secret_key, data_check_string.encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected_hash, received_hash):
            return None
        user_str = parsed.get("user", "{}")
        return json.loads(user_str)
    except Exception:
        return None
