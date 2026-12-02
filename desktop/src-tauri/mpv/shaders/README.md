Upscaling shaders for the desktop player. `presets.json` maps a preset to shader files in this folder:

    {"natural": ["FSRCNNX_x2_8-0-4-1.glsl"], "sharp": ["ravu-lite-r3.hook"], "animation": ["Anime4K_Restore_CNN_M.glsl", "Anime4K_Upscale_CNN_x2_M.glsl"]}

Files are filled in by the upscaling work (schema: /home/claude/API_NOTES.md "Upscaling settings schema"). With no
presets.json the Quality menu shows upscaling as not installed.
