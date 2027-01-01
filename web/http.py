"""Shared JSON and trusted proxy handling."""
import ipaddress

import orjson
from aiohttp import web


def fast_json(data):
    return orjson.dumps(data).decode('utf-8')


def fast_json_response(data, status=200, headers=None):
    body = orjson.dumps(data)
    res = web.Response(body=body, status=status, content_type="application/json", headers=headers)
    if len(body) >= 1024:
        res.enable_compression()
    return res


def private_json(data, status=200):
    return fast_json_response(data, status=status, headers={"Cache-Control": "no-store"})


_INTERNAL_PROXY_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def _is_public_ip(addr) -> bool:
    return not (addr.is_unspecified or addr.is_multicast or any(addr in net for net in _INTERNAL_PROXY_NETS))


def get_client_ip(req) -> str:
    remote = (getattr(req, "remote", None) or "").strip()
    if remote:
        try:
            remote_ip = ipaddress.ip_address(remote)
            if _is_public_ip(remote_ip):
                return str(remote_ip)
        except ValueError:
            pass

    headers = getattr(req, "headers", None) or {}
    fwd = (headers.get("X-Forwarded-For") or "").strip()
    if fwd:
        parsed = []
        for raw in fwd.split(","):
            tok = raw.strip()
            if not tok:
                continue
            try:
                parsed.append(ipaddress.ip_address(tok))
            except ValueError:
                continue
        for addr in reversed(parsed):
            if _is_public_ip(addr):
                return str(addr)
        if parsed:
            return str(parsed[-1])

    real_ip = (headers.get("X-Real-IP") or "").strip()
    if real_ip:
        try:
            return str(ipaddress.ip_address(real_ip))
        except ValueError:
            pass

    return remote or "unknown"


def api_error(message, status=400):
    return fast_json_response({"error": message}, status=status)


async def read_object(req, error="Invalid request body!"):
    """Accept only JSON objects, including for handlers that modify multiple records."""
    try:
        data = await req.json()
    except (ValueError, TypeError, LookupError, web.HTTPBadRequest, web.HTTPUnsupportedMediaType):
        data = None
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text=fast_json({"error": error}), content_type="application/json",
                                 headers={"Cache-Control": "no-store"})
    return data
