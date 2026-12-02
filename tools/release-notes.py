#!/usr/bin/env python3
"""Release notes from the commits since the previous release tag.

    python3 tools/release-notes.py v0.2.4            # notes for v0.2.4 (HEAD if the tag doesn't exist yet)
    python3 tools/release-notes.py v0.2.4 --since v0.2.2

Groups commit subjects by the area they start with ("Android: …", "Web: …", "server-rs: …") and leaves out
test/CI/benchmark-only commits, so the notes read as what changed for people using Nimbus.
Standard library only; Python 3.9.
"""
import re
import subprocess
import sys

AREAS = [  # (heading, subject-prefix patterns, matched case-insensitively at the start); first match wins
    ("Rust server (preview)", [r"server-rs", r"rust"]),
    ("Mac app", [r"mac\b", r"mac player", r"mac app", r"macos"]),
    ("Phone, tablet & TV (Android)", [r"android"]),
    ("Windows & Linux", [r"desktop", r"windows", r"linux", r"tauri"]),
    ("Web app", [r"web\b", r"player", r"quality", r"settings", r"requests", r"ui\b"]),
    ("Remote access & linked devices", [r"remote", r"anywhere", r"p2p", r"linked", r"link"]),
    ("Accounts, sharing & security", [r"accounts?", r"security", r"red team", r"roles?", r"pins?", r"hand-?off",
                                      r"parental", r"permissions?"]),
    ("Server", [r"server\b", r"catalog", r"library", r"subs", r"subtitles", r"transcode", r"stream", r"encode",
                r"markers", r"prowlarr", r"backup", r"vpn"]),
]
SKIP = re.compile(r"^(test_|tests?\b|ci\b|.*\bci:|bench|shadow|mac-buildloop|.*compat|.*parity|.*COMPAT|merge\b|"
                  r"revert \"|wip\b|fixup!|squash!)", re.I)


def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()


def previous_tag(tag):
    tags = [t for t in git("tag", "-l", "v*", "--sort=-v:refname").splitlines() if t]
    if tag in tags:
        later = tags.index(tag)
        return tags[later + 1] if later + 1 < len(tags) else None
    return tags[0] if tags else None


def notes(tag, since=None):
    end = tag if tag in git("tag", "-l", tag).splitlines() else "HEAD"
    since = since or previous_tag(tag)
    rng = f"{since}..{end}" if since else end
    subjects = [s for s in git("log", "--no-merges", "--format=%s", rng).splitlines() if s.strip()]
    groups = {h: [] for h, _ in AREAS}
    other = []
    seen = set()
    for s in subjects:
        if SKIP.match(s) or s in seen:
            continue
        seen.add(s)
        for heading, pats in AREAS:
            if any(re.match(p + r"\s*[:(/]", s, re.I) or re.match(p + r"\b.*?:", s, re.I) for p in pats):
                body = s.split(":", 1)[1].strip() if ":" in s else s
                groups[heading].append(body[:1].upper() + body[1:])
                break
        else:
            other.append(s)
    out = [f"## Nimbus {tag}", ""]
    if since:
        out += [f"Changes since {since}.", ""]
    for heading, _ in AREAS:
        if groups[heading]:
            out += [f"### {heading}"] + [f"- {x}" for x in groups[heading]] + [""]
    if other:
        out += ["### Other"] + [f"- {x}" for x in other] + [""]
    out += ["### Downloads",
            "- **Mac:** `Nimbus.app.zip` (Python server core, the default) or `Nimbus-rust.app.zip` (Rust core preview; "
            "falls back to Python by itself).",
            "- **Android phone, tablet, TV:** `Nimbus-android.apk`.",
            "- **Windows:** `Nimbus-windows-setup.exe` or `Nimbus-windows-portable.zip`. **Linux:** `Nimbus-linux.AppImage` "
            "or `Nimbus-linux.deb`.",
            "- `SHA256SUMS.txt` lists a checksum for every file.", ""]
    return "\n".join(out)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    since = sys.argv[sys.argv.index("--since") + 1] if "--since" in sys.argv else None
    print(notes(sys.argv[1], since))
