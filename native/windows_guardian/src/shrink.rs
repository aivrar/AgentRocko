//! Giving disk space back to Windows: the space that files deleted inside AR's Linux disks still take in their
//! `.vhdx` files. An option in the app (owner's decision of 2026-11-24), never a prompt. Two ways in:
//! - once: AR asks (`once <disks>[ restart]`) after telling the person how much can come back and how long it takes;
//!   the next clean close shrinks exactly those disks, each when at least `FLOOR` can come back.
//! - automatic (`automatic on`; default off): every clean close considers every disk under `rule`.
//!
//! With neither, a close does nothing here. Otherwise, at the close, while Linux still runs and before the data disks
//! are detached, one guest command trims each chosen disk (`fstrim`, bounded) and reads its used bytes (`df`). After
//! the closing window is gone, the guardian takes `shrink.lock`, lets the installation go (so a new start can begin)
//! and, for each disk the rule allows, waits until Windows has let go of the file, then compacts it with Windows'
//! `CompactVirtualDisk`, unelevated. The main disk gets a verified safety copy before its first shrink. A start that
//! finds `shrink.lock` held asks the shrink to stop at its next step and waits with a progress line: no disk is ever
//! opened by Linux while a shrink runs. Every Windows or Linux call goes through `ShrinkSeam`.
//!
//! Files under `guardian-state`: `shrink.guard` (this module's record, tab text), `shrink.options` (the switch),
//! `shrink.once` (the pending one-time request), `application-source\shrink.request` (AR asks),
//! `application-source\shrink.status` (JSON for the app), `shrink.lock`, `shrink.cancel`, `shrink-safety\` (the
//! safety copy).
use super::model_volume::parse_volume;
use super::startup_status::Status;
use super::{Path, PathBuf, append_event, atomic_write, json_escape, managed_child, read_bounded};
use std::fmt::Write as _;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
use std::os::windows::fs::OpenOptionsExt;
use std::os::windows::io::OwnedHandle;
use std::thread;
use std::time::{Duration, Instant};

const GUARD: &str = "shrink.guard";
const GUARD_HEADER: &str = "AGENT_ROCKO_SHRINK\t3";
const OLD_GUARD_HEADER: &str = "AGENT_ROCKO_SHRINK\t2";
const OPTIONS: &str = "shrink.options";
const OPTIONS_HEADER: &str = "AGENT_ROCKO_SHRINK_OPTIONS\t1";
const ONCE: &str = "shrink.once";
const ONCE_HEADER: &str = "AGENT_ROCKO_SHRINK_ONCE\t1";
pub const REQUEST: &str = "shrink.request";
const TAKEN: &str = "shrink.taken";
pub const STATUS: &str = "shrink.status";
const LOCK: &str = "shrink.lock";
const CANCEL: &str = "shrink.cancel";
const SAFETY: &str = "shrink-safety";
const EVENT: &str = "guardian.shrink";
const MODEL_HEADER: &str = "AGENT_ROCKO_MODEL_VOLUME\t1";
const RUNTIME_HEADER: &str = "AGENT_ROCKO_RUNTIME_VOLUME\t1";
/// The noise floor: less than this to give back is never worth a shrink (both ways in).
pub const FLOOR: u64 = 1 << 30;
/// Automatic mode only (the coordinator's recommendation of 2026-11-24, not the owner's decision): bytes that must
/// come back for every minute the compaction is expected to take. 0 goes back to the flat `FLOOR` alone.
pub const BACK_PER_MINUTE: u64 = 1 << 30;
/// Automatic mode only (same standing): a data disk seen for the first time, or a new file at its path, gets its
/// present slack as its baseline and is not shrunk at that close. false shrinks it at once, like the main disk.
pub const FIRST_SEEN_WAITS: bool = true;
/// Bytes of disk file compacted per second before this installation measured one: the first live shrink
/// (154 GB in 565 s on the owner's drive). Compaction reads the whole file, whatever comes back.
pub const FIRST_SPEED: u64 = 273_000_000;
const FIRST_COPY_SPEED: u64 = 30_000_000;
/// How long a disk's turn waits for Windows to let go of the file after `wsl --terminate`.
pub const RELEASE_WAIT: Duration = Duration::from_mins(3);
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
    /// None: automatic mode. Some: the person's one-time request this close carries out.
    once: Option<Once>,
}

/// A one-time request: these disks at the next clean close, then (with `restart`) Agent Rocko starts again.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Once {
    pub disks: Vec<Kind>,
    pub restart: bool,
}

/// What `rule` says about one disk.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Verdict {
    Shrink,
    /// Automatic mode: a data disk first seen; its present slack becomes its baseline.
    FirstSeen,
    /// Less than `FLOOR` can come back.
    TooLittle,
    /// Automatic mode: less than `BACK_PER_MINUTE` for each expected minute; `needed` bytes would be worth it.
    NotWorthItsTime { seconds: u64, needed: u64 },
}

/// The expected compaction time of a file of `size` bytes, in seconds: compaction reads the whole file. The app uses
/// the same arithmetic (`file_bytes / bytes_per_second` from `shrink.status`).
pub fn expected_seconds(size: u64, speed: u64) -> u64 {
    size / speed.max(1)
}

/// The one rule. `estimate` is what can come back: file size minus used bytes minus the baseline (the same sum the
/// app shows). The person's one-time request uses the flat floor alone; automatic mode adds the first-seen rule and
/// the worth-its-time rule. Back to the flat floor for automatic mode too: `BACK_PER_MINUTE = 0` and
/// `FIRST_SEEN_WAITS = false` above.
pub fn rule(automatic: bool, kind: Kind, first_seen: bool, size: u64, estimate: u64, speed: u64) -> Verdict {
    if automatic && FIRST_SEEN_WAITS && first_seen && kind != Kind::App {
        return Verdict::FirstSeen;
    }
    if estimate < FLOOR {
        return Verdict::TooLittle;
    }
    let needed = u64::try_from(u128::from(size) * u128::from(BACK_PER_MINUTE) / (u128::from(speed.max(1)) * 60))
        .unwrap_or(u64::MAX).min(size.div_ceil(2));
    if automatic && estimate < needed {
        return Verdict::NotWorthItsTime { seconds: expected_seconds(size, speed), needed };
    }
    Verdict::Shrink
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
    fn stopped_reason(&self) -> Option<&str> { None }
    /// Trims each disk in Linux (bounded) and reads its used bytes. Missing rows mean "not measured".
    fn measure(&mut self, disks: &[GuestDisk]) -> Vec<Measured>;
    /// The main disk file of this installation's own registration, checked by the ownership rule just now.
    fn app_disk(&mut self, limit: Option<Duration>) -> io::Result<PathBuf>;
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
    fn monotonic(&self) -> Instant { Instant::now() }
    /// Waits this long (the stand-in only moves its clock).
    fn pause(&mut self, time: Duration);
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
    speed: Option<u64>,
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
        Self { kind, key: key.to_owned(), file: file.unwrap_or("-").to_owned(), baseline: 0, shrunk_once: false, speed: None, outcome: "none".to_owned(),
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
    /// Name reserved before copying; a crash can leave either the partial or the published file.
    pending_copy: Option<String>,
    /// Version 2 kept one installation-wide rate even when its disk's last result was overwritten by a skip.
    legacy_speed: Option<u64>,
    recent_speed: Option<u64>,
    copy_speed: Option<u64>,
    /// Each disk file's size on Windows when last looked at (a ready or a shrink), for the app's offer.
    files: Vec<(Kind, u64)>,
}

impl State {
    fn slowest_speed(&self) -> u64 {
        self.records.iter().filter_map(|record| record.speed).chain(self.legacy_speed).min().unwrap_or(FIRST_SPEED)
    }

    /// The record of `kind`; a different key, or a different file (`file`: None when it was not read), is a
    /// different disk, which starts afresh. A skip before identification ("-") preserves the last known disk.
    fn record(&mut self, kind: Kind, key: &str, file: Option<&str>) -> &mut Record {
        let index = if let Some(index) = self.records.iter().position(|record| record.kind == kind) {
            let record = &self.records[index];
            if (key != "-" && record.key != key) || file.is_some_and(|file| record.file != file) {
                self.records[index] = Record::new(kind, key, file);
            }
            index
        } else {
            self.records.push(Record::new(kind, key, file));
            self.records.len() - 1
        };
        &mut self.records[index]
    }

    /// No record of this very disk and file yet (a record whose file was never read, `-`, counts as none).
    fn first_seen(&self, kind: Kind, key: &str, file: &str) -> bool {
        !self.records.iter().any(|record| record.kind == kind && record.key == key && record.file == file)
    }

    fn file_bytes(&mut self, kind: Kind, bytes: u64) {
        self.files.retain(|(known, _)| *known != kind);
        self.files.push((kind, bytes));
        self.files.sort_by_key(|(kind, _)| Kind::ALL.iter().position(|each| each == kind));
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
            if let Some(speed) = record.speed {
                let _ = writeln!(text, "disk_speed\t{}\t{speed}", kind.word());
            }
        }
    }
    if let Some(kind) = state.in_progress {
        let _ = writeln!(text, "in_progress\t{}", kind.word());
    }
    if let Some(name) = &state.safety_copy {
        let _ = writeln!(text, "safety_copy\t{name}");
    }
    if let Some(name) = &state.pending_copy {
        let _ = writeln!(text, "pending_copy\t{name}");
    }
    if let Some(speed) = state.legacy_speed {
        let _ = writeln!(text, "speed\t{speed}");
    }
    if let Some(speed) = state.recent_speed {
        let _ = writeln!(text, "recent_speed\t{speed}");
    }
    if let Some(speed) = state.copy_speed {
        let _ = writeln!(text, "copy_speed\t{speed}");
    }
    for (kind, bytes) in &state.files {
        let _ = writeln!(text, "file_bytes\t{}\t{bytes}", kind.word());
    }
    text
}

fn parse(raw: &[u8]) -> Option<State> {
    let text = std::str::from_utf8(raw).ok()?.strip_suffix('\n')?;
    let mut lines = text.split('\n');
    let header = lines.next()?;
    if !matches!(header, GUARD_HEADER | OLD_GUARD_HEADER) {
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
                    speed: None,
                    outcome: (*outcome).to_owned(), reason: (*reason).to_owned(), before: before.parse().ok()?,
                    after: after.parse().ok()?, seconds: seconds.parse().ok()?, at_ns: at.parse().ok()?,
                    text: (*text).to_owned() });
            }
            ["in_progress", kind] if state.in_progress.is_none() => state.in_progress = Some(Kind::parse(kind)?),
            [phase @ ("safety_copy" | "pending_copy"), name] if state.safety_copy.is_none() && state.pending_copy.is_none()
                && ((*phase == "safety_copy" && safe_word(name)) || name.strip_prefix("ext4-")
                    .and_then(|rest| rest.strip_suffix(".vhdx")).is_some_and(safe_word)) => {
                if *phase == "safety_copy" { state.safety_copy = Some((*name).to_owned()); }
                else { state.pending_copy = Some((*name).to_owned()); }
            }
            ["speed", speed] if state.legacy_speed.is_none() => state.legacy_speed = Some(speed.parse().ok().filter(|&s| s > 0)?),
            ["recent_speed", speed] if state.recent_speed.is_none() => state.recent_speed = Some(speed.parse().ok().filter(|&s| s > 0)?),
            ["copy_speed", speed] if state.copy_speed.is_none() => state.copy_speed = Some(speed.parse().ok().filter(|&s| s > 0)?),
            ["disk_speed", kind, speed] => {
                let kind = Kind::parse(kind)?;
                let record = state.records.iter_mut().find(|record| record.kind == kind && record.speed.is_none())?;
                record.speed = Some(speed.parse().ok().filter(|&s| s > 0)?);
            }
            ["file_bytes", kind, bytes] => {
                let kind = Kind::parse(kind)?;
                if state.files.iter().any(|(known, _)| *known == kind) {
                    return None;
                }
                state.files.push((kind, bytes.parse().ok()?));
            }
            _ => return None,
        }
    }
    if header == OLD_GUARD_HEADER {
        state.recent_speed = state.legacy_speed;
        for record in &mut state.records {
            if record.outcome == "shrunk" {
                record.speed = record.before.checked_div(record.seconds).map(|speed| speed.max(1));
                if record.speed == state.legacy_speed {
                    state.legacy_speed = None;
                }
            }
        }
    }
    // Earlier guards without an explicit recent rate can still identify a last successful compaction.
    if state.recent_speed.is_none() {
        let mut rates = state.records.iter().filter_map(|r| r.speed);
        let only_rate = rates.next().filter(|rate| rates.all(|other| other == *rate));
        state.recent_speed = state.records.iter().filter(|r| r.outcome == "shrunk" && r.speed.is_some())
            .max_by_key(|r| r.at_ns).and_then(|r| r.speed).or(state.legacy_speed).or(only_rate);
    }
    Some(state)
}

/// A missing or damaged record is an empty one: no disk counts as shrunk before, so the main disk gets a new
/// safety copy first. That is the careful side.
fn load(state_root: &Path) -> State {
    read_bounded(&state_root.join(GUARD), 64 * 1024).ok().and_then(|raw| parse(&raw)).unwrap_or_default()
}

fn save(state_root: &Path, state: &State) -> bool {
    replace_record(state_root, GUARD, &render(state)).is_ok()
}

/// "12.3 GB" in decimal gigabytes, as the guardian's progress lines count them.
fn gb(bytes: u64) -> String {
    format!("{}.{} GB", bytes / 1_000_000_000, (bytes % 1_000_000_000) / 100_000_000)
}

/// The switch. Default off (owner's decision of 2026-11-24): only a file saying `automatic on` turns it on.
pub fn automatic(state_root: &Path) -> bool {
    read_bounded(&state_root.join(OPTIONS), 128).is_ok_and(|raw| raw == options_text(true).as_bytes())
}

fn options_text(on: bool) -> String {
    format!("{OPTIONS_HEADER}\nautomatic\t{}\n", if on { "on" } else { "off" })
}

/// `once <disks>` or `once <disks> restart`: `<disks>` a comma list of `app`, `runtimes`, `models`, none twice.
pub fn parse_once(line: &str) -> Option<Once> {
    let mut words = line.split(' ');
    let (word, disks, restart, extra) = (words.next()?, words.next()?, words.next(), words.next());
    if word != "once" || extra.is_some() || !matches!(restart, None | Some("restart")) {
        return None;
    }
    let mut kinds = Vec::new();
    for disk in disks.split(',') {
        let kind = Kind::parse(disk)?;
        if kinds.contains(&kind) {
            return None;
        }
        kinds.push(kind);
    }
    Some(Once { disks: kinds, restart: restart.is_some() })
}

fn once_text(once: &Once) -> String {
    let disks: Vec<&str> = once.disks.iter().map(|kind| kind.word()).collect();
    format!("{ONCE_HEADER}\nonce {}{}\n", disks.join(","), if once.restart { " restart" } else { "" })
}

/// The pending one-time request (`guardian-state\shrink.once`); a damaged file is none.
pub fn pending_once(state_root: &Path) -> Option<Once> {
    let raw = read_bounded(&state_root.join(ONCE), 256).ok()?;
    let text = std::str::from_utf8(&raw).ok()?;
    let line = text.strip_prefix(ONCE_HEADER)?.strip_prefix('\n')?.strip_suffix('\n')?;
    parse_once(line).filter(|once| once_text(once) == text)
}

fn clear_once(state_root: &Path) -> bool {
    match fs::remove_file(state_root.join(ONCE)) {
        Ok(()) => true,
        Err(error) => error.kind() == std::io::ErrorKind::NotFound,
    }
}

fn save_once(state_root: &Path, once: &Once) -> super::Result<()> {
    replace_record(state_root, ONCE, &once_text(once))
}

/// Flush the new record before replacing the old one in a single rename. In particular, a crash during
/// pending-to-made must leave one of those two records at the guard path.
fn replace_record(state_root: &Path, name: &str, text: &str) -> super::Result<()> {
    if fs::symlink_metadata(state_root)?.file_type().is_symlink() {
        return Err(super::fail("state parent cannot be a link"));
    }
    let temporary = state_root.join(format!(".{name}.{}.tmp", super::now_ns()?));
    let mut file = File::create_new(&temporary)?;
    let written = file.write_all(text.as_bytes()).and_then(|()| file.sync_all());
    drop(file);
    let result = written.and_then(|()| fs::rename(&temporary, state_root.join(name)));
    if result.is_err() {
        let _ = fs::remove_file(temporary);
    }
    Ok(result?)
}

/// Takes AR's request (`application-source\shrink.request`), as `options.request` is taken: by rename. One line:
/// `automatic on`, `automatic off` (either also clears a pending one-time request), `once <disks>[ restart]`
/// (replaces any pending one) or `once none` (clears it). No Windows question belongs to it, so a request an earlier
/// launch left is honoured too. One row; then `shrink.status`. True when a request was there.
pub fn poll(state_root: &Path) -> bool {
    let folder = state_root.join("application-source");
    let request = folder.join(REQUEST);
    let taken = folder.join(TAKEN);
    match fs::symlink_metadata(&request) {
        Ok(meta) if meta.is_file() => {
            // Atomically replace an older claim, if present.
            if fs::rename(&request, &taken).is_err() { return false; }
        }
        Err(error) if error.kind() == io::ErrorKind::NotFound => {}
        _ => return false,
    }
    let Ok(meta) = fs::symlink_metadata(&taken) else { return false };
    if !meta.is_file() { return false; }
    let raw = if meta.len() > 128 { Vec::new() } else {
        let Ok(raw) = read_bounded(&taken, 128) else { return true };
        raw
    };
    let line = std::str::from_utf8(&raw).ok().and_then(|text| text.strip_suffix('\n'))
        .filter(|line| !line.contains(['\n', '\r'])).unwrap_or_default();
    let mut details = vec![("source", "settings".to_owned())];
    let outcome = match line {
        "automatic on" | "automatic off" => {
            let on = line == "automatic on";
            if atomic_write(&state_root.join(OPTIONS), options_text(on).as_bytes()).is_ok() && clear_once(state_root) {
                if on { "on" } else { "off" }
            } else {
                "failed"
            }
        }
        "once none" => if clear_once(state_root) { "once-cleared" } else { "failed" },
        line => parse_once(line).map_or("invalid", |once| {
            details.push(("request", line.to_owned()));
            if save_once(state_root, &once).is_ok() { "once" } else { "failed" }
        }),
    };
    if outcome != "failed" {
        let _ = fs::remove_file(&taken);
    }
    let _ = append_event(state_root, "guardian.shrink.options", outcome, &details);
    write_status(state_root, &load(state_root), super::now_ns().unwrap_or_default());
    true
}

/// Schema 3 keeps the schema-2 fields. For each disk, use its own rate or the installation's slowest rate,
/// adding file bytes / copy rate when its first shrink still needs a verified safety copy.
fn write_status(state_root: &Path, state: &State, now: u128) {
    let disks: Vec<String> = Kind::ALL.iter().filter_map(|kind| {
        let record = state.records.iter().find(|record| record.kind == *kind);
        let bytes = state.files.iter().find(|(known, _)| known == kind).map(|(_, bytes)| *bytes);
        if record.is_none() && bytes.is_none() {
            return None;
        }
        let empty = Record::new(*kind, "-", None);
        let record = record.unwrap_or(&empty);
        Some(format!("{{\"disk\":\"{}\",\"file_bytes\":{},\"baseline\":{},\"outcome\":\"{}\",\"reason\":\"{}\",\
            \"text\":\"{}\",\"size_before\":{},\"size_after\":{},\"seconds\":{},\"at_ns\":\"{}\",\"shrunk_once\":{},\
            \"bytes_per_second\":{},\"needs_safety_copy\":{}}}",
            kind.word(), bytes.map_or_else(|| "null".to_owned(), |bytes| bytes.to_string()), record.baseline,
            record.outcome, record.reason, json_escape(&record.text), record.before, record.after, record.seconds,
            record.at_ns, record.shrunk_once, record.speed.map_or_else(|| "null".to_owned(), |s| s.to_string()),
            *kind == Kind::App && !record.shrunk_once))
    }).collect();
    let quoted = |value: Option<&str>| value.map_or_else(|| "null".to_owned(), |value| format!("\"{}\"", json_escape(value)));
    let once = pending_once(state_root).map_or_else(|| "null".to_owned(), |once| {
        let disks: Vec<String> = once.disks.iter().map(|kind| format!("\"{}\"", kind.word())).collect();
        format!("{{\"disks\":[{}],\"restart\":{}}}", disks.join(","), once.restart)
    });
    let text = format!("{{\"schema_version\":3,\"automatic\":\"{}\",\"bytes_per_second\":{},\"copy_bytes_per_second\":{},\"pending_once\":{once},\
        \"disks\":[{}],\"in_progress\":{},\"safety_copy\":{},\"written_at_ns\":\"{now}\"}}\n",
        if automatic(state_root) { "on" } else { "off" }, state.slowest_speed(), state.copy_speed.unwrap_or(FIRST_COPY_SPEED), disks.join(","),
        quoted(state.in_progress.map(Kind::word)), quoted(state.safety_copy.as_deref()));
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
#[cfg(test)]
pub fn busy(state_root: &Path) -> bool {
    lock_held(state_root).unwrap_or(false)
}

fn cancel_requested(state_root: &Path) -> bool {
    state_root.join(CANCEL).exists()
}

/// Called at every start that owns the installation, before anything touches a disk. A shrink the last close still
/// runs is asked to stop at its next step; the start waits, with a progress line when it has a window, until the
/// shrink has let its disk go. Then an interrupted shrink is recorded and AR's request is taken.
pub fn before_start(state_root: &Path, windowed: bool) -> super::Result<()> {
    wait_for_shrink(state_root, windowed, Duration::from_millis(500))?;
    recover(state_root);
    poll(state_root);
    Ok(())
}

/// True when it waited.
pub fn wait_for_shrink(state_root: &Path, windowed: bool, pause: Duration) -> super::Result<bool> {
    let root = state_root.to_owned();
    if !super::helper::read_disk("Checking for a disk shrink", move || lock_held(&root))? { return Ok(false); }
    let started = Instant::now();
    let _ = append_event(state_root, "guardian.shrink.wait", "waiting", &[]);
    let status = if windowed { Status::show("Starting Agent Rocko", WAIT_TEXT) } else { None };
    if cfg!(test) { await_release(state_root, pause)?; }
    else {
        let result = super::helper::status(std::process::Command::new(std::env::current_exe()?).arg("--guardian-wait-shrink"),
            "Freeing disk space", &[&state_root.join("shrink.progress")])?;
        if !result.success() { return Err(super::fail("Windows could not confirm that the shrink released the disk")); }
    }
    drop(status);
    let _ = fs::remove_file(state_root.join(CANCEL));
    let _ = append_event(state_root, "guardian.shrink.wait", "waited",
        &[("seconds", started.elapsed().as_secs().to_string())]);
    Ok(true)
}

fn lock_held(state: &Path) -> std::io::Result<bool> {
    match open_lock(state) {
        Ok(_) => Ok(false),
        Err(e) if e.raw_os_error() == Some(32) => Ok(true),
        Err(e) => Err(e),
    }
}

pub fn await_release(state: &Path, pause: Duration) -> std::io::Result<()> {
    std::fs::write(state.join(CANCEL), b"start\n")?;
    while lock_held(state)? { thread::sleep(pause); }
    Ok(())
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

fn remove_recorded_copy(state_root: &Path, name: &str, pending: bool) -> bool {
    let folder = state_root.join(SAFETY);
    let remove = |path: &Path| match fs::symlink_metadata(path) {
        Ok(meta) if meta.is_file() && !folder.is_symlink() && managed_child(state_root, &folder).is_ok() =>
            fs::remove_file(path).is_ok(),
        Ok(_) => false,
        Err(error) => error.kind() == io::ErrorKind::NotFound,
    };
    let removed = (!pending || remove(&folder.join(format!("{name}.partial")))) && remove(&folder.join(name));
    let _ = append_event(state_root, "guardian.shrink.safety-copy", if removed { "removed" } else { "remove-failed" },
        &[("file", name.to_owned())]);
    removed
}

fn discard_pending_copy(state_root: &Path, state: &mut State) -> bool {
    if let Some(name) = &state.pending_copy && !remove_recorded_copy(state_root, name, true) {
        return false;
    }
    state.pending_copy = None;
    true
}

/// At the start's ready: the safety copy has done its job, since the shrunk disk just carried a whole start. Also the
/// size of each disk file now, for the app's offer: `shrink.status` is written here at every ready. Returns the owned
/// disk paths so the supervisor loop can refresh `file_bytes` when a VHDX grows mid-session.
pub fn after_ready(install_root: &Path, state_root: &Path, seam: &mut dyn ShrinkSeam) -> Vec<(Kind, PathBuf)> {
    let mut state = load(state_root);
    let mut tracked = Vec::new();
    discard_pending_copy(state_root, &mut state);
    if let Some(name) = &state.safety_copy && remove_recorded_copy(state_root, name, false) {
        state.safety_copy = None;
    }
    for kind in Kind::ALL {
        let image = match kind {
            Kind::App => match seam.app_disk(Some(Duration::from_secs(20))) {
                Err(error) if error.kind() == io::ErrorKind::TimedOut => {
                    let _ = append_event(state_root, "guardian.shrink.ready", "timed-out",
                        &[("text", "Ownership check timed out after 20 seconds; disk sizes were not refreshed.".to_owned())]);
                    break;
                }
                result => result.ok().filter(|image| managed_child(install_root, image).is_ok()),
            },
            kind => Some(data_disk(install_root, kind)),
        };
        if let Some(image) = image {
            if let Some(bytes) = seam.size(&image) {
                if let Some(facts) = seam.facts(&image) {
                    state.records.retain(|record| record.kind != kind || (record.file == facts.id
                        && (kind != Kind::App || record.key == app_key(&image))));
                }
                state.file_bytes(kind, bytes);
            }
            tracked.push((kind, image));
        }
    }
    let _ = save(state_root, &state);
    write_status(state_root, &state, seam.now_ns());
    tracked
}

/// Refreshes recorded `file_bytes` for the already-known disks during a running session so mid-session VHDX growth and
/// subsequent deletes update `shrink.status` without restarting Agent Rocko. Rewrites `shrink.guard` and
/// `shrink.status` only when at least one disk's file size changed.
pub fn refresh_sizes(state_root: &Path, disks: &[(Kind, PathBuf)], now: u128) -> bool {
    if disks.is_empty() {
        return false;
    }
    let mut state = load(state_root);
    let mut changed = false;
    for (kind, path) in disks {
        let Some(bytes) = fs::symlink_metadata(path).ok().filter(fs::Metadata::is_file).map(|meta| meta.len()) else {
            continue;
        };
        let known = state.files.iter().find(|(known_kind, _)| known_kind == kind).map(|(_, existing)| *existing);
        if known != Some(bytes) {
            state.file_bytes(*kind, bytes);
            changed = true;
        }
    }
    if !changed {
        return false;
    }
    let _ = save(state_root, &state);
    write_status(state_root, &state, now);
    true
}

fn data_disk(install_root: &Path, kind: Kind) -> PathBuf {
    install_root.join("storage").join(format!("{}.vhdx", kind.word()))
}

/// At a clean close, before the data disks are detached: takes AR's last request. With a one-time request pending,
/// has Linux trim and measure exactly its disks; otherwise, when the switch is on, every disk this installation owns.
/// None, with nothing asked of Linux, when neither: the close stays as quick as without this module.
pub fn measure(install_root: &Path, state_root: &Path, seam: &mut dyn ShrinkSeam) -> Option<Plan> {
    poll(state_root);
    // A claim we could not save or acknowledge must finish before a close can consume its result.
    if state_root.join("application-source").join(TAKEN).try_exists().unwrap_or(true) {
        return None;
    }
    let once = pending_once(state_root);
    if once.is_none() && !automatic(state_root) {
        return None;
    }
    let wanted = |kind: Kind| once.as_ref().is_none_or(|once| once.disks.contains(&kind));
    let mut disks = Vec::new();
    if wanted(Kind::App) {
        disks.push(GuestDisk { kind: Kind::App, mount: "/".to_owned(), uuid: None, key: String::new() });
    }
    for (kind, header) in [(Kind::Runtimes, RUNTIME_HEADER), (Kind::Models, MODEL_HEADER)] {
        let guard = install_root.join("storage").join(format!("{}.guard", kind.word()));
        if !wanted(kind) || (!guard.exists() && !guard.is_symlink()) {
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
    let measured = if asked.is_empty() { Vec::new() } else { seam.measure(&asked) };
    Some(Plan { disks, measured, once })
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
/// installation go, so a new start can begin and wait for this), then gives each disk its turn: one row each. A
/// one-time request keeps only unfinished disks. True authorizes the caller to restart after shrinking a disk or finishing the request.
pub fn after_close(install_root: &Path, state_root: &Path, plan: &Plan, release: impl FnOnce(),
    seam: &mut dyn ShrinkSeam) -> bool {
    let _ = fs::remove_file(state_root.join(CANCEL));
    let lock = Lock::take(state_root);
    release();
    let Some(_lock) = lock else {
        let _ = append_event(state_root, EVENT, "skipped", &[("reason", "lock".to_owned()),
            ("text", "The shrink lock could not be taken; nothing was shrunk.".to_owned())]);
        return false;
    };
    let mut state = load(state_root);
    let mut remaining = plan.once.clone();
    let mut shrunk = false;
    let mut saved = true;
    for disk in Kind::ALL.iter().filter_map(|kind| plan.disks.iter().find(|disk| disk.kind == *kind)) {
        let measured = plan.measured.iter().find(|measured| measured.kind == disk.kind);
        let done = one(install_root, state_root, disk, measured, plan.once.is_none(), &mut state, seam);
        if seam.stopped_reason().is_some() { return false; }
        let now = seam.now_ns();
        if done.file.is_some() {
            state.file_bytes(disk.kind, done.after);
        }
        let record = state.record(disk.kind, &done.key, done.file.as_deref());
        done.outcome.clone_into(&mut record.outcome);
        done.reason.clone_into(&mut record.reason);
        record.text.clone_from(&done.text);
        record.before = done.before;
        record.after = done.after;
        record.seconds = done.seconds;
        record.at_ns = now;
        let _ = save(state_root, &state);
        shrunk |= done.outcome == "shrunk";
        if let Some(once) = &mut remaining
            && matches!(done.reason, "shrunk" | "nothing-to-give-back" | "not-ours") {
            once.disks.retain(|kind| *kind != disk.kind);
            saved &= if once.disks.is_empty() { clear_once(state_root) } else { save_once(state_root, once).is_ok() };
        }
        let _ = append_event(state_root, EVENT, done.outcome, &[
            ("disk", disk.kind.word().to_owned()),
            ("mode", if plan.once.is_some() { "once" } else { "automatic" }.to_owned()),
            ("reason", done.reason.to_owned()),
            ("text", done.text),
            ("size_before", done.before.to_string()),
            ("size_after", done.after.to_string()),
            ("seconds", done.seconds.to_string()),
            ("used", measured.and_then(|measured| measured.used).map_or_else(|| "-".to_owned(), |used| used.to_string())),
            ("trim", measured.map_or_else(|| "not-run".to_owned(), |measured| measured.trim.clone())),
        ]);
    }
    // Open only from a disk's first wait, copy or compaction to here: an idle close never shows it.
    seam.hide();
    // Asked while the lock is still held: a start that comes later finds the lock and waits; it is never doubled.
    let mut restart = false;
    if let Some(mut once) = remaining {
        if saved && once.restart && (shrunk || once.disks.is_empty()) && !cancel_requested(state_root) {
            once.restart = false;
            saved = once.disks.is_empty() || save_once(state_root, &once).is_ok();
            restart = saved;
        }
        let outcome = if !saved { "failed" } else if once.disks.is_empty() { "once-done" } else { "once-pending" };
        let _ = append_event(state_root, "guardian.shrink.options", outcome,
            &[("source", "close".to_owned()), ("restart", restart.to_string())]);
    }
    write_status(state_root, &state, seam.now_ns());
    restart
}

#[allow(clippy::too_many_arguments)]
fn one(install_root: &Path, state_root: &Path, disk: &GuestDisk, measured: Option<&Measured>, automatic: bool,
    state: &mut State, seam: &mut dyn ShrinkSeam) -> Done {
    let unknown = if disk.key.is_empty() { "-" } else { disk.key.as_str() };
    if cancel_requested(state_root) {
        return skip(unknown, "cancelled", CANCELLED_TEXT, 0);
    }
    let Some(used) = measured.and_then(|measured| measured.used) else {
        return skip(unknown, "not-measured", "Linux could not report this disk's used space before it stopped \
            (not mounted, a different disk, or no answer); it was not touched.", 0);
    };
    let image = match disk.kind {
        Kind::App => match seam.app_disk(None) {
            Ok(image) => image,
            Err(why) => return skip(unknown, "not-ours", format!("The main disk was not confirmed as this \
                installation's ({}); it was not touched.", plain(&why.to_string())), 0),
        },
        kind => data_disk(install_root, kind),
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
    let done = turn(state_root, disk.kind, &image, &key, &facts, used, held, automatic, state, seam);
    Done { file: Some(facts.id), ..done }
}

/// "about 9 minutes".
fn minutes(seconds: u64) -> String {
    match seconds.saturating_add(30) / 60 {
        0 | 1 => "about 1 minute".to_owned(),
        minutes => format!("about {minutes} minutes"),
    }
}

enum Released {
    Free(Facts),
    Cancelled,
    Refused(Compacted),
}

/// Windows lets go of a disk file some time after `wsl --terminate`, not at once (seconds to minutes in the first
/// live run). The no-sharing open is tried about once a second for up to `RELEASE_WAIT`, ending at once when a start
/// asks the shrink to stop. Its facts come from that open.
fn released(state_root: &Path, image: &Path, name: &str, seam: &mut dyn ShrinkSeam) -> Released {
    let deadline = seam.monotonic() + RELEASE_WAIT;
    let mut shown = false;
    loop {
        match seam.stopped(image) {
            Ok(facts) => return Released::Free(facts),
            Err(Compacted::InUse) => {}
            Err(Compacted::Done) => return Released::Refused(Compacted::Failed(0)),
            Err(refused) => return Released::Refused(refused),
        }
        if cancel_requested(state_root) {
            return Released::Cancelled;
        }
        if seam.monotonic() >= deadline {
            return Released::Refused(Compacted::InUse);
        }
        if !shown {
            shown = true;
            seam.show(&format!("{name}: waiting for Windows to let go of the disk"), true, None);
        }
        seam.pause(Duration::from_secs(1));
    }
}

/// A disk's turn once its file is known: the record is trusted only for this very file.
#[allow(clippy::too_many_arguments)]
fn turn(state_root: &Path, kind: Kind, image: &Path, key: &str, facts: &Facts, used: u64, held: Vec<OwnedHandle>,
    automatic: bool, state: &mut State, seam: &mut dyn ShrinkSeam) -> Done {
    let size = facts.size;
    let first_seen = state.first_seen(kind, key, &facts.id);
    let record = state.record(kind, key, Some(&facts.id)).clone();
    let slack = size.saturating_sub(used);
    // The app's "can come back": file bytes - used - baseline.
    let estimate = slack.saturating_sub(record.baseline);
    match rule(automatic, kind, first_seen, size, estimate, record.speed.or(state.recent_speed).unwrap_or(FIRST_SPEED)) {
        Verdict::Shrink => {}
        Verdict::FirstSeen => {
            state.record(kind, key, Some(&facts.id)).baseline = slack;
            return skip(key, "first-seen", format!("First look at this disk: the {} it could give back now is its \
                starting point. It is shrunk when later deletions make that worth its time.", gb(slack)), size);
        }
        Verdict::TooLittle => return skip(key, "nothing-to-give-back", format!("Less than {} could come back \
            (about {}).", gb(FLOOR), gb(estimate)), size),
        Verdict::NotWorthItsTime { seconds, needed } => return skip(key, "not-worth-its-time", format!("About {} \
            could come back, but shrinking this {} disk takes {}; it is shrunk when at least {} can come back.",
            gb(estimate), gb(size), minutes(seconds), gb(needed)), size),
    }
    let name = disk_name(kind);
    // Nothing reads or copies the file before Windows has let go of it.
    let facts = match released(state_root, image, name, seam) {
        Released::Free(now) if now.id == facts.id => now,
        Released::Free(_) => return skip(key, "changed", "The disk file was replaced while the shrink waited for it; \
            it was not touched.", size),
        Released::Cancelled => return skip(key, "cancelled", CANCELLED_TEXT, size),
        Released::Refused(refused) => return ended(state_root, kind, image, key, refused, size, used, Duration::ZERO, state, seam),
    };
    let before = facts.size;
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
        Ok(now) if copied && now != facts => return skip(key, "changed-during-copy", "The main disk changed while \
            its safety copy was made; it was not shrunk, and the copy is kept until Agent Rocko has started fully \
            once.", before),
        Ok(_) => {}
        Err(refused) => return ended(state_root, kind, image, key, refused, before, used, Duration::ZERO, state, seam),
    }
    state.in_progress = Some(kind);
    if !save(state_root, state) {
        state.in_progress = None;
        return skip(key, "record-failed", "The shrink record could not be written, so the shrink was not started.",
            before);
    }
    seam.show(&format!("{name}: shrinking ({})", gb(before)), true, None);
    let started = seam.monotonic();
    let compacted = seam.compact(image, &mut |percent| if percent >= 100 { format!("{name}: finishing") }
        else { format!("{name}: shrinking, {percent}% done") });
    if let Some(reason) = seam.stopped_reason() { return skip(key, "stopped", reason, before); }
    let elapsed = seam.monotonic().saturating_duration_since(started);
    state.in_progress = None;
    drop(held);
    ended(state_root, kind, image, key, compacted, before, used, elapsed, state, seam)
}

fn measured_speed(bytes: u64, elapsed: Duration) -> Option<u64> {
    (u128::from(bytes) * 1_000_000_000).checked_div(elapsed.as_nanos())
        .map(|rate| u64::try_from(rate).unwrap_or(u64::MAX).max(1))
}

/// The row of a compaction's end, or of the no-sharing open refused just before it.
#[allow(clippy::too_many_arguments)]
fn ended(state_root: &Path, kind: Kind, image: &Path, key: &str, compacted: Compacted, before: u64, used: u64,
    elapsed: Duration, state: &mut State, seam: &mut dyn ShrinkSeam) -> Done {
    let seconds = elapsed.as_secs();
    let approve_once = super::options::read(state_root).approve_once;
    match compacted {
        Compacted::Done => {
            let after = seam.size(image).unwrap_or(before);
            // The record `turn` bound to this file just now.
            let record = state.record(kind, key, None);
            // What could not come back now is not counted again: the next close shrinks only after new deletions.
            record.baseline = after.saturating_sub(used);
            record.shrunk_once = true;
            // Bytes of file per second, for the next expected time (compaction reads the whole file).
            if let Some(speed) = measured_speed(before, elapsed) {
                record.speed = Some(speed);
                state.recent_speed = Some(speed);
                if state.records.iter().all(|disk| !disk.shrunk_once || disk.speed.is_some()) {
                    state.legacy_speed = None;
                }
            }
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
        Compacted::InUse => Done { seconds, ..skip(key, "in-use", "Windows or another program still had the disk \
            file open (waited up to 3 minutes after Linux stopped); it was not touched.", before) },
        Compacted::Failed(code) => Done { key: key.to_owned(), file: None, outcome: "failed", reason: "failed",
            text: format!("Windows could not shrink the disk (error {code}). Windows keeps a VHDX usable through its \
            own log."), before, after: seam.size(image).unwrap_or(before), seconds },
    }
}

/// The main disk's first shrink needs a verified copy beside it, on the same drive. Err: the disk's turn ends here.
fn safety_copy(state_root: &Path, image: &Path, key: &str, size: u64, state: &mut State, seam: &mut dyn ShrinkSeam)
    -> std::result::Result<(), Box<Done>> {
    if !discard_pending_copy(state_root, state) {
        return Err(Box::new(skip(key, "copy-failed", "The unfinished safety copy could not be removed; the main disk was not shrunk.", size)));
    }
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
    if !matches!(fs::symlink_metadata(&copy), Err(error) if error.kind() == io::ErrorKind::NotFound) {
        return Err(Box::new(skip(key, "copy-failed", "The safety copy's name could not be confirmed free; it was left alone and \
            the main disk was not shrunk.", size)));
    }
    state.pending_copy = Some(name.clone());
    if !save(state_root, state) {
        state.pending_copy = None;
        return Err(Box::new(skip(key, "record-failed", "The safety copy's name could not be recorded; the copy and shrink were not started.", size)));
    }
    let _ = fs::remove_file(&partial);
    let mut cancelled = || cancel_requested(state_root);
    seam.show(&format!("Main disk: making a safety copy of {}", gb(size)), true, Some(&partial));
    let started = seam.monotonic();
    let copied = seam.copy(image, &partial, &mut cancelled);
    if let Some(reason) = seam.stopped_reason() { return Err(Box::new(skip(key, "stopped", reason, size))); }
    // The durable guard stays pending until publication succeeds or this attempt returns a failure to after_close.
    state.pending_copy = None;
    let source_hash = match copied {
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
    if let Some(reason) = seam.stopped_reason() { return Err(Box::new(skip(key, "stopped", reason, size))); }
    if !verified || super::shrink_windows::publish_copy(&partial, &copy).is_err() {
        let _ = fs::remove_file(&partial);
        if cancel_requested(state_root) {
            return Err(Box::new(skip(key, "cancelled", CANCELLED_TEXT, size)));
        }
        return Err(Box::new(skip(key, "copy-verify-failed", "The safety copy could not be verified or saved under its final \
            name. The partial copy was removed and the main disk was not shrunk.", size)));
    }
    let elapsed = seam.monotonic().saturating_duration_since(started);
    let previous_speed = state.copy_speed;
    state.copy_speed = measured_speed(size, elapsed).or(previous_speed);
    state.safety_copy = Some(name.clone());
    if !save(state_root, state) {
        state.pending_copy = state.safety_copy.take();
        state.copy_speed = previous_speed;
        return Err(Box::new(skip(key, "record-failed", "The verified copy could not be recorded as made; it remains pending \
            and the main disk was not shrunk.", size)));
    }
    let seconds = elapsed.as_secs();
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
