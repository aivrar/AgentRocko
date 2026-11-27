//! A start is stopped when it stops moving, not when a clock runs out.
//!
//! The quiet window is about three times the longest silent stage measured,
//! an integrity check of about 123 s on a cold, busy disk. A wrong stop counts
//! toward safe mode and can undo an install, so a real hang is allowed to cost
//! a little more. The ceiling still bounds a start that keeps writing and never
//! finishes.
use super::{helper::Samples, runtime_job::RuntimeJob, Path, Result};
#[cfg(test)]
use super::{PathBuf, read_bounded};
use std::collections::BTreeMap;
#[cfg(test)]
use std::fs::{self, File};
use std::os::windows::process::CommandExt;
use std::process::{Child, Command, ExitStatus, Stdio};
use std::thread;
use std::time::{Duration, Instant};

const NO_WINDOW: u32 = 0x0800_0000;
const MAX_SAMPLE_BYTES: u16 = 4096;
const QUIET: &str = "no-progress";
const CEILING: &str = "ceiling";

/// Bound for guardian helpers, which have no saved limit of their own.
pub const HELPER_CEILING: Duration = Duration::from_mins(15);

#[derive(Clone, Copy, Debug)]
pub struct Limits {
    pub quiet: Duration,
    pub ceiling: Duration,
    pub sample_every: Duration,
    pub sample_limit: Duration,
}

impl Limits {
    pub const fn standard(ceiling: Duration) -> Self {
        Self {
            quiet: Duration::from_mins(7),
            ceiling,
            sample_every: Duration::from_secs(15),
            sample_limit: Duration::from_secs(10),
        }
    }
}

/// What last changed and when. Holds no process, so every rule is testable.
#[derive(Debug)]
pub struct Progress {
    started: Instant,
    moved: Instant,
    seen: BTreeMap<&'static str, String>,
    limits: Limits,
}

impl Progress {
    pub const fn new(now: Instant, limits: Limits) -> Self {
        Self { started: now, moved: now, seen: BTreeMap::new(), limits }
    }

    pub fn observe(&mut self, slot: &'static str, value: String, now: Instant) {
        if self.seen.get(slot) != Some(&value) {
            self.seen.insert(slot, value);
            self.moved = now;
        }
    }

    pub fn quiet_for(&self, now: Instant) -> Duration { now.saturating_duration_since(self.moved) }

    pub const fn renew_quiet(&mut self, now: Instant) { self.moved = now; }

    pub fn expired(&self, now: Instant) -> Option<&'static str> {
        if now.saturating_duration_since(self.started) >= self.limits.ceiling {
            return Some(CEILING);
        }
        (now.saturating_duration_since(self.moved) >= self.limits.quiet).then_some(QUIET)
    }

    pub fn details(&self, now: Instant) -> Vec<(&'static str, String)> {
        let last = self.seen.iter()
            .map(|(slot, value)| format!("{slot}={value}"))
            .collect::<Vec<_>>().join(" ");
        vec![
            ("waited_ms", now.saturating_duration_since(self.started).as_millis().to_string()),
            ("quiet_ms", now.saturating_duration_since(self.moved).as_millis().to_string()),
            ("last_sample", last),
        ]
    }
}

fn log_sampler(path: &Path) -> Samples {
    let path = path.to_owned();
    Samples::from_reader(move || match super::startup_status::open_progress_file(&path).and_then(|f| f.metadata()) {
        Ok(meta) => Some(meta.len().to_string()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Some("missing".to_owned()),
        Err(_) => None,
    })
}

pub enum Finished {
    Exited(ExitStatus),
    Stalled(&'static str),
}

/// Wait for a helper whose stdout and stderr go to `log`.
pub fn wait_for_log(child: &mut Child, log: &Path, limits: Limits) -> Result<Finished> {
    let mut progress = Progress::new(Instant::now(), limits);
    let samples = log_sampler(log);
    loop {
        if let Some(status) = child.try_wait()? {
            return Ok(Finished::Exited(status));
        }
        let now = Instant::now();
        samples.observe_slot("log", &mut progress, now);
        if let Some(reason) = progress.expired(now) {
            return Ok(child.try_wait()?.map_or(Finished::Stalled(reason), Finished::Exited));
        }
        thread::sleep(Duration::from_millis(100));
    }
}

struct Running {
    child: Child,
    _job: RuntimeJob,
    started: Instant,
}

type Probe = Box<dyn Fn() -> Command>;

#[cfg(test)]
fn stop_sample(child: &mut Child) {
    let _ = child.kill();
    let _ = child.wait();
}

fn guest_logs(distro: &str) -> Command {
    let mut command = Command::new("wsl.exe");
    command.args(["-d", distro, "-u", "root", "--exec", "/usr/bin/stat", "-c", "%s:%Y",
        "/tmp/linux_template/svc_app.log", "/var/log/agent-rocko/operations.jsonl"]);
    command
}

/// Only `stat`'s own digits count: a `wsl.exe` error text is not progress.
#[cfg(test)]
fn read_sample(path: &Path) -> Option<String> {
    parse_sample(read_bounded(path, u64::from(MAX_SAMPLE_BYTES)).ok()?)
}

fn parse_sample(raw: Vec<u8>) -> Option<String> {
    if raw.len() > usize::from(MAX_SAMPLE_BYTES) { return None; }
    let text = String::from_utf8(raw).ok()?;
    let lines = text.split_whitespace().collect::<Vec<_>>();
    let digits = lines.iter().all(|line| line.bytes().all(|byte| byte.is_ascii_digit() || byte == b':'));
    (digits && !lines.is_empty()).then(|| lines.join(" "))
}

/// Samples a running start. The caller polls this only after seeing the child
/// alive, so no `wsl.exe` is started for a start that has already ended.
pub struct Watch {
    progress: Progress,
    limits: Limits,
    launch_log: Samples,
    probe: Option<Probe>,
    running: Option<Running>,
    next_log: Instant,
    next_sample: Instant,
}

impl Watch {
    pub fn launch(state: &Path, distro: Option<&str>, limits: Limits) -> Self {
        let probe = distro.map(str::to_owned)
            .map(|distro| Box::new(move || guest_logs(&distro)) as Probe);
        Self::with_probe(state, probe, limits)
    }

    pub fn with_probe(state: &Path, probe: Option<Probe>, limits: Limits) -> Self {
        let now = Instant::now();
        Self {
            progress: Progress::new(now, limits),
            limits,
            launch_log: log_sampler(&state.join("runtime-launch.log")),
            probe,
            running: None,
            next_log: now,
            next_sample: now,
        }
    }

    pub fn renew(&mut self) { self.progress.renew_quiet(Instant::now()); }

    pub fn poll(&mut self, now: Instant) {
        if now >= self.next_log {
            self.next_log = now + self.limits.sample_every;
            self.launch_log.request();
        }
        self.launch_log.collect("launch_log", &mut self.progress, now);
        self.finish_sample(now);
        if self.running.is_none() && now >= self.next_sample {
            self.next_sample = now + self.limits.sample_every;
            self.running = self.start_sample(now);
        }
    }

    fn finish_sample(&mut self, now: Instant) {
        let Some(mut running) = self.running.take() else { return; };
        match running.child.try_wait() {
            Ok(Some(_)) => {
                let mut bytes = Vec::new();
                let mut clipped = false;
                if super::helper::drain(running.child.stdout.as_mut(), &mut bytes, &mut clipped).is_ok()
                    && let Some(value) = parse_sample(bytes) {
                    self.progress.observe("guest_logs", value, now);
                }
            }
            Ok(None) if now.saturating_duration_since(running.started) < self.limits.sample_limit => {
                self.running = Some(running);
            }
            // A hung or unreadable sample is no change, never progress.
            _ => {} // Dropping the job retires the sample tree.
        }
    }

    fn start_sample(&self, now: Instant) -> Option<Running> {
        let probe = self.probe.as_ref()?;
        let mut command = probe();
        command.creation_flags(NO_WINDOW).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null());
        RuntimeJob::spawn(&mut command).ok().map(|(child, job)| Running { child, _job: job, started: now })
    }

    pub fn expired(&self, now: Instant) -> Option<&'static str> {
        self.progress.expired(now)
    }

    pub fn details(&self, now: Instant) -> Vec<(&'static str, String)> {
        self.progress.details(now)
    }

    /// How long nothing has moved: the backend check runs only on a quiet start.
    pub fn quiet_for(&self, now: Instant) -> Duration {
        now.saturating_duration_since(self.progress.moved)
    }

    pub const fn limits(&self) -> Limits {
        self.limits
    }

    #[cfg(test)]
    pub const fn sampling(&self) -> bool {
        self.running.is_some()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs::OpenOptions;
    use std::io::Write;
    use std::sync::atomic::{AtomicU64, Ordering};

    static NEXT: AtomicU64 = AtomicU64::new(0);

    fn scratch() -> Result<PathBuf> {
        let path = std::env::temp_dir().join(format!("ar-startup-progress-{}-{}",
            std::process::id(), NEXT.fetch_add(1, Ordering::Relaxed)));
        fs::create_dir_all(&path)?;
        Ok(path)
    }

    const fn limits(quiet_ms: u64, ceiling_ms: u64) -> Limits {
        Limits {
            quiet: Duration::from_millis(quiet_ms),
            ceiling: Duration::from_millis(ceiling_ms),
            sample_every: Duration::from_millis(20),
            sample_limit: Duration::from_millis(150),
        }
    }

    fn sleeper(seconds: u32) -> Command {
        let mut command = Command::new("ping.exe");
        command.args(["-n", &seconds.to_string(), "127.0.0.1"]).stdout(Stdio::null());
        command
    }

    #[test]
    fn a_change_resets_the_quiet_clock_and_a_repeat_does_not() {
        let start = Instant::now();
        let mut progress = Progress::new(start, limits(100, 1000));
        progress.observe("log", "1".into(), start);
        assert_eq!(progress.expired(start + Duration::from_millis(99)), None);
        progress.observe("log", "1".into(), start + Duration::from_millis(99));
        assert_eq!(progress.expired(start + Duration::from_millis(100)), Some(QUIET));
        progress.observe("log", "2".into(), start + Duration::from_millis(100));
        assert_eq!(progress.expired(start + Duration::from_millis(199)), None);
    }

    #[test]
    fn the_ceiling_stops_a_start_that_never_goes_quiet() {
        let start = Instant::now();
        let mut progress = Progress::new(start, limits(100, 300));
        for step in 0..30_u32 {
            let now = start + Duration::from_millis(u64::from(step) * 10);
            progress.observe("log", step.to_string(), now);
            assert_eq!(progress.expired(now), None);
        }
        let end = start + Duration::from_millis(300);
        progress.observe("log", "last".into(), end);
        assert_eq!(progress.expired(end), Some(CEILING));
    }

    #[test]
    fn the_details_name_the_last_sample_and_how_long_it_was_quiet() {
        let start = Instant::now();
        let mut progress = Progress::new(start, limits(100, 1000));
        progress.observe("launch_log", "767".into(), start);
        let details = progress.details(start + Duration::from_millis(250));
        assert_eq!(details[0], ("waited_ms", "250".to_owned()));
        assert_eq!(details[1], ("quiet_ms", "250".to_owned()));
        assert_eq!(details[2], ("last_sample", "launch_log=767".to_owned()));
    }

    #[test]
    fn a_silent_helper_stops_at_the_window_and_a_writing_one_outlives_it() -> Result<()> {
        let root = scratch()?;
        let log = root.join("helper.log");
        fs::write(&log, b"")?;
        let mut silent = sleeper(30).spawn()?;
        let started = Instant::now();
        let outcome = wait_for_log(&mut silent, &log, limits(300, 20_000))?;
        stop_sample(&mut silent);
        assert!(matches!(outcome, Finished::Stalled(QUIET)));
        assert!(started.elapsed() < Duration::from_secs(5));

        let mut moving = sleeper(3).spawn()?;
        let writer = {
            let log = log.clone();
            std::thread::spawn(move || -> std::io::Result<()> {
                for _ in 0..25 {
                    let mut stream = OpenOptions::new().append(true).open(&log)?;
                    stream.write_all(b"x")?;
                    std::thread::sleep(Duration::from_millis(100));
                }
                Ok(())
            })
        };
        let outcome = wait_for_log(&mut moving, &log, limits(500, 20_000))?;
        stop_sample(&mut moving);
        writer.join().map_err(|_| super::super::fail("writer thread"))??;
        assert!(matches!(outcome, Finished::Exited(_)));
        Ok(())
    }

    #[test]
    fn a_helper_writing_through_an_inherited_handle_counts_as_moving() -> Result<()> {
        let root = scratch()?;
        let log = root.join("inherited.log");
        let output = File::create(&log)?;
        // Same shape as the real helper: its stdout is the open log file.
        let mut child = Command::new("ping.exe").args(["-n", "4", "127.0.0.1"])
            .stdout(output).spawn()?;
        let outcome = wait_for_log(&mut child, &log, limits(1800, 20_000))?;
        stop_sample(&mut child);
        assert!(matches!(outcome, Finished::Exited(_)));
        Ok(())
    }

    #[test]
    fn the_quiet_clock_starts_with_the_wait_not_with_the_log() -> Result<()> {
        let root = scratch()?;
        fs::write(root.join("runtime-launch.log"), b"written long ago")?;
        std::thread::sleep(Duration::from_millis(60));
        // Time spent before this wait, however long, is not silence.
        let mut watch = Watch::with_probe(&root, None, limits(5000, 20_000));
        let now = Instant::now();
        watch.poll(now);
        assert_eq!(watch.expired(now), None);
        assert_eq!(watch.expired(now + Duration::from_millis(4900)), None);
        assert_eq!(watch.expired(now + Duration::from_millis(5100)), Some(QUIET));
        Ok(())
    }

    #[test]
    fn the_standard_window_is_seven_minutes() {
        let standard = Limits::standard(HELPER_CEILING);
        assert_eq!(standard.quiet.as_secs(), 420);
        assert_eq!(standard.ceiling.as_secs(), 900);
    }

    #[test]
    fn a_failed_sample_is_no_change() -> Result<()> {
        let root = scratch()?;
        let path = root.join("sample");
        for bad in [&b""[..], b"wsl: The distribution is not running\r\n", b"\xff\xfe1\x002\x00"] {
            fs::write(&path, bad)?;
            assert_eq!(read_sample(&path), None);
        }
        fs::write(&path, b"2586:1793000000\n13113136:1793000001\n")?;
        assert_eq!(read_sample(&path).as_deref(), Some("2586:1793000000 13113136:1793000001"));
        fs::write(&path, b"13113136:1793000001\n")?;
        assert_eq!(read_sample(&path).as_deref(), Some("13113136:1793000001"));
        fs::remove_file(&path)?;
        assert_eq!(read_sample(&path), None);
        Ok(())
    }

    #[test]
    fn a_hung_sample_never_slows_the_poll_and_is_reaped_at_its_limit() -> Result<()> {
        let root = scratch()?;
        let count = root.join("count.txt");
        let target = count.clone();
        let probe: Probe = Box::new(move || {
            let _ = OpenOptions::new().create(true).append(true).open(&target)
                .and_then(|mut stream| stream.write_all(b"x"));
            sleeper(60)
        });
        let mut watch = Watch::with_probe(&root, Some(probe), limits(10_000, 20_000));
        let started = Instant::now();
        let mut slowest = Duration::ZERO;
        // A second sample can only start once the first was killed at its limit.
        while fs::read(&count).map_or(0, |bytes| bytes.len()) < 2 && started.elapsed() < Duration::from_secs(10) {
            let before = Instant::now();
            watch.poll(before);
            slowest = slowest.max(before.elapsed());
            std::thread::sleep(Duration::from_millis(10));
        }
        assert!(fs::read(&count)?.len() >= 2);
        // The child sleeps for 60 s. A poll that waited on it would show here;
        // this margin only allows for a slow process start under test load.
        assert!(slowest < Duration::from_secs(2), "{slowest:?}");
        assert!(!watch.progress.seen.contains_key("guest_logs"));
        Ok(())
    }

    #[test]
    fn a_hung_sample_is_killed_when_the_watch_is_dropped() -> Result<()> {
        let root = scratch()?;
        let probe: Probe = Box::new(|| sleeper(60));
        let mut watch = Watch::with_probe(&root, Some(probe), limits(10_000, 20_000));
        watch.poll(Instant::now());
        assert!(watch.sampling());
        let started = Instant::now();
        drop(watch);
        assert!(started.elapsed() < Duration::from_secs(2));
        Ok(())
    }

    #[test]
    fn samples_stop_when_polling_stops() -> Result<()> {
        let root = scratch()?;
        let count = root.join("count.txt");
        let target = count.clone();
        let probe: Probe = Box::new(move || {
            let _ = OpenOptions::new().create(true).append(true).open(&target)
                .and_then(|mut stream| stream.write_all(b"x"));
            sleeper(1)
        });
        let mut watch = Watch::with_probe(&root, Some(probe), limits(10_000, 20_000));
        watch.poll(Instant::now());
        // The readiness loop stops polling the moment `try_wait` reports the
        // exit, so the one running sample is the last one ever started.
        assert_eq!(fs::read(&count)?.len(), 1);
        drop(watch);
        std::thread::sleep(Duration::from_millis(100));
        assert_eq!(fs::read(&count)?.len(), 1);
        Ok(())
    }

    #[test]
    fn a_moving_launch_log_keeps_a_start_alive_with_no_distro() -> Result<()> {
        let root = scratch()?;
        let log = root.join("runtime-launch.log");
        let mut watch = Watch::with_probe(&root, None, limits(150, 20_000));
        let started = Instant::now();
        let mut step = 0_u8;
        while started.elapsed() < Duration::from_millis(600) {
            step = step.wrapping_add(1);
            fs::write(&log, vec![b'x'; usize::from(step)])?;
            let now = Instant::now();
            watch.poll(now);
            assert_eq!(watch.expired(now), None);
            std::thread::sleep(Duration::from_millis(30));
        }
        let quiet_from = Instant::now();
        let mut reason = None;
        while reason.is_none() && quiet_from.elapsed() < Duration::from_secs(2) {
            let now = Instant::now();
            watch.poll(now);
            reason = watch.expired(now);
            std::thread::sleep(Duration::from_millis(30));
        }
        assert_eq!(reason, Some(QUIET));
        Ok(())
    }
}
