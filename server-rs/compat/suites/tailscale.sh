# Tailscale is only ever looked at: never run unless remote access is set to it, then only `status --json` once a minute, never an app or a browser (both servers)
NIMBUS_SERVER_BIN= python3 ts_guard_test.py
python3 ts_guard_test.py
