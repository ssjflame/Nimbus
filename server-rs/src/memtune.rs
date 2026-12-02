//! Keeping resident memory down on Linux (glibc).
//!
//! Every request runs on one of tokio's blocking threads, and glibc gives busy threads their own malloc arena
//! (up to 8 per core). A burst of big answers (the library JSON is several MB as a `Value` tree, then again as
//! bytes) leaves each arena holding its high-water mark long after the answer has gone out, so RSS grows with the
//! number of threads that ever served something large, not with what is live. Three settings fix most of it:
//! - few arenas (M_ARENA_MAX), so freed memory is reused instead of parked per thread;
//! - a fixed mmap threshold of 1 MB, so big buffers (serialized answers, file reads) are mapped and unmapped
//!   instead of growing the heap (glibc otherwise raises the threshold after the first big free);
//! - `malloc_trim(0)` shortly after a large answer or upload, which hands free pages back to the system.
//!
//! macOS: only the trim (malloc_zone_pressure_relief); musl / Windows: nothing to do here, all calls are no-ops.
//! `NIMBUS_MALLOC_TUNE=0` turns it off.

use std::sync::atomic::{AtomicBool, Ordering};

static DIRTY: AtomicBool = AtomicBool::new(false);
static ON: AtomicBool = AtomicBool::new(false);

/// Bodies at least this big (answers or uploads) schedule a trim.
pub const LARGE: usize = 256 * 1024;

#[cfg(all(target_os = "linux", target_env = "gnu"))]
mod sys {
    extern "C" {
        fn mallopt(param: i32, value: i32) -> i32;
        fn malloc_trim(pad: usize) -> i32;
    }
    const M_TRIM_THRESHOLD: i32 = -1;
    const M_MMAP_THRESHOLD: i32 = -3;
    const M_ARENA_MAX: i32 = -8;

    pub fn init() {
        unsafe {
            mallopt(M_ARENA_MAX, 4);
            mallopt(M_MMAP_THRESHOLD, 1 << 20);
            mallopt(M_TRIM_THRESHOLD, 4 << 20);
        }
    }
    pub fn trim() {
        unsafe {
            malloc_trim(0);
        }
    }
    pub const ACTIVE: bool = true;
}

// macOS's allocator keeps freed memory in per-thread magazines and its zones' free lists after a burst of big answers
// (the bench measured 652 MB after a 2,000-title library hit by 32 clients, against Python's 293 MB). Its "pressure
// relief" call hands that back to the system, the counterpart of malloc_trim; there are no arena knobs to set.
#[cfg(target_os = "macos")]
mod sys {
    extern "C" {
        fn malloc_zone_pressure_relief(zone: *mut std::ffi::c_void, goal: usize) -> usize;
    }
    pub fn init() {}
    pub fn trim() {
        unsafe {
            malloc_zone_pressure_relief(std::ptr::null_mut(), 0); // every zone, as much as it can
        }
    }
    pub const ACTIVE: bool = true;
}

#[cfg(not(any(all(target_os = "linux", target_env = "gnu"), target_os = "macos")))]
mod sys {
    pub fn init() {}
    pub fn trim() {}
    pub const ACTIVE: bool = false;
}

/// Call first thing in `main`, before any threads exist (arena settings only apply to arenas made afterwards).
pub fn init() {
    if !sys::ACTIVE || std::env::var("NIMBUS_MALLOC_TUNE").map(|v| v == "0").unwrap_or(false) {
        return;
    }
    sys::init();
    ON.store(true, Ordering::Relaxed);
    let _ = std::thread::Builder::new().name("mem-trim".into()).spawn(|| loop {
        std::thread::sleep(std::time::Duration::from_millis(200));
        if DIRTY.swap(false, Ordering::Relaxed) {
            sys::trim();
        }
    });
}

/// A large answer or upload just went through: give the freed memory back soon (batched, off the request path).
pub fn note(bytes: usize) {
    if bytes >= LARGE && ON.load(Ordering::Relaxed) {
        DIRTY.store(true, Ordering::Relaxed);
    }
}
