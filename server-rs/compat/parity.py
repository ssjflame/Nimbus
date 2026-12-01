#!/usr/bin/env python3
"""How much of the Python server's HTTP surface the Rust server covers.

    python3 compat/parity.py            print the summary and the per-route table
    python3 compat/parity.py --write    also rewrite the table between the parity markers in COMPAT.md
    python3 compat/parity.py --check    exit 1 when COMPAT.md's table is out of date (CI)

A route is every "/api/…" (or /media/, /subs/, /img/, /linked/) string literal in server/*.py.
  written   the same literal appears in server-rs/src/*.rs (or it is listed as verified: some are matched by prefix)
  verified  written AND listed in compat/parity_verified.txt (route-or-prefix <tab> the CI suite that proves it)
Owners come from OWNERS below (longest matching prefix wins)."""
import os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
RS = os.path.dirname(HERE)
PY = os.path.join(os.path.dirname(RS), "server")
LIT = re.compile(r'"(/(?:api|media|subs|img|linked)(?:/[A-Za-z0-9_.{}<>-]*)*)"')

OWNERS = [   # prefix, owner
    ("/api/auth", "core (accounts)"), ("/api/users", "core (accounts)"), ("/api/devices", "core (accounts)"),
    ("/api/pair", "core (accounts)"), ("/api/ping", "core"), ("/api/status", "core"), ("/api/browse", "core"),
    ("/api/auth/2fa", "rust-net"), ("/api/auth/notices", "rust-net"), ("/api/sync", "rust-net"), ("/api/p2p", "rust-net"),
    ("/api/remote", "rust-net2"),
    ("/api/library/delete", "rust-features"), ("/api/handoff", "rust-media5"), ("/api/profiles/export", "rust-media5"),
    ("/api/profiles/import", "rust-media5"), ("/api/profiles/find", "rust-media5"), ("/api/library", "rust-lib"), ("/api/profiles", "rust-lib"),
    ("/api/state", "rust-lib"), ("/api/lists", "rust-lib"), ("/media", "rust-lib"), ("/subs", "rust-lib"),
    ("/api/thumb", "rust-integrate"), ("/api/subtrack", "rust-integrate"), ("/api/subs/list", "rust-integrate"),
    ("/api/catalog", "rust-catalog"), ("/api/art", "rust-catalog"), ("/api/recs", "rust-catalog"), ("/api/hero", "rust-catalog"),
    ("/api/person", "rust-catalog"), ("/api/people", "rust-catalog"), ("/api/details", "rust-catalog"), ("/api/tmdb", "rust-catalog"),
    ("/api/fanart", "rust-catalog"), ("/api/filter", "rust-catalog"), ("/api/search", "rust-catalog"), ("/api/perf", "rust-catalog"),
    ("/api/collection", "rust-catalog"), ("/api/season", "rust-catalog"), ("/api/title", "rust-catalog"), ("/api/trailer", "rust-catalog"),
    ("/api/ratings", "rust-catalog"), ("/img", "rust-catalog"), ("/api/img", "rust-catalog"), ("/api/artpick", "rust-catalog"),
    ("/api/stream", "rust-media"), ("/api/bars", "rust-media"), ("/api/markers", "rust-media"), ("/api/encode", "rust-media"),
    ("/api/subs", "rust-media"), ("/api/media-info", "rust-media"), ("/api/mediainfo", "rust-media"), ("/api/epthumb", "rust-media"),
    ("/api/play", "rust-media"), ("/api/intro", "rust-media"), ("/api/subsync", "rust-media"),
    ("/api/parental", "rust-features"), ("/api/activity", "rust-features"), ("/api/requests", "rust-features"),
    ("/api/avatars", "rust-features"), ("/api/backup", "rust-features"), ("/api/restore", "rust-features"),
    ("/api/prowlarr", "rust-features"), ("/api/shows", "rust-features"), ("/api/vpn", "rust-features"),
    ("/api/franchises", "rust-catalog"), ("/api/genres", "rust-catalog"), ("/api/episodes", "rust-catalog"),
    ("/api/autothumb", "rust-media"), ("/api/reveal", "unassigned"),
    ("/api/tidy", "unassigned"), ("/api/review", "unassigned"), ("/api/folders", "unassigned"), ("/api/config", "unassigned"),
    ("/api/upload", "unassigned"), ("/api/edit", "unassigned"), ("/api/linked", "unassigned (Python feature still landing)"),
    ("/linked", "unassigned (Python feature still landing)"),
]


# Files that mostly LIST other modules' routes (to gate or filter them): only these prefixes count as theirs.
GATEKEEPERS = {
    "parental": ("/api/parental", "/api/activity"), "linked": ("/api/linked", "/linked"), "features": (),
    "accounts": ("/api/auth", "/api/users", "/api/devices", "/api/pair"), "security": ("/api/auth",), "remote": ("/api/remote",),
    "presence": ("/api/presence", "/api/awake"), "awake": ("/api/awake",),   # they watch /media/, /linked/, /api/upload go by
}


def literals(folder, ext):
    out = {}
    for name in sorted(os.listdir(folder)):
        if not name.endswith(ext):
            continue
        try:
            text = open(os.path.join(folder, name), encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        if ext == ".rs" and name == "unported.rs":   # a table of who-may-call rules for routes with NO port: not "written"
            continue
        own = GATEKEEPERS.get(name[:-len(ext)])
        for m in LIT.finditer(text):
            r = m.group(1)
            if own is not None and not r.startswith(own):
                continue
            if r in ("/api", "/api/", "/api/v1", "/api/v2", "/api/v2/"):   # prefixes and other services' APIs, not routes
                continue
            if r in ("/media", "/subs", "/img", "/linked"):
                r = r + "/"
            out.setdefault(r, set()).add(name)
    return out


def owner(route):
    best = ("", "unassigned")
    for pre, who in OWNERS:
        if (route == pre or route.startswith(pre.rstrip("/") + "/") or route.startswith(pre)) and len(pre) > len(best[0]):
            best = (pre, who)
    return best[1]


def verified_map():
    out = []
    p = os.path.join(HERE, "parity_verified.txt")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            line = line.split("#")[0].rstrip()
            if "\t" in line:
                pre, suite = line.split("\t", 1)
                out.append((pre.strip(), suite.strip()))
    return out


def suite_for(route, vmap):
    best = ("", "")
    for pre, suite in vmap:
        hit = route == pre or (pre.endswith("*") and route.startswith(pre[:-1]))
        if hit and len(pre) > len(best[0]):
            best = (pre, suite)
    return best[1]


def build():
    py = literals(PY, ".py")
    rs = literals(os.path.join(RS, "src"), ".rs")
    vmap = verified_map()
    rows = []
    for r in sorted(py):
        suite = suite_for(r, vmap)
        written = r in rs or bool(suite)   # a verified route is written even when the Rust code matches it by prefix
        rows.append((r, ", ".join(sorted(py[r])), owner(r), written, suite))
    extra = sorted(set(rs) - set(py))
    return rows, extra


def table(rows, extra):
    n = len(rows)
    w = sum(1 for r in rows if r[3])
    v = sum(1 for r in rows if r[4])
    out = ["**Parity: %d of %d Python routes written in Rust (%d%%), %d verified by a CI suite (%d%%).**" % (w, n, 100 * w // max(n, 1), v, 100 * v // max(n, 1)), ""]
    by = {}
    for r in rows:
        o = by.setdefault(r[2], [0, 0, 0])
        o[0] += 1
        o[1] += 1 if r[3] else 0
        o[2] += 1 if r[4] else 0
    out += ["| Owner | Routes | Written | Verified |", "|---|---|---|---|"]
    for who in sorted(by):
        t, a, b = by[who]
        out.append("| %s | %d | %d | %d |" % (who, t, a, b))
    out += ["", "<details><summary>Every route</summary>", "", "| Route | Python file | Owner | Rust | Verified by |", "|---|---|---|---|---|"]
    for r, files, who, written, suite in rows:
        out.append("| `%s` | %s | %s | %s | %s |" % (r, files, who, "written" if written else "—", suite or "—"))
    if extra:
        out += ["", "Rust only (no Python equivalent): " + ", ".join("`%s`" % e for e in extra)]
    out += ["", "</details>"]
    return "\n".join(out), (n, w, v)


START, END = "<!-- parity:start (generated by compat/parity.py --write; don't edit by hand) -->", "<!-- parity:end -->"


def main():
    rows, extra = build()
    text, (n, w, v) = table(rows, extra)
    compat_md = os.path.join(RS, "COMPAT.md")
    cur = open(compat_md, encoding="utf-8").read() if os.path.exists(compat_md) else ""
    block = START + "\n" + text + "\n" + END
    if START in cur and END in cur:
        new = cur[:cur.index(START)] + block + cur[cur.index(END) + len(END):]
    else:
        new = cur.rstrip("\n") + "\n\n## Route by route\n\n" + block + "\n"
    if "--write" in sys.argv:
        open(compat_md, "w", encoding="utf-8").write(new)
    if "--check" in sys.argv and new != cur:
        print("COMPAT.md's parity table is out of date: run  make parity  in server-rs and commit it.")
        sys.exit(1)
    print("Parity: %d/%d routes written (%d%%), %d verified in CI (%d%%)" % (w, n, 100 * w // max(n, 1), v, 100 * v // max(n, 1)))
    if "--quiet" not in sys.argv and "--write" not in sys.argv and "--check" not in sys.argv:
        print(text)


if __name__ == "__main__":
    main()
