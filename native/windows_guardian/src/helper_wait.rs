//! Windows side of a watched helper. Its job is owned before its first instruction.
use super::super::{LAUNCH, LAUNCH_PERSON, runtime_job::RuntimeJob, startup_progress::{Limits, Progress}};
use super::{Real, Seam};
use std::ffi::c_void;
use std::io::{self, Read};
use std::os::windows::io::AsRawHandle;
use std::path::{Path, PathBuf};
use std::sync::mpsc;
use std::process::{Command, Output, Stdio};
use std::sync::atomic::Ordering;
use std::time::{Duration, Instant};

pub const WORK: Limits = Limits::standard(Duration::from_hours(24));

pub fn keep_waiting(label: &str, quiet: Duration, reason: &str, person: bool, seam: &mut dyn Seam) -> bool {
    if !person || reason == "ceiling" { return false; }
    let what = if reason == "unobservable" { format!("{label}: this step cannot show progress. Windows has been waiting for {} minutes.", quiet.as_secs().div_ceil(60)) }
        else { format!("{label} has shown no progress for {} minutes.", quiet.as_secs().div_ceil(60)) };
    seam.wait_choice(&format!("{what}\n\nKeep waiting? Choose No to stop."))
}

// The clock thread never performs a file or registry observation. One read-only worker
// per watch, at most one outstanding sample; a stuck drive cannot hold up cancellation.
pub struct Samples {
    request: mpsc::SyncSender<()>,
    result: mpsc::Receiver<String>,
}
impl Samples {
    pub fn new(paths: Vec<PathBuf>) -> Self { Self::with_distro(paths, None) }

    fn with_distro(paths: Vec<PathBuf>, distro: Option<String>) -> Self {
        Self::from_reader(move || {
            let mut values = Vec::new();
            let mut files = paths.clone();
            if let Some(name) = &distro && let Ok(registration) = super::registered_disk(name) {
                values.push(format!("{registration:?}"));
                if let Some((_, disk)) = registration { files.push(disk); }
            }
            for path in files {
                match super::super::startup_status::open_progress_file(&path).and_then(|f| f.metadata()) {
                    Ok(m) => values.push(format!("{}:{:?}", m.len(), m.modified().ok())),
                    Err(e) if e.kind() == io::ErrorKind::NotFound => values.push("missing".into()),
                    Err(_) => {}
                }
            }
            (!values.is_empty()).then(|| values.join("|"))
        })
    }

    pub fn from_reader(mut read: impl FnMut() -> Option<String> + Send + 'static) -> Self {
        let (request, rx) = mpsc::sync_channel(1);
        let (tx, result) = mpsc::channel();
        std::thread::spawn(move || while rx.recv().is_ok() {
            if let Some(value) = read() && tx.send(value).is_err() { break; }
        });
        Self { request, result }
    }

    pub fn observe(&self, progress: &mut Progress, now: Instant) -> bool {
        self.observe_slot("files", progress, now)
    }

    pub fn observe_slot(&self, slot: &'static str, progress: &mut Progress, now: Instant) -> bool {
        self.request();
        self.collect(slot, progress, now)
    }

    pub fn request(&self) { let _ = self.request.try_send(()); }

    pub fn collect(&self, slot: &'static str, progress: &mut Progress, now: Instant) -> bool {
        if let Some(value) = self.result.try_iter().last() {
            progress.observe(slot, value, now);
            return true;
        }
        false
    }
}

// For short handle acquisition or a lock probe that a stalled device may never
// return from. The worker may only observe/open, never begin the operation.
pub fn read_disk<T: Send + 'static>(label: &str, read: impl FnOnce() -> io::Result<T> + Send + 'static) -> io::Result<T> {
    let (send, recv) = mpsc::sync_channel(1);
    std::thread::Builder::new().spawn(move || { let _ = send.send(read()); })?;
    let mut progress = Progress::new(Instant::now(), Limits { quiet: Duration::from_mins(15), ..WORK });
    loop {
        match recv.recv_timeout(Duration::from_millis(250)) {
            Ok(done) => return done,
            Err(mpsc::RecvTimeoutError::Disconnected) => return Err(io::Error::other("Windows disk check ended")),
            Err(mpsc::RecvTimeoutError::Timeout) => {}
        }
        let now = Instant::now();
        if let Some(reason) = progress.expired(now) {
            let why = if reason == "ceiling" { reason } else { "unobservable" };
            let keep = keep_waiting(label, progress.quiet_for(now), why, interactive(), &mut Real);
            if let Ok(done) = recv.try_recv() { return done; }
            if !keep || progress.expired(Instant::now()) == Some("ceiling") {
                return Err(io::Error::other(Unsettled));
            }
            progress.renew_quiet(Instant::now());
        }
    }
}

#[derive(Debug)]
pub struct Unsettled;
impl std::fmt::Display for Unsettled {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Windows could not confirm the work stopped. Restart Windows, then open Agent Rocko again. Keep the portable folder and recovery files in place.")
    }
}
impl std::error::Error for Unsettled {}

impl Unsettled {
    pub fn caused(error: &io::Error) -> bool {
        error.get_ref().is_some_and(<dyn std::error::Error + Send + Sync>::is::<Self>)
    }
}

#[link(name="kernel32")]
unsafe extern "system" {
    fn PeekNamedPipe(pipe: *mut c_void, buffer: *mut c_void, size: u32, read: *mut u32,
        available: *mut u32, left: *mut u32) -> i32;
}

// Never wait for EOF: a handle passed to a broker outside the job can outlive the child.
pub fn drain(pipe: Option<&mut (impl Read + AsRawHandle)>, bytes: &mut Vec<u8>, overflow: &mut bool) -> io::Result<bool> {
    const MAX: usize = 2 * 1024 * 1024;
    let Some(pipe) = pipe else { return Ok(false) };
    let mut available = 0;
    let ok = unsafe { PeekNamedPipe(pipe.as_raw_handle(), std::ptr::null_mut(), 0, std::ptr::null_mut(),
        &raw mut available, std::ptr::null_mut()) };
    if ok == 0 {
        let error = io::Error::last_os_error();
        return if error.kind() == io::ErrorKind::BrokenPipe { Ok(false) } else { Err(error) };
    }
    if available == 0 { return Ok(false); }
    let mut block = [0; 16 * 1024];
    let length = block.len().min(available as usize);
    let read = pipe.read(&mut block[..length])?;
    if bytes.len() + read > MAX { *overflow = true; bytes.drain(..bytes.len() + read - MAX); }
    bytes.extend_from_slice(&block[..read]);
    Ok(read != 0)
}

pub fn output(command: &mut Command, label: &str, files: &[&Path]) -> io::Result<Output> {
    command.stdout(Stdio::piped()).stderr(Stdio::piped());
    run(command, label, files, WORK, interactive(), &mut Real)
}

pub fn status(command: &mut Command, label: &str, files: &[&Path]) -> io::Result<std::process::ExitStatus> {
    Ok(run(command, label, files, WORK, interactive(), &mut Real)?.status)
}

pub fn probe(command: &mut Command, limit: Duration) -> io::Result<Output> {
    command.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped());
    monitored(command, "Checking Windows", &[], Limits::standard(limit), false, |_, _, _| false, |_| Ok(()))
}

pub fn interactive() -> bool { LAUNCH.load(Ordering::Relaxed) == LAUNCH_PERSON }

pub fn run(command: &mut Command, label: &str, files: &[&Path], limits: Limits, person: bool,
    seam: &mut dyn Seam) -> io::Result<Output> {
    monitored(command, label, files, limits, true,
        |step, quiet, reason| keep_waiting(step, quiet, reason, person, seam), |_| Ok(()))
}

pub fn monitored(command: &mut Command, label: &str, files: &[&Path], limits: Limits, may_change_linux: bool,
    mut choose: impl FnMut(&str, Duration, &str) -> bool, mut poll: impl FnMut(&[u8]) -> io::Result<()>) -> io::Result<Output> {
    let wsl = Path::new(command.get_program())
        .file_name()
        .and_then(std::ffi::OsStr::to_str)
        .is_some_and(|p| p.eq_ignore_ascii_case("wsl.exe"));
    let args: Vec<_> = command.get_args().collect();
    let unregistering = args.iter().any(|arg| *arg == "--unregister");
    let changes_linux = may_change_linux && wsl && !args.iter().any(|a| *a == "--list" || *a == "--status");
    let track_registration = wsl && args.iter().any(|a| *a == "--unregister" || *a == "--import"
        || *a == "--export");
    let distro = track_registration.then(|| args.windows(2).find(|pair| matches!(pair[0].to_str(),
        Some("-d" | "--distribution" | "--unregister" | "--import" | "--export" | "--terminate")))
        .and_then(|pair| pair[1].to_str()).map(str::to_owned)).flatten();
    let reads = args.iter().any(|a| matches!(a.to_str(), Some("hash" | "--guardian-hash" | "--guardian-verify" | "--guardian-envelope" | "--guardian-archive-tail" | "--guardian-checkout-key")));
    let observable = !files.is_empty() || distro.is_some() || reads;
    let samples = (!files.is_empty() || distro.is_some()).then(|| Samples::with_distro(
        files.iter().map(|path| path.to_path_buf()).collect(), distro));
    // Rewriting allocated VHDX blocks and a final guest sync can be invisible
    // to Windows file attributes. Allow the long, explicitly unobservable wait.
    let opaque_disk_work = changes_linux && !args.iter().any(|a| *a == "--import" || *a == "--export")
        && files.iter().any(|p| p.extension().is_some_and(|e| e.eq_ignore_ascii_case("vhdx")));
    let quiet_limit = if observable && !opaque_disk_work { limits.quiet } else { Duration::from_mins(15) };
    let (mut child, job) = RuntimeJob::spawn(command)?;
    let mut progress = Progress::new(Instant::now(), Limits { quiet: quiet_limit, ..limits });
    let mut next = Instant::now();
    let (mut stdout, mut stderr) = (Vec::new(), Vec::new());
    let (mut clipped, mut stderr_clipped) = (false, false);
    let mut has_sample = false;
    let result = (|| loop {
        let output = drain(child.stdout.as_mut(), &mut stdout, &mut clipped)? | drain(child.stderr.as_mut(), &mut stderr, &mut stderr_clipped)?;
        if let Err(error) = poll(&stdout) { job.retire()?; return Err(error); }
        if let Some(status) = child.try_wait()? {
            // End remaining job members before draining buffered data. A brokered
            // writer cannot keep this final drain alive beyond the pipe's capacity.
            job.retire()?;
            for _ in 0..64 {
                if !(drain(child.stdout.as_mut(), &mut stdout, &mut clipped)? | drain(child.stderr.as_mut(), &mut stderr, &mut stderr_clipped)?) { break; }
            }
            if clipped && status.success() { return Err(io::Error::other("The helper returned too much data")); }
            return Ok(Output { status, stdout, stderr });
        }
        let now = Instant::now();
        if now >= next {
            next = now + limits.sample_every;
            if reads && let Some(activity) = job.activity() { has_sample = true; progress.observe("bytes read", activity[2].to_string(), now); }
            if let Some(samples) = &samples { samples.request(); }
        }
        if let Some(samples) = &samples { has_sample |= samples.collect("files", &mut progress, now); }
        if let Some(reason) = progress.expired(now)
            && (has_sample || reason == "ceiling" || progress.quiet_for(now) >= Duration::from_mins(15)) {
            let quiet = progress.quiet_for(now);
            let reason = if (!has_sample || opaque_disk_work) && reason != "ceiling" { "unobservable" } else { reason };
            if child.try_wait()?.is_some() { continue; }
            let keep = choose(label, quiet, reason);
            if child.try_wait()?.is_some() { continue; }
            if !keep || progress.expired(Instant::now()) == Some("ceiling") {
                job.retire().map_err(|_| io::Error::other(Unsettled))?;
                if child.try_wait()?.is_some_and(|s| s.success()) { continue; }
                if changes_linux && !super::super::confirm_linux_stopped(files, unregistering) {
                    return Err(io::Error::other(Unsettled));
                }
                let why = if reason == "unobservable" { "this step cannot show progress".into() }
                    else if reason == "ceiling" { "the maximum wait was reached".into() }
                    else { format!("{} seconds without progress", quiet.as_secs()) };
                return Err(io::Error::new(io::ErrorKind::TimedOut, format!(
                    "{label} stopped ({why}). {}", super::super::log_end(super::super::backend_check::decode(&stderr).unwrap_or_default().trim(), 350))));
            }
            progress.renew_quiet(Instant::now());
        }
        if !output { std::thread::sleep(Duration::from_millis(50)); }
    })();
    // A failure polling Windows is not a failed WSL command. Only confirmed
    // client exit or confirmed quiescence permits the caller's rollback path.
    if result.as_ref().is_err_and(|e| e.kind() != io::ErrorKind::TimedOut)
        && changes_linux { return Err(io::Error::other(Unsettled)); }
    result
}
