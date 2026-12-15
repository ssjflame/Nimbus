# Live upscaling shaders

Used by the Nimbus players (Mac mpv, Windows/Linux mpv, Android) for **Settings → Playback · upscaling**.
`presets.json` maps each preset to its shader chain; the players read it, so a preset change here reaches every app.

| File | From | Licence |
|---|---|---|
| `ravu-lite-ar-r3.hook`, `ravu-lite-ar-r4.hook` | [bjin/mpv-prescalers](https://github.com/bjin/mpv-prescalers) @ b3f0a59 | LGPL-3.0 (`LICENSE.mpv-prescalers`) |
| `Anime4K_*.glsl` | [bloc97/Anime4K](https://github.com/bloc97/Anime4K) @ 7684e95 (Mode A, fast) | MIT (`LICENSE.Anime4K`) |
| `nimbus-adaptive-sharpen.glsl` | Nimbus (contrast-adaptive sharpening, after AMD FidelityFX CAS) | Nimbus (PolyForm Noncommercial, see LICENSE) |

FSRCNNX was considered for "Natural" but its shader files only ship as release downloads; RAVU-Lite-AR r4 is the
live-action choice instead (sharp, no ringing, cheap enough for a MacBook Air at 1080p → 4K).
