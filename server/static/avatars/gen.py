#!/usr/bin/env python3
"""Generates Nimbus's built-in profile avatars.

The style is the original Nimbus profile tile from the desktop app: a diagonal two-colour gradient square with a simple
white face. Colours 0-7 and faces 0-5 are exactly the ones the app has always had (a profile's legacy `color`/`face`
numbers map to `c<color>-f<face>`); the rest are more colours and more expressions drawn the same way.

Run:  python3 gen.py   -> writes <id>.svg next to this file + manifest.json. Ids must stay stable once shipped.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))

# (name, family, from, to) - the first 8 are the app's original AV_COLORS, in order
COLORS = [
    ("Sunrise", "warm", "#ff5f6d", "#ffc371"), ("Ocean", "cool", "#36d1dc", "#5b86e5"), ("Lilac", "pink", "#a18cd1", "#fbc2eb"), ("Mint", "green", "#43e97b", "#38f9d7"),
    ("Gold", "warm", "#f7971e", "#ffd200"), ("Flame", "warm", "#ee0979", "#ff6a00"), ("Sky", "cool", "#4facfe", "#00f2fe"), ("Neon", "pink", "#b721ff", "#21d4fd"),
    ("Candy", "pink", "#f093fb", "#f5576c"), ("Lagoon", "green", "#0ba360", "#3cba92"), ("Peach", "warm", "#ff9a44", "#fc6076"), ("Indigo", "cool", "#667eea", "#764ba2"),
    ("Berry", "pink", "#c471f5", "#fa71cd"), ("Lime", "green", "#56ab2f", "#a8e063"), ("Midnight", "cool", "#1e3c72", "#2a5298"), ("Teal", "green", "#11998e", "#38ef7d"),
]

S6 = 'fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"'
EYES = '<circle cx="35" cy="42" r="6"/><circle cx="65" cy="42" r="6"/>'
# (name, markup) - the first 6 are the app's original AV_FACES, unchanged
FACES = [
    ("Smile", EYES + f'<path d="M30 62q20 18 40 0" {S6}/>'),
    ("Surprised", '<circle cx="35" cy="44" r="7"/><circle cx="65" cy="44" r="7"/><ellipse cx="50" cy="66" rx="9" ry="7"/>'),
    ("Happy", f'<path d="M27 44q8-10 16 0M57 44q8-10 16 0" {S6}/><path d="M32 62q18 14 36 0z"/>'),
    ("Wink", f'<circle cx="35" cy="42" r="6"/><path d="M58 42h14" {S6}/><path d="M34 64q16 10 32-2" {S6}/>'),
    ("Cool", '<rect x="24" y="36" width="22" height="14" rx="7"/><rect x="54" y="36" width="22" height="14" rx="7"/><path d="M46 43h8" stroke="#fff" stroke-width="4"/>'
             f'<path d="M36 66h28" {S6}/>'),
    ("Blush", '<circle cx="35" cy="44" r="6"/><circle cx="65" cy="44" r="6"/><circle cx="24" cy="58" r="5" opacity=".45"/><circle cx="76" cy="58" r="5" opacity=".45"/>'
              '<path d="M40 62q10 8 20 0" fill="none" stroke="#fff" stroke-width="5" stroke-linecap="round"/>'),
    # --- more expressions, same construction ---
    ("Grin", EYES + '<path d="M30 58h40q-2 18-20 18t-20-18z"/>'),
    ("Calm", EYES + f'<path d="M37 65h26" {S6}/>'),
    ("Laughing", f'<path d="M28 36l12 7-12 7M72 36l-12 7 12 7" {S6}/><path d="M32 60q18 16 36 0z"/>'),
    ("Smirk", EYES + f'<path d="M38 66q14 4 26-8" {S6}/>'),
    ("Cheeky", EYES + f'<path d="M30 60q20 16 40 0" {S6}/><path d="M48 68h12v6a6 6 0 0 1-12 0z"/>'),
    ("Kitty", EYES + f'<path d="M36 62q7 9 14 0q7 9 14 0" {S6}/>'),
    ("Glasses", '<circle cx="35" cy="43" r="10" fill="none" stroke="#fff" stroke-width="5"/><circle cx="65" cy="43" r="10" fill="none" stroke="#fff" stroke-width="5"/>'
                '<path d="M45 43h10" stroke="#fff" stroke-width="5"/><circle cx="35" cy="43" r="3.5"/><circle cx="65" cy="43" r="3.5"/>'
                f'<path d="M36 66q14 10 28 0" {S6}/>'),
    ("Starry", '<path d="M35 32l3 7 7 3-7 3-3 7-3-7-7-3 7-3z"/><path d="M65 32l3 7 7 3-7 3-3 7-3-7-7-3 7-3z"/>' + f'<path d="M32 62q18 16 36 0" {S6}/>'),
]
FAMILIES = [("warm", "Warm"), ("cool", "Cool"), ("pink", "Pink & purple"), ("green", "Green")]


def svg(ci, fi):
    _, _, a, b = COLORS[ci]
    gid = f"g{ci}"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" preserveAspectRatio="xMidYMid slice">'
            f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{a}"/><stop offset="1" stop-color="{b}"/></linearGradient></defs>'
            f'<rect x="-2" y="-2" width="104" height="104" fill="url(#{gid})"/><g fill="#fff" stroke="none">{FACES[fi][1]}</g></svg>\n')


def main():
    keep, items = set(), []
    for fi, (fname, _) in enumerate(FACES):          # grouped by expression so each row of the picker runs through the colours
        for ci, (cname, fam, _, _) in enumerate(COLORS):
            aid = f"c{ci}-f{fi}"
            keep.add(aid + ".svg")
            with open(os.path.join(HERE, aid + ".svg"), "w") as f:
                f.write(svg(ci, fi))
            items.append({"id": aid, "cat": fam, "label": f"{fname}, {cname}", "color": ci, "face": fi})
    for fn in os.listdir(HERE):
        if fn.endswith(".svg") and fn not in keep:
            os.remove(os.path.join(HERE, fn))
    with open(os.path.join(HERE, "manifest.json"), "w") as f:
        json.dump({"categories": [{"id": k, "name": n} for k, n in FAMILIES], "avatars": items}, f, indent=1)
        f.write("\n")
    print(len(items), "avatars")


if __name__ == "__main__":
    main()
