# QA only: lets the role-matrix test pretend a request comes from the internet / over TLS (never shipped).
import os, sys
if os.environ.get("QA_FAKE_PEER") == "1":
    sys.path.insert(0, os.getcwd())
    try:
        import remote
        _peer, _tls = remote.peer_ip, remote.is_tls
        def _hdr(h, name):
            try:
                return h.headers.get(name)
            except Exception:
                return None
        remote.peer_ip = lambda h: _hdr(h, "X-QA-Peer") or _peer(h)
        remote.is_tls = lambda h: bool(_hdr(h, "X-QA-TLS")) or _tls(h)
    except Exception as e:
        print("sitecustomize: " + str(e))
