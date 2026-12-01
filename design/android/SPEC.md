# Nimbus for Android — design spec (v0, for review)

Mockups: `sheets/sheet_phone_1..3.png`, `sheet_foldable.png`, `sheet_tablet_tv.png`. Regenerate with `python3 mock/build.py <outdir>`
(static HTML → PNG; artwork and titles are invented placeholders). Implement in Kotlin + Jetpack Compose, Material 3, dark only.

## Principles
- Same Nimbus feel (dark navy, sky→violet gradient accent, W5 wordmark, rounded artwork), re-thought for touch — not a squeezed website.
- Every touch target ≥ 48dp. One primary action per screen (white pill = play/resume; gradient pill = confirm/continue; red = destructive).
- The server is the account: Welcome → Connect (QR / 6-digit code / LAN discovery) → Sign in once → Profile picker.
- Offline first: Downloads tab works with no server; changes queue and sync later (`/api/sync`).

## Navigation map
- First run: Welcome → Connect (scan QR | 6-digit code | found on Wi-Fi | address) → Sign in / Invite → Who's watching (≤15, wrapping grid, PIN lock badge).
- Bottom navigation (compact width): **Home · Search · My Lists · Downloads · You**.
  - Home: filter chips (All/Shows/Films/Available/Genres) → hero → Continue Watching for <profile> → rows (View more → grid). Top 10 has no View more.
  - Title details: backdrop, title, meta, new-episodes banner (shows), Resume/Play, actions (Download, My List, Rate, More), tabs Episodes / More like this / Details; films: 1–10 rating strip, Previous/Next in collection, More like this.
  - You: profile card (Switch), Ratings, Requests, New episodes, Parental controls, server + devices (Add another device → QR + code), download prefs, Sign out, Delete account.
- Player: full-screen; landscape by default, portrait supported. Gestures: double-tap sides ±10s, horizontal drag = seek, left edge vertical = brightness, right edge vertical = volume, pinch = Fit/Zoom/Fill, lock button. Sheets: Subtitles (file tracks first, Download subtitles…, Position slider, File's own/Nimbus style), Audio, Picture, Speed. Skip intro, Next episode.
- Downloads: storage bar, Select mode → bottom bar "N selected · size · Delete…" → sheet lists items, says "this phone only", type **I am sure** to enable Delete.
- Requests: Mine / Everyone's (admins), status chips (Waiting, Approved · downloading, Ready, Declined + reason), Request a title.
- Kids profile: warm accent (#FFD166→#FF8FAB), bigger rounder tiles, KIDS chip, PIN to leave, server-enforced rating limits.

## Window size classes
| Class | Width | Layout |
|---|---|---|
| Compact | < 600dp (phones, fold cover screen) | bottom nav, single pane, 3-col poster grids, landscape tiles 148×84 / 200×112dp |
| Medium | 600–839dp (unfolded foldable portrait, small tablets) | navigation rail (80dp), list-detail two-pane where useful (grid 3 cols + 400dp details), player with 330dp episodes panel |
| Expanded | ≥ 840dp (tablets landscape, unfolded landscape) | rail, hero 330–360dp, rows show 5–10 tiles, two-pane details |
| TV (leanback) | 960×540dp | no touch; left icon rail, focus = white 4dp outline + 1.06 scale, D-pad order left→right/top→bottom, Back closes overlays |
- Foldables: use Jetpack WindowManager. Fold/unfold keeps playback position and screen state (no restart). Half-opened horizontal hinge (tabletop) → video on top half, controls on bottom half; never put content across the hinge.

## Tokens
- Colours: bg #0F1218 · surface1 #171B23 · surface2 #1F2530 · surface3 #2A3140 · line 9% white · text #FFFFFF · muted #AAB2C0 · dim #7B8494 · accent #5AB8FF · accent2 #8F8CFF (gradient 135°) · danger #E5484D · ok #4CD98A · age badge #F5A623. Follow the user's Nimbus theme when synced (accent/accent2/bg).
- Type (sp): Display 30/800 Montserrat · H1 24–26/800 · Section 17/700 · Body 14–15/400 Roboto · Label 13/500 · Caption 11–12. Titles on art use the title logo image when available.
- Shape (dp): artwork 10 · cards 16 · sheets 24 top · hero 22 · buttons full pill (52 high; small 40) · chips 34 high · fields 56 high / 14 radius.
- Spacing: screen gutter 16 · row gap 20 · tile gap 8 · list item min height 60.

## Components
StatusBar-aware scaffold · BottomNav / NavRail · Chip (filter, status) · ArtTile (landscape/poster; badges: Recommended, Recently Added, progress, rating, ★ priority) · Row (title + View more + lazy strip) · Hero · EpisodeRow (thumb, title, runtime, state icon: download/progress/done) · RatingStrip 1–10 · CollectionCards (Previous/Next) · CodeBoxes (6 digits, paste, auto-advance) · QR scanner view · ConfirmSheet (type-to-confirm) · PlayerControls · SettingsList.

## Open questions for Albert
1. Bottom tabs: Home · Search · My Lists · Downloads · You — or swap My Lists for Ratings?
2. Phone hero: tall artwork card (as drawn) or full-bleed to the top edge like Netflix?
3. Kids look: warm yellow/pink accent OK?
4. TV: Android TV / Google TV / Fire TV come from the same app; Samsung/LG TVs would be a separate web app later.
