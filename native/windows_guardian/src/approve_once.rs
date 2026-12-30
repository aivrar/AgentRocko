//! GC P4, "approve once" (baby step 7). Approval during first disk setup or in Settings lets a Windows task
//! attach this installation's disks without a prompt.
//!
//! The protection is that only an administrator can change what the task runs: the attach program and its
//! settings live in a folder under Program Files that only administrators can change, the task runs at the highest
//! level, and only an administrator can change such a task. The program takes no arguments and does every check
//! itself (`attach_core.rs`). The guardian's own look at the task and the hashes below runs unelevated: it is a
//! convenience that picks the fallback and fills the row, not the protection, and a passed look never skips any
//! check inside the program. When the task is missing, changed or fails, Windows is asked as before (P3).
use super::attach_core::{HEADER as SETTINGS_HEADER, RESULT_HEADER};
use super::elevation::Asked;
use super::startup_status::Status;
use super::windows_seam::{self, Seam};
use super::{Path, Result, append_event, fail, hex_sha256, read_bounded};
use super::model_volume::parse_volume;
use std::collections::BTreeSet;
use std::ffi::OsStr;
use std::fs;
use std::os::windows::fs::MetadataExt;
use std::path::PathBuf;
use std::sync::OnceLock;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

/// The attach program, built from `src/bin/attach.rs` by `build.rs` and carried inside the guardian.
pub const PROGRAM: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/agent-rocko-attach.exe"));
const PROGRAM_NAME: &str = "agent-rocko-attach.exe";
const SETTINGS_NAME: &str = "attach.cfg";
// Before the task recorded the approved hash. Extracted from qualified guardians 4d6feae9 and 602670f8.
const LEGACY_V1_HASHES: [&str; 2] = [
    "17284daced1f2685634d0316469e9b78101c54a170903915746e82742ccf37f1",
    "8a6161bcfeb34b5be4e3e346733fbf0112d0db67186238a398705ef06ff5b28f",
];
const RESULT_NAME: &str = "attach-result";
const EVENT: &str = "guardian.model-storage.approve-once";
pub const NOTE: &str = "Approve once is on, but its Windows task is missing, changed or failed; Windows was asked \
    instead. Turn it off and on in Settings to repair.";
static NOTED: AtomicBool = AtomicBool::new(false);

pub fn program_sha256() -> Result<&'static str> {
    static HASH: OnceLock<String> = OnceLock::new();
    if let Some(hash) = HASH.get() {
        return Ok(hash);
    }
    let hash = hex_sha256(PROGRAM)?;
    Ok(HASH.get_or_init(|| hash))
}

/// This installation's short name, from the same install-root hash the guardian mutex uses.
pub fn id8(install_root: &Path) -> Result<String> {
    Ok(hex_sha256(install_root.as_os_str().to_string_lossy().as_bytes())?[..8].to_owned())
}

pub fn task_name(id8: &str) -> String {
    format!("\\Agent Rocko\\Attach disks {id8}")
}

fn home(seam: &mut dyn Seam, install_root: &Path) -> Option<PathBuf> {
    let own = id8(install_root).ok()?;
    seam.program_files().map(|files| files.join("Agent Rocko").join(format!("attach-{own}")))
}

/// This installation's disks: the model disk, then the runtime disk when one is configured.
fn disks(install_root: &Path) -> Result<Vec<(&'static str, String)>> {
    let storage = install_root.join("storage");
    let models = parse_volume(&read_bounded(&storage.join("models.guard"), 1024)?, "AGENT_ROCKO_MODEL_VOLUME\t1")?;
    let mut disks = vec![("models", models.id)];
    let runtimes = storage.join("runtimes.guard");
    if runtimes.exists() || runtimes.is_symlink() {
        disks.push(("runtimes", parse_volume(&read_bounded(&runtimes, 1024)?, "AGENT_ROCKO_RUNTIME_VOLUME\t1")?.id));
    }
    Ok(disks)
}

/// The program's settings, as `attach_core::parse` reads them.
pub fn settings_text(sid: &str, install_root: &Path, disks: &[(&str, String)]) -> String {
    let mut text = format!("{SETTINGS_HEADER}\nuser_sid\t{sid}\ninstall_root\t{}\n", install_root.display());
    for (kind, id) in disks {
        text.push_str(&["disk\t", kind, "\t", id, "\n"].concat());
    }
    text
}

fn escape(text: &str) -> String {
    text.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;").replace('"', "&quot;").replace('\'', "&apos;")
}

fn unescape(text: &str) -> String {
    text.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&apos;", "'").replace("&amp;", "&")
}

// The administrator-protected task pins the exact bytes installed at approval. Bind that pin to both wire
// versions, so a new guardian can reuse it only while it speaks the same protocol.
fn approval(hash: &str) -> String {
    format!("{} / {} / SHA-256 {hash}", SETTINGS_HEADER.replace('\t', " "), RESULT_HEADER.replace('\t', " "))
}

/// The task: this user, highest run level, interactive token only (no stored password), no trigger (on demand
/// only), one instance, a 5-minute limit, and one action: the fixed program with no arguments.
pub fn task_xml(sid: &str, program: &Path, system: &Path) -> Result<String> {
    let lines = [
        "<?xml version=\"1.0\" encoding=\"UTF-16\"?>".to_owned(),
        "<Task version=\"1.2\" xmlns=\"http://schemas.microsoft.com/windows/2004/02/mit/task\">".to_owned(),
        "  <RegistrationInfo>".to_owned(),
        "    <Description>Agent Rocko approve once: attaches this installation's disks without a Windows prompt. \
            Turn it off in Agent Rocko's Settings.</Description>".to_owned(),
        format!("    <Documentation>{}</Documentation>", approval(program_sha256()?)),
        "  </RegistrationInfo>".to_owned(),
        "  <Principals>".to_owned(),
        "    <Principal id=\"Author\">".to_owned(),
        format!("      <UserId>{}</UserId>", escape(sid)),
        "      <LogonType>InteractiveToken</LogonType>".to_owned(),
        "      <RunLevel>HighestAvailable</RunLevel>".to_owned(),
        "    </Principal>".to_owned(),
        "  </Principals>".to_owned(),
        "  <Settings>".to_owned(),
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>".to_owned(),
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>".to_owned(),
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>".to_owned(),
        "    <AllowHardTerminate>true</AllowHardTerminate>".to_owned(),
        "    <StartWhenAvailable>false</StartWhenAvailable>".to_owned(),
        "    <AllowStartOnDemand>true</AllowStartOnDemand>".to_owned(),
        "    <Enabled>true</Enabled>".to_owned(),
        "    <Hidden>false</Hidden>".to_owned(),
        "    <ExecutionTimeLimit>PT5M</ExecutionTimeLimit>".to_owned(),
        "    <Priority>7</Priority>".to_owned(),
        "  </Settings>".to_owned(),
        "  <Actions Context=\"Author\">".to_owned(),
        "    <Exec>".to_owned(),
        format!("      <Command>{}</Command>", escape(&program.to_string_lossy())),
        format!("      <WorkingDirectory>{}</WorkingDirectory>", escape(&system.to_string_lossy())),
        "    </Exec>".to_owned(),
        "  </Actions>".to_owned(),
        "</Task>".to_owned(),
    ];
    Ok(lines.join("\r\n") + "\r\n")
}

/// schtasks prints UTF-16 or the console's 8-bit text; both are read.
fn decode(raw: &[u8]) -> String {
    if raw.len() >= 2 && (raw[1] == 0 || raw.starts_with(&[0xff, 0xfe])) {
        let units: Vec<u16> = raw.chunks_exact(2).map(|pair| u16::from_le_bytes([pair[0], pair[1]])).collect();
        String::from_utf16_lossy(&units).trim_start_matches('\u{feff}').to_owned()
    } else {
        String::from_utf8_lossy(raw).into_owned()
    }
}

fn tag(xml: &str, name: &str) -> Option<String> {
    let start = xml.find(&format!("<{name}>"))? + name.len() + 2;
    let end = start + xml[start..].find(&format!("</{name}>"))?;
    Some(unescape(xml[start..end].trim()))
}

/// The unelevated look at the registered task: this user, highest level, exactly one action, which is the fixed
/// program with no arguments.
pub fn task_fits(xml: &str, program: &Path, sid: &str, account: &str) -> std::result::Result<(), &'static str> {
    let count = |needle: &str| xml.matches(needle).count();
    if count("<Exec>") != 1 || count("<Exec ") != 0 || ["<ComHandler", "<SendEmail", "<ShowMessage"]
        .iter().any(|other| xml.contains(other)) {
        return Err("actions");
    }
    if xml.contains("<Arguments") {
        return Err("arguments");
    }
    let command = tag(xml, "Command").map(|command| command.trim_matches('"').to_lowercase());
    if command != Some(program.to_string_lossy().to_lowercase()) {
        return Err("program");
    }
    let user = tag(xml, "UserId").unwrap_or_default();
    if count("<Principal ") + count("<Principal>") != 1
        || !(user == sid || (!account.is_empty() && user.eq_ignore_ascii_case(account))) {
        return Err("user");
    }
    if tag(xml, "RunLevel").as_deref() != Some("HighestAvailable") {
        return Err("run-level");
    }
    Ok(())
}

/// What the unelevated look found.
#[derive(Debug, PartialEq, Eq)]
pub enum Look {
    Ready,
    Missing,
    Changed(&'static str),
}

pub fn look(install_root: &Path, seam: &mut dyn Seam) -> Look {
    let (Some(home), Some((sid, account))) = (home(seam, install_root), seam.user()) else {
        return Look::Missing;
    };
    let Ok(own) = id8(install_root) else { return Look::Missing };
    let name = task_name(&own);
    let Some((0, xml)) = seam.schtasks(&[OsStr::new("/query"), OsStr::new("/tn"), OsStr::new(&name),
        OsStr::new("/xml")]) else {
        return Look::Missing;
    };
    let xml = decode(&xml);
    if let Err(what) = task_fits(&xml, &home.join(PROGRAM_NAME), &sid, &account) {
        return Look::Changed(what);
    }
    let Ok(bytes) = read_bounded(&home.join(PROGRAM_NAME), 16 * 1024 * 1024) else {
        return Look::Changed("program");
    };
    let Ok(hash) = hex_sha256(&bytes) else {
        return Look::Changed("program");
    };
    let legacy = !xml.contains("<Documentation") && SETTINGS_HEADER == "AGENT_ROCKO_ATTACH\t1"
        && RESULT_HEADER == "AGENT_ROCKO_ATTACH_RESULT\t1"
        && (program_sha256().is_ok_and(|own| hash == own) || LEGACY_V1_HASHES.contains(&hash.as_str()));
    if !legacy && tag(&xml, "Documentation").as_deref() != Some(&approval(&hash)) {
        return Look::Changed("program");
    }
    let expected = disks(install_root).map(|disks| settings_text(&sid, install_root, &disks));
    match (read_bounded(&home.join(SETTINGS_NAME), 4096), expected) {
        (Ok(raw), Ok(text)) if raw == text.as_bytes() => Look::Ready,
        _ => Look::Changed("settings"),
    }
}

fn read_result(home: &Path) -> Option<(u128, u32)> {
    let raw = read_bounded(&home.join(RESULT_NAME), 512).ok()?;
    let text = String::from_utf8(raw).ok()?;
    let mut lines = text.lines();
    if lines.next()? != RESULT_HEADER {
        return None;
    }
    let finished = lines.next()?.strip_prefix("finished_ns\t")?.parse().ok()?;
    let code = lines.next()?.strip_prefix("exit_code\t")?.parse().ok()?;
    Some((finished, code))
}

/// Runs the task and waits for the program's result file, up to the task's own limit. Err holds one short reason.
pub fn run_task(install_root: &Path, seam: &mut dyn Seam) -> std::result::Result<(), String> {
    let home = home(seam, install_root).ok_or_else(|| "program-files".to_owned())?;
    let started = seam.now_ns();
    let name = task_name(&id8(install_root).map_err(|_| "hash".to_owned())?);
    match seam.schtasks(&[OsStr::new("/run"), OsStr::new("/tn"), OsStr::new(&name)]) {
        Some((0, _)) => {}
        Some((code, _)) => return Err(format!("run-{code}")),
        None => return Err("run".to_owned()),
    }
    for _ in 0..620 {
        if let Some((finished, code)) = read_result(&home) && finished > started {
            return if code == 0 { Ok(()) } else { Err(format!("exit-{code}")) };
        }
        seam.sleep(Duration::from_millis(500));
    }
    Err("no-result".to_owned())
}

/// P4 before Windows is asked: true when the task attached the disks. With the option off, nothing runs and no row
/// is written. Otherwise one row: used, missing, changed or failed; the window says so once per launch.
pub fn attached_without_asking(root: &Path, feedback: Option<&Status>, seam: &mut dyn Seam) -> bool {
    let state_root = root.join("guardian-state");
    if !super::options::read(&state_root).approve_once {
        return false;
    }
    let (outcome, detail) = match look(root, seam) {
        Look::Ready => match run_task(root, seam) {
            Ok(()) => {
                let _ = append_event(&state_root, EVENT, "used", &[]);
                return true;
            }
            Err(reason) => ("failed", reason),
        },
        Look::Missing => ("missing", String::new()),
        Look::Changed(what) => ("changed", what.to_owned()),
    };
    let _ = append_event(&state_root, EVENT, outcome, &[("detail", detail)]);
    if !NOTED.swap(true, Ordering::SeqCst) && let Some(status) = feedback {
        status.note(NOTE.to_owned());
    }
    false
}

fn is_link(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|meta| meta.file_type().is_symlink() || meta.file_attributes() & 0x400 != 0)
}

/// Removes one approve-once folder; never follows a link.
fn remove_home(folder: &Path) -> Result<()> {
    if !folder.exists() && !folder.is_symlink() {
        return Ok(());
    }
    if is_link(folder) {
        return Err(fail("The approve-once folder is a link; nothing was removed"));
    }
    fs::remove_dir_all(folder)?;
    Ok(())
}

/// The `attach-<id8>` names in Program Files\Agent Rocko (id8 only). The unelevated guardian lists them before and
/// after the person's prompt and writes the rows for leftovers the elevated side removed.
pub fn homes(seam: &mut dyn Seam) -> BTreeSet<String> {
    let Some(base) = seam.program_files().map(|folder| folder.join("Agent Rocko")) else { return BTreeSet::new() };
    let Ok(entries) = fs::read_dir(base) else { return BTreeSet::new() };
    entries.flatten().filter_map(|entry| entry.file_name().to_str()?.strip_prefix("attach-").map(str::to_owned))
        .filter(|id| id.len() == 8 && id.bytes().all(|byte| byte.is_ascii_hexdigit())).collect()
}

/// The elevated registrar removes stale installations. Its unelevated caller records what disappeared.
pub fn record_removals(root: &Path, before: &BTreeSet<String>, seam: &mut dyn Seam) {
    let Ok(own) = id8(root) else { return };
    for gone in before.difference(&homes(seam)).filter(|id| **id != own) {
        let _ = append_event(&root.join("guardian-state"), "guardian.options.approve-once", "stale-removed",
            &[("id8", gone.clone())]);
    }
}

/// An installation is gone when the drive its root names is there and the root is not. A drive that is absent (an
/// unplugged disk) says nothing, so its installation is kept.
fn installation_gone(root: &Path) -> bool {
    root.ancestors().last().is_some_and(|drive| drive.has_root() && drive.exists()) && !root.exists()
}

/// Removes the tasks and folders of installations that are gone (moved or deleted). Runs only inside an elevated
/// register or unregister, which the person asked for, and writes nothing under any installation: the asking
/// guardian writes the rows. Another installation that still exists, or whose drive is absent, is never touched.
fn remove_stale(base: &Path, own: &str, seam: &mut dyn Seam) {
    let Ok(entries) = fs::read_dir(base) else { return };
    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        let Some(other) = name.strip_prefix("attach-") else { continue };
        if other == own || other.len() != 8 || !other.bytes().all(|byte| byte.is_ascii_hexdigit()) {
            continue;
        }
        let root = read_bounded(&entry.path().join(SETTINGS_NAME), 4096).ok()
            .and_then(|raw| String::from_utf8(raw).ok())
            .and_then(|text| text.lines().nth(2).and_then(|line| line.strip_prefix("install_root\t").map(str::to_owned)));
        if !root.is_some_and(|root| installation_gone(Path::new(&root))) {
            continue;
        }
        let _ = seam.schtasks(&[OsStr::new("/delete"), OsStr::new("/tn"), OsStr::new(&task_name(other)),
            OsStr::new("/f")]);
        let _ = remove_home(&entry.path());
    }
}

fn utf16_with_bom(text: &str) -> Vec<u8> {
    [0xff_u8, 0xfe].into_iter().chain(text.encode_utf16().flat_map(u16::to_le_bytes)).collect()
}

fn validate_install_root(install_root: &Path) -> Result<()> {
    let Some(text) = install_root.to_str() else {
        return Err(fail(
            "Approve once requires a valid UTF-8 local folder path (for example, E:\\AgentRocko)",
        ));
    };
    if super::attach_core::plain_root(text).is_some() {
        return Ok(());
    }
    if text.len() > 240 {
        return Err(fail(format!(
            "Approve once requires the installation folder path to be at most 240 UTF-8 bytes (currently {} bytes); move Agent Rocko to a shorter local folder path",
            text.len()
        )));
    }
    if install_root.parent().is_none() || text.ends_with('\\') {
        return Err(fail(
            "Approve once cannot be used from a drive root or a path ending with '\\'; place Agent Rocko in a subfolder (for example, E:\\AgentRocko)",
        ));
    }
    Err(fail(
        "Approve once requires a plain local folder path (drive letter and ordinary subfolder names; no network share, '\\\\?\\' prefix, '/' or '..')",
    ))
}

/// `--guardian-register-attach <sid>`, run elevated behind the one Windows prompt the person answered.
pub fn register(install_root: &Path, expected_sid: &str, seam: &mut dyn Seam) -> Result<()> {
    let (sid, _) = seam.user().ok_or_else(|| fail("Cannot read this Windows user's identity"))?;
    if sid != expected_sid {
        return Err(fail("Approve once must be set up by the same Windows user who runs Agent Rocko"));
    }
    validate_install_root(install_root)?;
    let disks = disks(install_root)?;
    let settings = settings_text(&sid, install_root, &disks);
    if super::attach_core::parse(settings.as_bytes()).is_none() {
        return Err(fail("Approve once settings failed validation; nothing was set up"));
    }
    let base = seam.program_files().ok_or_else(|| fail("Cannot find Program Files"))?.join("Agent Rocko");
    fs::create_dir_all(&base)?;
    if is_link(&base) {
        return Err(fail("The Agent Rocko folder in Program Files is a link; nothing was set up"));
    }
    let own = id8(install_root)?;
    remove_stale(&base, &own, seam);
    let home = base.join(format!("attach-{own}"));
    remove_home(&home)?;
    if !seam.admin_folder(&home, &sid) {
        return Err(fail("Could not create the approve-once folder"));
    }
    let program = home.join(PROGRAM_NAME);
    fs::write(&program, PROGRAM)?;
    if hex_sha256(&fs::read(&program)?)? != program_sha256()? {
        let _ = remove_home(&home);
        return Err(fail("The written attach program differs from the one in the guardian; nothing was set up"));
    }
    fs::write(home.join(SETTINGS_NAME), settings)?;
    let definition = home.join("task.xml");
    let system = windows_seam::system_folder().ok_or_else(|| fail("Cannot find System32"))?;
    fs::write(&definition, utf16_with_bom(&task_xml(&sid, &program, &system)?))?;
    let created = seam.schtasks(&[OsStr::new("/create"), OsStr::new("/tn"), OsStr::new(&task_name(&own)),
        OsStr::new("/xml"), definition.as_os_str(), OsStr::new("/f")]);
    let _ = fs::remove_file(&definition);
    match created {
        Some((0, _)) => Ok(()),
        other => {
            let _ = remove_home(&home);
            Err(fail(format!("Windows did not register the approve-once task (code {})",
                other.map_or(-1, |(code, _)| code))))
        }
    }
}

/// `--guardian-unregister-attach`, run elevated: removes the task and the folder; confirms the task is gone.
pub fn unregister(install_root: &Path, seam: &mut dyn Seam) -> Result<()> {
    let base = seam.program_files().ok_or_else(|| fail("Cannot find Program Files"))?.join("Agent Rocko");
    let own = id8(install_root)?;
    let name = task_name(&own);
    let _ = seam.schtasks(&[OsStr::new("/delete"), OsStr::new("/tn"), OsStr::new(&name), OsStr::new("/f")]);
    remove_home(&base.join(format!("attach-{own}")))?;
    remove_stale(&base, &own, seam);
    if fs::read_dir(&base).is_ok_and(|mut entries| entries.next().is_none()) {
        let _ = fs::remove_dir(&base);
    }
    if let Some((0, _)) = seam.schtasks(&[OsStr::new("/query"), OsStr::new("/tn"), OsStr::new(&name)]) {
        return Err(fail("Windows still lists the approve-once task"));
    }
    Ok(())
}

/// The requesting side: one prompt runs register or unregister elevated.
pub fn ask_register(seam: &mut dyn Seam, on: bool) -> Asked {
    if on {
        match seam.user() {
            Some((sid, _)) => seam.elevate(&format!("--guardian-register-attach {sid}")),
            None => Asked::Failed(0),
        }
    } else {
        seam.elevate("--guardian-unregister-attach")
    }
}
