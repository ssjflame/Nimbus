"""A fixed library tree for comparing the Rust scanner with the Python one.

    python3 lib_fixture.py build DIR     create the tree under DIR (library/, extra folders, data/, config.json)
    python3 lib_fixture.py golden        run the PYTHON scanner on it and rewrite lib_manifest.json + lib_golden.json

`cargo test` rebuilds the same tree from lib_manifest.json and checks the Rust scan against lib_golden.json.
lib_diff.py does the same over HTTP against both running servers (CI)."""
import hashlib, json, os, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRT = "1\r\n00:00:01,000 --> 00:00:02,500\r\nHello\r\n"
_size = [1000]


def v(path):
    """a 'video' (only the name and size matter to the scanner); every file gets a different size"""
    _size[0] += 137
    return [path, {"size": _size[0]}]


def j(path, data):
    return [path, {"json": data}]


def t(path, text="x"):
    return [path, {"text": text}]


def overlay(key):
    return "data/overlay/" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:24] + ".json"


FILES = [
    # ---- main library: films
    v("library/movies/The Matrix (1999)/The Matrix (1999).mkv"),
    v("library/movies/The Matrix (1999)/The Matrix (1999).mp4"),
    t("library/movies/The Matrix (1999)/poster.jpg"), t("library/movies/The Matrix (1999)/backdrop.PNG"),
    t("library/movies/The Matrix (1999)/logo.png"),
    t("library/movies/The Matrix (1999)/The Matrix (1999).en.srt", SRT),
    t("library/movies/The Matrix (1999)/The Matrix (1999).en.forced.srt", SRT),
    t("library/movies/The Matrix (1999)/The Matrix (1999).pt-br.hi.vtt", "WEBVTT\n"),
    t("library/movies/The Matrix (1999)/The Matrix (1999).ro.2.srt", SRT),
    t("library/movies/The Matrix (1999)/The Matrix (1999) extra.srt", SRT),
    t("library/movies/The Matrix (1999)/The Matrix (1999)x.srt", SRT),
    j("library/movies/The Matrix (1999)/info.json", {"title": "The Matrix", "year": 1999, "genres": ["Action", "Sci-Fi"], "tmdb_id": 603,
                                                       "rating": 8.2, "runtime": 136, "added": 1700000000, "featured": 1,
                                                       "poster_url": "https://img.example/p.jpg", "cast": ["Keanu Reeves"]}),
    v("library/movies/Split Film (1990)/Split Film (1990) CD1.avi"), v("library/movies/Split Film (1990)/Split Film (1990) CD2.avi"),
    v("library/movies/Long.Heist.2001.Part1.mkv"), v("library/movies/Long.Heist.2001.Part2.mkv"),
    v("library/movies/Loose.Film.2010.mkv"), v("library/movies/Loose.Film.2010.mp4"),
    j("library/movies/Loose.Film.2010.json", {"description": "A loose one", "backdrop_url": "https://img.example/b.jpg"}),
    t("library/movies/Loose.Film.2010.poster.jpg"),
    v("library/movies/Only Mp4 (2012).mp4"), t("library/movies/Only Mp4 (2012).thumb.jpg"),
    v("library/movies/Kill Bill Vol. 1 [2003]/kb.avi"), v("library/movies/Kill Bill Vol. 1 [2003]/sample.mkv"),
    v("library/movies/Kill Bill Vol. 1 [2003]/kb-trailer.mp4"), v("library/movies/Kill Bill Vol. 1 [2003]/extra bit.m4v"),
    t("library/movies/Kill Bill Vol. 1 [2003]/kb.thumb.webp"), t("library/movies/Kill Bill Vol. 1 [2003]/folder.jpeg"),
    t("library/movies/Empty Folder/readme.txt"),
    j("library/movies/Meta Only (2020)/info.json", {"tmdb_id": 999, "title": "Meta Only"}),
    v("library/movies/.hidden/x.mkv"), t("library/movies/notes.txt"), v("library/movies/.dot.mkv"),
    v("library/movies/1917/1917.mkv"),
    v("library/movies/Twin A (2001)/a.mkv"), j("library/movies/Twin A (2001)/info.json", {"tmdb_id": 42, "title": "Twin"}),
    v("library/movies/Twin B/b.mp4"), j("library/movies/Twin B/info.json", {"tmdb_id": "42"}),
    v("library/movies/Same Name (2005)/s.mkv"), v("library/movies/Same.Name.2005.mkv"), v("library/movies/Same Name (2011)/s.mkv"),
    v("library/movies/Blade_Runner.1982.mkv"),
    # ---- main library: shows
    v("library/shows/South Park/Season 10/South Park - S10E01 - The Return of Chef.mkv"),
    t("library/shows/South Park/Season 10/South Park - S10E01 - The Return of Chef.en.srt", SRT),
    v("library/shows/South Park/Season 10/South Park - S10E02 - Smug Alert!.mkv"),
    t("library/shows/South Park/Season 10/South Park - S10E02 - Smug Alert!.jpg"),
    v("library/shows/South Park/Season 10/South Park - S10E03 - Cartoon Wars (1).mkv"),
    v("library/shows/South Park/Season 10/South Park - S10E10 - Miss Teacher.mkv"),
    t("library/shows/South Park/Season 10/South Park - S10E1.srt", SRT),
    v("library/shows/South Park/Specials/The Spirit of Christmas.mkv"),
    v("library/shows/South Park/Season 0/Behind the scenes 2.mkv"),
    v("library/shows/South Park/S11/South Park 11x04 The Snuke.mp4"),
    t("library/shows/South Park/poster.jpg"), t("library/shows/South Park/fanart.jpg"),
    j("library/shows/South Park/info.json", {
        "title": "South Park", "year": 1997, "tmdb_id": 2190, "stills_v": 2, "genres": ["Animation"],
        "episodes": {"S10E01": {"title": "The Return of Chef", "description": "Chef is back.", "runtime": 22, "still": "https://img.example/s1.jpg"},
                     "S10E02": {"title": "", "still": "https://img.example/s2.jpg"}, "S07E07": {"title": "Moved here"}},
        "epfiles": {"shows/South Park/Season 10/South Park - S10E10 - Miss Teacher.mkv": {"hidden": True},
                    "shows/South Park/Season 10/South Park - S10E03 - Cartoon Wars (1).mkv": {"thumb": "https://img.example/custom.jpg", "season": "7", "episode": 7}}}),
    v("library/shows/Fool Night/Fool.Night.S01E01.1080p.WEB.H264.mkv"),
    v("library/shows/Fool Night/Fool.Night.S01E02-E03.Two.Parter.720p.HDTV.mkv"),
    v("library/shows/Fool Night/Fool.Night.S01E04.The.End.mkv"),
    v("library/shows/Anime Show/[Group] Anime Show - 07 (1080p) [ABCD1234].mkv"),
    v("library/shows/Anime Show/[Group] Anime Show - 08v2 [1080p].mkv"),
    v("library/shows/Anime Show/Anime Show - 09 - The Title.mkv"),
    v("library/shows/Mr. Robot (2015)/1x01 pilot.mp4"),
    v("library/shows/Mr. Robot (2015)/s02/Mr Robot 2x03.mkv"),
    v("library/shows/Mr. Robot (2015)/Series 3/ep 4.mkv"),
    v("library/shows/Mr. Robot (2015)/random.mkv"), v("library/shows/Mr. Robot (2015)/another one.mkv"),
    v("library/shows/Show.Name.S02.1080p.WEB/episode 5.mkv"), v("library/shows/Show.Name.S02.1080p.WEB/episode 6.mkv"),
    v("library/shows/Dup Show/Season 1/Dup S01E01.mkv"), v("library/shows/Dup Show/Season 1/Dup S01E01.mp4"),
    v("library/shows/Dup Show/Season 1/Dup S01E02.mp4"), v("library/shows/Dup Show/Season 1/sample/Dup S01E03.mkv"),
    t("library/shows/Empty Show/notes.txt"),
    v("library/shows/loose-in-shows.S01E01.mkv"),
    # ---- extra folder "dl" (auto, tidy off -> metadata lives in data/overlay)
    v("dl/The.Matrix.Reloaded.2003.1080p.BluRay.x264-SPARKS/the.matrix.reloaded.mkv"),
    v("dl/The.Matrix.Reloaded.2003.1080p.BluRay.x264-SPARKS/Sample/sample.mkv"),
    t("dl/The.Matrix.Reloaded.2003.1080p.BluRay.x264-SPARKS/poster.jpg"),
    v("dl/Dune.Part.Two.2024.2160p.WEB-DL.DDP5.1.Atmos.mkv"),
    j(overlay("@dl/Dune.Part.Two.2024.2160p.WEB-DL.DDP5.1.Atmos.mkv"), {"tmdb_id": 693134, "title": "Dune: Part Two", "year": 2024}),
    v("dl/Fool.Night.S01E04.1080p.WEB.mkv"), v("dl/Fool.Night.S01E05.mkv"), v("dl/fool night 1x06.mkv"),
    v("dl/Some.Show.S01.720p/Some.Show.S01E01.mkv"), v("dl/Some.Show.S01.720p/Some.Show.S01E02.mkv"),
    v("dl/Some.Show.S02.720p/Some.Show.S02E01.mkv"), t("dl/Some.Show.S02.720p/poster.jpg"),
    v("dl/Season Pack S03/a 1.mkv"), v("dl/Season Pack S03/b 2.mkv"),
    v("dl/Nested Movie (2011)/disc/inner/movie.mkv"),
    v("dl/Too Deep (2012)/a/b/c/movie.mkv"),
    v("dl/extras/x.mkv"), v("dl/Featurettes/y.mkv"),
    v("dl/movies/Inside Movies (2001)/im.mkv"), v("dl/movies/Loose.Inside.1999.720p.mkv"),
    v("dl/shows/Inside Show/Season 1/Inside Show S01E01.mkv"), v("dl/shows/Loose.Ep.S01E02.mkv"), v("dl/shows/Loose.Ep.S01E03.mkv"),
    j("dl/Info Only/info.json", {"tmdb_id": 5, "title": "Info Only"}),
    t("dl/Nothing Here/readme.txt"),
    v("dl/Has Seasons/Season 1/one.mkv"), v("dl/Has Seasons/Season 2/two.mkv"),
    v("dl/A.Film.2001.720p.BluRay/afilm.mkv"), v("dl/A Film (2001).mkv"), v("dl/A.Film.2019.mkv"),
    v("dl/movie.mkv"), v("dl/[Group] Loose Anime - 03 [720p].mkv"),
    j(overlay("@dl/~show/fool%20night"), {"title": "Fool Night!", "tmdb_id": 77, "stills_v": 2, "episodes": {"S01E05": {"title": "Five"}}}),
    # ---- extra folder "films" (movies only, tidy on)
    v("films/Folder Film (2003)/ff.mkv"), t("films/Folder Film (2003)/cover.jpg"),
    v("films/Loose.Movie.2007.x264.mkv"), j("films/Loose.Movie.2007.x264.json", {"title": "Loose Movie", "genres": ["Drama"]}),
    v("films/Show.Looking.S01E01.mkv"),
    # ---- extra folder "tv" (shows only, remote)
    v("tv/Some Show/Some.Show.S01E03.mkv"), v("tv/Some Show/Season 2/Some.Show.S02E02.mkv"),
    v("tv/loose.thing.S01E01.mkv"), v("tv/loose.thing.S01E02.mkv"),
    t("tv/Empty Dir/nope.txt"),
    j("tv/Linked/info.json", {"tmdb_id": 31, "stills_v": 2}),
    # ---- data
    j("data/sub_offsets.json", {"movies/The Matrix (1999)/The Matrix (1999).en.srt": 1.5}),
    j("data/sub_scales.json", {"movies/The Matrix (1999)/The Matrix (1999).en.srt": 1.0427, "movies/The Matrix (1999)/The Matrix (1999).ro.2.srt": 1.0}),
]
FOLDERS = [
    {"id": "dl", "path": "dl", "kind": "auto"},
    {"id": "films", "path": "films", "kind": "movies", "name": "My Films", "rename": True},
    {"id": "tv", "path": "tv", "kind": "shows", "remote": True},
    {"id": "gone", "path": "not-there", "kind": "auto", "name": "Unplugged"},
]


def manifest():
    return {"files": FILES, "folders": FOLDERS}


def build(dest, man=None):
    man = man or manifest()
    dest = Path(dest)
    for path, spec in man["files"]:
        f = dest / path
        f.parent.mkdir(parents=True, exist_ok=True)
        if "size" in spec:
            with open(f, "wb") as fh:
                fh.truncate(spec["size"])
        elif "json" in spec:
            f.write_text(json.dumps(spec["json"]), "utf-8")
        else:
            f.write_text(spec["text"], "utf-8")
    (dest / "data").mkdir(exist_ok=True)
    cfg = {"library_folders": [dict(f, path=str(dest / f["path"])) for f in man["folders"]]}
    (dest / "config.json").write_text(json.dumps(cfg), "utf-8")
    return dest


def normalise(lib, root):
    """Make a scan comparable between machines: no temp-folder paths, no file times."""
    root = str(root)

    def walk(x, key=None):
        if isinstance(x, dict):
            return {k: walk(val, k) for k, val in x.items()}
        if isinstance(x, list):
            return [walk(i) for i in x]
        if key == "added" and isinstance(x, (int, float)) and x > 1e9 and x != 1700000000:
            return 0
        if isinstance(x, str) and x.startswith(root):
            return "<ROOT>" + x[len(root):]
        return x
    return walk(lib)


def python_scan(dest):
    """The Python scanner's own answer for the tree at dest (no HTTP, no TMDB art)."""
    os.environ.update(NIMBUS_DATA_DIR=str(dest / "data"), NIMBUS_CONFIG=str(dest / "config.json"), NIMBUS_LIBRARY=str(dest / "library"))
    sys.path.insert(0, str(HERE.parent.parent / "server"))
    sys.argv = sys.argv[:1]
    import server
    server.FFMPEG = "ffmpeg"          # thumbnails "available", so /api/thumb urls are part of the comparison
    server.backfill_stills = lambda *a, **k: None
    with server.scan_cache_scope():
        return server._scan_library()


if __name__ == "__main__":
    if sys.argv[1:2] == ["build"]:
        print(build(sys.argv[2]))
    elif sys.argv[1:2] == ["golden"]:
        with tempfile.TemporaryDirectory() as d:
            d = Path(d).resolve() / "fx"
            build(d)
            lib = normalise(python_scan(d), d)
        (HERE / "lib_manifest.json").write_text(json.dumps(manifest(), indent=1), "utf-8")
        (HERE / "lib_golden.json").write_text(json.dumps(lib, indent=1, ensure_ascii=False), "utf-8")
        print(len(lib["titles"]), "titles ->", HERE / "lib_golden.json")
    else:
        print(__doc__)
