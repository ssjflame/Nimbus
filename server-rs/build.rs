// Build id: a hash of the server's own sources, so the Mac app can tell a running core apart from the bundled one
// even when the version number didn't change (an update installed while the old core kept running).
use std::{fs, path::Path};

fn walk(dir: &Path, out: &mut Vec<std::path::PathBuf>) {
    if let Ok(rd) = fs::read_dir(dir) {
        for e in rd.flatten() {
            let p = e.path();
            if p.is_dir() { walk(&p, out) } else if p.extension().map_or(false, |x| x == "rs") { out.push(p) }
        }
    }
}

fn main() {
    println!("cargo:rerun-if-changed=src");
    println!("cargo:rerun-if-changed=Cargo.lock");
    let mut files = Vec::new();
    walk(Path::new("src"), &mut files);
    files.push(Path::new("Cargo.lock").to_path_buf());
    files.sort();
    // FNV-1a 64, twice with different seeds: no extra build dependency needed
    let (mut a, mut b): (u64, u64) = (0xcbf29ce484222325, 0x84222325cbf29ce4);
    for f in &files {
        let mut feed = |bytes: &[u8]| for &x in bytes {
            a ^= x as u64; a = a.wrapping_mul(0x100000001b3);
            b ^= x as u64; b = b.wrapping_mul(0x100000001b3).rotate_left(5);
        };
        feed(f.to_string_lossy().replace('\\', "/").as_bytes());
        feed(&[0]);
        if let Ok(d) = fs::read(f) { feed(&d) }
        feed(&[0]);
    }
    println!("cargo:rustc-env=NIMBUS_BUILD_ID=rust-{:08x}{:08x}", a >> 32, b >> 32);
}
