"""Writes compat/linkpake_vectors.json from server/linkpake.py with fixed scalars (checked by `cargo test`)."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "server"))
import linkpake as L
xa, yb, xb = 0x1234567890abcdef ** 7 % L.Q, 0xfedcba0987654321 ** 9 % L.Q, 0x0badc0ffee ** 11 % L.Q
w = L.code_scalar("123456")
X = L._hex(pow(L.G, xa, L.P) * pow(L.M, w, L.P) % L.P)
Y = L._hex(pow(L.G, yb, L.P) * pow(L.N, w, L.P) % L.P)
xv = L._num(X)
k = pow(xv * pow(pow(L.M, w, L.P), L.P - 2, L.P) % L.P, yb, L.P)
key = L._h("nimbus-link-v2", "aaaa1111", "bbbb2222", L._hex(xv), Y, L._hex(k), L._hex(w))
assert key == L.spake_finish_a({"w": w, "x": xa}, X, Y, "aaaa1111", "bbbb2222")
ct, tag = L.seal(key, "a-link-secret-of-43-characters-xxxxxxxxxxxx")
sec = L.secret_from(key)
dhB = L._hex(pow(L.G, xb, L.P))
out = {"M": L._hex(L.M), "N": L._hex(L.N), "w": L._hex(w), "xa": L._hex(xa), "yb": L._hex(yb), "X": X, "Y": Y,
       "key": key.hex(), "mac": L.mac(key, "server", "digest"), "ct": ct, "tag": tag, "secret": sec, "sas": L.sas(sec),
       "dhB": dhB, "dhkey": L.dh_key(xa, dhB, "nimbus-link-dh", "aaaa1111", "bbbb2222", "pa", "pb").hex()}
(HERE / "linkpake_vectors.json").write_text(json.dumps(out, indent=1) + "\n")
print("ok")
