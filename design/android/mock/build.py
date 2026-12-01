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
 "fit": '<path d="M4 9V5h4M20 9V5h-4M4 15v4h4M20 15v4h-4"/>', "speed": '<path d="M5 17a8 8 0 1 1 14 0M12 13l3.5-4"/>', "chev": '<path d="m9 5 7 7-7 7"/>',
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
def art(i, cls="", label=True, badge="", prog=None, extra=""):
    t, f, w, h = T[i % len(T)]
    seed = int(hashlib.md5(t.encode()).hexdigest(), 16)
    x, y, x2 = 15 + seed % 60, 10 + (seed >> 8) % 40, 30 + (seed >> 16) % 60
    bg = (f"radial-gradient(120% 90% at {x}% {y}%, hsl({h} 78% 62% / .95), transparent 55%),"
          f"radial-gradient(90% 80% at {x2}% 110%, hsl({(h+50)%360} 70% 38%), transparent 60%),"
          f"linear-gradient(160deg, hsl({(h+320)%360} 45% 16%), hsl({(h+20)%360} 55% 9%))")
    lab = f'<span class="at" style="font-family:{f};font-weight:{w}">{html.escape(t).upper() if w>=700 and f!="Lora" else html.escape(t)}</span>' if label else ""
    pr = f'<i class="pg"><b style="width:{prog}%"></b></i>' if prog is not None else ""
    return f'<div class="art {cls}" style="background:{bg}" {extra}><i class="grain"></i>{lab}{badge}{pr}</div>'

CSS = """
*{box-sizing:border-box;margin:0;padding:0}html,body{height:100%}
body{background:#0f1218;color:#fff;font-family:Roboto,'DM Sans',sans-serif;font-size:14px;line-height:1.35;overflow:hidden;-webkit-font-smoothing:antialiased}
:root{--bg:#0f1218;--s1:#171b23;--s2:#1f2530;--s3:#2a3140;--line:rgba(255,255,255,.09);--acc:#5ab8ff;--acc2:#8f8cff;--mut:#aab2c0;--dim:#7b8494;--grad:linear-gradient(135deg,#5ab8ff,#8f8cff);--red:#e5484d;--ok:#4cd98a}
.kids{--bg:#101a2c;--s1:#17233b;--s2:#20304f;--acc:#ffd166;--acc2:#ff8fab;--grad:linear-gradient(135deg,#ffd166,#ff8fab)}
.scr{position:relative;width:100%;height:100%;background:var(--bg);display:flex;flex-direction:column;overflow:hidden}
.sb{height:36px;flex:none;display:flex;align-items:center;justify-content:space-between;padding:0 22px;font-size:13px;font-weight:500;position:relative;z-index:5}
.sb .r{display:flex;gap:6px;align-items:center}.sb .bat{width:22px;height:11px;border:1.5px solid #fff;border-radius:3px;position:relative}.sb .bat:after{content:"";position:absolute;inset:1.5px;right:5px;background:#fff;border-radius:1px}
.gest{height:22px;flex:none;display:grid;place-items:center}.gest i{width:120px;height:4px;border-radius:2px;background:rgba(255,255,255,.75)}
.body{flex:1;overflow:hidden;position:relative}
.bn{flex:none;height:68px;display:flex;background:color-mix(in srgb,var(--bg) 88%,#000);border-top:1px solid var(--line)}
.bn a{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;font-size:11px;color:var(--dim);font-weight:500}
.bn a.on{color:#fff}.bn a.on .pill{background:color-mix(in srgb,var(--acc) 26%,transparent);color:var(--acc)}.bn .pill{width:58px;height:30px;border-radius:15px;display:grid;place-items:center}
.av{border-radius:28%;display:grid;place-items:center;font-weight:700;color:#0b0e13;flex:none}
h1{font-family:Montserrat;font-weight:800;letter-spacing:-.02em}h2{font-family:Montserrat;font-weight:700;font-size:17px;letter-spacing:-.01em}
.mut{color:var(--mut)}.dim{color:var(--dim)}.sm{font-size:12px}.xs{font-size:11px}
.btn{white-space:nowrap;height:52px;border-radius:26px;display:flex;align-items:center;justify-content:center;gap:8px;font-weight:700;font-size:15px;padding:0 22px}
.btn.p{background:#fff;color:#0b0e13}.btn.a{background:var(--grad);color:#08111c}.btn.g{background:var(--s2);color:#fff}.btn.o{border:1.5px solid var(--s3);color:#fff}.btn.sm{height:40px;border-radius:20px;font-size:13px;padding:0 16px}.btn.d{background:var(--red);color:#fff}
.chip{height:34px;padding:0 14px;border-radius:17px;background:var(--s2);display:inline-flex;align-items:center;gap:6px;font-size:13px;font-weight:500;white-space:nowrap}.chip.on{background:#fff;color:#0b0e13}
.chips{display:flex;gap:8px;padding:0 16px;overflow:hidden}
.art{position:relative;border-radius:10px;overflow:hidden;flex:none;display:flex;align-items:flex-end}
.art .grain{position:absolute;inset:0;background:linear-gradient(to top,rgba(0,0,0,.6),transparent 55%)}
.art .at{position:relative;padding:8px 9px;font-size:13px;line-height:1.05;letter-spacing:.02em;text-shadow:0 2px 8px rgba(0,0,0,.6)}
.art .pg{position:absolute;left:8px;right:8px;bottom:6px;height:3px;border-radius:2px;background:rgba(255,255,255,.3)}.art .pg b{display:block;height:100%;border-radius:2px;background:var(--grad)}
.art .bd{position:absolute;top:6px;left:6px;font-size:9.5px;font-weight:700;letter-spacing:.06em;padding:3px 6px;border-radius:5px;background:rgba(10,14,20,.72);backdrop-filter:blur(6px)}
.art .bd.red{background:var(--red)}.art .bd.r{left:auto;right:6px}.art .rate{position:absolute;top:6px;right:6px;min-width:30px;height:30px;border-radius:9px;background:var(--grad);color:#08111c;font:800 16px Montserrat;display:grid;place-items:center;padding:0 6px}
.row{margin-top:20px}.row .rh{display:flex;justify-content:space-between;align-items:center;padding:0 16px 10px}.row .rh a{color:var(--mut);font-size:12px;display:flex;align-items:center}
.strip{display:flex;gap:8px;padding:0 16px;overflow:hidden}
.land{width:148px;height:84px}.land.w{width:200px;height:112px}.post{width:108px;height:160px}.post .at{font-size:14px}
.top{display:flex;align-items:center;gap:8px;height:56px;padding:0 8px 0 16px;flex:none}.top .ib{width:48px;height:48px;display:grid;place-items:center;border-radius:24px}.top .sp{flex:1}
.field{height:56px;border-radius:14px;background:var(--s1);border:1.5px solid var(--s3);display:flex;align-items:center;padding:0 16px;gap:10px;font-size:15px}.field.f{border-color:var(--acc)}.field label{position:absolute}
.card{background:var(--s1);border-radius:16px;border:1px solid var(--line)}
.li{display:flex;align-items:center;gap:14px;min-height:60px;padding:8px 16px}.li .t{flex:1}.li + .li{border-top:1px solid var(--line)}
.sw{width:48px;height:28px;border-radius:14px;background:var(--s3);position:relative;flex:none}.sw:after{content:"";position:absolute;top:4px;left:4px;width:20px;height:20px;border-radius:50%;background:#fff}.sw.on{background:var(--acc)}.sw.on:after{left:24px}
.sheet{position:absolute;left:0;right:0;bottom:0;background:var(--s1);border-radius:24px 24px 0 0;padding:10px 0 12px;box-shadow:0 -20px 60px rgba(0,0,0,.6)}.sheet .grab{width:36px;height:4px;border-radius:2px;background:var(--s3);margin:0 auto 12px}
.scrim{position:absolute;inset:0;background:rgba(5,8,12,.62)}
.glow{position:absolute;inset:-10% -30% auto;height:75%;-webkit-mask-image:linear-gradient(#000 40%,transparent);background:radial-gradient(60% 60% at 30% 30%,rgba(90,184,255,.35),transparent 70%),radial-gradient(50% 50% at 80% 20%,rgba(143,140,255,.32),transparent 70%);filter:blur(10px)}
.seek{height:4px;border-radius:2px;background:rgba(255,255,255,.28);position:relative}.seek b{position:absolute;left:0;top:0;bottom:0;border-radius:2px;background:var(--grad)}.seek i{position:absolute;top:-6px;width:16px;height:16px;border-radius:50%;background:#fff;margin-left:-8px}
.subs{position:absolute;left:0;right:0;text-align:center;font-size:17px;font-weight:600;text-shadow:0 2px 6px #000,0 0 2px #000}
.tag{font-size:10px;font-weight:700;border:1px solid var(--dim);color:var(--mut);border-radius:4px;padding:1px 5px;letter-spacing:.04em}
.age{font-size:10px;font-weight:800;background:#f5a623;color:#111;border-radius:50%;width:22px;height:22px;display:inline-grid;place-items:center}
.rail{width:80px;flex:none;display:flex;flex-direction:column;align-items:center;gap:6px;padding:14px 0;border-right:1px solid var(--line)}
.rail a{width:64px;height:60px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;font-size:11px;color:var(--dim);border-radius:16px}.rail a.on{color:var(--acc);background:color-mix(in srgb,var(--acc) 16%,transparent)}
.focus{outline:4px solid #fff;outline-offset:4px;transform:scale(1.06);box-shadow:0 18px 50px rgba(0,0,0,.6)}
"""
def page(body, cls=""):
    body = body.replace('; style="background', ';background')
    return f'<!doctype html><meta charset="utf-8"><style>{CSS}</style><body class="{cls}">{body}'
SB = '<div class="sb"><span>9:41</span><span class="r">' + ic("wifi",15) + '<i class="bat"></i></span></div>'
G = '<div class="gest"><i></i></div>'
def bn(on):
    items = [("home","Home"),("search","Search"),("list","My Lists"),("down","Downloads"),("user","You")]
    return '<nav class="bn">' + "".join(f'<a class="{"on" if n==on else ""}"><span class="pill">{ic(i,22)}</span>{n}</a>' for i,n in items) + '</nav>'
def av(n, hue, s=40): return f'<span class="av" style="width:{s}px;height:{s}px;font-size:{s*.42:.0f}px;background:linear-gradient(135deg,hsl({hue} 85% 68%),hsl({(hue+45)%360} 80% 60%))">{n[0]}</span>'
def row(title, items, cls="land", more=True, **kw):
    return f'<div class="row"><div class="rh"><h2>{title}</h2>{"<a>View more"+ic("chev",14)+"</a>" if more else ""}</div><div class="strip">' + "".join(art(i, cls, **kw) if isinstance(i,int) else i for i in items) + '</div></div>'
def phone(body, nav=None, cls="", sb=True): return page(f'<div class="scr {cls}">{SB if sb else ""}<div class="body">{body}</div>{bn(nav) if nav else ""}{G}</div>', cls)

S = {}  # name -> (html, w, h, dpr)
P = (412, 915, 2)
# ---------- phone ----------
S["p01_welcome"] = (phone(f'''<div class="glow"></div><div style="position:absolute;inset:0;display:flex;flex-direction:column;padding:0 24px 20px">
 <div style="flex:1;display:flex;flex-direction:column;justify-content:center;gap:14px"><img src="{WM}" style="width:190px">
 <h1 style="font-size:30px;line-height:1.1;margin-top:8px">Your films and shows,<br>on your own server.</h1><p class="mut" style="font-size:15px">No company in the middle. Your library lives on a computer you own — this app connects to it.</p></div>
 <div style="display:flex;flex-direction:column;gap:12px">
 <div class="card" style="padding:16px;display:flex;gap:14px;align-items:center;border-color:rgba(90,184,255,.5);background:linear-gradient(135deg,rgba(90,184,255,.14),rgba(143,140,255,.1))">{ic("qr",30)}<div style="flex:1"><b style="font-size:16px">Connect to a server</b><div class="mut sm">Scan a QR code or type a 6‑digit code</div></div>{ic("chev",20)}</div>
 <div class="card" style="padding:16px;display:flex;gap:14px;align-items:center">{ic("wifi",30)}<div style="flex:1"><b style="font-size:16px">Nimbus‑Mac found on this Wi‑Fi</b><div class="mut sm">Tap to sign in</div></div>{ic("chev",20)}</div>
 <p class="dim sm" style="text-align:center;margin-top:6px">Setting up a server? Do that in Nimbus on your computer.</p></div></div>'''), *P)
boxes = "".join(f'<span style="width:48px;height:60px;border-radius:14px;background:var(--s1);border:1.5px solid {"var(--acc)" if i==3 else "var(--s3)"};display:grid;place-items:center;font:700 26px Montserrat">{c}</span>{"<i style=width:6px></i>" if i==2 else ""}' for i,c in enumerate("482   "))
S["p02_pair"] = (phone(f'''<div class="top" style="padding-left:4px"><span class="ib">{ic("back")}</span></div><div style="padding:8px 24px;display:flex;flex-direction:column;gap:18px;height:calc(100% - 56px)">
 <h1 style="font-size:26px">Connect to your server</h1><p class="mut">On the server, open <b style="color:#fff">Settings → Account → Add a device</b>. It shows a QR code and a 6‑digit code.</p>
 <div class="card" style="height:230px;position:relative;overflow:hidden;background:#06080b;display:grid;place-items:center"><div style="width:150px;height:150px;border:3px solid #fff;border-radius:22px;opacity:.9;display:grid;place-items:center;color:var(--mut)">{ic("qr",44)}</div><span class="chip" style="position:absolute;bottom:12px">Point the camera at the QR code</span></div>
 <div style="display:flex;align-items:center;gap:12px" class="dim sm"><i style="flex:1;height:1px;background:var(--line)"></i>or type the code<i style="flex:1;height:1px;background:var(--line)"></i></div>
 <div style="display:flex;gap:8px;justify-content:center">{boxes}</div>
 <div style="flex:1"></div><a class="mut sm" style="text-align:center">Enter a server address instead</a><div class="btn a" style="opacity:.45">Connect</div></div>'''), *P)
S["p03_signin"] = (phone(f'''<div class="glow" style="opacity:.6"></div><div style="position:absolute;inset:0;padding:70px 24px 20px;display:flex;flex-direction:column;gap:16px">
 <div style="display:flex;gap:12px;align-items:center"><span style="width:52px;height:52px;border-radius:15px;background:var(--s2);display:grid;place-items:center">{ic("server",26)}</span><div><b style="font-size:17px">Albert's Nimbus</b><div class="sm" style="color:var(--ok)">● Connected securely · home Wi‑Fi</div></div></div>
 <h1 style="font-size:28px;margin-top:10px">Sign in</h1>
 <div><div class="sm mut" style="margin:0 0 6px 4px">Name</div><div class="field">albert</div></div>
 <div><div class="sm mut" style="margin:0 0 6px 4px">Password</div><div class="field f">••••••••••<span style="width:2px;height:22px;background:var(--acc)"></span></div></div>
 <p class="dim sm">You only sign in once on this phone. Remove it any time from Settings → Devices.</p>
 <div style="flex:1"></div><div class="btn a">Sign in</div><div class="btn o">I have an invite code</div></div>'''), *P)
names = ["Capybara","Mum","Dad","Ana","Radu","Ioana","Vlad","Kids","Guest","Mara","Teo","Bunica","Luca","Sofi","Alex"]
grid = "".join(f'<div style="display:flex;flex-direction:column;align-items:center;gap:6px;width:72px">{av(n,(i*47+140)%360,64)}<span class="sm" style="max-width:72px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{n}{" "+ic("lock",11) if n in ("Dad","Mum") else ""}</span></div>' for i,n in enumerate(names))
S["p04_profiles"] = (phone(f'''<div style="height:100%;display:flex;flex-direction:column;align-items:center;padding:26px 20px 16px"><img src="{WM}" style="width:120px"><h1 style="font-size:24px;margin:26px 0 22px">Who's watching?</h1>
 <div style="display:flex;flex-wrap:wrap;gap:18px 16px;justify-content:center;max-width:372px">{grid}</div><div style="flex:1"></div>
 <p class="dim sm">15 of 15 profiles</p><div class="btn g sm" style="margin-top:10px">Manage profiles</div></div>'''), *P)
hero = f'''<div style="position:relative;height:430px;margin:0 12px;border-radius:22px;overflow:hidden">{art(0,"",False,extra='style2')}'''.replace("style2","").replace('class="art "','class="art " ')
def hero_block(i=3, h=430):
    t,f,w,hu = T[i]
    return f'''<div style="position:relative;height:{h}px;margin:0 12px;border-radius:22px;overflow:hidden"><div style="position:absolute;inset:0;background:{artbg(i)}"></div>
 <div style="position:absolute;inset:0;background:linear-gradient(to top,rgba(10,13,18,.96) 4%,transparent 58%)"></div>
 <div style="position:absolute;left:0;right:0;bottom:16px;display:flex;flex-direction:column;align-items:center;gap:10px;padding:0 16px"><span style="font:800 40px/1 {f};letter-spacing:.02em;text-align:center;text-shadow:0 4px 20px rgba(0,0,0,.5)">{t.upper()}</span>
 <span class="sm mut" style="display:flex;gap:8px;align-items:center">Thriller · 2025 · 1h 55m <span class="age">15</span></span>
 <div style="display:flex;gap:10px;width:100%"><div class="btn p" style="flex:1;height:48px">{ic("play",20)}Play</div><div class="btn g" style="flex:1;height:48px;background:rgba(255,255,255,.16);backdrop-filter:blur(10px)">{ic("plus",20)}My List</div></div></div></div>'''
tb = f'<div class="top"><img src="{WM}" style="height:26px"><span class="sp"></span><span class="ib">{ic("cast")}</span><span class="ib">{av("C",140,32)}</span></div>'
S["p05_home"] = (phone(tb + f'<div class="chips" style="margin-bottom:12px"><span class="chip on">All</span><span class="chip">Shows</span><span class="chip">Films</span><span class="chip">● Available</span><span class="chip">Genres</span></div>' + hero_block() +
 row("Continue Watching for Capybara",[art(7,"land w",prog=62,badge='<span class="bd r">59m left</span>'),art(5,"land w",prog=20,badge='<span class="bd r">S2:E4</span>')]) , "Home"), *P)
S["p06_home_rows"] = (phone(tb + row("Trending",[1,8,10,2],"post") + row("Top 10 Shows This Week",[f'<div style="display:flex;align-items:flex-end;flex:none"><span style="font:900 86px/0.8 Montserrat;-webkit-text-stroke:2px #8792a4;color:var(--bg);margin-right:-8px;padding-left:4px">{n}</span>{art(i,"post")}</div>' for n,i in ((1,4),(2,11),(3,6))], more=False) +
 row("Recommended for you",[12,13,14],"land w",badge='<span class="bd">RECOMMENDED</span>'), "Home"), *P)
eps = "".join(f'''<div class="li" style="padding:10px 16px;gap:12px">{art(5,"",False).replace('class="art "','class="art " style="width:112px;height:63px;').replace('" style="background',';background') }<div class="t"><b>{n}. {t}</b><div class="xs mut">{m}m{" · "+x if x else ""}</div></div><span style="width:48px;height:48px;display:grid;place-items:center;color:{c}">{ic(i,22)}</span></div>''' for n,t,m,x,i,c in ((1,"The Lamp Maker",48,"Watched","check","var(--ok)"),(2,"Smoke on Water",51,"32m left","check","var(--ok)"),(3,"Counting Stars",47,"","down","#fff"),(4,"A Borrowed Sky",52,"New","down","#fff")))
S["p07_details"] = (phone(f'''<div style="position:relative;height:232px">{art(5,"",False).replace('class="art "','class="art " style="position:absolute;inset:0;border-radius:0;').replace('" style="background',';background')}<div style="position:absolute;inset:0;background:linear-gradient(to top,var(--bg),transparent 60%)"></div>
 <div class="top" style="position:absolute;top:0;left:0;right:0;padding-left:4px"><span class="ib" style="background:rgba(0,0,0,.4)">{ic("back")}</span><span class="sp"></span><span class="ib">{ic("cast")}</span><span class="ib">{ic("more")}</span></div></div>
 <div style="padding:0 16px;margin-top:-34px;position:relative"><h1 style="font:600 32px Lora">Paper Lanterns</h1>
 <div class="sm mut" style="display:flex;gap:8px;align-items:center;margin:6px 0 12px">2024 · 2 Seasons <span class="age">12</span><span class="tag">4K</span><span class="tag">HDR</span><span class="tag">ATMOS</span></div>
 <div class="card" style="padding:10px 12px;display:flex;gap:10px;align-items:center;margin-bottom:12px;border-color:rgba(90,184,255,.4)"><span style="color:var(--acc)">{ic("bell",20)}</span><span class="sm" style="flex:1"><b>2 new episodes</b> · S2E5–E6</span><span class="sm" style="color:var(--acc);font-weight:700">Request</span></div>
 <div class="btn p">{ic("play",20)}Resume S2:E2</div>
 <div style="display:flex;justify-content:space-around;margin:12px 0 4px" class="xs mut">{"".join(f'<span style="display:flex;flex-direction:column;align-items:center;gap:4px;width:72px;height:52px;justify-content:center">{ic(i,24)}{t}</span>' for i,t in (("down","Download"),("plus","My List"),("star","Rate"),("more","More")))}</div></div>
 <div class="chips" style="margin-top:8px"><span class="chip on">Episodes</span><span class="chip">More like this</span><span class="chip">Details</span><span class="sp" style="flex:1"></span><span class="chip">Season 2 ▾</span></div>
 <div style="margin-top:6px">{eps}</div>'''), *P)
S["p08_details_film"] = (phone(f'''<div class="top" style="padding-left:4px"><span class="ib">{ic("back")}</span><b style="flex:1;font-size:16px">Kestrel Rising</b><span class="ib">{ic("more")}</span></div>
 <div style="padding:0 16px"><div class="sm mut" style="margin-bottom:10px">…Play · Download · My List · Rate above</div>
 <div style="display:flex;gap:6px;align-items:center;margin-bottom:8px"><h2>Your rating</h2><span class="sp" style="flex:1"></span><span class="sm mut">TMDB 7.4</span></div>
 <div style="display:flex;gap:5px">{"".join(f'<span style="flex:1;height:44px;border-radius:11px;display:grid;place-items:center;font:700 15px Montserrat;background:{"var(--grad)" if n==8 else "var(--s2)"};color:{"#08111c" if n==8 else "#fff"}">{n}</span>' for n in range(1,11))}</div></div>
 <div class="row"><div class="rh"><h2>The Kestrel Collection <span class="dim sm" style="font-weight:400">· Film 2 of 3</span></h2></div><div style="display:flex;gap:10px;padding:0 16px">{"".join(f'<div class="card" style="flex:1;overflow:hidden">{art(i,"",True).replace("class=\"art \"","class=\"art \" style=\"height:98px;border-radius:0;").replace("\" style=\"background",";background")}<div style="padding:10px"><div class="xs" style="color:var(--acc);font-weight:700;letter-spacing:.08em">{l}</div><b>{t}</b><div class="xs mut">{y}</div></div></div>' for i,l,t,y in ((8,"PREVIOUS","Kestrel","2019 · In your library"),(13,"NEXT","Kestrel: Second Sun","Coming 2027")))}</div></div>'''
 + row("More like this",[9,3,0,6],"post", more=True)), *P)
S["p09_search"] = (phone(f'''<div style="padding:8px 16px 12px"><div class="field f" style="border-radius:28px">{ic("search",20)}<span>kest</span><span style="width:2px;height:22px;background:var(--acc)"></span><span style="flex:1"></span>{ic("x",18)}</div></div>
 <div class="chips"><span class="chip on">All</span><span class="chip">On the server</span><span class="chip">Films</span><span class="chip">Shows</span><span class="chip">People</span></div>
 <div style="margin-top:12px">{"".join(f'<div class="li">{art(i,"",False).replace("class=\"art \"","class=\"art \" style=\"width:112px;height:63px;").replace("\" style=\"background",";background")}<div class="t"><b>{t}</b><div class="xs mut">{m}</div></div>{b}</div>' for i,t,m,b in ((8,"Kestrel","Film · 2019 · On the server",f'<span style="width:48px;height:48px;display:grid;place-items:center">{ic("play",22)}</span>'),(13,"Kestrel: Second Sun","Film · Coming 2027",'<span class="chip">Remind</span>'),(9,"Northbound Kestrels","Show · 2021 · Not on the server",'<span class="chip" style="color:var(--acc)">Request</span>'),(2,"Halcyon Drift","Film · 2023 · On the server",f'<span style="width:48px;height:48px;display:grid;place-items:center">{ic("play",22)}</span>')))}</div>
 <div class="row"><div class="rh"><h2>People</h2></div><div class="strip">{"".join(f'<div style="display:flex;flex-direction:column;align-items:center;gap:6px;width:76px"><span style="width:64px;height:64px;border-radius:50%;background:linear-gradient(135deg,hsl({h} 30% 45%),hsl({h} 30% 22%))"></span><span class="xs" style="text-align:center">{n}</span></div>' for n,h in (("Ilse Kestrel",20),("Tom Kest",200),("Mara Voss",280),("Dev Arlen",120)))}</div></div>''', "Search"), *P)
def lgrid(items, badge=lambda i:""): return '<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:8px;padding:0 16px">' + "".join(art(i,"",True,badge=badge(n)).replace('class="art "','class="art " style="aspect-ratio:2/3;').replace('" style="background',';background') for n,i in enumerate(items)) + '</div>'
S["p10_lists"] = (phone(f'''<div class="top"><h1 style="font-size:24px">My Lists</h1><span class="sp"></span><span class="ib">{ic("plus")}</span></div>
 <div class="chips"><span class="chip on">Download later <b class="dim" style="margin-left:2px">12</b></span><span class="chip">Watch with Ana <b class="dim">5</b></span><span class="chip">Comfort <b class="dim">8</b></span></div>
 <div style="display:flex;align-items:center;padding:14px 16px 10px;gap:8px"><span class="sm" style="color:var(--acc);font-weight:700">★ Priority list</span><span class="sp" style="flex:1"></span><span class="chip" style="height:30px">Priority first ▾</span></div>'''
 + lgrid([1,4,9,12,6,0,10,15,3], lambda n: '<span class="bd" style="color:#ffd166">★ PRIORITY</span>' if n<3 else "") , "My Lists"), *P)
S["p11_ratings"] = (phone(f'''<div class="top" style="padding-left:4px"><span class="ib">{ic("back")}</span><h1 style="font-size:22px">Ratings</h1></div>'''
 + f'<div class="row" style="margin-top:4px"><div class="rh"><h2>Rate what you\'ve finished</h2></div><div class="strip">{"".join(f"""<div class="card" style="width:230px;flex:none;overflow:hidden">{art(i,"",True).replace('class="art "','class="art " style="height:110px;border-radius:0;').replace('" style="background',';background')}<div style="padding:10px;display:grid;grid-template-columns:repeat(5,1fr);gap:5px">{"".join(f'<span style="height:36px;border-radius:9px;background:var(--s2);display:grid;place-items:center;font:700 13px Montserrat">{n}</span>' for n in range(1,11))}</div><div class="xs dim" style="text-align:center;padding-bottom:10px">Not now</div></div>""" for i in (7,2))}</div></div>'
 + '<div style="display:flex;gap:8px;padding:18px 16px 10px"><span class="chip on">All</span><span class="chip">Films</span><span class="chip">Shows</span><span style="flex:1"></span><span class="chip">Your rating ▾</span></div>'
 + lgrid([8,5,0,11,3,14], lambda n: f'<span class="rate">{[10,9,9,8,8,7][n]}</span>')), *P)
S["p12_downloads"] = (phone(f'''<div class="top"><h1 style="font-size:24px">Downloads</h1><span class="sp"></span><span class="chip on" style="margin-right:8px">Done</span></div>
 <div style="padding:0 16px 6px"><div class="card" style="padding:14px"><div style="display:flex;justify-content:space-between" class="sm"><b>On this phone</b><span class="mut">38.2 GB of 256 GB</span></div><div style="height:8px;border-radius:4px;background:var(--s3);margin-top:10px;display:flex;overflow:hidden"><b style="width:15%;background:var(--grad)"></b><b style="width:46%;background:#4a5262"></b></div><div class="xs dim" style="margin-top:8px">■ Nimbus 38.2 GB · ■ Other apps 117 GB · Smart downloads on</div></div></div>
 {"".join(f'<div class="li"><span style="width:24px;height:24px;border-radius:7px;border:2px solid {"var(--acc)" if s else "var(--s3)"};background:{"var(--acc)" if s else "none"};display:grid;place-items:center;color:#08111c">{ic("check",16) if s else ""}</span>{art(i,"",False).replace("class=\"art \"","class=\"art \" style=\"width:104px;height:58px;").replace("\" style=\"background",";background")}<div class="t"><b>{t}</b><div class="xs mut">{m}</div></div></div>' for i,t,m,s in ((5,"Paper Lanterns","6 episodes · 9.1 GB",1),(8,"Kestrel","Film · 4K · 14.2 GB",1),(2,"Halcyon Drift","Film · 1080p · 4.4 GB",0),(7,"Low Tide","Downloading 62% · 3.1 of 5 GB",0),(10,"Tin Circus","3 episodes · 2.8 GB",1)))}
 <div class="sheet" style="padding:12px 16px 14px;display:flex;align-items:center;gap:12px;border-top:1px solid var(--line)"><div style="flex:1"><b>3 selected · 26.1 GB</b><div class="xs mut">Removes from this phone only</div></div><div class="btn d sm">{ic("trash",18)}Delete…</div></div>''', "Downloads"), *P)
S["p13_delete_confirm"] = (phone(f'''<div style="filter:blur(2px);opacity:.5;padding:60px 16px"><h1>Downloads</h1></div><div class="scrim"></div>
 <div class="sheet" style="padding:10px 20px 18px"><div class="grab"></div><h1 style="font-size:22px">Delete 3 downloads?</h1>
 <p class="mut" style="margin:8px 0 14px">This frees <b style="color:#fff">26.1 GB</b> on this phone. Nothing is removed from the server — you can download them again any time.</p>
 <div class="card" style="padding:4px 0;margin-bottom:14px">{"".join(f'<div class="li" style="min-height:44px"><span class="t">{t}</span><span class="mut sm">{s}</span></div>' for t,s in (("Paper Lanterns · 6 episodes","9.1 GB"),("Kestrel","14.2 GB"),("Tin Circus · 3 episodes","2.8 GB")))}</div>
 <div class="sm mut" style="margin:0 0 6px 4px">Type <b style="color:#fff">I am sure</b> to confirm</div><div class="field f">I am su<span style="width:2px;height:22px;background:var(--acc)"></span></div>
 <div style="display:flex;gap:10px;margin-top:14px"><div class="btn g" style="flex:1">Cancel</div><div class="btn d" style="flex:1;opacity:.4">Delete</div></div></div>'''), *P)
def player(w, h, land=True, sheet=False, top=None):
    base = f'''<div style="position:absolute;inset:0;background:#000">{art(7,"",False).replace('class="art "','class="art " style="position:absolute;inset:0;border-radius:0;').replace('" style="background',';background')}<div style="position:absolute;inset:0;background:linear-gradient(to bottom,rgba(0,0,0,.65),transparent 28%,transparent 62%,rgba(0,0,0,.8))"></div></div>
 <div class="top" style="position:absolute;top:{8 if land else 36}px;left:{16 if land else 0}px;right:{16 if land else 0}px;padding-left:4px"><span class="ib">{ic("back")}</span><div style="flex:1"><b style="font-size:16px">Low Tide</b><div class="xs mut">S1:E3 “Undertow”</div></div><span class="tag" style="margin-right:6px">4K HDR</span><span class="ib">{ic("cast")}</span><span class="ib">{ic("lock")}</span></div>
 <div style="position:absolute;top:50%;left:0;right:0;transform:translateY(-50%);display:flex;justify-content:center;align-items:center;gap:{64 if land else 36}px"><span>{ic("l10",38)}</span><span style="width:76px;height:76px;border-radius:50%;background:rgba(255,255,255,.16);backdrop-filter:blur(8px);display:grid;place-items:center">{ic("pause",36)}</span><span>{ic("r10",38)}</span></div>'''
    if land: base += f'''<div style="position:absolute;left:26px;top:50%;transform:translateY(-50%);display:flex;flex-direction:column;align-items:center;gap:8px" class="xs">{ic("sun",20)}<i style="width:4px;height:110px;border-radius:2px;background:rgba(255,255,255,.3);position:relative;display:block"><b style="position:absolute;bottom:0;left:0;right:0;height:60%;background:#fff;border-radius:2px"></b></i></div>
 <div style="position:absolute;right:26px;top:50%;transform:translateY(-50%);display:flex;flex-direction:column;align-items:center;gap:8px" class="xs">{ic("vol",20)}<i style="width:4px;height:110px;border-radius:2px;background:rgba(255,255,255,.3);position:relative;display:block"><b style="position:absolute;bottom:0;left:0;right:0;height:75%;background:#fff;border-radius:2px"></b></i></div>
 <div class="btn p sm" style="position:absolute;right:28px;bottom:104px">Skip intro</div>'''
    base += f'''<div class="subs" style="bottom:{112 if land else 190}px">Did you leave the light on<br>for me?</div>
 <div style="position:absolute;left:{28 if land else 16}px;right:{28 if land else 16}px;bottom:{18 if land else 40}px"><div style="display:flex;align-items:center;gap:12px" class="sm"><span>18:42</span><div class="seek" style="flex:1"><b style="width:38%"></b><i style="left:38%"></i></div><span class="mut">-29:10</span></div>
 <div style="display:flex;justify-content:space-between;margin-top:8px" class="sm">{"".join(f'<span style="height:48px;display:flex;align-items:center;gap:6px;padding:0 6px">{ic(i,22)}{t}</span>' for i,t in (("speed","1×"),("fit","Fit"),("cc","Subtitles & audio"),("list","Episodes"),("next","Next")))}</div></div>'''
    if sheet: base = f'''<div style="position:absolute;inset:0;background:#000">{art(7,"",False).replace('class="art "','class="art " style="position:absolute;top:36px;left:0;right:0;height:232px;border-radius:0;').replace('" style="background',';background')}</div><div class="subs" style="top:220px">Did you leave the light on for me?</div>
 <div class="sheet" style="top:290px;padding:10px 0"><div class="grab"></div><div class="chips" style="margin-bottom:8px"><span class="chip on">Subtitles</span><span class="chip">Audio</span><span class="chip">Picture</span><span class="chip">Speed</span></div>
 {"".join(f'<div class="li"><span style="width:24px;color:var(--acc)">{ic("check",20) if s else ""}</span><div class="t"><b>{t}</b><div class="xs mut">{m}</div></div></div>' for t,m,s in (("English","From the file · full",1),("English (SDH)","From the file",0),("Japanese","Original language",0),("Off","",0)))}
 <div class="li"><span style="width:24px">{ic("down",20)}</span><div class="t"><b>Download subtitles…</b><div class="xs mut">Search online</div></div>{ic("chev",18)}</div>
 <div style="padding:10px 16px"><div class="sm mut" style="display:flex;justify-content:space-between"><span>Position</span><span>Lower · · · Higher</span></div><div class="seek" style="margin-top:14px"><b style="width:30%"></b><i style="left:30%"></i></div>
 <div style="display:flex;gap:8px;margin-top:20px"><span class="chip on">File's own style</span><span class="chip">Nimbus style</span></div></div></div>'''
    return page(f'<div class="scr" style="background:#000">{base}</div>')
S["p14_player_land"] = (player(915,412), 915, 412, 2)
S["p15_player_port_sheet"] = (player(412,915,False,True), *P)
S["p16_requests"] = (phone(f'''<div class="top" style="padding-left:4px"><span class="ib">{ic("back")}</span><h1 style="font-size:22px">Requests</h1><span class="sp"></span><span class="ib">{ic("plus")}</span></div><div class="chips"><span class="chip on">Mine</span><span class="chip">Everyone's</span></div>
 <div style="margin-top:10px">{"".join(f'<div class="li">{art(i,"",False).replace("class=\"art \"","class=\"art \" style=\"width:60px;height:88px;").replace("\" style=\"background",";background")}<div class="t"><b>{t}</b><div class="xs mut">{m}</div><span class="chip" style="height:26px;font-size:11px;margin-top:6px;color:{c};background:color-mix(in srgb,{c} 16%,transparent)">{s}</span></div>{b}</div>' for i,t,m,s,c,b in ((9,"Northbound Kestrels","Show · Seasons 1–2 · asked 2 days ago","Waiting for an admin","#ffd166",""),(15,"Static Bloom","Film · 2025 · asked last week","Approved · downloading","var(--acc)",""),(14,"Wren & Fox","Show · Season 1","Ready to watch","var(--ok)",f'<span style="width:48px;height:48px;display:grid;place-items:center">{ic("play",22)}</span>'),(12,"Atlas of Dust","Film · 2022","Declined · “18 rated”","var(--red)","")))}</div>
 <div style="position:absolute;left:16px;right:16px;bottom:14px" class="btn a">{ic("plus",20)}Request a title</div>'''), *P)
S["p17_settings"] = (phone(f'''<div class="top"><h1 style="font-size:24px">You</h1><span class="sp"></span><span class="ib">{ic("gear")}</span></div>
 <div style="padding:0 16px;display:flex;flex-direction:column;gap:12px"><div class="card" style="padding:14px;display:flex;gap:14px;align-items:center">{av("C",140,56)}<div style="flex:1"><b style="font-size:17px">Capybara</b><div class="sm mut">albert · Owner</div></div><span class="chip">Switch</span></div>
 <div class="card">{"".join(f'<div class="li"><span class="mut">{ic(i,22)}</span><span class="t">{t}</span><span class="mut sm">{v}</span>{ic("chev",18)}</div>' for i,t,v in (("star","Ratings","42"),("inbox","Requests","2 open"),("bell","New episodes","3"),("lock","Parental controls","")))}</div>
 <div class="card"><div class="li"><span style="color:var(--ok)">{ic("server",22)}</span><div class="t"><b>Albert's Nimbus</b><div class="xs mut">Home Wi‑Fi · secure · synced just now</div></div></div>
 <div class="li"><span class="mut">{ic("phone",22)}</span><div class="t">This phone<div class="xs mut">Pixel Fold · signed in 1 Dec</div></div></div><div class="li"><span class="mut">{ic("qr",22)}</span><span class="t">Add another device</span>{ic("chev",18)}</div>
 <div class="li"><span class="mut">{ic("down",22)}</span><span class="t">Download on Wi‑Fi only</span><span class="sw on"></span></div></div>
 <div class="card"><div class="li"><span class="t">Sign out of this phone</span></div><div class="li"><span class="t" style="color:var(--red)">Delete account…</span></div></div></div>''', "You"), *P)
S["p18_kids"] = (phone(f'<div class="top"><img src="{WM}" style="height:26px"><span class="chip" style="margin-left:10px;background:var(--grad);color:#1a1206;font-weight:800">KIDS</span><span class="sp"></span><span class="ib">{av("K",40,32)}</span></div>'
 + row("Keep watching, Kids",[art(14,"land w",prog=40),art(10,"land w",prog=75)], more=False)
 + f'<div class="row"><div class="rh"><h2>Pick a world</h2></div><div style="display:grid;grid-template-columns:repeat(2,1fr);gap:10px;padding:0 16px">{"".join(art(i,"",True).replace("class=\"art \"","class=\"art \" style=\"height:120px;border-radius:22px;").replace("\" style=\"background",";background") for i in (14,10,5,1))}</div></div>'
 + f'<div style="padding:18px 16px 0" class="sm mut">{ic("lock",14)} Only U and PG titles, plus 3 allowed by a grown‑up. PIN needed to leave.</div>', "Home", cls="kids"), *P)
# ---------- foldable inner 840x900 ----------
F = (840, 900, 2)
def rail(on="Home"):
    return f'<nav class="rail"><img src="{ICON}" style="width:40px;border-radius:11px;margin-bottom:14px">' + "".join(f'<a class="{"on" if n==on else ""}">{ic(i,24)}{n}</a>' for i,n in (("home","Home"),("search","Search"),("list","Lists"),("down","Downloads"),("star","Ratings"))) + f'<span style="flex:1"></span>{av("C",140,40)}</nav>'
def wide(body, on="Home", sb=True): return page(f'<div class="scr">{SB if sb else ""}<div style="flex:1;display:flex;overflow:hidden">{rail(on)}<div class="body">{body}</div></div>{G}</div>')
S["f01_home"] = (wide(f'''<div style="padding-top:8px">{hero_block(3,360)}</div>''' + row("Continue Watching for Capybara",[art(7,"land w",prog=62),art(5,"land w",prog=20),art(2,"land w",prog=80),art(9,"land w",prog=10)]) + row("Trending",[1,8,10,2,6,11,0],"post")), *F)
det = f'''<div style="width:400px;flex:none;border-left:1px solid var(--line);background:var(--s1);overflow:hidden"><div style="position:relative;height:200px">{art(5,"",False).replace('class="art "','class="art " style="position:absolute;inset:0;border-radius:0;').replace('" style="background',';background')}<div style="position:absolute;inset:0;background:linear-gradient(to top,var(--s1),transparent 60%)"></div></div>
 <div style="padding:0 16px;margin-top:-30px;position:relative"><h1 style="font:600 28px Lora">Paper Lanterns</h1><div class="sm mut" style="margin:6px 0 12px;display:flex;gap:8px;align-items:center">2024 · 2 Seasons <span class="age">12</span><span class="tag">4K</span></div><div style="display:flex;gap:8px"><div class="btn p" style="flex:1;height:48px">{ic("play",20)}Resume</div><div class="btn g" style="width:48px;height:48px;padding:0">{ic("down",20)}</div><div class="btn g" style="width:48px;height:48px;padding:0">{ic("plus",20)}</div><div class="btn g" style="width:48px;height:48px;padding:0">{ic("star",20)}</div></div>
 <p class="sm mut" style="margin:12px 0">A lamp maker's daughter inherits a workshop and a secret that lights up the whole river town.</p></div>{eps}</div>'''
S["f02_two_pane"] = (wide(f'''<div style="display:flex;height:100%"><div style="flex:1;overflow:hidden"><div class="top"><h1 style="font-size:22px">Shows</h1></div><div class="chips" style="margin-bottom:12px"><span class="chip on">All</span><span class="chip">● Available</span><span class="chip">Genres</span></div>
 <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:8px;padding:0 16px">{"".join(art(i,"",True).replace('class="art "','class="art " style="aspect-ratio:2/3;' + ('outline:3px solid var(--acc);outline-offset:2px;' if i==5 else '')).replace('" style="background',';background') for i in (5,1,9,10,14,4,6,11,15))}</div></div>{det}</div>''',"Home"), *F)
S["f03_player_episodes"] = (page(f'''<div class="scr" style="background:#000;flex-direction:row"><div style="flex:1;position:relative">{art(7,"",False).replace('class="art "','class="art " style="position:absolute;inset:150px 0;border-radius:0;').replace('" style="background',';background')}
 <div class="top" style="position:absolute;top:36px;left:0;right:0;padding-left:4px"><span class="ib">{ic("back")}</span><div style="flex:1"><b>Low Tide</b><div class="xs mut">S1:E3 “Undertow”</div></div></div><div class="subs" style="bottom:210px">Did you leave the light on for me?</div>
 <div style="position:absolute;left:20px;right:20px;bottom:40px"><div class="seek"><b style="width:38%"></b><i style="left:38%"></i></div><div style="display:flex;justify-content:space-between;margin-top:14px;align-items:center">{ic("l10",30)}{ic("pause",34)}{ic("r10",30)}{ic("cc",26)}{ic("fit",26)}{ic("next",26)}</div></div></div>
 <div style="width:330px;background:var(--s1);border-left:1px solid var(--line);padding-top:36px"><div class="top"><h2>Season 1</h2></div>{eps}</div></div>'''), *F)
S["f04_tabletop"] = (page(f'''<div class="scr" style="background:#000"><div style="height:450px;position:relative">{art(7,"",False).replace('class="art "','class="art " style="position:absolute;inset:0;border-radius:0;').replace('" style="background',';background')}<div class="subs" style="bottom:20px">Did you leave the light on for me?</div></div>
 <div style="height:6px;background:#05070a;border-top:1px solid #222;border-bottom:1px solid #222"></div>
 <div style="flex:1;background:var(--bg);padding:22px 28px;display:flex;flex-direction:column;gap:18px"><div style="display:flex;align-items:center;gap:12px"><div style="flex:1"><b style="font-size:18px">Low Tide</b><div class="sm mut">S1:E3 “Undertow”</div></div><span class="chip">{ic("cc",18)}English</span><span class="chip">{ic("fit",18)}Fit</span><span class="chip">1×</span></div>
 <div style="display:flex;align-items:center;gap:12px" class="sm"><span>18:42</span><div class="seek" style="flex:1;height:6px"><b style="width:38%"></b><i style="left:38%;top:-7px;width:20px;height:20px"></i></div><span class="mut">-29:10</span></div>
 <div style="display:flex;justify-content:center;align-items:center;gap:56px;flex:1">{ic("l10",44)}<span style="width:92px;height:92px;border-radius:50%;background:#fff;color:#0b0e13;display:grid;place-items:center">{ic("pause",42)}</span>{ic("r10",44)}</div>
 <div style="display:flex;gap:10px"><div class="btn g" style="flex:1">Skip intro</div><div class="btn g" style="flex:1">{ic("list",20)}Episodes</div><div class="btn p" style="flex:1">{ic("next",20)}Next episode</div></div></div></div>'''), *F)
# ---------- tablet 1280x800 ----------
TB = (1280, 800, 1.5)
S["t01_tablet_home"] = (wide(f'<div style="padding-top:8px">{hero_block(0,330)}</div>' + row("Continue Watching for Capybara",[art(i,"land w",prog=p) for i,p in ((7,62),(5,20),(2,80),(9,10),(12,45),(4,30))]) + row("Trending",[1,8,10,2,6,11,0,13,15,3],"post"), sb=True), *TB)
# ---------- TV 960x540dp @2 ----------
TV = (960, 540, 2)
def tvrail(on): return '<nav style="position:relative;z-index:2;width:64px;flex:none;display:flex;flex-direction:column;align-items:center;gap:20px;padding-top:26px;color:var(--dim)">' + f'<img src="{ICON}" style="width:34px;border-radius:9px;margin-bottom:10px">' + "".join(f'<span style="color:{"#fff" if i==on else "inherit"}">{ic(i,22)}</span>' for i in ("search","home","list","star","gear")) + '</nav>'
t,f,w,hu = T[3]
S["v01_tv_home"] = (page(f'''<div class="scr" style="flex-direction:row">{art(3,"",False).replace('class="art "','class="art " style="position:absolute;inset:0 0 0 30%;border-radius:0;opacity:.75;').replace('" style="background',';background')}<div style="position:absolute;inset:0;background:linear-gradient(90deg,var(--bg) 32%,transparent 70%),linear-gradient(to top,var(--bg) 22%,transparent 60%)"></div>
 {tvrail("home")}<div style="position:relative;flex:1;padding:34px 0 0 14px;overflow:hidden"><span style="font:800 44px/1 {f}">{t.upper()}</span><div class="sm mut" style="margin:10px 0;display:flex;gap:8px;align-items:center">Thriller · 2025 · 1h 55m <span class="age">15</span><span class="tag">4K</span><span class="tag">ATMOS</span></div><p class="sm" style="max-width:380px;color:#d5dae3">A courier takes one last job across a burning highway — and finds the cargo is a witness.</p>
 <h2 style="margin:38px 0 12px;font-size:15px">Continue Watching for Capybara</h2><div style="display:flex;gap:14px;padding-left:6px">{art(3,"land w focus",prog=62)}{art(5,"land w",prog=20)}{art(2,"land w",prog=80)}{art(9,"land w",prog=10)}</div>
 <h2 style="margin:26px 0 12px;font-size:15px">Trending</h2><div style="display:flex;gap:14px;padding-left:6px">{"".join(art(i,"land w") for i in (1,8,10,6,11))}</div></div></div>'''), *TV)
S["v02_tv_details"] = (page(f'''<div class="scr" style="flex-direction:row">{art(5,"",False).replace('class="art "','class="art " style="position:absolute;inset:0 0 0 35%;border-radius:0;opacity:.8;').replace('" style="background',';background')}<div style="position:absolute;inset:0;background:linear-gradient(90deg,var(--bg) 38%,transparent 75%)"></div>
 <div style="position:relative;padding:48px 0 0 56px;width:520px"><span style="font:600 46px Lora">Paper Lanterns</span><div class="sm mut" style="margin:10px 0 14px;display:flex;gap:8px;align-items:center">2024 · 2 Seasons <span class="age">12</span><span class="tag">4K</span><span class="tag">HDR</span> · Your rating 9</div><p style="color:#d5dae3;max-width:420px">A lamp maker's daughter inherits a workshop and a secret that lights up the whole river town.</p>
 <div style="display:flex;gap:12px;margin-top:22px"><div class="btn p focus" style="height:46px">{ic("play",20)}Resume S2:E2</div><div class="btn g" style="height:46px">Episodes</div><div class="btn g" style="height:46px">{ic("plus",20)}My List</div><div class="btn g" style="height:46px">{ic("star",20)}Rate</div></div>
 <h2 style="margin:40px 0 12px;font-size:15px">Season 2</h2><div style="display:flex;gap:12px">{"".join(f'<div style="width:170px">{art(5,"",False,prog=p).replace("class=\"art \"","class=\"art \" style=\"height:96px;").replace("\" style=\"background",";background")}<div class="sm" style="margin-top:6px"><b>{n}. {x}</b></div></div>' for n,x,p in ((1,"The Lamp Maker",100),(2,"Smoke on Water",40),(3,"Counting Stars",None)))}</div></div></div>'''), *TV)
S["v03_tv_player"] = (page(f'''<div class="scr" style="background:#000">{art(7,"",False).replace('class="art "','class="art " style="position:absolute;inset:0;border-radius:0;').replace('" style="background',';background')}<div style="position:absolute;inset:0;background:linear-gradient(to bottom,rgba(0,0,0,.6),transparent 25%,transparent 55%,rgba(0,0,0,.85))"></div>
 <div style="position:absolute;top:28px;left:44px"><b style="font-size:20px">Low Tide</b><div class="sm mut">S1:E3 “Undertow”</div></div><div class="subs" style="bottom:150px;font-size:22px">Did you leave the light on for me?</div>
 <div class="btn p focus sm" style="position:absolute;right:48px;bottom:140px">Skip intro</div>
 <div style="position:absolute;left:44px;right:44px;bottom:34px"><div style="display:flex;align-items:center;gap:14px" class="sm"><span>18:42</span><div class="seek" style="flex:1;height:5px"><b style="width:38%"></b></div><span class="mut">-29:10</span></div>
 <div style="display:flex;gap:10px;margin-top:16px;align-items:center"><span class="btn g sm" style="width:44px;padding:0">{ic("pause",20)}</span><span class="btn g sm">{ic("cc",18)}Subtitles</span><span class="btn g sm">{ic("vol",18)}Audio</span><span class="btn g sm">{ic("fit",18)}Fit</span><span style="flex:1"></span><span class="btn g sm">{ic("list",18)}Episodes</span><span class="btn g sm">{ic("next",18)}Next</span></div></div></div>'''), *TV)

LABEL = {"p01_welcome":"Welcome","p02_pair":"Connect: QR + 6‑digit code","p03_signin":"Sign in","p04_profiles":"Profile picker · 15 profiles","p05_home":"Home","p06_home_rows":"Home · scrolled",
 "p07_details":"Show details · episodes","p08_details_film":"Film details · rate, Previous / Next","p09_search":"Search","p10_lists":"My Lists","p11_ratings":"Ratings","p12_downloads":"Downloads · select",
 "p13_delete_confirm":"Delete · type to confirm","p15_player_port_sheet":"Player · subtitles sheet","p16_requests":"Requests","p17_settings":"You · account & devices","p18_kids":"Kids profile","p14_player_land":"Player · landscape (gestures)",
 "f01_home":"Unfolded · Home (nav rail)","f02_two_pane":"Unfolded · grid + details","f03_player_episodes":"Unfolded · player + episodes","f04_tabletop":"Half‑folded · tabletop player",
 "t01_tablet_home":"Tablet landscape · Home","v01_tv_home":"Android TV · Home","v02_tv_details":"Android TV · Details","v03_tv_player":"Android TV · Player"}
SHEETS = {"sheet_phone_1":(["p01_welcome","p02_pair","p03_signin","p04_profiles","p05_home","p06_home_rows"],230,"Nimbus for Android — phone 1/3: getting in, Home"),
 "sheet_phone_2":(["p07_details","p08_details_film","p09_search","p10_lists","p11_ratings","p12_downloads"],230,"Nimbus for Android — phone 2/3: titles, search, lists, ratings, downloads"),
 "sheet_phone_3":(["p13_delete_confirm","p15_player_port_sheet","p16_requests","p17_settings","p18_kids","p14_player_land"],230,"Nimbus for Android — phone 3/3: delete, player, requests, account, kids"),
 "sheet_foldable":(["p05_home","f01_home","f02_two_pane","f03_player_episodes","f04_tabletop"],0,"Nimbus for Android — foldable: cover screen (phone layout) and unfolded inner screen"),
 "sheet_tablet_tv":(["t01_tablet_home","v01_tv_home","v02_tv_details","v03_tv_player"],0,"Nimbus for Android — tablet landscape and Android TV")}
def main():
    only = set(sys.argv[2:])
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        for name, (h, w, ht, dpr) in S.items():
            if only and name not in only: continue
            (OUT / f"{name}.html").write_text(h)
            pg = b.new_page(viewport={"width": w, "height": ht}, device_scale_factor=dpr)
            pg.goto((OUT / f"{name}.html").as_uri()); pg.wait_for_timeout(250); pg.screenshot(path=str(OUT / f"{name}.png")); pg.close()
        for sname, (names, tw, title) in SHEETS.items():
            cells = ""
            for n in names:
                _, w, ht, _ = S[n]
                if sname == "sheet_foldable": dw = 250 if n.startswith("p") else 500
                elif sname == "sheet_tablet_tv": dw = 760
                else: dw = 760 if w > ht else tw * 1.52
                dh = dw * ht / w
                r = 26 if n.startswith("p") or n.startswith("f") else 12
                cells += f'<figure style="margin:0"><div style="width:{dw}px;height:{dh}px;border-radius:{r}px;overflow:hidden;border:3px solid #2a3140;box-shadow:0 20px 50px rgba(0,0,0,.5)"><img src="{(OUT / (n + ".png")).as_uri()}" style="width:100%;height:100%;display:block"></div><figcaption style="font:600 17px Montserrat;color:#dfe5ee;margin-top:12px;max-width:{dw}px">{LABEL[n]}</figcaption></figure>'
            cols = {"sheet_foldable":"auto auto auto","sheet_tablet_tv":"auto auto"}.get(sname, "repeat(3,auto)")
            doc = f'<!doctype html><meta charset="utf-8"><body style="margin:0;background:#0a0c10;font-family:Montserrat"><div id="s" style="display:inline-block;padding:36px 40px 40px"><div style="display:flex;align-items:center;gap:18px;margin-bottom:28px"><img src="{WM}" style="height:38px"><span style="font:700 22px Montserrat;color:#fff">{title.split("— ")[1]}</span></div><div style="display:grid;grid-template-columns:{cols};gap:34px 34px;align-items:start;justify-content:start">{cells}</div></div>'
            (OUT / f"{sname}.html").write_text(doc)
            pg = b.new_page(viewport={"width": 1800, "height": 1200}, device_scale_factor=1.25)
            pg.goto((OUT / f"{sname}.html").as_uri()); pg.wait_for_timeout(300); pg.locator("#s").screenshot(path=str(OUT / f"{sname}.png")); pg.close()
        b.close()
main()
