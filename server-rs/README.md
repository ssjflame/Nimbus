# server-rs: the Nimbus server (Rust)

This is the server every Nimbus app starts by default. The older Python server in `../server` stays as a fallback (and as
the oracle the compat suites check against). Both read and write the **same data folder** (accounts.json, profiles.json,
state/…), so either can run on the same data. See [`../ARCHITECTURE.md`](../ARCHITECTURE.md) for the big picture.

    cd server-rs
    cargo build --release
    NIMBUS_STATIC=../server/static NIMBUS_LIBRARY=/path/to/library ./target/release/nimbus-server

Settings (same names as the Python server): `PORT`, `NIMBUS_DATA_DIR`, `NIMBUS_CONFIG`, `NIMBUS_LIBRARY` /
`--library`, plus `NIMBUS_STATIC` (the web UI folder) and `--lan` (listen on every address, not just this computer).

`COMPAT.md` lists exactly what is ported. Something only counts as ported when the Python server's own HTTP tests
pass against the Rust binary in CI (`compat/`).

## Zero-setup remote access

Once an owner account exists the server also listens on [iroh](https://iroh.computer): other devices reach it by
its id from anywhere, with no port forwarding. `P2P.md` explains how it works, how to switch it off or use your own
relay servers, and how apps embed the client (`p2p-client/`). `cargo build` builds both the server and the client
proxy (`nimbus-p2p-proxy`).
