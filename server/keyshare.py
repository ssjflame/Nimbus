"""API keys for the owner's devices, or artwork keys for individually approved accounts."""

KEYS = ("tmdb_api_key", "fanart_api_key", "os_api_key", "subdl_api_key")
ARTWORK_KEYS = ("tmdb_api_key", "fanart_api_key")
DENIED = "The owner has not shared API keys with this device."


def answer(role, can_copy, cfg, share_artwork=False):
    owner = role == "owner"
    if not can_copy or not (owner or (share_artwork and role in ("admin", "coowner", "member"))):
        return 403, {"error": DENIED}
    keys = {}
    for name in KEYS if owner else ARTWORK_KEYS:
        value = (cfg or {}).get(name)
        if isinstance(value, str) and value.strip():
            keys[name] = value.strip()
    return 200, {"keys": keys}
