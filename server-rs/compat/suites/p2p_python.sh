# Zero-setup remote access on the Python server: its helper (nimbus-p2p-gateway) + the client proxy, real relays
# retry: 1     (uses public relay servers)
env -u NIMBUS_SERVER_BIN NIMBUS_P2P_GATEWAY="$(dirname "$NIMBUS_SERVER_BIN")/nimbus-p2p-gateway" python3 p2p_test.py
