from urllib.parse import urlencode
import logging
import re
import secrets
import time
from .limits import AttemptLimits
from aiohttp import web
from temr.web.web_assets import build_page, form_wrapper, get_auth, get_client_ip
from temr.common import temp
from temr.config import ADMINS, is_bot_admin
from temr.database.users_chats_db import (
    web_db,
    get_local_now,
    OTPRateLimited,
)

logger = logging.getLogger(__name__)
login_routes = web.RouteTableDef()

MIN_PASSWORD_LEN = 6
_attempts = AttemptLimits()


async def _auth_form(req):
    # Keep upload-size allowances separate from small authentication forms.
    form = await req.clone(client_max_size=16384).post()
    if (
        any(not isinstance(value, str) for value in form.values())
        or len(form.get("email", "")) > 320
    ):
        raise web.HTTPBadRequest()
    return form


def _is_https(req):
    return (
        req.secure
        or req.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower()
        == "https"
    )


@login_routes.get("/login")
async def login_user(req):
    role, _ = await get_auth(req)
    if role:
        raise web.HTTPFound("/dashboard")
    content = '<form action="/api/login" method="post"><input type="email" name="email" placeholder="Email Address" required><input type="password" name="password" placeholder="Password" required><button class="submit-btn" type="submit">Admin sign in</button></form><div style="margin-top:20px; display:flex; justify-content:space-between; font-size:14px;"><a href="/forgot_password" style="color:var(--muted); text-decoration:none;">Forgot Password?</a><a href="/register" style="color:var(--text); text-decoration:none; font-weight:700;">Admin setup</a></div>'
    return build_page(
        "Sign In",
        form_wrapper(
            "Sign In", content, req.query.get("err", ""), req.query.get("msg", "")
        ),
        "login-bg",
    )


@login_routes.post("/api/login")
async def api_login_user(req):
    d = await _auth_form(req)
    ip = get_client_ip(req)
    email = str(d.get("email") or "").strip().lower()
    ip_key, account_key = f"login_ip:{ip}", f"login:{ip}:{email}"
    reservation = _attempts.reserve(300, {ip_key: 30, account_key: 10})
    if reservation is None:
        raise web.HTTPFound(
            "/login?err=Too many login attempts. Please try again later."
        )
    user = await web_db.verify_login(email, d.get("password"))
    if user:
        if not is_bot_admin(int(user["tg_id"]), ADMINS):
            raise web.HTTPFound("/login?err=Only bot admins can sign in.")
        if int(user["tg_id"]) in temp.BANNED_USERS:
            raise web.HTTPFound("/login?err=This account is suspended.")
        _attempts.login_success(ip_key, account_key, reservation)
        await web_db.col.update_one(
            {"tg_id": user["tg_id"]}, {"$set": {"last_login": get_local_now()}}
        )

        s = secrets.token_urlsafe(32)
        expiry = time.time() + 86400 * 7
        await web_db.create_session(s, user["tg_id"], expiry)
        temp.cache_session(s, {"tg_id": user["tg_id"], "expiry": expiry})
        destination = req.cookies.get("admin_return", "")
        if not re.fullmatch(
            r"/(?:watch|open-watch|download)/[0-9]+(?:[?][a-zA-Z0-9_=&.-]+)?",
            destination,
        ):
            destination = "/dashboard"
        res = web.HTTPFound(destination)
        res.set_cookie(
            "user_session",
            s,
            max_age=86400 * 7,
            path="/",
            httponly=True,
            secure=_is_https(req),
            samesite="Lax",
        )
        res.del_cookie("admin_return", path="/api/login")
        raise res
    raise web.HTTPFound("/login?err=Invalid Email or Password")


@login_routes.get("/register")
async def register_user(req):
    content = '<form action="/api/register_step1" method="post"><input type="number" name="tg_id" placeholder="Telegram ID (e.g. 123456)" required><input type="email" name="email" placeholder="Email Address" required><input type="password" name="password" placeholder="Create Password" required><button class="submit-btn" type="submit">Send OTP via Telegram</button></form><p style="margin-top:15px; font-size:14px; color:var(--muted)">Already have an account? <a href="/login" style="color:var(--text); text-decoration:none; font-weight:700;">Sign In</a></p>'
    return build_page(
        "Admin setup",
        form_wrapper("Admin setup", content, req.query.get("err", "")),
        "login-bg",
    )


@login_routes.post("/api/register_step1")
async def api_register_step1(req):
    d = await _auth_form(req)
    try:
        tg_id = int(d.get("tg_id"))
        if tg_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        raise web.HTTPFound("/register?err=Invalid Telegram ID")
    if not is_bot_admin(tg_id, ADMINS):
        raise web.HTTPFound("/register?err=Only bot admins can create an account.")
    ip = get_client_ip(req)
    if _attempts.reserve(600, {f"reg_ip:{ip}": 10, f"reg_tg:{tg_id}": 5}) is None:
        raise web.HTTPFound(
            "/register?err=Too many registration attempts. Please try again later."
        )
    email, password = str(d.get("email") or "").strip().lower(), d.get("password")
    if not email:
        raise web.HTTPFound("/register?err=Email+required")
    if not password or len(password) < MIN_PASSWORD_LEN:
        raise web.HTTPFound(
            f"/register?err=Password must be at least {MIN_PASSWORD_LEN} characters"
        )

    if await web_db.registration_exists(tg_id, email):
        raise web.HTTPFound(
            "/register?err=Unable to register with these details. If you already have an account, please sign in or reset your password."
        )

    password_hash = await web_db.prepare_registration(password)
    otp = str(secrets.randbelow(900000) + 100000)
    now = time.time()
    for key, pending in list(temp.REG_PENDING.items()):
        if pending.get("expiry", 0) <= now:
            temp.REG_PENDING.pop(key, None)
    if len(temp.REG_PENDING) >= 2000 and tg_id not in temp.REG_PENDING:
        raise web.HTTPFound(
            "/register?err=Too many pending registrations. Please try again later."
        )
    temp.REG_PENDING[tg_id] = {
        "email": email,
        "password_hash": password_hash,
        "otp": otp,
        "expiry": now + 300,
    }
    try:
        await temp.BOT.send_message(
            tg_id,
            f"🔐 **Web Registration Verification**\n\nSomeone is trying to link your Telegram ID to this email: `{email}`\n\n**Your OTP is:** `{otp}`\n\n_Valid for 5 mins._",
        )
    except Exception:
        if temp.REG_PENDING.get(tg_id, {}).get("otp") == otp:
            temp.REG_PENDING.pop(tg_id, None)
        raise web.HTTPFound(
            "/register?err=Failed to send OTP. Please start the Bot first in Telegram PM."
        )
    raise web.HTTPFound(f"/verify_registration?tg_id={tg_id}")


@login_routes.get("/verify_registration")
async def verify_registration_page(req):
    try:
        tg_id = int(req.query.get("tg_id", ""))
        if tg_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        raise web.HTTPFound("/register")
    content = f'<p style="color:var(--muted); margin-bottom:15px; font-size:14px;">We sent a 6-digit OTP to your Telegram bot PM.</p><form action="/api/register_step2" method="post"><input type="hidden" name="tg_id" value="{tg_id}"><input type="text" name="otp" placeholder="Enter 6-digit OTP" required><button class="submit-btn" type="submit">Verify & Admin setup</button></form>'
    return build_page(
        "Verify Registration",
        form_wrapper("Verify OTP", content, req.query.get("err", "")),
        "login-bg",
    )


@login_routes.post("/api/register_step2")
async def api_register_step2(req):
    d = await _auth_form(req)
    try:
        tg_id = int(d.get("tg_id"))
        if tg_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        raise web.HTTPFound("/register?err=Invalid Request")
    if not is_bot_admin(tg_id, ADMINS):
        raise web.HTTPFound("/register?err=Only bot admins can create an account.")
    otp = str(d.get("otp") or "").strip()
    if tg_id not in getattr(temp, "REG_PENDING", {}):
        raise web.HTTPFound("/register?err=Session expired. Try again.")
    pending = temp.REG_PENDING[tg_id]
    if time.time() > pending["expiry"]:
        del temp.REG_PENDING[tg_id]
        raise web.HTTPFound("/register?err=OTP Expired. Please restart registration.")
    pending["tries"] = pending.get("tries", 0) + 1
    if pending["tries"] > 5:
        temp.REG_PENDING.pop(tg_id, None)
        raise web.HTTPFound(
            "/register?err=Too many wrong attempts. Please start again."
        )
    if not secrets.compare_digest(str(pending["otp"]).encode(), otp.encode()):
        raise web.HTTPFound(f"/verify_registration?tg_id={tg_id}&err=Invalid OTP")
    temp.REG_PENDING.pop(tg_id, None)
    try:
        success, msg = await web_db.finish_registration(
            tg_id, pending["email"], pending["password_hash"]
        )
    except Exception:
        raise web.HTTPFound(
            "/register?err=Could not complete registration. Please try again."
        )
    if success:
        raise web.HTTPFound("/login?msg=Account created successfully! Please login.")
    raise web.HTTPFound("/register?" + urlencode({"err": msg}))


@login_routes.get("/forgot_password")
async def forgot_password(req):
    content = '<p style="color:var(--muted); margin-bottom:15px; font-size:14px;">Enter your Telegram ID to receive an OTP.</p><form action="/api/forgot_password" method="post"><input type="number" name="tg_id" placeholder="Telegram ID" required><button class="submit-btn" type="submit">Send OTP to Telegram</button></form><hr style="border:0; border-top:1px solid var(--border); margin:25px 0;"><form action="/api/reset_password" method="post"><input type="number" name="tg_id" placeholder="Confirm TG ID" required><input type="text" name="otp" placeholder="Enter OTP" required><input type="password" name="new_password" placeholder="New Password" required><button class="submit-btn" style="background:var(--text);color:var(--card);" type="submit">Update Password</button></form>'
    return build_page(
        "Reset Password",
        form_wrapper(
            "Reset Password",
            content,
            req.query.get("err", ""),
            req.query.get("msg", ""),
        ),
        "login-bg",
    )


@login_routes.post("/api/forgot_password")
async def api_forgot_password(req):
    try:
        tg_id = int((await _auth_form(req)).get("tg_id"))
        if tg_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        raise web.HTTPFound("/forgot_password?err=Invalid Telegram ID")
    if not is_bot_admin(tg_id, ADMINS):
        raise web.HTTPFound(
            "/forgot_password?err=Only bot admins can reset a password."
        )
    ip = get_client_ip(req)
    if _attempts.reserve(600, {f"fp_ip:{ip}": 10, f"fp_tg:{tg_id}": 3}) is None:
        raise web.HTTPFound(
            "/forgot_password?err=Too many OTP requests. Please try again later."
        )
    otp = None
    try:
        otp = await web_db.generate_otp(tg_id)
    except OTPRateLimited:
        pass
    if otp:
        try:
            await temp.BOT.send_message(
                tg_id,
                f"🔐 **YourX Password Reset**\n\nYour Password Reset OTP is: `{otp}`\n\nValid for 10 minutes. Do not share!",
            )
        except Exception as e:
            logger.warning(f"Forgot-password OTP DM failed for {tg_id}: {e}")
    raise web.HTTPFound(
        "/forgot_password?msg=If that Telegram ID is registered and can receive bot messages, an OTP has been sent to your Telegram."
    )


@login_routes.post("/api/reset_password")
async def api_reset_password(req):
    d = await _auth_form(req)
    try:
        tg_id = int(d.get("tg_id"))
        if tg_id <= 0:
            raise ValueError
    except (TypeError, ValueError):
        raise web.HTTPFound("/forgot_password?err=Invalid Input")
    if not is_bot_admin(tg_id, ADMINS):
        raise web.HTTPFound(
            "/forgot_password?err=Only bot admins can reset a password."
        )
    new_password = d.get("new_password") or ""
    if len(new_password) < MIN_PASSWORD_LEN:
        raise web.HTTPFound(
            f"/forgot_password?err=Password must be at least {MIN_PASSWORD_LEN} characters"
        )
    if await web_db.verify_otp_and_reset(tg_id, d.get("otp"), new_password):
        for k in [k for k, v in temp.USER_SESSIONS.items() if v.get("tg_id") == tg_id]:
            temp.USER_SESSIONS.pop(k, None)
        try:
            await web_db.delete_user_sessions(tg_id)
        except Exception:
            pass
        raise web.HTTPFound("/login?msg=Password updated successfully! Please login.")
    raise web.HTTPFound("/forgot_password?err=Invalid or Expired OTP.")
