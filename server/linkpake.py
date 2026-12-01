"""Key agreement for linking two Nimbus devices, standard library only.

Two exchanges, both over the 2048-bit MODP group of RFC 3526 (group 14, a safe prime; arithmetic is Python ints):

* spake_*  - SPAKE2. Both sides know the 6-digit link code; the exchange gives them a strong shared key and gives
  an eavesdropper NOTHING to test code guesses against. Someone actively pretending to be the other device gets
  exactly one guess per attempt (the server allows a handful per code), so a 6-digit code is enough.
* dh_*     - plain Diffie-Hellman for "Link" clicked on a device found on the home network (no code to lean on).
  It hides the key from anyone merely listening. It does NOT stop someone on the network who intercepts and
  alters traffic, which is why both screens show a 4-digit check number (sas) derived from the key: if they
  match, nobody is in the middle.

Nothing here is a general-purpose crypto library; it does only what linked.py needs.
"""
import hashlib
import hmac
import secrets

P = int(
    "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B139B22514A08798E3404DD"
    "EF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED"
    "EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3DC2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F"
    "83655D23DCA3AD961C62F356208552BB9ED529077096966D670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B"
    "E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9DE2BCBF6955817183995497CEA956AE515D2261898FA0510"
    "15728E5A8AACAA68FFFFFFFFFFFFFFFF", 16)
Q = (P - 1) // 2
G = 2
_NBYTES = 256


def _h(*parts):
    d = hashlib.sha256()
    for p in parts:
        b = p if isinstance(p, bytes) else str(p).encode("utf-8")
        d.update(len(b).to_bytes(4, "big"))
        d.update(b)
    return d.digest()


def _element(label):
    """A group element nobody knows the discrete log of: hash to a number, square it (lands in the order-Q subgroup)."""
    raw = b"".join(hashlib.sha256(b"nimbus-link-point|%s|%d" % (label, i)).digest() for i in range(_NBYTES // 32 + 1))
    return pow(int.from_bytes(raw, "big") % P, 2, P)


M = _element(b"M")
N = _element(b"N")


def _hex(n):
    return "%x" % n


def _num(text):
    """A peer's public value, checked: 1 < v < P-1 and in the order-Q subgroup."""
    try:
        v = int(str(text), 16)
    except (TypeError, ValueError):
        raise ValueError("bad value")
    if not (1 < v < P - 1) or len(str(text)) > 520 or pow(v, Q, P) != 1:
        raise ValueError("bad value")
    return v


def _scalar():
    return secrets.randbelow(Q - 2) + 1


def code_scalar(code):
    """The link code as a number in the group (slow hash, so even a leaked transcript of a *broken* run costs work)."""
    raw = hashlib.pbkdf2_hmac("sha256", str(code).encode("utf-8"), b"nimbus-link-v2", 20000, dklen=40)
    return int.from_bytes(raw, "big") % Q


# ---- SPAKE2: a = the side that typed the code, b = the side showing it
def spake_start_a(code):
    w = code_scalar(code)
    x = _scalar()
    return {"w": w, "x": x}, _hex(pow(G, x, P) * pow(M, w, P) % P)


def spake_b(code, big_x, id_a, id_b):
    """-> (session key, Y hex). Raises ValueError on a malformed X."""
    xv = _num(big_x)
    w = code_scalar(code)
    y = _scalar()
    big_y = pow(G, y, P) * pow(N, w, P) % P
    k = pow(xv * pow(pow(M, w, P), P - 2, P) % P, y, P)
    return _h("nimbus-link-v2", id_a, id_b, _hex(xv), _hex(big_y), _hex(k), _hex(w)), _hex(big_y)


def spake_finish_a(state, big_x, big_y, id_a, id_b):
    yv = _num(big_y)
    w = state["w"]
    k = pow(yv * pow(pow(N, w, P), P - 2, P) % P, state["x"], P)
    return _h("nimbus-link-v2", id_a, id_b, big_x, _hex(yv), _hex(k), _hex(w))


# ---- plain Diffie-Hellman (home-network "Link" click, and re-keying an existing link)
def dh_start():
    x = _scalar()
    return x, _hex(pow(G, x, P))


def dh_key(x, other, label, id_a, id_b, pub_a, pub_b):
    k = pow(_num(other), x, P)
    return _h(label, id_a, id_b, pub_a, pub_b, _hex(k))


# ---- helpers on a session key
def mac(key, *parts):
    return hmac.new(key, _h(*parts), hashlib.sha256).hexdigest()


def seal(key, text):
    """Hide a short secret under the session key (XOR with an HMAC keystream) + a tag. Hex strings."""
    data = text.encode("utf-8")
    stream = b"".join(hmac.new(key, b"enc|%d" % i, hashlib.sha256).digest() for i in range(len(data) // 32 + 1))
    ct = bytes(a ^ b for a, b in zip(data, stream))
    return ct.hex(), hmac.new(key, b"tag|" + ct, hashlib.sha256).hexdigest()


def unseal(key, ct_hex, tag):
    ct = bytes.fromhex(str(ct_hex))
    if len(ct) > 200 or not hmac.compare_digest(hmac.new(key, b"tag|" + ct, hashlib.sha256).hexdigest(), str(tag)):
        raise ValueError("bad seal")
    stream = b"".join(hmac.new(key, b"enc|%d" % i, hashlib.sha256).digest() for i in range(len(ct) // 32 + 1))
    return bytes(a ^ b for a, b in zip(ct, stream)).decode("utf-8")


def secret_from(key):
    """A link secret (what requests are signed with from then on) out of a session key."""
    import base64
    return base64.urlsafe_b64encode(_h("nimbus-link-secret", key)).decode("ascii").rstrip("=")


def sas(key_or_secret):
    """4-digit check number both devices show when a link was made without a code."""
    b = key_or_secret if isinstance(key_or_secret, bytes) else str(key_or_secret).encode("utf-8")
    return "%04d" % (int.from_bytes(_h("nimbus-link-sas", b)[:4], "big") % 10000)
