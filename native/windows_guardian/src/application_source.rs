//! Exact ordinary-source updates using the existing stopped-app transaction.
use super::{ActiveState, Path, PathBuf, Result, WslDistroConfig, append_event,
    atomic_write, fail, merge_wslenv, read_bounded, validate_sha256};
use super::source_fingerprint;
use super::startup_progress::{self, Finished, Limits};
use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::os::windows::process::CommandExt;
use std::os::windows::fs::MetadataExt;
use std::process::{Command, Stdio};

const HEADER: &str = "AGENT_ROCKO_APPLICATION_SOURCE_UPDATE\t1";
const ROLLBACK_REASON_HEADER: &str = "AGENT_ROCKO_APPLICATION_SOURCE_ROLLBACK\t1";
const HELPER_LIMITS: Limits = Limits::standard(startup_progress::HELPER_CEILING);
const MAX_HELPER_LOG_BYTES: u64 = 1024 * 1024;
const MAX_LAUNCH_LOG_BYTES: u64 = 16 * 1024 * 1024;
const HELPER: &[u8] = include_bytes!("../../../packaging/linux/update_application_source.py");
/// The checkout a prepared startup request was planned from, until that request ends.
const SNAPSHOT: &str = "startup-fingerprint.pending";
/// A policy refusal (`exit 3`) and the exact state it described: an unchanged start is refused again at once.
const REFUSAL: &str = "startup-refusal-fingerprint";
/// Marks a saved refusal keyed to the immutable build and catalog inputs instead of the whole checkout.
const IMMUTABLE_REFUSAL: &str = "immutable-config\t";
const CHECK_LOG: &str = "application-source/startup-check.log";

pub const fn catalog_validation_code() -> &'static str {
    include_str!("../../../src/agent_rocko/catalog_overlay.py")
}

fn helper_bytes() -> Vec<u8> {
    [catalog_validation_code().as_bytes(), b"\n",
        include_bytes!("../../../src/agent_rocko/source_tree_identity.py"), b"\n",
        include_bytes!("../../../src/agent_rocko/engine_source_updates.py"), b"\n", HELPER].concat()
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RollbackReason {
    ApplyFailed,
    InterruptedUpdate,
    HealthFailed,
    BackendLost,
    SetupFailed,
    SourceUpdateStartFailed,
}

impl RollbackReason {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::ApplyFailed => "apply-failed",
            Self::InterruptedUpdate => "interrupted-update",
            Self::HealthFailed => "health-failed",
            Self::BackendLost => "backend-lost",
            Self::SetupFailed => "setup-failed",
            Self::SourceUpdateStartFailed => "source-update-start-failed",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Request {
    pub id: String,
    pub build: String,
    pub revision: String,
    pub checkpoint: String,
}

fn parse(raw: &[u8]) -> Result<Request> {
    let text = std::str::from_utf8(raw).map_err(|_| fail("Invalid application update encoding"))?;
    let mut lines = text.lines();
    if lines.next() != Some(HEADER) { return Err(fail("Invalid application update header")); }
    let mut fields = BTreeMap::new();
    for line in lines {
        let (key, value) = line.split_once('\t').ok_or_else(|| fail("Invalid application update field"))?;
        if fields.insert(key, value).is_some() { return Err(fail("Duplicate application update field")); }
    }
    let get = |key| fields.get(key).copied().ok_or_else(|| fail("Missing application update field"));
    let id = get("request_id")?;
    let checkpoint = get("checkpoint_id")?;
    if fields.len() != 4 || [id, checkpoint].iter().any(|value| value.is_empty() || value.len() > 128
        || !value.bytes().all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))) {
        return Err(fail("Invalid application update request/checkpoint identity"));
    }
    let build = get("base_build_id")?;
    validate_sha256(build.strip_prefix("build-").ok_or_else(|| fail("Invalid application update build"))?, "build")?;
    let revision = get("manifest_sha256")?;
    validate_sha256(revision, "application source revision")?;
    Ok(Request { id: id.into(), build: build.into(), revision: revision.into(), checkpoint: checkpoint.into() })
}

fn root(state: &Path) -> Result<PathBuf> {
    let path = state.join("application-source");
    checked(state, &path)?;
    fs::create_dir_all(&path)?;
    Ok(path)
}

fn checked(state: &Path, path: &Path) -> Result<()> {
    if path == state || !path.starts_with(state) { return Err(fail("Application update path escaped state")); }
    for ancestor in path.ancestors().take_while(|part| part.starts_with(state)) {
        match fs::symlink_metadata(ancestor) {
            Ok(metadata) if metadata.file_attributes() & 0x400 != 0 => return Err(fail("Linked application update path")),
            Ok(_) => {},
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {},
            Err(error) => return Err(error.into()),
        }
    }
    Ok(())
}

fn read(state: &Path, name: &str) -> Result<Option<Request>> {
    // Reading never creates the folder: `--guardian-status` reads through here
    // without owning the installation.
    let directory = state.join("application-source");
    checked(state, &directory)?;
    let path = directory.join(name);
    if !path.exists() && !path.is_symlink() { return Ok(None); }
    checked(state, &path)?;
    Ok(Some(parse(&read_bounded(&path, 4096)?)?))
}

pub fn pending(state: &Path) -> bool {
    let path = state.join("application-source/pending.guard");
    path.exists() || path.is_symlink()
}

pub fn expected_revision(state: &Path) -> Result<Option<String>> {
    Ok(read(state, "active.guard")?.map(|request| request.revision))
}

pub fn prepare_runtime(state: &Path, command: &mut Command) -> Result<()> {
    let directory = root(state)?;
    let helper = directory.join("worker.py");
    checked(state, &helper)?;
    atomic_write(&helper, &helper_bytes())?;
    command.env("AGENT_ROCKO_SOURCE_UPDATE_HELPER_SHA256", super::hex_sha256(&helper_bytes())?);
    Ok(())
}

fn open_shared_log(path: &Path) -> Result<fs::File> {
    if path.exists() {
        fs::remove_file(path)?;
    }
    // WSL stdout and stderr can have independent offsets into the same file.
    Ok(fs::OpenOptions::new().create(true).append(true).open(path)?)
}

// Same source-helper deadlines as before. Resolve an exit racing the deadline
// before treating it as a failed operation that can authorize rollback.
fn wait_source(command: &mut Command, log: &Path) -> Result<Finished> {
    let (mut child, job) = super::runtime_job::RuntimeJob::spawn(command)?;
    let outcome = startup_progress::wait_for_log(&mut child, log, HELPER_LIMITS)
        .map_err(|_| std::io::Error::other(super::helper::Unsettled))?;
    if let Finished::Stalled(_) = outcome {
        if let Some(exit) = child.try_wait()? { return Ok(Finished::Exited(exit)); }
        job.retire().map_err(|_| std::io::Error::other(super::helper::Unsettled))?;
        if let Some(exit) = child.try_wait()? && exit.success() { return Ok(Finished::Exited(exit)); }
        if !super::confirm_linux_stopped(&[log], false) {
            return Err(std::io::Error::other(super::helper::Unsettled).into());
        }
    }
    Ok(outcome)
}

fn execute(state: &Path, config: &WslDistroConfig, request: &Request, action: &str) -> Result<()> {
    let helper = root(state)?.join("worker.py");
    checked(state, &helper)?;
    atomic_write(&helper, &helper_bytes())?;
    let mut wslenv = merge_wslenv(env::var_os("WSLENV"));
    wslenv.push(":AGENT_ROCKO_SOURCE_UPDATE_HELPER/pu");
    let mut command = Command::new("wsl.exe");
    command.args(["-d", &config.distro_name, "-u", "root", "--exec",
        "/usr/local/bin/python3.14", "-I", "-B", "-c",
        "import os,runpy;runpy.run_path(os.environ['AGENT_ROCKO_SOURCE_UPDATE_HELPER'],run_name='__main__')",
        action, "--bundle", &format!("/var/lib/agent-rocko/application-updates/bundles/{}", request.id),
        "--manifest-sha256", &request.revision]);
    let log = root(state)?.join("transaction.log");
    checked(state, &log)?;
    super::rotate_diagnostic_log(&log, 0)?;
    let output = open_shared_log(&log)?;
    command.env("WSLENV", wslenv).env("AGENT_ROCKO_SOURCE_UPDATE_HELPER", &helper)
        .creation_flags(0x0800_0000).stdin(Stdio::null())
        .stderr(output.try_clone()?).stdout(output);
    match wait_source(&mut command, &log)? {
        Finished::Exited(status) if status.success() => Ok(()),
        Finished::Exited(_) => Err(fail("Stopped application source transaction refused")),
        Finished::Stalled(reason) => {
            append_event(state, "guardian.application-source.transaction", reason,
                &[("action", action.to_owned()), ("log", "application-source/transaction.log".to_owned())])?;
            Err(fail("Application update helper stopped making progress; recovery required"))
        }
    }
}

fn retained_notice(state: &Path, directory: &Path) -> Result<()> {
    let retained = directory.join("retained-differences.json");
    if retained.is_file() {
        checked(state, &retained)?;
        let bytes = read_bounded(&retained, 65536)?;
        if bytes != b"{\"retained_differences\":[]}\n" {
            append_event(state, "guardian.application-source.retained-config", "notice",
                &[("details", "application-source/retained-differences.json".to_owned()),
                  ("sha256", super::hex_sha256(&bytes)?)])?;
        }
    }
    Ok(())
}

fn stored_key(directory: &Path) -> Option<String> {
    let raw = read_bounded(&directory.join("startup-fingerprint"), 128).ok()?;
    String::from_utf8(raw).ok()
}

/// True only when a saved check still describes both sides exactly.
fn unchanged_since_check(directory: &Path, checkout: Option<&str>, build: &str, helper: &str) -> bool {
    let (Some(checkout), Some(installed)) = (checkout, source_fingerprint::installed(directory)) else {
        return false;
    };
    source_fingerprint::key(checkout, &installed, build, helper)
        .is_some_and(|key| stored_key(directory).as_deref() == Some(key.as_str()))
}

fn remember_check(directory: &Path, log: &Path, checkout: Option<&str>, build: &str, helper: &str) -> Result<()> {
    let settled = read_bounded(log, MAX_HELPER_LOG_BYTES).is_ok_and(|raw| source_fingerprint::settled(&raw));
    if let (true, Some(checkout), Some(installed)) = (settled, checkout, source_fingerprint::installed(directory))
        && let Some(key) = source_fingerprint::key(checkout, &installed, build, helper) {
        atomic_write(&directory.join("startup-fingerprint"), key.as_bytes())?;
    }
    Ok(())
}

fn remove_refusal(directory: &Path) {
    // Advisory, like the key: a refusal key that survives still holds the whole state it described.
    let _ = fs::remove_file(directory.join(REFUSAL));
}

fn valid_reason(reason: &str) -> bool {
    !reason.is_empty() && reason.len() <= 1024 && reason.bytes().all(|b| (32..=126).contains(&b))
}

/// The refusal notice the helper wrote still says exactly this reason.
fn notice_says(state: &Path, directory: &Path, reason: &str) -> Result<bool> {
    let notice = directory.join("retained-differences.json");
    checked(state, &notice)?;
    if !fs::symlink_metadata(&notice).is_ok_and(|metadata| metadata.is_file()) {
        return Ok(false);
    }
    let notice = read_bounded(&notice, 65536)?;
    Ok(String::from_utf8_lossy(&notice).contains(&format!(r#""startup_refusal":"{}""#, super::json_escape(reason))))
}

/// The helper scoped its refusal to the immutable build and catalog inputs (`startup_refusal_scope`).
/// The notice is compact JSON, and inside the escaped reason this exact text cannot occur.
fn notice_has_immutable_config_scope(state: &Path, directory: &Path) -> Result<bool> {
    let notice = directory.join("retained-differences.json");
    checked(state, &notice)?;
    if !fs::symlink_metadata(&notice).is_ok_and(|metadata| metadata.is_file()) {
        return Ok(false);
    }
    let notice = read_bounded(&notice, 65536)?;
    Ok(String::from_utf8_lossy(&notice).contains(r#""startup_refusal_scope":"immutable_config""#))
}

/// Saved after a confirmed policy refusal: its key over the checkout, the installed side with the notice the
/// refusal wrote, the build and the helper, and the refusal's reason. A refusal the helper scoped to the immutable
/// build and catalog inputs is keyed to those files instead of the whole checkout, so `src/` edits keep it.
fn remember_refusal(state: &Path, directory: &Path, checkout: Option<&str>, immutable_config: Option<&str>,
    build: &str, helper: &str, reason: &str) -> Result<()> {
    let Some(installed) = source_fingerprint::refused(directory) else {
        return Ok(());
    };
    if !valid_reason(reason) || !notice_says(state, directory, reason)? {
        return Ok(());
    }
    let saved = match immutable_config {
        Some(immutable) if notice_has_immutable_config_scope(state, directory)? =>
            source_fingerprint::key(immutable, &installed, build, helper)
                .map(|key| format!("{IMMUTABLE_REFUSAL}{key}\n{reason}\n")),
        _ => checkout.and_then(|checkout| source_fingerprint::key(checkout, &installed, build, helper))
            .map(|key| format!("{key}\n{reason}\n")),
    };
    let Some(saved) = saved else {
        return Ok(());
    };
    let path = directory.join(REFUSAL);
    checked(state, &path)?;
    atomic_write(&path, saved.as_bytes())
}

/// The saved refusal's reason, only while everything it described is unchanged and its notice still says it.
/// An immutable-config refusal also needs its notice to keep that scope and the four files to be unchanged.
fn unchanged_since_refusal(state: &Path, directory: &Path, checkout: Option<&str>, immutable_config: Option<&str>,
    build: &str, helper: &str) -> Option<String> {
    let path = directory.join(REFUSAL);
    checked(state, &path).ok()?;
    let saved = String::from_utf8(read_bounded(&path, 2048).ok()?).ok()?;
    let (key, reason) = saved.strip_suffix('\n')?.split_once('\n')?;
    if !valid_reason(reason) || !notice_says(state, directory, reason).ok()? {
        return None;
    }
    let (key, described) = match key.strip_prefix(IMMUTABLE_REFUSAL) {
        Some(key) => {
            if !notice_has_immutable_config_scope(state, directory).ok()? {
                return None;
            }
            (key, immutable_config?)
        }
        None => (key, checkout?),
    };
    let installed = source_fingerprint::refused(directory)?;
    (key == source_fingerprint::key(described, &installed, build, helper)?).then(|| reason.to_owned())
}

/// Saved when the start check prepares a request from the checkout: the parts
/// of the key that describe what that request will install.
fn remember_prepared(directory: &Path, request: &str, checkout: Option<&str>, build: &str, helper: &str) -> Result<()> {
    let Some(checkout) = checkout else { return Ok(()); };
    atomic_write(&directory.join(SNAPSHOT), format!("{request}\n{checkout}\n{build}\n{helper}\n").as_bytes())
}

/// At acceptance of that same request, the checkout it was planned from is the
/// installed source, as a later full check would report (`previously_completed`).
/// Saving the key now lets the next start with nothing changed skip the check.
fn settle_accepted(state: &Path, directory: &Path, snapshot: Option<&str>, request: &str) -> Result<()> {
    let Some(snapshot) = snapshot else { return Ok(()); };
    let parts: Vec<&str> = snapshot.lines().collect();
    let [saved, checkout, build, helper] = parts.as_slice() else { return Ok(()); };
    if *saved != request {
        return Ok(());
    }
    let Some(installed) = source_fingerprint::installed(directory) else { return Ok(()); };
    let Some(key) = source_fingerprint::key(checkout, &installed, build, helper) else { return Ok(()); };
    remove_refusal(directory);
    let stored = directory.join("startup-fingerprint");
    checked(state, &stored)?;
    atomic_write(&stored, key.as_bytes())?;
    append_event(state, "guardian.application-source.startup", "accepted-key-saved",
        &[("request_id", request.to_owned())])
}

fn check_passed(state: &Path, directory: &Path, log: &Path, checkout: Option<&str>, build: &str, helper: &str) -> Result<bool> {
    remove_refusal(directory);
    retained_notice(state, directory)?;
    if let Some(request) = read(state, "pending.guard")? {
        // Advisory: without it the next start only checks in full, as before.
        let _ = remember_prepared(directory, &request.id, checkout, build, helper);
        append_event(state, "guardian.application-source.startup", "prepared",
            &[("request_id", request.id)])?;
    }
    // Advisory: a speed feature never stops a start the check just passed.
    let _ = remember_check(directory, log, checkout, build, helper);
    Ok(false)
}

/// Called at ready. A skipped start must still be on the revision the last full
/// check saw; a hand-restored distro changes it with no result file, so the
/// next start checks in full. Never stops a start that is already healthy.
pub fn record_launched_revision(state: &Path, skipped: bool) -> Result<()> {
    let directory = root(state)?;
    let Ok(log) = read_bounded(&state.join("runtime-launch.log"), MAX_LAUNCH_LOG_BYTES) else { return Ok(()); };
    let Some(revision) = source_fingerprint::launched_revision(&log) else { return Ok(()); };
    let path = directory.join("startup-source-revision");
    checked(state, &path)?;
    let saved = read_bounded(&path, 128).ok();
    if !skipped || saved.is_none() {
        return atomic_write(&path, revision.as_bytes());
    }
    if saved.as_deref() != Some(revision.as_bytes()) {
        let stored = directory.join("startup-fingerprint");
        checked(state, &stored)?;
        if stored.exists() { fs::remove_file(stored)?; }
        remove_refusal(&directory);
        fs::remove_file(path)?;
        append_event(state, "guardian.application-source.startup", "revision-changed", &[("source_revision", revision)])?;
    }
    Ok(())
}

/// A new Linux image has its own installed source, so the next check is full.
/// Advisory: the build in the key and the revision check at ready still apply.
pub fn forget_check(state: &Path) {
    let _ = fs::remove_file(state.join("application-source/startup-fingerprint"));
    let _ = fs::remove_file(state.join("application-source").join(REFUSAL));
}

/// Consumed on every launch, so any exit that is not clean forces a full check.
pub fn take_clean_exit(state: &Path) -> Result<bool> {
    let path = root(state)?.join("clean-exit.guard");
    checked(state, &path)?;
    Ok(fs::remove_file(path).is_ok())
}

pub fn mark_clean_exit(state: &Path) -> Result<()> {
    let path = root(state)?.join("clean-exit.guard");
    checked(state, &path)?;
    atomic_write(&path, b"clean\n")
}

/// True when a saved refusal still describes everything it read; the start is then refused again at once with its
/// notice kept. With no checkout key only an immutable-config refusal can match.
fn skip_refused(state: &Path, directory: &Path, checkout: Option<&str>, immutable_config: Option<&str>, build: &str,
    helper: &str) -> Result<bool> {
    let Some(reason) = unchanged_since_refusal(state, directory, checkout, immutable_config, build, helper) else {
        return Ok(false);
    };
    append_event(state, "guardian.application-source.startup", "refused",
        &[("reason", reason), ("cached", "true".to_owned()), ("log", CHECK_LOG.to_owned())])?;
    Ok(true)
}

/// True when the start check need not run: nothing it reads changed since a passed check, or since a refusal,
/// which is then refused again at once with its notice kept.
fn skip_unchanged(state: &Path, directory: &Path, checkout: Option<&str>, immutable_config: Option<&str>, build: &str,
    helper: &str) -> Result<bool> {
    if unchanged_since_check(directory, checkout, build, helper) {
        append_event(state, "guardian.application-source.startup", "skipped", &[])?;
        retained_notice(state, directory)?;
        return Ok(true);
    }
    skip_refused(state, directory, checkout, immutable_config, build, helper)
}

/// Ordinary operator edits in the colocated checkout are picked up when the
/// same EXE is reopened. Agent candidates keep their existing reviewed path.
///
/// Returns true when the check was skipped because nothing it reads changed.
pub fn stage_startup(install: &Path, state: &Path, config: Option<&WslDistroConfig>, build: &str, may_skip: bool, switch: Option<&str>) -> Result<bool> {
    if !install.join("src/agent_rocko/__init__.py").is_file() || !install.join("pyproject.toml").is_file() {
        let directory = root(state)?;
        for name in ["retained-differences.json", "startup-fingerprint", REFUSAL] {
            let path = directory.join(name);
            checked(state, &path)?;
            if path.exists() { fs::remove_file(path)?; }
        }
        return Ok(false);
    }
    if pending(state) || expected_revision(state)?.is_some() {
        return Ok(false);
    }
    let Some(config) = config else { return Ok(false); };
    let directory = root(state)?;
    let stored = directory.join("startup-fingerprint");
    checked(state, &stored)?;
    let helper_sha256 = super::hex_sha256(&helper_bytes())?;
    // Four file stats, taken before the helper runs. A refusal decided by these
    // files alone is refused again without walking the checkout or starting WSL.
    let immutable_config = source_fingerprint::immutable_config(install);
    if switch.is_none() && may_skip
        && skip_refused(state, &directory, None, immutable_config.as_deref(), build, &helper_sha256)? {
        return Ok(true);
    }
    let output = super::helper::output(Command::new(std::env::current_exe()?).arg("--guardian-checkout-key").arg(install),
        "Checking the source folder", &[])?;
    let checkout = output.status.success().then(|| String::from_utf8(output.stdout).ok()).flatten()
        .filter(|key| validate_sha256(key, "checkout key").is_ok());
    if switch.is_none() && may_skip && skip_unchanged(state, &directory, checkout.as_deref(),
        immutable_config.as_deref(), build, &helper_sha256)? {
        return Ok(true);
    }
    // Advisory, like the key itself: it holds the checkout hash, so a key that
    // survives here can only match when nothing changed.
    let _ = fs::remove_file(&stored);
    remove_refusal(&directory);
    let helper = directory.join("worker.py");
    checked(state, &helper)?;
    atomic_write(&helper, &helper_bytes())?;
    let mut wslenv = merge_wslenv(env::var_os("WSLENV"));
    wslenv.push(":AGENT_ROCKO_SOURCE_UPDATE_HELPER/pu:AGENT_ROCKO_STARTUP_SOURCE/pu:AGENT_ROCKO_STARTUP_CONTROL/pu");
    let log = directory.join("startup-check.log");
    checked(state, &log)?;
    super::rotate_diagnostic_log(&log, 0)?;
    let output = open_shared_log(&log)?;
    let mut command = Command::new("wsl.exe");
    command.args(["-d", &config.distro_name, "-u", "root", "--exec",
        "/usr/local/bin/python3.14", "-I", "-B", "-c",
        "import os,runpy;runpy.run_path(os.environ['AGENT_ROCKO_SOURCE_UPDATE_HELPER'],run_name='__main__')",
        "prepare-startup"]);
    if let Some(id) = switch { command.args(["--switch-id", id]); }
    command.env("WSLENV", wslenv)
        .env("AGENT_ROCKO_SOURCE_UPDATE_HELPER", helper)
        .env("AGENT_ROCKO_STARTUP_SOURCE", install).env("AGENT_ROCKO_STARTUP_CONTROL", &directory)
        .creation_flags(0x0800_0000).stdin(Stdio::null())
        .stderr(output.try_clone()?).stdout(output);
    match wait_source(&mut command, &log)? {
        Finished::Exited(status) if status.success() =>
            check_passed(state, &directory, &log, checkout.as_deref(), build, &helper_sha256),
        Finished::Exited(status) => {
            let reason = startup_refusal(state, status.code(), &log)?;
            // Advisory: without it the next start only checks in full, as before.
            let _ = remember_refusal(state, &directory, checkout.as_deref(), immutable_config.as_deref(), build,
                &helper_sha256, &reason);
            Ok(false)
        }
        Finished::Stalled(reason) => {
            append_event(state, "guardian.application-source.startup", reason,
                &[("log", "application-source/startup-check.log".to_owned())])?;
            Err(fail("Source check stopped making progress before startup; reopen Agent Rocko to recover."))
        }
    }
}

#[cfg(test)]
fn startup_failure(state: &Path, code: Option<i32>, log: &Path) -> Result<bool> {
    startup_refusal(state, code, log).map(|_| false)
}

/// A confirmed policy refusal (`exit 3`, its reason in the log and in the notice) returns that reason and the
/// start continues on the installed source; anything else stops the start.
fn startup_refusal(state: &Path, code: Option<i32>, log: &Path) -> Result<String> {
    let log_path = ("log", CHECK_LOG.to_owned());
    if code == Some(3) {
        let raw = read_bounded(log, MAX_HELPER_LOG_BYTES)?;
        let notice = root(state)?.join("retained-differences.json");
        checked(state, &notice)?;
        if let Some(complete_log) = raw.strip_suffix(b"\n") {
            let mut reasons = complete_log.rsplit(|b| *b == b'\n')
                .filter_map(|line| line.strip_suffix(b"\r").unwrap_or(line)
                    .strip_prefix(b"AR_STARTUP_CHECKOUT_DEFERRED "))
                .filter_map(|reason| std::str::from_utf8(reason).ok())
                .filter(|reason| valid_reason(reason))
                .peekable();
            if reasons.peek().is_some() {
                let notice = read_bounded(&notice, 65536)?;
                let notice = String::from_utf8_lossy(&notice);
                if let Some(reason) = reasons.find(|reason| notice.contains(
                    &format!(r#""startup_refusal":"{}""#, super::json_escape(reason)))) {
                    append_event(state, "guardian.application-source.startup", "refused",
                        &[("reason", reason.to_owned()), log_path])?;
                    return Ok(reason.to_owned());
                }
            }
        }
    }
    append_event(state, "guardian.application-source.startup", "failed", &[log_path])?;
    Err(fail("The installed source or its update records could not be verified. See guardian-state/application-source/startup-check.log."))
}

pub fn discard_switch_baseline(state: &Path, id: &str) -> Result<()> {
    let staged = root(state)?.join(format!("baseline-{id}.json"));
    checked(state, &staged)?;
    if staged.exists() { fs::remove_file(staged)?; }
    Ok(())
}

pub fn advisory_baseline<T: Default>(state: &Path, result: Result<T>) -> T {
    result.unwrap_or_else(|error| {
        let _ = append_event(state, "guardian.application-source.switch-baseline", "skipped",
            &[("reason", error.to_string())]);
        T::default()
    })
}

pub fn accept_switch_baseline(state: &Path, id: &str) -> Result<()> {
    let directory = root(state)?;
    let staged = directory.join(format!("baseline-{id}.json"));
    checked(state, &staged)?;
    if staged.exists() {
        let baseline = directory.join("startup.json");
        checked(state, &baseline)?;
        fs::rename(staged, baseline)?;
    }
    Ok(())
}

fn write_rollback_reason(state: &Path, directory: &Path, request: &Request, receipt_payload: &[u8], reason: RollbackReason) -> Result<()> {
    let reasons = directory.join("rollback-reasons");
    checked(state, &reasons)?;
    fs::create_dir_all(&reasons)?;
    let path = reasons.join(format!("{}.v1", request.id));
    checked(state, &path)?;
    let digest = super::hex_sha256(receipt_payload)?;
    let metadata = format!(
        "{ROLLBACK_REASON_HEADER}\nrequest_id\t{}\nreceipt_sha256\t{digest}\nreason\t{}\n",
        request.id,
        reason.as_str()
    );
    atomic_write(&path, metadata.as_bytes())
}

fn finish(state: &Path, request: &Request, status: &str, reason: Option<RollbackReason>) -> Result<()> {
    let directory = root(state)?;
    let results = directory.join("results");
    checked(state, &results)?;
    fs::create_dir_all(&results)?;
    let result = results.join(format!("{}.guard", request.id));
    checked(state, &result)?;
    let payload = format!("{HEADER}\nrequest_id\t{}\nbase_build_id\t{}\nmanifest_sha256\t{}\ncheckpoint_id\t{}\nstatus\t{status}\n",
        request.id, request.build, request.revision, request.checkpoint);
    let already_present = result.exists();
    if already_present && read_bounded(&result, 4096)? != payload.as_bytes() {
        return Err(fail("Application update already has another terminal outcome"));
    }
    if !already_present && status == "rolled_back" && let Some(reason) = reason {
        // Advisory diagnostic metadata: never block or alter authoritative receipt publication.
        let _ = write_rollback_reason(state, &directory, request, payload.as_bytes(), reason);
    }
    atomic_write(&result, payload.as_bytes())?;
    // Any end of a request ends its snapshot; only acceptance (below) uses it.
    let _ = fs::remove_file(directory.join(SNAPSHOT));
    for name in ["pending.guard", "active.guard"] {
        let path = directory.join(name);
        checked(state, &path)?;
        if let Some(current) = read(state, name)? {
            if current != *request { return Err(fail("Application update control identity changed")); }
            fs::remove_file(path)?;
        }
    }
    append_event(state, "guardian.application-source.result", status,
        &[("request_id", request.id.clone()), ("source_revision", request.revision.clone())])
}

pub fn recover(state: &Path, config: Option<&WslDistroConfig>, active: &ActiveState, reason: RollbackReason) -> Result<bool> {
    let Some(request) = read(state, "active.guard")? else { return Ok(false); };
    if request.build != active.build_id { return Err(fail("Source recovery belongs to another runtime")); }
    let result = root(state)?.join("results").join(format!("{}.guard", request.id));
    checked(state, &result)?;
    if result.exists() {
        let payload = String::from_utf8(read_bounded(&result, 4096)?)
            .map_err(|_| fail("Invalid terminal source update encoding"))?;
        let (request_text, status) = payload.rsplit_once("status\t")
            .ok_or_else(|| fail("Invalid terminal source update receipt"))?;
        if parse(request_text.as_bytes())? != request { return Err(fail("Source result identity changed")); }
        let status = status.trim_end_matches('\n');
        if !["completed", "rolled_back"].contains(&status) { return Err(fail("Invalid source outcome")); }
        // A durable accepted health result wins over a crash during cleanup.
        finish(state, &request, status, None)?;
        return Ok(false);
    }
    let config = config.ok_or_else(|| fail("Source recovery requires the registered AR distro"))?;
    execute(state, config, &request, "rollback")?;
    finish(state, &request, "rolled_back", Some(reason))?;
    Ok(true)
}

pub fn apply_pending(state: &Path, config: Option<&WslDistroConfig>, active: &ActiveState) -> Result<()> {
    let Some(request) = read(state, "pending.guard")? else { return Ok(()); };
    if request.build != active.build_id { return Err(fail("Source update belongs to another runtime")); }
    let config = config.ok_or_else(|| fail("Source updates require the registered AR distro"))?;
    if state.join("pending.guard").exists() { return Err(fail("Runtime replacement and source update cannot overlap")); }
    let directory = root(state)?;
    // Persist recovery intent before the updater can change a single byte.
    atomic_write(&directory.join("active.guard"), &read_bounded(&directory.join("pending.guard"), 4096)?)?;
    append_event(state, "guardian.application-source.applying", "applying", &[("request_id", request.id.clone())])?;
    if let Err(error) = execute(state, config, &request, "apply") {
        if error.1 == super::ErrorKind::Unconfirmed { return Err(error); }
        execute(state, config, &request, "rollback")?;
        finish(state, &request, "rolled_back", Some(RollbackReason::ApplyFailed))?;
    }
    Ok(())
}

pub fn accept(state: &Path) -> Result<()> {
    if let Some(request) = read(state, "active.guard")? {
        let directory = root(state)?;
        let snapshot = read_bounded(&directory.join(SNAPSHOT), 1024).ok().and_then(|raw| String::from_utf8(raw).ok());
        finish(state, &request, "completed", None)?;
        // Advisory: a key that is not saved only means one more full check.
        let _ = settle_accepted(state, &directory, snapshot.as_deref(), &request.id);
    }
    Ok(())
}

pub fn stop(state: &Path, config: Option<&WslDistroConfig>) -> Result<()> {
    if let Some(request) = read(state, "pending.guard")? {
        execute(state, config.ok_or_else(|| fail("Source update requires WSL"))?, &request, "stop")?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fresh_state(name: &str) -> Result<PathBuf> {
        let state = crate::test_dir::test_tmp_root().join(format!("ar-source-{name}-{}-{}", std::process::id(),
            std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                .map_err(|_| fail("clock"))?.as_nanos()));
        fs::create_dir_all(&state)?;
        Ok(state)
    }

    #[test]
    fn only_a_completed_policy_refusal_continues_launch() -> Result<()> {
        let state = fresh_state("refusal")?;
        let log = state.join("startup-check.log");
        fs::write(&log, "runtime failure")?;
        assert!(startup_failure(&state, Some(3), &log).is_err());
        fs::write(&log, "AR_STARTUP_CHECKOUT_DEFERRED catalog needs a new image\n")?;
        assert!(startup_failure(&state, Some(3), &log).is_err());
        fs::write(root(&state)?.join("retained-differences.json"), r#"{"startup_refusal":"catalog needs a new image"}"#)?;
        fs::write(&log, "AR_STARTUP_CHECKOUT_DEFERRED catalog needs a new image")?;
        assert!(startup_failure(&state, Some(3), &log).is_err());
        fs::write(&log, "AR_STARTUP_CHECKOUT_DEFERRED catalog needs a new image\n")?;
        assert!(!startup_failure(&state, Some(3), &log)?);
        assert!(fs::read_to_string(state.join("operations.jsonl"))?.contains("catalog needs a new image"));
        assert!(startup_failure(&state, Some(2), &log).is_err());
        Ok(())
    }

    #[test]
    fn startup_refusal_can_precede_or_follow_stderr_traces() -> Result<()> {
        let state = crate::test_dir::TempDir::new("ar-source-interleaved-refusal")?;
        let log = state.join("startup-check.log");
        let notice = root(&state)?.join("retained-differences.json");
        let marker = r#"AR_STARTUP_CHECKOUT_DEFERRED catalog needs a "new" image"#;
        let trace = "{\"phase\":\"checking\"}\n{\"phase\":\"finished\"}\n";
        fs::write(&notice, r#"{"startup_refusal":"catalog needs a \"new\" image"}"#)?;
        for output in [format!("{marker}\n{trace}"), format!("{trace}{marker}\r\n")] {
            fs::write(&log, output)?;
            assert!(!startup_failure(&state, Some(3), &log)?);
            assert!(startup_failure(&state, Some(2), &log).is_err());
        }

        fs::write(&log, format!("{trace}{marker}"))?;
        assert!(startup_failure(&state, Some(3), &log).is_err());
        fs::write(&log, format!("{marker}\n{}", trace.trim_end()))?;
        assert!(startup_failure(&state, Some(3), &log).is_err());

        fs::write(&log, format!("{marker}\n{trace}AR_STARTUP_CHECKOUT_DEFERRED different reason\n"))?;
        assert!(!startup_failure(&state, Some(3), &log)?);
        fs::write(&notice, r#"{"startup_refusal":"catalog needs a \"new\" image first"}"#)?;
        assert!(startup_failure(&state, Some(3), &log).is_err());
        Ok(())
    }

    #[test]
    fn shared_log_handles_append_even_after_rewinding() -> Result<()> {
        use std::io::{Seek, Write};

        let state = crate::test_dir::TempDir::new("ar-source-shared-log")?;
        let log = state.join("startup-check.log");
        fs::write(&log, "stale log\n")?;
        let mut stderr = open_shared_log(&log)?;
        let mut stdout = stderr.try_clone()?;
        stderr.write_all(b"stderr trace\n")?;
        stdout.rewind()?;
        stdout.write_all(b"stdout result\n")?;
        stderr.rewind()?;
        stderr.write_all(b"stderr final trace\n")?;
        assert_eq!(fs::read(&log)?, b"stderr trace\nstdout result\nstderr final trace\n");
        Ok(())
    }

    #[test]
    fn absent_checkout_clears_notice_and_saved_key() -> Result<()> {
        let state = fresh_state("absent")?;
        let directory = root(&state)?;
        for name in ["retained-differences.json", "startup-fingerprint"] { fs::write(directory.join(name), "old")?; }
        stage_startup(&state, &state, None, "unused", true, None)?;
        assert!(!directory.join("retained-differences.json").exists());
        assert!(!directory.join("startup-fingerprint").exists());
        Ok(())
    }

    #[test]
    fn only_the_accepted_switch_publishes_its_baseline() -> Result<()> {
        let state = fresh_state("switch")?;
        let directory = root(&state)?;
        let baseline = directory.join("startup.json");
        fs::write(&baseline, "old")?;
        fs::write(directory.join("baseline-one.json"), "new")?;
        accept_switch_baseline(&state, "two")?;
        assert_eq!(fs::read_to_string(&baseline)?, "old");
        accept_switch_baseline(&state, "one")?;
        assert_eq!(fs::read_to_string(&baseline)?, "new");
        Ok(())
    }

    #[test]
    fn a_saved_check_only_matches_the_exact_state_it_described() -> Result<()> {
        let state = fresh_state("skip")?;
        let directory = root(&state)?;
        let log = directory.join("startup-check.log");
        fs::write(directory.join("startup.json"), "{}")?;
        fs::write(&log, "{\"status\": \"unchanged\"}\n")?;
        assert!(!unchanged_since_check(&directory, Some("tree"), "build-1", "helper"));
        remember_check(&directory, &log, Some("tree"), "build-1", "helper")?;
        assert!(unchanged_since_check(&directory, Some("tree"), "build-1", "helper"));
        assert!(!unchanged_since_check(&directory, None, "build-1", "helper"));
        assert!(!unchanged_since_check(&directory, Some("edited"), "build-1", "helper"));
        assert!(!unchanged_since_check(&directory, Some("tree"), "build-2", "helper"));
        assert!(!unchanged_since_check(&directory, Some("tree"), "build-1", "new-helper"));
        // A transaction result on the installed side forces the full check.
        fs::create_dir(directory.join("results"))?;
        fs::write(directory.join("results/source-1.guard"), "x")?;
        assert!(!unchanged_since_check(&directory, Some("tree"), "build-1", "helper"));
        Ok(())
    }

    #[test]
    fn a_fingerprint_that_cannot_be_written_only_means_the_next_check_is_full() -> Result<()> {
        let state = fresh_state("unwritable")?;
        let directory = root(&state)?;
        let log = directory.join("startup-check.log");
        fs::write(directory.join("startup.json"), "{}")?;
        fs::write(&log, "{\"status\": \"unchanged\"}\n")?;
        // A folder where the write keeps its previous copy makes the write fail.
        fs::write(directory.join("startup-fingerprint"), "old key")?;
        fs::create_dir(directory.join(".startup-fingerprint.previous"))?;
        assert!(remember_check(&directory, &log, Some("tree"), "build-1", "helper").is_err());
        // The start this check belongs to carries on regardless.
        assert!(!check_passed(&state, &directory, &log, Some("tree"), "build-1", "helper")?);
        assert!(!unchanged_since_check(&directory, Some("tree"), "build-1", "helper"));
        Ok(())
    }

    #[test]
    fn only_a_settled_check_is_remembered() -> Result<()> {
        let state = fresh_state("settled")?;
        let directory = root(&state)?;
        let log = directory.join("startup-check.log");
        fs::write(directory.join("startup.json"), "{}")?;
        for outcome in ["{\"status\": \"prepared\", \"changed_files\": 1}\n",
            "{\"status\": \"previously_rolled_back\"}\n", ""] {
            fs::write(&log, outcome)?;
            remember_check(&directory, &log, Some("tree"), "build-1", "helper")?;
            assert!(!directory.join("startup-fingerprint").exists());
        }
        fs::write(&log, "{\"status\": \"previously_completed\"}\n")?;
        remember_check(&directory, &log, None, "build-1", "helper")?;
        assert!(!directory.join("startup-fingerprint").exists());
        remember_check(&directory, &log, Some("tree"), "build-1", "helper")?;
        assert!(directory.join("startup-fingerprint").exists());
        Ok(())
    }

    fn launched(state: &Path, revision: &str) -> Result<()> {
        fs::write(state.join("runtime-launch.log"), format!(
            "noise\n{{\"status\": \"verified_existing\", \"source_revision\": \"{revision}\", \"verified_files\": 1}}\n"))?;
        Ok(())
    }

    #[test]
    fn a_skipped_start_on_another_revision_forces_the_next_full_check() -> Result<()> {
        let state = fresh_state("revision")?;
        let directory = root(&state)?;
        let stored = directory.join("startup-fingerprint");
        fs::write(&stored, "key")?;
        launched(&state, "one")?;
        record_launched_revision(&state, false)?;
        assert!(stored.exists());
        // Same revision on a skipped start: nothing moves.
        record_launched_revision(&state, true)?;
        assert!(stored.exists());
        // A hand-restored distro: older bytes, no result file, same key.
        launched(&state, "older")?;
        record_launched_revision(&state, true)?;
        assert!(!stored.exists());
        assert!(!directory.join("startup-source-revision").exists());
        assert!(fs::read_to_string(state.join("operations.jsonl"))?.contains("\"outcome\":\"revision-changed\""));
        Ok(())
    }

    #[test]
    fn a_full_check_adopts_the_revision_it_ran_on() -> Result<()> {
        let state = fresh_state("adopt")?;
        let directory = root(&state)?;
        let stored = directory.join("startup-fingerprint");
        fs::write(&stored, "key")?;
        launched(&state, "one")?;
        record_launched_revision(&state, false)?;
        launched(&state, "two")?;
        record_launched_revision(&state, false)?;
        assert!(stored.exists());
        assert_eq!(fs::read_to_string(directory.join("startup-source-revision"))?, "\"two\"");
        Ok(())
    }

    #[test]
    fn a_log_with_no_revision_changes_nothing() -> Result<()> {
        let state = fresh_state("norevision")?;
        let directory = root(&state)?;
        let stored = directory.join("startup-fingerprint");
        fs::write(&stored, "key")?;
        record_launched_revision(&state, true)?;
        fs::write(state.join("runtime-launch.log"), "no such line\n")?;
        record_launched_revision(&state, true)?;
        assert!(stored.exists());
        Ok(())
    }

    #[test]
    fn a_new_linux_image_forgets_the_saved_check() -> Result<()> {
        let state = fresh_state("forget")?;
        let directory = root(&state)?;
        let log = directory.join("startup-check.log");
        fs::write(directory.join("startup.json"), "{}")?;
        fs::write(&log, "{\"status\": \"unchanged\"}\n")?;
        remember_check(&directory, &log, Some("tree"), "build-1", "helper")?;
        assert!(unchanged_since_check(&directory, Some("tree"), "build-1", "helper"));
        forget_check(&state);
        assert!(!unchanged_since_check(&directory, Some("tree"), "build-1", "helper"));
        forget_check(&state); // Nothing saved is not a fault.
        Ok(())
    }

    fn startup_request(id: &str) -> String {
        format!("{HEADER}\nrequest_id\t{id}\nbase_build_id\tbuild-{}\nmanifest_sha256\t{}\ncheckpoint_id\t{id}\n",
            "a".repeat(64), "b".repeat(64))
    }

    /// A checkout with the roots the start check reads.
    fn checkout_tree(state: &Path) -> Result<PathBuf> {
        let install = state.join("install");
        fs::create_dir_all(install.join("src/agent_rocko"))?;
        fs::write(install.join("src/agent_rocko/a.py"), "a = 1\n")?;
        fs::write(install.join("pyproject.toml"), "[project]\n")?;
        Ok(install)
    }

    /// One startup request prepared from the checkout, applied and accepted at ready.
    fn accepted(state: &Path, install: &Path, id: &str) -> Result<PathBuf> {
        let directory = root(state)?;
        fs::write(directory.join("startup.json"), "{\"request\": 1}")?;
        let checkout = source_fingerprint::checkout(install);
        let log = directory.join("startup-check.log");
        fs::write(&log, "{\"status\": \"prepared\", \"changed_files\": 1}\n")?;
        atomic_write(&directory.join("pending.guard"), startup_request(id).as_bytes())?;
        check_passed(state, &directory, &log, checkout.as_deref(), "build-1", "helper")?;
        // apply_pending moves the request to active.guard before the updater runs.
        fs::rename(directory.join("pending.guard"), directory.join("active.guard"))?;
        accept(state)?;
        Ok(directory)
    }

    #[test]
    fn an_accepted_startup_request_lets_the_next_unchanged_start_skip() -> Result<()> {
        let state = fresh_state("accepted")?;
        let install = checkout_tree(&state)?;
        let directory = accepted(&state, &install, "startup-one-1")?;
        assert!(!directory.join(SNAPSHOT).exists());
        let checkout = source_fingerprint::checkout(&install);
        assert!(unchanged_since_check(&directory, checkout.as_deref(), "build-1", "helper"));
        assert!(!unchanged_since_check(&directory, checkout.as_deref(), "build-2", "helper"));
        assert!(!unchanged_since_check(&directory, checkout.as_deref(), "build-1", "new-helper"));
        assert!(fs::read_to_string(state.join("operations.jsonl"))?.contains("\"outcome\":\"accepted-key-saved\""));
        Ok(())
    }

    #[test]
    fn any_placed_change_after_acceptance_is_never_skipped() -> Result<()> {
        type Placing = fn(&Path) -> std::io::Result<()>;
        let placings: [(&str, Placing); 6] = [
            ("same size, new time", |install| {
                let file = install.join("src/agent_rocko/a.py");
                fs::write(&file, "a = 2\n")?;
                fs::File::options().write(true).open(&file)?
                    .set_modified(std::time::SystemTime::now() + std::time::Duration::from_mins(1))
            }),
            ("new size", |install| fs::write(install.join("src/agent_rocko/a.py"), "a = 22\n")),
            ("new file", |install| fs::write(install.join("src/agent_rocko/b.py"), "b = 1\n")),
            ("removed file", |install| fs::remove_file(install.join("src/agent_rocko/a.py"))),
            ("new root", |install| {
                fs::create_dir_all(install.join("contracts"))?;
                fs::write(install.join("contracts/c.json"), "{}")
            }),
            ("project file", |install| fs::write(install.join("pyproject.toml"), "[project]\nname = 'x'\n")),
        ];
        for (name, place) in placings {
            let state = fresh_state("placed")?;
            let install = checkout_tree(&state)?;
            let directory = accepted(&state, &install, "startup-two-2")?;
            place(&install)?;
            let checkout = source_fingerprint::checkout(&install);
            assert!(!unchanged_since_check(&directory, checkout.as_deref(), "build-1", "helper"), "{name}");
        }
        Ok(())
    }

    #[test]
    fn a_rolled_back_or_another_request_saves_no_key() -> Result<()> {
        let state = fresh_state("nokey")?;
        let install = checkout_tree(&state)?;
        let directory = root(&state)?;
        fs::write(directory.join("startup.json"), "{}")?;
        let checkout = source_fingerprint::checkout(&install);
        let log = directory.join("startup-check.log");
        fs::write(&log, "{\"status\": \"prepared\", \"changed_files\": 1}\n")?;
        atomic_write(&directory.join("pending.guard"), startup_request("startup-three-3").as_bytes())?;
        check_passed(&state, &directory, &log, checkout.as_deref(), "build-1", "helper")?;
        assert!(directory.join(SNAPSHOT).exists());
        fs::rename(directory.join("pending.guard"), directory.join("active.guard"))?;
        finish(&state, &parse(startup_request("startup-three-3").as_bytes())?, "rolled_back", Some(RollbackReason::ApplyFailed))?;
        assert!(!directory.join(SNAPSHOT).exists());
        assert!(!directory.join("startup-fingerprint").exists());
        // An AR self-update accepted later was not planned from the checkout: no key.
        fs::write(directory.join(SNAPSHOT), format!("startup-four-4\n{}\nbuild-1\nhelper\n", checkout.unwrap_or_default()))?;
        atomic_write(&directory.join("active.guard"), startup_request("source-update-5").as_bytes())?;
        accept(&state)?;
        assert!(!directory.join("startup-fingerprint").exists());
        assert!(!directory.join(SNAPSHOT).exists());
        Ok(())
    }

    #[test]
    fn a_clean_exit_vouches_for_one_launch_only() -> Result<()> {
        let state = fresh_state("clean")?;
        assert!(!take_clean_exit(&state)?);
        mark_clean_exit(&state)?;
        assert!(take_clean_exit(&state)?);
        assert!(!take_clean_exit(&state)?);
        Ok(())
    }

    #[test]
    fn exact_request_refuses_duplicate_fields_and_path_identities() -> Result<()> {
        let valid = format!("{HEADER}\nrequest_id\tsource-123\nbase_build_id\tbuild-{}\nmanifest_sha256\t{}\ncheckpoint_id\tcheckpoint-1\n", "a".repeat(64), "b".repeat(64));
        assert_eq!(parse(valid.as_bytes())?.id, "source-123");
        for bad in [valid.replace("source-123", "../escape"), valid.replace("source-123", "C:/escape"),
            format!("{valid}request_id\tduplicate\n"), valid.replace("checkpoint-1", "invalid\tfield")] {
            assert!(parse(bad.as_bytes()).is_err());
        }
        Ok(())
    }

    #[test]
    fn accepted_result_survives_a_crash_before_active_cleanup() -> Result<()> {
        let state = crate::test_dir::test_tmp_root().join(format!("ar-source-receipt-{}-{}", std::process::id(),
            std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                .map_err(|_| fail("clock"))?.as_nanos()));
        fs::create_dir_all(&state)?;
        let request_text = format!("{HEADER}\nrequest_id\tsource-123\nbase_build_id\tbuild-{}\nmanifest_sha256\t{}\ncheckpoint_id\tcheckpoint-1\n", "a".repeat(64), "b".repeat(64));
        let request = parse(request_text.as_bytes())?;
        let directory = root(&state)?;
        atomic_write(&directory.join("active.guard"), request_text.as_bytes())?;
        finish(&state, &request, "completed", None)?;
        // Recreate the pre-cleanup crash window. Recovery must consume the
        // accepted receipt without invoking WSL or rolling code backwards.
        atomic_write(&directory.join("active.guard"), request_text.as_bytes())?;
        let active = ActiveState { build_id: request.build.clone(), activated_at_ns: 1,
            health_host: "127.0.0.1".into(), health_port: 10190, health_timeout_ms: 1000,
            max_restart_attempts: 1, files: vec![] };
        assert!(!recover(&state, None, &active, RollbackReason::InterruptedUpdate)?);
        assert!(!directory.join("active.guard").exists());
        assert!(finish(&state, &request, "rolled_back", Some(RollbackReason::HealthFailed)).is_err());
        Ok(())
    }

    const REFUSED: &str = r#"Running the installed version. catalog needs a "new" image"#;

    /// One confirmed policy refusal of the checkout "tree", as `stage_startup` leaves it.
    fn refused_once(state: &Path) -> Result<PathBuf> {
        let directory = root(state)?;
        let log = directory.join("startup-check.log");
        fs::write(directory.join("retained-differences.json"),
            format!(r#"{{"retained_differences":[],"startup_refusal":"{}"}}"#, crate::json_escape(REFUSED)))?;
        fs::write(&log, format!("AR_STARTUP_CHECKOUT_DEFERRED {REFUSED}\n"))?;
        let reason = startup_refusal(state, Some(3), &log)?;
        remember_refusal(state, &directory, Some("tree"), None, "build-1", "helper", &reason)?;
        assert!(directory.join(REFUSAL).is_file());
        Ok(directory)
    }

    fn skips(state: &Path, checkout: Option<&str>, build: &str, helper: &str) -> Result<bool> {
        skip_unchanged(state, &root(state)?, checkout, None, build, helper)
    }

    #[test]
    fn an_unchanged_refusal_is_refused_again_without_a_check_and_keeps_its_notice() -> Result<()> {
        let state = fresh_state("refusal-cached")?;
        let directory = refused_once(&state)?;
        let notice = fs::read(directory.join("retained-differences.json"))?;
        assert!(skips(&state, Some("tree"), "build-1", "helper")?);
        assert!(skips(&state, Some("tree"), "build-1", "helper")?, "a cached refusal stays until something changes");
        assert_eq!(fs::read(directory.join("retained-differences.json"))?, notice);
        let log = fs::read_to_string(state.join("operations.jsonl"))?;
        assert_eq!(log.matches("\"cached\":\"true\"").count(), 2, "{log}");
        assert!(log.contains("\"outcome\":\"refused\"") && log.contains("catalog needs a"), "{log}");
        // Any other checkout, build or helper checks in full.
        for (checkout, build, helper) in [(Some("edited"), "build-1", "helper"), (None, "build-1", "helper"),
            (Some("tree"), "build-2", "helper"), (Some("tree"), "build-1", "new-helper")] {
            assert!(!skips(&state, checkout, build, helper)?, "{checkout:?} {build} {helper}");
        }
        Ok(())
    }

    #[test]
    fn only_a_confirmed_refusal_with_its_own_notice_is_remembered() -> Result<()> {
        let state = fresh_state("refusal-unconfirmed")?;
        let directory = root(&state)?;
        let log = directory.join("startup-check.log");
        fs::write(&log, format!("AR_STARTUP_CHECKOUT_DEFERRED {REFUSED}\n"))?;
        // A failure that is not a confirmed refusal stops the start: nothing is remembered.
        assert!(startup_refusal(&state, Some(3), &log).is_err());
        assert!(startup_refusal(&state, Some(2), &log).is_err());
        // A notice that says another reason is not this refusal's.
        fs::write(directory.join("retained-differences.json"), r#"{"startup_refusal":"another reason"}"#)?;
        remember_refusal(&state, &directory, Some("tree"), None, "build-1", "helper", REFUSED)?;
        assert!(!directory.join(REFUSAL).exists());
        // No checkout key, no saved refusal.
        refused_once(&state)?;
        fs::remove_file(directory.join(REFUSAL))?;
        remember_refusal(&state, &directory, None, None, "build-1", "helper", REFUSED)?;
        assert!(!directory.join(REFUSAL).exists());
        Ok(())
    }

    #[test]
    fn anything_the_refusal_did_not_see_forces_a_full_check() -> Result<()> {
        type Change = fn(&Path, &Path) -> Result<()>;
        let changes: [(&str, Change); 5] = [
            ("notice deleted", |_, directory| Ok(fs::remove_file(directory.join("retained-differences.json"))?)),
            ("notice rewritten", |_, directory| Ok(fs::write(directory.join("retained-differences.json"),
                r#"{"startup_refusal":"Running the installed version. pyproject.toml needs a new image"}"#)?)),
            ("new baseline", |_, directory| Ok(fs::write(directory.join("startup.json"), "{}")?)),
            ("transaction result", |_, directory| {
                fs::create_dir_all(directory.join("results"))?;
                Ok(fs::write(directory.join("results/source-1.guard"), "x")?)
            }),
            ("saved key changed", |_, directory| Ok(fs::write(directory.join(REFUSAL),
                format!("{}\n{REFUSED}\n", "0".repeat(64)))?)),
        ];
        for (name, change) in changes {
            let state = fresh_state("refusal-changed")?;
            let directory = refused_once(&state)?;
            change(&state, &directory)?;
            assert!(!skips(&state, Some("tree"), "build-1", "helper")?, "{name}");
        }
        Ok(())
    }

    #[test]
    fn every_end_of_a_saved_check_also_ends_a_saved_refusal() -> Result<()> {
        type End = fn(&Path, &Path) -> Result<()>;
        let ends: [(&str, End); 5] = [
            ("new linux image", |state, _| { forget_check(state); Ok(()) }),
            ("checkout removed", |state, _| stage_startup(state, state, None, "unused", true, None).map(|_| ())),
            ("check passed", |state, directory| {
                let log = directory.join("startup-check.log");
                fs::write(&log, "{\"status\": \"unchanged\"}\n")?;
                check_passed(state, directory, &log, Some("tree"), "build-1", "helper").map(|_| ())
            }),
            ("revision changed", |state, _| {
                launched(state, "older")?;
                record_launched_revision(state, true)
            }),
            ("request accepted", |state, directory| {
                fs::write(directory.join("startup.json"), "{}")?;
                atomic_write(&directory.join(SNAPSHOT), b"startup-six-6\ntree\nbuild-1\nhelper\n")?;
                atomic_write(&directory.join("active.guard"), startup_request("startup-six-6").as_bytes())?;
                accept(state)
            }),
        ];
        for (name, end) in ends {
            let state = fresh_state("refusal-ended")?;
            launched(&state, "one")?;
            record_launched_revision(&state, false)?;
            let directory = refused_once(&state)?;
            end(&state, &directory)?;
            assert!(!directory.join(REFUSAL).exists(), "{name}");
            assert!(unchanged_since_refusal(&state, &directory, Some("tree"), None, "build-1", "helper").is_none(),
                "{name}");
        }
        Ok(())
    }

    const IMMUTABLE_FILES: [&str; 4] = ["pyproject.toml", "config/product/optional-components.json",
        "config/product/shared-python-graph.json", "config/product/inference-fleet-presets.json"];
    const SCOPED: &str = r#","startup_refusal_scope":"immutable_config"}"#;

    /// A checkout with `src/` and the four immutable build and catalog inputs.
    fn config_checkout(state: &Path) -> Result<PathBuf> {
        let install = checkout_tree(state)?;
        fs::create_dir_all(install.join("config/product"))?;
        for name in &IMMUTABLE_FILES[1..] {
            fs::write(install.join(name), "{}\n")?;
        }
        Ok(install)
    }

    /// The notice the helper writes; `scope` is the text after the reason.
    fn write_notice(directory: &Path, scope: &str) -> Result<()> {
        Ok(fs::write(directory.join("retained-differences.json"),
            format!(r#"{{"startup_refusal":"{}"{scope}"#, crate::json_escape(REFUSED)))?)
    }

    /// One confirmed policy refusal as `stage_startup` leaves it, with or without the immutable-config scope.
    fn refused_with(state: &Path, install: &Path, scope: &str) -> Result<PathBuf> {
        let directory = root(state)?;
        let log = directory.join("startup-check.log");
        write_notice(&directory, scope)?;
        fs::write(&log, format!("AR_STARTUP_CHECKOUT_DEFERRED {REFUSED}\n"))?;
        let reason = startup_refusal(state, Some(3), &log)?;
        remember_refusal(state, &directory, source_fingerprint::checkout(install).as_deref(),
            source_fingerprint::immutable_config(install).as_deref(), "build-1", "helper", &reason)?;
        assert!(directory.join(REFUSAL).is_file());
        Ok(directory)
    }

    /// What `stage_startup` asks: first the immutable-config check alone, then with the whole checkout.
    fn start_skips(state: &Path, install: &Path, build: &str, helper: &str) -> Result<(bool, bool)> {
        let directory = root(state)?;
        let immutable = source_fingerprint::immutable_config(install);
        let early = skip_refused(state, &directory, None, immutable.as_deref(), build, helper)?;
        let checkout = source_fingerprint::checkout(install);
        Ok((early, skip_unchanged(state, &directory, checkout.as_deref(), immutable.as_deref(), build, helper)?))
    }

    fn edit_src(install: &Path) -> Result<()> {
        fs::write(install.join("src/agent_rocko/a.py"), "a = 2222\n")?;
        Ok(fs::write(install.join("src/agent_rocko/added.py"), "b = 1\n")?)
    }

    #[test]
    fn an_immutable_config_refusal_stays_cached_across_src_edits() -> Result<()> {
        let state = fresh_state("immutable-cached")?;
        let install = config_checkout(&state)?;
        let directory = refused_with(&state, &install, SCOPED)?;
        assert!(fs::read_to_string(directory.join(REFUSAL))?.starts_with(IMMUTABLE_REFUSAL));
        let notice = fs::read(directory.join("retained-differences.json"))?;
        let before = source_fingerprint::checkout(&install);
        edit_src(&install)?;
        assert_ne!(source_fingerprint::checkout(&install), before, "the whole checkout changed");
        assert_eq!(start_skips(&state, &install, "build-1", "helper")?, (true, true));
        // A start whose checkout key could not be taken still refuses at once.
        assert!(skip_refused(&state, &directory, None,
            source_fingerprint::immutable_config(&install).as_deref(), "build-1", "helper")?);
        assert_eq!(fs::read(directory.join("retained-differences.json"))?, notice);
        let log = fs::read_to_string(state.join("operations.jsonl"))?;
        assert!(log.matches("\"cached\":\"true\"").count() >= 3, "{log}");
        Ok(())
    }

    #[test]
    fn changing_any_immutable_config_file_ends_the_cached_refusal() -> Result<()> {
        type Change = fn(&Path, &str) -> std::io::Result<()>;
        let changes: [(&str, Change); 3] = [
            ("edited", |install, name| fs::write(install.join(name), "edited to another size\n")),
            ("same size, new time", |install, name| {
                let file = install.join(name);
                fs::write(&file, "{}\n")?;
                fs::File::options().write(true).open(&file)?
                    .set_modified(std::time::SystemTime::now() + std::time::Duration::from_mins(1))
            }),
            ("deleted", |install, name| fs::remove_file(install.join(name))),
        ];
        for name in IMMUTABLE_FILES {
            for (how, change) in changes {
                let state = fresh_state("immutable-changed")?;
                let install = config_checkout(&state)?;
                if name == "pyproject.toml" && how == "same size, new time" {
                    fs::write(install.join(name), "{}\n")?;
                }
                refused_with(&state, &install, SCOPED)?;
                change(&install, name)?;
                assert_eq!(start_skips(&state, &install, "build-1", "helper")?, (false, false), "{name} {how}");
            }
        }
        // A catalog file the refusal saw missing, created later.
        let state = fresh_state("immutable-created")?;
        let install = config_checkout(&state)?;
        fs::remove_file(install.join("config/product/inference-fleet-presets.json"))?;
        refused_with(&state, &install, SCOPED)?;
        assert_eq!(start_skips(&state, &install, "build-1", "helper")?, (true, true));
        fs::write(install.join("config/product/inference-fleet-presets.json"), "{}\n")?;
        assert_eq!(start_skips(&state, &install, "build-1", "helper")?, (false, false));
        Ok(())
    }

    #[test]
    fn a_refusal_without_the_immutable_scope_still_needs_the_whole_checkout() -> Result<()> {
        let state = fresh_state("immutable-unscoped")?;
        let install = config_checkout(&state)?;
        let directory = refused_with(&state, &install, "}")?;
        assert!(!fs::read_to_string(directory.join(REFUSAL))?.starts_with(IMMUTABLE_REFUSAL));
        assert_eq!(start_skips(&state, &install, "build-1", "helper")?, (false, true));
        edit_src(&install)?;
        assert_eq!(start_skips(&state, &install, "build-1", "helper")?, (false, false), "a src/ edit checks in full");
        // A scoped notice with no immutable-config answer (a link there) also keeps the whole-checkout key.
        let state = fresh_state("immutable-unanswered")?;
        let install = config_checkout(&state)?;
        let directory = root(&state)?;
        write_notice(&directory, SCOPED)?;
        remember_refusal(&state, &directory, source_fingerprint::checkout(&install).as_deref(), None,
            "build-1", "helper", REFUSED)?;
        assert!(!fs::read_to_string(directory.join(REFUSAL))?.starts_with(IMMUTABLE_REFUSAL));
        edit_src(&install)?;
        assert_eq!(start_skips(&state, &install, "build-1", "helper")?, (false, false));
        Ok(())
    }

    #[test]
    fn anything_else_an_immutable_config_refusal_did_not_see_forces_a_full_check() -> Result<()> {
        type Change = fn(&Path, &Path) -> Result<()>;
        let changes: [(&str, Change); 6] = [
            ("scope removed, same size and time", |_, directory| {
                let notice = directory.join("retained-differences.json");
                let modified = fs::metadata(&notice)?.modified()?;
                write_notice(directory, &SCOPED.replace("immutable_config", "otherwise_config"))?;
                fs::File::options().write(true).open(&notice)?.set_modified(modified)?;
                Ok(())
            }),
            ("reason changed", |_, directory| Ok(fs::write(directory.join("retained-differences.json"),
                format!(r#"{{"startup_refusal":"Running the installed version. other"{SCOPED}"#))?)),
            ("notice deleted", |_, directory| Ok(fs::remove_file(directory.join("retained-differences.json"))?)),
            ("new baseline", |_, directory| Ok(fs::write(directory.join("startup.json"), "{}")?)),
            ("transaction result", |_, directory| {
                fs::create_dir_all(directory.join("results"))?;
                Ok(fs::write(directory.join("results/source-1.guard"), "x")?)
            }),
            ("saved key changed", |_, directory| Ok(fs::write(directory.join(REFUSAL),
                format!("{IMMUTABLE_REFUSAL}{}\n{REFUSED}\n", "0".repeat(64)))?)),
        ];
        for (name, change) in changes {
            let state = fresh_state("immutable-unseen")?;
            let install = config_checkout(&state)?;
            let directory = refused_with(&state, &install, SCOPED)?;
            change(&state, &directory)?;
            assert_eq!(start_skips(&state, &install, "build-1", "helper")?, (false, false), "{name}");
        }
        for (build, helper) in [("build-2", "helper"), ("build-1", "new-helper")] {
            let state = fresh_state("immutable-runtime")?;
            let install = config_checkout(&state)?;
            refused_with(&state, &install, SCOPED)?;
            assert_eq!(start_skips(&state, &install, build, helper)?, (false, false), "{build} {helper}");
        }
        Ok(())
    }

    #[test]
    fn every_end_of_a_saved_check_also_ends_an_immutable_config_refusal() -> Result<()> {
        type End = fn(&Path, &Path) -> Result<()>;
        let ends: [(&str, End); 4] = [
            ("new linux image", |state, _| { forget_check(state); Ok(()) }),
            ("check passed", |state, directory| {
                let log = directory.join("startup-check.log");
                fs::write(&log, "{\"status\": \"unchanged\"}\n")?;
                check_passed(state, directory, &log, Some("tree"), "build-1", "helper").map(|_| ())
            }),
            ("revision changed", |state, _| {
                launched(state, "older")?;
                record_launched_revision(state, true)
            }),
            ("request accepted", |state, directory| {
                fs::write(directory.join("startup.json"), "{}")?;
                atomic_write(&directory.join(SNAPSHOT), b"startup-seven-7\ntree\nbuild-1\nhelper\n")?;
                atomic_write(&directory.join("active.guard"), startup_request("startup-seven-7").as_bytes())?;
                accept(state)
            }),
        ];
        for (name, end) in ends {
            let state = fresh_state("immutable-ended")?;
            launched(&state, "one")?;
            record_launched_revision(&state, false)?;
            let install = config_checkout(&state)?;
            let directory = refused_with(&state, &install, SCOPED)?;
            end(&state, &directory)?;
            assert!(!directory.join(REFUSAL).exists(), "{name}");
            assert_eq!(start_skips(&state, &install, "build-1", "helper")?, (false, false), "{name}");
        }
        Ok(())
    }

    fn sample_request(id: &str) -> Request {
        Request {
            id: id.to_owned(),
            build: format!("build-{}", "a".repeat(64)),
            revision: "b".repeat(64),
            checkpoint: "chk-1".to_owned(),
        }
    }

    #[test]
    fn finish_keeps_six_line_receipt_exact_and_publishes_advisory_rollback_reasons() -> Result<()> {
        let reasons = [
            (RollbackReason::ApplyFailed, "apply-failed"),
            (RollbackReason::InterruptedUpdate, "interrupted-update"),
            (RollbackReason::HealthFailed, "health-failed"),
            (RollbackReason::BackendLost, "backend-lost"),
            (RollbackReason::SetupFailed, "setup-failed"),
            (RollbackReason::SourceUpdateStartFailed, "source-update-start-failed"),
        ];
        for (reason, code) in reasons {
            let state = fresh_state(&format!("rb-{code}"))?;
            let req = sample_request(&format!("req-{code}"));
            finish(&state, &req, "rolled_back", Some(reason))?;
            let directory = root(&state)?;
            let receipt_path = directory.join("results").join(format!("{}.guard", req.id));
            let receipt = fs::read(&receipt_path)?;
            let expected_receipt = format!(
                "{HEADER}\nrequest_id\t{}\nbase_build_id\t{}\nmanifest_sha256\t{}\ncheckpoint_id\t{}\nstatus\trolled_back\n",
                req.id, req.build, req.revision, req.checkpoint
            );
            assert_eq!(receipt, expected_receipt.as_bytes(), "{code}");
            let meta_path = directory.join("rollback-reasons").join(format!("{}.v1", req.id));
            let meta = fs::read_to_string(&meta_path)?;
            let digest = super::super::hex_sha256(&receipt)?;
            assert_eq!(
                meta,
                format!("{ROLLBACK_REASON_HEADER}\nrequest_id\t{}\nreceipt_sha256\t{digest}\nreason\t{code}\n", req.id)
            );
        }

        // Completed receipt stays exact 6 lines and writes no rollback-reason sidecar.
        let state = fresh_state("rb-completed")?;
        let req = sample_request("req-completed");
        finish(&state, &req, "completed", None)?;
        let directory = root(&state)?;
        let receipt = fs::read(directory.join("results").join("req-completed.guard"))?;
        let expected_completed = format!(
            "{HEADER}\nrequest_id\t{}\nbase_build_id\t{}\nmanifest_sha256\t{}\ncheckpoint_id\t{}\nstatus\tcompleted\n",
            req.id, req.build, req.revision, req.checkpoint
        );
        assert_eq!(receipt, expected_completed.as_bytes());
        assert!(!directory.join("rollback-reasons/req-completed.v1").exists());
        Ok(())
    }

    #[test]
    fn finish_isolates_metadata_errors_rejects_conflicts_and_preserves_replay() -> Result<()> {
        // 1. Metadata directory blocked by a regular file: receipt still publishes cleanly.
        let state = fresh_state("rb-meta-err")?;
        let directory = root(&state)?;
        fs::write(directory.join("rollback-reasons"), b"not-a-dir")?;
        let req = sample_request("req-meta-err");
        finish(&state, &req, "rolled_back", Some(RollbackReason::SetupFailed))?;
        assert!(directory.join("results/req-meta-err.guard").is_file());

        // 2. Conflicting terminal outcome fails and does not create sidecar.
        let state = fresh_state("rb-conflict")?;
        let directory = root(&state)?;
        let req = sample_request("req-conflict");
        finish(&state, &req, "completed", None)?;
        assert!(finish(&state, &req, "rolled_back", Some(RollbackReason::HealthFailed)).is_err());
        assert!(!directory.join("rollback-reasons/req-conflict.v1").exists());

        // 3. Replay via recover preserves original rollback reason and returns Ok(false).
        let state = fresh_state("rb-replay")?;
        let directory = root(&state)?;
        let req = sample_request("req-replay");
        finish(&state, &req, "rolled_back", Some(RollbackReason::HealthFailed))?;
        let active_raw = format!(
            "{HEADER}\nrequest_id\t{}\nbase_build_id\t{}\nmanifest_sha256\t{}\ncheckpoint_id\t{}\n",
            req.id, req.build, req.revision, req.checkpoint
        );
        fs::write(directory.join("active.guard"), active_raw.as_bytes())?;
        let active = ActiveState {
            build_id: req.build.clone(),
            activated_at_ns: 1,
            health_host: "127.0.0.1".into(),
            health_port: 10190,
            health_timeout_ms: 1000,
            max_restart_attempts: 1,
            files: vec![],
        };
        assert!(!recover(&state, None, &active, RollbackReason::InterruptedUpdate)?);
        let meta = fs::read_to_string(directory.join("rollback-reasons/req-replay.v1"))?;
        assert!(meta.contains("reason\thealth-failed\n"), "{meta}");
        assert!(!directory.join("active.guard").exists());
        Ok(())
    }
}
