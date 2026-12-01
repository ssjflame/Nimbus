#!/usr/bin/env python3
"""Nimbus Android mockups: static HTML -> PNG -> contact sheets. Run: python3 build.py [outdir]"""
import sys, os, html, hashlib
from pathlib import Path
from playwright.sync_api import sync_playwright
HERE = Path(__file__).resolve().parent
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else HERE.parent / "screens"); OUT.mkdir(parents=True, exist_ok=True)
WM = (HERE / "wordmark-standard.svg").as_uri(); ICON = (HERE / "icon-standard.svg").as_uri()

IC = {  # 24px stroke icons
 "home": '<path d="M3 11.5 12 4l9 7.5M5.5 9.8V20h13V9.8"/>', "search": '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
 "list": '<path d="M5 6h14M5 12h14M5 18h9"/>', "down": '<path d="M12 4v11m0 0-4.5-4.5M12 15l4.5-4.5M5 20h14"/>',
 "play": '<path d="M7 4.5v15l12-7.5z" fill="currentColor" stroke="none"/>', "plus": '<path d="M12 5v14M5 12h14"/>',
 "star": '<path d="m12 3.5 2.6 5.4 5.9.8-4.3 4.1 1 5.8L12 16.9 6.8 19.6l1-5.8L3.5 9.7l5.9-.8z"/>', "back": '<path d="M15 5 8 12l7 7"/>',
 "more": '<circle cx="12" cy="5" r="1.4" fill="currentColor"/><circle cx="12" cy="12" r="1.4" fill="currentColor"/><circle cx="12" cy="19" r="1.4" fill="currentColor"/>',
 "check": '<path d="m5 12.5 4.5 4.5L19 7.5"/>', "cast": '<path d="M4 8V6h16v12h-6M4 12a6 6 0 0 1 6 6M4 15.5a2.5 2.5 0 0 1 2.5 2.5"/>',
 "cc": '<rect x="3" y="5.5" width="18" height="13" rx="2.5"/><path d="M10.5 10.5a2 2 0 1 0 0 3M17 10.5a2 2 0 1 0 0 3"/>',
 "gear": '<circle cx="12" cy="12" r="3"/><path d="M12 3v2.5M12 18.5V21M3 12h2.5M18.5 12H21M5.6 5.6l1.8 1.8M16.6 16.6l1.8 1.8M5.6 18.4l1.8-1.8M16.6 7.4l1.8-1.8"/>',
 "qr": '<rect x="4" y="4" width="6" height="6" rx="1"/><rect x="14" y="4" width="6" height="6" rx="1"/><rect x="4" y="14" width="6" height="6" rx="1"/><path d="M14 14h2.5v2.5M20 14v6h-3M14 20v-1"/>',
 "sun": '<circle cx="12" cy="12" r="3.5"/><path d="M12 3.5v2M12 18.5v2M3.5 12h2M18.5 12h2M6 6l1.4 1.4M16.6 16.6 18 18M6 18l1.4-1.4M16.6 7.4 18 6"/>',
 "vol": '<path d="M4 9.5v5h3.5L12 18V6L7.5 9.5zM15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11"/>',
 "next": '<path d="M5 5v14l10-7zM18.5 5v14"/>', "r10": '<path d="M12 5a7.5 7.5 0 1 0 7.5 7.5"/><path d="M12 2v6l3.5-3z" fill="currentColor"/>',
 "l10": '<path d="M12 5a7.5 7.5 0 1 1-7.5 7.5"/><path d="M12 2v6L8.5 5z" fill="currentColor"/>', "pause": '<path d="M8 5v14M16 5v14" stroke-width="3"/>',
 "lock": '<rect x="5.5" y="10.5" width="13" height="9.5" rx="2"/><path d="M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5"/>', "trash": '<path d="M5 7h14M9.5 7V4.5h5V7M7 7l.8 12.5h8.4L17 7"/>',
 "server": '<rect x="4" y="4.5" width="16" height="6" rx="1.5"/><rect x="4" y="13.5" width="16" height="6" rx="1.5"/><path d="M7.5 7.5h.01M7.5 16.5h.01"/>',
 "phone": '<rect x="7" y="3" width="10" height="18" rx="2.2"/><path d="M11 18h2"/>', "user": '<circle cx="12" cy="8.5" r="3.5"/><path d="M5 20a7 7 0 0 1 14 0"/>',
 "bell": '<path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 2h-15zM10 20.5a2 2 0 0 0 4 0"/>', "x": '<path d="M6 6l12 12M18 6 6 18"/>',
 "fit": '<path d="M4 9V5h4M20 9V5h-4M4 15v4h4M20 15v4h-4"/>', "speed": '<path d="M5 17a8 8 0 1 1 14 0M12 13l3.5-4"/>', "share": '<path d="M12 15V4m0 0L8 8m4-4 4 4M5 13v6h14v-6"/>', "edit": '<path d="M5 19h3.5L19 8.5 15.5 5 5 15.5z"/>', "cam": '<rect x="3.5" y="7" width="17" height="12" rx="2.5"/><circle cx="12" cy="13" r="3.2"/><path d="M9 7l1.2-2h3.6L15 7"/>', "palette": '<circle cx="12" cy="12" r="8.5"/><circle cx="8.5" cy="10" r="1" fill="currentColor"/><circle cx="12" cy="7.5" r="1" fill="currentColor"/><circle cx="15.5" cy="10" r="1" fill="currentColor"/><circle cx="14.5" cy="15" r="2"/>',
 "chev": '<path d="m9 5 7 7-7 7"/>',
 "inbox": '<path d="M4 13.5 6.5 5h11L20 13.5V19H4zM4 13.5h4.5a3.5 3.5 0 0 0 7 0H20"/>', "wifi": '<path d="M3 9a13 13 0 0 1 18 0M6 12.5a8.5 8.5 0 0 1 12 0M9 16a4.2 4.2 0 0 1 6 0"/><circle cx="12" cy="19" r="1" fill="currentColor"/>',
}
def ic(n, s=24, extra=""): return f'<svg class="ic" width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" {extra}>{IC[n]}</svg>'

# invented titles — placeholder art is generated, not real posters
T = [("Salt Harbor","Montserrat",800,205),("Night Orchard","Lora",700,268),("Halcyon Drift","Montserrat",300,188),("Ember Road","Bitter",800,18),
     ("The Quiet Signal","Montserrat",600,150),("Paper Lanterns","Lora",600,340),("Glass Meridian","Montserrat",200,230),("Low Tide","Bitter",700,172),
     ("Kestrel","Montserrat",900,42),("Northbound","Bitter",400,215),("Tin Circus","Lora",700,355),("Violet Hours","Montserrat",500,285),
     ("Atlas of Dust","Bitter",700,30),("Second Sun","Montserrat",800,48),("Wren & Fox","Lora",700,110),("Static Bloom","Montserrat",700,320)]
def artbg(i):
    t, f, w, h = T[i % len(T)]
    seed = int(hashlib.md5(t.encode()).hexdigest(), 16)
    x, y, x2 = 15 + seed % 60, 10 + (seed >> 8) % 40, 30 + (seed >> 16) % 60
    return (f"radial-gradient(120% 90% at {x}% {y}%, hsl({h} 78% 62% / .95), transparent 55%),"
            f"radial-gradient(90% 80% at {x2}% 110%, hsl({(h+50)%360} 70% 38%), transparent 60%),"
            f"linear-gradient(160deg, hsl({(h+320)%360} 45% 16%), hsl({(h+20)%360} 55% 9%))")
def tname(i):
    t, f, w, h = T[i % len(T)]
    return html.escape(t).upper() if (w >= 700 and f != "Lora") else html.escape(t)
def art(i, cls="", label=True, badge="", prog=None, st=""):
    t, f, w, h = T[i % len(T)]
    lab = f'<span class="at" style="font-family:{f};font-weight:{w}">{tname(i)}</span>' if label else ""
    pr = f'<i class="pg"><b style="width:{prog}%"></b></i>' if prog is not None else ""
    return f'<div class="art {cls}" style="{st};background:{artbg(i)}"><i class="grain"></i>{lab}{badge}{pr}</div>'
def fill(i, st=""): return f'<div style="position:absolute;inset:0;{st};background:{artbg(i)}"></div>'
def logo(i, size=40):
    t, f, w, h = T[i % len(T)]
    return f'<span style="font:{w} {size}px/1 {f};letter-spacing:.02em;text-shadow:0 4px 24px rgba(0,0,0,.55)">{tname(i)}</span>'

# ---- original flat avatars (simple friendly characters; our own designs) ----
EYES = '<circle cx="25" cy="35" r="2.6" fill="#1b2230"/><circle cx="39" cy="35" r="2.6" fill="#1b2230"/><path d="M27 41.5q5 4 10 0" stroke="#1b2230" stroke-width="2.2" fill="none" stroke-linecap="round"/>'
def _av(kind, c):
    if kind == "cat":    return f'<path d="M14 30 16 12l12 8zM50 30 48 12 36 20z" fill="{c}"/><circle cx="32" cy="36" r="19" fill="{c}"/>{EYES}<path d="M30 38.5h4l-2 2z" fill="#ff8fab"/>'
    if kind == "bear":   return f'<circle cx="16" cy="19" r="8" fill="{c}"/><circle cx="48" cy="19" r="8" fill="{c}"/><circle cx="32" cy="36" r="20" fill="{c}"/><ellipse cx="32" cy="41" rx="8" ry="6" fill="#fff" opacity=".55"/>{EYES}'
    if kind == "bunny":  return f'<ellipse cx="23" cy="16" rx="5.5" ry="14" fill="{c}"/><ellipse cx="41" cy="16" rx="5.5" ry="14" fill="{c}"/><circle cx="32" cy="39" r="18" fill="{c}"/>{EYES}'
    if kind == "frog":   return f'<circle cx="21" cy="21" r="8" fill="{c}"/><circle cx="43" cy="21" r="8" fill="{c}"/><ellipse cx="32" cy="38" rx="22" ry="17" fill="{c}"/><circle cx="21" cy="21" r="3" fill="#1b2230"/><circle cx="43" cy="21" r="3" fill="#1b2230"/><path d="M22 41q10 7 20 0" stroke="#1b2230" stroke-width="2.2" fill="none" stroke-linecap="round"/>'
    if kind == "robot":  return f'<path d="M32 8v8" stroke="{c}" stroke-width="3"/><circle cx="32" cy="7" r="3.5" fill="#ffd166"/><rect x="13" y="16" width="38" height="36" rx="9" fill="{c}"/><rect x="20" y="28" width="8" height="8" rx="2" fill="#1b2230"/><rect x="36" y="28" width="8" height="8" rx="2" fill="#1b2230"/><rect x="24" y="42" width="16" height="3.5" rx="1.7" fill="#1b2230"/>'
    if kind == "ghost":  return f'<path d="M14 54V30a18 18 0 0 1 36 0v24l-6-5-6 5-6-5-6 5-6-5z" fill="{c}"/>{EYES}'
    if kind == "planet": return f'<circle cx="32" cy="33" r="17" fill="{c}"/><ellipse cx="32" cy="35" rx="28" ry="7" fill="none" stroke="#fff" stroke-width="3" opacity=".8" transform="rotate(-14 32 35)"/>{EYES}'
    if kind == "cloud":  return f'<circle cx="22" cy="38" r="11" fill="{c}"/><circle cx="42" cy="38" r="12" fill="{c}"/><circle cx="32" cy="28" r="14" fill="{c}"/><rect x="18" y="38" width="28" height="12" fill="{c}"/>{EYES}'
    if kind == "star":   return f'<path d="M32 8l7 15 16 2-12 11 3 16-14-8-14 8 3-16L9 25l16-2z" fill="{c}" stroke="{c}" stroke-width="4" stroke-linejoin="round"/>{EYES}'
    if kind == "cactus": return f'<rect x="23" y="12" width="18" height="44" rx="9" fill="{c}"/><path d="M23 38h-5a5 5 0 0 1-5-5v-6M41 32h5a5 5 0 0 0 5-5v-5" stroke="{c}" stroke-width="7" fill="none" stroke-linecap="round"/>{EYES}'
    if kind == "penguin":return f'<ellipse cx="32" cy="35" rx="19" ry="22" fill="#1b2230"/><ellipse cx="32" cy="39" rx="12" ry="16" fill="{c}"/><circle cx="26" cy="29" r="2.6" fill="#fff"/><circle cx="38" cy="29" r="2.6" fill="#fff"/><path d="M28 34h8l-4 5z" fill="#ffb347"/>'
    return f'<ellipse cx="32" cy="34" rx="18" ry="21" fill="{c}"/><ellipse cx="24" cy="33" rx="5" ry="7" fill="#1b2230" transform="rotate(18 24 33)"/><ellipse cx="40" cy="33" rx="5" ry="7" fill="#1b2230" transform="rotate(-18 40 33)"/><path d="M32 13V6" stroke="{c}" stroke-width="3"/><circle cx="32" cy="5" r="3" fill="{c}"/>'
AV = [("cat",168,"#fff7e6"),("robot",262,"#dfe6ff"),("bear",24,"#ffe1c2"),("ghost",320,"#ffffff"),("frog",212,"#b6f0a8"),("planet",285,"#ffd166"),("bunny",345,"#fff"),("cloud",205,"#fff"),
      ("star",250,"#ffd166"),("cactus",40,"#7ddc8a"),("penguin",195,"#fff"),("alien",150,"#c9ffd9"),("cat",300,"#ffd9ec"),("bear",200,"#fff3d6"),("robot",12,"#ffe9e0"),("ghost",230,"#e6f0ff"),
      ("frog",52,"#d9ffb3"),("planet",180,"#ff9ecd"),("bunny",265,"#f1e8ff"),("cloud",330,"#fff"),("star",165,"#fff3b0"),("cactus",275,"#9df0b0"),("penguin",350,"#fff"),("alien",28,"#fff0c9")]
def av(k, s=40, st=""):
    kind, hue, c = AV[k % len(AV)]
    return f'<span class="av" style="width:{s}px;height:{s}px;background:linear-gradient(145deg,hsl({hue} 72% 58%),hsl({(hue+28)%360} 70% 44%));{st}"><svg viewBox="0 0 64 64" width="100%" height="100%">{_av(kind, c)}</svg></span>'

CSS = """
*{box-sizing:border-box;margin:0;padding:0}html,body{height:100%}
body{background:#0c0f14;color:#fff;font-family:Roboto,'DM Sans',sans-serif;font-size:14px;line-height:1.4;overflow:hidden;-webkit-font-smoothing:antialiased}
:root{--bg:#0c0f14;--s1:#151920;--s2:#1d222b;--s3:#2a303b;--line:rgba(255,255,255,.07);--acc:#5ab8ff;--acc2:#8f8cff;--mut:#a4acb9;--dim:#6f7785;--grad:linear-gradient(135deg,#5ab8ff,#8f8cff);--red:#e5484d;--ok:#4cd98a}
.scr{position:relative;width:100%;height:100%;background:var(--bg);display:flex;flex-direction:column;overflow:hidden}
.sb{height:36px;flex:none;display:flex;align-items:center;justify-content:space-between;padding:0 24px;font-size:13px;font-weight:500;position:relative;z-index:6}.sb.ov{position:absolute;top:0;left:0;right:0}
.sb .r{display:flex;gap:6px;align-items:center}.sb .bat{width:22px;height:11px;border:1.5px solid #fff;border-radius:3px;position:relative}.sb .bat:after{content:"";position:absolute;inset:1.5px;right:5px;background:#fff;border-radius:1px}
.gest{position:absolute;left:0;right:0;bottom:7px;display:grid;place-items:center;z-index:9;pointer-events:none}.gest i{width:116px;height:4px;border-radius:2px;background:rgba(255,255,255,.7)}
.body{flex:1;overflow:hidden;position:relative}
.bn{position:absolute;left:0;right:0;bottom:0;height:74px;padding-bottom:18px;display:flex;background:rgba(12,15,20,.78);backdrop-filter:blur(24px) saturate(1.4);z-index:8;border-top:1px solid rgba(255,255,255,.05)}
.bn a{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;font-size:10px;letter-spacing:.02em;color:var(--dim);font-weight:500;position:relative}.bn a.on{color:#fff}
.bn.b a{font-size:0}.bn.b a.on:after{content:"";position:absolute;bottom:6px;width:4px;height:4px;border-radius:50%;background:var(--acc)}
.av{border-radius:24%;display:inline-block;overflow:hidden;flex:none;vertical-align:middle}
h1{font-family:Montserrat;font-weight:800;letter-spacing:-.025em;line-height:1.12}h2{font-family:Montserrat;font-weight:700;font-size:16px;letter-spacing:-.01em}
.mut{color:var(--mut)}.dim{color:var(--dim)}.sm{font-size:12.5px}.xs{font-size:11px}.cap{font-size:11px;font-weight:700;letter-spacing:.1em;color:var(--dim);text-transform:uppercase}
.btn{white-space:nowrap;height:50px;border-radius:12px;display:flex;align-items:center;justify-content:center;gap:8px;font-weight:700;font-size:15px;padding:0 20px}
.btn.p{background:#fff;color:#0b0e13}.btn.a{background:var(--grad);color:#08111c}.btn.g{background:rgba(255,255,255,.1);color:#fff}.btn.o{box-shadow:inset 0 0 0 1.5px rgba(255,255,255,.22);color:#fff}.btn.sm{height:38px;border-radius:10px;font-size:13px;padding:0 14px}.btn.d{background:var(--red);color:#fff}.btn.t{color:var(--mut);font-weight:500}
.chip{height:32px;padding:0 14px;border-radius:16px;box-shadow:inset 0 0 0 1px rgba(255,255,255,.2);display:inline-flex;align-items:center;gap:6px;font-size:13px;font-weight:500;white-space:nowrap}.chip.on{background:#fff;color:#0b0e13;box-shadow:none}.chip.f{background:var(--s2);box-shadow:none}
.chips{display:flex;gap:8px;padding:0 18px;overflow:hidden;align-items:center}
.art{position:relative;border-radius:8px;overflow:hidden;flex:none;display:flex;align-items:flex-end}
.art .grain{position:absolute;inset:0;background:linear-gradient(to top,rgba(0,0,0,.55),transparent 55%)}
.art .at{position:relative;padding:8px 9px;font-size:13px;line-height:1.05;letter-spacing:.02em;text-shadow:0 2px 8px rgba(0,0,0,.6)}
.art .pg{position:absolute;left:0;right:0;bottom:0;height:3px;background:rgba(255,255,255,.25)}.art .pg b{display:block;height:100%;background:var(--grad)}
.art .bd{position:absolute;top:6px;left:6px;font-size:9px;font-weight:700;letter-spacing:.07em;padding:3px 6px;border-radius:4px;background:rgba(10,14,20,.7);backdrop-filter:blur(6px)}
.art .rate{position:absolute;top:6px;right:6px;min-width:28px;height:28px;border-radius:8px;background:var(--grad);color:#08111c;font:800 15px Montserrat;display:grid;place-items:center;padding:0 6px}
.row{margin-top:26px}.rh{display:flex;justify-content:space-between;align-items:center;padding:0 18px 12px}.rh a{color:var(--dim);font-size:12px;display:flex;align-items:center}
.strip{display:flex;gap:8px;padding:0 18px;overflow:hidden}
.g3{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;padding:0 18px}.g3 .art{aspect-ratio:2/3;width:auto}
.land{width:150px;height:84px}.land.w{width:212px;height:119px}.post{width:112px;height:168px}
.top{display:flex;align-items:center;gap:6px;height:52px;padding:0 10px 0 18px;flex:none;position:relative;z-index:5}.ib{width:44px;height:48px;display:grid;place-items:center}.sp{flex:1}
.field{height:56px;border-radius:12px;background:var(--s1);box-shadow:inset 0 0 0 1.5px var(--s3);display:flex;align-items:center;padding:0 16px;gap:10px;font-size:15px}.field.f{box-shadow:inset 0 0 0 1.5px var(--acc)}
.li{display:flex;align-items:center;gap:16px;min-height:58px;padding:6px 18px}.li .t{flex:1}
.sw{width:46px;height:27px;border-radius:14px;background:var(--s3);position:relative;flex:none}.sw:after{content:"";position:absolute;top:3.5px;left:4px;width:20px;height:20px;border-radius:50%;background:#fff}.sw.on{background:var(--acc)}.sw.on:after{left:22px}
.sheet{position:absolute;left:0;right:0;bottom:0;background:var(--s1);border-radius:22px 22px 0 0;padding:10px 0 26px;box-shadow:0 -20px 60px rgba(0,0,0,.6);z-index:7}.grab{width:36px;height:4px;border-radius:2px;background:var(--s3);margin:0 auto 14px}
.scrim{position:absolute;inset:0;background:rgba(5,8,12,.66)}
.seek{height:3px;border-radius:2px;background:rgba(255,255,255,.28);position:relative}.seek b{position:absolute;left:0;top:0;bottom:0;border-radius:2px;background:var(--grad)}.seek i{position:absolute;top:-6px;width:15px;height:15px;border-radius:50%;background:#fff;margin-left:-7px}
.subs{position:absolute;left:8%;right:8%;text-align:center;font-weight:600;line-height:1.25;text-shadow:0 2px 6px #000,0 0 2px #000}
.tag{font-size:9.5px;font-weight:700;box-shadow:inset 0 0 0 1px var(--dim);color:var(--mut);border-radius:3px;padding:2px 5px;letter-spacing:.05em}
.age{font-size:10px;font-weight:800;background:#f5a623;color:#111;border-radius:50%;width:21px;height:21px;display:inline-grid;place-items:center}
.rail{width:76px;flex:none;display:flex;flex-direction:column;align-items:center;gap:4px;padding:10px 0 20px}
.rail a{width:60px;height:56px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;font-size:10px;color:var(--dim)}.rail a.on{color:#fff}
.focus{outline:3px solid #fff;outline-offset:3px;transform:scale(1.05);box-shadow:0 18px 50px rgba(0,0,0,.6)}
.kb{display:inline-flex;align-items:center;height:20px;padding:0 8px;border-radius:10px;background:var(--grad);color:#08111c;font:800 10.5px Montserrat;letter-spacing:.04em;text-transform:lowercase;margin-left:8px;transform:translateY(-1px)}
"""
def page(body): return f'<!doctype html><meta charset="utf-8"><style>{CSS}</style><body>{body}'
def sb(ov=False): return f'<div class="sb {"ov" if ov else ""}"><span>9:41</span><span class="r">' + ic("wifi",15) + '<i class="bat"></i></span></div>'
G = '<div class="gest"><i></i></div>'
def bn(on, kind="a"):
    items = [("home","Home"),("search","Search"),("list","My Lists"),("down","Downloads")]
    sz = 24 if kind == "a" else 26
    h = "".join(f'<a class="{"on" if n==on else ""}">{ic(i, sz)}{n}</a>' for i,n in items)
    ring = "box-shadow:0 0 0 2px #fff;" if on == "You" else ""
    h += f'<a class="{"on" if on=="You" else ""}">{av(0, sz, "border-radius:50%;" + ring)}You</a>'
    return f'<nav class="bn {"b" if kind=="b" else ""}">{h}</nav>'
def phone(body, nav=None, bar="a", ov=False):
    return page(f'<div class="scr">{sb(ov)}<div class="body">{body}</div>{bn(nav,bar) if nav else ""}{G}</div>')
def topbar(kids=False, solid=False, chips=True):
    k = '<span class="kb">kids</span>' if kids else ""
    c = '<div class="chips" style="padding-bottom:10px"><span class="chip">Shows</span><span class="chip">Films</span><span class="chip">Categories ▾</span></div>' if chips else ""
    return f'<div style="{"background:var(--bg);" if solid else ""}position:relative;z-index:5"><div class="top"><img src="{WM}" style="height:24px">{k}<span class="sp"></span><span class="ib">{ic("cast",22)}</span><span class="ib">{ic("search",22)}</span></div>{c}</div>'
def more_link(): return "<a>View more" + ic("chev",13) + "</a>"
def row(title, items, cls="land", more=True, **kw):
    return f'<div class="row"><div class="rh"><h2>{title}</h2>{more_link() if more else ""}</div><div class="strip">' + "".join(art(i, cls, **kw) if isinstance(i,int) else i for i in items) + '</div></div>'
def grid(items, badge=lambda n: "", title=None, more=False):
    h = f'<div class="rh"><h2>{title}</h2>{more_link() if more else ""}</div>' if title else ""
    return f'<div class="row">{h}<div class="g3">' + "".join(art(i, badge=badge(n)) for n,i in enumerate(items)) + '</div></div>'
def thumb(i, w=112, h=63, prog=None): return art(i, label=False, prog=prog, st=f"width:{w}px;height:{h}px")
def li(icon, title, sub="", right="", color=""):
    s = f'<div class="xs mut">{sub}</div>' if sub else ""
    return f'<div class="li"><span style="color:{color or "var(--mut)"};display:grid;width:22px">{ic(icon,22) if icon else ""}</span><div class="t">{title}{s}</div>{right}</div>'
CH = f'<span class="dim" style="display:grid">{ic("chev",17)}</span>'

S = {}; P = (412, 915, 2)
# ---------- welcome (3 animation keyframes) ----------
def welcome(k):
    wm_o, wm_s, copy_o, btn_y, btn_o, drift = [(0.0,.92,0,24,0,0),(1,1,0,24,0,-14),(1,1,1,0,1,-28)][k]
    col = ""
    for c in range(5):
        y = (-60 if c % 2 else -10) + drift * (1 if c % 2 else -1)
        col += f'<div style="display:flex;flex-direction:column;gap:10px;transform:translateY({y}px)">' + "".join(art((c*3+r*5)%16, label=False, st="width:122px;height:180px;border-radius:10px") for r in range(6)) + '</div>'
    return phone(f"""<div style="position:absolute;inset:-36px -110px 0;display:flex;gap:10px;justify-content:center;transform:rotate(-8deg) scale(1.12);opacity:.95">{col}</div>
 <div style="position:absolute;inset:-36px 0 0;background:radial-gradient(80% 42% at 50% 44%,rgba(12,15,20,.82),rgba(12,15,20,.5) 75%),linear-gradient(to top,var(--bg) 18%,transparent 48%),linear-gradient(to bottom,rgba(12,15,20,.7),transparent 30%)"></div>
 <div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;padding:0 24px 40px">
 <div style="flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:18px"><img src="{WM}" style="width:232px;opacity:{wm_o};transform:scale({wm_s})">
 <p style="font-size:16px;color:#d6dbe4;text-align:center;opacity:{copy_o}">Your films and shows. Your server.</p></div>
 <div style="width:100%;display:flex;flex-direction:column;gap:10px;opacity:{btn_o};transform:translateY({btn_y}px)"><div class="btn p">Connect to a server</div><div class="btn g">Sign in to Nimbus-Mac <span class="dim" style="font-weight:400">· found nearby</span></div></div></div>""", ov=True)
for k in range(3): S[f"p01_welcome_{k+1}"] = (welcome(k), *P)
boxes = ""
for i, c in enumerate("482   "):
    boxes += f'<span style="width:46px;height:58px;border-radius:12px;background:var(--s1);box-shadow:inset 0 0 0 1.5px {"var(--acc)" if i==3 else "transparent"};display:grid;place-items:center;font:700 25px Montserrat">{c}</span>' + ('<i style="width:8px"></i>' if i == 2 else "")
S["p02_pair"] = (phone(f"""<div class="top" style="padding-left:6px"><span class="ib">{ic("back")}</span></div><div style="padding:6px 24px 44px;display:flex;flex-direction:column;gap:20px;height:calc(100% - 52px)">
 <div><h1 style="font-size:26px">Connect to your server</h1><p class="mut" style="margin-top:8px">On the server, open <b style="color:#fff">Settings → Account → Add a device</b>.</p></div>
 <div style="height:236px;border-radius:18px;position:relative;overflow:hidden;background:#05070a;display:grid;place-items:center"><div style="width:150px;height:150px;border-radius:22px;box-shadow:0 0 0 3px #fff,0 0 0 400px rgba(0,0,0,.35);display:grid;place-items:center;color:var(--dim)">{ic("qr",40)}</div><span class="xs" style="position:absolute;bottom:14px;color:#d6dbe4">Point the camera at the QR code</span></div>
 <div style="display:flex;align-items:center;gap:12px" class="dim sm"><i style="flex:1;height:1px;background:var(--line)"></i>or type the 6-digit code<i style="flex:1;height:1px;background:var(--line)"></i></div>
 <div style="display:flex;gap:8px;justify-content:center">{boxes}</div>
 <div style="flex:1"></div><div class="btn t sm">Enter a server address instead</div><div class="btn p" style="opacity:.35">Connect</div></div>"""), *P)
S["p03_signin"] = (phone(f"""<div class="top" style="padding-left:6px"><span class="ib">{ic("back")}</span></div><div style="padding:6px 24px 44px;display:flex;flex-direction:column;gap:18px;height:calc(100% - 52px)">
 <div><h1 style="font-size:26px">Sign in</h1><p class="sm" style="margin-top:8px;color:var(--ok)">● Albert's Nimbus · connected securely</p></div>
 <div><div class="sm mut" style="margin:0 0 6px 2px">Name</div><div class="field">albert</div></div>
 <div><div class="sm mut" style="margin:0 0 6px 2px">Password</div><div class="field f">••••••••••<span style="width:2px;height:22px;background:var(--acc)"></span></div></div>
 <p class="dim sm">You only sign in once on this phone.</p>
 <div style="flex:1"></div><div class="btn t sm">I have an invite code</div><div class="btn p">Sign in</div></div>"""), *P)
names = ["Capybara","Mum","Dad","Ana","Radu","Ioana","Vlad","Kids","Guest","Mara"]
def prof(n, k, s=92):
    extra = ic("lock",11) if n in ("Mum","Dad") else ('<span class="kb" style="margin:0;height:16px;font-size:9px">kids</span>' if n == "Kids" else "")
    return f'<div style="display:flex;flex-direction:column;align-items:center;gap:8px;width:{s}px">{av(k,s,"border-radius:18%")}<span class="sm" style="color:#d6dbe4;display:flex;align-items:center;gap:4px">{n}{extra}</span></div>'
S["p04_profiles"] = (phone(f"""<div style="height:100%;display:flex;flex-direction:column;align-items:center;padding:14px 20px 44px"><div style="width:100%;display:flex;justify-content:flex-end"><span class="btn t sm">{ic("edit",16)}Edit</span></div><img src="{WM}" style="width:104px;margin-top:4px">
 <h1 style="font-size:22px;margin:30px 0 26px;font-weight:700">Who's watching?</h1>
 <div style="display:flex;flex-wrap:wrap;gap:20px 22px;justify-content:center;width:320px">{"".join(prof(n,i) for i,n in enumerate(names))}</div><div style="flex:1"></div>
 <div class="btn o sm">Manage profiles</div><p class="dim xs" style="margin-top:10px">10 of 10 profiles</p></div>"""), *P)
def pick(a, b): return "".join(av(k, 78, "border-radius:18%;" + ("box-shadow:0 0 0 3px var(--bg),0 0 0 5px #fff;" if k == 0 else "")) for k in range(a, b))
S["p05_avatars"] = (phone(f"""<div class="top" style="padding-left:6px"><span class="ib">{ic("back")}</span><b style="flex:1;font-size:17px">Choose an avatar</b><span class="btn t sm" style="color:var(--acc);font-weight:700">Done</span></div>
 <div style="padding:6px 18px"><div style="display:flex;gap:16px;align-items:center;margin-bottom:20px">{av(0,96,"border-radius:18%")}<div style="flex:1"><div class="field" style="height:48px">Capybara</div><div class="btn g sm" style="margin-top:10px">{ic("cam",18)}Upload a photo</div></div></div>
 <div class="cap" style="margin-bottom:12px">Animals</div><div style="display:flex;flex-wrap:wrap;gap:14px 15px">{pick(0,8)}</div>
 <div class="cap" style="margin:22px 0 12px">Characters & things</div><div style="display:flex;flex-wrap:wrap;gap:14px 15px">{pick(8,20)}</div></div>"""), *P)
# ---------- home ----------
SPC = '<div style="height:36px"></div>'
def hero(i=3, h=540, mt=-176, meta="Thriller · 2025 · 1h 55m", age='<span class="age">15</span>'):
    return f"""<div style="position:relative;height:{h}px;margin-top:{mt}px">{fill(i)}<div style="position:absolute;inset:0;background:linear-gradient(to bottom,rgba(12,15,20,.55),transparent 26%,transparent 50%,var(--bg) 97%)"></div>
 <div style="position:absolute;left:0;right:0;bottom:8px;display:flex;flex-direction:column;align-items:center;gap:12px;padding:0 18px">{logo(i,42)}
 <span class="sm" style="color:#d6dbe4;display:flex;gap:8px;align-items:center">{meta} {age}</span>
 <div style="display:flex;gap:10px;width:100%"><div class="btn p" style="flex:1;height:46px">{ic("play",20)}Play</div><div class="btn g" style="flex:1;height:46px;backdrop-filter:blur(12px)">{ic("plus",20)}My List</div></div></div></div>"""
def home(bar): return phone(SPC + topbar() + hero() + row("Continue Watching for Capybara",[art(7,"land w",prog=62),art(5,"land w",prog=20)]), "Home", bar, ov=True)
S["p06_home_a"] = (home("a"), *P); S["p07_home_b"] = (home("b"), *P)
top10 = [f'<div style="display:flex;align-items:flex-end;flex:none"><span style="font:900 88px/0.78 Montserrat;-webkit-text-stroke:2px #7f8898;color:var(--bg);margin-right:-12px;padding-left:2px">{n}</span>{art(i,"post")}</div>' for n,i in ((1,4),(2,11),(3,6))]
S["p08_home_scrolled"] = (phone(topbar(solid=True, chips=False) + '<div style="margin-top:-18px">' + grid([1,8,10,2,6,11], lambda n: '<span class="bd">NEW</span>' if n<2 else "", "Recently Added", True) + row("Trending",[4,12,13],"land w") + row("Top 10 Shows This Week", top10, more=False) + '</div>', "Home"), *P)
# ---------- details ----------
def eprow(n,t,m,x,i,c,k=5):
    return f'<div class="li" style="padding:9px 18px;gap:14px">{thumb(k,118,66,prog=40 if x.endswith("left") else None)}<div class="t"><b style="font-weight:500">{n}. {t}</b><div class="xs mut">{m}m{" · "+x if x else ""}</div></div><span class="ib" style="width:36px;color:{c}">{ic(i,21)}</span></div>'
EPS = [(1,"The Lamp Maker",48,"Watched","check","var(--ok)"),(2,"Smoke on Water",51,"32m left","check","var(--ok)"),(3,"Counting Stars",47,"","down","var(--mut)"),(4,"A Borrowed Sky",52,"","down","var(--mut)")]
eps = "".join(eprow(*e) for e in EPS)
def acts(items): return '<div style="display:flex;gap:34px;margin:16px 0 4px;padding-left:6px" class="xs">' + "".join(f'<span style="display:flex;flex-direction:column;align-items:center;gap:5px;min-width:44px;height:48px;justify-content:center;color:#d6dbe4">{ic(i,23)}{t}</span>' for i,t in items) + '</div>'
ACT3 = (("plus","My List"),("star","Rate"),("share","Share"))
def dhead(i, h=300): return f"""<div style="position:relative;height:{h}px">{fill(i)}<div style="position:absolute;inset:0;background:linear-gradient(to bottom,rgba(12,15,20,.5),transparent 30%,var(--bg) 98%)"></div>
 <div class="top" style="position:absolute;top:36px;left:0;right:0;padding-left:6px"><span class="ib">{ic("back")}</span><span class="sp"></span><span class="ib">{ic("cast",22)}</span></div></div>"""
S["p09_details_show"] = (phone(dhead(5) + f"""<div style="padding:0 18px;margin-top:-64px;position:relative">{logo(5,36)}
 <div class="sm mut" style="display:flex;gap:8px;align-items:center;margin:10px 0 16px">2024 · 2 Seasons <span class="age">12</span><span class="tag">4K</span><span class="tag">HDR</span><span class="tag">ATMOS</span></div>
 <div class="btn p">{ic("play",20)}Resume S2:E2</div><div class="btn g" style="margin-top:8px">{ic("down",20)}Download season 2</div>
 <p class="sm" style="color:#c9cfd9;margin-top:14px">A lamp maker's daughter inherits a workshop and a secret that lights up the whole river town.</p>
 {acts(ACT3)}</div>
 <div style="display:flex;align-items:center;padding:14px 18px 4px"><h2>Episodes</h2><span class="sp"></span><span class="chip f">Season 2 ▾</span></div>
 <div class="sm" style="padding:2px 18px 4px;color:var(--acc)">2 new episodes · S2E5–E6</div>{eps}""", ov=True), *P)
def collcard(i,l,t,y): return f'<div style="flex:1">{art(i, st="height:104px;width:100%")}<div style="padding:9px 2px"><div class="cap" style="color:var(--acc)">{l}</div><b style="font-weight:500">{t}</b><div class="xs mut">{y}</div></div></div>'
def rnum(n, on, bg="var(--s1)"): return f'<span style="flex:1;height:42px;border-radius:10px;display:grid;place-items:center;font:700 14px Montserrat;background:{"var(--grad)" if on else bg};color:{"#08111c" if on else "#c9cfd9"}">{n}</span>'
S["p10_details_film"] = (phone(f"""<div class="top" style="padding-left:6px"><span class="ib">{ic("back")}</span><b style="flex:1;font-size:16px">Kestrel Rising</b><span class="ib">{ic("cast",22)}</span></div>
 <div style="padding:6px 18px 0"><div style="display:flex;align-items:baseline;margin-bottom:10px"><h2>Your rating</h2><span class="sp"></span><span class="sm dim">TMDB 7.4</span></div>
 <div style="display:flex;gap:5px">{"".join(rnum(n, n==8) for n in range(1,11))}</div></div>
 <div class="row"><div class="rh"><h2>The Kestrel Collection <span class="dim sm" style="font-weight:400">· Film 2 of 3</span></h2></div><div style="display:flex;gap:10px;padding:0 18px">{collcard(8,"Previous","Kestrel","2019 · In your library")}{collcard(13,"Next","Kestrel: Second Sun","Coming 2027")}</div></div>"""
 + grid([9,3,0,6,11,2], title="More like this", more=True)), *P)
S["p11_details_request"] = (phone(dhead(9) + f"""<div style="padding:0 18px;margin-top:-64px;position:relative">{logo(9,34)}
 <div class="sm mut" style="display:flex;gap:8px;align-items:center;margin:10px 0 16px">2021 · 3 Seasons <span class="age">15</span> · Not on your server</div>
 <div class="btn a">{ic("inbox",20)}Request this show</div><div class="btn g" style="margin-top:8px">{ic("bell",20)}Tell me when it's added</div>
 <p class="sm" style="color:#c9cfd9;margin-top:14px">Two estranged sisters drive a failing bus route to the Arctic coast, one passenger at a time.</p>
 {acts(ACT3)}</div>
 <div class="sheet" style="padding:10px 18px 30px"><div class="grab"></div><h2 style="font-size:18px">Request Northbound</h2><p class="sm mut" style="margin:6px 0 14px">An admin on Albert's Nimbus will be asked to add it.</p>
 <div class="chips" style="padding:0;margin-bottom:14px"><span class="chip on">All seasons</span><span class="chip">Season 1</span><span class="chip">Season 2</span><span class="chip">Season 3</span></div>
 <div class="field" style="color:var(--dim)">Add a note (optional)</div><div class="btn p" style="margin-top:14px">Send request</div></div>""", ov=True), *P)
# ---------- search / lists / ratings ----------
RQ = '<span class="bd" style="color:var(--acc)">REQUEST</span>'
S["p12_search"] = (phone(f"""<div style="padding:8px 18px 14px"><div class="field f" style="height:48px;border-radius:24px">{ic("search",19)}<span>kest</span><span style="width:2px;height:20px;background:var(--acc)"></span><span class="sp"></span>{ic("x",17)}</div></div>
 <div class="chips"><span class="chip on">All</span><span class="chip">On the server</span><span class="chip">Films</span><span class="chip">Shows</span><span class="chip">People</span></div>"""
 + '<div class="row" style="margin-top:18px"><div class="g3">' + "".join(art(i, badge=b) for i,b in ((8,""),(13,'<span class="bd">COMING 2027</span>'),(9,RQ),(2,""),(7,""),(12,RQ),(0,""),(4,""),(15,""))) + '</div></div>', "Search"), *P)
S["p13_lists"] = (phone(f"""<div class="top"><h1 style="font-size:24px">My Lists</h1><span class="sp"></span><span class="ib">{ic("plus")}</span></div>
 <div class="chips"><span class="chip on">Download later</span><span class="chip">Watch with Ana</span><span class="chip">Comfort</span></div>
 <div style="display:flex;align-items:center;padding:18px 18px 0" class="sm"><span class="mut">12 titles · <span style="color:#ffd166">★ 3 priority</span></span><span class="sp"></span><span class="mut">Priority first ▾</span></div>"""
 + '<div style="margin-top:-12px">' + grid([1,4,9,12,6,0,10,15,3], lambda n: '<span class="bd" style="color:#ffd166">★</span>' if n<3 else "") + '</div>', "My Lists"), *P)
def ratecard(i): return f'<div style="width:236px;flex:none">{art(i, st="height:118px;width:100%")}<div style="padding-top:10px;display:grid;grid-template-columns:repeat(5,1fr);gap:5px">' + "".join(f'<span style="height:36px;border-radius:9px;background:var(--s1);display:grid;place-items:center;font:700 13px Montserrat;color:#c9cfd9">{n}</span>' for n in range(1,11)) + '</div></div>'
S["p14_ratings"] = (phone(f"""<div class="top" style="padding-left:6px"><span class="ib">{ic("back")}</span><h1 style="font-size:22px">Ratings</h1></div>"""
 + '<div class="row" style="margin-top:6px"><div class="rh"><h2>Rate what you\'ve finished</h2></div><div class="strip">' + ratecard(7) + ratecard(2) + '</div></div>'
 + '<div style="display:flex;gap:8px;padding:26px 18px 0;align-items:center"><h2>Rated</h2><span class="sp"></span><span class="sm mut">Your rating ▾</span></div><div style="margin-top:-12px">'
 + grid([8,5,0,11,3,14], lambda n: f'<span class="rate">{[10,9,9,8,8,7][n]}</span>') + '</div>'), *P)
# ---------- downloads ----------
def dl(i,t,m,s): return f'<div class="li" style="padding:8px 18px"><span style="width:22px;height:22px;border-radius:50%;box-shadow:inset 0 0 0 2px {"var(--acc)" if s else "var(--s3)"};background:{"var(--acc)" if s else "none"};display:grid;place-items:center;color:#08111c">{ic("check",15) if s else ""}</span>{thumb(i,110,62)}<div class="t"><b style="font-weight:500">{t}</b><div class="xs mut">{m}</div></div></div>'
DL = dl(5,"Paper Lanterns","6 episodes · 9.1 GB",1) + dl(8,"Kestrel","Film · 4K · 14.2 GB",1) + dl(2,"Halcyon Drift","Film · 1080p · 4.4 GB",0) + dl(7,"Low Tide","Downloading 62%",0) + dl(10,"Tin Circus","3 episodes · 2.8 GB",1)
S["p15_downloads"] = (phone(f"""<div class="top"><h1 style="font-size:24px">Downloads</h1><span class="sp"></span><span class="btn t sm" style="color:var(--acc);font-weight:700">Done</span></div>
 <div style="padding:2px 18px 14px"><div style="height:4px;border-radius:2px;background:var(--s2);display:flex;overflow:hidden"><b style="width:15%;background:var(--grad)"></b><b style="width:46%;background:#4a5262"></b></div><div class="xs dim" style="margin-top:8px">Nimbus 38.2 GB · 99 GB free on this phone</div></div>{DL}
 <div class="sheet" style="padding:14px 18px 30px;display:flex;align-items:center;gap:12px;border-radius:18px 18px 0 0"><div style="flex:1"><b>3 selected · 26.1 GB</b><div class="xs mut">Removes from this phone only</div></div><div class="btn d sm">{ic("trash",17)}Delete</div></div>"""), *P)
delrows = "".join(f'<div style="display:flex;justify-content:space-between;padding:7px 0" class="sm"><span>{t}</span><span class="mut">{s}</span></div>' for t,s in (("Paper Lanterns · 6 episodes","9.1 GB"),("Kestrel","14.2 GB"),("Tin Circus · 3 episodes","2.8 GB")))
S["p16_delete_confirm"] = (phone(f"""<div style="opacity:.5"><div class="top"><h1 style="font-size:24px">Downloads</h1></div>{DL}</div><div class="scrim"></div>
 <div class="sheet" style="padding:10px 22px 34px"><div class="grab"></div><h1 style="font-size:22px">Delete 3 downloads?</h1>
 <p class="mut" style="margin:8px 0 16px">Frees <b style="color:#fff">26.1 GB</b> on this phone. Nothing is removed from the server.</p>{delrows}
 <div class="sm mut" style="margin:16px 0 6px 2px">Type <b style="color:#fff">I am sure</b> to confirm</div><div class="field f">I am su<span style="width:2px;height:22px;background:var(--acc)"></span></div>
 <div style="display:flex;gap:10px;margin-top:14px"><div class="btn g" style="flex:1">Cancel</div><div class="btn d" style="flex:1;opacity:.35">Delete</div></div></div>"""), *P)
# ---------- requests / you / settings ----------
def rq(i,t,m,s,c,b=""): return f'<div class="li" style="padding:10px 18px">{art(i,label=False,st="width:58px;height:86px")}<div class="t"><b style="font-weight:500">{t}</b><div class="xs mut">{m}</div><div class="xs" style="margin-top:6px;color:{c};font-weight:600">● {s}</div></div>{b}</div>'
S["p17_requests"] = (phone(f"""<div class="top" style="padding-left:6px"><span class="ib">{ic("back")}</span><h1 style="font-size:22px">Requests</h1></div><div class="chips" style="margin-bottom:8px"><span class="chip on">Mine</span><span class="chip">Everyone's</span></div>"""
 + rq(9,"Northbound","Show · all seasons · 2 days ago","Waiting for an admin","#ffd166") + rq(15,"Static Bloom","Film · 2025 · last week","Approved · downloading","var(--acc)") + rq(14,"Wren & Fox","Show · Season 1","Ready to watch","var(--ok)",f'<span class="ib">{ic("play",22)}</span>') + rq(12,"Atlas of Dust","Film · 2022","Declined · rated 18","var(--red)")
 + f'<div style="position:absolute;left:18px;right:18px;bottom:44px" class="btn p">{ic("plus",20)}Request a title</div>'), *P)
def grp(title, items): return f'<div class="cap" style="padding:22px 18px 4px">{title}</div>' + "".join(items)
def val(v): return f'<span class="mut sm">{v}</span>' + CH
S["p18_you"] = (phone(f"""<div style="position:absolute;inset:-36px 0 auto;height:300px;background:radial-gradient(70% 90% at 50% 0,hsl(168 60% 34% / .55),transparent 70%)"></div>
 <div style="position:relative;display:flex;flex-direction:column;align-items:center;padding:26px 18px 6px">{av(0,104,"border-radius:18%;box-shadow:0 14px 40px rgba(0,0,0,.4)")}<h1 style="font-size:24px;margin-top:14px">Capybara</h1><div class="sm mut" style="margin-top:2px">albert · Owner</div>
 <div style="display:flex;gap:8px;margin-top:14px"><span class="btn g sm">Switch profile</span><span class="btn g sm">{ic("edit",16)}Edit</span></div></div>"""
 + grp("Your stuff",[li("star","Ratings","",val("42")), li("inbox","Requests","",val("2 open"))])
 + grp("This phone",[li("down","Downloads","Wi-Fi only · Smart downloads on",CH), li("palette","Appearance","Nimbus theme · 3 columns",CH), li("phone","Devices","Albert's Nimbus · 4 devices",CH)])
 + grp("Account",[li("lock","Parental controls","",CH), li("user","Account","Password, sign out",CH)]), "You"), *P)
def seg(opts, on): return '<div style="display:flex;background:var(--s1);border-radius:10px;padding:3px">' + "".join(f'<span style="flex:1;height:34px;border-radius:8px;display:grid;place-items:center;font-size:13px;font-weight:{"700" if o==on else "400"};background:{"var(--s3)" if o==on else "none"};color:{"#fff" if o==on else "var(--mut)"}">{o}</span>' for o in opts) + '</div>'
def swatches(hs): return "".join(f'<span style="width:42px;height:42px;border-radius:50%;background:linear-gradient(135deg,hsl({h} 90% 66%),hsl({h2} 85% 66%));{"box-shadow:0 0 0 3px var(--bg),0 0 0 5px #fff" if k==0 else ""}"></span>' for k,(h,h2) in enumerate(hs))
def themecard(n,b,a): return f'<div style="flex:1"><div style="height:118px;border-radius:12px;background:{b};box-shadow:inset 0 0 0 {"2px #fff" if n=="Nimbus" else "1px rgba(255,255,255,.1)"};padding:10px;display:flex;flex-direction:column;gap:6px;justify-content:flex-end"><i style="height:8px;width:60%;border-radius:4px;background:{a}"></i><i style="height:22px;border-radius:5px;background:rgba(255,255,255,.12)"></i></div><div class="sm" style="text-align:center;margin-top:6px">{n}</div></div>'
S["p19_appearance"] = (phone(f"""<div class="top" style="padding-left:6px"><span class="ib">{ic("back")}</span><b style="flex:1;font-size:17px">Appearance</b></div><div style="padding:0 18px;display:flex;flex-direction:column;gap:22px">
 <div style="display:flex;gap:10px">{themecard("Nimbus","#0c0f14","linear-gradient(90deg,#5ab8ff,#8f8cff)")}{themecard("Midnight","#000","#fff")}{themecard("Ember","#160d0b","linear-gradient(90deg,#ff7a45,#ffb347)")}{themecard("Forest","#0a1410","linear-gradient(90deg,#4cd98a,#b6f0a8)")}</div>
 <div><div class="cap" style="margin-bottom:12px">Accent</div><div style="display:flex;gap:14px">{swatches(((205,245),(330,280),(20,45),(150,110),(48,30),(0,350)))}</div></div>
 <div><div class="cap" style="margin-bottom:10px">Grid columns</div>{seg(["1","2","3","4"],"3")}<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:6px;margin-top:12px">{"".join(art(i,label=False,st="height:64px;width:auto") for i in (1,8,10))}</div></div>
 <div><div class="cap" style="margin-bottom:10px">Card style</div>{seg(["Posters","Wide","Titles on art"],"Posters")}</div>
 <div><div class="cap" style="margin-bottom:10px">Corners</div>{seg(["Sharp","Soft","Round"],"Soft")}</div></div>
 <div style="margin-top:8px">{li("gear","Advanced","Change basically anything",CH)}</div>"""), *P)
def adv(t, v, s=None):
    r = f'<span class="sw {s}"></span>' if s is not None else val(v)
    return f'<div class="li" style="min-height:50px"><div class="t">{t}</div>{r}</div>'
S["p20_advanced"] = (phone(f"""<div class="top" style="padding-left:6px"><span class="ib">{ic("back")}</span><b style="flex:1;font-size:17px">Advanced</b><span class="btn t sm">Reset all</span></div>
 <div style="padding:0 18px 4px"><div class="field" style="height:44px;border-radius:22px;color:var(--dim)">{ic("search",18)}Search settings</div></div>"""
 + grp("Home",[adv("Rows and their order","12 rows"),adv("Hero","Trailer, muted"),adv("Recently Added as a grid","","on"),adv("Hide Top 10","","")])
 + grp("Cards",[adv("Tile size","Medium"),adv("Show titles under art","",""),adv("Progress bar colour","Accent"),adv("Badges","Recommended, New, ★")])
 + grp("Type & motion",[adv("Text size","Default"),adv("Font","Montserrat + Roboto"),adv("Animations","Full"),adv("Haptics","","on")])
 + grp("Bars",[adv("Bottom bar","Icons + labels"),adv("Tabs","5 tabs")])), *P)
S["p21_kids"] = (phone(SPC + topbar(kids=True, chips=False) + hero(14, 470, -88, "Adventure · 2024", '<span class="age" style="background:#4cd98a">U</span>') + row("Keep watching",[art(10,"land w",prog=75),art(5,"land w",prog=30)], more=False)
 + f'<div class="xs dim" style="padding:14px 18px 0;display:flex;gap:6px;align-items:center">{ic("lock",13)} U and PG only · PIN needed to switch profile</div>', "Home", ov=True), *P)
# ---------- players ----------
def pctl(pad, bottom, small=False):
    items = (("speed","1×"),("fit","Fit"),("cc","Subtitles"),("list","Episodes"),("next","Next")) if not small else (("speed",""),("fit",""),("cc",""),("list",""),("next",""))
    return f"""<div style="position:absolute;left:{pad}px;right:{pad}px;bottom:{bottom}px"><div style="display:flex;align-items:center;gap:12px" class="xs"><span>18:42</span><div class="seek" style="flex:1"><b style="width:38%"></b><i style="left:38%"></i></div><span class="mut">-29:10</span></div>
 <div style="display:flex;justify-content:space-between;margin-top:6px" class="sm">{"".join(f'<span style="height:48px;min-width:44px;display:flex;align-items:center;justify-content:center;gap:6px">{ic(i,22)}{t}</span>' for i,t in items)}</div></div>"""
def ptop(top, pad=6): return f'<div class="top" style="position:absolute;top:{top}px;left:{pad}px;right:{pad}px;padding-left:0"><span class="ib">{ic("back")}</span><div style="flex:1"><b style="font-size:15px">Low Tide</b><div class="xs mut">S1:E3 “Undertow”</div></div><span class="ib">{ic("cast",22)}</span><span class="ib">{ic("lock",21)}</span></div>'
def pmid(gap=60): return f'<div style="position:absolute;top:50%;left:0;right:0;transform:translateY(-50%);display:flex;justify-content:center;align-items:center;gap:{gap}px">{ic("l10",36)}<span style="width:72px;height:72px;border-radius:50%;background:rgba(255,255,255,.14);backdrop-filter:blur(8px);display:grid;place-items:center">{ic("pause",34)}</span>{ic("r10",36)}</div>'
SHADE = '<div style="position:absolute;inset:0;background:linear-gradient(to bottom,rgba(0,0,0,.6),transparent 28%,transparent 60%,rgba(0,0,0,.8))"></div>'
LINE = "Did you leave the light on for me?"
S["p22_player_portrait"] = (page(f"""<div class="scr" style="background:#000">{sb(True)}<div style="position:absolute;top:340px;left:0;right:0;height:232px">{fill(7)}<div class="subs" style="bottom:14px;font-size:15px">{LINE}</div>{pmid(40)}</div>
 {ptop(40)}{pctl(16,36)}<div class="xs dim" style="position:absolute;top:596px;left:0;right:0;text-align:center">Subtitles 15sp, inside the picture</div>{G}</div>"""), *P)
S["p23_player_sheet"] = (page(f"""<div class="scr" style="background:#000">{sb(True)}<div style="position:absolute;top:36px;left:0;right:0;height:232px">{fill(7)}<div class="subs" style="bottom:14px;font-size:15px">{LINE}</div></div>
 <div class="sheet" style="top:282px;padding:10px 0"><div class="grab"></div><div class="chips" style="margin-bottom:6px"><span class="chip on">Subtitles</span><span class="chip">Audio</span><span class="chip">Picture</span><span class="chip">Speed</span></div>
 {li("check","English","From the file","","var(--acc)")}{li("","English (SDH)","From the file")}{li("","Japanese","Original language")}{li("","Off")}{li("down","Download subtitles…","",CH)}
 <div style="padding:14px 18px"><div class="sm mut" style="display:flex;justify-content:space-between"><span>Size</span><span>Medium</span></div><div class="seek" style="margin-top:14px"><b style="width:50%"></b><i style="left:50%"></i></div>
 <div class="sm mut" style="display:flex;justify-content:space-between;margin-top:24px"><span>Position</span><span>Low</span></div><div class="seek" style="margin-top:14px"><b style="width:30%"></b><i style="left:30%"></i></div>
 <div style="margin-top:24px">{seg(["File's own style","Nimbus style"],"File's own style")}</div></div></div>{G}</div>"""), *P)
def vbar(side, icon, pct): return f'<div style="position:absolute;{side}:30px;top:50%;transform:translateY(-50%);display:flex;flex-direction:column;align-items:center;gap:8px">{ic(icon,18)}<i style="width:3px;height:100px;border-radius:2px;background:rgba(255,255,255,.3);position:relative;display:block"><b style="position:absolute;bottom:0;left:0;right:0;height:{pct}%;background:#fff;border-radius:2px"></b></i></div>'
S["p24_player_landscape"] = (page(f"""<div class="scr" style="background:#000">{fill(7)}{SHADE}{ptop(8,18)}{pmid(70)}{vbar("left","sun",60)}{vbar("right","vol",75)}
 <div class="btn p sm" style="position:absolute;right:30px;bottom:108px">Skip intro</div><div class="subs" style="bottom:104px;font-size:19px">{LINE}</div>{pctl(30,14)}</div>"""), 915, 412, 2)
# ---------- foldable inner 840x900 ----------
F = (840, 900, 2)
def rail(on="Home"):
    return f'<nav class="rail"><img src="{ICON}" style="width:36px;border-radius:10px;margin:4px 0 18px">' + "".join(f'<a class="{"on" if n==on else ""}">{ic(i,24)}{n}</a>' for i,n in (("home","Home"),("search","Search"),("list","My Lists"),("down","Downloads"))) + f'<span class="sp"></span>{av(0,36,"border-radius:50%")}</nav>'
def wide(body, on="Home"): return page(f'<div class="scr">{sb()}<div style="flex:1;display:flex;overflow:hidden">{rail(on)}<div class="body">{body}</div></div>{G}</div>')
def whero(i, h): return f"""<div style="position:relative;height:{h}px;margin:0 18px 0 0;border-radius:18px;overflow:hidden">{fill(i)}<div style="position:absolute;inset:0;background:linear-gradient(90deg,rgba(12,15,20,.85),transparent 60%)"></div>
 <div style="position:absolute;left:28px;bottom:26px;display:flex;flex-direction:column;gap:12px;align-items:flex-start">{logo(i,44)}<span class="sm" style="color:#d6dbe4;display:flex;gap:8px;align-items:center">Thriller · 2025 · 1h 55m <span class="age">15</span></span>
 <div style="display:flex;gap:10px"><div class="btn p" style="height:46px;min-width:150px">{ic("play",20)}Play</div><div class="btn g" style="height:46px;backdrop-filter:blur(12px)">{ic("plus",20)}My List</div></div></div></div>"""
def wrow(t, items, cls, **kw): return row(t, items, cls, **kw).replace('padding:0 18px 12px','padding:0 18px 12px 0').replace('class="strip"','class="strip" style="padding-left:0"')
S["f01_home"] = (wide(whero(3,330) + wrow("Continue Watching for Capybara",[art(7,"land w",prog=62),art(5,"land w",prog=20),art(2,"land w",prog=80),art(9,"land w",prog=10)],"land w") + wrow("Recently Added",[1,8,10,2,6,11,0],"post")), *F)
det = f"""<div style="width:392px;flex:none;background:var(--s1);overflow:hidden;position:relative"><div style="position:relative;height:210px">{fill(5)}<div style="position:absolute;inset:0;background:linear-gradient(to top,var(--s1),transparent 65%)"></div></div>
 <div style="padding:0 18px;margin-top:-46px;position:relative">{logo(5,30)}<div class="sm mut" style="margin:8px 0 14px;display:flex;gap:8px;align-items:center">2024 · 2 Seasons <span class="age">12</span><span class="tag">4K</span></div><div class="btn p" style="height:46px">{ic("play",20)}Resume S2:E2</div><div class="btn g" style="height:46px;margin-top:8px">{ic("down",20)}Download</div>
 {acts(ACT3)}</div><div style="padding:10px 18px 2px"><h2>Episodes</h2></div>{eps}</div>"""
SEL = "box-shadow:0 0 0 2px var(--bg),0 0 0 4px #fff;"
S["f02_two_pane"] = (wide(f"""<div style="display:flex;height:100%"><div style="flex:1;overflow:hidden"><div class="top" style="padding-left:0"><h1 style="font-size:22px">Shows</h1></div>
 <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:8px;padding:6px 18px 0 0">{"".join(art(i, st="aspect-ratio:2/3;" + (SEL if i==5 else "")) for i in (5,1,9,10,14,4,6,11,15))}</div></div>{det}</div>"""), *F)
S["f03_player_episodes"] = (page(f"""<div class="scr" style="background:#000;flex-direction:row"><div style="flex:1;position:relative"><div style="position:absolute;top:290px;left:0;right:0;height:287px">{fill(7)}<div class="subs" style="bottom:16px;font-size:17px">{LINE}</div></div>{ptop(36)}{pctl(20,30,True)}</div>
 <div style="width:330px;background:var(--s1);padding-top:40px"><div style="padding:8px 18px 6px"><h2>Season 1</h2></div>{"".join(eprow(*e, 7) for e in EPS)}</div>{G}</div>"""), *F)
S["f04_tabletop"] = (page(f"""<div class="scr" style="background:#000"><div style="height:447px;position:relative">{fill(7)}<div class="subs" style="bottom:22px;font-size:20px">{LINE}</div></div>
 <div style="height:6px;background:#000"></div>
 <div style="flex:1;background:var(--bg);padding:22px 30px 34px;display:flex;flex-direction:column;gap:16px"><div style="display:flex;align-items:center;gap:10px"><div style="flex:1"><b style="font-size:18px">Low Tide</b><div class="sm mut">S1:E3 “Undertow”</div></div><span class="chip f">{ic("cc",17)}English</span><span class="chip f">{ic("fit",17)}Fit</span><span class="chip f">1×</span></div>
 <div style="display:flex;align-items:center;gap:12px" class="sm"><span>18:42</span><div class="seek" style="flex:1"><b style="width:38%"></b><i style="left:38%"></i></div><span class="mut">-29:10</span></div>
 <div style="display:flex;justify-content:center;align-items:center;gap:60px;flex:1">{ic("l10",42)}<span style="width:88px;height:88px;border-radius:50%;background:#fff;color:#0b0e13;display:grid;place-items:center">{ic("pause",40)}</span>{ic("r10",42)}</div>
 <div style="display:flex;gap:10px"><div class="btn g" style="flex:1">Skip intro</div><div class="btn g" style="flex:1">{ic("list",20)}Episodes</div><div class="btn p" style="flex:1">{ic("next",20)}Next episode</div></div></div>{G}</div>"""), *F)
# ---------- tablet 1280x800 ----------
TB = (1280, 800, 1.5)
S["t01_tablet_home"] = (wide(whero(0,340) + wrow("Continue Watching for Capybara",[art(i,"land w",prog=p) for i,p in ((7,62),(5,20),(2,80),(9,10),(12,45),(4,30))],"land w") + wrow("Recently Added",[1,8,10,2,6,11,0,13,15,3,14],"post")), *TB)
def minicoll(i,l,t): return f'<div style="flex:1">{art(i, st="height:92px;width:100%")}<div class="cap" style="color:var(--acc);margin-top:8px">{l}</div><div class="sm">{t}</div></div>'
S["t02_tablet_details"] = (wide(f"""<div style="position:relative;height:330px;margin-right:18px;border-radius:18px;overflow:hidden">{fill(8)}<div style="position:absolute;inset:0;background:linear-gradient(90deg,rgba(12,15,20,.9),transparent 65%)"></div>
 <div style="position:absolute;left:28px;bottom:24px;width:480px">{logo(8,44)}<div class="sm mut" style="margin:10px 0;display:flex;gap:8px;align-items:center">2023 · 2h 04m <span class="age">15</span><span class="tag">4K</span><span class="tag">ATMOS</span> · Your rating 8</div><p class="sm" style="color:#c9cfd9;margin-bottom:14px">A falconer is pulled back into a smuggling ring she thought she had left behind.</p>
 <div style="display:flex;gap:10px"><div class="btn p" style="height:46px;min-width:160px">{ic("play",20)}Play</div><div class="btn g" style="height:46px">{ic("down",20)}Download</div><div class="btn g" style="height:46px;width:46px;padding:0">{ic("plus",20)}</div><div class="btn g" style="height:46px;width:46px;padding:0">{ic("star",20)}</div></div></div></div>
 <div style="display:flex;gap:28px;margin-top:24px;padding-right:18px"><div style="width:330px;flex:none"><h2 style="margin-bottom:12px">The Kestrel Collection <span class="dim sm" style="font-weight:400">· 2 of 3</span></h2><div style="display:flex;gap:10px">{minicoll(8,"Previous","Kestrel")}{minicoll(13,"Next","Second Sun")}</div></div>
 <div style="flex:1"><h2 style="margin-bottom:12px">More like this</h2><div style="display:grid;grid-template-columns:repeat(6,1fr);gap:8px">{"".join(art(i, st="aspect-ratio:2/3") for i in (9,3,0,6,11,2,4,12,15,10,7,14))}</div></div></div>"""), *TB)
# ---------- TV 960x540dp ----------
TV = (960, 540, 2)
def tvrail(on): return '<nav style="position:relative;z-index:2;width:60px;flex:none;display:flex;flex-direction:column;align-items:center;gap:22px;padding-top:24px;color:var(--dim)">' + f'<img src="{ICON}" style="width:30px;border-radius:8px;margin-bottom:8px">' + "".join(f'<span style="color:{"#fff" if i==on else "inherit"};display:grid">{ic(i,21)}</span>' for i in ("search","home","list","down","gear")) + '</nav>'
S["v01_tv_home"] = (page(f"""<div class="scr" style="flex-direction:row">{fill(3,"left:30%;opacity:.8")}<div style="position:absolute;inset:0;background:linear-gradient(90deg,var(--bg) 32%,transparent 70%),linear-gradient(to top,var(--bg) 24%,transparent 62%)"></div>
 {tvrail("home")}<div style="position:relative;flex:1;padding:34px 0 0 16px;overflow:hidden">{logo(3,42)}<div class="sm mut" style="margin:10px 0;display:flex;gap:8px;align-items:center">Thriller · 2025 · 1h 55m <span class="age">15</span><span class="tag">4K</span><span class="tag">ATMOS</span></div><p class="sm" style="max-width:380px;color:#d5dae3">A courier takes one last job across a burning highway — and finds the cargo is a witness.</p>
 <h2 style="margin:40px 0 12px;font-size:14px">Continue Watching for Capybara</h2><div style="display:flex;gap:12px;padding-left:6px">{art(3,"land w focus",prog=62)}{art(5,"land w",prog=20)}{art(2,"land w",prog=80)}{art(9,"land w",prog=10)}</div>
 <h2 style="margin:24px 0 12px;font-size:14px">Recently Added</h2><div style="display:flex;gap:12px;padding-left:6px">{"".join(art(i,"land w") for i in (1,8,10,6,11))}</div></div></div>"""), *TV)
def tvbtn(i, t, f=False): return f'<div class="btn {"p focus" if f else "g"}" style="height:42px;font-size:14px;border-radius:10px">{ic(i,18)}{t}</div>'
def tvep(n,x,p,m): return f'<div style="width:196px;flex:none">{art(5,label=False,prog=p,st="height:110px;width:100%")}<div class="sm" style="margin-top:6px">{n}. {x}</div><div class="xs dim">{m}</div></div>'
TAB = 'style="box-shadow:0 3px 0 -1px #fff;padding-bottom:6px"'
S["v02_tv_details"] = (page(f"""<div class="scr" style="flex-direction:row">{fill(5,"left:36%;opacity:.85")}<div style="position:absolute;inset:0;background:linear-gradient(90deg,var(--bg) 40%,transparent 78%),linear-gradient(to top,var(--bg) 30%,transparent 70%)"></div>
 <div style="position:relative;padding:40px 0 0 56px;width:100%">{logo(5,44)}<div class="sm mut" style="margin:10px 0 10px;display:flex;gap:8px;align-items:center">2024 · 2 Seasons <span class="age">12</span><span class="tag">4K</span><span class="tag">HDR</span> · Your rating 9</div><p class="sm" style="color:#d5dae3;max-width:400px">A lamp maker's daughter inherits a workshop and a secret that lights up the whole river town.</p>
 <div style="display:flex;gap:10px;margin-top:18px">{tvbtn("play","Resume S2:E2",True)}{tvbtn("plus","My List")}{tvbtn("star","Rate")}{tvbtn("inbox","Request more")}</div>
 <div style="display:flex;gap:22px;margin:30px 0 12px;font:700 14px Montserrat"><span {TAB}>Episodes</span><span class="dim">More like this</span><span class="dim">Details</span><span class="sp"></span><span class="dim sm" style="margin-right:56px;font-weight:400">Season 2 ▾</span></div>
 <div style="display:flex;gap:12px">{tvep(1,"The Lamp Maker",100,"48m · Watched")}{tvep(2,"Smoke on Water",40,"51m · 32m left")}{tvep(3,"Counting Stars",None,"47m")}{tvep(4,"A Borrowed Sky",None,"52m")}{tvep(5,"Paper Boats",None,"49m · New")}</div></div></div>"""), *TV)
def tvcoll(i,l,t,y): return f'<div style="display:flex;gap:12px;align-items:center;margin-bottom:12px">{art(i,label=False,st="width:128px;height:72px")}<div><div class="cap" style="color:var(--acc)">{l}</div><div class="sm">{t}</div><div class="xs dim">{y}</div></div></div>'
S["v03_tv_details_more"] = (page(f"""<div class="scr" style="flex-direction:row"><div style="position:relative;padding:28px 56px 0;width:100%"><div style="display:flex;align-items:baseline;gap:14px">{logo(8,26)}<span class="sm mut">2023 · 2h 04m · Your rating 8</span></div>
 <div style="display:flex;gap:22px;margin:18px 0 16px;font:700 14px Montserrat"><span class="dim">Overview</span><span {TAB}>More like this</span><span class="dim">Details</span></div>
 <div style="display:flex;gap:28px"><div style="width:250px;flex:none"><div class="cap" style="margin-bottom:10px">The Kestrel Collection · 2 of 3</div>{tvcoll(8,"Previous","Kestrel","2019")}{tvcoll(13,"Next","Second Sun","Coming 2027")}</div>
 <div style="flex:1;display:grid;grid-template-columns:repeat(6,1fr);gap:10px">{"".join(art(i, cls="focus" if n==1 else "", st="aspect-ratio:2/3") for n,i in enumerate((9,3,0,6,11,2,4,12,15,10,7,14)))}</div></div></div></div>"""), *TV)
S["v04_tv_player"] = (page(f"""<div class="scr" style="background:#000">{fill(7)}{SHADE}
 <div style="position:absolute;top:28px;left:44px"><b style="font-size:19px">Low Tide</b><div class="sm mut">S1:E3 “Undertow”</div></div><div class="subs" style="bottom:128px;font-size:24px">{LINE}</div>
 <div class="btn p focus sm" style="position:absolute;right:48px;bottom:128px">Skip intro</div>
 <div style="position:absolute;left:44px;right:44px;bottom:30px"><div style="display:flex;align-items:center;gap:14px" class="sm"><span>18:42</span><div class="seek" style="flex:1;height:4px"><b style="width:38%"></b></div><span class="mut">-29:10</span></div>
 <div style="display:flex;gap:8px;margin-top:14px;align-items:center"><span class="btn g sm" style="width:40px;padding:0">{ic("pause",18)}</span><span class="btn g sm">{ic("cc",17)}Subtitles</span><span class="btn g sm">{ic("vol",17)}Audio</span><span class="btn g sm">{ic("fit",17)}Fit</span><span class="sp"></span><span class="btn g sm">{ic("list",17)}Episodes</span><span class="btn g sm">{ic("next",17)}Next</span></div></div></div>"""), *TV)

LABEL = {"p01_welcome_1":"Welcome · 0.0s artwork drifts in","p01_welcome_2":"Welcome · 0.6s wordmark fades + scales in","p01_welcome_3":"Welcome · 1.2s copy fades, buttons rise","p02_pair":"Connect: QR + 6-digit code","p03_signin":"Sign in","p04_profiles":"Who's watching · 10 max",
 "p05_avatars":"Avatar picker + upload photo","p06_home_a":"Home · bottom bar A (icons + labels)","p07_home_b":"Home · bottom bar B (icons + dot)","p08_home_scrolled":"Home · scrolled (grid block)","p09_details_show":"Show details","p10_details_film":"Film · rating, collection, More like this grid",
 "p11_details_request":"Not on server · Request","p12_search":"Search · grid (People is a tab)","p13_lists":"My Lists","p14_ratings":"Ratings","p15_downloads":"Downloads · select","p16_delete_confirm":"Delete · type to confirm",
 "p17_requests":"Requests","p18_you":"You","p19_appearance":"Appearance","p20_advanced":"Advanced","p21_kids":"Kids profile · same look, small kids bubble","p22_player_portrait":"Player · portrait","p23_player_sheet":"Player · subtitles sheet","p24_player_landscape":"Player · landscape (gestures)",
 "f01_home":"Unfolded · Home","f02_two_pane":"Unfolded · grid + details","f03_player_episodes":"Unfolded · player + episodes","f04_tabletop":"Half-folded · tabletop player",
 "t01_tablet_home":"Tablet · Home","t02_tablet_details":"Tablet · film details","v01_tv_home":"Android TV · Home","v02_tv_details":"Android TV · Details (episodes)","v03_tv_details_more":"Android TV · More like this + collection","v04_tv_player":"Android TV · Player"}
SHEETS = {"sheet_phone_1":(["p01_welcome_1","p01_welcome_2","p01_welcome_3","p02_pair","p03_signin","p04_profiles","p05_avatars","p21_kids"],"phone 1/4 · getting in, profiles"),
 "sheet_phone_2":(["p06_home_a","p07_home_b","p08_home_scrolled","p09_details_show","p10_details_film","p11_details_request","p12_search","p13_lists"],"phone 2/4 · Home, details, search, lists"),
 "sheet_phone_3":(["p14_ratings","p15_downloads","p16_delete_confirm","p17_requests","p18_you","p19_appearance","p20_advanced"],"phone 3/4 · ratings, downloads, requests, You, appearance"),
 "sheet_phone_4":(["p22_player_portrait","p23_player_sheet","p24_player_landscape"],"phone 4/4 · player and subtitle sizes"),
 "sheet_foldable":(["p06_home_a","f01_home","f02_two_pane","f03_player_episodes","f04_tabletop"],"foldable · cover screen (phone layout) and unfolded inner screen"),
 "sheet_tablet_tv":(["t01_tablet_home","t02_tablet_details","v01_tv_home","v02_tv_details","v03_tv_details_more","v04_tv_player"],"tablet landscape and Android TV")}
def main():
    only = set(sys.argv[2:])
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        for name, (h, w, ht, dpr) in S.items():
            if only and name not in only: continue
            (OUT / f"{name}.html").write_text(h)
            pg = b.new_page(viewport={"width": w, "height": ht}, device_scale_factor=dpr)
            pg.goto((OUT / f"{name}.html").as_uri()); pg.wait_for_timeout(200); pg.screenshot(path=str(OUT / f"{name}.png")); pg.close()
        for sname, (names, title) in SHEETS.items():
            cells = ""
            for n in names:
                _, w, ht, _ = S[n]
                if sname == "sheet_foldable": dw = 260 if n.startswith("p") else 520
                elif sname == "sheet_tablet_tv": dw = 740
                else: dw = 700 if w > ht else 330
                dh = dw * ht / w
                r = 24 if n[0] in "pf" else 12
                src = (OUT / (n + ".png")).as_uri()
                cells += f'<figure style="margin:0"><div style="width:{dw}px;height:{dh}px;border-radius:{r}px;overflow:hidden;box-shadow:0 0 0 2px #262c37,0 20px 50px rgba(0,0,0,.5)"><img src="{src}" style="width:100%;height:100%;display:block"></div><figcaption style="font:600 15px Montserrat;color:#dfe5ee;margin-top:12px;max-width:{dw}px">{LABEL[n]}</figcaption></figure>'
            cols = {"sheet_foldable":"auto auto auto","sheet_tablet_tv":"auto auto","sheet_phone_4":"auto auto auto"}.get(sname, "repeat(4,auto)")
            doc = f'<!doctype html><meta charset="utf-8"><body style="margin:0;background:#07090c;font-family:Montserrat"><div id="s" style="display:inline-block;padding:34px 38px 40px"><div style="display:flex;align-items:center;gap:18px;margin-bottom:28px"><img src="{WM}" style="height:34px"><span style="font:700 20px Montserrat;color:#fff">{title}</span></div><div style="display:grid;grid-template-columns:{cols};gap:32px 30px;align-items:start;justify-content:start">{cells}</div></div>'
            (OUT / f"{sname}.html").write_text(doc)
            pg = b.new_page(viewport={"width": 2000, "height": 1200}, device_scale_factor=1.25)
            pg.goto((OUT / f"{sname}.html").as_uri()); pg.wait_for_timeout(300); pg.locator("#s").screenshot(path=str(OUT / f"{sname}.png")); pg.close()
        b.close()
main()
