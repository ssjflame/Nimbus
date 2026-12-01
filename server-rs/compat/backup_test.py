"""Backups over HTTP: export (keys redacted unless asked), list, import round-trip, multipart upload, hostile zips.
From the Python server's data tests; runs against whichever server NIMBUS_SERVER_BIN names."""
import io, json, sys, zipfile, http.client
import harness as H
MP, SP = 9591, 8591
FUNNEL = {"Tailscale-Funnel-Request": "1"}
R = []
def check(n, ok, info=""): R.append(bool(ok)); print(("PASS " if ok else "FAIL ") + n, "" if ok else info, flush=True)
def raw(method, path, body=None, headers=None):
    h = http.client.HTTPConnection("127.0.0.1", SP, timeout=30)
    h.request(method, path, body=body, headers=headers or {})
    r = h.getresponse(); b = r.read(); hd = {k.lower(): v for k, v in r.getheaders()}; h.close()
    return r.status, hd, b
def getj(path, headers=None):
    st, hd, b = raw("GET", path, headers=headers)
    try: return st, json.loads(b or b"null")
    except Exception: return st, None
try:
    app, env = H.make_app("backup", MP, extra_cfg={"os_api_key": "os-key", "library_folders": []})
    data = app / "data"; (data / "state").mkdir(parents=True)
    (data / "profiles.json").write_text(json.dumps({"profiles": [{"id": "p1", "name": "Albert", "color": 0, "face": 0, "kids": False}]}))
    (data / "state" / "p1.json").write_text(json.dumps({"progress": {"movies/X": {"t": 123, "d": 4000}}, "mylist": ["movie:1"]}))
    (data / "artchoice.json").write_text(json.dumps({"movie:1": {"tier": 100, "cardImage": "http://x"}}))
    (data / "tmdb_cache").mkdir(); (data / "tmdb_cache" / "a.json").write_text("{}")
    H.start_server(app, env, SP)
    st, hd, blob = raw("GET", "/api/backup")
    check("export ok", st == 200 and hd.get("content-type") == "application/zip", (st, hd))
    check("export filename", "Nimbus-backup-" in hd.get("content-disposition", ""), hd)
    check("export not cached", hd.get("cache-control") == "no-store", hd)
    z = zipfile.ZipFile(io.BytesIO(blob)); names = z.namelist()
    check("export has manifest+config+profiles+state", {"nimbus-backup.json", "config.json", "data/profiles.json", "data/state/p1.json", "data/artchoice.json"} <= set(names), names)
    check("export excludes caches", not any("tmdb_cache" in n for n in names), names)
    man = json.loads(z.read("nimbus-backup.json"))
    check("manifest", man.get("app") == "Nimbus" and man.get("format") == 1 and man.get("includesKeys") is False and man.get("includesAccounts") is False and "config.json" in man.get("files", []), man)
    cfg = json.loads(z.read("config.json"))
    check("keys redacted by default", cfg.get("tmdb_api_key") == "__redacted__" and cfg.get("os_api_key") == "__redacted__", cfg)
    check("non-secret settings kept", isinstance(cfg.get("library_folders"), list) and cfg.get("sub_langs") == "en", cfg)
    st, hd, blob_keys = raw("GET", "/api/backup?keys=1")
    cfgk = json.loads(zipfile.ZipFile(io.BytesIO(blob_keys)).read("config.json"))
    check("keys included when asked", cfgk.get("tmdb_api_key") == "qa-key", cfgk)
    check("visitor export 403", raw("GET", "/api/backup", headers=FUNNEL)[0] == 403)
    check("visitor backups list 403", getj("/api/backups", headers=FUNNEL)[0] == 403)
    # import round-trip: wreck state, then restore (redacted keys keep current values)
    (data / "profiles.json").write_text(json.dumps({"profiles": []}))
    (data / "state" / "p1.json").write_text(json.dumps({}))
    st, hd, b = raw("POST", "/api/backup/import", body=blob, headers={"Content-Type": "application/zip"})
    res = json.loads(b or b"{}")
    check("import ok", st == 200 and res.get("ok") and res.get("profiles") == 1 and res.get("includedKeys") is False and res.get("includedAccounts") is False, (st, res))
    check("profiles restored", json.loads((data / "profiles.json").read_text())["profiles"][0]["name"] == "Albert")
    check("state restored", json.loads((data / "state" / "p1.json").read_text()).get("mylist") == ["movie:1"])
    check("redacted keys kept current value", json.loads((app / "config.json").read_text()).get("tmdb_api_key") == "qa-key")
    check("safety backup made", res.get("safetyBackup") and (data / "backups" / res["safetyBackup"]).is_file(), res)
    st, j = getj("/api/profiles")
    check("server sees restored profiles", any(p.get("name") == "Albert" for p in (j or {}).get("profiles", [])), j)
    bnd = "XyZ123"
    mp = (f"--{bnd}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"b.zip\"\r\nContent-Type: application/zip\r\n\r\n").encode() + blob + f"\r\n--{bnd}--\r\n".encode()
    st, hd, b = raw("POST", "/api/backup/import", body=mp, headers={"Content-Type": f"multipart/form-data; boundary={bnd}"})
    check("multipart import ok", st == 200 and json.loads(b).get("ok"), b[:200])
    check("visitor import 403", raw("POST", "/api/backup/import", body=blob, headers=dict(FUNNEL, **{"Content-Type": "application/zip"}))[0] == 403)
    evil = io.BytesIO()
    with zipfile.ZipFile(evil, "w") as ez:
        ez.writestr("nimbus-backup.json", json.dumps({"app": "Nimbus", "format": 1}))
        ez.writestr("../../escape.json", "{}")
        ez.writestr("data/../../x.json", "{}")
        ez.writestr("data/evil.py", "print(1)")
    st, hd, b = raw("POST", "/api/backup/import", body=evil.getvalue(), headers={"Content-Type": "application/zip"})
    res = json.loads(b or b"{}")
    check("traversal members skipped", st == 200 and len(res.get("skipped", [])) == 3 and not (app.parent / "escape.json").exists() and not (app / "x.json").exists() and not (data / "evil.py").exists(), res)
    st, hd, b = raw("POST", "/api/backup/import", body=b"not a zip", headers={"Content-Type": "application/zip"})
    check("junk rejected 400", st == 400 and "error" in json.loads(b), b[:200])
    nm = io.BytesIO()
    with zipfile.ZipFile(nm, "w") as ez:
        ez.writestr("hello.json", "{}")
    check("zip without manifest rejected", raw("POST", "/api/backup/import", body=nm.getvalue(), headers={"Content-Type": "application/zip"})[0] == 400)
    newer = io.BytesIO()
    with zipfile.ZipFile(newer, "w") as ez:
        ez.writestr("nimbus-backup.json", json.dumps({"app": "Nimbus", "format": 99}))
    check("newer format rejected", raw("POST", "/api/backup/import", body=newer.getvalue(), headers={"Content-Type": "application/zip"})[0] == 400)
    check("empty body rejected", raw("POST", "/api/backup/import", body=b"", headers={"Content-Type": "application/zip"})[0] == 400)
    st, j = getj("/api/backups")
    check("backups list", st == 200 and len(j.get("backups", [])) >= 1 and all(set(x) == {"name", "size", "at"} for x in j["backups"]) and j.get("dir") == str(data / "backups"), j)
    check("at most 3 safety backups kept", len([x for x in j["backups"] if x["name"].startswith("pre-import-")]) <= 3, j)
    # a backup written by this server restores on it with accounts' files untouched when there are none
    st, hd, b = raw("POST", "/api/backup/import", body=blob_keys, headers={"Content-Type": "application/zip"})
    check("import of a with-keys backup", st == 200 and json.loads(b).get("includedKeys") is True, b[:200])
finally:
    H.stop_all()
print(f"\n{sum(R)} passed, {len(R) - sum(R)} failed"); sys.exit(0 if all(R) else 1)
