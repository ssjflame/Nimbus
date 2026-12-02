//! Output that can't stop the server.
//!
//! `println!` / `eprintln!` panic when the write fails. When the server's output goes to a log FILE (the Windows /
//! Linux app, `nimbus-server > log.txt`) and that disk fills up, the first line printed would take the server down
//! (found by server/tests/test_robustness.py, scenario "diskfull"; the Python server had the same hole).
//!
//! So, on Unix, when stdout or stderr is a regular file, it is swapped for a pipe: prints go into the pipe (always
//! succeed) and one thread copies them to the real file, dropping what can't be written. Pipes and terminals (the
//! Mac app, a shell) are left exactly as they are, so nothing is lost there if the process dies.
//! `NIMBUS_QUIET_IO=0` turns it off. Windows: no-op.

#[cfg(unix)]
mod sys {
    extern "C" {
        fn pipe(fds: *mut i32) -> i32;
        fn dup(fd: i32) -> i32;
        fn dup2(from: i32, to: i32) -> i32;
        fn read(fd: i32, buf: *mut u8, n: usize) -> isize;
        fn write(fd: i32, buf: *const u8, n: usize) -> isize;
        fn lseek(fd: i32, off: i64, whence: i32) -> i64;
    }
    const SEEK_CUR: i32 = 1;

    /// Regular files can seek; pipes, sockets and (on the systems we run on) terminals can't.
    fn is_file(fd: i32) -> bool {
        unsafe { lseek(fd, 0, SEEK_CUR) >= 0 }
    }

    fn guard(fd: i32) {
        if !is_file(fd) {
            return;
        }
        unsafe {
            let real = dup(fd);
            let mut p = [0i32; 2];
            if real < 0 || pipe(p.as_mut_ptr()) != 0 {
                return;
            }
            if dup2(p[1], fd) < 0 {
                return;
            }
            let rd = p[0];
            let _ = std::thread::Builder::new().name("quiet-io".into()).spawn(move || {
                let mut buf = [0u8; 8192];
                loop {
                    let n = read(rd, buf.as_mut_ptr(), buf.len());
                    if n <= 0 {
                        if n < 0 && std::io::Error::last_os_error().kind() == std::io::ErrorKind::Interrupted {
                            continue;
                        }
                        break;
                    }
                    let mut off = 0usize;
                    while off < n as usize {
                        let w = write(real, buf.as_ptr().add(off), n as usize - off);
                        if w <= 0 {
                            break; // full disk, closed file: drop this piece and keep going
                        }
                        off += w as usize;
                    }
                }
            });
        }
    }

    pub fn init() {
        guard(1);
        guard(2);
    }
}

pub fn init() {
    if std::env::var("NIMBUS_QUIET_IO").map(|v| v == "0").unwrap_or(false) {
        return;
    }
    #[cfg(unix)]
    sys::init();
}
