# Nimbus for Android — design spec (v1, for review)

Mockups: `sheets/sheet_phone_1..4.png`, `sheet_foldable.png`, `sheet_tablet_tv.png`. Regenerate with `python3 mock/build.py <outdir>`
(static HTML → PNG; artwork and titles are invented placeholders). Implement in Kotlin + Jetpack Compose, Material 3, dark only.

## Principles (v1, after the owner's review)
- Clean and modern: almost no boxes or borders. Structure comes from spacing, type weight and small uppercase captions.
- Same Nimbus feel (dark navy, sky-to-violet accent, W5 wordmark), re-thought for touch. Every touch target is at least 48dp.
- One primary action per screen: white button = play / continue; gradient = request; red = destructive. Buttons are 50dp high with 12dp corners. Chips are outlined pills.
- Collections of titles are grids by default (3 columns on phones; user-settable 1-4): More like this, Search, My Lists, Ratings, Recently Added, on every form factor. Rows stay for Continue Watching, Trending and Top 10.
- Kids profiles look identical to normal ones. The only marker is a small gradient "kids" bubble next to the wordmark and the profile name. Colours change only if that profile's own theme is changed.

## Motion
- Welcome (three keyframes on sheet 1): 0.0s poster wall fades in and drifts slowly (columns move about 28dp over 20s, looping); 0.6s wordmark fades in and scales 0.92 to 1.0 (400ms, decelerate); 1.2s tagline fades in (300ms) and the two buttons rise 24dp while fading in (350ms, spring, 60ms stagger).
- Top bar: transparent over the hero, cross-fades to solid bg after 80dp of scroll; the chips collapse away on scroll.
- Shared-element transition from a tile to its details backdrop. Sheets slide up over a scrim. Respect Animations: Reduced/Off in Advanced.

## Navigation map
- First run: Welcome -> Connect (scan QR | 6-digit code | found nearby | address) -> Sign in / Invite -> Who's watching.
- Who's watching: max 10 profiles, 3 per row centred, 92dp rounded-square avatars, name underneath, lock icon for PIN, "kids" bubble; Edit and Manage profiles.
- Avatars: our own flat character set (animals, characters, things; see sheet 1) in many colours, plus Upload a photo.
- Top bar: small wordmark left; Cast and Search right; on Home, outlined chips Shows / Films / Categories under it.
- Bottom bar: Home, Search, My Lists, Downloads, You (profile avatar). Thin, blurred, no pill indicator. Two options are drawn for the owner to pick: A = icons + tiny labels, active is white; B = icons only, active is white with an accent dot.
- Home: full-bleed hero -> Continue Watching for <profile> -> Recently Added (3-col grid block) -> Trending row -> Top 10 row -> more grid blocks and rows alternating.
- Show details: full-bleed backdrop -> title logo -> one meta line -> wide Play/Resume -> wide Download -> synopsis -> icon row (My List, Rate, Share) -> Episodes (season picker, new-episodes line, per-episode download).
- Film details: same head, then Your rating (1-10 strip, TMDB beside it), Collection (Previous / Next), More like this (grid).
- Not on the server: the primary button becomes Request this show/film (gradient) plus "Tell me when it's added"; the request sheet picks seasons and an optional note.
- Search: field + chips (All, On the server, Films, Shows, People). Results are a grid; people appear only under the People chip. Tiles not on the server carry a REQUEST badge.
- You: large avatar header (name, account and role, Switch profile, Edit), then a plain grouped list: Your stuff (Ratings, Requests), This phone (Downloads, Appearance, Devices), Account (Parental controls, Account).
- Appearance: theme presets, accent, grid columns (1-4, live preview), card style, corners -> Advanced (searchable list of every setting: Home rows and order, hero, tiles, badges, text size, font, animations, haptics, bottom bar style and tabs).
- Player: gestures (double-tap 10s, drag to seek, left edge brightness, right edge volume, pinch Fit/Zoom/Fill, lock). Subtitles sheet: file tracks first, Download subtitles, Size, Position, File's own / Nimbus style.
- Subtitle size per screen at "Medium" (scales with the Size slider; always inside the picture, 6% above its bottom edge, lifted above controls when they show): phone portrait 15sp, phone landscape 19sp, unfolded 17sp, tabletop 20sp (top half only), tablet 22sp, TV 24sp.
- Downloads: thin storage bar, Select -> bottom bar "N selected, size, Delete" -> sheet lists items, says "this phone only", type "I am sure".
- Requests (under You): Mine / Everyone's, one status line per item, Request a title.

## Window size classes
| Class | Width | Layout |
|---|---|---|
| Compact | < 600dp (phones, fold cover screen) | bottom nav, single pane, 3-col poster grids, landscape tiles 148×84 / 200×112dp |
| Medium | 600–839dp (unfolded foldable portrait, small tablets) | bottom bar (same as phones), single pane, details full screen in one column, player with 320dp episodes panel |
| Expanded | ≥ 840dp (tablets landscape, unfolded landscape) | bottom bar, hero 16:9 capped at 48% of the window height, rows show 5–10 tiles, one-column details |
| TV (leanback) | 960×540dp | no touch; left icon rail, focus = white 4dp outline + 1.06 scale, D-pad order left→right/top→bottom, Back closes overlays |
- Foldables: use Jetpack WindowManager. Fold/unfold keeps playback position and screen state (no restart). Half-opened horizontal hinge (tabletop) → video on top half, controls on bottom half; never put content across the hinge.

## Tokens
- Colours: bg #0C0F14, surface1 #151920, surface2 #1D222B, surface3 #2A303B, hairline 7% white (rare), text #FFFFFF, body-muted #C9CFD9, muted #A4ACB9, dim #6F7785, accent #5AB8FF, accent2 #8F8CFF (gradient 135 deg), danger #E5484D, ok #4CD98A, age badge #F5A623. Follow the profile's synced Nimbus theme (accent/accent2/bg).
- Type (sp): H1 22-26/800 Montserrat (-0.025em); Section 16/700 Montserrat; Body 14/400 Roboto; Label 12.5/500; Caption 11/700 uppercase +0.1em; bottom-bar label 10/500. Title logos use the title's logo image when available.
- Shape (dp): artwork 8; hero full-bleed on phones, 18 on tablet/unfolded; sheets 22 top; buttons 12 (50 high; small 38/10); chips 32 high pill; fields 56 high / 12; avatars 18% radius.
- Spacing: screen gutter 18; section gap 26; tile gap 8; list row min height 58; bottom bar 56 + gesture inset.
- TV: focus = 3dp white outline, 3dp offset, scale 1.05. Details has tabs Episodes / More like this / Details; More like this is a 6-column grid with the Collection (Previous / Next) beside it; the action buttons are one evenly spaced row (Resume, My List, Rate, Request more).

## Components
Scaffold (edge-to-edge), TopBar (transparent to solid), BottomBar A/B, NavRail, Chip, ArtTile (poster/wide; badges NEW, REQUEST, RECOMMENDED, star, rating, progress), TitleGrid (1-4 cols), Row, Hero, EpisodeRow, RatingStrip 1-10, CollectionCards, CodeBoxes, QR scanner, AvatarPicker, ConfirmSheet (type-to-confirm), RequestSheet, PlayerControls, SegmentedControl, SettingsList.

## Open questions for the owner
1. Bottom bar A (icons + labels) or B (icons + dot)?
2. Is the avatar style right (flat friendly characters)? More or different characters?
3. Home mix: grid block after Continue Watching, then rows. Right balance?
4. TV: Android TV / Google TV / Fire TV come from this app; Samsung/LG would be a separate web app later.

## v2 decisions (owner, after the v1 sheets) — the app follows these; real renders live on the `ci/android-screenshots` branch
- Avatars: the same faces as the desktop/web app (`AV_COLORS` × `AV_FACES` in server/static/app.js: white eyes and mouth on a gradient tile). Library avatars from `/api/avatars` and uploaded photos replace the drawing. The v1 character set is dropped.
- Home: hero → strip of outlined chips (centred on phones, left-aligned on wide windows, v4) (Shows / Films / On my server) under the hero's buttons → Continue Watching → Recently Added grid → rows and grid blocks. The top bar holds only the wordmark and the profile. Every row and grid block except Top 10 has "View more" on the title's baseline; it opens the full grid.
- Bottom bar: A (icons + labels) is the default, with no separator line (it fades in over the content). B (floating, icons only) stays as Appearance → Bottom bar.
- Player (see v4 for rotation and portrait): landscape on phones; tablets and unfolded foldables may rotate. Subtitles / Audio / Quality open as a narrow right-side panel (280dp). Episodes opens a 320dp right-side panel: season dropdown, then thumbnail, title, "E3 · 23 min", two-line synopsis, download icon; the current episode is highlighted.
- Wide film details (v4: one column, hero height capped): backdrop, title, meta, Play + Download side by side, synopsis, Collection (Previous / Next), a two-column credits block (Directed by / Cast / Genres / Language), then the More like this grid.
- Remote / keyboard in the player: left/right seek (faster while held), OK or Play/Pause toggles, up/down show the controls, Back closes a panel, then hides the controls, then leaves.


## Motion (v3)
One system, implemented in `ui/Motion.kt`. Quick and quiet: 150–300 ms, never bouncy, and everything stands still when
Settings → Advanced → Reduce motion is on.

| Token | Duration | Used for |
|---|---|---|
| `Motion.Fast` | 150 ms | press states, bottom-bar selection (icon + label colour glide, icon grows 8%) |
| `Motion.Base` | 220 ms | content arriving: fade + 28 px rise (`Appear`) on tab changes, sub-pages, details (40 px) |
| `Motion.Slow` | 300 ms | panels and sheets sliding in, storage bars filling (600 ms count-up) |

- Press: cards give 4% under the finger on a critically damped spring (`Modifier.pressScale`), no overshoot.
- Loading: placeholders get a soft light sweep (`Modifier.shimmer`), 1.2 s loop, instead of pulsing.
- Welcome: wordmark fades and scales in (1.1 s), copy and buttons rise 0.5 s later; the poster wall drifts very slowly.
- Not yet built: a true shared-element move from a card's artwork into the details backdrop (Compose `SharedTransitionLayout`);
  today details arrive with `Appear`.

## Sizing (v3)
Buttons are 50 dp high, 12 dp corners, 16 sp semibold labels and never wider than 360 dp (centred on wide phones and
unfolded screens). Onboarding pages are a 420 dp column from the top: back arrow + small wordmark, title, helper text,
inputs, actions. The six code boxes size themselves to the width (34–50 dp each, 8 dp gaps), so they fit a 360 dp phone.

## Nimbus on this device (standalone, v1)
Welcome offers **Set up Nimbus on this device** and **Connect to a device**. Standalone needs no computer:
- The user picks folders (system folder picker); `local/LocalLibrary` scans them and names films and episodes with
  `local/NameParser` (the essentials of the server's rules; unit-tested).
- An optional TMDB key (the user's own, kept on the device) adds posters, descriptions and episode names. Without one,
  cards show the file-name title over a frame taken from the video.
- Profiles, progress, ratings and lists live on the device (the same `SyncEngine` store, never synced).
- **The seam:** `local/LocalServer` answers the real Nimbus API on `127.0.0.1` (token-protected), so every screen, the image
  loader and the player are unchanged. The embedded Rust core (server-rs built for Android) will listen on that same
  loopback API instead of `LocalServer`/`LocalLibrary`, and bring linking, sharing this device's library and the catalogue.
- Storage: the setup page, Downloads and You → Library show free space, warn under 10 GB, and TV boxes default to
  "Don't store downloads on this device".
- You → Library on this device: folders, Scan again, TMDB key, storage, and "Connect to another device instead" (keeps
  everything; the first screen then offers "Open my library on this device").

## v4 decisions (owner, after testing on a foldable, Dec 2026)
- Connect: servers found on the Wi-Fi (`_nimbus._tcp`, TXT `id name v tls fp http` from server/remote.py) are tappable rows.
  Tap → resolve (Android 14+: `registerServiceInfoCallback`, all addresses; older: one `resolveService` at a time, retried)
  → `GET /api/ping` (id must match the TXT `id`) → the page becomes "Connect to <name>" with the code boxes. Pressed state,
  "Connecting…" + spinner on the row, plain-English error if it doesn't answer. The only server found is tried by itself.
- Navigation: the bottom bar is used on phones, cover screens, unfolded foldables and tablets alike. The left rail is for
  Android TV only. The page tree is identical at every window size, so fold / unfold / rotate keeps the tab, back stack,
  search query + results + scroll, Home scroll and filter, and details scroll. Details open over the page (which stays
  composed underneath). MainActivity and PlayerActivity handle size/orientation/density config changes (no recreation).
- Home on wide windows: hero is a 16:9-ish backdrop crop focused upper-centre, height min(16:9 of width, 48% of window
  height), clean bottom fade into the background plus a soft left shade; title and Play / My List left-aligned. The chips
  Shows / Films / On my server are left-aligned on the same edge as those buttons (centred only on phones).
- Details on every size are one column, like the web: backdrop → title, meta, buttons, description → episodes → Collection
  (only existing films, from the left: a lone sequel sits on the left) → credits (wide) → More like this grid underneath.
- Player: truly immersive (system bars hidden, swipe shows them briefly; cut-out used; screen kept on while playing;
  re-applied on focus, resume, rotation, fold/unfold and PiP). Follows auto-rotate on phones (landscape when auto-rotate
  is off). Held upright: the picture is 16:9 centred in the top third, play/seek sit on it, the seek bar and icon-only
  buttons sit under it, panels open as bottom sheets (max 55% height). Phone sizes: play 56dp, seek ±10 40dp, icons 24dp,
  title 15sp, time 12sp; tablets 64/46dp, TV 72/52dp. Panels 280dp (episodes 320dp) in landscape.
- Seek bar = the web player's: 4dp rounded track (white 25%), buffered part white 35%, played part accent gradient
  (Sky → Blue), white thumb with a 3dp accent ring (14dp, 20dp while dragging, track 6dp), time bubble above the thumb
  while dragging, time left on the right.
- Welcome: wordmark ≈ 62% of a phone's width (max 320dp), 42% on wide windows (max 460dp); tagline 18sp.

