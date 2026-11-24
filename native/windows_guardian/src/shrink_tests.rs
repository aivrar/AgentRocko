//! The automatic shrink against a stand-in for Windows and Linux: the installation is a folder in this test's own
//! target folder with small stand-in files. Nothing here trims or runs a Linux command. The last test runs the real
//! Windows side on a new 64 MiB scratch VHDX in that folder, unelevated, as the guardian's probe did.
use super::shrink::{self, Compacted, Copied, Facts, GuestDisk, Kind, Measured, ShrinkSeam};
use std::collections::BTreeMap;
use std::fs;
use std::os::windows::io::OwnedHandle;
use std::path::{Path, PathBuf};
use std::time::Duration;

const G: u64 = 1 << 30;
const MODEL_ID: &str = "0123456789abcdef0123456789abcdef";
const RUNTIME_ID: &str = "fedcba9876543210fedcba9876543210";
const MODEL_UUID: &str = "01234567-89ab-cdef-0123-456789abcdef";

struct Fake {
    calls: Vec<String>,
    asked: Vec<GuestDisk>,
    measured: Vec<Measured>,
    app: Result<PathBuf, String>,
    owned_error: Option<&'static str>,
    sizes: BTreeMap<PathBuf, u64>,
    /// A file's identity; absent: `file-1`. A test changes it to put another file at the same path.
    ids: BTreeMap<PathBuf, String>,
    /// Bumped by every write the stand-in makes to a disk file (a compaction, or Linux writing during the copy).
    written: BTreeMap<PathBuf, u64>,
    /// The main disk is written to while its safety copy is made.
    change_on_copy: bool,
    after: BTreeMap<PathBuf, u64>,
    free: u64,
    compacted: Compacted,
    copy_hash: String,
    /// What reading the copy back gives; None: the same as the copy.
    copy_read_back: Option<String>,
    /// "copy" or "compact": a new start asks the shrink to stop while that step runs.
    cancel_during: Option<&'static str>,
    cancel_file: PathBuf,
    now: u128,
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
    fn app_disk(&mut self) -> Result<PathBuf, String> {
        self.calls.push("app_disk".to_owned());
        self.app.clone()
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
        self.facts(image).ok_or(Compacted::Failed(2))
    }
    fn free(&mut self, _folder: &Path) -> Option<u64> {
        self.calls.push("free".to_owned());
        Some(self.free)
    }
    fn copy(&mut self, from: &Path, to: &Path, cancelled: &mut dyn FnMut() -> bool) -> Copied {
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
        self.calls.push(format!("hash {}", name(path)));
        Some(self.copy_read_back.clone().unwrap_or_else(|| self.copy_hash.clone()))
    }
    fn compact(&mut self, image: &Path, progress: &mut dyn FnMut(u64) -> String) -> Compacted {
        self.calls.push(format!("compact {}", name(image)));
        // Windows reports 40 % once, as `Real` would show it.
        let line = progress(40);
        self.show(&line, false, None);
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
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("target").join(format!("shrink-{test}-{}-{}",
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
    Install { root, state, app, models, runtimes }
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
    Fake { calls: Vec::new(), asked: Vec::new(), measured, app: Ok(install.app.clone()), owned_error: None, sizes,
        ids: BTreeMap::new(), written: BTreeMap::new(), change_on_copy: false, after, free: 10_000 * G, compacted: Compacted::Done, copy_hash: "a".repeat(64), copy_read_back: None,
        cancel_during: None, cancel_file: install.state.join("shrink.cancel"), now: 1_000, shown: Vec::new(),
        writing: Vec::new(), window_open: false }
}

/// One close: measure while "Linux runs", then the shrink after it. True when the release ran with the lock held.
fn close(install: &Install, fake: &mut Fake) -> bool {
    let plan = shrink::measure(&install.root, &install.state, fake);
    let Some(plan) = plan else { return false };
    let mut held = false;
    let state = install.state.clone();
    shrink::after_close(&install.root, &install.state, &plan, || held = shrink::busy(&state), fake);
    held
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
    assert!(status.starts_with("{\"schema_version\":1,\"automatic\":\"on\",\"disks\":[{\"disk\":\"app\""), "{status}");
    assert!(!install.state.join("shrink.cancel").exists());
}

#[test]
fn a_disk_with_space_to_give_back_shrinks_unelevated_and_only_again_after_new_deletions() {
    let install = fixture("success");
    let mut fake = stand_in(&install, (80, 80), (50, 30), (900, 900));
    close(&install, &mut fake);
    assert_eq!(compactions(&fake), ["compact runtimes.vhdx"]);
    assert_eq!(fake.shown, ["Runtime disk: shrinking (53.6 GB)", "Runtime disk: shrinking, 40% done"]);
    assert!(!fake.window_open, "the window closes when the shrink ends");
    let row = row_for(&shrink_rows(&install), "runtimes").to_owned();
    assert!(row.contains("\"outcome\":\"shrunk\"") && row.contains(&format!("\"size_before\":\"{}\"", 50 * G))
        && row.contains(&format!("\"size_after\":\"{}\"", 31 * G)) && row.contains("\"seconds\":\"5\""), "{row}");
    assert!(status(&install).contains("\"disk\":\"runtimes\",\"outcome\":\"shrunk\""));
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
        "Main disk: shrinking (91.2 GB)", "Main disk: shrinking, 40% done"]);
    assert_eq!(fake.writing, ["ext4-generation-1.vhdx.partial"], "the copy's written size is on screen");
    assert_eq!(fake.calls.last().map(String::as_str), Some("hide"));
    assert!(row_for(&shrink_rows(&install), "app").contains("\"outcome\":\"shrunk\""));
    assert!(all_rows(&install).iter().any(|row| row.contains("guardian.shrink.safety-copy") && row.contains("\"made\"")));
    assert!(status(&install).contains("\"safety_copy\":\"ext4-generation-1.vhdx\""));
    // A later shrink of a disk that shrank once needs no copy.
    fake.calls.clear();
    fake.measured[0].used = Some(50 * G);
    close(&install, &mut fake);
    assert!(!fake.calls.iter().any(|call| call.starts_with("copy")) && compactions(&fake) == ["compact ext4.vhdx"]);
    shrink::after_ready(&install.state);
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
    shrink::after_ready(&install.state);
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
    assert!(shrink::wait_for_shrink(&install.state, false, Duration::from_millis(10)));
    assert!(holder.join().unwrap_or(false), "the start asked the shrink to stop");
    assert!(!install.state.join("shrink.cancel").exists() && !shrink::busy(&install.state));
    assert!(all_rows(&install).iter().any(|row| row.contains("guardian.shrink.wait") && row.contains("\"waited\"")));
    assert!(!shrink::wait_for_shrink(&install.state, false, Duration::from_millis(10)), "no shrink, no wait");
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
    shrink::after_ready(&install.state);
    let guard = fs::read_to_string(install.state.join("shrink.guard")).unwrap_or_default();
    assert!(guard.contains("disk\tapp\tgeneration-1\t") && guard.contains("\t1\tshrunk\t"), "{guard}");
    // As if the power went during the next compaction of the main disk.
    fs::write(install.state.join("shrink.guard"), format!("{guard}in_progress\tapp\n")).unwrap_or_default();
    fs::write(install.state.join("shrink-safety/ext4-generation-1.vhdx.partial"), b"half").unwrap_or_default();
    shrink::before_start(&install.state, false);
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
fn the_switch_is_on_by_default_and_ar_turns_it_off_and_on_by_request() {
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
    assert_eq!(shrink::testing::guard_round_trip(good.as_bytes()).as_deref(), Some(good));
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
    shrink::after_ready(&install.state);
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
    shrink::after_ready(&install.state);
    fake.calls.clear();
    close(&install, &mut fake);
    assert!(fake.calls.iter().any(|call| call == "copy ext4.vhdx"), "a new main disk gets its safety copy first");
    assert_eq!(compactions(&fake), ["compact ext4.vhdx", "compact runtimes.vhdx"]);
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
    shrink::after_ready(&install.state);
    assert!(!copy.exists());
    fake.calls.clear();
    close(&install, &mut fake);
    assert!(fake.calls.iter().any(|call| call == "copy ext4.vhdx") && compactions(&fake) == ["compact ext4.vhdx"]);
}

#[test]
fn a_finished_copy_the_record_lost_is_adopted_never_written_over_and_removed_at_ready() {
    let install = fixture("adopt");
    let folder = install.state.join("shrink-safety");
    fs::create_dir_all(&folder).unwrap_or_default();
    let lost = folder.join("ext4-generation-1.vhdx");
    fs::write(&lost, b"old copy").unwrap_or_default();
    let mut fake = stand_in(&install, (85, 60), (40, 40), (900, 900));
    close(&install, &mut fake);
    assert!(!fake.calls.iter().any(|call| call.starts_with("copy")) && compactions(&fake).is_empty(),
        "{:?}", fake.calls);
    assert!(row_for(&shrink_rows(&install), "app").contains("safety-copy-pending"));
    assert_eq!(fs::read(&lost).unwrap_or_default(), b"old copy");
    assert!(status(&install).contains("\"safety_copy\":\"ext4-generation-1.vhdx\""));
    assert!(all_rows(&install).iter().any(|row| row.contains("guardian.shrink.safety-copy") && row.contains("\"adopted\"")));
    shrink::after_ready(&install.state);
    assert!(!lost.exists());
    // One no close reached (the main disk had nothing to give back) goes at the next ready too.
    let other = folder.join("ext4-generation-0.vhdx");
    fs::write(&other, b"older copy").unwrap_or_default();
    shrink::after_ready(&install.state);
    assert!(!other.exists() && status(&install).contains("\"safety_copy\":null"));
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
fn the_real_windows_side_compacts_a_stopped_scratch_vhdx_unelevated_and_copies_with_its_hash() {
    use std::os::windows::fs::OpenOptionsExt;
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