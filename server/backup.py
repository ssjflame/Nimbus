"""Nimbus backups: export / import your settings, profiles and watch history as one small zip.

Only small, irreplaceable state goes in (no caches - those rebuild themselves). API keys are
included only when asked; otherwise they're blanked so a backup is safe to send around.
Stdlib only, Python 3.9+.
"""
import io
import threading
import os
import json
import re
import time
import zipfile
from pathlib import Path

FORMAT = 1
# files / folders (relative to the data folder) that make up "your stuff"
STATE_FILES = ("profiles.json", "artchoice.json", "sub_offsets.json", "sub_scales.json", "rename_log.json",
               "review.json", "tidy_seen.json", "tidy_kept.json", "match_memory.json", "meta.json", "markers/manual.json")
STATE_DIRS = ("state", "overlay")          # *.json inside only
# accounts (password hashes, paired devices) and two-factor secrets: only in a backup that also carries the keys
ACCOUNT_FILES = ("accounts.json", "security.json")
SECRET_RE = re.compile(r"(key|token|secret|password|passwd|jwt)", re.I)
REDACTED = "__redacted__"
MAX_ZIP = 64 * 1024 * 1024                  # imports bigger than this are refused
MAX_MEMBER = 16 * 1024 * 1024
MAX_MEMBERS = 5000
AUTO_KEEP = 3
AUTO_EVERY = 7 * 86400


def _is_secret(name):
    return bool(SECRET_RE.search(name)) and name not in ("rename_log",)


def redact_config(cfg):
    out = {}
    for k, v in (cfg or {}).items():
        if isinstance(v, str) and v and _is_secret(k):
            out[k] = REDACTED
        else:
            out[k] = v
    return out


def _members(data_dir, include_accounts=False):
    """(arcname, path) for everything that belongs in a backup."""
    data_dir = Path(data_dir)
    out = []
    for rel in (ACCOUNT_FILES if include_accounts else ()):
        p = data_dir / rel
        if p.is_file():
            out.append(("data/" + rel, p))
    for rel in STATE_FILES:
        p = data_dir / rel
        if p.is_file():
            out.append(("data/" + rel, p))
    for d in STATE_DIRS:
        base = data_dir / d
        if base.is_dir():
            for p in sorted(base.rglob("*.json")):
                if p.is_file():
                    out.append(("data/" + p.relative_to(data_dir).as_posix(), p))
    return out


def make_backup(data_dir, config_path, include_keys=False, app_version=None):
    """Return the backup zip as bytes."""
    buf = io.BytesIO()
    cfg = {}
    try:
        cfg = json.loads(Path(config_path).read_text("utf-8"))
    except Exception:
        pass
    if not include_keys:
        cfg = redact_config(cfg)
    files = _members(data_dir, include_accounts=include_keys)
    manifest = {"format": FORMAT, "app": "Nimbus", "appVersion": app_version, "created": time.time(),
                "includesKeys": bool(include_keys),
                "includesAccounts": any(a[5:] in ACCOUNT_FILES for a, _ in files), "files": [a for a, _ in files] + ["config.json"]}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("nimbus-backup.json", json.dumps(manifest, indent=1))
        z.writestr("config.json", json.dumps(cfg, indent=2, ensure_ascii=False))
        for arc, p in files:
            try:
                z.write(str(p), arc)
            except OSError:
                pass
    return buf.getvalue()


def backup_filename():
    return "Nimbus-backup-" + time.strftime("%Y-%m-%d") + ".zip"


def _safe_arc(name):
    """Allowed member names only - no absolute paths, no .., only known files/folders, JSON only."""
    if not name or name.startswith("/") or "\\" in name or ".." in name.split("/"):
        return None
    if name in ("nimbus-backup.json", "config.json"):
        return name
    if not name.startswith("data/") or not name.endswith(".json"):
        return None
    rel = name[5:]
    if rel in STATE_FILES or rel in ACCOUNT_FILES:
        return name
    top = rel.split("/", 1)[0]
    if top in STATE_DIRS and re.fullmatch(r"[A-Za-z0-9_\-./]+", rel):
        return name
    return None


class BackupError(ValueError):
    pass


def read_backup(blob):
    """Validate a backup zip; returns (manifest, {arcname: bytes})."""
    if not blob or len(blob) > MAX_ZIP:
        raise BackupError("That backup is empty or too big")
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        raise BackupError("That isn't a Nimbus backup (not a zip file)")
    infos = z.infolist()
    if len(infos) > MAX_MEMBERS:
        raise BackupError("Too many files in that backup")
    if "nimbus-backup.json" not in z.namelist():
        raise BackupError("That isn't a Nimbus backup (no nimbus-backup.json inside)")
    out, skipped = {}, []
    for info in infos:
        if info.is_dir():
            continue
        name = _safe_arc(info.filename)
        if not name:
            skipped.append(info.filename)
            continue
        if info.file_size > MAX_MEMBER:
            raise BackupError("A file in that backup is too big: " + info.filename)
        raw = z.read(info)
        try:
            json.loads(raw.decode("utf-8"))
        except Exception:
            raise BackupError("A file in that backup is damaged: " + info.filename)
        out[name] = raw
    manifest = json.loads(out.get("nimbus-backup.json", b"{}").decode("utf-8"))
    if manifest.get("app") != "Nimbus" or int(manifest.get("format") or 0) > FORMAT:
        raise BackupError("That backup is from a newer or different app")
    return manifest, out, skipped


def _write_bytes(path, raw, private=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".%s.tmp" % "%d-%d" % (os.getpid(), threading.get_ident()))
    if private:   # password hashes / two-factor secrets: readable by this user only, from the first byte
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
    else:
        tmp.write_bytes(raw)
    tmp.replace(path)


OWNER_ONLY_CONFIG = re.compile(r"^(remote|p2p|allow_remote_manage$|library_path$|library_folders$)")   # set on the host, by the owner


def restore_backup(data_dir, config_path, blob, app_version=None, owner=True):
    """Restore a backup over the current data. Makes a safety backup first. Returns a summary dict.
    owner=False (an admin): accounts / two-factor files and the owner-only settings in config.json are left alone,
    so a crafted backup can't make an admin the owner, sign the owner out or open remote access."""
    data_dir, config_path = Path(data_dir), Path(config_path)
    manifest, files, skipped = read_backup(blob)
    safety = save_backup_file(data_dir, config_path, reason="pre-import", include_keys=True, app_version=app_version)
    restored = []
    # config: merge - redacted secrets keep the current values, everything else comes from the backup
    if "config.json" in files:
        new = json.loads(files["config.json"].decode("utf-8")) or {}
        try:
            cur = json.loads(config_path.read_text("utf-8"))
        except Exception:
            cur = {}
        merged = dict(cur)
        for k, v in new.items():
            if v == REDACTED:
                continue
            if not owner and OWNER_ONLY_CONFIG.match(str(k)):
                skipped.append("config.json:" + str(k))
                continue
            merged[k] = v
        _write_bytes(config_path, json.dumps(merged, indent=2, ensure_ascii=False).encode("utf-8"))
        restored.append("config.json")
    for arc, raw in files.items():
        if not arc.startswith("data/"):
            continue
        if arc[5:] in ACCOUNT_FILES and not owner:
            skipped.append(arc)
            continue
        if arc[5:] in ACCOUNT_FILES:
            try:
                d = json.loads(raw.decode("utf-8"))
                if not isinstance(d, dict) or (arc[5:] == "accounts.json" and not isinstance(d.get("users"), list)):
                    raise ValueError
            except Exception:
                skipped.append(arc)
                continue
        _write_bytes(data_dir / arc[5:], raw, private=arc[5:] in ACCOUNT_FILES)
        restored.append(arc[5:])
    profiles = 0
    try:
        profiles = len(json.loads(files.get("data/profiles.json", b"{}").decode("utf-8")).get("profiles", []))
    except Exception:
        pass
    return {"ok": True, "restored": len(restored), "profiles": profiles, "skipped": skipped,
            "includedKeys": bool(manifest.get("includesKeys")),
            "includedAccounts": any(r in ACCOUNT_FILES for r in restored), "safetyBackup": safety.name if safety else None,
            "created": manifest.get("created")}


def backups_dir(data_dir):
    return Path(data_dir) / "backups"


def save_backup_file(data_dir, config_path, reason="auto", include_keys=True, app_version=None):
    """Write a backup into <data>/backups/ (kept on this computer, so keys are fine to include)."""
    d = backups_dir(data_dir)
    try:
        d.mkdir(parents=True, exist_ok=True)
        blob = make_backup(data_dir, config_path, include_keys=include_keys, app_version=app_version)
        p = d / ("%s-%s.zip" % (reason, time.strftime("%Y%m%d-%H%M%S")))
        p.write_bytes(blob)
        try:
            p.chmod(0o600)   # these carry keys and password hashes
        except OSError:
            pass
        _prune(d, reason)
        return p
    except OSError:
        return None


def _prune(d, reason, keep=AUTO_KEEP):
    olds = sorted(d.glob(reason + "-*.zip"), key=lambda p: p.name, reverse=True)
    for p in olds[keep:]:
        try:
            p.unlink()
        except OSError:
            pass


def maybe_auto_backup(data_dir, config_path, app_version=None, now=None):
    """Weekly rolling backup (last 3 kept). Cheap to call often."""
    d = backups_dir(data_dir)
    now = now or time.time()
    latest = max((p.stat().st_mtime for p in d.glob("auto-*.zip")), default=0) if d.is_dir() else 0
    if now - latest < AUTO_EVERY:
        return None
    if not any(p.exists() for p in (Path(data_dir) / "profiles.json", Path(config_path))):
        return None   # nothing worth saving yet
    return save_backup_file(data_dir, config_path, reason="auto", include_keys=True, app_version=app_version)


def list_backups(data_dir):
    d = backups_dir(data_dir)
    if not d.is_dir():
        return []
    return [{"name": p.name, "size": p.stat().st_size, "at": p.stat().st_mtime}
            for p in sorted(d.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)]
