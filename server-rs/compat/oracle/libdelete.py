"""Bulk delete of library titles / seasons / episodes, always as "show me the plan, then confirm by typing".

scope "server": removes files from the library for everyone (host / owner only).
scope "device": reserved for client apps - they remove only their own offline copy on the device, with
                the same plan/confirm shape. The server never deletes anything for that scope.

Safety: every path is checked to live strictly inside a library folder (the folder itself and its
movies/ shows/ sub-folders can never be removed), symlinks are never followed (a link is unlinked, its
target is left alone), local disks go to the Trash, remote folders (Google Drive mounts) are deleted for good.
Watch history, ratings and lists are kept.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

JUNK = {".ds_store", "thumbs.db", "desktop.ini", ".localized"}
BIG = 5            # more than this many titles -> the phrase carries the count


def _fmt(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _lsize(p):
    try:
        return os.lstat(str(p)).st_size
    except OSError:
        return 0


def _size(p):
    try:
        return os.stat(str(p)).st_size
    except OSError:
        return _lsize(p)


def _walk(d):
    """Every file under d without following symlinks (a symlink counts as one file)."""
    out = []
    try:
        entries = list(os.scandir(str(d)))
    except OSError:
        return out
    for e in entries:
        p = Path(e.path)
        if e.is_dir(follow_symlinks=False):
            out.extend(_walk(p))
        else:
            out.append(p)
    return out


class Planner:
    def __init__(self, S):
        self.S = S
        self.roots = S.roots()
        self.protected = set()
        for p in S.protected_dirs():
            self.protected.add(self._real_dir(p))

    @staticmethod
    def _real_dir(p):
        try:
            return str(Path(p).resolve())
        except Exception:
            return str(p)

    def anchor(self, p):
        """(root, real path) with the last component NOT followed, or (None, None) when outside every folder."""
        p = Path(p)
        try:
            real = p.parent.resolve() / p.name
        except Exception:
            return None, None
        if p.name in ("", ".", ".."):
            return None, None
        best = None
        for r in self.roots:
            try:
                rest = real.relative_to(r["real"])
            except ValueError:
                continue
            if str(rest) in (".", ""):
                continue
            if best is None or len(str(r["real"])) > len(str(best["real"])):
                best = r
        if best is None or str(real) in self.protected:
            return None, None
        return best, real

    def sidecars(self, video):
        """The video plus what belongs to it next to it: subtitles, File.json, File.poster.jpg, same-named copies."""
        S = self.S
        out = [video]
        stem = video.stem
        try:
            names = sorted(os.listdir(str(video.parent)))
        except OSError:
            return out
        for n in names:
            f = video.parent / n
            if f == video or n.startswith(".") or not n.startswith(stem):
                continue
            tail = n[len(stem):]
            if not tail.startswith("."):
                continue
            if f.is_dir() and not f.is_symlink():
                continue
            ext = os.path.splitext(n)[1].lower()
            if ext in S.VIDEO_EXT and os.path.splitext(n)[0] != stem:
                continue              # "Film.Part2.mkv" next to "Film.mkv" is another video, not a sidecar
            out.append(f)
        return out

    def whole_folder_ok(self, d, ids):
        """A folder may go as one piece only if no video inside belongs to some other title."""
        S = self.S
        if d.is_symlink() or not d.is_dir():
            return False
        for f in _walk(d):
            if f.suffix.lower() in S.VIDEO_EXT and not f.name.startswith("."):
                try:
                    owner = S.VIDEO_INDEX.get(S.rel(f))
                except ValueError:
                    return False
                if owner is not None and owner not in ids:
                    return False
        return True

    def title_units(self, t):
        """Delete units for a whole title: [(path, is_folder)]."""
        S = self.S
        ids = [t["id"]] + list(t.get("copies") or []) + list(t.get("merged") or [])
        idset = set(ids)
        units, seen = [], set()

        def add(p, folder):
            k = str(p)
            if k not in seen:
                seen.add(k)
                units.append((p, folder))
        for tid in ids:
            if S.is_virtual(tid):
                continue
            try:
                node = S.lib_path(tid)
            except ValueError:
                continue
            if node.is_symlink():
                add(node, False)
            elif node.is_dir():
                if self.whole_folder_ok(node, idset) and self.anchor(node)[0] is not None:
                    add(node, True)
            elif node.exists():
                for f in self.sidecars(node):
                    add(f, False)
        covered = [str(p) + os.sep for p, folder in units if folder]
        vids = [e.get("videoPath") for e in (t.get("episodes") or [])] if t.get("type") == "show" else \
               [t.get("videoPath")] + [a for a in (t.get("altVideos") or []) if isinstance(a, str)]
        for vp in vids:
            if not vp:
                continue
            try:
                v = S.lib_path(vp)
            except ValueError:
                continue
            if any(str(v).startswith(c) for c in covered) or not (v.exists() or v.is_symlink()):
                continue
            if self.anchor(v)[0] is None:
                continue              # reached through a linked folder: only the link goes, never its target
            for f in self.sidecars(v):
                add(f, False)
        return units

    def episode_units(self, t, eps):
        S = self.S
        units = []
        for e in eps:
            try:
                v = S.lib_path(e["videoPath"])
            except (ValueError, KeyError):
                continue
            if v.exists() or v.is_symlink():
                units.extend((f, False) for f in self.sidecars(v))
        return units


def _norm_items(items):
    """Collapse the request into {title id: None (whole) | set(videoPath)} keeping order."""
    out, order = {}, []
    for it in items or []:
        if not isinstance(it, dict) or not isinstance(it.get("id"), str) or not it["id"]:
            raise ValueError("Each item needs a title id.")
        tid = it["id"]
        if tid not in out:
            out[tid] = set()
            order.append(tid)
        if out[tid] is None:
            continue
        if it.get("season") is not None:
            try:
                out[tid].add(("s", int(it["season"])))
            except (TypeError, ValueError):
                raise ValueError("Season must be a number.")
        elif it.get("episode") is not None:
            if not isinstance(it["episode"], str):
                raise ValueError("Episode must be its file id.")
            out[tid].add(("e", it["episode"]))
        elif it.get("episodes") is not None:
            if not isinstance(it["episodes"], list) or not all(isinstance(x, str) for x in it["episodes"]):
                raise ValueError("Episodes must be a list of file ids.")
            out[tid].update(("e", x) for x in it["episodes"])
        else:
            out[tid] = None
    return [(tid, out[tid]) for tid in order]


def build_plan(S, items, scope="server"):
    if scope == "device":
        raise ValueError("Downloads on a device are removed by the app on that device, not by the server.")
    if scope != "server":
        raise ValueError("Unknown scope.")
    wanted = _norm_items(items)
    if not wanted:
        raise ValueError("Nothing selected.")
    if len(wanted) > 5000:
        raise ValueError("Too many items at once.")
    P = Planner(S)
    plan_items, all_paths = [], set()
    n_titles = n_eps = 0
    for tid, sel in wanted:
        t = S.find_title(tid)
        if not t:
            raise ValueError("Unknown title")
        eps = t.get("episodes") or []
        what, label, chosen = "title", "", None
        if sel is not None and t.get("type") == "show":
            seasons = {v for k, v in sel if k == "s"}
            paths = {v for k, v in sel if k == "e"}
            chosen = [e for e in eps if e.get("season") in seasons or e.get("videoPath") in paths or e.get("id") in paths]
            if not chosen:
                raise ValueError("Those episodes aren't in the library any more.")
            if len(chosen) < len(eps):
                full = sorted({e["season"] for e in chosen if all(x in chosen for x in eps if x["season"] == e["season"])})
                loose = [e for e in chosen if e["season"] not in full]
                bits = []
                if full:
                    bits.append("Season " + ", ".join(str(s) for s in full) if len(full) < 4 else _fmt(len(full), "season"))
                if loose:
                    bits.append(", ".join(e.get("key") or "?" for e in loose[:4]) + (" +%d more" % (len(loose) - 4) if len(loose) > 4 else ""))
                what = "season" if full and not loose else "episodes"
                label = " · ".join(bits)
            else:
                chosen = None
        if chosen is None:
            units = P.title_units(t)
            n_titles += 1
            ep_count = len(eps)
        else:
            units = P.episode_units(t, chosen)
            n_eps += len(chosen)
            ep_count = len(chosen)
        locs, files_n, bytes_n = {}, 0, 0
        entries = []
        for p, is_folder in units:
            root, real = P.anchor(p)
            if root is None:
                raise ValueError("Refusing to touch something outside the library folders.")
            key = str(real)
            if key in all_paths:
                continue
            all_paths.add(key)
            flist = _walk(real) if is_folder else [real]
            size = sum(_lsize(f) for f in flist)
            nfiles = len([f for f in flist if f.name.lower() not in JUNK])
            mode = "delete" if root.get("remote") else "trash"
            entries.append({"path": key, "folder": is_folder, "root": root["id"], "mode": mode, "files": nfiles, "bytes": size})
            loc = locs.setdefault(root["id"], {"root": root["id"], "name": "Library" if root.get("main") else root.get("name") or root["id"],
                                               "remote": bool(root.get("remote")), "mode": mode, "files": 0, "bytes": 0,
                                               "folder": str(root["path"]), "paths": []})
            loc["files"] += nfiles
            loc["bytes"] += size
            if len(loc["paths"]) < 200:
                loc["paths"].append(key)
            files_n += nfiles
            bytes_n += size
        plan_items.append({"id": t["id"], "title": t.get("title") or t["id"], "year": t.get("year"), "type": t.get("type"),
                           "what": what, "label": label, "episodes": ep_count if t.get("type") == "show" else None,
                           "files": files_n, "bytes": bytes_n, "locations": list(locs.values()), "_entries": entries})
    plan_items = [i for i in plan_items if i["_entries"]] or plan_items
    entries = [e for i in plan_items for e in i["_entries"]]
    totals = {"titles": n_titles, "episodes": n_eps, "files": sum(e["files"] for e in entries), "bytes": sum(e["bytes"] for e in entries),
              "trash": {"files": sum(e["files"] for e in entries if e["mode"] == "trash"), "bytes": sum(e["bytes"] for e in entries if e["mode"] == "trash")},
              "permanent": {"files": sum(e["files"] for e in entries if e["mode"] == "delete"), "bytes": sum(e["bytes"] for e in entries if e["mode"] == "delete")}}
    if not entries:
        raise ValueError("There are no files to delete for that selection.")
    if n_titles > BIG or n_eps > 25 or totals["permanent"]["files"]:
        if n_titles and n_eps:
            phrase = "delete %s and %s" % (_fmt(n_titles, "title"), _fmt(n_eps, "episode"))
        elif n_titles:
            phrase = "delete " + _fmt(n_titles, "title")
        else:
            phrase = "delete " + _fmt(n_eps, "episode")
    else:
        phrase = "I am sure"
    sig = hashlib.sha256("\n".join(sorted("%s|%s|%d" % (e["path"], e["mode"], e["bytes"]) for e in entries)).encode("utf-8", "surrogatepass")).hexdigest()[:32]
    return {"scope": "server", "items": plan_items, "totals": totals, "phrase": phrase, "token": sig,
            "note": "Removes it from the server for everyone. Watch history, ratings and lists are kept."}


def public(plan):
    out = dict(plan)
    out["items"] = [{k: v for k, v in i.items() if k != "_entries"} for i in plan["items"]]
    return out


# ------------------------------------------------------------------ moving to the Trash
def _trash_dir():
    env = os.environ.get("NIMBUS_TRASH_DIR")
    if env:
        return Path(env)
    if sys.platform == "darwin":
        return Path.home() / ".Trash"
    return Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "Trash" / "files"


def _free_name(d, name):
    cand = d / name
    if not (cand.exists() or cand.is_symlink()):
        return cand
    stem, ext = os.path.splitext(name)
    stamp = time.strftime("%H.%M.%S")
    for i in range(1, 1000):
        cand = d / ("%s %s%s%s" % (stem, stamp, "" if i == 1 else " %d" % i, ext))
        if not (cand.exists() or cand.is_symlink()):
            return cand
    raise OSError("Couldn't find a free name in the Trash")


_JXA = ('ObjC.import("Foundation");function run(a){var e=$();var ok=$.NSFileManager.defaultManager'
        '.trashItemAtURLResultingItemURLError($.NSURL.fileURLWithPath(a[0]),null,e);'
        'if(!ok){throw new Error(e.isNil()?"failed":ObjC.unwrap(e.localizedDescription));}return "ok";}')


def to_trash(p):
    """Move one file or folder to the Trash. Raises OSError when it can't (the item is left where it was)."""
    p = Path(p)
    if sys.platform == "darwin" and not os.environ.get("NIMBUS_TRASH_DIR"):
        try:      # the system call Finder uses: works on every volume, gives "Put Back", needs no Finder permission
            r = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", _JXA, str(p)],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
            if r.returncode == 0 and not (p.exists() or p.is_symlink()):
                return
        except (OSError, subprocess.SubprocessError):
            pass
    td = _trash_dir()
    td.mkdir(parents=True, exist_ok=True)
    dest = _free_name(td, p.name)
    try:
        os.rename(str(p), str(dest))
    except OSError:
        if os.environ.get("NIMBUS_TRASH_DIR") or os.stat(str(p.parent)).st_dev == os.stat(str(td)).st_dev:
            raise
        raise OSError("Couldn't move it to the Trash on this drive")


def _remove(p):
    p = Path(p)
    if p.is_symlink() or not p.is_dir():
        os.unlink(str(p))
    else:
        shutil.rmtree(str(p))


def _prune(P, start):
    """Remove now-empty folders upwards (ignoring .DS_Store), never a library folder or its movies/shows folder."""
    d = Path(start)
    for _ in range(6):
        root, real = P.anchor(d)
        if root is None or d.is_symlink() or not d.is_dir():
            return
        try:
            names = os.listdir(str(d))
        except OSError:
            return
        if any(n.lower() not in JUNK for n in names):
            return
        try:
            for n in names:
                os.unlink(str(d / n))
            os.rmdir(str(d))
        except OSError:
            return
        d = d.parent


def execute(S, items, confirm, token, scope="server", permanent=False):
    plan = build_plan(S, items, scope)
    if token != plan["token"]:
        return {"ok": False, "changed": True, "error": "The library changed since you looked. Check the list again.", "plan": public(plan)}
    if " ".join(str(confirm or "").split()).lower() != plan["phrase"].lower():
        raise ValueError('Type "%s" to confirm.' % plan["phrase"])
    P = Planner(S)
    done, failed, freed, trashed, removed = [], [], 0, 0, 0
    for item in plan["items"]:
        okc = 0
        for e in item["_entries"]:
            p = Path(e["path"])
            root, real = P.anchor(p)             # re-check right before touching anything
            if root is None or str(real) != e["path"]:
                failed.append({"title": item["title"], "path": e["path"], "error": "Skipped: not inside a library folder"})
                continue
            if not (p.exists() or p.is_symlink()):
                continue
            try:
                if e["mode"] == "trash" and not permanent and not p.is_symlink():
                    to_trash(p)
                    trashed += e["files"]
                else:
                    _remove(p)
                    removed += e["files"]
                freed += e["bytes"]
                okc += 1
                _prune(P, p.parent)
            except Exception as err:   # report and carry on with the rest
                failed.append({"title": item["title"], "path": e["path"], "error": str(getattr(err, "strerror", None) or err) or "Couldn't delete"})
        if okc:
            done.append({"id": item["id"], "title": item["title"], "what": item["what"], "label": item["label"]})
            if item["what"] == "title":
                try:
                    for tid in [item["id"]]:
                        ov = S.overlay_path(tid)
                        if ov.exists():
                            ov.unlink()
                except Exception:
                    pass
    S.invalidate_scan()
    return {"ok": not failed, "deleted": done, "failed": failed, "freed": freed, "trashed": trashed, "removed": removed}


# ------------------------------------------------------------------ sizes for the "Select" totals
_sizes = {"at": 0.0, "val": None}


def sizes(S):
    now = time.time()
    if _sizes["val"] is not None and now - _sizes["at"] < 20:
        return _sizes["val"]
    out = {}
    for t in S.scan_library()["titles"]:
        if not t.get("available"):
            continue
        per = {}
        if t.get("type") == "show":
            for e in t.get("episodes") or []:
                try:
                    per[e["videoPath"]] = _size(S.lib_path(e["videoPath"]))
                except Exception:
                    pass
        elif t.get("videoPath"):
            try:
                per[t["videoPath"]] = _size(S.lib_path(t["videoPath"]))
            except Exception:
                pass
        root = S.root_of_rel(t["id"].split("/~show/")[0]) if t.get("id") else None
        out[t["id"]] = {"bytes": sum(per.values()), "files": per if t.get("type") == "show" else None,
                        "remote": bool(root and root.get("remote"))}
    _sizes.update(at=now, val={"sizes": out})
    return _sizes["val"]


def invalidate():
    _sizes["at"] = 0.0
