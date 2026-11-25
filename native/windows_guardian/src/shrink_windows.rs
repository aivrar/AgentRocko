//! The Windows and Linux side of the automatic shrink (`shrink.rs`): the only code of it that touches either.
//! Tests use a stand-in. The compaction is the call the guardian's scratch-disk probe measured unelevated
//! (`.team/out/guardian/scripts/vhdx-compact-probe.ps1`): `OpenVirtualDisk` with `VIRTUAL_DISK_ACCESS_METAOPS`, then
//! `CompactVirtualDisk` with no flags (file-system-agnostic; the disk is not attached). It runs with an OVERLAPPED so
//! `GetVirtualDiskOperationProgress` can give the documented percentage; this side always waits for it to end.
use super::shrink::{Compacted, Copied, Facts, GuestDisk, Measured, ShrinkSeam, WINDOW_TEXT, WINDOW_TITLE, parse_measured};
use super::startup_status::Status;
use super::{FileSha256, Path, PathBuf, WslDistroConfig, attach_core, elevation, wsl_owned_disk};
use std::ffi::{OsStr, c_void};
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::os::windows::ffi::OsStrExt;
use std::os::windows::fs::OpenOptionsExt;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::os::windows::process::CommandExt;
use std::process::{Command, Output, Stdio};
use std::ptr;
use std::thread;
use std::time::{Duration, Instant};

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
}

impl Real {
    pub fn new(state_root: &Path, distro: &str) -> Self {
        Self { state_root: state_root.to_path_buf(), config: WslDistroConfig { distro_name: distro.to_owned() },
            window: None, window_tried: false }
    }

    /// Runs the compaction with an OVERLAPPED and waits for its end, showing each new highest percentage
    /// (Microsoft: the value may go down; keep the maximum). Never returns while Windows still uses `overlapped`.
    fn compact_waiting(&mut self, disk: &OwnedHandle, progress: &mut dyn FnMut(u64) -> String) -> u32 {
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
                    let line = progress(percent);
                    self.show(&line, false, None);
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
fn copy_hashed(from: &Path, to: &Path, cancelled: &mut dyn FnMut() -> bool) -> super::Result<Option<String>> {
    let mut source = OpenOptions::new().read(true).share_mode(1).custom_flags(FILE_FLAG_SEQUENTIAL_SCAN).open(from)?;
    let mut target = OpenOptions::new().write(true).create_new(true).custom_flags(FILE_FLAG_SEQUENTIAL_SCAN).open(to)?;
    let mut hasher = FileSha256::new()?;
    let mut buffer = vec![0_u8; COPY_PIECE];
    loop {
        if cancelled() {
            return Ok(None);
        }
        let read = source.read(&mut buffer)?;
        if read == 0 {
            break;
        }
        hasher.update(&buffer[..read])?;
        target.write_all(&buffer[..read])?;
    }
    target.sync_all()?;
    Ok(Some(hasher.finalize_hex()?))
}

fn hash_cancellable(path: &Path, cancelled: &mut dyn FnMut() -> bool) -> super::Result<Option<String>> {
    let mut file = OpenOptions::new().read(true).share_mode(1).custom_flags(FILE_FLAG_SEQUENTIAL_SCAN).open(path)?;
    let mut hasher = FileSha256::new()?;
    let mut buffer = vec![0_u8; PIECE];
    for piece in 0_u64.. {
        if piece % 16 == 0 && cancelled() {
            return Ok(None);
        }
        let read = file.read(&mut buffer)?;
        if read == 0 {
            break;
        }
        hasher.update(&buffer[..read])?;
    }
    Ok(Some(hasher.finalize_hex()?))
}

/// Drain stdout while the owner check runs. Even an inherited pipe cannot keep the monitor waiting.
fn ready_owner_output(command: &mut Command, limit: Duration) -> io::Result<Output> {
    let deadline = Instant::now() + limit;
    let mut child = command.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn()?;
    let stdout = child.stdout.take().ok_or_else(|| io::Error::other("missing owner check output"))?;
    let reader = thread::spawn(move || {
        let mut bytes = Vec::new();
        stdout.take(256 * 1024).read_to_end(&mut bytes)?;
        Ok::<_, io::Error>(bytes)
    });
    loop {
        if reader.is_finished() && let Some(status) = child.try_wait()? {
            let stdout = reader.join().map_err(|_| io::Error::other("owner check reader failed"))??;
            return Ok(Output { status, stdout, stderr: Vec::new() });
        }
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            let _ = child.kill();
            return Err(io::Error::new(io::ErrorKind::TimedOut, "ownership probe timed out"));
        }
        thread::sleep(remaining.min(Duration::from_millis(50)));
    }
}

impl ShrinkSeam for Real {
    fn measure(&mut self, disks: &[GuestDisk]) -> Vec<Measured> {
        let mut command = Command::new("wsl.exe");
        command.args(["-d", &self.config.distro_name, "-u", "root", "--exec", "/bin/sh", "-c", TRIM_SCRIPT, "sh"]);
        for disk in disks {
            command.args([disk.kind.word(), &disk.mount, disk.uuid.as_deref().unwrap_or("-")]);
        }
        command.creation_flags(0x0800_0000).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null());
        let Ok(mut child) = command.spawn() else { return Vec::new() };
        let Some(mut stdout) = child.stdout.take() else { return Vec::new() };
        let reader = thread::spawn(move || {
            let mut output = Vec::new();
            let _ = stdout.by_ref().take(64 * 1024).read_to_end(&mut output);
            output
        });
        let deadline = Instant::now() + MEASURE_LIMIT;
        loop {
            match child.try_wait() {
                Ok(Some(_)) => break,
                Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(100)),
                _ => {
                    let _ = child.kill();
                    let _ = child.wait();
                    break;
                }
            }
        }
        reader.join().map(|output| parse_measured(&output)).unwrap_or_default()
    }

    fn app_disk(&mut self, limit: Option<Duration>) -> io::Result<PathBuf> {
        match wsl_owned_disk(&self.config, &self.state_root, |command| match limit {
            Some(limit) => ready_owner_output(command, limit),
            None => command.output(),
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
        fs::symlink_metadata(path).ok().filter(fs::Metadata::is_file).map(|meta| meta.len())
    }

    fn facts(&mut self, path: &Path) -> Option<Facts> {
        // FILE_READ_ATTRIBUTES only, every sharing allowed: no data is opened, and a held disk can still be read.
        let file = OpenOptions::new().access_mode(0x80).share_mode(7).open(path).ok()?;
        facts_of(&file)
    }

    fn stopped(&mut self, image: &Path) -> std::result::Result<Facts, Compacted> {
        // WSL holds an attached disk open: a file nobody else has open is a stopped disk.
        let file = OpenOptions::new().read(true).share_mode(0).open(image).map_err(|error| windows_code(error
            .raw_os_error().and_then(|code| u32::try_from(code).ok()).unwrap_or(u32::MAX)))?;
        facts_of(&file).ok_or(Compacted::Failed(u32::MAX))
    }

    fn free(&mut self, folder: &Path) -> Option<u64> {
        let path = wide(folder.as_os_str());
        let mut available = 0_u64;
        // SAFETY: the path is NUL-terminated; the one output is writable; the others may be null.
        let read = unsafe { GetDiskFreeSpaceExW(path.as_ptr(), &raw mut available, ptr::null_mut(), ptr::null_mut()) };
        (read != 0).then_some(available)
    }

    fn copy(&mut self, from: &Path, to: &Path, cancelled: &mut dyn FnMut() -> bool) -> Copied {
        match copy_hashed(from, to, cancelled) {
            Ok(Some(hash)) => Copied::Done(hash),
            Ok(None) => Copied::Cancelled,
            Err(error) => Copied::Failed(error.to_string()),
        }
    }

    fn hash(&mut self, path: &Path, cancelled: &mut dyn FnMut() -> bool) -> Option<String> {
        hash_cancellable(path, cancelled).ok().flatten()
    }

    fn compact(&mut self, image: &Path, progress: &mut dyn FnMut(u64) -> String) -> Compacted {
        // WSL holds an attached disk open: a file nobody else has open is a stopped disk.
        match OpenOptions::new().read(true).share_mode(0).open(image) {
            Ok(file) => drop(file),
            Err(error) => return windows_code(error.raw_os_error().and_then(|code| u32::try_from(code).ok())
                .unwrap_or(u32::MAX)),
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
            return windows_code(if opened == 0 { u32::MAX } else { opened });
        }
        // SAFETY: a successful open returned this handle, owned here and closed once.
        let disk = unsafe { OwnedHandle::from_raw_handle(handle) };
        let compacted = self.compact_waiting(&disk, progress);
        drop(disk);
        windows_code(compacted)
    }

    fn show(&mut self, line: &str, step: bool, writing: Option<&Path>) {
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
