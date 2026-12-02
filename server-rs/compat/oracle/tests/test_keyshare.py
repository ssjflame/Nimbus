"""keyshare.py: who may copy the server's API keys, and what the answer holds. Run: python3 test_keyshare.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import keyshare as K

ok = bad = 0
def check(label, cond, extra=None):
    global ok, bad
    if cond: ok += 1
    else: bad += 1; print("FAIL", label, extra)

CFG = {"tmdb_api_key": " t ", "fanart_api_key": "", "os_api_key": "o", "os_username": "u", "os_password": "pw", "subdl_api_key": None}
check("default is the owner's devices", K.share_of({}) == "owner" and K.share_of({"shareKeys": "everyone"}) == "owner" and K.share_of(None) == "owner")
check("owner allowed", K.allowed("owner", True, CFG))
check("admin not by default", not K.allowed("admin", True, CFG))
check("member never", not any(K.allowed("member", True, dict(CFG, shareKeys=s)) for s in K.SHARE))
check("no role never", not any(K.allowed(r, True, dict(CFG, shareKeys="admins")) for r in (None, "", "guest")))
check("admins when chosen (old name too)", K.allowed("admin", True, dict(CFG, shareKeys="admins")) and K.allowed("coowner", True, dict(CFG, shareKeys="admins")))
check("off means nobody", not K.allowed("owner", True, dict(CFG, shareKeys="off")))
check("a device limited away from settings", not K.allowed("owner", False, CFG))
st, j = K.answer("owner", True, CFG)
check("answer: trimmed, no blanks, never a password or username", st == 200 and j["keys"] == {"tmdb_api_key": "t", "os_api_key": "o"} and j["canChange"] is True and "pw" not in str(j), j)
st, j = K.answer("member", True, dict(CFG, shareKeys="admins"))
check("refusal has no keys and doesn't say what the setting is", st == 403 and "keys" not in j and j["share"] is None, j)
st, j = K.answer("owner", True, dict(CFG, shareKeys="off"))
check("the owner is told it is off", st == 403 and j["share"] == "off" and "keys" not in j, j)
st, j, cfg = K.set_share("admin", {"share": "admins"}, CFG)
check("only the owner changes it", st == 403 and cfg is None)
st, j, cfg = K.set_share("owner", {"share": "nope"}, CFG)
check("bad value", st == 400 and cfg is None)
st, j, cfg = K.set_share("owner", [1], CFG)
check("not an object", st == 400 and cfg is None)
st, j, cfg = K.set_share("owner", {"share": "admins"}, CFG)
check("saved without touching the rest", st == 200 and cfg["shareKeys"] == "admins" and cfg["tmdb_api_key"] == " t " and "shareKeys" not in CFG, cfg)
print("%d passed, %d failed" % (ok, bad)); sys.exit(1 if bad else 0)
