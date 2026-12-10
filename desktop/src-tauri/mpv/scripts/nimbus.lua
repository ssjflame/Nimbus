-- nimbus.lua: the Nimbus side of the Windows / Linux player (mpv started by the Nimbus app, see src/player.rs).
--
-- The app and this script talk over mpv's IPC:
--   app -> script : `script-message-to nimbus <name> <json>`   (init, item, markers, charging, upscale, set-shaders)
--   script -> app : `script-message nimbus-<name> <json>`      (broadcast; the app reads it as a client-message event)
--
-- What lives here: the Quality menu (Auto / Highest / steps / Data saver / Original file + Upscaling), Auto quality on
-- the server's adaptive ladder (switching between its variants = an mpv `vid` change, no reload, no pause), the
-- Skip intro / Next episode buttons, the Episodes menu, the Nimbus subtitle style and upscaling presets.
-- The controls themselves are uosc's (bundled by CI in scripts/uosc); without uosc mpv's own OSC is used and the
-- menus open as OSD lists (keys: v quality, e episodes).

local mp = require "mp"
local utils = require "mp.utils"
local msg = require "mp.msg"

local S = {
  items = {}, index = 0, kind = "movie", animated = false,
  quality = "auto",            -- what the user asked for: auto | max | original | 2160p | 1080p | 720p | 480p | saver
  mode = "direct",             -- what is playing: "direct" (the file) | "ladder" (the server's adaptive HLS master)
  renditions = {},             -- ladder steps, tallest first: {id, label, height, kbps}
  step = nil,                  -- index into renditions of the variant on screen
  fallbackSent = false,
  markers = nil,
  sub = { mode = "original", style = {}, userRaise = 0 },
  upscale = { mode = "auto", preset = "auto", when = "always" },
  charging = true, presets = nil, shaderDir = nil, upscaleOn = false, upscalePreset = nil, backoff = 0,
  stalls = {}, stallSince = nil, quietUntil = 0, lastChange = 0,
  uosc = false,
}

local STEPS = {
  { id = "2160p", label = "4K", height = 2160 }, { id = "1080p", label = "1080p", height = 1080 },
  { id = "720p", label = "720p", height = 720 }, { id = "480p", label = "480p", height = 480 },
  { id = "saver", label = "Data saver", height = 360 },
}

local function now() return mp.get_time() end
local function send(name, value)
  local j = ""
  if value ~= nil then j = utils.format_json(value) or "null" end
  mp.commandv("script-message", "nimbus-" .. name, j)
end
local function parse(s)
  if not s or s == "" then return nil end
  local v = utils.parse_json(s)
  return v
end
local function num(v, d) v = tonumber(v); if v == nil then return d end return v end
local function resLabel(h)
  h = num(h, 0)
  if h <= 0 then return "" end
  if h >= 1600 then return "4K" elseif h >= 1000 then return "1080p" elseif h >= 700 then return "720p" end
  return tostring(math.floor(h)) .. "p"
end

---------------------------------------------------------------------------------------------------- ladder variants

-- mpv lists every HLS variant as a video track carrying `hls-bitrate` (= the master's BANDWIDTH). Steps and tracks
-- are matched by rank: tallest step <-> highest bitrate.
local function variantTracks()
  local out = {}
  for _, t in ipairs(mp.get_property_native("track-list") or {}) do
    if t.type == "video" and not t.albumart then out[#out + 1] = t end
  end
  -- older mpv (0.34) has no hls-bitrate: fall back to the stream's bitrate, then its height
  local function rank(t) return num(t["hls-bitrate"], 0) * 1e6 + num(t["demux-bitrate"], 0) + num(t["demux-h"], 0) * 1e3 end
  table.sort(out, function(a, b)
    local ra, rb = rank(a), rank(b)
    if ra == rb then return a.id < b.id end
    return ra > rb
  end)
  return out
end

local function displayHeight()
  local d = mp.get_property_native("osd-dimensions") or {}
  return math.max(num(d.h, 0), 360)
end

local function stepLabel()
  if S.mode == "ladder" and S.step and S.renditions[S.step] then
    local r = S.renditions[S.step]
    local l = r.label or resLabel(r.height)
    if S.quality == "auto" then return "Auto · " .. l end
    if S.quality == "max" then return "Highest · " .. l end
    return l
  end
  local h = mp.get_property_number("height") or 0
  local l = resLabel(h)
  if S.quality == "auto" then return l ~= "" and ("Auto · " .. l) or "Auto" end
  return l ~= "" and l or "Original"
end

local function refreshButtons() end -- defined below (uosc buttons)

local function selectStep(i, why)
  if S.mode ~= "ladder" or not S.renditions[i] then return false end
  if S.liveSwitchBroken and S.loaded and S.step and S.step ~= i then
    -- this mpv can't change variants while playing: reload at the same place with that step
    S.startStep = i
    S.pinNext = S.renditions[i].id
    send("load", { quality = S.quality == "auto" and "auto" or S.renditions[i].id, start = mp.get_property_number("time-pos") or 0, step = S.renditions[i].id })
    return true
  end
  local tracks = variantTracks()
  if #tracks == 0 then return false end
  local t = tracks[math.min(i, #tracks)]
  if t and mp.get_property_number("vid") ~= t.id then
    mp.set_property_number("vid", t.id)
  end
  if S.step ~= i then
    msg.info(string.format("quality: %s (%s)", S.renditions[i].id or "?", why or ""))
    S.lastChange = now()
    if S.loaded and S.step then
      S.switchWatch = { t = now(), pos = mp.get_property_number("time-pos") or 0, step = i }
    end
  end
  S.step = i
  refreshButtons()
  return true
end

local function stepIndex(id)
  for i, r in ipairs(S.renditions) do if r.id == id then return i end end
  return nil
end

-- Highest step that suits the window (never above the screen space the picture gets).
local function capIndex()
  local dh = displayHeight()
  local best = #S.renditions
  for i = #S.renditions, 1, -1 do
    if num(S.renditions[i].height, 0) <= dh * 1.15 then best = i end
  end
  return best
end

local function applyQualityOnLadder()
  if S.mode ~= "ladder" or #S.renditions == 0 then return end
  if S.quality == "max" then selectStep(1, "highest")
  elseif S.quality == "auto" and S.startStep and not S.step then
    selectStep(S.startStep, "auto start")
  elseif S.quality == "auto" then
    local i = S.step or S.startStep or capIndex()
    selectStep(math.max(i, capIndex()), "auto start")
  else
    local i = stepIndex(S.quality == "datasaver" and "saver" or S.quality)
    selectStep(i or #S.renditions, "pinned")
  end
end

-- What the user picked in the menu. Anything the ladder already has is a track change; the rest needs the app
-- to start a different stream (one reload, at the current position).
local function pickQuality(q)
  S.quality = q
  local pos = mp.get_property_number("time-pos") or 0
  if S.mode == "direct" then
    -- mpv plays any file itself, so Auto / Highest / Original keep the file (Auto still watches for stalls)
    if q ~= "auto" and q ~= "max" and q ~= "original" then send("load", { quality = q, start = pos }) end
    refreshButtons()
    return
  end
  if q == "auto" or stepIndex(q) then applyQualityOnLadder(); return end
  send("load", { quality = q, start = pos })   -- Highest / Original file from the ladder: back to the file
end

---------------------------------------------------------------------------------------------------- stalls + Auto

local function recordStall(seconds)
  local t = now()
  S.stalls[#S.stalls + 1] = t
  local keep = {}
  for _, s in ipairs(S.stalls) do if t - s < 60 then keep[#keep + 1] = s end end
  S.stalls = keep
  return #keep
end

mp.observe_property("paused-for-cache", "bool", function(_, v)
  if now() < S.quietUntil then S.stallSince = nil; return end
  if v then S.stallSince = now()
  elseif S.stallSince then
    local n = recordStall(now() - S.stallSince)
    S.stallSince = nil
    if n >= 2 then
      if S.mode == "ladder" and S.quality == "auto" and S.step and S.step < #S.renditions then
        selectStep(S.step + 1, "2 stalls in a minute")
      elseif S.mode == "direct" and S.quality == "auto" and not S.fallbackSent then
        S.fallbackSent = true
        send("fallback", { start = mp.get_property_number("time-pos") or 0 })
      end
    end
  end
end)
mp.observe_property("seeking", "bool", function(_, v) if v then S.quietUntil = now() + 3; S.stallSince = nil end end)

local function autoTick()
  if S.quality ~= "auto" then return end
  local t = now()
  if S.stallSince and t - S.stallSince > (S.mode == "direct" and 2.0 or 1.5) then
    if S.mode == "ladder" and S.step and S.step < #S.renditions and t - S.lastChange > 4 then
      selectStep(S.step + 1, "stall")
    elseif S.mode == "direct" and not S.fallbackSent then
      S.fallbackSent = true
      send("fallback", { start = mp.get_property_number("time-pos") or 0 })
    end
    return
  end
  if S.mode == "ladder" and S.step and S.step > 1 and t - S.lastChange > 20 then
    local recent = false
    for _, s in ipairs(S.stalls) do if t - s < 60 then recent = true end end
    local ahead = mp.get_property_number("demuxer-cache-duration") or 0
    if not recent and ahead > 30 and S.step - 1 >= capIndex() then selectStep(S.step - 1, "buffer healthy") end
  end
end

---------------------------------------------------------------------------------------------------- subtitles

local FONTS_WIN = { rounded = "Segoe UI", serif = "Georgia", mono = "Consolas", condensed = "Arial Narrow", classic = "Arial" }
local FONTS_LINUX = { rounded = "Nunito", serif = "DejaVu Serif", mono = "DejaVu Sans Mono", condensed = "Liberation Sans Narrow", classic = "Liberation Sans" }
local IS_WIN = package.config:sub(1, 1) == "\\"
local BITMAP = { hdmv_pgs_subtitle = true, pgssub = true, dvd_subtitle = true, dvdsub = true, dvb_subtitle = true, dvbsub = true, xsub = true }

local function black(alpha) return string.format("#%02X000000", math.floor(math.max(0, math.min(1, alpha)) * 255 + 0.5)) end

local function applySubStyle()
  local st = S.sub.style or {}
  local size = num(st.size, 100)
  local color = tostring(st.color or "#ffffff"):gsub("#", "")
  if #color ~= 6 then color = "ffffff" end
  local fonts = IS_WIN and FONTS_WIN or FONTS_LINUX
  local props = {
    ["sub-scale-by-window"] = "yes", ["sub-use-margins"] = "no", ["sub-ass-force-margins"] = "no",
    ["sub-font"] = fonts[st.font or "classic"] or fonts.classic, ["sub-font-size"] = string.format("%.1f", 44 * size / 100),
    ["sub-bold"] = st.bold and "yes" or "no", ["sub-color"] = "#" .. color:upper(), ["sub-blur"] = "0",
  }
  local bg = st.bg or "none"
  if bg == "none" then
    local e = st.edge or "shadow"
    props["sub-border-style"] = "outline-and-shadow"
    if e == "none" then props["sub-border-size"] = "0"; props["sub-shadow-offset"] = "0"
    elseif e == "outline" then props["sub-border-size"] = "2.6"; props["sub-border-color"] = "#FF000000"; props["sub-shadow-offset"] = "0"
    elseif e == "raised" then props["sub-border-size"] = "1"; props["sub-border-color"] = "#FF000000"; props["sub-shadow-offset"] = "2.5"; props["sub-shadow-color"] = "#99000000"
    else props["sub-border-size"] = "1.1"; props["sub-border-color"] = "#B3000000"; props["sub-shadow-offset"] = "1.6"; props["sub-shadow-color"] = "#80000000" end
  else
    props["sub-border-style"] = "background-box"
    props["sub-back-color"] = black(num(st.bgOpacity, 55) / 100)
    props["sub-border-size"] = bg == "full" and "6" or "3.5"
    props["sub-shadow-offset"] = "0"
  end
  for k, v in pairs(props) do pcall(mp.set_property, k, v) end

  -- per track: File's own keeps a styled (ASS) track's look; Nimbus forces our style except on signs/songs tracks
  local codec, title = "", ""
  local sid = mp.get_property_number("sid")
  for _, t in ipairs(mp.get_property_native("track-list") or {}) do
    if t.type == "sub" and t.id == sid then codec = (t.codec or ""):lower(); title = (t.title or ""):lower() end
  end
  local isASS = codec == "ass" or codec == "ssa"
  local typeset = title:find("sign") or title:find("song") or title:find("karaoke") or title:find("typeset")
  local override = "scale"
  if S.sub.mode == "nimbus" and (not isASS or not typeset) then override = "force" end
  pcall(mp.set_property, "sub-ass-override", override)

  -- placement: a little above the picture's bottom edge, plus the web Position slider (small nudges only) and the
  -- player's own Move up / Move down. Picture subtitles (PGS/VobSub) can only move with sub-pos.
  local raise = math.min(math.max(num(st.raise, 0), 0), 5) + math.min(math.max(S.sub.userRaise or 0, -10), 20)
  if BITMAP[codec] then
    pcall(mp.set_property, "sub-pos", tostring(math.max(65, math.min(110, 100 - raise))))
  else
    pcall(mp.set_property, "sub-pos", "100")
    local d = mp.get_property_native("osd-dimensions") or {}
    local h = num(d.h, 720)
    local vh = h - num(d.mt, 0) - num(d.mb, 0)
    if vh <= 0 then vh = h end
    local units = (0.065 + raise / 100) * vh / (h / 720)
    pcall(mp.set_property, "sub-margin-y", tostring(math.floor(math.max(10, math.min(0.45 * 720, units)) + 0.5)))
  end
end
mp.observe_property("sid", "number", function() applySubStyle() end)
mp.observe_property("osd-dimensions", "native", function() applySubStyle() end)

---------------------------------------------------------------------------------------------------- upscaling

-- presets.json in the shaders folder = repo shaders/upscale/presets.json:
--   {"natural": {"label": "Natural", "shaders": ["file.glsl", ...], "lite": "sharp"}, ...}  (a bare list is accepted too)
local function loadPresets()
  if not S.shaderDir then return nil end
  local f = io.open(utils.join_path(S.shaderDir, "presets.json"), "r")
  if not f then return nil end
  local text = f:read("*a"); f:close()
  local v = parse(text)
  if type(v) ~= "table" then return nil end
  return v
end

local function setShaders(paths)
  mp.commandv("change-list", "glsl-shaders", "clr", "")
  for _, p in ipairs(paths or {}) do mp.commandv("change-list", "glsl-shaders", "append", p) end
end

local function presetEntry(name)
  local e = S.presets and S.presets[name]
  if type(e) ~= "table" then return nil end
  if type(e.shaders) == "table" then return e end
  return { shaders = e }
end

local function presetFiles(name)
  local e = presetEntry(name)
  local list = e and e.shaders
  if type(list) ~= "table" then return nil end
  local out = {}
  for _, f in ipairs(list) do
    if type(f) == "string" and not f:find("%.%.") and not f:find("^[/\\]") and not f:find(":") then
      out[#out + 1] = utils.join_path(S.shaderDir, f)
    end
  end
  return #out > 0 and out or nil
end

-- step-down after dropped frames follows each preset's "lite" (animation -> animation-lite -> sharp -> off)
local function litePreset(name, steps)
  local p = name
  for _ = 1, steps do
    local e = presetEntry(p)
    p = (e and type(e.lite) == "string") and e.lite or ((p == "sharp") and "off" or "sharp")
    if p == "off" then return "off" end
  end
  return p
end
local function decideUpscale()
  local u = S.upscale
  local want = false
  local srcH = mp.get_property_number("height") or 0
  if u.mode == "always" then want = true
  elseif u.mode == "auto" then want = srcH > 0 and srcH < displayHeight() * 0.75 end
  if u.when == "charging" and not S.charging then want = false end
  local preset = u.preset
  if preset == "auto" or not preset then preset = S.animated and "animation" or "natural" end
  -- after dropped frames: animation/natural -> sharp -> off for this playback
  if S.backoff > 0 then
    preset = litePreset(preset, S.backoff)
    if preset == "off" then want = false end
  end
  local files = want and presetFiles(preset) or nil
  local on = files ~= nil
  if on ~= S.upscaleOn or preset ~= S.upscalePreset then
    setShaders(files or {})
    S.upscaleOn, S.upscalePreset = on, preset
    refreshButtons()
  end
end

local lastDrops, lastDropAt = nil, 0
local function dropWatch()
  if not S.upscaleOn then lastDrops = nil; return end
  local d = mp.get_property_number("frame-drop-count") or 0
  local t = now()
  if not lastDrops then lastDrops, lastDropAt = d, t; return end
  if t - lastDropAt >= 10 then
    local fps = mp.get_property_number("estimated-vf-fps") or mp.get_property_number("container-fps") or 24
    if d - lastDrops > math.max(5, 0.02 * fps * (t - lastDropAt)) then
      S.backoff = S.backoff + 1
      mp.osd_message(litePreset(S.upscalePreset or "natural", 1) == "off" and "Upscaling paused to keep playback smooth" or "Upscaling stepped down to keep playback smooth", 3)
      decideUpscale()
    end
    lastDrops, lastDropAt = d, t
  end
end

---------------------------------------------------------------------------------------------------- buttons + menus

local function hasNext() return S.index + 1 < #S.items end

-- The control bar's Quality / Episodes / Next episode buttons are uosc `command:` controls (the app passes the
-- `controls` list per film or show, see player.rs). What changes while playing is shown here: a short note when
-- the quality on screen changes.
local lastLabel = nil
refreshButtons = function()
  local label = stepLabel()
  if S.upscaleOn then label = label .. " · ✦ Upscaled" end
  if lastLabel and label ~= lastLabel and mp.get_property_number("time-pos") then mp.osd_message("Quality: " .. label, 1.5) end
  lastLabel = label
end

local function menuItem(title, hint, cmd, active, extra)
  local it = { title = title, hint = hint, value = cmd, active = active or false }
  if extra then for k, v in pairs(extra) do it[k] = v end end
  return it
end

local function qualityItems()
  local items = {}
  local auto = S.quality == "auto"
  items[#items + 1] = menuItem("Auto", auto and stepLabel():gsub("^Auto · ", "") or "No buffering", "script-message-to nimbus quality auto", auto)
  items[#items + 1] = menuItem("Highest available", "The file itself", "script-message-to nimbus quality max", S.quality == "max")
  local srcH = S.sourceHeight or mp.get_property_number("height") or 2160
  local list = (#S.renditions > 0) and S.renditions or STEPS
  for _, r in ipairs(list) do
    local h = num(r.height, 0)
    if r.id ~= "original" and (#S.renditions > 0 or h <= srcH + 8) then
      local id = r.id == "datasaver" and "saver" or r.id
      items[#items + 1] = menuItem(r.label or resLabel(h), r.kbps and string.format("%.1f Mbit/s", num(r.kbps, 0) / 1000) or nil,
        "script-message-to nimbus quality " .. id, S.quality == id)
    end
  end
  items[#items + 1] = menuItem("Original file", resLabel(srcH), "script-message-to nimbus quality original", S.quality == "original" or (S.mode == "direct" and S.quality ~= "auto"))
  -- Upscaling
  local u = S.upscale
  local avail = S.presets ~= nil
  items[#items].separator = true   -- a line under "Original file", before Upscaling
  items[#items + 1] = menuItem("Upscaling: Off", nil, "script-message-to nimbus upscale-mode off", u.mode == "off", { muted = not avail })
  items[#items + 1] = menuItem("Upscaling: Auto", "Low-resolution files", "script-message-to nimbus upscale-mode auto", u.mode == "auto", { muted = not avail })
  items[#items + 1] = menuItem("Upscaling: Always", nil, "script-message-to nimbus upscale-mode always", u.mode == "always", { muted = not avail })
  for _, p in ipairs({ { "auto", "Auto preset" }, { "natural", "Natural" }, { "sharp", "Sharp" }, { "animation", "Animation" } }) do
    items[#items + 1] = menuItem("   " .. p[2], nil, "script-message-to nimbus upscale-preset " .. p[1], (u.preset or "auto") == p[1], { muted = not avail })
  end
  items[#items + 1] = menuItem("   Only while charging", nil, "script-message-to nimbus upscale-when toggle", u.when == "charging", { muted = not avail })
  if not avail then items[#items + 1] = menuItem("Upscaling isn't installed in this build", nil, "script-message-to nimbus noop", false, { muted = true }) end
  return items
end

local function openMenu(kind, title, items)
  if S.uosc then
    -- (format_json returns two values; only the first is the text)
    local j = utils.format_json({ type = kind, title = title, items = items })
    if j then mp.commandv("script-message-to", "uosc", "open-menu", j) end
    return
  end
  -- without uosc: a plain OSD list; the number keys pick
  local lines = { title }
  for i, it in ipairs(items) do
    if it.title and i <= 9 then
      lines[#lines + 1] = string.format("%d  %s%s", i, it.active and "● " or "", it.title)
      mp.add_forced_key_binding(tostring(i), "nimbus-pick-" .. i, function()
        for j = 1, 9 do mp.remove_key_binding("nimbus-pick-" .. j) end
        mp.command(it.value)
      end)
    end
  end
  mp.osd_message(table.concat(lines, "\n"), 6)
  mp.add_timeout(6, function() for j = 1, 9 do mp.remove_key_binding("nimbus-pick-" .. j) end end)
end

mp.register_script_message("quality-menu", function() openMenu("nimbus_quality", "Quality", qualityItems()) end)
mp.register_script_message("episodes-menu", function()
  local items = {}
  for i, it in ipairs(S.items) do
    items[#items + 1] = menuItem(it.subtitle ~= "" and it.subtitle or it.title, nil, "script-message nimbus-episode " .. (i - 1), i - 1 == S.index)
  end
  openMenu("nimbus_episodes", "Episodes", items)
end)
mp.register_script_message("quality", function(q) pickQuality(q) end)
mp.register_script_message("noop", function() end)
mp.register_script_message("upscale-mode", function(v) S.upscale.mode = v; S.backoff = 0; decideUpscale(); send("setting", { key = "upscale.mode", value = v }) end)
mp.register_script_message("upscale-preset", function(v) S.upscale.preset = v; S.backoff = 0; decideUpscale(); send("setting", { key = "upscale.preset", value = v }) end)
mp.register_script_message("upscale-when", function()
  S.upscale.when = S.upscale.when == "charging" and "always" or "charging"
  decideUpscale(); send("setting", { key = "upscale.when", value = S.upscale.when })
end)
mp.register_script_message("sub-mode", function(v) S.sub.mode = (v == "nimbus") and "nimbus" or "original"; applySubStyle(); mp.osd_message("Subtitle style: " .. (S.sub.mode == "nimbus" and "Nimbus" or "File's own"), 2) end)
mp.register_script_message("sub-raise", function(v)
  if v == "0" then S.sub.userRaise = 0 else S.sub.userRaise = math.max(-10, math.min(20, (S.sub.userRaise or 0) + num(v, 0))) end
  applySubStyle()
  mp.osd_message(string.format("Subtitle position: %+d%%", S.sub.userRaise), 1.5)
end)


---------------------------------------------------------------------------------------------------- app -> script

mp.register_script_message("init", function(text)
  local v = parse(text) or {}
  S.inited = true
  S.items = type(v.items) == "table" and v.items or {}
  S.index = num(v.index, 0)
  S.kind = v.type or "movie"
  S.animated = v.animated == true
  local q = v.quality or "auto"
  if q == "highest" then q = "max" elseif q == "datasaver" then q = "saver" end
  S.quality = q
  if type(v.subStyle) == "table" then S.sub.style = v.subStyle end
  if v.subMode == "nimbus" then S.sub.mode = "nimbus" end
  if type(v.upscale) == "table" then
    for _, k in ipairs({ "mode", "preset", "when" }) do if type(v.upscale[k]) == "string" then S.upscale[k] = v.upscale[k] end end
  end
  if v.charging ~= nil then S.charging = v.charging and true or false end
  S.uosc = v.uosc == true or S.uosc
  if type(v.shaderDir) == "string" and v.shaderDir ~= "" then S.shaderDir = v.shaderDir; S.presets = loadPresets() end
  refreshButtons()
end)

-- before every load: which item, direct file or ladder, the ladder's steps and where Auto starts
mp.register_script_message("item", function(text)
  local v = parse(text) or {}
  S.index = num(v.index, S.index)
  S.mode = v.mode == "ladder" and "ladder" or "direct"
  S.renditions = {}
  for _, r in ipairs(type(v.renditions) == "table" and v.renditions or {}) do
    if type(r) == "table" and r.id ~= "original" then S.renditions[#S.renditions + 1] = r end
  end
  table.sort(S.renditions, function(a, b) return num(a.height, 0) > num(b.height, 0) end)
  S.startStep = (v.step and stepIndex(v.step)) or (v.current and stepIndex(v.current)) or nil
  S.step = nil
  if v.quality then S.quality = v.quality == "highest" and "max" or (v.quality == "datasaver" and "saver" or v.quality) end
  S.sourceHeight = num(v.sourceHeight, nil)
  S.fallbackSent = v.fallbackDone == true
  S.markers = type(v.markers) == "table" and v.markers or nil
  S.stalls, S.stallSince = {}, nil
  S.quietUntil = now() + 3
  S.backoff = 0
  refreshButtons()
end)

mp.register_script_message("markers", function(text) local v = parse(text); if type(v) == "table" then S.markers = v end end)
mp.register_script_message("charging", function(text) S.charging = text == "true"; decideUpscale() end)
mp.register_script_message("upscale", function(text)
  local v = parse(text) or {}
  for _, k in ipairs({ "mode", "preset", "when" }) do if type(v[k]) == "string" then S.upscale[k] = v[k] end end
  S.backoff = 0
  decideUpscale()
end)
mp.register_script_message("set-shaders", function(text)
  local v = parse(text)
  if type(v) == "table" then setShaders(v); S.upscaleOn = #v > 0; refreshButtons() end
end)

mp.register_event("file-loaded", function()
  mp.set_property("start", "none")   -- the app sets `start` just before each load
  S.loaded = false
  if S.mode == "ladder" then applyQualityOnLadder() end
  S.loaded = true
  local title = S.items[S.index + 1]
  if title then
    local t = title.title or ""
    if title.subtitle and title.subtitle ~= "" then t = t .. " · " .. title.subtitle end
    mp.set_property("force-media-title", t)
  end
  applySubStyle()
  decideUpscale()
  refreshButtons()
end)

-- the stream ended right after a variant change: this mpv can't switch live. Reload there instead.
local function switchEnded()
  local w = S.switchWatch
  local dur = S.lastDuration or 0
  if w and now() - w.t < 6 and (dur == 0 or w.pos < dur - 10) then
    msg.warn("variant switch ended the stream; switching by reload from now on")
    S.liveSwitchBroken = true
    S.switchWatch = nil
    S.startStep = w.step
    send("load", { quality = S.quality, start = w.pos, step = S.renditions[w.step] and S.renditions[w.step].id or nil })
    return true
  end
  return false
end

mp.register_event("end-file", function(e)
  S.loaded = false
  if not (e and e.reason == "eof") then return end
  if switchEnded() then return end
  send("ended", { index = S.index })
end)

-- With another episode queued the next one never starts by itself: playback pauses on the last moments instead of
-- reaching the end (which would end the file), the episode is saved as watched ("finished") and the Next episode
-- button stays up until it is pressed. Without one the file ends as before and the player closes.
S.heldAtEnd = false
mp.observe_property("time-pos", "number", function(_, pos)
  if not pos or not S.loaded then return end
  local dur = mp.get_property_number("duration") or 0
  if dur <= 0 then return end
  if S.heldAtEnd then
    if pos < dur - 2 then S.heldAtEnd = false end      -- seeked back: hold again at the end next time
    return
  end
  if hasNext() and pos >= dur - 0.6 and not mp.get_property_bool("pause") then
    S.heldAtEnd = true
    mp.set_property_bool("pause", true)
    send("finished", { index = S.index })
  end
end)
-- the next file (Next episode, Episodes menu) plays rather than starting paused
mp.register_event("start-file", function()
  if S.heldAtEnd then S.heldAtEnd = false; mp.set_property_bool("pause", false) end
end)

-- a variant change that froze the picture (time doesn't move for 4 s, not paused, not buffering): same remedy
mp.add_periodic_timer(1, function()
  local w = S.switchWatch
  if not w then return end
  local pos = mp.get_property_number("time-pos")
  local d = mp.get_property_number("duration")
  if d and d > 0 then S.lastDuration = d end
  if now() - w.t > 8 then S.switchWatch = nil; return end
  if pos and pos > w.pos + 0.5 then S.switchWatch = nil; return end
  if now() - w.t > 4 and not mp.get_property_bool("pause") and not mp.get_property_bool("paused-for-cache") then
    msg.warn("variant switch froze playback; switching by reload from now on")
    S.liveSwitchBroken = true
    S.switchWatch = nil
    send("load", { quality = S.quality, start = w.pos, step = S.renditions[w.step] and S.renditions[w.step].id or nil })
  end
end)

---------------------------------------------------------------------------------------------------- Skip intro / Next episode

local overlay = mp.create_osd_overlay("ass-events")
local shown = nil          -- { kind, x0, y0, x1, y1, action }

local function rrect(w, h, r)
  -- a rounded rectangle as an ASS drawing (each corner a bezier through the corner point)
  return string.format("m %d 0 l %d 0 b %d 0 %d 0 %d %d l %d %d b %d %d %d %d %d %d l %d %d b 0 %d 0 %d 0 %d l 0 %d b 0 0 0 0 %d 0",
    r, w - r, w, w, w, r, w, h - r, w, h, w, h, w - r, h, r, h, h, h, h - r, r, r)
end

local function hideButton()
  if shown then
    overlay.data = ""; overlay:update()
    mp.remove_key_binding("nimbus-click"); mp.remove_key_binding("nimbus-enter")
    shown = nil
  end
end

local function showButton(kind, text, action)
  local d = mp.get_property_native("osd-dimensions") or {}
  local W, H = num(d.w, 1280), num(d.h, 720)
  if W < 50 or H < 50 then return end
  local scale = math.max(0.8, math.min(1.6, H / 900))
  local fs = math.floor(22 * scale)
  local bw, bh = math.floor((#text * 11 + 56) * scale), math.floor(50 * scale)
  local x0, y0 = W - bw - math.floor(40 * scale), H - bh - math.floor(130 * scale)
  if shown and shown.kind == kind and shown.W == W and shown.H == H then return end
  overlay.res_x, overlay.res_y = W, H
  overlay.data = string.format("{\\an7\\pos(%d,%d)\\bord0\\shad0\\1c&HFFFFFF&\\1a&H00&\\p1}%s{\\p0}\n" ..
    "{\\an5\\pos(%d,%d)\\bord0\\shad0\\fs%d\\b1\\1c&H111111&\\fnSegoe UI}%s",
    x0, y0, rrect(bw, bh, math.floor(10 * scale)), x0 + bw / 2, y0 + bh / 2, fs, text)
  overlay:update()
  shown = { kind = kind, x0 = x0, y0 = y0, x1 = x0 + bw, y1 = y0 + bh, action = action, W = W, H = H }
  mp.add_key_binding("MBTN_LEFT", "nimbus-click", function()
    local m = mp.get_property_native("mouse-pos") or {}
    if shown and m.x and m.x >= shown.x0 and m.x <= shown.x1 and m.y >= shown.y0 and m.y <= shown.y1 then
      local a = shown.action; hideButton(); a()
    end
  end)
  mp.add_forced_key_binding("ENTER", "nimbus-enter", function() if shown then local a = shown.action; hideButton(); a() end end)
end

-- Detected markers tend to land a second or two late (the fingerprint only matches once the music is loud enough),
-- so the buttons show a little early: same values as the web player, the Mac app and Android.
local INTRO_LEAD, CREDITS_LEAD = 2.5, 4

local skipped = {}
local function markerTick()
  local pos = mp.get_property_number("time-pos")
  local dur = mp.get_property_number("duration") or 0
  if not pos then hideButton(); return end
  local m = S.markers or {}
  for _, k in ipairs({ "recap", "intro" }) do
    local r = m[k]
    if type(r) == "table" and r.start and r["end"] and not skipped[k .. S.index] then
      if pos >= num(r.start, 0) - INTRO_LEAD and pos < num(r["end"], 0) - 1 then
        showButton(k, k == "recap" and "Skip recap" or "Skip intro", function()
          skipped[k .. S.index] = true
          mp.commandv("seek", tostring(r["end"]), "absolute+exact")
        end)
        return
      end
    end
  end
  if hasNext() and dur > 0 then
    local from
    local c = m.credits
    if type(c) == "table" and c.start and num(c.start, 0) > dur * 0.5 then from = math.max(dur * 0.5, num(c.start, 0) - CREDITS_LEAD)
    elseif S.kind == "show" then from = math.max(dur - 60, dur * 0.92) end
    if from and pos >= from then
      showButton("next", "Next episode  ▸", function() send("next", { index = S.index }) end)
      return
    end
  end
  hideButton()
end

mp.add_periodic_timer(0.25, function()
  local ok, err = pcall(markerTick); if not ok then msg.warn(err) end
  ok, err = pcall(autoTick); if not ok then msg.warn(err) end
end)
mp.add_periodic_timer(2, function() pcall(dropWatch); pcall(decideUpscale) end)
mp.observe_property("osd-dimensions", "native", function() hideButton() end)

mp.add_key_binding("v", "nimbus-quality-menu", function() mp.commandv("script-message-to", "nimbus", "quality-menu") end)
mp.add_key_binding("e", "nimbus-episodes-menu", function() mp.commandv("script-message-to", "nimbus", "episodes-menu") end)
mp.add_key_binding("N", "nimbus-next", function() if hasNext() then send("next", { index = S.index }) end end)

-- say "ready" until the app sends init: its IPC connection can open after this script has loaded
local readyTimer
local readyCount = 0
readyTimer = mp.add_periodic_timer(0.25, function()
  readyCount = readyCount + 1
  if S.inited or readyCount > 60 then readyTimer:kill(); return end
  send("ready", { version = 1 })
end)
send("ready", { version = 1 })
