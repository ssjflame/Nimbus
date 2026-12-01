# Player → Episodes panel (all platforms)

A compact list of a show's episodes that opens over the right edge of the video player, so you can jump to
another episode without leaving the player. Small on purpose: it must never feel like a second page.

Implemented in: the web player (`server/static/playereps.js` + `playereps.css`), the Mac player
(`EpisodesPanel` / `EpisodeRow` in `app/Sources/Nimbus/Player/PlayerView.swift`). Android / TV follow this spec.

## When it exists
- Shows only. Films have no Episodes button and the `E` key does nothing.
- **Button**: in the control bar, in the right-hand group, after *Next episode* and before picture / subtitles.
  Icon: stacked rectangles ("episodes"). Tooltip "Episodes (E)". Tinted with the accent colour while the panel is open.

## Panel
| | desktop / web / Mac | phone landscape | TV |
|---|---|---|---|
| Width | **336** (min(336, screen − 28)) | 300dp | 420dp |
| Position | floating card, 14 from the top and right edges | same, 8dp insets | flush right, full height |
| Height | fits its content; never lower than ~104 above the bottom (the control bar stays clear and usable) | same | full height |
| Corner radius | 16 | 16dp | 0 |
| Surface | elevated background (`--bg-elev`) at ~90 % + blur, 1 px white 6–7 % hairline, soft shadow | same | same, no blur needed |

- It **overlays** the picture; the video is never resized. A soft dark gradient (≈420 wide, 45 % → 0) may sit under
  its left edge so it reads on bright frames (web does this; optional elsewhere).
- Enter animation: slide in 18 px from the right + fade, ~220 ms. Respect reduced-motion.
- The player controls may auto-hide as usual while the panel is open; the panel itself stays until closed.

### Header (one row, ~46 high)
`Episodes` (13 pt, heavy) · season picker · spacer · close ✕ (26–28 pt round hit area, dim).
- Season picker: a small pill (12.5 pt bold, 10 px side padding, white 8–10 % fill) showing "Season 10"; opens the
  platform's normal menu of seasons. Order: numbered seasons ascending, **Specials (season 0) last**.
- One season only → plain dim text "Season 1", no pill.
- Opening the panel always shows the season of the episode that is playing.

### Episode row (height ≈ 76–81, 2 px gap, 12-radius hover/selection background)
```
┌──────────┐  Cartoon Wars (1)                ← title: 13.5 pt bold, ONE line, ellipsis
│  16 : 9  │  E3 · 23 min   ☁︎               ← meta: 11.5 pt semibold, dim; ☁︎ only for cloud (Drive) files
│ 110 × 62 │  Cartman and Kyle are at war     ← synopsis: 11.5 pt, dim, max TWO lines
└──────────┘  over the popular cartoon…
```
- Thumbnail: **110 × 62** (16:9), radius 6. Episode still if known, otherwise a frame from the file, otherwise a
  plain surface colour. Overlays on the thumbnail:
  - **in progress**: 3 px bar along the bottom (white 30 % track, accent fill);
  - **watched**: 18 px accent circle with a tick, bottom-right (no bar);
  - **now playing**: small "equaliser" badge bottom-left (animated bars on web, `waveform` glyph on Mac).
- Title falls back to "Episode N". Meta is `E<number> · <minutes> min` (minutes from TMDB, else from the file's length;
  omitted if unknown).
- **Current episode**: accent-tinted row background (16 %, 24 % on hover) and accent-coloured title; scrolled to the
  centre of the list when the panel opens.
- Availability indicator: on the server's own apps every listed episode is playable, so only the cloud glyph is shown.
  On client devices (Android) use the same slot for: downloaded-to-device tick / downloading ring / nothing (streams).
- Hover or keyboard highlight: white 8 % background.

## Behaviour
- **Click / tap a row** → that episode starts in the same player. The current episode's position is saved first.
  It resumes from its saved position (unless ≥ 95 % or finished → from the start). The panel closes.
  Clicking the episode that is already playing just closes the panel.
- **Click on the picture** while open → closes the panel only (does not pause).
- **Keyboard** (desktop): `E` toggle · `↑` / `↓` move the highlight (they do NOT change the volume while the panel is
  open) · `Return` play the highlighted episode · `Esc` closes the panel (a second Esc closes the player).
  All other player keys (space, ←/→, F, M…) keep working.
- **TV remote**: opening moves focus to the current episode; up/down move, OK plays, Back closes.
- **Touch**: rows are at least 64dp tall; swipe the panel right to dismiss (optional).
- Opening Episodes closes the audio/subtitles panel and vice-versa — only one panel at a time.
- Auto-play of the next episode and the "Next episode" card are unchanged.

## Data
Everything comes from what the title page already has per episode: `season`, `episode`, `title`, `description`
(synopsis), `runtime` (min), `thumb`, plus the profile's saved progress `{t, d, done}`. The Mac bridge passes these as
`overview`, `runtime`, `progress`, `remote` on each play item (see `app/BRIDGE.md`). No new server endpoints.
