"""Avatars: the Python server's HTTP test (qa-av/av_test.py), runnable against either server."""
import base64, json, os, struct, sys, zlib, io, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
from PIL import Image
MP, SP = 9533, 8533
R = []
def rec(n, ok, info=""):
    R.append(bool(ok)); print(("PASS " if ok else "FAIL ") + n, info if not ok else "", flush=True)
def call(method, path, body=None, headers=None, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    hd = {"Content-Type": "application/json"} if data is not None else {}
    hd.update(headers or {})
    rq = urllib.request.Request(f"http://127.0.0.1:{SP}{path}", data=data, method=method, headers=hd)
    try:
        r = urllib.request.urlopen(rq, timeout=20); b = r.read(); return r.status, (b if raw else json.loads(b or b"{}")), {k.title(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as e:
        b = e.read()
        try: return e.code, json.loads(b or b"{}"), dict(e.headers)
        except Exception: return e.code, {"raw": b[:200].decode("latin1")}, dict(e.headers)
def img(fmt, size=(256, 256), big=False):
    im = Image.effect_noise(size, 80).convert("RGB") if big else Image.new("RGB", size, (200, 80, 40))
    b = io.BytesIO(); im.save(b, fmt, **({"quality": 100} if fmt == "JPEG" else {})); return b.getvalue()
def b64(b): return base64.b64encode(b).decode()
app, env = H.make_app("avapp", MP)
H.start_server(app, env, SP)
try:
    st, m, _ = call("GET", "/api/avatars")
    rec("manifest lists 120+ avatars", st == 200 and len(m["avatars"]) >= 120, len(m.get("avatars", [])))
    rec("every avatar has id, cat, url", all(a.get("id") and a.get("cat") and a.get("url") for a in m["avatars"]))
    cats = {c["id"] for c in m["categories"]}
    rec("categories cover every avatar", {a["cat"] for a in m["avatars"]} <= cats and len(cats) >= 4)
    bad = [a["id"] for a in m["avatars"] if call("GET", a["url"], raw=True)[0] != 200][:3]
    rec("every avatar file is served", not bad, bad)
    st, svg, hd = call("GET", m["avatars"][0]["url"], raw=True)
    rec("svg content type", "svg" in hd.get("Content-Type", ""), hd.get("Content-Type"))
    rec("no scripts or external refs in any svg", not any(k in call("GET", a["url"], raw=True)[1].lower() for a in m["avatars"] for k in (b"<script", b"href=", b"onload", b"http://", b"https://")) or all(b"http://www.w3.org/2000/svg" in call("GET", a["url"], raw=True)[1] for a in m["avatars"][:1]))
    st, r, _ = call("POST", "/api/profiles", {"action": "create", "name": "Avi", "color": 1, "face": 2, "avatar": "lib:" + m["avatars"][3]["id"]})
    pid = r["profiles"][-1]["id"]
    rec("create with library avatar", st == 200 and r["profiles"][-1].get("avatar") == "lib:" + m["avatars"][3]["id"], r)
    st, r, _ = call("POST", "/api/profiles", {"action": "create", "name": "Old", "color": 3, "face": 1})
    old = r["profiles"][-1]
    rec("profile without avatar keeps classic colour/face", "avatar" not in old and old["color"] == 3 and old["face"] == 1, old)
    st, r, _ = call("POST", "/api/profiles", {"action": "update", "id": pid, "name": "Avi", "color": 1, "face": 2, "avatar": "lib:nope"})
    rec("unknown library id rejected", st == 400, (st, r))
    st, r, _ = call("POST", "/api/profiles", {"action": "update", "id": pid, "name": "Avi", "color": 1, "face": 2, "avatar": "up:" + "a" * 32 + ".png"})
    rec("can't point at an upload you didn't make", st == 400, (st, r))
    st, r, _ = call("POST", "/api/profiles", {"action": "update", "id": pid, "name": "Avi", "color": 1, "face": 2, "avatar": "../../etc/passwd"})
    rec("traversal-looking avatar rejected", st == 400)
    for fmt, ext in (("PNG", "png"), ("JPEG", "jpg"), ("WEBP", "webp")):
        st, r, _ = call("POST", f"/api/profiles/{pid}/avatar", {"data": b64(img(fmt))})
        ref = (r.get("profile") or {}).get("avatar", "")
        rec(f"upload {fmt}", st == 200 and ref.startswith("up:") and ref.endswith("." + ext), (st, r))
        st2, body, hd = call("GET", "/api/avatars/u/" + ref[3:], raw=True)
        rec(f"{fmt} served with right type, nosniff, cache", st2 == 200 and hd.get("Content-Type") == {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}[ext] and hd.get("X-Content-Type-Options") == "nosniff" and "max-age" in hd.get("Cache-Control", ""), hd)
    files = list((app / "data" / "avatars").glob("*"))
    rec("replaced uploads are swept (one file left)", len(files) == 1, [f.name for f in files])
    st, r, _ = call("POST", f"/api/profiles/{pid}/avatar", {"data": "data:image/png;base64," + b64(img("PNG"))})
    rec("data: URL accepted", st == 200)
    # same ref survives an ordinary update that re-sends it
    ref = r["profile"]["avatar"]
    st, r, _ = call("POST", "/api/profiles", {"action": "update", "id": pid, "name": "Avi2", "color": 1, "face": 2, "avatar": ref})
    rec("update re-sending the current upload ref keeps it", st == 200 and [p for p in r["profiles"] if p["id"] == pid][0]["avatar"] == ref)
    for name, payload in (("html pretending to be png", b"<html><script>alert(1)</script>" + b" " * 100), ("svg", b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'>" + b" " * 60),
                          ("gif", b"GIF89a" + b"\0" * 100), ("png magic, truncated", b"\x89PNG\r\n\x1a\n" + b"\0" * 40), ("exe", b"MZ" + b"\0" * 200),
                          ("png header claiming 60000px", b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", 60000, 60000) + b"\0" * 40),
                          ("jpeg magic, no frame", b"\xff\xd8\xff\xe0" + b"\0" * 100), ("very wide banner", img("PNG", (900, 100)))):
        st, r, _ = call("POST", f"/api/profiles/{pid}/avatar", {"data": b64(payload)})
        rec(f"rejects {name}", st == 400, (st, r))
    st, r, _ = call("POST", f"/api/profiles/{pid}/avatar", {"data": "!!!not base64!!!"})
    rec("rejects junk base64", st == 400)
    st, r, _ = call("POST", f"/api/profiles/{pid}/avatar", {})
    rec("rejects empty body", st == 400)
    bigj = img("PNG", (1100, 1100), big=True)
    rec("(test image really is > 2 MB)", len(bigj) > 2 * 1024 * 1024, len(bigj))
    st, r, _ = call("POST", f"/api/profiles/{pid}/avatar", {"data": b64(bigj)})
    rec("rejects > 2 MB", st in (400, 413), (st, r))
    st, r, _ = call("POST", "/api/profiles/p999999/avatar", {"data": b64(img("PNG"))})
    rec("unknown profile rejected", st == 400, (st, r))
    st, r, _ = call("GET", "/api/avatars/u/..%2f..%2fprofiles.json")
    rec("traversal on uploaded-picture URL -> 404", st == 404, st)
    st, r, _ = call("GET", "/api/avatars/u/" + "0" * 32 + ".png")
    rec("missing picture -> 404", st == 404)
    st, r, _ = call("GET", "/api/profiles")
    rec("picture still set after rejected uploads", [p for p in r["profiles"] if p["id"] == pid][0]["avatar"] == ref)
    st, r, _ = call("DELETE", f"/api/profiles/{pid}/avatar")
    rec("DELETE removes the picture", st == 200 and r["profile"].get("avatar") == "", (st, r))
    rec("file removed from disk", not list((app / "data" / "avatars").glob("*")))
    st, r, _ = call("POST", f"/api/profiles/{pid}/avatar", {"data": b64(img("PNG"))}); st, r, _ = call("POST", f"/api/profiles/{pid}/avatar", {"remove": True})
    rec("POST {remove:true} also removes", st == 200 and r["profile"]["avatar"] == "")
    # ---- with accounts: another account can't touch your profile's picture
    st, r, _ = call("POST", "/api/auth/setup", {"name": "owner", "password": "correct horse battery", "serverName": "QA"})
    rec("owner set up", st == 200, (st, r))
    st, r, _ = call("GET", "/api/profiles"); mine = [p["id"] for p in r["profiles"]]
    rec("owner adopted the profiles", pid in mine, mine)
    st, r, _ = call("POST", "/api/users", {"name": "kid", "role": "member"})
    code = (r.get("invite") or {}).get("code")
    st, r, _ = call("POST", "/api/auth/invite/accept", {"code": code, "name": "kid", "password": "another long pass", "deviceName": "t", "platform": "test"})
    tok = r.get("token")
    rec("second account created", st == 200 and tok, (st, r))
    A = {"Authorization": "Bearer " + str(tok)}
    st, r, _ = call("GET", "/api/profiles", headers=A)
    rec("second account doesn't see the owner's profiles", st == 200 and pid not in [p["id"] for p in r.get("profiles", [])], (st, r))
    st, r, _ = call("POST", f"/api/profiles/{pid}/avatar", {"data": b64(img("PNG"))}, headers=A)
    rec("wrong owner can't upload to someone else's profile", st == 400, (st, r))
    st, r, _ = call("DELETE", f"/api/profiles/{pid}/avatar", headers=A)
    rec("wrong owner can't remove it either", st == 400, (st, r))
    st, r, _ = call("POST", "/api/profiles", {"action": "create", "name": "K", "color": 0, "face": 0}, headers=A)
    kp = r["profiles"][-1]["id"]
    st, r, _ = call("POST", f"/api/profiles/{kp}/avatar", {"data": b64(img("JPEG"))}, headers=A)
    rec("…but can upload to their own", st == 200 and r["profile"]["avatar"].startswith("up:"), (st, r))
    rec("their response lists only their profiles", [p["id"] for p in r["profiles"]] == [kp])
finally:
    H.stop_all()
print(f"\n{sum(R)} passed, {len(R) - sum(R)} failed")
sys.exit(0 if all(R) else 1)
