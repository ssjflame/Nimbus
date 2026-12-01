#!/usr/bin/env python3
"""Generates Nimbus's built-in profile avatars (original artwork, flat geometric style).

Run:  python3 gen.py            -> writes <id>.svg next to this file + manifest.json
Every avatar is a 100x100 SVG that fills its square edge to edge (the app rounds the corners).
Add a new one by appending to a family below and re-running; ids must stay stable once shipped.
"""
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
INK = "#1d1b2e"          # eyes, outlines
WHITE = "#ffffff"

BG = {
    "coral": "#ff7a6b", "sun": "#ffc145", "mint": "#5fd3a8", "sky": "#4db5ff", "blue": "#3d6bff",
    "violet": "#8b6cf6", "pink": "#ff8fc7", "navy": "#1f2a5c", "teal": "#1fb5ad", "lime": "#b4e05a",
    "peach": "#ffb38a", "cream": "#fff1d6", "plum": "#6d3fa8", "red": "#f0504a", "slate": "#39415a",
    "lilac": "#c9b6ff", "night": "#141833", "sand": "#f3d9a4", "ice": "#bfe9ff", "forest": "#1f7a5a",
}


# ------------------------------------------------------------------ tiny SVG helpers
def c(cx, cy, r, fill, extra=""):
    return f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}"{extra}/>'


def e(cx, cy, rx, ry, fill, rot=0, extra=""):
    t = f' transform="rotate({rot} {cx} {cy})"' if rot else ""
    return f'<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{ry}" fill="{fill}"{t}{extra}/>'


def r(x, y, w, h, rx, fill, rot=0, extra=""):
    t = f' transform="rotate({rot} {x + w / 2} {y + h / 2})"' if rot else ""
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}"{t}{extra}/>'


def p(d, fill, extra=""):
    return f'<path d="{d}" fill="{fill}"{extra}/>'


def s(d, col=INK, w=2.6, extra=""):
    return f'<path d="{d}" fill="none" stroke="{col}" stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round"{extra}/>'


def mir(x):
    return f'<g transform="translate(100 0) scale(-1 1)">{x}</g>'


def both(x):
    return x + mir(x)


def eyes(y=47, dx=8, rad=2.7, col=INK, shine=True):
    out = c(50 - dx, y, rad, col) + c(50 + dx, y, rad, col)
    if shine and rad >= 2.5:
        out += c(50 - dx + rad * .35, y - rad * .35, rad * .32, WHITE) + c(50 + dx + rad * .35, y - rad * .35, rad * .32, WHITE)
    return out


def smile(y=56, w=7, d=5, col=INK, sw=2.4):
    return s(f"M{50 - w} {y} q{w} {d} {2 * w} 0", col, sw)


def blush(y=54, dx=14, col="#ff6b81", rad=3.6):
    return c(50 - dx, y, rad, col, ' opacity=".35"') + c(50 + dx, y, rad, col, ' opacity=".35"')


def shade(hexcol, f):
    """f<1 darkens, f>1 lightens."""
    h = hexcol.lstrip("#")
    rgb = [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    if f <= 1:
        rgb = [int(v * f) for v in rgb]
    else:
        rgb = [int(v + (255 - v) * (f - 1)) for v in rgb]
    return "#%02x%02x%02x" % tuple(max(0, min(255, v)) for v in rgb)


def tile(bg, body, glow=True):
    g = c(18, 12, 46, WHITE, ' opacity=".10"') if glow else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" preserveAspectRatio="xMidYMid slice">'
            f'<rect x="-2" y="-2" width="104" height="104" fill="{bg}"/>{g}{body}</svg>')


AVATARS = []   # (id, category, label, svg)


def add(aid, cat, label, bg, body, glow=True):
    assert re.fullmatch(r"[a-z0-9-]+", aid), aid
    assert all(a[0] != aid for a in AVATARS), aid
    AVATARS.append((aid, cat, label, tile(BG.get(bg, bg), body, glow)))


# ------------------------------------------------------------------ people
SKIN = {"s1": "#ffe0c2", "s2": "#f6c9a0", "s3": "#e0a878", "s4": "#c68656", "s5": "#9a5f3c", "s6": "#6b4128"}
HAIR = {"black": "#22202b", "brown": "#5a3a25", "chestnut": "#8a4f2a", "blonde": "#f1c453", "ginger": "#e2733a",
        "grey": "#b9bcc8", "white": "#f1f1f5", "blue": "#3d6bff", "pink": "#ff6fb1", "purple": "#8b5cf6", "teal": "#16a7a0"}

TOP_SHORT = "M29.5 45 Q27 19 50 19 Q73 19 70.5 45 Q66 32 50 31 Q34 32 29.5 45Z"
TOP_PART = "M29.5 46 Q26 19 50 19 Q74 19 70.5 46 Q69 35 57 30 Q42 37 29.5 46Z"
TOP_BUZZ = "M30.5 41 Q30 22.5 50 22.5 Q70 22.5 69.5 41 Q63 29.5 50 29.5 Q37 29.5 30.5 41Z"
TOP_FRINGE = "M29.5 47 Q26 19 50 19 Q74 19 70.5 47 Q68 38 64 35 Q50 41 36 35 Q32 38 29.5 47Z"


def person(skin, hair="black", style="short", top="#3d6bff", glasses=None, beard=None, mouth="smile",
           earrings=None, freckles=False, cloth=None, headphones=None):
    sk = SKIN[skin]
    hc = HAIR.get(hair, hair)
    dark_skin = skin in ("s5", "s6")
    ink = INK
    back, front, over = "", "", ""
    cl = cloth or "#8b6cf6"
    if style == "long":
        back = r(25, 22, 50, 62, 24, hc)
        front = p(TOP_PART, hc)
    elif style == "bob":
        back = r(25.5, 21, 49, 46, 23, hc)
        front = p(TOP_FRINGE, hc)
    elif style == "afro":
        back = c(50, 37, 28, hc)
        front = p("M31 41 Q34 27 50 27 Q66 27 69 41 Q60 33 50 33 Q40 33 31 41Z", hc)
    elif style == "curly":
        back = "".join(c(x, y, rr, hc) for x, y, rr in ((31, 33, 10), (41, 24, 11), (56, 23, 11), (68, 31, 10), (27.5, 45, 8), (72.5, 45, 8)))
        front = "".join(c(x, y, rr, hc) for x, y, rr in ((38, 31, 6.5), (50, 29, 7), (62, 31, 6.5)))
    elif style == "bun":
        back = c(50, 16, 9.5, hc)
        front = p(TOP_SHORT, hc)
    elif style == "buns":
        back = c(30, 23, 9, hc) + c(70, 23, 9, hc)
        front = p(TOP_FRINGE, hc)
    elif style == "ponytail":
        back = e(75, 52, 7.5, 17, hc, -8)
        front = p(TOP_PART, hc)
    elif style == "pigtails":
        back = e(25, 56, 6.5, 13, hc, 10) + e(75, 56, 6.5, 13, hc, -10)
        front = p(TOP_FRINGE, hc)
    elif style == "mohawk":
        front = r(44, 9, 12, 26, 6, hc)
    elif style == "buzz":
        front = p(TOP_BUZZ, hc)
    elif style == "part":
        front = p(TOP_PART, hc)
    elif style == "fringe":
        front = p(TOP_FRINGE, hc)
    elif style == "short":
        front = p(TOP_SHORT, hc)
    elif style == "bald":
        front = ""
    elif style == "cap":
        front = p("M28.5 37 Q28 16 50 16 Q72 16 71.5 37Z", cl) + r(27, 33, 56, 6.5, 3.2, shade(cl, .78)) + c(50, 17, 2.4, shade(cl, .78))
    elif style == "beanie":
        front = p("M28.5 38 Q28 15 50 15 Q72 15 71.5 38Z", cl) + r(27, 31, 46, 9, 4.5, shade(cl, 1.35)) + c(50, 13, 5.5, shade(cl, 1.35))
    elif style == "turban":
        front = (e(50, 28, 25, 16.5, cl) + p("M27 32 Q50 14 73 32 Q50 24 27 32Z", shade(cl, 1.25))
                 + s("M36 18 Q52 26 68 34", shade(cl, .8), 2.2) + c(50, 21, 3.2, "#ffd166"))
    elif style == "headwrap":
        front = (p("M28.5 40 Q26 14 50 14 Q74 14 71.5 40 Q60 30 50 30 Q40 30 28.5 40Z", cl)
                 + c(64, 15, 7, shade(cl, 1.25)) + c(71, 20, 5, shade(cl, .82)))
    # head
    neck = r(43, 60, 14, 18, 6, shade(sk, .86))
    shoulders = e(50, 104, 36, 25, top)
    head = e(50, 46, 20.5, 22.5, sk) + c(29.5, 48, 4.2, sk) + c(70.5, 48, 4.2, sk)
    if style == "hijab":
        # cloth frames the face and drapes over the shoulders
        head = (e(50, 47, 29, 31, cl) + e(50, 88, 33, 22, cl) + e(50, 48, 17, 19.5, sk)
                + p("M33 44 Q36 27 50 27 Q64 27 67 44 Q60 33 50 33 Q40 33 33 44Z", shade(cl, .82)))
        neck = ""
        back = front = ""
    face = ""
    ey = 47
    if glasses == "sun":
        face += r(35.5, 42, 12.5, 9.5, 4.5, INK) + r(52, 42, 12.5, 9.5, 4.5, INK) + s("M48 46 h4", INK, 2.2) + s("M38.5 44.5 l4 0", "#ffffff", 1.4, ' opacity=".5"')
    else:
        face += eyes(ey, 8, 2.7, ink)
        if glasses == "round":
            face += (c(42, ey, 6.3, "none", f' stroke="{INK}" stroke-width="2"') + c(58, ey, 6.3, "none", f' stroke="{INK}" stroke-width="2"')
                     + s("M48.3 47 h3.4", INK, 2))
        elif glasses == "square":
            face += (r(35.5, 41.5, 12.5, 11, 3, "none", 0, f' stroke="{INK}" stroke-width="2"') + r(52, 41.5, 12.5, 11, 3, "none", 0, f' stroke="{INK}" stroke-width="2"')
                     + s("M48 46.5 h4", INK, 2))
    if beard == "full":
        face += p("M30.5 50 Q30 72 50 72 Q70 72 69.5 50 Q65 58 58 55.5 Q50 53.5 42 55.5 Q35 58 30.5 50Z", hc)
        face += s("M45 60.5 q5 3.6 10 0", WHITE if hair in ("black", "brown", "chestnut") else INK, 2.2)
    elif beard == "goatee":
        face += p("M42 56 Q50 53 58 56 Q59 69 50 69.5 Q41 69 42 56Z", hc) + s("M45.5 59.5 q4.5 3 9 0", WHITE if hair in ("black", "brown", "chestnut") else INK, 2)
    elif beard == "stache":
        face += p("M40 55 Q45 51 50 54 Q55 51 60 55 Q55 58.5 50 56.5 Q45 58.5 40 55Z", hc) + s("M46 60.5 q4 2.6 8 0", ink, 2)
    else:
        if mouth == "smile":
            face += smile(56, 6.5, 5, ink)
        elif mouth == "grin":
            face += p("M42.5 55 Q50 65 57.5 55Z", WHITE if dark_skin else "#ffffff") + s("M42.5 55 Q50 65 57.5 55Z", ink, 2)
        elif mouth == "open":
            face += e(50, 58, 3.6, 4.2, "#7a2e3a")
        elif mouth == "smirk":
            face += s("M44 57 q6 3.5 12 -1.5", ink, 2.4)
        face += blush(54.5, 13.5, "#ff5d73" if not dark_skin else "#ff8f6b", 3.4)
    if freckles:
        fc = shade(sk, .72)
        face += "".join(c(x, y, .9, fc) for x, y in ((38, 52), (41, 53.5), (44, 52), (56, 52), (59, 53.5), (62, 52)))
    if earrings:
        face += c(29.5, 54, 2.2, earrings) + c(70.5, 54, 2.2, earrings)
    if headphones:
        over += s("M27.5 46 Q27 14 50 14 Q73 14 72.5 46", headphones, 4.2) + r(22.5, 41, 9, 16, 4.5, headphones) + r(68.5, 41, 9, 16, 4.5, headphones)
    return back + shoulders + neck + head + front + face + over


PEOPLE = [
    # id-suffix, label, bg, kwargs
    ("01", "Short black hair", "sky", dict(skin="s2", hair="black", style="short", top="#ffffff")),
    ("02", "Afro", "sun", dict(skin="s5", hair="black", style="afro", top="#ff7a6b", mouth="grin")),
    ("03", "Hijab, violet", "mint", dict(skin="s3", style="hijab", cloth="#6d3fa8", top="#6d3fa8")),
    ("04", "Long ginger hair", "teal", dict(skin="s1", hair="ginger", style="long", top="#ffe9c9", freckles=True)),
    ("05", "Turban and beard", "coral", dict(skin="s4", hair="black", style="turban", cloth="#1f2a5c", beard="full", top="#ffffff")),
    ("06", "Curly brown hair", "lilac", dict(skin="s4", hair="brown", style="curly", top="#1f2a5c", glasses="round")),
    ("07", "Grey bun, glasses", "pink", dict(skin="s2", hair="grey", style="bun", top="#6d3fa8", glasses="round", earrings="#ffd166")),
    ("08", "Bald with beard", "blue", dict(skin="s6", hair="black", style="bald", beard="full", top="#ffc145")),
    ("09", "Blonde bob", "violet", dict(skin="s1", hair="blonde", style="bob", top="#ff8fc7")),
    ("10", "Cap", "lime", dict(skin="s3", hair="black", style="cap", cloth="#f0504a", top="#1f2a5c", mouth="smirk")),
    ("11", "Space buns", "navy", dict(skin="s5", hair="pink", style="buns", top="#5fd3a8", mouth="grin")),
    ("12", "Side part, moustache", "sand", dict(skin="s3", hair="brown", style="part", beard="stache", top="#1fb5ad")),
    ("13", "Headwrap", "plum", dict(skin="s6", style="headwrap", cloth="#ffc145", top="#ff7a6b", earrings="#ffd166", mouth="grin")),
    ("14", "Beanie", "ice", dict(skin="s2", hair="chestnut", style="beanie", cloth="#3d6bff", top="#f0504a")),
    ("15", "Ponytail", "peach", dict(skin="s4", hair="black", style="ponytail", top="#3d6bff")),
    ("16", "Sunglasses", "red", dict(skin="s2", hair="black", style="short", glasses="sun", top="#141833", mouth="smirk")),
    ("17", "Hijab, coral", "navy", dict(skin="s2", style="hijab", cloth="#ff7a6b", top="#ff7a6b", glasses="round")),
    ("18", "White hair, beard", "forest", dict(skin="s2", hair="white", style="short", beard="full", top="#f0504a")),
    ("19", "Mohawk", "sun", dict(skin="s3", hair="teal", style="mohawk", top="#141833", mouth="grin")),
    ("20", "Pigtails", "sky", dict(skin="s5", hair="black", style="pigtails", top="#ffc145", mouth="grin")),
    ("21", "Buzz cut", "mint", dict(skin="s6", hair="black", style="buzz", top="#ffffff")),
    ("22", "Long black hair", "coral", dict(skin="s3", hair="black", style="long", top="#fff1d6", earrings="#ffffff")),
    ("23", "Ginger beard", "teal", dict(skin="s1", hair="ginger", style="part", beard="full", top="#1f2a5c")),
    ("24", "Purple fringe", "cream", dict(skin="s2", hair="purple", style="fringe", top="#141833", glasses="square")),
    ("25", "Headphones", "violet", dict(skin="s4", hair="black", style="buzz", top="#ffc145", headphones="#141833", mouth="grin")),
    ("26", "Grey hair, glasses", "blue", dict(skin="s5", hair="grey", style="short", glasses="square", top="#fff1d6", beard="stache")),
    ("27", "Blue bob", "pink", dict(skin="s6", hair="blue", style="bob", top="#ffffff", earrings="#ffd166")),
    ("28", "Turban, orange", "navy", dict(skin="s3", hair="black", style="turban", cloth="#ff9f43", beard="goatee", top="#fff1d6")),
    ("29", "Curly blonde", "plum", dict(skin="s1", hair="blonde", style="curly", top="#5fd3a8", mouth="open")),
    ("30", "Afro, glasses", "lime", dict(skin="s6", hair="brown", style="afro", glasses="round", top="#6d3fa8")),
    ("31", "Hijab, teal", "peach", dict(skin="s5", style="hijab", cloth="#16a7a0", top="#16a7a0", mouth="grin")),
    ("32", "Beanie, beard", "slate", dict(skin="s4", hair="black", style="beanie", cloth="#ffc145", beard="full", top="#f0504a")),
    ("33", "Chestnut bun", "ice", dict(skin="s3", hair="chestnut", style="bun", top="#ff7a6b", freckles=True)),
    ("34", "Cap, backwards vibe", "violet", dict(skin="s1", hair="black", style="cap", cloth="#ffc145", top="#ffffff", glasses="sun")),
    ("35", "Long pink hair", "night", dict(skin="s2", hair="pink", style="long", top="#8b6cf6", mouth="grin")),
    ("36", "Bald, glasses", "sun", dict(skin="s3", hair="brown", style="bald", glasses="square", top="#1fb5ad")),
    ("37", "Headwrap, pink", "teal", dict(skin="s5", style="headwrap", cloth="#ff8fc7", top="#fff1d6", glasses="round")),
    ("38", "Fringe, freckles", "lilac", dict(skin="s1", hair="chestnut", style="fringe", top="#f0504a", freckles=True)),
    ("39", "Goatee", "sky", dict(skin="s5", hair="black", style="part", beard="goatee", top="#fff1d6")),
    ("40", "White ponytail", "coral", dict(skin="s4", hair="white", style="ponytail", top="#141833", glasses="round", earrings="#ffffff")),
]
for sfx, label, bg, kw in PEOPLE:
    add("person-" + sfx, "people", label, bg, '<g transform="translate(50 100) scale(1.13) translate(-50 -100)">' + person(**kw) + "</g>")


# ------------------------------------------------------------------ animals
def nose(cx, cy, rx=3.6, ry=2.6, col=INK):
    return e(cx, cy, rx, ry, col)


def mouth_w(y=62, col=INK, w=2.2, k=4.5):
    return s(f"M50 {y} q-{k / 2} {k} -{k} {k * .55} M50 {y} q{k / 2} {k} {k} {k * .55}", col, w)


def animal(aid, label, bg, body):
    add(aid, "animals", label, bg, '<g transform="translate(50 54) scale(1.13) translate(-50 -54)">' + body + "</g>")


animal("cat", "Cat", "violet",
       both(p("M24 44 L27 14 L47 31Z", "#f6a23c") + p("M28.5 36 L30 21 L40 30Z", "#ffc9a8")) + e(50, 57, 28, 25, "#f6a23c")
       + both(p("M30 50 l-2 -9 l7 5Z", "#d97b1c")) + p("M46 33 l4 9 l4 -9Z", "#d97b1c")
       + eyes(54, 11, 3.2) + p("M47 61 h6 l-3 3.4Z", "#ff7a9a") + mouth_w(64.4)
       + both(s("M30 62 l-10 -2 M30 66 l-10 2", WHITE, 1.6)))
animal("cat-black", "Black cat", "sun",
       both(p("M24 44 L27 14 L47 31Z", "#2b2a3a") + p("M28.5 36 L30 21 L40 30Z", "#ff8fa8")) + e(50, 57, 28, 25, "#2b2a3a")
       + c(39, 54, 5, "#d6ff5a") + c(61, 54, 5, "#d6ff5a") + e(39, 54, 1.5, 4, INK) + e(61, 54, 1.5, 4, INK)
       + p("M47 62 h6 l-3 3.4Z", "#ff8fa8") + mouth_w(65.4, WHITE))
animal("dog", "Dog", "sky",
       e(50, 55, 25, 27, "#e8b27a") + both(e(26, 50, 9, 19, "#8a5a36", 12)) + c(60.5, 47, 9, "#fff3e0")
       + e(50, 66, 14, 11, "#fff3e0") + eyes(48, 10, 3) + nose(50, 61, 5, 3.6) + mouth_w(64.6)
       + p("M46 70 q4 9 8 0Z", "#ff6b81"))
animal("fox", "Fox", "mint",
       both(p("M22 46 L26 12 L48 32Z", "#f0702f") + p("M27 26 L26 12 L34 20Z", INK)) + e(50, 57, 28, 25, "#f0702f")
       + both(p("M22 58 Q30 82 50 80 Q46 62 34 56Z", "#fff3e0")) + eyes(53, 11, 3) + nose(50, 72, 4.4, 3.2) + s("M50 75 v3", INK, 2))
animal("panda", "Panda", "lime",
       both(c(27, 30, 11, INK)) + e(50, 56, 29, 27, WHITE) + both(e(38, 52, 8, 10, INK, 20)) + c(38.5, 51, 3, WHITE) + c(61.5, 51, 3, WHITE)
       + c(39, 51.5, 1.5, INK) + c(61, 51.5, 1.5, INK) + nose(50, 63, 4.2, 3) + mouth_w(66))
animal("owl", "Owl", "navy",
       both(p("M24 30 L27 12 L42 26Z", "#8a5a36")) + e(50, 58, 30, 32, "#a8703f") + e(50, 78, 18, 16, "#e9c9a0")
       + both(c(37, 46, 13, "#fff1d6")) + c(37, 46, 6, INK) + c(63, 46, 6, INK) + c(39, 44, 2, WHITE) + c(65, 44, 2, WHITE)
       + p("M45 55 h10 l-5 9Z", "#ffb02e") + s("M42 76 q4 4 8 0 q4 4 8 0", "#a8703f", 2.4))
animal("frog", "Frog", "sun",
       e(50, 62, 32, 24, "#52c26a") + both(c(31, 39, 12, "#52c26a")) + both(c(31, 38, 7.5, WHITE)) + c(32, 39, 3.6, INK) + c(68, 39, 3.6, INK)
       + s("M32 64 q18 12 36 0", INK, 2.6) + blush(63, 23, "#ff6b81", 4) + c(46, 56, 1.1, shade("#52c26a", .7)) + c(54, 56, 1.1, shade("#52c26a", .7)))
animal("capybara", "Capybara", "teal",
       both(c(31, 31, 6.5, "#8f5d3c")) + r(24, 28, 52, 54, 22, "#b9825a") + r(34, 52, 32, 26, 12, "#9c6a45")
       + eyes(44, 12, 2.8) + e(45, 58, 2, 2.6, INK) + e(55, 58, 2, 2.6, INK) + s("M44 68 q6 4 12 0", INK, 2.2)
       + c(50, 22, 7, "#ff9f1c") + p("M50 15 q5 -6 9 -2 q-4 4 -9 2Z", "#2fae66"))
animal("bear", "Bear", "peach",
       both(c(27, 31, 10, "#8a5a36") + c(27, 31, 5, "#c79a6b")) + e(50, 56, 28, 26, "#8a5a36") + e(50, 65, 13, 10, "#e9c9a0")
       + eyes(51, 11, 3) + nose(50, 61, 5, 3.6) + mouth_w(64.6))
animal("polar-bear", "Polar bear", "blue",
       both(c(27, 31, 10, WHITE) + c(27, 31, 5, "#dfe7f5")) + e(50, 56, 28, 26, WHITE) + e(50, 65, 13, 10, "#eef3fb")
       + eyes(51, 11, 3) + nose(50, 61, 5, 3.6) + mouth_w(64.6) + blush(60, 19, "#ff8fa8", 4))
animal("rabbit", "Rabbit", "pink",
       both(e(39, 24, 8, 21, WHITE, -8) + e(39, 25, 3.6, 14, "#ffb3c7", -8)) + e(50, 62, 25, 22, WHITE)
       + eyes(58, 10, 3) + p("M47.4 65 h5.2 l-2.6 3Z", "#ff7a9a") + mouth_w(68) + r(47.4, 71.5, 5.2, 5, 1.2, "#f4f4f8") + blush(66, 17, "#ff8fa8", 4))
animal("koala", "Koala", "mint",
       both(c(24, 42, 15, "#9aa3b5") + c(24, 42, 8, "#e8ecf4")) + e(50, 56, 26, 25, "#9aa3b5")
       + eyes(52, 11, 3) + e(50, 61, 6.5, 9, INK) + s("M45 72 q5 3 10 0", INK, 2.2))
animal("penguin", "Penguin", "ice",
       e(50, 60, 31, 36, "#1f2a5c") + both(c(40, 50, 14, WHITE)) + e(50, 74, 20, 20, WHITE)
       + eyes(50, 10, 3) + p("M44 58 h12 l-6 8Z", "#ffb02e") + blush(60, 17, "#ff8fa8", 3.6))
animal("lion", "Lion", "coral",
       "".join(c(50 + 30 * x, 56 + 30 * y, 11, "#c8742a") for x, y in ((0, -1), (.7, -.7), (1, 0), (.7, .7), (0, 1), (-.7, .7), (-1, 0), (-.7, -.7)))
       + c(50, 56, 30, "#c8742a") + both(c(31, 36, 7, "#ffcf5c")) + e(50, 57, 22, 21, "#ffcf5c") + e(50, 65, 10, 8, "#fff1d6")
       + eyes(53, 9, 2.8) + nose(50, 61, 4.4, 3.2, "#7a3e1d") + mouth_w(64.4))
animal("tiger", "Tiger", "forest",
       both(c(28, 32, 9, "#f6922e") + c(28, 32, 4.5, INK)) + e(50, 56, 28, 26, "#f6922e") + e(50, 66, 14, 10, WHITE)
       + p("M46 31 l4 11 l4 -11Z", INK) + both(p("M22 52 l11 3 l-10 4Z", INK) + p("M25 64 l10 1 l-8 5Z", INK) + p("M38 32 l3 8 l-6 -4Z", INK))
       + eyes(52, 10, 3) + nose(50, 62, 4.6, 3.2, "#ff7a9a") + mouth_w(65.4))
animal("monkey", "Monkey", "sun",
       both(c(22, 52, 10, "#8a5a36") + c(22, 52, 5.5, "#f1c9a0")) + e(50, 54, 27, 27, "#8a5a36")
       + both(c(41, 49, 11, "#f1c9a0")) + e(50, 64, 17, 13, "#f1c9a0") + eyes(49, 8.5, 3)
       + e(47.6, 60, 1.2, 1.6, INK) + e(52.4, 60, 1.2, 1.6, INK) + s("M42 67 q8 6 16 0", INK, 2.4))
animal("pig", "Pig", "lime",
       both(p("M24 40 L28 18 L46 30Z", "#ff9fb8")) + e(50, 56, 28, 26, "#ffb6c9") + e(50, 62, 12, 9, "#ff8fab")
       + e(46, 62, 2, 3, "#c94f6f") + e(54, 62, 2, 3, "#c94f6f") + eyes(48, 11, 3) + s("M44 75 q6 3 12 0", "#c94f6f", 2.2))
animal("cow", "Cow", "sky",
       both(p("M30 26 q-8 -4 -7 -13 q8 2 12 9Z", "#f3e3c0") + e(22, 42, 9, 6, WHITE, -20)) + e(50, 52, 25, 28, WHITE)
       + p("M52 25 Q74 26 74 46 Q64 48 58 40 Q54 34 52 25Z", INK) + e(50, 70, 17, 12, "#ffb6c9")
       + e(44, 70, 2.2, 3, "#c94f6f") + e(56, 70, 2.2, 3, "#c94f6f") + c(40, 48, 3, INK) + c(60, 48, 3, WHITE) + c(60, 48, 1.6, INK) + c(41, 47, 1, WHITE))
animal("mouse", "Mouse", "violet",
       both(c(27, 34, 15, "#b6bccb") + c(27, 34, 9, "#ffb6c9")) + e(50, 60, 24, 22, "#c9cedb")
       + eyes(57, 9, 3) + c(50, 66, 3, "#ff7a9a") + mouth_w(68.6) + both(s("M34 66 l-10 -2 M34 69 l-10 2", INK, 1.4)))
animal("chick", "Chick", "sky",
       s("M50 24 q-6 -10 2 -12 M50 24 q4 -9 9 -6", "#ffb02e", 3) + c(50, 56, 29, "#ffd84d")
       + eyes(52, 11, 3) + p("M43 59 h14 l-7 8Z", "#ff8a1f") + blush(61, 19, "#ff6b81", 4))
animal("elephant", "Elephant", "peach",
       both(e(22, 50, 17, 22, "#8fa3c8") + e(23, 51, 10, 15, "#f5b5c8")) + e(50, 48, 24, 25, "#a3b6d9")
       + r(43, 50, 14, 40, 7, "#a3b6d9") + s("M45 66 h10 M45 73 h10 M45 80 h10", "#8fa3c8", 1.8) + eyes(46, 12, 3) + blush(55, 17, "#ff8fa8", 3.4))
animal("raccoon", "Raccoon", "teal",
       both(p("M23 42 L27 16 L46 30Z", "#7c8598") + p("M28 34 L30 22 L39 30Z", INK)) + e(50, 57, 28, 25, "#9aa3b5")
       + both(p("M22 52 Q34 40 48 50 Q42 62 28 62Z", "#2b2a3a")) + e(50, 68, 12, 9, WHITE) + c(39, 53, 3.2, WHITE) + c(61, 53, 3.2, WHITE)
       + c(39.5, 53.4, 1.7, INK) + c(60.5, 53.4, 1.7, INK) + nose(50, 64, 4, 3) + mouth_w(67))
animal("sloth", "Sloth", "lime",
       e(50, 56, 29, 27, "#9c7a5b") + e(50, 58, 22, 20, "#f1dcbc") + both(p("M28 56 Q36 44 46 52 Q40 60 32 62Z", "#6e5139"))
       + c(40, 54, 2.4, WHITE) + c(60, 54, 2.4, WHITE) + nose(50, 60, 4, 3, "#4a3524") + s("M43 66 q7 5 14 0", "#4a3524", 2.2))
animal("octopus", "Octopus", "navy",
       "".join(c(x, 78, 8, "#b06cf5") for x in (26, 38, 50, 62, 74)) + e(50, 50, 28, 30, "#b06cf5")
       + eyes(50, 10, 3.2) + smile(58, 5, 4) + blush(57, 18, "#ff8fc7", 4) + c(34, 34, 3, "#c995ff") + c(42, 28, 2, "#c995ff"))
animal("bee", "Bee", "sky",
       both(e(27, 40, 13, 9, WHITE, -25, ' opacity=".9"')) + e(50, 58, 26, 25, "#ffd23f")
       + p("M27 62 Q50 70 73 62 L71 70 Q50 78 29 70Z", INK) + p("M33 76 Q50 82 67 76 Q60 83 50 83 Q40 83 33 76Z", INK)
       + s("M43 34 q-4 -10 -10 -10 M57 34 q4 -10 10 -10", INK, 2.2) + c(33, 24, 2.6, INK) + c(67, 24, 2.6, INK)
       + eyes(50, 9, 3) + smile(55, 4.5, 3.4, INK, 2))
animal("deer", "Deer", "forest",
       both(s("M38 30 q-6 -8 -4 -18 M35 22 q-6 -1 -9 -7 M37 17 q4 -3 4 -8", "#c79a6b", 3.4) + e(22, 44, 10, 5.5, "#c98b54", -24))
       + e(50, 56, 22, 26, "#c98b54") + e(50, 68, 12, 10, "#f5dfc2") + eyes(52, 10, 3) + nose(50, 64, 4.4, 3.2)
       + c(40, 40, 1.5, "#f5dfc2") + c(46, 36, 1.5, "#f5dfc2") + c(57, 38, 1.5, "#f5dfc2"))
animal("whale", "Whale", "ice",
       p("M16 58 Q16 34 46 34 Q76 34 82 56 Q86 46 92 42 Q94 58 84 66 Q74 82 46 82 Q16 82 16 58Z", "#3d6bff")
       + p("M22 66 Q40 82 70 76 Q52 86 36 82 Q26 78 22 66Z", "#bfe0ff") + c(34, 56, 3, INK) + c(35, 55, 1, WHITE)
       + s("M48 30 q-2 -10 -10 -10 M48 30 q2 -10 10 -10", "#3d6bff", 3) + blush(63, 0, "#ff8fa8", 0))
animal("hedgehog", "Hedgehog", "peach",
       "".join(p(f"M{x} 50 l5 -{h} l5 {h}Z", "#6e5139") for x, h in ((18, 16), (27, 24), (36, 29), (45, 31), (54, 29), (63, 24), (72, 16)))
       + e(50, 60, 32, 24, "#6e5139") + e(50, 66, 22, 18, "#f1dcbc") + eyes(62, 8, 2.8) + nose(50, 68, 3.6, 2.8) + smile(72, 4, 3, INK, 2) + blush(69, 14, "#ff8fa8", 3.2))


# ------------------------------------------------------------------ creatures
def creature(aid, label, bg, body):
    add(aid, "creatures", label, bg, body)


def robot(body_col, eye_col, antenna):
    b = (s("M50 30 v-10", shade(body_col, .7), 3) + c(50, 17, 4.5, antenna) + r(18, 46, 8, 18, 4, shade(body_col, .7)) + r(74, 46, 8, 18, 4, shade(body_col, .7))
         + r(24, 30, 52, 48, 12, body_col) + r(31, 38, 38, 20, 8, INK) + c(41, 48, 4.5, eye_col) + c(59, 48, 4.5, eye_col)
         + r(38, 64, 24, 7, 3.5, shade(body_col, .7)) + "".join(r(x, 64, 2, 7, 0, body_col) for x in (43.5, 49, 54.5)))
    return b


creature("robot-blue", "Robot", "sun", robot("#bfd3ff", "#5cf2ff", "#f0504a"))
creature("robot-mint", "Robot, mint", "navy", robot("#5fd3a8", "#fff27a", "#ff8fc7"))
creature("robot-red", "Robot, red", "ice", robot("#f0504a", "#ffffff", "#ffc145"))


def alien(col):
    return (both(s("M40 30 q-6 -12 -12 -12", shade(col, .8), 3) + c(27, 18, 4, shade(col, 1.3))) + p("M22 50 Q22 26 50 26 Q78 26 78 50 Q78 82 50 84 Q22 82 22 50Z", col)
            + both(e(38, 52, 8, 11, INK, 18) + c(40, 48, 2.4, WHITE)) + s("M44 70 q6 4 12 0", INK, 2.2))


creature("alien-green", "Alien", "plum", alien("#8be36b"))
creature("alien-pink", "Alien, pink", "night", alien("#ff8fc7"))


def ghost(col):
    return (p("M24 88 V48 Q24 22 50 22 Q76 22 76 48 V88 L67.3 80 L58.6 88 L50 80 L41.4 88 L32.7 80Z", col)
            + e(41, 48, 4, 5.5, INK) + e(59, 48, 4, 5.5, INK) + e(50, 61, 4.5, 5.5, INK) + blush(57, 17, "#ff8fa8", 3.6))


creature("ghost", "Ghost", "violet", ghost(WHITE))
creature("ghost-mint", "Ghost, mint", "navy", ghost("#b9f5dc"))
creature("ghost-night", "Ghost at night", "night", ghost("#ffe9a8"))


def cyclops(col, horn):
    return (both(p("M28 36 L24 16 L40 28Z", horn)) + r(20, 28, 60, 58, 26, col) + c(50, 50, 13, WHITE) + c(50, 51, 6.5, INK) + c(52.4, 48.6, 2.2, WHITE)
            + p("M36 68 Q50 80 64 68Z", INK) + p("M42 68 l3 5 l3 -5Z M52 68 l3 5 l3 -5Z", WHITE))


creature("monster-teal", "One-eyed monster", "coral", cyclops("#1fb5ad", "#fff1d6"))
creature("monster-purple", "One-eyed monster, purple", "lime", cyclops("#8b6cf6", "#ffc145"))
creature("monster-orange", "One-eyed monster, orange", "navy", cyclops("#ff9f43", "#ffffff"))
creature("slime", "Slime", "pink",
         p("M16 74 Q16 34 50 30 Q84 34 84 74 Q84 84 74 84 H26 Q16 84 16 74Z", "#7be07e") + e(36, 44, 7, 4, "#b6f5b0", -30)
         + eyes(60, 10, 3.2) + smile(66, 5, 4) + c(22, 26, 3.5, "#7be07e") + c(80, 22, 2.5, "#7be07e"))
creature("dino", "Dinosaur", "sun",
         "".join(p(f"M{x} 30 l6 -11 l6 11Z", "#2a9d5c") for x in (30, 44, 58)) + r(20, 28, 60, 56, 24, "#49c97a") + r(40, 54, 48, 26, 13, "#49c97a")
         + c(40, 46, 4, INK) + c(41.4, 44.6, 1.3, WHITE) + c(78, 62, 1.6, "#2a9d5c") + s("M56 72 h26", "#2a9d5c", 2.4)
         + p("M60 72 l3 5 l3 -5Z M70 72 l3 5 l3 -5Z", WHITE) + blush(56, 0, "#ff8fa8", 0) + c(30, 58, 4, "#ff8fa8", ' opacity=".4"'))
creature("yeti", "Yeti", "blue",
         "".join(c(x, y, 12, WHITE) for x, y in ((28, 34), (44, 26), (60, 27), (73, 37), (22, 52), (78, 54), (26, 70), (74, 70), (40, 80), (60, 80)))
         + c(50, 54, 28, WHITE) + e(50, 56, 19, 18, "#9fd3ff") + eyes(52, 8, 2.8) + p("M42 61 Q50 70 58 61Z", INK) + p("M45 61 l2 3.4 l2 -3.4Z M51 61 l2 3.4 l2 -3.4Z", WHITE))
creature("astronaut", "Astronaut", "night",
         c(20, 24, 1.4, WHITE) + c(82, 18, 1.8, WHITE) + c(88, 60, 1.2, WHITE) + c(12, 70, 1.6, WHITE)
         + e(50, 100, 34, 20, "#e9eef8") + c(50, 50, 30, "#f4f6fb") + r(27, 34, 46, 34, 16, "#1f2a5c")
         + p("M33 44 Q36 38 44 38 L38 50 Q33 50 33 44Z", "#6ea8ff", ' opacity=".55"') + eyes(53, 8, 2.6, WHITE, False) + smile(59, 4.5, 3.4, WHITE, 2)
         + r(46, 80, 8, 5, 2, "#f0504a"))
creature("ninja", "Ninja", "red",
         e(50, 104, 36, 25, "#141833") + c(50, 50, 27, "#141833") + r(27, 42, 46, 15, 7.5, "#e0a878") + eyes(49.5, 9, 2.8)
         + s("M33 44 l9 2.4 M67 44 l-9 2.4", INK, 2.4) + p("M76 44 l14 -8 l-3 10 l7 6 l-17 -2Z", "#141833"))
creature("pumpkin", "Pumpkin", "plum",
         r(47, 16, 7, 12, 3, "#2a9d5c") + e(32, 58, 18, 25, "#ff8a1f") + e(68, 58, 18, 25, "#ff8a1f") + e(50, 58, 20, 27, "#ffa23f")
         + p("M36 48 l8 2 l-6 6Z", INK) + mir(p("M36 48 l8 2 l-6 6Z", INK)) + p("M34 64 Q50 78 66 64 l-5 0 l-3 4 l-4 -4 l-4 0 l-4 4 l-4 -4 l-3 0Z", INK))
creature("wizard", "Wizard", "navy",
         e(50, 104, 36, 25, "#8b6cf6") + e(50, 54, 19, 20, "#f6c9a0") + p("M30 56 Q30 82 50 86 Q70 82 70 56 Q62 66 50 62 Q38 66 30 56Z", WHITE)
         + p("M24 40 L52 6 L76 40Z", "#8b6cf6") + e(50, 40, 30, 6, "#6d3fa8") + p("M50 20 l2 5 l5 0 l-4 3 l2 5 l-5 -3 l-5 3 l2 -5 l-4 -3 l5 0Z", "#ffd166")
         + eyes(51, 8, 2.6) + s("M45 66 q5 3 10 0", INK, 2))


# ------------------------------------------------------------------ objects & food
def obj(aid, label, bg, body):
    add(aid, "things", label, bg, body)


def kface(cx, cy, dx=7, col=INK, sm=4, cheeks=True, rad=2.4):
    g = c(cx - dx, cy, rad, col) + c(cx + dx, cy, rad, col) + s(f"M{cx - sm} {cy + 5} q{sm} {sm * .8} {2 * sm} 0", col, 2)
    if cheeks:
        g += c(cx - dx - 5, cy + 4.5, 2.8, "#ff6b81", ' opacity=".4"') + c(cx + dx + 5, cy + 4.5, 2.8, "#ff6b81", ' opacity=".4"')
    return g


obj("cloud", "Nimbus cloud", "blue",
    c(34, 56, 16, WHITE) + c(52, 44, 21, WHITE) + c(70, 58, 14, WHITE) + r(20, 54, 64, 20, 10, WHITE) + kface(50, 58))
obj("cloud-storm", "Storm cloud", "night",
    p("M52 62 L40 82 H50 L44 96 L64 74 H53 L60 62Z", "#ffd23f") + c(34, 46, 15, "#c9d3ea") + c(52, 36, 20, "#c9d3ea") + c(70, 49, 13, "#c9d3ea") + r(20, 44, 64, 19, 9.5, "#c9d3ea")
    + kface(50, 49, 7, INK, 4, False))
obj("popcorn", "Popcorn", "sky",
    "".join(c(x, y, rr, "#fff3c4") for x, y, rr in ((32, 36, 10), (46, 28, 11), (60, 30, 10), (70, 39, 9), (40, 42, 9), (56, 42, 10)))
    + p("M24 44 H76 L70 88 H30Z", WHITE) + "".join(p(f"M{x} 44 h{w} l{-w * .12 - a} 44 h{-w * .76}Z", "#f0504a") for x, w, a in ((24, 10.4, 1.2),))
    + p("M34.4 44 h10.4 l-1.3 44 h-7.8Z", "#f0504a") + p("M55.2 44 h10.4 l-2.6 44 h-7.8Z", "#f0504a") + p("M24 44 h3 l4.6 44 h-1.6Z", "#f0504a") + p("M76 44 h-3 l-4.6 44 h1.6Z", "#f0504a")
    + kface(50, 62, 7, INK, 4))
obj("pizza", "Pizza", "mint",
    p("M18 28 Q50 12 82 28 L50 90Z", "#e9a23b") + p("M23 32 Q50 20 77 32 L50 84Z", "#ffd45e")
    + c(42, 40, 5, "#e0453a") + c(60, 44, 5, "#e0453a") + c(50, 62, 4.5, "#e0453a") + c(51, 34, 2, "#2a9d5c") + c(42, 54, 2, "#2a9d5c") + c(58, 58, 2, "#2a9d5c"))
obj("cactus", "Cactus", "peach",
    r(40, 22, 20, 56, 10, "#2fae66") + s("M40 52 h-8 q-6 0 -6 -6 v-8", "#2fae66", 9) + s("M60 46 h8 q6 0 6 -6 v-6", "#2fae66", 9)
    + p("M30 76 H70 L66 94 H34Z", "#c9683b") + r(27, 72, 46, 8, 3, "#e07f4f") + kface(50, 44, 5, INK, 3, True, 2) + c(50, 21, 4.5, "#ff8fc7"))
obj("planet", "Planet", "night",
    c(18, 22, 1.5, WHITE) + c(84, 30, 1.2, WHITE) + c(76, 82, 1.6, WHITE) + c(14, 76, 1.1, WHITE)
    + e(50, 54, 40, 10, "none", -18, ' stroke="#ffd98a" stroke-width="5"') + c(50, 52, 24, "#ff9f43") + p("M27 46 Q50 38 73 46 Q72 42 70 39 Q50 33 30 39 Q28 42 27 46Z", "#ffc27a")
    + p("M27.5 60 Q50 68 72.5 60 Q70 66 66 70 Q50 75 34 70 Q30 66 27.5 60Z", "#e9822a")
    + p("M12.5 64.6 A40 10 -18 0 0 87.5 40.4", "none", ' stroke="#ffd98a" stroke-width="5" stroke-linecap="round" transform="rotate(0)"'))
obj("rocket", "Rocket", "navy",
    c(20, 20, 1.4, WHITE) + c(82, 26, 1.6, WHITE) + c(16, 62, 1.2, WHITE)
    + p("M42 78 Q50 98 58 78Z", "#ffb02e") + p("M36 62 L24 78 L38 74Z", "#f0504a") + mir(p("M36 62 L24 78 L38 74Z", "#f0504a"))
    + p("M50 10 Q68 30 64 76 H36 Q32 30 50 10Z", WHITE) + p("M50 10 Q59 20 62.5 34 H37.5 Q41 20 50 10Z", "#f0504a") + c(50, 50, 8, "#4db5ff") + c(50, 50, 8, "none", ' stroke="#1f2a5c" stroke-width="3"'))
obj("donut", "Donut", "sky",
    c(50, 52, 31, "#e9b877") + p("M21 50 Q20 22 50 22 Q80 22 79 50 Q78 60 72 58 Q68 66 60 62 Q54 70 46 64 Q40 70 34 62 Q26 66 21 50Z", "#ff8fc7") + c(50, 52, 10, BG["sky"])
    + "".join(r(x, y, 6, 2.4, 1.2, col, rot) for x, y, col, rot in ((34, 34, WHITE, 30), (50, 28, "#ffd23f", -20), (64, 36, "#5fd3a8", 50), (28, 48, "#4db5ff", -40), (68, 50, WHITE, 10), (40, 30, "#8b6cf6", 80))))
obj("ice-cream", "Ice cream", "lilac",
    p("M34 54 H66 L50 94Z", "#e9a25b") + s("M40 60 l14 22 M48 56 l10 16 M60 60 l-14 22 M52 56 l-10 16", "#c9803b", 1.6)
    + c(38, 44, 13, "#ff8fc7") + c(62, 44, 13, "#fff1d6") + c(50, 30, 14, "#7be0c3") + c(50, 15, 4.5, "#f0504a") + kface(50, 32, 5, INK, 3, False, 2))
obj("mushroom", "Mushroom", "forest",
    r(38, 52, 24, 34, 11, "#fff1d6") + p("M14 56 Q14 20 50 20 Q86 20 86 56 Q50 64 14 56Z", "#f0504a") + c(34, 38, 6, WHITE) + c(58, 32, 7.5, WHITE) + c(72, 46, 4.5, WHITE) + c(22, 50, 3.5, WHITE)
    + kface(50, 68, 5, INK, 3, True, 2))
obj("star", "Star", "violet",
    p("M50 12 L60.6 36.4 L87 38.8 L67 56.2 L73 82 L50 68.4 L27 82 L33 56.2 L13 38.8 L39.4 36.4Z", "#ffd23f", ' stroke="#ffd23f" stroke-width="6" stroke-linejoin="round"') + kface(50, 50, 7))
obj("moon", "Moon", "night",
    c(22, 24, 1.5, WHITE) + c(80, 20, 1.2, WHITE) + c(84, 70, 1.6, WHITE) + c(18, 80, 1.1, WHITE)
    + p("M62 16 A36 36 0 1 0 84 62 A29 29 0 0 1 62 16Z", "#ffe9a8") + c(38, 50, 2.4, INK) + s("M40 62 q6 4 11 -1", INK, 2) + c(34, 58, 2.8, "#ff8fa8", ' opacity=".5"'))
obj("sun", "Sun", "sky",
    "".join(r(47, 8, 6, 16, 3, "#ffb02e", a, f' transform="rotate({a} 50 52)"') if False else f'<rect x="47" y="8" width="6" height="15" rx="3" fill="#ffb02e" transform="rotate({a} 50 52)"/>' for a in range(0, 360, 45))
    + c(50, 52, 24, "#ffd23f") + kface(50, 50, 8))
obj("cupcake", "Cupcake", "mint",
    p("M28 58 H72 L66 90 H34Z", "#8b6cf6") + s("M38 62 l2 24 M50 62 v24 M62 62 l-2 24", "#6d3fa8", 2)
    + c(36, 52, 11, "#ffb6d9") + c(64, 52, 11, "#ffb6d9") + c(50, 42, 15, "#ffb6d9") + c(50, 54, 12, "#ffb6d9") + c(50, 24, 5, "#f0504a") + kface(50, 46, 6, INK, 3.4, False, 2.2))
obj("avocado", "Avocado", "sun",
    p("M50 12 Q68 12 70 40 Q84 62 74 78 Q64 92 50 92 Q36 92 26 78 Q16 62 30 40 Q32 12 50 12Z", "#2f8f4e") + p("M50 20 Q62 20 63 42 Q75 62 67 75 Q60 85 50 85 Q40 85 33 75 Q25 62 37 42 Q38 20 50 20Z", "#d9ec8c")
    + c(50, 64, 13, "#8a5a36") + kface(50, 42, 6, INK, 3.4, True, 2.2))
obj("watermelon", "Watermelon", "navy",
    p("M10 40 A40 40 0 0 0 90 40Z", "#2fae66") + p("M16 40 A34 34 0 0 0 84 40Z", "#eaffd8") + p("M20 40 A30 30 0 0 0 80 40Z", "#ff5d73")
    + "".join(e(x, y, 1.4, 2.4, INK) for x, y in ((34, 50), (50, 58), (66, 50), (42, 62), (58, 62))) + c(40, 46, 0, INK))
obj("coffee", "Coffee cup", "sand",
    s("M70 50 q14 0 14 12 q0 12 -16 12", WHITE, 6) + p("M22 42 H74 L70 80 Q69 90 58 90 H38 Q27 90 26 80Z", WHITE) + e(48, 43, 26, 5, "#6e4a2f")
    + s("M38 30 q-5 -7 0 -14 M50 30 q-5 -7 0 -14 M62 30 q-5 -7 0 -14", WHITE, 3, ' opacity=".85"') + kface(48, 62, 7))
obj("flower", "Flower", "lime",
    "".join(f'<ellipse cx="50" cy="28" rx="11" ry="16" fill="#ff8fc7" transform="rotate({a} 50 50)"/>' for a in range(0, 360, 60)) + c(50, 50, 14, "#ffd23f") + kface(50, 48, 5, INK, 3, False, 2))
obj("lightning", "Lightning", "plum", p("M58 8 L24 56 H46 L38 92 L78 40 H54Z", "#ffd23f", ' stroke="#ffd23f" stroke-width="4" stroke-linejoin="round"'))
obj("heart", "Heart", "pink", p("M50 86 Q14 60 14 38 Q14 20 32 20 Q44 20 50 32 Q56 20 68 20 Q86 20 86 38 Q86 60 50 86Z", "#f0504a") + e(32, 34, 6, 4, "#ff8a85", -35) + kface(50, 48, 8, WHITE, 4, False))
obj("rainbow", "Rainbow", "ice",
    "".join(f'<path d="M{50 - rr} 70 A{rr} {rr} 0 0 1 {50 + rr} 70" fill="none" stroke="{col}" stroke-width="7.4"/>' for rr, col in ((38, "#f0504a"), (30.8, "#ffb02e"), (23.6, "#ffd23f"), (16.4, "#5fd3a8"), (9.2, "#4db5ff")))
    + c(22, 72, 9, WHITE) + c(12, 76, 7, WHITE) + c(32, 76, 7, WHITE) + c(78, 72, 9, WHITE) + c(68, 76, 7, WHITE) + c(88, 76, 7, WHITE))
obj("mountain", "Mountain", "peach",
    c(74, 26, 10, "#fff1d6") + p("M-4 90 L34 30 L60 70 L72 52 L104 90Z", "#3d5a80") + p("M34 30 L44.4 46 L38 44 L33 50 L28 43 L24.6 45Z", WHITE) + p("M-4 90 L20 74 L44 90Z", "#2b4162") + r(-4, 86, 108, 18, 0, "#2b4162"))
obj("cherry", "Cherries", "cream",
    s("M36 60 Q40 26 62 18 M66 62 Q64 36 62 18", "#2a9d5c", 3) + p("M62 18 q14 -6 20 4 q-12 6 -20 -4Z", "#2fae66") + c(34, 68, 15, "#e0303b") + c(66, 70, 15, "#f0504a") + e(28, 62, 4, 2.6, "#ff8a85", -35) + e(60, 64, 4, 2.6, "#ff9a95", -35))
obj("burger", "Burger", "teal",
    p("M18 46 Q18 20 50 20 Q82 20 82 46Z", "#e9a23b") + "".join(e(x, y, 2, 1.2, "#fff1d6", rot) for x, y, rot in ((36, 32, 20), (50, 27, 0), (64, 33, -20), (44, 38, 10), (58, 39, -10)))
    + p("M14 50 q6 -6 12 0 q6 6 12 0 q6 -6 12 0 q6 6 12 0 q6 -6 12 0 q6 6 12 0 v6 H14Z", "#5fd35f") + r(16, 55, 68, 11, 5, "#7a4a2a") + p("M16 66 H84 L72 74 L62 66Z", "#ffd23f") + r(18, 68, 64, 16, 8, "#e9a23b"))
obj("leaf", "Leaf", "cream", p("M18 82 Q14 30 82 16 Q88 76 34 84 Q26 86 18 82Z", "#2fae66") + s("M22 80 Q46 52 76 24 M40 62 l2 -16 M52 50 l2 -14 M40 62 l16 2 M52 50 l16 0", "#1f7a5a", 2.4))
obj("balloon", "Balloon", "sky", s("M50 70 q-6 10 2 22", WHITE, 2) + e(50, 42, 24, 29, "#f0504a") + p("M46 70 h8 l-4 -5Z", "#c9302c") + e(40, 30, 6, 9, "#ff8a85", 20))


# ------------------------------------------------------------------ hobbies
def hob(aid, label, bg, body):
    add(aid, "hobbies", label, bg, body)


hob("football", "Football", "forest",
    c(50, 50, 31, WHITE) + p("M50 36 L63 45.6 L58 61 H42 L37 45.6Z", INK)
    + s("M50 36 V20 M63 45.6 L78.6 40 M58 61 L67.6 75 M42 61 L32.4 75 M37 45.6 L21.4 40", INK, 2.6)
    + s("M38 22 L50 20 L62 22 M78.6 40 L80 54 M67.6 75 L56 80 M32.4 75 L44 80 M21.4 40 L20 54", INK, 2.6) + c(50, 50, 31, "none", f' stroke="{INK}" stroke-width="2.6"'))
hob("basketball", "Basketball", "navy",
    c(50, 50, 31, "#ff8a1f") + s("M19 50 H81 M50 19 V81 M28 28 Q44 50 28 72 M72 28 Q56 50 72 72", INK, 2.6))
hob("tennis", "Tennis ball", "blue", c(50, 50, 31, "#d6f24a") + s("M24 32 Q46 50 24 68 M76 32 Q54 50 76 68", WHITE, 3.4))
hob("gamepad", "Gamepad", "violet",
    p("M26 34 H74 Q88 34 90 56 Q92 76 80 76 Q72 76 66 64 H34 Q28 76 20 76 Q8 76 10 56 Q12 34 26 34Z", WHITE)
    + r(26, 44, 5, 15, 1.5, INK) + r(21, 49, 15, 5, 1.5, INK) + c(66, 46, 3.6, "#f0504a") + c(74, 54, 3.6, "#4db5ff") + c(58, 54, 3.6, "#ffd23f") + c(66, 62, 3.6, "#5fd3a8"))
hob("headphones", "Headphones", "coral",
    s("M22 60 V50 Q22 20 50 20 Q78 20 78 50 V60", WHITE, 7) + r(14, 52, 17, 30, 8.5, "#141833") + r(69, 52, 17, 30, 8.5, "#141833") + r(18, 58, 6, 18, 3, "#ff8fc7") + r(76, 58, 6, 18, 3, "#ff8fc7"))
hob("music", "Music note", "teal",
    p("M40 24 L76 16 V28 L40 36Z", WHITE) + r(36, 26, 6, 44, 3, WHITE) + r(70, 20, 6, 42, 3, WHITE) + e(31, 72, 12, 9, WHITE, -20) + e(65, 64, 12, 9, WHITE, -20))
hob("clapper", "Clapperboard", "sun",
    r(18, 44, 64, 40, 6, "#141833") + r(16, 26, 66, 14, 4, "#141833", -8) + "".join(p(f"M{x} 44 h9 l-7 10 h-9Z", WHITE) for x in (26, 44, 62))
    + f'<g transform="rotate(-8 49 33)">' + "".join(p(f"M{x} 26 h9 l-7 14 h-9Z", WHITE) for x in (26, 44, 62)) + "</g>" + r(18, 54, 64, 30, 6, "#141833") + s("M28 66 h44 M28 74 h28", "#4b4f68", 3))
hob("film-reel", "Film reel", "red",
    c(50, 50, 32, "#141833") + "".join(f'<circle cx="50" cy="30" r="7.5" fill="{BG["red"]}" transform="rotate({a} 50 50)"/>' for a in range(0, 360, 72)) + c(50, 50, 5, WHITE))
hob("dice", "Dice", "mint",
    r(20, 20, 60, 60, 13, WHITE, 8) + f'<g transform="rotate(8 50 50)">' + "".join(c(x, y, 5, INK) for x, y in ((35, 35), (65, 35), (50, 50), (35, 65), (65, 65))) + "</g>")
hob("vinyl", "Vinyl record", "peach",
    c(50, 50, 33, "#141833") + c(50, 50, 26, "none", ' stroke="#34385a" stroke-width="1.6"') + c(50, 50, 20, "none", ' stroke="#34385a" stroke-width="1.6"') + c(50, 50, 12, "#f0504a") + c(50, 50, 2.6, WHITE)
    + p("M50 17 A33 33 0 0 1 83 50 L76 50 A26 26 0 0 0 50 24Z", WHITE, ' opacity=".12"'))
hob("camera", "Camera", "lilac",
    r(36, 24, 22, 12, 4, "#141833") + r(14, 32, 72, 48, 10, "#141833") + c(50, 56, 17, WHITE) + c(50, 56, 11, "#4db5ff") + c(46, 52, 3.4, WHITE, ' opacity=".8"') + c(74, 42, 3, "#ffd23f"))
hob("palette", "Paint palette", "sky",
    p("M50 16 Q86 16 86 46 Q86 62 70 60 Q60 59 60 68 Q60 84 46 84 Q14 84 14 50 Q14 16 50 16Z", "#f3d9a4") + c(34, 36, 6, "#f0504a") + c(52, 28, 6, "#ffd23f") + c(70, 38, 6, "#5fd3a8") + c(28, 54, 6, "#8b6cf6") + c(40, 70, 6, "#3d6bff"))
hob("book", "Book", "plum",
    p("M14 28 Q34 20 50 30 V82 Q34 72 14 80Z", WHITE) + p("M86 28 Q66 20 50 30 V82 Q66 72 86 80Z", "#f1f1f8") + s("M22 40 q12 -4 20 0 M22 50 q12 -4 20 0 M22 60 q12 -4 20 0 M58 40 q8 -4 20 0 M58 50 q8 -4 20 0 M58 60 q8 -4 20 0", "#b9bcd0", 2)
    + p("M62 22 h10 v24 l-5 -5 l-5 5Z", "#f0504a"))
hob("trophy", "Trophy", "blue",
    s("M30 28 H18 Q18 48 34 50 M70 28 H82 Q82 48 66 50", "#ffd23f", 5) + p("M28 20 H72 V40 Q72 62 50 62 Q28 62 28 40Z", "#ffd23f") + r(46, 60, 8, 14, 0, "#ffb02e") + r(34, 72, 32, 10, 4, "#ffb02e")
    + p("M50 28 l3 7 l7 .6 l-5.4 4.6 l1.8 7 l-6.4 -4 l-6.4 4 l1.8 -7 l-5.4 -4.6 l7 -.6Z", WHITE))
hob("skateboard", "Skateboard", "sun",
    r(10, 40, 80, 14, 7, "#f0504a", -14) + f'<g transform="rotate(-14 50 47)">' + r(18, 44, 64, 3, 1.5, "#ff8a85") + c(28, 62, 7, "#141833") + c(72, 62, 7, "#141833") + c(28, 62, 2.6, WHITE) + c(72, 62, 2.6, WHITE) + "</g>")
hob("ticket", "Cinema ticket", "navy",
    p("M14 32 H86 V44 A6 6 0 0 0 86 56 V68 H14 V56 A6 6 0 0 0 14 44Z", "#ffd23f", ' transform="rotate(-10 50 50)"') + f'<g transform="rotate(-10 50 50)">' + s("M64 34 V66", "#e0a800", 2.4, ' stroke-dasharray="3 4"')
    + p("M40 40 l3 6.6 l7 .6 l-5.4 4.4 l1.8 7 l-6.4 -3.8 l-6.4 3.8 l1.8 -7 l-5.4 -4.4 l7 -.6Z", "#f0504a") + "</g>")
hob("glasses-3d", "3D glasses", "cream",
    p("M10 36 H90 V60 Q90 68 82 68 H62 Q56 68 54 60 H46 Q44 68 38 68 H18 Q10 68 10 60Z", "#141833") + r(17, 43, 24, 18, 4, "#f0504a") + r(59, 43, 24, 18, 4, "#3db5ff"))
hob("controller-joystick", "Arcade stick", "pink",
    r(18, 62, 64, 22, 8, "#141833") + r(46, 34, 8, 32, 4, "#b9bcd0") + c(50, 28, 13, "#f0504a") + e(45, 23, 4, 2.6, "#ff8a85", -30) + c(30, 73, 4, "#ffd23f") + c(70, 73, 4, "#5fd3a8"))
hob("chess", "Chess knight", "slate",
    p("M34 84 H70 V76 H34Z", WHITE) + p("M38 76 Q36 56 46 46 L34 50 Q28 44 36 34 Q44 18 60 20 L58 14 Q76 24 72 52 Q70 66 66 76Z", WHITE) + c(52, 32, 2.6, INK) + s("M62 26 q4 10 2 22", "#c9cedb", 2.4))
hob("guitar", "Guitar", "teal",
    f'<g transform="rotate(30 50 50)">' + r(47, 8, 6, 46, 2, "#6e4a2f") + r(44, 4, 12, 12, 3, "#141833") + c(50, 62, 15, "#e9a23b") + c(50, 78, 19, "#e9a23b") + c(50, 68, 6, "#6e4a2f") + r(44, 82, 12, 4, 2, "#6e4a2f")
    + s("M48.6 14 V84 M51.4 14 V84", WHITE, .8, ' opacity=".8"') + "</g>")


# ------------------------------------------------------------------ abstract
def absx(aid, label, body, bg="#000000"):
    add(aid, "abstract", label, bg, body, glow=False)


def grad(aid, a, b, extra=""):
    return f'<defs><linearGradient id="g-{aid}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{a}"/><stop offset="1" stop-color="{b}"/></linearGradient></defs><rect x="-2" y="-2" width="104" height="104" fill="url(#g-{aid})"/>{extra}'


absx("abs-sunset", "Sunset", grad("abs-sunset", "#ff5f6d", "#ffc371", c(50, 62, 22, "#fff1d6", ' opacity=".9"') + r(-2, 62, 104, 42, 0, "#6d3fa8") + s("M18 72 h64 M30 80 h40 M40 88 h20", "#fff1d6", 2.4, ' opacity=".7"')))
absx("abs-ocean", "Ocean waves", grad("abs-ocean", "#36d1dc", "#5b86e5", "".join(p(f"M-10 {y} q15 -12 30 0 t30 0 t30 0 t30 0 V110 H-10Z", WHITE, f' opacity="{o}"') for y, o in ((40, .18), (56, .22), (72, .28)))))
absx("abs-rings", "Rings", grad("abs-rings", "#b721ff", "#21d4fd", "".join(c(50, 50, rr, "none", f' stroke="#ffffff" stroke-width="5" opacity="{o}"') for rr, o in ((12, .9), (24, .6), (36, .4), (48, .25)))))
absx("abs-stripes", "Stripes", grad("abs-stripes", "#ee0979", "#ff6a00", "".join(r(x, -30, 9, 160, 0, WHITE, 0, f' opacity=".2" transform="rotate(35 50 50)"') for x in range(-20, 120, 22))))
absx("abs-dots", "Dots", grad("abs-dots", "#43e97b", "#38f9d7", "".join(c(x, y, 4.2, WHITE, ' opacity=".55"') for x in range(14, 100, 18) for y in range(14, 100, 18))))
absx("abs-blobs", "Blobs", grad("abs-blobs", "#a18cd1", "#fbc2eb", c(28, 30, 22, "#ff8fc7", ' opacity=".8"') + c(70, 44, 26, "#8b6cf6", ' opacity=".75"') + c(40, 76, 24, "#ffd23f", ' opacity=".8"')))
absx("abs-peaks", "Peaks", grad("abs-peaks", "#141833", "#3d6bff", p("M-2 102 L24 46 L44 78 L66 30 L102 102Z", "#8b6cf6", ' opacity=".9"') + p("M-2 102 L36 62 L58 86 L78 60 L102 90 V102Z", "#ff8fc7", ' opacity=".85"') + c(80, 22, 7, "#ffe9a8")))
absx("abs-checker", "Checker", grad("abs-checker", "#f7971e", "#ffd200", "".join(r(x, y, 25, 25, 0, WHITE, 0, ' opacity=".28"') for x in range(0, 100, 25) for y in range(0, 100, 25) if (x + y) // 25 % 2 == 0)))
absx("abs-aurora", "Aurora", grad("abs-aurora", "#0f2027", "#2c5364", s("M-5 70 Q25 20 50 50 T105 30", "#5fd3a8", 12, ' opacity=".8"') + s("M-5 86 Q30 40 55 66 T105 50", "#8b6cf6", 10, ' opacity=".75"') + c(20, 18, 1.4, WHITE) + c(74, 14, 1.2, WHITE) + c(88, 78, 1.4, WHITE)))
absx("abs-pie", "Quarters", r(-2, -2, 52, 52, 0, "#ff7a6b") + r(50, -2, 52, 52, 0, "#ffc145") + r(-2, 50, 52, 52, 0, "#3d6bff") + r(50, 50, 52, 52, 0, "#5fd3a8") + c(50, 50, 24, "#fff1d6") + p("M50 26 A24 24 0 0 1 74 50 H50Z", "#141833"))
absx("abs-zigzag", "Zigzag", grad("abs-zigzag", "#4facfe", "#00f2fe", "".join(s(f"M-6 {y} l14 -12 l14 12 l14 -12 l14 12 l14 -12 l14 12 l14 -12 l14 12", WHITE, 5, ' opacity=".45"') for y in (28, 50, 72, 94))))
absx("abs-petals", "Petals", grad("abs-petals", "#ff9a9e", "#fecfef", "".join(f'<ellipse cx="50" cy="26" rx="13" ry="26" fill="#ffffff" opacity=".45" transform="rotate({a} 50 50)"/>' for a in range(0, 360, 45)) + c(50, 50, 8, "#ff5d8f")))
absx("abs-sliced", "Slices", r(-2, -2, 104, 104, 0, "#1f2a5c") + p("M-2 -2 H60 L-2 60Z", "#ff7a6b") + p("M102 102 H40 L102 40Z", "#5fd3a8") + c(50, 50, 14, "#ffc145"))
absx("abs-bubbles", "Bubbles", grad("abs-bubbles", "#667eea", "#764ba2", "".join(c(x, y, rr, "none", ' stroke="#ffffff" stroke-width="2.4" opacity=".7"') + c(x - rr * .35, y - rr * .35, rr * .18, WHITE, ' opacity=".8"') for x, y, rr in ((30, 34, 16), (68, 28, 10), (64, 66, 20), (26, 74, 9), (46, 54, 6)))))
absx("abs-nimbus", "Nimbus sky", grad("abs-nimbus", "#22d3ee", "#7c3aed", c(30, 70, 15, WHITE, ' opacity=".9"') + c(48, 60, 19, WHITE, ' opacity=".9"') + c(68, 70, 14, WHITE, ' opacity=".9"') + r(16, 68, 66, 18, 9, WHITE, 0, ' opacity=".9"') + c(76, 26, 9, "#ffe9a8")))
absx("abs-pixel", "Pixels", r(-2, -2, 104, 104, 0, "#141833") + "".join(r(x * 20 + 1, y * 20 + 1, 18, 18, 4, col) for (x, y), col in zip(
    [(a, b) for b in range(5) for a in range(5)],
    ["#3d6bff", "#141833", "#8b6cf6", "#141833", "#5fd3a8", "#141833", "#ff8fc7", "#141833", "#ffc145", "#141833", "#5fd3a8", "#141833", "#3d6bff", "#141833", "#ff7a6b",
     "#141833", "#ffc145", "#141833", "#8b6cf6", "#141833", "#ff7a6b", "#141833", "#5fd3a8", "#141833", "#3d6bff"]) if col != "#141833"))
absx("abs-moonrise", "Moonrise", grad("abs-moonrise", "#2b1055", "#7597de", c(50, 46, 20, "#fff1d6") + c(58, 40, 4, "#f3dcb0") + c(44, 52, 3, "#f3dcb0") + p("M-2 102 V76 Q20 60 44 76 T102 70 V102Z", "#141833")))
absx("abs-candy", "Candy", grad("abs-candy", "#ff8fc7", "#ffd23f", "".join(f'<path d="M50 50 L{50 + 80 * __import__("math").cos(a * 3.14159 / 180):.1f} {50 + 80 * __import__("math").sin(a * 3.14159 / 180):.1f} A80 80 0 0 1 {50 + 80 * __import__("math").cos((a + 22.5) * 3.14159 / 180):.1f} {50 + 80 * __import__("math").sin((a + 22.5) * 3.14159 / 180):.1f}Z" fill="#ffffff" opacity=".35"/>' for a in range(0, 360, 45)) + c(50, 50, 9, WHITE)))


CATS = [("people", "People"), ("animals", "Animals"), ("creatures", "Creatures"), ("things", "Food & things"), ("hobbies", "Hobbies"), ("abstract", "Abstract")]


def main():
    keep = set()
    for aid, cat, label, svg in AVATARS:
        fn = aid + ".svg"
        keep.add(fn)
        with open(os.path.join(HERE, fn), "w") as f:
            f.write(svg + "\n")
    for fn in os.listdir(HERE):
        if fn.endswith(".svg") and fn not in keep:
            os.remove(os.path.join(HERE, fn))
    manifest = {"categories": [{"id": k, "name": n} for k, n in CATS],
                "avatars": [{"id": aid, "cat": cat, "label": label} for aid, cat, label, _ in AVATARS]}
    with open(os.path.join(HERE, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=1)
        f.write("\n")
    print(len(AVATARS), "avatars")


if __name__ == "__main__":
    main()
