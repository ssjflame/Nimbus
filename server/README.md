# Nimbus — your own Netflix-style streaming site

Runs on your computer with Python only (no installs, no accounts).

## What's new in v0.1.0

- **Native Mac app** (`app/`): plays originals directly (MKV, HEVC, HDR, lossless TrueHD/DTS 7.1), menu-bar icon,
  one-click updates; your data lives in `~/Library/Application Support/Nimbus` (moved there automatically) so updates
  never touch your keys, profiles or progress. Esc never leaves full screen (⌃Esc does); the Mac stays awake while a
  video plays (not for trailers).
- **Player panel**: one tidy *Audio · Subtitles · Picture* panel — English first, other languages folded away, proper
  names ("Spanish (Latin America)"), Netflix-style subtitle placement, Nimbus/Original subtitle style, timing nudges.
  *Picture*: Fit / Zoom / Fill and display-only removal of black bars baked into the whole film (always revertible).
- **Audio languages**: anime starts in Japanese automatically, choices remembered per show, English subtitles turn on
  for foreign audio; Settings → Playback for your language order.
- **Compression (Shrink)**: per title or season — presets (Fine / Mid / Archive / Tidy tracks only / Custom), exact
  size/time/quality estimates before anything runs, unlimited queue on the *Encoding* page and in the menu bar,
  Background mode by default, chunked so nothing is lost if the Mac or Drive drops out, originals only binned after the
  new file is verified. Keeps English + the original language and English subtitles by default (Advanced to choose).
- **Lists**: as many named lists as you like (title + subtitle), "+" adds to any list, drag to reorder; a list only
  shows on Home if you turn on *Show on Home*.
- **Continue Watching**: stopping in the credits counts as watched; next episode takes its place; remove from the row
  or mark watched/unwatched.
- **Themes**: Profile menu → Appearance — 16 presets or any colour re-themes the whole app; Advanced for accent,
  background, panels, text and the Home glow. Rounded corners everywhere; a bigger, Netflix-style details window.
- **Skip Intro / Skip Recap / Next Episode**: worked out per season in the background (chapters → audio fingerprints →
  fallbacks), ready before you press play; the host can correct markers from the player.
- **Browsing**: Shows / Movies tabs, one combined genre list (incl. Psychological Thriller, Heist, Time Travel…), age
  rating, year/decade, length, language/country, score and status (Released / Coming soon / Ongoing / Ended) filters;
  "Coming 12 Dec" badges on unreleased titles; Coming Soon row; Top 10 + "New on Nimbus"; banner trailers mostly from
  what's popular with some of your own titles.
- **People pages**, real file-quality badges (4K, HDR10, Dolby Vision, Atmos, 7.1) and a Technical details panel.
- **Adding files**: the review popup asks once per show ("Sherlock · 26 episodes"), remembers your answers and skips
  obvious matches.
- **Artwork**: one stable picture per title (never downgrades), *Change artwork* picker, key art and fanart.tv thumbs,
  local picture cache, sharp hero with a multi-colour ambient glow.
- **Subtitles**: stricter matching and *Auto-sync to audio* (offset + frame-rate drift).
- **Backups**: Settings → Data → Export / Import (API keys optional), plus weekly automatic backups.
- Faster loading (keep-alive TMDB, stale-while-revalidate cache, gzip, lazy images), smoother 4K seeking and
  streaming-friendly Google Drive settings. Removed: browser-friendly copies (originals always play).

## Start it — one command
- **Mac:** double-click **`Nimbus.command`** (first time: right-click → Open). That's everything: it checks what's
  installed, connects Google Drive (if you've set up rclone), starts Nimbus and opens **http://localhost:8080**.
  Close the window (or press Ctrl+C) and it stops the server, takes Nimbus offline and disconnects Drive.
- **Even easier — type `nimbus` in Terminal:** run this once from the Nimbus folder:
  `./nimbus.sh --install` — then in any Terminal window:

  | Command | What it does |
  |---|---|
  | `nimbus` | start Nimbus (+ Google Drive if set up) |
  | `nimbus --host` | …and put it online (Tailscale Funnel) |
  | `nimbus --no-drive` | start without Google Drive |
  | `nimbus --lan` | also reachable from your phone/TV on the same Wi-Fi |
  | `nimbus stop` | stop everything (server, Funnel, Drive) |

  Want it online every time? Add `"auto_host": true` to `config.json`.
- Already running? Starting it again just opens your browser (and adds Drive to the running one) — no errors.
- **First time on a Mac:** if it says it "can't be opened because it is from an unidentified developer", right-click
  `Nimbus.command` → **Open** → **Open** (only needed once). If it says "permission denied", run once in Terminal from the
  Nimbus folder: `chmod +x *.command nimbus.sh`.
- **Something stuck?** `nimbus stop` (or double-click `stop-hosting.command`) stops the server, turns off the online link and
  disconnects Drive, even if the window that started them was closed oddly.
- **Windows:** double-click `start.bat`.
- The old `start.command` / `drive.command` / `host.command` / `drive-host.command` still work (they call `nimbus.sh`).

## Put it online (a real website)
1. Install **Tailscale** (free): https://tailscale.com/download/mac and sign in.
2. Run **`nimbus --host`** (or double-click `drive-host.command`). The first time, it shows a link to approve "Funnel" —
   open it and click approve.
3. It prints your permanent address, like `https://your-mac.tailXXXX.ts.net`. Send that to anyone.
- The site is online while that window is open and the Mac is awake (it keeps the Mac awake for you).
- Visitors can watch and make profiles; **only this Mac can add or edit titles**.
- Closed it weirdly? Run `nimbus stop` (or double-click `stop-hosting.command`).
- Later on a NAS: copy the whole folder over, run `python3 server.py` there, and point Tailscale at it the same way.

## Profiles
First visit asks "Who's watching?". Each profile (up to 8) has its own Continue Watching, My List, likes and Top 10, saved on the server in `data/`, so it follows you between devices.

## Add movies (pick whichever is easiest)
1. **In the site:** click **+ Add** (top right) → drag video files onto *Quick add*. Done.
2. **By hand:** copy files into `library/movies` (or `library/shows/<Show Name>/Season 1/`) and refresh the page.

Names like `Inception (2010).mp4` or `Inception.2010.1080p.mp4` become “Inception (2010)”.
Episodes need `S01E03` (or `1x03`) somewhere in the file name.

### Fill it with every film & show (TMDB)
Get a free API key at themoviedb.org (Settings → API) and paste it into the banner on the home page
(or **+ Add → Settings & Help**). Every page then fills with real titles, posters, trailers, cast and episodes.
- Titles you have a file for get a green ▶ badge and play. Everything else you can browse, add to My List, and open.
- On any title, **Add your file** uploads your copy and links it, and the **pencil** lets you edit its details and artwork.
- The **Everything / In my library** switch at the top of each page filters to just your files.
- TMDB answers are cached in `data/tmdb_cache` so browsing stays fast.

### Browsing
- **View more ›** on any row opens the whole list as a grid that keeps loading as you scroll. Back returns you to where you were.
- **Filters** on every tab combine: Downloaded / Not downloaded, Films / Series, **Genres** (tap once to include ✓, twice to exclude ✕), **Franchise** (Marvel, DC, Star Wars, Harry Potter…) and Sort.
- **Continue Watching** remembers each profile's position to the second, and moves on to the next episode when one finishes.

### Search Prowlarr from a movie or show
On the computer running Nimbus, open **Settings → Prowlarr**. Enter the server URL (default
`http://localhost:9696`) and your API key from **Prowlarr → Settings → General**, then choose **Test & save**.
Open a movie or show and choose **⋯ → Search Prowlarr**.
Under **Default search indexers**, choose which indexers Nimbus queries. Use the search panel's **Search indexer**
picker to search a different indexer for that title.
Prowlarr must be running and have at least one searchable indexer. Nimbus saves the key in its server config.

Nimbus starts with the TMDB title, or the library title if TMDB is unavailable. You can edit the search and
target a season or episode. Use the filters to narrow the returned results by resolution, source, video codec,
HDR, audio, language tag, remux, indexer, protocol, size, and seeders. Media tags come from the release name.
A result can link to its details page or open a magnet link in your torrent app when Prowlarr supplies one.

### Subtitles from the internet (optional)
In **+ Add → Settings & Help → Subtitles**, paste a free **OpenSubtitles** key (opensubtitles.com → API consumers)
and/or a free **SubDL** key (subdl.com → account → API). Then in the player, open 💬 → **Find subtitles online**,
pick a language and click a result — it's saved next to the video for next time.
- OpenSubtitles allows 5 downloads/day without an account, 20/day if you add your free username & password.
- Tick **Automatically download subtitles** to fetch your first language whenever you play something without any.
- Finding/downloading subtitles only works on the computer running Nimbus (visitors just watch).
- Results marked **✓ Synced to your file** were timed against your exact video file (matched by its fingerprint), so they line up.
- Still off? 💬 → **⏱ Timing** (or press **[** / **]** while watching) nudges them earlier/later; the fix is saved for that file.
- 💬 → **Aa Appearance**: size, colour, background (none / behind text / full box), opacity, font, outline/shadow and position. Saved per profile.

### Auto-match & tidy (needs the TMDB key)
Add files any way you like (Quick add, the show uploader, or by copying them into `library/`) - Nimbus works out
what each one is from its messy file name (`The.Matrix.1999.1080p.BluRay.x264-SPARKS.mkv`), finds it on TMDB and,
when it's sure, renames and files it: `movies/The Matrix (1999)/The Matrix (1999).mkv` or
`shows/Breaking Bad/Season 1/Breaking Bad - S01E01 - Pilot.mkv` (subtitles move with it).
Anything ambiguous (*Halloween* – which one?) waits in **Needs review**: a popup shows the likely matches, a search
box, *Keep as is* and *Skip*. **Add → Library → ✨ Match & tidy library** previews renames for what's already there,
and **↩ Undo last tidy** puts things back. Turn renaming off or change how sure it must be in Settings.

### Optional extras
- **Your own artwork:** `poster.jpg` (tall), `backdrop.jpg` (wide), `logo.png` in the movie's folder — or use **Library → Edit**.
- **Subtitles:** `Movie Name.en.srt` (or `.vtt`) next to the video.
- **Banner:** tick “Feature on the home banner” in Edit.
- **Skip Intro button:** set the intro start/end seconds in Edit.
- **Rename the site:** change `BRAND` at the top of `static/app.js` and in `server.py` (plus the `<title>` in `static/index.html`).

## Play MKV, AVI, HEVC, AC3/DTS… (install ffmpeg once)
Open Terminal and run `brew install ffmpeg`, then restart Nimbus. After that:
- MP4/M4V/WebM still play directly. Everything else is repackaged on the fly while you watch:
  video is copied untouched when the browser can show it (cheap), audio becomes AAC when needed,
  and only video the browser can't decode is re-encoded (hardware-accelerated on Apple-silicon Macs).
- Seeking, resume-to-the-second and the full running time all work like a normal file.
- 💬 → **🔊 Audio** switches between audio tracks (your choice of language is remembered per profile).
- Subtitles built into MKV files show up in the 💬 menu automatically.
- Episode/film pictures are taken from the files themselves (and from TMDB for linked shows).
- In the native **Nimbus app** every file plays in its original form (MKV, HEVC, HDR, TrueHD/DTS) — no copies are
  ever made. If an old `Film.mp4` sits next to `Film.mkv`, Nimbus plays the original and lists the other as a copy.

## Which files play?
MP4 (H.264 + AAC) plays everywhere. WebM works in Chrome/Firefox/Edge. MKV only in Chrome/Edge and only with H.264 video + AAC audio. To convert:

    ffmpeg -i "input.mkv" -c:v libx264 -crf 20 -c:a aac "output.mp4"

(or HandBrake → “Fast 1080p30”).

Watch progress, My List and likes are saved in your browser.

## Library folders (play from anywhere on your Mac)
**+ Add → Settings & Help → Library folders → Add folder**, pick a folder (Downloads, an external drive, your
Google Drive mount…), and tell Nimbus what's in it: **A mix** (it works out films vs shows - great for Downloads
full of torrent folders), **Films**, or **TV shows**. Files play straight from where they are.
- Every title shows which folder it comes from (a small chip in the details, the hover preview and Manage → Library, with the full path, **Copy** and **Show in Finder**). A title that's in two folders shows twice, so you always know which copy you're playing. Within one folder, season packs and loose episodes of the same show are grouped into one show.
- Click the pencil on any title (or **Edit** in Manage → Library) to edit it. For shows, the **Episodes** tab lets you change season/episode numbers (move an episode to another season), titles, descriptions and pictures, fetch episode info from TMDB, hide an episode (**Remove from Nimbus** never deletes the file) and optionally rename the files to match – only in the built-in library or folders with “Tidy & rename files here” on.
- **Tidy & rename files here** (per folder): off = files are never touched (Nimbus still recognises them on TMDB and keeps
  that in its own `data/` folder); on = renamed & filed like your library, undoable from Manage → Library.
- Partial downloads (`.!qB`, `.part`, `.crdownload`), sample files and macOS `._` files are ignored.
- A folder that isn't there right now (drive unplugged, Drive not mounted) shows **Not connected** and simply comes back later.
- macOS may ask to let Terminal access Downloads/Desktop/Documents the first time - click **Allow** (or System Settings →
  Privacy & Security → Files and Folders → Terminal).
- On the **+ Add** page, "Save new files to" picks which folder uploads go into.

## Google Drive (rclone)
Nimbus can also play from your Google Drive: rclone connects Drive as a folder and keeps a local cache, so seeking is quick
and anything you've watched recently is instant. With `nimbus` your Drive's `Nimbus` folder shows up as an extra
library folder called **Google Drive**, right next to your local films.

**One-time setup (Terminal):**
1. Install FUSE-T (lets rclone show Drive as a folder, no system changes needed):
   `brew install --cask macos-fuse-t/homebrew-cask/fuse-t`
2. Install rclone from rclone.org (Homebrew's rclone can't mount drives):
   `sudo -v ; curl https://rclone.org/install.sh | sudo bash`
3. Connect your Drive: `rclone config` → `n` (new) → name it `gdrive` → storage: `drive` → paste your own client id/secret
   (see below) → scope `1` (full access) → Enter through the rest → "Use web browser to authenticate?" `y` → sign in → `q`.
4. Make the folders: `rclone mkdir gdrive:Nimbus/movies` and `rclone mkdir gdrive:Nimbus/shows`.
5. Upload with rclone (much more reliable than dragging into the mounted folder in Finder):
   `rclone copy ~/Downloads/SomeShow "gdrive:Nimbus/shows/SomeShow" -P`

**Every time:** just run `nimbus` (or double-click `Nimbus.command`; `nimbus --host` to also put it online). It mounts
Drive at `~/NimbusDrive`, adds `~/NimbusDrive/Nimbus` as the "Google Drive" library folder, and unmounts when you close it.
Started without it, Nimbus still works - the Google Drive folder just shows as Not connected.

**Tuning & disk use:** rclone keeps what you watch in a local cache (`~/.cache/nimbus-rclone`) so seeking around a
film you've started doesn't download it again, and it reads up to 2 GB ahead while you watch. The cache may grow to
**100 GB** by default and keeps files for 2 weeks (oldest dropped first when it's full). Change it with
`"drive_cache_gb": 50` in `config.json` or `NIMBUS_CACHE_GB=50 nimbus`; make sure your Mac has that much free space.
Different remote/folder names: `NIMBUS_REMOTE=mydrive NIMBUS_DRIVE_FOLDER=Films nimbus`.

**Your own client ID (needed - rclone's shared one is being retired):** Google Cloud Console → new project → enable the
Google Drive API → Google Auth Platform: app name, support email, Audience *External*, add yourself as a test user, add the
`.../auth/drive` scope → Create OAuth client (*Desktop app*) → copy the ID & secret into `rclone config` (edit the remote,
replace the token). To publish the app (so the login doesn't expire weekly) Google wants a home page + privacy policy URL on
a domain you own - a free GitHub Pages site (`yourname.github.io`) works.
