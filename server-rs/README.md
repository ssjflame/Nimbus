# server-rs — experimental Rust port of the Nimbus server

The real server is still the Python one in `../server`. This folder is a port in progress, aimed at a single small
binary for a NAS. It reads and writes the **same data folder** (accounts.json, profiles.json, state/…), so either
server can run on the same data.

    cd server-rs
    cargo build --release
    NIMBUS_STATIC=../server/static NIMBUS_LIBRARY=/path/to/library ./target/release/nimbus-server

Settings (same names as the Python server): `PORT`, `NIMBUS_DATA_DIR`, `NIMBUS_CONFIG`, `NIMBUS_LIBRARY` /
`--library`, plus `NIMBUS_STATIC` (the web UI folder) and `--lan` (listen on every address, not just this computer).

`COMPAT.md` lists exactly what is ported. Something only counts as ported when the Python server's own HTTP tests
pass against the Rust binary in CI (`compat/`).
