"""Put this folder on PYTHONPATH to make any Python behave like macOS's system Python (3.9 on LibreSSL 2.8):
no hashlib.scrypt, and no SSLContext.minimum_version. Used by run_all.sh --shim so Linux CI catches the same class of bug."""
import hashlib, ssl
if hasattr(hashlib, "scrypt"):
    del hashlib.scrypt
def _nope(self, *a):
    raise AttributeError("minimum_version (LibreSSL shim)")
try:
    ssl.SSLContext.minimum_version = property(_nope, _nope)
    ssl.SSLContext.maximum_version = property(_nope, _nope)
except Exception:
    pass
