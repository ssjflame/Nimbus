#!/usr/bin/env python3
"""
Nimbus - a personal, Netflix-style streaming server for your own video files.

Run:   python3 server.py          (then open http://localhost:8080)
Needs: Python 3.8+ and nothing else (standard library only).

Library layout (everything is optional except the video files themselves):

  library/
    movies/
      Some Movie (2010).mp4              <- a loose file works
      Another Movie (2019)/              <- or a folder per movie
        movie.mp4
        poster.jpg   backdrop.jpg   info.json   movie.en.srt
    shows/
      Some Show/
        poster.jpg   backdrop.jpg   info.json
        Season 1/
          S01E01 - Pilot.mp4
          S01E02 - Second Episode.mkv
"""
import concurrent.futures
import copy
import difflib
import math
import hashlib
import io
import http.server
import json
import mimetypes
import os
import re
import shutil
import socketserver
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # sibling modules (filters.py) when run from elsewhere
import filters  # noqa: E402
import avatars as nimbus_avatars  # noqa: E402
import prowlarr  # noqa: E402
import webcache  # noqa: E402  (web-app files: versioned URLs, ETag, gzip)
import diag as nimbus_diag  # noqa: E402
nimbus_diag.build_id()   # fingerprint the code as loaded, before an update can change the files
import accounts  # noqa: E402  (users, device tokens, pairing; gates every request once an owner exists)
import episodes as episodes_mod  # noqa: E402
import libdelete  # noqa: E402
import transcode  # noqa: E402
import titlerequests  # noqa: E402  ("Request" a title the server doesn't have yet)
import linked  # noqa: E402
import guard  # noqa: E402  (rate limits and body caps for signed-in guests)

BRAND = "Nimbus"  # <- rename the site here (and BRAND at the top of static/app.js)
APP_VERSION = 12  # bump with static/app.js APP_VERSION so the page can spot an outdated server


# Why this (Python) server is running although the app wanted the Rust core: the Mac / desktop app passes the reason.
# One short plain line, shown in Settings -> About on every device; never a path or an address.
CORE_FALLBACK = re.sub(r"[^\w .,:;()'-]", "", os.environ.get("NIMBUS_CORE_FALLBACK", ""))[:160].strip()


def release_name():
    """The release this server shipped in ("0.2.4"); "dev" for a checkout. NIMBUS_RELEASE, else static/release.txt
    (written by the release workflows; the Rust core reads the same file)."""
    v = os.environ.get("NIMBUS_RELEASE", "").strip()
    if not v:
        try:
            v = (Path(__file__).resolve().parent / "static" / "release.txt").read_text(encoding="utf-8").strip()
        except Exception:
            v = ""
    v = v[:24]
    return v if v and all((c.isascii() and c.isalnum()) or c in ".-+" for c in v) else "dev"
ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"


def _in_mac_app():
    """True when this server runs from inside a macOS .app bundle (Nimbus.app/Contents/Resources/server)."""
    return sys.platform == "darwin" and ".app/Contents/" in str(ROOT)


def _data_paths():
    """Where Nimbus keeps its data and settings.
    NIMBUS_DATA_DIR / NIMBUS_CONFIG win; inside Nimbus.app the default is ~/Library/Application Support/Nimbus;
    otherwise (plain folder install) it stays ./data and ./config.json next to this file, as before."""
    env_data = os.environ.get("NIMBUS_DATA_DIR", "").strip()
    env_cfg = os.environ.get("NIMBUS_CONFIG", "").strip()
    if env_data:
        data = Path(env_data).expanduser()
        cfg = data / "config.json"
    elif _in_mac_app():
        data = Path.home() / "Library" / "Application Support" / "Nimbus"
        cfg = data / "config.json"
    else:
        data = ROOT / "data"
        cfg = ROOT / "config.json"
    if env_cfg:
        cfg = Path(env_cfg).expanduser()
    return data, cfg


DATA, CONFIG_FILE = _data_paths()
try:   # an existing config.json from an older version may be readable by everyone on this computer
    if CONFIG_FILE.is_file() and os.name != "nt" and CONFIG_FILE.stat().st_mode & 0o077:
        os.chmod(str(CONFIG_FILE), 0o600)
except OSError:
    pass
MIGRATE_MARKER = DATA / ".migrated.json"
# small state worth copying first when moving an old install to a new data folder (caches come after, in the background)
_STATE_NAMES = ("profiles.json", "accounts.json", "state", "artchoice.json", "sub_offsets.json", "sub_scales.json", "markers",
                "rename_log.json", "review.json", "tidy_seen.json", "tidy_kept.json", "meta.json", "overlay",
                "backups", "folders.json")
_MIGRATE_SKIP = ("run.json",)
_MIGRATE_LOG = []


def _copy_missing(src, dst, log):
    """Copy src (file or folder) to dst without ever overwriting something newer that's already there."""
    try:
        if src.is_dir():
            for f in src.rglob("*"):
                if f.is_file() and f.name not in _MIGRATE_SKIP:
                    t = dst / f.relative_to(src)
                    if t.exists() and t.stat().st_mtime >= f.stat().st_mtime:
                        continue
                    t.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, t)
            log.append("copied " + src.name + "/")
        elif src.is_file():
            if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
                log.append("kept newer " + dst.name)
                return
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            log.append("copied " + src.name)
    except Exception as e:   # a half-copied cache is fine; state is copied first
        log.append("failed " + src.name + ": " + str(e))


def _migrate_data():
    """One-time copy of an older install's data/ + config.json into the new data folder.
    Triggered by NIMBUS_MIGRATE_FROM=<old Nimbus folder>, or automatically when the new data folder is empty
    and an old ./data sits next to this file. Copies (never moves); never overwrites newer data."""
    src_root = os.environ.get("NIMBUS_MIGRATE_FROM", "").strip()
    old = Path(src_root).expanduser() if src_root else ROOT
    old_data, old_cfg = old / "data", old / "config.json"
    if os.path.abspath(str(old_data)) == os.path.abspath(str(DATA)):
        return   # plain folder install: nothing to move
    if MIGRATE_MARKER.exists():
        return
    if not (old_data.is_dir() or old_cfg.is_file()):
        return
    if not src_root:   # automatic only into an empty new folder
        if DATA.exists() and any(p.name != ".DS_Store" for p in DATA.iterdir()):
            return
    DATA.mkdir(parents=True, exist_ok=True)
    log = _MIGRATE_LOG
    if old_cfg.is_file() and old_cfg.resolve() != CONFIG_FILE.resolve():
        _copy_missing(old_cfg, CONFIG_FILE, log)
    names = [n for n in _STATE_NAMES if (old_data / n).exists()]
    for n in names:
        _copy_missing(old_data / n, DATA / n, log)
    try:
        MIGRATE_MARKER.write_text(json.dumps({"from": str(old), "at": time.time(), "log": log}, indent=1), "utf-8")
    except Exception:
        pass
    print("  Moved your Nimbus data to " + str(DATA) + " (copied from " + str(old) + ")")
    rest = [p for p in old_data.iterdir() if p.is_dir() or p.is_file()] if old_data.is_dir() else []
    rest = [p for p in rest if p.name not in _STATE_NAMES and p.name not in _MIGRATE_SKIP]
    if rest:   # caches (artwork, TMDB, probes…) follow in the background so startup stays fast
        def bg():
            for p in rest:
                _copy_missing(p, DATA / p.name, log)
            try:
                MIGRATE_MARKER.write_text(json.dumps({"from": str(old), "at": time.time(), "log": log, "caches": True}, indent=1), "utf-8")
            except Exception:
                pass
        threading.Thread(target=bg, daemon=True).start()


try:
    _migrate_data()
except Exception as _e:   # never block startup over a migration problem
    print("  Couldn't copy old Nimbus data: " + str(_e))


def _library_path():
    """Where the films live: --library PATH, the NIMBUS_LIBRARY env var, "library_path" in config.json,
    or the library folder next to this file. Point it at a Google Drive / rclone / NAS folder if you like."""
    if "--library" in sys.argv:
        i = sys.argv.index("--library")
        if i + 1 < len(sys.argv):
            return Path(sys.argv[i + 1]).expanduser()
    if os.environ.get("NIMBUS_LIBRARY"):
        return Path(os.environ["NIMBUS_LIBRARY"]).expanduser()
    try:
        cfg = json.loads(CONFIG_FILE.read_text("utf-8"))
        if cfg.get("library_path"):
            return Path(cfg["library_path"]).expanduser()
    except Exception:
        pass
    return ROOT / "library"


LIB = _library_path()
MOVIES = LIB / "movies"
SHOWS = LIB / "shows"
PROFILES_FILE = DATA / "profiles.json"
STATE_DIR = DATA / "state"
STATE_LOCK = threading.Lock()
MAX_PROFILES = 10   # same cap with or without accounts (accounts.MAX_PROFILES_PER_ACCOUNT)
PORT = int(os.environ.get("PORT", "8080"))
TMDB_BASE = os.environ.get("TMDB_BASE", "https://api.themoviedb.org/3")
TMDB_IMG = os.environ.get("TMDB_IMG", "https://image.tmdb.org/t/p/")
TMDB_LANG = os.environ.get("TMDB_LANG", "en-GB")
TMDB_REGION = os.environ.get("TMDB_REGION", "GB")

VIDEO_EXT = {".mp4", ".m4v", ".webm", ".mkv", ".mov", ".ogv", ".avi", ".wmv", ".ts", ".m2ts", ".mts", ".mpg", ".mpeg",
             ".flv", ".3gp", ".divx", ".vob", ".ogm", ".asf"}
NATIVE_EXT = {".mp4", ".m4v", ".webm", ".mov"}   # browsers can usually open these directly
IMAGE_EXT = [".jpg", ".jpeg", ".png", ".webp"]
SUB_EXT = {".vtt", ".srt"}
SAFE_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif", "image/bmp"}   # no SVG (scripts)
# what /media/ hands out: a library folder can be any folder on this computer, so everything else in it (documents,
# keys, an .html that came with a download) stays private even to people who can watch
MEDIA_SERVE_EXT = VIDEO_EXT | {".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wav", ".mka",
                               ".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp",
                               ".vtt", ".srt", ".ass", ".ssa"}
SUB_SERVE_EXT = {".vtt", ".srt", ".ass", ".ssa"}
SUB_SERVE_MAX = 16 * 1024 * 1024   # /subs/ reads the whole file: a subtitle is never this big

mimetypes.add_type("video/mp4", ".m4v")
mimetypes.add_type("video/webm", ".webm")
mimetypes.add_type("video/x-matroska", ".mkv")
mimetypes.add_type("video/quicktime", ".mov")
mimetypes.add_type("text/vtt", ".vtt")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("application/javascript", ".js")


# ---------------------------------------------------------------- helpers
def qs_get(url, key, default=""):
    return urllib.parse.parse_qs(url.query).get(key, [default])[0]


def load_config():
    try:
        return json.loads(CONFIG_FILE.read_text("utf-8"))
    except Exception:
        return {}


def read_json(path):
    try:
        return json.loads(path.read_text("utf-8"))
    except Exception:
        return {}


def write_json(path, data):
    # a temp name of its own per writer: two threads saving the same file (two players probing one video) used to
    # share "<name>.tmp", and the second replace() failed with "No such file or directory"
    tmp = path.with_name("%s.tmp%d-%d" % (path.name, os.getpid(), threading.get_ident()))
    try:
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), "utf-8")
        if path.name == "config.json":   # API keys (TMDB, OpenSubtitles, Prowlarr, fanart): this user only
            try:
                os.chmod(str(tmp), 0o600)
            except OSError:
                pass
        tmp.replace(path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


# ---------------------------------------------------------------- library folders ("roots")
# The main library keeps plain relative ids ("movies/X (2010)"). Every extra folder you add in
# Settings gets ids like "@downloads/Some.Film.2010.mkv", so progress, subtitles, thumbs, streaming,
# tidy/undo etc. all work the same way for every folder, and nothing can escape the chosen folders.
MAIN_ROOT = {"id": "main", "name": "Library", "kind": "auto", "main": True, "remote": False}
_roots_cache = {"at": 0.0, "val": None}
ROOT_STATUS = {}            # id -> {"status": "ok"|"missing"|"denied", "count": n, "error": ""}
PRIVACY_HINT = ("macOS needs to allow Terminal to access this folder - click Allow on the prompt, or open "
                "System Settings → Privacy & Security → Files and Folders (or Full Disk Access) and turn on Terminal.")


def invalidate_roots():
    _roots_cache["at"] = 0.0


def roots():
    now = time.time()
    if _roots_cache["val"] is not None and now - _roots_cache["at"] < 1.5:
        return _roots_cache["val"]
    cfg = load_config()
    out = [dict(MAIN_ROOT, path=LIB, rename=bool(cfg.get("auto_rename", True)))]
    for f in cfg.get("library_folders", []) or []:
        try:
            fp = Path(str(f["path"])).expanduser()
        except Exception:
            continue
        out.append({"id": str(f["id"]), "path": fp, "name": f.get("name") or fp.name, "kind": f.get("kind", "auto"),
                    "rename": bool(f.get("rename", False)), "main": False,
                    "remote": bool(f.get("remote")) or f.get("id") == "gdrive" or "NimbusDrive" in str(fp)})
    for r in out:
        try:
            r["real"] = r["path"].resolve()
        except Exception:
            r["real"] = r["path"]
    _roots_cache.update(at=now, val=out)
    return out


def root_by_id(rid):
    return next((r for r in roots() if r["id"] == rid), None)


def _roots_deepest_first():
    return sorted(roots(), key=lambda r: -len(str(r["path"])))


def root_of(p):
    """(root, path-inside-root) for a path, or (None, None)."""
    p = Path(p)
    for r in _roots_deepest_first():
        for base in (r["path"], r["real"]):
            try:
                return r, p.relative_to(base)
            except ValueError:
                pass
    try:
        rp = p.resolve()
    except Exception:
        return None, None
    for r in _roots_deepest_first():
        try:
            return r, rp.relative_to(r["real"])
        except ValueError:
            pass
    return None, None


def rel(p):
    r, rest = root_of(p)
    if r is None:
        raise ValueError(f"{p} is outside the library folders")
    s_ = rest.as_posix()
    if s_ == ".":
        s_ = ""
    if r["main"]:
        return s_
    return f"@{r['id']}/{s_}" if s_ else f"@{r['id']}"


def root_of_rel(r_):
    r_ = str(r_ or "")
    return root_by_id(r_[1:].split("/", 1)[0]) if r_.startswith("@") else root_by_id("main")


def lib_path(r_):
    """Turn an id from the browser ("movies/X", "@downloads/Y.mkv") back into a real path."""
    r_ = str(r_ or "").lstrip("/")
    if r_.startswith("@"):
        rid, _, rest = r_[1:].partition("/")
        root = root_by_id(rid)
        if not root:
            raise ValueError("That library folder isn't connected")
        return root["path"] / rest if rest else root["path"]
    return LIB / r_


def root_dirs(root):
    """Where films and shows go inside a folder (used by uploads and tidy)."""
    p = root["path"]
    if root["main"]:
        return p / "movies", p / "shows"
    if root["kind"] == "auto" and ((p / "movies").is_dir() or (p / "shows").is_dir()):
        return p / "movies", p / "shows"
    return p, p


def protected_dirs():
    out = set()
    for r in roots():
        out.add(r["path"])
        out.update(root_dirs(r) if r["path"].exists() else ())
    return out


def read_only_root(root):
    """Folders with "Tidy & rename files here" off: files are never moved; matches are kept in Nimbus's data."""
    return root is not None and not root["main"] and not root["rename"]


def media_url(p):
    return "/media/" + urllib.parse.quote(rel(p)) if p else None


def safe_name(name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", str(name)).strip().strip(".")
    return name[:150] or "Untitled"


def inside_lib(p):
    try:
        rp = Path(p).resolve()
    except Exception:
        return False
    for r in roots():
        try:
            rp.relative_to(r["real"])
            return True
        except ValueError:
            pass
    return False


_scan_tls = threading.local()   # during a library scan: folder -> {file names}, so each folder is listed ONCE
                                # (a 2,000-episode show did ~46,000 stat calls before; very slow on a Drive mount)


def _dir_files(folder):
    """Names of the files in a folder, cached for the duration of the current scan (None outside a scan)."""
    cache = getattr(_scan_tls, "dirs", None)
    if cache is None:
        return None
    k = str(folder)
    names = cache.get(k)
    if names is None:
        names = []
        try:
            with os.scandir(folder) as it:
                for e in it:
                    try:
                        if e.is_file():
                            names.append(e.name)
                    except OSError:
                        pass
        except OSError:
            pass
        cache[k] = names
    return names


class scan_cache_scope:
    """with scan_cache_scope(): ... - folder listings are reused inside (nested scopes share the outer one)."""
    def __enter__(self):
        self.own = getattr(_scan_tls, "dirs", None) is None
        if self.own:
            _scan_tls.dirs = {}
        return self

    def __exit__(self, *a):
        if self.own:
            _scan_tls.dirs = None
        return False


def find_image(folder, stems):
    names = _dir_files(folder)
    if names is not None:
        have = set(names)
        for stem in stems:
            for ext in IMAGE_EXT:
                for nm in (stem + ext, stem + ext.upper()):
                    if nm in have:
                        return folder / nm
        return None
    for stem in stems:
        for ext in IMAGE_EXT:
            for cand in (folder / (stem + ext), folder / (stem + ext.upper())):
                if cand.is_file():
                    return cand
    return None


SAMPLE_RE = re.compile(r"(^|[\s._\-\[(])(sample|trailer)([\s._\-\])]|$)", re.I)


def is_video(p):
    """A playable video - skips hidden/AppleDouble files, samples and partial downloads (.part/.!qB never match)."""
    n = p.name
    if n.startswith(".") or p.suffix.lower() not in VIDEO_EXT:
        return False
    if SAMPLE_RE.search(p.stem) or p.parent.name.lower() in ("sample", "samples"):
        return False
    return p.is_file()


def _undot(s):
    """'The.Matrix' -> 'The Matrix', but a name that already has spaces keeps its dots ('Kill Bill Vol. 1', 'Mr. Robot')."""
    if " " not in s.strip():
        s = s.replace(".", " ").replace("_", " ")
    return re.sub(r"\s{2,}", " ", s).strip()


ID_TAG = re.compile(r"\s*(?:\{(?:tmdb|tmdbid|imdb|imdbid|tvdb|tvdbid|edition)[-=][^}]*\}|\[(?:tmdb|tmdbid|imdb|imdbid|tvdb|tvdbid)[-=][^\]]*\])", re.I)


def split_title_year(name):
    # Plex / Jellyfin names: "Dune (2021) {tmdb-438631}", "Heat [1995] [imdbid-tt0113277]", "{edition-Director's Cut}"
    name = ID_TAG.sub("", name).strip() or name
    m = re.match(r"^(.*?)[\s._-]*[(\[]((?:19|20)\d{2})[)\]]\s*$", name)
    if m:
        return _undot(m.group(1)), int(m.group(2))
    m = re.match(r"^(.*?)[\s._-]+((?:19|20)\d{2})$", name)
    if m:
        return _undot(m.group(1)), int(m.group(2))
    # "Old.Movie.1999.DVDRip" / "Title (2015) [1080p]": a year followed only by release words
    m = re.match(r"^(.+?)[\s._-]*[(\[]?((?:19|20)\d{2})[)\]]?[\s._-]+(.+)$", name)
    if m and _undot(m.group(1)) and JUNK.match(re.sub(r"^[\s._\-(\[]+", "", m.group(3))):
        return _undot(m.group(1)).strip(" -"), int(m.group(2))
    return _undot(name), None


LANG_NAMES = {"en": "English", "eng": "English", "es": "Spanish", "spa": "Spanish", "fr": "French", "fre": "French",
              "de": "German", "ger": "German", "it": "Italian", "pt": "Portuguese", "ro": "Romanian", "rum": "Romanian",
              "ja": "Japanese", "jpn": "Japanese", "ko": "Korean", "kor": "Korean", "zh": "Chinese", "ru": "Russian",
              "ar": "Arabic", "nl": "Dutch", "pl": "Polish", "tr": "Turkish", "hi": "Hindi", "sv": "Swedish",
              "da": "Danish", "no": "Norwegian", "fi": "Finnish", "el": "Greek", "he": "Hebrew", "hu": "Hungarian",
              "cs": "Czech", "th": "Thai", "vi": "Vietnamese", "id": "Indonesian", "ms": "Malay", "uk": "Ukrainian",
              "bg": "Bulgarian", "hr": "Croatian", "sr": "Serbian", "fa": "Persian", "pb": "Portuguese (BR)",
              "pt-br": "Portuguese (BR)", "zh-cn": "Chinese (Simplified)", "zh-tw": "Chinese (Traditional)"}


SUB_OFFSETS_FILE = DATA / "sub_offsets.json"


def sub_offsets():
    return read_json(SUB_OFFSETS_FILE) if SUB_OFFSETS_FILE.exists() else {}


SUB_SCALES_FILE = DATA / "sub_scales.json"   # frame-rate fixes from auto-sync: {sub path: scale}
SUBSYNC_CACHE = DATA / "subsync_cache.json"
SUBSYNC_STATUS = {}                                   # sub path -> {"state": "running"|"done"|"error", ...}


def sub_scales():
    return read_json(SUB_SCALES_FILE) if SUB_SCALES_FILE.exists() else {}


def _scale_q(path, scales=None):
    sc = (scales if scales is not None else sub_scales()).get(path)
    return f"?s={sc}" if sc and abs(sc - 1) > 1e-6 else ""


_ACCENT_FOLD = str.maketrans("ÀÁÂÃÄÅÇÈÉÊËÌÍÎÏÑÒÓÔÕÖÙÚÛÜÝàáâãäåçèéêëìíîïñòóôõöùúûüýÿĀāĂăĄąĆćĈĉĊċČčĎďĒēĔĕĖėĘęĚěĜĝĞğĠġĢģĤĥĨĩĪīĬĭĮįİĴĵĶķĹĺĻļĽľŃńŅņŇňŌōŎŏŐőŔŕŖŗŘřŚśŜŝŞşŠšŢţŤťŨũŪūŬŭŮůŰűŲųŴŵŶŷŸŹźŻżŽž", "AAAAAACEEEEIIIINOOOOOUUUUYaaaaaaceeeeiiiinooooouuuuyyAaAaAaCcCcCcCcDdEeEeEeEeEeGgGgGgGgHhIiIiIiIiIJjKkLlLlLlNnNnNnOoOoOoRrRrRrSsSsSsSsTtTtUuUuUuUuUuUuWwYyYZzZzZz")


def _fold_accents(s):
    """'Pokémon' in either Unicode form -> 'Pokemon'. macOS file names are often decomposed (e + U+0301) while a
    subtitle saved by a browser is composed, so the same-looking names don't compare equal. Same table as server-rs."""
    return re.sub("[\u0300-\u036f]", "", s).translate(_ACCENT_FOLD)


def _sub_rest(name, stem, fstem):
    """What follows the video's name in a subtitle file name ('.en.srt'), or None when it isn't this video's."""
    if name.startswith(stem):
        return name[len(stem):]
    fn = _fold_accents(name)
    return fn[len(fstem):] if fstem != stem and fn.startswith(fstem) else None


def subtitles_for(video):
    offs = sub_offsets()
    subs = []
    stem = video.stem
    fstem = _fold_accents(stem)
    scs = sub_scales()
    names = _dir_files(video.parent)
    if names is not None:   # inside a scan: filter by name first (cheap), only build paths for actual matches
        listing = [video.parent / n for n in sorted(names) if _sub_rest(n, stem, fstem) is not None and os.path.splitext(n)[1].lower() in SUB_EXT]
    else:
        listing = sorted(video.parent.iterdir())
    for f in listing:
        rest = _sub_rest(f.name, stem, fstem)
        # "Show S01E1.en.srt" belongs to "Show S01E1.mkv" but "Show S01E10.en.srt" doesn't
        if f.suffix.lower() in SUB_EXT and rest is not None and rest[:1] in (".", "-", "_", " "):
            label = rest[:-len(f.suffix)].strip(".-_ ") or "Subtitles"
            parts = label.split(".")
            code = parts[0].lower()
            nice = LANG_NAMES.get(code, label)
            if "forced" in label.lower():
                nice += " (Forced)"
            if "sdh" in label.lower() or "hi" in [x.lower() for x in parts[1:]]:
                nice += " (SDH)"
            num = [x for x in parts[1:] if x.isdigit()]
            if num:
                nice += f" ({num[0]})"
            subs.append({"label": nice, "lang": code[:3], "path": rel(f), "offset": offs.get(rel(f), 0),
                         "scale": scs.get(rel(f), 1.0), "sync": SUBSYNC_STATUS.get(rel(f)),
                         "url": "/subs/" + urllib.parse.quote(rel(f)) + _scale_q(rel(f), scs)})
    return subs


def mtime(p):
    try:
        return p.stat().st_mtime
    except OSError:
        return 0


# ---------------------------------------------------------------- scanning
def prefer_native(files):
    """If 'Film.mkv' and 'Film.mp4' both exist, keep the ORIGINAL (best-quality) file as the one Nimbus plays.

    The native app plays MKV/HEVC/TrueHD directly, so an MP4 twin is treated as a lesser copy: prefer
    non-MP4 containers, then the larger file. Twins are remembered in TWIN_COPIES (primary path -> others)."""
    best = {}
    for f in files:
        k = (str(f.parent), f.stem)
        cur = best.get(k)
        if cur is None or _original_rank(f) > _original_rank(cur):
            best[k] = f
    for f in files:
        b = best.get((str(f.parent), f.stem))
        if b is not None and b != f:
            TWIN_COPIES.setdefault(str(b), set()).add(str(f))
    return [f for f in files if best.get((str(f.parent), f.stem)) == f]


TWIN_COPIES = {}  # str(primary video) -> {str(other copies with the same name)}


def _original_rank(f):
    try:
        size = f.stat().st_size
    except OSError:
        size = 0
    return (f.suffix.lower() not in NATIVE_EXT, size)


def twin_copies(video):
    """Library ids of same-named lesser copies of a video (e.g. an old MP4 next to the MKV original)."""
    out = []
    for o in sorted(TWIN_COPIES.get(str(video), ())):
        try:
            if Path(o).exists():
                out.append(rel(Path(o)))
        except ValueError:
            pass
    return out


def thumb_url(video, width=640):
    return f"/api/thumb?v={urllib.parse.quote(rel(video))}&w={width}" if FFMPEG and video else None


def videos_in(d, depth=3):
    """Videos inside a folder, a few levels deep (torrent folders often nest), skipping hidden/sample folders."""
    out = []
    try:
        for e in os.scandir(d):
            if e.name.startswith("."):
                continue
            pth = Path(e.path)
            if e.is_dir(follow_symlinks=False):
                if depth > 1 and e.name.lower() not in ("sample", "samples", "extras", "featurettes", "subs", "subtitles"):
                    out += videos_in(pth, depth - 1)
            elif is_video(pth):
                out.append(pth)
    except OSError:
        pass
    return out


def pretty_name(name, kind="movie"):
    """'The.Matrix.1999.1080p.BluRay.x264-SPARKS' -> ('The Matrix', 1999). Season packs lose the season bit."""
    if kind == "show":
        sm = SEASON_ONLY.search(name)
        if sm and sm.start() > 0:
            name = name[:sm.start()]
    t, y = clean_title(name)
    return (t or name), y


PART_RE = re.compile(r"(?i)^(.*?)[\s._\-\[(]*(?:cd|disc|disk|part|pt)[\s._-]*([1-9])[\])]?$")


def part_of(stem):
    """'Movie - CD2' -> ('movie', 2): a film split into parts. None when the name isn't a part."""
    m = PART_RE.match(stem)
    if not m or not m.group(1).strip(" ._-"):
        return None
    return m.group(1).strip(" ._-").lower(), int(m.group(2))


def film_parts(video, siblings):
    """The parts of a split film that `video` (part 1) starts, in order; [] when it isn't a split film."""
    p = part_of(video.stem)
    if not p or p[1] != 1:
        return []
    found = {1: video}
    for f in siblings:
        q = part_of(f.stem)
        if q and q[0] == p[0] and q[1] not in found:
            found[q[1]] = f
    if len(found) < 2:
        return []
    return [{"part": n, "video": media_url(f), "videoPath": rel(f)} for n, f in sorted(found.items())]


def scan_movie_folder(d, pretty=False, deep=False):
    found = [f for f in d.iterdir() if is_video(f)]
    if not found and deep:
        found = videos_in(d, 3)
    videos = sorted(prefer_native(found), key=lambda f: -f.stat().st_size)  # biggest file = the movie
    info = title_info(d)
    if not videos and not info.get("tmdb_id"):
        return None
    firsts = sorted((f for f in videos if (part_of(f.stem) or ("", 0))[1] == 1), key=lambda f: f.name.lower())
    parts = film_parts(firsts[0], videos) if firsts else []
    if parts:   # a film in parts (CD1, CD2, ...): play part 1, then the rest in order
        video = firsts[0]
        title, year = pretty_name(d.name) if pretty else split_title_year(d.name)
        poster = find_image(d, ["poster", "cover", "folder"])
        backdrop = find_image(d, ["backdrop", "fanart", "background", video.stem + ".thumb"])
        m = build_movie(d, video, info, title, year, poster, backdrop, find_image(d, ["logo"]))
        m["parts"] = parts
        return m
    video = videos[0] if videos else None  # biggest file = the movie (skips samples/extras)
    title, year = pretty_name(d.name) if pretty else split_title_year(d.name)
    poster = find_image(d, ["poster", "cover", "folder"])
    backdrop = find_image(d, ["backdrop", "fanart", "background"] + ([video.stem + ".thumb"] if video else []))
    logo = find_image(d, ["logo"])
    return build_movie(d, video, info, title, year, poster, backdrop, logo)


def scan_loose_movie(f, pretty=False):
    twins = [f] + [t for t in (f.with_suffix(e) for e in VIDEO_EXT if e != f.suffix.lower()) if t.exists() and is_video(t)]
    if len(twins) > 1 and f not in prefer_native(twins):
        return None  # a same-named original (e.g. the MKV) wins over this copy
    p = part_of(f.stem)
    sibs = [s for s in f.parent.iterdir() if s != f and is_video(s)] if p else []
    if p and p[1] > 1 and any(part_of(s.stem) == (p[0], 1) for s in sibs):
        return None   # a later part of a split film: part 1 carries it
    parts = film_parts(f, sibs) if p else []
    info = title_info(f)
    name = PART_RE.match(f.stem).group(1).strip(" ._-") if parts else f.stem
    title, year = pretty_name(name) if pretty else split_title_year(name)
    poster = find_image(f.parent, [f.stem + ".poster", f.stem])
    backdrop = find_image(f.parent, [f.stem + ".backdrop", f.stem + ".thumb"])
    m = build_movie(f, f, info, title, year, poster, backdrop, None)
    if parts:
        m["parts"] = parts
    return m


def build_movie(node, video, info, title, year, poster, backdrop, logo):
    return {
        "id": rel(node),
        "type": "movie",
        "title": info.get("title") or title,
        "year": info.get("year") or year,
        "description": info.get("description", ""),
        "genres": info.get("genres", []),
        "maturity": info.get("maturity", ""),
        "runtime": info.get("runtime"),
        "cast": info.get("cast", []),
        "featured": bool(info.get("featured")),
        "skipIntro": info.get("skipIntro"),
        "poster": media_url(poster) or info.get("poster_url"),
        "backdrop": media_url(backdrop) or info.get("backdrop_url") or thumb_url(video, 1280),
        "logo": media_url(logo),
        "native": bool(video) and video.suffix.lower() in NATIVE_EXT,
        "video": media_url(video) if video else None,
        "videoPath": rel(video) if video else None,
        "altVideos": twin_copies(video) if video else [],   # same-named lesser copies (original above wins)
        "subtitles": subtitles_for(video) if video else [],
        "added": info.get("added") or mtime(video or node),
        "tmdbId": info.get("tmdb_id"),
        "rating": info.get("rating"),
        "available": video is not None,
    }


EP_JUNK = re.compile(r"(?i)(?:^|[\s._\-\[(])(?:2160p|1080[pi]|720p|576p|480p|4k|uhd|x\.?26[45]|h\.?26[45]|hevc|avc|web-?dl|web-?rip|webrip|blu-?ray|bdrip|brrip|hdtv|remux|10-?bit|hdr10\+?|dovi|aac\d?|e?ac-?3|ddp?\d|dts|truehd|atmos)(?=$|[\s._\-\])])")


def _ep_title(stem, m, am, number):
    if m:
        t = re.sub(r"^(?:[\s._-]*[Ee]\d{1,3})+", "", stem[m.end():])   # "S01E02-E03" -> drop the "-E03"
    elif am:
        t = stem[am.end():]
    else:
        t = stem
    t = re.sub(r"\[[^\]]*\]|\{[^}]*\}", " ", t)
    if " " not in t.strip():
        t = t.replace(".", " ").replace("_", " ")
    t = re.sub(r"(?i)^(?:[\s._-]*(?:proper|repack|rerip|real|internal)(?=$|[\s._-]))+", "", t)   # "S01E05.PROPER.720p"
    j = EP_JUNK.search(t)
    if j:
        t = t[:j.start()]
    t = re.sub(r"\(\s*\)", " ", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" .-_")
    return t or f"Episode {number}"


EP_RE = re.compile(r"[Ss](\d{1,2})[\s._-]*[Ee](\d{1,3})|(\d{1,2})x(\d{1,3})")
MULTI_EP = re.compile(r"^(?:[\s._-]*[Ee](\d{1,3}))+")   # what follows "S01E16" in a double episode: "-E17", "E17E18"


def _episode_end(stem, m, number):
    """Last episode a multi-episode file covers ("S01E16-E17" -> 17), or None for a single episode."""
    if not m or not m.group(1):
        return None
    mm = MULTI_EP.match(stem[m.end():])
    if not mm:
        return None
    end = int(mm.group(1))
    return end if number < end <= number + 5 else None


def scan_show(d, files=None, key=None, name=None, pretty=False):
    """A show folder (or, with files/key/name, a group of loose episode files)."""
    tkey = key or rel(d)
    info = title_info(d, tkey)
    meta = info.get("episodes", {})
    episodes = []
    if info.get("tmdb_id") and not info.get("stills_v"):
        backfill_stills(d, info_path_for(d, tkey))
    vids = files if files is not None else [x for x in d.rglob("*") if is_video(x)]
    epfiles = info.get("epfiles", {}) or {}
    hidden = []
    for f in prefer_native(sorted(vids)):
        ov = epfiles.get(rel(f), {})
        season, number = None, None
        m = EP_RE.search(f.stem)
        if m:
            season = int(m.group(1) or m.group(3))
            number = int(m.group(2) or m.group(4))
        am = None if m else ANIME_EP.search(f.stem)
        if season is None and f.parent != d and re.fullmatch(r"(?i)\s*(specials?|season\s*0+|s0+)\s*", f.parent.name):
            season = 0                                                       # "Specials" folder
        if season is None:
            sm = re.search(r"(?:season|series|\bs)\s*(\d+)", f.parent.name, re.I)
            if f.parent == d and files is None:
                sp = SEASON_ONLY.search(d.name)
                season = int(sp.group(1) or sp.group(2)) if sp else 1
            else:
                season = int(sm.group(1)) if sm else 1
        if number is None and am:
            number = int(am.group(1))                                        # "[Group] Show - 07 (1080p)"
        if number is None:
            nm = re.search(r"(\d+)", f.stem)
            number = int(nm.group(1)) if nm else len(episodes) + 1
        # episode title = text after "S01E01 - " (or the whole name), minus "-E03" and release junk
        ep_title = _ep_title(f.stem, m, am, number)
        ep_end = _episode_end(f.stem, m, number)
        if ov.get("season") is not None:
            season = int(ov["season"])
        if ov.get("episode") is not None:
            ep_end = None if int(ov["episode"]) != number else ep_end
            number = int(ov["episode"])
        key = f"S{season:02d}E{number:02d}"
        em = meta.get(key, {})
        if ov.get("hidden"):
            hidden.append({"videoPath": rel(f), "season": season, "episode": number, "key": key,
                           "title": em.get("title") or ep_title.replace(".", " ")})
            continue
        thumb = find_image(f.parent, [f.stem, f.stem + ".thumb"])
        episodes.append({
            "id": rel(f),
            "key": key,
            "season": season,
            "episode": number,
            "title": em.get("title") or ep_title.replace(".", " "),
            "description": em.get("description", ""),
            "runtime": em.get("runtime"),
            "thumb": ov.get("thumb") or media_url(thumb) or em.get("still") or thumb_url(f),
            "file": f.name,
            "native": f.suffix.lower() in NATIVE_EXT,
            "video": media_url(f),
            "videoPath": rel(f),
            "subtitles": subtitles_for(f),
            "added": mtime(f),
        })
        if ep_end:
            episodes[-1]["episodeEnd"] = ep_end   # a double episode: the file also covers number+1..ep_end
    episodes.sort(key=lambda e: (e["season"], e["episode"], e["id"]))
    if name:
        title, year = name, None
    else:
        sp = SEASON_ONLY.search(d.name)   # a season pack dropped in as the show folder: "Breaking.Bad.S02.1080p.BluRay-GRP"
        title, year = pretty_name(d.name, "show") if pretty or (sp and sp.start() > 0) else split_title_year(d.name)
    return {
        "id": tkey,
        "type": "show",
        "title": info.get("title") or title,
        "year": info.get("year") or year,
        "description": info.get("description", ""),
        "genres": info.get("genres", []),
        "maturity": info.get("maturity", ""),
        "cast": info.get("cast", []),
        "featured": bool(info.get("featured")),
        "skipIntro": info.get("skipIntro"),
        "poster": (None if files is not None else media_url(find_image(d, ["poster", "cover", "folder"]))) or info.get("poster_url"),
        "backdrop": (None if files is not None else media_url(find_image(d, ["backdrop", "fanart", "background"]))) or info.get("backdrop_url"),
        "logo": None if files is not None else media_url(find_image(d, ["logo"])),
        "tmdbId": info.get("tmdb_id"),
        "rating": info.get("rating"),
        "available": bool(episodes),
        "episodes": episodes,
        "hiddenEpisodes": hidden,
        "seasons": sorted({e["season"] for e in episodes}),
        "added": max([e["added"] for e in episodes] or [mtime(d)]),
    }


_scan_cache = {}
_scan_lock = threading.Lock()
VIDEO_INDEX = {}            # videoPath -> id of the (un-merged) title it belongs to


def invalidate_scan():
    _scan_cache.clear()
    _main_scan.update(at=0.0, val=None, gen=_main_scan.get("gen", 0) + 1)


def scan_root(root):
    """Scan one extra library folder. Returns (titles, status)."""
    p = root["path"]
    rid = root["id"]
    if not p.exists() or not p.is_dir():
        return [], {"status": "missing", "count": 0, "error": "Not connected - the folder isn't there (is the drive mounted?)"}
    try:
        entries = sorted((Path(e.path) for e in os.scandir(p) if not e.name.startswith(".")), key=lambda x: x.name.lower())
    except PermissionError:
        return [], {"status": "denied", "count": 0, "error": PRIVACY_HINT}
    except OSError as e:
        return [], {"status": "missing", "count": 0, "error": str(e)}
    titles, loose_eps = [], []

    def add(t):
        if t:
            titles.append(t)

    def movie_entry(e, deep=True):
        try:
            if e.is_dir():
                add(scan_movie_folder(e, pretty=True, deep=deep))
            elif is_video(e):
                add(scan_loose_movie(e, pretty=True))
        except Exception as ex:
            print(f"  ! skipped {e.name}: {ex}")

    def show_dir_entries(d):
        for e in sorted(d.iterdir(), key=lambda x: x.name.lower()):
            if e.name.startswith("."):
                continue
            try:
                if e.is_dir():
                    t = scan_show(e, pretty=True)
                    if t["episodes"] or t.get("tmdbId"):
                        add(t)
                elif is_video(e):
                    loose_eps.append(e)
            except Exception as ex:
                print(f"  ! skipped {e.name}: {ex}")

    def looks_like_show(d, vids):
        try:
            if any(x.is_dir() and re.match(r"^\s*(season|series|s)[\s._-]*\d{1,2}\b", x.name, re.I) for x in d.iterdir()):
                return True
        except OSError:
            pass
        if any(EP_RE.search(v.stem) or any(rx.search(v.stem) for rx in SEASON_EP) for v in vids):
            return True
        return bool(SEASON_ONLY.search(d.name)) and len(vids) > 1

    def classify(e):
        try:
            if e.is_dir():
                if e.name.lower() in ("sample", "samples", "extras", "featurettes"):
                    return
                vids = videos_in(e, 3)
                if not vids:
                    if (e / "info.json").exists() or overlay_path(rel(e)).exists():
                        movie_entry(e)
                    return
                if looks_like_show(e, vids):
                    add(scan_show(e, pretty=True))
                else:
                    movie_entry(e)
            elif is_video(e):
                if parse_media_name(rel(e))["kind"] == "episode":
                    loose_eps.append(e)
                else:
                    movie_entry(e)
        except Exception as ex:
            print(f"  ! skipped {e.name}: {ex}")

    kind = root["kind"]
    if kind == "movies":
        for e in entries:
            movie_entry(e)
    elif kind == "shows":
        show_dir_entries(p)
    else:
        done = set()
        if (p / "movies").is_dir():
            for e in sorted((p / "movies").iterdir(), key=lambda x: x.name.lower()):
                if not e.name.startswith("."):
                    movie_entry(e)
            done.add("movies")
        if (p / "shows").is_dir():
            show_dir_entries(p / "shows")
            done.add("shows")
        for e in entries:
            if e.name not in done:
                classify(e)
    # loose episode files (no show folder) are grouped by show name
    groups = {}
    for f in loose_eps:
        pm = parse_media_name(rel(f))
        name = pm.get("title") or pm.get("hint") or "Unknown show"
        groups.setdefault(nkey(name) or name.lower(), (name, []))[1].append(f)
    for k, (name, files) in groups.items():
        key = f"@{rid}/~show/{urllib.parse.quote(k)}"
        try:
            add(scan_show(p, files=files, key=key, name=name))
        except Exception as ex:
            print(f"  ! skipped {name}: {ex}")
    for t in titles:
        t["root"] = rid
    return titles, {"status": "ok", "count": len(titles), "error": ""}


def scan_root_cached(root):
    k = (root["id"], str(root["path"]), root["kind"])
    hit = _scan_cache.get(k)
    ttl = 12 if root["remote"] else 5
    if hit and time.time() - hit[0] < ttl:
        return hit[1], hit[2]
    titles, st = scan_root(root)
    _scan_cache[k] = (time.time(), titles, st)
    return titles, st


def nkey(t):
    return " ".join(norm_title(t))


def merge_titles(titles):
    """Within ONE folder, pieces of the same show (season packs, loose episodes) become one title.
    Titles in different folders are never merged - each shows separately with its folder name."""
    rank = {r["id"]: (0 if r["main"] else 2 if r["remote"] else 1) for r in roots()}
    rk = lambda t: (rank.get(t.get("root", "main"), 3), not t.get("available"))
    buckets = []                       # list of [key, [titles]]
    by_tmdb = {}
    for t in titles:
        if t.get("tmdbId"):
            k = (t.get("root", "main"), t["type"], int(t["tmdbId"]))
            if k in by_tmdb:
                by_tmdb[k][1].append(t)
            else:
                by_tmdb[k] = [k, [t]]
                buckets.append(by_tmdb[k])
    by_name = {}
    for t in titles:
        if t.get("tmdbId"):
            continue
        nk = (t.get("root", "main"), t["type"], nkey(t.get("title")))
        placed = False
        # same title already linked to TMDB in another folder?
        for b in buckets:
            if b[0] and isinstance(b[0][2], int) and b[0][0] == nk[0] and b[0][1] == t["type"]:
                head = b[1][0]
                if nkey(head.get("title")) == nk[2] and (not t.get("year") or not head.get("year") or abs(int(t["year"]) - int(head["year"])) <= 1):
                    b[1].append(t)
                    placed = True
                    break
        if placed:
            continue
        for b in by_name.get(nk, []):
            head = b[1][0]
            if not t.get("year") or not head.get("year") or t["year"] == head["year"]:
                b[1].append(t)
                placed = True
                break
        if not placed:
            b = [None, [t]]
            by_name.setdefault(nk, []).append(b)
            buckets.append(b)
    out = []
    for _, group in buckets:
        if len(group) == 1:
            out.append(group[0])
            continue
        group = sorted(group, key=rk)
        meta = next((g for g in group if g.get("tmdbId")), group[0])
        if group[0]["type"] == "movie":
            prim = dict(next((g for g in group if g.get("available")), group[0]))
            if not prim.get("tmdbId") and meta is not prim:
                for f_ in ("title", "year", "description", "genres", "maturity", "runtime", "cast", "poster", "backdrop", "tmdbId", "rating"):
                    if meta.get(f_):
                        prim[f_] = meta[f_]
            prim["copies"] = [g["id"] for g in group if g["id"] != prim["id"]]
            prim["roots"] = sorted({g.get("root", "main") for g in group})
            out.append(prim)
        else:
            base = dict(meta if meta.get("tmdbId") else group[0])
            eps = {}
            for g in group:
                for e in g.get("episodes", []):
                    eps.setdefault((e["season"], e["episode"]), e)
            base["episodes"] = sorted(eps.values(), key=lambda e: (e["season"], e["episode"], e["id"]))
            base["seasons"] = sorted({e["season"] for e in base["episodes"]})
            base["available"] = bool(base["episodes"])
            base["added"] = max([g.get("added") or 0 for g in group])
            for f_ in ("poster", "backdrop"):
                base[f_] = base.get(f_) or next((g.get(f_) for g in group if g.get(f_)), None)
            base["merged"] = [g["id"] for g in group if g["id"] != base["id"]]
            base["roots"] = sorted({g.get("root", "main") for g in group})
            out.append(base)
    return out


def folder_list():
    out = []
    for r in roots():
        st = ROOT_STATUS.get(r["id"])
        if st is None:
            st = {"status": "ok" if r["path"].exists() else "missing", "count": 0, "error": ""}
        out.append({"id": r["id"], "name": r["name"], "path": str(r["path"]), "kind": r["kind"], "rename": r["rename"],
                    "main": r["main"], "remote": r["remote"], "status": st["status"], "count": st.get("count", 0),
                    "error": st.get("error", "")})
    return out


_main_scan = {"at": 0.0, "val": None, "secs": 0.0, "gen": 0, "bg": False, "bg_at": 0.0}
SCAN_SLOW = 0.25             # a scan slower than this (big or cloud-mounted library) is never run inside a request again


def _scan_in_background(gen):
    try:
        t0 = time.time()
        with scan_cache_scope():
            val = _scan_library()
        with _scan_lock:
            if _main_scan["gen"] == gen:      # nothing was added/edited/renamed meanwhile
                _main_scan.update(at=time.time(), val=val, secs=time.time() - t0)
        try:
            schedule_marker_precompute(val["titles"])
        except Exception:
            pass
    except Exception as e:
        print("  ! background library scan:", e)
    finally:
        _main_scan.update(bg=False, bg_at=time.time())


def scan_library():
    """The whole library. Re-used for 3 s so bursts of /api/library + art/rating polling don't re-walk the disk
    (any add/edit/rename goes through invalidate_scan()). When walking it is slow (thousands of files, or a cloud
    mount), requests never wait for the walk: they get the last result at once and a background scan brings it up to
    date for the next request (stale-while-revalidate)."""
    with _scan_lock:
        hit = _main_scan["val"]
        age = time.time() - _main_scan["at"]
        if hit is not None and age < 3:
            return copy.deepcopy(hit)
        if hit is not None and _main_scan["secs"] > SCAN_SLOW:
            # re-walk at most every ~10 scan-lengths, so a 20 s cloud scan isn't running back to back
            if not _main_scan["bg"] and time.time() - _main_scan["bg_at"] > min(120.0, max(3.0, 10 * _main_scan["secs"])):
                _main_scan["bg"] = True
                threading.Thread(target=_scan_in_background, args=(_main_scan["gen"],), daemon=True, name="library-scan").start()
            return copy.deepcopy(hit)
        t0 = time.time()
        with scan_cache_scope():
            val = _scan_library()
        _main_scan.update(at=time.time(), val=val, secs=time.time() - t0)
    try:
        schedule_marker_precompute(val["titles"])
    except Exception:
        pass
    try:
        titlerequests.on_scan(val["titles"])   # requested titles that have arrived become "available"
    except Exception:
        pass
    return copy.deepcopy(val)


def _scan_library():
    MOVIES.mkdir(parents=True, exist_ok=True)
    SHOWS.mkdir(parents=True, exist_ok=True)
    titles = []
    for entry in sorted(MOVIES.iterdir()):
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_dir():
                m = scan_movie_folder(entry)
                if m:
                    titles.append(m)
            elif is_video(entry):
                m = scan_loose_movie(entry)
                if m:
                    titles.append(m)
        except Exception as e:  # never let one bad file break the library
            print(f"  ! skipped {entry.name}: {e}")
    for entry in sorted(SHOWS.iterdir()):
        if entry.is_dir() and not entry.name.startswith("."):
            try:
                titles.append(scan_show(entry))
            except Exception as e:
                print(f"  ! skipped {entry.name}: {e}")
    for t in titles:
        t["root"] = "main"
    ROOT_STATUS["main"] = {"status": "ok", "count": len(titles), "error": ""}
    for r in roots():
        if r["main"]:
            continue
        ts, st = scan_root_cached(r)
        ROOT_STATUS[r["id"]] = st
        titles += ts
    idx = {}
    for t in titles:
        if t["type"] == "movie" and t.get("videoPath"):
            idx[t["videoPath"]] = t["id"]
        for pt in t.get("parts", []) or []:
            idx[pt["videoPath"]] = t["id"]
        for e in t.get("episodes", []) or []:
            idx[e["videoPath"]] = t["id"]
    VIDEO_INDEX.clear()
    VIDEO_INDEX.update(idx)
    names = {r["id"]: r["name"] for r in roots()}
    titles = merge_titles(titles)
    for t in titles:
        t["rootName"] = names.get(t.get("root", "main"), "")
    return {"titles": titles, "tmdb": bool(load_config().get("tmdb_api_key")), "folders": folder_list()}


OVERLAY_DIR = DATA / "overlay"


def overlay_path(key):
    return OVERLAY_DIR / (hashlib.sha1(key.encode("utf-8")).hexdigest()[:24] + ".json")


def is_virtual(key):
    return "/~show/" in str(key or "")


def info_path_for(node, key=None):
    """Where a title's metadata lives: folder/info.json, File.json next to a loose file, or - for folders
    Nimbus mustn't write to (tidy off) and grouped loose episodes - a file in Nimbus's own data folder."""
    key = key or rel(node)
    if is_virtual(key) or read_only_root(root_of_rel(key)):
        OVERLAY_DIR.mkdir(parents=True, exist_ok=True)
        return overlay_path(key)
    if node.is_dir():
        return node / "info.json"
    return node.with_name(node.stem + ".json")


def title_info(node, key=None):
    """info.json (if any) with Nimbus's overlay for that title layered on top."""
    key = key or rel(node)
    info = {}
    if not is_virtual(key):
        real = node / "info.json" if node.is_dir() else node.with_name(node.stem + ".json")
        info = read_json(real) if real.exists() else {}
    ov = overlay_path(key)
    if ov.exists():
        info = {**info, **read_json(ov)}
    return info


def ensure_folder(node):
    """Loose movie file -> move it into its own folder so posters etc. have a home."""
    if node.is_dir():
        return node
    folder = node.with_name(node.stem)
    folder.mkdir(exist_ok=True)
    for sib in list(node.parent.iterdir()):
        if sib.is_file() and sib.name.startswith(node.stem + ".") and sib != node:
            new = sib.name[len(node.stem):]
            target = {".json": "info.json"}.get(new, None)
            if target:
                shutil.move(str(sib), str(folder / target))
            elif new.startswith(".poster"):
                shutil.move(str(sib), str(folder / ("poster" + sib.suffix)))
            elif new.startswith(".backdrop"):
                shutil.move(str(sib), str(folder / ("backdrop" + sib.suffix)))
            else:
                shutil.move(str(sib), str(folder / sib.name))
    shutil.move(str(node), str(folder / node.name))
    return folder


def srt_to_vtt(text):
    text = text.replace("\r\n", "\n").lstrip("﻿")
    text = re.sub(r"(\d{2}:\d{2}:\d{2}),(\d{3})", r"\1.\2", text)
    return "WEBVTT\n\n" + text


# ---------------------------------------------------------------- TMDB
class NoKey(Exception):
    pass


class Offline(ValueError):
    """No internet (or TMDB unreachable). Callers fall back to local-only behaviour."""
    pass


# ---- offline detection: one quick probe, remembered for a minute, so pages never hang on a dead connection
import socket
_NET = {"ok": True, "checked": 0.0, "lock": threading.Lock(), "thread": None}
NET_TTL = 60   # seconds between background re-checks


def _probe_host():
    try:
        return urllib.parse.urlparse(TMDB_BASE).hostname or "api.themoviedb.org", urllib.parse.urlparse(TMDB_BASE).port or (443 if TMDB_BASE.startswith("https") else 80)
    except Exception:
        return "api.themoviedb.org", 443


def net_probe():
    host, port = _probe_host()
    if os.environ.get("NIMBUS_OFFLINE"):   # handy for testing
        return False
    flag = os.environ.get("NIMBUS_OFFLINE_FLAG")   # testing: offline while this file exists
    if flag and os.path.exists(flag):
        return False
    try:
        socket.create_connection((host, port), timeout=2).close()
        return True
    except OSError:
        return False


def _net_loop():
    while True:
        try:
            ok = net_probe()
        except Exception:
            ok = False
        _NET.update(ok=ok, checked=time.time())
        while time.time() - _NET["checked"] < (NET_TTL if _NET["ok"] else 15):   # mark_offline() shortens the wait
            time.sleep(1)


def start_net_monitor():
    """Probe TMDB once a minute in the background, so no request ever waits on a dead connection."""
    if _NET["thread"] is None:
        _NET["thread"] = threading.Thread(target=_net_loop, daemon=True)
        _NET["thread"].start()


def net_online(force=False):
    """Never blocks a request (except force=True): returns the last background probe result."""
    if force:
        with _NET["lock"]:
            _NET.update(ok=net_probe(), checked=time.time())
    elif _NET["thread"] is None:
        start_net_monitor()
    return _NET["ok"]


_recheck_lock = threading.Lock()


def mark_offline():
    """A TMDB call just failed (timeout / reset). Don't flip the whole app to offline on one hiccup: re-probe right away
    (a 2 s TCP connect) and only go offline if TMDB really can't be reached. The background loop flips it back later."""
    if not _recheck_lock.acquire(blocking=False):
        return                                   # a re-check is already running

    def recheck():
        try:
            ok = net_probe()
            _NET.update(ok=ok, checked=time.time())
        finally:
            _recheck_lock.release()
    try:
        threading.Thread(target=recheck, daemon=True).start()
    except Exception:
        _recheck_lock.release()
        _NET.update(ok=False, checked=time.time())


def clean_key(key):
    """Accept the key however it was pasted: quotes, 'Bearer ' prefix, spaces or line breaks."""
    key = re.sub(r"\s+", "", str(key or "")).strip("\"'")
    return re.sub(r"^(?i:bearer)", "", key)


_ssl_ctx = None


def ssl_context():
    """Python from python.org on macOS ships without root certificates, which makes every
    HTTPS call fail. Add certifi's and the Mac's own system roots so it just works."""
    global _ssl_ctx
    if _ssl_ctx:
        return _ssl_ctx
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except Exception:
        pass
    if sys.platform == "darwin":
        for kc in ("/System/Library/Keychains/SystemRootCertificates.keychain", "/Library/Keychains/System.keychain"):
            try:
                pem = subprocess.run(["security", "find-certificate", "-a", "-p", kc],
                                     capture_output=True, text=True, timeout=15).stdout
                if "BEGIN CERTIFICATE" in pem:
                    ctx.load_verify_locations(cadata=pem)
            except Exception:
                pass
    _ssl_ctx = ctx
    return ctx


# ---- keep-alive HTTP(S) for TMDB: a small shared pool of persistent connections per host, so calls skip the DNS + TCP +
# TLS handshake (about half of each call's time). The pool is shared by every thread: request threads come and go with
# the browser's connections, so per-thread connections were thrown away (and re-handshaken) all the time.
# Errors behave exactly like urllib's (HTTPError / URLError / timeouts).
import collections
import http.client
_ka_lock = threading.Lock()
_ka_idle = {}                # (scheme, netloc) -> [(connection, last_used)]
_KA_MAX_IDLE = 8
_KA_IDLE_SECS = 50           # TMDB's edge closes idle connections after about a minute
TMDB_TIMING = {"calls": 0, "ms": 0.0, "log": collections.deque(maxlen=200)}   # /api/perf (debugging slow pages)


def _ka_take(key):
    now = time.time()
    with _ka_lock:
        lst = _ka_idle.get(key) or []
        while lst:
            c, at = lst.pop()
            if now - at < _KA_IDLE_SECS:
                return c, True
            try:
                c.close()
            except Exception:
                pass
    return None, False


def _ka_give(key, c):
    with _ka_lock:
        lst = _ka_idle.setdefault(key, [])
        if len(lst) < _KA_MAX_IDLE:
            lst.append((c, time.time()))
            return
    try:
        c.close()
    except Exception:
        pass


def _keepalive_get(url, headers, timeout=5):
    u = urllib.parse.urlsplit(url)
    key = (u.scheme, u.netloc)
    target = (u.path or "/") + ("?" + u.query if u.query else "")
    hdrs = dict(headers, **{"User-Agent": BRAND, "Connection": "keep-alive"})
    t0 = time.time()
    for attempt in (0, 1, 2):
        c, reused = _ka_take(key) if attempt < 2 else (None, False)
        if c is None:
            c = (http.client.HTTPSConnection(u.netloc, timeout=timeout, context=ssl_context()) if u.scheme == "https"
                 else http.client.HTTPConnection(u.netloc, timeout=timeout))
        try:
            c.request("GET", target, headers=hdrs)
            r = c.getresponse()
            body = r.read()
        except ssl.SSLCertVerificationError as e:
            c.close()
            raise urllib.error.URLError(e)
        except (http.client.HTTPException, ConnectionError, BrokenPipeError) as e:
            c.close()
            if reused or attempt == 0:
                continue          # server closed an idle connection: reconnect
            raise urllib.error.URLError(e)
        except (socket.timeout, TimeoutError):
            c.close()
            raise
        except OSError:
            c.close()
            if reused:
                continue          # a pooled connection that had gone bad: one fresh try
            raise
        if r.getheader("Connection", "").lower() == "close":
            c.close()
        else:
            _ka_give(key, c)
        ms = (time.time() - t0) * 1000
        TMDB_TIMING["calls"] += 1
        TMDB_TIMING["ms"] += ms
        TMDB_TIMING["log"].append((round(time.time(), 2), round(ms), u.path, "reused" if reused else "new"))
        if r.status >= 400:
            raise urllib.error.HTTPError(url, r.status, r.reason, r.headers, io.BytesIO(body))
        return body
    raise urllib.error.URLError("connection failed")



# ---- local image cache (/img?u=...): TMDB / fanart.tv pictures are kept on disk so a picture seen once shows
# instantly afterwards, even on bad Wi-Fi (WKWebView's own cache doesn't survive app restarts reliably).
# Only image hosts Nimbus itself uses are allowed (not an open proxy). LRU by file access time, size-capped.
IMGCACHE_DIR = DATA / "imgcache"
_img_lock = threading.Lock()
_img_inflight = {}
_img_total = [None]          # bytes on disk (lazily counted)
_IMG_EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/svg+xml": ".svg", "image/gif": ".gif"}


def img_cache_enabled():
    return load_config().get("img_cache", True) is not False


def img_cache_cap():
    try:
        return max(50, int(load_config().get("img_cache_mb", 1500))) * 1024 * 1024
    except (TypeError, ValueError):
        return 1500 * 1024 * 1024


def img_host_allowed(url):
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if u.scheme not in ("http", "https") or not u.netloc:
        return False
    allowed = {"image.tmdb.org", "assets.fanart.tv", "fanart.tv", urllib.parse.urlsplit(TMDB_IMG).netloc}
    return u.netloc.lower() in allowed


def _img_paths(url):
    h = hashlib.sha1(url.encode("utf-8")).hexdigest()
    return h, IMGCACHE_DIR / h[:2] / h


def _img_sweep():
    """Delete least-recently-used pictures until the cache is under ~90% of its cap."""
    cap = img_cache_cap()
    files = []
    total = 0
    for f in IMGCACHE_DIR.glob("*/*"):
        try:
            st = f.stat()
        except OSError:
            continue
        files.append((st.st_atime, st.st_size, f))
        total += st.st_size
    if total > cap:
        files.sort()
        for _, size, f in files:
            if total <= cap * 0.9:
                break
            try:
                f.unlink()
                total -= size
            except OSError:
                pass
    _img_total[0] = total


def img_cache_get(url):
    """(bytes, content-type, etag) for an allowed image URL, from disk or fetched once (concurrent requests share one fetch)."""
    h, base = _img_paths(url)
    for f in (base.with_suffix(x) for x in dict.fromkeys(_IMG_EXT.values())):
        if not f.is_file():
            continue
        try:
            data = f.read_bytes()
            try:
                os.utime(f, None)          # mark as recently used (LRU)
            except OSError:
                pass
            ctype = next((k for k, v in _IMG_EXT.items() if v == f.suffix), "image/jpeg")
            return data, ctype, h
        except OSError:
            break
    with _img_lock:
        ev = _img_inflight.get(h)
        owner = ev is None
        if owner:
            ev = _img_inflight[h] = {"event": threading.Event(), "result": None}
    if not owner:
        ev["event"].wait(30)
        if ev["result"] is None:
            raise urllib.error.URLError("image fetch failed")
        return ev["result"]
    try:
        u = urllib.parse.urlsplit(url)
        body = None
        last = None
        for attempt in (0, 1):
            try:
                c_hdrs = {"Accept": "image/avif,image/webp,image/*,*/*"}
                body = _keepalive_get(url, c_hdrs, timeout=15)
                break
            except urllib.error.HTTPError:
                raise
            except Exception as e:      # flaky Wi-Fi: one retry
                last = e
        if body is None:
            raise last or urllib.error.URLError("image fetch failed")
        head = body[:16]
        if head.startswith(b"\x89PNG"):
            ctype = "image/png"
        elif head[:4] == b"RIFF" and body[8:12] == b"WEBP":
            ctype = "image/webp"
        elif head.startswith(b"GIF8"):
            ctype = "image/gif"
        elif b"<svg" in body[:200]:
            ctype = "image/svg+xml"
        else:
            ctype = "image/jpeg"
        result = (body, ctype, h)
        try:
            base.parent.mkdir(parents=True, exist_ok=True)
            tmp = base.with_suffix(".part%d" % threading.get_ident())
            tmp.write_bytes(body)
            os.replace(tmp, base.with_suffix(_IMG_EXT.get(ctype, ".jpg")))
            with _img_lock:
                if _img_total[0] is not None:
                    _img_total[0] += len(body)
                need_count = _img_total[0] is None
            if need_count or (_img_total[0] or 0) > img_cache_cap():
                threading.Thread(target=_img_sweep, daemon=True).start()
        except OSError:
            pass
        ev["result"] = result
        return result
    finally:
        ev["event"].set()
        with _img_lock:
            _img_inflight.pop(h, None)


def tmdb_get(path, params=None):
    key = clean_key(load_config().get("tmdb_api_key", ""))
    if not key:
        raise NoKey("No TMDB key")
    if not net_online():
        raise Offline("You're offline")
    params = dict(params or {})
    params.setdefault("language", TMDB_LANG)
    headers = {"Accept": "application/json"}
    if len(key) > 40:  # v4 "read access token"
        headers["Authorization"] = "Bearer " + key
    else:
        params["api_key"] = key
    url = TMDB_BASE + path + "?" + urllib.parse.urlencode(params)
    try:
        return json.loads(_keepalive_get(url, headers).decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise ValueError("TMDB says that key isn't valid. Copy the API Key or the API Read Access Token again from themoviedb.org → Settings → API.")
        if e.code == 404:
            raise
        raise ValueError(f"TMDB returned an error ({e.code}). Try again in a minute.")
    except urllib.error.URLError as e:
        reason = str(getattr(e, "reason", e))
        if "CERTIFICATE" in reason.upper():
            raise ValueError("Python can't check TMDB's security certificate. Fix: open Finder → Applications → Python 3.x → "
                             "double-click 'Install Certificates.command', then restart " + BRAND + ".")
        mark_offline()
        raise Offline("You're offline")
    except (TimeoutError, socket.timeout, ConnectionError, OSError) as e:
        mark_offline()
        raise Offline("You're offline")


CACHE_DIR = DATA / "tmdb_cache"


_tc_mem = {}                 # path-hash -> (fetched_at, data): in-memory copy of the disk cache (bounded)
_tc_lock = threading.Lock()
_tc_refreshing = set()
_TC_MAX = 4000
_tc_pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)


def _tc_remember(h, at, data):
    with _tc_lock:
        if len(_tc_mem) >= _TC_MAX:
            for k in list(_tc_mem)[:_TC_MAX // 4]:   # drop the oldest quarter (dicts keep insertion order)
                _tc_mem.pop(k, None)
        _tc_mem.pop(h, None)
        _tc_mem[h] = (at, data)


def _tc_fetch_store(path, params, h, f):
    data = tmdb_get(path, params)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp%d" % threading.get_ident())
    tmp.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), "utf-8")
    tmp.replace(f)
    _tc_remember(h, time.time(), data)
    return data


def tmdb_cached(path, params=None, ttl=12 * 3600):
    """TMDB responses are cached on disk (and in memory) so browsing is fast and works offline-ish.
    Stale-while-revalidate: an expired entry (up to 30 days old) is served at once and refreshed in the background,
    so nothing waits on TMDB after the first visit."""
    raw = path + json.dumps(params or {}, sort_keys=True) + TMDB_LANG
    h = hashlib.sha1(raw.encode()).hexdigest()
    f = CACHE_DIR / (h + ".json")
    hit = _tc_mem.get(h)
    if hit is None and f.exists():
        data = read_json(f)
        if data:
            hit = (f.stat().st_mtime, data)
            _tc_remember(h, hit[0], data)
    if hit is not None:
        age = time.time() - hit[0]
        if age < ttl:
            return hit[1]
        if age < 30 * 86400 and net_online():
            with _tc_lock:
                go = h not in _tc_refreshing
                _tc_refreshing.add(h)
            if go:
                def refresh():
                    try:
                        _tc_fetch_store(path, params, h, f)
                    except Exception:
                        pass
                    finally:
                        _tc_refreshing.discard(h)
                _tc_pool.submit(refresh)
            return hit[1]
    try:
        return _tc_fetch_store(path, params, h, f)
    except Offline:
        if hit is not None:  # offline: serve stale cache
            return hit[1]
        raise
    except (NoKey, ValueError):
        raise
    except Exception:
        if hit is not None:
            return hit[1]
        raise


def tmdb_cache_has(path, params=None):
    raw = path + json.dumps(params or {}, sort_keys=True) + TMDB_LANG
    h = hashlib.sha1(raw.encode()).hexdigest()
    return h in _tc_mem or (CACHE_DIR / (h + ".json")).exists()


def tmdb_prefetch(path, params=None, ttl=12 * 3600):
    """Fetch into the cache in the background (no-op when it's already there; never raises)."""
    if not net_online() or tmdb_cache_has(path, params):
        return
    raw = path + json.dumps(params or {}, sort_keys=True) + TMDB_LANG
    h = hashlib.sha1(raw.encode()).hexdigest()
    with _tc_lock:
        if h in _tc_refreshing:
            return
        _tc_refreshing.add(h)

    def run():
        try:
            _tc_fetch_store(path, params, h, CACHE_DIR / (h + ".json"))
        except Exception:
            pass
        finally:
            _tc_refreshing.discard(h)
    _tc_pool.submit(run)


TMDB_CACHE_MAX_MB = 300      # config "tmdb_cache_mb"; oldest-read entries go first


def tmdb_cache_prune(max_bytes=None, max_age=120 * 86400):
    """Keep the on-disk TMDB cache bounded: drop entries not refreshed for 4 months, then the oldest until it fits."""
    if max_bytes is None:
        try:
            max_bytes = max(20, int(load_config().get("tmdb_cache_mb", TMDB_CACHE_MAX_MB))) * 1024 * 1024
        except (TypeError, ValueError):
            max_bytes = TMDB_CACHE_MAX_MB * 1024 * 1024
    try:
        ents = []
        with os.scandir(CACHE_DIR) as it:
            for e in it:
                try:
                    st = e.stat()
                except OSError:
                    continue
                if ".tmp" in e.name:
                    if time.time() - st.st_mtime > 3600:
                        os.unlink(e.path)
                    continue
                if e.name.endswith(".json"):
                    ents.append((st.st_mtime, st.st_size, e.path, e.name[:-5]))
    except OSError:
        return {"files": 0, "bytes": 0, "removed": 0}
    ents.sort()
    total = sum(x[1] for x in ents)
    now, removed = time.time(), 0
    for mt, size, path_, h in ents:
        if total <= max_bytes and now - mt < max_age:
            break
        try:
            os.unlink(path_)
        except OSError:
            continue
        with _tc_lock:
            _tc_mem.pop(h, None)
        total -= size
        removed += 1
    return {"files": len(ents) - removed, "bytes": total, "removed": removed}


def img(path, size):
    return TMDB_IMG + size + path if path else None


_genres = {}


def genre_map():
    if not _genres:
        def one(kind):
            try:
                return tmdb_cached(f"/genre/{kind}/list", ttl=14 * 86400).get("genres", [])
            except (Offline, NoKey):   # no TMDB key yet: the library still filters on what it knows itself
                return []
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            for gs in ex.map(one, ("movie", "tv")):
                for g in gs:
                    _genres[g["id"]] = g["name"]
    return _genres


def norm(item, kind=None):
    kind = kind or item.get("media_type")
    if kind not in ("movie", "tv") or not (item.get("backdrop_path") or item.get("poster_path")):
        return None
    gm = genre_map()
    date = item.get("release_date") or item.get("first_air_date") or ""
    genres = [gm[g] for g in item.get("genre_ids", []) if g in gm] or [g["name"] for g in item.get("genres", [])]
    t = "movie" if kind == "movie" else "show"
    return {
        "id": f"tmdb:{t}:{item['id']}", "tmdbId": item["id"], "type": t,
        "title": item.get("title") or item.get("name") or "",
        "year": int(date[:4]) if date[:4].isdigit() else None,
        "description": item.get("overview", ""),
        "genres": genres,
        "poster": img(item.get("poster_path"), "w342"),
        "backdrop": img(item.get("backdrop_path"), "w780"),
        "rating": round(item.get("vote_average") or 0, 1),
        "votes": item.get("vote_count") or 0,
        "catalog": True, "available": False, "hd": True,
        **dict(zip(("releaseDate", "released"), release_info(item, kind))),
        **_card_from_cache(kind, item["id"]),
        **_with_tags_flag(meta_fields(kind, item["id"])),
    }


def _with_tags_flag(f):
    """tagsPending: the final tag line isn't known yet (show a placeholder, never genres-then-moods)."""
    if "tags" not in f:
        f = dict(f, tagsPending=True)
    return f


def _art_cache_only(k, tid):
    a = _art_mem.get(f"{k}:{int(tid)}")
    if a is None:
        a = cached_art(k, tid, need_fanart=False)
    return a


def _card_from_cache(k, tid):
    """Cache-only: the recommended card picture (key art first) + the text-free backdrop, when already known.
    artCached False = not looked up yet; it is warmed in the background (see artPending / warm_art)."""
    try:
        a = _art_cache_only(k, tid)
        if a is None:
            return {"artCached": False}
        out = {"artCached": True}
        if a.get("backdrop"):
            out["backdropClean"] = a.get("clean") or a["backdrop"]
        cf = card_fields(a, key=art_choice_key(k, tid))
        out.update({x: cf[x] for x in ("cardImage", "cardImageHd", "cardImageKind", "cardLogo", "cardNeedsTitle", "cardTier", "cardPinned")})
        if a.get("logo"):
            out["logo"] = a["logo"]
        return out
    except Exception:
        return {}


def _clean_from_cache(k, tid):   # older name
    return _card_from_cache(k, tid)


def norm_list(results, kind=None, limit=20, released=True):
    """released=True: only titles already out (every normal row); False: only upcoming (Coming Soon); None: all."""
    out, seen = [], set()
    for it in results or []:
        n = norm(it, kind)
        if n and released is not None and n.get("released") != released:
            continue
        if n and n["id"] not in seen:
            seen.add(n["id"])
            out.append(n)
    out = out[:limit]
    warm_meta([(x["type"], x["tmdbId"]) for x in out if "tags" not in x])   # ratings + tags for the next request
    warm_art([(x["type"], x["tmdbId"]) for x in out if x.get("artCached") is False])  # card art for the next request
    return out


# ---- catalogue art warming: list rows return the cached card picture and queue the rest (same limits as the
# library warmer: 6 at a time, ~10/s, skipped offline / without a key). artPending = how many are still waiting.
_awarm = {"queue": [], "queued": set(), "tried": {}, "running": False, "inflight": 0, "lock": threading.Lock()}


def art_pending():
    return len(_awarm["queue"]) + _awarm["inflight"]


def warm_art(keys, front=False):
    if not keys or not net_online() or not clean_key(load_config().get("tmdb_api_key", "")):
        return
    now = time.time()
    with _awarm["lock"]:
        for kind, tid in keys:
            try:
                key = ("show" if kind in ("show", "tv") else "movie", int(tid))
            except (TypeError, ValueError):
                continue
            if key in _awarm["queued"] or now - _awarm["tried"].get(key, 0) < 600:
                continue
            _awarm["queued"].add(key)
            if front:
                _awarm["queue"].insert(0, key)
            else:
                _awarm["queue"].append(key)
        if _awarm["running"] or not _awarm["queue"]:
            return
        _awarm["running"] = True

    def one(key):
        try:
            title_art(*key)
        except Exception:
            pass
        finally:
            with _awarm["lock"]:
                _awarm["inflight"] -= 1
                _awarm["queued"].discard(key)

    def run():
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                while True:
                    with _awarm["lock"]:
                        if not _awarm["queue"] or not net_online():
                            _awarm["queued"] -= set(_awarm["queue"])
                            _awarm["queue"].clear()
                            break
                        key = _awarm["queue"].pop(0)
                        _awarm["inflight"] += 1
                        _awarm["tried"][key] = time.time()
                    ex.submit(one, key)
                    time.sleep(0.1)
        finally:
            with _awarm["lock"]:
                _awarm["running"] = False
    threading.Thread(target=run, daemon=True, name="catalog-art-warm").start()


# ---- age ratings + hover-card meta (UK-style certificate, runtime / seasons / episodes) ----------------------
# One small TMDB call per title (/movie/{id}?append=release_dates, /tv/{id}?append=content_ratings), cached 14 days
# on disk; the derived fields live in data/meta.json. List rows return what's cached and warm the rest in the
# background (6 at a time, ~10/s, skipped offline) - see ratingPending and /api/ratings.
GB_CERTS = {"U": "U", "UC": "U", "PG": "PG", "12A": "12A", "12": "12", "15": "15", "18": "18", "R18": "18"}
US_MOVIE = {"G": "U", "PG": "PG", "PG-13": "12A", "R": "15", "NC-17": "18"}
US_TV = {"TV-Y": "U", "TV-G": "U", "TV-Y7": "PG", "TV-Y7-FV": "PG", "TV-PG": "PG", "TV-14": "12", "TV-MA": "18",
         "G": "U", "PG": "PG", "PG-13": "12", "R": "15", "NC-17": "18"}
IE_CERTS = {"G": "U", "PG": "PG", "12A": "12A", "12": "12", "15A": "15", "15": "15", "16": "15", "18": "18"}
EU_ORDER = ["IE", "NL", "DE", "FR", "ES", "IT", "SE", "DK", "NO", "FI", "AT", "CH", "BE", "PT", "PL", "IS", "CZ", "HU", "GR", "LU"]


def _age_to_cert(age, is_show):
    """Minimum age -> nearest UK band: 0-4 U, 5-9 PG, 10-14 12 (12A for films), 15-16 15, 17+ 18."""
    if age <= 4:
        return "U"
    if age <= 9:
        return "PG"
    if age <= 14:
        return "12" if is_show else "12A"
    if age <= 16:
        return "15"
    return "18"


def cert_norm(value, country, is_show=False):
    """One certificate from any country -> the nearest UK one (U, PG, 12A, 12, 15, 18), or None."""
    v = str(value or "").strip().upper().replace(" ", "")
    if not v or v in ("NR", "NOTRATED", "UNRATED", "N/A", "-", "TBC", "E", "EXEMPT"):
        return None
    if country == "GB":
        c = GB_CERTS.get(v)
        return ("12" if is_show and c == "12A" else c) if c else None
    if country == "US":
        return (US_TV if is_show else US_MOVIE).get(v) or US_TV.get(v)
    if country == "IE" and v in IE_CERTS:
        c = IE_CERTS[v]
        return "12" if is_show and c == "12A" else c
    if v in ("U", "AL", "TP", "A", "G", "T", "BTL", "ALLE", "L"):        # "all ages" in FR / NL / ES / SE / DK / BR...
        return "U"
    m = re.search(r"(\d{1,2})", v)
    return _age_to_cert(int(m.group(1)), is_show) if m else None


def _ratings_by_country(d, is_show):
    """{country: (cert string, [descriptors])} from a details payload."""
    out = {}
    if is_show:
        for r in (d.get("content_ratings") or {}).get("results", []):
            if r.get("rating"):
                out[r["iso_3166_1"]] = (r["rating"], list(r.get("descriptors") or []))
    else:
        for r in (d.get("release_dates") or {}).get("results", []):
            rds = r.get("release_dates") or []
            # theatrical (3) / digital (4) / physical (5) first, then any
            rds = sorted(rds, key=lambda x: (x.get("type") not in (3, 4, 5, 2), not x.get("certification")))
            certs = [x["certification"] for x in rds if x.get("certification")]
            desc = list(dict.fromkeys(x for rd in rds for x in rd.get("descriptors") or []))
            if certs or desc:
                out[r["iso_3166_1"]] = (certs[0] if certs else "", desc)
    return out


def age_rating_of(d, is_show):
    """{"cert": "15", "system": "GB", "source": "GB"|"NL"|"DE"|...|"US", "original": "16"} or None.
    GB first, then European countries (EU_ORDER, ages mapped to the nearest UK band), US only as a last resort,
    then anything else."""
    by = _ratings_by_country(d, is_show)
    for c in ["GB"] + EU_ORDER + ["US"] + sorted(by):
        if c in by:
            cert = cert_norm(by[c][0], c, is_show)
            if cert:
                return {"cert": cert, "system": "GB", "source": c, "original": by[c][0]}
    return None


def meta_from_details(d, is_show):
    m = {"ageRating": age_rating_of(d, is_show), "t": int(time.time())}
    if isinstance(d.get("keywords"), dict):   # hover-card tags: same words the details window shows (see title_tags)
        m["moods"] = title_tags(d)
    by = _ratings_by_country(d, is_show)
    for c in ["GB"] + EU_ORDER + ["US"] + sorted(by):          # descriptors: GB, then Europe, then US
        if c and by.get(c, ("", []))[1]:
            m["descriptors"], m["descriptorsSource"] = [str(x) for x in by[c][1]][:6], c
            break
    else:
        m["descriptors"], m["descriptorsSource"] = [], None
    if is_show:
        m["seasonsCount"] = d.get("number_of_seasons") or len([x for x in d.get("seasons", []) if x.get("season_number", 0) > 0]) or None
        m["episodesCount"] = d.get("number_of_episodes")
    else:
        m["runtime"] = d.get("runtime") or None
        gb = gb_release_date(d)
        if gb:
            m["releaseGB"] = gb
    return m


def gb_release_date(d):
    """Earliest UK cinema/digital/physical/TV release (YYYY-MM-DD) from a movie's release_dates, or None."""
    try:
        for r in (d.get("release_dates") or {}).get("results", []):
            if r.get("iso_3166_1") == "GB":
                ds = sorted(x["release_date"][:10] for x in r.get("release_dates", [])
                            if x.get("release_date") and x.get("type") in (2, 3, 4, 5, 6))
                return ds[0] if ds else None
    except Exception:
        pass
    return None


def today_str():
    return time.strftime("%Y-%m-%d")


def release_info(item, kind):
    """(releaseDate, released) for a raw TMDB item. Films prefer the cached UK release; unknown date = not out."""
    date = (item.get("release_date") if kind == "movie" else item.get("first_air_date")) or ""
    if kind == "movie" and item.get("id"):
        m = meta_cached("movie", item["id"]) or {}
        if m.get("releaseGB"):
            date = m["releaseGB"]
        elif isinstance(item.get("release_dates"), dict):
            date = gb_release_date(item) or date
    date = date[:10]
    return (date or None), bool(date) and date <= today_str()


META_FILE = DATA / "meta.json"
_meta = {"map": None, "lock": threading.Lock(), "dirty": 0, "last_save": 0.0}


def _meta_map():
    if _meta["map"] is None:
        with _meta["lock"]:
            if _meta["map"] is None:
                _meta["map"] = (read_json(META_FILE) or {}) if META_FILE.exists() else {}
    return _meta["map"]


def _mkey(kind, tid):
    return f"{'tv' if kind in ('tv', 'show') else 'movie'}:{int(tid)}"


def meta_store(kind, tid, m):
    mm = _meta_map()
    with _meta["lock"]:
        mm[_mkey(kind, tid)] = m
        _meta["dirty"] += 1
        if _meta["dirty"] >= 20 or time.time() - _meta["last_save"] > 3:
            _meta["dirty"], _meta["last_save"] = 0, time.time()
            try:
                DATA.mkdir(parents=True, exist_ok=True)
                write_json(META_FILE, dict(mm))
            except Exception:
                pass


def meta_flush():
    if _meta["dirty"] and _meta["map"] is not None:
        with _meta["lock"]:
            _meta["dirty"], _meta["last_save"] = 0, time.time()
            try:
                write_json(META_FILE, dict(_meta["map"]))
            except Exception:
                pass


def meta_cached(kind, tid):
    try:
        m = _meta_map().get(_mkey(kind, tid))
    except (TypeError, ValueError):
        return None
    if m and time.time() - m.get("t", 0) < 30 * 86400:
        return m
    return m if m and not net_online() else None     # offline: stale is fine


def meta_complete(kind, tid):
    """Cached AND carries the hover-card tags (entries from older versions have no moods: refetch those)."""
    m = meta_cached(kind, tid)
    return bool(m) and m.get("moods") is not None


def meta_fields(kind, tid):
    """Public hover-card fields from the cache only: ageRating, descriptors, runtime | seasonsCount + episodesCount.
    Missing entirely (no ageRating key) when not cached yet."""
    m = meta_cached(kind, tid)
    if not m:
        return {}
    out = {"ageRating": m.get("ageRating"), "descriptors": m.get("descriptors") or []}
    if m.get("moods") is not None:
        out["tags"] = m["moods"]
    for f in ("runtime", "seasonsCount", "episodesCount"):
        if m.get(f) is not None:
            out[f] = m[f]
    return out


def fetch_meta(kind, tid):
    is_show = kind in ("tv", "show")
    k = "tv" if is_show else "movie"
    d = tmdb_cached(f"/{k}/{int(tid)}", {"append_to_response": "content_ratings,keywords" if is_show else "release_dates,keywords"}, ttl=14 * 86400)
    m = meta_from_details(d, is_show)
    meta_store(k, tid, m)
    return m


_mwarm = {"queue": [], "queued": set(), "tried": {}, "running": False, "inflight": 0, "lock": threading.Lock()}


def meta_pending():
    return len(_mwarm["queue"]) + _mwarm["inflight"]


def warm_meta(keys, front=False):
    """Queue (kind, tmdbId) pairs whose meta isn't cached; one background dispatcher fetches 6 at a time (~16/s)."""
    if not keys or not net_online() or not clean_key(load_config().get("tmdb_api_key", "")):
        return
    now = time.time()
    with _mwarm["lock"]:
        for kind, tid in keys:
            try:
                key = _mkey(kind, tid)
            except (TypeError, ValueError):
                continue
            if key in _mwarm["queued"] or now - _mwarm["tried"].get(key, 0) < 600 or meta_complete(kind, tid):
                continue
            _mwarm["queued"].add(key)
            if front:
                _mwarm["queue"].insert(0, key)
            else:
                _mwarm["queue"].append(key)
        if _mwarm["running"] or not _mwarm["queue"]:
            return
        _mwarm["running"] = True

    def one(key):
        try:
            k, tid = key.split(":")
            fetch_meta(k, tid)
        except Exception:
            pass
        finally:
            with _mwarm["lock"]:
                _mwarm["inflight"] -= 1
                _mwarm["queued"].discard(key)

    def run():
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                while True:
                    with _mwarm["lock"]:
                        if not _mwarm["queue"] or not net_online():
                            _mwarm["queued"] -= set(_mwarm["queue"])
                            _mwarm["queue"].clear()
                            break
                        key = _mwarm["queue"].pop(0)
                        _mwarm["inflight"] += 1
                        _mwarm["tried"][key] = time.time()
                    ex.submit(one, key)
                    time.sleep(0.06)
        finally:
            meta_flush()
            with _mwarm["lock"]:
                _mwarm["running"] = False
            if _mwarm["queue"]:
                warm_meta([])
    threading.Thread(target=run, daemon=True, name="meta-warm").start()


def batch_ratings(ids, wait=4.0):
    """/api/ratings?ids=movie:1,tv:2,show:3 (max 60) -> {id: meta_fields}. Cached instantly; uncached fetched 6 at a
    time for up to `wait` s (the rest are queued and absent - ask again). Offline: cache only."""
    ids = [i for i in dict.fromkeys(ids) if re.fullmatch(r"(movie|show|tv):\d+", i)][:60]
    out, todo = {}, []
    for i in ids:
        kind, tid = i.split(":")
        f = meta_fields(kind, tid)
        if f:
            out[i] = f
        else:
            todo.append(i)
    if todo and net_online() and clean_key(load_config().get("tmdb_api_key", "")):
        ex = concurrent.futures.ThreadPoolExecutor(max_workers=6)
        futs = {ex.submit(fetch_meta, *i.split(":")): i for i in todo}
        try:
            for f in concurrent.futures.as_completed(futs, timeout=wait):
                try:
                    f.result()
                    out[futs[f]] = meta_fields(*futs[f].split(":"))
                except Exception:
                    pass
        except concurrent.futures.TimeoutError:
            pass
        ex.shutdown(wait=False)
    return out


MOVIE_GENRE_ROWS = [("Action & Adventure", 28), ("Comedies", 35), ("Sci-Fi Films", 878), ("Thrillers", 53),
                    ("Animated Films", 16), ("Romantic Films", 10749), ("Horror Films", 27), ("Documentaries", 99),
                    ("Family Favourites", 10751), ("Crime Films", 80)]
TV_GENRE_ROWS = [("Crime TV", 80), ("Comedy Series", 35), ("Sci-Fi & Fantasy TV", 10765), ("Drama Series", 18),
                 ("Reality TV", 10764), ("Docuseries", 99)]


def row_registry():
    """Every catalogue row has a stable key so 'View more' can page through its full source."""
    r = {"region": TMDB_REGION}
    reg = {
        "trending-all": ("Trending Now", "/trending/all/week", {}, None, False),
        "trending-movie": ("Trending Films", "/trending/movie/week", {}, "movie", False),
        "trending-tv": ("Trending TV", "/trending/tv/week", {}, "tv", False),
        "top10-movie": ("Top 10 Films This Week", "/trending/movie/week", {}, "movie", True),
        "top10-tv": ("Top 10 Shows This Week", "/trending/tv/week", {}, "tv", True),
        "popular-movie": ("Popular Films", "/movie/popular", r, "movie", False),
        "top-movie": ("Critically Acclaimed Films", "/movie/top_rated", r, "movie", False),
        "upcoming": ("Coming Soon", "/movie/upcoming", r, None, False),   # special: see coming_soon()
        "popular-tv": ("Popular Shows", "/tv/popular", {}, "tv", False),
        "top-tv": ("Binge-worthy Shows", "/tv/top_rated", {}, "tv", False),
        "anime": ("Anime", "/discover/tv", {"with_genres": 16, "with_original_language": "ja", "sort_by": "popularity.desc"}, "tv", False),
        "anime-movie": ("Anime Films", "/discover/movie", {"with_genres": 16, "with_original_language": "ja", "sort_by": "popularity.desc", "vote_count.gte": 50}, "movie", False),
        # "New on Nimbus": recent releases (last ~60 days) by popularity - replaces "Trending", which just repeated Top 10
        "new-all": ("New on Nimbus", "", {}, None, False),     # special: see new_releases()
        "new-movie": ("New Films", "", {}, "movie", False),
        "new-tv": ("New Shows", "", {}, "tv", False),
        # a few themed rows so pages feel less samey
        "hidden-gems": ("Hidden Gems", "/discover/movie", {"sort_by": "vote_average.desc", "vote_average.gte": 7.3,
                        "vote_count.gte": 300, "vote_count.lte": 2000, "without_genres": "99,10770"}, "movie", False),
        "award-films": ("Award-Winning Films", "/discover/movie", {"sort_by": "popularity.desc", "vote_average.gte": 7.8,
                        "vote_count.gte": 2000, "without_genres": "99"}, "movie", False),
        "feelgood-films": ("Feel-Good Films", "/discover/movie", {"with_genres": "35|10751", "without_genres": "27,53,80",
                           "sort_by": "popularity.desc", "vote_average.gte": 6.8, "vote_count.gte": 500}, "movie", False),
        "korean-tv": ("Korean TV Dramas", "/discover/tv", {"with_original_language": "ko", "with_genres": 18,
                      "sort_by": "popularity.desc", "vote_count.gte": 30}, "tv", False),
        "british-crime": ("British Crime TV", "/discover/tv", {"with_origin_country": "GB", "with_genres": 80,
                          "sort_by": "popularity.desc", "vote_count.gte": 20}, "tv", False),
        "short-films": ("Films Under 90 Minutes", "/discover/movie", {"with_runtime.lte": 90, "with_runtime.gte": 60,
                        "sort_by": "popularity.desc", "vote_count.gte": 400, "vote_average.gte": 6.5}, "movie", False),
    }
    for t, g in MOVIE_GENRE_ROWS:
        reg[f"genre-movie-{g}"] = (t, "/discover/movie", {"with_genres": g, "sort_by": "popularity.desc", "vote_count.gte": 200}, "movie", False)
    for t, g in TV_GENRE_ROWS:
        reg[f"genre-tv-{g}"] = (t, "/discover/tv", {"with_genres": g, "sort_by": "popularity.desc", "vote_count.gte": 50}, "tv", False)
    for key, (t, path, params, kind, numbered) in list(reg.items()):
        if path.startswith("/discover/"):   # ask TMDB for released titles only, so pages stay full
            dk = "primary_release_date.lte" if path.endswith("movie") else "first_air_date.lte"
            reg[key] = (t, path, dict(params, **{dk: today_str()}), kind, numbered)
    return reg


COMING_SOON = "upcoming"
NEW_ROWS = {"new-all": None, "new-movie": "movie", "new-tv": "tv"}


def new_releases(page=1, kind=None, limit=20):
    """Released in the last ~60 days (UK release for films), most popular first. kind None = films and shows mixed."""
    today = today_str()
    since = time.strftime("%Y-%m-%d", time.localtime(time.time() - 60 * 86400))
    jobs = []
    if kind in (None, "movie"):
        jobs.append(("movie", "/discover/movie", {"region": TMDB_REGION, "page": page, "sort_by": "popularity.desc",
                                                  "primary_release_date.gte": since, "primary_release_date.lte": today,
                                                  "with_release_type": "2|3|4|5", "vote_count.gte": 5}))
    if kind in (None, "tv"):
        jobs.append(("tv", "/discover/tv", {"page": page, "sort_by": "popularity.desc", "first_air_date.gte": since,
                                            "first_air_date.lte": today, "vote_count.gte": 3, "without_genres": "10763,10767"}))

    def run(job):
        k, path, params = job
        try:
            d = tmdb_cached(path, params)
        except Offline:
            return [], 1
        except (NoKey, ValueError):
            raise
        except Exception as e:
            print("  ! TMDB new releases failed:", path, e)
            return [], 1
        return norm_list(d.get("results"), k, 40), min(int(d.get("total_pages") or 1), 500)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        res = list(ex.map(run, jobs))
    items = []
    lists = [r[0] for r in res]
    while any(lists):            # interleave films and shows so the mixed row isn't all one kind
        for lst in lists:
            if lst:
                items.append(lst.pop(0))
    return items[:limit], max([r[1] for r in res] or [1])


def coming_soon(page=1, limit=20):
    """Future films (UK upcoming + discover by UK release) and future TV premieres, soonest first."""
    tomorrow = time.strftime("%Y-%m-%d", time.localtime(time.time() + 86400))
    jobs = [("movie", "/movie/upcoming", {"region": TMDB_REGION, "page": page}),
            ("movie", "/discover/movie", {"region": TMDB_REGION, "page": page, "sort_by": "popularity.desc",
                                          "primary_release_date.gte": tomorrow, "with_release_type": "2|3"}),
            ("tv", "/discover/tv", {"page": page, "sort_by": "popularity.desc", "first_air_date.gte": tomorrow,
                                    "include_null_first_air_dates": "false"})]

    def run(job):
        k, path, params = job
        try:
            d = tmdb_cached(path, params)
        except Offline:
            return [], 1
        except (NoKey, ValueError):
            raise
        except Exception as e:
            print("  ! TMDB coming soon failed:", path, e)
            return [], 1
        return norm_list(d.get("results"), k, 40, released=False), min(int(d.get("total_pages") or 1), 500)

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        res = list(ex.map(run, jobs))
    seen, items = set(), []
    for lst, _ in res:
        for x in lst:
            if x["id"] not in seen:
                seen.add(x["id"])
                items.append(x)
    # keep the better-known titles, then show them soonest first
    items = items[:max(limit, 1) * 2]
    items.sort(key=lambda x: x.get("releaseDate") or "9999")
    return items[:limit], max([r[1] for r in res] or [1])


def page_keys(page):
    keys = []
    if page == "home":
        films = ["popular-movie", "top-movie", "upcoming", "feelgood-films", "hidden-gems"] + \
                [f"genre-movie-{g}" for _, g in MOVIE_GENRE_ROWS[:4]]
        tv = ["popular-tv", "top-tv", "anime", "korean-tv", "british-crime"] + [f"genre-tv-{g}" for _, g in TV_GENRE_ROWS[:2]]
        keys = ["top10-movie", "top10-tv", "new-all"]
        while films or tv:
            if films:
                keys.append(films.pop(0))
            if tv:
                keys.append(tv.pop(0))
    elif page == "movies":
        keys = ["top10-movie", "new-movie", "popular-movie", "top-movie", "upcoming", "award-films",
                "hidden-gems", "feelgood-films", "short-films", "anime-movie"] + [f"genre-movie-{g}" for _, g in MOVIE_GENRE_ROWS]
    elif page == "shows":
        keys = ["top10-tv", "new-tv", "popular-tv", "top-tv", "upcoming", "korean-tv", "british-crime", "anime"] + \
               [f"genre-tv-{g}" for _, g in TV_GENRE_ROWS]
    return keys


ROW_MIN, ROW_LEN = 10, 20


def catalog_rows(page):
    """Rows for a page. A title appears in at most one row per page (Top 10 rows first, then in page order), so rows
    don't repeat each other; a row that runs short after that gets its next TMDB page."""
    reg = row_registry()
    try:
        genre_map()
    except Offline:
        pass  # cached rows may still be served below

    def source(key, pg=1):
        title, path, params, kind, numbered = reg[key]
        if key == COMING_SOON:
            want = {"movies": "movie", "shows": "show"}.get(page)
            return [x for x in coming_soon(pg, limit=40)[0] if not want or x["type"] == want]
        if key in NEW_ROWS:
            return new_releases(pg, NEW_ROWS[key], 40)[0]
        return norm_list(tmdb_cached(path, dict(params, page=pg) if pg > 1 else params).get("results"), kind, 40)

    def fetch(key, pg=1):
        try:
            return source(key, pg)
        except Offline:
            return []
        except (NoKey, ValueError):
            raise
        except Exception as e:
            print("  ! TMDB row failed:", reg[key][0], e)
            return []

    keys = page_keys(page)
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        raw = dict(zip(keys, ex.map(fetch, keys)))
    seen, rows, short = set(), {}, []
    for key in sorted(keys, key=lambda k: 0 if reg[k][4] else 1):   # Top 10s claim their titles first
        numbered = reg[key][4]
        items = [x for x in raw[key] if x["id"] not in seen][:10 if numbered else ROW_LEN]
        seen.update(x["id"] for x in items)
        rows[key] = items
        if not numbered and len(items) < ROW_MIN and raw[key]:
            short.append(key)
    for pg in (2, 3):   # top up rows that lost too much to de-duplication (next TMDB pages, cached)
        short = [k for k in short if len(rows[k]) < ROW_MIN]
        if not short:
            break
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
            more = dict(zip(short, ex.map(lambda k: fetch(k, pg), short)))
        for key in sorted(short, key=keys.index):
            extra = [x for x in more[key] if x["id"] not in seen][:ROW_LEN - len(rows[key])]
            seen.update(x["id"] for x in extra)
            rows[key] += extra
    out = []
    for key in keys:
        title, _, _, _, numbered = reg[key]
        if not rows[key] or (not numbered and key != COMING_SOON and len(rows[key]) < 6):
            continue   # a near-empty row looks broken; its titles are elsewhere on the page anyway
        row = {"key": key, "title": title, "items": rows[key], "numbered": numbered}
        if key == COMING_SOON:
            row["comingSoon"] = True
        out.append(row)
    if not out and not net_online():
        raise Offline("You're offline")
    return out


# ---- "Available + Recommended": themed rows of your own titles, topped up with picks you don't have yet
# Each theme merges films and shows. own(d) decides from cached TMDB details whether a library title fits; fill is
# where top-up titles come from (the recommender can replace these on the client via /api/recs?row=<key>).
AVAIL_THEMES = [
    ("popular", "Popular", lambda d, k: True,     # "Available" (library only): your most popular titles
     [("movie", "/movie/popular", {}), ("tv", "/tv/popular", {})]),
    ("trending", "Trending", None,                # "Available + Recommended": what's trending this week (see available_rows)
     [("movie", "/trending/movie/week", {}), ("tv", "/trending/tv/week", {})]),
    ("acclaimed", "Critically Acclaimed", lambda d, k: (d.get("vote_average") or 0) >= 7.8 and (d.get("vote_count") or 0) >= 1000,
     [("movie", "/movie/top_rated", {}), ("tv", "/tv/top_rated", {})]),
    ("hidden-gems", "Hidden Gems", lambda d, k: (d.get("vote_average") or 0) >= 7.3 and 300 <= (d.get("vote_count") or 0) <= 2000,
     [("movie", "/discover/movie", {"sort_by": "vote_average.desc", "vote_average.gte": 7.3, "vote_count.gte": 300, "vote_count.lte": 2000, "without_genres": "99,10770"}),
      ("tv", "/discover/tv", {"sort_by": "vote_average.desc", "vote_average.gte": 7.6, "vote_count.gte": 150, "vote_count.lte": 1500, "without_genres": "10763,10764,10767,99"})]),
    ("comedy", "Comedies", lambda d, k: 35 in _gids(d),
     [("movie", "/discover/movie", {"with_genres": 35, "sort_by": "popularity.desc", "vote_count.gte": 300}),
      ("tv", "/discover/tv", {"with_genres": 35, "sort_by": "popularity.desc", "vote_count.gte": 100})]),
    ("action", "Action & Adventure", lambda d, k: bool(_gids(d) & ({28, 12} if k == "movie" else {10759})),
     [("movie", "/discover/movie", {"with_genres": "28|12", "sort_by": "popularity.desc", "vote_count.gte": 300}),
      ("tv", "/discover/tv", {"with_genres": 10759, "sort_by": "popularity.desc", "vote_count.gte": 100})]),
    ("scifi", "Sci-Fi & Fantasy", lambda d, k: bool(_gids(d) & ({878, 14} if k == "movie" else {10765})),
     [("movie", "/discover/movie", {"with_genres": "878|14", "sort_by": "popularity.desc", "vote_count.gte": 300}),
      ("tv", "/discover/tv", {"with_genres": 10765, "sort_by": "popularity.desc", "vote_count.gte": 100})]),
    ("thriller", "Thrillers & Mysteries", lambda d, k: bool(_gids(d) & ({53, 9648} if k == "movie" else {9648})),
     [("movie", "/discover/movie", {"with_genres": "53|9648", "sort_by": "popularity.desc", "vote_count.gte": 300}),
      ("tv", "/discover/tv", {"with_genres": 9648, "sort_by": "popularity.desc", "vote_count.gte": 100})]),
    ("drama", "Dramas", lambda d, k: 18 in _gids(d) and 16 not in _gids(d),
     [("movie", "/discover/movie", {"with_genres": 18, "without_genres": 16, "sort_by": "popularity.desc", "vote_count.gte": 300}),
      ("tv", "/discover/tv", {"with_genres": 18, "without_genres": 16, "sort_by": "popularity.desc", "vote_count.gte": 100})]),
    ("anime", "Anime", lambda d, k: 16 in _gids(d) and d.get("original_language") == "ja",
     [("tv", "/discover/tv", {"with_genres": 16, "with_original_language": "ja", "sort_by": "popularity.desc"}),
      ("movie", "/discover/movie", {"with_genres": 16, "with_original_language": "ja", "sort_by": "popularity.desc", "vote_count.gte": 50})]),
    ("feelgood", "Feel-Good Picks", lambda d, k: bool(_gids(d) & {35, 10751}) and not (_gids(d) & {27, 53, 80}),
     [("movie", "/discover/movie", {"with_genres": "35|10751", "without_genres": "27,53,80", "sort_by": "popularity.desc", "vote_average.gte": 6.8, "vote_count.gte": 500}),
      ("tv", "/discover/tv", {"with_genres": "35|10751", "without_genres": "80,9648", "sort_by": "popularity.desc", "vote_average.gte": 7, "vote_count.gte": 100})]),
    ("crime", "Crime", lambda d, k: 80 in _gids(d),
     [("movie", "/discover/movie", {"with_genres": 80, "sort_by": "popularity.desc", "vote_count.gte": 300}),
      ("tv", "/discover/tv", {"with_genres": 80, "sort_by": "popularity.desc", "vote_count.gte": 100})]),
    ("animation", "Animation", lambda d, k: 16 in _gids(d) and d.get("original_language") != "ja",
     [("movie", "/discover/movie", {"with_genres": 16, "without_original_language": "ja", "sort_by": "popularity.desc", "vote_count.gte": 300}),
      ("tv", "/discover/tv", {"with_genres": 16, "without_original_language": "ja", "sort_by": "popularity.desc", "vote_count.gte": 100})]),
    ("korean", "Korean Picks", lambda d, k: d.get("original_language") == "ko",
     [("tv", "/discover/tv", {"with_original_language": "ko", "sort_by": "popularity.desc", "vote_count.gte": 30}),
      ("movie", "/discover/movie", {"with_original_language": "ko", "sort_by": "popularity.desc", "vote_count.gte": 100})]),
    ("horror", "Horror", lambda d, k: 27 in _gids(d),
     [("movie", "/discover/movie", {"with_genres": 27, "sort_by": "popularity.desc", "vote_count.gte": 300})]),
    ("romance", "Romance", lambda d, k: 10749 in _gids(d),
     [("movie", "/discover/movie", {"with_genres": 10749, "sort_by": "popularity.desc", "vote_count.gte": 300})]),
    ("documentary", "Documentaries", lambda d, k: 99 in _gids(d),
     [("movie", "/discover/movie", {"with_genres": 99, "sort_by": "popularity.desc", "vote_count.gte": 100}),
      ("tv", "/discover/tv", {"with_genres": 99, "sort_by": "popularity.desc", "vote_count.gte": 30})]),
    ("family", "Family", lambda d, k: 10751 in _gids(d) or (k == "tv" and 10762 in _gids(d)),
     [("movie", "/discover/movie", {"with_genres": 10751, "sort_by": "popularity.desc", "vote_count.gte": 300}),
      ("tv", "/discover/tv", {"with_genres": "10751|10762", "sort_by": "popularity.desc", "vote_count.gte": 50})]),
]
AVAIL_ROW_LEN = 18
AVAIL_META_THEMES = {"trending", "acclaimed", "hidden-gems", "popular"}   # rows not tied to a genre
# which /api/recs row keys (catalogue registry keys + "popular") feed each theme; films first, then shows
AVAIL_RECS = {
    "popular": ["popular"], "trending": ["trending"], "acclaimed": ["top-movie", "top-tv"], "hidden-gems": ["hidden-gems"],
    "comedy": ["genre-movie-35", "genre-tv-35"], "action": ["genre-movie-28"], "scifi": ["genre-movie-878", "genre-tv-10765"],
    "thriller": ["genre-movie-53"], "drama": ["genre-tv-18"], "anime": ["anime-movie", "anime"],
    "feelgood": ["feelgood-films"], "crime": ["genre-movie-80", "genre-tv-80"], "animation": ["genre-movie-16"],
    "korean": ["korean-tv"], "horror": ["genre-movie-27"], "romance": ["genre-movie-10749"],
    "documentary": ["genre-movie-99", "genre-tv-99"], "family": ["genre-movie-10751"],
}


def _gids(d):
    return {g.get("id") for g in d.get("genres") or [] if isinstance(g, dict)} | set(d.get("genre_ids") or [])


def _theme_fit(own_fn, d, k):
    """How well a title fits a genre theme: the position of the first of its genres (TMDB lists them most-relevant
    first) that makes it qualify - 0 is its main genre. Themes that don't depend on genres score 1.5."""
    if own_fn is None:
        return 1.5
    gl = [g for g in d.get("genres") or [] if isinstance(g, dict)]
    try:
        if own_fn(dict(d, genres=[], genre_ids=[]), k):
            return 1.5
        for i in range(len(gl)):
            if own_fn(dict(d, genres=gl[:i + 1], genre_ids=[]), k):
                return float(i)
    except Exception:
        pass
    return float(len(gl) or 1)


def _spread_titles(matches, per_title):
    """matches: {title id: [(fit, theme index)]} -> {theme index: set(title ids)}. Each title goes to at most
    per_title rows (0 = no limit): its best-fitting rows first, ties broken towards the row with fewest titles so far,
    so rows stay as different from each other as possible."""
    load, out = {}, {}
    order = sorted(matches, key=lambda tid: len(matches[tid]))      # titles with fewer possible rows choose first
    for tid in order:
        cands = sorted(matches[tid], key=lambda fx: (fx[0], load.get(fx[1], 0), fx[1]))
        for _fit, ti in (cands[:per_title] if per_title else cands):
            out.setdefault(ti, set()).add(tid)
            load[ti] = load.get(ti, 0) + 1
    return out


def available_rows(page="home", own_cap=0, exclude=(), recommend=True, rows_per_title=0):
    """Themed rows for the "Available" modes: each row is your library titles that fit the theme (all of them, or at
    most own_cap), then - when recommend - topped up to a full row with titles you don't have, marked
    recommended. A recommended title appears in at most two rows; with rows_per_title (recommend only) each of
    your titles appears in at most that many rows. Library titles need a tmdbId to be placed.
    "Available" shows a Popular row (your most popular titles); "Available + Recommended" shows Trending instead."""
    kinds = {"movies": {"movie"}, "shows": {"tv"}}.get(page, {"movie", "tv"})
    titles = [t for t in scan_library().get("titles", []) if t.get("tmdbId")
              and ("tv" if t.get("type") == "show" else "movie") in kinds]

    def det(t):
        k = "tv" if t["type"] == "show" else "movie"
        try:
            return t, k, tmdb_cached(f"/{k}/{int(t['tmdbId'])}", {"append_to_response": "keywords"}, ttl=7 * 86400)
        except Exception:
            return t, k, None
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        dets = [x for x in ex.map(det, titles) if x[2]]
    def _tid(x):                          # "tmdb:show:1" / "show:1" / "tv:1" -> "tmdb:show:1"
        p = str(x).split(":")
        return f"tmdb:{'show' if p[-2] in ('show', 'tv') else 'movie'}:{p[-1]}" if len(p) >= 2 else str(x)
    skip = {f"tmdb:{t['type'] if t.get('type') == 'show' else 'movie'}:{t['tmdbId']}" for t in titles} | {_tid(x) for x in exclude}

    def fill_src(job):
        k, path, params = job
        try:
            return norm_list(tmdb_cached(path, dict(params, **({"primary_release_date.lte": today_str()} if path == "/discover/movie"
                                                             else {"first_air_date.lte": today_str()} if path == "/discover/tv" else {}))).get("results"), k, 40)
        except (Offline, NoKey):
            return []
        except Exception as e:
            print("  ! TMDB available-row fill failed:", path, e)
            return []
    themes = [th for th in AVAIL_THEMES if th[0] != ("popular" if recommend else "trending")]
    trend = set()                         # (kind, tmdb id) trending this week - decides which of your titles are "Trending"
    if recommend:
        for k in ("movie", "tv"):
            for pg in (1, 2, 3):
                try:
                    for r in tmdb_cached(f"/trending/{k}/week", {"page": pg}, ttl=6 * 3600).get("results") or []:
                        trend.add((k, r.get("id")))
                except (Offline, NoKey):
                    break
                except Exception as e:
                    print("  ! TMDB trending failed:", e)
                    break
    jobs = {}
    if recommend:
        for key, _, _, srcs in themes:
            for j in srcs:
                if (j[0] in kinds):
                    jobs[(key, j[1], json.dumps(j[2], sort_keys=True))] = j
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
            got = dict(zip(jobs.keys(), ex.map(fill_src, jobs.values())))
    def fits(key, own_fn, d, k):
        if key == "trending":
            return (k, d.get("id")) in trend
        try:
            return bool(own_fn(d, k))
        except Exception:
            return False
    pop = {t["id"]: (d.get("popularity") or 0) for t, k, d in dets}
    matches = {}                          # title id -> [(fit, theme index)]
    for ti, (key, _title, own_fn, _srcs) in enumerate(themes):
        for t, k, d in dets:
            if fits(key, own_fn, d, k):
                fit = 0.5 if key == "trending" else _theme_fit(None if key in AVAIL_META_THEMES else own_fn, d, k)
                matches.setdefault(t["id"], []).append((fit, ti))   # trending: right after the title's main genre
    placed = _spread_titles(matches, rows_per_title if recommend else 0)
    used, rows, reg = {}, [], row_registry()
    for ti, (key, title, own_fn, srcs) in enumerate(themes):
        own = sorted(placed.get(ti, ()), key=lambda i: (-pop.get(i, 0), str(i)))
        if own_cap:
            own = own[:own_cap]
        elif key == "popular":
            own = own[:24]                # "all" would make Popular simply your whole library: keep your 24 most popular
        fill = []
        if recommend and len(own) < AVAIL_ROW_LEN:
            pools = [got.get((key, j[1], json.dumps(j[2], sort_keys=True)), []) for j in srcs if j[0] in kinds]
            mixed = []
            while any(pools):             # films and shows take turns so a theme row isn't all one kind
                for pl in pools:
                    if pl:
                        mixed.append(pl.pop(0))
            for it in mixed:
                if len(own) + len(fill) >= AVAIL_ROW_LEN:
                    break
                if it["id"] in skip or used.get(it["id"], 0) >= 2 or it.get("released") is False:
                    continue
                used[it["id"]] = used.get(it["id"], 0) + 1
                fill.append(dict(it, recommended=True, reason=("Trending this week" if key == "trending" else "Popular right now" if key == "popular" else f"Popular in {title}")))
        if len(own) + len(fill) < (6 if recommend else 1):
            continue
        recs = [r for r in AVAIL_RECS.get(key, []) if r in ("popular", "trending") or (r in reg and reg[r][3] in kinds)]
        if page != "home" and recs == ["popular"]:
            recs = ["popular-movie" if kinds == {"movie"} else "popular-tv"]
        if page != "home" and recs == ["trending"]:
            recs = ["trending-movie" if kinds == {"movie"} else "trending-tv"]
        rows.append({"key": key, "title": title, "own": own, "fill": fill, "recs": recs})
    return {"rows": rows, "libraryPlaced": len(dets), "libraryTotal": len(titles)}


def catalog_row_page(key, page):
    reg = row_registry()
    if key not in reg:
        raise ValueError("Unknown row")
    title, path, params, kind, numbered = reg[key]
    page = max(1, min(int(page or 1), 500))
    genre_map()
    if key == COMING_SOON:
        items, total = coming_soon(page, 40)
        return {"title": title, "results": items, "page": page, "total_pages": total, "comingSoon": True}
    if key in NEW_ROWS:
        items, total = new_releases(page, NEW_ROWS[key], 40)
        return {"title": title, "results": items, "page": page, "total_pages": total}
    d = tmdb_cached(path, {**params, "page": page})
    total = min(int(d.get("total_pages") or 1), 500)
    if page < total:   # the page after this one is what the row asks for next: have it cached by then
        tmdb_prefetch(path, {**params, "page": page + 1})
    return {"title": title, "results": norm_list(d.get("results"), kind, 40), "page": page, "total_pages": total}


def maturity_of(d, is_show):
    try:
        if is_show:
            rs = {r["iso_3166_1"]: r["rating"] for r in d["content_ratings"]["results"]}
        else:
            rs = {}
            for r in d["release_dates"]["results"]:
                certs = [x["certification"] for x in r["release_dates"] if x.get("certification")]
                if certs:
                    rs[r["iso_3166_1"]] = certs[0]
        return rs.get(TMDB_REGION) or rs.get("GB") or rs.get("US") or ""
    except Exception:
        return ""


def content_descriptors(d, is_show):
    """TMDB's content descriptors for our region (else GB, else US), e.g. ["Violence", "Language"]. Often empty:
    TMDB doesn't carry BBFC descriptors for most UK releases."""
    try:
        by = {}
        if is_show:
            for r in (d.get("content_ratings") or {}).get("results", []):
                if r.get("descriptors"):
                    by[r["iso_3166_1"]] = r["descriptors"]
        else:
            for r in (d.get("release_dates") or {}).get("results", []):
                ds = [x for rd in r.get("release_dates", []) for x in rd.get("descriptors") or []]
                if ds:
                    by[r["iso_3166_1"]] = list(dict.fromkeys(ds))
        return [str(x) for x in (by.get(TMDB_REGION) or by.get("GB") or by.get("US") or [])][:6]
    except Exception:
        return []


def keywords_of(d, k, tid):
    kw = d.get("keywords")
    if kw is None:
        try:
            kw = tmdb_cached(f"/{k}/{int(tid)}/keywords", {"language": ""}, ttl=14 * 86400)
        except (Offline, NoKey, ValueError, urllib.error.HTTPError, OSError):
            kw = {}
    lst = (kw or {}).get("keywords") or (kw or {}).get("results") or []
    return [x["name"] for x in lst if isinstance(x, dict) and x.get("name")]


# Netflix-style mood words: TMDB "tone" keywords first, then filled from genres
MOOD_WORDS = {"dark", "suspenseful", "exciting", "witty", "romantic", "emotional", "heartfelt", "heartwarming", "feel-good",
              "inspiring", "inspirational", "whimsical", "quirky", "gritty", "intense", "dramatic", "thrilling", "scary",
              "chilling", "ominous", "imaginative", "mind-bending", "cerebral", "irreverent", "goofy", "silly", "zany",
              "charming", "hopeful", "bittersweet", "melancholy", "nostalgic", "epic", "rousing", "understated",
              "provocative", "thought-provoking", "offbeat", "absurd", "playful", "tense", "sentimental", "uplifting",
              "violent", "cynical", "mysterious", "eerie", "comforting", "lighthearted", "earnest", "amused", "admiring",
              "bold", "powerful", "intimate", "joyous", "audacious", "complex", "exhilarated", "sincere"}
GENRE_MOODS = {"Horror": "Scary", "Thriller": "Suspenseful", "Comedy": "Witty", "Action": "Exciting", "Action & Adventure": "Exciting",
               "Adventure": "Exciting", "Drama": "Emotional", "Romance": "Romantic", "Family": "Feel-Good", "Fantasy": "Imaginative",
               "Science Fiction": "Mind-Bending", "Sci-Fi & Fantasy": "Imaginative", "Crime": "Gritty", "Animation": "Charming",
               "Documentary": "Thought-Provoking", "War": "Gritty", "War & Politics": "Gritty", "Mystery": "Intriguing",
               "Music": "Rousing", "History": "Epic", "Western": "Gritty", "Kids": "Feel-Good"}


def moods_for(keywords, genres):
    out = []
    for kw in keywords:
        w = kw.strip().lower()
        if w in MOOD_WORDS:
            out.append(w.title() if "-" not in w else "-".join(x.capitalize() for x in w.split("-")))
    for g in genres or []:
        m = GENRE_MOODS.get(g)
        if m and m not in out:
            out.append(m)
    return list(dict.fromkeys(out))[:3]


def title_tags(d, kw=None):
    """THE hover-card / details tag line (<=3 words): TMDB tone keywords, filled from genres. One function so list
    items (meta cache) and the details window always agree."""
    if kw is None:
        lst = (d.get("keywords") or {}).get("keywords") or (d.get("keywords") or {}).get("results") or []
        kw = [x["name"] for x in lst if isinstance(x, dict) and x.get("name")]
    return moods_for(kw, [g.get("name") for g in d.get("genres", []) if g.get("name")])


_KIND_ALIASES = {"show": "show", "tv": "show", "series": "show", "movie": "movie", "film": "movie"}


def catalog_kind(value):
    """"show" or "movie" from a ?type= value. TMDB and other clients say "tv"; that used to be read as a film, so
    /movie/<show id> came back 404 from TMDB and the details answered 500 (Sherlock 19885, South Park 2190)."""
    k = _KIND_ALIASES.get(str(value or "movie").strip().lower())
    if k is None:
        raise ValueError("type is show (or tv) or movie")
    return k


class NotOnTmdb(Exception):
    pass


def catalog_details(kind, tid):
    kind = catalog_kind(kind)
    tid = int(tid)   # ValueError "invalid literal ..." as before (the Rust port answers the same words)
    is_show = kind == "show"
    k = "tv" if is_show else "movie"
    params = {"append_to_response": "credits,videos,recommendations,release_dates,content_ratings,images,keywords",
              "include_video_language": "en,null", "include_image_language": "en,null"}
    fa_fut = None
    if fanart_on() and fanart_cached(k, tid) is None and net_online():
        fa_fut = _tc_pool.submit(fanart_art, k, tid)   # fanart.tv in parallel with TMDB, not after it
    try:
        try:
            d = tmdb_cached(f"/{k}/{int(tid)}", params, ttl=3 * 86400)
        except Offline:   # offline: details cached by an older version (without keywords) still do
            d = tmdb_cached(f"/{k}/{int(tid)}", dict(params, append_to_response=params["append_to_response"].replace(",keywords", "")), ttl=3 * 86400)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NotOnTmdb("TMDB doesn't have that %s." % ("show" if is_show else "film")) from None
        raise
    if not isinstance(d, dict):
        raise NotOnTmdb("TMDB doesn't have that %s." % ("show" if is_show else "film"))
    d = {key: v for key, v in d.items() if v is not None}   # TMDB sends null for missing parts; .get(x, default) must apply
    for key in ("credits", "images", "videos", "keywords", "content_ratings", "release_dates", "recommendations"):
        if not isinstance(d.get(key, {}), dict):
            d.pop(key)
        elif isinstance(d.get(key), dict):
            d[key] = {kk: vv for kk, vv in d[key].items() if vv is not None}
    base = norm(d, k) or {"id": f"tmdb:{kind}:{tid}", "tmdbId": int(tid), "type": kind, "title": d.get("title") or d.get("name", ""),
                          "genres": [], "catalog": True, "available": False}
    base["backdropLarge"] = img(d.get("backdrop_path"), "w1280")
    cast_ = (d.get("credits") or {}).get("cast", [])
    crew = (d.get("credits") or {}).get("crew", [])
    # people are objects so names can link to /api/catalog/person (castNames/directorNames keep the plain strings)
    base["cast"] = [{"id": c.get("id"), "name": c.get("name", ""), "character": c.get("character") or "",
                     "photo": img(c.get("profile_path"), "w185")} for c in cast_[:15] if c.get("name")]
    base["castNames"] = [c["name"] for c in base["cast"][:8]]
    dirs = [{"id": c.get("id"), "name": c.get("name", ""), "job": "Director", "photo": img(c.get("profile_path"), "w185")}
            for c in crew if c.get("job") == "Director"][:3]
    creators = [{"id": c.get("id"), "name": c.get("name", ""), "job": "Creator", "photo": img(c.get("profile_path"), "w185")}
                for c in d.get("created_by", [])][:3]
    base["directors"] = dirs or creators
    base["directorNames"] = [c["name"] for c in base["directors"]]
    base["creators"] = creators
    keyjobs = ("Director", "Screenplay", "Writer", "Novel", "Story", "Creator", "Producer", "Executive Producer",
               "Original Music Composer", "Director of Photography")
    seen_, crew_out = set(), []
    for job in keyjobs:
        for c in crew:
            if c.get("job") == job and (c.get("id"), job) not in seen_ and c.get("name"):
                seen_.add((c.get("id"), job))
                crew_out.append({"id": c.get("id"), "name": c["name"], "job": job, "department": c.get("department") or "",
                                 "photo": img(c.get("profile_path"), "w185")})
    base["crew"] = (creators + crew_out)[:24]
    base["runtime"] = d.get("runtime") or (d.get("episode_run_time") or [None])[0]
    base["maturity"] = maturity_of(d, is_show)
    base["tagline"] = d.get("tagline", "")
    base["trailers"] = trailer_candidates(k, int(tid), d)
    base["trailer"] = base["trailers"][0] if base["trailers"] else None
    images = d.get("images") or {}
    art = pick_art(images)
    if art.get("_lumWant"):
        # brightness is measured in the background (it costs ffmpeg/PIL work + downloads); the next open uses it
        want_lum(art["_lumWant"], f"{k}:{int(tid)}")
    if not art.get("logo") and not art.get("backdrop"):   # details call didn't carry images: use the art cache/endpoint
        art = dict(art, **{k_: v for k_, v in title_art(kind, tid).items() if v})
    if fanart_on():
        fa = fanart_cached(k, tid)
        if fa is None and fa_fut is not None:
            try:
                fa = fa_fut.result(timeout=0.8)   # don't hold the details window for a slow fanart.tv
            except Exception:
                fa = None
        art.update({k_: v for k_, v in (fa or {}).items() if v})
    base["logo"] = art.get("logo")
    entry = art_entry(art)
    base["art"] = entry
    if art.get("backdrop"):
        base["backdropClean"] = art.get("clean")
        base["backdropCleanLarge"] = art["backdrop"]
    cf = card_fields(art, key=art_choice_key(k, tid))
    base.update(heroImage=cf["heroImage"], heroImageHd=cf["heroImageHd"], heroKind=cf["heroKind"], heroLogo=cf["heroLogo"],
                backdrops=entry["backdrops"], cardImage=cf["cardImage"], cardImageHd=cf["cardImageHd"], cardImageKind=cf["cardImageKind"],
                cardLogo=cf["cardLogo"], cardNeedsTitle=cf["cardNeedsTitle"], cardTier=cf["cardTier"], cardPinned=cf["cardPinned"])
    m = meta_from_details(d, is_show)
    kw = keywords_of(d, k, tid)
    m["moods"] = title_tags(d, kw)       # identical to what list items / hover cards get from the meta cache
    meta_store(k, tid, m)
    base["ageRating"], base["descriptors"], base["descriptorsSource"] = m["ageRating"], m["descriptors"], m["descriptorsSource"]
    base["hd"] = True
    if is_show:
        base["seasonsCount"], base["episodesCount"] = m.get("seasonsCount"), m.get("episodesCount")
    base["keywords"] = kw[:6]
    base["moods"] = m["moods"]
    base["tags"] = m["moods"]
    base["originalLanguage"] = LANG_NAMES.get(d.get("original_language") or "", d.get("original_language") or "")
    base["spokenLanguages"] = [x.get("english_name") or x.get("name") for x in d.get("spoken_languages", []) if x.get("english_name") or x.get("name")]
    base["recommendations"] = norm_list((d.get("recommendations") or {}).get("results"), k, 12)
    if not is_show:   # previous / next film in its TMDB collection (TV has no reliable sequel data)
        try:
            base["collection"] = collection_neighbours(d, int(tid))
        except Exception:
            base["collection"] = None
    if is_show:
        base["tmdbSeasons"] = [{"season": s["season_number"], "name": s.get("name"), "episodes": s.get("episode_count")}
                               for s in d.get("seasons", []) if s.get("season_number", 0) > 0]
    return base



def collection_neighbours(d, tid):
    """{name, index, total, prev, next} for a film in a TMDB collection, ordered by release date. Parts with no
    release date (unannounced / not mainline) are skipped; a dated future part is kept with comingYear."""
    bc = d.get("belongs_to_collection")
    if not isinstance(bc, dict) or not bc.get("id"):
        return None
    c = tmdb_cached(f"/collection/{int(bc['id'])}", None, ttl=7 * 86400) or {}
    parts = [x for x in (c.get("parts") or []) if isinstance(x, dict) and x.get("id")]
    parts = [x for x in parts if x.get("release_date") or x.get("id") == tid]
    seen, uniq = set(), []
    for x in parts:
        if x["id"] not in seen:
            seen.add(x["id"])
            uniq.append(x)
    uniq.sort(key=lambda x: (x.get("release_date") or "9999-99-99", x["id"]))
    idx = next((i for i, x in enumerate(uniq) if x["id"] == tid), None)
    if idx is None or len(uniq) < 2:
        return None
    today = time.strftime("%Y-%m-%d")

    def one(x):
        n = norm(dict(x, media_type="movie"), "movie")
        if not n:
            return None
        rd = x.get("release_date") or ""
        if rd > today:
            n["comingYear"] = rd[:4]
        return n
    prev = one(uniq[idx - 1]) if idx > 0 else None
    nxt = one(uniq[idx + 1]) if idx + 1 < len(uniq) else None
    if not prev and not nxt:
        return None
    return {"id": int(bc["id"]), "name": c.get("name") or bc.get("name") or "", "index": idx + 1, "total": len(uniq),
            "prev": prev, "next": nxt}


# ---------------------------------------------------------------- people (cast & crew pages)
def _library_tmdb_index():
    idx = {}
    try:
        for t in scan_library()["titles"]:
            if t.get("tmdbId"):
                idx.setdefault(("show" if t.get("type") == "show" else "movie", int(t["tmdbId"])), t["id"])
    except Exception:
        pass
    return idx


def _age(birthday, deathday=None):
    try:
        b = time.strptime(birthday, "%Y-%m-%d")
        e = time.strptime(deathday, "%Y-%m-%d") if deathday else time.localtime()
        return e.tm_year - b.tm_year - ((e.tm_mon, e.tm_mday) < (b.tm_mon, b.tm_mday))
    except Exception:
        return None


def catalog_person(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        raise ValueError("Unknown person")
    try:
        d = tmdb_cached(f"/person/{pid}", {"append_to_response": "combined_credits,images,external_ids"}, ttl=7 * 86400)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ValueError("We couldn't find that person")
        raise ValueError("The movie database didn't answer - try again in a moment")
    lib = _library_tmdb_index()
    merged = {}
    cc = d.get("combined_credits") or {}
    for c in (cc.get("cast") or []) + (cc.get("crew") or []):
        mt = c.get("media_type")
        if mt not in ("movie", "tv") or not c.get("id"):
            continue
        if mt == "tv" and c.get("character") and re.search(r"\b(self|himself|herself|host|narrator)\b", c.get("character", ""), re.I) \
                and (c.get("episode_count") or 0) <= 2:
            continue   # one-off talk-show appearances clutter the list
        key = (mt, c["id"])
        role = c.get("character") or c.get("job") or ""
        if key in merged:
            m = merged[key]
            if role and role not in m["roles"]:
                m["roles"].append(role)
            if c.get("department") and c["department"] not in m["departments"]:
                m["departments"].append(c["department"])
            continue
        merged[key] = {"raw": c, "roles": [role] if role else [], "departments": [c.get("department") or "Acting"]}
    credits = []
    for (mt, tid), m in merged.items():
        n = norm(m["raw"], mt)
        c = m["raw"]
        if n is None:   # no artwork at all: still list it (the page shows a placeholder)
            date = c.get("release_date") or c.get("first_air_date") or ""
            n = {"id": f"tmdb:{'movie' if mt == 'movie' else 'show'}:{tid}", "tmdbId": tid, "type": "movie" if mt == "movie" else "show",
                 "title": c.get("title") or c.get("name") or "", "year": int(date[:4]) if date[:4].isdigit() else None,
                 "poster": None, "backdrop": None, "rating": round(c.get("vote_average") or 0, 1), "catalog": True,
                 "available": False, **dict(zip(("releaseDate", "released"), release_info(c, mt)))}
        t = n["type"]
        lid = lib.get((t, int(tid)))
        n.update(role=" / ".join(m["roles"][:3]), roles=m["roles"], department=m["departments"][0],
                 departments=m["departments"], inLibrary=bool(lid), popularity=c.get("popularity") or 0,
                 voteCount=c.get("vote_count") or 0, episodeCount=c.get("episode_count"))
        if lid:
            n["libraryId"] = lid
            n["available"] = True
        n.setdefault("cardImage", n.get("backdrop") or n.get("poster"))
        n.setdefault("cardImageKind", "clean" if n.get("backdrop") else "text" if n.get("poster") else None)
        n.setdefault("cardLogo", None)
        n.setdefault("cardNeedsTitle", not n.get("poster"))
        credits.append(n)
    credits.sort(key=lambda x: (-(x.get("year") or 0), x["title"]))
    ranked = sorted(credits, key=lambda x: (-(x.get("voteCount") or 0) * (1 + (x.get("popularity") or 0) / 50.0)))
    known = [x for x in ranked if x.get("released") is not False and (x.get("poster") or x.get("backdrop"))][:8]
    warm_meta([(x["type"], x["tmdbId"]) for x in known if "ageRating" not in x])
    warm_art([(x["type"], x["tmdbId"]) for x in ranked[:40] if x.get("artCached") is False], front=True)
    profiles = (d.get("images") or {}).get("profiles") or []
    photo_path = d.get("profile_path") or (profiles[0].get("file_path") if profiles else None)
    ext = d.get("external_ids") or {}
    links = {}
    if ext.get("imdb_id") or d.get("imdb_id"):
        links["imdb"] = "https://www.imdb.com/name/" + (ext.get("imdb_id") or d.get("imdb_id"))
    for k_, base_ in (("instagram_id", "https://www.instagram.com/"), ("twitter_id", "https://x.com/"),
                      ("wikidata_id", "https://www.wikidata.org/wiki/")):
        if ext.get(k_):
            links[k_.replace("_id", "")] = base_ + ext[k_]
    links["tmdb"] = f"https://www.themoviedb.org/person/{pid}"
    return {"id": pid, "name": d.get("name", ""), "photo": img(photo_path, "w342"), "photoHd": img(photo_path, "h632"),
            "knownFor": d.get("known_for_department") or "", "birthday": d.get("birthday"), "deathday": d.get("deathday"),
            "placeOfBirth": d.get("place_of_birth"), "age": _age(d.get("birthday"), d.get("deathday")) if d.get("birthday") else None,
            "bio": d.get("biography") or "", "alsoKnownAs": (d.get("also_known_as") or [])[:4], "links": links,
            "credits": credits, "knownForCredits": known, "artPending": art_pending()}

VIDEO_TYPE_RANK = {"Trailer": 0, "Teaser": 1, "Clip": 2, "Featurette": 3}   # anything else (Behind the Scenes, Opening Credits...) = 4


def _rank_videos(vids, orig_lang=None):
    """YouTube only; official Trailer > Teaser > Clip > Featurette > other; English, then original language, then any."""
    vids = [v for v in vids if v.get("site") == "YouTube" and v.get("key")]
    lang_rank = lambda v: 0 if v.get("iso_639_1") == "en" else 1 if v.get("iso_639_1") in (None, "", "xx") or v.get("iso_639_1") == orig_lang else 2
    vids.sort(key=lambda v: (VIDEO_TYPE_RANK.get(v.get("type"), 4), not v.get("official"), lang_rank(v), -(v.get("size") or 0)))
    return vids


_hero_cache = {}
_hero_lock = threading.Lock()
_hero_pool = concurrent.futures.ThreadPoolExecutor(max_workers=6)


HERO_FILE = DATA / "hero_cache.json"
_hero_rebuilding = set()


def hero_candidates(page="home", limit=20, _building=False):
    """Popular, released titles that make a good hero: a trailer to play and a hero still (clean backdrop + logo or
    designed key art). Built from this week's trending list for the page's kind, in trending order. Details are
    cached by catalog_details, so after the first build this is instant; a cold build returns whatever finished
    within a few seconds and keeps warming the rest for next time. Cached in memory for 30 minutes per page."""
    page = page if page in ("home", "movies", "shows") else "home"
    now = time.time()
    with _hero_lock:
        c = _hero_cache.get(page)
        if c is None:   # after a restart: last run's list from disk (shown at once, rebuilt in the background)
            d = read_json(HERO_FILE).get(page) if HERO_FILE.exists() else None
            if isinstance(d, dict) and d.get("items") and d.get("lang") == TMDB_LANG:
                c = _hero_cache[page] = {"at": float(d.get("at") or 0), "items": d["items"]}
        if c and c["items"]:
            if now - c["at"] < 1800:
                return c["items"]
            if not _building and now - c["at"] < 14 * 86400:
                if page not in _hero_rebuilding and net_online():
                    _hero_rebuilding.add(page)

                    def rebuild():
                        try:
                            hero_candidates(page, limit, _building=True)
                        except Exception:
                            pass
                        finally:
                            _hero_rebuilding.discard(page)
                    threading.Thread(target=rebuild, daemon=True, name="hero-rebuild").start()
                return c["items"]
    path = {"movies": "/trending/movie/week", "shows": "/trending/tv/week"}.get(page, "/trending/all/week")
    kind = {"movies": "movie", "shows": "tv"}.get(page)
    pool = []
    for pg in (1, 2):
        try:
            pool += norm_list(tmdb_cached(path, {"page": pg} if pg > 1 else {}).get("results"), kind, 40)
        except Offline:
            break
    seen, ranked = set(), []
    for x in pool:   # TMDB trending order is already "most popular this week first"
        if x["id"] in seen or x.get("released") is False or not x.get("backdrop"):
            continue
        seen.add(x["id"])
        ranked.append(x)
    ranked = ranked[:limit + 10]

    def check(x):
        d = catalog_details("show" if x["type"] == "show" else "movie", x["tmdbId"])   # "show", not "tv": catalog_details treats anything else as a film
        if not d.get("trailers") or not d.get("heroImage") or d.get("released") is False:
            return None
        out = dict(x)
        for k in ("trailers", "trailer", "heroImage", "heroImageHd", "heroKind", "heroLogo", "logo", "tags", "ageRating"):
            if d.get(k) is not None:
                out[k] = d[k]
        return out
    futs = [_hero_pool.submit(check, x) for x in ranked]
    done, _ = concurrent.futures.wait(futs, timeout=60.0 if _building else 4.0)
    items = []
    for f in futs:   # keep popularity order
        if f in done:
            try:
                r = f.result()
            except Exception:
                r = None
            if r:
                items.append(r)
    items = items[:limit]
    with _hero_lock:
        if len(done) == len(futs) or not (_hero_cache.get(page) or {}).get("items"):
            _hero_cache[page] = {"at": now if len(done) == len(futs) else now - 1500, "items": items}
            if items and len(done) == len(futs):
                try:
                    allp = read_json(HERO_FILE) if HERO_FILE.exists() else {}
                    allp = allp if isinstance(allp, dict) else {}
                    allp[page] = {"at": now, "lang": TMDB_LANG, "items": items}
                    write_json(HERO_FILE, allp)
                except Exception:
                    pass
    return items


def trailer_candidates(k, tid, d=None):
    """Up to 6 YouTube keys, best first. The front end tries the next key when YouTube refuses to embed one
    (errors 101/150). Shows with no videos of their own fall back to their latest season's videos."""
    d = d or {}
    orig = d.get("original_language")
    pool = list((d.get("videos") or {}).get("results", []))

    def fetch(path, langs):
        try:
            params = {"include_video_language": langs} if langs else {"language": ""}
            return tmdb_cached(path, params, ttl=3 * 86400).get("results", [])
        except (Offline, NoKey, ValueError, urllib.error.HTTPError, OSError):
            return []
    if len(_rank_videos(pool, orig)) < 3:
        vp = {"include_video_language": ",".join(x for x in ("en", "null", orig) if x)}
        if _rank_videos(pool, orig) and not tmdb_cache_has(f"/{k}/{tid}/videos", vp):
            # one or two trailers are enough to open the details window now; the wider list is fetched for next time
            tmdb_prefetch(f"/{k}/{tid}/videos", vp)
        else:
            pool += fetch(f"/{k}/{tid}/videos", vp["include_video_language"])
    if not _rank_videos(pool, orig):
        pool += fetch(f"/{k}/{tid}/videos", "")            # any language at all
    if not _rank_videos(pool, orig) and k == "tv":
        seasons = [x.get("season_number", 0) for x in d.get("seasons", []) if x.get("season_number", 0) > 0]
        for sn in ([max(seasons)] if seasons else []) + ([1] if 1 not in seasons[-1:] else []):
            pool += fetch(f"/tv/{tid}/season/{sn}/videos", ",".join(x for x in ("en", "null", orig) if x))
            if _rank_videos(pool, orig):
                break
    out = []
    for v in _rank_videos(pool, orig):
        if v["key"] not in out:
            out.append(v["key"])
    return out[:6]


# ---- image brightness (so heroes/cards avoid near-black stills). Measured on TMDB's w300 version with PIL when
# installed, else ffmpeg (scaled to 8x8 grey); cached in data/lum.json by TMDB file path. No backend = vote ranking only.
LUM_FILE = DATA / "lum.json"
_lum = {"map": None, "lock": threading.Lock(), "dirty": 0, "queued": set()}
_lum_pool = concurrent.futures.ThreadPoolExecutor(max_workers=3)
try:
    from PIL import Image as _PILImage   # optional
except Exception:
    _PILImage = None


def lum_map():
    if _lum["map"] is None:
        with _lum["lock"]:
            if _lum["map"] is None:
                _lum["map"] = (read_json(LUM_FILE) or {}) if LUM_FILE.exists() else {}
    return _lum["map"]


def lum_backend():
    return "pil" if _PILImage else "ffmpeg" if FFMPEG else None


def _lum_store(fp, v):
    m = lum_map()
    with _lum["lock"]:
        m[fp] = v
        _lum["dirty"] += 1
        if _lum["dirty"] >= 5 or not _lum["queued"] - {fp}:
            _lum["dirty"] = 0
            try:
                DATA.mkdir(parents=True, exist_ok=True)
                write_json(LUM_FILE, dict(m))
            except Exception:
                pass


def measure_lum(fp):
    """Average brightness 0..1 of a TMDB image path (e.g. "/abc.jpg"); None if it couldn't be measured right now."""
    m = lum_map()
    if fp in m:
        return m[fp]
    if not lum_backend() or not net_online():
        return None
    try:
        with urllib.request.urlopen(urllib.request.Request(img(fp, "w300"), headers={"User-Agent": BRAND}),
                                    timeout=4, context=ssl_context()) as r:
            data = r.read(2_000_000)
    except Exception:
        return None
    v = -1
    try:
        if _PILImage:
            import io
            from PIL import ImageStat
            im = _PILImage.open(io.BytesIO(data)).convert("L")
            im.thumbnail((64, 64))
            v = round(ImageStat.Stat(im).mean[0] / 255, 3)
        else:
            out = subprocess.run([FFMPEG, "-v", "error", "-f", "image2pipe", "-i", "pipe:0", "-vf", "scale=8:8:flags=area",
                                  "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1"],
                                 input=data, capture_output=True, timeout=8).stdout
            if out:
                v = round(sum(out) / len(out) / 255, 3)
    except Exception:
        v = -1        # undecodable: remember, don't retry
    _lum_store(fp, v)
    return v


def want_lum(paths, art_key=None):
    """Measure unknown paths in the background; when done, drop the memo for art_key so the next pick uses them."""
    if not paths or not lum_backend() or not net_online():
        return
    m = lum_map()
    todo = [fp for fp in paths if fp not in m and fp not in _lum["queued"]]
    if not todo:
        return
    def job(fp):
        try:
            measure_lum(fp)
        finally:
            _lum["queued"].discard(fp)
            if art_key:
                _art_mem.pop(art_key, None)
    for fp in todo:
        _lum["queued"].add(fp)
        _lum_pool.submit(job, fp)


def measure_now(paths, budget=1.5):
    """Measure up to a few paths in parallel, waiting at most `budget` seconds (used by details)."""
    m = lum_map()
    todo = [fp for fp in paths if fp not in m][:4]
    if not todo or not lum_backend() or not net_online():
        return
    futs = [_lum_pool.submit(measure_lum, fp) for fp in todo]
    concurrent.futures.wait(futs, timeout=budget)


DARK, DIM = 0.12, 0.2


def _shape(b):
    ar = b.get("aspect_ratio") or ((b.get("width") or 16) / (b.get("height") or 9))
    return 0 if abs(ar - 16 / 9) < 0.03 else 1 if 1.6 <= ar <= 1.9 else 2


def _dark(b, strict=False):
    v = lum_map().get(b.get("file_path"))
    if v is None or v < 0:
        return 0
    if v < DARK:
        return 2
    return 1 if strict and v < DIM else 0


def pick_art(images):
    """Best English title-treatment logo, best text-free backdrop (to lay the logo over), best English backdrop
    with the title baked in (for when there's no logo), the hero still and a ranked list of clean backdrops.
    Every image comes with a *Kind: "clean" (no text in the picture) or "text" (title/words baked in)."""
    out = {"logo": None, "backdrop": None, "backdropText": None, "poster": None, "hero": None, "heroHd": None,
           "backdrops": [], "_lumWant": []}
    best = lambda lst: sorted(lst, key=lambda x: (-(x.get("vote_average") or 0), -(x.get("vote_count") or 0), -(x.get("width") or 0)))

    def still_rank(b):
        # card thumbnails: true 16:9 stills first (very wide = letterboxed bars, narrow = cropped), not near-black
        # (when brightness is known), sharp enough, then the community's votes.
        small = (b.get("width") or 1920) < 1280
        return (_shape(b), _dark(b), small, -round(b.get("vote_average") or 0, 1), -(b.get("vote_count") or 0), -(b.get("width") or 0))

    def hero_rank(b):
        # hero: avoids dark and dim stills more strongly than cards do
        small = (b.get("width") or 1920) < 1280
        return (_shape(b), _dark(b, True), small, -round(b.get("vote_average") or 0, 1), -(b.get("vote_count") or 0))
    logos = [l for l in images.get("logos", []) if l.get("file_path")]
    en = [l for l in logos if l.get("iso_639_1") == "en"] or [l for l in logos if l.get("iso_639_1") in (None, "")]
    if en:
        en.sort(key=lambda l: (not l["file_path"].lower().endswith((".png", ".svg")), -(l.get("vote_average") or 0), -(l.get("width") or 0)))
        out["logo"] = img(en[0]["file_path"], "w500")
    backs = [b for b in images.get("backdrops", []) if b.get("file_path")]
    clean_all = [b for b in backs if b.get("iso_639_1") is None or b.get("iso_639_1") in ("", "xx")]
    # brightness is wanted for the top few by shape/votes (unknown brightness never demotes an image)
    out["_lumWant"] = [b["file_path"] for b in sorted(clean_all, key=lambda b: (_shape(b), -(b.get("vote_average") or 0)))[:4]]
    clean = sorted(clean_all, key=still_rank)
    # key art: a backdrop with the title designed in (tagged with a language). English first, then any other
    # language TMDB returned (original language when asked for); sharp (>=1280 wide) first, then votes.
    def text_rank(b):
        return (b.get("iso_639_1") != "en", (b.get("width") or 0) < 1280, _shape(b),
                -round(b.get("vote_average") or 0, 2), -(b.get("vote_count") or 0), -(b.get("width") or 0))
    text = sorted([b for b in backs if b.get("iso_639_1") not in (None, "", "xx")], key=text_rank)
    if clean:
        out["backdrop"] = img(clean[0]["file_path"], "w1280")
        out["clean"] = img(clean[0]["file_path"], "w780")          # older field names, kept for compatibility
        out["cleanLarge"] = out["backdrop"]
        hero = sorted(clean_all, key=hero_rank)
        out["hero"] = img(hero[0]["file_path"], "w1280")
        out["heroHd"] = img(hero[0]["file_path"], "original")
        out["backdrops"] = [img(b["file_path"], "w1280") for b in hero[:5]]
    if text:
        out["backdropText"] = img(text[0]["file_path"], "w1280")
        out["backdropTextCard"] = img(text[0]["file_path"], "w780")
        t0 = text[0]
        out["backdropTextTier"] = (40 if t0.get("iso_639_1") == "en" else 34) + (0 if (t0.get("width") or 0) >= 1280 else -3)
    posters = [x for x in images.get("posters", []) if x.get("file_path")]
    pen = best([x for x in posters if x.get("iso_639_1") == "en"]) or best([x for x in posters if not x.get("iso_639_1")]) or best(posters)
    if pen:
        out["poster"] = img(pen[0]["file_path"], "w500")
        out["posterKind"] = "clean" if not pen[0].get("iso_639_1") else "text"
    return out


ART_PARAMS = {"include_image_language": "en,null", "language": ""}
_art_mem = {}


def _art_path(k, tid):
    raw = f"/{k}/{int(tid)}/images" + json.dumps(ART_PARAMS, sort_keys=True) + TMDB_LANG
    return CACHE_DIR / (hashlib.sha1(raw.encode()).hexdigest() + ".json")


_art_inflight = {}
_art_inflight_lock = threading.Lock()


def title_art(kind, tid):
    """{logo, backdrop, backdropText} for a TMDB title (disk-cached 14 days). Lookups for the same title that overlap
    (the warm-up, a card on screen asking again) share one piece of work instead of repeating the calls."""
    key = ("tv" if kind in ("show", "tv") else "movie", int(tid))
    with _art_inflight_lock:
        ev = _art_inflight.get(key)
        mine = ev is None
        if mine:
            ev = _art_inflight[key] = {"done": threading.Event(), "val": {}}
    if not mine:
        ev["done"].wait(30)
        return ev["val"]
    try:
        ev["val"] = _title_art(kind, tid)
        return ev["val"]
    finally:
        ev["done"].set()
        with _art_inflight_lock:
            _art_inflight.pop(key, None)


def _title_art(kind, tid):
    k = "tv" if kind in ("show", "tv") else "movie"
    try:
        im = tmdb_cached(f"/{k}/{int(tid)}/images", ART_PARAMS, ttl=14 * 86400)
    except (Offline, NoKey, ValueError, urllib.error.HTTPError, OSError):
        return {}
    a = pick_art(im)
    if fanart_on():
        a.update(fanart_art(k, tid))
    a.update({x: v for x, v in fanart_any(k, tid).items() if not a.get(x)})
    _art_mem[f"{k}:{int(tid)}"] = a
    want_lum(a.get("_lumWant"), f"{k}:{int(tid)}")
    return a


def cached_art(kind, tid, need_fanart=True):
    """Art from the cache only - never touches the network (used while scanning the library)."""
    k = "tv" if kind in ("show", "tv") else "movie"
    key = f"{k}:{int(tid)}"
    if key in _art_mem:
        return _art_mem[key]
    f = _art_path(k, tid)
    a = pick_art(read_json(f) or {}) if f.exists() else None
    if a is not None and fanart_on():
        fa = fanart_cached(k, tid)
        if fa is None:
            if need_fanart:
                return None    # TMDB art cached but fanart.tv not looked up (recently) yet
            fa = fanart_any(k, tid)
        a.update(fa)
    elif a is not None:
        a.update(fanart_any(k, tid))
    if a is not None:
        _art_mem[key] = a
        want_lum(a.get("_lumWant"), key)
    return a


ART_FIELDS = ("logo", "backdrop", "backdropText", "poster", "thumb", "logoHd")


def art_entry(a):
    """Public shape of one title's art (see API_NOTES.md). *Kind = "clean" (no words in the image) | "text"."""
    a = a or {}
    out = {f: a.get(f) for f in ART_FIELDS[:4]}
    out["backdropKind"] = "clean" if a.get("backdrop") else None
    out["backdropTextKind"] = "text" if a.get("backdropText") else None
    out["posterKind"] = a.get("posterKind") if a.get("poster") else None
    out["heroImage"], out["heroImageHd"] = a.get("hero"), a.get("heroHd")
    out["heroKind"] = "clean" if a.get("hero") else "text" if a.get("backdropText") else None
    out["backdrops"] = a.get("backdrops") or []
    if fanart_on() or a.get("thumb") or a.get("logoHd"):
        out["thumb"], out["logoHd"] = a.get("thumb"), a.get("logoHd")
        out["thumbKind"] = "text" if a.get("thumb") else None
    return out


# ---- stable card art: one persisted choice per TMDB title (data/artchoice.json). Once a picture is chosen it is
# never swapped for a worse one (cache refreshes, fanart key removed, library vs catalogue code paths...). Only a
# strictly better tier replaces it; a picture the host picks ("pinned") always wins until reset.
ART_CHOICE = DATA / "artchoice.json"
_ac = {"d": None, "lock": threading.Lock()}
CARD_FIELDS = ("cardImage", "cardImageHd", "cardImageKind", "cardLogo", "cardNeedsTitle")
TIER_PINNED, TIER_FANART, TIER_CLEAN_LOGO, TIER_CLEAN = 100, 50, 30, 20


def art_choice_key(kind, tid):
    try:
        return f"{'tv' if kind in ('show', 'tv') else 'movie'}:{int(tid)}" if tid else None
    except (TypeError, ValueError):
        return None


def _ac_data():
    with _ac["lock"]:
        if _ac["d"] is None:
            d = read_json(ART_CHOICE) if ART_CHOICE.exists() else {}
            _ac["d"] = d if isinstance(d, dict) else {}
        return _ac["d"]


def _ac_save():
    with _ac["lock"]:
        snap = dict(_ac["d"] or {})
    try:
        write_json(ART_CHOICE, snap)
    except OSError:
        pass


def _card_tier(c, a):
    kind, url = c.get("cardImageKind"), c.get("cardImage") or ""
    if not url:
        return 0
    if kind == "text":
        if "fanart" in url or (a or {}).get("thumb") == url:
            return TIER_FANART
        return int((a or {}).get("backdropTextTier") or 38)
    if kind == "clean":
        return TIER_CLEAN_LOGO if c.get("cardLogo") else TIER_CLEAN
    return 10   # frames grabbed from the file / unknown local pictures (not persisted)


def stable_card(key, c, a):
    """Applies the persisted choice to card fields `c` (in place). Adds cardTier / cardPinned."""
    tier = _card_tier(c, a)
    if not key:
        c.update(cardTier=tier, cardPinned=False)
        return c
    d = _ac_data()
    rec = d.get(key)
    if rec and rec.get("cardImage") and (rec.get("pinned") or int(rec.get("tier") or 0) >= tier):
        c.update({x: rec.get(x) for x in CARD_FIELDS})
        c.update(cardTier=int(rec.get("tier") or 0), cardPinned=bool(rec.get("pinned")))
        return c
    c.update(cardTier=tier, cardPinned=False)
    if tier >= TIER_CLEAN and c.get("cardImage") and str(c["cardImage"]).startswith("http"):
        with _ac["lock"]:
            d[key] = dict({x: c.get(x) for x in CARD_FIELDS}, tier=tier, pinned=False, t=int(time.time()))
        _ac_save()
    return c


def _art_url_ok(u):
    """Only TMDB / fanart.tv image URLs (the same hosts the candidates come from) can be pinned."""
    u = str(u or "")
    bases = ("https://image.tmdb.org/", "https://assets.fanart.tv/", TMDB_IMG, FANART_ASSETS)
    return any(b and u.startswith(b) for b in bases) and len(u) < 600 and not any(c in u for c in "\"'<> ")


def pin_card_art(body):
    """Host picks a picture for a title's cards: {key, url, urlHd?, kind: text|clean, logo?} or {key, reset: true}."""
    key = art_choice_key(*(str(body.get("key", "")).split(":", 1) + [None])[:2]) if ":" in str(body.get("key", "")) else None
    if not key:
        raise ValueError("Unknown title")
    d = _ac_data()
    if body.get("reset"):
        with _ac["lock"]:
            d.pop(key, None)
        _ac_save()
        _art_mem.pop(key, None)
        return {"ok": True, "reset": True}
    url = str(body.get("url") or "")
    if not _art_url_ok(url):
        raise ValueError("Pick one of the suggested pictures")
    hd = str(body.get("urlHd") or url)
    if not _art_url_ok(hd):
        hd = url
    kind = "text" if body.get("kind") == "text" else "clean"
    logo = str(body.get("logo") or "") or None
    if logo and not _art_url_ok(logo):
        logo = None
    rec = {"cardImage": url, "cardImageHd": hd, "cardImageKind": kind, "cardLogo": logo if kind == "clean" else None,
           "cardNeedsTitle": kind == "clean" and not logo, "tier": TIER_PINNED, "pinned": True, "t": int(time.time())}
    with _ac["lock"]:
        d[key] = rec
    _ac_save()
    return {"ok": True, "choice": {x: rec[x] for x in CARD_FIELDS}}


def art_candidates(key):
    """Every picture that could be a title's card, for the host's artwork picker."""
    key = art_choice_key(*(str(key).split(":", 1) + [None])[:2]) if ":" in str(key) else None
    if not key:
        raise ValueError("Unknown title")
    k, tid = key.split(":")
    out, seen = [], set()

    def add(url, hd, kind, source, label, w=None, h=None, votes=None, lang=None):
        if url and url not in seen:
            seen.add(url)
            out.append({"url": url, "urlHd": hd or url, "kind": kind, "source": source, "label": label,
                        "width": w, "height": h, "votes": votes, "lang": lang})
    try:
        im = tmdb_cached(f"/{k}/{int(tid)}/images", ART_PARAMS, ttl=14 * 86400)
    except Exception:
        im = None
    if im is None:
        f = _art_path(k, tid)
        im = read_json(f) if f.exists() else {}
    a = pick_art(im or {})
    logo = a.get("logo")
    fa_raw = {}
    f = _fanart_file(k, tid)
    if fanart_on() and net_online():
        try:
            fanart_art(k, tid)
        except Exception:
            pass
    if f.exists():
        fa_raw = read_json(f) or {}
    for x in (fa_raw.get("moviethumb" if k == "movie" else "tvthumb") or [])[:24]:
        if isinstance(x, dict) and x.get("url"):
            u = _fanart_url(x["url"])
            add(u, u, "text", "fanart", "fanart.tv thumbnail", 1000, 562, int(x.get("likes") or 0), x.get("lang"))
    backs = [b for b in (im or {}).get("backdrops", []) if b.get("file_path")]
    rank = lambda b: (-(b.get("vote_average") or 0), -(b.get("vote_count") or 0), -(b.get("width") or 0))
    for b in sorted([b for b in backs if b.get("iso_639_1") not in (None, "", "xx")], key=rank)[:24]:
        add(img(b["file_path"], "w780"), img(b["file_path"], "w1280"), "text", "tmdb-keyart",
            "Key art" + (f" ({b['iso_639_1']})" if b.get("iso_639_1") != "en" else ""),
            b.get("width"), b.get("height"), b.get("vote_count"), b.get("iso_639_1"))
    for b in sorted([b for b in backs if b.get("iso_639_1") in (None, "", "xx")], key=rank)[:24]:
        add(img(b["file_path"], "w780"), img(b["file_path"], "w1280"), "clean", "tmdb-backdrop",
            "Still + logo" if logo else "Still", b.get("width"), b.get("height"), b.get("vote_count"), None)
    rec = _ac_data().get(key) or {}
    return {"key": key, "logo": logo, "candidates": out,
            "current": {x: rec.get(x) for x in CARD_FIELDS} if rec else None, "pinned": bool(rec.get("pinned"))}


def card_fields(a, local=None, key=None):
    """The server's recommended card + hero picture for a title.
    Card order: fanart thumb (designed, title baked in) > TMDB key art (backdrop with the title designed in,
    English first) > clean backdrop + logo > clean backdrop alone (needs a drawn title) > local art.
    cardImage is sized for cards (w780), cardImageHd for hover cards / 2x screens (w1280).
    `local` = the library title (its own logo/backdrop/poster/episode thumbs).
    cardNeedsTitle is true only when nothing in the picture or logo shows the title, i.e. the page should draw
    the white text title. A text (key-art) image never gets a logo laid over it (cardLogo None)."""
    a = a or {}
    local = local or {}
    logo = local.get("logo") or a.get("logoHd") or a.get("logo")
    c = {"cardImage": None, "cardImageHd": None, "cardImageKind": None, "cardLogo": None, "cardNeedsTitle": True,
         "heroImage": None, "heroImageHd": None, "heroKind": None, "heroLogo": logo}
    if a.get("thumb"):
        c.update(cardImage=a["thumb"], cardImageHd=a["thumb"], cardImageKind="text", cardNeedsTitle=False)
    elif a.get("backdropText"):
        c.update(cardImage=a.get("backdropTextCard") or a["backdropText"], cardImageHd=a["backdropText"],
                 cardImageKind="text", cardNeedsTitle=False)
    elif a.get("backdrop") and logo:
        c.update(cardImage=a.get("clean") or a["backdrop"], cardImageHd=a["backdrop"], cardImageKind="clean",
                 cardLogo=logo, cardNeedsTitle=False)
    elif a.get("backdrop"):
        c.update(cardImage=a.get("clean") or a["backdrop"], cardImageHd=a["backdrop"], cardImageKind="clean")
    else:
        lb = local.get("backdrop")
        if not lb and local.get("type") == "show":
            lb = next((e.get("thumb") for e in local.get("episodes") or [] if e.get("thumb")), None)
        if lb:
            # a frame grabbed from the video has no title in it; a backdrop image file in the folder is unknown
            kind = "frame" if str(lb).startswith("/api/thumb") or "epthumb" in str(lb) else "unknown"
            c.update(cardImage=lb, cardImageHd=lb, cardImageKind=kind, cardLogo=local.get("logo"),
                     cardNeedsTitle=not local.get("logo"))
    stable_card(key, c, a)
    if a.get("hero"):
        c.update(heroImage=a["hero"], heroImageHd=a.get("heroHd"), heroKind="clean")
    elif a.get("backdropText"):
        c.update(heroImage=a["backdropText"], heroImageHd=a["backdropText"], heroKind="text", heroLogo=None)
    elif local.get("backdrop"):
        c.update(heroImage=local["backdrop"], heroImageHd=local["backdrop"],
                 heroKind="frame" if str(local["backdrop"]).startswith("/api/thumb") else "unknown")
    return c


# ---- library art warming: after a scan, titles with a tmdbId whose art isn't cached are fetched in the background
# (6 at a time, ~10 requests/s, skipped offline / without a TMDB key) so the next /api/library carries their art.
_warm = {"tried": {}, "running": False, "lock": threading.Lock(), "pending": 0}


def warm_library_art(titles):
    """Non-blocking. Returns how many titles are still waiting for art."""
    if not net_online() or not clean_key(load_config().get("tmdb_api_key", "")):
        return 0
    now = time.time()
    todo = []
    for t in titles:
        if not t.get("tmdbId"):
            continue
        key = ("show" if t["type"] == "show" else "movie", int(t["tmdbId"]))
        if cached_art(*key) is None and now - _warm["tried"].get(key, 0) > 600:
            todo.append(key)
    todo = list(dict.fromkeys(todo))
    with _warm["lock"]:
        if _warm["running"]:
            return _warm["pending"] or len(todo)
        if not todo:
            return 0
        _warm["running"], _warm["pending"] = True, len(todo)

    def run():
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                futs = []
                for key in todo:
                    if not net_online():
                        break
                    _warm["tried"][key] = time.time()
                    f = ex.submit(title_art, *key)
                    f.add_done_callback(lambda _f: _warm.__setitem__("pending", max(0, _warm["pending"] - 1)))
                    futs.append(f)
                    time.sleep(0.1)
                concurrent.futures.wait(futs, timeout=120)
        finally:
            with _warm["lock"]:
                _warm["running"], _warm["pending"] = False, 0
    threading.Thread(target=run, daemon=True, name="art-warm").start()
    return len(todo)


def library_art(t):
    """Fields added to a library title from the art cache (no network)."""
    out = {}
    a = None
    if t.get("tmdbId"):
        kind = "show" if t["type"] == "show" else "movie"
        a = cached_art(kind, t["tmdbId"]) or cached_art(kind, t["tmdbId"], need_fanart=False)
    if a:
        e = art_entry(a)
        out.update(tmdbLogo=a.get("logo"), art=e, backdropText=a.get("backdropText"), tmdbPoster=a.get("poster"),
                   backdropKind=e["backdropKind"], backdropTextKind=e["backdropTextKind"], backdrops=e["backdrops"])
        if a.get("backdrop"):
            out["backdropClean"] = a["backdrop"]
        if not t.get("logo") and a.get("logo"):
            out["logo"] = a["logo"]
        if not t.get("poster") and a.get("poster"):
            out["poster"] = a["poster"]
        if fanart_on() or a.get("thumb"):
            out.update(thumb=a.get("thumb"), logoHd=a.get("logoHd"), thumbKind=e.get("thumbKind"))
    out.update(card_fields(a, t, key=art_choice_key(t.get("type"), t.get("tmdbId"))))
    out["artCached"] = bool(a)
    out.update(library_meta(t))
    return out


def library_meta(t):
    """ageRating / descriptors / runtime / seasonsCount / episodesCount / hd for a library title."""
    is_show = t["type"] == "show"
    out = meta_fields(t["type"], t["tmdbId"]) if t.get("tmdbId") else {}
    if not out.get("ageRating") and t.get("maturity"):      # the title's own certificate (info.json, usually GB)
        c = cert_norm(t["maturity"], "GB", is_show) or cert_norm(t["maturity"], "US", is_show)
        out["ageRating"] = {"cert": c, "system": "GB", "source": "library", "original": t["maturity"]} if c else out.get("ageRating")
    out.setdefault("ageRating", None)
    out.setdefault("descriptors", [])
    if "tags" not in out:
        if t.get("tmdbId"):
            out["tagsPending"] = True        # warmed in the background with the rest of the meta
        else:                                # not linked to TMDB: genres are all we'll ever have, so no flicker
            out["tags"] = moods_for([], t.get("genres") or [])
    if is_show:
        eps = t.get("episodes") or []
        if eps:   # what's actually in the folder
            out["localSeasonsCount"] = len({e.get("season") for e in eps})
            out["localEpisodesCount"] = len(eps)
            out.setdefault("seasonsCount", out["localSeasonsCount"])
            out.setdefault("episodesCount", out["localEpisodesCount"])
    elif t.get("runtime"):
        out["runtime"] = t["runtime"]
    out["hd"] = library_hd(t)
    return out


_hd_queue = {"busy": set(), "pool": concurrent.futures.ThreadPoolExecutor(max_workers=2)}


def library_hd(t):
    """True when the (first) video is >= 720p per ffprobe, False when smaller, None when not probed yet.
    Probe results are cached; unprobed files in local (non-remote) folders are probed in the background."""
    vp = t.get("videoPath") or next((e.get("videoPath") for e in t.get("episodes") or [] if e.get("videoPath")), None)
    if not vp or not FFPROBE:
        return None
    try:
        f = lib_path(vp)
        key = _file_key(f)
    except Exception:
        return None
    d = _probe_mem.get(key)
    if d is None:
        cf = PROBE_DIR / (key + ".json")
        d = read_json(cf) if cf.exists() else None
        if d:
            _probe_mem[key] = d
    if d is None:
        root = root_of_rel(vp) or {}
        if not root.get("remote") and vp not in _hd_queue["busy"]:
            _hd_queue["busy"].add(vp)
            def job(f=f, vp=vp):
                try:
                    probe(f)
                except Exception:
                    pass
            _hd_queue["pool"].submit(job)
        return None
    v = d.get("video") or {}
    if not v.get("height"):
        return None
    return (v.get("height") or 0) >= 700 or (v.get("width") or 0) >= 1270


# ---- fanart.tv (optional, personal API key). v3 API: /v3/movies/{tmdb or imdb id}, /v3/tv/{tvdb id};
# key as ?api_key=; images under https://assets.fanart.tv/fanart/... (some responses carry a bare file name).
FANART_BASE = os.environ.get("FANART_BASE", "https://webservice.fanart.tv/v3")
FANART_ASSETS = "https://assets.fanart.tv/fanart/"
FANART_DIR = DATA / "fanart_cache"


def fanart_key():
    """The project API key (required by fanart.tv for every request). Personal keys go in fanart_client_key."""
    return clean_key(load_config().get("fanart_api_key", ""))


def fanart_on():
    return bool(fanart_key() or fanart_client_key())


def fanart_client_key():
    return clean_key(load_config().get("fanart_client_key", ""))


def fanart_get(path, key=None, timeout=4, client_key=None):
    """Raw fanart.tv JSON. `key` = project key (api_key), `client_key` = personal key (client_key; optional,
    gives images approved after ~48 h instead of 7 days). Returns {} on 404 (no art). Raises on other errors."""
    key = fanart_key() if key is None else key
    client_key = fanart_client_key() if client_key is None else client_key
    params = {}
    if key:
        params["api_key"] = key
    if client_key:
        params["client_key"] = client_key
    url = FANART_BASE + path + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": BRAND, "Accept": "application/json"}),
                                    timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {}
        raise


def _fanart_url(u):
    if not u:
        return None
    return u if u.startswith("http") else FANART_ASSETS + u.lstrip("/")


def pick_fanart(data, k):
    """{thumb, logoHd}: best English (or no-language) landscape thumb with the title on it, and HD clear logo."""
    def best(field):
        lst = [x for x in (data or {}).get(field) or [] if isinstance(x, dict) and x.get("url")]
        lang = lambda x: 0 if x.get("lang") == "en" else 1 if x.get("lang") in ("", "00", None) else 2
        lst = [x for x in lst if lang(x) < 2]
        lst.sort(key=lambda x: (lang(x), -int(x.get("likes") or 0)))
        return _fanart_url(lst[0]["url"]) if lst else None
    if k == "movie":
        return {"thumb": best("moviethumb"), "logoHd": best("hdmovielogo")}
    return {"thumb": best("tvthumb"), "logoHd": best("hdtvlogo")}


def _fanart_file(k, tid):
    return FANART_DIR / f"{k}_{int(tid)}.json"


def fanart_cached(k, tid):
    f = _fanart_file(k, tid)
    if f.exists() and time.time() - f.stat().st_mtime < 14 * 86400:
        return pick_fanart(read_json(f) or {}, k)
    return None


def fanart_any(k, tid):
    """fanart.tv picks from the disk cache whatever its age, and even when no key is set any more: the image files are
    public, so a thumbnail found once keeps being used (no downgrade when a key is removed or the cache gets old)."""
    f = _fanart_file(k, tid)
    if not f.exists():
        return {}
    try:
        return {x: v for x, v in pick_fanart(read_json(f) or {}, k).items() if v}
    except Exception:
        return {}


def fanart_art(k, tid):
    """fanart.tv art for a TMDB title, cached 14 days. Skipped (empty) when offline or on any error."""
    hit = fanart_cached(k, tid)
    if hit is not None:
        return hit
    f = _fanart_file(k, tid)
    if not net_online():
        return pick_fanart(read_json(f) or {}, k) if f.exists() else {}
    try:
        if k == "movie":
            data = fanart_get(f"/movies/{int(tid)}")
        else:
            ext = tmdb_cached(f"/tv/{int(tid)}/external_ids", {}, ttl=30 * 86400)
            data = fanart_get(f"/tv/{int(ext['tvdb_id'])}") if ext.get("tvdb_id") else {}
    except Exception:
        return pick_fanart(read_json(f) or {}, k) if f.exists() else {}    # rate limited / bad key / timeout: try again later
    FANART_DIR.mkdir(parents=True, exist_ok=True)
    write_json(f, data if isinstance(data, dict) else {})
    return pick_fanart(data, k)


def _fanart_try(api_key, client_key):
    """One test request (The Matrix). -> "ok" | "invalid" | "error:<code>" | "unreachable"."""
    try:
        fanart_get("/movies/603", key=api_key, client_key=client_key, timeout=6)
        return "ok"
    except urllib.error.HTTPError as e:
        return "invalid" if e.code in (401, 403) else f"error:{e.code}"
    except Exception:
        return "unreachable"


def save_fanart_config(body):
    """Body {apiKey, clientKey} (older {key} = apiKey). fanart.tv has two key kinds: a project key (api_key, required)
    and a personal key (client_key, optional extra). People often paste a personal key alone, so each key is tested and,
    if needed, tried in the other role. Saves only keys that work. Both empty = turn fanart.tv off."""
    raw_api = body.get("apiKey", body.get("key", body.get("fanart_api_key")))
    raw_client = body.get("clientKey", body.get("fanart_client_key"))
    cfg = load_config()
    api = clean_key(str(raw_api)) if raw_api is not None else clean_key(cfg.get("fanart_api_key", ""))
    client = clean_key(str(raw_client)) if raw_client is not None else clean_key(cfg.get("fanart_client_key", ""))
    if not api and not client:
        cfg.pop("fanart_api_key", None)
        cfg.pop("fanart_client_key", None)
        save_config(cfg)
        _art_mem.clear()
        return {"ok": True, "fanart": False, "test": {"result": "removed"}}
    test = {"apiKey": None, "clientKey": None, "swapped": False}
    if api:
        test["apiKey"] = _fanart_try(api, "")
        if test["apiKey"] == "invalid" and not client and _fanart_try("", api) == "ok":
            # it's a personal key pasted into the project field and fanart.tv accepts client_key alone
            api, client, test = "", api, {"apiKey": None, "clientKey": "ok", "swapped": True}
    if client and test["clientKey"] is None:
        if api and test["apiKey"] == "ok":
            test["clientKey"] = _fanart_try(api, client)
        else:
            test["clientKey"] = _fanart_try("", client)
            if test["clientKey"] == "invalid" and not api and _fanart_try(client, "") == "ok":
                api, client, test = client, "", {"apiKey": "ok", "clientKey": None, "swapped": True}   # was actually a project key
    if any(str(v).startswith(("error", "unreachable")) for v in (test["apiKey"], test["clientKey"]) if v):
        msg = "Couldn't reach fanart.tv - check your connection" if "unreachable" in (test["apiKey"], test["clientKey"]) \
            else "fanart.tv answered with an error - try again in a minute"
        return {"error": msg, "test": test, "fanart": fanart_on()}
    api_ok, client_ok = test["apiKey"] == "ok", test["clientKey"] == "ok"
    needs_project = bool(client) and not api_ok and test["clientKey"] != "ok"
    if client and not api and test["clientKey"] == "invalid":
        # fanart.tv refuses client_key on its own: a personal key always needs a project key alongside it
        needs_project = True
    if test["apiKey"] == "invalid" and not client_ok:
        # can't tell a mistyped key from a personal key here: fanart.tv only checks a personal key next to a project key
        return {"error": "fanart.tv didn't accept that as a project API key. If it's your personal API key, put it in the "
                         "personal key box - fanart.tv also needs a project key alongside it.", "test": test,
                "fanart": fanart_on(), "needsProjectKey": needs_project, "maybePersonal": not client,
                "projectKeyUrl": "https://fanart.tv/get-an-api-key/"}
    if needs_project and not api_ok:
        return {"error": "That looks like a personal key - fanart.tv also needs a project API key alongside it.",
                "test": test, "fanart": fanart_on(), "needsProjectKey": True,
                "projectKeyUrl": "https://fanart.tv/get-an-api-key/"}
    if api_ok:
        cfg["fanart_api_key"] = api
    else:
        cfg.pop("fanart_api_key", None)
    if client_ok:
        cfg["fanart_client_key"] = client
    else:
        cfg.pop("fanart_client_key", None)
    save_config(cfg)
    _art_mem.clear()
    kinds = (["project"] if api_ok else []) + (["personal"] if client_ok else [])
    res = {"ok": True, "fanart": True, "test": dict(test, result="ok", worked=kinds), "needsProjectKey": False}
    if client and not client_ok:
        res["warning"] = "The project key works, but fanart.tv didn't accept the personal key - it wasn't saved."
    return res


def fanart_status():
    """For Settings: which keys are saved (never the keys themselves)."""
    return {"fanart": bool(fanart_key() or fanart_client_key()), "apiKey": bool(fanart_key()), "clientKey": bool(fanart_client_key())}


def batch_art(ids, wait=6.0, early=None, pending=None):
    """ids like ["movie:603", "show:1399", "lib:<library title id>"] (max 40) -> {id: art_entry + card fields}.
    Cached ones come back instantly; uncached ones are fetched 16 at a time and whatever finishes within
    `wait` seconds is returned (the rest arrive on the next call, already cached). Offline: cache only, instantly."""
    ids = list(dict.fromkeys(i for i in ids if i))[:40]
    lib_ids = [i for i in ids if i.startswith("lib:")]
    lib_titles = {}
    if lib_ids:
        titles = scan_library()["titles"]
        for i in lib_ids:
            tid = i[4:]
            t = next((t for t in titles if t["id"] == tid or tid in (t.get("copies") or []) or tid in (t.get("merged") or [])), None)
            if t:
                lib_titles[i] = t
    want = {}            # requested id -> (kind, tmdbId)
    for i in ids:
        m = re.fullmatch(r"(movie|show|tv):(\d+)", i)
        if m:
            want[i] = ("show" if m.group(1) != "movie" else "movie", m.group(2))
        elif i in lib_titles and lib_titles[i].get("tmdbId"):
            t = lib_titles[i]
            want[i] = ("show" if t["type"] == "show" else "movie", str(t["tmdbId"]))
    out, todo = {}, []
    for i, (kind, tid) in want.items():
        a = cached_art(kind, tid)
        if a is not None:
            out[i] = art_entry(a)
        else:
            todo.append(i)
    if todo and net_online() and clean_key(load_config().get("tmdb_api_key", "")):
        ex = concurrent.futures.ThreadPoolExecutor(max_workers=16)   # cards on screen wait on this: ~3x faster than 6
        futs = {ex.submit(title_art, *want[i]): i for i in todo}
        t0, left = time.time(), set(futs)
        while left:
            el = time.time() - t0
            if el >= wait or (early is not None and el >= early and len(left) < len(futs)):
                break     # early: don't hold 39 finished cards back for one slow lookup; the page asks again for the rest
            done, left = concurrent.futures.wait(left, timeout=min(0.25, wait - el), return_when=concurrent.futures.FIRST_COMPLETED)
            for f in done:
                try:
                    out[futs[f]] = art_entry(f.result() or {})
                except Exception:
                    out[futs[f]] = art_entry({})
        if pending is not None:
            pending.extend(futs[f] for f in left)
        ex.shutdown(wait=False)
    elif todo:   # offline / no key: whatever TMDB art is cached, even without fanart
        for i in todo:
            a = cached_art(*want[i], need_fanart=False)
            if a is not None:
                out[i] = art_entry(a)
    for i, t in lib_titles.items():   # library ids also get the recommended card/hero picture
        a = None
        if i in want:
            kind, tid = want[i]
            a = _art_mem.get(f"{'tv' if kind == 'show' else 'movie'}:{int(tid)}") or cached_art(kind, tid, need_fanart=False)
        out[i] = dict(out.get(i) or art_entry(None), tmdbId=t.get("tmdbId"),
                      **card_fields(a, t, key=art_choice_key(t.get("type"), t.get("tmdbId"))), **library_meta(t))
    for i in [i for i in ids if i.startswith("lib:") and i not in lib_titles]:
        out[i] = {"error": "not found"}
    for i, (kind, tid) in want.items():
        if i in out and not i.startswith("lib:"):
            out[i].update(card_fields(_art_mem.get(f"{'tv' if kind == 'show' else 'movie'}:{int(tid)}") or cached_art(kind, tid, need_fanart=False),
                                      key=art_choice_key(kind, tid)))
            out[i].update(meta_fields(kind, tid), hd=True)
    warm_meta([v for i, v in want.items() if not i.startswith("lib:") and not meta_cached(*v)])
    return out


def catalog_season(tid, season):
    sd = tmdb_cached(f"/tv/{int(tid)}/season/{int(season)}", ttl=3 * 86400)
    return {"episodes": [{"episode": e["episode_number"], "season": int(season), "title": e.get("name", ""),
                          "description": e.get("overview", ""), "thumb": img(e.get("still_path"), "w300"),
                          "runtime": e.get("runtime")} for e in sd.get("episodes", [])]}


# One genre list for films and TV (TMDB uses different ids/names for each)
UNIFIED_GENRES = {
    "Action": {"movie": [28], "tv": [10759]},
    "Adventure": {"movie": [12], "tv": [10759]},
    "Animation": {"movie": [16], "tv": [16]},
    "Anime": {"movie": [16], "tv": [16], "lang": "ja"},
    "Comedy": {"movie": [35], "tv": [35]},
    "Crime": {"movie": [80], "tv": [80]},
    "Documentary": {"movie": [99], "tv": [99]},
    "Drama": {"movie": [18], "tv": [18]},
    "Family": {"movie": [10751], "tv": [10751]},
    "Fantasy": {"movie": [14], "tv": [10765]},
    "History": {"movie": [36], "tv": []},
    "Horror": {"movie": [27], "tv": []},
    "Kids": {"movie": [], "tv": [10762]},
    "Music": {"movie": [10402], "tv": []},
    "Mystery": {"movie": [9648], "tv": [9648]},
    "Reality": {"movie": [], "tv": [10764]},
    "Romance": {"movie": [10749], "tv": []},
    "Sci-Fi": {"movie": [878], "tv": [10765]},
    "Thriller": {"movie": [53], "tv": []},
    "War": {"movie": [10752], "tv": [10768]},
    "Western": {"movie": [37], "tv": [37]},
}


# Franchises are resolved to TMDB ids at runtime (by name), then cached for 30 days.
FRANCHISES = [
    ("marvel", "Marvel", {"companies": ["Marvel Studios"]}),
    ("dc", "DC", {"companies": ["DC Entertainment", "DC Films", "DC Studios", "DC Comics"]}),
    ("star-wars", "Star Wars", {"collections": ["Star Wars Collection"], "keywords": ["star wars"]}),
    ("wizarding-world", "Harry Potter", {"collections": ["Harry Potter Collection", "Fantastic Beasts Collection"]}),
    ("middle-earth", "Lord of the Rings", {"collections": ["The Lord of the Rings Collection", "The Hobbit Collection"]}),
    ("bond", "James Bond", {"collections": ["James Bond Collection"]}),
    ("fast", "Fast & Furious", {"collections": ["The Fast and the Furious Collection"]}),
    ("jurassic", "Jurassic Park", {"collections": ["Jurassic Park Collection"]}),
    ("mission", "Mission: Impossible", {"collections": ["Mission: Impossible Collection"]}),
    ("john-wick", "John Wick", {"collections": ["John Wick Collection"]}),
    ("transformers", "Transformers", {"collections": ["Transformers Collection"]}),
    ("x-men", "X-Men", {"collections": ["X-Men Collection"]}),
    ("pirates", "Pirates of the Caribbean", {"collections": ["Pirates of the Caribbean Collection"]}),
    ("hunger-games", "Hunger Games", {"collections": ["The Hunger Games Collection"]}),
    ("matrix", "The Matrix", {"collections": ["The Matrix Collection"]}),
    ("indiana-jones", "Indiana Jones", {"collections": ["Indiana Jones Collection"]}),
    ("apes", "Planet of the Apes", {"collections": ["Planet of the Apes (Reboot) Collection", "Planet of the Apes (Original) Collection"]}),
    ("godzilla", "Godzilla & MonsterVerse", {"collections": ["MonsterVerse Collection"], "keywords": ["godzilla"]}),
    ("star-trek", "Star Trek", {"keywords": ["star trek"]}),
    ("pokemon", "Pokémon", {"keywords": ["pokémon"]}),
    ("pixar", "Pixar", {"companies": ["Pixar"]}),
    ("disney-animation", "Disney Animation", {"companies": ["Walt Disney Animation Studios"]}),
    ("dreamworks", "DreamWorks", {"companies": ["DreamWorks Animation"]}),
    ("illumination", "Illumination", {"companies": ["Illumination"]}),
    ("ghibli", "Studio Ghibli", {"companies": ["Studio Ghibli"]}),
    ("a24", "A24", {"companies": ["A24"]}),
]
FRANCHISE_BY_KEY = {k: (n, spec) for k, n, spec in FRANCHISES}
_franchise_ids = {}


def _best(results, name, field="name"):
    want = name.lower().strip()
    for r in results:
        if str(r.get(field, "")).lower().strip() == want:
            return r
    words = [w for w in re.split(r"\W+", want) if w and w != "collection"]
    for r in results:
        got = str(r.get(field, "")).lower()
        if all(w in got for w in words):
            return r
    return None


CUSTOM_FR = re.compile(r"^(company|collection|keyword):(\d{1,9})$")


def resolve_franchise(key):
    if key in _franchise_ids:
        return _franchise_ids[key]
    m = CUSTOM_FR.match(key or "")
    if m:   # a franchise picked from search: "collection:2150", "company:521", "keyword:9715"
        kind, tid = m.group(1), int(m.group(2))
        return {"companies": [tid] if kind == "company" else [], "collections": [tid] if kind == "collection" else [],
                "keywords": [tid] if kind == "keyword" else []}
    if key not in FRANCHISE_BY_KEY:
        raise ValueError("Unknown franchise")
    _, spec = FRANCHISE_BY_KEY[key]
    month = 30 * 86400
    out = {"companies": [], "collections": [], "keywords": []}
    for name in spec.get("companies", []):
        r = _best(tmdb_cached("/search/company", {"query": name}, ttl=month).get("results", []), name)
        if r:
            out["companies"].append(r["id"])
    for name in spec.get("collections", []):
        r = _best(tmdb_cached("/search/collection", {"query": name}, ttl=month).get("results", []), name)
        if r:
            out["collections"].append(r["id"])
    for name in spec.get("keywords", []):
        r = _best(tmdb_cached("/search/keyword", {"query": name}, ttl=month).get("results", []), name)
        if r:
            out["keywords"].append(r["id"])
    _franchise_ids[key] = out
    return out


def franchise_search(q):
    """Live franchise search: TMDB collections, companies and keywords matching what was typed."""
    q = (q or "").strip()[:60]
    if len(q) < 2:
        return {"results": []}
    want = q.lower()
    jobs = {"collection": "/search/collection", "company": "/search/company", "keyword": "/search/keyword"}

    def run(item):
        kind, path = item
        try:
            return kind, tmdb_cached(path, {"query": q}, ttl=7 * 86400).get("results", []) or []
        except Exception:
            return kind, []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        found = dict(ex.map(run, jobs.items()))
    out = []

    def score(r):
        n = str(r.get("name", "")).lower()
        return (0 if n == want or n == want + " collection" else 1 if n.startswith(want) else 2 if want in n else 3,
                0 if r.get("logo_path") or r.get("poster_path") or r.get("backdrop_path") else 1, len(n))
    for kind, limit, label in (("collection", 6, "Film series"), ("company", 5, "Studio"), ("keyword", 3, "Topic")):
        rows = sorted(found.get(kind, []), key=score)
        if kind == "keyword":
            rows = [r for r in rows if want in str(r.get("name", "")).lower()]
        for r in rows[:limit]:
            pic = r.get("logo_path") or r.get("poster_path")
            out.append({"key": f"{kind}:{int(r['id'])}", "name": r.get("name") or "?", "kind": label,
                        "img": img(pic, "w92") if pic else None})
    return {"results": out}


def genre_ids_for(names, k):
    ids, lang = [], None
    for g in names:
        spec = UNIFIED_GENRES.get(g)
        if not spec:
            continue
        if not spec.get(k):
            return None, None  # this kind can't have that genre -> nothing matches
        ids += [i for i in spec[k] if i not in ids]
        lang = spec.get("lang", lang)
    return ids, lang


def exclude_ids_for(names, k):
    ids = []
    for g in names:
        spec = UNIFIED_GENRES.get(g)
        if spec and not spec.get("lang"):  # excluding "Anime" isn't expressible by genre id alone
            ids += [i for i in spec.get(k, []) if i not in ids]
    return ids


def sort_params(sort, k):
    date_key = "primary_release_date" if k == "movie" else "first_air_date"
    today = time.strftime("%Y-%m-%d")
    if sort == "rated":
        return {"sort_by": "vote_average.desc", "vote_count.gte": 300}
    if sort == "new":
        return {"sort_by": date_key + ".desc", date_key + ".lte": today, "vote_count.gte": 20}
    if sort == "az":
        return {"sort_by": ("title" if k == "movie" else "name") + ".asc", "vote_count.gte": 200}
    return {"sort_by": "popularity.desc", "vote_count.gte": 30}


def collection_parts(fr, include, exclude, sort):
    parts = []
    for cid in fr["collections"]:
        try:
            parts += tmdb_cached(f"/collection/{cid}", ttl=7 * 86400).get("parts", [])
        except Exception as e:
            print("  ! collection failed:", cid, e)
    inc, _ = genre_ids_for(include, "movie")
    if inc is None:
        return []
    exc = exclude_ids_for(exclude, "movie")
    out = []
    for p_ in parts:
        g = set(p_.get("genre_ids", []))
        if inc and not set(inc) <= g:
            continue
        if exc and g & set(exc):
            continue
        out.append(p_)
    keyf = {"rated": lambda x: -(x.get("vote_average") or 0), "new": lambda x: x.get("release_date") or "",
            "az": lambda x: x.get("title") or "", "popular": lambda x: -(x.get("popularity") or 0)}
    out.sort(key=keyf.get(sort, keyf["popular"]), reverse=(sort == "new"))
    return out


def subgenre_options():
    """Sub-genres for the filter UI; keyword ids resolved (and cached 30 days) when online, else whatever is known."""
    fetch = _kw_fetch if (net_online() and clean_key(load_config().get("tmdb_api_key", ""))) else None
    try:
        return filters.subgenre_list(fetch)
    except Exception:
        return filters.subgenre_list(None)


def _kw_fetch(path, params):
    return tmdb_cached(path, params, ttl=30 * 86400)


def catalog_filter(kind, include, exclude, sort, page, franchise="", extra=None):
    """Films and/or shows matching ALL included genres, NONE of the excluded ones, optionally one franchise, plus the
    filters.py extras (sub-genres, UK age rating, years, runtime, language/country, min score). Released titles only."""
    f = extra or filters.parse_extra({})
    kinds = ["movie", "tv"] if kind == "all" else ["tv" if kind == "show" else "movie"]
    include = [g for g in (include or []) if g in UNIFIED_GENRES]
    exclude = [g for g in (exclude or []) if g in UNIFIED_GENRES and g not in include]
    page = max(1, min(int(page or 1), 500))
    fr = resolve_franchise(franchise) if franchise else None
    genre_map()
    today = today_str()
    jobs = []
    status = f.get("status") or []
    rel_set, _ser = filters.status_split(status)
    for k in kinds:
        if not filters.status_kind_ok(status, k):
            continue  # e.g. "Ongoing" picked on films: series-only status -> no films
        inc, lang = genre_ids_for(include, k)
        if inc is None:
            continue
        if fr and not (fr["companies"] or fr["keywords"]):
            continue  # collection-only franchise: handled below (films)
        sub_p, sub_genres, impossible = filters.subgenre_params(f["subgenres"], f["subExclude"], k, _kw_fetch)
        if impossible:
            continue
        rng = filters.runtime_range(f["runtime"], k)
        if f["runtime"] and rng is None:
            continue  # only buckets for the other kind were picked (film lengths -> no shows)
        langs = f["langs"]
        if lang:      # the Anime genre pins the language: keep it only if the language filter allows it
            if langs and lang not in langs:
                continue
            langs = [lang]
        params = {"page": page, "include_adult": "false", **sort_params(sort, k)}
        params = filters.merge_params(params, filters.year_params(f["yearFrom"], f["yearTo"], k, today, rel_set))
        if k == "tv":
            params.update(filters.tv_status_param(status))
        ids = list(inc) + [g for g in sub_genres if g not in inc]
        if ids:
            params["with_genres"] = ",".join(map(str, ids))
        exc = exclude_ids_for(exclude, k)
        if exc:
            params["without_genres"] = ",".join(map(str, exc))
        params.update(filters.lang_params(langs, f["countries"]))
        if "Anime" in exclude and k in ("movie", "tv") and "with_original_language" not in params:
            params.setdefault("without_original_language", "ja")
        params = filters.merge_params(params, filters.runtime_params(rng))
        params = filters.merge_params(params, filters.score_params(f["score"], k))
        if k == "movie":
            params.update(filters.cert_discover_params(f["certs"]))
        params.update(sub_p)
        if fr:
            params.pop("vote_count.gte", None)
            if fr["companies"]:
                params["with_companies"] = "|".join(map(str, fr["companies"]))
            if fr["keywords"]:
                kws = "|".join(map(str, fr["keywords"]))
                params["with_keywords"] = kws + ("," + params["with_keywords"] if params.get("with_keywords") else "")
        jobs.append((k, params))

    def run(job):
        k, params = job
        d = tmdb_cached(f"/discover/{k}", params)
        want = None if rel_set == {"released", "upcoming"} else (False if rel_set == {"upcoming"} else True)
        return norm_list(d.get("results"), k, 20, released=want), min(int(d.get("total_pages") or 1), 500)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        res = list(ex.map(run, jobs))
    lists = [r[0] for r in res]
    total = max([r[1] for r in res] or [0])
    if fr and fr["collections"] and "movie" in kinds:
        parts = [p_ for p_ in collection_parts(fr, include, exclude, sort) if _part_ok(p_, f, today)]
        per = 20
        chunk = norm_list(parts[(page - 1) * per: page * per], "movie", per)
        total = max(total, (len(parts) + per - 1) // per)
        lists.insert(0, chunk)
    mixed = []
    longest = max([len(x) for x in lists] or [0])
    for i in range(longest):
        for lst in lists:
            if i < len(lst):
                mixed.append(lst[i])
    seen, out = set(), []
    cert_pending = 0
    for x in mixed:
        if x["id"] in seen:
            continue
        seen.add(x["id"])
        if f["certs"] and (x["type"] == "show" or (fr and fr["collections"])):
            ok = filters.cert_matches(x.get("ageRating"), f["certs"])   # TV can't be discovered by certificate
            if ok is None:
                cert_pending += 1
                continue
            if not ok:
                continue
        out.append(x)
    resp = {"results": out, "page": page, "total_pages": total}
    if f["certs"]:
        resp["certPending"] = cert_pending   # shows whose rating isn't cached yet (being fetched): ask again later
    return resp


def _part_ok(p_, f, today):
    """Collection parts (franchise films) don't go through /discover: apply what their fields allow."""
    date = (p_.get("release_date") or "")[:10]
    y = int(date[:4]) if date[:4].isdigit() else None
    if f["yearFrom"] is not None and (y is None or y < f["yearFrom"]):
        return False
    if f["yearTo"] is not None and (y is None or y > f["yearTo"]):
        return False
    if f["langs"] and p_.get("original_language") not in f["langs"]:
        return False
    if f["score"] and (p_.get("vote_average") or 0) < f["score"]:
        return False
    return True


def library_filter(qs):
    """Library titles matching the same filters as /api/catalog/filter -> {"ids": [...], "pending": n}.
    Uses local fields first, then cached TMDB details (fetched in parallel when online). Titles whose data isn't
    known yet are left out and counted in pending."""
    split = lambda v: [g for g in str(qs.get(v, "") or "").split(",") if g]
    include = [g for g in split("genres") if g in UNIFIED_GENRES]
    exclude = [g for g in split("exclude") if g in UNIFIED_GENRES and g not in include]
    kind = qs.get("type", "all")
    f = filters.parse_extra(qs)
    gm = genre_map()
    titles = [t for t in scan_library().get("titles", [])
              if kind == "all" or (kind == "show") == (t.get("type") == "show")]
    status = f.get("status") or []
    rel_set, ser_set = filters.status_split(status)
    need_tmdb = bool(f["subgenres"] or f["subExclude"] or f["langs"] or f["countries"] or f["score"] or ser_set)
    details = {}
    if need_tmdb:
        def det(t):
            k = "tv" if t["type"] == "show" else "movie"
            try:
                return t["id"], tmdb_cached(f"/{k}/{int(t['tmdbId'])}", {"append_to_response": "keywords"}, ttl=7 * 86400)
            except Exception:
                return t["id"], None
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            details = dict(ex.map(det, [t for t in titles if t.get("tmdbId")]))
    sub_ids = {key: set(filters.resolve_subgenre(key, _kw_fetch)) for key in f["subgenres"] + f["subExclude"]} if need_tmdb else {}
    out, pending = [], 0
    for t in titles:
        k = "movie" if t["type"] == "movie" else "tv"
        names = set(t.get("genres") or [])
        ok = True
        for g in include:
            want = {gm.get(i) for i in UNIFIED_GENRES[g].get(k, [])} - {None}
            if not (names & want) and g not in names:
                ok = False
        for g in exclude:
            if names & ({gm.get(i) for i in UNIFIED_GENRES[g].get(k, [])} - {None}):
                ok = False
        if status:
            if not filters.status_kind_ok(status, k):
                continue
            if rel_set == {"upcoming"}:
                continue      # library titles are files you have: they're out
        y = t.get("year")
        if f["yearFrom"] is not None and (not y or y < f["yearFrom"]):
            ok = False
        if f["yearTo"] is not None and (not y or y > f["yearTo"]):
            ok = False
        if not ok:
            continue
        unknown = False
        meta = library_meta(t) if (f["certs"] or f["runtime"]) else {}
        if f["certs"]:
            m_ = filters.cert_matches(meta.get("ageRating"), f["certs"])
            unknown, ok = unknown or m_ is None, ok and m_ is not False
        if f["runtime"]:
            rng = filters.runtime_range(f["runtime"], k)
            if rng is None:
                ok = False
            else:
                mins = meta.get("runtime") if k == "movie" else None
                d = details.get(t["id"]) if k == "tv" else None
                if k == "tv":
                    mins = (d or {}).get("episode_run_time", [None])[0] if d else None
                m_ = filters.runtime_matches(mins, rng)
                unknown, ok = unknown or m_ is None, ok and m_ is not False
        if need_tmdb:
            d = details.get(t["id"])
            if not d:
                unknown = True
            else:
                if f["langs"] and d.get("original_language") not in f["langs"]:
                    ok = False
                if f["countries"]:
                    oc = set(d.get("origin_country") or []) | {c.get("iso_3166_1") for c in d.get("production_countries", [])}
                    if not oc & set(f["countries"]):
                        ok = False
                if f["score"] and (d.get("vote_average") or 0) < f["score"]:
                    ok = False
                if ser_set and k == "tv":
                    m_ = filters.tv_status_matches(d.get("status"), status)
                    unknown, ok = unknown or m_ is None, ok and m_ is not False
                kwl = (d.get("keywords") or {})
                kws = {x.get("id") for x in kwl.get("keywords", []) + kwl.get("results", [])}
                for key in f["subgenres"]:
                    if sub_ids.get(key) and not kws & sub_ids[key]:
                        ok = False
                for key in f["subExclude"]:
                    if kws & sub_ids.get(key, set()):
                        ok = False
        if not ok:
            continue
        if unknown:
            pending += 1
            continue
        out.append(t["id"])
    return {"ids": out, "pending": pending}


def franchise_match(key, ids):
    """Which of the given library titles ('movie:123' / 'show:45') belong to a franchise."""
    fr = resolve_franchise(key)
    coll_ids = set()
    for cid in fr["collections"]:
        try:
            coll_ids |= {p_["id"] for p_ in tmdb_cached(f"/collection/{cid}", ttl=7 * 86400).get("parts", [])}
        except Exception:
            pass
    out = []
    for item in ids:
        try:
            kind, tid = item.split(":")
            tid = int(tid)
        except ValueError:
            continue
        k = "tv" if kind == "show" else "movie"
        if k == "movie" and tid in coll_ids:
            out.append(item)
            continue
        if not (fr["companies"] or fr["keywords"]):
            continue
        try:
            d = tmdb_cached(f"/{k}/{tid}", {"append_to_response": "keywords"}, ttl=7 * 86400)
        except Exception:
            continue
        comp = {c["id"] for c in d.get("production_companies", [])}
        kw = d.get("keywords") or {}
        kws = {x["id"] for x in kw.get("keywords", []) + kw.get("results", [])}
        if comp & set(fr["companies"]) or kws & set(fr["keywords"]):
            out.append(item)
    return out


def catalog_search(q):
    res = tmdb_cached("/search/multi", {"query": q, "include_adult": "false"}, ttl=86400).get("results")
    return norm_list(res, None, 40, released=None)


def catalog_search_people(q, limit=20):
    """People matching a search (the phone app's People tab): [{id, name, photo, knownFor}] from the same cached
    /search/multi answer the title search uses, so asking for both costs one TMDB call."""
    res = tmdb_cached("/search/multi", {"query": q, "include_adult": "false"}, ttl=86400).get("results") or []
    out = []
    for p in res:
        if not isinstance(p, dict) or p.get("media_type") != "person" or not p.get("id") or not p.get("name"):
            continue
        known = [k.get("title") or k.get("name") for k in (p.get("known_for") or []) if isinstance(k, dict)]
        out.append({"id": p["id"], "name": p["name"], "photo": img(p.get("profile_path"), "w185") if p.get("profile_path") else None,
                    "department": p.get("known_for_department") or "", "knownFor": ", ".join([k for k in known if k][:3])})
        if len(out) >= limit:
            break
    return out


def apply_tmdb(info, d, is_show):
    info["title"] = d.get("title") or d.get("name") or info.get("title")
    date = d.get("release_date") or d.get("first_air_date") or ""
    if date[:4].isdigit():
        info["year"] = int(date[:4])
    info["description"] = d.get("overview", "") or info.get("description", "")
    info["genres"] = [g["name"] for g in d.get("genres", [])] or info.get("genres", [])
    info["cast"] = [c["name"] for c in (d.get("credits") or {}).get("cast", [])[:8]]
    if d.get("runtime"):
        info["runtime"] = d["runtime"]
    m = maturity_of(d, is_show)
    if m:
        info["maturity"] = m
    info["tmdb_id"] = d["id"]
    info["rating"] = round(d.get("vote_average") or 0, 1)
    info["votes"] = d.get("vote_count") or 0
    if d.get("poster_path"):
        info["poster_url"] = img(d["poster_path"], "w500")
    if d.get("backdrop_path"):
        info["backdrop_url"] = img(d["backdrop_path"], "w1280")
    if is_show:
        eps = info.setdefault("episodes", {})
        for s in [x["season_number"] for x in d.get("seasons", []) if x.get("season_number", 0) > 0][:20]:
            try:
                sd = tmdb_cached(f"/tv/{d['id']}/season/{s}", ttl=3 * 86400)
            except Exception:
                continue
            for e in sd.get("episodes", []):
                key = f"S{s:02d}E{e['episode_number']:02d}"
                cur = eps.setdefault(key, {})
                cur.setdefault("title", e.get("name"))
                cur.setdefault("description", e.get("overview", ""))
                if e.get("still_path"):
                    cur["still"] = img(e["still_path"], "w780")
                if e.get("runtime"):
                    cur.setdefault("runtime", e["runtime"])
    if is_show:
        info["stills_v"] = 1
    return info


_stills_started = set()


def backfill_stills(show_dir, ipath=None):
    """Older TMDB-linked shows were saved before episode pictures were stored - fetch them once, in the background."""
    ipath = ipath or show_dir / "info.json"
    key = str(ipath)
    if key in _stills_started:
        return
    _stills_started.add(key)

    def run():
        try:
            info = read_json(ipath) if ipath.exists() else title_info(show_dir)
            if not info.get("tmdb_id"):
                return
            d = tmdb_cached(f"/tv/{int(info['tmdb_id'])}", {"append_to_response": "credits,release_dates,content_ratings"}, ttl=86400)
            eps = info.setdefault("episodes", {})
            for sn in [x["season_number"] for x in d.get("seasons", []) if x.get("season_number", 0) > 0][:30]:
                try:
                    sd = tmdb_cached(f"/tv/{d['id']}/season/{sn}", ttl=3 * 86400)
                except Exception:
                    continue
                for e in sd.get("episodes", []):
                    cur = eps.setdefault(f"S{sn:02d}E{e['episode_number']:02d}", {})
                    cur.setdefault("title", e.get("name"))
                    cur.setdefault("description", e.get("overview", ""))
                    if e.get("still_path"):
                        cur["still"] = img(e["still_path"], "w780")
            fresh = read_json(ipath) if ipath.exists() else dict(info)  # merge in case it was edited meanwhile
            fresh["episodes"] = {**fresh.get("episodes", {}), **{k: {**fresh.get("episodes", {}).get(k, {}), **v} for k, v in eps.items()}}
            fresh["stills_v"] = 1
            write_json(ipath, fresh)
        except Exception as e:
            print("  ! couldn't fetch episode pictures:", e)
    threading.Thread(target=run, daemon=True).start()


def find_title(tid):
    for t in scan_library()["titles"]:
        if t["id"] == tid or tid in (t.get("copies") or []) or tid in (t.get("merged") or []):
            return t
    return None


def follow_moves(tid):
    """A title id the page still holds can go stale when a tidy moves freshly added files (the page was
    loaded before the move). Follow the rename log (newest first) to the title that now holds those files."""
    if not tid or not RENAME_LOG.exists():
        return None
    base = tid.split("/~show/")[0]
    try:
        logs = read_json(RENAME_LOG).get("logs", [])
    except Exception:
        return None
    for log in reversed(logs[-20:]):
        for mv in log.get("moves", []):
            src, dst = str(mv.get("from") or ""), str(mv.get("to") or "")
            if not dst or not (src == base or src.startswith(base + "/")):
                continue
            best = None
            for t in scan_library()["titles"]:
                i = t["id"].split("/~show/")[0]
                if (dst == i or dst.startswith(i + "/")) and (best is None or len(i) > len(best["id"].split("/~show/")[0])):
                    best = t
            if best:
                return best["id"]
    return None


def live_title_id(tid):
    """tid if it still exists in the library, else where a recent tidy moved it, else raise Unknown title."""
    node = lib_path(tid.split("/~show/")[0]) if is_virtual(tid) else lib_path(tid)
    if inside_lib(node) and node.exists():
        return tid
    moved = follow_moves(tid)
    if moved:
        return moved
    raise ValueError("Unknown title")


def _show_context(tid, tmdb=None):
    """(title, TMDB show payload, local (season, episode) pairs) for a show. tid is a library id or a
    catalogue id ("tmdb:show:123"); tmdb is a TMDB tv id fallback. Shows you don't have get a stand-in
    title with inLibrary False and no local episodes."""
    m = re.fullmatch(r"tmdb:(?:show|tv):([0-9]{1,9})", tid or "")
    if m:
        tmdb, tid = m.group(1), ""
    tmdb = str(tmdb or "")
    if tmdb and not re.fullmatch(r"[0-9]{1,9}", tmdb):
        raise ValueError("That show isn't on TMDB.")
    t = find_title(tid) if tid else None
    if t is None and tid:
        moved = follow_moves(tid)
        t = find_title(moved) if moved else None
    if t is None and tmdb:   # catalogue show: use the library copy if you have it, else a stand-in
        t = next((x for x in scan_library()["titles"] if x.get("type") == "show" and str(x.get("tmdbId") or "") == tmdb), None)
        if t is None:
            show = tmdb_cached(f"/tv/{int(tmdb)}", ttl=6 * 3600)
            if not isinstance(show, dict) or not show.get("name"):
                raise ValueError("Couldn't load this show from TMDB. Try again in a moment.")
            stand_in = {"id": f"tmdb:show:{int(tmdb)}", "type": "show", "title": show.get("name"),
                        "year": (show.get("first_air_date") or "")[:4], "tmdbId": int(tmdb), "episodes": [],
                        "inLibrary": False}
            return stand_in, show, []
    if not t or t.get("type") != "show":
        raise ValueError("Nimbus couldn't find this show. Refresh the page and try again.")
    local = [(e["season"], n) for e in t.get("episodes") or []
             if type(e.get("season")) is int and type(e.get("episode")) is int
             for n in range(e["episode"], max(e["episode"], int(e.get("episodeEnd") or 0)) + 1)]   # double episodes count twice
    if not t.get("tmdbId"):
        return t, None, local
    show = tmdb_cached(f"/tv/{int(t['tmdbId'])}", ttl=6 * 3600)
    return t, show, local


def show_missing(tid, tmdb=None):
    t, show, local = _show_context(tid, tmdb)
    in_lib = t.get("inLibrary", True)
    if not show:
        return {"matched": False, "inLibrary": in_lib, "id": t["id"], "missing": [], "newCount": 0, "missingCount": 0}
    seasons = {}
    newest = max([s for s, _ in local] or [0])
    for sn in episodes_mod.needed_seasons(show, local):
        try:   # the newest season changes weekly; older ones barely ever
            seasons[sn] = tmdb_cached(f"/tv/{int(t['tmdbId'])}/season/{sn}", ttl=6 * 3600 if sn >= newest else 3 * 86400)
        except Exception:
            continue
    out = episodes_mod.missing(show, seasons, local, all_aired=not in_lib)
    out.update(matched=True, inLibrary=in_lib, id=t["id"],
               label=episodes_mod.span_label([m for m in out["missing"] if m["new"]] or out["missing"]))
    return out


def _search_names(t, show):
    names = [(show or {}).get("name"), t.get("title")]
    orig = (show or {}).get("original_name")
    if orig and re.fullmatch(r"[\x20-\x7e]+", orig):   # romaji/latin original names help anime searches
        names.append(orig)
    return [n for n in dict.fromkeys(names) if n]


def show_find(kind, url):
    t, show, local = _show_context(qs_get(url, "id"), qs_get(url, "tmdb"))
    cfg = load_config()
    names = _search_names(t, show)
    year = ((show or {}).get("first_air_date") or "")[:4] or t.get("year")
    if kind == "complete":
        season = qs_get(url, "season")
        total = (show or {}).get("number_of_seasons") or len(t.get("seasons") or [])
        return prowlarr.complete_search(cfg, names, total, year, int(season) if season.isdigit() else None)
    try:
        season, episode = int(qs_get(url, "season")), int(qs_get(url, "episode"))
    except ValueError:
        raise ValueError("Pick a season and episode.") from None
    info = show_missing(t["id"], t.get("tmdbId")) if show else {}
    absolute = next((m["absolute"] for m in info.get("missing", []) if m["season"] == season and m["episode"] == episode), None)
    return prowlarr.episode_search(cfg, names, season, episode, absolute, bool(info.get("anime")),
                                   packs=qs_get(url, "packs") in ("1", "true"))


def _missing_warmer():
    """Once a day, refresh TMDB data for ongoing shows so 'new episodes' shows up without waiting."""
    time.sleep(15 * 60)
    while True:
        try:
            for t in scan_library()["titles"]:
                if t.get("type") == "show" and t.get("tmdbId"):
                    try:
                        if show_missing(t["id"]).get("ongoing"):
                            time.sleep(2)
                    except Exception:
                        pass
        except Exception:
            pass
        time.sleep(24 * 3600)


WARM = {"runs": 0, "last": 0.0, "secs": 0.0, "details": 0, "busy": 0.0}


def _warm_yield():
    """The warm-up only works while nobody is using the app (Python runs one thread at a time: warming during a page
    load would slow that page down, which is the opposite of the point)."""
    time.sleep(0.15)
    for _ in range(400):
        if time.time() - WARM["busy"] > 2.0:
            return
        time.sleep(0.3)


def _catalog_warm_once(first=False):
    """Have the catalogue ready before anyone asks: the three pages' rows and hero lists, and the details of every
    library title and list item (what the details window and hover cards need). Everything goes through the
    stale-while-revalidate cache, so entries that are still fresh cost nothing and expired ones refresh quietly."""
    if not clean_key(load_config().get("tmdb_api_key", "")) or not net_online():
        return
    t0 = time.time()
    for page in ("home", "movies", "shows"):
        _warm_yield()
        try:
            catalog_rows(page)
        except Exception:
            pass
    for page in ("home", "movies", "shows"):
        _warm_yield()
        try:
            hero_candidates(page, _building=not _hero_cache.get(page) and not HERO_FILE.exists())
        except Exception:
            pass
    try:   # page 2 of every row (what a row asks for as soon as it is on screen) and the Available + Recommended rows
        reg = row_registry()
        for key in dict.fromkeys(k for page in ("home", "movies", "shows") for k in page_keys(page)):
            if key in reg and key != COMING_SOON and key not in NEW_ROWS and not reg[key][4]:
                _warm_yield()
                try:
                    catalog_row_page(key, 2)     # through the normal path, so its cards' artwork gets warmed too
                except Exception:
                    pass
        _warm_yield()
        available_rows("home")
    except Exception:
        pass
    keys = []
    try:
        for t in scan_library()["titles"]:
            if t.get("tmdbId"):
                keys.append(("show" if t["type"] == "show" else "movie", int(t["tmdbId"])))
    except Exception:
        pass
    try:
        for f in sorted(STATE_DIR.glob("*.json")):
            for lst in (read_json(f).get("lists") or []):
                for it in lst.get("items") or []:
                    m = re.match(r"tmdb:(movie|show|tv):(\d+)$", str(it.get("key") or ""))
                    if m:
                        keys.append(("movie" if m.group(1) == "movie" else "show", int(m.group(2))))
    except Exception:
        pass
    n = 0
    for kind, tid in list(dict.fromkeys(keys))[:600]:
        if not net_online():
            break
        _warm_yield()      # also keeps this far below TMDB's rate limit
        try:
            catalog_details(kind, tid)
            n += 1
        except Exception:
            pass
    try:
        tmdb_cache_prune()
    except Exception:
        pass
    WARM.update(runs=WARM["runs"] + 1, last=time.time(), secs=round(time.time() - t0, 1), details=n)


def _catalog_warmer():
    time.sleep(4)
    first = True
    while True:
        try:
            _catalog_warm_once(first)
        except Exception as e:
            print("  ! catalogue warm-up:", e)
        first = False
        time.sleep(6 * 3600)


def tmdb_fetch(title_id, tmdb_id=None):
    """Fill a library title's info.json from TMDB (search by name unless an id is known)."""
    title_id = live_title_id(title_id)
    t = find_title(title_id)
    virtual = is_virtual(title_id)
    node = lib_path(title_id.split("/~show/")[0]) if virtual else lib_path(title_id)
    if not inside_lib(node) or not node.exists():
        raise ValueError("Unknown title")
    is_show = (t["type"] == "show") if t else title_id.startswith("shows/")
    if not is_show and not virtual and not read_only_root(root_of_rel(title_id)):
        node = ensure_folder(node)
        title_id = rel(node)
    ipath = info_path_for(node, title_id)
    info = title_info(node, title_id) if not ipath.exists() else read_json(ipath)
    kind = "tv" if is_show else "movie"
    tid = tmdb_id or info.get("tmdb_id")
    if not tid:
        title, year = (t["title"], t.get("year")) if t else split_title_year(node.name)
        title = info.get("title") or title
        year = info.get("year") or year
        q = {"query": title}
        if year:
            q["first_air_date_year" if is_show else "year"] = year
        res = tmdb_get(f"/search/{kind}", q).get("results") or []
        if not res and year:
            res = tmdb_get(f"/search/{kind}", {"query": title}).get("results") or []
        if not res:
            raise ValueError(f"No TMDB match for '{title}'")
        tid = res[0]["id"]
    d = tmdb_cached(f"/{kind}/{int(tid)}", {"append_to_response": "credits,release_dates,content_ratings"}, ttl=86400)
    apply_tmdb(info, d, is_show)
    ipath.parent.mkdir(parents=True, exist_ok=True)
    write_json(ipath, info)
    invalidate_scan()
    return {"info": info, "id": title_id}


def create_from_tmdb(kind, tid):
    """Make a library entry (no video yet) for a catalog title, or return the existing one."""
    tid = int(tid)
    for t in scan_library()["titles"]:
        if t.get("tmdbId") == tid and t["type"] == kind:
            return t["id"]
    is_show = kind == "show"
    d = tmdb_cached(f"/{'tv' if is_show else 'movie'}/{tid}", {"append_to_response": "credits,release_dates,content_ratings"}, ttl=86400)
    title = safe_name(d.get("title") or d.get("name") or "Untitled")
    date = d.get("release_date") or d.get("first_air_date") or ""
    if is_show:
        folder = SHOWS / title
    else:
        folder = MOVIES / (f"{title} ({date[:4]})" if date[:4].isdigit() else title)
    folder.mkdir(parents=True, exist_ok=True)
    info = read_json(folder / "info.json")
    info.setdefault("added", time.time())
    apply_tmdb(info, d, is_show)
    write_json(folder / "info.json", info)
    return rel(folder)


# ---------------------------------------------------------------- online subtitles
# OpenSubtitles.com (free key; optional free account raises the daily download limit)
# and SubDL (free key). Downloads are saved next to the video so they're kept for good.
OS_BASE = os.environ.get("OS_BASE", "https://api.opensubtitles.com/api/v1")
SUBDL_BASE = os.environ.get("SUBDL_BASE", "https://api.subdl.com/api/v1")
SUBDL_DL = os.environ.get("SUBDL_DL", "https://dl.subdl.com")
UA = f"{BRAND} v1.0"
_os_token = {"token": None, "base": None, "at": 0}


def http_json(url, method="GET", headers=None, body=None, timeout=20):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Accept": "application/json", "User-Agent": UA}
    if data is not None:
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8", "replace"))
        except Exception:
            msg = {}
        e.payload = msg
        raise
    except urllib.error.URLError as e:
        raise ValueError(f"Couldn't reach the subtitle service ({getattr(e, 'reason', e)})")


def http_bytes(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as r:
        return r.read()


def subs_config():
    c = load_config()
    langs = [x.strip().lower() for x in str(c.get("sub_langs", "en")).split(",") if x.strip()] or ["en"]
    return {"os": bool(c.get("os_api_key")), "osUser": bool(c.get("os_username")), "subdl": bool(c.get("subdl_api_key")),
            "langs": langs, "auto": bool(c.get("sub_auto")), "single": bool(c.get("sub_single", True))}


def delete_subtitle(sub_rel):
    """Remove a downloaded/external subtitle file (never embedded tracks) and its timing fix."""
    f = lib_path(sub_rel)
    if not inside_lib(f) or f.suffix.lower() not in SUB_EXT or not f.is_file():
        raise ValueError("Unknown subtitle file")
    f.unlink()
    with STATE_LOCK:
        offs = sub_offsets()
        if offs.pop(rel(f), None) is not None:
            write_json(SUB_OFFSETS_FILE, offs)
        scs = sub_scales()
        if scs.pop(rel(f), None) is not None:
            write_json(SUB_SCALES_FILE, scs)
        SUBSYNC_STATUS.pop(rel(f), None)
    return True


def external_subs(video):
    return [s_ for s_ in subtitles_for(video) if not s_["path"].startswith("embedded/")]


def os_headers(auth=False):
    c = load_config()
    h = {"Api-Key": c.get("os_api_key", "")}
    if auth and c.get("os_username"):
        tok = os_login()
        if tok:
            h["Authorization"] = "Bearer " + tok
    return h


def os_base():
    b = _os_token.get("base")
    return f"https://{b}/api/v1" if b and "OS_BASE" not in os.environ else OS_BASE


def os_login(force=False):
    c = load_config()
    if not c.get("os_username"):
        return None
    if not force and _os_token["token"] and time.time() - _os_token["at"] < 20 * 3600:
        return _os_token["token"]
    try:
        r = http_json(OS_BASE + "/login", "POST", {"Api-Key": c.get("os_api_key", "")},
                      {"username": c.get("os_username"), "password": c.get("os_password", "")})
    except urllib.error.HTTPError as e:
        if e.code in (400, 401):
            raise ValueError("OpenSubtitles rejected that username/password.")
        raise ValueError(f"OpenSubtitles login failed ({e.code}).")
    _os_token.update(token=r.get("token"), base=r.get("base_url"), at=time.time())
    return _os_token["token"]


def video_context(video_rel):
    """What is this file? -> title, year, tmdb id, and season/episode for shows."""
    for t in scan_library()["titles"]:
        if t["type"] == "movie" and t.get("videoPath") == video_rel:
            return {"kind": "movie", "title": t["title"], "year": t.get("year"), "tmdb": t.get("tmdbId")}
        if t["type"] == "show":
            for e in t["episodes"]:
                if e["videoPath"] == video_rel:
                    return {"kind": "episode", "title": t["title"], "year": t.get("year"), "tmdb": t.get("tmdbId"),
                            "season": e["season"], "episode": e["episode"]}
    raise ValueError("Unknown video")


def os_hash(path):
    """OpenSubtitles 'moviehash': size + sum of the first and last 64 KB as little-endian uint64s.
    Subtitles found by this hash were timed against this exact file."""
    try:
        size = path.stat().st_size
        if size < 131072:
            return None
        h = size
        with open(path, "rb") as f:
            head = f.read(65536)
            f.seek(size - 65536)
            tail = f.read(65536)
        for chunk in (head, tail):
            for (q,) in struct.iter_unpack("<Q", chunk):
                h = (h + q) & 0xFFFFFFFFFFFFFFFF
        return f"{h:016x}"
    except OSError:
        return None


RELEASE_TOKENS = re.compile(r"[a-z0-9]+")
NOISE = {"mp4", "mkv", "avi", "srt", "the", "and", "a", "of", "en", "eng", "english"}


def release_score(release, filename):
    """How much a subtitle's release name looks like your file name (0..1) - same rip = same timing."""
    a = set(RELEASE_TOKENS.findall(release.lower())) - NOISE
    b = set(RELEASE_TOKENS.findall(filename.lower())) - NOISE
    if not a or not b:
        return 0
    key = {"bluray", "bdrip", "brrip", "web", "webrip", "webdl", "dl", "hdtv", "dvdrip", "remux", "1080p", "720p", "2160p",
           "480p", "x264", "x265", "h264", "h265", "hevc", "amzn", "nf", "dsnp", "hmax", "atvp", "proper", "repack", "extended"}
    common = a & b
    score = len(common) / max(len(b), 1)
    score += 0.5 * len(common & key) / max(len(b & key), 1) if b & key else 0
    group_a = re.split(r"[-.]", release.strip())[-1].lower() if "-" in release else ""
    group_b = re.split(r"[-.]", Path(filename).stem)[-1].lower() if "-" in filename else ""
    if group_a and group_a == group_b:
        score += 0.5
    return min(1.0, score / 1.5)


def os_search(ctx, langs):
    params = {"languages": ",".join(sorted(set(langs)))}
    if ctx.get("hash"):
        params["moviehash"] = ctx["hash"]
    if ctx["kind"] == "movie":
        params.update({"type": "movie"})
        if ctx.get("tmdb"):
            params["tmdb_id"] = ctx["tmdb"]
        else:
            params["query"] = ctx["title"]
            if ctx.get("year"):
                params["year"] = ctx["year"]
    else:
        params.update({"type": "episode", "season_number": ctx["season"], "episode_number": ctx["episode"]})
        if ctx.get("tmdb"):
            params["parent_tmdb_id"] = ctx["tmdb"]
        else:
            params["query"] = ctx["title"]
    try:
        r = http_json(os_base() + "/subtitles?" + urllib.parse.urlencode(params), headers=os_headers())
    except urllib.error.HTTPError as e:
        if e.code == 401 or e.code == 403:
            raise ValueError("OpenSubtitles says the API key isn't valid.")
        raise ValueError(f"OpenSubtitles search failed ({e.code}).")
    out = []
    for item in r.get("data", []):
        a = item.get("attributes", {})
        files = a.get("files") or []
        if not files:
            continue
        lang = (a.get("language") or "").lower()
        fd = a.get("feature_details") or {}
        if ctx["kind"] == "episode" and (fd.get("season_number") not in (None, "") and str(fd.get("season_number")) != str(ctx["season"])
                                         or fd.get("episode_number") not in (None, "") and str(fd.get("episode_number")) != str(ctx["episode"])):
            continue   # a different episode's subtitles can never line up
        out.append({"id": f"os:{files[0]['file_id']}", "provider": "OpenSubtitles", "lang": lang,
                    "language": LANG_NAMES.get(lang, lang.upper()), "release": a.get("release") or files[0].get("file_name") or "",
                    "downloads": a.get("download_count") or 0, "hi": bool(a.get("hearing_impaired")),
                    "ai": bool(a.get("ai_translated") or a.get("machine_translated")), "trusted": bool(a.get("from_trusted")),
                    "hashMatch": bool(a.get("moviehash_match")), "fps": a.get("fps")})
    return out


SUBDL_NAMES = {v.lower(): k for k, v in LANG_NAMES.items() if len(k) == 2}


def subdl_search(ctx, langs):
    c = load_config()
    params = {"api_key": c.get("subdl_api_key", ""), "languages": ",".join(l.split("-")[0].upper() for l in langs), "subs_per_page": 30}
    if ctx.get("tmdb"):
        params["tmdb_id"] = ctx["tmdb"]
    else:
        params["film_name"] = ctx["title"]
        if ctx.get("year"):
            params["year"] = ctx["year"]
    if ctx["kind"] == "movie":
        params["type"] = "movie"
    else:
        params.update({"type": "tv", "season_number": ctx["season"], "episode_number": ctx["episode"]})
    try:
        r = http_json(SUBDL_BASE + "/subtitles?" + urllib.parse.urlencode(params))
    except urllib.error.HTTPError as e:
        raise ValueError(f"SubDL search failed ({e.code}).")
    if r.get("status") is False:
        err = str(r.get("error") or "")
        if "api" in err.lower() and "key" in err.lower():
            raise ValueError("SubDL says the API key isn't valid.")
        return []
    out = []
    for sub in r.get("subtitles", []) or []:
        raw = str(sub.get("language") or sub.get("lang") or "")
        lang = raw.lower() if len(raw) <= 3 else SUBDL_NAMES.get(raw.lower(), raw.lower()[:2])
        if ctx["kind"] == "episode" and sub.get("episode") not in (None, "", ctx["episode"]) and str(sub.get("episode")) != str(ctx["episode"]):
            continue
        if ctx["kind"] == "episode" and sub.get("season") not in (None, "", ctx["season"]) and str(sub.get("season")) != str(ctx["season"]):
            continue
        out.append({"id": "subdl:" + str(sub.get("url", "")), "provider": "SubDL", "lang": lang,
                    "language": LANG_NAMES.get(lang, raw.title()), "release": sub.get("release_name") or sub.get("name") or "",
                    "downloads": 0, "hi": bool(sub.get("hi")), "ai": False, "trusted": False, "hashMatch": False})
    return out


def subs_search(video_rel, langs=None):
    cfg = subs_config()
    if not cfg["os"] and not cfg["subdl"]:
        raise ValueError("Add a free OpenSubtitles or SubDL key in Add → Settings & Help first.")
    langs = [l.lower() for l in (langs or cfg["langs"])]
    ctx = video_context(video_rel)
    ctx["hash"] = os_hash(lib_path(video_rel))
    fname = Path(video_rel).name
    jobs = []
    if cfg["os"]:
        jobs.append(("OpenSubtitles", os_search))
    if cfg["subdl"]:
        jobs.append(("SubDL", subdl_search))
    results, errors = [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        futs = {ex.submit(fn, ctx, langs): name for name, fn in jobs}
        for f in concurrent.futures.as_completed(futs):
            try:
                results += f.result()
            except Exception as e:
                errors.append(f"{futs[f]}: {e}")
    order = {l: i for i, l in enumerate(langs)}
    for r in results:
        r["match"] = round(release_score(r["release"], fname), 2)
        r["synced"] = r["hashMatch"] or r["match"] >= 0.75
    results.sort(key=lambda r: (order.get(r["lang"], order.get(r["lang"][:2], 99)), not r["hashMatch"], -r["match"] if r["match"] >= 0.5 else 0,
                                r["ai"], not r["trusted"], -r["downloads"]))
    if not results and errors:
        raise ValueError(" · ".join(errors))
    return {"results": results[:60], "errors": errors, "context": ctx}


def decode_sub(data):
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            if enc == "utf-16" and not data[:2] in (b"\xff\xfe", b"\xfe\xff"):
                continue
            return text
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def pick_from_zip(data, ctx):
    z = zipfile.ZipFile(io.BytesIO(data))
    names = [n for n in z.namelist() if n.lower().endswith((".srt", ".vtt")) and not n.startswith("__MACOSX")]
    if not names:
        raise ValueError("That subtitle download didn't contain an .srt file.")
    if ctx["kind"] == "episode" and len(names) > 1:
        pat = re.compile(rf"[Ss]0?{ctx['season']}[ ._-]*[Ee]0?{ctx['episode']}(?!\d)|\b0?{ctx['season']}x0?{ctx['episode']}\b")
        hits = [n for n in names if pat.search(n)]
        names = hits or names
    name = sorted(names, key=lambda n: (not n.lower().endswith(".srt"), len(n)))[0]
    return decode_sub(z.read(name)), Path(name).suffix.lower()


def subs_download(video_rel, sub_id, lang, hash_match=False, check_length=False):
    video = lib_path(video_rel)
    if not inside_lib(video) or not is_video(video):
        raise ValueError("Unknown video")
    ctx = video_context(video_rel)
    ext = ".srt"
    if sub_id.startswith("os:"):
        try:
            r = http_json(os_base() + "/download", "POST", os_headers(auth=True), {"file_id": int(sub_id[3:]), "sub_format": "srt"})
        except urllib.error.HTTPError as e:
            p = getattr(e, "payload", {}) or {}
            if e.code == 406 or "remaining" in p:
                reset = p.get("reset_time") or p.get("reset_time_utc") or "tomorrow"
                more = "" if load_config().get("os_username") else " Add your free OpenSubtitles username & password in Settings to get 20 a day."
                raise ValueError(f"OpenSubtitles daily download limit reached (resets {reset}).{more}")
            if e.code == 401:
                _os_token["token"] = None
                raise ValueError("OpenSubtitles needs you to log in again — check the username/password in Settings.")
            raise ValueError(p.get("message") or f"OpenSubtitles download failed ({e.code}).")
        text = decode_sub(http_bytes(r["link"]))
    elif sub_id.startswith("subdl:"):
        url = sub_id[6:]
        data = http_bytes(SUBDL_DL + url if url.startswith("/") else url)
        if data[:2] == b"PK":
            text, ext = pick_from_zip(data, ctx)
        else:
            text = decode_sub(data)
    else:
        raise ValueError("Unknown subtitle")
    if "-->" not in text:
        raise ValueError("The downloaded file doesn't look like subtitles.")
    if check_length:
        bad = _sub_length_mismatch(video, text)
        if bad:
            raise ValueError(bad)
    lang = re.sub(r"[^a-z-]", "", (lang or "en").lower())[:6] or "en"
    removed = []
    if subs_config()["single"]:   # one subtitle per video: the new one replaces earlier downloads
        for old in external_subs(video):
            try:
                delete_subtitle(old["path"])
                removed.append(old["path"])
            except (ValueError, OSError):
                pass
    dest = video.with_name(f"{video.stem}.{lang}{ext}")
    n = 2
    while dest.exists():
        if dest.read_text("utf-8", errors="replace").strip() == text.strip():
            break
        dest = video.with_name(f"{video.stem}.{lang}.{n}{ext}")
        n += 1
    dest.write_text(text.replace("\r\n", "\n"), "utf-8")
    if not hash_match:   # not timed against this exact file -> line it up with the audio in the background
        start_autosync(video, rel(dest), auto_apply=True)
    return {"ok": True, "saved": rel(dest), "removed": removed, "subtitles": subtitles_for(video)}


def subs_auto(video_rel):
    """If auto-download is on and there are no subtitles in a preferred language yet, grab the best one."""
    cfg = subs_config()
    video = lib_path(video_rel)
    if not cfg["auto"] or not (cfg["os"] or cfg["subdl"]) or not inside_lib(video) or not is_video(video):
        return {"ok": True, "added": False, "subtitles": subtitles_for(video) if is_video(video) else []}
    have = {s["lang"][:2] for s in subtitles_for(video)}
    want = cfg["langs"][0]
    if want[:2] in have:
        return {"ok": True, "added": False, "subtitles": subtitles_for(video)}
    res = subs_search(video_rel, [want])["results"]
    res = [r for r in res if r["lang"][:2] == want[:2] and not r["ai"]] or [r for r in res if r["lang"][:2] == want[:2]]
    for r in res[:4]:  # try the top few in case one is broken or clearly for a different cut/episode
        try:
            out = subs_download(video_rel, r["id"], r["lang"], hash_match=r.get("hashMatch", False), check_length=not r.get("hashMatch"))
            out["added"] = True
            return out
        except ValueError as e:
            if "limit" in str(e).lower():
                raise
    return {"ok": True, "added": False, "subtitles": subtitles_for(video)}


# ---------------------------------------------------------------- subtitle auto-sync (see subsync.py)
def _video_duration(video):
    try:
        p = probe(video) if FFPROBE else None
        return float((p or {}).get("duration") or 0)
    except Exception:
        return 0.0


def _is_remote_path(f):
    """Path-based: is this real file on a remote (Google Drive) library folder?"""
    try:
        fs = str(Path(f).resolve())
        return any(r.get("remote") and fs.startswith(str(Path(r["path"]).resolve())) for r in roots()) or "NimbusDrive" in fs
    except Exception:
        return False


def _sub_length_mismatch(video, text):
    """Reject subtitles whose last line is far past the end of the video, or that stop way too early
    (a different cut, or a different episode)."""
    import subsync
    dur = _video_duration(video)
    end = subsync.last_cue_end(text)
    if not dur or not end:
        return None
    if end > dur + 90:
        return f"Those subtitles run {int((end - dur) // 60) + 1} min past the end of this video - probably a different version."
    if dur > 600 and end < dur * 0.6:
        return "Those subtitles stop long before the video ends - probably a different version or episode."
    return None


def _resolve_sub(video, track=None):
    """Find the subtitle path to sync: an explicit track (external rel path or embedded/...#i), else the first external one."""
    if track:
        return str(track)
    ext = external_subs(video)
    if not ext:
        raise ValueError("This video has no downloaded subtitles to sync.")
    return ext[0]["path"]


def _sub_text(video, sp):
    if sp.startswith("embedded/"):
        vrel, idx = sp[len("embedded/"):].rsplit("#", 1)
        return extract_sub(vrel, int(idx)).read_text("utf-8", errors="replace")
    f = lib_path(sp)
    if not inside_lib(f) or f.suffix.lower() not in SUB_EXT or not f.is_file():
        raise ValueError("Unknown subtitle file")
    return decode_sub(f.read_bytes()).replace("\r\n", "\n").replace("\r", "\n")


def _video_for_id(vid):
    """Accept a video path, an episode id (= its video path) or a movie title id."""
    f = lib_path(str(vid))
    if inside_lib(f) and f.is_file() and is_video(f):
        return f
    for t in scan_library()["titles"]:
        if t.get("id") == vid and t.get("type") == "movie" and t.get("videoPath"):
            return lib_path(t["videoPath"])
        for e in t.get("episodes") or []:
            if e.get("id") == vid or e.get("key") == vid:
                return lib_path(e["videoPath"])
    raise ValueError("Unknown video")


def _apply_sync(sp, offset, scale):
    with STATE_LOCK:
        DATA.mkdir(exist_ok=True)
        offs = sub_offsets()
        if abs(offset) >= 0.05:
            offs[sp] = round(max(-600.0, min(600.0, offset)), 2)
        else:
            offs.pop(sp, None)
        write_json(SUB_OFFSETS_FILE, offs)
        scs = sub_scales()
        if abs(scale - 1) > 1e-6:
            scs[sp] = scale
        else:
            scs.pop(sp, None)
        write_json(SUB_SCALES_FILE, scs)


def run_autosync(video, sp, apply=True, min_conf=0.0):
    """Measure the subtitle's offset (and frame-rate scale) against the video's speech; save it if confident enough."""
    import subsync
    if not FFMPEG:
        raise ValueError("Auto-sync needs ffmpeg (brew install ffmpeg).")
    SUBSYNC_STATUS[sp] = {"state": "running", "at": time.time()}
    try:
        text = _sub_text(video, sp)
        res = subsync.sync(FFMPEG, video, text, duration=_video_duration(video), cache_file=SUBSYNC_CACHE,
                           file_key=_file_key(video, "subsync2"), remote=_is_remote_path(video))
        applied = bool(apply and res["method"] != "none" and res["confidence"] >= min_conf)
        if applied:
            _apply_sync(sp, res["offset"], res["scale"])
        out = {"ok": True, "offset": res["offset"] if applied or not apply else 0.0, "scale": res["scale"] if applied or not apply else 1.0,
               "confidence": res["confidence"], "method": res["method"] if applied or not apply else "none",
               "measured": {"offset": res["offset"], "scale": res["scale"]}, "applied": applied, "seconds": res.get("seconds")}
        SUBSYNC_STATUS[sp] = dict(out, state="done", at=time.time())
        return out
    except Exception as e:
        SUBSYNC_STATUS[sp] = {"state": "error", "error": str(e), "at": time.time()}
        raise


def start_autosync(video, sp, auto_apply=True):
    """Background auto-sync after a download: applied only when clearly confident."""
    import subsync

    def job():
        try:
            run_autosync(video, sp, apply=auto_apply, min_conf=subsync.APPLY_CONFIDENCE)
        except Exception:
            pass
    if FFMPEG:
        SUBSYNC_STATUS[sp] = {"state": "running", "at": time.time()}
        threading.Thread(target=job, daemon=True).start()


def subs_autosync(body):
    """POST /api/subs/autosync {"id", "track"?} -> {"ok", "offset", "scale", "confidence", "method"} (saved)."""
    video = _video_for_id(body.get("id") or body.get("video") or "")
    sp = _resolve_sub(video, body.get("track") or body.get("path"))
    out = run_autosync(video, sp, apply=True, min_conf=0.15)
    out["track"] = sp
    out["subtitles"] = subtitles_for(video)
    return out


def save_subs_config(body):
    cfg = load_config()
    for k in ("os_api_key", "os_username", "os_password", "subdl_api_key"):
        if k in body and body[k] is not None:
            v = str(body[k]).strip()
            if k.endswith("api_key"):
                v = clean_key(v)
            if v or body.get("clear_" + k):
                cfg[k] = v
    if "sub_langs" in body:
        cfg["sub_langs"] = ",".join(x.strip().lower() for x in str(body["sub_langs"]).split(",") if x.strip()) or "en"
    if "sub_auto" in body:
        cfg["sub_auto"] = bool(body["sub_auto"])
    if "sub_single" in body:
        cfg["sub_single"] = bool(body["sub_single"])
    write_json(CONFIG_FILE, cfg)
    _os_token.update(token=None, base=None, at=0)
    msgs = []
    if cfg.get("os_api_key") and body.get("os_api_key"):
        try:
            http_json(OS_BASE + "/infos/formats", headers={"Api-Key": cfg["os_api_key"]})
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise ValueError("OpenSubtitles says that API key isn't valid. Copy it again from opensubtitles.com → API consumers.")
    if cfg.get("os_username") and (body.get("os_username") or body.get("os_password")):
        os_login(force=True)
        msgs.append("OpenSubtitles account connected")
    if cfg.get("subdl_api_key") and body.get("subdl_api_key"):
        try:
            r = http_json(SUBDL_BASE + "/subtitles?" + urllib.parse.urlencode({"api_key": cfg["subdl_api_key"], "tmdb_id": 603, "type": "movie", "languages": "EN"}))
            if r.get("status") is False and "key" in str(r.get("error", "")).lower():
                raise ValueError("SubDL says that API key isn't valid.")
        except urllib.error.HTTPError:
            pass
    return {"ok": True, "config": subs_config(), "messages": msgs}


# ---------------------------------------------------------------- play anything (ffmpeg)
# MKV/AVI/HEVC/AC3/DTS... are repackaged on the fly into fragmented MP4 that the browser's
# MediaSource player understands. Video is copied untouched whenever the browser can decode it
# (cheap), audio becomes AAC when needed, and only unsupported video is re-encoded.
def _bundled_tool_dirs():
    """Folders an app ships ffmpeg/ffprobe in, checked before PATH: NIMBUS_FFMPEG_DIR (set by the desktop app),
    Nimbus.app/Contents/Resources/ffmpeg and the desktop bundle's bin/ffmpeg (both next to server/)."""
    here = Path(__file__).resolve().parent
    dirs = [os.environ.get("NIMBUS_FFMPEG_DIR", ""), here.parent / "ffmpeg", here.parent / "bin" / "ffmpeg"]
    return [Path(d) for d in dirs if d and Path(d).is_dir()]


def _find_bin(name):
    if name in ("ffmpeg", "ffprobe"):
        for d in _bundled_tool_dirs():
            found = shutil.which(name, path=str(d))
            if found:
                return found
    found = shutil.which(name)
    if found:
        return found
    for d in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"):
        c = Path(d) / name
        if c.exists():
            return str(c)
    return None


FFMPEG = _find_bin("ffmpeg")
FFPROBE = _find_bin("ffprobe")
_ffmpeg_info = {}


def ffmpeg_info():
    """Which ffmpeg the server uses (Settings -> Diagnostics): path, first line of -version, shipped with the app?"""
    if not _ffmpeg_info:
        ver = ""
        if FFMPEG:
            try:
                out = subprocess.run([FFMPEG, "-hide_banner", "-version"], capture_output=True, text=True, timeout=10).stdout
                ver = (out.splitlines() or [""])[0].strip()
            except Exception:
                ver = ""
        bundled = bool(FFMPEG) and any(Path(FFMPEG).resolve().parent == d.resolve() for d in _bundled_tool_dirs())
        _ffmpeg_info.update({"path": FFMPEG or "", "version": ver, "bundled": bundled, "ffprobe": FFPROBE or ""})
    return dict(_ffmpeg_info)
HW_ENCODER = None
PROBE_DIR = DATA / "probe"
THUMB_DIR = DATA / "thumbs"
SUBCACHE_DIR = DATA / "subcache"
TEXT_SUB_CODECS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
_probe_mem = {}
_thumb_sem = threading.Semaphore(2)
_sub_locks = {}
_streams = {}          # sid -> ffmpeg process
_streams_lock = threading.Lock()
MAX_STREAMS = 4
STREAM_CHUNK = 2 * 1024 * 1024    # read size for file ranges / ffmpeg pipes
_kf_cache = {}                     # (file key, rounded time) -> keyframe time (seeking a remux restarts at a keyframe)


def detect_encoders():
    global HW_ENCODER
    if not FFMPEG:
        return
    try:
        out = subprocess.run([FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=15).stdout
        if "h264_videotoolbox" in out:
            HW_ENCODER = "h264_videotoolbox"
    except Exception:
        pass


def _file_key(f, extra=""):
    st = f.stat()
    return hashlib.sha1(f"{f.resolve()}|{st.st_size}|{int(st.st_mtime)}|{extra}".encode()).hexdigest()


PROBE_VERSION = 2   # 2: duration is the picture/sound length, not a longer subtitle track's


def _stream_seconds(st):
    """A stream's length: ffprobe's duration, else Matroska's DURATION tag ("00:42:10.123000000")."""
    try:
        if float(st.get("duration") or 0) > 0:
            return float(st["duration"])
    except (TypeError, ValueError):
        pass
    for k, v in (st.get("tags") or {}).items():
        if k.upper().startswith("DURATION"):
            m = re.match(r"^(\d+):(\d{2}):(\d{2}(?:\.\d+)?)$", str(v).strip())
            if m:
                return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return 0.0


def probe(f):
    """ffprobe once per file version; cached in data/probe."""
    if not FFPROBE:
        return None
    key = _file_key(f)
    if key in _probe_mem:
        return _probe_mem[key]
    cf = PROBE_DIR / (key + ".json")
    if cf.exists():
        d = read_json(cf)
        if d and d.get("v") == PROBE_VERSION:
            _probe_mem[key] = d
            return d
    r = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(f)],
                       capture_output=True, text=True, timeout=180)
    raw = json.loads(r.stdout or "{}")
    if not raw.get("streams"):
        return None
    fmt = raw.get("format", {})
    vid, audio, subs = None, [], []
    av = 0.0   # how long the picture and sound last (a subtitle track can run past them)
    for st in raw["streams"]:
        tags, disp = st.get("tags", {}) or {}, st.get("disposition", {}) or {}
        lang = (tags.get("language") or "und").lower()
        kind = st.get("codec_type")
        if kind in ("video", "audio") and not disp.get("attached_pic"):
            av = max(av, _stream_seconds(st))
        if kind == "video" and not disp.get("attached_pic") and vid is None:
            num, _, den = (st.get("avg_frame_rate") or "0/1").partition("/")
            pix = st.get("pix_fmt") or ""
            vid = {"codec": st.get("codec_name"), "profile": st.get("profile") or "", "level": st.get("level") or 0,
                   "pix_fmt": pix, "width": st.get("width"), "height": st.get("height"),
                   "fps": round(float(num) / float(den), 3) if den not in ("", "0") and float(den or 0) else None,
                   "tenbit": "10" in pix or "12" in pix}
        elif kind == "audio":
            audio.append({"index": len(audio), "codec": st.get("codec_name"), "channels": st.get("channels") or 2, "lang": lang,
                          "title": tags.get("title") or "", "default": bool(disp.get("default"))})
        elif kind == "subtitle":
            subs.append({"index": len(subs), "codec": st.get("codec_name"), "lang": lang, "title": tags.get("title") or "",
                         "forced": bool(disp.get("forced")), "default": bool(disp.get("default")),
                         "text": st.get("codec_name") in TEXT_SUB_CODECS})
    dur = float(fmt.get("duration") or 0)
    if av > 0 and (dur <= 0 or av < dur):
        dur = av   # the playable length: a longer subtitle track mustn't stretch the converted stream
    d = {"format": fmt.get("format_name", ""), "duration": dur, "start": float(fmt.get("start_time") or 0),
         "video": vid, "audio": audio, "subs": subs, "v": PROBE_VERSION}
    PROBE_DIR.mkdir(parents=True, exist_ok=True)
    write_json(cf, d)
    _probe_mem[key] = d
    return d


def codec_string(v):
    """MediaSource codec id for a copied video stream."""
    c, prof, lvl = v.get("codec"), (v.get("profile") or "").lower(), int(v.get("level") or 40)
    if c == "h264":
        p = {"baseline": "42", "constrained baseline": "42", "main": "4D", "high": "64"}.get(prof, "64")
        return f"avc1.{p}00{lvl:02X}"
    if c == "hevc":
        return f"hvc1.{2 if '10' in prof else 1}.{4 if '10' in prof else 6}.L{lvl or 120}.B0"
    if c == "av1":
        return "av01.0.08M.08"
    if c == "vp9":
        return "vp09.00.40.08"
    return "avc1.640029"


def lang_label(code, title=""):
    name = LANG_NAMES.get((code or "").lower()) or ("Unknown" if code in ("und", "", None) else code.upper())
    return name


def audio_label(a):
    ch = {1: "Mono", 2: "Stereo", 6: "5.1", 8: "7.1"}.get(a["channels"], f"{a['channels']}ch")
    t = a.get("title") or ""
    return f"{lang_label(a['lang'])} · {ch}" + (f" · {t}" if t and t.lower() not in lang_label(a['lang']).lower() else "")


def default_audio(p, pref_lang=None):
    au = p.get("audio") or []
    if not au:
        return None
    if pref_lang:
        for a in au:
            if a["lang"][:2] == pref_lang[:2]:
                return a["index"]
    for a in au:
        if a["default"]:
            return a["index"]
    return 0


def play_plan(video_rel, caps, audio=None, pref_lang=None, force_transcode=False, _prefetch=True, force_stream=False):
    f = lib_path(video_rel)
    if not inside_lib(f) or not is_video(f):
        raise ValueError("Unknown video")
    if _prefetch:
        prefetch_markers(video_rel)
    ext = f.suffix.lower()
    base = {"video": video_rel, "url": media_url(f), "ffmpeg": bool(FFMPEG), "audio": [], "audioIdx": None, "embeddedSubs": []}
    p = probe(f) if FFMPEG else None
    if not p:
        base.update(mode="direct", needsFfmpeg=ext not in NATIVE_EXT, duration=None)
        return base
    v = p.get("video") or {}
    ai = default_audio(p, pref_lang) if audio is None else max(0, min(int(audio), len(p["audio"]) - 1)) if p["audio"] else None
    a = p["audio"][ai] if ai is not None else None
    vc = v.get("codec")
    v_ok = (vc == "h264" and caps.get("h264", True) and not v.get("tenbit")) or (vc == "hevc" and caps.get("hevc")) or \
           (vc == "av1" and caps.get("av1")) or (vc == "vp9" and caps.get("vp9"))
    a_ok = a is None or (a["codec"] in ("aac", "mp3")) or (a["codec"] == "opus" and caps.get("opus")) or \
           (a["codec"] == "ac3" and caps.get("ac3")) or (a["codec"] == "eac3" and caps.get("eac3")) or (a["codec"] == "flac" and caps.get("flac"))
    native_container = (ext in (".mp4", ".m4v", ".mov") and ("mp4" in p["format"] or "mov" in p["format"])) or \
                       (ext == ".webm" and "webm" in p["format"] and vc in ("vp8", "vp9", "av1"))
    first_audio = default_audio(p) if p["audio"] else None
    base.update(duration=p["duration"], width=v.get("width"), height=v.get("height"),
                audio=[{"index": x["index"], "label": audio_label(x), "lang": x["lang"], "codec": x["codec"]} for x in p["audio"]], audioIdx=ai,
                embeddedSubs=[{"label": lang_label(sb["lang"]) + (" (Forced)" if sb["forced"] else "") + (f" · {sb['title']}" if sb["title"] and len(sb["title"]) < 30 else ""),
                               "lang": sb["lang"][:3], "url": f"/api/subtrack?v={urllib.parse.quote(video_rel)}&i={sb['index']}" + _scale_q(f"embedded/{video_rel}#{sb['index']}").replace("?", "&"),
                               "path": f"embedded/{video_rel}#{sb['index']}", "offset": sub_offsets().get(f"embedded/{video_rel}#{sb['index']}", 0),
                               "scale": sub_scales().get(f"embedded/{video_rel}#{sb['index']}", 1.0),
                               "embedded": True} for sb in p["subs"] if sb["text"]])
    if native_container and v_ok and a_ok and ai == first_audio and not force_transcode and not force_stream:
        base["mode"] = "direct"
        return base
    vcopy = bool(v_ok) and not force_transcode
    acopy = a is not None and a["codec"] == "aac"
    base.update(mode="stream", vcopy=vcopy, acopy=acopy,
                mime=f'video/mp4; codecs="{codec_string(v) if vcopy else "avc1.640029"}' + (', mp4a.40.2"' if a else '"'),
                work="remux" if vcopy and acopy else "audio" if vcopy else "transcode")
    return base


# Web players without HLS (Chrome, Edge, the Windows/Linux app) shrink a film through this fMP4 stream instead:
# /api/stream?q=<size>. size -> (max width, hardware bitrate, hardware max, x264 crf, x264 max, x264 buffer, audio kbit/s)
STREAM_SIZES = {
    "1080p": (1920, "7M", "9M", "21", "9M", "18M", "192k"),
    "720p": (1280, "3M", "3500k", "23", "3500k", "7M", "160k"),
    "480p": (854, "1100k", "1400k", "24", "1400k", "2800k", "128k"),
    "saver": (640, "600k", "700k", "28", "700k", "1400k", "64k"),     # Data saver = 360p, like the HLS ladder
}


def ffmpeg_stream_cmd(f, start, audio_idx, vcopy, acopy, p, size=None):
    v = p.get("video") or {}
    w, hb, hm, crf, sm, sb, ab = STREAM_SIZES.get(size) or STREAM_SIZES["1080p"]
    if size in STREAM_SIZES:
        vcopy = False
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin"]
    if start > 0.0005:
        cmd += ["-ss", f"{start:.6f}"]
    cmd += ["-i", str(f), "-map", "0:v:0"]
    if audio_idx is not None:
        cmd += ["-map", f"0:a:{audio_idx}"]
    if vcopy:
        cmd += ["-c:v", "copy"]
        if v.get("codec") == "hevc":
            cmd += ["-tag:v", "hvc1"]
    else:
        vf = "scale='min(%d,iw)':-2,format=yuv420p" % w
        if HW_ENCODER:
            cmd += ["-vf", vf, "-c:v", HW_ENCODER, "-b:v", hb, "-maxrate", hm, "-profile:v", "high", "-allow_sw", "1", "-g", "48"]
        else:
            cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-maxrate", sm, "-bufsize", sb,
                    "-profile:v", "high", "-level", "4.1", "-g", "48", "-keyint_min", "24"]
    if audio_idx is not None:
        cmd += ["-c:a", "copy"] if acopy and size not in STREAM_SIZES else ["-c:a", "aac", "-ac", "2", "-b:a", ab]
    cmd += ["-sn", "-dn", "-map_metadata", "-1", "-f", "mp4",
            "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-frag_duration", "2000000", "pipe:1"]
    return cmd


def keyframe_before(f, t, p):
    """Copied video can only start on a keyframe: find the last one at/before t (seconds from the file start)."""
    if t <= 0.3 or not FFPROBE:
        return 0.0
    st0 = p.get("start") or 0.0
    at = t + st0
    try:
        ck = (_file_key(f, "kf"), round(t, 1))
    except OSError:
        ck = None
    if ck and ck in _kf_cache:
        return _kf_cache[ck]

    def scan(back):
        # Only the last `back` seconds before the target are demuxed (no decoding). A 12 s window covers the usual
        # 2-10 s keyframe spacing and reads ~3x less of a 4K file than the old 30 s window - that read is most of the
        # wait after a seek, especially over Google Drive.
        try:
            r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,dts_time,flags",
                                "-read_intervals", f"{max(0.0, at - back):.3f}%{at + 0.05:.3f}", "-of", "csv=p=0", str(f)],
                               capture_output=True, text=True, timeout=40)
        except subprocess.TimeoutExpired:
            return "timeout"
        best = None
        for line in r.stdout.splitlines():
            parts = line.split(",")
            if len(parts) < 3 or "K" not in parts[2]:
                continue
            try:
                pt = float(parts[0] if parts[0] not in ("", "N/A") else parts[1])
            except ValueError:
                continue
            if pt <= at + 0.001 and (best is None or pt > best):
                best = pt
        return best
    best = scan(12.0)
    if best is None:
        best = scan(32.0)
    if best is None or best == "timeout":
        return None
    out = max(0.0, best - st0)
    if ck:
        if len(_kf_cache) > 4000:
            _kf_cache.clear()
        _kf_cache[ck] = out
    return out


def make_thumb(video_rel, width=640):
    f = lib_path(video_rel)
    if not FFMPEG or not inside_lib(f) or not is_video(f):
        return None
    width = 1280 if int(width or 640) > 640 else 640
    out = THUMB_DIR / (_file_key(f, f"thumb{width}") + ".jpg")
    if out.exists() and out.stat().st_size > 0:
        return out
    with _thumb_sem:
        if out.exists() and out.stat().st_size > 0:
            return out
        p = probe(f) or {}
        dur = p.get("duration") or 0
        t = dur * 0.18 if dur > 60 else dur * 0.3
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.stem + ".%s.tmp.jpg" % "%d-%d" % (os.getpid(), threading.get_ident()))
        # 'thumbnail' picks the most representative of the next 40 frames, which skips fades/black frames
        r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", f"{t:.2f}", "-i", str(f),
                            "-vf", f"thumbnail=40,scale={width}:-2", "-frames:v", "1", "-q:v", "4", "-y", str(tmp)],
                           capture_output=True, timeout=120)
        if r.returncode != 0 or not tmp.exists():
            # no picture at that point: a subtitle/audio track longer than the video (the "duration" is past the
            # last frame), or a .ts that won't decode after a seek - take one from the start instead
            r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(f),
                                "-vf", f"thumbnail=10,scale={width}:-2", "-frames:v", "1", "-q:v", "4", "-y", str(tmp)],
                               capture_output=True, timeout=120)
        if r.returncode != 0 or not tmp.exists():
            return None
        tmp.replace(out)
    return out


def extract_sub(video_rel, idx):
    f = lib_path(video_rel)
    if not FFMPEG or not inside_lib(f) or not is_video(f):
        raise ValueError("Unknown video")
    out = SUBCACHE_DIR / (_file_key(f, f"sub{int(idx)}") + ".vtt")
    if out.exists():
        return out
    lock = _sub_locks.setdefault(str(out), threading.Lock())
    with lock:
        if out.exists():
            return out
        SUBCACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.stem + ".%s.tmp.vtt" % "%d-%d" % (os.getpid(), threading.get_ident()))
        r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(f), "-map", f"0:s:{int(idx)}",
                            "-f", "webvtt", "-y", str(tmp)], capture_output=True, timeout=900)
        if r.returncode != 0 or not tmp.exists():
            raise ValueError("Couldn't read that subtitle track")
        tmp.replace(out)
    return out


def stop_stream(sid):
    with _streams_lock:
        proc = _streams.pop(sid, None)
    if proc and proc.poll() is None:
        try:
            proc.kill()
        except Exception:
            pass


# ---------------------------------------------------------------- auto-match & tidy (TMDB)
# Works out what each file is from its messy name, finds it on TMDB, and - when it's sure -
# renames/moves it to "Title (Year)/Title (Year).ext" or "Show/Season N/Show - S01E02 - Name.ext".
# Unsure ones wait in a review queue. Every move is logged so a tidy can be undone.
JUNK = re.compile(r"""\b(2160p|1080p|1080i|720p|576p|480p|4k|uhd|hd|fhd|hevc|avc|x\.?26[45]|h\.?26[45]|10\.?bit|8bit|hdr10\+?|hdr|dv|dovi|
    dolby(\s?vision)?|sdr|blu-?ray|bdrip|brrip|bdremux|remux|web-?dl|webrip|web|hdtv|hdrip|dvdrip|dvdscr|dvd|cam|ts|hc|
    aac(2\.0)?|ac-?3|e-?ac-?3|ddp?(5\.1|7\.1|2\.0)?|dts(-?hd)?(-?ma)?|truehd|atmos|flac|opus|mp3|5\.1|7\.1|2\.0|
    proper|repack|rerip|extended|unrated|uncut|directors?\.?cut|theatrical|imax|internal|limited|multi|dual(\s?audio)?|subs?|
    esubs?|amzn|nf|dsnp|hmax|atvp|pcok|hulu|max|yts|yify|rarbg|psa|qxr|tigole|galaxyrg|sparks|ettv|eztv)\b""", re.I | re.X)
SEASON_EP = [
    re.compile(r"[Ss](\d{1,2})[\s._-]*[Ee](\d{1,3})(?:[\s._-]*[Ee]?\d{1,3})?"),
    re.compile(r"(?<![A-Za-z0-9])(\d{1,2})x(\d{2,3})(?![0-9])"),
    re.compile(r"season[\s._-]*(\d{1,2})[\s._-]*(?:episode|ep)[\s._-]*(\d{1,3})", re.I),
]
ANIME_EP = re.compile(r"\s-\s(\d{1,3})(?:v\d)?(?:\s|$|\[|\()")
SEASON_ONLY = re.compile(r"(?:\b[Ss](\d{1,2})\b|season[\s._-]*(\d{1,2}))", re.I)


def clean_title(text):
    """'The.Matrix.1999.1080p.BluRay.x264-SPARKS' -> ('The Matrix', 1999)"""
    t = re.sub(r"\[[^\]]*\]", " ", text)                                  # [anything]
    t = re.sub(r"\((?!(?:19|20)\d{2}\))[^)]*\)", " ", t)                    # (anything but a year)
    t = re.sub(r"\{[^}]*\}", " ", t)
    t = re.sub(r"(?<=[A-Za-z0-9])[._](?=[A-Za-z0-9(])|_", " ", t)            # dots/underscores -> spaces
    year = None
    ym = list(re.finditer(r"(?:^|(?<=[\s(\[]))((?:19|20)\d{2})(?=[)\]\s]|$)", t))
    if ym:
        m = ym[-1] if len(ym) > 1 and ym[-1].start() > 0 else ym[0]
        if m.start(1) > 0:                                                    # "1917" alone stays a title
            year = int(m.group(1))
            t = t[:m.start(1)]
    jm = JUNK.search(t)
    if jm and jm.start() > 0:
        t = t[:jm.start()]
    t = re.sub(r"[\s\-–:,.(\[]+$", "", t).strip(" -._")
    t = re.sub(r"\s{2,}", " ", t)
    return t, year


def parse_media_name(path):
    """Guess what a file is: film or episode, title, year, season, episode (parent folders are hints)."""
    p = Path(path)
    stem = p.stem
    parents = [x.name for x in p.parents][:3]
    se = None
    for rx in SEASON_EP:
        m = rx.search(stem)
        if m:
            se = (int(m.group(1)), int(m.group(2)), m.start())
            break
    show_hint, season_hint = None, None
    for par in parents:
        if par in ("movies", "shows", "library", "") or par.startswith("@"):
            break
        sm = SEASON_ONLY.search(par)
        if sm and not re.match(r"^\s*season", par, re.I):            # "Show.Name.S02.1080p"
            show_hint = clean_title(par[:sm.start()])[0] or show_hint
            season_hint = int(sm.group(1) or sm.group(2))
        elif sm:                                                       # "Season 2"
            season_hint = int(sm.group(1) or sm.group(2))
        elif not show_hint and not re.match(r"^\s*(season|series|s\d)", par, re.I):
            show_hint = clean_title(par)[0] or None
    in_shows = "shows" in [x.name for x in p.parents]
    if se:
        title, year = clean_title(stem[:se[2]])
        return {"kind": "episode", "title": title or show_hint or "", "year": year, "season": se[0], "episode": se[1], "hint": show_hint}
    am = ANIME_EP.search(stem)
    if am and (in_shows or season_hint):
        title, year = clean_title(stem[:am.start()])
        return {"kind": "episode", "title": title or show_hint or "", "year": year, "season": season_hint or 1,
                "episode": int(am.group(1)), "hint": show_hint}
    if in_shows or season_hint:
        nm = re.search(r"(?:^|\D)(\d{1,3})(?:\D|$)", stem)
        if nm:
            return {"kind": "episode", "title": show_hint or clean_title(stem)[0], "year": None, "season": season_hint or 1,
                    "episode": int(nm.group(1)), "hint": show_hint}
    title, year = clean_title(stem)
    if (not title or title.lower() in ("movie", "film", "video")) and show_hint:
        title, year = clean_title(parents[0])
    return {"kind": "movie", "title": title, "year": year, "season": None, "episode": None, "hint": show_hint}


def norm_title(t):
    t = (t or "").lower().replace("&", "and")
    t = re.sub(r"[’'`]", "", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return re.sub(r"\b(the|a|an)\b", " ", t).split()


def title_sim(a, b):
    na, nb = " ".join(norm_title(a)), " ".join(norm_title(b))
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ratio = difflib.SequenceMatcher(None, na, nb).ratio()
    sa, sb = set(na.split()), set(nb.split())
    jacc = len(sa & sb) / len(sa | sb)
    return max(ratio, jacc) * (0.97 if ratio < 1 else 1)


def tidy_settings():
    c = load_config()
    th = {"high": 0.9, "medium": 0.82, "low": 0.74}.get(c.get("match_threshold", "high"), 0.9)
    return {"auto_rename": c.get("auto_rename", True), "threshold": th, "level": c.get("match_threshold", "high")}


def tmdb_candidates(parsed, extra_query=None):
    kind = "tv" if parsed["kind"] == "episode" else "movie"
    queries = []
    for q in [parsed.get("title"), parsed.get("hint"), extra_query]:
        if q and q not in queries:
            queries.append(q)
    found = {}
    for q in queries:
        attempts = []
        if parsed.get("year"):
            attempts.append({"query": q, ("first_air_date_year" if kind == "tv" else "year"): parsed["year"]})
        attempts.append({"query": q})
        for params in attempts:
            try:
                res = tmdb_cached(f"/search/{kind}", {**params, "include_adult": "false"}, ttl=7 * 86400).get("results") or []
            except NoKey:
                raise
            except Exception:
                res = []
            for r in res[:10]:
                found.setdefault(r["id"], (r, q))
    out = []
    for r, q in found.values():
        name = r.get("title") or r.get("name") or ""
        date = r.get("release_date") or r.get("first_air_date") or ""
        year = int(date[:4]) if date[:4].isdigit() else None
        sim = max(title_sim(q, name), title_sim(q, r.get("original_title") or r.get("original_name") or ""))
        main = re.split(r":| - ", name)[0]
        if main != name:   # "Frieren" vs "Frieren: Beyond Journey's End"
            sim = max(sim, title_sim(q, main) * 0.96)
        yb = 0.0
        if parsed.get("year") and year:
            d = abs(parsed["year"] - year)
            yb = 0.12 if d == 0 else 0.05 if d == 1 else -0.25
        pop = min(1.0, math.log10((r.get("vote_count") or 0) + 1) / 4)
        score = max(0.0, min(1.0, sim * 0.88 + yb + pop * 0.06))
        out.append({"tmdb_id": r["id"], "kind": "show" if kind == "tv" else "movie", "title": name, "year": year,
                    "overview": (r.get("overview") or "")[:220], "poster": img(r.get("poster_path"), "w185"),
                    "score": round(score, 3), "sim": round(sim, 3), "votes": r.get("vote_count") or 0})
    out.sort(key=lambda c: -c["score"])
    return out[:6]


def decide(cands, threshold):
    if not cands:
        return None
    top = cands[0]
    second = cands[1]["score"] if len(cands) > 1 else 0
    # several near-identical titles (remakes, US/UK versions) without a year to tell them apart -> ask
    twins = [c for c in cands[1:] if c["sim"] >= top["sim"] - 0.02 and c["sim"] >= 0.9]
    if top["score"] >= threshold and top["score"] - second >= 0.08 and not (twins and top["score"] - second < 0.15):
        return top
    return None


def _episode_exists(tmdb_id, season, episode):
    """Does this show have that SxxEyy on TMDB? None when unknown (no data / error)."""
    try:
        sd = tmdb_cached(f"/tv/{int(tmdb_id)}/season/{int(season)}", ttl=7 * 86400)
    except NoKey:
        raise
    except Exception:
        return False
    eps = sd.get("episodes") if isinstance(sd, dict) else None
    if not eps:
        return False
    return any(e.get("episode_number") == int(episode) for e in eps)


def decide_smart(cands, threshold, parsed):
    """decide() plus tie-breakers for the 'Sherlock 94% vs SHErlock 89%' case: exact title equality, the
    file's year, whether the show actually has that season/episode on TMDB, then a clear popularity lead."""
    pick = decide(cands, threshold)
    if pick or not cands or not parsed:
        return pick
    want = " ".join(norm_title(parsed.get("title") or parsed.get("hint") or ""))
    if not want:
        return None
    near = [c for c in cands[:4] if c["score"] >= threshold - 0.12]
    exact = [c for c in near if " ".join(norm_title(c["title"])) == want]
    if not exact:
        return None
    if parsed.get("year"):
        same_year = [c for c in exact if c.get("year") == parsed["year"]]
        if len(same_year) == 1:
            return same_year[0]
    if parsed.get("kind") == "episode" and parsed.get("season") and parsed.get("episode"):
        has = [c for c in exact if _episode_exists(c["tmdb_id"], parsed["season"], parsed["episode"])]
        if len(has) == 1:
            return has[0]
        if has:
            exact = has
    if len(exact) == 1 and exact[0]["score"] >= threshold - 0.05:
        return exact[0]
    exact = sorted(exact, key=lambda c: -(c.get("votes") or 0))
    if len(exact) >= 2 and (exact[0].get("votes") or 0) >= 10 * max(1, exact[1].get("votes") or 0) and exact[0]["score"] >= threshold - 0.08:
        return exact[0]
    return None


MATCH_MEMORY = DATA / "match_memory.json"
_memory_lock = threading.Lock()


def _mem_keys(parsed):
    """Memory keys for a parsed file name: shows by name; films by name + year."""
    if not parsed:
        return []
    kind = "show" if parsed.get("kind") == "episode" else "movie"
    keys = []
    for t in (parsed.get("title"), parsed.get("hint")):
        n = " ".join(norm_title(t or ""))
        if not n:
            continue
        k = f"{kind}|{n}" + (f"|{parsed.get('year')}" if kind == "movie" and parsed.get("year") else "")
        if k not in keys:
            keys.append(k)
    return keys


def load_memory():
    return (read_json(MATCH_MEMORY).get("matches") or {}) if MATCH_MEMORY.exists() else {}


def remember_match(parsed, cand):
    keys = _mem_keys(parsed)
    if not keys or not cand.get("tmdb_id"):
        return
    with _memory_lock:
        mem = load_memory()
        for k in keys:
            mem[k] = {"tmdb_id": int(cand["tmdb_id"]), "kind": cand.get("kind") or ("show" if k.startswith("show|") else "movie"),
                      "title": cand.get("title") or "", "at": time.time()}
        DATA.mkdir(parents=True, exist_ok=True)
        write_json(MATCH_MEMORY, {"matches": mem})


def recall_match(parsed, mem=None):
    mem = load_memory() if mem is None else mem
    for k in _mem_keys(parsed):
        m = mem.get(k)
        if m:
            return {"tmdb_id": m["tmdb_id"], "kind": m["kind"], "title": m.get("title", ""), "score": 1.0, "memory": True}
    return None


def show_folder_match(vr):
    """An episode inside a show folder whose info.json is already linked to TMDB belongs to that show."""
    try:
        f = lib_path(vr)
        root = root_of(f)[0] or root_by_id("main")
        _m, shows = root_dirs(root)
        par = f.parent
        sdir = par if par.parent == shows else par.parent if par.parent.parent == shows else None
        if not sdir:
            return None
        info = read_json(sdir / "info.json") if (sdir / "info.json").exists() else {}
        if info.get("tmdb_id"):
            return {"tmdb_id": int(info["tmdb_id"]), "kind": "show", "title": info.get("title") or sdir.name, "score": 1.0, "folder": True}
    except Exception:
        return None
    return None


def review_group_key(vr, parsed):
    """Files that are clearly the same thing share one review question: episodes by show name + folder,
    films by name + year + folder (multi-part / duplicate copies)."""
    p = parsed or {}
    n = " ".join(norm_title(p.get("title") or p.get("hint") or "")) or Path(vr).stem.lower()
    parts = vr.split("/")
    if p.get("kind") == "episode":
        # show folder (shows/<Show>/...), or the folder a loose batch was dropped into
        try:
            i = parts.index("shows")
            place = "/".join(parts[:i + 2]) if len(parts) > i + 2 else "/".join(parts[:i + 1])
        except ValueError:
            place = "/".join(parts[:-1])
        return f"show|{n}|{place.split('/')[0] if place.startswith('@') else ''}"
    return f"movie|{n}|{p.get('year') or ''}|{'/'.join(parts[:-1])}"


RENAME_LOG = DATA / "rename_log.json"
REVIEW_FILE = DATA / "review.json"
TIDY_SEEN = DATA / "tidy_seen.json"
TIDY_KEPT = DATA / "tidy_kept.json"   # files the user chose to "Keep as is"


def kept_set():
    return set(read_json(TIDY_KEPT).get("kept", [])) if TIDY_KEPT.exists() else set()
_tidy_lock = threading.Lock()
TIDY_JOB = {"id": None, "status": "idle", "total": 0, "done": 0, "applied": 0, "review": 0, "errors": [], "preview": [], "mode": ""}


def safe_fs_name(name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", str(name))
    name = name.replace(":", " -")
    return re.sub(r"\s{2,}", " ", name).strip().strip(".")[:180] or "Untitled"


def unique_path(p):
    if not p.exists():
        return p
    n = 2
    while True:
        c = p.with_name(f"{p.stem} ({n}){p.suffix}")
        if not c.exists():
            return c
        n += 1


def sidecars(video):
    """Subtitles/thumbs/json that belong to a video: same stem + '.' + anything."""
    out = []
    try:
        for f in video.parent.iterdir():
            if f != video and f.is_file() and f.name.startswith(video.stem + ".") and f.suffix.lower() not in VIDEO_EXT:
                out.append(f)
    except OSError:
        pass
    return out


def move_file(src, dst, log):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst = unique_path(dst)
    shutil.move(str(src), str(dst))           # copy+delete across drives, rename on the same drive
    log["moves"].append({"from": rel(src), "to": rel(dst)})
    return dst


def log_key(path):
    """Paths in the undo log: library ids, or 'abs:' for Nimbus's own overlay files."""
    try:
        return rel(path)
    except ValueError:
        return "abs:" + str(path)


def log_path(key):
    if str(key).startswith("abs:"):
        pth = Path(key[4:])
        if not str(pth.resolve()).startswith(str(DATA.resolve())):
            raise ValueError("Bad undo entry")
        return pth
    return lib_path(key)


def write_info_logged(path, info, log):
    before = path.read_text("utf-8") if path.exists() else None
    if not any(x["path"] == log_key(path) for x in log["infos"]):
        log["infos"].append({"path": log_key(path), "before": before})
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, info)


def target_for(video, cand, parsed):
    """Where a file should live once matched, plus the TMDB details used."""
    root = root_of(video)[0] or root_by_id("main")
    MOVIES_, SHOWS_ = root_dirs(root)
    if cand["kind"] == "movie":
        d = tmdb_cached(f"/movie/{int(cand['tmdb_id'])}", {"append_to_response": "credits,release_dates"}, ttl=7 * 86400)
        title = safe_fs_name(d.get("title") or cand["title"])
        date = d.get("release_date") or ""
        base = f"{title} ({date[:4]})" if date[:4].isdigit() else title
        return MOVIES_ / base / (base + video.suffix.lower()), d, None
    d = tmdb_cached(f"/tv/{int(cand['tmdb_id'])}", {"append_to_response": "credits,content_ratings"}, ttl=7 * 86400)
    show = safe_fs_name(d.get("name") or cand["title"])
    sn, en = parsed.get("season") or 1, parsed.get("episode") or 1
    ep_name = ""
    try:
        sd = tmdb_cached(f"/tv/{d['id']}/season/{sn}", ttl=7 * 86400)
        ep = next((e for e in sd.get("episodes", []) if e.get("episode_number") == en), None)
        ep_name = safe_fs_name(ep.get("name")) if ep and ep.get("name") else ""
    except Exception:
        pass
    fname = f"{show} - S{sn:02d}E{en:02d}" + (f" - {ep_name}" if ep_name else "")
    return SHOWS_ / show / f"Season {sn}" / (fname + video.suffix.lower()), d, show


def apply_match(video_rel, cand, parsed, log):
    video = lib_path(video_rel)
    if not inside_lib(video) or not is_video(video):
        raise ValueError("File not found")
    dst, d, show = target_for(video, cand, parsed)
    root = root_of(video)[0] or root_by_id("main")
    MOVIES, SHOWS = root_dirs(root)
    if read_only_root(root):
        # this folder is hands-off: link the title to TMDB in Nimbus's own data, never touch the files
        if not VIDEO_INDEX:
            scan_library()
        key = VIDEO_INDEX.get(video_rel) or video_rel
        ipath = overlay_path(key)
        OVERLAY_DIR.mkdir(parents=True, exist_ok=True)
        info = read_json(ipath) if ipath.exists() else {}
        is_show = cand["kind"] != "movie"
        if not is_show or info.get("tmdb_id") != d["id"]:
            info.setdefault("added", time.time())
            apply_tmdb(info, d, is_show)
            write_info_logged(ipath, info, log)
        invalidate_scan()
        return video_rel
    old_dir = video.parent
    side = sidecars(video)
    if dst.resolve() != video.resolve():
        new_video = move_file(video, dst, log)
        for sc in side:  # keep language suffixes: Old.en.srt -> New.en.srt
            move_file(sc, new_video.with_name(new_video.stem + sc.name[len(video.stem):]), log)
    else:
        new_video = video
    # metadata
    if cand["kind"] == "movie":
        ipath = new_video.parent / "info.json"
        old_info = read_json(old_dir / "info.json") if old_dir != new_video.parent and old_dir.parent == MOVIES else {}
        info = {**old_info, **read_json(ipath)}
        info.setdefault("added", time.time())
        apply_tmdb(info, d, False)
        write_info_logged(ipath, info, log)
        # bring artwork from the old folder along, then tidy away the empty folder
        if old_dir != new_video.parent and old_dir.parent == MOVIES:
            for art in list(old_dir.iterdir()):
                if art.is_file() and art.stem in ("poster", "backdrop", "logo", "fanart", "cover") and not (new_video.parent / art.name).exists():
                    move_file(art, new_video.parent / art.name, log)
            remove_if_empty(old_dir, log, extra_ok={"info.json"})
    else:
        sdir = SHOWS / show
        ipath = sdir / "info.json"
        info = read_json(ipath)
        if info.get("tmdb_id") != d["id"]:
            info.setdefault("added", time.time())
            apply_tmdb(info, d, True)
            write_info_logged(ipath, info, log)
        old_show = old_dir if old_dir.parent == SHOWS else old_dir.parent if old_dir.parent.parent == SHOWS else None
        remove_if_empty(old_dir, log, extra_ok={"info.json"} if old_dir == old_show else ())
        if old_show and old_show.exists() and old_show.resolve() != sdir.resolve():
            # the show was uploaded under another name: bring its artwork across, drop the empty folder
            for art in list(old_show.iterdir()):
                if art.is_file() and art.stem in ("poster", "backdrop", "logo", "fanart", "cover") and not (sdir / art.name).exists():
                    move_file(art, sdir / art.name, log)
            if not any(x for x in old_show.rglob("*") if x.is_file() and is_video(x)):
                for sub in [x for x in old_show.iterdir() if x.is_dir()]:
                    remove_if_empty(sub, log)
                remove_if_empty(old_show, log, extra_ok={"info.json"})
    return rel(new_video)


def remove_if_empty(d, log, extra_ok=()):
    try:
        if not d.exists() or d in protected_dirs() or not inside_lib(d):
            return
        left = [x for x in d.iterdir() if not x.name.startswith(".")]
        if all(x.is_file() and x.name in extra_ok for x in left):
            for x in left:
                before = x.read_text("utf-8")
                log["deleted"].append({"path": rel(x), "content": before})
                x.unlink()
            for x in d.iterdir():   # .DS_Store etc.
                if x.is_file():
                    x.unlink()
            d.rmdir()
            log["dirs"].append(rel(d))
    except OSError:
        pass


def new_log(kind):
    return {"id": hashlib.sha1(str(time.time()).encode()).hexdigest()[:10], "at": time.time(), "kind": kind,
            "moves": [], "infos": [], "deleted": [], "dirs": []}


def save_log(log):
    if not (log["moves"] or log["infos"]):
        return
    with _tidy_lock:
        logs = read_json(RENAME_LOG).get("logs", []) if RENAME_LOG.exists() else []
        logs.append(log)
        DATA.mkdir(exist_ok=True)
        write_json(RENAME_LOG, {"logs": logs[-50:]})


def undo_last():
    with _tidy_lock:
        logs = read_json(RENAME_LOG).get("logs", []) if RENAME_LOG.exists() else []
        if not logs:
            raise ValueError("Nothing to undo")
        log = logs.pop()
        errors = []
        for d in reversed(log.get("dirs", [])):
            try:
                lib_path(d).mkdir(parents=True, exist_ok=True)
            except (OSError, ValueError) as e:
                errors.append(str(e))
        for x in log.get("deleted", []):
            try:
                lib_path(x["path"]).write_text(x["content"], "utf-8")
            except (OSError, ValueError) as e:
                errors.append(str(e))
        for mv in reversed(log["moves"]):
            try:
                src, dst = lib_path(mv["to"]), lib_path(mv["from"])
            except ValueError as e:
                errors.append(str(e))
                continue
            try:
                if src.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src), str(unique_path(dst)))
            except OSError as e:
                errors.append(f"{mv['to']}: {e}")
        for inf in log["infos"]:
            try:
                p = log_path(inf["path"])
                if inf["before"] is None:
                    p.unlink(missing_ok=True)
                else:
                    p.write_text(inf["before"], "utf-8")
            except (OSError, ValueError) as e:
                errors.append(str(e))
        # remove folders the tidy created that are now empty
        keep = protected_dirs()
        for mv in log["moves"]:
            try:
                d = lib_path(mv["to"]).parent
            except ValueError:
                continue
            for _ in range(2):
                try:
                    if d.exists() and d not in keep and not any(x for x in d.iterdir() if not x.name.startswith(".")):
                        for x in d.iterdir():
                            x.unlink()
                        d.rmdir()
                except OSError:
                    pass
                d = d.parent
        write_json(RENAME_LOG, {"logs": logs})
    invalidate_scan()
    return {"ok": True, "undone": len(log["moves"]) + len(log["infos"]), "errors": errors}


def load_review():
    return read_json(REVIEW_FILE).get("items", []) if REVIEW_FILE.exists() else []


def save_review(items):
    DATA.mkdir(exist_ok=True)
    write_json(REVIEW_FILE, {"items": items})


def tidy_status():
    rv = load_review()
    for r in rv:
        if not r.get("group"):
            r["group"] = review_group_key(r["video"], r.get("parsed"))
    return {"job": TIDY_JOB, "review": rv, "settings": tidy_settings(),
            "canUndo": bool(RENAME_LOG.exists() and read_json(RENAME_LOG).get("logs")), "tmdb": bool(load_config().get("tmdb_api_key"))}


def loose_show_files():
    """Episodes dropped straight into shows/ (not in a show folder yet)."""
    try:
        return [rel(f) for f in sorted(SHOWS.iterdir()) if is_video(f)]
    except OSError:
        return []


def untidy_videos():
    kept = kept_set()
    return [v for v in _untidy_videos() if v not in kept]


def _untidy_videos():
    out = loose_show_files()
    for t in scan_library()["titles"]:
        if read_only_root(root_of_rel(t["id"])):
            # hands-off folder: only titles that aren't linked to TMDB yet
            if not t.get("tmdbId"):
                out += [t["videoPath"]] if t["type"] == "movie" and t.get("videoPath") else [e["videoPath"] for e in t.get("episodes", [])]
            continue
        if t["type"] == "movie" and t.get("videoPath"):
            name = Path(t["videoPath"]).stem
            want = f"{t['title']} ({t['year']})" if t.get("year") else t["title"]
            if not t.get("tmdbId") or name != safe_fs_name(want):
                out.append(t["videoPath"])
        elif t["type"] == "show":
            for e in t["episodes"]:
                if not t.get("tmdbId") or not re.match(re.escape(safe_fs_name(t["title"])) + r" - S\d{2}E\d{2}", Path(e["videoPath"]).stem):
                    out.append(e["videoPath"])
    return out


def start_tidy(videos, mode="auto"):
    """mode: auto (apply confident, queue the rest), preview (just plan)."""
    if not load_config().get("tmdb_api_key"):
        raise ValueError("Matching needs a TMDB key - add one on the Home page or in Settings.")
    with _tidy_lock:
        if TIDY_JOB["status"] == "running":
            raise ValueError("A tidy is already running")
        TIDY_JOB.update(id=hashlib.sha1(str(time.time()).encode()).hexdigest()[:8], status="running", total=len(videos), done=0,
                        applied=0, review=0, errors=[], preview=[], mode=mode, at=time.time())
    threading.Thread(target=_tidy_run, args=(list(videos), mode), daemon=True).start()
    return TIDY_JOB["id"]


def _tidy_run(videos, mode):
    st = tidy_settings()
    log = new_log("tidy")
    review = [r for r in load_review() if r["video"] not in videos]

    mem = load_memory()

    def analyse(vr):
        parsed = parse_media_name(vr)
        known = recall_match(parsed, mem) or (show_folder_match(vr) if parsed.get("kind") == "episode" else None)
        cands = [known] if known else tmdb_candidates(parsed)
        if not known and parsed.get("kind") == "episode" and cands:
            decide_smart(cands, st["threshold"], parsed)   # warms the season lookups off the main loop
        return vr, parsed, cands

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:   # gentle on TMDB's rate limit
            for fut in concurrent.futures.as_completed([ex.submit(analyse, v) for v in videos]):
                try:
                    vr, parsed, cands = fut.result()
                except NoKey:
                    TIDY_JOB["errors"].append("No TMDB key")
                    break
                except Exception as e:
                    TIDY_JOB["errors"].append(str(e)[:200])
                    TIDY_JOB["done"] += 1
                    continue
                pick = (recall_match(parsed, mem) if parsed.get("kind") != "episode" else
                        (show_folder_match(vr) or recall_match(parsed, mem))) or decide_smart(cands, st["threshold"], parsed)
                vroot = root_of_rel(vr)
                if mode == "preview":
                    to = None
                    if pick and not read_only_root(vroot):
                        try:
                            to = rel(target_for(lib_path(vr), pick, parsed)[0])
                        except Exception:
                            pass
                    TIDY_JOB["preview"].append({"video": vr, "parsed": parsed, "pick": pick, "to": to, "candidates": cands,
                                                "linkOnly": read_only_root(vroot)})
                elif pick and (read_only_root(vroot) or (vroot or {}).get("rename", st["auto_rename"])):
                    try:
                        apply_match(vr, pick, parsed, log)
                        TIDY_JOB["applied"] += 1
                    except Exception as e:
                        TIDY_JOB["errors"].append(f"{Path(vr).name}: {e}"[:200])
                else:
                    review.append({"video": vr, "name": Path(vr).name, "parsed": parsed, "candidates": cands, "at": time.time(),
                                   "group": review_group_key(vr, parsed)})
                    TIDY_JOB["review"] += 1
                TIDY_JOB["done"] += 1
    finally:
        save_log(log)
        invalidate_scan()
        if mode != "preview":
            save_review(review)
        seen = set(read_json(TIDY_SEEN).get("seen", [])) if TIDY_SEEN.exists() else set()
        seen.update(videos)
        write_json(TIDY_SEEN, {"seen": sorted(seen)})
        TIDY_JOB["status"] = "done"
        TIDY_JOB["log"] = log["id"]


def apply_choices(items):
    """Apply chosen matches from the review popup or the tidy preview."""
    log = new_log("manual")
    review = load_review()
    results = []
    confirmed = []
    for it in items:
        vr = it["video"]
        try:
            if it.get("action") in ("keep", "skip"):
                if it.get("action") == "keep":
                    k = kept_set()
                    k.add(vr)
                    DATA.mkdir(exist_ok=True)
                    write_json(TIDY_KEPT, {"kept": sorted(k)})
                results.append({"video": vr, "ok": True})
            else:
                parsed = it.get("parsed") or parse_media_name(vr)
                if it.get("season"):
                    parsed["season"], parsed["episode"] = int(it["season"]), int(it.get("episode") or parsed.get("episode") or 1)
                cand = {"tmdb_id": int(it["tmdb_id"]), "kind": it.get("kind", "movie"), "title": it.get("title", "")}
                if cand["kind"] == "show" and parsed["kind"] != "episode":
                    parsed = {**parsed, "kind": "episode", "season": parsed.get("season") or 1, "episode": parsed.get("episode") or 1}
                new = apply_match(vr, cand, parsed, log)
                remember_match(parsed, cand)
                confirmed.append((parsed, cand))
                results.append({"video": vr, "ok": True, "to": new})
            review = [r for r in review if r["video"] != vr]
        except Exception as e:
            results.append({"video": vr, "ok": False, "error": str(e)[:200]})
    # Anything else waiting for review that is clearly the same show/film is filed the same way, no more questions.
    auto = []
    if confirmed and review:
        mem = load_memory()
        for r in list(review):
            pick = recall_match(r.get("parsed"), mem)
            if not pick:
                continue
            try:
                parsed = r.get("parsed") or parse_media_name(r["video"])
                if pick["kind"] == "show" and parsed.get("kind") != "episode":
                    continue
                new = apply_match(r["video"], pick, parsed, log)
                auto.append({"video": r["video"], "to": new, "title": pick.get("title", "")})
                review = [x for x in review if x["video"] != r["video"]]
            except Exception:
                pass
    save_log(log)
    save_review(review)
    out = {"ok": True, "results": results}
    if auto:
        titles = sorted({a["title"] for a in auto if a["title"]})
        out["auto"] = {"count": len(auto), "titles": titles, "videos": [a["video"] for a in auto], "undo": log["id"]}
    return out


_auto_tidy_last = [0.0]


def maybe_auto_tidy(titles):
    """Files dropped straight into the library get matched in the background (if a key and the setting allow)."""
    if time.time() - _auto_tidy_last[0] < 20 or TIDY_JOB["status"] == "running":
        return
    if not load_config().get("tmdb_api_key"):
        return
    _auto_tidy_last[0] = time.time()
    seen = set(read_json(TIDY_SEEN).get("seen", [])) if TIDY_SEEN.exists() else set()
    todo = [v for v in loose_show_files() if v not in seen] if tidy_settings()["auto_rename"] else []
    for t in titles:
        if t.get("tmdbId"):
            continue
        r_ = root_of_rel(t["id"])
        if r_ and r_["main"] and not tidy_settings()["auto_rename"]:
            continue
        if t["type"] == "movie" and t.get("videoPath") and t["videoPath"] not in seen:
            todo.append(t["videoPath"])
        elif t["type"] == "show":
            todo += [e["videoPath"] for e in t["episodes"] if e["videoPath"] not in seen]
    if todo:
        try:
            start_tidy(todo[:300], "auto")
        except ValueError:
            pass


# ---------------------------------------------------------------- library folder management
def save_config(cfg):
    write_json(CONFIG_FILE, cfg)
    invalidate_roots()
    invalidate_scan()


def _slug(name):
    s_ = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")[:20]
    return s_ or "folder"


def folder_tidy(rid):
    """Identify everything in one folder that isn't linked to TMDB yet (renaming only if that folder allows)."""
    if not load_config().get("tmdb_api_key") or TIDY_JOB["status"] == "running":
        return None
    kept = kept_set()
    todo = []
    for t in scan_library()["titles"]:
        ids = [t["id"]] + list(t.get("copies") or []) + list(t.get("merged") or [])
        if t.get("tmdbId") and not any(i.startswith(f"@{rid}/") for i in ids if not t["id"].startswith(f"@{rid}/")):
            continue
        if t["type"] == "movie" and t.get("videoPath", "") and t["videoPath"].startswith(f"@{rid}/") and not t.get("tmdbId"):
            todo.append(t["videoPath"])
        for e in t.get("episodes", []) or []:
            if e["videoPath"].startswith(f"@{rid}/") and not t.get("tmdbId"):
                todo.append(e["videoPath"])
    todo = [v for v in todo if v not in kept]
    if not todo:
        return None
    try:
        return start_tidy(todo[:400], "auto")
    except ValueError:
        return None


_SYSTEM_DIRS = ("/", "/etc", "/bin", "/sbin", "/usr", "/var", "/private", "/System", "/Library", "/dev", "/proc", "/sys",
                "/root", "/boot", "/Applications", "C:\\", "C:\\Windows", "C:\\Program Files", "C:\\Users")
_PRIVATE_SUBDIRS = (".ssh", ".gnupg", ".aws", ".config", ".kube", ".docker", "Library", "AppData", ".local", ".password-store")


def folder_refusal(real):
    """Why a folder can't be a library folder, or None. A library folder's videos, pictures and subtitles can be
    watched by everyone allowed on this server, so whole drives, home folders, system folders, private settings
    folders and Nimbus's own data are refused."""
    try:
        real = Path(real).resolve()
    except Exception:
        return "That folder can't be used"
    home = Path.home().resolve()
    bad = {Path(d) for d in _SYSTEM_DIRS} | {home, home.parent}
    if real in bad or len(real.parts) <= 1:
        return "Pick a folder with your films or shows in it, not a whole drive, home or system folder"
    for sub in _PRIVATE_SUBDIRS:
        try:
            real.relative_to(home / sub)
            return "That folder holds private settings, not films or shows"
        except ValueError:
            pass
    for own in (DATA, Path(CONFIG_FILE).parent):
        try:
            o = Path(own).resolve()
        except Exception:
            continue
        for a, b in ((real, o), (o, real)):
            try:
                a.relative_to(b)
                return f"That folder holds {BRAND}'s own data"
            except ValueError:
                pass
    return None


def folder_action(body):
    cfg = load_config()
    folders = list(cfg.get("library_folders", []) or [])
    act = body.get("action")
    if act == "drive":   # another Nimbus window (drive.command) asks the running one to show the Google Drive folder
        raw = str(body.get("path", "")).strip()
        if not raw:
            raise ValueError("No Drive folder given")
        register_drive(raw)
        invalidate_scan()
        return {"ok": True, "folders": [f for f in load_config().get("library_folders", [])]}
    if act == "add":
        raw = str(body.get("path", "")).strip()
        if not raw:
            raise ValueError("Pick a folder first")
        fp = Path(raw).expanduser()
        if not fp.is_dir():
            raise ValueError("That folder doesn't exist")
        try:
            next(os.scandir(fp), None)
        except PermissionError:
            raise ValueError(PRIVACY_HINT)
        real = fp.resolve()
        why = folder_refusal(real)
        if why:
            raise ValueError(why)
        for r in roots():
            if real == r["real"]:
                raise ValueError(f"That folder is already in {BRAND} ({r['name']})")
            try:
                real.relative_to(r["real"])
                raise ValueError(f"That folder is already inside “{r['name']}”")
            except ValueError as e:
                if "already" in str(e):
                    raise
            try:
                r["real"].relative_to(real)
                if not r["main"]:
                    raise ValueError(f"“{r['name']}” is inside that folder - remove it first, then add this one")
            except ValueError as e:
                if "inside that folder" in str(e):
                    raise
        name = (str(body.get("name") or "").strip() or fp.name)[:40]
        rid = body.get("id") or _slug(name)
        used = {f["id"] for f in folders} | {"main"}
        base, n = rid, 2
        while rid in used:
            rid, n = f"{base}-{n}", n + 1
        kind = body.get("kind") if body.get("kind") in ("auto", "movies", "shows") else "auto"
        folders.append({"id": rid, "path": str(fp), "name": name, "kind": kind, "rename": bool(body.get("rename", False)),
                        "remote": bool(body.get("remote", False))})
        cfg["library_folders"] = folders
        save_config(cfg)
        root = root_by_id(rid)
        ts, st = scan_root_cached(root)
        ROOT_STATUS[rid] = st
        job = folder_tidy(rid)
        return {"ok": True, "id": rid, "count": len(ts), "status": st, "job": job, "folders": folder_list()}
    rid = body.get("id")
    if rid == "main":
        if act == "update" and "rename" in body:
            cfg["auto_rename"] = bool(body["rename"])
            save_config(cfg)
            return {"ok": True, "folders": folder_list()}
        if act == "rescan":
            invalidate_scan()
            scan_library()
            return {"ok": True, "job": folder_tidy("main"), "folders": folder_list()}
        raise ValueError("The main library can't be removed")
    f = next((x for x in folders if x["id"] == rid), None)
    if not f:
        raise ValueError("Unknown folder")
    if act == "update":
        for k in ("name", "kind", "rename"):
            if k in body:
                f[k] = body[k] if k != "rename" else bool(body[k])
        save_config(cfg)
        return {"ok": True, "folders": folder_list()}
    if act == "remove":                       # only forgets the folder - files are never touched
        cfg["library_folders"] = [x for x in folders if x["id"] != rid]
        save_config(cfg)
        ROOT_STATUS.pop(rid, None)
        return {"ok": True, "folders": folder_list()}
    if act == "rescan":
        invalidate_scan()
        scan_library()
        return {"ok": True, "job": folder_tidy(rid), "folders": folder_list()}
    raise ValueError("Unknown action")


def register_drive(path):
    """Called when Nimbus is started by drive.command: the Google Drive mount becomes an extra library folder."""
    fp = Path(path).expanduser()
    cfg = load_config()
    folders = [x for x in (cfg.get("library_folders") or []) if x.get("id") != "gdrive"]
    old = next((x for x in (cfg.get("library_folders") or []) if x.get("id") == "gdrive"), {})
    folders.append({"id": "gdrive", "path": str(fp), "name": old.get("name") or "Google Drive", "kind": old.get("kind", "auto"),
                    "rename": old.get("rename", True), "remote": True})
    cfg["library_folders"] = folders
    save_config(cfg)


def reveal_path(p):
    """Open Finder at a library file (highlighted) or folder. p = internal path, title id or episode id."""
    p = p.split("/~show/")[0].strip()
    if not p:
        return {"error": "Nothing to show"}
    try:
        f = lib_path(p)
    except ValueError as e:
        return {"error": str(e)}
    if not inside_lib(f):
        return {"error": "That's outside your library folders"}
    if not f.exists():
        return {"error": "That file isn't there any more (is the drive connected?)"}
    try:
        if sys.platform == "darwin":
            cmd = ["open", str(f)] if f.is_dir() else ["open", "-R", str(f)]
        elif os.name == "nt":
            cmd = ["explorer", str(f)] if f.is_dir() else ["explorer", "/select,", str(f)]
        else:
            cmd = ["xdg-open", str(f if f.is_dir() else f.parent)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
        if r.returncode != 0 and os.name != "nt":   # explorer.exe returns 1 even on success
            if sys.platform != "darwin":
                return {"error": "Opening folders isn't supported on this computer"}
            return {"error": (r.stderr or "Couldn't open Finder").strip()[:200]}
    except FileNotFoundError:
        return {"error": "Opening folders isn't supported on this computer"}
    except subprocess.TimeoutExpired:
        return {"ok": True}
    return {"ok": True, "path": str(f)}


def _entry_is_video(e):
    """Cheap video check for os.scandir entries (no extra stat on slow drives)."""
    n = e.name
    if n.startswith(".") or os.path.splitext(n)[1].lower() not in VIDEO_EXT:
        return False
    try:
        return e.is_file()
    except OSError:
        return False


BROWSE_MAX_DIRS = 300


def browse_dirs(path):
    """Folder picker for Settings → Library folders (only for the computer running Nimbus).
    Never raises: problems come back as {"error"/"denied"/"hint"} with the shortcuts still filled in."""
    home = Path.home()
    shortcuts = [{"name": "Home", "path": str(home), "icon": "home"}]
    for nm, icon in (("Movies", "film"), ("Downloads", "down"), ("Desktop", "desk"), ("Documents", "doc")):
        try:
            if (home / nm).is_dir():
                shortcuts.append({"name": nm, "path": str(home / nm), "icon": icon})
        except OSError:
            pass
    try:
        if (home / "NimbusDrive").is_dir():
            shortcuts.append({"name": "Google Drive (rclone)", "path": str(home / "NimbusDrive"), "icon": "cloud"})
    except OSError:
        pass
    vol = Path("/Volumes")
    try:
        if vol.is_dir():
            shortcuts.append({"name": "Drives", "path": str(vol), "icon": "drive"})
            for v in sorted(vol.iterdir()):
                if v.name not in ("Macintosh HD", "Recovery", "Preboot", "VM", "Data") and not v.name.startswith(".") and v.is_dir():
                    shortcuts.append({"name": v.name, "path": str(v), "icon": "drive"})
    except OSError:
        pass
    try:
        cur = Path(os.path.expanduser(str(path).strip())) if path and str(path).strip() else home
        if not cur.is_absolute():
            cur = home / cur
        cur = Path(os.path.normpath(str(cur)))
    except Exception:
        cur = home
    out = {"path": str(cur), "parent": str(cur.parent) if cur.parent != cur else None, "shortcuts": shortcuts,
           "crumbs": [{"name": (x.name or "/"), "path": str(x)} for x in reversed([cur] + list(cur.parents))],
           "dirs": [], "videos": 0, "error": "", "denied": False, "hint": "", "more": False}
    try:
        if not cur.is_dir():
            out["error"] = "That folder doesn't exist (or the drive isn't connected)."
            return out
        items = sorted(os.scandir(cur), key=lambda e: e.name.lower())
    except PermissionError:
        out.update(denied=True, hint=PRIVACY_HINT, error=PRIVACY_HINT)
        return out
    except OSError as e:
        out["error"] = f"Couldn't open that folder ({e.strerror or e})"
        return out
    dirs, vids = [], 0
    for e in items:
        if e.name.startswith(".") or e.name.endswith((".app", ".photoslibrary", ".musiclibrary")):
            continue
        try:
            if e.is_dir():
                dirs.append(e)
            elif _entry_is_video(e):
                vids += 1
        except OSError:
            continue
    out["videos"] = vids
    out["more"] = len(dirs) > BROWSE_MAX_DIRS
    for i, e in enumerate(dirs[:BROWSE_MAX_DIRS]):
        d = {"name": e.name, "path": e.path, "dirs": 0, "videos": 0, "locked": False, "denied": False}
        if i < 150:   # counting inside every subfolder is slow on network drives, so only the first 150
            try:
                with os.scandir(e.path) as it:
                    for n, c in enumerate(it):
                        if n > 400:
                            break
                        if c.name.startswith("."):
                            continue
                        try:
                            if c.is_dir():
                                d["dirs"] += 1
                            elif _entry_is_video(c):
                                d["videos"] += 1
                        except OSError:
                            pass
            except PermissionError:
                d.update(locked=True, denied=True, hint=PRIVACY_HINT)
            except OSError:
                pass
        out["dirs"].append(d)
    return out


# ---------------------------------------------------------------- profiles
AVATAR_COLORS = 8
AVATAR_FACES = 6


EPTHUMB_DIR = DATA / "epthumbs"


def show_node(tid):
    tid = live_title_id(tid)
    node = lib_path(tid.split("/~show/")[0]) if is_virtual(tid) else lib_path(tid)
    if not inside_lib(node) or not node.exists():
        raise ValueError("Unknown title")
    return node


def can_rename_title(tid):
    """Files may be renamed for real show folders in the built-in library or in folders with tidy on."""
    if is_virtual(tid):
        return False
    r = root_of_rel(tid)
    return r is not None and (r["main"] or r["rename"])


def edit_episodes(body):
    """Episode editor: numbers, titles, descriptions, hide/restore, skip-intro and (optionally) file renames."""
    tid = body["id"]
    node = show_node(tid)
    ipath = info_path_for(node, tid)
    info = read_json(ipath) if ipath.exists() else title_info(node, tid)
    meta = info.setdefault("episodes", {})
    epfiles = info.setdefault("epfiles", {})
    if "skipIntro" in body:
        si = body["skipIntro"]
        if si and si.get("end"):
            info["skipIntro"] = {"start": float(si.get("start") or 0), "end": float(si["end"])}
        else:
            info.pop("skipIntro", None)
    rename = bool(body.get("rename")) and can_rename_title(tid)
    log = new_log("edit") if rename else None
    renamed = 0
    for e in body.get("episodes", []):
        vp = e["videoPath"]
        f = lib_path(vp)
        if not inside_lib(f) or not f.is_file() or not str(f.resolve()).startswith(str(node.resolve())):
            raise ValueError("That episode isn't part of this show")
        s_, n_ = int(e.get("season") or 1), int(e.get("episode") or 1)
        key = f"S{s_:02d}E{n_:02d}"
        cur = dict(meta.get(key, {}))
        if "title" in e:
            cur["title"] = str(e["title"] or "").strip() or None
        if "description" in e:
            cur["description"] = str(e["description"] or "").strip()
        meta[key] = {k: v for k, v in cur.items() if v not in (None,)}
        ov = dict(epfiles.get(vp, {}))
        ov["season"], ov["episode"] = s_, n_
        if "hidden" in e:
            if e["hidden"]:
                ov["hidden"] = True
            else:
                ov.pop("hidden", None)
        if e.get("clearThumb"):
            ov.pop("thumb", None)
        if rename and not ov.get("hidden"):
            title = safe_fs_name(meta[key].get("title") or "") if meta[key].get("title") else ""
            dst = node / f"Season {s_}" / (key + (f" - {title}" if title else "") + f.suffix.lower())
            if dst != f:
                side = sidecars(f)
                new = move_file(f, dst, log)
                for sc in side:
                    move_file(sc, new.with_name(new.stem + sc.name[len(f.stem):]), log)
                remove_if_empty(f.parent, log)
                renamed += 1
                old_ov = ov
                epfiles.pop(vp, None)
                vp = rel(new)
                ov = {k: v for k, v in old_ov.items() if k in ("thumb", "season", "episode")}  # undo keeps the numbering
        epfiles[vp] = ov
    info["epfiles"] = {k: v for k, v in epfiles.items() if v}
    ipath.parent.mkdir(parents=True, exist_ok=True)
    write_json(ipath, info)
    if log:
        save_log(log)
    invalidate_scan()
    return {"ok": True, "renamed": renamed, "canRename": can_rename_title(tid)}


def episodes_from_tmdb(tid):
    """Fetch titles, descriptions and pictures for every season this show has (overwrites them)."""
    node = show_node(tid)
    ipath = info_path_for(node, tid)
    info = read_json(ipath) if ipath.exists() else title_info(node, tid)
    if not info.get("tmdb_id"):
        tmdb_fetch(tid)
        info = read_json(ipath) if ipath.exists() else title_info(node, tid)
    if not info.get("tmdb_id"):
        raise ValueError("Couldn't find this show on TMDB")
    t = find_title(tid) or {}
    seasons = sorted({e["season"] for e in (t.get("episodes") or [])} | {e["season"] for e in (t.get("hiddenEpisodes") or [])}) or [1]
    eps = info.setdefault("episodes", {})
    n = 0
    for sn in seasons:
        try:
            sd = tmdb_cached(f"/tv/{int(info['tmdb_id'])}/season/{sn}", ttl=3600)
        except Exception:
            continue
        for e in sd.get("episodes", []):
            k = f"S{sn:02d}E{e['episode_number']:02d}"
            cur = eps.setdefault(k, {})
            cur["title"] = e.get("name") or cur.get("title")
            cur["description"] = e.get("overview", "") or cur.get("description", "")
            if e.get("runtime"):
                cur["runtime"] = e["runtime"]
            if e.get("still_path"):
                cur["still"] = img(e["still_path"], "w780")
            n += 1
    info["stills_v"] = 1
    write_json(ipath, info)
    invalidate_scan()
    return {"ok": True, "updated": n}


def save_episode_thumb(tid, vp, data, ext):
    """Custom episode picture: next to the file when Nimbus may write there, otherwise in Nimbus's data."""
    node = show_node(tid)
    f = lib_path(vp)
    if not inside_lib(f) or not f.is_file():
        raise ValueError("Unknown episode")
    ipath = info_path_for(node, tid)
    info = read_json(ipath) if ipath.exists() else title_info(node, tid)
    ov = info.setdefault("epfiles", {}).setdefault(vp, {})
    if can_rename_title(tid):
        for e in IMAGE_EXT + [".thumb.jpg"]:
            old = f.with_name(f.stem + e)
            if old.exists():
                old.unlink()
        dest = f.with_name(f.stem + ext)
        dest.write_bytes(data)
        ov.pop("thumb", None)
        url = media_url(dest)
    else:
        EPTHUMB_DIR.mkdir(parents=True, exist_ok=True)
        name = hashlib.sha1((vp + str(time.time())).encode()).hexdigest()[:20] + ext
        (EPTHUMB_DIR / name).write_bytes(data)
        url = "/api/epthumb?f=" + name
        ov["thumb"] = url
    if not ov:
        info["epfiles"].pop(vp, None)
    write_json(ipath, info)
    invalidate_scan()
    return {"ok": True, "url": url}


def load_profiles():
    return read_json(PROFILES_FILE).get("profiles", []) if PROFILES_FILE.exists() else []


def save_profiles(profiles):
    DATA.mkdir(exist_ok=True)
    write_json(PROFILES_FILE, {"profiles": profiles})


def profile_action(body, owner=None):
    """owner = the signed-in user's id once accounts are set up (their profiles only); None = no accounts yet."""
    with STATE_LOCK:
        everyone = load_profiles()
        profiles = [p for p in everyone if p.get("owner") == owner] if owner else everyone
        others = [p for p in everyone if p.get("owner") != owner] if owner else []
        action = body.get("action")
        name = re.sub(r"[\x00-\x1f<>]", "", str(body.get("name", ""))).strip()[:20]
        color = int(body.get("color", 0)) % AVATAR_COLORS
        face = int(body.get("face", 0)) % AVATAR_FACES
        if action == "create":
            cap = accounts.MAX_PROFILES_PER_ACCOUNT if owner else MAX_PROFILES
            if len(profiles) >= cap:
                raise ValueError(f"You can have up to {cap} profiles")
            if not name:
                raise ValueError("Give the profile a name")
            pid = "p" + str(int(time.time() * 1000))[-9:]
            while any(p["id"] == pid for p in everyone):   # two profiles made in the same millisecond
                pid = "p" + str(int(pid[1:]) + 1)[-9:]
            profiles.append({"id": pid, "name": name, "color": color, "face": face, "kids": bool(body.get("kids"))})
            if body.get("avatar"):
                profiles[-1]["avatar"] = nimbus_avatars.clean_ref(body.get("avatar"))
            if owner:
                profiles[-1]["owner"] = owner
        elif action == "update":
            for p in profiles:
                if p["id"] == body.get("id"):
                    if name:
                        p["name"] = name
                    p["color"], p["face"], p["kids"] = color, face, bool(body.get("kids"))
                    if "avatar" in body:
                        p["avatar"] = nimbus_avatars.clean_ref(body.get("avatar"), p.get("avatar", ""))
        elif action == "delete":
            pid = body.get("id")
            mine = any(p["id"] == pid for p in profiles)
            profiles = [p for p in profiles if p["id"] != pid]
            f = state_file(pid) if mine else None
            if f and f.exists():
                f.unlink()
            if f:
                (DATA / "sync" / f"{pid}.json").unlink(missing_ok=True)   # a reused profile id starts a fresh sync history
            try:
                nimbus_recs.forget(pid)
            except Exception:
                pass
        else:
            raise ValueError("Unknown action")
        save_profiles(others + profiles)
        nimbus_avatars.sweep(DATA, others + profiles)
        return {"ok": True, "profiles": profiles}


def profile_avatar(pid, owner, data=None):
    """Set (data = image bytes) or clear (None) a profile's uploaded picture. Only the profile's own account may."""
    with STATE_LOCK:
        everyone = load_profiles()
        p = next((x for x in everyone if x["id"] == pid and (not owner or x.get("owner") == owner)), None)
        if p is None:
            raise ValueError("Unknown profile")
        if data is None:
            if str(p.get("avatar", "")).startswith("up:"):
                p["avatar"] = ""
        else:
            p["avatar"] = nimbus_avatars.store(DATA, data)
        save_profiles(everyone)
        nimbus_avatars.sweep(DATA, everyone)
        return {"ok": True, "profile": p, "profiles": [x for x in everyone if not owner or x.get("owner") == owner]}


def state_file(pid):
    if not re.fullmatch(r"p\d{1,12}", str(pid or "")):
        return None
    return STATE_DIR / f"{pid}.json"


def get_state(pid):
    f = state_file(pid)
    st = read_json(f) if f and f.exists() else {}
    out = {"progress": st.get("progress", {}), "mylist": st.get("mylist", []),
           "likes": st.get("likes", {}), "plays": st.get("plays", {}), "prefs": st.get("prefs", {})}
    out["lists"] = _norm_lists(st.get("lists"), out["mylist"])
    out["mylist"] = [i["key"] for i in out["lists"][0]["items"]]   # "My List" is always the first list
    # 1-10 ratings (replace 👍). Old likes become an 8 once; see recs.py.
    out["ratings"] = {k: v for k, v in (st.get("ratings") or {}).items() if isinstance(v, int) and 1 <= v <= 10}
    out["ratedAt"] = st.get("ratedAt") or {}
    out["ratingsMigrated"] = bool(st.get("ratingsMigrated"))
    if not out["ratingsMigrated"]:
        for k, v in out["likes"].items():
            if v and k not in out["ratings"]:
                out["ratings"][k] = 8
        out["ratingsMigrated"] = True
    return out


# ---- named lists ("My List", "MCU", "Watch soon"...). The first list (id "mylist") is the classic My List:
# the old `mylist` array in /api/state stays in sync with it, so older clients and the app bridge keep working.
LIST_DEFAULT_ID = "mylist"
MAX_LISTS, MAX_LIST_ITEMS = 50, 2000
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def _clean_text(v, n):
    return _CTRL.sub("", str(v or "")).strip()[:n]


def _clean_key(k):
    k = str(k or "")
    if not k or len(k) > 500 or _CTRL.search(k):
        raise ValueError("Bad title")
    return k


def _norm_lists(lists, mylist=None):
    """Valid list-of-lists with the default "My List" first; builds it from the old mylist array if needed."""
    out, seen = [], set()
    for l in lists if isinstance(lists, list) else []:
        if not isinstance(l, dict) or not l.get("id") or l["id"] in seen:
            continue
        items, keys = [], set()
        for it in l.get("items") or []:
            k = it.get("key") if isinstance(it, dict) else it
            if isinstance(k, str) and k and k not in keys:
                keys.add(k)
                item = {"key": k, "added": (it.get("added") if isinstance(it, dict) else None) or 0}
                if isinstance(it, dict) and it.get("prio") is True:
                    item["prio"] = True                     # "Priority": a title he actually cares about (recs signal)
                items.append(item)
        seen.add(l["id"])
        nl = {"id": str(l["id"]), "title": _clean_text(l.get("title"), 40) or "Untitled list",
              "subtitle": _clean_text(l.get("subtitle"), 80), "items": items[:MAX_LIST_ITEMS],
              "showOnHome": l.get("showOnHome") is True}
        if l.get("prioList") is True:                       # "Priority list": asks "Is this a priority?" on add (opt-in feature)
            nl["prioList"] = True
        if l.get("noRecs") is True:                         # "Exclude from recommendations"
            nl["noRecs"] = True
        out.append(nl)
    default = next((l for l in out if l["id"] == LIST_DEFAULT_ID), None)
    if default is None:
        now = int(time.time())
        default = {"id": LIST_DEFAULT_ID, "title": "My List", "subtitle": "", "showOnHome": False,
                   "items": [{"key": k, "added": now} for k in dict.fromkeys(x for x in (mylist or []) if isinstance(x, str) and x)]}
    out = [default] + [l for l in out if l["id"] != LIST_DEFAULT_ID]
    for i, l in enumerate(out):
        l["order"] = i
    return out


def _sync_mylist_into(lists, keys):
    """An old client sent the whole `mylist` array: make the default list match it, keeping 'added' times."""
    d = lists[0]
    old = {i["key"]: i for i in d["items"]}
    now = int(time.time())
    d["items"] = [old.get(k) or {"key": k, "added": now} for k in dict.fromkeys(x for x in keys if isinstance(x, str) and x)][:MAX_LIST_ITEMS]


def list_action(pid, body):
    f = state_file(pid)
    if not f or pid not in {p["id"] for p in load_profiles()}:
        raise ValueError("Unknown profile")
    action = body.get("action")
    with STATE_LOCK:
        st = read_json(f) if f.exists() else {}
        lists = _norm_lists(st.get("lists"), st.get("mylist", []))
        byid = {l["id"]: l for l in lists}

        def need(lid):
            l = byid.get(str(lid or ""))
            if not l:
                raise ValueError("That list doesn't exist any more")
            return l

        if action == "create":
            if len(lists) >= MAX_LISTS:
                raise ValueError(f"You can have up to {MAX_LISTS} lists")
            title = _clean_text(body.get("title"), 40)
            if not title:
                raise ValueError("Give the list a name")
            lid = "l" + hashlib.sha1(f"{pid}{title}{time.time()}".encode()).hexdigest()[:10]
            new = {"id": lid, "title": title, "subtitle": _clean_text(body.get("subtitle"), 80), "items": []}
            if body.get("key"):
                new["items"].append({"key": _clean_key(body["key"]), "added": int(time.time())})
            lists.append(new)
            result = {"created": lid}
        elif action in ("rename", "update"):
            l = need(body.get("id"))
            if "title" in body:
                t = _clean_text(body.get("title"), 40)
                if not t:
                    raise ValueError("Give the list a name")
                l["title"] = t
            if "subtitle" in body:
                l["subtitle"] = _clean_text(body.get("subtitle"), 80)
            if "showOnHome" in body:
                l["showOnHome"] = body.get("showOnHome") is True
            for flag in ("prioList", "noRecs"):
                if flag in body:
                    if body.get(flag) is True:
                        l[flag] = True
                    else:
                        l.pop(flag, None)
            result = {}
        elif action == "home":                              # show / hide one list as a row on Home
            l = need(body.get("id"))
            l["showOnHome"] = body.get("on") is True
            result = {}
        elif action == "delete":
            l = need(body.get("id"))
            if l["id"] == LIST_DEFAULT_ID:
                raise ValueError("My List can't be deleted, but you can rename it")
            lists = [x for x in lists if x["id"] != l["id"]]
            result = {}
        elif action == "reorderLists":
            ids = [str(x) for x in body.get("ids") or []]
            rank = {lid: i for i, lid in enumerate(ids)}
            rest = sorted(lists[1:], key=lambda l: (rank.get(l["id"], len(ids)), l["order"]))
            lists = [lists[0]] + rest                       # My List always stays first
            result = {}
        elif action in ("add", "remove"):
            key = _clean_key(body.get("key"))
            targets = body.get("ids") if isinstance(body.get("ids"), list) else [body.get("id")]
            for lid in targets:
                l = need(lid)
                prev = next((i for i in l["items"] if i["key"] == key), None)
                l["items"] = [i for i in l["items"] if i["key"] != key]
                if action == "add":
                    if len(l["items"]) >= MAX_LIST_ITEMS:
                        raise ValueError("That list is full")
                    item = {"key": key, "added": int(time.time())}
                    prio = body.get("prio") if "prio" in body else (prev or {}).get("prio")
                    if prio is True:
                        item["prio"] = True
                    l["items"].insert(0, item)
            result = {}
        elif action == "prio":                              # mark / unmark one title as a priority in a list
            l = need(body.get("id"))
            key = _clean_key(body.get("key"))
            it = next((i for i in l["items"] if i["key"] == key), None)
            if not it:
                raise ValueError("That title isn't in this list")
            if body.get("on") is True:
                it["prio"] = True
            else:
                it.pop("prio", None)
            result = {}
        elif action == "sortPrio":                          # priority titles first, otherwise keep the order
            l = need(body.get("id"))
            l["items"] = [i for i in l["items"] if i.get("prio")] + [i for i in l["items"] if not i.get("prio")]
            result = {}
        elif action == "move":
            l = need(body.get("id"))
            key = _clean_key(body.get("key"))
            it = next((i for i in l["items"] if i["key"] == key), None)
            if not it:
                raise ValueError("That title isn't in this list")
            l["items"].remove(it)
            to = max(0, min(int(body.get("to", 0)), len(l["items"])))
            l["items"].insert(to, it)
            result = {}
        elif action == "set":                               # the "+" popover: exactly these lists contain the title
            key = _clean_key(body.get("key"))
            want = {str(x) for x in body.get("ids") or []}
            for l in lists:
                has = any(i["key"] == key for i in l["items"])
                if l["id"] in want and not has:
                    l["items"].insert(0, {"key": key, "added": int(time.time())})
                elif l["id"] not in want and has:
                    l["items"] = [i for i in l["items"] if i["key"] != key]
            result = {}
        else:
            raise ValueError("Unknown action")
        lists = _norm_lists(lists)
        st["lists"] = lists
        st["mylist"] = [i["key"] for i in lists[0]["items"]]
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        write_json(f, st)
    return dict(result, ok=True, lists=lists, mylist=st["mylist"])


# ---- sync for other devices (sync.py): the state file stays the truth; a sidecar numbers every change so a
# phone or second computer can pull what's new and push what it queued offline. Changes made through
# /api/state and /api/lists are noticed by diffing, so the web UI and the Mac app need nothing new.
SYNC_DIR = DATA / "sync"


def _sync_run(pid, fn):
    f = state_file(pid)
    if not f or pid not in {p["id"] for p in load_profiles()}:
        raise ValueError("Unknown profile")
    mf = SYNC_DIR / f"{pid}.json"
    now = int(time.time() * 1000)
    with STATE_LOCK:
        st = get_state(pid)
        meta = nimbus_sync.ensure_meta(read_json(mf) if mf.exists() else None)
        before = (meta["seq"], meta["floor"], len(meta["ids"]))
        sig = lambda: "%d:%d" % (f.stat().st_mtime_ns, f.stat().st_size) if f.exists() else ""   # noqa: E731
        was = meta.get("sig")
        out, dirty = fn(st, meta, now, was is not None and was == sig())
        if dirty:
            st["lists"] = _norm_lists(st["lists"])
            st["mylist"] = [i["key"] for i in st["lists"][0]["items"]]
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            write_json(f, st)
        meta["sig"] = sig()                                  # state file unchanged next time -> nothing to diff
        if dirty or meta["sig"] != was or before != (meta["seq"], meta["floor"], len(meta["ids"])) or not mf.exists():
            SYNC_DIR.mkdir(parents=True, exist_ok=True)
            tmp = mf.with_name(mf.name + ".%s.tmp" % "%d-%d" % (os.getpid(), threading.get_ident()))
            tmp.write_text(json.dumps(meta, separators=(",", ":"), ensure_ascii=False), "utf-8")
            tmp.replace(mf)
    return out


def sync_pull(pid, since, limit=None):
    return _sync_run(pid, lambda st, meta, now, settled: (nimbus_sync.pull(st, meta, since, now, limit or nimbus_sync.MAX_PAGE, settled), False))


def sync_push(pid, body):
    if not isinstance(body, dict):
        raise ValueError("Expected {changes: [...]}")
    return _sync_run(pid, lambda st, meta, now, settled: nimbus_sync.push(st, meta, body, now))


def patch_state(pid, patch):
    f = state_file(pid)
    if not f or pid not in {p["id"] for p in load_profiles()}:
        raise ValueError("Unknown profile")
    with STATE_LOCK:
        st = get_state(pid)
        if isinstance(patch.get("progress"), dict):
            st["progress"].update(patch["progress"])
        if isinstance(patch.get("prefs"), dict):
            st["prefs"].update(patch["prefs"])
        for k in ("likes", "plays"):
            if k in patch:
                st[k] = patch[k]
        if isinstance(patch.get("likes"), dict) and "ratings" not in patch:
            for k, v in patch["likes"].items():              # older clients / old backups: a like is an 8
                if v is True and str(k) not in st["ratings"]:
                    st["ratings"][str(k)[:500]] = 8
        if isinstance(patch.get("ratings"), dict):          # merge; null / out of range clears
            for k, v in patch["ratings"].items():
                k = str(k)[:500]
                if isinstance(v, int) and 1 <= v <= 10:
                    st["ratings"][k] = v
                    st["ratedAt"][k] = int(time.time())
                else:
                    st["ratings"].pop(k, None)
                    st["ratedAt"].pop(k, None)
        if isinstance(patch.get("mylist"), list):            # older clients: keep the default list in sync
            _sync_mylist_into(st["lists"], patch["mylist"])
        st["lists"] = _norm_lists(st["lists"])
        st["mylist"] = [i["key"] for i in st["lists"][0]["items"]]
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        write_json(f, st)
    return {"ok": True}




# ---------------------------------------------------------------- media info ("what's in this file")
MEDIAINFO_DIR = DATA / "mediainfo"
_mi_mem = {}
_SAFARI_CAPS = {"h264": True, "hevc": True, "av1": False, "vp9": False, "opus": False, "ac3": True, "eac3": True, "flac": True}


def _num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _tag(tags, *names):
    """MKV statistics tags come as BPS / BPS-eng / NUMBER_OF_BYTES-eng ..."""
    for n in names:
        for k, v in (tags or {}).items():
            if k.upper() == n or k.upper().startswith(n + "-"):
                return v
    return None


def _res_label(w, h):
    w, h = w or 0, h or 0
    if w >= 3200 or h >= 1900:
        return "4K"
    if w >= 1800 or h >= 1000:
        return "1080p"
    if w >= 1200 or h >= 700:
        return "720p"
    if w >= 700 or h >= 470:
        return "480p"
    return "SD" if w else None


def _layout_label(ch, layout):
    lay = (layout or "").split("(")[0].strip()
    if re.fullmatch(r"\d\.\d(\.\d)?", lay):
        return lay
    return {1: "1.0", 2: "2.0", 3: "2.1", 6: "5.1", 7: "6.1", 8: "7.1"}.get(ch or 0, f"{ch}ch" if ch else "")


AUDIO_NAMES = {"truehd": "Dolby TrueHD", "eac3": "Dolby Digital Plus", "ac3": "Dolby Digital", "aac": "AAC", "dts": "DTS",
               "flac": "FLAC", "opus": "Opus", "mp3": "MP3", "vorbis": "Vorbis", "alac": "ALAC", "mp2": "MP2"}


def _audio_label(st):
    c = st.get("codec_name") or ""
    prof = st.get("profile") or ""
    title = ((st.get("tags") or {}).get("title") or "")
    name = AUDIO_NAMES.get(c, c.upper())
    if c.startswith("pcm"):
        name = "PCM"
    if c == "dts":
        if "MA" in prof:
            name = "DTS-HD MA"
        elif "HRA" in prof or "HR" in prof:
            name = "DTS-HD HRA"
        elif "Express" in prof:
            name = "DTS Express"
        elif "ES" in prof:
            name = "DTS-ES"
    atmos = "atmos" in prof.lower() or "joc" in prof.lower() or ("atmos" in title.lower() and c in ("truehd", "eac3"))
    dtsx = c == "dts" and ("DTS:X" in prof or "dts:x" in title.lower())
    lab = name + " " + _layout_label(st.get("channels"), st.get("channel_layout"))
    if atmos:
        lab += " + Atmos"
    if dtsx:
        lab += " + DTS:X"
    return lab.strip(), atmos


def _hdr_of(v, frame_side, frame_trc=""):
    sd = [x.get("side_data_type", "") for x in (v.get("side_data_list") or [])] + [x.get("side_data_type", "") for x in frame_side]
    dovi = next((x for x in (v.get("side_data_list") or []) if "DOVI" in x.get("side_data_type", "") or "Dolby Vision" in x.get("side_data_type", "")), None)
    if dovi:
        prof_ = dovi.get("dv_profile")
        compat = dovi.get("dv_bl_signal_compatibility_id")
        p_ = f"{prof_}.{compat}" if prof_ is not None and compat not in (None, 0) else (str(prof_) if prof_ is not None else "")
        return f"Dolby Vision (profile {p_})" if p_ else "Dolby Vision"
    if any("2094-40" in x or "HDR10+" in x for x in sd):
        return "HDR10+"
    tr = v.get("color_transfer") or ""
    if tr.lower() in ("", "unknown"):
        # FFmpeg 8.1 reports the stream as "unknown" when only the bitstream (not the container) says PQ/HLG:
        # the first frame's own tag decides then
        tr = frame_trc or tr
    if tr == "smpte2084":
        return "HDR10"
    if tr == "arib-std-b67":
        return "HLG"
    return None


def media_info(vid, caps=None):
    f = lib_path(vid)
    if not inside_lib(f) or not is_video(f) or not f.is_file():
        raise ValueError("Unknown video")
    if not FFPROBE:
        raise ValueError("ffprobe isn't installed, so file details aren't available")
    key = _file_key(f, "mi2")   # mi2: the first frame's colour transfer is kept too
    raw = _mi_mem.get(key)
    cf = MEDIAINFO_DIR / (key + ".json")
    if raw is None and cf.exists():
        raw = read_json(cf)
    if not raw:
        r = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(f)],
                           capture_output=True, text=True, timeout=180)
        raw = json.loads(r.stdout or "{}")
        if not raw.get("streams"):
            raise ValueError("Couldn't read this file")
        fs, ftrc = [], ""
        try:   # HDR10+ lives in per-frame side data (and the colour transfer may only be tagged there): read just the first frame
            r2 = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-read_intervals", "%+#1", "-show_frames",
                                 "-show_entries", "frame=side_data_list,color_transfer", "-print_format", "json", str(f)],
                                capture_output=True, text=True, timeout=60)
            for fr in json.loads(r2.stdout or "{}").get("frames", []) or []:
                fs += fr.get("side_data_list") or []
                ftrc = ftrc or (fr.get("color_transfer") or "")
        except Exception:
            pass
        raw["_frame_side"] = [{"side_data_type": x.get("side_data_type", "")} for x in fs]
        raw["_frame_trc"] = ftrc
        MEDIAINFO_DIR.mkdir(parents=True, exist_ok=True)
        write_json(cf, raw)
    _mi_mem[key] = raw
    fmt = raw.get("format") or {}
    size = f.stat().st_size
    dur = _num(fmt.get("duration")) or 0.0
    video, audio, subs = None, [], []
    for st in raw.get("streams", []):
        tags, disp = st.get("tags") or {}, st.get("disposition") or {}
        kind = st.get("codec_type")
        nbytes = _num(_tag(tags, "NUMBER_OF_BYTES"))
        br = _num(st.get("bit_rate")) or _num(_tag(tags, "BPS"))
        if not br and nbytes and dur:
            br = nbytes * 8 / dur
        est = nbytes or (br * dur / 8 if br and dur else None)
        guessed = False
        if kind == "audio" and not est and dur:   # no stream statistics: typical bitrate for the codec, marked as a guess
            ch = st.get("channels") or 2
            c_ = st.get("codec_name") or ""
            gb = {"aac": 64000 * ch, "ac3": 448000 if ch > 2 else 192000, "eac3": 768000 if ch > 2 else 224000,
                  "truehd": 4500000, "dts": 3500000 if "MA" in (st.get("profile") or "") else 1509000, "flac": 450000 * max(1, ch // 2),
                  "opus": 48000 * ch, "mp3": 192000}.get(c_, 128000 * max(1, ch // 2))
            est, guessed = gb * dur / 8, True
        if kind == "video" and not disp.get("attached_pic") and video is None:
            pix = st.get("pix_fmt") or ""
            depth = int(st.get("bits_per_raw_sample") or 0) or (12 if "12" in pix else 10 if "10" in pix else 8)
            num_, _, den_ = (st.get("avg_frame_rate") or st.get("r_frame_rate") or "0/1").partition("/")
            fps = round(float(num_) / float(den_), 3) if _num(den_) else None
            video = {"codec": st.get("codec_name"), "profile": st.get("profile") or "", "width": st.get("width"), "height": st.get("height"),
                     "label": _res_label(st.get("width"), st.get("height")), "fps": fps, "bitDepth": depth,
                     "bitrate": int(br) if br else None, "hdr": _hdr_of(st, raw.get("_frame_side") or [], raw.get("_frame_trc") or ""),
                     "colorPrimaries": st.get("color_primaries"), "colorTransfer": st.get("color_transfer"),
                     "_est": est}
        elif kind == "audio":
            lab, atmos = _audio_label(st)
            audio.append({"index": len(audio), "codec": st.get("codec_name"), "profile": st.get("profile") or "", "label": lab,
                          "channels": st.get("channels"), "layout": _layout_label(st.get("channels"), st.get("channel_layout")),
                          "atmos": atmos, "language": (tags.get("language") or "und").lower(), "title": tags.get("title") or "",
                          "default": bool(disp.get("default")), "bitrate": int(br) if br else None,
                          "estBytes": int(est) if est else None, "estimated": guessed})
        elif kind == "subtitle":
            subs.append({"index": len(subs), "codec": st.get("codec_name"), "language": (tags.get("language") or "und").lower(),
                         "title": tags.get("title") or "", "forced": bool(disp.get("forced")), "default": bool(disp.get("default")),
                         "text": st.get("codec_name") in TEXT_SUB_CODECS})
    est_video = None
    if video:
        est_video = video.pop("_est")
        if not est_video:
            known = sum(a["estBytes"] or 0 for a in audio)
            est_video = max(0, size - known - int(size * 0.003))
            if est_video and not video["bitrate"] and dur:
                video["bitrate"] = int(est_video * 8 / dur)
        est_video = int(est_video) if est_video else None
    # how it will play in the browser
    pb = {"video": None, "audio": None, "note": ""}
    try:
        plan = play_plan(vid, caps or _SAFARI_CAPS, _prefetch=False)
        if plan.get("mode") == "direct":
            pb["video"], pb["audio"] = "direct", "direct"
        elif plan.get("mode") == "stream":
            pb["video"] = "remux" if plan.get("vcopy") else "transcode"
            pb["audio"] = "direct" if plan.get("acopy") else "transcode"
        ai = plan.get("audioIdx")
        a0 = audio[ai] if ai is not None and ai < len(audio) else (audio[0] if audio else None)
        notes = []
        if pb["video"] == "transcode" and video:
            notes.append(f"Your browser can't play {(video['codec'] or '').upper()}" + (" 10-bit" if video["bitDepth"] >= 10 and video["codec"] == "h264" else "")
                         + f" — {BRAND} converts the picture while you watch (uses more CPU)")
        elif pb["video"] == "remux":
            notes.append(f"{BRAND} repackages the file on the fly — the picture isn't touched")
        if pb["audio"] == "transcode" and a0:
            nm = a0["label"].split(" + ")[0].rsplit(" ", 1)[0]
            cc = caps or _SAFARI_CAPS
            if cc.get(a0["codec"]) or a0["codec"] in ("aac", "mp3"):
                notes.append(f"{BRAND} converts the {nm} audio to AAC so it can repackage the file while you watch" +
                             (" (Atmos height channels are folded down)" if a0.get("atmos") else ""))
            else:
                notes.append(f"Browsers can't play {nm} — {BRAND} converts it to AAC while you watch" +
                             (" (Atmos height channels are folded down)" if a0.get("atmos") else ""))
        if not notes and pb["video"] == "direct":
            notes.append("Plays directly — nothing is converted")
        pb["note"] = "; ".join(notes)
    except Exception:
        pass
    return {"size": size, "duration": round(dur, 3) if dur else None, "container": fmt.get("format_long_name") or fmt.get("format_name"),
            "bitrate": int(_num(fmt.get("bit_rate")) or (size * 8 / dur if dur else 0)) or None,
            "video": video, "audio": audio, "subtitles": subs, "estVideoBytes": est_video, "playback": pb,
            "remote": bool((root_of_rel(vid) or {}).get("remote"))}

# ---------------------------------------------------------------- skip intro / next episode markers (see intros.py)
MARKERS_MANUAL = DATA / "markers" / "manual.json"
_markers = {"det": None, "lock": threading.Lock()}


def marker_detector():
    if _markers["det"] is None:
        import intros
        _markers["det"] = intros.Detector(DATA, FFMPEG, FFPROBE, busy=lambda: any(pr.poll() is None for pr in list(_streams.values())))
    return _markers["det"]


_bars = {"sc": None}


def bars_scanner():
    """Background black-bar scans for Drive files (bars.py); None without ffmpeg."""
    if _bars["sc"] is None and FFMPEG:
        import bars
        _bars["sc"] = bars.Scanner(DATA, FFMPEG, FFPROBE, busy=lambda: any(pr.poll() is None for pr in list(_streams.values())))
    return _bars["sc"]


def _marker_video(vid):
    f = lib_path(vid)
    if not inside_lib(f) or not is_video(f) or not f.is_file():
        raise ValueError("Unknown video")
    return f


def _is_remote_file(vid):
    r_ = root_of_rel(vid)
    return bool(r_ and r_.get("remote"))


def _season_peers(vid):
    """(is_episode, [{"id","path","duration","remote"}]) for the season this video belongs to."""
    for t in scan_library()["titles"]:
        if t.get("type") == "show":
            eps = t.get("episodes") or []
            me = next((e for e in eps if e.get("videoPath") == vid), None)
            if me:
                prefix = vid.split("/", 1)[0] if vid.startswith("@") else ""
                same = [e for e in eps if e.get("season") == me.get("season")
                        and (e["videoPath"].split("/", 1)[0] if e["videoPath"].startswith("@") else "") == prefix]
                return True, same
        elif t.get("videoPath") == vid:
            return False, []
    return True, []


def _marker_job_entry(vid):
    f = lib_path(vid)
    p = probe(f) if FFPROBE else None
    return {"id": vid, "path": str(f), "duration": (p or {}).get("duration") or 0, "remote": _is_remote_file(vid)}


def manual_markers():
    return (read_json(MARKERS_MANUAL) or {}) if MARKERS_MANUAL.exists() else {}


def get_markers(vid, kick=True):
    f = _marker_video(vid)
    out = {"intro": None, "recap": None, "credits": None, "source": "none", "pending": False}
    det = marker_detector()
    is_ep, peers = _season_peers(vid)
    res = det.cached(f)
    if res is None:
        p = probe(f) if FFPROBE else None
        quick = det.quick(f, (p or {}).get("duration"), is_ep)
        if quick:
            det.store(f, dict(quick, peers=0, at=int(time.time())))
            res = det.cached(f)
    local_peers = [e for e in peers if not _is_remote_file(e["videoPath"])]
    stale = res is not None and is_ep and res.get("source") != "chapters" and not res.get("intro") \
        and len(local_peers) > (res.get("peers") or 0) and len(local_peers) >= 2
    if res is not None:
        out.update({k: res.get(k) for k in ("intro", "recap", "credits", "source")})
        out["sources"] = res.get("sources") or {}
    if (res is None or stale) and kick and FFMPEG:
        _kick_markers(vid, is_ep, peers)
    # a partial result (intro published early, credits still being matched) stays pending, or clients stop polling
    # and never see the credits marker
    out["pending"] = det.is_pending(vid) and (res is None or stale or bool(res.get("partial")))
    out["queuePosition"] = det.queue_position(vid) if out["pending"] else None
    man = manual_markers().get(vid)
    if man:
        srcs = dict(out.get("sources") or {})
        for k in ("intro", "credits"):
            if k in man:
                out[k] = man[k]
                srcs[k] = "manual"
        out["sources"] = srcs
        out["source"] = "manual"
    return out


def _kick_markers(vid, is_ep, peers):
    det = marker_detector()
    remote = _is_remote_file(vid)
    try:
        if not is_ep or not peers:
            det.enqueue("file:" + vid, [_marker_job_entry(vid)], is_ep and bool(peers), front=True)
            return
        ids = [e["videoPath"] for e in peers]
        i = ids.index(vid) if vid in ids else 0
        if not remote and len(ids) > 3:
            # urgent mini-job: this episode + the next two (+ the previous one so a season finale still has a partner)
            # -> the markers for what's on screen and what plays next arrive within seconds, the rest of the season
            # follows in the bigger job below (fingerprints are cached per file, so nothing is decoded twice)
            pick = ids[i:i + 3] if len(ids[i:i + 3]) >= 2 else ids[max(0, i - 1): i + 2]
            if i > 0 and len(pick) < 3:
                pick = [ids[i - 1]] + pick
            det.enqueue("urgent:" + "|".join(pick), [_marker_job_entry(x) for x in pick], True, front=True)
        if remote:
            # Drive & co: only this episode and its neighbours (each fingerprint reads a few minutes of the file)
            ids = [e["videoPath"] for e in peers]
            i = ids.index(vid) if vid in ids else 0
            pick = ids[max(0, i - 1): i + 2]
            if len(pick) < 2:
                pick = ids[:2]
            entries = [_marker_job_entry(x) for x in pick]
        else:
            order = ids[i:] + ids[:i]            # upcoming episodes first
            entries = [_marker_job_entry(x) for x in order][:40]
        key = "season:" + "|".join(sorted(e["id"] for e in entries))
        det.enqueue(key, entries, True, front=True)
    except Exception:
        pass


# ---- background precompute: markers ready before you press play
_mprecomp = {"sig": None, "at": 0.0, "lock": threading.Lock()}


def schedule_marker_precompute(titles=None, force=False):
    """Queue every local season whose episodes have no markers yet (low priority, pauses while streaming).
    Called after library scans (at most every 10 min unless the library changed) and on demand."""
    if not FFMPEG:
        return
    with _mprecomp["lock"]:
        if titles is None:
            titles = scan_library()["titles"]
        sig = hashlib.sha1("|".join(sorted(e.get("videoPath", "") for t in titles if t.get("type") == "show"
                                           for e in (t.get("episodes") or []))).encode()).hexdigest()
        if not force and sig == _mprecomp["sig"] and time.time() - _mprecomp["at"] < 600:
            return
        _mprecomp.update(sig=sig, at=time.time())

    def work():
        try:
            det = marker_detector()
            for t in titles:
                if t.get("type") != "show":
                    continue
                seasons = {}
                for e in t.get("episodes") or []:
                    vp = e.get("videoPath") or ""
                    if not vp or _is_remote_file(vp):
                        continue   # Drive & co: only when opened / played (each fingerprint reads minutes of the file)
                    seasons.setdefault((e.get("season"), vp.split("/", 1)[0] if vp.startswith("@") else ""), []).append(vp)
                for (_sn, _root), vids in seasons.items():
                    if len(vids) < 2:
                        continue
                    missing = []
                    for vp in vids:
                        try:
                            if det.cached(lib_path(vp)) is None:
                                missing.append(vp)
                        except Exception:
                            continue
                    if not missing:
                        continue
                    entries = [_marker_job_entry(vp) for vp in vids][:40]
                    det.enqueue("season:" + "|".join(sorted(e["id"] for e in entries)), entries, True, background=True)
        except Exception:
            pass
    threading.Thread(target=work, daemon=True, name="marker-precompute").start()


def prefetch_title_markers(title_id, season=None):
    """The details window opened on a show: get its season(s) ready (Drive seasons too, windowed reads)."""
    for t in scan_library()["titles"]:
        ids = [t["id"]] + list(t.get("copies") or []) + list(t.get("merged") or [])
        if title_id not in ids or t.get("type") != "show":
            continue
        eps = [e for e in t.get("episodes") or [] if season in (None, "", e.get("season")) or str(e.get("season")) == str(season)]
        by = {}
        for e in eps:
            by.setdefault(e.get("season"), []).append(e)
        for sn in sorted(by, key=lambda x: (x is None, x)):
            first = by[sn][0]["videoPath"]
            try:
                is_ep, peers = _season_peers(first)
                if is_ep and len(peers) >= 2:
                    _kick_markers(first, True, peers)
            except Exception:
                continue
            if season in (None, ""):
                break   # without a season: only the first season urgently; the rest via background precompute
        schedule_marker_precompute(force=True)
        return {"ok": True}
    return {"ok": False, "error": "Unknown show"}


def prefetch_markers(vid):
    """Called when a video starts playing: work out its season's markers in the background."""
    try:
        if FFMPEG and is_video(lib_path(vid)):
            threading.Thread(target=lambda: get_markers(vid), daemon=True).start()
    except Exception:
        pass


def set_markers(body):
    vid = str(body.get("id") or "")
    _marker_video(vid)
    allm = manual_markers()
    cur = dict(allm.get(vid) or {})

    def num(x):
        v = float(x)
        if not math.isfinite(v) or v < 0 or v > 86400:
            raise ValueError("Bad time")
        return round(v, 2)
    if "intro" in body:
        it = body["intro"]
        if it is None:
            cur["intro"] = None
        else:
            s_, e_ = num(it.get("start")), num(it.get("end"))
            if e_ <= s_:
                raise ValueError("The intro has to end after it starts")
            cur["intro"] = {"start": s_, "end": e_}
    if "credits" in body:
        c_ = body["credits"]
        cur["credits"] = None if c_ is None else {"start": num(c_.get("start"))}
    if body.get("reset"):
        cur = {}
    if cur:
        allm[vid] = cur
    else:
        allm.pop(vid, None)
    MARKERS_MANUAL.parent.mkdir(parents=True, exist_ok=True)
    write_json(MARKERS_MANUAL, allm)
    return dict(get_markers(vid, kick=False), ok=True)

# ---------------------------------------------------------------- HTTP
# ---------------------------------------------------------------- backups (export / import your stuff)
import backup as nimbus_backup


def _reset_state_caches():
    """After an import, drop everything held in memory so the restored files are read fresh."""
    with _ac["lock"]:
        _ac["d"] = None
    try:
        with _meta["lock"]:
            _meta["map"] = None
    except Exception:
        pass
    invalidate_roots()
    invalidate_scan()


def backup_export(include_keys):
    return nimbus_backup.make_backup(DATA, CONFIG_FILE, include_keys=include_keys, app_version=APP_VERSION)


def backup_import(blob, owner=True):
    with STATE_LOCK:
        res = nimbus_backup.restore_backup(DATA, CONFIG_FILE, blob, app_version=APP_VERSION, owner=owner)
    _reset_state_caches()
    try:
        accounts.reload()   # restored accounts take effect now; profiles nobody owns go to the owner
    except Exception as e:
        print(f"  ! accounts reload after import: {e}")
    return res


def _multipart_file(body, content_type):
    """First uploaded file in a multipart/form-data body (stdlib only - cgi is gone in newer Pythons)."""
    m = re.search(r'boundary="?([^";]+)"?', content_type or "")
    if not m:
        raise ValueError("Bad upload")
    sep = b"--" + m.group(1).encode("latin-1")
    for part in body.split(sep):
        head, _, data = part.partition(b"\r\n\r\n")
        if b"filename=" in head:
            return data[:-2] if data.endswith(b"\r\n") else data
    raise ValueError("No file in that upload")


def start_backup_scheduler():
    def loop():
        while True:
            try:
                nimbus_backup.maybe_auto_backup(DATA, CONFIG_FILE, app_version=APP_VERSION)
            except Exception:
                pass
            time.sleep(6 * 3600)
    threading.Thread(target=loop, daemon=True, name="nimbus-backups").start()


# ---------------------------------------------------------------- shrinking files (encode.py)
import encode as nimbus_encode
import recs as nimbus_recs
import sync as nimbus_sync
import remote as nimbus_remote
import vpnguard as nimbus_vpn  # noqa: E402  (VPN check before downloads)
import limits as nimbus_limits   # profile PINs, trusted devices, per-device limits
import parental as nimbus_parental   # parental controls: rating limits, allow/block lists, profile PINs
import activity as nimbus_activity   # who watched / downloaded / added / requested what


def _encode_title_of(vid):
    try:
        for t in (scan_library() or {}).get("titles", []):
            if t.get("videoPath") == vid:
                return t.get("title") or ""
            for e in t.get("episodes") or []:
                if e.get("videoPath") == vid:
                    return "%s · S%02dE%02d" % (t.get("title") or "", int(e.get("season") or 0), int(e.get("episode") or 0))
    except Exception:
        pass
    return Path(str(vid)).stem


def _encode_orig_lang(vid):
    """Original language (ISO 639-1, e.g. 'ja') of the library title a video belongs to, from cached TMDB details —
    the encoder keeps English + this language by default. Falls back to the origin country."""
    try:
        for t in (scan_library() or {}).get("titles", []):
            hit = t.get("videoPath") == vid or any(e.get("videoPath") == vid for e in (t.get("episodes") or []))
            if not hit:
                continue
            tid = t.get("tmdbId")
            if not tid:
                return None
            d = tmdb_cached("/%s/%s" % ("tv" if t.get("type") == "show" else "movie", int(tid))) or {}
            ol = d.get("original_language")
            if ol and ol not in ("xx", "cn"):
                return ol
            if ol == "cn":
                return "zh"
            oc = (d.get("origin_country") or [None])[0] or ((d.get("production_countries") or [{}])[0] or {}).get("iso_3166_1")
            lang = nimbus_encode.country_lang(oc)
            return lang
    except Exception:
        pass
    return None


def remap_video_id(old, new):
    """A file was replaced by a re-encoded one with a different name: move watch progress + manual markers."""
    if not old or not new or old == new:
        return
    with STATE_LOCK:
        for f in (STATE_DIR.glob("p*.json") if STATE_DIR.exists() else []):
            st = read_json(f) or {}
            prog = st.get("progress") or {}
            if old in prog:
                prog[new] = prog.pop(old)
                st["progress"] = prog
                write_json(f, st)
    try:
        allm = read_json(MARKERS_MANUAL) if MARKERS_MANUAL.exists() else {}
        if isinstance(allm, dict) and old in allm:
            allm[new] = allm.pop(old)
            write_json(MARKERS_MANUAL, allm)
    except Exception:
        pass


def _encode_is_remote(f):
    """Is this real file path on a remote (Google Drive) library folder? (path-based; see _is_remote_file(vid) below)"""
    try:
        fs = str(Path(f).resolve())
        return any(r.get("remote") and fs.startswith(str(Path(r["path"]).resolve())) for r in roots()) or "NimbusDrive" in fs
    except Exception:
        return False


def start_recs():
    try:
        nimbus_recs.init({"data_dir": DATA, "tmdb_cached": tmdb_cached, "norm_list": norm_list, "row_registry": row_registry,
                          "scan_library": scan_library, "get_state": get_state, "patch_state": patch_state,
                          "genre_map": genre_map})
    except Exception as e:
        print("  Recommendations unavailable:", e)


def _recs_pid(url):
    pid = qs_get(url, "p")
    if not pid or pid not in {p["id"] for p in load_profiles()}:
        raise ValueError("Unknown profile")
    return pid


def start_encoder():
    try:
        nimbus_encode.init({"data_dir": DATA, "ffmpeg": FFMPEG, "ffprobe": FFPROBE, "lib_path": lib_path,
                            "inside_lib": inside_lib, "rel": rel, "media_info": lambda v: media_info(v),
                            "is_remote": _encode_is_remote, "title_of": _encode_title_of, "remap": remap_video_id,
                            "invalidate": invalidate_scan, "load_config": load_config, "save_config": save_config,
                            "orig_lang": _encode_orig_lang})
    except Exception as e:
        print("  Encoder queue unavailable:", e)


_SERVING_PORT = [None]   # set in main() once the socket is bound (pairing links need it)


def _drop_profile(pid):
    """Remove one profile and its state, whoever owns it (used when an account is deleted)."""
    owner = next((p.get("owner") for p in load_profiles() if p["id"] == pid), None)
    profile_action({"action": "delete", "id": pid}, owner)


transcode.init({"ffmpeg": FFMPEG, "ffprobe": FFPROBE, "lib_path": lambda r_: lib_path(r_), "inside_lib": lambda p: inside_lib(p),
                "is_video": lambda p: is_video(p), "rel": lambda p: rel(p), "probe": lambda f: probe(f),
                "media_url": lambda p: media_url(p), "load_config": lambda: load_config(),
                "save_config": lambda c: save_config(c)})


def _stream_parental(h, video_rel):
    """Parental controls for converted streams: same rule as playing the file itself."""
    try:
        return None if nimbus_parental.ref_allowed(h, video_rel, url=urllib.parse.urlparse(h.path)) else "Not available on this profile"
    except Exception:
        return "Not available on this profile"


transcode.add_video_check(_stream_parental)


def _stream_owner(h):
    u = accounts.current_user(h)
    return ("u:" + str(u.get("id"))) if isinstance(u, dict) and u.get("id") else ("ip:" + nimbus_remote.peer_ip(h))


def stream_get(h, path, url):
    """GET /api/stream/... (on-the-fly conversion, transcode.py). Returns True when handled."""
    if path == "/api/stream/qualities":
        if _stream_parental(h, qs_get(url, "video")):
            h.send_error_json(403, "Not available on this profile")
            return True
        h.send_json(transcode.qualities(qs_get(url, "video")))
        return True
    if path == "/api/stream/settings":
        h.send_json(dict(transcode.settings(), caps=dict(transcode.caps())))
        return True
    if path == "/api/stream/status":
        if not h.can_admin():
            h.send_error_json(403, "Only the host can do that")
        else:
            h.send_json(transcode.status())
        return True
    m = re.fullmatch(r"/api/stream/([A-Za-z0-9_-]{16,40})/([A-Za-z0-9.-]{1,24})", path)
    if not m:
        return False
    try:
        data, ctype = transcode.serve(h, m.group(1), m.group(2), url.query)
    except KeyError as e:
        h.send_error_json(404, str(e.args[0]) if e.args else "That stream has ended")
        return True
    except PermissionError as e:
        h.send_error_json(403, str(e))
        return True
    if data is None:
        h.send_error_json(404, "Past the end")
    elif isinstance(data, bytes):
        h.send_response(200)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(data)))
        h.send_header("Cache-Control", "no-store")
        h.end_headers()
        if h.command != "HEAD":
            h.wfile.write(data)
    else:
        raw = data.read_bytes()
        h.send_response(200)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(raw)))
        h.send_header("Cache-Control", "no-store")
        h.end_headers()
        if h.command != "HEAD":
            h.wfile.write(raw)
    return True


def stream_post(h, path):
    """POST /api/stream/start|stop|settings. Returns True when handled."""
    if path == "/api/stream/start":
        body = h.read_body_json()
        if isinstance(body, dict) and body.get("quality") in (None, "", "default") and state_file(body.get("profile")):
            body["profileQuality"] = (get_state(body.get("profile")).get("prefs") or {}).get("playback.quality")   # Settings → Playback
        try:
            out = transcode.start(body, _stream_owner(h), nimbus_remote.classify(nimbus_remote.peer_ip(h)), h)
        except transcode.Busy as e:
            h.send_error_json(503, str(e))
            return True
        except PermissionError as e:
            h.send_error_json(403, str(e))
            return True
        h.send_json(out)
        return True
    if path == "/api/stream/stop":
        body = h.read_body_json()
        h.send_json({"ok": transcode.stop(str((body or {}).get("session") or ""), _stream_owner(h))})
        return True
    if path == "/api/stream/settings":
        if not h.can_admin():   # server-wide conversion limits: owner / co-owner once accounts exist
            h.send_error_json(403, "Only the server's owner can change that setting.")
            return True
        h.send_json(transcode.set_settings(h.read_body_json()))
        return True
    return False


nimbus_diag.init_log(DATA)
accounts.init(DATA, brand=BRAND, version=APP_VERSION, port=lambda: _SERVING_PORT[0], load_profiles=load_profiles,
              save_profiles=save_profiles, profile_lock=STATE_LOCK, drop_profile=_drop_profile)
# profiles on devices, hand-off codes, roaming profiles (handoff.py)
import handoff as nimbus_handoff  # noqa: E402


def _new_profile_id(everyone):
    pid = "p" + str(int(time.time() * 1000))[-9:]
    while any(p["id"] == pid for p in everyone):
        pid = "p" + str(int(pid[1:]) + 1)[-9:]
    return pid


nimbus_handoff.init(DATA, accounts=accounts, avatars=nimbus_avatars, load_profiles=load_profiles, save_profiles=save_profiles,
                    profile_lock=STATE_LOCK, sync_pull=lambda pid, since, limit: sync_pull(pid, since, limit),
                    sync_push=lambda pid, body: sync_push(pid, body), new_profile_id=_new_profile_id,
                    clean_name=lambda v: re.sub(r"[\x00-\x1f<>]", "", str(v if v is not None else "")).strip()[:20],
                    colors=AVATAR_COLORS, faces=AVATAR_FACES, max_profiles=accounts.MAX_PROFILES_PER_ACCOUNT)
# linked servers (linked.py): from here on scan_library() also returns the titles of every linked server
scan_library = linked.init(sys.modules[__name__], DATA, accounts, nimbus_remote, lambda: _SERVING_PORT[0])
try:   # two-factor sign-in, new-device notices, session origins (security.py; accounts.py calls into it)
    import security as nimbus_security
    nimbus_security.init(DATA, BRAND)
except Exception as _e:
    print("  Account security extras unavailable:", _e)
import presence as nimbus_presence  # noqa: E402  (who is connected / streaming right now; memory only)
nimbus_presence.init(classify=nimbus_remote.classify, peer_ip=nimbus_remote.peer_ip,
                     streams=lambda: transcode.status()["sessions"], remote_settings=nimbus_remote.settings,
                     is_setup=accounts.is_setup)
import keyshare as nimbus_keyshare  # noqa: E402  (API keys for the owner's / chosen admins' devices)
import awake as nimbus_awake  # noqa: E402  (should this device stay awake: one rule for every platform)


def _awake_media_size(path):
    if not path.startswith("/media/"):
        return None
    f = lib_path(path[len("/media/"):])
    return f.stat().st_size if inside_lib(f) and f.is_file() else None


nimbus_awake.init(load_config=load_config, save_config=save_config, media_size=_awake_media_size,
                  presence=nimbus_presence, streams=lambda: transcode.status()["sessions"])


def _acct_user(uid):
    try:
        return accounts.get_user(uid)
    except Exception:
        return None


def _acct_check_pw(uid, pw):
    u = _acct_user(uid)
    try:
        return bool(u and u.get("pw") and accounts._verify_pw(str(pw), u["pw"]))
    except Exception:
        return False


nimbus_parental.init(DATA)
guard.init(accounts)   # floods and oversized bodies from signed-in guests (guard.py)
nimbus_limits.init(DATA, accounts=accounts, parental=nimbus_parental, activity=nimbus_activity, load_profiles=load_profiles,
                   handoff=nimbus_handoff)
nimbus_activity.init(DATA)
nimbus_parental.wire(
    meta_cached=lambda kind, tid: meta_cached(kind, tid), fetch_meta=lambda kind, tid: fetch_meta(kind, tid),
    titles=lambda: scan_library()["titles"], linked_title=lambda ref: linked.title_for_ref(ref), lib_cert=lambda t: (library_meta(t).get("ageRating") or {}).get("cert"),
    load_profiles=load_profiles, profiles_file=PROFILES_FILE, legacy_manage=lambda h: h.can_manage(), user_by_id=_acct_user,
    users=lambda: [{"id": u["id"], "name": u["name"], "role": u["role"]} for u in accounts.list_users()], verify_password=_acct_check_pw,
    activity=nimbus_activity, online=lambda: net_online() and bool(clean_key(load_config().get("tmdb_api_key", ""))))
_TOKEN_IN_URL = re.compile(r"([?&])t=[^&\s\"']+")
HTML_CSP = "frame-ancestors 'self'; base-uri 'self'; object-src 'none'; form-action 'self'"

# POST routes that change server settings (not the library): owner / co-owner only once accounts are set up
ADMIN_POSTS = ("/api/folders", "/api/tidy/config", "/api/subs/config", "/api/fanart/config", "/api/config")
def _request_details(kind, tid):
    """Title, year and poster for a requested title, from the TMDB cache (None when TMDB can't be reached)."""
    try:
        d = tmdb_cached("/%s/%d" % ("tv" if kind == "show" else "movie", int(tid)), ttl=7 * 86400)
    except Exception:
        return None
    if not isinstance(d, dict) or not d.get("id"):
        return None
    date = d.get("release_date") or d.get("first_air_date") or ""
    return {"title": d.get("title") or d.get("name") or "", "year": int(date[:4]) if date[:4].isdigit() else None,
            "poster": img(d.get("poster_path"), "w342"), "adult": bool(d.get("adult"))}


def _request_grab_url(h, dl, anyway):
    """Approve + download for a request's attached .torrent: fetched through Prowlarr, opened on this server."""
    if not h.can_grab_here():
        raise titlerequests.RequestError(403, "You can't add downloads to this server.")
    if not nimbus_vpn.allow_grab(anyway):
        return {"error": "Your VPN isn't connected.", "vpn": True}
    return prowlarr.grab(load_config(), prowlarr.regrab(dl), str(DATA / "torrents"))


titlerequests.init(DATA, scan=lambda: scan_library(), details=_request_details, profiles=lambda: load_profiles(),
                   legacy_manage=lambda h: h._can_manage_legacy(),
                   can_add=lambda user: accounts.has_perm(user, "canAddToServer"),
                   # parental limits apply to what can be asked for; every request lands in the activity log
                   allowed=lambda h, kind, tid, det: nimbus_parental.ref_allowed(h, kind=kind, tmdb=tid, url=urllib.parse.urlparse(h.path)),
                   note=lambda h, pid, key, title, detail: nimbus_parental.note(h, "request", tid=key, title=title, detail=detail, profile=pid or None),
                   peek_grab=prowlarr.peek, grab_url=_request_grab_url)


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = BRAND.title() + "/1.0"
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        try:   # small responses (seek replies, JSON) go out immediately instead of waiting on Nagle's algorithm
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass

    def log_message(self, fmt, *args):
        if "--verbose" in sys.argv:   # never write a device token (?t=...) into a log
            super().log_message(fmt, *[_TOKEN_IN_URL.sub(r"\1t=…", a) if isinstance(a, str) else a for a in args])

    def end_headers(self):
        # players pass the device token as ?t= on media URLs: never let a browser forward such a URL as a Referer.
        # (Only those answers: the page itself keeps the default policy, which YouTube trailer embeds need.)
        if _TOKEN_IN_URL.search(getattr(self, "path", "") or ""):
            self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")   # a file is only ever what its Content-Type says
        # answering without reading the request body: say the connection ends here, so the client doesn't send its
        # next request down it (those unread bytes would be parsed as that request)
        if self.close_connection is True and getattr(self, "request_version", "") == "HTTP/1.1" \
                and not any(h.lower().startswith(b"connection:") for h in getattr(self, "_headers_buffer", [])):
            self.send_header("Connection", "close")
        _sent = b"".join(getattr(self, "_headers_buffer", None) or [])
        if b"Content-Type: text/html" in _sent:
            # the web app: never inside another site's frame (clickjacking), no <base>/plugin/form-target tricks.
            # index.html already carries the full policy (webcache.CSP); any other HTML answer gets this floor.
            if b"Content-Security-Policy:" not in _sent:
                self.send_header("Content-Security-Policy", HTML_CSP)
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            if not _TOKEN_IN_URL.search(getattr(self, "path", "") or ""):
                self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        super().end_headers()

    # ---- remote access (remote.py): header deadline for non-local peers, then who may come in from where
    def handle_one_request(self):
        nimbus_remote.pre_request(self)
        super().handle_one_request()

    def parse_request(self):
        if not super().parse_request():
            nimbus_remote.headers_done(self)
            return False
        deny = nimbus_remote.gate(self)
        if deny:
            self.close_connection = True
            self.send_error_json(*deny)
            return False
        return True

    # ---- responses
    def send_json(self, obj, code=200):
        obj = accounts.filter_json(self, obj)   # per-user / per-profile filters (parental controls), when registered
        obj = nimbus_parental.filter_json(self, obj)   # no-op unless this account / profile has parental limits (fails closed)
        body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        gz = len(body) > 1400 and accepts_gzip(self.headers.get("Accept-Encoding"))
        if gz:   # catalogue rows are ~0.4 MB of JSON: gzip makes them ~10x smaller (matters over Wi-Fi / Tailscale)
            import gzip as _gzip
            body = _gzip.compress(body, 5)
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, code, msg):
        if code >= 500 and nimbus_remote.is_public(self):   # no file paths / internals to internet visitors
            msg = "Something went wrong on the server."
        self.send_json({"error": msg}, code)

    def send_crash_json(self, exc):
        """An unexpected error: traceback to the server log, plain words to the page, the technical line as 'details'."""
        ref = nimbus_diag.log_exception("%s %s" % (self.command, self.path), exc)
        if nimbus_remote.is_public(self):
            return self.send_json({"error": "Something went wrong on the server.", "ref": ref}, 500)
        self.send_json({"error": nimbus_diag.friendly(exc), "details": "%s: %s" % (type(exc).__name__, exc), "ref": ref}, 500)

    def send_bytes(self, data, ctype, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_file(self, path, cache=True, untrusted=False):
        size = path.stat().st_size
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if untrusted and not (ctype.startswith(("video/", "audio/")) or ctype in SAFE_IMAGE_TYPES):
            # a library file that isn't a video / sound / plain picture (an .html or .svg that came with a download):
            # never rendered on this server's origin, where its scripts would act as whoever opened the link
            ctype = "application/octet-stream"
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        status = 200
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng.strip())
            if m:
                a, b = m.group(1), m.group(2)
                if a == "" and b:
                    start = max(0, size - int(b))
                else:
                    start = int(a or 0)
                    if b:
                        end = min(int(b), size - 1)
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "max-age=3600" if cache else "no-cache")
        if untrusted:
            self.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
            if ctype == "application/octet-stream":
                self.send_header("Content-Disposition", "attachment")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with open(path, "rb") as f:
                self._copy_range(f, start, length)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout, OSError):
            pass  # the browser seeked / closed the stream - totally normal

    def _copy_range(self, f, start, length):
        """Send `length` bytes of an open file from `start`. Zero-copy sendfile() where the OS has it (macOS/Linux),
        else 2 MiB reads - big 4K files stream at disk/network speed instead of being copied through Python 512 KB at a time."""
        try:
            self.wfile.flush()
        except Exception:
            pass
        if hasattr(os, "sendfile") and not getattr(self.server, "no_sendfile", False):
            try:
                sent = self.connection.sendfile(f, start, length)
                if sent >= length:
                    return
                start, length = start + sent, length - sent
            except (AttributeError, NotImplementedError, ValueError, OSError) as e:
                if isinstance(e, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
                    raise
        f.seek(start)
        remaining = length
        while remaining > 0:
            chunk = f.read(min(STREAM_CHUNK, remaining))
            if not chunk:
                break
            self.wfile.write(chunk)
            remaining -= len(chunk)

    def stream_video(self, url):
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        f = lib_path(qs.get("v", ""))
        if not FFMPEG or not inside_lib(f) or not is_video(f):
            return self.send_error_json(404, "Can't stream that")
        p = probe(f)
        if not p:
            return self.send_error_json(415, "Couldn't read that file")
        try:
            start = float(qs.get("start") or 0)
            audio = qs.get("audio")
            audio_idx = (int(audio) if audio not in (None, "", "null") else default_audio(p)) if p.get("audio") else None
        except ValueError:
            return self.send_error_json(400, "Bad start/audio value")
        if not math.isfinite(start):
            return self.send_error_json(400, "Bad start value")
        start = max(0.0, min(start, float(p.get("duration") or 1e9)))
        if audio_idx is not None:
            audio_idx = max(0, min(audio_idx, len(p["audio"]) - 1))
        sid = re.sub(r"[^a-zA-Z0-9]", "", qs.get("sid", ""))[:40] or "x"
        size = qs.get("q") if qs.get("q") in STREAM_SIZES else None
        vcopy = qs.get("vc") == "1" and size is None
        real_start = start
        if vcopy and p.get("video") and start > 0.3:
            # copied video can only start on a keyframe: restart there (cached lookup over a short window).
            # Transcodes keep ffmpeg's accurate seek - measured faster end-to-end than -noaccurate_seek, even for 4K.
            k = keyframe_before(f, start, p)
            real_start = k if k is not None else start
        # seek a hair past the keyframe so the demuxer lands exactly on it; output time 0 == real_start
        cmd = ffmpeg_stream_cmd(f, real_start + (0.001 if vcopy and real_start > 0 else 0), audio_idx, vcopy, qs.get("ac") == "1", p, size)
        stop_stream(sid)
        with _streams_lock:
            while len(_streams) >= MAX_STREAMS:  # too many viewers/tabs - stop the oldest
                old_sid, old = next(iter(_streams.items()))
                _streams.pop(old_sid)
                try:
                    old.kill()
                except Exception:
                    pass
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
            _streams[sid] = proc
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Stream-Start", f"{real_start:.6f}")
        self.send_header("Access-Control-Expose-Headers", "X-Stream-Start")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            while True:
                chunk = proc.stdout.read(STREAM_CHUNK)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            if proc.poll() is None:
                proc.kill()
            with _streams_lock:
                if _streams.get(sid) is proc:
                    _streams.pop(sid, None)

    def is_local_host(self):
        """Strictly this computer: loopback and not relayed by Tailscale Funnel (allow_remote_manage doesn't widen this)."""
        if self.headers.get("Tailscale-Funnel-Request") or self.headers.get("X-Forwarded-For"):
            return False
        return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def is_this_computer(self):
        """For things that only make sense on the server itself (remote-access setup, Show in Finder): a loopback
        peer that also addressed us as localhost - not a proxy on this machine relaying someone else."""
        return self.is_local_host() and accounts.is_loopback(self)

    def can_use_prowlarr(self):
        """Prowlarr SEARCH. Before accounts: this computer only. With accounts: every signed-in person, unless
        parental controls limit their account or the profile in use (release names carry no age rating)."""
        if not accounts.can_use_prowlarr(self, self._can_use_prowlarr_legacy()):
            return False
        try:
            if accounts.accounts_active(self) and nimbus_parental.restricts(nimbus_parental.layers(self)):
                return False
        except Exception:
            return False
        return True

    def can_grab_here(self):
        """Hand a release to THIS server's torrent app: people who may add to this server (owner, co-owner, admin),
        from a device that isn't limited. Everyone else requests it, or opens the magnet on their own device."""
        if not self.can_use_prowlarr():
            return False
        return accounts.can(self, "download", self._can_manage_legacy())

    def _can_use_prowlarr_legacy(self):
        # A loopback peer alone is insufficient when this server is exposed through a proxy.
        host = self.headers.get("Host", "")
        if not self.is_local_host() or not re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?", host, re.I):
            return False
        origin = self.headers.get("Origin")
        return not origin or origin.lower() in ("http://" + host.lower(), "https://" + host.lower())

    def can_manage(self):
        """Uploads/edits are only allowed from the host computer (or your own Tailscale devices),
        never from public visitors coming in through Tailscale Funnel or the LAN.
        Once accounts are set up (accounts.py): this computer acting as the owner, or a signed-in owner/admin."""
        return accounts.can_manage(self, self._can_manage_legacy())

    def can_admin(self):
        """Server settings: API keys, library folders, remote access, backups, encoding, the Prowlarr connection.
        Before accounts: same as can_manage. With accounts: this computer, or a signed-in owner / co-owner."""
        return accounts.can_admin(self, self._can_manage_legacy())

    def can_delete(self):
        return accounts.can_delete(self, self._can_manage_legacy())

    def is_owner(self):
        """The server's owner (or, before accounts exist, whoever may manage it)."""
        a = getattr(self, "auth", None)
        if a is None or not a.active:
            return self.can_admin()
        return bool(a.user and a.user.get("role") == "owner")

    def _can_manage_legacy(self):
        if nimbus_remote.is_public(self):   # internet visitors never manage through this legacy switch
            return False
        if load_config().get("allow_remote_manage"):
            return True
        # this computer itself: a loopback peer that isn't relayed (a reverse proxy on this machine passes strangers on
        # from 127.0.0.1 with X-Forwarded-For), asked for by a loopback name, and not another site's page posting here
        return accounts.is_loopback(self)

    # ---- routing
    def do_HEAD(self):
        self.do_GET()

    def do_DELETE(self):   # the accounts API, plus removing a profile picture
        if nimbus_limits.pre(self):   # profile PINs, trusted devices, per-device limits (limits.py)
            return
        if accounts.gate(self):
            return
        m_av = re.fullmatch(r"/api/profiles/(p\d{1,12})/avatar", urllib.parse.urlparse(self.path).path)
        if m_av and self.command == "DELETE":
            try:
                return self.send_json(profile_avatar(m_av.group(1), accounts.profile_owner(self)))
            except ValueError as e:
                return self.send_error_json(400, str(e))
        url = urllib.parse.urlparse(self.path)
        if titlerequests.handles(url.path):   # PATCH = approve / decline, DELETE = withdraw
            return self.title_requests(url)
        self.close_connection = True   # a body sent with it was never read
        self.send_error_json(404, "Unknown endpoint")

    def title_requests(self, url):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 8192:
            self.close_connection = True
            return self.send_error_json(413, "Too much data.")
        code, out = titlerequests.route(self, self.command, url.path, qs_get(url, "p"), self.read_body_json)
        return self.send_json(out, code)

    do_PATCH = do_DELETE

    def do_GET(self):
        if linked.pre(self):      # linked servers (linked.py): a peer's signed request, or a link handshake
            return
        if nimbus_limits.pre(self):   # profile PINs, trusted devices, per-device limits (limits.py)
            return
        if accounts.gate(self):   # accounts API, or "sign in first" once an owner exists
            return
        if nimbus_parental.handle(self):   # parental API, locked-profile rules, titles this profile may not open
            return
        url = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(url.path)
        nimbus_presence.note(self, path)   # who is connected / streaming right now (presence.py)
        nimbus_awake.note(self, path)   # transfers that may keep this device awake (awake.py)
        if linked.route(self, url, path):   # /linked/<server>/..., /api/link/..., calls about a video on a linked server
            return
        if nimbus_handoff.route(self, url, path):   # a device's profiles, hand-off codes, profile export (handoff.py)
            return
        if path.startswith("/api/") and path not in ("/api/status", "/api/perf", "/api/stream", "/api/bars/playing"):
            WARM["busy"] = time.time()      # someone is browsing: the background warm-up steps aside
        try:
            if path.startswith("/api/stream/") and stream_get(self, path, url):   # on-the-fly conversion (transcode.py)
                return
            if path == "/api/library/sizes":   # per-title / per-episode file sizes for Library → Select
                if not self.can_manage():
                    return self.send_error_json(403, "Only the host can do that")
                return self.send_json(libdelete.sizes(sys.modules[__name__]))
            if titlerequests.handles(path):
                return self.title_requests(url)
            if path == "/api/folders":
                if self.can_manage():
                    try:
                        scan_library()   # fills each folder's count/status (cached; slow libraries scan in the background)
                    except Exception:
                        pass
                fl = folder_list()
                if not self.can_manage():
                    fl = [{"id": f["id"], "name": f["name"], "status": f["status"], "main": f["main"], "remote": f["remote"]} for f in fl]
                return self.send_json({"folders": fl})
            if path == "/api/browse":
                if not self.can_admin():
                    return self.send_error_json(403, "Only on the computer running " + BRAND)
                return self.send_json(browse_dirs(qs_get(url, "path")))
            if path == "/api/epthumb":
                name = qs_get(url, "f")
                f = EPTHUMB_DIR / Path(name).name
                if not re.fullmatch(r"[0-9a-f]{20}\.(jpg|jpeg|png|webp)", name) or not f.is_file():
                    return self.send_error_json(404, "Not found")
                data = f.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/png" if name.endswith("png") else "image/webp" if name.endswith("webp") else "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "max-age=86400")
                self.end_headers()
                self.wfile.write(data)
                return
            if path == "/api/shows/missing":   # aired episodes you don't have (banner inside the show modal)
                return self.send_json(show_missing(qs_get(url, "id"), qs_get(url, "tmdb")))
            if path in ("/api/prowlarr/episode", "/api/prowlarr/complete"):
                if not self.can_use_prowlarr():
                    return self.send_error_json(403, "Prowlarr is available on the computer running Nimbus.")
                try:
                    return self.send_json(show_find(path.rsplit("/", 1)[1], url))
                except prowlarr.ProwlarrError as e:
                    return self.send_error_json(502, str(e))
            if path in ("/api/prowlarr/config", "/api/prowlarr/search", "/api/prowlarr/indexers"):
                if not self.can_use_prowlarr():
                    return self.send_error_json(403, "Prowlarr is available on the computer running Nimbus.")
                cfg = load_config()
                if path.endswith("/config"):   # the address is a server setting: only people who manage it see it
                    # every signed-in person (not held back by parental controls) may ask: is there a search, and
                    # where may I save a result? targets = this server ("local") and linked devices that allow it.
                    try:
                        targets = [{"id": t["id"], "name": t.get("name"), "here": bool(t.get("here"))}
                                   for t in linked.targets(self)["targets"]]
                    except Exception:
                        targets = [{"id": "local", "name": BRAND, "here": True}] if self.can_grab_here() else []
                    return self.send_json({"url": cfg.get("prowlarr_url", "") if self.can_admin() else "",
                                           "configured": bool(cfg.get("prowlarr_api_key")), "canSearch": True,
                                           "targets": targets,
                                           "canGrab": self.can_grab_here(), "canAdmin": self.can_admin()})
                try:
                    if path.endswith("/indexers"):
                        return self.send_json(prowlarr.indexers(cfg))
                    indexer = qs_get(url, "indexer")
                    if indexer and not re.fullmatch(r"[1-9][0-9]{0,9}", indexer):
                        raise ValueError("Select a valid Prowlarr indexer.")
                    return self.send_json(prowlarr.search(cfg, qs_get(url, "q").strip(), qs_get(url, "kind"),
                                                          qs_get(url, "year"), int(indexer) if indexer else None))
                except prowlarr.ProwlarrError as e:
                    return self.send_error_json(502, str(e))
            if path == "/api/ping":   # reachability probe for apps choosing between LAN / direct / Tailscale: the id only
                return self.send_json({"id": accounts.server_info().get("id", "")})
            if path in ("/api/vpn/status", "/api/vpn/qbt"):   # VPN guard for downloads (vpnguard.py)
                if not self.can_use_prowlarr():
                    return self.send_error_json(403, "The VPN check belongs to people who can add to the server.")
                if path.endswith("/qbt"):
                    return self.send_json(nimbus_vpn.qbt_status() if self.is_local_host() else {"configured": False})
                st = nimbus_vpn.status()
                if not self.is_local_host():   # other devices: just whether the server's VPN is on
                    st = {k: st[k] for k in ("active", "mode", "name", "canConnect", "platform") if k in st}
                return self.send_json(st)
            if path == "/api/keys":   # API keys for approved devices (keyshare.py)
                a_ = getattr(self, "auth", None)
                on_ = bool(a_ is not None and a_.active and a_.user)
                st_, j_ = nimbus_keyshare.answer(a_.role if on_ else None, on_ and nimbus_limits.device_allows(self, "settings"),
                                                  load_config(), on_ and a_.user.get("shareArtworkKeys") is True)
                return self.send_json(j_, st_)
            if path == "/api/awake":   # should this device stay awake right now (this computer only; awake.py)
                if not self.is_this_computer():
                    return self.send_error_json(403, "Sleep is decided on the device running Nimbus.")
                return self.send_json(nimbus_awake.state())
            if path == "/api/presence":   # who is connected / watching right now (owner, co-owner or this computer)
                if not self.can_admin():
                    return self.send_error_json(403, "Only the owner can see who is connected.")
                snap = nimbus_presence.snapshot()
                snap["summary"] = nimbus_presence.summary(snap)
                return self.send_json(snap)
            if path == "/api/p2p/status":   # zero-setup remote access (remote.py): running?, server id, connected devices
                if not self.can_admin():
                    return self.send_error_json(403, "Only the owner can see this.")
                return self.send_json(nimbus_remote.p2p_status())
            if path == "/api/remote/status":   # remote access: addresses, HTTPS fingerprint, router rule (host only)
                if not self.can_admin():
                    return self.send_error_json(403, "Remote access is set up on the computer running Nimbus.")
                return self.send_json(nimbus_remote.status())
            if path == "/api/perf":   # debugging slow pages: recent TMDB calls, cache and warm-up state (host only)
                if not self.is_this_computer() or not self.can_admin():
                    return self.send_error_json(403, "Host only")
                return self.send_json({"tmdb": {"calls": TMDB_TIMING["calls"], "avgMs": round(TMDB_TIMING["ms"] / max(1, TMDB_TIMING["calls"])),
                                                "recent": list(TMDB_TIMING["log"])[-60:]},
                                       "cacheEntriesInMemory": len(_tc_mem), "warm": WARM,
                                       "librarySecs": round(_main_scan.get("secs", 0.0), 3)})
            if path == "/api/fanart/config":
                return self.send_json(fanart_status())
            if path == "/api/backup":   # download a backup zip (host only; keys only when asked)
                if not self.can_admin():
                    return self.send_error_json(403, "Only the host can export a backup")
                # keys and accounts (password hashes, paired devices): the owner only, never an admin
                blob = backup_export(qs_get(url, "keys") in ("1", "true", "yes") and self.is_owner())
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition", 'attachment; filename="%s"' % nimbus_backup.backup_filename())
                self.send_header("Content-Length", str(len(blob)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(blob)
                return
            if path == "/api/recs":           # ratings-driven recommendations (per profile)
                try:
                    ex = [x for x in (qs_get(url, "exclude") or "").split(",") if x][:400]
                    return self.send_json(nimbus_recs.recommend(_recs_pid(url), qs_get(url, "row") or "for-you",
                                                                max(1, min(40, int(qs_get(url, "count") or 20))), ex))
                except NoKey:
                    return self.send_json({"error": "no_key", "items": []})
                except Offline:
                    return self.send_json({"error": "offline", "offline": True, "items": []})
                except ValueError as e:
                    return self.send_error_json(400, str(e))
            if path == "/api/recs/profile":
                try:
                    return self.send_json(nimbus_recs.profile_summary(_recs_pid(url)))
                except ValueError as e:
                    return self.send_error_json(400, str(e))
            if path.startswith("/api/encode/"):   # shrink-files queue: owner, admins and people with "convert"
                if not accounts.can(self, "convert", self.can_admin()):
                    return self.send_error_json(403, "Only the host can manage encoding")
                if path == "/api/encode/caps":
                    return self.send_json(nimbus_encode.caps())
                if path == "/api/encode/queue":
                    return self.send_json(nimbus_encode.queue_state())
                if path == "/api/encode/estimate":
                    return self.send_json(nimbus_encode.get_estimate(qs_get(url, "key")))
                if path == "/api/encode/defaults":
                    return self.send_json(nimbus_encode.track_defaults())
                if path == "/api/encode/tracks":
                    try:
                        return self.send_json(nimbus_encode.tracks_for(qs_get(url, "id"), qs_get(url, "preset") or "tidy"))
                    except ValueError as e:
                        return self.send_error_json(400, str(e))
                if path == "/api/encode/log":
                    data = nimbus_encode.job_log(qs_get(url, "job")).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(data)
                    return
                return self.send_error_json(404, "Unknown encode endpoint")
            if path == "/api/backups":   # the automatic / safety backups kept on this computer
                if not self.can_admin():
                    return self.send_error_json(403, "Only the host can see backups")
                return self.send_json({"dir": str(nimbus_backup.backups_dir(DATA)), "backups": nimbus_backup.list_backups(DATA)})
            if path == "/api/selfcheck":   # what this computer's Python / TLS / tools can do (Settings -> Diagnostics)
                if not self.is_this_computer() or not self.can_admin():
                    return self.send_error_json(403, "Diagnostics are only shown on the computer running Nimbus")
                return self.send_json(nimbus_diag.selfcheck({"version": APP_VERSION, "ffmpeg": bool(FFMPEG), "ffprobe": bool(FFPROBE),
                                                             "ffmpegInfo": ffmpeg_info(), "dataDir": str(DATA)}))
            if path == "/api/status":
                return self.send_json({"online": net_online(), "tmdb": bool(clean_key(load_config().get("tmdb_api_key", ""))),
                                       "ffmpeg": bool(FFMPEG), "fanart": fanart_on(), "version": APP_VERSION,
                                       "build": nimbus_diag.build_id(),
                                       # what Settings → About shows: the release ("0.2.4", or "dev") and which core answers
                                       "release": release_name(), "server": "python",
                                       # set by the apps when the Rust core (the default) couldn't run and Python took over
                                       **({"fallback": CORE_FALLBACK} if CORE_FALLBACK else {}),
                                       # pictures through the local cache: on for this computer / LAN / your own tailnet,
                                       # off for public Funnel visitors (TMDB's CDN is faster for them than your upload)
                                       "imgProxy": img_cache_enabled() and not self.headers.get("Tailscale-Funnel-Request"),
                                       **({"dataDir": str(DATA), "configPath": str(CONFIG_FILE)} if self.can_admin() else {})})
            if path == "/img":
                src = qs_get(url, "u")
                if not src or not img_host_allowed(src):
                    return self.send_error_json(400, "Not an image Nimbus serves")
                inm = self.headers.get("If-None-Match", "")
                etag_guess = '"' + hashlib.sha1(src.encode("utf-8")).hexdigest() + '"'
                if inm and inm.strip() == etag_guess:
                    self.send_response(304)
                    self.send_header("ETag", etag_guess)
                    self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                    self.end_headers()
                    return
                try:
                    data, ctype, h = img_cache_get(src)
                except urllib.error.HTTPError as e:
                    return self.send_error_json(404 if e.code == 404 else 502, "Image unavailable")
                except Exception:
                    return self.send_error_json(502, "Image unavailable")
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                self.send_header("ETag", '"' + h + '"')
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)
                return
            if path == "/api/ratings":
                return self.send_json(batch_ratings([x for x in qs_get(url, "ids").split(",") if x]))
            if path == "/api/art/candidates":
                return self.send_json(art_candidates(qs_get(url, "key")))
            if path == "/api/art":
                q_ = urllib.parse.parse_qs(url.query)
                ids = [x for x in qs_get(url, "ids").split(",") if x]
                ids += ["lib:" + x for x in q_.get("lib", []) if x]     # library ids may contain commas: ?lib=<id>&lib=<id>
                if qs_get(url, "early") == "1":   # newer pages: finished cards come back at once, the rest are listed as pending
                    pend = []
                    art_ = batch_art(ids, early=0.9, pending=pend)
                    return self.send_json({"art": art_, "pending": pend})
                return self.send_json(batch_art(ids))
            if path == "/api/library":
                lib = scan_library()
                for t in lib.get("titles", []):   # TMDB art + recommended card/hero picture, from the cache only
                    try:
                        t.update(library_art(t))
                    except Exception as e:
                        print(f"  ! art for {t.get('id')}: {e}")
                lib["artPending"] = warm_library_art(lib.get("titles", []))   # fetches missing art in the background
                warm_meta([(t["type"], t["tmdbId"]) for t in lib.get("titles", []) if t.get("tmdbId") and not meta_complete(t["type"], t["tmdbId"])],
                          front=True)   # library titles jump the queue
                lib["ratingPending"] = meta_pending()
                lib["canManage"] = self.can_manage()
                lib["canAdmin"] = self.can_admin()     # server settings (owner / co-owner once accounts exist)
                lib["canDelete"] = self.can_delete()
                lib["version"] = APP_VERSION
                lib["online"] = net_online()
                if not lib["canManage"]:   # visitors get folder names, never paths on this computer
                    lib = dict(lib, folders=[{"id": f["id"], "name": f["name"], "status": f["status"], "main": f["main"],
                                              "remote": f["remote"]} for f in lib.get("folders", [])])
                if lib["canManage"]:
                    maybe_auto_tidy(lib["titles"])
                    _rv = load_review()
                    lib["reviewCount"] = len({r.get("group") or review_group_key(r["video"], r.get("parsed")) for r in _rv})  # questions, not files
                    lib["reviewFiles"] = len(_rv)
                return self.send_json(lib)
            if path == "/api/avatars":      # built-in avatar library (static/avatars, see gen.py)
                return self.send_json(nimbus_avatars.manifest())
            if path.startswith("/api/avatars/u/"):   # an uploaded profile picture
                f = nimbus_avatars.file_for(DATA, path.rsplit("/", 1)[1])
                if not f:
                    return self.send_error_json(404, "Not found")
                data = f.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", nimbus_avatars.TYPES[f.suffix[1:]])
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "private, max-age=31536000, immutable")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
                self.end_headers()
                self.wfile.write(data)
                return
            if path == "/api/profiles":
                # with accounts: the signed-in person's profiles, narrowed or widened for this device (handoff.py)
                return self.send_json({"profiles": nimbus_handoff.visible(self)})
            if path == "/api/subs/config":
                return self.send_json(subs_config())
            if path == "/api/subs/search":
                if not self.can_manage():
                    return self.send_error_json(403, "Finding subtitles works on the computer running " + BRAND)
                if not net_online():
                    return self.send_json({"error": "You're offline", "offline": True, "results": []})
                try:
                    langs = [x for x in (qs_get(url, "langs") or "").split(",") if x] or None
                    return self.send_json(subs_search(qs_get(url, "video"), langs))
                except ValueError as e:
                    return self.send_json({"error": str(e), "results": []})
            if path == "/api/genres":
                return self.send_json({"genres": list(UNIFIED_GENRES), "subgenres": subgenre_options(), **filters.options()})
            if path == "/api/library/filter":
                return self.send_json(library_filter({k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}))
            if path == "/api/franchises/search":
                return self.send_json(franchise_search(qs_get(url, "q")))
            if path == "/api/franchises":
                return self.send_json({"franchises": [{"key": k, "name": n} for k, n, _ in FRANCHISES]})
            if path.startswith("/api/catalog/"):
                qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                if not net_online() and path not in ("/api/catalog/details", "/api/catalog/art", "/api/catalog/person"):
                    # offline: answer instantly, the page falls back to local titles (details/art still serve the cache)
                    return self.send_json({"offline": True, "error": "offline", "rows": [], "results": [], "ids": [], "art": {}})
                try:
                    what = path[len("/api/catalog/"):]
                    if what in ("details", "season") and not qs.get("id"):
                        return self.send_error_json(400, "Which title?")
                    if what == "rows":
                        rows_ = catalog_rows(qs.get("page", "home"))
                        return self.send_json({"rows": rows_, "ratingPending": meta_pending(), "artPending": art_pending()})
                    if what == "details":
                        try:
                            return self.send_json(catalog_details(qs.get("type", "movie"), qs["id"]))
                        except NotOnTmdb as e:
                            return self.send_error_json(404, str(e))
                    if what == "hero":
                        return self.send_json({"items": hero_candidates(qs.get("page", "home"))})
                    if what == "person":
                        return self.send_json(catalog_person(qs.get("id")))
                    if what == "season":
                        return self.send_json(catalog_season(qs["id"], qs.get("s", 1)))
                    if what == "filter":
                        split = lambda v: [g for g in qs.get(v, "").split(",") if g]
                        res_ = catalog_filter(qs.get("type", "all"), split("genres"), split("exclude"),
                                              qs.get("sort", "popular"), qs.get("page", 1), qs.get("franchise", ""),
                                              filters.parse_extra(qs))
                        if isinstance(res_, dict):
                            res_ = dict(res_, ratingPending=meta_pending(), artPending=art_pending())
                        return self.send_json(res_)
                    if what == "available-rows":
                        cap = qs.get("own", "0")
                        rpt = str(qs.get("perTitle", ""))       # "Allowed rows per movie/show" (0 = unlimited)
                        if not rpt and qs.get("p") and qs.get("recommend", "1") != "0":
                            try:                                    # default: the profile's Recommendations setting
                                v = nimbus_recs.settings(_recs_pid(url)).get("ownRowsPerTitle", 2)
                                rpt = "0" if v == "all" else str(int(v))
                            except Exception:
                                rpt = "2"
                        res_ = available_rows(qs.get("page", "home"), int(cap) if str(cap).isdigit() else 0,
                                              [x for x in qs.get("exclude", "").split(",") if x], qs.get("recommend", "1") != "0",
                                              max(0, min(10, int(rpt))) if rpt.isdigit() else 0)
                        return self.send_json(dict(res_, ratingPending=meta_pending(), artPending=art_pending()))
                    if what == "row":
                        return self.send_json(dict(catalog_row_page(qs.get("key", ""), qs.get("page", 1)), ratingPending=meta_pending(), artPending=art_pending()))
                    if what == "franchise-match":
                        return self.send_json({"ids": franchise_match(qs.get("key", ""), [x for x in qs.get("ids", "").split(",") if x])})
                    if what == "search":
                        res_ = catalog_search(qs.get("q", ""))
                        out_ = {"results": res_, "ratingPending": meta_pending(), "artPending": art_pending()}
                        if qs.get("people") == "1":      # opt-in, so existing clients get the same answer as before
                            out_["people"] = catalog_search_people(qs.get("q", ""))
                        return self.send_json(out_)
                    if what == "art":   # older name for /api/art
                        return self.send_json({"art": batch_art([x for x in qs.get("ids", "").split(",") if x])})
                except NoKey:
                    return self.send_json({"error": "no_key", "rows": [], "results": []})
                except Offline:
                    return self.send_json({"error": "offline", "offline": True, "rows": [], "results": []})
                except ValueError as e:
                    return self.send_json({"error": str(e), "rows": [], "results": []})
                return self.send_error_json(404, "Unknown")
            if path == "/api/state":
                qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                return self.send_json(get_state(qs.get("p")))
            if path == "/api/lists":
                qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                return self.send_json({"lists": get_state(qs.get("p"))["lists"]})
            if path == "/api/sync":                          # other devices: what changed since my cursor?
                qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                try:
                    lim = int(qs.get("limit") or 0)
                    out = sync_pull(qs.get("p"), qs.get("since"), lim)
                    if qs.get("portable") == "1":   # roaming profiles: only what travels between servers
                        out["changes"] = [c for c in out["changes"] if nimbus_handoff.is_portable(c.get("k"))]
                        out["portable"] = True
                    return self.send_json(out)
                except ValueError as e:
                    return self.send_error_json(400, str(e))
            if path == "/api/play":
                qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                caps = json.loads(qs.get("caps") or "{}")
                try:
                    plan = play_plan(qs.get("v", ""), caps, qs.get("audio"), qs.get("lang"), qs.get("vt") == "1",
                                     force_stream=qs.get("mse") == "1")   # ?mse=1: one MediaSource, quality switches without stopping
                    if self.is_local_host():
                        # the native app on this Mac opens the file itself (mpv: instant seeks, no HTTP in between)
                        plan["localPath"] = str(lib_path(qs.get("v", "")))
                    return self.send_json(plan)
                except ValueError as e:
                    return self.send_error_json(404, str(e))
            if path == "/api/stream":
                return self.stream_video(url)
            if path == "/api/thumb":
                qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                w_ = qs.get("w", "640")
                out = make_thumb(qs.get("v", ""), int(w_) if w_.isdigit() else 640)
                if not out:
                    return self.send_error_json(404, "No thumbnail")
                return self.send_file(out, cache=True)
            if path == "/api/mediainfo":
                try:
                    caps = json.loads(qs_get(url, "caps") or "null")
                    return self.send_json(media_info(qs_get(url, "id"), caps if isinstance(caps, dict) else None))
                except (ValueError, json.JSONDecodeError) as e:
                    return self.send_error_json(404, str(e))
            if path == "/api/markers":
                try:
                    return self.send_json(get_markers(qs_get(url, "id")))
                except ValueError as e:
                    return self.send_error_json(404, str(e))
            if path == "/api/bars":   # burned-in black bars for the native player (see bars.py): cached answer, else queued
                try:
                    vf = _marker_video(qs_get(url, "video") or "")
                except ValueError as e:
                    return self.send_error_json(404, str(e))
                sc = bars_scanner()
                hit = sc.cached(vf) if sc else None
                if hit is None and sc and FFMPEG:
                    sc.enqueue(vf)
                return self.send_json({"crop": None if hit in (None, "none") else hit, "known": hit is not None,
                                       "status": sc.status(vf) if sc else {"state": "unavailable"}})
            if path == "/api/markers/status":
                st = marker_detector().status() if FFMPEG else {"queue": 0, "running": False, "paused": False}
                return self.send_json(dict(st, ffmpeg=bool(FFMPEG)))
            if path == "/api/markers/prefetch":   # the details window opened a show: ?title=<id>[&season=N]
                return self.send_json(prefetch_title_markers(qs_get(url, "title"), qs_get(url, "season")))
            if path == "/api/subs/list":  # subtitle files kept next to a video (the native player's fresh copy)
                vf = lib_path(qs_get(url, "video") or "")
                return self.send_json({"subtitles": subtitles_for(vf) if inside_lib(vf) and is_video(vf) else []})
            if path == "/api/subs/syncstatus":
                qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                sp = qs.get("path", "")
                st = SUBSYNC_STATUS.get(sp) or {"state": "idle"}
                return self.send_json(dict(st, offset=sub_offsets().get(sp, 0), scale=sub_scales().get(sp, 1.0), path=sp))
            if path == "/api/subtrack":
                qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                try:
                    out = extract_sub(qs.get("v", ""), int(qs.get("i", 0)))
                except ValueError as e:
                    return self.send_error_json(404, str(e))
                sc = sub_scales().get(f"embedded/{qs.get('v', '')}#{int(qs.get('i', 0))}")
                if sc and abs(sc - 1) > 1e-6:
                    import subsync
                    return self.send_bytes(subsync.scale_text(out.read_text("utf-8", errors="replace"), sc).encode("utf-8"), "text/vtt; charset=utf-8")
                return self.send_bytes(out.read_bytes(), "text/vtt; charset=utf-8")
            if path == "/api/tidy/status":
                if not self.can_manage():   # file names waiting for review are the library manager's business
                    return self.send_json({"job": None, "review": [], "settings": {}, "canUndo": False, "tmdb": True})
                return self.send_json(tidy_status())
            if path == "/api/tidy/search":
                if not self.can_manage():
                    return self.send_error_json(403, "Only people who manage the library can do that")
                qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                try:
                    p_ = {"kind": "episode" if qs.get("kind") == "show" else "movie", "title": qs.get("q", ""), "year": None}
                    m = re.search(r"\b((?:19|20)\d{2})\b", qs.get("q", ""))
                    if m:
                        p_["year"], p_["title"] = int(m.group(1)), qs.get("q", "").replace(m.group(1), "").strip()
                    return self.send_json({"results": tmdb_candidates(p_)})
                except NoKey:
                    return self.send_json({"results": [], "error": "no_key"})
            if path == "/api/media-info":
                return self.send_json({"ffmpeg": bool(FFMPEG), "ffprobe": bool(FFPROBE), "hw": HW_ENCODER,
                                       "path": FFMPEG if self.can_admin() else None, "install": "brew install ffmpeg"})
            if path.startswith("/media/"):
                f = lib_path(path[len("/media/"):])
                if not inside_lib(f) or not f.is_file() or f.suffix.lower() not in MEDIA_SERVE_EXT:
                    return self.send_error_json(404, "Not found")
                return self.send_file(f, cache=f.suffix.lower() in VIDEO_EXT, untrusted=True)
            if path.startswith("/subs/"):
                f = lib_path(path[len("/subs/"):])
                if (not inside_lib(f) or not f.is_file() or f.suffix.lower() not in SUB_SERVE_EXT
                        or f.stat().st_size > SUB_SERVE_MAX):
                    return self.send_error_json(404, "Not found")
                text = decode_sub(f.read_bytes()).replace("\r\n", "\n").replace("\r", "\n")   # older .srt files: Windows-1252 / UTF-16
                sc = sub_scales().get(rel(f))
                if sc and abs(sc - 1) > 1e-6:   # frame-rate fix from auto-sync (the offset is applied by the player)
                    import subsync
                    text = subsync.scale_text(text, sc)
                if f.suffix.lower() == ".srt":
                    text = srt_to_vtt(text)
                return self.send_bytes(text.encode("utf-8"), "text/vtt; charset=utf-8")
            if path.startswith("/api/"):   # never answer an API call with the web page (it breaks JSON parsing)
                return self.send_error_json(404, "Unknown endpoint - restart " + BRAND + " after updating server.py")
            # static files (single-page app: unknown paths -> index.html)
            f = (STATIC / path.lstrip("/")).resolve()
            if path == "/" or not str(f).startswith(str(STATIC.resolve()) + os.sep) or not f.is_file():
                f = STATIC / "index.html"
            if webcache.send(self, f, url.query, STATIC, f.name == "index.html" and f.parent == STATIC):   # ETag / gzip / versioned
                return
            return self.send_file(f, cache=False)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except ValueError as e:   # bad/unknown ids, disconnected folders, junk query values: a clean 400, not a 500
            self.send_error_json(400, str(e))
        except Exception as e:
            self.send_crash_json(e)

    def read_body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}")

    def do_POST(self):
        if linked.pre(self):      # linked servers (linked.py)
            return
        if nimbus_limits.pre(self):   # profile PINs, trusted devices, per-device limits (limits.py)
            return
        if accounts.gate(self):
            return
        if nimbus_parental.handle(self):
            return
        url = urllib.parse.urlparse(self.path)
        path = url.path
        nimbus_presence.note(self, path)
        nimbus_awake.note(self, path, "POST")
        if linked.route(self, url, path):
            return
        if nimbus_handoff.route(self, url, path):
            return
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if titlerequests.handles(path):
                return self.title_requests(url)
            if path.startswith("/api/stream/") and n <= 65536 and stream_post(self, path):   # on-the-fly conversion (transcode.py): any viewer
                return
            if path == "/api/p2p/settings":   # {enabled?, relays?}: owner, never through the gateway itself
                if not self.can_admin() or nimbus_remote.via_p2p(self) or n > 10000:
                    self.close_connection = True
                    return self.send_error_json(403, "Only the owner can change this, on the server's own network.")
                try:
                    return self.send_json(nimbus_remote.set_p2p_settings(self.read_body_json() if n else {}))
                except ValueError as e:
                    return self.send_error_json(400, str(e))
            if path.startswith("/api/remote/"):   # remote access settings: only ever from this computer itself
                if not self.is_this_computer() or not self.can_admin() or n > 4096:
                    self.close_connection = True
                    return self.send_error_json(403, "Remote access is set up on the computer running Nimbus.")
                body = self.read_body_json() if n else {}
                if path == "/api/remote/settings":
                    return self.send_json(nimbus_remote.set_settings(body))
                if path == "/api/remote/cert":
                    nimbus_remote.ensure_cert(regenerate=bool(isinstance(body, dict) and body.get("regenerate")))
                    return self.send_json(nimbus_remote.restart_tls())
                if path == "/api/remote/publicip":
                    return self.send_json(nimbus_remote.lookup_public_ip())
                if path == "/api/remote/automap":   # "Try again": ask the router for the port forward now
                    return self.send_json(nimbus_remote.retry_port_mapping())
                if path == "/api/remote/test":
                    return self.send_json(nimbus_remote.test_reachable())
                return self.send_error_json(404, "Unknown remote endpoint")
            if path == "/api/keys/share":   # who may copy the API keys: owner only (keyshare.py)
                if n > 4096:
                    self.close_connection = True
                    return self.send_error_json(400, "Request too large.")
                a_ = getattr(self, "auth", None)
                on_ = bool(a_ is not None and a_.active and a_.user)
                if n:
                    self.read_body_json()
                if not (on_ and a_.role == "owner" and self.can_admin()):
                    return self.send_error_json(403, nimbus_keyshare.DENIED)
                return self.send_json({"ok": True, "note": "Use People settings to share artwork keys with an account."})
            if path in ("/api/awake/settings", "/api/awake/release"):   # keep-awake rule (this computer only)
                if not self.is_this_computer() or n > 4096:
                    self.close_connection = True
                    return self.send_error_json(403, "Sleep is decided on the device running Nimbus.")
                body = self.read_body_json() if n else {}
                if path.endswith("/release"):
                    return self.send_json(nimbus_awake.release())
                if not self.can_admin():
                    return self.send_error_json(403, "Only the owner can change when this device stays awake.")
                try:
                    return self.send_json(nimbus_awake.set_settings(body))
                except ValueError as e:
                    return self.send_error_json(400, str(e))
            if path.startswith("/api/vpn/"):   # VPN guard: check / switch on before a download, settings (vpnguard.py)
                if not self.can_use_prowlarr() or n > 4096:
                    self.close_connection = True
                    return self.send_error_json(403, "The VPN check belongs to people who can add to the server.")
                body = self.read_body_json() if n else {}
                if not isinstance(body, dict):
                    raise ValueError("Expected a JSON object.")
                local = self.is_this_computer()   # not a proxy on this machine relaying another device
                if path == "/api/vpn/ensure":
                    kind = "magnet" if body.get("kind") == "magnet" else "grab"
                    st = nimbus_vpn.ensure(kind, local, connect_now=body.get("connect") is True)
                    if not local:
                        st = {k: st[k] for k in ("ok", "applies", "ask", "active", "mode", "name", "canConnect", "target", "wait") if k in st}
                    return self.send_json(st)
                if not local:   # settings and qBittorrent: only on the computer running Nimbus
                    return self.send_error_json(403, "VPN settings are changed on the computer running Nimbus.")
                if path == "/api/vpn/settings":
                    return self.send_json(nimbus_vpn.set_settings(body))
                if path == "/api/vpn/connect":
                    return self.send_json(nimbus_vpn.connect())
                if path == "/api/vpn/open":   # bring the VPN's own app to the front (the person presses Connect there)
                    try:
                        return self.send_json(nimbus_vpn.open_app(body.get("app") if isinstance(body.get("app"), str) else None))
                    except ValueError as e:
                        return self.send_error_json(400, str(e))
                if path == "/api/vpn/qbt/bind":
                    try:
                        return self.send_json(nimbus_vpn.qbt_bind(unbind=body.get("unbind") is True))
                    except nimbus_vpn.QbtError as e:
                        return self.send_error_json(502, str(e))
                return self.send_error_json(404, "Unknown VPN endpoint")
            if path == "/api/prowlarr/grab":   # a search result (.torrent or magnet, by its grab id) -> a torrent app
                if not self.can_use_prowlarr():
                    self.close_connection = True
                    return self.send_error_json(403, "Prowlarr is available on the computer running Nimbus.")
                if n <= 0 or n > 1024 or self.headers.get_content_type() != "application/json":
                    self.close_connection = True
                    return self.send_error_json(400, "Expected a JSON grab request.")
                body = self.read_body_json()
                if not isinstance(body, dict) or not isinstance(body.get("id"), str) or len(body["id"]) > 64:
                    raise ValueError("Expected a result id.")
                target = body.get("target")
                if target not in (None, "", "local"):   # a linked device: it decides (its grants, its VPN guard)
                    if not isinstance(target, str) or len(target) > 64:
                        raise ValueError("Unknown device.")
                    try:
                        return self.send_json(linked.send_grab(self, {"target": target, "grab": body["id"],
                                                                      "title": str(body.get("title") or "")[:200]}))
                    except PermissionError as e:
                        return self.send_error_json(403, str(e))
                    except prowlarr.ProwlarrError as e:
                        return self.send_error_json(502, str(e))
                if not self.can_grab_here():
                    return self.send_error_json(403, "You can't add downloads to this server. Request the title, or open it on your own device.")
                if not nimbus_vpn.allow_grab(body.get("anyway") is True):   # it opens on this computer
                    return self.send_json({"error": "Your VPN isn't connected.", "vpn": True}, 409)
                if target == "local" and str(prowlarr.peek(body["id"]) or "").startswith("magnet:"):
                    linked._hand_over(magnet=prowlarr.peek(body["id"]))       # the magnet opens in this server's torrent app
                    return self.send_json({"opened": True, "kind": "magnet"})
                try:
                    return self.send_json(prowlarr.grab(load_config(), body["id"], str(DATA / "torrents")))
                except prowlarr.ProwlarrError as e:
                    return self.send_error_json(502, str(e))
            if path in ("/api/prowlarr/config", "/api/prowlarr/indexers"):
                if not self.can_use_prowlarr() or not self.can_admin():   # the connection + defaults are server settings
                    self.close_connection = True
                    return self.send_error_json(403, "Prowlarr is available on the computer running Nimbus.")
                if n <= 0 or n > 4096 or self.headers.get_content_type() != "application/json":
                    self.close_connection = True
                    return self.send_error_json(400, "Expected a JSON connection configuration.")
                body = self.read_body_json()
                if not isinstance(body, dict):
                    raise ValueError("Expected a JSON connection configuration.")
                if path.endswith("/indexers"):
                    cfg = load_config()
                    try:
                        selected = prowlarr.indexer_selection(cfg, body.get("ids"))
                    except prowlarr.ProwlarrError as e:
                        return self.send_error_json(502, str(e))
                    # Re-read after the upstream call so a concurrent settings save isn't lost.
                    latest = load_config()
                    if any(latest.get(k) != cfg.get(k) for k in ("prowlarr_url", "prowlarr_api_key", "prowlarr_indexer_ids")):
                        return self.send_error_json(409, "Prowlarr settings changed. Reload Settings and try again.")
                    latest["prowlarr_indexer_ids"] = selected
                    save_config(latest)
                    return self.send_json({"selected": selected})
                if body.get("clear") is True:
                    cfg = load_config()
                    cfg.pop("prowlarr_url", None)
                    cfg.pop("prowlarr_api_key", None)
                    cfg.pop("prowlarr_indexer_ids", None)
                    save_config(cfg)
                    return self.send_json({"url": "", "configured": False})
                try:
                    base, key = prowlarr.connection(body, load_config())
                except prowlarr.ProwlarrError as e:
                    return self.send_error_json(502, str(e))
                cfg = load_config()
                if cfg.get("prowlarr_url") != base:
                    cfg.pop("prowlarr_indexer_ids", None)
                cfg.update(prowlarr_url=base, prowlarr_api_key=key)
                save_config(cfg)
                return self.send_json({"url": base, "configured": True})
            if path == "/api/bars/playing":   # native player heartbeat: background bar scans wait while a video plays
                if n:
                    self.rfile.read(min(n, 4096))
                sc = bars_scanner()
                if sc:
                    sc.playing()
                return self.send_json({"ok": True})
            if path == "/api/backup/import":   # restore a backup zip (raw zip body or a multipart upload)
                if not self.can_admin():
                    self.close_connection = True
                    return self.send_error_json(403, "Only the host can import a backup")
                if n <= 0 or n > nimbus_backup.MAX_ZIP:
                    self.rfile.read(min(max(n, 0), 1024 * 1024))
                    return self.send_error_json(400, "That backup is empty or too big")
                body = self.rfile.read(n)
                ctype = self.headers.get("Content-Type", "")
                if ctype.startswith("multipart/form-data"):
                    body = _multipart_file(body, ctype)
                try:
                    return self.send_json(backup_import(body, owner=self.is_owner()))
                except nimbus_backup.BackupError as e:
                    return self.send_error_json(400, str(e))
            if path in ("/api/recs/rate", "/api/recs/settings", "/api/recs/feedback"):
                if n > 100_000:
                    raise ValueError("Too big")
                body = self.read_body_json()
                try:
                    pid = _recs_pid(url)
                    if path == "/api/recs/rate":
                        return self.send_json(nimbus_recs.rate(pid, body))
                    if path == "/api/recs/settings":
                        return self.send_json({"ok": True, "settings": nimbus_recs.set_settings(pid, body)})
                    return self.send_json(nimbus_recs.feedback(pid, body))
                except ValueError as e:
                    return self.send_error_json(400, str(e))
            if path.startswith("/api/encode/"):   # shrink-files queue ("convert"); its defaults are a server setting
                if not (self.can_admin() if path == "/api/encode/defaults" else accounts.can(self, "convert", self.can_admin())):
                    if n > 0:
                        self.rfile.read(min(n, 1024 * 1024))
                    return self.send_error_json(403, "Only the host can manage encoding")
                body = self.read_body_json()
                if path == "/api/encode/estimate":
                    return self.send_json(nimbus_encode.start_estimate(body.get("id"), body.get("preset"), body.get("settings")))
                if path == "/api/encode/queue":
                    ids = body.get("ids") or ([body.get("id")] if body.get("id") else [])
                    if not ids:
                        return self.send_error_json(400, "Nothing to add")
                    r = nimbus_encode.add_jobs_ex(ids, body.get("preset"), body.get("settings"), body.get("mode"))
                    return self.send_json({"ok": True, "jobs": r["jobs"], "skipped": r["skipped"]})
                if path == "/api/encode/tracks":
                    return self.send_json(nimbus_encode.tracks_for(body.get("id"), body.get("preset"), body.get("settings")))
                if path == "/api/encode/defaults":
                    return self.send_json(nimbus_encode.set_track_defaults(body))
                if path == "/api/encode/control":
                    return self.send_json(nimbus_encode.control(body.get("action"), body.get("jobId"), body.get("to"), body.get("mode")))
                return self.send_error_json(404, "Unknown encode endpoint")
            if path == "/api/art/pin":   # host picks the picture a title's cards use
                if not self.can_manage():
                    return self.send_error_json(403, "Only the host can change artwork")
                return self.send_json(pin_card_art(self.read_body_json()))
            if path == "/api/markers":   # host corrects skip-intro / credits times
                if not self.can_manage():
                    return self.send_error_json(403, "Only the host can change intro and credits times")
                return self.send_json(set_markers(self.read_body_json()))
            if path == "/api/subs/autosync":  # line a subtitle up with the speech (saved like a manual timing fix)
                if not self.can_manage() and not guard.take_job(self, "autosync", 6):
                    return self.send_error_json(429, "Too many subtitle fixes at once. Try again in a minute.")
                return self.send_json(subs_autosync(self.read_body_json()))
            if path == "/api/subs/offset":  # timing fix for a subtitle file (shared by everyone)
                body = self.read_body_json()
                sp = str(body.get("path", ""))
                if sp.startswith("embedded/"):
                    vf = lib_path(sp[len("embedded/"):].rsplit("#", 1)[0])
                    if not inside_lib(vf) or not is_video(vf):
                        raise ValueError("Unknown subtitle track")
                else:
                    f = lib_path(sp)
                    if not inside_lib(f) or f.suffix.lower() not in SUB_EXT or not f.is_file():
                        raise ValueError("Unknown subtitle file")
                off = float(body.get("offset", 0))
                if not math.isfinite(off):
                    raise ValueError("Bad offset")
                off = max(-600.0, min(600.0, round(off, 2)))
                if not self.can_manage():   # the saved timing is shared by everyone: a guest's nudge stays on their player
                    return self.send_json({"ok": True, "offset": off, "saved": False})
                with STATE_LOCK:
                    offs = sub_offsets()
                    if off:
                        offs[sp] = off
                    else:
                        offs.pop(sp, None)
                    DATA.mkdir(exist_ok=True)
                    write_json(SUB_OFFSETS_FILE, offs)
                return self.send_json({"ok": True, "offset": off})
            m_av = re.fullmatch(r"/api/profiles/(p\d{1,12})/avatar", path)
            if m_av:                         # upload (or {"remove": true}) a profile picture
                if n > 3_000_000:
                    if n <= 16_000_000:          # swallow a moderately oversized body so the browser gets a clean answer
                        left = n
                        while left > 0:
                            chunk = self.rfile.read(min(left, 65536))
                            if not chunk:
                                break
                            left -= len(chunk)
                    else:
                        self.close_connection = True
                    return self.send_error_json(413, "That picture is too big (2 MB at most)")
                body = self.read_body_json()
                data = None if body.get("remove") else nimbus_avatars.decode_body(body)
                return self.send_json(profile_avatar(m_av.group(1), accounts.profile_owner(self), data))
            if path == "/api/profiles":
                if n > 10000:
                    raise ValueError("Too big")
                body = self.read_body_json()
                owner = accounts.profile_owner(self)
                if body.get("action") == "delete" and not owner and not self.can_manage():
                    # public visitors (Tailscale Funnel) can make and use profiles, but never wipe someone's progress
                    return self.send_error_json(403, "Profiles can only be deleted on the computer running " + BRAND)
                if body.get("action") == "delete" and nimbus_parental.profile_has_pin(body.get("id")) \
                        and not accounts.can(self, "users", self.can_admin()) \
                        and not nimbus_parental.verify_profile_pin(body.get("id"), str(body.get("pin") or "")):
                    # a profile locked with a PIN keeps its controls and history until someone who knows the PIN removes it
                    return self.send_json({"error": "Enter this profile's PIN to remove it.", "pin": "required"}, 403)
                try:
                    nimbus_handoff.check_profile_action(self, body)   # a device limited to chosen profiles (handoff.py)
                except PermissionError as e_:
                    return self.send_error_json(403, str(e_))
                had_ = {p_["id"] for p_ in load_profiles()}
                res_ = profile_action(body, owner)
                if body.get("action") == "delete":
                    nimbus_parental.forget_profile(body.get("id"))
                    nimbus_limits.forget_profile(body.get("id"))
                return self.send_json(nimbus_handoff.after_profile_action(self, body, res_, had_))
            if path == "/api/state":
                if n > 2_000_000:
                    raise ValueError("Too big")
                return self.send_json(patch_state(qs.get("p"), self.read_body_json()))
            if path == "/api/lists":
                if n > 100_000:
                    raise ValueError("Too big")
                return self.send_json(list_action(qs.get("p"), self.read_body_json()))
            if path == "/api/sync":                          # other devices: here is what I changed (maybe offline)
                if n > 4_000_000:
                    raise ValueError("Too big")
                return self.send_json(sync_push(qs.get("p"), self.read_body_json()))
            if path.startswith("/api/stream/") and stream_post(self, path):   # on-the-fly conversion (transcode.py): any viewer
                return
            if not self.can_manage():
                self.close_connection = True
                return self.send_error_json(403, "Adding and editing titles only works on the computer running " + BRAND)
            if path in ADMIN_POSTS and not self.can_admin():   # server settings: owner / co-owner once accounts exist
                self.close_connection = True
                return self.send_error_json(403, "Only the server's owner can change that setting.")
            if path == "/api/reveal" and not self.is_this_computer():   # opens Finder on the server: pointless from elsewhere
                self.close_connection = True
                return self.send_error_json(403, "That only works on the computer running " + BRAND)
            invalidate_scan()                       # anything below may change files
            if path == "/api/folders":
                return self.send_json(folder_action(self.read_body_json()))
            if path == "/api/library/delete":       # bulk delete: dry-run plan first, then type-to-confirm (libdelete.py)
                if n > 2_000_000:
                    raise ValueError("Too big")
                body = self.read_body_json()
                if not isinstance(body, dict):
                    raise ValueError("Expected a JSON object.")
                if not self.can_delete():
                    return self.send_error_json(403, "Your account isn't allowed to delete from the server.")
                me = sys.modules[__name__]
                scope = body.get("scope") or "server"
                if body.get("dryRun", True) is not False:
                    return self.send_json(libdelete.public(libdelete.build_plan(me, body.get("items"), scope)))
                out = libdelete.execute(me, body.get("items"), body.get("confirm"), body.get("token"), scope)
                libdelete.invalidate()
                return self.send_json(out, 409 if out.get("changed") else 200)
            if path == "/api/tidy":
                body = self.read_body_json()
                vids = body.get("videos") or (untidy_videos() if body.get("all") else [])
                vids = [v for v in vids if is_video(lib_path(v))]
                if not vids:
                    return self.send_json({"ok": True, "job": None, "message": "Everything already looks tidy"})
                return self.send_json({"ok": True, "job": start_tidy(vids, "preview" if body.get("preview") else "auto"), "count": len(vids)})
            if path == "/api/tidy/apply":
                return self.send_json(apply_choices(self.read_body_json().get("items", [])))
            if path == "/api/tidy/undo":
                return self.send_json(undo_last())
            if path == "/api/tidy/config":
                body = self.read_body_json()
                cfg = load_config()
                if "auto_rename" in body:
                    cfg["auto_rename"] = bool(body["auto_rename"])
                if body.get("match_threshold") in ("high", "medium", "low"):
                    cfg["match_threshold"] = body["match_threshold"]
                save_config(cfg)
                return self.send_json({"ok": True, "settings": tidy_settings()})
            if path == "/api/titles":          # create a movie/show entry
                body = self.read_body_json()
                if body.get("tmdb_id"):
                    return self.send_json({"ok": True, "id": create_from_tmdb(body.get("type", "movie"), body["tmdb_id"])})
                return self.send_json(self.create_title(body))
            if path == "/api/reveal":          # "Show in Finder" (host computer only)
                body = self.read_body_json()
                return self.send_json(reveal_path(str(body.get("path") or body.get("id") or body.get("videoPath") or "")))
            if path == "/api/episodes":        # episode editor
                return self.send_json(edit_episodes(self.read_body_json()))
            if path == "/api/episodes/tmdb":
                return self.send_json(episodes_from_tmdb(self.read_body_json()["id"]))
            if path == "/api/titles/update":   # edit metadata
                return self.send_json(self.update_title(self.read_body_json()))
            if path == "/api/upload":          # stream a file into the library
                return self.send_json(self.upload(qs))
            if path == "/api/autothumb":       # save a frame grabbed by the browser
                return self.send_json(self.autothumb(qs))
            if path == "/api/tmdb":
                body = self.read_body_json()
                r = tmdb_fetch(body["id"], body.get("tmdb_id"))
                return self.send_json({"ok": True, "info": r["info"], "id": r["id"]})
            if path == "/api/subs/config":
                return self.send_json(save_subs_config(self.read_body_json()))
            if path == "/api/fanart/config":   # host only (after the can_manage guard)
                return self.send_json(save_fanart_config(self.read_body_json()))
            if path == "/api/subs/delete":
                body = self.read_body_json()
                delete_subtitle(str(body.get("path", "")))
                vf = lib_path(str(body.get("video", "")))
                return self.send_json({"ok": True, "subtitles": subtitles_for(vf) if inside_lib(vf) and is_video(vf) else []})
            if path == "/api/subs/download":
                body = self.read_body_json()
                return self.send_json(subs_download(body["video"], body["id"], body.get("lang"), hash_match=bool(body.get("hashMatch"))))
            if path == "/api/subs/auto":
                body = self.read_body_json()
                return self.send_json(subs_auto(body["video"]))
            if path == "/api/config":
                body = self.read_body_json()
                if not isinstance(body, dict) or "tmdb_api_key" not in body:   # a body without the key must not wipe it
                    raise ValueError("Nothing to save")
                cfg = load_config()
                old = cfg.get("tmdb_api_key", "")
                key = clean_key(body.get("tmdb_api_key") or "")
                cfg["tmdb_api_key"] = key
                write_json(CONFIG_FILE, cfg)
                _genres.clear()
                if key:  # check it straight away so mistakes show up here, not as empty rows
                    try:
                        tmdb_get("/configuration")
                    except ValueError as e:
                        if "isn't valid" in str(e):
                            cfg["tmdb_api_key"] = old
                            write_json(CONFIG_FILE, cfg)
                        raise
                    except urllib.error.HTTPError:
                        pass
                return self.send_json({"ok": True})
            self.close_connection = True   # the body was never read: on a kept-alive connection it would be taken for the next request (a 501)
            self.send_error_json(404, "Unknown endpoint")
        except Exception as e:
            if not isinstance(e, (ValueError, KeyError, PermissionError, FileNotFoundError, BrokenPipeError, ConnectionResetError,
                                  urllib.error.URLError, AuthError if "AuthError" in globals() else ValueError)):
                nimbus_diag.log_exception("%s %s" % (self.command, self.path), e)   # a likely bug: keep the traceback
            self.send_error_json(400, str(e))

    # ---- actions
    def create_title(self, body):
        kind = body.get("type", "movie")
        title = safe_name(body.get("title", "Untitled"))
        year = str(body.get("year") or "").strip()
        root = root_by_id(body.get("root") or "main") or root_by_id("main")
        if not root["path"].is_dir():
            raise ValueError(f"“{root['name']}” isn't connected right now")
        mdir, sdir = root_dirs(root)
        base = sdir if kind == "show" else mdir
        name = f"{title} ({year})" if (year.isdigit() and kind == "movie") else title
        folder = base / name
        folder.mkdir(parents=True, exist_ok=True)
        info = read_json(folder / "info.json")
        for k in ("title", "description", "maturity", "genres", "cast", "runtime", "featured"):
            if body.get(k) not in (None, "", []):
                info[k] = body[k]
        if year.isdigit():
            info["year"] = int(year)
        info.setdefault("added", time.time())
        write_json(folder / "info.json", info)
        return {"ok": True, "id": rel(folder)}

    def update_title(self, body):
        tid = live_title_id(body["id"])
        node = lib_path(tid.split("/~show/")[0]) if is_virtual(tid) else lib_path(tid)
        if not inside_lib(node) or not node.exists():
            raise ValueError("Unknown title")
        ipath = info_path_for(node, tid)
        info = read_json(ipath) if ipath.exists() else title_info(node, tid)
        for k, v in body.get("fields", {}).items():
            if k in ("title", "year", "description", "genres", "maturity", "runtime",
                     "cast", "featured", "skipIntro", "episodes"):
                if v in (None, "", []):
                    info.pop(k, None)
                else:
                    info[k] = v
        ipath.parent.mkdir(parents=True, exist_ok=True)
        write_json(ipath, info)
        return {"ok": True}

    def upload(self, qs):
        role = qs.get("role", "video")
        if role == "epthumb":
            ext = Path(safe_name(qs.get("name", "x.jpg"))).suffix.lower()
            if ext not in IMAGE_EXT:
                raise ValueError("Images must be jpg, png or webp")
            n = int(self.headers.get("Content-Length") or 0)
            if n > 15 * 1024 * 1024:
                raise ValueError("That picture is too big")
            return save_episode_thumb(qs.get("id", ""), qs.get("video", ""), self.rfile.read(n), ext)
        if is_virtual(qs.get("id", "")):
            raise ValueError("Turn on “Tidy & rename files here” for that folder to add files to this show")
        node = lib_path(qs.get("id", ""))
        if not qs.get("id") or not inside_lib(node) or not node.exists():
            raise ValueError("Unknown title")
        orig = safe_name(qs.get("name", "file"))
        ext = Path(orig).suffix.lower()
        if role in ("poster", "backdrop", "logo"):
            if ext not in IMAGE_EXT:
                raise ValueError("Images must be jpg, png or webp")
            if node.is_file():
                node = ensure_folder(node)
            for e in IMAGE_EXT:
                old = node / (role + e)
                if old.exists():
                    old.unlink()
            dest = node / (role + ext)
        elif role == "video":
            if ext not in VIDEO_EXT:
                raise ValueError("Unsupported video type " + ext)
            dest = node / orig
        elif role == "episode":
            if ext not in VIDEO_EXT:
                raise ValueError("Unsupported video type " + ext)
            s, e = int(qs.get("season", 1)), int(qs.get("episode", 1))
            t = safe_name(qs.get("title", "")) if qs.get("title") else ""
            season_dir = node / f"Season {s}"
            season_dir.mkdir(exist_ok=True)
            dest = season_dir / (f"S{s:02d}E{e:02d}" + (f" - {t}" if t else "") + ext)
        elif role == "subtitle":
            if ext not in SUB_EXT:
                raise ValueError("Subtitles must be .srt or .vtt")
            video = lib_path(qs.get("video", ""))
            if not inside_lib(video) or not video.is_file():
                raise ValueError("Unknown video")
            lang = safe_name(qs.get("lang", "en"))
            dest = video.with_name(f"{video.stem}.{lang}{ext}")
        else:
            raise ValueError("Unknown role")

        remaining = int(self.headers.get("Content-Length") or 0)
        tmp = dest.with_name(dest.name + ".part")
        with open(tmp, "wb") as f:
            while remaining > 0:
                chunk = self.rfile.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                f.write(chunk)
                remaining -= len(chunk)
        if remaining > 0:
            tmp.unlink(missing_ok=True)
            raise ValueError("Upload was interrupted")
        tmp.replace(dest)
        return {"ok": True, "path": rel(dest)}

    def autothumb(self, qs):
        video = lib_path(qs.get("video", ""))
        if not inside_lib(video) or not is_video(video):
            raise ValueError("Unknown video")
        dest = video.with_name(video.stem + ".thumb.jpg")
        n = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(n)
        if not dest.exists() and data[:2] == b"\xff\xd8":
            dest.write_bytes(data)
        return {"ok": True, "url": media_url(dest)}


def accepts_gzip(header):
    """True if an Accept-Encoding header allows gzip (honours q=0, e.g. "gzip;q=0, identity"; explicit gzip beats *)."""
    found = {}
    for part in str(header or "").lower().split(","):
        name, _, params = part.strip().partition(";")
        name = name.strip()
        if name in ("gzip", "x-gzip", "*"):
            m = re.search(r"q\s*=\s*([0-9.]+)", params)
            try:
                q = float(m.group(1)) if m else 1.0
            except ValueError:
                q = 0.0
            found["*" if name == "*" else "gzip"] = q
    q = found.get("gzip", found.get("*", 0.0))
    return q > 0


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128   # the default (5) drops/resets connections when a page fires dozens of requests at once

    def handle_error(self, request, client_address):
        """A player that drops a connection (seeking, changing quality, leaving the app) is normal: no traceback for it."""
        e = sys.exc_info()[1]
        if isinstance(e, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, TimeoutError, socket.timeout)):
            return
        super().handle_error(request, client_address)

    def shutdown_request(self, request):
        """Lingering close. An early refusal (403, 413, 429) can leave part of the request body unread; closing a
        socket with unread input makes the kernel send a reset, and on macOS that reset can arrive before the
        client has read the answer, so it sees "connection reset" instead of the refusal. Stop writing first,
        then discard what is still coming for a moment (bounded: 0.5 s, 1 MB) before closing."""
        try:
            request.shutdown(socket.SHUT_WR)
            request.settimeout(0.05)
            deadline, left = time.time() + 0.5, 1 << 20
            while left > 0 and time.time() < deadline:
                chunk = request.recv(min(65536, left))
                if not chunk:
                    break
                left -= len(chunk)
        except OSError:
            pass
        self.close_request(request)


# Exit codes the launch scripts understand (no traceback, never an error dialog):
EXIT_HANDED_OFF, EXIT_OLDER, EXIT_NO_PORT = 10, 11, 12


def running_nimbus(port):
    """/api/status of whatever answers on 127.0.0.1:port, or None if it isn't Nimbus (or nothing answers)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=2) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        return d if isinstance(d, dict) and "version" in d and "ffmpeg" in d else None
    except Exception:
        return None


def bind_or_hand_off(host):
    """Start listening on PORT. If that port is taken by a running Nimbus, hand over to it (register the Drive
    folder there, open the browser) and return (None, exit code); if it's taken by something else, try 8081-8090."""
    import errno
    st = running_nimbus(PORT)   # ask first: with SO_REUSEADDR a 2nd server could otherwise share the port
    if st is None:
        try:
            return Server((host, PORT), Handler), PORT
        except OSError as e:
            if e.errno not in (errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", -1), 48, 98, 10048):
                raise
        st = running_nimbus(PORT)
    url = f"http://localhost:{PORT}"
    if st is not None:
        if int(st.get("version") or 0) < APP_VERSION:
            print(f"\n  An older {BRAND} is still running — close its Terminal window (or press Ctrl+C there) and run this again.\n")
            return None, EXIT_OLDER
        drive = os.environ.get("NIMBUS_DRIVE_PATH")
        if drive:
            try:
                req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/folders", method="POST",
                                             data=json.dumps({"action": "drive", "path": drive}).encode(),
                                             headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=5).read()
            except Exception:
                register_drive(drive)   # same install: the running server re-reads config.json within a few seconds
            print(f"\n  {BRAND} is already running — Google Drive is connected and shows up as its own library folder.")
        else:
            print(f"\n  {BRAND} is already running.")
        print(f"  Opening {url} …  (this window can be closed)\n")
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        return None, EXIT_HANDED_OFF
    for port in range(8081, 8091):
        try:
            srv = Server((host, port), Handler)
            print(f"\n  Port {PORT} is being used by another app, so {BRAND} is using port {port} instead.")
            return srv, port
        except OSError:
            continue
    print(f"\n  Ports {PORT}-8090 are all in use. Close some apps (or restart your Mac) and try again.\n")
    return None, EXIT_NO_PORT


class _QuietStream:
    """stdout/stderr that never raise: a log file on a full disk (ENOSPC) or a closed pipe must not stop the server."""
    def __init__(self, f): self._f = f
    def write(self, s):
        try: return self._f.write(s)
        except (OSError, ValueError): return len(s)
    def flush(self):
        try: self._f.flush()
        except (OSError, ValueError): pass
    def __getattr__(self, k): return getattr(self._f, k)


def main():
    for _n in ("stdout", "stderr"):
        _f = getattr(sys, _n, None)
        if _f is not None and not isinstance(_f, _QuietStream):
            setattr(sys, _n, _QuietStream(_f))
    start_net_monitor()
    start_backup_scheduler()
    detect_encoders()
    start_encoder()
    start_recs()
    threading.Thread(target=_missing_warmer, daemon=True, name="missing-warmer").start()
    if os.environ.get("NIMBUS_NO_WARM") != "1":
        threading.Thread(target=_catalog_warmer, daemon=True, name="catalog-warmer").start()
    MOVIES.mkdir(parents=True, exist_ok=True)
    SHOWS.mkdir(parents=True, exist_ok=True)
    host = "0.0.0.0" if "--lan" in sys.argv else "127.0.0.1"
    httpd, port = bind_or_hand_off(host)
    _SERVING_PORT[0] = port if httpd else None
    if httpd is None:
        sys.exit(port)   # bind_or_hand_off returns an exit code here: 10 handed off, 11 older one running, 12 no port
    url = f"http://localhost:{port}"
    run_file = DATA / "run.json"   # lets nimbus.sh find the port (for Tailscale Funnel) and `nimbus stop` find us
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        write_json(run_file, {"pid": os.getpid(), "port": port, "version": APP_VERSION, "started": int(time.time()),
                              "build": nimbus_diag.build_id()})

        def _clear_run():
            try:
                if (read_json(run_file) or {}).get("pid") == os.getpid():
                    run_file.unlink()
            except Exception:
                pass
        import atexit
        atexit.register(_clear_run)
        import signal
        for sig in (signal.SIGTERM, getattr(signal, "SIGHUP", None)):
            if sig is not None:
                signal.signal(sig, lambda *_: (_clear_run(), os._exit(0)))
        # Started by the Mac app: quit if the app goes away without stopping us (crash / force quit), so an old
        # server is never left running after the app is updated.
        parent = os.environ.get("NIMBUS_PARENT_PID", "")
        if parent.isdigit() and int(parent) > 1:
            nimbus_diag.watch_stale(_clear_run)   # the app was updated underneath us: stop, the app starts the new server
            def _watch_parent(pid=int(parent)):
                while True:
                    time.sleep(2)
                    try:
                        os.kill(pid, 0)          # the app's pid (not getppid: /usr/bin/python3 may be a shim)
                        continue
                    except PermissionError:
                        continue
                    except OSError:
                        pass
                    print(f"  The {BRAND} app quit — stopping.")
                    _clear_run()
                    os._exit(0)
            threading.Thread(target=_watch_parent, daemon=True, name="parent-watch").start()
    except Exception:
        pass
    nimbus_vpn.init({"load_config": load_config, "save_config": lambda c: write_json(CONFIG_FILE, c)})
    try:   # linked servers: keep peers' libraries fresh (linked.py)
        linked.start()
    except Exception as e:
        print("  Linked servers unavailable:", e)
    try:   # remote access: HTTPS / LAN / Tailscale listeners + local-network discovery (remote.py)
        nimbus_remote.init({"data_dir": DATA, "load_config": load_config, "save_config": lambda c: write_json(CONFIG_FILE, c),
                            "handler_cls": Handler, "server_cls": Server, "port": port, "bound_host": host,
                            "brand": BRAND, "version": APP_VERSION,
                            "auth_enforced": accounts.is_setup, "server_info": accounts.server_info})
        nimbus_remote.start()
    except Exception as e:
        print("  Remote access unavailable:", e)
    print(f"\n  {BRAND} is running at {url}")
    if os.environ.get("NIMBUS_DRIVE_PATH"):
        register_drive(os.environ["NIMBUS_DRIVE_PATH"])
    print(f"  Library folder: {LIB}")
    for r in roots():
        if not r["main"]:
            ok = r["path"].is_dir()
            print(f"  + {r['name']}: {r['path']}{'' if ok else '  (not connected)'}")
    if host == "0.0.0.0":
        import socket
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            print(f"  On other devices (same Wi-Fi): http://{s.getsockname()[0]}:{port}")
            s.close()
        except Exception:
            pass
    if FFMPEG:
        print(f"  ffmpeg found - MKV/AVI/HEVC etc. will play ({'hardware encoding: ' + HW_ENCODER if HW_ENCODER else 'software encoding'})")
    else:
        print("  ffmpeg not found - only MP4/WebM files will play. Install it with:  brew install ffmpeg")
    print("  Press Ctrl+C to stop.\n")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  Bye!")


if __name__ == "__main__":
    main()
