//! The automatic shrink against a stand-in for Windows and Linux: the installation is a folder in this test's own
//! target folder with small stand-in files. Nothing here trims or runs a Linux command. The last test runs the real
//! Windows side on a new 64 MiB scratch VHDX in that folder, unelevated, as the guardian's probe did.
use super::shrink::{self, Compacted, Copied, Facts, GuestDisk, Kind, Measured, ShrinkSeam};
use std::collections::BTreeMap;
use std::fs;
use std::os::windows::fs::OpenOptionsExt;
use std::os::windows::io::OwnedHandle;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

const G: u64 = 1 << 30;
const MODEL_ID: &str = "0123456789abcdef0123456789abcdef";
const RUNTIME_ID: &str = "fedcba9876543210fedcba9876543210";
const MODEL_UUID: &str = "01234567-89ab-cdef-0123-456789abcdef";

struct Fake {
    calls: Vec<String>,
    asked: Vec<GuestDisk>,
    measured: Vec<Measured>,
    app: Result<PathBuf, String>,
    owner_times_out: bool,
    owned_error: Option<&'static str>,
    sizes: BTreeMap<PathBuf, u64>,
    /// A file's identity; absent: `file-1`. A test changes it to put another file at the same path.
    ids: BTreeMap<PathBuf, String>,
    /// Bumped by every write the stand-in makes to a disk file (a compaction, or Linux writing during the copy).
    written: BTreeMap<PathBuf, u64>,
    /// The main disk is written to while its safety copy is made.
    change_on_copy: bool,
    /// How many more no-sharing opens find the file still held (Windows letting go of it after Linux stopped).
    held: u32,
    after: BTreeMap<PathBuf, u64>,
    free: u64,
    compacted: Compacted,
    copy_hash: String,
    /// The durable guard at entry to the copy, for replaying a crash before the made record.
    guard_at_copy: String,
    /// What reading the copy back gives; None: the same as the copy.
    copy_read_back: Option<String>,
    /// "wait", "copy" or "compact": a new start asks the shrink to stop while that step runs.
    cancel_during: Option<&'static str>,
    cancel_file: PathBuf,
    now: u128,
    monotonic: Instant,
    /// Every line the status window showed, in order; and the files it was told are being written.
    shown: Vec<String>,
    writing: Vec<String>,
    window_open: bool,
}

impl ShrinkSeam for Fake {
    fn measure(&mut self, disks: &[GuestDisk]) -> Vec<Measured> {
        self.calls.push("measure".to_owned());
        self.asked = disks.to_vec();
        self.measured.clone()
    }
    fn app_disk(&mut self, limit: Option<Duration>) -> std::io::Result<PathBuf> {
        self.calls.push("app_disk".to_owned());
        if self.owner_times_out {
            assert_eq!(limit, Some(Duration::from_secs(20)));
            return Err(std::io::ErrorKind::TimedOut.into());
        }
        self.app.clone().map_err(std::io::Error::other)
    }
    fn owned(&mut self, image: &Path) -> Result<Vec<OwnedHandle>, &'static str> {
        self.calls.push(format!("owned {}", name(image)));
        self.owned_error.map_or(Ok(Vec::new()), Err)
    }
    fn size(&mut self, path: &Path) -> Option<u64> {
        self.sizes.get(path).copied()
    }
    fn facts(&mut self, path: &Path) -> Option<Facts> {
        Some(Facts { id: self.ids.get(path).cloned().unwrap_or_else(|| "file-1".to_owned()),
            size: self.sizes.get(path).copied()?, written: self.written.get(path).copied().unwrap_or(1) })
    }
    fn stopped(&mut self, image: &Path) -> Result<Facts, Compacted> {
        self.calls.push(format!("stopped {}", name(image)));
        if self.held > 0 {
            self.held -= 1;
            return Err(Compacted::InUse);
        }
        self.facts(image).ok_or(Compacted::Failed(2))
    }
    fn free(&mut self, _folder: &Path) -> Option<u64> {
        self.calls.push("free".to_owned());
        Some(self.free)
    }
    fn copy(&mut self, from: &Path, to: &Path, cancelled: &mut dyn FnMut() -> bool) -> Copied {
        self.guard_at_copy = fs::read_to_string(self.cancel_file.with_file_name("shrink.guard")).unwrap_or_default();
        self.monotonic += Duration::from_secs(7);
        self.calls.push(format!("copy {}", name(from)));
        let _ = fs::write(to, b"copy");
        if self.cancel_during == Some("copy") {
            let _ = fs::write(&self.cancel_file, b"start\n");
            if cancelled() {
                return Copied::Cancelled;
            }
        }
        let size = self.sizes.get(from).copied().unwrap_or_default();
        self.sizes.insert(to.to_path_buf(), size);
        if self.change_on_copy {
            *self.written.entry(from.to_path_buf()).or_insert(1) += 1;
        }
        Copied::Done(self.copy_hash.clone())
    }
    fn hash(&mut self, path: &Path, _cancelled: &mut dyn FnMut() -> bool) -> Option<String> {
        self.monotonic += Duration::from_secs(3);
        self.calls.push(format!("hash {}", name(path)));
        Some(self.copy_read_back.clone().unwrap_or_else(|| self.copy_hash.clone()))
    }
    fn compact(&mut self, image: &Path, progress: &mut dyn FnMut(u64) -> String) -> Compacted {
        self.calls.push(format!("compact {}", name(image)));
        for percent in [40, 100] {
            let line = progress(percent);
            self.show(&line, false, None);
        }
        self.monotonic += Duration::from_secs(5);
        if self.cancel_during == Some("compact") {
            let _ = fs::write(&self.cancel_file, b"start\n");
        }
        if self.compacted == Compacted::Done && let Some(after) = self.after.get(image).copied() {
            self.sizes.insert(image.to_path_buf(), after);
            *self.written.entry(image.to_path_buf()).or_insert(1) += 1;
        }
        self.compacted
    }
    fn show(&mut self, line: &str, step: bool, writing: Option<&Path>) {
        assert!(self.window_open || step, "the first line of a window starts a step");
        self.window_open = true;
        self.shown.push(line.to_owned());
        if let Some(path) = writing {
            self.writing.push(name(path));
        }
    }
    fn hide(&mut self) {
        self.window_open = false;
        self.calls.push("hide".to_owned());
    }
    fn now_ns(&mut self) -> u128 {
        self.now += 5_000_000_000;
        self.now
    }
    fn monotonic(&self) -> Instant { self.monotonic }
    fn pause(&mut self, time: Duration) {
        self.calls.push("pause".to_owned());
        self.now += time.as_nanos();
        self.monotonic += time;
        if self.cancel_during == Some("wait") {
            let _ = fs::write(&self.cancel_file, b"start\n");
        }
    }
}

fn name(path: &Path) -> String {
    path.file_name().map(|name| name.to_string_lossy().into_owned()).unwrap_or_default()
}

struct Install {
    root: PathBuf,
    state: PathBuf,
    app: PathBuf,
    models: PathBuf,
    runtimes: PathBuf,
}

fn fixture(test: &str) -> Install {
    let root = crate::test_dir::test_tmp_root().join(format!("shrink-{test}-{}-{}",
        std::process::id(), super::now_ns().unwrap_or_default()));
    let state = root.join("guardian-state");
    let generation = state.join("wsl-generations").join("generation-1");
    for folder in [root.join("storage"), state.join("application-source"), generation.clone()] {
        let _ = fs::create_dir_all(folder);
    }
    let _ = fs::write(root.join("storage/models.guard"), format!(
        "AGENT_ROCKO_MODEL_VOLUME\t1\nvolume_id\t{MODEL_ID}\nfilesystem_uuid\t{MODEL_UUID}\n"));
    let _ = fs::write(root.join("storage/runtimes.guard"), format!(
        "AGENT_ROCKO_RUNTIME_VOLUME\t1\nvolume_id\t{RUNTIME_ID}\nfilesystem_uuid\t11234567-89ab-cdef-0123-456789abcdef\n"));
    let (app, models, runtimes) = (generation.join("ext4.vhdx"), root.join("storage/models.vhdx"),
        root.join("storage/runtimes.vhdx"));
    for disk in [&app, &models, &runtimes] {
        let _ = fs::write(disk, b"disk");
    }
    let _ = fs::write(state.join("shrink.options"), "AGENT_ROCKO_SHRINK_OPTIONS\t1\nautomatic\ton\n");
    let _ = fs::write(state.join("shrink.guard"), format!("AGENT_ROCKO_SHRINK\t2\n\
        disk\truntimes\t{RUNTIME_ID}\tfile-1\t0\t0\tnone\tnone\t0\t0\t0\t0\t\n\
        disk\tmodels\t{MODEL_ID}\tfile-1\t0\t0\tnone\tnone\t0\t0\t0\t0\t\n"));
    Install { root, state, app, models, runtimes }
}

/// A fresh installation: no switch file, no record.
fn bare(test: &str) -> Install {
    let install = fixture(test);
    let _ = fs::remove_file(install.state.join("shrink.options"));
    let _ = fs::remove_file(install.state.join("shrink.guard"));
    install
}

/// Sizes in GiB: (file, used) per disk, app, runtimes, models; nothing to give back unless a test says so.
fn stand_in(install: &Install, app: (u64, u64), runtimes: (u64, u64), models: (u64, u64)) -> Fake {
    let measured = vec![
        Measured { kind: Kind::App, trim: "done".to_owned(), used: Some(app.1 * G) },
        Measured { kind: Kind::Runtimes, trim: "done".to_owned(), used: Some(runtimes.1 * G) },
        Measured { kind: Kind::Models, trim: "timed-out".to_owned(), used: Some(models.1 * G) },
    ];
    let sizes = BTreeMap::from([(install.app.clone(), app.0 * G), (install.runtimes.clone(), runtimes.0 * G),
        (install.models.clone(), models.0 * G)]);
    // A compaction gives back all but 1 GiB of what is free.
    let after = BTreeMap::from([(install.app.clone(), (app.1 + 1) * G),
        (install.runtimes.clone(), (runtimes.1 + 1) * G), (install.models.clone(), (models.1 + 1) * G)]);
    Fake { calls: Vec::new(), asked: Vec::new(), measured, app: Ok(install.app.clone()), owner_times_out: false, owned_error: None, sizes,
        ids: BTreeMap::new(), written: BTreeMap::new(), change_on_copy: false, held: 0, after, free: 10_000 * G, compacted: Compacted::Done, copy_hash: "a".repeat(64), copy_read_back: None,
        guard_at_copy: String::new(), cancel_during: None, cancel_file: install.state.join("shrink.cancel"), now: 1_000, shown: Vec::new(),
        writing: Vec::new(), window_open: false, monotonic: Instant::now() }
}

/// One close: measure while "Linux runs", then the shrink after it. True when the release ran with the lock held.
fn close(install: &Install, fake: &mut Fake) -> bool {
    let plan = shrink::measure(&install.root, &install.state, fake);
    let Some(plan) = plan else { return false };
    let mut held = false;
    let state = install.state.clone();
    let _ = shrink::after_close(&install.root, &install.state, &plan, || held = shrink::busy(&state), fake);
    held
}

/// One close; Some(whether Agent Rocko is to start again) when a shrink ran.
fn close_restart(install: &Install, fake: &mut Fake) -> Option<bool> {
    let plan = shrink::measure(&install.root, &install.state, fake)?;
    Some(shrink::after_close(&install.root, &install.state, &plan, || {}, fake))
}

fn ready(install: &Install, fake: &mut Fake) {
    shrink::after_ready(&install.root, &install.state, fake);
}

fn request(install: &Install, line: &str) -> bool {
    let _ = fs::write(install.state.join("application-source").join(shrink::REQUEST), line);
    shrink::poll(&install.state)
}

fn all_rows(install: &Install) -> Vec<String> {
    fs::read_to_string(install.state.join("operations.jsonl")).unwrap_or_default().lines().map(str::to_owned).collect()
}

fn shrink_rows(install: &Install) -> Vec<String> {
    all_rows(install).into_iter().filter(|row| row.contains("\"event_type\":\"guardian.shrink\"")).collect()
}

fn row_for<'a>(rows: &'a [String], disk: &str) -> &'a str {
    rows.iter().rev().find(|row| row.contains(&format!("\"disk\":\"{disk}\""))).map_or("", String::as_str)
}

fn status(install: &Install) -> String {
    fs::read_to_string(install.state.join("application-source").join(shrink::STATUS)).unwrap_or_default()
}

fn disk_status<'a>(text: &'a str, disk: &str) -> &'a str {
    text.split_once(&format!("\"disk\":\"{disk}\"")).and_then(|(_, rest)| rest.split_once('}'))
        .map_or("", |(fields, _)| fields)
}

fn compactions(fake: &Fake) -> Vec<&str> {
    fake.calls.iter().filter(|call| call.starts_with("compact ")).map(String::as_str).collect()
}

#[test]
fn an_idle_close_gives_back_nothing_and_says_so_once_per_disk() {
    let install = fixture("idle");
    let mut fake = stand_in(&install, (80, 80), (40, 40), (900, 900));
    // Some hundreds of MB that logs and caches came and went by: under the floor.
    fake.measured[0].used = Some(80 * G - G / 2);
    fake.measured[2].used = Some(900 * G - shrink::FLOOR + 1);
    assert!(close(&install, &mut fake), "the installation is let go only after the shrink lock is taken");
    assert!(compactions(&fake).is_empty() && !fake.calls.iter().any(|call| call.starts_with("copy")), "{:?}", fake.calls);
    assert!(fake.shown.is_empty(), "an idle close shows no window: {:?}", fake.shown);
    let rows = shrink_rows(&install);
    assert_eq!(rows.len(), 3, "{rows:?}");
    assert!(rows.iter().all(|row| row.contains("\"outcome\":\"skipped\"") && row.contains("nothing-to-give-back")));
    assert!(row_for(&rows, "models").contains("\"trim\":\"timed-out\""));
    // Linux was asked about every disk this installation has, each by its own mount and identity.
    let mounts: Vec<&str> = fake.asked.iter().map(|disk| disk.mount.as_str()).collect();
    assert_eq!(mounts, ["/", &format!("/mnt/wsl/agent-rocko-runtimes-{RUNTIME_ID}"),
        &format!("/mnt/wsl/agent-rocko-models-{MODEL_ID}")]);
    assert_eq!(fake.asked[2].uuid.as_deref(), Some(MODEL_UUID));
    let status = status(&install);
    assert!(status.starts_with("{\"schema_version\":3,\"automatic\":\"on\",") && status.contains("\"disks\":[{\"disk\":\"app\""),
        "{status}");
    assert!(!install.state.join("shrink.cancel").exists());
}

#[test]
fn a_disk_with_space_to_give_back_shrinks_unelevated_and_only_again_after_new_deletions() {
    let install = fixture("success");
    let mut fake = stand_in(&install, (80, 80), (50, 30), (900, 900));
    close(&install, &mut fake);
    assert_eq!(compactions(&fake), ["compact runtimes.vhdx"]);
    assert_eq!(fake.shown, ["Runtime disk: shrinking (53.6 GB)", "Runtime disk: shrinking, 40% done", "Runtime disk: finishing"]);
    assert!(!fake.window_open, "the window closes when the shrink ends");
    let row = row_for(&shrink_rows(&install), "runtimes").to_owned();
    assert!(row.contains("\"outcome\":\"shrunk\"") && row.contains(&format!("\"size_before\":\"{}\"", 50 * G))
        && row.contains(&format!("\"size_after\":\"{}\"", 31 * G)) && row.contains("\"seconds\":\"5\""), "{row}");
    assert!(status(&install).contains(&format!("\"disk\":\"runtimes\",\"file_bytes\":{},\"baseline\":{},\
        \"outcome\":\"shrunk\"", 31 * G, G)), "{}", status(&install));
    // The 1 GiB compaction could not give back is not counted again.
    fake.calls.clear();
    fake.shown.clear();
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty(), "{:?}", fake.calls);
    assert!(fake.shown.is_empty());
    assert!(row_for(&shrink_rows(&install), "runtimes").contains("nothing-to-give-back"));
    // Five more GiB deleted inside Linux: the next close gives them back.
    fake.measured[1].used = Some(25 * G);
    close(&install, &mut fake);
    assert_eq!(compactions(&fake), ["compact runtimes.vhdx"]);
}

#[test]
fn access_refused_is_recorded_and_never_asks_with_or_without_approve_once() {
    let install = fixture("refused");
    let mut fake = stand_in(&install, (80, 80), (50, 30), (900, 900));
    fake.compacted = Compacted::AccessDenied;
    close(&install, &mut fake);
    let row = row_for(&shrink_rows(&install), "runtimes").to_owned();
    assert!(row.contains("\"outcome\":\"skipped\"") && row.contains("access-denied") && !row.contains("Approve once"));
    fs::write(install.state.join("options.guard"),
        "AGENT_ROCKO_GUARDIAN_OPTIONS\t1\napprove_once\ton\nstart_with_windows\toff\n").unwrap_or_default();
    close(&install, &mut fake);
    let row = row_for(&shrink_rows(&install), "runtimes").to_owned();
    assert!(row.contains("access-denied") && row.contains("Approve once is on") && row.contains("no Windows prompt"));
    // The seam has no way to ask Windows for rights; the calls are the ordinary ones only.
    assert!(fake.calls.iter().all(|call| ["measure", "app_disk", "owned", "stopped", "compact", "free",
        "hide"]
        .iter().any(|known| call.starts_with(known))), "{:?}", fake.calls);
    assert_eq!(compactions(&fake).len(), 2, "a refusal leaves the disk to be tried again at the next close");
}

#[test]
fn the_main_disk_is_never_shrunk_without_room_for_its_safety_copy() {
    let install = fixture("no-space");
    let mut fake = stand_in(&install, (85, 60), (40, 40), (900, 900));
    fake.free = 85 * G;
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty() && !fake.calls.iter().any(|call| call.starts_with("copy")));
    assert!(fake.shown.is_empty(), "skipped before any copy: no window");
    let row = row_for(&shrink_rows(&install), "app").to_owned();
    assert!(row.contains("no-space-for-safety-copy") && row.contains("needs 95.5 GB free on its drive (91.2 GB free)"),
        "{row}");
}

#[test]
fn a_safety_copy_that_does_not_verify_is_removed_and_the_disk_is_not_shrunk() {
    let install = fixture("verify");
    let mut fake = stand_in(&install, (85, 60), (40, 40), (900, 900));
    fake.copy_read_back = Some("b".repeat(64));
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty(), "{:?}", fake.calls);
    assert!(row_for(&shrink_rows(&install), "app").contains("copy-verify-failed"));
    assert_eq!(fake.shown, ["Main disk: making a safety copy of 91.2 GB", "Main disk: checking the safety copy"]);
    let left: Vec<_> = fs::read_dir(install.state.join("shrink-safety")).map(|entries| entries.flatten()
        .map(|entry| entry.file_name()).collect()).unwrap_or_default();
    assert!(left.is_empty(), "{left:?}");
}

#[test]
fn the_first_main_disk_shrink_keeps_a_verified_copy_until_the_next_ready() {
    let install = fixture("first");
    let mut fake = stand_in(&install, (85, 60), (40, 40), (900, 900));
    close(&install, &mut fake);
    let copy = install.state.join("shrink-safety").join("ext4-generation-1.vhdx");
    assert!(copy.is_file());
    let order: Vec<&str> = fake.calls.iter().map(String::as_str)
        .filter(|call| call.starts_with("copy") || call.starts_with("hash") || call.starts_with("compact")).collect();
    assert_eq!(order, ["copy ext4.vhdx", "hash ext4-generation-1.vhdx.partial", "compact ext4.vhdx"]);
    assert_eq!(fake.shown, ["Main disk: making a safety copy of 91.2 GB", "Main disk: checking the safety copy",
        "Main disk: shrinking (91.2 GB)", "Main disk: shrinking, 40% done", "Main disk: finishing"]);
    assert_eq!(fake.writing, ["ext4-generation-1.vhdx.partial"], "the copy's written size is on screen");
    assert_eq!(fake.calls.last().map(String::as_str), Some("hide"));
    assert!(row_for(&shrink_rows(&install), "app").contains("\"outcome\":\"shrunk\""));
    assert!(all_rows(&install).iter().any(|row| row.contains("guardian.shrink.safety-copy") && row.contains("\"made\"")));
    assert!(status(&install).contains("\"safety_copy\":\"ext4-generation-1.vhdx\""));
    assert!(status(&install).contains(&format!("\"copy_bytes_per_second\":{},", 85 * G / 10)));
    assert!(status(&install).contains(&format!("\"bytes_per_second\":{},\"needs_safety_copy\":false", 85 * G / 5)));
    // A later shrink of a disk that shrank once needs no copy.
    fake.calls.clear();
    fake.measured[0].used = Some(50 * G);
    close(&install, &mut fake);
    assert!(!fake.calls.iter().any(|call| call.starts_with("copy")) && compactions(&fake) == ["compact ext4.vhdx"]);
    ready(&install, &mut fake);
    assert!(!copy.exists());
    assert!(status(&install).contains("\"safety_copy\":null"));
}

#[test]
fn a_failed_first_shrink_keeps_its_copy_and_the_next_waits_for_a_ready_start() {
    let install = fixture("failed-first");
    let mut fake = stand_in(&install, (85, 60), (40, 40), (900, 900));
    fake.compacted = Compacted::Failed(1117);
    close(&install, &mut fake);
    assert!(row_for(&shrink_rows(&install), "app").contains("\"outcome\":\"failed\""));
    fake.calls.clear();
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty());
    assert!(row_for(&shrink_rows(&install), "app").contains("safety-copy-pending"));
    ready(&install, &mut fake);
    fake.compacted = Compacted::Done;
    close(&install, &mut fake);
    assert!(fake.calls.iter().any(|call| call == "copy ext4.vhdx") && compactions(&fake) == ["compact ext4.vhdx"]);
}

#[test]
fn a_start_during_the_shrink_stops_it_at_its_next_step_and_waits_for_the_lock() {
    // While a disk is compacted: the disks after it are left for the next close.
    let install = fixture("start-compact");
    let mut fake = stand_in(&install, (80, 80), (50, 30), (900, 800));
    fake.cancel_during = Some("compact");
    close(&install, &mut fake);
    assert_eq!(compactions(&fake), ["compact runtimes.vhdx"]);
    let rows = shrink_rows(&install);
    assert!(row_for(&rows, "runtimes").contains("\"outcome\":\"shrunk\""));
    assert!(row_for(&rows, "models").contains("\"reason\":\"cancelled\""), "{rows:?}");
    // While the safety copy is made: the copy is removed and nothing is compacted.
    let install = fixture("start-copy");
    let mut fake = stand_in(&install, (85, 60), (40, 40), (900, 900));
    fake.cancel_during = Some("copy");
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty());
    assert!(row_for(&shrink_rows(&install), "app").contains("\"reason\":\"cancelled\""));
    assert!(!install.state.join("shrink-safety/ext4-generation-1.vhdx.partial").exists());
    // The start's side: it asks the shrink to stop, waits until the lock is free, then clears its request.
    let _ = fs::remove_file(install.state.join("shrink.cancel"));
    let lock = shrink::Lock::take(&install.state);
    assert!(lock.is_some() && shrink::busy(&install.state));
    let state = install.state.clone();
    let holder = std::thread::spawn(move || {
        for _ in 0..500 {
            if state.join("shrink.cancel").exists() {
                break;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        let asked = state.join("shrink.cancel").exists();
        drop(lock);
        asked
    });
    assert!(shrink::wait_for_shrink(&install.state, false, Duration::from_millis(10)).unwrap_or(false));
    assert!(holder.join().unwrap_or(false), "the start asked the shrink to stop");
    assert!(!install.state.join("shrink.cancel").exists() && !shrink::busy(&install.state));
    assert!(all_rows(&install).iter().any(|row| row.contains("guardian.shrink.wait") && row.contains("\"waited\"")));
    assert!(!shrink::wait_for_shrink(&install.state, false, Duration::from_millis(10)).unwrap_or(true), "no shrink, no wait");
}

#[test]
fn a_disk_that_is_not_this_installations_is_never_touched() {
    let install = fixture("not-ours");
    let mut fake = stand_in(&install, (80, 50), (50, 30), (900, 800));
    fake.owned_error = Some("disk-hard-link");
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty() && !fake.calls.iter().any(|call| call.starts_with("copy")));
    assert!(shrink_rows(&install).iter().all(|row| row.contains("not-ours") && row.contains("disk-hard-link")));
    // A main disk the ownership rule does not confirm, or one outside this installation.
    let other = fixture("elsewhere");
    let mut fake = stand_in(&install, (80, 50), (40, 40), (900, 900));
    fake.app = Ok(other.app.clone());
    fake.sizes.insert(other.app, 80 * G);
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty() && !fake.calls.iter().any(|call| call.starts_with("owned ext4")));
    assert!(row_for(&shrink_rows(&install), "app").contains("not inside this installation"));
    fake.app = Err("Agent Rocko's Linux installation belongs to 'F:\\Other'".to_owned());
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty());
    assert!(row_for(&shrink_rows(&install), "app").contains("F:\\\\Other"));
}

#[test]
fn an_interrupted_shrink_is_recorded_at_the_next_start_and_the_main_disk_needs_a_new_copy() {
    let install = fixture("interrupted");
    let mut fake = stand_in(&install, (85, 60), (40, 40), (900, 900));
    close(&install, &mut fake);
    ready(&install, &mut fake);
    let guard = fs::read_to_string(install.state.join("shrink.guard")).unwrap_or_default();
    assert!(guard.contains("disk\tapp\tgeneration-1\t") && guard.contains("\t1\tshrunk\t"), "{guard}");
    // As if the power went during the next compaction of the main disk.
    fs::write(install.state.join("shrink.guard"), format!("{guard}in_progress\tapp\n")).unwrap_or_default();
    fs::write(install.state.join("shrink-safety/ext4-generation-1.vhdx.partial"), b"half").unwrap_or_default();
    assert!(shrink::before_start(&install.state, false).is_ok());
    assert!(all_rows(&install).iter().any(|row| row.contains("\"event_type\":\"guardian.shrink\",\"outcome\":\"interrupted\"")));
    assert!(!install.state.join("shrink-safety/ext4-generation-1.vhdx.partial").exists());
    let guard = fs::read_to_string(install.state.join("shrink.guard")).unwrap_or_default();
    assert!(!guard.contains("in_progress") && guard.contains("\t0\tinterrupted\t"), "{guard}");
    fake.calls.clear();
    fake.measured[0].used = Some(40 * G);
    close(&install, &mut fake);
    assert!(fake.calls.iter().any(|call| call == "copy ext4.vhdx"), "{:?}", fake.calls);
}

#[test]
fn ar_turns_the_switch_off_and_on_by_request() {
    let install = fixture("switch");
    assert!(shrink::automatic(&install.state));
    let request = install.state.join("application-source").join(shrink::REQUEST);
    fs::write(&request, b"automatic off\n").unwrap_or_default();
    assert!(shrink::poll(&install.state));
    assert!(!request.exists() && !shrink::automatic(&install.state));
    assert!(status(&install).contains("\"automatic\":\"off\""));
    let mut fake = stand_in(&install, (80, 80), (50, 30), (900, 800));
    assert!(!close(&install, &mut fake));
    assert!(fake.calls.is_empty(), "off: Linux is not even asked: {:?}", fake.calls);
    // A request AR leaves just before the close is taken by the close itself.
    fs::write(&request, b"automatic on\n").unwrap_or_default();
    close(&install, &mut fake);
    assert!(shrink::automatic(&install.state) && compactions(&fake).len() == 2);
    fs::write(&request, b"automatic sometimes\n").unwrap_or_default();
    assert!(shrink::poll(&install.state) && shrink::automatic(&install.state));
    let options: Vec<String> = all_rows(&install).into_iter().filter(|row| row.contains("guardian.shrink.options")).collect();
    assert!(options[0].contains("\"off\"") && options[1].contains("\"on\"") && options[2].contains("\"invalid\""));
    assert!(!shrink::poll(&install.state), "no request, nothing taken");
}

#[test]
fn guest_answers_record_and_disk_folder_are_read_strictly() {
    let output = format!("app\tdone\t{}\nruntimes\tnot-mounted\t-\nmodels\ttimed-out\t12\nother\tdone\t1\nbad line\n", 7 * G);
    let measured = shrink::parse_measured(output.as_bytes());
    assert_eq!(measured, [
        Measured { kind: Kind::App, trim: "done".to_owned(), used: Some(7 * G) },
        Measured { kind: Kind::Runtimes, trim: "not-mounted".to_owned(), used: None },
        Measured { kind: Kind::Models, trim: "timed-out".to_owned(), used: Some(12) },
    ]);
    assert_eq!(shrink::hex_path("453a5cc3845c67"), Some(PathBuf::from("E:\\\u{00c4}\\g")));
    for bad in ["", "4", "zz", "ff"] {
        assert!(shrink::hex_path(bad).is_none(), "{bad}");
    }
    let good = "AGENT_ROCKO_SHRINK\t2\ndisk\tapp\tgeneration-1\t0000abcd-0000000000000007-01d9\t1024\t1\tshrunk\tshrunk\t10\t5\t3\t99\tGave back 1 GB.\n\
        safety_copy\text4-generation-1.vhdx\n";
    let migrated = good.replace("SHRINK\t2", "SHRINK\t3").replace("safety_copy\t", "disk_speed\tapp\t3\nsafety_copy\t")
        + "recent_speed\t3\n";
    assert_eq!(shrink::testing::guard_round_trip(good.as_bytes()).as_deref(), Some(migrated.as_str()));
    assert_eq!(shrink::testing::guard_round_trip(migrated.as_bytes()).as_deref(), Some(migrated.as_str()));
    for bad in [good.replace("generation-1\t", "../x\t"), good.replace("\t1\tshrunk", "\t2\tshrunk"),
        format!("{good}safety_copy\tother.vhdx\n"), good.replace("app", "boot"), good.trim_end().to_owned(),
        good.replace("01d9\t", "a b\t"), good.replace("\t2\n", "\t1\n"),
        good.replace("\t0000abcd-0000000000000007-01d9", "")] {
        assert!(shrink::testing::guard_round_trip(bad.as_bytes()).is_none(), "{bad}");
    }
}

#[test]
fn a_registration_that_names_another_disk_file_has_that_file_copied_and_shrunk() {
    let install = fixture("vhd-name");
    let custom = install.app.with_file_name("custom.vhdx");
    fs::write(&custom, b"disk").unwrap_or_default();
    let mut fake = stand_in(&install, (85, 60), (40, 40), (900, 900));
    fake.app = Ok(custom.clone());
    fake.sizes.insert(custom.clone(), 85 * G);
    fake.after.insert(custom, 61 * G);
    close(&install, &mut fake);
    assert!(fake.calls.iter().any(|call| call == "copy custom.vhdx"), "{:?}", fake.calls);
    assert_eq!(compactions(&fake), ["compact custom.vhdx"]);
    assert!(!fake.calls.iter().any(|call| call.contains("ext4.vhdx")), "{:?}", fake.calls);
    assert!(install.state.join("shrink-safety/ext4-generation-1.vhdx").is_file());
}

#[test]
fn a_file_put_in_place_of_a_shrunk_disk_is_a_new_disk() {
    let install = fixture("replaced");
    let mut fake = stand_in(&install, (85, 60), (50, 30), (900, 900));
    close(&install, &mut fake);
    ready(&install, &mut fake);
    // The same files: the main disk shrank once (no new copy); the runtime disk's half GiB is under the floor.
    fake.measured[0].used = Some(50 * G);
    fake.sizes.insert(install.runtimes.clone(), 31 * G + G / 2);
    fake.calls.clear();
    close(&install, &mut fake);
    assert!(!fake.calls.iter().any(|call| call.starts_with("copy")) && compactions(&fake) == ["compact ext4.vhdx"],
        "{:?}", fake.calls);
    // Other files at the same paths (a restored main disk, a runtime disk put back): no record is trusted.
    fake.ids.insert(install.app.clone(), "file-2".to_owned());
    fake.ids.insert(install.runtimes.clone(), "file-2".to_owned());
    ready(&install, &mut fake);
    assert!(status(&install).contains("\"bytes_per_second\":null,\"needs_safety_copy\":true"));
    fake.calls.clear();
    close(&install, &mut fake);
    assert!(fake.calls.iter().any(|call| call == "copy ext4.vhdx"), "a new main disk gets its safety copy first");
    assert_eq!(compactions(&fake), ["compact ext4.vhdx"], "a new data disk is first seen, not shrunk");
    assert!(row_for(&shrink_rows(&install), "runtimes").contains("first-seen"));
    let guard = fs::read_to_string(install.state.join("shrink.guard")).unwrap_or_default();
    assert!(guard.contains("disk\tapp\tgeneration-1\tfile-2\t") && guard.contains(&format!("\t{RUNTIME_ID}\tfile-2\t")),
        "{guard}");
}

#[test]
fn a_main_disk_written_while_its_copy_was_made_is_not_shrunk_and_the_copy_is_kept() {
    let install = fixture("changed");
    let mut fake = stand_in(&install, (85, 60), (40, 40), (900, 900));
    fake.change_on_copy = true;
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty() && fake.calls.iter().any(|call| call == "stopped ext4.vhdx"),
        "{:?}", fake.calls);
    assert!(row_for(&shrink_rows(&install), "app").contains("\"reason\":\"changed-during-copy\""));
    let copy = install.state.join("shrink-safety/ext4-generation-1.vhdx");
    assert!(copy.is_file() && status(&install).contains("\"safety_copy\":\"ext4-generation-1.vhdx\""));
    // The copy follows the usual rule: kept until a ready start, then a new copy before the shrink.
    fake.change_on_copy = false;
    close(&install, &mut fake);
    assert!(row_for(&shrink_rows(&install), "app").contains("safety-copy-pending"));
    ready(&install, &mut fake);
    assert!(!copy.exists());
    fake.calls.clear();
    close(&install, &mut fake);
    assert!(fake.calls.iter().any(|call| call == "copy ext4.vhdx") && compactions(&fake) == ["compact ext4.vhdx"]);
}

#[test]
fn an_interrupted_copy_is_discarded_and_verified_afresh_on_retry_or_after_ready() -> super::Result<()> {
    for at_ready in [false, true] {
        let install = fixture("pending-copy");
        let mut fake = stand_in(&install, (85, 60), (40, 40), (900, 900));
        close(&install, &mut fake);
        let name = "ext4-generation-1.vhdx";
        let guard = install.state.join("shrink.guard");
        assert!(fake.guard_at_copy.contains(&format!("pending_copy\t{name}\n")));
        let made = fs::read_to_string(&guard)?;
        assert!(made.contains(&format!("safety_copy\t{name}\n")) && !made.contains("pending_copy\t"));

        // Crash just after publication: the final file is present and the last durable guard is pending.
        fs::write(&guard, &fake.guard_at_copy)?;
        let folder = install.state.join("shrink-safety");
        let copy = folder.join(name);
        fs::write(&copy, b"previous attempt")?;
        let other = folder.join("ext4-other-generation.vhdx");
        fs::write(&other, b"keep")?;
        let mut retry = stand_in(&install, (85, 60), (40, 40), (900, 900));
        if at_ready {
            ready(&install, &mut retry);
            assert!(!copy.exists() && !fs::read_to_string(&guard)?.contains("pending_copy\t"));
        }
        close(&install, &mut retry);
        assert_eq!(compactions(&retry), ["compact ext4.vhdx"]);
        assert!(retry.calls.contains(&format!("hash {name}.partial")));
        assert_eq!(fs::read(&copy)?, b"copy");
        ready(&install, &mut retry);
        assert!(!copy.exists());
        assert_eq!(fs::read(other)?, b"keep");
    }
    Ok(())
}

#[test]
fn a_copy_cannot_start_until_its_intent_is_durable() -> super::Result<()> {
    let install = fixture("locked-copy-guard");
    let _held = fs::OpenOptions::new().read(true).share_mode(1).open(install.state.join("shrink.guard"))?;
    let mut fake = stand_in(&install, (85, 60), (40, 40), (900, 900));
    close(&install, &mut fake);
    assert!(fake.guard_at_copy.is_empty() && compactions(&fake).is_empty());
    assert!(row_for(&shrink_rows(&install), "app").contains("record-failed"));
    Ok(())
}

#[test]
fn an_unrecorded_copy_is_never_adopted_overwritten_or_removed_at_ready() {
    let install = fixture("unrecorded");
    let folder = install.state.join("shrink-safety");
    fs::create_dir_all(&folder).unwrap_or_default();
    let lost = folder.join("ext4-generation-1.vhdx");
    fs::write(&lost, b"old copy").unwrap_or_default();
    let mut fake = stand_in(&install, (85, 60), (40, 40), (900, 900));
    close(&install, &mut fake);
    assert!(!fake.calls.iter().any(|call| call.starts_with("copy")) && compactions(&fake).is_empty(),
        "{:?}", fake.calls);
    assert!(row_for(&shrink_rows(&install), "app").contains("copy-failed"));
    assert_eq!(fs::read(&lost).unwrap_or_default(), b"old copy");
    assert!(status(&install).contains("\"safety_copy\":null"));
    // Even if another file takes the name after the copy's initial check, publication refuses it.
    let partial = folder.join("race.partial");
    fs::write(&partial, b"new").unwrap_or_default();
    assert!(super::shrink_windows::publish_copy(&partial, &lost).is_err());
    ready(&install, &mut fake);
    assert_eq!(fs::read(lost).unwrap_or_default(), b"old copy");
}

#[test]
fn a_disk_windows_has_not_let_go_of_yet_is_waited_for_then_shrunk() {
    let install = fixture("released");
    let mut fake = stand_in(&install, (80, 80), (50, 30), (900, 900));
    fake.held = 3;
    close(&install, &mut fake);
    assert_eq!(compactions(&fake), ["compact runtimes.vhdx"]);
    assert_eq!(fake.calls.iter().filter(|call| *call == "pause").count(), 3, "{:?}", fake.calls);
    assert_eq!(fake.shown.first().map(String::as_str), Some("Runtime disk: waiting for Windows to let go of the disk"));
    assert!(row_for(&shrink_rows(&install), "runtimes").contains("\"outcome\":\"shrunk\""));
}

#[test]
fn a_disk_windows_never_lets_go_of_is_in_use_after_three_minutes_and_nothing_is_read() {
    let install = fixture("never-released");
    let mut fake = stand_in(&install, (85, 60), (50, 30), (900, 900));
    fake.held = u32::MAX;
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty() && !fake.calls.iter().any(|call| call.starts_with("copy")), "{:?}", fake.calls);
    let rows = shrink_rows(&install);
    assert!(row_for(&rows, "app").contains("\"reason\":\"in-use\"") && row_for(&rows, "runtimes").contains("in-use"));
    // Only the one-second pauses move the monotonic clock. Each of the two held disks waits three minutes.
    let pauses = fake.calls.iter().filter(|call| *call == "pause").count();
    assert_eq!(pauses, 360);
}

#[test]
fn a_start_during_the_wait_for_the_disk_stops_the_shrink_at_once() {
    let install = fixture("wait-cancel");
    let mut fake = stand_in(&install, (80, 80), (50, 30), (900, 800));
    fake.held = u32::MAX;
    fake.cancel_during = Some("wait");
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty());
    assert_eq!(fake.calls.iter().filter(|call| *call == "pause").count(), 1);
    let rows = shrink_rows(&install);
    assert!(row_for(&rows, "runtimes").contains("\"reason\":\"cancelled\"")
        && row_for(&rows, "models").contains("\"reason\":\"cancelled\""), "{rows:?}");
}

/// The first live run's sizes (2026-11-24): file bytes and used bytes.
const LIVE_APP: (u64, u64) = (84_668_317_696, 58_460_528_640);
const LIVE_RUNTIMES: (u64, u64) = (154_321_027_072, 152_732_610_560);
const LIVE_MODELS: (u64, u64) = (1_045_660_000_000, 1_043_900_456_960);

#[test]
fn automatic_mode_shrinks_only_what_is_worth_its_time_on_the_live_sizes() {
    use shrink::{FIRST_SPEED, Verdict, rule};
    let verdict = |(size, used): (u64, u64), kind| rule(true, kind, false, size, size - used, FIRST_SPEED);
    assert_eq!(verdict(LIVE_APP, Kind::App), Verdict::Shrink, "26 GB back for about 5 minutes");
    assert!(matches!(verdict(LIVE_RUNTIMES, Kind::Runtimes), Verdict::NotWorthItsTime { seconds: 565, .. }));
    assert!(matches!(verdict(LIVE_MODELS, Kind::Models), Verdict::NotWorthItsTime { seconds: 3830, .. }));
    // The person's one-time request: the flat floor only.
    assert_eq!(rule(false, Kind::Runtimes, true, LIVE_RUNTIMES.0, LIVE_RUNTIMES.0 - LIVE_RUNTIMES.1, FIRST_SPEED),
        Verdict::Shrink);
    assert_eq!(rule(false, Kind::Models, false, LIVE_MODELS.0, shrink::FLOOR - 1, FIRST_SPEED), Verdict::TooLittle);
    // A close with these sizes says so in plain words.
    let install = fixture("worth");
    let mut fake = stand_in(&install, (80, 80), (40, 40), (900, 900));
    fake.sizes.insert(install.runtimes.clone(), LIVE_RUNTIMES.0);
    fake.measured[1].used = Some(LIVE_RUNTIMES.1);
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty());
    let row = row_for(&shrink_rows(&install), "runtimes").to_owned();
    assert!(row.contains("\"reason\":\"not-worth-its-time\"") && row.contains("About 1.5 GB could come back, but \
        shrinking this 154.3 GB disk takes about 9 minutes; it is shrunk when at least 10.1 GB can come back."), "{row}");
}

#[test]
fn a_data_disk_seen_for_the_first_time_gets_its_baseline_and_is_shrunk_only_after_later_deletions() {
    let install = bare("first-seen");
    request(&install, "automatic on\n");
    let mut fake = stand_in(&install, (80, 80), (50, 30), (900, 900));
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty(), "{:?}", fake.calls);
    let row = row_for(&shrink_rows(&install), "runtimes").to_owned();
    assert!(row.contains("\"reason\":\"first-seen\"") && row.contains("the 21.4 GB it could give back now"), "{row}");
    let guard = fs::read_to_string(install.state.join("shrink.guard")).unwrap_or_default();
    assert!(guard.contains(&format!("disk\truntimes\t{RUNTIME_ID}\tfile-1\t{}\t", 20 * G)), "{guard}");
    // The same slack again: nothing. Five GiB deleted since: worth its time, shrunk.
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty());
    fake.measured[1].used = Some(25 * G);
    close(&install, &mut fake);
    assert_eq!(compactions(&fake), ["compact runtimes.vhdx"]);
}

#[test]
fn the_leftover_cancelled_models_record_of_the_live_run_counts_as_first_seen() {
    let install = fixture("leftover");
    fs::write(install.state.join("shrink.guard"), format!("AGENT_ROCKO_SHRINK\t2\n\
        disk\tmodels\t{MODEL_ID}\t-\t0\t0\tskipped\tcancelled\t0\t0\t0\t1795558630226757000\tAgent Rocko was started \
        again, so the shrink stopped before this disk.\n")).unwrap_or_default();
    let mut fake = stand_in(&install, (80, 80), (40, 40), (900, 800));
    close(&install, &mut fake);
    assert!(compactions(&fake).is_empty());
    assert!(row_for(&shrink_rows(&install), "models").contains("\"reason\":\"first-seen\""));
    let guard = fs::read_to_string(install.state.join("shrink.guard")).unwrap_or_default();
    assert!(guard.contains(&format!("disk\tmodels\t{MODEL_ID}\tfile-1\t{}\t", 100 * G)), "{guard}");
}

#[test]
fn with_the_switch_off_by_default_and_no_request_a_close_asks_linux_nothing() {
    let install = bare("default-off");
    assert!(!shrink::automatic(&install.state));
    let mut fake = stand_in(&install, (85, 60), (50, 30), (900, 800));
    assert!(close_restart(&install, &mut fake).is_none());
    assert!(fake.calls.is_empty(), "{:?}", fake.calls);
    assert!(shrink_rows(&install).is_empty());
}

#[test]
fn one_time_requests_are_read_strictly() {
    let install = bare("once-lines");
    for (line, disks, restart) in [("once app\n", "[\"app\"]", false),
        ("once runtimes,models restart\n", "[\"runtimes\",\"models\"]", true),
        ("once models,app,runtimes\n", "[\"models\",\"app\",\"runtimes\"]", false)] {
        assert!(request(&install, line));
        assert_eq!(shrink::pending_once(&install.state).map(|once| once.restart), Some(restart), "{line}");
        assert!(status(&install).contains(&format!("\"pending_once\":{{\"disks\":{disks},\"restart\":{restart}}}")),
            "{line}: {}", status(&install));
    }
    for bad in ["once\n", "once app,app\n", "once app restart now\n", "once App\n", "once app, runtimes\n",
        "once boot\n", "once app reboot\n", "once  app\n", "once app\r\n", "once app", "once app\nonce models\n",
        "once ,app\n", "once none restart\n"] {
        assert!(request(&install, bad));
        assert_eq!(shrink::pending_once(&install.state).map(|once| once.disks.len()), Some(3), "{bad:?} changed it");
    }
    let refused = all_rows(&install).iter().filter(|row| row.contains("guardian.shrink.options")
        && row.contains("\"invalid\"")).count();
    assert_eq!(refused, 13);
    assert!(request(&install, "once none\n") && shrink::pending_once(&install.state).is_none());
    assert!(status(&install).contains("\"pending_once\":null"));
    // Either switch line clears a pending request too.
    request(&install, "once app\n");
    request(&install, "automatic off\n");
    assert!(shrink::pending_once(&install.state).is_none() && !shrink::automatic(&install.state));
}

#[test]
fn a_one_time_request_waits_for_a_clean_close_shrinks_only_its_disks_then_is_cleared_and_restarts() {
    let install = bare("once");
    let mut fake = stand_in(&install, (85, 60), (40, 40), (900, 800));
    fake.sizes.insert(install.runtimes.clone(), LIVE_RUNTIMES.0);
    fake.measured[1].used = Some(LIVE_RUNTIMES.1);
    assert!(request(&install, "once runtimes,models restart\n"));
    // A close that is not clean never calls the shrink: the request survives it and the guardian's restart.
    assert!(shrink::before_start(&install.state, false).is_ok());
    assert!(shrink::pending_once(&install.state).is_some());
    assert_eq!(close_restart(&install, &mut fake), Some(true));
    // Only its disks, each with at least 1 GiB to give back: no worth-its-time rule, no first-seen rule.
    assert!(fake.asked.iter().all(|disk| disk.kind != Kind::App), "{:?}", fake.asked);
    assert_eq!(compactions(&fake), ["compact runtimes.vhdx", "compact models.vhdx"]);
    assert!(shrink_rows(&install).iter().all(|row| row.contains("\"mode\":\"once\"")));
    assert!(shrink::pending_once(&install.state).is_none() && status(&install).contains("\"pending_once\":null"));
    assert!(all_rows(&install).iter().any(|row| row.contains("\"once-done\"")));
    // Cut short by a new start: kept for the next clean close, and no restart (the person started it).
    let install = bare("once-cut");
    let mut fake = stand_in(&install, (85, 60), (50, 30), (900, 800));
    fake.cancel_during = Some("compact");
    request(&install, "once runtimes,models restart\n");
    assert_eq!(close_restart(&install, &mut fake), Some(false));
    assert_eq!(compactions(&fake), ["compact runtimes.vhdx"]);
    assert_eq!(shrink::pending_once(&install.state), Some(shrink::Once { disks: vec![Kind::Models], restart: true }));
    // The new start came during the last outstanding disk's compaction. It finished, so nothing remains armed.
    assert_eq!(close_restart(&install, &mut fake), Some(false));
    assert_eq!(compactions(&fake), ["compact runtimes.vhdx", "compact models.vhdx"]);
    assert!(shrink::pending_once(&install.state).is_none());
    assert_eq!(close_restart(&install, &mut fake), None);
}

#[test]
fn a_partial_once_restarts_only_on_progress_and_only_once() {
    let install = bare("partial-once");
    let mut fake = stand_in(&install, (85, 60), (50, 30), (900, 900));
    request(&install, "once app,runtimes,models restart\n");
    fake.held = u32::MAX;
    assert_eq!(close_restart(&install, &mut fake), Some(false));
    assert_eq!(shrink::pending_once(&install.state),
        Some(shrink::Once { disks: vec![Kind::App, Kind::Runtimes], restart: true }));

    fake.held = 0;
    fake.copy_read_back = Some("bad".to_owned());
    assert_eq!(close_restart(&install, &mut fake), Some(true));
    assert_eq!(compactions(&fake), ["compact runtimes.vhdx"]);
    assert_eq!(shrink::pending_once(&install.state), Some(shrink::Once { disks: vec![Kind::App], restart: false }));
    fake.copy_read_back = None;
    assert_eq!(close_restart(&install, &mut fake), Some(false));
    assert_eq!(compactions(&fake), ["compact runtimes.vhdx", "compact ext4.vhdx"]);
    assert!(shrink::pending_once(&install.state).is_none());
}

#[test]
fn a_fully_consumed_request_restarts_once_even_when_no_disk_was_shrunk() {
    for (tag, owner_error) in [("nothing-to-give-back", None), ("foreign-once", Some("disk-hard-link"))] {
        let install = bare(tag);
        let mut fake = stand_in(&install, (80, 80), (40, 40), (900, 900));
        fake.owned_error = owner_error;
        request(&install, "once app,runtimes,models restart\n");
        assert_eq!(close_restart(&install, &mut fake), Some(true));
        assert!(compactions(&fake).is_empty() && shrink::pending_once(&install.state).is_none());
        assert_eq!(close_restart(&install, &mut fake), None);
    }
}

#[test]
fn a_failed_once_rewrite_or_removal_prevents_restart() -> super::Result<()> {
    for (tag, line) in [("rewrite", "once runtimes,models restart\n"), ("remove", "once runtimes restart\n")] {
        let install = bare(tag);
        let mut fake = stand_in(&install, (80, 80), (50, 30), (900, 800));
        fake.measured[2].used = None;
        request(&install, line);
        let before = shrink::pending_once(&install.state);
        let _held = fs::OpenOptions::new().read(true).share_mode(1).open(install.state.join("shrink.once"))?;
        assert_eq!(close_restart(&install, &mut fake), Some(false));
        assert_eq!(compactions(&fake), ["compact runtimes.vhdx"]);
        assert_eq!(shrink::pending_once(&install.state), before);
    }
    Ok(())
}

#[test]
fn startup_replays_the_claim_after_a_failed_save_and_prefers_a_new_request() -> super::Result<()> {
    let install = bare("claim");
    let folder = install.state.join("application-source");
    let taken = folder.join("shrink.taken");
    for (line, target) in [("once app restart\n", "shrink.once"), ("automatic on\n", "shrink.options")] {
        let path = install.state.join(target);
        // A read handle without delete sharing prevents replacement of the destination.
        fs::write(&path, b"old")?;
        let held = fs::OpenOptions::new().read(true).share_mode(1).open(&path)?;
        assert!(request(&install, line));
        assert_eq!(fs::read_to_string(&taken)?, line);
        drop(held);
        assert!(shrink::before_start(&install.state, false).is_ok());
        assert!(!taken.exists());
        assert!(fs::read_to_string(path)?.contains(if target == "shrink.once" { "once app restart" } else { "automatic\ton" }));
    }
    fs::write(&taken, b"once app restart\n")?;
    fs::write(folder.join(shrink::REQUEST), b"once models\n")?;
    assert!(shrink::before_start(&install.state, false).is_ok());
    assert!(!taken.exists());
    assert_eq!(shrink::pending_once(&install.state), Some(shrink::Once { disks: vec![Kind::Models], restart: false }));
    Ok(())
}

#[test]
fn ready_owner_timeout_writes_status_without_refreshing_sizes() {
    let install = bare("ready-timeout");
    let mut fake = stand_in(&install, (85, 60), (50, 30), (900, 800));
    fake.owner_times_out = true;
    ready(&install, &mut fake);
    assert!(status(&install).contains("\"disks\":[]"));
    let rows = all_rows(&install);
    assert_eq!(rows.len(), 1);
    assert!(rows[0].contains("guardian.shrink.ready") && rows[0].contains("timed-out"));
}

#[test]
fn the_status_carries_what_the_app_needs_for_its_offer() {
    let install = bare("status");
    let mut fake = stand_in(&install, (85, 60), (50, 30), (900, 800));
    ready(&install, &mut fake);
    let text = status(&install);
    assert!(text.starts_with("{\"schema_version\":3,\"automatic\":\"off\",\"bytes_per_second\":273000000,\"copy_bytes_per_second\":30000000,\
        \"pending_once\":null,\"disks\":[{\"disk\":\"app\","), "{text}");
    for (disk, bytes) in [("app", 85 * G), ("runtimes", 50 * G), ("models", 900 * G)] {
        assert!(text.contains(&format!("\"disk\":\"{disk}\",\"file_bytes\":{bytes},\"baseline\":0,")), "{text}");
        let row = disk_status(&text, disk);
        assert!(row.contains(&format!("\"bytes_per_second\":null,\"needs_safety_copy\":{}", disk == "app")), "{row}");
    }
    // After a shrink: the disk file's new size, the new baseline, the measured speed (50 GiB in 5 s).
    request(&install, "once runtimes\n");
    close(&install, &mut fake);
    let text = status(&install);
    assert!(text.contains(&format!("\"bytes_per_second\":{},", 50 * G / 5)), "{text}");
    assert!(text.contains(&format!("\"disk\":\"runtimes\",\"file_bytes\":{},\"baseline\":{},", 31 * G, G)), "{text}");
}

#[test]
fn automatic_mode_caps_the_cost_and_uses_the_recent_rate_for_an_unmeasured_disk() -> super::Result<()> {
    let install = fixture("rates");
    let size = 100 * G;
    // Last close before upgrading: a slow main disk, then a fast runtime disk, and no model compaction.
    fs::write(install.state.join("shrink.guard"), format!("AGENT_ROCKO_SHRINK\t2\n\
        disk\tapp\tgeneration-1\tfile-1\t0\t1\tshrunk\tshrunk\t{size}\t{size}\t10000\t1\t\n\
        disk\truntimes\t{RUNTIME_ID}\tfile-1\t0\t1\tshrunk\tshrunk\t{size}\t{size}\t100\t2\t\n\
        disk\tmodels\t{MODEL_ID}\tfile-1\t0\t0\tnone\tnone\t0\t0\t0\t0\t\nspeed\t{G}\n"))?;
    let mut fake = stand_in(&install, (100, 51), (100, 97), (400, 397));
    request(&install, "once runtimes\n");
    close(&install, &mut fake);
    assert_eq!(compactions(&fake), ["compact runtimes.vhdx"]);
    fake.calls.clear();
    close(&install, &mut fake);
    assert_eq!(compactions(&fake), ["compact models.vhdx"]);
    ready(&install, &mut fake);
    let text = status(&install);
    assert!(text.contains(&format!("\"bytes_per_second\":{},\"copy_bytes_per_second\":", size / 10000)), "{text}");
    for (disk, speed) in [("app", size / 10000), ("runtimes", size / 5), ("models", 400 * G / 5)] {
        let row = disk_status(&text, disk);
        assert!(row.contains(&format!("\"bytes_per_second\":{speed},\"needs_safety_copy\":false")), "{row}");
    }
    fake.measured[0].used = Some(size / 2);
    fake.calls.clear();
    close(&install, &mut fake);
    assert_eq!(compactions(&fake), ["compact ext4.vhdx"], "half the disk qualifies even at its own slow rate");
    Ok(())
}

#[repr(C)]
struct CreateV1 {
    version: u32,
    unique_id: [u8; 16],
    maximum_size: u64,
    block_size: u32,
    sector_size: u32,
    parent: *const u16,
    source: *const u16,
}

#[repr(C)]
struct StorageType(u32, u32, u16, u16, [u8; 8]);

#[link(name = "virtdisk")]
unsafe extern "system" {
    fn CreateVirtualDisk(kind: *const StorageType, path: *const u16, mask: u32, descriptor: *const std::ffi::c_void,
        flags: u32, provider: u32, parameters: *const CreateV1, overlapped: *mut std::ffi::c_void,
        handle: *mut *mut std::ffi::c_void) -> u32;
}

/// A new dynamic 64 MiB VHDX, made unelevated exactly as `vhdx-compact-probe.ps1` makes it.
fn scratch_vhdx(path: &Path) -> bool {
    use std::os::windows::ffi::OsStrExt;
    use std::os::windows::io::FromRawHandle;
    let name: Vec<u16> = path.as_os_str().encode_wide().chain(Some(0)).collect();
    let kind = StorageType(3, 0xec98_4aec, 0xa0f9, 0x47e9, [0x90, 0x1f, 0x71, 0x41, 0x5a, 0x66, 0x34, 0x5b]);
    let parameters = CreateV1 { version: 1, unique_id: [0; 16], maximum_size: 64 << 20, block_size: 0, sector_size: 0,
        parent: std::ptr::null(), source: std::ptr::null() };
    let mut handle = std::ptr::null_mut();
    // SAFETY: every pointer is valid for the call; the handle a success returns is owned and closed once below.
    let created = unsafe { CreateVirtualDisk(&raw const kind, name.as_ptr(), 0x003f_0000, std::ptr::null(), 0, 0,
        &raw const parameters, std::ptr::null_mut(), &raw mut handle) };
    if created == 0 && !handle.is_null() {
        // SAFETY: as above.
        drop(unsafe { OwnedHandle::from_raw_handle(handle) });
    }
    created == 0
}

#[test]
fn the_real_copy_and_readback_verify_256_mib_with_a_short_final_piece() -> super::Result<()> {
    use std::io::Write;
    let target = std::env::var_os("CARGO_TARGET_DIR").map_or_else(|| Path::new(env!("CARGO_MANIFEST_DIR")).join("target"), PathBuf::from);
    let scratch = target.join(format!("safety-copy-{}-{}", std::process::id(), super::now_ns()?));
    fs::create_dir(&scratch)?;
    let source = scratch.join("source");
    let copy = scratch.join("copy");
    let expected = "b8bba0962fb591e3df55f07ced86962ecc704def7d0e607f283030a36a7e7c00";
    let mut file = fs::File::create_new(&source)?;
    let mut block = vec![0_u8; 1 << 20];
    for byte in 0..=255 {
        block.fill(byte);
        file.write_all(&block)?;
    }
    file.write_all(b"tail")?;
    file.sync_all()?;
    drop(file);
    let mut real = super::shrink_windows::Real::new(&scratch, "");
    let started = Instant::now();
    let copied = real.copy(&source, &copy, &mut || false);
    let read_back = real.hash(&copy, &mut || false);
    let elapsed = started.elapsed();
    fs::remove_file(source)?;
    fs::remove_file(copy)?;
    fs::remove_dir(scratch)?;
    assert_eq!(copied, Copied::Done(expected.to_owned()));
    assert_eq!(read_back.as_deref(), Some(expected));
    eprintln!("Safety copy and verification of 268435460 bytes took {elapsed:?}");
    // Catch gross I/O regressions while leaving headroom for slow drives and concurrent tests.
    assert!(elapsed < Duration::from_secs(30), "copy and verification took {elapsed:?}");
    Ok(())
}

#[test]
fn the_real_windows_side_compacts_a_stopped_scratch_vhdx_unelevated_and_copies_with_its_hash() {
    let install = fixture("real");
    let disk = install.root.join("storage").join("scratch.vhdx");
    assert!(scratch_vhdx(&disk), "Windows did not create the scratch VHDX");
    let mut real = super::shrink_windows::Real::new(&install.state, "linbox-Agent_Rocko_NoSuchShrinkTest");
    let before = real.size(&disk);
    assert!(before.is_some_and(|size| size > 0));
    // Held open by another program (as WSL holds an attached disk): refused, untouched.
    let held = fs::OpenOptions::new().read(true).share_mode(0).open(&disk);
    assert!(held.is_ok());
    assert_eq!(real.compact(&disk, &mut |percent| format!("{percent}%")), Compacted::InUse);
    assert_eq!(real.stopped(&disk), Err(Compacted::InUse));
    let facts = real.facts(&disk);
    assert!(facts.as_ref().is_some_and(|facts| Some(facts.size) == before), "facts are read while it is held");
    drop(held);
    assert_eq!(real.stopped(&disk).ok(), facts);
    assert_eq!(real.compact(&disk, &mut |percent| format!("{percent}%")), Compacted::Done);
    assert!(real.size(&disk).is_some_and(|after| after <= before.unwrap_or_default()));
    // A compaction in place keeps the file's identity, so its record stays trusted.
    assert_eq!(real.facts(&disk).map(|after| after.id), facts.map(|before| before.id));
    assert!(real.owned(&disk).is_ok(), "a disk file this user made passes the approve-once checks");
    // A file that is not a virtual disk is refused by Windows, never written.
    let not_a_disk = install.root.join("storage").join("not-a-disk.vhdx");
    fs::write(&not_a_disk, vec![7_u8; 4096]).unwrap_or_default();
    assert!(matches!(real.compact(&not_a_disk, &mut |percent| format!("{percent}%")), Compacted::Failed(_)));
    assert_eq!(fs::read(&not_a_disk).unwrap_or_default(), vec![7_u8; 4096]);
    // The safety copy's copy and hash: the same SHA-256 as the guardian's own file hash.
    let copy = install.root.join("storage").join("scratch.copy");
    let copied = real.copy(&disk, &copy, &mut || false);
    let (bytes, expected) = super::hash_file(&disk).unwrap_or_default();
    assert_eq!(copied, Copied::Done(expected.clone()));
    assert_eq!(real.size(&copy), Some(bytes));
    assert_eq!(real.hash(&copy, &mut || false), Some(expected));
    assert_eq!(real.hash(&copy, &mut || true), None, "a start's request stops the read");
    assert_eq!(real.copy(&disk, &install.root.join("storage").join("second.copy"), &mut || true), Copied::Cancelled);
    assert!(real.free(&install.state).is_some_and(|free| free > 0));
}

#[test]
fn refresh_sizes_updates_status_after_mid_session_disk_growth() {
    let install = fixture("refresh-sizes");
    let models = install.root.join("storage").join("models.vhdx");
    fs::write(&models, vec![0_u8; 4096]).unwrap_or_default();
    let mut fake = stand_in(&install, (10, 8), (0, 0), (1, 1));
    let tracked = shrink::after_ready(&install.root, &install.state, &mut fake);
    assert!(tracked.iter().any(|(kind, path)| *kind == Kind::Models && path == &models));
    // Before growth: models file_bytes is 1 GiB from Fake; real file on disk is 4096 bytes.
    assert!(shrink::refresh_sizes(&install.state, &tracked, 100));
    assert!(status(&install).contains("\"disk\":\"models\",\"file_bytes\":4096,"));
    // Unchanged size is a no-op (does not rewrite shrink.status).
    assert!(!shrink::refresh_sizes(&install.state, &tracked, 200));
    assert!(status(&install).contains("\"written_at_ns\":\"100\""));
    // Mid-session growth is reflected immediately on the next refresh tick.
    fs::write(&models, vec![0_u8; 16384]).unwrap_or_default();
    assert!(shrink::refresh_sizes(&install.state, &tracked, 300));
    let updated = status(&install);
    assert!(updated.contains("\"disk\":\"models\",\"file_bytes\":16384,"));
    assert!(updated.contains("\"written_at_ns\":\"300\""));
}
