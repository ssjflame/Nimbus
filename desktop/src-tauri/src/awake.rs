//! "Keep this device awake": the Windows / Linux half of the rule every Nimbus server shares.
//! The server decides (GET /api/awake on this computer: {"hold": bool, "line": "..."}) from the person's setting
//! (never / only big transfers / while someone is watching or downloading / always). This module only asks every
//! 20 seconds and holds or drops a *system* sleep lock; the display may still turn off.
//!   Windows: SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) on this module's own thread.
//!   Linux:   a `systemd-inhibit --what=sleep` child process, killed to let the device sleep again
//!            (no systemd-inhibit on the PATH = Nimbus leaves sleep alone).
//! Self-contained: no state shared with the rest of the app beyond the closure that returns the local server origin.
use std::time::Duration;

/// Pure: does this /api/awake answer ask for the lock?
pub fn wants_hold(body: &str) -> bool {
    serde_json::from_str::<serde_json::Value>(body).ok().and_then(|v| v.get("hold").and_then(|h| h.as_bool())).unwrap_or(false)
}

/// Starts the polling thread. `origin` returns e.g. "http://127.0.0.1:8080" while this computer runs a server.
pub fn start<F>(origin: F)
where
    F: Fn() -> Option<String> + Send + 'static,
{
    let _ = std::thread::Builder::new().name("nimbus-awake".into()).spawn(move || {
        let agent = ureq::AgentBuilder::new().timeout(Duration::from_secs(4)).build();
        let mut lock = Lock::new();
        loop {
            let hold = match origin() {
                Some(o) => agent.get(&format!("{}/api/awake", o)).call().ok().and_then(|r| r.into_string().ok()).map(|b| wants_hold(&b)).unwrap_or(false),
                None => false,
            };
            lock.set(hold);
            std::thread::sleep(Duration::from_secs(20));
        }
    });
}

#[cfg(windows)]
struct Lock {
    held: bool,
}

#[cfg(windows)]
#[link(name = "kernel32")]
extern "system" {
    fn SetThreadExecutionState(flags: u32) -> u32;
}

#[cfg(windows)]
impl Lock {
    const ES_CONTINUOUS: u32 = 0x8000_0000;
    const ES_SYSTEM_REQUIRED: u32 = 0x0000_0001;
    fn new() -> Self {
        Lock { held: false }
    }
    fn set(&mut self, hold: bool) {
        if hold == self.held {
            return;
        }
        // The state belongs to the calling thread, which is why every call comes from the polling thread.
        unsafe {
            SetThreadExecutionState(if hold { Self::ES_CONTINUOUS | Self::ES_SYSTEM_REQUIRED } else { Self::ES_CONTINUOUS });
        }
        self.held = hold;
    }
}

#[cfg(not(windows))]
struct Lock {
    child: Option<std::process::Child>,
}

#[cfg(not(windows))]
impl Lock {
    fn new() -> Self {
        Lock { child: None }
    }
    fn set(&mut self, hold: bool) {
        // an inhibitor that died on its own (logind restart) is noticed and replaced on the next poll
        if let Some(c) = self.child.as_mut() {
            if matches!(c.try_wait(), Ok(Some(_))) {
                self.child = None;
            }
        }
        if hold && self.child.is_none() {
            self.child = std::process::Command::new("systemd-inhibit")
                .args(["--what=sleep", "--who=Nimbus", "--why=Sending video to another device", "--mode=block", "sleep", "infinity"])
                .stdin(std::process::Stdio::null())
                .stdout(std::process::Stdio::null())
                .stderr(std::process::Stdio::null())
                .spawn()
                .ok();
        } else if !hold {
            if let Some(mut c) = self.child.take() {
                let _ = c.kill();
                let _ = c.wait();
            }
        }
    }
}

#[cfg(not(windows))]
impl Drop for Lock {
    fn drop(&mut self) {
        self.set(false);
    }
}

#[cfg(test)]
mod tests {
    use super::wants_hold;

    #[test]
    fn reads_the_server_answer() {
        assert!(wants_hold(r#"{"hold":true,"line":"Staying awake: sending 42 GB to Pixel Fold"}"#));
        assert!(!wants_hold(r#"{"hold":false}"#));
        assert!(!wants_hold(r#"{"hold":"yes"}"#));
        assert!(!wants_hold(r#"{"error":"Sleep is decided on the device running Nimbus."}"#));
        assert!(!wants_hold("not json"));
        assert!(!wants_hold(""));
    }
}
