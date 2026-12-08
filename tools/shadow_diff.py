#!/usr/bin/env python3
"""Read-only shadow comparison: the same GET requests against the running Python server and a Rust server that was
started with NIMBUS_READONLY=1 on a copy of the JSON state. Prints a short report: status codes, response shapes,
list sizes, titles that differ and timings. Never prints values of settings, keys or tokens.

Covers the API pages plus a sample of 10 real titles (details, seasons, subtitles, qualities, markers, file info),
search, rows, people/devices/limits/parental views, pictures, a 64 KB video range, HEAD and one subtitle file each.

usage: shadow_diff.py RUST_PORT [PYTHON_PORT]
"""
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

SHADOW_ENV_ONLY = ("/api/backups",)
SECRET_HINTS = ("key", "token", "secret", "password", "pass", "cookie", "auth", "session", "cert", "hash", "salt")


def fetch(port, path):
    if not port:
        return None, None, 0.0
    t = time.time()
    try:
        with urllib.request.urlopen("http://127.0.0.1:%s%s" % (port, path), timeout=60) as r:
            code, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        code, raw = e.code, e.read()
    except Exception as e:  # connection refused, timeout
        return "ERR " + type(e).__name__, None, (time.time() - t) * 1000
    ms = (time.time() - t) * 1000
    try:
        return code, json.loads(raw.decode("utf-8")), ms
    except Exception:
        return code, "<%d bytes, not json>" % len(raw), ms


def fetch_raw(port, path, headers=None, method="GET"):
    """Non-JSON answers (pictures, video ranges, subtitles): status, a few headers and the body bytes."""
    if not port:
        return None, {}, b"", 0.0
    t = time.time()
    req = urllib.request.Request("http://127.0.0.1:%s%s" % (port, path), headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            code, hd, raw = r.status, r.headers, r.read(1 << 20)
    except urllib.error.HTTPError as e:
        code, hd, raw = e.code, e.headers, e.read(1 << 16)
    except Exception as e:
        return "ERR " + type(e).__name__, {}, b"", (time.time() - t) * 1000
    keep = {k: (hd.get(k) or "").split(";")[0].strip() for k in ("Content-Type", "Content-Range", "Accept-Ranges", "Content-Length")}
    return code, keep, raw, (time.time() - t) * 1000


RUNS = 5
LIVE = "python"   # how the running app is labelled; main() changes it when that app runs the Rust core


def p50(port, path):
    """Median time of RUNS more requests (the first, cold one is reported separately)."""
    if not port:
        return 0.0
    return statistics.median(fetch(port, path)[2] for _ in range(RUNS))


def shape(v, depth=0):
    """Type/keys/lengths only - no values."""
    if isinstance(v, dict):
        if depth >= 2:
            return "{%d keys}" % len(v)
        return "{" + ", ".join("%s:%s" % (k, shape(v[k], depth + 1)) for k in sorted(v)[:25]) + ("" if len(v) <= 25 else ", ...") + "}"
    if isinstance(v, list):
        return "[%d]" % len(v)
    return type(v).__name__


def titles(v):
    """Collect title-ish names from lists of dicts anywhere in the response (two levels deep)."""
    out = set()

    def walk(x, d):
        if d > 3:
            return
        if isinstance(x, list):
            for i in x:
                if isinstance(i, dict):
                    n = i.get("title") or i.get("name")
                    if isinstance(n, str):
                        out.add(n)
                walk(i, d + 1)
        elif isinstance(x, dict):
            for k, i in x.items():
                if not any(h in k.lower() for h in SECRET_HINTS):
                    walk(i, d + 1)

    walk(v, 0)
    return out


def safe_keys_diff(a, b):
    if not (isinstance(a, dict) and isinstance(b, dict)):
        return ""
    only_py = sorted(set(a) - set(b))
    only_rs = sorted(set(b) - set(a))
    s = []
    if only_py:
        s.append("keys only in python: " + ", ".join(only_py[:15]))
    if only_rs:
        s.append("keys only in rust: " + ", ".join(only_rs[:15]))
    return "; ".join(s)


def first_profile(v):
    lst = v.get("profiles") if isinstance(v, dict) else v
    if isinstance(lst, list):
        for p in lst:
            if isinstance(p, dict) and p.get("id") is not None:
                return str(p["id"])
    return ""


def sample_titles(lib, n=10):
    """Up to n titles spread evenly through the library (half films, half shows), in id order so runs compare."""
    lst = lib.get("titles") if isinstance(lib, dict) else lib
    if not isinstance(lst, list):
        return []
    lst = sorted((t for t in lst if isinstance(t, dict) and t.get("id") is not None), key=lambda t: str(t["id"]))
    shows = [t for t in lst if t.get("episodes")]
    films = [t for t in lst if not t.get("episodes")]
    def spread(xs, k):
        return [xs[i * len(xs) // k] for i in range(k)] if len(xs) > k else xs
    a = spread(films, n // 2)
    return a + spread(shows, n - len(a))


def main():
    rs = sys.argv[1]
    py = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] not in ("", "0") else None
    print("shadow run %s  rust=:%s  python=%s" % (time.strftime("%Y-%m-%d %H:%M:%S"), rs, (":" + py) if py else "not running"))
    _, st_py, _ = fetch(py, "/api/status")
    _, st_rs, _ = fetch(rs, "/api/status")
    def ver(v):
        return "%s/%s" % (v.get("version"), v.get("build", "-")) if isinstance(v, dict) else "?"
    build = os.environ.get("SHADOW_BUILD", "debug")
    note = "release build" if build == "release" else "DEBUG build: timings are not representative"
    # the live side is whatever the installed app runs: label it by what it reports, not "python"
    global LIVE
    if isinstance(st_py, dict) and st_py.get("server") == "rust":
        LIVE = "live-rust"
    print("versions: %s %s, rust %s (rust here is a %s; the left 'rust' column is this checkout, '%s' is the running app)"
          % (LIVE, ver(st_py), ver(st_rs), note, LIVE))
    print("timings: first answer, then p50 of %d more (ms)" % RUNS)
    _, prof, _ = fetch(py or rs, "/api/profiles")
    p = first_profile(prof)
    paths = ["/api/status", "/api/auth/state", "/api/profiles", "/api/library", "/api/library/sizes", "/api/genres",
             "/api/franchises", "/api/folders", "/api/titles", "/api/requests", "/api/activity", "/api/config", "/api/selfcheck",
             "/api/state?p=" + p, "/api/lists?p=" + p,
             "/api/catalog/available-rows?page=home&own=0&p=" + p, "/api/catalog/rows?page=home&p=" + p,
             "/api/catalog/hero?page=home&p=" + p]
    _, lib, _ = fetch(py or rs, "/api/library")
    sample = sample_titles(lib)
    vids, imgs, subs = [], [], []
    for t in sample:
        tid, tm, kind = t.get("id"), t.get("tmdbId"), t.get("type") or ("show" if t.get("episodes") else "movie")
        if tm:
            ctype = "tv" if kind in ("show", "tv") else "movie"
            paths.append("/api/catalog/details?type=%s&id=%s" % (ctype, tm))
            if ctype == "tv":
                paths.append("/api/catalog/season?id=%s&s=1" % tm)
                paths.append("/api/shows/missing?id=%s&tmdb=%s" % (urllib.parse.quote(str(tid or "")), tm))
        eps = t.get("episodes") or []
        first = eps[0] if eps and isinstance(eps[0], dict) else t
        v = first.get("video")
        if isinstance(v, str) and v.startswith("/media/"):
            vids.append(v)
        for u in (t.get("poster"), first.get("thumb")):
            if isinstance(u, str) and u.startswith("/") and len(imgs) < 12:
                imgs.append(u)
        for sub in (first.get("subtitles") or [])[:1]:
            if isinstance(sub, dict) and isinstance(sub.get("url"), str) and len(subs) < 4:
                subs.append(sub["url"])
    for v in vids[:4]:
        rel = urllib.parse.quote(urllib.parse.unquote(v[len("/media/"):]))
        paths += ["/api/subs/list?path=" + rel, "/api/stream/qualities?video=" + rel, "/api/markers?id=" + rel,
                  "/api/mediainfo?id=" + rel]
    for q in ("the", "a", "star", "zz-no-such-title"):
        paths.append("/api/catalog/search?q=" + q)
    paths += ["/api/catalog/rows?page=movies&p=" + p, "/api/catalog/rows?page=shows&p=" + p,
              "/api/catalog/available-rows?page=movies&own=0&p=" + p, "/api/library/filter?type=movie",
              "/api/library/filter?type=show", "/api/recs?row=for-you&count=10&p=" + p, "/api/ratings?p=" + p,
              "/api/devices", "/api/limits", "/api/limits/state", "/api/parental", "/api/parental/me",
              "/api/handoff/devices", "/api/handoff/settings", "/api/handoff/me", "/api/presence", "/api/media-info",
              "/api/encode/caps", "/api/encode/queue", "/api/stream/settings", "/api/subs/config", "/api/tidy/status",
              "/api/remote/status", "/api/p2p/status", "/api/awake/settings", "/api/avatars", "/api/backups"]
    same = skipped = 0
    total_py = total_rs = 0.0
    for path in paths:
        label = path.split("&p=")[0].split("?p=")[0][:58]
        cr, vr, mr = fetch(rs, path)
        cp, vp, mp = fetch(py, path)
        pr = p50(rs, path)
        pp = p50(py, path) if py else 0.0
        total_rs += pr
        total_py += pp
        sr = shape(vr) if vr is not None else "-"
        line = "%-58s rust %s %6.0f / p50 %6.1fms" % (label, cr, mr, pr)
        if py:
            line += " | %s %s %6.0f / p50 %6.1fms" % (LIVE, cp, mp, pp)
            if pr > 0.5 and pp > 0.5 and pr > pp * 1.2:
                line += "  SLOWER"
        unported = isinstance(vr, dict) and vr.get("unported")
        if unported:
            line += "  UNPORTED"
        print(line)
        # The running Python app is an older release than this checkout: a page it doesn't have yet can't be compared.
        if py and cp == 404 and cr == 200:
            skipped += 1
            print("    python app is older (no such page there): not compared")
            continue
        # The Rust copy only gets the small JSON state files, not the backup zips, so this can't match here.
        if label in SHADOW_ENV_ONLY:
            skipped += 1
            print("    not comparable in the shadow copy (state files only)")
            continue
        if py and cr == cp and shape(vr) == shape(vp) and titles(vr) == titles(vp):
            same += 1
            continue
        # Both refuse the same way (route missing on the older Python app, or unported on Rust): not a data mismatch.
        if py and cr == cp and isinstance(cr, int) and cr >= 400:
            same += 1
            print("    same refusal on both (%s)" % cr)
            continue
        # Rust answers with everything Python has plus newer fields (Python app older than this checkout): superset.
        if (py and cr == cp and isinstance(vr, dict) and isinstance(vp, dict) and set(vp) <= set(vr)
                and titles(vr) >= titles(vp) and all(shape(vr[k]) == shape(vp[k]) for k in vp if not isinstance(vp[k], (dict, list)))):
            same += 1
            print("    rust is a superset (newer fields: %s)" % ", ".join(sorted(set(vr) - set(vp))[:10]))
            continue
        if any(h in label.lower() for h in ("config", "auth")):
            if shape(vr) != shape(vp):
                print("    (shape of settings/auth not printed)")
            d = safe_keys_diff(vp, vr)
            if d:
                print("    " + d)
            continue
        if py:
            d = safe_keys_diff(vp, vr)
            if d:
                print("    " + d)
            elif shape(vr) != shape(vp):
                print("    python: " + shape(vp)[:300])
                print("    rust:   " + sr[:300])
            tp, tr = titles(vp), titles(vr)
            if tp != tr:
                a, b = sorted(tp - tr), sorted(tr - tp)
                print("    titles: python %d, rust %d; only python %d %s; only rust %d %s" % (len(tp), len(tr), len(a), a[:5], len(b), b[:5]))
                # rows pages: which row each odd title is in, and every row whose items differ (key, lengths, first diff)
                if isinstance(vp, dict) and isinstance(vr, dict) and isinstance(vp.get("rows"), list) and isinstance(vr.get("rows"), list):
                    rp = {r.get("key"): r for r in vp["rows"] if isinstance(r, dict)}
                    rr = {r.get("key"): r for r in vr["rows"] if isinstance(r, dict)}
                    names = lambda r: [str(i.get("title") or i.get("name") or "") for i in (r or {}).get("items") or [] if isinstance(i, dict)]
                    for k in list(rp) + [k for k in rr if k not in rp]:
                        np_, nr = names(rp.get(k)), names(rr.get(k))
                        if np_ != nr:
                            first = next((i for i in range(max(len(np_), len(nr))) if (np_[i:i + 1] or [None]) != (nr[i:i + 1] or [None])), None)
                            print("    row %s: python %d, rust %d; first difference at %s: python %r, rust %r"
                                  % (k, len(np_), len(nr), first, np_[first] if first is not None and first < len(np_) else None,
                                     nr[first] if first is not None and first < len(nr) else None))
        else:
            print("    rust:   " + sr[:300])
    # Pictures, video ranges and subtitle files: status, type and bytes.
    files_rs = files_py = 0.0
    raw_checks = [(u, None, "picture") for u in imgs[:10]]
    raw_checks += [(v, {"Range": "bytes=0-65535"}, "range") for v in vids[:4]]
    raw_checks += [(v, None, "head") for v in vids[:2]]
    raw_checks += [(u, None, "subtitle") for u in subs[:3]]
    for path, hdr, kind in raw_checks:
        method = "HEAD" if kind == "head" else "GET"
        cr, hr, br, mr = fetch_raw(rs, path, hdr, method)
        cp, hp, bp, mp = fetch_raw(py, path, hdr, method)
        # one cold read of a file on a cloud mount says little: time three more, live side first then this one
        tr_, tp_ = [], []
        for _ in range(3):
            tp_.append(fetch_raw(py, path, hdr, method)[3])
            tr_.append(fetch_raw(rs, path, hdr, method)[3])
        mr, mp = sorted(tr_)[1], sorted(tp_)[1]
        files_rs += mr
        files_py += mp
        label = "%s %s" % (kind, path.split("/")[-1][:40])
        ok = cr == cp and hr.get("Content-Type") == hp.get("Content-Type")
        why = ""
        if kind == "range":
            ok = ok and br == bp and hr.get("Content-Range") == hp.get("Content-Range")
            why = "bytes %s/%s range %s/%s" % (len(bp), len(br), hp.get("Content-Range"), hr.get("Content-Range"))
        elif kind == "head":
            ok = ok and hr.get("Content-Length") == hp.get("Content-Length") and hr.get("Accept-Ranges") == hp.get("Accept-Ranges")
            why = "length %s/%s ranges %s/%s" % (hp.get("Content-Length"), hr.get("Content-Length"), hp.get("Accept-Ranges"), hr.get("Accept-Ranges"))
        elif kind == "subtitle":
            norm = lambda b: b"\n".join(l.strip() for l in b.replace(b"\r", b"").strip().splitlines())
            ok = ok and norm(br) == norm(bp)
            why = "%d/%d bytes" % (len(bp), len(br))
        else:
            ok = ok and (len(br) > 0) == (len(bp) > 0)
            why = "%d/%d bytes" % (len(bp), len(br))
        print("%-40s rust %s %6.1fms | %s %s %6.1fms  (p50 of 3)" % (label, cr, mr, LIVE, cp, mp))
        if ok or (cr == cp and isinstance(cr, int) and cr >= 400):
            same += 1
            continue
        print("    type python %s rust %s; %s" % (hp.get("Content-Type"), hr.get("Content-Type"), why))
    if py:
        print("identical (status, shape, titles): %d/%d  (%d not comparable: older Python app / shadow copy)"
              % (same, len(paths) + len(raw_checks) - skipped, skipped))
        print("total p50 time: rust %.0fms, %s %.0fms  (pages %.0f / %.0f ms, files %.0f / %.0f ms)"
              % (total_rs + files_rs, LIVE, total_py + files_py, total_rs, total_py, files_rs, files_py))


def season_dump(port, label):
    """Shows whose seasons don't line up (one giant TMDB season, absolute-numbered files, Re:Zero-style): what the
    library holds per season vs what the details page lists and what each season endpoint answers. Read-only."""
    if not port:
        return
    _, lib, _ = fetch(port, "/api/library")
    lst = lib.get("titles") if isinstance(lib, dict) else []
    print("--- season layout check (%s)" % label)
    n = 0
    for t in lst or []:
        if not isinstance(t, dict) or not t.get("tmdbId") or not t.get("episodes"):
            continue
        local = {}
        for e in t["episodes"]:
            local[e.get("season")] = local.get(e.get("season"), 0) + 1
        _, d, _ = fetch(port, "/api/catalog/details?type=tv&id=%s" % t["tmdbId"])
        ts = d.get("tmdbSeasons") if isinstance(d, dict) else None
        ts = ts if isinstance(ts, list) else []
        tsn = [(x.get("season"), x.get("episodes") or x.get("episodeCount")) for x in ts if isinstance(x, dict)]
        odd = len(tsn) != len([k for k in local if k]) or any(c and c > 30 for _, c in tsn) or "zero" in str(t.get("title", "")).lower()
        if not odd:
            continue
        n += 1
        if n > 8:
            break
        print("%s (tmdb %s): library seasons %s | details seasons %s | layout %s" % (t.get("title"), t["tmdbId"], sorted(local.items(), key=lambda x: (x[0] is None, x[0])), tsn, (d or {}).get("nimbusLayout") if isinstance(d, dict) else None))
        for s, _c in tsn[:6]:
            code, sd, _ = fetch(port, "/api/catalog/season?id=%s&s=%s" % (t["tmdbId"], s))
            eps = sd.get("episodes") if isinstance(sd, dict) else None
            print("    season %s -> %s, %s eps, first %s" % (s, code, len(eps) if isinstance(eps, list) else "-", [(e.get("season"), e.get("episode"), (e.get("title") or "")[:24]) for e in (eps or [])[:2]]))


if __name__ == "__main__":
    main()
    try:
        season_dump(sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] not in ("", "0") else None, "running app")
    except Exception as e:
        print("season layout check failed:", e)
