"""intros.py matching regressions (no ffmpeg): an intro shared by two episodes must be found from its first frame even
when the two files' 1/8 s frame grids are offset by half a frame (that used to break the run and start Skip Intro ~10 s late)."""
import os, random, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import intros

FPS = intros.FPS
fails = 0
def check(name, ok, info=""):
    global fails
    print(("ok   " if ok else "FAIL ") + name, info)
    fails += 0 if ok else 1

rng = random.Random(7)
def noise(n): return [rng.randrange(1 << 16) for _ in range(n)]
intro = noise(40 * FPS)
# episode B's copy of the intro "jitters": every frame is the neighbour of the true one 1 frame either way, like two
# encodes whose grids sit half a frame apart
jit = [intro[min(len(intro) - 1, max(0, i + rng.choice((-1, 0, 1))))] for i in range(len(intro))]
a = noise(50 * FPS) + intro + noise(100 * FPS)
b = noise(20 * FPS) + jit + noise(120 * FPS)
m = intros.longest_common(a, b, 15 * FPS, 150 * FPS)
check("match found", m is not None, m)
if m:
    sa, ea, sb, eb = m[:4] if isinstance(m, (tuple, list)) else (m["a"], None, None, None)
    check("starts at the intro's first second in A", abs(sa - 50 * FPS) <= FPS, m)
    check("runs to the end of the intro in A", ea is None or abs(ea - 90 * FPS) <= 2 * FPS, m)
check("version bumped so old late markers are recomputed", intros.VERSION >= 3)
print(f"{fails} failed")
sys.exit(1 if fails else 0)
