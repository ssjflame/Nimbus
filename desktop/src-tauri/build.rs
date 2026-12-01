fn main() {
    // `bridge` is an app command. Listing it here gives it a permission ("allow-bridge") that the capabilities
    // grant to Nimbus pages: without that, pages served over http (the local server, or the server this app is
    // connected to) are refused with "Command bridge not allowed by ACL".
    tauri_build::try_build(
        tauri_build::Attributes::new().app_manifest(tauri_build::AppManifest::new().commands(&["bridge"])),
    )
    .expect("failed to run tauri-build");
}
