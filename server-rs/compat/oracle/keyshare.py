"""Sharing this server's API keys with the owner's (and, if the owner says so, admins') devices.

A phone that is also a server of its own, or a second computer, needs the same TMDB / fanart / subtitle keys to
fetch posters and descriptions itself. Typing them in again on every device is the alternative; this lets a
signed-in device copy them from a server its person helps run.

    GET  /api/keys         -> {"share": "owner"|"admins"|"off", "keys": {...}, "canChange": bool}   (403 for anyone else)
    POST /api/keys/share   {"share": ...}   owner only

Who gets them (config.json "shareKeys"):
    "owner"  (default)  the owner's own signed-in devices
    "admins"            the owner's and admins' devices
    "off"               nobody
Never members, never a device whose limits take server settings away, never passwords (the OpenSubtitles account
password stays on the server). A device that loses the right gets 403 and must drop its copy.
The Rust server's keyshare.rs is the same, line for line."""

SHARE = ("owner", "admins", "off")
KEYS = ("tmdb_api_key", "fanart_api_key", "os_api_key", "subdl_api_key")   # never os_username / os_password
DENIED = "Only the owner, and admins the owner has chosen, can copy this server's API keys."


def share_of(cfg):
    v = (cfg or {}).get("shareKeys")
    return v if v in SHARE else "owner"


def role_of(role):
    return "admin" if role == "coowner" else (role or "")


def allowed(role, can_settings, cfg):
    """May a signed-in person with this role, on a device that may (or may not) change server settings, copy the keys?"""
    role, share = role_of(role), share_of(cfg)
    if not can_settings or share == "off":
        return False
    return role == "owner" or (role == "admin" and share == "admins")


def answer(role, can_settings, cfg):
    """(status, json) for GET /api/keys."""
    if not allowed(role, can_settings, cfg):
        return 403, {"error": DENIED, "share": share_of(cfg) if role_of(role) == "owner" else None}
    keys = {}
    for k in KEYS:
        v = (cfg or {}).get(k)
        if isinstance(v, str) and v.strip():
            keys[k] = v.strip()
    return 200, {"share": share_of(cfg), "keys": keys, "canChange": role_of(role) == "owner"}


def set_share(role, body, cfg):
    """(status, json, new_cfg_or_None) for POST /api/keys/share."""
    if role_of(role) != "owner":
        return 403, {"error": "Only the owner decides who can copy this server's API keys."}, None
    v = (body or {}).get("share") if isinstance(body, dict) else None
    if v not in SHARE:
        return 400, {"error": "Choose owner, admins or off."}, None
    cfg = dict(cfg or {})
    cfg["shareKeys"] = v
    return 200, {"ok": True, "share": v}, cfg
