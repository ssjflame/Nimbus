Upscaling shaders for the desktop player. `tools/fetch-uosc.sh` (run by CI before every desktop build) copies the
repo's `shaders/upscale/` here: the shader files, their licences and `presets.json`
(`{"natural": {"label", "shaders": [files in order], "lite": <lighter preset | "off">}, ...}`), the same set the Mac
app ships. `nimbus.lua` applies a preset live with `change-list glsl-shaders` and steps down along `lite` when frames
drop. With no presets.json the Quality menu shows upscaling as not installed. Settings schema: API_NOTES
"Upscaling settings schema" (localStorage `nimbus.upscale.mode|preset|when`).
