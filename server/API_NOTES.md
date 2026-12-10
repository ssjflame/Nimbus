# Nimbus server API notes (server.py, APP_VERSION 10)

All additions are backwards compatible: existing URLs and shapes are unchanged, only fields were added.

## GET /api/status
`{"online": bool, "tmdb": bool, "ffmpeg": bool, "fanart": bool, "version": 10}` (`fanart`: a fanart.tv key is saved)
- `online` comes from a background monitor (2 s TCP probe of the TMDB host, every 60 s; every 15 s while offline). It never blocks a request.
- A TMDB request that fails marks the server offline at once; the monitor flips it back when TMDB answers.
- `version` lets the front end detect an old server.py (old servers have no /api/status → JSON 404 or HTML).
- Testing: `NIMBUS_OFFLINE=1` (always offline) or `NIMBUS_OFFLINE_FLAG=/path/file` (offline while that file exists; picked up at the next probe).

## Offline behaviour
- Every `/api/catalog/*` returns immediately: `{"offline": true, "error": "offline", "rows": [], "results": [], "ids": [], "art": {}}`.
- `/api/subs/search` → `{"error": "You're offline", "offline": true, "results": []}`.
- Library, streaming, thumbnails, editor and folders are unaffected.

## Image kinds (everywhere art is returned)
Every image comes with a kind: `"clean"` = no words in the picture (lay a logo or drawn title over it), `"text"` = the title/words are baked in (draw nothing over it).
TMDB `backdrop` = clean, `backdropText` = text, fanart `thumb` = text, `poster` = text (English) or clean (no-language).
Library-only kinds: `"frame"` = a frame grabbed from the video (`/api/thumb...`, no title in it), `"unknown"` = an image file in the title's folder.

## Recommended card + hero picture (`card fields`)
Added to library titles, `/api/art` entries, catalog details AND every catalogue list item (rows, row paging / View more, filter, franchise, search):
```
"cardImage": url|null,       // card size (TMDB w780; fanart thumbs as-is)
"cardImageHd": url|null,     // hover card / 2x screens (TMDB w1280)
"cardImageKind": "text"|"clean"|"frame"|"unknown"|null,
"cardLogo": url|null,        // draw this logo over cardImage (only when cardImageKind is clean / frame / unknown)
"cardNeedsTitle": bool,      // true ONLY when neither the picture nor a logo shows the title -> draw the white text title
"heroImage": url|null, "heroImageHd": url|null (TMDB "original" size), "heroKind": "clean"|"text"|"frame"|"unknown"|null,
"heroLogo": url|null         // logoHd > logo (local logo first for library titles); null when heroKind is "text"
```
Card order: fanart `thumb` > TMDB **key art** (a backdrop tagged with a language = title designed into the image; English first, then any other language returned; >=1280 px wide first, then vote_average, then vote_count) > clean backdrop + logo > clean backdrop without a logo (`cardNeedsTitle: true`) > local art (folder backdrop / video frame / first episode thumb). Key art / thumbs are kind "text": `cardLogo` is null, draw nothing over them.

**Lists (cache only):** list items carry `artCached` (false = not looked up yet; the card fields are then absent/null) plus `cardImage`/`cardImageHd`/`cardImageKind`/`cardLogo`/`cardNeedsTitle`, `backdropClean` and `logo` when cached. Uncached titles are fetched in the background (6 at a time, ~10/s, skipped offline / no key). rows / row / filter / search responses carry `artPending` (titles still queued) - re-request (or call `/api/art?ids=` for the visible cards, which fetches immediately) while it's > 0. `art` entries are disk-cached 14 days; the new key-art choice applies to cached titles immediately (it's computed from the cached TMDB image list).
Hero: best clean backdrop ranked for the big banner: 16:9 first, then not dark (brightness < 0.12 ranked last, < 0.2 next-to-last), then ≥1280 px, then votes.

## Brightness ranking
TMDB has no brightness data, so the server measures the w300 version of the top 4 clean stills (PIL if installed, else ffmpeg scaled to 8×8 grey) and caches the average in `data/lum.json` (0..1, `-1` = undecodable). Unknown brightness never demotes an image.
- Cards (`backdrop`) also push near-black stills (< 0.12) down.
- `/api/art` and library: measured in the background (3 at a time); the first answer for a new title may still carry a dark still - the next call (or next `/api/library`) has the corrected pick.
- `/api/catalog/details`: measured inline, at most 1.5 s, first time only.
- Neither PIL nor ffmpeg: plain shape/vote ranking.

## GET /api/art?ids=movie:123,show:456,tv:789,lib:<title id>[&lib=<title id>...]
- Up to 40 ids. `lib:<library title id>` resolves the library title to its tmdbId (copies/merged ids work too). Library ids can contain commas, so prefer `&lib=<id>` (URL-encoded, repeatable); the answer key is always `"lib:<id>"`.
- Entry shape:
```
{"logo", "backdrop", "backdropText", "poster",                       // url|null
 "backdropKind": "clean"|null, "backdropTextKind": "text"|null, "posterKind": "clean"|"text"|null,
 "heroImage", "heroImageHd", "heroKind", "backdrops": [up to 5 clean w1280 urls, hero order],
 "thumb", "logoHd", "thumbKind": "text"|null,                          // only when fanart.tv is on
 ...card fields (above)}
```
  `lib:` entries also carry `tmdbId` (null for titles without one: they still get card fields from local art). Unknown `lib:` id → `{"error": "not found"}`.
- `logo`: best English title logo (PNG/SVG preferred, then votes), w500. Untagged logos are used if there's no English one; other languages are not used.
- `backdrop`: card still - text-free only, true 16:9 first (letterboxed/very wide and 4:3 last), not near-black, ≥1280 px wide first, then votes. w1280.
- `poster`: best English poster (else no-language, else any), w500.
- `thumb` (fanart.tv): best English or no-language landscape thumb with the title baked in, most likes first. `logoHd` (fanart.tv): HD clear logo. `backdropText`: best English backdrop with the title baked in, w1280.
- Disk cache 14 days. Uncached ids are fetched 6 at a time; after ~6 s the response returns whatever is ready (missing ids are absent — ask again). Offline / no key: cached art only, instantly.
- `/api/catalog/art` is the same thing under its older name (wrapped as `{"art": {...}}`), and works offline from the cache.

## Age ratings + hover meta (UK-style badges)
The existing `rating` field stays the TMDB vote average (a number, used for scores) so nothing breaks; the certificate is the new **`ageRating`** field.
```
"ageRating": {"cert": "U"|"PG"|"12A"|"12"|"15"|"18", "system": "GB", "source": "GB"|"IE"|"NL"|"DE"|...|"US"|"library", "original": "16"} | null
"descriptors": ["Violence", "Language"],     // may be []
"runtime": 118                               // films, minutes (when known)
"seasonsCount": 3, "episodesCount": 24       // shows (TMDB totals)
"hd": true                                   // catalogue: always true; library: >=720p per ffprobe, false if smaller, null = not probed yet
```
- `cert` is always a UK band - never a raw US/EU label. Order: GB certificate (release_dates for films, content_ratings for TV) → Europe (IE, NL, DE, FR, ES, IT, SE, DK, NO, FI, AT, CH, BE, PT, PL, ...) → US only as a last resort → any other country.
  - Ages map to the nearest UK band: 0-4/AL/T/Btl/A → U, 5-9 → PG, 10-14 → 12 (12A for films), 15-16 → 15, 17+ → 18. IE: G→U, 15A/16→15.
  - US films: G→U, PG→PG, PG-13→12A, R→15, NC-17→18. US TV: TV-Y/TV-G→U, TV-Y7/TV-PG→PG, TV-14→12, TV-MA→18.
  - GB 12A on a show becomes 12. `null` = no usable rating anywhere (hide the badge).
- `descriptors`: GB, then Europe, then US (whichever has some first; `descriptorsSource` on details says which).
- `source: "library"`: a library title whose TMDB data has no rating, falling back to its own `maturity` (info.json).
- **Where:** every catalog item (rows, row paging, filter, search, recommendations), `/api/catalog/details`, `/api/art` entries, `/api/library` titles.
- **Lists:** the fields come from the cache only. An item with no `ageRating` key at all (not even null) hasn't been looked up yet. The server fetches those in the background (one small TMDB call per title, cached 14 days, the results in `data/meta.json`, 6 at a time, ~16/s, skipped offline; library titles first). Responses to rows / row / filter / search / library carry `ratingPending` (titles still queued). For the cards on screen, call:

## GET /api/ratings?ids=movie:1,tv:2,show:3
Up to 60 ids → `{"movie:1": {"ageRating", "descriptors", "runtime"?, "seasonsCount"?, "episodesCount"?}, ...}`. Cached ids come back instantly; uncached ones are fetched 6 at a time for up to 4 s, and any still missing are absent (ask again). Offline: cached only.

## Library extras
Shows also carry `localSeasonsCount` / `localEpisodesCount` (what's in the folder); `seasonsCount` / `episodesCount` are TMDB's totals when known, else the local counts. Films: `runtime` from info.json, else TMDB. `hd` probes local (non-remote) files in the background, 2 at a time; Google Drive / remote files are only known once played.

## GET /api/catalog/details?type=movie|show&id=<tmdb id>
Added fields:
- `trailers`: up to 6 YouTube keys, best first: type Trailer > Teaser > Clip > Featurette > other, official first, then English > original language/untagged > any. If the title has none in en/original it asks TMDB for any language; shows with none fall back to the latest season's videos, then season 1. Try the next key if YouTube refuses to embed one (errors 101/150).
- `trailer`: `trailers[0]` or `null`.
- `logo`, `art` (= an /api/art entry), plus `backdropClean` / `backdropCleanLarge` when a text-free backdrop exists.
- Card fields (above): `heroImage`, `heroImageHd`, `heroKind`, `heroLogo`, `cardImage`, `cardImageKind`, `cardLogo`, `cardNeedsTitle`, and `backdrops` (up to 5 clean w1280 urls, best hero first).
- `ageRating`, `descriptors` (+ `descriptorsSource`), `hd: true`, shows: `seasonsCount`, `episodesCount` - see "Age ratings" above. `maturity` stays the raw regional certification string as before.
- `moods`: up to 3 Netflix-style words, e.g. `["Dark", "Suspenseful", "Exciting"]`: TMDB tone keywords first ("dark", "suspenseful", "whimsical"...), then filled from genres (Horror → Scary, Thriller → Suspenseful, Comedy → Witty, Drama → Emotional...).
- `keywords`: up to 6 raw TMDB keyword names.
- `originalLanguage`: name ("English", "Japanese"), `spokenLanguages`: `["English", ...]`.
- Works offline from the cache (a title never opened before → `{"error": "offline", "offline": true}` instantly).

## GET /api/library
- `artPending`: number of library titles whose TMDB art is being fetched in the background right now (0 = done). After a scan, titles with a `tmdbId` and no cached art are fetched 6 at a time (~10/s), skipped offline or without a TMDB key; a failed title is retried after 10 min. If `artPending > 0`, re-fetch /api/library (or call /api/art with `lib:` ids) a few seconds later.
- Movie titles carry `altVideos`: library ids of same-named lesser copies (e.g. an old `Film.mp4` next to `Film.mkv`). The original - non-MP4 container first, then the larger file - is always `videoPath`; the same rule picks episode files. The old "browser-friendly copy" jobs (`/api/jobs`, `/api/optimise`) were removed: the native app plays originals directly, and browsers still get live remux/transcode via `/api/stream`.
- Every title gets the card fields (above) and `artCached: bool`. Titles with cached TMDB art also get:
  `tmdbLogo`, `art` (an /api/art entry), `backdropClean`, `backdropKind`, `backdropText`, `backdropTextKind`, `backdrops`, `tmdbPoster`,
  `logo` / `poster` when the title has none of its own, and `thumb`, `thumbKind`, `logoHd` when fanart.tv is on.
- Titles without a tmdbId: card fields from local art only (`cardImageKind` "frame" or "unknown", `cardNeedsTitle: true` unless the folder has a logo).

## Catalog row items (rows, row, filter, search, recommendations)
Each item gains `backdropClean` (text-free 16:9 still) when its art is already cached; otherwise `backdrop` stays TMDB's default backdrop - call /api/art for the visible ids and they'll carry it next time.

## Released vs upcoming (every catalogue item)
- Every item (rows, row paging, filter, franchise, search, details, recommendations) has `releaseDate` ("YYYY-MM-DD" or null)
  and `released` (bool). Films use the UK release (earliest GB type 2-6 release_date, cached in data/meta.json as
  `releaseGB` once the title's meta has been fetched), else TMDB's primary release_date; TV uses first_air_date.
  No date = `released: false`.
- ALL rows except Coming Soon contain released titles only (discover queries also send `primary_release_date.lte` /
  `first_air_date.lte` = today so pages stay full). Top 10 rows = trending/week filtered to released, first 10
  (`top10-tv` is now titled "Top 10 TV Shows This Week"). Hero candidates come from the first row, so they're released.
- Search returns everything but each item carries `released` so the UI can label upcoming titles.
- **Coming Soon** row: key `upcoming`, row object has `"comingSoon": true`; items are all `released: false`, soonest first.
  Sources: /movie/upcoming (region GB) + /discover/movie (future UK release) + /discover/tv (future first_air_date).
  Home: mixed films+shows (about 10th row); Movies: films only (6th row); TV Shows: shows only (5th row).
  New & Popular picks it up from the home rows (title matches /coming/). View more: `/api/catalog/row?key=upcoming&page=N`
  (40 per page, also `comingSoon: true`).

## Row line-up & de-duplication (catalog_rows / page_keys)
- "Trending" rows are gone (they just repeated Top 10). Next to the Top 10s there's now **New on Nimbus**: released in the
  last ~60 days (UK release for films), most popular first, films and shows interleaved.
- **A title appears in at most one row per page.** Top 10 rows claim their titles first, then rows in page order; a row that
  drops below 10 items gets TMDB page 2/3 to top up; a non-Top-10 row still under 6 items is dropped.
- Row keys (all work with `/api/catalog/row?key=…&page=N` for View more):
  - Home: `top10-movie`, `top10-tv`, `new-all`, then films/TV alternating: `popular-tv`, `popular-movie`,
    `top-tv`, `top-movie`, `anime`, `upcoming` (Coming Soon), `korean-tv`, `feelgood-films`, `british-crime`, `hidden-gems`,
    `genre-tv-80`, `genre-tv-35`, `genre-movie-28/35/878/53`.
  - Movies: `top10-movie`, `new-movie`, `popular-movie`, `top-movie`, `upcoming`, `award-films`,
    `hidden-gems`, `feelgood-films`, `short-films`, `anime-movie`, `genre-movie-<id>` x10.
  - TV Shows: `top10-tv`, `new-tv`, `popular-tv`, `top-tv`, `upcoming`, `korean-tv`, `british-crime`, `anime`,
    `genre-tv-<id>` x6.
- Themed rows: Hidden Gems (vote ≥7.3, 300–2000 votes), Award-Winning Films (vote ≥7.8, ≥2000 votes), Feel-Good Films
  (comedy|family, no horror/thriller/crime, vote ≥6.8), Korean TV Dramas, British Crime TV, Films Under 90 Minutes.
- **New in Cinemas (`now-playing`) is gone**; New on Nimbus is the only "new" row in normal browsing.
- **Rows are longer and loop (web).** A catalogue row starts with its ~20 titles and fetches more with
  `/api/catalog/row?key=&page=2…` as you scroll (up to ~60, never repeating a title from another row on the page);
  once complete it loops seamlessly (clone-based carousel: drag, trackpad, arrows, hover cards and Tab focus all work).
  Top 10 rows loop too (no paging). Continue Watching doesn't loop.

## "Available" chip (web filter bar) + `GET /api/catalog/available-rows`
- The old All / Downloaded / Not downloaded segment is one chip that cycles **All → Available → Available +
  Recommended**. Stored per profile in `prefs.availMode` (`"all" | "have" | "rec"`); Home/logo clears filters but
  keeps the mode. It isn't a "filter" (no Clear filters button); with real filters on, the grid is library-only.
  - **Available**: Home/Shows/Movies show only your titles — Recently Added + themed rows. Other pages: library only.
  - **Available + Recommended**: themed rows merging films and shows (Popular, Critically Acclaimed, Hidden Gems,
    Comedies, Action & Adventure, Sci-Fi & Fantasy, Thrillers & Mysteries, Dramas, Anime, Feel-Good, Crime,
    Animation, Korean, Horror, Romance, Documentaries, Family). No Top 10 / New / Coming Soon / TV-only rows. Each row
    = your matching titles (all, or `ownTitlesPerRow` from the recs settings), then topped up to ~18 from
    `GET /api/recs?row=<key>` (falls back to the server's own fill if recs is unavailable). Recommended cards carry a
    small "Recommended" corner tag; the hover card shows the reason. A pick shows in at most 2 rows; library and
    list titles are excluded. Rows are cached ~10 min and rebuilt sooner when library/lists/ratings change (or on a
    `nimbus:rated` (recs.js) / `nimbus:recs-changed` event, a Not interested tap or a Recommendations setting change).
- `GET /api/catalog/available-rows?page=home|movies|shows&own=N&recommend=1|0&exclude=<id,...>` →
  `{rows: [{key, title, own: [library ids], fill: [catalog items + {recommended: true, reason}], recs: [recs row keys]}],
  libraryPlaced, libraryTotal}`. `own` caps your titles per row (0 = all). Library titles are placed from cached TMDB
  details (needs a tmdbId). `recs` names the `/api/recs` row keys that feed that theme (films first, then shows).
  `exclude` takes `tmdb:movie:1` / `show:2` / `tv:2` ids. Rows with < 6 titles (recommend=1) or none (recommend=0) are dropped.

## "Downloaded (on this device)" — More filters → Availability (web)
- Library titles whose files are on this computer's own drives, i.e. `available` and not in a remote/cloud library
  folder (`folders[].remote`, e.g. Google Drive). Decided client-side (`filters.onDisk`, not sent to the server);
  the result grid is library-only.
- `data/run.json` = `{pid, port, version, started}` while a server runs (removed on exit) — used by nimbus.sh.

## Starting when Nimbus is already running (server.py main)
- Before binding, the server asks `http://127.0.0.1:PORT/api/status`. If a Nimbus with the same/newer `version` answers,
  it registers `NIMBUS_DRIVE_PATH` (if set) with it via `POST /api/folders {"action":"drive","path":...}`, opens the
  browser and exits with code **10**. An older version → friendly message, exit **11**. Port busy with something else →
  tries 8081-8090 and prints the URL; none free → exit **12**. No traceback in any case.
- `POST /api/folders {"action":"drive","path":"<dir>"}` (host only) adds/updates the "Google Drive" library folder.
- mount-drive.sh / drive.command / drive-host.command / host.command / start.command understand these codes: Drive is
  only unmounted when that window mounted it and no other Nimbus is using it; host.command keeps Funnel up for an
  already-running Nimbus until its window is closed.

## fanart.tv keys: GET / POST /api/fanart/config  (POST host only)
fanart.tv has two key kinds: a **project API key** (sent as `api_key`, required for every request) and a **personal API key** (sent as `client_key`, optional; shows images approved after ~48 h instead of 7 days). fanart.tv refuses `client_key` on its own, so a personal key only works next to a project key. New sign-ups at https://fanart.tv/get-an-api-key/ usually get a personal key.
- `GET` → `{"fanart": bool, "apiKey": bool, "clientKey": bool}` (which keys are saved; never the keys).
- `POST {"apiKey": "...", "clientKey": "..."}` (old `{"key"}` = apiKey). A field left out keeps the saved value; `""` clears it; both empty = fanart.tv off → `{"ok": true, "fanart": false, "test": {"result": "removed"}}`.
  Each key is tested with one request (`/v3/movies/603`). If a key pasted in one box only works in the other role it is moved (`test.swapped: true`). Only working keys are saved.
- Success: `{"ok": true, "fanart": true, "needsProjectKey": false, "test": {"apiKey": "ok"|"invalid"|null, "clientKey": "ok"|"invalid"|null, "swapped": bool, "result": "ok", "worked": ["project", "personal"]}, "warning"?}`
  (`warning`: project key fine but the personal key was refused and not saved).
- Personal key without a working project key: `{"error": "That looks like a personal key - fanart.tv also needs a project API key alongside it.", "needsProjectKey": true, "projectKeyUrl": "https://fanart.tv/get-an-api-key/", "test": {...}, "fanart": bool}` → show "you also need a project key — request one at fanart.tv/get-an-api-key".
- Key refused as a project key (and no personal key given): `{"error": "...", "maybePersonal": true, "needsProjectKey": false, "projectKeyUrl": ..., "test": {"apiKey": "invalid", ...}}` - it's either mistyped or a personal key in the wrong box.
- Network problems: `{"error": "Couldn't reach fanart.tv..." | "fanart.tv answered with an error...", "test": {...}}` (test values `"unreachable"` / `"error:<code>"`); nothing saved.
- Stored as `fanart_api_key` / `fanart_client_key` in config.json. `/api/status` `fanart` is true when either is saved.

fanart.tv details: v3 API `https://webservice.fanart.tv/v3/movies/{tmdb id}` and `/v3/tv/{tvdb id}` (TVDB id from TMDB `/tv/{id}/external_ids`, cached 30 days), keys sent as `?api_key=<project>&client_key=<personal>`. 404 = no art (cached as empty). Responses cached 14 days in data/fanart_cache; 4 s timeout; skipped while offline; errors/429s aren't cached (retried next time). Bare file names in `url` (seen in some late-2025 responses) are expanded to `https://assets.fanart.tv/fanart/<name>`. Env `FANART_BASE` overrides the base URL (mock). Titles whose art isn't cached yet: call /api/art for them.

## POST /api/reveal  (host only)
Body `{"path": "<library video or folder id>"}` (`id` / `videoPath` also accepted; `/~show/` prefixes are stripped).
Must be inside a library root (main or extra). macOS: file → `open -R` (selects it in Finder), folder → `open`. Windows: explorer, Linux: xdg-open.
→ `{"ok": true, "path": "..."}` or `{"error": "..."}`. Remote/funnel visitors get an error.

## GET /api/browse?path=
Never fails: always returns `shortcuts` (Home, Desktop, Movies, Downloads, Documents, "Drives" = /Volumes, each mounted volume, Google Drive if configured).
Shape: `{"path", "parent", "shortcuts", "crumbs", "dirs": [{"name","path","dirs","videos","locked","denied","hint"?}], "videos", "error", "denied", "hint", "more"}`
- `denied: true` + `hint`: macOS privacy blocked the folder (hint says how to grant Full Disk Access / Files and Folders).
- `more`: listing was capped at 300 folders.

## Unknown /api/* paths
Return JSON `404 {"error": "Unknown endpoint - restart Nimbus after updating server.py"}` instead of index.html, so the UI can show a real message.

## Episode editor (unchanged URLs, verified)
- `POST /api/episodes {id, rename, episodes: [{videoPath, season, episode, title, description, hidden}], skipIntro}`
- `POST /api/episodes/tmdb {id}`
- `POST /api/upload?role=epthumb&id=&video=&name=` (raw body)
Work in the main library and in extra folders with renaming on (files moved to `Season N/SxxEyy - Title.ext`) or off (only info.json overrides; files untouched).

## Mock TMDB (../mock/mock.py)
- `/movie|tv/{id}/images`: id%5==0 no logo, id%7==0 Japanese logo only, id%11==0 only text backdrops; logos are transparent PNGs (`l0..l5.png`), text backdrops `t0..t5.jpg` (generated with PIL on start).
- `/movie|tv/{id}/videos` by id%6: 0 none, 1 teasers only, 2 featurette/clip/Japanese trailer, 3 Vimeo only, else clip + official/unofficial trailers.
- `/tv/{id}/season/{n}/videos`: shows with id%6==0 have a trailer on seasons ≥ 2.
- fanart.tv: `FANART_BASE=http://127.0.0.1:9999/fanart/v3`. Key containing "bad" → 401; id%4==0 → 404; id%3==0 → only a German thumb (so no thumb); otherwise English thumbs (one as a bare file name) + an HD logo. `/3/tv/{id}/external_ids` gives tvdb_id = 70000+id (null when id%9==0).
- Images also include a letterboxed (2.4:1) and a 4:3 clean backdrop with higher votes than the 16:9 one, to exercise the ranking; posters have an en and a no-language one.
- Offline: `GET /__offline/on` / `/__offline/off` (or env `MOCK_OFFLINE=1`) makes the mock drop every TMDB request.
- `MOCK_PORT` env changes the port (default 9999).
- Brightness: ids with id%3==1 get a near-black 16:9 still (`bd*.jpg`, highest votes) and a light one (`bl*.jpg`, low votes) on top of the usual set; the hero/card pick should skip the dark one once measured.
- Ratings by id%5: 0 GB 12A / GB TV 12; 1 US PG-13 (+descriptors) / TV-14; 2 DE 16 + US R (DE wins) / FR 10; 3 none; 4 GB 15 + US R descriptors / TV-MA. Shows have number_of_seasons 3, number_of_episodes 24.
- `/movie|tv/{id}/keywords` (and `keywords` in append_to_response): tone/plot keywords, none when id%4==0. Details carry US release descriptors (odd ids: "Fantasy Violence", "Frightening Images"), original/spoken language.
- fanart.tv keys: `api_key` required; keys containing "personal" are refused as `api_key` but accepted as `client_key`; `client_key` alone (no api_key) → 401; a client_key containing "bad" (or not containing "personal") → 401.

## Subtitles: matching + auto-sync (subsync.py)

Timing model everywhere: `video_time = scale * subtitle_time + offset`.

- **offset** stays where it always was: `data/sub_offsets.json` (`{sub path: seconds}`), shown as `offset` on every
  subtitle entry, and applied by the player (`shiftCues`). The manual Timing control keeps working on top of it.
- **scale** (frame-rate fix, e.g. 25/23.976) is new: `data/sub_scales.json` (`{sub path: factor}`). It is applied
  **server-side** when the subtitle is served (`/subs/...` and `/api/subtrack`), so the front end does nothing with it
  except reload the track when the `url` changes. Subtitle entries now carry `scale` (1.0 normally) and the `url`
  gets `?s=<scale>` (embedded: `&s=`) when a scale is set, so a changed scale is a new URL (no stale cache).
- External subtitle entries also carry `sync`: the last auto-sync status for that file (or null).
- Deleting a subtitle clears its offset, scale and sync status.

### POST /api/subs/autosync  (anyone, like /api/subs/offset)
Body: `{"id": <episode id = its videoPath | movie title id | videoPath>, "track"?: <sub path: external rel path or "embedded/<video>#<i>">}`.
No `track` → the first downloaded (external) subtitle of that video.
Runs synchronously (≈1–3 s locally; Drive files decode only the first 12 min + last 4 min) and returns
`{"ok": true, "offset": s, "scale": f, "confidence": 0..1, "method": "audio"|"fps"|"none", "applied": bool,
  "measured": {"offset", "scale"}, "track": <sub path>, "subtitles": [...fresh list for that video...], "seconds": n}`.
Applied (saved) when confidence ≥ 0.15; otherwise `method: "none"`, offset 0, scale 1 and nothing changes
(`measured` still shows what it found). `method` is `"fps"` when a frame-rate factor was needed.
Results are cached per video version + subtitle text (`data/subsync_cache.json`), so pressing it again is instant.

### GET /api/bars?video=<video id>
Burned-in black bars (see bars.py) for the native player's display-only crop of Drive files. Returns
`{"crop": "WxH+X+Y" | null, "known": bool, "status": {"queue", "state", "queued"}}`. When unknown the file is queued
for a background scan, which runs only while nothing plays (no server stream and no `/api/bars/playing` ping for
90 s) and is cached in `<data>/bars.json` per real path + size. 404 for ids outside the library.

### POST /api/bars/playing
Native player heartbeat (every 5 s while a video plays): background bar scans wait. `{"ok": true}`.

### GET /api/subs/list?video=<video id>
`{"subtitles": [...]}` — the subtitle files kept next to that video (same shape as `subtitles` in the library / bridge
play request). The native player calls it on every load so subtitles downloaded since the page loaded show up too.
Unknown or outside-the-library video → `{"subtitles": []}`.

### GET /api/subs/syncstatus?path=<sub path>
`{"state": "idle"|"running"|"done"|"error", "offset", "scale", "confidence"?, "method"?, "error"?, "path"}` —
poll after a download to see when the background sync finished (then reload the track: its `url` may have changed).

### Background auto-sync
After every subtitle download that is **not** an OpenSubtitles moviehash match, the server auto-syncs in the background
and applies the result only if confidence ≥ 0.5. `/api/subs/download` accepts `"hashMatch": true` (pass the search
result's `hashMatch`) to skip it.

### Matching changes
- OpenSubtitles results for a different season/episode (via `feature_details`) are dropped; SubDL results with a
  different season are dropped too (episode was already checked).
- Auto-download tries up to 4 candidates and rejects ones whose last line runs > 90 s past the video's end or stops
  before 60 % of it (different cut / wrong episode), then auto-syncs the one it keeps.

## Skip intro / next episode markers (intros.py)
### GET /api/markers?id=<video id>   (same id as /api/play `v`, e.g. `shows/X/Season 1/X - S01E03.mkv`, `@gdrive/...`)
```json
{"intro": {"start": 30.12, "end": 55.25} | null, "recap": {"start","end"} | null, "credits": {"start": 205.1} | null,
 "source": "manual"|"chapters"|"fingerprint"|"heuristic"|"none", "sources": {"intro": "...", "credits": "..."}, "pending": false,
 "queuePosition": null}
```
- `queuePosition` (only while `pending`): 0 = being worked out right now, 1.. = jobs ahead of it + 1.
- `source` = best source used (manual > chapters > fingerprint > heuristic); `sources` says per marker.
- `pending: true` = still being worked out in the background → poll again every **2 s while playing** (5 s while paused;
  the first call starts the job). The intro is usually published within seconds (a quick pass over the first ~3.5 min of
  the next episodes) while `credits` is still `null` and `pending` stays `true` — keep polling until `pending` is false.
  Starting playback (`/api/play`) also starts it for that episode's season.

### Skip Intro / Next Episode timing (every client: web, Mac, Android, TV — same rule)
- Evaluate on a clock of **≤ 250 ms** (player position callback or a 250 ms timer), never only on 1 s UI ticks.
- **Skip Intro**: show while `position >= intro.start - 2.5` and `position < intro.end - 1`; tap → seek to `intro.end`.
  Same for `recap` ("Skip Recap", takes precedence). The 2.5 s lead is there because on real shows the fingerprint
  only matches once the theme is loud enough, so detected starts land a second or two late.
- **Next Episode card**: show from `credits.start - 4` (if `credits.start` is past 50 % of the runtime). No credits
  marker → `max(duration - 60, duration * 0.92)` for episodes. Never use the old "last 30 s" fallback.
- **Never auto-play the next episode** — no countdown, and not at the end of the file either: the card stays up
  (on the last frame) until Next Episode is pressed. "Watch Credits" only hides the card; seeking back before the
  credits brings it back.
- Fetch markers as soon as the episode id is known (before the first frame), poll as above, refetch once at 80 % if
  `credits` is still null, and call `/api/markers/prefetch` when a show's details page opens.
- Detection error on the synthetic test season (`intros.py` v3): intro start within −1.1…+0.1 s, intro end within
  ±0.1 s, credits within +0.2 s (negative = early, which is fine for a button).
- Order: host corrections → container chapters (Intro/Opening/OP, Recap/Previously, Credits/Ending/ED/Outro) →
  audio fingerprints shared by episodes of the same season (intro 15–150 s near the start, credits = shared audio near the end)
  → a second, looser pass that looks for an intro already found in the season inside the episodes no pair matched
  (quiet mix, long cold open; verified by fingerprint, never guessed) → credits heuristic (last black keyframe 15–240 s
  before the end, else the last silence gap 15–240 s before the end, else runtime − 60 s). Films: no intro unless chapters
  name one; credits via chapters / black frames / ~6% of the runtime (min 150 s, max 10 min) before the end.
- Recap only comes from chapters.
- **Precomputed**: after every library scan (at most every 10 min unless the library changed) every *local* season with
  ≥ 2 episodes and no cached markers is queued in the background — so Skip Intro / Next Episode are there the first
  time you press play. Background jobs pause while a stream is being remuxed/transcoded. Playing an episode queues an
  urgent mini-job (that episode + the next two) first, then the rest of its season (upcoming episodes first).
### GET /api/markers/status
`{"queue": 2, "running": true, "paused": false, "done": 14, "pendingFiles": 9, "ffmpeg": true,
  "current": {"key": "season:...", "episodes": 10, "background": true} | null}` — for a debug HUD.
### GET /api/markers/prefetch?title=<library title id>[&season=N]
The details window opened on a show: queue its season(s) urgently (Drive seasons too, windowed). `{"ok": true}` /
`{"ok": false, "error": "Unknown show"}`. Optional — precompute covers local shows anyway.
- Drive/remote folders: only the played episode and its neighbours are fingerprinted, windows 5 min (start) / 4 min (end);
  local: whole season, 10 min / 6 min. One job at a time, ffmpeg runs under `nice`. Cached in `data/markers/` per file version.
- Unknown / outside-library id → 404 `{"error"}`.
### POST /api/markers  (host only, 403 for visitors)
Body `{"id", "intro": {"start","end"} | null, "credits": {"start"} | null}` (either key optional) or `{"id","reset":true}`.
Saved as `source: "manual"` (wins over everything). Returns the merged markers + `ok: true`. Bad times → 400.

## People: GET /api/catalog/person?id=<tmdb person id>
```json
{"id": 34518, "name": "Trey Parker", "photo": url|null, "photoHd": url|null, "knownFor": "Acting"|"Directing"|...,
 "birthday": "1969-10-19"|null, "deathday": null, "placeOfBirth": "...", "age": 57|null, "bio": "...", "alsoKnownAs": [],
 "links": {"imdb": url, "tmdb": url, "instagram"?, "twitter"?, "wikidata"?},
 "credits": [ <catalog item> + {"role": "Stan Marsh / Writer", "roles": [...], "department": "Acting", "departments": [...],
              "inLibrary": bool, "libraryId"?: "<library title id>", "popularity", "voteCount", "episodeCount"} ],
 "knownForCredits": [ up to 8 of the above, released + with art, ranked by votes × popularity ],
 "artPending": n}
```
- Catalogue item = same shape as rows (`id` tmdb:movie:N / tmdb:show:N, `type`, `title`, `year`, `poster`, `backdrop`,
  `cardImage`, `cardImageKind`, `cardLogo`, `cardNeedsTitle`, `rating`, `ageRating`, `released`, `releaseDate`...).
  Credits with no artwork at all still appear (`poster`/`backdrop`/`cardImage` null) → show a placeholder.
- Cast + crew credits are merged per title (roles joined). One-off "Self/Host" TV appearances (≤ 2 episodes) are dropped.
- `credits` sorted newest first (unreleased first). Card art missing from the cache is warmed → refetch while artPending > 0.
- No photo → `photo: null` (draw the "?" placeholder). Unknown id → `{"error": "We couldn't find that person"}`.
- Offline: served from cache, else `{"offline": true, "error": "offline"}`.
### Person ids in /api/catalog/details  (changed shape!)
- `cast`: `[{"id", "name", "character", "photo"|null}]` (up to 15) — was a list of strings. `castNames`: the old strings.
- `directors`: `[{"id", "name", "job": "Director"|"Creator", "photo"}]` (films: directors, shows: creators) — `directorNames`: strings.
- `creators`: shows' creators (same shape), `crew`: creators + Director/Writer/Screenplay/Novel/Producer/Composer/DoP
  `[{"id","name","job","department","photo"}]` (up to 24).
- Library titles' own `cast` (info.json) is unchanged: still strings.

## GET /api/mediainfo?id=<video id>[&caps=<same JSON as /api/play>]
ffprobe (headers only, so fine on Drive), cached per file version in `data/mediainfo/`. Without `caps` the playback
verdict assumes Safari on a Mac.
```json
{"size": bytes, "duration": s, "container": "Matroska / WebM", "bitrate": bps, "remote": bool,
 "video": {"codec": "hevc", "profile": "Main 10", "width", "height", "label": "4K"|"1080p"|"720p"|"480p"|"SD", "fps",
           "bitDepth": 10, "bitrate": bps|null, "hdr": "HDR10"|"HDR10+"|"Dolby Vision (profile 8.1)"|"HLG"|null,
           "colorPrimaries": "bt2020", "colorTransfer": "smpte2084"},
 "audio": [{"index", "codec": "truehd"|"eac3"|"ac3"|"aac"|"dts"|..., "profile", "label": "Dolby TrueHD 7.1 + Atmos",
            "channels", "layout": "7.1", "atmos": bool, "language", "title", "default", "bitrate": bps|null,
            "estBytes": bytes|null, "estimated": bool}],
 "subtitles": [{"index", "codec", "language", "title", "forced", "default", "text"}],
 "estVideoBytes": bytes|null,
 "playback": {"video": "direct"|"remux"|"transcode", "audio": "direct"|"transcode", "note": "human sentence"}}
```
- Per-stream sizes: MKV statistics tags (NUMBER_OF_BYTES / BPS), else stream bit_rate × duration, else a typical bitrate
  for the codec (`estimated: true`); video = file size − audio (when the video has no figure of its own).
- Labels by width (3840×1600 scope = "4K"). Atmos from the codec profile (TrueHD/E-AC-3 JOC) or an "Atmos" track title.
- HDR: Dolby Vision from the DOVI configuration record, HDR10+ from the first frame's SMPTE 2094-40 side data,
  HDR10 = smpte2084 transfer, HLG = arib-std-b67.

## Stable card art + artwork picker

- Every card-field response (`/api/library` items, `/api/art`, `/api/catalog/details`, list rows) now also carries
  `cardTier` (number) and `cardPinned` (bool). The server persists one card-picture choice per TMDB title in
  `data/artchoice.json` (key `movie:<id>` / `tv:<id>`); a later computation only replaces it with a strictly better tier.
  Tiers: 100 pinned by the host · 50 fanart.tv thumb · 40 sharp English key art (37 small, 34 other language) ·
  30 clean still + logo · 20 clean still alone · 10 local frame (not persisted).
- fanart.tv thumbs already in `data/fanart_cache` keep being used even when no key is set any more or the cache is
  older than 14 days (the image files are public), so removing a key never downgrades cards.
- `GET /api/art/candidates?key=movie:603` → `{key, logo, candidates:[{url, urlHd, kind:"text"|"clean", source:
  "fanart"|"tmdb-keyart"|"tmdb-backdrop", label, width, height, votes, lang}], current, pinned}`.
- `POST /api/art/pin` (host only, 403 for visitors) `{key, url, urlHd?, kind, logo?}` pins a candidate (only TMDB /
  fanart.tv image URLs are accepted, 400 otherwise); `{key, reset:true}` goes back to automatic.
- Front end: `artSet()` never replaces a card picture with a lower `cardTier` (pinned always wins); library items'
  own card fields are merged into the art cache so library, catalogue, hover and modal paint the same picture.

## Data folder, migration and backups

### Where data lives
- `NIMBUS_DATA_DIR` – data folder (profiles, state, caches…). `NIMBUS_CONFIG` – settings file (default `<data dir>/config.json`).
- Neither set: plain folder install keeps `./data` and `./config.json` next to `server.py` (unchanged behaviour).
- Running from inside a macOS `.app` bundle (path contains `.app/Contents/`): default `~/Library/Application Support/Nimbus` (config inside it).
- `nimbus.sh` honours the same variables (run.json / auto_host lookup).

### One-time migration
- `NIMBUS_MIGRATE_FROM=<old Nimbus folder>` copies that folder's `data/` and `config.json` into the new data folder; also done automatically when the new data folder is empty and an old `./data` sits next to `server.py`.
- Copies, never moves; never overwrites a file that is newer in the destination. Small state (profiles, state/, artchoice, subtitle offsets/scales, markers, tidy files, overlay, meta) is copied before the server starts; caches follow in a background thread.
- Writes `<data>/.migrated.json` (`{from, at, log}`); with the marker present it never runs again.

### `/api/status` (host only extras)
`dataDir`, `configPath` are added when the request can manage (never for Funnel visitors).

### `GET /api/backup?keys=0|1` (host only, 403 for visitors)
Streams `Nimbus-backup-YYYY-MM-DD.zip`: `nimbus-backup.json` (manifest `{format:1, app:"Nimbus", appVersion, created, includesKeys, files}`), `config.json` (any string setting whose name contains key/token/secret/password/jwt is replaced by `"__redacted__"` unless `keys=1`), and `data/…`: profiles.json, state/*.json, artchoice.json, sub_offsets.json, sub_scales.json, markers/manual.json, rename_log.json, review.json, tidy_seen.json, tidy_kept.json, meta.json, overlay/*.json. Caches are never included.

### `POST /api/backup/import` (host only)
Body: the zip (`Content-Type: application/zip`) or a `multipart/form-data` upload (first file). Limits: 64 MB zip, 16 MB per file, 5,000 files. Only the known files above are restored, all must be valid JSON; anything else (paths with `..`, absolute paths, non-JSON, unknown files) is skipped and listed. A safety backup with keys is written to `<data>/backups/pre-import-*.zip` first. Config is merged: `"__redacted__"` values keep the current setting. In-memory caches are reset.
Response: `{ok, restored, profiles, skipped:[…], includedKeys, safetyBackup, created}`; 400 `{error}` for a damaged / non-Nimbus / newer-format backup.

### `GET /api/backups` (host only)
`{dir, backups:[{name, size, at}]}` – automatic weekly backups (`auto-*.zip`, last 3 kept, checked every 6 h) and `pre-import-*.zip` safety copies, newest first.

## Filters (filters.py) — `/api/catalog/filter`, `/api/genres`, `/api/library/filter`

`GET /api/genres` → `{genres: [...unified names], subgenres: [{key, name, ids}], certs: ["U","PG","12","15","18"],
runtime: {movie: [{key,name}], tv: [{key,name}]}, decades: ["1950s",...], languages: [{code,name}], countries: [{code,name}], scores: [6,7,8]}`.
Sub-genre keyword `ids` are resolved at runtime via TMDB `/search/keyword` (exact name) and cached 30 days; offline
they may be `[]`.

`GET /api/catalog/filter` — existing params (`type=all|movie|show`, `genres`, `exclude` (unified names, comma),
`sort=popular|rated|new|az`, `page`, `franchise`) plus, all optional and combinable:

| param | example | meaning |
|---|---|---|
| `sub` | `psychological-thriller,heist` | include sub-genres (key or display name). One = its keyword ids OR-ed; several = AND across sub-genres (first id of each, TMDB can't group OR inside AND) |
| `subExclude` | `zombie,slasher` | exclude every keyword id of those sub-genres (`without_keywords`) |
| `cert` | `12,15` | UK age ratings U, PG, 12 (incl. 12A), 15, 18 (incl. R18). Films: TMDB discover `certification_country=GB` (films with no GB certificate are left out by TMDB). Shows: TMDB can't discover by certificate, so the page is filtered on the normalised `ageRating`; shows whose rating isn't cached yet are left out and counted in `certPending` (fetched in the background — ask again) |
| `from`, `to` | `2001`, `2005` | release year range (inclusive). `to` is capped at today (released only) |
| `decade` | `1990s` or `1980s,1990s` | decade(s) → year span; combined with from/to = intersection |
| `runtime` | `lt90`, `90-120`, `120-150`, `gt150` (films); `lt30`, `30-60`, `gt60` (TV episode length) | comma = union. If only film buckets are given, shows are skipped (and vice versa) |
| `lang` | `ja,ko` | original language (ISO 639-1, OR) |
| `country` | `GB,US` | origin country (ISO 3166-1, OR) |
| `score` | `7` | minimum TMDB vote average; adds a vote-count floor (films 200, TV 100) |

Response: `{results, page, total_pages, ratingPending, artPending}` + `certPending` when `cert` is set.
Genre `Anime` pins the language to `ja`: with `lang` not containing `ja` nothing matches. Franchise collections
(film series not found via discover) honour years, language and score only.

`GET /api/library/filter` — same params (no `sort`/`page`/`franchise`) → `{ids: [library title ids], pending: n}`.
Genres/years use local fields; cert/runtime use the cached meta; sub-genres, language, country and score use cached
TMDB details (fetched in parallel when online). Titles whose data isn't known yet are left out and counted in `pending`.
Works offline from the cache.

### Status — `status=released,upcoming,ongoing,ended` (catalog + library filter)
- Comma list, any combination. **Nothing selected = released only** (unchanged default).
- Release side: `released` (default window, release date ≤ today) and/or `upcoming` (date ≥ tomorrow; items come back with
  `released:false`). Both = no date cap.
- Series side: `ongoing` (TMDB status Returning Series / Planned / In Production / Pilot) and `ended` (Ended / Canceled).
  Catalogue: sent to `/discover/tv` as `with_status=0|1|2|5` / `3|4`. These only apply to shows: if only series
  statuses are picked, films are left out entirely (so `type=movie&status=ongoing` returns no results — the UI shows
  "No films match — “Ongoing” applies to series"). With a release status too, films follow the release status and
  shows must match both.
- Library: titles are files you have, so they count as released (`status=upcoming` → no library ids). Series statuses
  use the show's cached TMDB `status`; shows without it are left out and counted in `pending`.
- `GET /api/genres` lists them in `statuses: [{key, name}]`.

## Stable tag line — `tags` / `tagsPending`

Every catalogue list item, library title, `/api/ratings` entry and `/api/catalog/details` carries either
`tags: ["Dark","Intense","Emotional"]` (≤3 words: TMDB tone keywords first, filled from genres — the same words as
details `moods`) or `tagsPending: true` (not known yet; it's being fetched in the background with the rating —
show a placeholder, don't show genres and swap). List and details tags come from one function (`title_tags`) and
are stored in `data/meta.json`, so they never differ. Library titles without a TMDB id get genre-based tags
immediately (they can never change).

## Playback & streaming
### GET /api/play?v=<video id>&caps=<json> — `localPath` (host only)
For requests from this computer only (loopback, no `Tailscale-Funnel-Request` / `X-Forwarded-For` header — and
`allow_remote_manage` does NOT widen this) the plan also carries `"localPath": "/abs/path/to/file.mkv"`, so the native
app can hand the file straight to mpv (instant seeks, no HTTP). Visitors never see it.
### Streaming notes
- `/media/<path>` byte ranges are sent with `sendfile()` (zero-copy) where available, else 2 MiB reads; sockets use
  TCP_NODELAY; keep-alive as before.
- `/api/stream` (remux `vc=1`): restarts ffmpeg at the keyframe at/before `start` (looked up in a 12 s window, 32 s
  fallback, cached per file+time) and kills the previous stream for the same `sid` immediately. `X-Stream-Start` = real
  start. Transcodes keep ffmpeg's accurate seek (measured faster end-to-end than `-noaccurate_seek`, even for 4K).
- Google Drive mount (nimbus.sh / mount-drive.sh): `--vfs-cache-mode full`, read chunks 32M→2G, read-ahead 2G,
  buffer 256M, cache 100 GB (`drive_cache_gb` in config.json or `NIMBUS_CACHE_GB`), kept 14 days, dir cache 1000h, poll 1m.

## Shrinking files: encode queue (encode.py) — all endpoints HOST ONLY (403 for visitors)

Re-encodes library files to save space (slow, best-quality x265 + smaller audio), one job at a time, in resumable
chunks, then verifies and swaps the original out (local → macOS Trash; Google Drive → Drive's trash). Video ids are the
same ids as `/api/play?v=` (library rel path, e.g. `movies/Street Fighter (2026)/Street Fighter.mkv` or `@gdrive/...`).

**Settings object** (used by estimate + queue; any missing key takes the preset's / default value):
```
{ "video": "keep" | "4k" | "1080p" | "720p",        // keep = stream copy (Dolby Vision kept), others = x265 10-bit, preset slow
  "hdr":   "keep" | "sdr",                          // keep = HDR10 metadata carried over; sdr = tone-map to SDR (needs zscale)
  "audio": "keep" | "opus71" | "eac351" | "aac20",  // Transparent 7.1 Opus ~768k | Streaming 5.1 E-AC-3 640k | Stereo AAC 256k
  "audioTracks": [{"index": 0, "action": "keep"|"convert"|"drop"}, ...],   // ONE file: per-track choice by source
        // audio index (0-based, as /api/mediainfo audio[].index); unlisted tracks follow the rules below.
        // (older clients: "all" / "primary" still accepted = audioRule)
  "audioLangs": ["jpn", "eng"],                     // SEASON-WIDE: keep these languages (ISO 639-1/2 codes, matched by
                                                    // language, not index — indexes differ between episodes)
  "audioRule": "smart" | "all" | "primary",         // default from config (smart): English + the title's ORIGINAL language
        // (TMDB original_language / origin country, else the first audio track's language); commentary dropped unless
        // keepCommentary; nothing matching → the default track; untagged tracks kept when the original isn't tagged.
  "subTracks": [{"index": 0, "action": "keep"|"drop"}, ...],   // ONE file: per subtitle track (0-based subtitle index)
  "subLangs": ["eng"],                              // SEASON-WIDE subtitle languages
  "subRule": "english" | "smart" | "all" | "none",  // default from config (english): every English track (full, SDH,
        // forced) [+ untagged tracks when none is tagged English]; smart = english + forced tracks in kept audio languages
  "keepCommentary": false, "keepForced": true,      // defaults from config; keepForced keeps forced subs (eng + kept audio langs)
  "keepOriginalAudio": false }                      // also keep the untouched original of the primary track
// Font attachments (MKV, used by ASS subtitles) are kept only while an ASS/SSA subtitle stays; cover images always kept.
// Chapters are always kept. "subs": "all"|"none" (older clients) still maps to subRule all/none.
```
**Presets** (`preset` key instead of / merged with `settings`): `tidy` ("Tidy tracks only": video + kept audio copied,
unwanted audio/subtitles/fonts removed — lossless, minutes, estimate is instant), `fine` (video keep, audio opus71), `mid`
(1080p, opus71), `archive` (720p, eac351). `loved` = do nothing (rejected by queue). `custom` = settings as given.
Every preset applies the track rules above. Files where the settings change nothing are skipped (queue) or error with
"Nothing to change…" (estimate).

### POST /api/encode/tracks  `{id, preset?, settings?}`  (also GET ?id=)
Instant (ffprobe only). Every track of one file and what the rules keep:
`{id, file, size, duration, changes, originalLanguage: "jpn", originalLanguageName,
  audio: [{index, lang, langName, title, label: "Dolby TrueHD 7.1 + Atmos", codec, channels, bytes, commentary, default,
           keep, action: keep|convert|drop, why}],
  subs: [{index, lang, langName, title, format: SRT|ASS|PGS|VobSub…, codec, forced, sdh, bytes, bytesEstimated, keep, why}],
  attachments: [{index, filename, mimetype, bytes, keep, why}], defaults: {…}, settings: {audioRule, audioLangs, subRule, …}}`
Sizes come from MKV statistics tags (NUMBER_OF_BYTES / BPS) or bitrate × duration; `bytesEstimated` marks a guess.

### GET /api/encode/defaults · POST /api/encode/defaults
Host-wide track defaults (config.json `encode_defaults`): `{audioRule, subRule, keepCommentary, keepForced,
extraAudioLangs: ["fra"], extraSubLangs: []}` (POST any subset; codes normalised to ISO 639-2/T). Also in caps as `trackDefaults`.

**Estimate result additions:** `split: {video:{before,after,saved}, audio:{before,after,saved,dropped:[{label,lang,bytes}]},
subs:{before,after,saved,dropped,kept}, fonts:{before,after,saved,dropped}}`, `tracks` (as /api/encode/tracks), `lossless`.
**Queue response:** `{ok, jobs, skipped: [{video, file, reason: "nothing to change"}]}`.

### GET /api/encode/caps
`{available, reason?, ffmpeg, x265:{ok,version}, opus, eac3, aac, vmaf, zscale, tonemap, taskpolicy, rclone,
  workDir, freeBytes, cores:{total,perf,eff}, defaultMode:"background", presets:[{key,name,desc,settings}],
  videoOptions:[{key,label}], audioOptions:[{key,label,kbps}]}`

### POST /api/encode/estimate  `{id, preset?, settings?}`
Starts (or returns the cached) sample estimate: 4 short samples spread through the file are encoded at full speed and
compared with the original. Asynchronous — returns at once:
`{key, status:"running"|"done"|"error", progress:0-100, error?, result?}` → poll `GET /api/encode/estimate?key=<key>`
(same shape) every ~1–2 s. `result`:
```
{ id, file, size, newSize, saving, savingPct, duration,
  videoBytes, audioBytes, otherBytes,                       // estimated new stream sizes
  timeByMode: {background, balanced, full},                 // seconds for the whole file (encode + verify; upload not included)
  uploadSeconds: number|null,                               // rough, Drive files only
  fps: {full}, quality: number|null,                        // VMAF mean of the samples (null when libvmaf missing / video keep)
  qualityLabel: "Visually identical"|"Excellent"|"Very good"|"Good"|null,
  notes: [ "Dolby Atmos height layer will be dropped (the full 7.1 bed is kept)", "Dolby Vision → HDR10",
           "All 2 audio languages are kept (eng, jpn)", "1 audio track will be removed", ... ],   // audioBytes counts every kept track
  freeDiskNeeded, freeDiskAvailable, enoughDisk: bool,
  source: {videoLabel, hdr, audioLabel, sizeLabel}, target: {videoLabel, hdr, audioLabel},
  settings, preset, sampled: 4, estimatedAt }
```
Results are cached per (file version, settings); `cached: true` when reused.

### POST /api/encode/queue  `{id | ids:[...], preset?, settings?, mode?}` → `{ok, jobs:[job...]}`
Adds jobs to the end of the queue (unlimited). `mode` sets the global speed mode if given. Duplicate (same file already
queued/running) → that job is returned unchanged.

### GET /api/encode/queue → `{mode, paused, running: job|null, jobs:[job...queued/running/paused in order], history:[last 50 finished]}`
Job:
```
{ id, video, title, file, preset, settings, state, reason?, error?,
  // state: queued | running | paused | verifying | uploading | replacing | done | failed | cancelled
  progress: 0-100, phase: "video"|"audio"|"mux"|"verify"|"upload"|"replace",
  chunk: {done, total}, fps, eta (seconds, null if unknown), mode,
  sizes: {original, estimated, final|null}, saved|null,
  addedAt, startedAt|null, finishedAt|null, newVideo|null }   // newVideo = id of the replacement file once done
```
`reason` is set for paused jobs (e.g. "Paused", "Drive disconnected — retrying in 2 min", "Not enough free disk").

### POST /api/encode/control `{action, jobId?, to?, mode?}`
- `pause` / `resume` (jobId) — a paused running job stops after killing ffmpeg; finished chunks are kept.
- `pauseAll` / `resumeAll` — global pause (queue stays, nothing starts).
- `cancel` (jobId) — stops it and deletes its work files; the original is never touched.
- `remove` (jobId) — remove a finished/failed/cancelled job from history.
- `move` (jobId, to: new index in the waiting list, 0 = next).
- `mode` (mode: `background` | `balanced` | `full`) — applies immediately to the running ffmpeg (renice/taskpolicy)
  and to every following chunk. Default `background` (efficiency cores, lowest priority).
Returns the same shape as `GET /api/encode/queue`.

### GET /api/encode/log?job=<id> → text/plain job log

Safety: work happens in `<data>/encode/work/<job>/` on this Mac; each finished chunk is renamed into place and recorded in
`<data>/encode/queue.json`, so a crash/quit/restart resumes from the last finished chunk. The original is only moved to
the Trash after the new file passed verification (duration ±0.5 s, same stream counts, decodes cleanly at start and end).
Watch progress, artwork choice and manual markers move to the new file's id.

## Hero picks — `GET /api/catalog/hero?page=home|movies|shows`
Returns `{items: [...]}`: up to 20 popular titles for the page's kind (TMDB trending this week, trending order), only
ones that are released, have at least one trailer key (`trailers`) and a hero still (`heroImage`, `heroKind`,
`heroLogo`). Normal catalogue item shape plus those fields. Cached in memory 30 min per page; a cold build returns
what finished within ~4 s and keeps warming the rest. The front end picks ~72% from this pool and ~28% from the
user's own library (titles with art), skipping the profile's last 10 heroes; one choice per page per page load.
## Named lists (per profile)

`/api/state?p=<pid>` now also returns `lists`: `[{id, title, subtitle, order, showOnHome, prioList?, noRecs?, items:[{key, added, prio?}]}]`.
Lists show on the My List page; a list appears as a row on Home only when its `showOnHome` is true (default false for every list, including My List).
The first list is always the default **My List** (`id: "mylist"`); the old `mylist` array stays in sync with it
(both ways: a PATCH of `mylist` from an older client rewrites that list's items, keeping `added` times).
Keys are the same title ids the front end already stores (`movie:123`, `tv:456`, library ids).

- `GET /api/lists?p=<pid>` → `{lists}`
- `POST /api/lists?p=<pid>` with JSON `{action, ...}` → `{ok, lists, mylist, created?}`; errors are 400 `{error}`.
  - `create {title, subtitle?, key?}` → `created: <id>` (max 50 lists)
  - `rename|update {id, title?, subtitle?, showOnHome?}`
  - `home {id, on: true|false}` — show / hide that list as a row on Home
  - `delete {id}` (My List can't be deleted)
  - `reorderLists {ids:[...]}` (My List always stays first)
  - `add {id | ids:[...], key}` (added to the front) / `remove {id | ids:[...], key}`
  - `move {id, key, to}` (0-based index in that list)
  - `set {key, ids:[...]}` — exactly these lists contain the title (the "+" popover)
  - `prio {id, key, on: true|false}` — mark / unmark a title as a priority in that list (400 if it isn't in the list)
  - `sortPrio {id}` — priority titles first, otherwise the order is kept
  - `add` also takes `prio: true|false`; without it a re-added title keeps its existing flag. `move` keeps the flag.
  - `update` also takes `prioList: true|false` and `noRecs: true|false`.

**Priority lists (opt-in, off by default).** Turned on per profile with `prefs.priorityLists: true` (POST `/api/state`
`{prefs:{priorityLists:true}}`; web: Settings → Lists). Lists then carry optional flags (absent = false):
- `prioList` — a "priority list": adding a title to it asks "Is this a priority?" (web prompt: P = priority,
  N / Enter / Esc = not). Items carry `prio: true` when they're a priority.
- `noRecs` — "Exclude from recommendations" (applies whether or not priority lists are on).
Recommendation weights (recs.py `_seeds`): with the feature off — or for any list that isn't a priority list — every
list item counts 0.5, exactly as before. In a priority list (feature on): `prio` items weigh `listPrioWeight` (default
0.85 ≈ an 8/10 rating; reason "Because X is a priority on your list"), the others `listOtherWeight` (default 0.15; 0 =
ignored). Both are `/api/recs/settings` fields (clamped 0–1.5 / 0–1; non-numbers → 400). `/api/recs/profile`
`signals.listPriority` counts the priority titles in use. Flags, the feature switch and the weights are part of the
taste-profile cache key, so rows rebuild straight away.
- Same rules as My List: anyone using a profile (visitors included) can manage that profile's lists.
- Backups include lists automatically (they live in the per-profile state file).

## Ratings + recommendations (recs.py) — per profile, `?p=<profile id>` on every call

**Ratings (1–10, replaces 👍).** One rating per film or per whole show (never per episode).
- Stored in the profile state: `GET /api/state` now also returns `ratings: {<title id>: 1..10}` and
  `ratedAt: {<title id>: epoch}`. Title id = the id the web uses (`tmdb:movie:123`, `tmdb:show:456`, or a library id).
- `POST /api/recs/rate?p=` `{id, rating: 1..10 | null, type?: "movie"|"show", tmdbId?}` → `{ok, ratings}`.
  `null` clears. Ratings ≥ 8 also set `likes[id]=true` (the old "liked" row keeps working); lower/cleared unset it.
- Existing 👍 likes are migrated once as rating 8 (`ratingsMigrated: true` in state).
- Ratings live in the state file, so backups include them.
- **Ratings page (`#/ratings`, ratings.js)** is client-only: the "Rate what you've finished" row = library titles whose
  every file is watched (Continue Watching rules) with no rating; "Not now" is saved as `prefs.rateSkip: {<title id>: ms}`
  via `POST /api/state`. The grid is built from `ratings` + `ratedAt` (sort "Recently rated"; migrated likes have no `ratedAt`).

**Recommendations.**
- `GET /api/recs?p=&row=<rowKey>&count=20&exclude=<id,id,...>` →
  `{row, title, items: [catalog item + {recommended: true, reason: "Because you rated Sherlock 9" | "Fans of Dark Comedy" | "Wild card: acclaimed Korean drama", score}], ownTitlesPerRow, pending}`
  - `rowKey` = any key from the catalogue row registry (`hidden-gems`, `top-movie`, `anime`, `genre-movie-35`,
    `feelgood-films`, `korean-tv`, …) plus `popular` (films + shows combined) and `for-you` (no theme).
    Items match the row's theme (its genres / language / kind / quality bounds).
  - Never returns: titles in the library, in any of the profile's lists, rated ≤ 4 or marked not interested,
    unreleased titles. A title appears in at most 2 different rows per page build (rows asked within ~15 min).
  - `exclude` = ids already on screen (e.g. the row's own library titles).
  - Stable: a row's picks are cached per profile and only ~25% rotate on refresh (daily, or sooner when
    ratings/library/lists change). `pending: true` = the taste profile is still being built (first run); retry soon.
- `GET /api/recs/profile?p=` → `{signals: {ratings, library, lists, watched}, top: {genres, keywords, people,
  decades, languages: [{name, weight (−1..1)}]}, recent: [{text, at}], samples: [items with reason], settings,
  refreshedAt, building}`
- `POST /api/recs/settings?p=` `{wildcardShare: 0..0.5 (default 0.15), ownTitlesPerRow: "all" | 0..40,
  freshness: 0..1 (default 0.3), excludeGenres: [genre names], includeAnime: bool (default true),
  maturityMax: null | "U"|"PG"|"12"|"15"|"18", reset?: true}` → `{ok, settings}`. `reset: true` wipes the taste
  cache, feedback and settings (ratings are kept).
- `POST /api/recs/feedback?p=` `{id, action: "not_interested" | "seen" | "undo"}` → `{ok}` — hidden from all recs.
- Catalogue items and library metadata now also carry `votes` (TMDB vote count) next to `rating`.
- Old clients that still POST `likes` to `/api/state` get an 8 for each new like (unless that patch also sends
  `ratings`). Deleting a profile deletes its `data/recs/<pid>.json`.
- Front end: `static/recs.js` exposes `window.NimbusRecs` (`rateBtn`, `openRate`, `scoreLine`, `notIntBtn`,
  `notIntItem`, `mountSettings`, `openPanel`). Cards carry `data-tid` so "Not interested" can hide them.

## Prowlarr (host only: loopback peer, localhost Host, same-origin)
- `GET /api/prowlarr/config` → `{url, configured}`; `POST` `{url, key}` tests + saves, `{clear:true}` forgets.
- `GET /api/prowlarr/indexers` → `{indexers:[{id,name}], selected}`; `POST {ids:[…]}` saves default indexers.
- `POST /api/prowlarr/minseeders {value}` (settings, Rust core only) saves `prowlarr_min_seeders` (default 1; 0 = off). Every Prowlarr search drops torrents with a known seeder count below it; usenet always passes. `GET /api/prowlarr/config` returns it as `minSeeders`.
- `GET /api/prowlarr/search?q=&kind=movie|show&year=&indexer=` → `{query, results:[{title, indexer, protocol, size, seeders, leechers, date, details, magnet, grab}]}`.
  `grab` is an opaque id (valid 6 h) for torrent results whose `.torrent` link points at the configured Prowlarr; the link itself is never sent to the page.
- `POST /api/prowlarr/grab {id}` → downloads the `.torrent` through Prowlarr (API key, no redirects, ≤5 MB, must be bencoded), saves it in `<data>/torrents/` and opens it with the default torrent app → `{opened:true}`; if Prowlarr redirects to a magnet link → `{magnet}` for the page to open. Unknown/expired id → 400, upstream problems → 502.
- Mac app: the page asks the app to open magnet links with `{action:"openMagnet", url}`; only well-formed `magnet:?xt=urn:btih|btmh:` links from the Nimbus page (not iframes) are handed to macOS.

### Prowlarr with accounts on (perm2) — search for everyone, saving by permission
- Every signed-in person may search (same-site browser requests or native apps), unless parental controls restrict
  their account or the profile in use (403). Without accounts the old host-only rule above holds.
- `GET /api/prowlarr/config` → `{configured, canSearch: true, targets: [{id, name, here}], canGrab, canAdmin, url}`.
  `url` is `""` unless the caller has `settings`; the key is never sent. `targets` = where this person, on this device, may
  save a result: `"local"` (this server; needs `download`) and linked devices that allow them. No targets → offer
  "Request this" (below) and "Open on this device" (the row's `magnet`; never touches the server).
- Search rows: `grab` (opaque id, about an hour) is set for .torrent **and** magnet results; `magnet` is still there.
- `POST /api/prowlarr/grab {id, target?, title?, anyway?}`: `target: "local"` → this server's torrent app opens it,
  .torrent or magnet → `{opened: true}` (+ `kind: "magnet"`); needs `download`; the VPN guard applies here (409 `{vpn: true}`,
  `anyway: true` to go on). `target: <linked device id>` → handed to that device, which applies its own grants and VPN guard
  → `{ok, device}`. No `target`: as before (.torrent opens here; a magnet redirect comes back as `{magnet}`).
  A raw magnet or URL is never accepted in `id`.
- Requests carry a release: `POST /api/requests {tmdbId, kind, title, release: {title, size, seeders, indexer, grab | magnet}}`.
  Approvers see `release` (`hasFile` / `magnet`, never the download address). `POST /api/requests/<id>/download` (needs
  `approveRequests` and `download`) approves it and opens the .torrent on the server (409 when the VPN guard blocks), or
  returns `{magnet}` for the approver's own device.

## Accounts, devices and pairing (`accounts.py`)

The server is the account system: nothing is hosted elsewhere. Data lives in `DATA/accounts.json` (0600): users with
scrypt password hashes, devices with sha256 token hashes, pending invites, the server id/name and settings.

**Until an owner exists nothing is gated** – every endpoint behaves as before. After `POST /api/auth/setup`:

- Every request needs a signed-in device: `Authorization: Bearer <token>`, cookie `nimbus_token` (HttpOnly, SameSite=Lax),
  or `?t=<token>` on GET/HEAD (for players such as mpv that can't send headers – use it on `/media/…`, `/api/stream…`).
- Open without a token: `GET /api/status`, the web app's static files, `/api/auth/*`, `POST /api/pair/claim`.
  Anything else answers `401 {"error", "auth":"required"}`. `/media/` and `/subs/` are gated.
- **Local trust:** a loopback peer with a loopback `Host` (no `X-Forwarded-For` / Funnel header / cross-site `Origin`) acts as
  the owner with no login, unless the setting `requireLocalSignIn` is on.
- `?p=<profile>` must be one of the caller's own profiles (else 403). `GET/POST /api/profiles` only see / change the
  caller's profiles (cap of 8 per person). Existing profiles and their state move to the owner at setup.
- Roles, highest first: `owner` (one) > `coowner` > `admin` > `member` (`rank` 3..0). Nobody can change a user of equal or higher rank.
- Permissions per user (`perms`): `canAddToServer` (default: admin and up), `canDeleteFromServer` and `canManageUsers`
  (default: owner / co-owner). Owner / co-owners flip them with `PATCH /api/users/<id> {perms:{…}}`; `canManageUsers`
  never applies below co-owner. The owner always has everything.
- `can_manage` (library edits, uploads, settings) = `canAddToServer`. Prowlarr endpoints = this computer, or any
  signed-in user with `canAddToServer` (same-site or native requests only).
- Up to 10 profiles per account.
- A damaged `accounts.json` falls back to `accounts.json.bak`; with neither, other devices get `503` (never open access)
  and this computer can run setup again.
- For other server modules: `accounts.current_user(h)`, `accounts_active(h)`, `rank(user)`, `perms(user)`,
  `has_perm(user, perm)`, `get_user(id)`, `list_users()`, `profile_user(pid)`, `request_profile(h)`, plus two hooks:
  `add_request_check(fn(h, url, path) -> None | (status, msg))` and `add_json_filter(fn(h, path, obj) -> obj)`
  (runs on every `send_json`; use it to hide titles per user / profile).

| Endpoint | Notes |
|---|---|
| `GET /api/auth/state` | `{setup, signedIn, local, requireLocalSignIn, server:{id,name,version,fingerprint?}, user?, device?}` |
| `POST /api/auth/setup` `{name,password,serverName?,deviceName?}` | this computer only, once → `{user, token, device, server}` |
| `POST /api/auth/login` `{name,password,deviceName,platform}` | → `{token,user,device,server}`; 5 failures / 5 min per IP and per name → `429` + `Retry-After` |
| `POST /api/auth/logout` | revokes this device's token, clears the cookie |
| `POST /api/auth/password` `{current,new}` | signs out the user's other devices |
| `POST /api/auth/settings` `{requireLocalSignIn?,serverName?}` | owner / co-owner |
| `DELETE /api/auth/account` `{password, confirm:"<name>", transferTo?}` | owner needs `transferTo` while other users exist; deleting the last account returns the server to "no accounts" (profiles stay) |
| `GET /api/users` | owner / co-owner; each `{id,name,role,rank,perms,canEdit,created,pending,devices,invite?}` |
| `POST /api/users` `{name, role: coowner|admin|member, perms?}` | → `{user, invite:{code:"ABCDE-FGHJK", expires}}` (7 days; role must be below your own) |
| `POST /api/users/<id>/invite` | new invite code for someone who hasn't joined |
| `PATCH /api/users/<id>` `{role?, perms?}` | owner / co-owner, on users below them |
| `DELETE /api/users/<id>` | removes the user, their devices, profiles and state |
| `POST /api/auth/invite/accept` `{code,name?,password,deviceName,platform}` | → `{token,user,device,server}` |
| `GET /api/devices` | own devices `{id,name,platform,created,lastSeen,current}` |
| `DELETE /api/devices/<id>` | own device (owner / co-owner: devices of people below them) |
| `POST /api/pair/start` | signed-in user → `{code:"482 913", qr:"nimbus://pair?u=<urls>&c=<code>&s=<serverId>&f=<fingerprint>", qrSvg, expires}`; 5 min, single use, one live code per user |
| `GET /api/pair/qr.svg?code=` | SVG QR of that link (built-in encoder, byte mode, level M) |
| `POST /api/pair/claim` `{code,deviceName,platform}` | → `{token,user,device,server}`; 5 wrong codes kill live codes and lock the IP for 5 min |

## Who may call what (role matrix) — enforced in `accounts.py` + `server.py`, tested route by route
Before an owner account exists nothing below applies: the old rules hold (this computer manages, everyone on the network watches).
Once accounts are on, every request is one of: **this computer** (loopback peer + `localhost` Host, acts as the owner),
a **signed-in device**, or **nobody** (401; from the internet over plain http: 403 for everything, even the open routes).

**Three roles**: `owner` > `admin` > `member` (`rank` 3 / 2 / 0). An admin can do everything except the owner-only things
(remove or change the owner or another admin, make admins, delete the server's owner account). `"coowner"` is still accepted
as input and means `admin`. Old `accounts.json` files are folded once (`rolesV: 2`): coowner → admin; the old admin → member
with all five grants; a member with the old add switch → member with all five grants.

**Permissions.** Five can be granted to a member by the owner / an admin, per person and optionally only on some of that
person's devices: `download`, `upload`, `editLibrary`, `approveRequests`, `convert`. Three never can: `delete`, `settings`,
`users` (owner and admins). A user object carries `perms` (what the person holds on at least one device; the legacy
`canAddToServer` = any of download / upload / editLibrary, `canDeleteFromServer`, `canManageUsers` stay for old clients)
and `grants` (`{perm: true | [device ids]}`, members only). A device object (`/api/auth/state`.device, `/api/devices`)
carries `perms` = what holds **on that device** (grants, narrowed to the device, minus its limits — limits.py). Gate UI on `device.perms`.

| Level | Who | Guard | Routes |
|---|---|---|---|
| open | anyone who can reach the server | — | `GET /`, static files, `GET /api/status` (no paths), `GET /api/ping`, `/api/auth/*` (sign-in, setup state), `POST /api/pair/claim`, `GET /img` (public artwork only) |
| user | any signed-in account | accounts gate (+ `?p=` must be one of the caller's own profiles, and on this device) | watching, catalogue, profiles (own), state / lists / sync / recs, subtitles list, `/api/devices` (own), `/api/requests` (ask), **`/api/prowlarr/config|search|episode|complete|indexers` (GET)**, `/api/vpn/status|qbt|ensure`, `/api/link/targets|send` — Prowlarr and requests are refused (403) when parental controls restrict the account / profile |
| download | owner, admins, members with `download` | `can_grab_here()` / `accounts.can(h, "download")` | `POST /api/prowlarr/grab` with no target or `target:"local"`, `POST /api/requests/<id>/download` (also needs `approveRequests`) |
| upload | … `upload` | `can_manage()` (route map) | `POST /api/upload`, `POST /api/titles` |
| editLibrary | … `editLibrary` | `can_manage()` (route map) | `POST /api/titles/update`, `/api/tmdb`, `/api/episodes*`, `/api/tidy`, `/api/tidy/apply|undo`, `GET /api/tidy/search`, `/api/subs/search|download|auto|delete`, `/api/art/pin`, `/api/autothumb`, `/api/markers` |
| approveRequests | … `approveRequests` | `titlerequests.can_approve` | `POST /api/requests/<id>/approve|deny|…` |
| convert | … `convert` | `accounts.can(h, "convert")` | `/api/encode/*` except `POST /api/encode/defaults` (a setting) |
| any grant | anyone holding at least one of the five | `can_manage()` on a GET | `GET /api/library/sizes` |
| delete | owner, admins | `can_delete()` | `POST /api/library/delete` |
| settings | owner, admins | `can_admin()` | `/api/config`, `POST /api/subs/config|fanart/config|tidy/config|prowlarr/config|prowlarr/indexers|folders|encode/defaults`, `/api/browse`, `/api/backup*`, `GET /api/remote/status`, `/api/link/*` management, `/api/stream/settings|status`, `/api/activity`, `/api/presence` |
| users | owner, admins | accounts API | `/api/users*`, `GET /api/devices?all=1|?user=`, `PATCH /api/devices/<id>` (grants, limits), `DELETE` of other people's devices |
| this computer | the server machine itself | `is_this_computer()` + `can_admin()` | `POST /api/remote/*`, `POST /api/reveal`, `GET /api/perf`, `GET /api/selfcheck`, `POST /api/vpn/settings|connect|qbt/bind` |

Granting: `PATCH /api/users/<id> {grants: {download: true|false|["d…"]…}}` (legacy `{perms:{canAddToServer: bool}}` = all five
on / off; granting to an admin, or granting delete / settings / users → 400). Per device: `PATCH /api/devices/<id>
{grants: {download: bool, …}, password}` (owner / admin; the caller's password unless on this computer → 403 `{password:"required"}`);
it turns the person's grant into a device list as needed, and removes it when no device is left.
Devices: `GET /api/devices` = only your own. Owner / admins: `?all=1` (every device, each with `user:{id,name,role}` and
`canChange`) or `?user=<id>`; a member asking for anyone else's → 403. `DELETE /api/devices/<id>`: your own; owner / admins:
devices of people below them.
Server-side helpers: `accounts.has_perm(user, device, perm)`, `accounts.device_perms(user, device)`, `accounts.can(h, perm)`,
`accounts.route_perm(path, method)`, `accounts.add_device_filter(fn)` (device limits may only remove rights).

- `GET /api/library` carries `canManage` (add), `canAdmin`, `canDelete` so the page can hide what the caller can't use.
- Device tokens: `Authorization: Bearer`, the `nimbus_token` cookie (HttpOnly, SameSite=Lax, `Secure` over https), or `?t=`
  on GET/HEAD only (players). Answers to `?t=` URLs send `Referrer-Policy: no-referrer` (the page keeps the default, which trailer embeds need); `--verbose` logs print `t=…`, never the token.
- Backups: `accounts.json` + `security.json` (password hashes, paired devices, two-factor secrets) are included only with
  `?keys=1` ("Include accounts & API keys"). Restoring one reloads accounts at once; profiles left without an owner go to the owner.
  The HTTPS certificate is not in backups: a restored server on a new machine gets a new fingerprint (pair again).
- Tests: `/home/claude/qa-harden/roles_matrix.py` (every route × owner / admin / member / member with all five grants /
  member with exactly one grant, for each of the five / nobody on the LAN / nobody from the internet over http and https; it fails when `server.py` gains a route with no row)
  and `e2e_accounts.py` (pair → browse → stream → sync → refused → backups → logs).

## Sync for other devices (sync.py) — per profile, `?p=<profile id>`

For the phone app or a second computer: pull what changed, push what was queued offline. The profile's state file
stays the truth, so `/api/state`, `/api/lists` and ratings keep working exactly as before; anything they write is
noticed by diffing and gets a sequence number (sidecar in `data/sync/<profile>.json`, not part of backups — it
rebuilds itself and devices simply start over).

Keys (one value each):

| key | value |
|---|---|
| `progress/<video path>` | `{t, d, at, title, done?, watched?, dismissed?, completedAt?}` (same as `/api/state`) |
| `rating/<title key>` | `1..10` |
| `pref/<name>` | any JSON (theme, recs settings, `rateSkip`, …) |
| `list/<list id>` | `{title, subtitle, showOnHome, prioList?, noRecs?, order}` — `order` sorts lists; `mylist` is always first and can't be deleted |
| `item/<list id>/<title key>` | `{added, prio?, pos}` — `pos` (a number) orders titles inside the list; omit it to add at the front |
| `like/<title key>`, `play/<title key>` | legacy likes / play counters |

### GET /api/sync?p=&since=<cursor>&limit=<1..2000>
`→ {cursor, changes: [{k, v, t} | {k, del: true, t}], more, serverTime, reset?}`
- No `since` (first run) returns everything. Keep the returned `cursor` and send it next time.
- `more: true` → call again with the new cursor until it's false.
- `reset: true` → the cursor was unknown (server data replaced, or the device was away longer than deletes are
  remembered, 90 days): drop local synced keys, then apply this answer and its following pages.

### POST /api/sync?p=  `{device, clientTime, changes: [{id, k, v, t} | {id, k, del: true, t}]}`
`→ {ok, head, applied, duplicate, superseded: [{id?, k, t, v | del}], rejected: [{id?, k?, reason, v? | del?}], serverTime}`
- `id`: any unique string per change. Sending the same change again (lost reply, retry) is safe: it's counted in
  `duplicate` and not applied twice.
- `t`: when the change happened on the device (ms). `clientTime`: the device's clock right now — the server shifts
  every `t` by the difference, so a wrong phone clock doesn't matter. Times still more than a day ahead are
  rejected (`future`); slightly-ahead ones are clamped.
- `device`: a stable id for the device (lets it rewind its own progress).
- `superseded`: changes that lost, each with the value the server kept — apply those locally. `rejected` carries
  the server's value too when the key was valid. `head` is informational; **pull with your own previous cursor
  after pushing**, so other devices' changes aren't skipped.
- Up to 5000 changes / 4 MB per call; values up to 64 KB.

Merge rules:
- **progress** — from a different device, the furthest position wins; a newer change that finishes (`done`),
  dismisses, or carries `"reset": true` on the change wins outright. A position that arrives late doesn't undo a
  finish; a late finish marks the newer position `watched`. The same `device` (or `reset`) is plain newest-wins.
- **lists** — each title is its own key, so two devices adding different titles both survive; add-vs-remove of
  the same title is newest-wins; deleting a list removes its titles; a title for a list that doesn't exist is
  rejected (`no_list`).
- **everything else** — newest `t` wins (equal times: a fixed tie-break, so every device agrees).

Reference client (what the phone app should do), tested in `qa-sync/sync_unit.py`:
```
change locally  -> update local store, append {id,k,v,t} to the offline queue
sync:  if queue: POST it; apply superseded + rejected values; clear queue (keep it if the request failed)
       loop: GET since=cursor; if reset (first page) clear local; apply changes; cursor = answer.cursor; until !more
```
Example:
```
GET  /api/sync?p=p1                      -> {"cursor":"9f2c…:41","changes":[{"k":"rating/tmdb:movie:603","v":9,"t":1796126400000}, …],"more":false,"reset":true}
POST /api/sync?p=p1 {"device":"pixel-9","clientTime":1796130000000,"changes":[
       {"id":"a1","k":"progress/movies/Dune (2021)/Dune.mkv","v":{"t":3120,"d":9300,"at":1796129000000,"title":"movies/Dune (2021)"},"t":1796129000000},
       {"id":"a2","k":"item/mylist/tmdb:movie:603","v":{"added":1796129100},"t":1796129100000},
       {"id":"a3","k":"rating/tmdb:movie:11","del":true,"t":1796129200000}]}
                                         -> {"ok":true,"applied":3,"duplicate":0,"superseded":[],"rejected":[],"head":"9f2c…:44"}
GET  /api/sync?p=p1&since=9f2c…:41       -> the three changes as stored (plus anything other devices did)
```
## Remote access (remote.py)
Settings live in `config.json` → `remote: {mode: off|tailscale|portforward, lan, tls, port, publicHost, ipLookupUrl}`.
- `GET /api/remote/status` (host / manage only) → `{mode, lan, tls, port, publicHost, urls:[{kind: lan|tailscale|public, url, tls}],
  fingerprint, lanIp, tailscale:{installed, ip, name}, authEnforced, listeners, errors, rule:{protocol, externalPort, internalIp,
  internalPort}, serverId, name, advertising, reachable?, test?}`. `fingerprint` = SHA-256 (hex) of the self-signed
  certificate in `DATA/tls/`; native apps pin it (it also goes in the pairing QR via `remote.fingerprint()` / `remote.base_urls()`).
- `POST /api/remote/settings` (this computer only) → new status. `POST /api/remote/cert {regenerate?}`,
  `POST /api/remote/publicip` (asks `ipLookupUrl`, off until one is set), `POST /api/remote/test` (hairpin check).
- Listeners: HTTPS on `0.0.0.0:<port>` (default 8443) when port forwarding is on (or `tls` with Tailscale / LAN); when the main
  server is loopback-only, plain HTTP on the LAN address (`lan`) and on the Tailscale address (`mode: tailscale`).
- Gate (every request, `Handler.parse_request`): loopback / LAN / tailnet peers pass; internet peers need
  `mode: portforward` + HTTPS + `remote.auth_enforced()` (the accounts layer calls `remote.set_auth_check(fn)`), body ≤ 8 MB.
  Non-loopback peers get a 20 s header deadline and a 300 s stall timeout; extra listeners cap at 200 connections.
- Discovery: `_nimbus._tcp` announced with the system tool (`dns-sd` on macOS, `avahi-publish` on Linux) while a non-loopback
  listener exists. TXT: `id, name, v, tls=<https port>, fp=<first 16 hex of fingerprint>, http=<plain port>`.
## Bulk delete (libdelete.py) — `can_manage` + `canDeleteFromServer` (see the role matrix)
Always two steps: ask for the plan, show it, then send it back with the typed phrase.
- `GET /api/library/sizes` → `{sizes: {<title id>: {bytes, files: {<videoPath>: bytes}|null, remote}}}` (cached 20 s; for the Select totals).
- `POST /api/library/delete {scope: "server", items, dryRun?: true}` → the plan (nothing is touched; `dryRun` defaults to true):
  `{scope, items: [{id, title, year, type, what: "title"|"season"|"episodes", label, episodes, files, bytes,
    locations: [{root, name, remote, mode: "trash"|"delete", files, bytes, folder, paths}]}],
   totals: {titles, episodes, files, bytes, trash: {files, bytes}, permanent: {files, bytes}}, phrase, token, note}`.
  - `items`: `{id}` = whole title (all its copies/merged folders) · `{id, season: N}` · `{id, episode: "<videoPath>"}` · `{id, episodes: [...]}`.
    Selecting every episode of a show becomes the whole title.
  - `phrase`: `"I am sure"`, or `"delete 12 titles"` / `"delete 2 titles and 3 episodes"` when more than 5 titles, more than 25 episodes,
    or anything would be deleted for good. Compared case- and whitespace-insensitively.
- `POST /api/library/delete {scope, items, dryRun: false, confirm: "<phrase>", token}` →
  `{ok, deleted: [{id, title, what, label}], failed: [{title, path, error}], freed, trashed, removed}`.
  `409 {changed: true, plan}` when the files no longer match `token` (show the new plan again); `400` on a wrong phrase.
- Local folders go to the Trash (macOS: `NSFileManager.trashItem` via JXA, so Put Back works; override with `NIMBUS_TRASH_DIR`);
  folders marked remote (Google Drive mounts) are deleted for good. Sidecar subtitles/art/info go with the title, emptied folders are pruned,
  library folders and their `movies/` `shows/` are never removed, symlinks are unlinked and never followed, state (history, ratings, lists) is kept.
- `scope: "device"` is refused by the server (400): a client app deletes only its own offline copy and reuses the same sheet through
  `NimbusLibDelete.openSheet({scope: "device", items, getPlan, run})` with a plan of the same shape.

## Remote access, round 2: automatic router setup, candidate addresses, sign-in security
**Automatic port mapping (`portmap.py`)** — in port-forward mode with `remote.autoMap` (default true) the keeper loop asks the
router for the forward itself: NAT-PMP, then PCP (both UDP to the default gateway :5351), then UPnP IGD (SSDP M-SEARCH →
device description → SOAP `AddPortMapping` / `GetExternalIPAddress` / `DeletePortMapping`, lease 3600 s, `725` → permanent).
Renewed at half-life, removed on mode change / `autoMap:false` / clean quit. Only ever talks to private addresses.
- `GET /api/remote/status` gains `autoMap` and `auto: {state: off|mapped|failed|cgnat, method?: "NAT-PMP"|"PCP"|"UPnP",
  externalIp?, externalPort?, lease?, router?, refused?, cgnat?, detail?}`. `mapped` + a public `externalIp` fills `publicIp`,
  and a `public` URL is offered even with no `publicHost` typed (`publicHost` still wins; the router's outside port is used).
  `cgnat` = the router's outside address is private (`cgnat:false`, double NAT) or 100.64/10 (`cgnat:true`): the mapping is
  withdrawn and no public URL is offered — suggest Tailscale.
- `POST /api/remote/settings {autoMap}`; `POST /api/remote/automap {}` = "Try again" now (this computer only) → status.
- Test hooks: env `NIMBUS_PORTMAP_GATEWAY=127.0.0.1:<port>` / `NIMBUS_PORTMAP_SSDP=127.0.0.1:<port>` point at fake routers.

**Candidate addresses** — `server.urls: [{kind: lan|public|tailscale, url, tls}]` (in `/api/auth/state`, login / pair-claim /
invite responses, i.e. wherever `server` appears) is the ordered list an app should try: home network → direct internet →
Tailscale. An unsigned-in caller from the internet only gets the `public` entries. The pairing QR's `u=` uses the same order
(max 4). `GET /api/ping` → `{"id": "<server id>"}` — no auth, nothing else: probe each candidate, keep the first whose id
matches (over https also check the pinned fingerprint).

**Two-factor sign-in (`security.py`, TOTP RFC 6238: SHA-1, 6 digits, 30 s, ±1 step, no replays)** — asked for at password
sign-in only; device tokens / pairing codes are unaffected.
- `GET /api/auth/2fa` → `{enabled, since, recoveryLeft, requireInternet, canRequire}`
- `POST /api/auth/2fa/begin {password}` → `{secret, secretPretty, uri (otpauth://), qrSvg (inline SVG)}` (pending 15 min)
- `POST /api/auth/2fa/enable {code}` → status + `recoveryCodes: [10 × "xxxxx-xxxxx"]` (shown once; stored hashed, single use)
- `POST /api/auth/2fa/disable {password}` ; `POST /api/auth/2fa/recovery {password}` → fresh `recoveryCodes`
- `POST /api/auth/2fa/policy {requireInternet}` (owner / co-owner): password sign-in from the internet needs two-factor
- `POST /api/auth/login` takes `code` or `recovery`. Missing/wrong → `401 {error, twoFactor: "required"}` (wrong ones count
  toward the login rate limit); policy on but account has none → `403 {twoFactor: "setup-required"}`.
**Sessions and notices** — `GET /api/devices` items gain `lastIp`, `via` (`local|lan|tailscale|internet`).
`GET /api/auth/notices` → `{notices: [{id, t, device, name, platform, ip, via, how: password|code|invite|setup, active,
thisDevice, new}], unseen}` (30 days, newest first; `new` = this device hasn't acknowledged another device's sign-in);
`POST /api/auth/notices/seen {ids?}`. Revoke with the existing `DELETE /api/devices/<id>`. Data: `DATA/security.json` (0600).
## Speed: TMDB cache, warm-up, perf (tmdbfast)
- TMDB calls share one keep-alive connection pool (all threads), go through a disk + memory stale-while-revalidate cache
  (`data/tmdb_cache`, bounded: `tmdb_cache_mb` in config, default 300 MB; entries not refreshed for 4 months are dropped).
- A background warm-up (4 s after start, then every 6 h, only while nobody is browsing) refreshes the Home / Films / Shows
  rows, page 2 of each row, the hero lists (kept in `data/hero_cache.json` across restarts), the Available + Recommended
  rows and the details of every library title and list item. `NIMBUS_NO_WARM=1` turns it off (tests).
- `GET /api/catalog/row?key=&page=N` also fetches page N+1 into the cache in the background.
- `GET /api/art?ids=…&early=1` → `{art: {...}, pending: [ids]}`: finished cards come back after ~0.9 s instead of waiting
  up to 6 s for the slowest lookup in the batch; ask again for `pending`. Without `early` the old shape is unchanged.
- `/api/library`: when walking the library takes longer than 0.25 s (thousands of files, cloud mounts) requests are answered
  from the last scan at once and a background scan refreshes it (edits still invalidate and rescan immediately).
- `GET /api/perf` (host only): recent TMDB calls with timings (new vs reused connection), warm-up state, last library scan time.
## On-the-fly conversion while streaming (`transcode.py`)

Any player can ask the server to shrink a film as it streams (HLS: H.264 + AAC in ~4 s MPEG-TS segments).
Auth is the normal gate (header, cookie or `?t=`); a `?t=` on a playlist request is copied onto every URL inside it.

- `GET /api/stream/qualities?video=<rel>` → `{height, width, canConvert, settings, options:[{id,label,detail,kbps?,direct?}]}`
  ids: `original` (the file itself), `2160p`, `1080p`, `720p`, `480p`, `saver` (720p ≈ 1.4 Mbit/s), `auto`. Steps above the source are left out.
- `POST /api/stream/start` `{video, quality, start?, audio?, channels?, subs?, kbps?, client?}`
  - `quality`: an id above, or `default` (server setting: Original on this computer / home network, `remoteDefault` otherwise).
    `auto` uses `kbps` (the player's measured download speed) and picks the best step that fits in 70% of it.
  - `audio`: audio track index (as in `/api/media-info`); `channels: 6` keeps 5.1 when the source has it, otherwise stereo.
  - `subs: {"burn": <embedded subtitle index>}` draws that track into the picture (text or image subs). Text subtitles are
    normally NOT burned: keep using `/api/embedded-sub` / `/subs/…` (WebVTT) next to the stream.
  - `client`: any stable id for this player; starting again with the same id replaces its previous stream (quality switch).
  - → `{session, url, quality, label, width, height, kbps, duration, segment: 4, direct, start}`. For `original`,
    `direct: true`, `session: null` and `url` is the `/media/…` file. Otherwise play `url` (`/api/stream/<id>/master.m3u8`)
    and seek to `start`. The playlist is VOD for the whole film, so seeking anywhere works (the server restarts ffmpeg there).
  - 503 `{error}` when `maxConcurrent` conversions are already being watched; 400 unknown video/quality; 403 refused.
- `GET /api/stream/<id>/master.m3u8 | video.m3u8 | seg-<n>.ts` (segment n covers n·4 s … n·4+4 s; a request may take a few seconds
  right after a seek). 404 `{error}` = the stream ended (idle 10 min, stopped, or the server restarted): call start again.
- **Auto adapts while playing.** `quality: "auto"` returns `adaptive: true`, `renditions: [{id, label, width, height, kbps, url}]`,
  `current`, and `url` = a master playlist listing every step (`v-<id>.m3u8`, segments `s-<id>-<n>.ts`). All steps cut at the
  same 4 s keyframes with the same timestamps, so native HLS players (Safari/AVPlayer, ExoPlayer) switch by themselves; only the
  step being fetched is converted (the one a player left stops after ~8 s) and the whole ladder counts as one conversion.
  The first step listed is where players start (720p, or what `kbps` allows). Players without their own switching (mpv) send
  `adaptive: false` (old single pick) or drive it themselves: the Mac app asks for concrete steps and moves between them from
  its buffer health. A fixed quality never adapts.
- **Sound track / picture subtitles while converting.** `start` (and `qualities`) also return
  `audioTracks: [{index, lang, label, channels, selected}]` and `pictureSubtitles: [{index, lang, label, forced, selected}]`
  (PGS / VobSub / DVB — they only exist as pictures, so the server draws them in) plus `burn`. To change either, call `start`
  again with the same `client`, the current position as `start`, and `audio: <index>` / `subs: {"burn": <index>}` (omit to turn off).
  Picture subtitles are scaled to the frame, sit on its bottom edge (scope films), and are drawn after HDR→SDR tone-mapping.
  Text subtitles for every track stay separate WebVTT links in `subtitles`.
- Limits are re-checked on every playlist and segment request: a stream that becomes blocked (parental controls) answers 403.
- **Linked devices.** Everything above works with `video: "linked:<deviceId>/<path>"`: home passes the call on, `session`
  comes back as `linked:<deviceId>/<id>` and `url` as `/linked/<deviceId>/api/stream/<id>/master.m3u8`. A `?t=` on such a
  playlist is put on every address inside it by home (the other device never sees the token). Parental controls are applied
  by home, to the merged title the file belongs to, on every route to a linked file: `/linked/<deviceId>/media|subs|api/…`,
  `stream/start`, `stream/qualities`, the stream's playlists and segments (also mid-film), and `GET /api/link/play`
  (no direct-play ticket for a blocked title) → 403 `{error, restricted: true}`. A linked stream id home doesn't know
  (home restarted) answers 403 for restricted viewers: call `start` again. Converted streams always go through home;
  direct-play tickets (`lt=`) cover the original file only.
- **Android player quality (no pause on switch).** Converted playback always uses `quality: "auto"` and plays the master
  playlist; the Quality menu's Auto / Highest available / 1080p / 720p / 480p / Data saver are ExoPlayer track picks inside
  that one stream (adaptive selection for Auto, a `TrackSelectionOverride` on the ladder's video group for a fixed step;
  Highest = the tallest rendition), so the change lands on the next segment while playback continues — no new `start`.
  Only "Original file" (the `/media/` file) loads a different stream. The default is the device setting
  "Streaming quality" (`streamQuality`: `auto` default, `highest`, a step, or `original`); there is no per-title memory.
  Needs from the ladder (abr-server): every step in one master with matching keyframes, `renditions[].id/height/kbps`,
  and ideally a `saver` rendition (otherwise Data saver = the lowest step).
  The Quality control shows the current mode: "4K" (Original, from the qualities `height`), "Auto · 720p" /
  "Highest · 1080p" (the step on screen), "1080p (converting)" (a pinned step); the badge at the top right opens the same menu.
- `POST /api/stream/stop` `{session}`.
- `GET /api/stream/settings` → `{lanDefault, remoteDefault, maxConcurrent, hardware, maxTempMB, caps}`; `POST` (host / manage) saves any of them.
- `GET /api/stream/status` (manage) → sessions, temp size.

Parental controls: `start` and `qualities` follow the same rule as playing the file (403 `Not available on this profile`); send
`?p=<profile id>` on both, like other per-profile calls. Segment URLs are tied to the unguessable session id.

ExoPlayer: `HlsMediaSource` on the master URL with the bearer header on the data source (or `?t=`); to change quality call
start again with the same `client` and `start` = current position. Idle streams stop converting after 45 s and resume on the next request.
HDR sources are tone-mapped to SDR (needs an ffmpeg with zscale; without it colours are flat). `hardware` uses VideoToolbox on macOS.
## Avatars (avatars.py, static/avatars/)

A profile's `avatar` is `""` (classic colour + face tile), `"lib:<id>"` (built-in library) or `"up:<sha>.<ext>"` (uploaded photo).

- `GET /api/avatars` → `{categories:[{id,name}], avatars:[{id, cat, label, url}]}`. `url` is a static SVG (`/avatars/<id>.svg`), 100×100, fills its square; clients round the corners. Each entry also has `color` and `face` numbers. The library is the desktop app's own gradient-tile-with-a-white-face style: ids are `c<colour>-f<face>`; colours 0–7 × faces 0–5 are the original tiles (stored on a profile as plain `color`/`face` with `avatar: ""`), the rest are extra colours and expressions. Generated by `static/avatars/gen.py` (ids must stay stable).
- `POST /api/profiles` (`create` / `update`) accepts `avatar: "" | "lib:<id>"`. An `up:` ref can only be set by uploading (re-sending the profile's current one is fine).
- `POST /api/profiles/<id>/avatar` `{data: "<base64 or data: URL>"}` → `{profile, profiles}`. PNG, JPEG or WebP, ≤ 2 MB, 32–4096 px a side, roughly square (clients crop to a 512 px square first). Checked by magic bytes and header-parsed size; anything else is a 400 (413 when the body is far too big). `{remove: true}` or `DELETE` on the same path clears it.
- `GET /api/avatars/u/<sha>.<ext>` serves an uploaded picture (`nosniff`, long cache; the name is a content hash). It sits behind the normal sign-in gate.
- Only the account that owns the profile may change its picture; unused uploads are deleted from `DATA/avatars`.

## Parental controls + activity (parental.py, activity.py)
Limits are enforced on the server for every answer that carries titles (a JSON scrubber in `send_json`) and for every
endpoint that addresses one title by id or file (`details`, `season`, `play`, `stream`, `/media/`, `/subs/`, `thumb`,
`mediainfo`, `markers`, `bars`, `subtrack`, `subs/list`, `shows/missing`, Prowlarr finder) → `403 {"error", "restricted": true}`.
Two layers, both must allow a title: the ACCOUNT's rules (set by an owner / co-owner on anyone ranked below them) and the
PROFILE's rules (set by the account holder; a profile's Kids switch = Kids mode). Order inside a layer:
block list > allow list > rating limit > unrated rule. Kids mode without a limit = PG and hides unrated titles.
A certificate that hasn't been looked up yet is fetched on the spot (bounded); if it still isn't known the title stays hidden.

Which profile: the device's lock (below), else the `X-Nimbus-Profile` header, else `?p=`.
- `GET  /api/parental/me` → `{restricted, limit, hidesUnrated, profile, locked, lockedHasPin, account, canControl, ladder, profiles:[{id,name,kids,rules}]}`
- `GET  /api/parental[?user=<id>]` → `{user:{id,name,role,rules}|null, profiles:[…], canEditAccount}` (yourself, or someone you rank above)
- `POST /api/parental/user {user, maxRating: "U"|"PG"|"12"|"15"|"18"|null, kids, hideUnrated, allow:[{key,title,year}], block:[…]}` (owner / co-owner, lower ranks only)
- `POST /api/parental/profile {profile, …same fields…, pin: "4-8 digits", clearPin, currentPin | password}` — a PIN-protected
  profile needs `currentPin` (or the account password); a controller of that account needs neither.
- `POST /api/parental/enter {profile, pin?}` → `{locked: id|null, hasPin, limit}` — entering a limited profile locks this device
  (device token, or this computer) to it: other profiles' `?p=`, profile edits and control changes answer 403 `{locked}`.
- `POST /api/parental/leave {pin}` → `{locked: null}`; 5 wrong PINs → 429 for 5 minutes. No PIN set = free to leave.
- Title keys: `movie:<tmdb id>` / `show:<tmdb id>`, or `lib:<library id>` for unmatched files.
- `GET  /api/activity?user=&profile=&kind=watch|download|add|request&since=&before=&limit=` → `{events:[{t,kind,user,userName,profile,id,title,detail}], users, profiles, profileNames}`
  (owner / co-owner: themselves and lower ranks; without accounts: the host computer). Watches are logged from `/api/play` / `/api/stream`
  (one line per person + video per 30 min). `POST /api/activity/log {kind: "download"|"watch"|"add", id, title, detail, profile}` for clients
  (offline downloads, offline plays). Server code logs with `activity.log("request", user=…, tid=…, title=…)`.

## Mac app as a client (app/BRIDGE.md → "Client mode")
- The Mac app can connect to another server: it loads that server's pages, authenticates with the paired device token
  (cookie for pages, `Authorization: Bearer` for its own requests and for mpv) and pins the HTTPS fingerprint.
- `static/device.js` (Mac app only): a "This device" card on the Account page (server / connected to …, Switch server,
  Sign out, "Also use this Mac as a server", or an address box to connect elsewhere) and "On this Wi-Fi" chips under
  the Connect screen's address box. A plain browser never shows it.
- Video over https is pinned too: mpv plays through the app's loopback `MediaProxy` (see app/BRIDGE.md).
- Known gaps: no QR
  scanning on the Mac (a pasted `nimbus://pair?…` link works).
- **Offline downloads on a client Mac (hook only, not built)**: planned bridge messages `download {items:[PlayItem]}`
  / `removeDownload {ids, scope:"device"}` and `window.NimbusApp.downloads = {<video id>: {state, bytes, total}}` with
  a `nimbus:downloads` event; files would live in `~/Library/Application Support/Nimbus/Downloads/<server id>/…`,
  fetched with ranged `GET /media/<id>` + the device token; the player would prefer a finished local copy (same place
  `LocalMedia.resolve` picks a path today) and queue progress for `/api/sync` while offline. `NimbusLibDelete.openSheet
  ({scope:"device"})` is the delete confirmation.
## Title requests (titlerequests.py, static/requests.js)
Anyone signed in can ask for a film/show the server doesn't have. Requester = the signed-in user once accounts are
set up, otherwise the profile in `?p=`. Approvers = people who can add to the server (owner / co-owner / admin, or
`perms.canAddToServer`); before accounts, the computer running Nimbus. Stored in `DATA/requests.json`.
- `GET /api/requests[?p=]` → `{requests:[{id,key:"tmdb:movie:501",tmdbId,kind,title,year,poster,seasons|null,status,
  created,updated,mine,by:[{name,note,t,me}],wanted,others,reason?,decidedBy?,availableAt?,fresh?,unseen?}],
  canApprove, pending, limit, open}`. Requesters see only their own (and only their own note); approvers see all.
- `POST /api/requests` `{tmdbId, kind:"movie"|"show", seasons?:[1,2]|null, note?}` → `{request, merged}`. A second
  person asking for the same title joins it ("also wanted by"); asking again after a decline reopens it.
  409 already in the library, 429 over the per-person pending limit (default 10; approvers aren't limited).
- `PATCH /api/requests/<id>` (or POST) `{status:"approved"|"declined"|"available"|"pending", reason?}` — approvers.
- `DELETE /api/requests/<id>` (or POST `{withdraw:true}`) — requester withdraws their ask; approvers remove it.
- `POST /api/requests/seen` `{ids}` — the "it's here" toast was shown. `POST /api/requests/settings` `{limit}`.
- Requests flip to `available` by themselves when a library scan finds the title (and the asked-for seasons).
- Parental limits: `titlerequests.init(..., allowed=fn(handler, kind, tmdbId, details))` is the hook.

## VPN guard for downloads (`vpnguard.py`, `static/vpnguard.js`)

Checks that a VPN is up on the computer where a download is handed to the torrent app, and switches one on first.
Generic through the OS, no per-vendor APIs. macOS: `scutil --nc list` (system VPN configurations),
`route -n get <public ip>` (interface carrying internet traffic: `utun*`, `ipsec*`, `ppp*`, `tun*`, `wg*` …),
`scutil --nwi` fallback; switching on = `scutil --nc start "<service>"`, else `open -g -a "<VPN app>"` (known apps by
bundle presence; Tailscale/ZeroTier are never treated as privacy VPNs) and waiting for the route. Linux: `ip route get`
(status only). All commands are fixed argument lists.

Config `vpn`: `{mode?: "require"|"ask"|"off", service?, app?, wait (5–90 s, default 25), qbt?: {url, user, keepBound}}`
plus top-level `qbt_password` (redacted in backups). Unset mode = `require` when a VPN service/app exists, else `ask`.

| Endpoint | Who | What |
|---|---|---|
| `GET /api/vpn/status` | may use Prowlarr | `{active, name?, interface?, method, mode, modeIsDefault, services[], apps[], target, targetApp?, targetState?, meshOn?, canConnect, wait, qbt{…}}`; other devices get only `active, mode, name, canConnect, platform` |
| `POST /api/vpn/ensure {kind: "magnet"|"grab", connect?: true}` | may use Prowlarr | Call before handing off a download. `{ok, applies, active, ask?, tried?, started?, …}`. `require`: tries to switch the VPN on and waits. `ask`: answers `ask: true` without trying unless `connect: true`. `kind:"magnet"` from another device → `applies: false` (the magnet opens on that device). |
| `POST /api/vpn/settings` | this computer | `{mode?: "require"|"ask"|"off"|"auto", target?: ""|"service:<name>"|"app:<name>", wait?, qbt?: {url, user, pass, keepBound}|{clear: true}}` |
| `POST /api/vpn/connect` | this computer | switch on now; status + `{tried, started, outcome, steps}`. `outcome`: `connected`, `already`, `no-effect` (macOS accepted the request but the VPN never left Disconnected: its app, e.g. ProtonVPN after you disconnected it yourself, kept it off), `timeout`, `failed`, `none`. For a system VPN owned by an app (`targetApp`) Nimbus tries `scutil --nc start`, then `networksetup -connectpppoeservice`, then opens the app in the background |
| `POST /api/vpn/open {app?}` | this computer | bring the VPN's own app to the front so the person can press Connect (an installed VPN app only; default `targetApp`). `{opened}` |
| `GET /api/vpn/qbt`, `POST /api/vpn/qbt/bind {unbind?}` | this computer | qBittorrent Web API on loopback only: read / set `current_network_interface` to the VPN interface |

`POST /api/prowlarr/grab` (the .torrent opens on the server) answers **409 `{error, vpn: true}`** when the mode is not
`off` and no VPN is up; pass `anyway: true` for "Download anyway once".

**Clients (Android, other apps):** a magnet opens on the client, so check the client's own VPN:
`ConnectivityManager.getNetworkCapabilities(activeNetwork).hasTransport(TRANSPORT_VPN)`; if false show the same choice
(Open VPN settings → `Settings.ACTION_VPN_SETTINGS` / Download anyway once). For .torrent grabs and anything forwarded
to a server (incl. linked servers), call that server's `/api/vpn/ensure {kind:"grab"}` first and handle the 409.
## People in search
`GET /api/catalog/search?q=…&people=1` adds `people: [{id, name, photo, department, knownFor}]` (people who match, from the same
cached TMDB search; `id` works with `/api/catalog/person?id=`). Without `people=1` the answer is unchanged. Offline / no key: no `people` key.
## Linked devices (linked.py) — several Nimbus libraries as one

Every Nimbus install is a device; linked devices pool their libraries. The device an app is signed in to is its
"home" device: it merges its own titles with each linked device's and all apps keep talking only to home.

**Library.** `GET /api/library` (and everything built on it: rows, search, lists, recs, continue watching) already
contains linked titles. A title that only a linked device has gets `id` / `videoPath` `linked:<deviceId>/<their path>`,
`linked: <deviceId>`, and URLs under `/linked/<deviceId>/...` (media, subtitles, thumbnails) which the home device
passes through (Range supported) — play them exactly like local ones, with the same token.
- `servers: [{id, name, online, here?}]` — which devices have it (chip "On Mac · NAS").
- Films: `versions: [{server: "local"|deviceId, name, label ("4K · Living-room NAS"), quality, size, here, online, selected, video, videoPath, subtitles}]`.
  The same film on two devices is ONE title with two versions. Default: the copy on the home device, else the best
  quality that is reachable. To play another version use that version's `video` / `videoPath` / `subtitles`.
- Shows: episodes are merged per (season, episode); an episode from a linked device has `server: <deviceId>`.
- A device that is off: its titles stay with `serverOffline: true`, `available: false` (or are left out with the
  `hideOffline` setting); episodes of a show you partly have are left out until it is back.
- Calls about one video (`/api/subs/list`, `/api/markers`, `/api/bars`, `/api/mediainfo`, `/api/subtrack`,
  `/api/thumb`, `/api/stream/qualities`, `POST /api/stream/start|stop`) accept `linked:` ids and are answered by the
  device that has the file; URLs in the answers come back under `/linked/<deviceId>/`.
- Watch progress, ratings and lists stay on the home device only.

**Direct play (Android / apps that can reach the other device).** `GET /api/link/play?video=linked:<id>/<path>` →
`{server, online, proxy: "/linked/<id>/media/...", direct: [{url: "<base>/media/...?lt=<ticket>", tls, fingerprint}], expires}`.
Try each `direct` URL (pin `fingerprint` for https), fall back to `proxy`. A ticket opens that one file only, for 6 h.

**People using a device** (owner/co-owner unless noted):
- `GET /api/link/status` → `{me:{id,name,films,shows,free}, peers:[{id,name,status: active|pending-out, online, via: lan|tailscale|internet|offline, films, shows, free, grants:{users:[..]}}], requests:[...], nearby:[{id,name}], settings, activity}`
- `POST /api/link/code` → `{code:"482 913", expires, link:"nimbus://link?...", qr:"<svg…>"}` (10 min, single use)
- `POST /api/link/join {code}` (6 digits, or the pasted link) — finds the other device on the network by itself
- `POST /api/link/connect {id}` (a `nearby` device) → waits for `POST /api/link/approve {id}` on the other device; `decline`, `remove {id}`
- `POST /api/link/settings {hideOffline?, noDownloads?, defaultTarget?}`
- Sharing (what THIS device gives out): `GET /api/link/sharing`; `POST /api/link/sharing {scope: "all"|deviceId, add|remove: titleId|"root:<folderId>", mode: "all"|"only", reset}`.
  Left-out titles never reach the other device's index and their files / tickets answer 403.
- Hide (any signed-in person, their own view): `POST /api/link/hide {id|peer, everyone?}`, `POST /api/link/unhide {id|peer|all, everyone?}`, `GET /api/link/hidden`.
- Saving downloads onto another device: `POST /api/link/grant {id, users:[names]}` on the receiving device (named people
  only; linked people can never delete or change files). `GET /api/link/targets` → `{targets:[{id:"local"|deviceId,name,here,free}], default}`;
  `POST /api/link/send {target, magnet | grab (Prowlarr result id), title}`.

**Between devices** (header `X-Nimbus-Link: <fromId>.<unix time>.<nonce>.<HMAC-SHA256(secret, "req|METHOD|path?query|time|nonce")>`):
`GET /api/link/hello`, `GET /api/link/library?etag=`, `GET /api/link/target`, `POST /api/link/grab`, `POST /api/link/unlink`,
plus the media/subtitle/thumbnail/marker/bars/conversion paths above. Anything else → 403. Unsigned: `GET /api/link/info`,
`POST /api/link/claim` (needs a live code), `POST /api/link/request` (home network only; waits for approval).
Only direct links are merged: a device's index never contains what it got from its own linked devices.

## Diagnostics (diag.py)
- `GET /api/status` now also returns `build`: 16 hex characters, SHA-256 over the server's `*.py` as loaded. `run.json` has it too.
  The Mac app computes the same hash over its bundled files and replaces any running server whose `build` differs;
  a server started by the app also exits by itself when its files change on disk (an update). The web page shows
  "Nimbus is restarting its server…" and reloads when it meets a server without `build`.
- `GET /api/selfcheck` (this computer, owner/co-owner): `{build, stale, python, os, tls{library,libressl,tls13,minimumVersion},
  features{scrypt,pbkdf2,sendfile}, openssl{path,version}, tools{…}, ffmpeg, ffprobe, dataDir, log, recentErrors[], problems[]}`.
- Unexpected errors answer 500 `{error: plain words, details: "Type: message", ref: "E12345"}` (internet callers get no details);
  the traceback is in `DATA/logs/server.log` (rotated, tokens removed). Passwords: scrypt, or `pbkdf2-sha256` where Python has no scrypt.
- Tests that must pass on the Mac's own Python: `server/tests/run_all.sh` (`--shim` imitates it on Linux). CI: `test-server.yml`.

## Staying connected (what a signed-in device can rely on) + presence
Checked by `resilience_test.py` (kill -9, restart, new port, backup restore) against this server.

**The contract for client apps (Mac client mode, Android, TV):**
- **A device token never expires by itself.** It stops working only when that device is removed (`DELETE /api/devices/<id>`,
  Sign out, "Not me"), its account is deleted, or the server's accounts are wiped. It survives: the server being killed
  or restarted, the app being updated, the Mac sleeping, the server's address or port changing, switching between Wi-Fi,
  mobile data and Tailscale, and restoring a backup that includes accounts on the same machine.
  `accounts.json` is written atomically (temp file + rename) with a `.bak` copy, so a crash can't leave it half written.
- **Recognise the server by `server.id`, not by address.** Keep every address from `server.urls` (LAN → direct → Tailscale;
  plus `server.p2p` on the Rust server). `GET /api/ping` → `{id}` needs no sign-in: probe each address, accept the first
  whose id matches, and pin `server.fingerprint` for https. Re-probe on network change and when a request fails.
- **Server unreachable ≠ signed out.** On a connection error or timeout keep the token, the cached library, queued sync
  changes and offline downloads; show "Can't reach <name>" and retry with backoff (2 s, 4 s, 8 s … up to 60 s, and at
  once on a network change or when the app comes to the front). Only a **401** from the server itself means the device
  was removed: then drop the token and ask to sign in again (keep offline downloads until the user chooses).
- **Sync continues where it stopped.** Cursors stay valid across restarts; `reset: true` on a pull only appears when the
  server's data was replaced (a restore that changed the profile's state, or history older than the compaction point).
  Pushes are idempotent by change `id`, so replay the whole queue after an outage.
- **Away from home** a device reaches the server only if Remote access is on (Tailscale, port forwarding, or p2p on the
  Rust server). With "home Wi-Fi only" the device stays signed in while away and reconnects when it is back.
- The server must be running: the Mac app offers "Open at login" + "Keep sharing when the window is closed" during setup
  (see `app/BRIDGE.md`), and holds the device awake only when the "Keep this device awake" rule says so (below).

**Presence** (`presence.py`, memory only, empty after a restart):
- `GET /api/presence` (owner / co-owner, or this computer) → `{devices:[{name, user, platform, via: lan|tailscale|public,
  idle: seconds, streaming: bool, activity: ""|"stream"|"download"}], connected, streaming, converting, busy,
  reach: none|lan|internet, mode, accounts, summary: "Sharing · 2 devices connected · 1 watching"}`.
  "Connected" = a signed-in device (or, before accounts, a non-local address) that made a request in the last 5 minutes;
  "streaming" = asked for video bytes (`/media/`, `/linked/`, `/api/stream/<id>/…`) in the last 75 s.
  A client that is downloading for offline can send the header `X-Nimbus-Download: 1` on its `/media/` requests so the
  owner sees "downloading" instead of "watching".

**Keep this device awake** (`awake.py`; the same rule on every platform that can run a library):
- The person picks one of four modes in Settings → Account → "Keep this device awake" (`static/awake.js`):
  `never` (Nimbus doesn't control sleep), `big` (DEFAULT: only while other devices still have more than `thresholdGb`
  left to fetch from this one; default 30, range 1–500), `active` (while someone is watching or downloading, or a
  conversion is running), `always` (whenever sharing is on). Stored in `config.json` as `awake: {mode, thresholdGb}`.
- `GET /api/awake` (this computer only, 403 elsewhere) → `{hold: bool, reason, line: "Staying awake: sending 42 GB to
  Pixel Fold" | "", bytesRemaining, mode, thresholdGb, transfers, watching, converting, released}`.
  `POST /api/awake/settings {mode?, thresholdGb?}` (this computer, owner/admin) → the same object; 400 on bad values.
  `POST /api/awake/release` (this computer) = "Let it sleep": no hold until the current transfers are over.
- The app around the server polls `/api/awake` every 20 s and holds a SYSTEM sleep lock (never the display) while
  `hold` is true: Mac `ProcessInfo.beginActivity(.idleSystemSleepDisabled)` (`AlwaysOn.swift`), Windows
  `SetThreadExecutionState`, Linux `systemd-inhibit --what=sleep` (`desktop/src-tauri/src/awake.rs`).
- What counts: `/media/…` and `/linked/…` requests from another device in the last 75 s. With `X-Nimbus-Download: 1`
  the request is a download and what is left of that file (size − Range start) is added up per device; without it the
  device is "watching" (counts for `active`, never as bytes). A client with a download QUEUE should also send
  `X-Nimbus-Download-Remaining: <bytes left in the whole queue>` on each request — the server otherwise only sees
  the file that is open, so a 60 GB season would look like one 5 GB episode. Uploads to `/api/upload*` count their
  Content-Length; running conversions count for `active`.
- Honest limits (shown in the UI): a device that is asleep or off can't share; a laptop with its lid closed sleeps
  whatever is chosen unless it is on power with an external display.
- **Android (when a phone shares a library; no code yet):** the foreground service below takes a `PARTIAL_WAKE_LOCK`
  plus a `WifiManager.WifiLock` (high-perf) exactly while `hold` is true and releases both otherwise; the ongoing
  notification shows `line` with a "Let it sleep" action (→ `/api/awake/release`); `never` = no locks ever; Doze
  still applies when no lock is held, which is the intended "it sleeps like normal". TV boxes are always powered:
  no locks needed, the setting is hidden there.
- **Android as a CLIENT (now):** send `X-Nimbus-Download: 1` and `X-Nimbus-Download-Remaining` on offline-download
  requests so the serving device knows when a big transfer is running.

**A phone or TV box as the device that shares (future, no code yet).** The same contract needs, on Android:
a foreground service with an ongoing notification ("Nimbus is sharing — 1 device connected", with Stop) holding the
embedded server (the Rust core) and a partial wake lock + Wi-Fi lock ONLY while `/api/awake` says `hold`; `RECEIVE_BOOT_COMPLETED`
to start it after a reboot when the user ticked "Start sharing when the phone starts"; a battery-optimisation exemption
request explained in plain words; "Only share while charging / on Wi-Fi" switches; and the same `/api/presence` data for
its notification. TV boxes: same service, default "Don't store downloads here", no wake locks needed (always powered).

## Linked devices: round 2 (linked.py, linkpake.py)

- **Linking never sends the key in the clear.** `POST /api/link/claim` is two steps (SPAKE2 over the RFC 3526
  2048-bit group, standard library only): `{v:2, peer, x}` → `{v:2, peer, y, hid, enc, tag, mac}`, then
  `{v:2, hid, mac}` → `{ok}`. One open code at a time; every step 1 counts as a try (5 per code).
  `POST /api/link/request` (Link click on the home network) is `{v:2, peer, x}` → `{v:2, peer, status, y}`:
  plain Diffie-Hellman, so both owners are shown the same 4-digit `check` number (`peers[].check`,
  `requests[].check` in `/api/link/status`) unless someone is tampering in between. Old-style bodies get
  `400 {update:true}`.
- **Re-keying:** `POST /api/link/rekey {id}` (owner) and automatically every 30 days. The previous key is honoured
  for 7 hours (open tickets, a lost answer). Signed peer route: `POST /api/link/rekey {x}` → `{y, mac}`.
- **Threat model, honestly:** a listener on the network learns nothing that lets them sign requests. Someone who can
  alter traffic gets a handful of guesses at a 6-digit code, or is caught by the check number. Plain-HTTP traffic
  between devices on the home network is signed, not encrypted (titles and video are visible on that network).
- **Parental controls** apply to `/linked/<device>/media|subs/...`, `/linked/<device>/api/thumb?...`, forwarded
  calls (`/api/mediainfo?id=linked:...`), `POST /api/stream/start {video: "linked:..."}` and
  `GET /api/link/play` (no ticket for a title the profile can't open). Unknown linked paths fail closed.
- **Versions share one watch position.** Progress stays keyed by video path (sync keys unchanged); the page writes
  an update to every version's path of that film and reads the newest. Clients that keep their own state (Android)
  should do the same: write `progress/<path>` for each `versions[].videoPath`, read the newest by `at`.
- **Player:** the play message to the Mac app carries `versions: [{path, label, selected}]`; the app asks the page
  to switch with `NimbusLinked.playVersion(titleId, path)`. The web player's Quality menu has a "Version" section
  above "Convert to".
- `GET /api/link/selftest` (owner): `{ok, checks: [{key, ok, title, fix}]}` for "Can't see your other device?".
- `GET /api/link/hidden` + `POST /api/link/unhide` are for every signed-in person (Account page → Hidden from my library).

## Profile PINs, trusted devices, device limits (limits.py)
All under `/api/limits/*` (JSON, signed-in user or this computer; nothing here needs `?p=`). "Admin-level" = owner or the
role just under it (coowner today, "admin" after perm2's 3-role migration). Device key = the signed-in device, or
"this computer" (local).
Two different PINs exist — don't mix them up in UI:
- **Profile PIN** (this module): needed to OPEN a profile on a device. Any profile may have one. 4–8 digits.
- Parental **exit PIN** (parental.py, unchanged): needed to LEAVE a restricted / kids profile.

Enforcement (server-side, every request): a request naming a profile (`?p=` or `X-Nimbus-Profile`) is refused unless
this device has that profile open, when the profile has a PIN or needs one. Refusals are `403` with
`{error, pin: "required" | "setup-required", profile}`; device-limit refusals carry `{error, limit: "profile" | "update" | "settings" | "kids"}`
or `{profile: "choose"}` (a limited device that hasn't opened a profile yet). Trusted devices skip PIN prompts.
- `GET  /api/limits/state` -> `{device: {id|null, local, trusted, limits: {allowedProfiles: [pid]|null, noUpdate, noSettings, kidsDevice}},
  profiles: [{id, name, kids, hasPin, pinRequired, needsSetup, open, allowed}], current: pid|null,
  settings: {requirePinForAdmins}, canSetLimits: bool}`  (profiles = the caller's own, `allowed:false` ones are hidden by device limits)
- `POST /api/limits/open {profile, pin?}` -> `{ok, profile, expires}` (grant lasts 12 h, per device; also becomes the device's current profile).
  Errors: `403 {pin:"required"}` (no/empty pin sent), `403 {pin:"wrong", triesLeft}`, `429 {retryAfter}` (5 wrong / 5 min per device+profile),
  `403 {pin:"setup-required"}` (admin-level account's profile without a PIN, opened on a device that isn't trusted / this computer),
  `403 {limit:"profile"|"kids"}`.
- `POST /api/limits/close {profile?}` -> `{ok}` (lock again on this device; no profile = all).
- `POST /api/limits/pin {profile, pin, currentPin?, password?}` set / change (own profile). Needs `currentPin` when one exists, else the
  account `password`; this computer may set a FIRST pin without either. `pin: ""` or `null` removes it (same proof needed;
  refused `409 {pin:"required-for-admins"}` for admin-level accounts while `requirePinForAdmins` is on). Setting a PIN opens the profile on this device.
- `POST /api/limits/pin/reset {profile, password?}` forgot it: the account holder with their account `password` (own profile), or an
  admin-level user for any profile of a strictly lower-ranked account (no password). Removes the PIN.
- `POST /api/limits/trust {device?, trusted}` "this is my personal device — don't ask here". Only from an already-trusted device or this
  computer; target = one of the caller's own devices (`device` omitted = this computer itself, only from this computer).
- `GET  /api/limits/devices` -> `{devices: [{id, userId, userName, name, platform, lastSeen, trusted, limited, limits}]}` (admin-level: every device; others: their own).
- `POST /api/limits/device {device, allowedProfiles?: [pid]|null, noUpdate?, noSettings?, kidsDevice?}` admin-level ONLY, never from a device that
  itself has limits. `allowedProfiles` must be profiles of the device's account. Effective rights = account rights ∩ device limits:
  `noUpdate` -> can_manage / can_delete / Prowlarr all false on that device; `noSettings` -> no server settings, users, devices, passwords
  or limits changes from it; `kidsDevice` -> only kids profiles; a limited device must open a profile first and every request is then
  treated as that profile (parental limits apply).
- `GET /api/limits/settings` -> `{requirePinForAdmins}`; `POST /api/limits/settings {requirePinForAdmins, password, iUnderstand: true}`
  (admin-level, not from a limited device; turning it off needs the account password AND `iUnderstand:true`; written to the activity log).
- Rollout: devices that were already signed in when this feature first ran are marked trusted automatically (nobody gets locked out by
  the update). Devices paired afterwards are not. Old clients that don't know `pin:"setup-required"` just see the 403 `error` text.
- **Clients that implement this flow MUST send `X-Nimbus-Caps: pins` on every request.** Without it the server does not answer
  `setup-required` (older apps keep working until a PIN is actually set; a set PIN is enforced for every client). The owner can force
  it for all clients with `POST /api/limits/settings {strictPinSetup: true}`. `GET /api/limits/settings` returns both switches.
- Rights on limited devices: other modules ask `limits.device_allows(handler, "update" | "settings")`; every `accounts.can_*()` is
  already wrapped (can_admin -> settings, the rest -> update), so new granular checks named `can_*` in accounts.py are covered
  automatically - anything else must call device_allows itself.
- `/api/devices` items also carry `trusted`, `limited`, `limits`.
- UI flow for clients: after sign-in call `GET /api/limits/state`; when picking a profile call `POST /api/limits/open`; on `pin:"required"`
  show the PIN pad; on `setup-required` show "Set a PIN for this profile" (POST /api/limits/pin with the account password). Any other
  endpoint answering `403 {pin:…}` means the 12 h grant ran out: prompt and retry.
- Data: `DATA/limits.json` (0600). Activity kind `security` records PIN / limit / rule changes. Tests: `qa-pins/pins_test.py`, `unit_test.py`.

## Web UI: roles, Settings groups, motion (webpolish)
- The page reads `canManage` / `canAdmin` / `canDelete` from `GET /api/library` (body classes `can-manage`, `can-admin`,
  `can-delete`). Settings is open to every signed-in person: server cards (keys, matching, folders, remote access,
  backups, encoding, stream limits, the Prowlarr connection, linked devices, People) need `canAdmin`; everyone gets
  Account, Devices, Appearance, Recommendations, Lists and audio language. Library needs `canManage`; folder
  add / remove / rescan and Shrink need `canAdmin`; bulk delete needs `canDelete`; Show in Finder only on the server.
- Settings cards are grouped (`static/setnav.js`): `account`, `devices`, `library`, `playback`, `appearance`,
  `advanced`. Deep link: `#/settings?tab=<group>` (`?section=vpn|prowlarr` still jumps to that card). A new card is
  filed by `groupOf()` there (default: Library); nothing is hidden, so `#yourCard` stays on the page.
- Requests: `POST /api/requests` answers `403 "Not available for this profile."` when the account's / profile's
  parental limits don't allow the title (`titlerequests.init(allowed=…)` → `parental.ref_allowed`). Each ask is
  logged to the activity log as kind `request` (`id` = `movie:<tmdb>` / `show:<tmdb>`, `detail` = seasons).
- Motion (`static/motion.css`, `motion.js`): 150 / 220 / 300 ms, transform + opacity only. `html[data-motion]` is
  `full` | `subtle` | `off` (Settings → Appearance → Animations; `localStorage["nimbus.motion"]`; `off` by default
  when the system asks for reduced motion). Entrance animations must use `animation-fill-mode: backwards`, never
  `both` / `forwards`: a kept transform on `#app` turns every `position: fixed` child into page-relative.
  Sheets listed in `SHEETS` (motion.js) get focus on open, a Tab trap and focus back on close; corner notices
  (`.sec-toast`, `.acct-nudge`) move to a free corner instead of covering primary buttons or the focused field.

## Profiles on devices, hand-off codes, roaming profiles (handoff.py)

Needs accounts (409 before an owner exists). All calls need sign-in. State lives in `DATA/handoff.json`.

**Which profiles a device may use.** Every device is `all` (its account's profiles plus any it was given; the default) or
`listed` (only the listed profiles, which may belong to another account - a family TV, a phone given the Family profile).
`GET /api/profiles` answers exactly that set (`given: true` marks a profile that isn't the account's own) and every `?p=` and
`X-Nimbus-Profile` is checked against it. A given profile can be used (state, sync, play) but not renamed or deleted from
that device. A `listed` device can't create profiles unless its account has none yet (a new person's first device).
Only the top two ranks, or this computer, may change a device's set:

| Call | Answer |
|---|---|
| `GET /api/handoff/devices` | `{devices:[{id,name,platform,userId,userName,mode,profiles,extra}], newDevices}` |
| `POST /api/handoff/devices/<deviceId>` `{mode:"all"\|"listed", profiles:[pid]}` | the entry (`all` + profiles = extra profiles given to it) |
| `POST /api/handoff/settings` `{newDevices:"all"\|"ask"}` | with `ask`, devices signed in from now on start `listed` and empty |

**Default (since this change): `newDevices = "ask"`.** A device signed in or paired from now on starts with NO profiles and must be
given one (hand-off code approved by a device that has it, an owner/admin, or this computer). On first start after the update every
device that was already paired gets an explicit entry keeping exactly what it could use, so nothing changes for existing devices.
A device whose list already holds every profile of its account (a new person's first device holds all zero of them) may create a
profile; a device still waiting for one can't. This computer is unaffected. An owner/admin can choose `all` again in settings
(stored as an explicit choice); env `NIMBUS_NEW_DEVICES=all` sets the default for a fresh data folder. Clients that sign in and get
`profiles: []` should show "Add a profile to this device" / "Bring my profile" / (when allowed) "Create a new profile".
| `GET /api/handoff/me` | `{device:{id,mode}\|null, profiles:[…usable here], canApprove, canManage}` |

**Hand-off ("add my profile to this device").**
1. The new device: `POST /api/handoff/request` `{profile?: pid|uuid}` → `{id, code:"482 913", expires}`. Show the code. Poll
   `GET /api/handoff/request?id=` → `{status: pending|approved|denied|expired, profile?}`.
2. An approver: `GET /api/handoff/pending` → `{requests:[{id, deviceName, platform, userName, hint:"…13", profile?, expires}]}`
   (devices of the same account see their own account's requests; top two ranks and this computer see all), then
   `POST /api/handoff/approve` `{code, profile: pid}` - or `{id, profile?}` without typing the code for same-account approvers,
   top two ranks and this computer. `POST /api/handoff/deny` `{id}`.
3. Who may approve: a device that itself may use that profile (so a phone can add it to a TV; the server isn't needed), the
   top two ranks, or this computer. A requester can't approve its own request.
Codes: 6 digits, 5 minutes, single use, one live request per device; 5 wrong codes (server-wide) kill the live ones.

**Roaming ("Bring my profile").** The client carries the profile; servers never contact each other.
- Every profile has a stable `uuid` (in `/api/profiles`).
- `GET /api/profiles/export?p=<pid>` → `{bundle}`: `{v:1, kind:"nimbus-profile", uuid, name, color, face, kids,
  avatar:{ref}|{data:<base64>, type}, portable:[{k,v,t}], exported, source:{id,name}, sig}`.
- `POST /api/profiles/import` `{bundle, into?: pid}` (≤ 6 MB) → `{ok, profile, created, merged:{applied,superseded,rejected}}`.
  The profile is created under the caller's own account (10 at most); a profile with the same uuid in that account is merged
  into instead. The picture is checked and stored again; names are cleaned; only portable keys are taken; `kids` is never
  loosened; the receiving account's parental limits apply as to any profile. `sig` is checked only when a bundle returns to the
  server that made it.
- `GET /api/profiles/find?uuid=` → `{known, here, mine, canRequest, count}` for the onboarding question "is your profile
  already on this server?" (no names before approval). `canRequest` → use the hand-off flow above.
- Portable keys: `rating/*`, `like/*`, `pref/*`, `list/*`, `item/*`. Not portable: `progress/*`, `play/*` (file paths differ per
  server). `GET /api/sync?p=&since=&portable=1` returns only portable keys; `POST /api/sync` takes them as usual. To keep a
  roaming profile equal everywhere, a client pulls the portable view from each server it is signed in to and pushes what it
  got to the others (same merge rules: newest wins, list titles merge per title).

Onboarding for a new person (3 steps): sign in → "Bring my profile" (the app exports from a server it already has it on and
imports here) or "Create a profile" → on further devices, show the hand-off code and approve from a device that has it.
## Guests can't flood or overwrite shared things (guard.py)
Signed-in people who can't add to the server (members, guests) get limits; the owner, admins and this computer never do.
Writes (POST/PUT/PATCH/DELETE): 600 a minute per person, then **429** with a "try again in N seconds" error.
`/api/activity/log`: 30 a minute, and `kind: "add"` only from people who can add to the server (403 otherwise).
Request bodies over 8 MB: **413**. `/api/subs/autosync`: 6 a minute for guests. `/api/subs/offset` from a guest answers
`{ok, offset, saved: false}` and changes nothing (the saved timing is shared by everyone; the guest's player keeps its own).
Conversions: when every slot is busy, someone holding more than one gives up their least recently used one.
All answers carry `X-Content-Type-Options: nosniff`. `server/tests/test_redteam.py` checks all of this and sends
RT_N (default 10,000) random member requests, then asserts library files and everyone else's state are byte-identical.
