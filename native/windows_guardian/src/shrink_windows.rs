//! The Windows and Linux side of the automatic shrink (`shrink.rs`): the only code of it that touches either.
//! Tests use a stand-in. The compaction is the call the guardian's scratch-disk probe measured unelevated
//! (`.team/out/guardian/scripts/vhdx-compact-probe.ps1`): `OpenVirtualDisk` with `VIRTUAL_DISK_ACCESS_METAOPS`, then
//! `CompactVirtualDisk` with no flags (file-system-agnostic; the disk is not attached). It runs with an OVERLAPPED so
//! `GetVirtualDiskOperationProgress` can give the documented percentage; this side always waits for it to end.
use super::shrink::{Compacted, Copied, Facts, GuestDisk, Measured, ShrinkSeam, WINDOW_TEXT, WINDOW_TITLE, parse_measured};
use super::startup_status::Status;
use super::{Path, PathBuf, Sha256, WslDistroConfig, attach_core, elevation, wsl_owned_disk};
use std::ffi::{OsStr, c_void};
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::os::windows::ffi::OsStrExt;
use std::os::windows::fs::OpenOptionsExt;
use std::os::windows::io::{AsHandle, AsRawHandle, FromRawHandle, OwnedHandle};
use std::process::{Command, Stdio};
use std::ptr;
use std::thread;
use std::time::Duration;

/// Per disk: check that the mount is the disk the guard names, trim it (killed after 20 s; the trim done so far
/// stays done), read its used bytes. Values arrive as arguments, never as script text.
const TRIM_SCRIPT: &str = "while [ $# -ge 3 ]; do k=$1; m=$2; u=$3; shift 3; \
    if [ \"$u\" != - ] && [ \"$(findmnt -n -o UUID --mountpoint \"$m\" 2>/dev/null)\" != \"$u\" ]; then \
    printf '%s\\tnot-mounted\\t-\\n' \"$k\"; continue; fi; \
    timeout -s KILL 20 fstrim \"$m\" >/dev/null 2>&1; r=$?; \
    case $r in 0) t=done;; 137) t=timed-out;; 126|127) t=unavailable;; *) t=failed;; esac; \
    s=$(df -B1 --output=used \"$m\" 2>/dev/null | tail -n 1 | tr -d ' '); \
    printf '%s\\t%s\\t%s\\n' \"$k\" \"$t\" \"${s:--}\"; done";
/// Three trims of 20 s and three `df`, with room to spare.
const MEASURE_LIMIT: Duration = Duration::from_secs(90);
const PIECE: usize = 8 * 1024 * 1024;
// Both files are on the same drive. Transfer a long run before switching between reading and writing.
const COPY_PIECE: usize = 64 * 1024 * 1024;
const FILE_FLAG_SEQUENTIAL_SCAN: u32 = 0x0800_0000;
const VHDX: u32 = 3;
const ACCESS_METAOPS: u32 = 0x0020_0000;

#[repr(C)]
struct Guid(u32, u16, u16, [u8; 8]);

/// `VIRTUAL_STORAGE_TYPE`.
#[repr(C)]
struct StorageType {
    device: u32,
    vendor: Guid,
}

/// The version-1 form of `OPEN_VIRTUAL_DISK_PARAMETERS` (`RWDepth`) and `COMPACT_VIRTUAL_DISK_PARAMETERS` (Reserved).
#[repr(C)]
struct Version1 {
    version: u32,
    value: u32,
}

#[link(name = "virtdisk")]
unsafe extern "system" {
    fn OpenVirtualDisk(kind: *const StorageType, path: *const u16, mask: u32, flags: u32,
        parameters: *const Version1, handle: *mut *mut c_void) -> u32;
    fn CompactVirtualDisk(disk: *mut c_void, flags: u32, parameters: *const Version1, overlapped: *mut Overlapped)
        -> u32;
    fn GetVirtualDiskOperationProgress(disk: *mut c_void, overlapped: *mut Overlapped, progress: *mut Progress) -> u32;
}

/// `OVERLAPPED` (x64): only the event is set.
#[repr(C)]
pub struct Overlapped {
    internal: usize,
    internal_high: usize,
    offset: u32,
    offset_high: u32,
    event: *mut c_void,
}

/// `VIRTUAL_DISK_PROGRESS`.
#[repr(C)]
#[derive(Default)]
pub struct Progress {
    status: u32,
    current: u64,
    completion: u64,
}

const IO_PENDING: u32 = 997;
const WAIT_OBJECT_0: u32 = 0;
const WAIT_FAILED: u32 = u32::MAX;

/// `BY_HANDLE_FILE_INFORMATION`; each `FILETIME` as (low, high).
#[repr(C)]
#[derive(Default)]
#[allow(dead_code, reason = "the documented layout; some fields are not used")]
struct FileInformation {
    attributes: u32,
    created: [u32; 2],
    accessed: [u32; 2],
    written: [u32; 2],
    volume: u32,
    size_high: u32,
    size_low: u32,
    links: u32,
    index_high: u32,
    index_low: u32,
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetDiskFreeSpaceExW(path: *const u16, available: *mut u64, total: *mut u64, free: *mut u64) -> i32;
    fn MoveFileExW(existing: *const u16, new: *const u16, flags: u32) -> i32;
    fn CreateEventW(attributes: *const c_void, manual: i32, initial: i32, name: *const u16) -> *mut c_void;
    fn WaitForSingleObject(handle: *mut c_void, milliseconds: u32) -> u32;
    fn GetFileInformationByHandle(file: *mut c_void, information: *mut FileInformation) -> i32;
}

/// Publish on the same volume, atomically refusing a destination that already exists.
pub fn publish_copy(partial: &Path, copy: &Path) -> io::Result<()> {
    let (from, to) = (wide(partial.as_os_str()), wide(copy.as_os_str()));
    // SAFETY: both paths are NUL-terminated. Zero flags disallow replacement and cross-volume copying.
    if unsafe { MoveFileExW(from.as_ptr(), to.as_ptr(), 0) } == 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

/// The identity (volume serial, file index, creation time), size and last write of an open file.
fn facts_of(file: &File) -> Option<Facts> {
    let mut information = FileInformation::default();
    // SAFETY: the handle is open for the call; the output is writable and of the documented layout.
    let read = unsafe { GetFileInformationByHandle(file.as_raw_handle(), &raw mut information) };
    let join = |high: u32, low: u32| (u64::from(high) << 32) | u64::from(low);
    (read != 0).then(|| Facts {
        id: format!("{:08x}-{:016x}-{:016x}", information.volume,
            join(information.index_high, information.index_low),
            join(information.created[1], information.created[0])),
        size: join(information.size_high, information.size_low),
        written: join(information.written[1], information.written[0]),
    })
}

fn wide(text: &OsStr) -> Vec<u16> {
    text.encode_wide().chain(Some(0)).collect()
}

const fn windows_code(code: u32) -> Compacted {
    match code {
        0 => Compacted::Done,
        5 => Compacted::AccessDenied,
        32 | 33 => Compacted::InUse,
        code => Compacted::Failed(code),
    }
}

pub struct Real {
    state_root: PathBuf,
    config: WslDistroConfig,
    /// The shrink's status window, the guardian's own startup window with this title and text.
    window: Option<Status>,
    /// Whether this run already tried to open it (once: a window Windows will not show is not retried per line).
    window_tried: bool,
    pub stop_reason: Option<String>,
}

impl Real {
    pub fn new(state_root: &Path, distro: &str) -> Self {
        Self { state_root: state_root.to_path_buf(), config: WslDistroConfig { distro_name: distro.to_owned() },
            window: None, window_tried: false, stop_reason: None }
    }

    fn read<T: Send + 'static>(&mut self, path: &Path, op: impl FnOnce(PathBuf) -> io::Result<T> + Send + 'static) -> io::Result<T> {
        let path = path.to_owned();
        let result = super::helper::read_disk("Checking the disk", move || op(path));
        if let Err(e) = &result && super::helper::Unsettled::caused(e) {
            self.stop_reason = Some(e.to_string());
        }
        result
    }

    fn remember_stop(&mut self, error: &super::GuardianError) {
        if matches!(error.1, super::ErrorKind::Cancelled | super::ErrorKind::Unconfirmed) {
            self.stop_reason = Some(error.to_string());
        }
    }

    fn open_compact_disk(image: &Path) -> io::Result<OwnedHandle> {
        // WSL holds an attached disk open: a file nobody else has open is a stopped disk.
        match OpenOptions::new().read(true).share_mode(0).open(image) {
            Ok(file) => drop(file),
            Err(error) => return Err(error),
        }
        let kind = StorageType { device: VHDX,
            vendor: Guid(0xec98_4aec, 0xa0f9, 0x47e9, [0x90, 0x1f, 0x71, 0x41, 0x5a, 0x66, 0x34, 0x5b]) };
        let open = Version1 { version: 1, value: 1 };
        let path = wide(image.as_os_str());
        let mut handle = ptr::null_mut();
        // SAFETY: every pointer is valid for the call; the path is NUL-terminated.
        let opened = unsafe { OpenVirtualDisk(&raw const kind, path.as_ptr(), ACCESS_METAOPS, 0, &raw const open,
            &raw mut handle) };
        if opened != 0 || handle.is_null() {
            return Err(io::Error::from_raw_os_error(if opened == 0 { -1 } else { opened.cast_signed() }));
        }
        // SAFETY: a successful open returned this handle, owned here and closed once.
        Ok(unsafe { OwnedHandle::from_raw_handle(handle) })
    }

    /// Runs the compaction with an OVERLAPPED and waits for its end, showing each new highest percentage
    /// (Microsoft: the value may go down; keep the maximum). Never returns while Windows still uses `overlapped`.
    fn compact_waiting(disk: &OwnedHandle, progress: &mut dyn FnMut(u64)) -> u32 {
        let parameters = Version1 { version: 1, value: 0 };
        // SAFETY: a manual-reset event with default security and no name; owned and closed once below.
        let event = unsafe { CreateEventW(ptr::null(), 1, 0, ptr::null()) };
        if event.is_null() {
            // SAFETY: the handle is open; no OVERLAPPED, so the call returns when the compaction has ended.
            return unsafe { CompactVirtualDisk(disk.as_raw_handle(), 0, &raw const parameters, ptr::null_mut()) };
        }
        // SAFETY: just created above and owned here.
        let event = unsafe { OwnedHandle::from_raw_handle(event) };
        let mut overlapped = Overlapped { internal: 0, internal_high: 0, offset: 0, offset_high: 0,
            event: event.as_raw_handle() };
        // SAFETY: `overlapped`, `parameters` and the event outlive the operation: this function returns only after
        // Windows reports it ended (a progress status other than pending, or the event set at its completion);
        // every wait is bounded and a failed query or wait only leads to the next bounded wait.
        let started = unsafe { CompactVirtualDisk(disk.as_raw_handle(), 0, &raw const parameters,
            &raw mut overlapped) };
        if started != IO_PENDING {
            return started;
        }
        let mut shown = None;
        loop {
            let mut state = Progress::default();
            // SAFETY: the same handle and OVERLAPPED as the pending operation; `state` is writable.
            let read = unsafe { GetVirtualDiskOperationProgress(disk.as_raw_handle(), &raw mut overlapped,
                &raw mut state) };
            // A query that failed says nothing about the end: the loop keeps waiting on the event.
            if read == 0 && state.status != IO_PENDING {
                return state.status;
            }
            if read == 0 && state.completion > 0 {
                let percent = u64::try_from((u128::from(state.current) * 100 / u128::from(state.completion)).min(100))
                    .unwrap_or(100);
                if shown.is_none_or(|best| percent > best) {
                    shown = Some(percent);
                    progress(percent);
                }
            }
            // SAFETY: the event is open; at most one second, then the progress is read again.
            match unsafe { WaitForSingleObject(event.as_raw_handle(), 1000) } {
                WAIT_OBJECT_0 => {
                    // Windows sets the event when the operation has ended: its result, read once more.
                    let mut last = Progress::default();
                    // SAFETY: as above; the operation has ended, so nothing else writes `overlapped`.
                    let again = unsafe { GetVirtualDiskOperationProgress(disk.as_raw_handle(), &raw mut overlapped,
                        &raw mut last) };
                    return if again == 0 && last.status != IO_PENDING { last.status } else { u32::MAX };
                }
                // No spinning on a wait that fails: a second, then the progress again.
                WAIT_FAILED => thread::sleep(Duration::from_secs(1)),
                _ => {}
            }
        }
    }
}

/// Copies with readers only allowed on the source, so nothing writes the disk while it is copied.
fn transfer(mut source: File, mut target: Option<File>, cancel: &mut dyn FnMut() -> bool) -> super::Result<String> {
    let mut hasher = Sha256::new()?;
    let mut buffer = vec![0; if target.is_some() { COPY_PIECE } else { PIECE }];
    loop {
        if cancel() { return Ok("cancelled".into()); }
        let read = source.read(&mut buffer)?;
        if read == 0 { break; }
        hasher.update(&buffer[..read])?;
        if let Some(file) = target.as_mut() { file.write_all(&buffer[..read])?; }
    }
    if let Some(file) = target { file.sync_all()?; }
    hasher.finalize_hex()
}

/// All safety and ownership checks stay in the parent. The worker receives
/// open handles only, so it cannot select another disk while the start waits.
fn transfer_paths(from: &Path, to: Option<&Path>, cancel: &mut dyn FnMut() -> bool) -> super::Result<String> {
    let source = OpenOptions::new().read(true).share_mode(1).custom_flags(FILE_FLAG_SEQUENTIAL_SCAN).open(from)?;
    let target = to.map(|path| OpenOptions::new().write(true).create_new(true).custom_flags(FILE_FLAG_SEQUENTIAL_SCAN)
        .open(path)).transpose()?;
    transfer(source, target, cancel)
}

pub fn io_worker(action: &str, paths: &[PathBuf]) -> super::Result<()> {
    let cancel = std::env::current_exe()?.parent().ok_or_else(|| super::fail("Missing root"))?.join("guardian-state/shrink.cancel");
    let mut stopping = || cancel.exists();
    match (action, paths) {
        ("compact", []) => {
            let input = std::io::stdin().as_handle().try_clone_to_owned()?;
            let progress = std::env::current_exe()?.parent().ok_or_else(|| super::fail("Missing root"))?.join("guardian-state/shrink.progress");
            let code = Real::compact_waiting(&input, &mut |n| {
                let _ = super::atomic_write(&progress, n.to_string().as_bytes());
                println!("{n}");
            });
            println!("result {code}");
        }
        ("copy", [from, to]) => eprintln!("{}", transfer_paths(from, Some(to), &mut stopping)?),
        ("hash", [from]) => eprintln!("{}", transfer_paths(from, None, &mut stopping)?),
        _ => return Err(super::fail("Unknown disk operation")),
    }
    Ok(())
}

fn transfer_watched(from: &Path, to: Option<&Path>, cancelled: &mut dyn FnMut() -> bool) -> super::Result<Option<String>> {
    if cancelled() { return Ok(None); }
    if cfg!(test) { return transfer_paths(from, to, cancelled).map(|s| (s != "cancelled").then_some(s)); }
    let mut command = Command::new(std::env::current_exe()?);
    command.args(["--guardian-shrink-io", if to.is_some() { "copy" } else { "hash" }]).arg(from)
        .args(to).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::piped());
    let paths: Vec<_> = to.into_iter().collect();
    let output = super::helper::run(&mut command, "Checking the disk safety copy", &paths,
        super::helper::WORK, super::helper::interactive(), &mut super::windows_seam::Real)?;
    if !output.status.success() { return Err(super::fail("The disk safety copy could not be verified")); }
    let hash = String::from_utf8_lossy(&output.stderr);
    if hash.trim() == "cancelled" { return Ok(None); }
    super::validate_sha256(hash.trim(), "disk safety copy")?;
    Ok(Some(hash.trim().to_owned()))
}

impl ShrinkSeam for Real {
    fn stopped_reason(&self) -> Option<&str> { self.stop_reason.as_deref() }

    fn measure(&mut self, disks: &[GuestDisk]) -> Vec<Measured> {
        let Some(wsl) = super::windows_seam::system_wsl() else {
            return Vec::new();
        };
        let mut command = Command::new(wsl);
        command.args(["-d", &self.config.distro_name, "-u", "root", "--exec", "/bin/sh", "-c", TRIM_SCRIPT, "sh"]);
        for disk in disks {
            command.args([disk.kind.word(), &disk.mount, disk.uuid.as_deref().unwrap_or("-")]);
        }
        super::helper::probe(&mut command, MEASURE_LIMIT).ok()
            .filter(|out| out.stdout.len() <= 64 * 1024).map_or_else(Vec::new, |out| parse_measured(&out.stdout))
    }

    fn app_disk(&mut self, limit: Option<Duration>) -> io::Result<PathBuf> {
        match wsl_owned_disk(&self.config, &self.state_root, |command| match limit {
            Some(limit) => super::helper::probe(command, limit),
            None => super::helper::output(command, "Checking who owns the Linux disk", &[]),
        })? {
            // The registered file itself (`VhdFileName`, `ext4.vhdx` when the registration has none).
            Some(disk) if !disk.as_os_str().is_empty() => Ok(disk),
            Some(_) => Err(io::Error::other("the ownership check did not name the disk file")),
            None => Err(io::Error::other("no Linux registration has this installation's name")),
        }
    }

    fn owned(&mut self, image: &Path) -> std::result::Result<Vec<OwnedHandle>, &'static str> {
        let sid = elevation::user_sid().map_err(|_| "user-unreadable")?;
        let held = attach_core::hold_folders(image)?;
        attach_core::check_image(image, &sid)?;
        Ok(held)
    }

    fn size(&mut self, path: &Path) -> Option<u64> {
        self.read(path, fs::symlink_metadata).ok().filter(fs::Metadata::is_file).map(|meta| meta.len())
    }

    fn facts(&mut self, path: &Path) -> Option<Facts> {
        // FILE_READ_ATTRIBUTES only, every sharing allowed: no data is opened, and a held disk can still be read.
        self.read(path, |p| Ok(facts_of(&super::startup_status::open_progress_file(&p)?))).ok().flatten()
    }

    fn stopped(&mut self, image: &Path) -> std::result::Result<Facts, Compacted> {
        // WSL holds an attached disk open: a file nobody else has open is a stopped disk.
        self.read(image, |p| Ok(facts_of(&OpenOptions::new().read(true).share_mode(0).open(p)?)))
            .map_err(|e| windows_code(e.raw_os_error().unwrap_or(-1).cast_unsigned()))?.ok_or(Compacted::Failed(u32::MAX))
    }

    fn free(&mut self, folder: &Path) -> Option<u64> {
        self.read(folder, |p| {
            let path = wide(p.as_os_str());
            let mut available = 0;
            let read = unsafe { GetDiskFreeSpaceExW(path.as_ptr(), &raw mut available, ptr::null_mut(), ptr::null_mut()) };
            if read == 0 { return Err(io::Error::last_os_error()); }
            Ok(available)
        }).ok()
    }

    fn copy(&mut self, from: &Path, to: &Path, cancelled: &mut dyn FnMut() -> bool) -> Copied {
        match transfer_watched(from, Some(to), cancelled) {
            Ok(Some(hash)) => Copied::Done(hash),
            Ok(None) => Copied::Cancelled,
            Err(error) => { self.remember_stop(&error); Copied::Failed(error.to_string()) }
        }
    }

    fn hash(&mut self, path: &Path, cancelled: &mut dyn FnMut() -> bool) -> Option<String> {
        match transfer_watched(path, None, cancelled) {
            Ok(hash) => hash,
            Err(error) => { self.remember_stop(&error); None }
        }
    }

    fn compact(&mut self, image: &Path, progress: &mut dyn FnMut(u64) -> String) -> Compacted {
        let target = image.to_path_buf();
        let disk = match super::helper::read_disk("Opening the disk to free space", move || Self::open_compact_disk(&target)) {
            Ok(handle) => handle,
            Err(error) => { let code = error.raw_os_error().unwrap_or(-1); self.remember_stop(&error.into()); return windows_code(code.cast_unsigned()); }
        };
        if cfg!(test) {
            return windows_code(Self::compact_waiting(&disk, &mut |n| self.show(&progress(n), false, None)));
        }
        let Ok(program) = std::env::current_exe() else { return Compacted::Failed(u32::MAX) };
        let mut command = Command::new(program);
        command.args(["--guardian-shrink-io", "compact"]).stdin(Stdio::from(disk))
            .stdout(Stdio::piped()).stderr(Stdio::null());
        let mut shown = None;
        let sample = self.state_root.join("shrink.progress");
        let person = super::helper::interactive();
        let result = super::helper::monitored(&mut command, "Freeing disk space", &[&sample],
            super::helper::WORK, false,
            |step, quiet, reason| super::helper::keep_waiting(step, quiet, reason, person, &mut super::windows_seam::Real),
            |bytes| {
                if let Some(n) = std::str::from_utf8(bytes).ok().and_then(|text| text.lines().last()?.parse::<u64>().ok())
                    && Some(n) != shown {
                    if let Some(w) = self.window.as_ref() { w.note(progress(n)); }
                    shown = Some(n);
                }
                Ok(())
            });
        if let Err(error) = result { self.remember_stop(&error.into()); return Compacted::Failed(u32::MAX); }
        let code = result.ok().filter(|out| out.status.success()).and_then(|out|
            std::str::from_utf8(&out.stdout).ok()?.lines().last()?.strip_prefix("result ")?.parse().ok());
        windows_code(code.unwrap_or(u32::MAX))
    }

    fn show(&mut self, line: &str, step: bool, writing: Option<&Path>) {
        let _ = super::atomic_write(&self.state_root.join("shrink.progress"), line.as_bytes());
        if self.window.is_none() && !self.window_tried {
            self.window_tried = true;
            // On top and on the taskbar: after a close no other Agent Rocko window is on screen, and this process no
            // longer has the foreground, so an ordinary window can open behind the program the person is using.
            let (outcome, details) = match Status::show_on_top(WINDOW_TITLE, WINDOW_TEXT) {
                Ok(window) => {
                    let (visible, topmost) = window.placement(Duration::from_secs(1));
                    let top_error = window.top_error();
                    self.window = Some(window);
                    (if visible { "shown" } else { "failed" }, vec![("visible", visible.to_string()),
                        ("topmost", topmost.to_string()), ("topmost_error", top_error.to_string())])
                }
                Err(code) => ("failed", vec![("error", if code == u32::MAX { "no-answer".to_owned() }
                    else { code.to_string() })]),
            };
            let _ = super::append_event(&self.state_root, "guardian.shrink.window", outcome, &details);
        }
        let Some(window) = self.window.as_ref() else { return };
        window.note(line.to_owned());
        if step {
            // Restarts the elapsed time under it; with a file, the window also shows how much is written.
            match writing {
                Some(path) => window.update_file(WINDOW_TEXT, path),
                None => window.update(WINDOW_TEXT),
            }
        }
    }

    fn hide(&mut self) {
        self.window = None;
        self.window_tried = false;
    }

    fn now_ns(&mut self) -> u128 {
        super::now_ns().unwrap_or_default()
    }

    fn pause(&mut self, time: Duration) {
        thread::sleep(time);
    }
}
