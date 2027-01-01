import logging
import re
import secrets
import time
from collections import deque
from urllib.parse import urlencode

from aiohttp import web

from database.users_chats_db import OTPRateLimited, email_filter, get_local_now, web_db
from info import ADMINS, is_bot_admin
from utils import temp
from web.http import get_client_ip
from web.identity import get_auth
from web.ui import build_page, form_wrapper

logger = logging.getLogger(__name__)
routes = web.RouteTableDef()

MIN_PASSWORD_LEN = 6
_AUTH_BUCKETS = {}
_AUTH_BUCKET_WINDOWS = {}
_AUTH_BUCKET_LIMIT = 4000
_client_ip = get_client_ip


def _prune_bucket(key, window):
    now = time.time()
    q = _AUTH_BUCKETS.get(key)
    if q is None:
        _AUTH_BUCKET_WINDOWS.pop(key, None)
        return None
    while q and now - q[0] >= window:
        q.popleft()
    if not q:
        _AUTH_BUCKETS.pop(key, None)
        _AUTH_BUCKET_WINDOWS.pop(key, None)
        return None
    return q


def _prune_all_buckets():
    # Login uses five-minute windows, registration/reset ten-minute windows.
    # Never prune one bucket using the duration of an unrelated request.
    for key in list(_AUTH_BUCKETS):
        _prune_bucket(key, _AUTH_BUCKET_WINDOWS.get(key, 600))


def _is_throttled(key, limit, window):
    q = _prune_bucket(key, window)
    if q is not None:
        return len(q) >= limit
    if len(_AUTH_BUCKETS) >= _AUTH_BUCKET_LIMIT:
        _prune_all_buckets()
    # At capacity, fail closed for new identities rather than erasing every
    # active limit and allowing an attacker to reset everyone else's counter.
    return len(_AUTH_BUCKETS) >= _AUTH_BUCKET_LIMIT


def _record_hit(key, window):
    q = _AUTH_BUCKETS.get(key)
    if q is None:
        if len(_AUTH_BUCKETS) >= _AUTH_BUCKET_LIMIT:
            _prune_all_buckets()
        if len(_AUTH_BUCKETS) >= _AUTH_BUCKET_LIMIT:
            return
        q = _AUTH_BUCKETS[key] = deque()
        _AUTH_BUCKET_WINDOWS[key] = window
    q.append(time.time())


def _is_https(req):
    return req.secure or req.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower() == "https"


def _form(endpoint, fields, button, *, telegram_id=None):
    inputs = []
    if telegram_id:
        inputs.append(f'<input type="hidden" name="tg_id" value="{telegram_id}">')
    for key in fields:
        label, name, kind, autocomplete = {
            "id": ("Telegram ID", "tg_id", "number", "off"),
            "email": ("Email", "email", "email", "email"),
            "pass": ("Password", "password", "password", "current-password"),
            "create": ("Create password", "password", "password", "new-password"),
            "reset": ("New password", "new_password", "password", "new-password"),
            "otp": ("6-digit code", "otp", "text", "one-time-code"),
        }[key]
        extra = ' inputmode="numeric" pattern="[0-9]{6}"' if key == "otp" else ""
        inputs.append(f'<label>{label}<input name="{name}" type="{kind}" autocomplete="{autocomplete}"{extra} required></label>')
    return (f'<form action="/api/{endpoint}" method="post">{"".join(inputs)}'
            f'<button class="submit-btn" type="submit">{button}</button></form>')


def _account(req, title, content, links=()):
    if links:
        anchors = "".join(f'<a href="/{url}">{text}</a>' for url, text in links)
        content += f'<nav class="account-links">{anchors}</nav>'
    card = form_wrapper(title, content, req.query.get("err"), req.query.get("msg"))
    return build_page(title, card, "login-bg")


@routes.get('/login')
async def login_user(req):
    role, _ = await get_auth(req)
    if role:
        return web.HTTPFound('/dashboard')
    return _account(req, "Sign in", _form("login", ("email", "pass"), "Sign in"),
                    (("forgot_password", "Forgot password?"), ("register", "Admin setup")))

@routes.post('/api/login')
async def api_login_user(req):
    d = await req.post()
    ip = _client_ip(req)
    email = str(d.get('email') or '').strip().lower()
    if _is_throttled(f"login_ip:{ip}", 30, 300) or (email and _is_throttled(f"login:{ip}:{email}", 10, 300)):
        return web.HTTPFound('/login?err=Too many login attempts. Please try again later.')
    user = await web_db.verify_login(email, d.get('password'))
    if user:
        if not is_bot_admin(int(user['tg_id']), ADMINS):
            return web.HTTPFound('/login?err=Only bot admins can sign in.')
        if int(user['tg_id']) in temp.BANNED_USERS:
            return web.HTTPFound('/login?err=This account is suspended.')
        key = f"login:{ip}:{email}"
        _AUTH_BUCKETS.pop(key, None)
        _AUTH_BUCKET_WINDOWS.pop(key, None)
        await web_db.col.update_one(
            {"tg_id": user['tg_id']},
            {"$set": {"last_login": get_local_now()}}
        )

        s = secrets.token_urlsafe(32)
        expiry = time.time() + 86400 * 7
        temp.USER_SESSIONS[s] = {'tg_id': user['tg_id'], 'expiry': expiry}
        if len(temp.USER_SESSIONS) > 5000:
            now = time.time()
            for k in [k for k, v in temp.USER_SESSIONS.items() if v.get('expiry', 0) <= now]:
                temp.USER_SESSIONS.pop(k, None)
        await web_db.create_session(s, user['tg_id'], expiry)
        destination = req.cookies.get('admin_return', '')
        if not re.fullmatch(r'/(?:watch|open-watch|download)/[0-9]+(?:[?][a-zA-Z0-9_=&.-]+)?', destination):
            destination = '/dashboard'
        res = web.HTTPFound(destination)
        res.set_cookie('user_session', s, max_age=86400 * 7, path='/',
                       httponly=True, secure=_is_https(req), samesite='Lax')
        res.del_cookie('admin_return', path='/api/login')
        return res
    _record_hit(f"login_ip:{ip}", 300)
    if email:
        _record_hit(f"login:{ip}:{email}", 300)
    return web.HTTPFound('/login?err=Invalid Email or Password')

@routes.get('/register')
async def register_user(req):
    return _account(req, "Admin setup", _form("register_step1", ("id", "email", "create"), "Send code via Telegram"),
                    (("login", "Back to sign in"),))

@routes.post('/api/register_step1')
async def api_register_step1(req):
    d = await req.post()
    try:
        tg_id = int(d.get('tg_id'))
        if tg_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return web.HTTPFound('/register?err=Invalid Telegram ID')
    if not is_bot_admin(tg_id, ADMINS):
        return web.HTTPFound('/register?err=Only bot admins can create an account.')
    ip = _client_ip(req)
    if _is_throttled(f"reg_ip:{ip}", 10, 600) or _is_throttled(f"reg_tg:{tg_id}", 5, 600):
        return web.HTTPFound('/register?err=Too many registration attempts. Please try again later.')
    _record_hit(f"reg_ip:{ip}", 600)
    _record_hit(f"reg_tg:{tg_id}", 600)
    email, password = str(d.get('email') or '').strip().lower(), d.get('password')
    if not email:
        return web.HTTPFound('/register?err=Email+required')
    if not password or len(password) < MIN_PASSWORD_LEN:
        return web.HTTPFound(f'/register?err=Password must be at least {MIN_PASSWORD_LEN} characters')

    if await web_db.col.find_one({"$or": [{"tg_id": tg_id}, {"email": email_filter(email)}]}, {"_id": 1}):
        return web.HTTPFound('/register?err=Unable to register with these details. If you already have an account, please sign in or reset your password.')

    otp = str(secrets.randbelow(900000) + 100000)
    now = time.time()
    for key, pending in list(temp.REG_PENDING.items()):
        if pending.get('expiry', 0) <= now:
            temp.REG_PENDING.pop(key, None)
    if len(temp.REG_PENDING) >= 2000 and tg_id not in temp.REG_PENDING:
        return web.HTTPFound('/register?err=Too many pending registrations. Please try again later.')
    temp.REG_PENDING[tg_id] = {'email': email, 'password': password, 'otp': otp, 'expiry': now + 300}
    try:
        await temp.BOT.send_message(tg_id, f"🔐 **Web Registration Verification**\n\nSomeone is trying to link your Telegram ID to this email: `{email}`\n\n**Your OTP is:** `{otp}`\n\n_Valid for 5 mins._")
    except Exception:
        if temp.REG_PENDING.get(tg_id, {}).get('otp') == otp:
            temp.REG_PENDING.pop(tg_id, None)
        return web.HTTPFound('/register?err=Failed to send OTP. Please start the Bot first in Telegram PM.')
    return web.HTTPFound(f'/verify_registration?tg_id={tg_id}')

@routes.get('/verify_registration')
async def verify_registration_page(req):
    try:
        tg_id = int(req.query.get('tg_id', ''))
        if tg_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return web.HTTPFound('/register')
    return _account(req, "Verify your account", "<p>Enter the code sent to your Telegram chat.</p>"
                    + _form("register_step2", ("otp",), "Verify code", telegram_id=tg_id))

@routes.post('/api/register_step2')
async def api_register_step2(req):
    d = await req.post()
    try:
        tg_id = int(d.get('tg_id'))
        if tg_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return web.HTTPFound('/register?err=Invalid Request')
    if not is_bot_admin(tg_id, ADMINS):
        return web.HTTPFound('/register?err=Only bot admins can create an account.')
    otp = str(d.get('otp') or '').strip()
    if tg_id not in getattr(temp, 'REG_PENDING', {}): return web.HTTPFound('/register?err=Session expired. Try again.')
    pending = temp.REG_PENDING[tg_id]
    if time.time() > pending['expiry']:
        del temp.REG_PENDING[tg_id]
        return web.HTTPFound('/register?err=OTP Expired. Please restart registration.')
    pending['tries'] = pending.get('tries', 0) + 1
    if pending['tries'] > 5:
        temp.REG_PENDING.pop(tg_id, None)
        return web.HTTPFound('/register?err=Too many wrong attempts. Please start again.')
    if not secrets.compare_digest(str(pending['otp']).encode(), otp.encode()): return web.HTTPFound(f'/verify_registration?tg_id={tg_id}&err=Invalid OTP')
    temp.REG_PENDING.pop(tg_id, None)
    try:
        success, msg = await web_db.create_user(tg_id, pending['email'], pending['password'])
    except Exception:
        return web.HTTPFound('/register?err=Could not complete registration. Please try again.')
    if success:
        return web.HTTPFound('/login?msg=Account created successfully! Please login.')
    return web.HTTPFound('/register?' + urlencode({'err': msg}))

@routes.get('/forgot_password')
async def forgot_password(req):
    return _account(req, "Reset password", _form("forgot_password", ("id",), "Send code via Telegram")
                    + "<hr>" + _form("reset_password", ("id", "otp", "reset"), "Update password"),
                    (("login", "Back to sign in"),))

@routes.post('/api/forgot_password')
async def api_forgot_password(req):
    try:
        tg_id = int((await req.post()).get('tg_id'))
        if tg_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return web.HTTPFound('/forgot_password?err=Invalid Telegram ID')
    if not is_bot_admin(tg_id, ADMINS):
        return web.HTTPFound('/forgot_password?err=Only bot admins can reset a password.')
    ip = _client_ip(req)
    if _is_throttled(f"fp_ip:{ip}", 10, 600) or _is_throttled(f"fp_tg:{tg_id}", 3, 600):
        return web.HTTPFound('/forgot_password?err=Too many OTP requests. Please try again later.')
    _record_hit(f"fp_ip:{ip}", 600)
    _record_hit(f"fp_tg:{tg_id}", 600)
    otp = None
    try:
        otp = await web_db.generate_otp(tg_id)
    except OTPRateLimited:
        pass
    if otp:
        try:
            await temp.BOT.send_message(tg_id, f"🔐 **YourX Password Reset**\n\nYour Password Reset OTP is: `{otp}`\n\nValid for 10 minutes. Do not share!")
        except Exception as e:
            logger.warning(f"Forgot-password OTP DM failed for {tg_id}: {e}")
    return web.HTTPFound('/forgot_password?msg=If that Telegram ID is registered and can receive bot messages, an OTP has been sent to your Telegram.')

@routes.post('/api/reset_password')
async def api_reset_password(req):
    d = await req.post()
    try:
        tg_id = int(d.get('tg_id'))
        if tg_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return web.HTTPFound('/forgot_password?err=Invalid Input')
    if not is_bot_admin(tg_id, ADMINS):
        return web.HTTPFound('/forgot_password?err=Only bot admins can reset a password.')
    new_password = d.get('new_password') or ''
    if len(new_password) < MIN_PASSWORD_LEN:
        return web.HTTPFound(f'/forgot_password?err=Password must be at least {MIN_PASSWORD_LEN} characters')
    if await web_db.verify_otp_and_reset(tg_id, d.get('otp'), new_password):
        for k in [k for k, v in temp.USER_SESSIONS.items() if v.get('tg_id') == tg_id]:
            temp.USER_SESSIONS.pop(k, None)
        try:
            await web_db.delete_user_sessions(tg_id)
        except Exception:
            pass
        return web.HTTPFound('/login?msg=Password updated successfully! Please login.')
    return web.HTTPFound('/forgot_password?err=Invalid or Expired OTP.')
