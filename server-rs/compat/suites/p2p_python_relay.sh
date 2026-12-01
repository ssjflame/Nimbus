# Python server + helper, through a relay only: the client proxy runs as a user whose UDP is blocked
# retry: 1     (uses public relay servers)
# Needs root (sudo) for the firewall rule: fine on CI runners; locally it changes iptables until the next reboot.
sudo useradd -m nimbusrelay 2>/dev/null || true
sudo install -m 755 "$NIMBUS_P2P_PROXY" /usr/local/bin/nimbus-p2p-proxy
sudo iptables -C OUTPUT -p udp -m owner --uid-owner nimbusrelay ! --dport 53 -j DROP 2>/dev/null || sudo iptables -I OUTPUT -p udp -m owner --uid-owner nimbusrelay ! --dport 53 -j DROP
sudo ip6tables -C OUTPUT -p udp -m owner --uid-owner nimbusrelay ! --dport 53 -j DROP 2>/dev/null || sudo ip6tables -I OUTPUT -p udp -m owner --uid-owner nimbusrelay ! --dport 53 -j DROP || true
printf '#!/bin/sh\nexec sudo -n -u nimbusrelay /usr/local/bin/nimbus-p2p-proxy "$@"\n' > /tmp/relay-proxy
chmod +x /tmp/relay-proxy
env -u NIMBUS_SERVER_BIN NIMBUS_P2P_GATEWAY="$(dirname "$NIMBUS_SERVER_BIN")/nimbus-p2p-gateway" \
  NIMBUS_P2P_PROXY=/tmp/relay-proxy NIMBUS_P2P_EXPECT=relay python3 p2p_test.py
