//! Automatic shrink (owner's decisions of 2026-11-24): after a clean close, the guardian gives back to Windows the
//! space that files deleted inside AR's Linux disks still take in their `.vhdx` files. Default on; never a prompt.
//!
//! At the close, while Linux still runs and before the data disks are detached, one guest command trims each disk
//! (`fstrim`, bounded) and reads its used bytes (`df`). After the closing window is gone, the guardian takes
//! `shrink.lock`, lets the installation go (so a new start can begin) and, for each disk whose file is larger than
//! its used bytes by at least `FLOOR` more than right after its last shrink, compacts the file with Windows'
//! `CompactVirtualDisk`, unelevated. The main disk gets a verified safety copy before its first shrink. A start that
//! finds `shrink.lock` held asks the shrink to stop at its next step and waits with a progress line: no disk is ever
//! opened by Linux while a shrink runs. Every Windows or Linux call goes through `ShrinkSeam`.
//!
//! Files under `guardian-state`: `shrink.guard` (this module's record, tab text), `shrink.options` (the switch),
//! `application-source\shrink.request` (AR asks: `automatic on|off`), `application-source\shrink.status` (JSON for
//! AR's Storage panel), `shrink.lock`, `shrink.cancel`, `shrink-safety\` (the safety copy).
use super::model_volume::parse_volume;
use super::startup_status::Status;
use super::{Path, PathBuf, append_event, atomic_write, json_escape, managed_child, read_bounded};
use std::fmt::Write as _;
use std::fs::{self, File, OpenOptions};
use std::os::windows::fs::OpenOptionsExt;
use std::os::windows::io::OwnedHandle;
use std::thread;
use std::time::{Duration, Instant};

const GUARD: &str = "shrink.guard";
/// Version 2 adds the file identity; a version-1 record reads as empty (the careful side), and a safety copy it
/// named is adopted from its folder.
const GUARD_HEADER: &str = "AGENT_ROCKO_SHRINK\t2";
const OPTIONS: &str = "shrink.options";
const OPTIONS_HEADER: &str = "AGENT_ROCKO_SHRINK_OPTIONS\t1";
pub const REQUEST: &str = "shrink.request";
pub const STATUS: &str = "shrink.status";
const LOCK: &str = "shrink.lock";
const CANCEL: &str = "shrink.cancel";
const SAFETY: &str = "shrink-safety";
const EVENT: &str = "guardian.shrink";
const MODEL_HEADER: &str = "AGENT_ROCKO_MODEL_VOLUME\t1";
const RUNTIME_HEADER: &str = "AGENT_ROCKO_RUNTIME_VOLUME\t1";
/// The noise floor: less than this to give back is an idle close, and nothing runs.
pub const FLOOR: u64 = 1 << 30;
/// Free space the drive keeps after the safety copy, so the copy never fills it.
pub const COPY_RESERVE: u64 = 4 << 30;
const WAIT_TEXT: &str = "Finishing giving back disk space from the last close; Agent Rocko starts when it is done. \
    Do not unplug the drive";
const CANCELLED_TEXT: &str = "Agent Rocko was started again, so the shrink stopped before this disk.";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    App,
    Runtimes,
    Models,
}

impl Kind {
    /// The order a close shrinks them in: the main disk first, the largest last.
    pub const ALL: [Self; 3] = [Self::App, Self::Runtimes, Self::Models];

    pub const fn word(self) -> &'static str {
        match self {
            Self::App => "app",
            Self::Runtimes => "runtimes",
            Self::Models => "models",
        }
    }

    fn parse(word: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|kind| kind.word() == word)
    }
}

/// One disk as Linux sees it. `uuid` is checked against the mount before it is trimmed (None for `/`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct GuestDisk {
    pub kind: Kind,
    pub mount: String,
    pub uuid: Option<String>,
    /// The volume id of a data disk (empty for the main disk, whose key comes from its folder).
    pub key: String,
}

/// What the guest command said about one disk: how its trim ended and its used bytes.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Measured {
    pub kind: Kind,
    pub trim: String,
    pub used: Option<u64>,
}

/// What the close measured, for the shrink after it.
#[derive(Debug)]
pub struct Plan {
    disks: Vec<GuestDisk>,
    measured: Vec<Measured>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Compacted {
    Done,
    AccessDenied,
    InUse,
    Failed(u32),
}

/// What Windows says about one disk file. `id` (volume, file index, creation time) stays the same through a
/// compaction in place and differs for a file put at the same path; `size` and `written` change with any write.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Facts {
    /// Letters, digits and `-` only.
    pub id: String,
    pub size: u64,
    pub written: u64,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Copied {
    /// The SHA-256 of the bytes read from the source while it was copied.
    Done(String),
    Cancelled,
    Failed(String),
}

/// Every call the shrink makes to Windows or Linux. `shrink_windows::Real` is the only one that touches either.
pub trait ShrinkSeam {
    /// Trims each disk in Linux (bounded) and reads its used bytes. Missing rows mean "not measured".
    fn measure(&mut self, disks: &[GuestDisk]) -> Vec<Measured>;
    /// The main disk file of this installation's own registration, checked by the ownership rule just now.
    fn app_disk(&mut self) -> std::result::Result<PathBuf, String>;
    /// The checks the approve-once program makes (`attach_core.rs`): no link or junction on the path, one hard
    /// link, owned by this user or Administrators. The handles hold the folders until they are dropped.
    fn owned(&mut self, image: &Path) -> std::result::Result<Vec<OwnedHandle>, &'static str>;
    fn size(&mut self, path: &Path) -> Option<u64>;
    /// The file's identity, size and last write, read without opening its data (works while another program holds it).
    fn facts(&mut self, path: &Path) -> Option<Facts>;
    /// Opens the file with no sharing and reads its facts from that open: Err (in use, refused, failed) when
    /// another program has it open, as WSL holds an attached disk.
    fn stopped(&mut self, image: &Path) -> std::result::Result<Facts, Compacted>;
    /// Bytes free for this user on the drive that holds `folder`.
    fn free(&mut self, folder: &Path) -> Option<u64>;
    /// Copies `from` to the new file `to`, hashing what it reads; asks `cancelled` between pieces.
    fn copy(&mut self, from: &Path, to: &Path, cancelled: &mut dyn FnMut() -> bool) -> Copied;
    /// The SHA-256 of `path`; None when it could not be read or `cancelled` said stop.
    fn hash(&mut self, path: &Path, cancelled: &mut dyn FnMut() -> bool) -> Option<String>;
    /// Compacts the stopped disk file unelevated. Never asks Windows for more rights. While it runs, `progress`
    /// turns each new percentage Windows reports into the line to show.
    fn compact(&mut self, image: &Path, progress: &mut dyn FnMut(u64) -> String) -> Compacted;
    /// Shows `line` in the shrink's status window (no buttons, not a question), opening it on the first call.
    /// `step`: a new step, whose elapsed time starts now; `writing`: the file whose growing size the window shows.
    fn show(&mut self, line: &str, step: bool, writing: Option<&Path>);
    /// Closes the status window, if it is open.
    fn hide(&mut self);
    fn now_ns(&mut self) -> u128;
}

/// The status window's fixed text under the changing line; the window's caption says "Giving back disk space".
pub const WINDOW_TITLE: &str = "Giving back disk space";
pub const WINDOW_TEXT: &str = "Giving back disk space to Windows. Do not unplug the drive or shut down Windows. You \
    can start Agent Rocko; it starts when this is done";

const fn disk_name(kind: Kind) -> &'static str {
    match kind {
        Kind::App => "Main disk",
        Kind::Runtimes => "Runtime disk",
        Kind::Models => "Model disk",
    }
}

/// This module's record of one disk: what its last shrink left, and its last result.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Record {
    kind: Kind,
    /// Which disk: the main disk's generation folder, or a data disk's volume id. A new key is a new disk.
    key: String,
    /// Which file (`Facts::id`; `-` before one was read). A different file at the same path is a new disk too.
    file: String,
    /// File size minus used bytes right after the last shrink: what compaction could not give back.
    baseline: u64,
    shrunk_once: bool,
    outcome: String,
    reason: String,
    before: u64,
    after: u64,
    seconds: u64,
    at_ns: u128,
    text: String,
}

impl Record {
    fn new(kind: Kind, key: &str, file: Option<&str>) -> Self {
        Self { kind, key: key.to_owned(), file: file.unwrap_or("-").to_owned(), baseline: 0, shrunk_once: false, outcome: "none".to_owned(),
            reason: "none".to_owned(), before: 0, after: 0, seconds: 0, at_ns: 0, text: String::new() }
    }
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
struct State {
    records: Vec<Record>,
    /// Set just before a compaction starts and cleared when Windows returns: found at a start, it was interrupted.
    in_progress: Option<Kind>,
    /// The main disk's safety copy, kept until the next start reaches ready.
    safety_copy: Option<String>,
}

impl State {
    /// The record of `kind`; a different key, or a different file (`file`: None when it was not read), is a
    /// different disk, which starts afresh: not shrunk before, nothing counted as what compaction cannot give back.
    fn record(&mut self, kind: Kind, key: &str, file: Option<&str>) -> &mut Record {
        let index = if let Some(index) = self.records.iter().position(|record| record.kind == kind) {
            let record = &self.records[index];
            if record.key != key || file.is_some_and(|file| record.file != file) {
                self.records[index] = Record::new(kind, key, file);
            }
            index
        } else {
            self.records.push(Record::new(kind, key, file));
            self.records.len() - 1
        };
        &mut self.records[index]
    }
}

fn plain(text: &str) -> String {
    text.chars().map(|character| if character.is_control() { ' ' } else { character }).collect()
}

fn safe_word(word: &str) -> bool {
    !word.is_empty() && word.len() <= 64
        && word.bytes().all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_' | b'.'))
}

fn render(state: &State) -> String {
    let mut text = format!("{GUARD_HEADER}\n");
    for kind in Kind::ALL {
        if let Some(record) = state.records.iter().find(|record| record.kind == kind) {
            let _ = writeln!(text, "disk\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}", kind.word(), record.key,
                record.file, record.baseline, u8::from(record.shrunk_once), record.outcome, record.reason, record.before,
                record.after, record.seconds, record.at_ns, plain(&record.text));
        }
    }
    if let Some(kind) = state.in_progress {
        let _ = writeln!(text, "in_progress\t{}", kind.word());
    }
    if let Some(name) = &state.safety_copy {
        let _ = writeln!(text, "safety_copy\t{name}");
    }
    text
}

fn parse(raw: &[u8]) -> Option<State> {
    let text = std::str::from_utf8(raw).ok()?.strip_suffix('\n')?;
    let mut lines = text.split('\n');
    if lines.next()? != GUARD_HEADER {
        return None;
    }
    let mut state = State::default();
    for line in lines {
        let fields: Vec<&str> = line.split('\t').collect();
        match fields.as_slice() {
            ["disk", kind, key, file, baseline, once, outcome, reason, before, after, seconds, at, text] => {
                let kind = Kind::parse(kind)?;
                if state.records.iter().any(|record| record.kind == kind) || ![key, file, outcome, reason].iter()
                    .all(|word| safe_word(word)) {
                    return None;
                }
                state.records.push(Record { kind, key: (*key).to_owned(), file: (*file).to_owned(),
                    baseline: baseline.parse().ok()?,
                    shrunk_once: match *once { "1" => true, "0" => false, _ => return None },
                    outcome: (*outcome).to_owned(), reason: (*reason).to_owned(), before: before.parse().ok()?,
                    after: after.parse().ok()?, seconds: seconds.parse().ok()?, at_ns: at.parse().ok()?,
                    text: (*text).to_owned() });
            }
            ["in_progress", kind] if state.in_progress.is_none() => state.in_progress = Some(Kind::parse(kind)?),
            ["safety_copy", name] if state.safety_copy.is_none() && safe_word(name) =>
                state.safety_copy = Some((*name).to_owned()),
            _ => return None,
        }
    }
    Some(state)
}

/// A missing or damaged record is an empty one: no disk counts as shrunk before, so the main disk gets a new
/// safety copy first. That is the careful side.
fn load(state_root: &Path) -> State {
    read_bounded(&state_root.join(GUARD), 64 * 1024).ok().and_then(|raw| parse(&raw)).unwrap_or_default()
}

fn save(state_root: &Path, state: &State) -> bool {
    atomic_write(&state_root.join(GUARD), render(state).as_bytes()).is_ok()
}

/// "12.3 GB" in decimal gigabytes, as the guardian's progress lines count them.
fn gb(bytes: u64) -> String {
    format!("{}.{} GB", bytes / 1_000_000_000, (bytes % 1_000_000_000) / 100_000_000)
}

/// The switch. Default on; a missing or damaged file is on.
pub fn automatic(state_root: &Path) -> bool {
    read_bounded(&state_root.join(OPTIONS), 128).map_or(true, |raw| raw != options_text(false).as_bytes())
}

fn options_text(on: bool) -> String {
    format!("{OPTIONS_HEADER}\nautomatic\t{}\n", if on { "on" } else { "off" })
}

/// Takes AR's request (`application-source\shrink.request`, one line `automatic on` or `automatic off`), as
/// `options.request` is taken: by rename. No Windows question belongs to it, so a request an earlier launch left is
/// honoured too. One row; then `shrink.status`. True when a request was there.
pub fn poll(state_root: &Path) -> bool {
    let folder = state_root.join("application-source");
    let request = folder.join(REQUEST);
    if !fs::symlink_metadata(&request).is_ok_and(|meta| meta.is_file()) {
        return false;
    }
    let taken = folder.join("shrink.taken");
    if fs::rename(&request, &taken).is_err() {
        return false;
    }
    let raw = read_bounded(&taken, 128).unwrap_or_default();
    let _ = fs::remove_file(&taken);
    let outcome = match raw.as_slice() {
        b"automatic on\n" | b"automatic off\n" => {
            let on = raw == b"automatic on\n";
            if atomic_write(&state_root.join(OPTIONS), options_text(on).as_bytes()).is_ok() {
                if on { "on" } else { "off" }
            } else {
                "failed"
            }
        }
        _ => "invalid",
    };
    let _ = append_event(state_root, "guardian.shrink.options", outcome, &[("source", "settings".to_owned())]);
    write_status(state_root, &load(state_root), super::now_ns().unwrap_or_default());
    true
}

/// `application-source\shrink.status` for AR's Storage panel; best effort. Format in the module's report:
/// `{"schema_version":1,"automatic":"on"|"off","disks":[{"disk","outcome","reason","text","size_before",
/// "size_after","seconds","at_ns","shrunk_once"}...],"in_progress":null|"app"|...,"safety_copy":null|"<name>",
/// "written_at_ns":"<ns>"}`.
fn write_status(state_root: &Path, state: &State, now: u128) {
    let disks: Vec<String> = Kind::ALL.iter().filter_map(|kind| state.records.iter().find(|record| record.kind == *kind))
        .map(|record| format!("{{\"disk\":\"{}\",\"outcome\":\"{}\",\"reason\":\"{}\",\"text\":\"{}\",\
            \"size_before\":{},\"size_after\":{},\"seconds\":{},\"at_ns\":\"{}\",\"shrunk_once\":{}}}",
            record.kind.word(), record.outcome, record.reason, json_escape(&record.text), record.before, record.after,
            record.seconds, record.at_ns, record.shrunk_once))
        .collect();
    let quoted = |value: Option<&str>| value.map_or_else(|| "null".to_owned(), |value| format!("\"{}\"", json_escape(value)));
    let text = format!("{{\"schema_version\":1,\"automatic\":\"{}\",\"disks\":[{}],\"in_progress\":{},\
        \"safety_copy\":{},\"written_at_ns\":\"{now}\"}}\n", if automatic(state_root) { "on" } else { "off" },
        disks.join(","), quoted(state.in_progress.map(Kind::word)), quoted(state.safety_copy.as_deref()));
    let _ = atomic_write(&state_root.join("application-source").join(STATUS), text.as_bytes());
}

/// The lock a running shrink holds, open with no sharing; Windows releases it when the process ends, however.
pub struct Lock {
    _file: File,
}

fn open_lock(state_root: &Path) -> std::io::Result<File> {
    OpenOptions::new().read(true).write(true).create(true).truncate(false).share_mode(0).open(state_root.join(LOCK))
}

impl Lock {
    pub fn take(state_root: &Path) -> Option<Self> {
        open_lock(state_root).ok().map(|file| Self { _file: file })
    }
}

/// True while another process holds the lock (Windows error 32, sharing violation).
pub fn busy(state_root: &Path) -> bool {
    matches!(open_lock(state_root), Err(error) if error.raw_os_error() == Some(32))
}

fn cancel_requested(state_root: &Path) -> bool {
    state_root.join(CANCEL).exists()
}

/// Called at every start that owns the installation, before anything touches a disk. A shrink the last close still
/// runs is asked to stop at its next step; the start waits, with a progress line when it has a window, until the
/// shrink has let its disk go. Then an interrupted shrink is recorded and AR's request is taken.
pub fn before_start(state_root: &Path, windowed: bool) {
    wait_for_shrink(state_root, windowed, Duration::from_millis(500));
    recover(state_root);
    poll(state_root);
}

/// True when it waited.
pub fn wait_for_shrink(state_root: &Path, windowed: bool, pause: Duration) -> bool {
    if !busy(state_root) {
        return false;
    }
    let started = Instant::now();
    let _ = fs::write(state_root.join(CANCEL), b"start\n");
    let _ = append_event(state_root, "guardian.shrink.wait", "waiting", &[]);
    let status = if windowed { Status::show("Starting Agent Rocko", WAIT_TEXT) } else { None };
    while busy(state_root) {
        thread::sleep(pause);
    }
    drop(status);
    let _ = fs::remove_file(state_root.join(CANCEL));
    let _ = append_event(state_root, "guardian.shrink.wait", "waited",
        &[("seconds", started.elapsed().as_secs().to_string())]);
    true
}

/// A shrink that a power loss or a forced stop cut off: one row, and the disk counts as never shrunk, so the main
/// disk gets a new safety copy before its next shrink. Leftover pieces of an unfinished safety copy are removed.
pub fn recover(state_root: &Path) {
    let folder = state_root.join(SAFETY);
    if let Ok(entries) = fs::read_dir(&folder) {
        for entry in entries.flatten() {
            let path = entry.path();
            if path.extension().is_some_and(|extension| extension == "partial")
                && fs::symlink_metadata(&path).is_ok_and(|meta| meta.is_file()) {
                let _ = fs::remove_file(&path);
                let _ = append_event(state_root, "guardian.shrink.safety-copy", "partial-removed", &[]);
            }
        }
    }
    let mut state = load(state_root);
    let Some(kind) = state.in_progress.take() else { return };
    let now = super::now_ns().unwrap_or_default();
    let key = state.records.iter().find(|record| record.kind == kind).map_or_else(|| "-".to_owned(), |r| r.key.clone());
    let record = state.record(kind, &key, None);
    record.shrunk_once = false;
    "interrupted".clone_into(&mut record.outcome);
    "interrupted".clone_into(&mut record.reason);
    "The last shrink of this disk was cut off (power loss or a forced stop). Windows keeps a VHDX \
        usable through its own log; this disk is checked again by its next use.".clone_into(&mut record.text);
    record.at_ns = now;
    let _ = save(state_root, &state);
    let _ = append_event(state_root, EVENT, "interrupted", &[("disk", kind.word().to_owned())]);
    write_status(state_root, &state, now);
}

/// At the start's ready: the safety copy has done its job, since the shrunk disk just carried a whole start.
pub fn after_ready(state_root: &Path) {
    let mut state = load(state_root);
    adopt(state_root, &mut state);
    let Some(name) = state.safety_copy.clone() else { return };
    let path = state_root.join(SAFETY).join(&name);
    let removed = match fs::symlink_metadata(&path) {
        Ok(meta) if meta.is_file() => fs::remove_file(&path).is_ok(),
        Ok(_) => false,
        Err(error) => error.kind() == std::io::ErrorKind::NotFound,
    };
    let _ = append_event(state_root, "guardian.shrink.safety-copy", if removed { "removed" } else { "remove-failed" },
        &[("file", name)]);
    if removed {
        state.safety_copy = None;
        let _ = save(state_root, &state);
        write_status(state_root, &state, super::now_ns().unwrap_or_default());
    }
}

/// A finished safety copy (`*.vhdx` in `shrink-safety`) that the record does not name, as after a record lost in a
/// crash: it becomes the pending copy, so no new copy is made beside or over it and the next ready removes it.
fn adopt(state_root: &Path, state: &mut State) {
    if state.safety_copy.is_some() {
        return;
    }
    let Ok(entries) = fs::read_dir(state_root.join(SAFETY)) else { return };
    let mut found: Vec<String> = entries.flatten()
        .filter(|entry| entry.file_type().is_ok_and(|kind| kind.is_file()))
        .filter_map(|entry| entry.file_name().to_str().map(str::to_owned))
        .filter(|name| Path::new(name).extension().is_some_and(|extension| extension.eq_ignore_ascii_case("vhdx"))
            && safe_word(name))
        .collect();
    found.sort();
    let Some(name) = found.into_iter().next() else { return };
    state.safety_copy = Some(name.clone());
    let _ = save(state_root, state);
    let _ = append_event(state_root, "guardian.shrink.safety-copy", "adopted", &[("file", name)]);
}

/// At a clean close, before the data disks are detached: takes AR's last request, then, when the switch is on, has
/// Linux trim and measure every disk this installation owns. None when it is off.
pub fn measure(install_root: &Path, state_root: &Path, seam: &mut dyn ShrinkSeam) -> Option<Plan> {
    poll(state_root);
    if !automatic(state_root) {
        return None;
    }
    let mut disks = vec![GuestDisk { kind: Kind::App, mount: "/".to_owned(), uuid: None, key: String::new() }];
    for (kind, header) in [(Kind::Runtimes, RUNTIME_HEADER), (Kind::Models, MODEL_HEADER)] {
        let guard = install_root.join("storage").join(format!("{}.guard", kind.word()));
        if !guard.exists() && !guard.is_symlink() {
            continue;
        }
        // A damaged guard leaves the disk unmeasured; its row says so.
        disks.push(match read_bounded(&guard, 1024).and_then(|raw| parse_volume(&raw, header)) {
            Ok(volume) => GuestDisk { kind, mount: format!("/mnt/wsl/agent-rocko-{}-{}", kind.word(), volume.id),
                uuid: Some(volume.uuid), key: volume.id },
            Err(_) => GuestDisk { kind, mount: String::new(), uuid: None, key: "-".to_owned() },
        });
    }
    let asked: Vec<GuestDisk> = disks.iter().filter(|disk| !disk.mount.is_empty()).cloned().collect();
    let measured = seam.measure(&asked);
    Some(Plan { disks, measured })
}

/// The guest command's answer: one `kind<TAB>trim<TAB>used` line per disk. Anything else is ignored.
pub fn parse_measured(output: &[u8]) -> Vec<Measured> {
    String::from_utf8_lossy(output).lines().filter_map(|line| {
        let mut fields = line.trim_end().split('\t');
        let (kind, trim, used) = (Kind::parse(fields.next()?)?, fields.next()?, fields.next()?);
        if fields.next().is_some() || !safe_word(trim) {
            return None;
        }
        Some(Measured { kind, trim: trim.to_owned(), used: used.parse().ok() })
    }).collect()
}

/// The disk file the ownership script names, written as hex of its UTF-8 bytes so no console code page can bend it.
pub fn hex_path(text: &str) -> Option<PathBuf> {
    if text.is_empty() || !text.len().is_multiple_of(2) {
        return None;
    }
    let bytes: Option<Vec<u8>> = (0..text.len()).step_by(2)
        .map(|index| u8::from_str_radix(text.get(index..index + 2)?, 16).ok()).collect();
    String::from_utf8(bytes?).ok().map(PathBuf::from)
}

/// The main disk's key: its generation folder's name.
fn app_key(image: &Path) -> String {
    image.parent().and_then(Path::file_name).and_then(|name| name.to_str())
        .filter(|name| safe_word(name) && (name.starts_with("generation-") || name.starts_with("recovery-")))
        .map_or_else(|| "install-root".to_owned(), str::to_owned)
}

/// How one disk's turn ended.
struct Done {
    key: String,
    /// The file's identity, when it was read.
    file: Option<String>,
    outcome: &'static str,
    reason: &'static str,
    text: String,
    before: u64,
    after: u64,
    seconds: u64,
}

fn skip(key: &str, reason: &'static str, text: impl Into<String>, before: u64) -> Done {
    Done { key: key.to_owned(), file: None, outcome: "skipped", reason, text: text.into(), before, after: before,
        seconds: 0 }
}

/// After a clean close, with this launch's window gone. Takes the shrink lock, then calls `release` (which lets the
/// installation go, so a new start can begin and wait for this), then gives each disk its turn: one row each.
pub fn after_close(install_root: &Path, state_root: &Path, plan: &Plan, release: impl FnOnce(),
    seam: &mut dyn ShrinkSeam) {
    let _ = fs::remove_file(state_root.join(CANCEL));
    let lock = Lock::take(state_root);
    release();
    let Some(_lock) = lock else {
        let _ = append_event(state_root, EVENT, "skipped", &[("reason", "lock".to_owned()),
            ("text", "The shrink lock could not be taken; nothing was shrunk.".to_owned())]);
        return;
    };
    let mut state = load(state_root);
    adopt(state_root, &mut state);
    for disk in Kind::ALL.iter().filter_map(|kind| plan.disks.iter().find(|disk| disk.kind == *kind)) {
        let measured = plan.measured.iter().find(|measured| measured.kind == disk.kind);
        let done = one(install_root, state_root, disk, measured, &mut state, seam);
        let now = seam.now_ns();
        let record = state.record(disk.kind, &done.key, done.file.as_deref());
        done.outcome.clone_into(&mut record.outcome);
        done.reason.clone_into(&mut record.reason);
        record.text.clone_from(&done.text);
        record.before = done.before;
        record.after = done.after;
        record.seconds = done.seconds;
        record.at_ns = now;
        let _ = save(state_root, &state);
        let _ = append_event(state_root, EVENT, done.outcome, &[
            ("disk", disk.kind.word().to_owned()),
            ("reason", done.reason.to_owned()),
            ("text", done.text),
            ("size_before", done.before.to_string()),
            ("size_after", done.after.to_string()),
            ("seconds", done.seconds.to_string()),
            ("used", measured.and_then(|measured| measured.used).map_or_else(|| "-".to_owned(), |used| used.to_string())),
            ("trim", measured.map_or_else(|| "not-run".to_owned(), |measured| measured.trim.clone())),
        ]);
    }
    // Open only from a disk's first copy or compaction to here: an idle close never shows it.
    seam.hide();
    write_status(state_root, &state, seam.now_ns());
}

fn one(install_root: &Path, state_root: &Path, disk: &GuestDisk, measured: Option<&Measured>, state: &mut State,
    seam: &mut dyn ShrinkSeam) -> Done {
    let unknown = if disk.key.is_empty() { "-" } else { disk.key.as_str() };
    if cancel_requested(state_root) {
        return skip(unknown, "cancelled", CANCELLED_TEXT, 0);
    }
    let Some(used) = measured.and_then(|measured| measured.used) else {
        return skip(unknown, "not-measured", "Linux could not report this disk's used space before it stopped \
            (not mounted, a different disk, or no answer); it was not touched.", 0);
    };
    let image = match disk.kind {
        Kind::App => match seam.app_disk() {
            Ok(image) => image,
            Err(why) => return skip(unknown, "not-ours", format!("The main disk was not confirmed as this \
                installation's ({}); it was not touched.", plain(&why)), 0),
        },
        kind => install_root.join("storage").join(format!("{}.vhdx", kind.word())),
    };
    let key = if disk.kind == Kind::App { app_key(&image) } else { disk.key.clone() };
    if managed_child(install_root, &image).is_err() {
        return skip(&key, "not-ours", "The disk file is not inside this installation; it was not touched.", 0);
    }
    let held = match seam.owned(&image) {
        Ok(held) => held,
        Err(word) => return skip(&key, "not-ours", format!("The disk file failed this installation's ownership \
            checks ({word}); it was not touched."), 0),
    };
    let Some(facts) = seam.facts(&image).filter(|facts| safe_word(&facts.id)) else {
        return skip(&key, "size-unreadable", "The disk file's size could not be read; it was not touched.", 0);
    };
    let done = turn(state_root, disk.kind, &image, &key, &facts, used, held, state, seam);
    Done { file: Some(facts.id), ..done }
}

/// A disk's turn once its file is known: the record is trusted only for this very file.
#[allow(clippy::too_many_arguments)]
fn turn(state_root: &Path, kind: Kind, image: &Path, key: &str, facts: &Facts, used: u64, held: Vec<OwnedHandle>,
    state: &mut State, seam: &mut dyn ShrinkSeam) -> Done {
    let before = facts.size;
    let record = state.record(kind, key, Some(&facts.id)).clone();
    let estimate = before.saturating_sub(used).saturating_sub(record.baseline);
    if estimate < FLOOR {
        return skip(key, "nothing-to-give-back", format!("Less than {} could come back (about {}).", gb(FLOOR),
            gb(estimate)), before);
    }
    let copied = kind == Kind::App && !record.shrunk_once;
    if copied && let Err(done) = safety_copy(state_root, image, key, before, state, seam) {
        return *done;
    }
    if cancel_requested(state_root) {
        return skip(key, "cancelled", CANCELLED_TEXT, before);
    }
    // The copy is of the disk as it is compacted: the same file, size and last write as before the copy.
    let stopped = seam.stopped(image).map_err(|refused| if refused == Compacted::Done { Compacted::Failed(0) }
        else { refused });
    match stopped {
        Ok(now) if copied && now != *facts => return skip(key, "changed-during-copy", "The main disk changed while \
            its safety copy was made; it was not shrunk, and the copy is kept until Agent Rocko has started fully \
            once.", before),
        Ok(_) => {}
        Err(refused) => return ended(state_root, kind, image, key, refused, before, used, 0, state, seam),
    }
    state.in_progress = Some(kind);
    if !save(state_root, state) {
        state.in_progress = None;
        return skip(key, "record-failed", "The shrink record could not be written, so the shrink was not started.",
            before);
    }
    let started = seam.now_ns();
    let name = disk_name(kind);
    seam.show(&format!("{name}: shrinking ({})", gb(before)), true, None);
    let compacted = seam.compact(image, &mut |percent| format!("{name}: shrinking, {percent}% done"));
    let seconds = u64::try_from(seam.now_ns().saturating_sub(started) / 1_000_000_000).unwrap_or(u64::MAX);
    state.in_progress = None;
    drop(held);
    ended(state_root, kind, image, key, compacted, before, used, seconds, state, seam)
}

/// The row of a compaction's end, or of the no-sharing open refused just before it.
#[allow(clippy::too_many_arguments)]
fn ended(state_root: &Path, kind: Kind, image: &Path, key: &str, compacted: Compacted, before: u64, used: u64,
    seconds: u64, state: &mut State, seam: &mut dyn ShrinkSeam) -> Done {
    let approve_once = super::options::read(state_root).approve_once;
    match compacted {
        Compacted::Done => {
            let after = seam.size(image).unwrap_or(before);
            // The record `turn` bound to this file just now.
            let record = state.record(kind, key, None);
            // What could not come back now is not counted again: the next close shrinks only after new deletions.
            record.baseline = after.saturating_sub(used);
            record.shrunk_once = true;
            Done { key: key.to_owned(), file: None, outcome: "shrunk", reason: "shrunk", text: format!("Gave back {}.",
                gb(before.saturating_sub(after))), before, after, seconds }
        }
        Compacted::AccessDenied => {
            let text = if approve_once {
                "Windows refused to shrink this disk without administrator rights. Approve once is on, but its \
                    task attaches disks only; no Windows prompt is shown at close."
            } else {
                "Windows refused to shrink this disk without administrator rights; no Windows prompt is shown at \
                    close."
            };
            Done { seconds, ..skip(key, "access-denied", text, before) }
        }
        Compacted::InUse => Done { seconds, ..skip(key, "in-use", "Another program still had the disk file open; \
            it was not touched.", before) },
        Compacted::Failed(code) => Done { key: key.to_owned(), file: None, outcome: "failed", reason: "failed",
            text: format!("Windows could not shrink the disk (error {code}). Windows keeps a VHDX usable through its \
            own log."), before, after: seam.size(image).unwrap_or(before), seconds },
    }
}

/// The main disk's first shrink needs a verified copy beside it, on the same drive. Err: the disk's turn ends here.
fn safety_copy(state_root: &Path, image: &Path, key: &str, size: u64, state: &mut State, seam: &mut dyn ShrinkSeam)
    -> std::result::Result<(), Box<Done>> {
    if let Some(pending) = &state.safety_copy {
        return Err(Box::new(skip(key, "safety-copy-pending", format!("The safety copy {pending} from an earlier shrink is \
            kept until Agent Rocko has started fully once; the main disk is shrunk after that."), size)));
    }
    let folder = state_root.join(SAFETY);
    let folder_ok = fs::create_dir_all(&folder).is_ok()
        && fs::symlink_metadata(&folder).is_ok_and(|meta| meta.is_dir() && !meta.file_type().is_symlink())
        && managed_child(state_root, &folder).is_ok();
    if !folder_ok {
        return Err(Box::new(skip(key, "copy-failed", "The folder for the safety copy could not be made; the main disk was \
            not shrunk.", size)));
    }
    let need = size.saturating_add(COPY_RESERVE);
    let free = seam.free(&folder).unwrap_or(0);
    if free < need {
        return Err(Box::new(skip(key, "no-space-for-safety-copy", format!("The main disk is shrunk only after a safety copy, \
            which needs {} free on its drive ({} free); it was not shrunk.", gb(need), gb(free)), size)));
    }
    let name = format!("ext4-{key}.vhdx");
    let partial = folder.join(format!("{name}.partial"));
    let copy = folder.join(&name);
    // `adopt` made any finished copy the pending one above; whatever else has the name is never written over.
    let taken = || fs::symlink_metadata(&copy).is_ok();
    if taken() {
        return Err(Box::new(skip(key, "copy-failed", "Something already has the safety copy's name; it was left alone and \
            the main disk was not shrunk.", size)));
    }
    let _ = fs::remove_file(&partial);
    let started = seam.now_ns();
    let mut cancelled = || cancel_requested(state_root);
    seam.show(&format!("Main disk: making a safety copy of {}", gb(size)), true, Some(&partial));
    let source_hash = match seam.copy(image, &partial, &mut cancelled) {
        Copied::Done(hash) => hash,
        Copied::Cancelled => {
            let _ = fs::remove_file(&partial);
            return Err(Box::new(skip(key, "cancelled", CANCELLED_TEXT, size)));
        }
        Copied::Failed(why) => {
            let _ = fs::remove_file(&partial);
            return Err(Box::new(skip(key, "copy-failed", format!("The safety copy failed ({}); the main disk was not \
                shrunk.", plain(&why)), size)));
        }
    };
    let complete = seam.size(&partial) == Some(size);
    if complete {
        seam.show("Main disk: checking the safety copy", true, None);
    }
    let verified = complete && seam.hash(&partial, &mut cancelled).as_deref() == Some(source_hash.as_str());
    // Under the shrink lock nothing else writes this folder; the check keeps the rename from replacing a file.
    if !verified || taken() || fs::rename(&partial, &copy).is_err() {
        let _ = fs::remove_file(&partial);
        if cancel_requested(state_root) {
            return Err(Box::new(skip(key, "cancelled", CANCELLED_TEXT, size)));
        }
        return Err(Box::new(skip(key, "copy-verify-failed", "The safety copy did not match the disk; it was removed and the \
            main disk was not shrunk.", size)));
    }
    state.safety_copy = Some(name.clone());
    if !save(state_root, state) {
        state.safety_copy = None;
        let _ = fs::remove_file(&copy);
        return Err(Box::new(skip(key, "record-failed", "The shrink record could not be written; the safety copy was removed \
            and the main disk was not shrunk.", size)));
    }
    let seconds = seam.now_ns().saturating_sub(started) / 1_000_000_000;
    let _ = append_event(state_root, "guardian.shrink.safety-copy", "made", &[("file", name),
        ("bytes", size.to_string()), ("sha256", source_hash), ("seconds", seconds.to_string())]);
    Ok(())
}

#[cfg(test)]
pub mod testing {
    //! For `shrink_tests.rs`: the record's text form.
    pub fn guard_round_trip(raw: &[u8]) -> Option<String> {
        super::parse(raw).map(|state| super::render(&state))
    }
}
