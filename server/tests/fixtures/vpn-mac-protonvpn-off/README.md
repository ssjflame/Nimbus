Captured on a real Mac (macOS 26.5, ProtonVPN 6.5 app running minimised but not connected, Tailscale on) by
`vpn_diag` in `tools/mac-buildloop.sh`. Identifiers are replaced; nothing else is changed.

- `nc_list.txt`  - `scutil --nc list`
- `route.txt`    - `route -n get 1.1.1.1`
- `nwi.txt`      - `scutil --nwi` (interfaces line)
- `facts.txt`    - the other read-only facts (apps, processes, system extensions, ProtonVPN preference keys)

What it shows: the VPN really was off (traffic over en0), Tailscale must not count, and "ProtonVPN" is a system VPN
entry that belongs to the ProtonVPN app (`[VPN:ch.protonvpn.mac]`), so the app decides whether a start request connects.
