-- Nimbus progress-bar previews for uosc.
--
-- uosc shows a thumbnail above its timeline through the "thumbfast" protocol: it learns the picture size from a
-- `thumbfast-info` message, then sends `script-message-to thumbfast thumb <seconds> <x> <y>` while the pointer is
-- over the bar and `clear` when it leaves. This script answers that protocol with Nimbus's own previews instead of
-- decoding the video a second time: the server makes one picture every few seconds (corners already rounded), the
-- app (src/player.rs) fetches each one as raw BGRA into a folder and tells us, and we draw it with overlay-add.
--
-- From the app:  script-message-to thumbfast nimbus-previews {"interval","count","w","h","dir"} | null
--                script-message-to thumbfast nimbus-tile <i>       (picture i is saved in dir/i.bgra)
-- To the app:    script-message nimbus-preview-tile {"i": i}         (please fetch picture i)

local mp = require "mp"
local utils = require "mp.utils"

local OVERLAY = 46           -- an overlay id nothing else here uses
local P = nil                -- the previews of the current video
local want = nil             -- {i, x, y} the picture uosc asked for last
local shown = nil            -- "i x y" on screen now
local asked = {}             -- pictures requested from the app

local function info()
  local w, h = 0, 0
  if P then w, h = P.w, P.h end
  mp.commandv("script-message", "thumbfast-info", utils.format_json({
    width = w, height = h, disabled = P == nil, available = P ~= nil, socket = "", thumbnail = "", overlay_id = OVERLAY,
  }))
end

local function file_for(i) return P.dir .. "/" .. i .. ".bgra" end

local function exists(path)
  local f = io.open(path, "rb")
  if f then f:close(); return true end
  return false
end

local function clear()
  if shown then mp.command_native({ name = "overlay-remove", id = OVERLAY }); shown = nil end
end

local function draw()
  if not P or not want then return end
  local i, x, y = want.i, want.x, want.y
  local key = i .. " " .. x .. " " .. y
  if shown == key then return end
  local path = file_for(i)
  if not exists(path) then
    if not asked[i] then asked[i] = true; mp.commandv("script-message", "nimbus-preview-tile", utils.format_json({ i = i })) end
    return   -- keep the previous picture until this one arrives
  end
  mp.command_native({ name = "overlay-add", id = OVERLAY, x = x, y = y, file = path, offset = 0, fmt = "bgra",
                      w = P.w, h = P.h, stride = P.w * 4 })
  shown = key
end

mp.register_script_message("thumb", function(seconds, x, y)
  if not P then return end
  local t, px, py = tonumber(seconds), tonumber(x), tonumber(y)
  if not t or not px or not py then return end
  local i = math.floor(t / P.interval)
  if i < 0 then i = 0 end
  if i > P.count - 1 then i = P.count - 1 end
  want = { i = i, x = math.floor(px), y = math.floor(py) }
  draw()
  -- the next ones too, so moving along the bar doesn't wait
  for k = i + 1, math.min(i + 2, P.count - 1) do
    if not asked[k] and not exists(file_for(k)) then asked[k] = true; mp.commandv("script-message", "nimbus-preview-tile", utils.format_json({ i = k })) end
  end
end)

mp.register_script_message("clear", function() want = nil; clear() end)

mp.register_script_message("nimbus-previews", function(json)
  local v = utils.parse_json(json or "")
  clear(); want = nil; asked = {}
  if type(v) == "table" and tonumber(v.interval) and tonumber(v.count) and tonumber(v.w) and tonumber(v.h) and type(v.dir) == "string" then
    P = { interval = tonumber(v.interval), count = math.floor(tonumber(v.count)), w = math.floor(tonumber(v.w)),
          h = math.floor(tonumber(v.h)), dir = v.dir }
  else
    P = nil
  end
  info()
end)

mp.register_script_message("nimbus-tile", function(i)
  local n = tonumber(i)
  if n then asked[n] = nil end
  if want and n == want.i then shown = nil; draw() end
end)

-- uosc may start after us: tell it again once everything has loaded
info()
mp.register_event("file-loaded", info)
