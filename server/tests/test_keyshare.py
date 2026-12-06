"""The owner gets the approved device keys. Explicit grants share artwork keys only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from keyshare import answer

cfg = {"tmdb_api_key": " tmdb ", "fanart_api_key": "art", "os_api_key": "sub", "os_password": "password",
       "prowlarr_api_key": "prowlarr", "shareKeys": "admins"}
artwork = {"tmdb_api_key": "tmdb", "fanart_api_key": "art"}

assert answer("owner", True, cfg) == (200, {"keys": dict(artwork, os_api_key="sub")})
assert answer("owner", False, cfg)[0] == 403
for role in ("member", "admin", "coowner"):
    assert answer(role, True, cfg)[0] == 403
    assert answer(role, True, cfg, True) == (200, {"keys": artwork})
    assert answer(role, False, cfg, True)[0] == 403
assert answer(None, True, cfg, True)[0] == 403
print("12 passed, 0 failed")
