#!/usr/bin/env python3
"""Read-only shadow comparison: the same GET requests against the running Python server and a Rust server that was
started with NIMBUS_READONLY=1 on a copy of the JSON state. Prints a short report: status codes, response shapes,
list sizes, titles that differ and timings. Never prints values of settings, keys or tokens.

usage: shadow_diff.py RUST_PORT [PYTHON_PORT]
"""
import json
import sys
import time
import urllib.error
import urllib.request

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


def main():
    rs = sys.argv[1]
    py = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] not in ("", "0") else None
    print("shadow run %s  rust=:%s  python=%s" % (time.strftime("%Y-%m-%d %H:%M:%S"), rs, (":" + py) if py else "not running"))
    _, st_py, _ = fetch(py, "/api/status")
    _, st_rs, _ = fetch(rs, "/api/status")
    def ver(v):
        return "%s/%s" % (v.get("version"), v.get("build", "-")) if isinstance(v, dict) else "?"
    print("versions: python %s, rust %s (rust here is a DEBUG build: timings are not representative)" % (ver(st_py), ver(st_rs)))
    _, prof, _ = fetch(py or rs, "/api/profiles")
    p = first_profile(prof)
    paths = ["/api/status", "/api/auth/state", "/api/profiles", "/api/library", "/api/library/sizes", "/api/genres",
             "/api/franchises", "/api/folders", "/api/titles", "/api/requests", "/api/activity", "/api/config", "/api/selfcheck",
             "/api/state?p=" + p, "/api/lists?p=" + p,
             "/api/catalog/available-rows?page=home&own=0&p=" + p, "/api/catalog/rows?page=home&p=" + p,
             "/api/catalog/hero?page=home&p=" + p]
    same = 0
    total_py = total_rs = 0.0
    for path in paths:
        label = path.split("?")[0] if "/catalog/" not in path else path.split("&p=")[0]
        cr, vr, mr = fetch(rs, path)
        cp, vp, mp = fetch(py, path)
        total_rs += mr
        total_py += mp
        sr = shape(vr) if vr is not None else "-"
        line = "%-40s rust %s %6.0fms" % (label, cr, mr)
        if py:
            line += " | python %s %6.0fms" % (cp, mp)
        unported = isinstance(vr, dict) and vr.get("unported")
        if unported:
            line += "  UNPORTED"
        print(line)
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
        else:
            print("    rust:   " + sr[:300])
    if py:
        print("identical (status, shape, titles): %d/%d" % (same, len(paths)))
        print("total time: rust %.0fms, python %.0fms" % (total_rs, total_py))


if __name__ == "__main__":
    main()
