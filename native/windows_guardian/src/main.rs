#![cfg_attr(not(test), windows_subsystem = "windows")]

//! Small native survival boundary for Agent Rocko's replaceable host envelope.
//!
//! It intentionally owns no model, agent, scheduler, or product logic. Its
//! duties are exact file verification, recoverable activation, exact child
//! monitoring, bounded restart, rollback, safe mode, and handoff delivery.

mod model_volume;
mod runtime_volume;
mod instance;
mod first_import;
mod archive_tail;
mod application_source;
mod wsl_recovery;
mod diagnostics;
mod startup_status;
mod runtime_job;
mod source_fingerprint;
mod startup_progress;
mod backend_check;
mod elevation;
mod windows_seam;
mod approve_once;
mod options;
mod shrink;
mod shrink_windows;
// The approve-once program's checks, also used by the automatic shrink on each disk file before it is compacted.
#[allow(dead_code)]
mod attach_core;
use windows_seam::helper;
use diagnostics::rotate as rotate_diagnostic_log;

use std::collections::{BTreeMap, BTreeSet};
use std::env;
use std::ffi::{OsStr, c_void};
use std::fmt::Write as FmtWrite;
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::os::windows::ffi::OsStrExt;
use std::os::windows::fs::OpenOptionsExt;
use std::os::windows::process::CommandExt;
use std::path::{Component, Path, PathBuf};
use std::process::{Child, Command, ExitCode, ExitStatus, Stdio};
use std::ptr;
use std::sync::atomic::{AtomicU8, Ordering};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const GUARDIAN_ID: &str = "agent-rocko.windows-guardian/1";
const ACTIVE_HEADER: &str = "AGENT_ROCKO_GUARDIAN_ACTIVE\t1";
const PLAN_HEADER: &str = "AGENT_ROCKO_GUARDIAN_PLAN\t1";
const JOURNAL_HEADER: &str = "AGENT_ROCKO_GUARDIAN_JOURNAL\t1";
const SAFE_MODE_HEADER: &str = "AGENT_ROCKO_GUARDIAN_SAFE_MODE\t1";
const MAX_CONTROL_BYTES: u64 = 256 * 1024;
const MAX_FILE_BYTES: u64 = 64 * 1024 * 1024 * 1024;
const MAX_HTTP_BYTES: usize = 64 * 1024;
const MAX_RESTART_ATTEMPTS: u32 = 5;
/// The ceiling for one start. The no-progress window normally ends a stuck
/// start well before this; the host's setup page gives up at this same value.
const DEFAULT_HEALTH_TIMEOUT_MS: u64 = 900_000;
const EXIT_SAFE_MODE: u8 = 78;
const ERROR_ALREADY_EXISTS: u32 = 183;
const WSL_CONFIG_HEADER: &str = "AGENT_ROCKO_GUARDIAN_WSL\t1";
const AGENT_ROCKO_WSL_DISTRO: &str = "linbox-Agent_Rocko";
const ENVELOPE_PATHS: [&str; 6] = [
    "AgentRockoRuntime.exe",
    "app.json",
    "artifact-manifest.json",
    "linux/rootfs.setup_hash",
    "linux/rootfs.tar.gz",
    "webview.dll",
];

type Handle = *mut c_void;

#[link(name = "bcrypt")]
unsafe extern "system" {
    fn BCryptOpenAlgorithmProvider(
        algorithm: *mut Handle,
        name: *const u16,
        implementation: *const u16,
        flags: u32,
    ) -> i32;
    fn BCryptCreateHash(
        algorithm: Handle,
        hash: *mut Handle,
        object: *mut u8,
        object_bytes: u32,
        secret: *mut u8,
        secret_bytes: u32,
        flags: u32,
    ) -> i32;
    fn BCryptHashData(hash: Handle, input: *const u8, bytes: u32, flags: u32) -> i32;
    fn BCryptFinishHash(hash: Handle, output: *mut u8, bytes: u32, flags: u32) -> i32;
    fn BCryptDestroyHash(hash: Handle) -> i32;
    fn BCryptCloseAlgorithmProvider(algorithm: Handle, flags: u32) -> i32;
}

/// Streaming Windows SHA-256 for large files; every input byte is still verified.
/// Handles are local to one hash and retire on success or any error.
struct FileSha256 {
    algorithm: Handle,
    hash: Handle,
}

impl FileSha256 {
    fn status(status: i32, operation: &str) -> Result<()> {
        if status < 0 {
            return Err(fail(format!(
                "Windows SHA-256 {operation} failed: {status:08x}"
            )));
        }
        Ok(())
    }

    fn new() -> Result<Self> {
        let mut value = Self {
            algorithm: ptr::null_mut(),
            hash: ptr::null_mut(),
        };
        let name: Vec<u16> = OsStr::new("SHA256").encode_wide().chain(Some(0)).collect();
        // SAFETY: output handles and the NUL-terminated name remain valid for the calls.
        // Windows owns the hash object's allocation when its buffer is null/zero.
        unsafe {
            Self::status(
                BCryptOpenAlgorithmProvider(
                    &raw mut value.algorithm,
                    name.as_ptr(),
                    ptr::null(),
                    0,
                ),
                "open",
            )?;
            Self::status(
                BCryptCreateHash(
                    value.algorithm,
                    &raw mut value.hash,
                    ptr::null_mut(),
                    0,
                    ptr::null_mut(),
                    0,
                    0,
                ),
                "create",
            )?;
        }
        Ok(value)
    }

    fn update(&mut self, input: &[u8]) -> Result<()> {
        let bytes = u32::try_from(input.len()).map_err(|_| fail("hash input chunk exceeds u32"))?;
        // SAFETY: this object owns the live hash; input is readable for exactly bytes.
        Self::status(
            unsafe { BCryptHashData(self.hash, input.as_ptr(), bytes, 0) },
            "update",
        )
    }

    fn finalize_hex(self) -> Result<String> {
        let mut digest = [0_u8; 32];
        // SAFETY: SHA-256 writes exactly 32 bytes into this live output buffer.
        Self::status(
            unsafe { BCryptFinishHash(self.hash, digest.as_mut_ptr(), 32, 0) },
            "finish",
        )?;
        Ok(bytes_to_hex(&digest))
    }
}

impl Drop for FileSha256 {
    fn drop(&mut self) {
        // SAFETY: destroy the owned hash before its provider. Null means not acquired.
        unsafe {
            if !self.hash.is_null() {
                BCryptDestroyHash(self.hash);
            }
            if !self.algorithm.is_null() {
                BCryptCloseAlgorithmProvider(self.algorithm, 0);
            }
        }
    }
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn CreateMutexW(attributes: *const c_void, initial_owner: i32, name: *const u16) -> Handle;
    fn GetLastError() -> u32;
    fn ReleaseMutex(handle: Handle) -> i32;
    fn CloseHandle(handle: Handle) -> i32;
}

/// What kind of error ended a launch: the `--auto` loop never restarts the person's Cancel or another guardian.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ErrorKind {
    Unconfirmed,
    General,
    Cancelled,
    Owned,
}

#[derive(Debug)]
struct GuardianError(String, ErrorKind);

impl std::fmt::Display for GuardianError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str(&self.0)
    }
}

impl std::error::Error for GuardianError {}

impl From<io::Error> for GuardianError {
    fn from(error: io::Error) -> Self {
        if helper::Unsettled::caused(&error) {
            return Self(error.to_string(), ErrorKind::Unconfirmed);
        }
        if error.kind() == io::ErrorKind::TimedOut { return cancelled(error.to_string()); }
        Self(format!("I/O failure: {error}"), ErrorKind::General)
    }
}

type Result<T> = std::result::Result<T, GuardianError>;

fn fail(message: impl Into<String>) -> GuardianError {
    GuardianError(message.into(), ErrorKind::General)
}

/// The person closed Agent Rocko at a prompt: they were told why already.
fn cancelled(message: impl Into<String>) -> GuardianError {
    GuardianError(message.into(), ErrorKind::Cancelled)
}

/// Who started this guardian (GC): a command (`--guardian-*`), the person, or the `--auto` loop.
const LAUNCH_COMMAND: u8 = 0;
const LAUNCH_PERSON: u8 = 1;
const LAUNCH_AUTO_CHILD: u8 = 2;
/// The elevated register or unregister behind the person's prompt: writes nothing under the installation.
const LAUNCH_ELEVATED: u8 = 3;
static LAUNCH: AtomicU8 = AtomicU8::new(LAUNCH_COMMAND);
/// Set when this launch already told the person why it stopped, so no error box follows.
static FINAL_NOTICE: std::sync::Mutex<Option<String>> = std::sync::Mutex::new(None);
fn defer_notice(text: String) {
    if helper::interactive() && let Ok(mut slot) = FINAL_NOTICE.lock() { *slot = Some(text); }
}

#[derive(Debug)]
struct GuardianMutex {
    handle: Handle,
    _installation_lock: File,
}

impl GuardianMutex {
    fn acquire(install_root: &Path) -> Result<Self> {
        // Windows resolves case/short-name aliases to the same file. Keep the
        // legacy named mutex too, but do not rely on path-string hashing for
        // new guardian/backup exclusion. The marker's presence is not a lock;
        // the non-inherited exclusive handle is released by Drop or process exit.
        let state_root = install_root.join("guardian-state");
        fs::create_dir_all(&state_root)?;
        let installation_lock = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .share_mode(0)
            .open(state_root.join("instance.lock"))
            .map_err(|error| ownership_error(&error))?;
        let identity = hex_sha256(install_root.as_os_str().to_string_lossy().as_bytes());
        let name = format!("Global\\AgentRockoGuardian_{identity}");
        let mut wide: Vec<u16> = OsStr::new(&name).encode_wide().collect();
        wide.push(0);
        // SAFETY: the pointer references a NUL-terminated buffer for the duration
        // of the call; null security attributes request the process defaults.
        let handle = unsafe { CreateMutexW(ptr::null(), 1, wide.as_ptr()) };
        if handle.is_null() {
            return Err(fail("could not create the guardian instance mutex"));
        }
        // SAFETY: GetLastError has no preconditions and immediately follows the
        // successful mutex creation whose result it describes.
        let error = unsafe { GetLastError() };
        if error == ERROR_ALREADY_EXISTS {
            // SAFETY: handle came from CreateMutexW and is owned by this process.
            unsafe {
                CloseHandle(handle);
            }
            return Err(GuardianError("another guardian already owns this installation".to_owned(), ErrorKind::Owned));
        }
        Ok(Self { handle, _installation_lock: installation_lock })
    }
}

/// GC: the installation lock is held open without sharing by the guardian that owns the installation, so a second
/// launch's open fails with a sharing violation (Windows error 32): that is "owned", which the `--auto` loop never
/// restarts and which shows the person no error box. Any other error stays general.
fn ownership_error(error: &io::Error) -> GuardianError {
    let kind = if error.raw_os_error() == Some(32) { ErrorKind::Owned } else { ErrorKind::General };
    let message = if kind == ErrorKind::Owned {
        "another guardian already owns this installation".to_owned()
    } else {
        format!("could not acquire exclusive installation ownership: {error}")
    };
    GuardianError(message, kind)
}

/// GC: whether a launch that ended in an error shows the error box. Only the person's own launch; never for their
/// Cancel or another guardian owning the installation (quiet, as GB), nor after a notice already told them; and not
/// when the installation cleanly has no WSL configuration (a stand-in runtime). An unreadable or damaged one gets it.
fn shows_error_box(launch: u8, kind: ErrorKind, notice_shown: bool, config_cleanly_absent: bool) -> bool {
    launch == LAUNCH_PERSON && kind != ErrorKind::Owned && !notice_shown && !config_cleanly_absent
}

impl Drop for GuardianMutex {
    fn drop(&mut self) {
        // SAFETY: this object uniquely owns a valid mutex handle until drop.
        unsafe {
            ReleaseMutex(self.handle);
            CloseHandle(self.handle);
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
struct FileIdentity {
    relative_path: String,
    bytes: u64,
    sha256: String,
}

#[derive(Clone, Debug, Eq, PartialEq)]
struct ActiveState {
    build_id: String,
    activated_at_ns: u128,
    health_host: String,
    health_port: u16,
    health_timeout_ms: u64,
    max_restart_attempts: u32,
    files: Vec<FileIdentity>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
struct ReplacementPlan {
    transaction_id: String,
    guardian_id: String,
    request_sha256: String,
    expected_active_build_id: String,
    candidate_build_id: String,
    candidate_root: PathBuf,
    operation_id: String,
    checkpoint_id: String,
    created_at_ns: u128,
    health_host: String,
    health_port: u16,
    health_timeout_ms: u64,
    max_restart_attempts: u32,
    handoff_path: PathBuf,
    handoff_bytes: u64,
    handoff_sha256: String,
    files: Vec<FileIdentity>,
    plan_sha256: String,
}

#[derive(Clone, Debug, Eq, PartialEq)]
struct ActivationJournal {
    transaction_id: String,
    request_sha256: String,
    plan_sha256: String,
    prior_build_id: String,
    candidate_build_id: String,
    phase: String,
    next_file_index: usize,
    backup_root: PathBuf,
    handoff_path: PathBuf,
    handoff_sha256: String,
    created_at_ns: u128,
}

#[derive(Clone, Debug, Eq, PartialEq)]
struct SafeModeState {
    build_id: String,
    reason: String,
    crash_count: u32,
    entered_at_ns: u128,
}

#[derive(Clone, Debug, Eq, PartialEq)]
struct WslDistroConfig {
    distro_name: String,
}

fn now_ns() -> Result<u128> {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|value| value.as_nanos())
        .map_err(|_| fail("system clock precedes the Unix epoch"))
}

fn validate_id(value: &str, field: &str) -> Result<()> {
    let bytes = value.as_bytes();
    if bytes.is_empty()
        || bytes.len() > 256
        || !bytes[0].is_ascii_alphanumeric()
        || !bytes.iter().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b':' | b'/' | b'-')
        })
    {
        return Err(fail(format!("{field} is not a bounded opaque identifier")));
    }
    Ok(())
}

fn validate_sha256(value: &str, field: &str) -> Result<()> {
    if value.len() != 64
        || !value
            .as_bytes()
            .iter()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(byte))
    {
        return Err(fail(format!("{field} is not lowercase SHA-256")));
    }
    Ok(())
}

fn validate_relative_path(value: &str) -> Result<()> {
    if !ENVELOPE_PATHS.contains(&value) {
        return Err(fail("replacement plan contains an unowned envelope path"));
    }
    let path = Path::new(value);
    if path.is_absolute()
        || path.components().any(|component| {
            matches!(
                component,
                Component::ParentDir | Component::RootDir | Component::Prefix(_)
            )
        })
    {
        return Err(fail("replacement path is not normalized and contained"));
    }
    Ok(())
}

fn read_bounded(path: &Path, maximum: u64) -> Result<Vec<u8>> {
    let metadata = fs::symlink_metadata(path)?;
    if metadata.file_type().is_symlink() || !metadata.is_file() {
        return Err(fail(format!("unsafe control file: {}", path.display())));
    }
    if metadata.len() > maximum {
        return Err(fail(format!(
            "control file exceeds bound: {}",
            path.display()
        )));
    }
    let mut result = Vec::with_capacity(usize::try_from(metadata.len()).unwrap_or(0));
    File::open(path)?
        .take(maximum + 1)
        .read_to_end(&mut result)?;
    if u64::try_from(result.len()).map_or(true, |length| length > maximum) {
        return Err(fail(format!(
            "control file exceeds bound: {}",
            path.display()
        )));
    }
    Ok(result)
}

fn utf8_lines<'a>(payload: &'a [u8], header: &str) -> Result<Vec<&'a str>> {
    let text = std::str::from_utf8(payload).map_err(|_| fail("control file is not UTF-8"))?;
    if text.contains('\0') || !text.ends_with('\n') {
        return Err(fail("control file is not canonical line text"));
    }
    let mut lines: Vec<&str> = text.lines().collect();
    if lines.first().copied() != Some(header) {
        return Err(fail("control file header is invalid"));
    }
    lines.remove(0);
    Ok(lines)
}

fn parse_file(parts: &[&str]) -> Result<FileIdentity> {
    if parts.len() != 4 || parts[0] != "file" {
        return Err(fail("file identity record is malformed"));
    }
    validate_relative_path(parts[1])?;
    let bytes = parts[2]
        .parse::<u64>()
        .map_err(|_| fail("file byte count is invalid"))?;
    if bytes == 0 || bytes > MAX_FILE_BYTES {
        return Err(fail("file byte count is outside its bound"));
    }
    validate_sha256(parts[3], "file sha256")?;
    Ok(FileIdentity {
        relative_path: parts[1].to_owned(),
        bytes,
        sha256: parts[3].to_owned(),
    })
}

fn validate_file_set(files: &[FileIdentity]) -> Result<()> {
    if files.len() != ENVELOPE_PATHS.len() {
        return Err(fail("envelope manifest must contain exactly six files"));
    }
    let observed: BTreeSet<&str> = files
        .iter()
        .map(|item| item.relative_path.as_str())
        .collect();
    let expected: BTreeSet<&str> = ENVELOPE_PATHS.into_iter().collect();
    if observed != expected {
        return Err(fail("envelope manifest is incomplete or duplicated"));
    }
    Ok(())
}

fn singleton(fields: &mut BTreeMap<String, String>, name: &str) -> Result<String> {
    fields
        .remove(name)
        .ok_or_else(|| fail(format!("control file omitted {name}")))
}

fn supported_wsl_distro(name: &str) -> bool {
    if name == AGENT_ROCKO_WSL_DISTRO { return true; }
    name.strip_prefix("linbox-Agent_Rocko_").is_some_and(|suffix| {
        !suffix.is_empty() && suffix.len() <= 48
            && suffix.as_bytes()[0].is_ascii_alphanumeric()
            && suffix.bytes().all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
    })
}

fn parse_wsl_config(payload: &[u8]) -> Result<WslDistroConfig> {
    let lines = utf8_lines(payload, WSL_CONFIG_HEADER)?;
    if lines.len() != 1 {
        return Err(fail("WSL configuration must contain exactly one field"));
    }
    let parts: Vec<&str> = lines[0].split('\t').collect();
    if parts.len() != 2 || parts[0] != "distro_name" {
        return Err(fail("WSL configuration is malformed"));
    }
    if !supported_wsl_distro(parts[1]) {
        return Err(fail("WSL configuration targets an unsupported distro"));
    }
    Ok(WslDistroConfig {
        distro_name: parts[1].to_owned(),
    })
}

fn wsl_config_content(config: &WslDistroConfig) -> Vec<u8> {
    format!("{WSL_CONFIG_HEADER}\ndistro_name\t{}\n", config.distro_name).into_bytes()
}

fn load_wsl_config(state_root: &Path) -> Result<Option<WslDistroConfig>> {
    let path = state_root.join("wsl-distro.guard");
    let settings = instance::load(state_root)?;
    if !path.exists() {
        if settings.is_some() { return Err(fail("Per-copy Linux identity is missing; use Create another copy")); }
        return Ok(None);
    }
    recover_atomic_file(&path)?;
    let config = parse_wsl_config(&read_bounded(&path, 1024)?)?;
    if settings.is_some_and(|value| value.distro != config.distro_name) {
        return Err(fail("Instance settings differ from this copy's Linux identity; create a separate copy instead"));
    }
    Ok(Some(config))
}

fn parse_active(payload: &[u8]) -> Result<ActiveState> {
    let lines = utf8_lines(payload, ACTIVE_HEADER)?;
    let mut fields = BTreeMap::new();
    let mut files = Vec::new();
    for line in lines {
        let parts: Vec<&str> = line.split('\t').collect();
        if parts.first().copied() == Some("file") {
            files.push(parse_file(&parts)?);
        } else if parts.len() == 2 {
            if fields
                .insert(parts[0].to_owned(), parts[1].to_owned())
                .is_some()
            {
                return Err(fail("active state contains a duplicate field"));
            }
        } else {
            return Err(fail("active state contains an invalid record"));
        }
    }
    validate_file_set(&files)?;
    let build_id = singleton(&mut fields, "build_id")?;
    validate_id(&build_id, "active build_id")?;
    let activated_at_ns = singleton(&mut fields, "activated_at_ns")?
        .parse::<u128>()
        .map_err(|_| fail("activated_at_ns is invalid"))?;
    let health_host = singleton(&mut fields, "health_host")?;
    if health_host != "127.0.0.1" {
        return Err(fail("guardian health host must be loopback"));
    }
    let health_port = singleton(&mut fields, "health_port")?
        .parse::<u16>()
        .map_err(|_| fail("health_port is invalid"))?;
    if health_port == 0 {
        return Err(fail("health_port cannot be zero"));
    }
    let health_timeout_ms = singleton(&mut fields, "health_timeout_ms")?
        .parse::<u64>()
        .map_err(|_| fail("health_timeout_ms is invalid"))?;
    if !(1..=900_000).contains(&health_timeout_ms) {
        return Err(fail("health_timeout_ms is outside its bound"));
    }
    let max_restart_attempts = singleton(&mut fields, "max_restart_attempts")?
        .parse::<u32>()
        .map_err(|_| fail("max_restart_attempts is invalid"))?;
    if !(1..=MAX_RESTART_ATTEMPTS).contains(&max_restart_attempts) {
        return Err(fail("max_restart_attempts is outside its bound"));
    }
    if !fields.is_empty() {
        return Err(fail("active state contains an unknown field"));
    }
    files.sort_by(|left, right| left.relative_path.cmp(&right.relative_path));
    Ok(ActiveState {
        build_id,
        activated_at_ns,
        health_host,
        health_port,
        health_timeout_ms,
        max_restart_attempts,
        files,
    })
}

fn active_content(state: &ActiveState) -> Vec<u8> {
    let mut rows = vec![
        ACTIVE_HEADER.to_owned(),
        format!("build_id\t{}", state.build_id),
        format!("activated_at_ns\t{}", state.activated_at_ns),
        format!("health_host\t{}", state.health_host),
        format!("health_port\t{}", state.health_port),
        format!("health_timeout_ms\t{}", state.health_timeout_ms),
        format!("max_restart_attempts\t{}", state.max_restart_attempts),
    ];
    rows.extend(state.files.iter().map(|item| {
        format!(
            "file\t{}\t{}\t{}",
            item.relative_path, item.bytes, item.sha256
        )
    }));
    (rows.join("\n") + "\n").into_bytes()
}

#[allow(clippy::too_many_lines)]
fn parse_plan(payload: &[u8]) -> Result<ReplacementPlan> {
    let lines = utf8_lines(payload, PLAN_HEADER)?;
    let mut fields = BTreeMap::new();
    let mut files = Vec::new();
    for line in lines {
        let parts: Vec<&str> = line.split('\t').collect();
        if parts.first().copied() == Some("file") {
            files.push(parse_file(&parts)?);
        } else if parts.len() == 2 {
            if fields
                .insert(parts[0].to_owned(), parts[1].to_owned())
                .is_some()
            {
                return Err(fail("replacement plan contains a duplicate field"));
            }
        } else {
            return Err(fail("replacement plan contains an invalid record"));
        }
    }
    validate_file_set(&files)?;
    let transaction_id = singleton(&mut fields, "transaction_id")?;
    let guardian_id = singleton(&mut fields, "guardian_id")?;
    let request_sha256 = singleton(&mut fields, "request_sha256")?;
    let expected_active_build_id = singleton(&mut fields, "expected_active_build_id")?;
    let candidate_build_id = singleton(&mut fields, "candidate_build_id")?;
    let operation_id = singleton(&mut fields, "operation_id")?;
    let checkpoint_id = singleton(&mut fields, "checkpoint_id")?;
    for (name, value) in [
        ("transaction_id", transaction_id.as_str()),
        ("guardian_id", guardian_id.as_str()),
        (
            "expected_active_build_id",
            expected_active_build_id.as_str(),
        ),
        ("candidate_build_id", candidate_build_id.as_str()),
        ("operation_id", operation_id.as_str()),
        ("checkpoint_id", checkpoint_id.as_str()),
    ] {
        validate_id(value, name)?;
    }
    if guardian_id != GUARDIAN_ID {
        return Err(fail("replacement plan targets another guardian"));
    }
    validate_sha256(&request_sha256, "request_sha256")?;
    let candidate_root = PathBuf::from(singleton(&mut fields, "candidate_root")?);
    let handoff_path = PathBuf::from(singleton(&mut fields, "handoff_path")?);
    if !candidate_root.is_absolute() || !handoff_path.is_absolute() {
        return Err(fail("replacement plan paths must be absolute"));
    }
    let created_at_ns = singleton(&mut fields, "created_at_ns")?
        .parse::<u128>()
        .map_err(|_| fail("created_at_ns is invalid"))?;
    let health_host = singleton(&mut fields, "health_host")?;
    if health_host != "127.0.0.1" {
        return Err(fail("guardian health host must be loopback"));
    }
    let health_port = singleton(&mut fields, "health_port")?
        .parse::<u16>()
        .map_err(|_| fail("health_port is invalid"))?;
    if health_port == 0 {
        return Err(fail("health_port cannot be zero"));
    }
    let health_timeout_ms = singleton(&mut fields, "health_timeout_ms")?
        .parse::<u64>()
        .map_err(|_| fail("health_timeout_ms is invalid"))?;
    if !(1..=900_000).contains(&health_timeout_ms) {
        return Err(fail("health_timeout_ms is outside its bound"));
    }
    let max_restart_attempts = singleton(&mut fields, "max_restart_attempts")?
        .parse::<u32>()
        .map_err(|_| fail("max_restart_attempts is invalid"))?;
    if !(1..=MAX_RESTART_ATTEMPTS).contains(&max_restart_attempts) {
        return Err(fail("max_restart_attempts is outside its bound"));
    }
    let handoff_bytes = singleton(&mut fields, "handoff_bytes")?
        .parse::<u64>()
        .map_err(|_| fail("handoff_bytes is invalid"))?;
    if handoff_bytes == 0 || handoff_bytes > 64 * 1024 {
        return Err(fail("handoff_bytes is outside its bound"));
    }
    let handoff_sha256 = singleton(&mut fields, "handoff_sha256")?;
    validate_sha256(&handoff_sha256, "handoff_sha256")?;
    if !fields.is_empty() {
        return Err(fail("replacement plan contains an unknown field"));
    }
    files.sort_by(|left, right| left.relative_path.cmp(&right.relative_path));
    Ok(ReplacementPlan {
        transaction_id,
        guardian_id,
        request_sha256,
        expected_active_build_id,
        candidate_build_id,
        candidate_root,
        operation_id,
        checkpoint_id,
        created_at_ns,
        health_host,
        health_port,
        health_timeout_ms,
        max_restart_attempts,
        handoff_path,
        handoff_bytes,
        handoff_sha256,
        files,
        plan_sha256: hex_sha256(payload),
    })
}

fn journal_content(journal: &ActivationJournal) -> Vec<u8> {
    let rows = [
        JOURNAL_HEADER.to_owned(),
        format!("transaction_id\t{}", journal.transaction_id),
        format!("request_sha256\t{}", journal.request_sha256),
        format!("plan_sha256\t{}", journal.plan_sha256),
        format!("prior_build_id\t{}", journal.prior_build_id),
        format!("candidate_build_id\t{}", journal.candidate_build_id),
        format!("phase\t{}", journal.phase),
        format!("next_file_index\t{}", journal.next_file_index),
        format!("backup_root\t{}", journal.backup_root.display()),
        format!("handoff_path\t{}", journal.handoff_path.display()),
        format!("handoff_sha256\t{}", journal.handoff_sha256),
        format!("created_at_ns\t{}", journal.created_at_ns),
    ];
    (rows.join("\n") + "\n").into_bytes()
}

fn parse_journal(payload: &[u8]) -> Result<ActivationJournal> {
    let lines = utf8_lines(payload, JOURNAL_HEADER)?;
    let mut fields = BTreeMap::new();
    for line in lines {
        let parts: Vec<&str> = line.split('\t').collect();
        if parts.len() != 2 || fields.insert(parts[0], parts[1]).is_some() {
            return Err(fail("activation journal contains an invalid record"));
        }
    }
    let take = |name: &'static str, fields: &mut BTreeMap<&str, &str>| {
        fields
            .remove(name)
            .map(str::to_owned)
            .ok_or_else(|| fail(format!("activation journal omitted {name}")))
    };
    let transaction_id = take("transaction_id", &mut fields)?;
    let request_sha256 = take("request_sha256", &mut fields)?;
    let plan_sha256 = take("plan_sha256", &mut fields)?;
    let prior_build_id = take("prior_build_id", &mut fields)?;
    let candidate_build_id = take("candidate_build_id", &mut fields)?;
    let phase = take("phase", &mut fields)?;
    for (name, value) in [
        ("transaction_id", transaction_id.as_str()),
        ("prior_build_id", prior_build_id.as_str()),
        ("candidate_build_id", candidate_build_id.as_str()),
    ] {
        validate_id(value, name)?;
    }
    validate_sha256(&request_sha256, "request_sha256")?;
    validate_sha256(&plan_sha256, "plan_sha256")?;
    if !matches!(
        phase.as_str(),
        "prepared"
            | "switching"
            | "activated"
            | "health_verified"
            | "completed"
            | "rolling_back"
            | "rolled_back"
            | "recovery_required"
    ) {
        return Err(fail("activation journal phase is invalid"));
    }
    let next_file_index = take("next_file_index", &mut fields)?
        .parse::<usize>()
        .map_err(|_| fail("journal file index is invalid"))?;
    if next_file_index > ENVELOPE_PATHS.len() {
        return Err(fail("journal file index exceeds its bound"));
    }
    let backup_root = PathBuf::from(take("backup_root", &mut fields)?);
    let handoff_path = PathBuf::from(take("handoff_path", &mut fields)?);
    if !backup_root.is_absolute() || !handoff_path.is_absolute() {
        return Err(fail("journal paths must be absolute"));
    }
    let handoff_sha256 = take("handoff_sha256", &mut fields)?;
    validate_sha256(&handoff_sha256, "handoff_sha256")?;
    let created_at_ns = take("created_at_ns", &mut fields)?
        .parse::<u128>()
        .map_err(|_| fail("journal created_at_ns is invalid"))?;
    if !fields.is_empty() {
        return Err(fail("activation journal contains an unknown field"));
    }
    Ok(ActivationJournal {
        transaction_id,
        request_sha256,
        plan_sha256,
        prior_build_id,
        candidate_build_id,
        phase,
        next_file_index,
        backup_root,
        handoff_path,
        handoff_sha256,
        created_at_ns,
    })
}

fn safe_mode_content(state: &SafeModeState) -> Vec<u8> {
    let rows = [
        SAFE_MODE_HEADER.to_owned(),
        format!("build_id\t{}", state.build_id),
        format!("reason\t{}", state.reason),
        format!("crash_count\t{}", state.crash_count),
        format!("entered_at_ns\t{}", state.entered_at_ns),
    ];
    (rows.join("\n") + "\n").into_bytes()
}

fn parse_safe_mode(payload: &[u8]) -> Result<SafeModeState> {
    let lines = utf8_lines(payload, SAFE_MODE_HEADER)?;
    let mut fields = BTreeMap::new();
    for line in lines {
        let parts: Vec<&str> = line.split('\t').collect();
        if parts.len() != 2 || fields.insert(parts[0], parts[1]).is_some() {
            return Err(fail("safe-mode state contains an invalid record"));
        }
    }
    let build_id = fields
        .remove("build_id")
        .ok_or_else(|| fail("safe-mode state omitted build_id"))?
        .to_owned();
    validate_id(&build_id, "safe-mode build_id")?;
    let reason = fields
        .remove("reason")
        .ok_or_else(|| fail("safe-mode state omitted reason"))?
        .to_owned();
    validate_id(&reason, "safe-mode reason")?;
    let crash_count = fields
        .remove("crash_count")
        .ok_or_else(|| fail("safe-mode state omitted crash_count"))?
        .parse::<u32>()
        .map_err(|_| fail("safe-mode crash_count is invalid"))?;
    let entered_at_ns = fields
        .remove("entered_at_ns")
        .ok_or_else(|| fail("safe-mode state omitted entered_at_ns"))?
        .parse::<u128>()
        .map_err(|_| fail("safe-mode entered_at_ns is invalid"))?;
    if !fields.is_empty() {
        return Err(fail("safe-mode state contains an unknown field"));
    }
    Ok(SafeModeState {
        build_id,
        reason,
        crash_count,
        entered_at_ns,
    })
}

fn stage_atomic_file(path: &Path, payload: &[u8]) -> Result<PathBuf> {
    let parent = path
        .parent()
        .ok_or_else(|| fail("state path has no parent directory"))?;
    fs::create_dir_all(parent)?;
    if fs::symlink_metadata(parent)?.file_type().is_symlink() {
        return Err(fail("state parent cannot be a link"));
    }
    let temporary = parent.join(format!(
        ".{}.{}.tmp",
        path.file_name()
            .and_then(OsStr::to_str)
            .ok_or_else(|| fail("state filename is not UTF-8"))?,
        now_ns()?
    ));
    let mut stream = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&temporary)?;
    stream.write_all(payload)?;
    stream.sync_all()?;
    Ok(temporary)
}

/// The committed prior copy `atomic_write` keeps while it swaps `path`.
fn previous_atomic_path(path: &Path) -> Result<PathBuf> {
    Ok(path.with_file_name(format!(
        ".{}.previous",
        path.file_name().and_then(OsStr::to_str).ok_or_else(|| fail("state filename is not UTF-8"))?
    )))
}

fn atomic_write(path: &Path, payload: &[u8]) -> Result<()> {
    let temporary = stage_atomic_file(path, payload)?;
    let previous = previous_atomic_path(path)?;
    if previous.exists() {
        fs::remove_file(&previous)?;
    }
    if path.exists() {
        fs::rename(path, &previous)?;
    }
    if let Err(error) = fs::rename(&temporary, path) {
        if previous.exists() && !path.exists() {
            let _ = fs::rename(&previous, path);
        }
        let _ = fs::remove_file(&temporary);
        return Err(error.into());
    }
    if previous.exists() {
        fs::remove_file(previous)?;
    }
    Ok(())
}

/// Settles an interrupted `atomic_write`. Mutates the directory, so only a
/// caller holding `GuardianMutex` may use it.
fn recover_atomic_file(path: &Path) -> Result<()> {
    let previous = previous_atomic_path(path)?;
    if !path.exists() && previous.exists() {
        fs::rename(&previous, path)?;
    } else if path.exists() && previous.exists() {
        fs::remove_file(previous)?;
    }
    Ok(())
}

/// Reads the committed copy of an atomically written file without settling it:
/// `path` first, then the `.previous` copy an interrupted swap left. Nothing is
/// renamed, created or deleted, so callers that do not own the installation
/// (`--guardian-status`) can use it. `None` means neither copy exists.
fn read_atomic_file_readonly(path: &Path, limit: u64) -> Result<Option<Vec<u8>>> {
    let previous = previous_atomic_path(path)?;
    // A concurrent owner's swap can move the committed copy between the two
    // reads; at every instant one of them exists, so a short retry settles it.
    for _ in 0..3 {
        for candidate in [path, previous.as_path()] {
            match fs::symlink_metadata(candidate) {
                Ok(_) => match read_bounded(candidate, limit) {
                    Ok(raw) => return Ok(Some(raw)),
                    Err(_) if !candidate.exists() => {}
                    Err(error) => return Err(error),
                },
                Err(error) if error.kind() == io::ErrorKind::NotFound => {}
                Err(error) => return Err(error.into()),
            }
        }
        if !path.exists() && !previous.exists() {
            return Ok(None);
        }
    }
    Err(fail("state file changed while it was read"))
}

fn append_event(
    state_root: &Path,
    event_type: &str,
    outcome: &str,
    details: &[(&str, String)],
) -> Result<()> {
    validate_id(event_type, "event_type")?;
    validate_id(outcome, "outcome")?;
    let mut rendered = format!(
        "{{\"schema_version\":1,\"observed_at_ns\":{},\"guardian_id\":\"{}\",\"event_type\":\"{}\",\"outcome\":\"{}\",\"details\":{{",
        now_ns()?,
        GUARDIAN_ID,
        event_type,
        outcome
    );
    for (index, (key, value)) in details.iter().enumerate() {
        if index > 0 {
            rendered.push(',');
        }
        rendered.push('"');
        rendered.push_str(&json_escape(key));
        rendered.push_str("\":\"");
        rendered.push_str(&json_escape(value));
        rendered.push('"');
    }
    rendered.push_str("}}\n");
    if rendered.len() > 64 * 1024 {
        return Err(fail("guardian event exceeds its bound"));
    }
    fs::create_dir_all(state_root)?;
    let path = state_root.join("operations.jsonl");
    if path.exists() && fs::symlink_metadata(&path)?.file_type().is_symlink() {
        return Err(fail("guardian event log cannot be a link"));
    }
    rotate_diagnostic_log(&path, 8 * 1024 * 1024)?;
    let mut stream = OpenOptions::new().create(true).append(true).open(path)?;
    stream.write_all(rendered.as_bytes())?;
    stream.sync_data()?;
    Ok(())
}

fn json_escape(value: &str) -> String {
    let mut output = String::new();
    for character in value.chars() {
        match character {
            '"' => output.push_str("\\\""),
            '\\' => output.push_str("\\\\"),
            '\n' => output.push_str("\\n"),
            '\r' => output.push_str("\\r"),
            '\t' => output.push_str("\\t"),
            value if value < ' ' => {
                let _ = write!(output, "\\u{:04x}", u32::from(value));
            }
            value => output.push(value),
        }
    }
    output
}

fn hash_file(path: &Path) -> Result<(u64, String)> {
    hash_file_with_limit(path, MAX_FILE_BYTES)
}

fn hash_file_with_limit(path: &Path, maximum: u64) -> Result<(u64, String)> {
    // In production isolate a blocked drive read from the monitoring thread.
    // The unit-test executable has Rust's test harness as its entry point.
    if cfg!(test) { return hash_stream(path, maximum); }
    let output = helper::output(Command::new(env::current_exe()?).arg("--guardian-hash")
        .arg(maximum.to_string()).arg(path).stdin(Stdio::null()), "Checking installation files", &[])?;
    hash_answer(&output)
}

fn hash_answer(output: &std::process::Output) -> Result<(u64, String)> {
    if !output.status.success() { return Err(fail(String::from_utf8_lossy(&output.stderr).into_owned())); }
    let answer = std::str::from_utf8(&output.stdout).map_err(|_| fail("Unreadable file check"))?;
    let (size, hash) = answer.trim().split_once(' ').ok_or_else(|| fail("Missing file check"))?;
    validate_sha256(hash, "file check")?;
    Ok((size.parse().map_err(|_| fail("Invalid file size"))?, hash.to_owned()))
}

fn hash_stream(path: &Path, maximum: u64) -> Result<(u64, String)> {
    let metadata = fs::symlink_metadata(path)?;
    if metadata.file_type().is_symlink() || !metadata.is_file() {
        return Err(fail(format!("unsafe product file: {}", path.display())));
    }
    if metadata.len() == 0 || metadata.len() > maximum {
        return Err(fail(format!(
            "product file is outside bounds: {}",
            path.display()
        )));
    }
    let mut hasher = FileSha256::new()?;
    let mut reader = BufReader::with_capacity(1024 * 1024, File::open(path)?);
    let mut buffer = vec![0_u8; 1024 * 1024];
    let mut count = 0_u64;
    loop {
        let read = reader.read(&mut buffer)?;
        if read == 0 {
            break;
        }
        count = count
            .checked_add(u64::try_from(read).map_err(|_| fail("file read overflow"))?)
            .ok_or_else(|| fail("file byte count overflow"))?;
        if count > maximum {
            return Err(fail("product file exceeds its byte limit"));
        }
        hasher.update(&buffer[..read])?;
    }
    if count != metadata.len() {
        return Err(fail("product file changed while hashing"));
    }
    Ok((count, hasher.finalize_hex()?))
}

fn hash_owned(root: &Path, relative: &str) -> Result<(u64, String)> {
    validate_relative_path(relative)?;
    let canonical_root = fs::canonicalize(root)?;
    let target = root.join(relative);
    let canonical_target = fs::canonicalize(&target)?;
    if !canonical_target.starts_with(&canonical_root) || canonical_target == canonical_root {
        return Err(fail("product file escaped its root"));
    }
    hash_stream(&target, MAX_FILE_BYTES)
}

fn verify_identity(root: &Path, identity: &FileIdentity) -> Result<()> {
    validate_relative_path(&identity.relative_path)?;
    let (bytes, sha256) = if cfg!(test) { hash_owned(root, &identity.relative_path)? } else {
        let out = helper::output(Command::new(env::current_exe()?).arg("--guardian-verify")
            .arg(root).arg(&identity.relative_path), "Checking installation files", &[])?;
        hash_answer(&out)?
    };
    check_identity(identity, (bytes, sha256))
}

fn check_identity(identity: &FileIdentity, (bytes, sha256): (u64, String)) -> Result<()> {
    if bytes != identity.bytes || sha256 != identity.sha256 {
        return Err(fail(format!(
            "product file identity mismatch: {}",
            identity.relative_path
        )));
    }
    Ok(())
}

fn inspect_envelope(root: &Path, build_id: &str) -> Result<ActiveState> {
    validate_id(build_id, "build_id")?;
    let metadata = fs::symlink_metadata(root)?;
    if metadata.file_type().is_symlink() || !metadata.is_dir() {
        return Err(fail("install root must be a real directory"));
    }
    let mut files = Vec::new();
    for relative_path in ENVELOPE_PATHS {
        let (bytes, sha256) = hash_file(&root.join(relative_path))?;
        files.push(FileIdentity {
            relative_path: relative_path.to_owned(),
            bytes,
            sha256,
        });
    }
    files.sort_by(|left, right| left.relative_path.cmp(&right.relative_path));
    Ok(ActiveState {
        build_id: build_id.to_owned(),
        activated_at_ns: now_ns()?,
        health_host: "127.0.0.1".to_owned(),
        health_port: 10_190,
        health_timeout_ms: DEFAULT_HEALTH_TIMEOUT_MS,
        max_restart_attempts: 3,
        files,
    })
}

fn read_active(state_root: &Path) -> Result<ActiveState> {
    let path = state_root.join("active.guard");
    recover_atomic_file(&path)?;
    let mut active = parse_active(&read_bounded(&path, MAX_CONTROL_BYTES)?)?;
    if let Some(settings) = instance::load(state_root)? { active.health_port = settings.port; }
    Ok(active)
}

/// `read_active` for callers that do not own the installation: never settles files.
fn read_active_readonly(state_root: &Path) -> Result<ActiveState> {
    let raw = read_atomic_file_readonly(&state_root.join("active.guard"), MAX_CONTROL_BYTES)?
        .ok_or_else(|| fail("active guardian state is missing"))?;
    let mut active = parse_active(&raw)?;
    if let Some(settings) = instance::load(state_root)? { active.health_port = settings.port; }
    Ok(active)
}

fn verify_active(install_root: &Path, active: &ActiveState) -> Result<()> {
    verify_runtime_envelope(install_root, active, false)
}

fn verify_runtime_envelope(install_root: &Path, active: &ActiveState, rootfs_installed: bool) -> Result<()> {
    if cfg!(test) { return verify_envelope_files(install_root, active, rootfs_installed); }
    // One worker owns the six checks, including canonicalization and the installed archive size check.
    let out = helper::output(Command::new(env::current_exe()?).arg("--guardian-envelope").arg(install_root)
        .arg(if rootfs_installed { "installed" } else { "full" })
        .arg(String::from_utf8(active_content(active)).map_err(|_| fail("Invalid installation record"))?), "Checking installation files", &[])?;
    if out.status.success() { Ok(()) } else { Err(fail(String::from_utf8_lossy(&out.stderr).trim().to_owned())) }
}

fn verify_envelope_files(install_root: &Path, active: &ActiveState, rootfs_installed: bool) -> Result<()> {
    for identity in &active.files {
        // A matching installed WSL generation does not read the source archive.
        // Candidate activation and every import/recovery still verify it fully.
        if rootfs_installed && identity.relative_path == "linux/rootfs.tar.gz" {
            let canonical_root = fs::canonicalize(install_root)?;
            let archive = install_root.join(&identity.relative_path);
            let metadata = fs::symlink_metadata(&archive)?;
            let canonical_archive = fs::canonicalize(&archive)?;
            if !metadata.is_file()
                || metadata.file_type().is_symlink()
                || metadata.len() != identity.bytes
                || !canonical_archive.starts_with(&canonical_root)
            {
                return Err(fail("installed rootfs source archive is missing or unsafe"));
            }
            continue;
        }
        check_identity(identity, hash_owned(install_root, &identity.relative_path)?)?;
    }
    Ok(())
}

fn managed_child(root: &Path, child: &Path) -> Result<()> {
    let canonical_root = fs::canonicalize(root)?;
    let canonical_child = fs::canonicalize(child)?;
    if canonical_child == canonical_root || !canonical_child.starts_with(&canonical_root) {
        return Err(fail("managed path escaped its root"));
    }
    Ok(())
}

fn remove_managed_directory(root: &Path, child: &Path) -> Result<()> {
    if !child.exists() {
        return Ok(());
    }
    managed_child(root, child)?;
    let metadata = fs::symlink_metadata(child)?;
    if metadata.file_type().is_symlink() || !metadata.is_dir() {
        return Err(fail("managed cleanup target is not a real directory"));
    }
    fs::remove_dir_all(child)?;
    Ok(())
}

fn materialize_file(source: &Path, destination: &Path) -> Result<()> {
    if let Some(parent) = destination.parent() {
        fs::create_dir_all(parent)?;
    }
    if fs::hard_link(source, destination).is_err() {
        // Both staging and rollback require a fresh destination.
        if cfg!(test) { windows_seam::copy_new(source, destination)?; }
        else {
            let out = helper::output(Command::new(env::current_exe()?).arg("--guardian-copy-new")
                .arg(source).arg(destination), "Copying the installation files", &[destination])?;
            if !out.status.success() { return Err(fail(wsl_diagnostic(&out))); }
        }
    }
    Ok(())
}

fn stage_and_backup(
    install_root: &Path,
    state_root: &Path,
    active: &ActiveState,
    plan: &ReplacementPlan,
) -> Result<(PathBuf, PathBuf)> {
    let staging_root = state_root.join("staging").join(&plan.transaction_id);
    let backup_root = state_root.join("backups").join(&plan.transaction_id);
    if staging_root.exists() || backup_root.exists() {
        return Err(fail("replacement transaction already has staging state"));
    }
    for identity in &plan.files {
        verify_identity(&plan.candidate_root, identity)?;
    }
    for identity in &active.files {
        verify_identity(install_root, identity)?;
    }
    let handoff = read_bounded(&plan.handoff_path, 64 * 1024)?;
    if u64::try_from(handoff.len()) != Ok(plan.handoff_bytes)
        || hex_sha256(&handoff) != plan.handoff_sha256
    {
        return Err(fail("recovery handoff identity mismatch"));
    }
    fs::create_dir_all(&staging_root)?;
    fs::create_dir_all(&backup_root)?;
    for identity in &plan.files {
        let staged = staging_root.join(Path::new(&identity.relative_path));
        materialize_file(
            &plan.candidate_root.join(Path::new(&identity.relative_path)),
            &staged,
        )?;
        verify_identity(&staging_root, identity)?;
    }
    for identity in &active.files {
        let backup = backup_root.join(Path::new(&identity.relative_path));
        materialize_file(
            &install_root.join(Path::new(&identity.relative_path)),
            &backup,
        )?;
        verify_identity(&backup_root, identity)?;
    }
    atomic_write(&backup_root.join("active.guard"), &active_content(active))?;
    atomic_write(&backup_root.join("recovery-handoff.json"), &handoff)?;
    Ok((staging_root, backup_root))
}

fn switch_one_file(
    install_root: &Path,
    staging_root: &Path,
    identity: &FileIdentity,
) -> Result<()> {
    let destination = install_root.join(Path::new(&identity.relative_path));
    let staged = staging_root.join(Path::new(&identity.relative_path));
    verify_identity(staging_root, identity)?;
    if destination.exists() {
        let metadata = fs::symlink_metadata(&destination)?;
        if metadata.file_type().is_symlink() || !metadata.is_file() {
            return Err(fail("installed envelope target is unsafe"));
        }
        fs::remove_file(&destination)?;
    }
    if let Some(parent) = destination.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::rename(&staged, &destination)?;
    // The complete final envelope is verified before publishing active.guard.
    Ok(())
}

fn write_journal(state_root: &Path, journal: &ActivationJournal) -> Result<PathBuf> {
    let path = state_root
        .join("transactions")
        .join(format!("{}.guard", journal.transaction_id));
    atomic_write(&path, &journal_content(journal))?;
    append_event(
        state_root,
        "guardian.replacement.phase",
        &journal.phase,
        &[
            ("transaction_id", journal.transaction_id.clone()),
            ("candidate_build_id", journal.candidate_build_id.clone()),
            ("next_file_index", journal.next_file_index.to_string()),
        ],
    )?;
    Ok(path)
}

fn apply_plan(
    install_root: &Path,
    state_root: &Path,
    plan_path: &Path,
) -> Result<ActivationJournal> {
    let payload = read_bounded(plan_path, MAX_CONTROL_BYTES)?;
    let plan = parse_plan(&payload)?;
    let active = read_active(state_root)?;
    if active.build_id != plan.expected_active_build_id {
        return Err(fail("installed build changed after replacement review"));
    }
    let candidate_root = fs::canonicalize(&plan.candidate_root)?;
    if fs::symlink_metadata(&candidate_root)?
        .file_type()
        .is_symlink()
        || !candidate_root.is_dir()
    {
        return Err(fail("candidate root must be a real directory"));
    }
    let canonical_install_root = fs::canonicalize(install_root)?;
    if canonical_install_root.components().next() != candidate_root.components().next() {
        return Err(fail("candidate and installation must share one volume"));
    }
    let (staging_root, backup_root) = stage_and_backup(install_root, state_root, &active, &plan)?;
    let stable_handoff = state_root
        .join("handoffs")
        .join(format!("{}.json", plan.transaction_id));
    atomic_write(
        &stable_handoff,
        &read_bounded(&plan.handoff_path, 64 * 1024)?,
    )?;
    let mut journal = ActivationJournal {
        transaction_id: plan.transaction_id.clone(),
        request_sha256: plan.request_sha256.clone(),
        plan_sha256: plan.plan_sha256.clone(),
        prior_build_id: active.build_id,
        candidate_build_id: plan.candidate_build_id.clone(),
        phase: "prepared".to_owned(),
        next_file_index: 0,
        backup_root,
        handoff_path: stable_handoff,
        handoff_sha256: plan.handoff_sha256.clone(),
        created_at_ns: plan.created_at_ns,
    };
    write_journal(state_root, &journal)?;
    "switching".clone_into(&mut journal.phase);
    write_journal(state_root, &journal)?;
    for (index, identity) in plan.files.iter().enumerate() {
        if let Err(error) = switch_one_file(install_root, &staging_root, identity) {
            "rolling_back".clone_into(&mut journal.phase);
            write_journal(state_root, &journal)?;
            rollback_transaction(install_root, state_root, &mut journal)?;
            return Err(fail(format!(
                "replacement switch failed and rolled back: {error}"
            )));
        }
        journal.next_file_index = index + 1;
        write_journal(state_root, &journal)?;
    }
    let candidate = ActiveState {
        build_id: plan.candidate_build_id,
        activated_at_ns: now_ns()?,
        health_host: plan.health_host,
        health_port: plan.health_port,
        health_timeout_ms: plan.health_timeout_ms,
        max_restart_attempts: plan.max_restart_attempts,
        files: plan.files,
    };
    verify_switched_envelope(install_root, state_root, &candidate, &mut journal)?;
    atomic_write(
        &state_root.join("active.guard"),
        &active_content(&candidate),
    )?;
    "activated".clone_into(&mut journal.phase);
    write_journal(state_root, &journal)?;
    remove_managed_directory(&state_root.join("staging"), &staging_root)?;
    let pending = state_root.join("pending.guard");
    if pending.exists()
        && hex_sha256(&read_bounded(&pending, MAX_CONTROL_BYTES)?) == plan.plan_sha256
    {
        fs::remove_file(pending)?;
    }
    atomic_write(
        &state_root.join("last-transaction.guard"),
        &journal_content(&journal),
    )?;
    Ok(journal)
}

fn verify_switched_envelope(
    install_root: &Path,
    state_root: &Path,
    candidate: &ActiveState,
    journal: &mut ActivationJournal,
) -> Result<()> {
    if let Err(error) = verify_active(install_root, candidate) {
        if error.1 == ErrorKind::Unconfirmed { return Err(error); }
        rollback_transaction(install_root, state_root, journal)?;
        return Err(GuardianError(format!("replacement final verification failed and rolled back: {error}"), error.1));
    }
    Ok(())
}

fn restore_file(install_root: &Path, backup_root: &Path, identity: &FileIdentity) -> Result<()> {
    verify_identity(backup_root, identity)?;
    let destination = install_root.join(Path::new(&identity.relative_path));
    let temporary = install_root.join(format!("{}.guardian-restore", identity.relative_path));
    if let Some(parent) = temporary.parent() {
        fs::create_dir_all(parent)?;
    }
    if temporary.exists() {
        fs::remove_file(&temporary)?;
    }
    materialize_file(
        &backup_root.join(Path::new(&identity.relative_path)),
        &temporary,
    )?;
    if destination.exists() {
        fs::remove_file(&destination)?;
    }
    fs::rename(&temporary, &destination)?;
    verify_identity(install_root, identity)
}

fn require_rollback_authority(state_root: &Path, journal: &ActivationJournal) -> Result<()> {
    // Only an explicit --guardian-rollback can name a settled transaction.
    if journal.phase == "rolled_back" {
        return Err(fail("replacement transaction is already rolled back"));
    }
    // Once accepted, the candidate may have written data the prior reader cannot
    // understand. A retained binary backup is not retained-data compatibility.
    // The durable record also decides: a caller's copy, such as a lagging
    // last-transaction.guard, can still say "activated" after acceptance.
    let path = state_root
        .join("transactions")
        .join(format!("{}.guard", journal.transaction_id));
    recover_atomic_file(&path)?;
    let recorded = parse_journal(&read_bounded(&path, MAX_CONTROL_BYTES)?)?;
    let accepted = |phase: &str| matches!(phase, "health_verified" | "completed");
    if accepted(&journal.phase) || accepted(&recorded.phase) {
        return Err(fail(
            "accepted replacement cannot be rolled back against retained data; compatible recovery is required",
        ));
    }
    // The durable record settles a finished rollback too: a stale caller copy
    // or leftover must never replay the restore over the live Linux state.
    if recorded.phase == "rolled_back" {
        return Err(fail("replacement transaction is already rolled back"));
    }
    if recorded.prior_build_id != journal.prior_build_id
        || recorded.candidate_build_id != journal.candidate_build_id
        || recorded.backup_root != journal.backup_root
    {
        return Err(fail("rollback journal differs from its transaction record"));
    }
    // A later replacement owns the installation; restoring this backup would
    // downgrade it against data this transaction never saw.
    let active = read_active(state_root)?;
    if active.build_id != journal.prior_build_id && active.build_id != journal.candidate_build_id {
        return Err(fail(
            "a later build is active; this replacement can no longer be rolled back",
        ));
    }
    Ok(())
}

fn rollback_transaction(
    install_root: &Path,
    state_root: &Path,
    journal: &mut ActivationJournal,
) -> Result<()> {
    require_rollback_authority(state_root, journal)?;
    let prior_payload = read_bounded(&journal.backup_root.join("active.guard"), MAX_CONTROL_BYTES)?;
    let prior = parse_active(&prior_payload)?;
    if prior.build_id != journal.prior_build_id {
        "recovery_required".clone_into(&mut journal.phase);
        write_journal(state_root, journal)?;
        return Err(fail("rollback active identity differs from the journal"));
    }
    "rolling_back".clone_into(&mut journal.phase);
    write_journal(state_root, journal)?;
    for identity in &prior.files {
        restore_file(install_root, &journal.backup_root, identity)?;
    }
    verify_active(install_root, &prior)?;
    atomic_write(&state_root.join("active.guard"), &prior_payload)?;
    if let Err(error) = catalog_after_switch(state_root, journal, "rollback") {
        if error.1 == ErrorKind::Unconfirmed { return Err(error); }
        "recovery_required".clone_into(&mut journal.phase);
        write_journal(state_root, journal)?;
        return Err(error);
    }
    // Catalog recovery above refuses later component work before replacing
    // Linux. Preserve the corrected, latest persistent state across recovery.
    if let Some(config) = load_wsl_config(state_root)? {
        restore_live_wsl_generation(state_root, journal, &config)?;
    }
    application_source::advisory_baseline(state_root, application_source::discard_switch_baseline(
        state_root, &hex_sha256(journal.transaction_id.as_bytes())));
    "rolled_back".clone_into(&mut journal.phase);
    write_journal(state_root, journal)?;
    atomic_write(
        &state_root.join("last-transaction.guard"),
        &journal_content(journal),
    )?;
    wsl_recovery::cleanup(state_root, journal);
    Ok(())
}

fn load_last_journal(state_root: &Path) -> Result<Option<ActivationJournal>> {
    let path = state_root.join("last-transaction.guard");
    recover_atomic_file(&path)?;
    if !path.exists() { return Ok(None); }
    parse_journal(&read_bounded(&path, MAX_CONTROL_BYTES)?).map(Some)
}

/// `load_last_journal` for callers that do not own the installation: never settles files.
fn load_last_journal_readonly(state_root: &Path) -> Result<Option<ActivationJournal>> {
    read_atomic_file_readonly(&state_root.join("last-transaction.guard"), MAX_CONTROL_BYTES)?
        .map(|raw| parse_journal(&raw))
        .transpose()
}

/// Only this many unsettled journals may wait for recovery at one start.
const MAX_UNRESOLVED_TRANSACTIONS: usize = 64;
/// Settled journals kept as history; older ones are pruned.
const MAX_RETAINED_COMPLETED_JOURNALS: usize = 16;
/// Upper bound on directory entries inspected in `transactions/`.
const MAX_TRANSACTION_INVENTORY: usize = 4096;

fn journal_settled(phase: &str) -> bool {
    matches!(phase, "completed" | "rolled_back")
}

/// Journal ids named by `<id>.guard` or by the `.<id>.guard.previous` copy a
/// crash between `atomic_write`'s two renames leaves alone. Uncommitted
/// `.*.tmp` stages never carried journal authority and are removed. Neither a
/// stage nor a `.previous` copy is ever parsed directly as a journal.
fn transaction_journal_ids(transaction_root: &Path) -> Result<BTreeSet<String>> {
    let mut ids = BTreeSet::new();
    for (index, entry) in fs::read_dir(transaction_root)?.enumerate() {
        if index >= MAX_TRANSACTION_INVENTORY {
            return Err(fail("guardian transaction inventory exceeds its bound"));
        }
        let entry = entry?;
        if !entry.file_type()?.is_file() {
            continue;
        }
        let name = entry.file_name();
        let Some(name) = name.to_str() else { continue };
        let id = if let Some(stage) = name.strip_prefix('.') {
            if let Some(id) = stage.strip_suffix(".guard.previous") {
                id
            } else {
                if Path::new(stage).extension().is_some_and(|extension| extension.eq_ignore_ascii_case("tmp")) {
                    fs::remove_file(entry.path())?;
                }
                continue;
            }
        } else if let Some(id) = name.strip_suffix(".guard") {
            id
        } else {
            continue;
        };
        if validate_id(id, "transaction_id").is_ok() {
            ids.insert(id.to_owned());
        }
    }
    Ok(ids)
}

fn recover_incomplete(install_root: &Path, state_root: &Path) -> Result<()> {
    let transaction_root = state_root.join("transactions");
    if !transaction_root.exists() {
        return Ok(());
    }
    let mut journals = Vec::new();
    let mut unresolved = 0_usize;
    for id in transaction_journal_ids(&transaction_root)? {
        let path = transaction_root.join(format!("{id}.guard"));
        recover_atomic_file(&path)?;
        let journal = parse_journal(&read_bounded(&path, MAX_CONTROL_BYTES)?)?;
        if !journal_settled(&journal.phase) {
            unresolved += 1;
            // Settled history never counts: only unresolved work can refuse a start.
            if unresolved > MAX_UNRESOLVED_TRANSACTIONS {
                return Err(fail("guardian transaction count exceeds its bound"));
            }
        }
        journals.push(journal);
    }
    for mut journal in journals {
        if matches!(
            journal.phase.as_str(),
            "prepared" | "switching" | "rolling_back"
        ) {
            rollback_transaction(install_root, state_root, &mut journal)?;
        } else if journal_settled(&journal.phase) {
            // Settled: never replayed, only its leftover recovery files are cleaned.
            wsl_recovery::cleanup(state_root, &journal);
        } else if journal.phase == "recovery_required" {
            return Err(recovery_notice(fail("a replacement transaction requires operator recovery")));
        }
    }
    prune_completed_journals_logged(state_root);
    Ok(())
}

/// Delete only old settled (`completed`/`rolled_back`) journal files, keeping
/// the newest `MAX_RETAINED_COMPLETED_JOURNALS`. Never deletes an unresolved
/// journal, the last transaction, the one that installed the active build, or
/// one whose retained rootfs archive `diagnostics::prune_rootfs_backups` still
/// needs to find. Requires `GuardianMutex`.
fn prune_completed_journals(state_root: &Path) -> Result<usize> {
    if state_root.join("pending.guard").exists()
        || state_root.join("wsl-replacement/pending.guard").exists()
    {
        return Ok(0);
    }
    let transaction_root = state_root.join("transactions");
    if !transaction_root.is_dir() {
        return Ok(0);
    }
    managed_child(state_root, &transaction_root)?;
    let last = load_last_journal(state_root)?.map(|journal| journal.transaction_id);
    // Without a readable active record nothing can be proven unreferenced.
    let Ok(active) = read_active(state_root) else { return Ok(0) };
    let mut settled = Vec::new();
    for id in transaction_journal_ids(&transaction_root)? {
        let path = transaction_root.join(format!("{id}.guard"));
        recover_atomic_file(&path)?;
        let journal = parse_journal(&read_bounded(&path, MAX_CONTROL_BYTES)?)?;
        if journal_settled(&journal.phase) {
            settled.push((journal, path));
        }
    }
    settled.sort_by(|(left, _), (right, _)| {
        right.created_at_ns.cmp(&left.created_at_ns)
            .then_with(|| right.transaction_id.cmp(&left.transaction_id))
    });
    let mut removed = 0;
    for (journal, path) in settled.iter().skip(MAX_RETAINED_COMPLETED_JOURNALS) {
        if last.as_ref() == Some(&journal.transaction_id)
            || journal.candidate_build_id == active.build_id
            || journal.backup_root.join("linux/rootfs.tar.gz").exists()
        {
            continue;
        }
        managed_child(&transaction_root, path)?;
        fs::remove_file(path)?;
        let previous = previous_atomic_path(path)?;
        if previous.is_file() {
            fs::remove_file(previous)?;
        }
        removed += 1;
    }
    Ok(removed)
}

/// Retention is housekeeping: a failure is recorded, never fatal to the caller.
fn prune_completed_journals_logged(state_root: &Path) {
    match prune_completed_journals(state_root) {
        Ok(0) => {}
        Ok(count) => {
            let _ = append_event(state_root, "guardian.journals.pruned", "completed",
                &[("journals_removed", count.to_string())]);
        }
        Err(error) => {
            let _ = append_event(state_root, "guardian.journals.prune_failed", "failed",
                &[("error", error.to_string())]);
        }
    }
}

fn compact_http(value: &[u8]) -> Vec<u8> {
    let mut output = Vec::with_capacity(value.len());
    let mut inside = false;
    let mut escaped = false;
    for byte in value {
        if inside {
            output.push(*byte);
            if escaped {
                escaped = false;
            } else if *byte == b'\\' {
                escaped = true;
            } else if *byte == b'"' {
                inside = false;
            }
        } else if *byte == b'"' {
            inside = true;
            output.push(*byte);
        } else if !byte.is_ascii_whitespace() {
            output.push(*byte);
        }
    }
    output
}

fn health_ready(active: &ActiveState, source_revision: Option<&str>, copy: Option<&str>, instance: Option<&str>) -> bool {
    let address = SocketAddr::from(([127, 0, 0, 1], active.health_port));
    let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_millis(500)) else {
        return false;
    };
    if stream
        .set_read_timeout(Some(Duration::from_secs(1)))
        .is_err()
        || stream
            .set_write_timeout(Some(Duration::from_secs(1)))
            .is_err()
    {
        return false;
    }
    let request =
        b"GET /api/runtime-identity HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n";
    if stream.write_all(request).is_err() {
        return false;
    }
    let deadline = std::time::Instant::now() + Duration::from_secs(2);
    let mut payload = Vec::new();
    let mut buffer = [0_u8; 4096];
    loop {
        let remaining = deadline.saturating_duration_since(std::time::Instant::now());
        if remaining.is_zero() || stream.set_read_timeout(Some(remaining)).is_err() {
            return false;
        }
        let Ok(count) = stream.read(&mut buffer) else {
            return false;
        };
        if std::time::Instant::now() >= deadline {
            return false;
        }
        if count == 0 {
            break;
        }
        if count > MAX_HTTP_BYTES - payload.len() {
            return false;
        }
        payload.extend_from_slice(&buffer[..count]);
    }
    health_payload_matches(&payload, &active.build_id, copy, instance)
        && source_revision.is_none_or(|revision| {
            let expected = format!("\"source_revision\":\"{revision}\"");
            compact_http(&payload).windows(expected.len()).any(|value| value == expected.as_bytes())
        })
}

fn health_payload_matches(payload: &[u8], build_id: &str, copy: Option<&str>, instance: Option<&str>) -> bool {
    let status_ok = payload.starts_with(b"HTTP/1.1 200");
    let compact = compact_http(payload);
    let build = format!("\"build_id\":\"{build_id}\"");
    status_ok
        && compact
            .windows(build.len())
            .any(|window| window == build.as_bytes())
        && compact
            .windows(b"\"instance_id\":\"".len())
            .any(|window| window == b"\"instance_id\":\"")
        && copy.is_none_or(|value| {
            let expected = format!("\"copy_distro\":\"{value}\"");
            !compact.windows(b"\"copy_distro\":".len()).any(|part| part == b"\"copy_distro\":")
                || compact.windows(expected.len()).any(|part| part == expected.as_bytes())
        })
        && instance.is_none_or(|value| {
            let expected = format!("\"instance_id\":\"{value}\"");
            compact.windows(expected.len()).any(|part| part == expected.as_bytes())
        })
}

fn wsl_distribution_registered(config: &WslDistroConfig) -> Result<bool> {
    let output = helper::output(Command::new("wsl.exe").creation_flags(0x0800_0000)
        .args(["--list", "--quiet"]), "Listing Linux installations", &[])?;
    if !output.status.success() {
        return Err(fail("could not enumerate WSL distributions"));
    }
    let listed = backend_check::decode(&output.stdout).ok_or_else(|| fail("Unreadable list of Linux installations"))?;
    Ok(listed.lines().any(|line| line.trim() == config.distro_name))
}

fn wsl_installed_build_id(config: &WslDistroConfig) -> Result<Option<String>> {
    let output = helper::output(Command::new("wsl.exe").creation_flags(0x0800_0000)
        .args([
            "--distribution",
            &config.distro_name,
            "--user",
            "root",
            "--exec",
            "/bin/sh",
            "-c",
            "if test ! -e /etc/agent-rocko-build-id && test ! -L /etc/agent-rocko-build-id; then exit 0; fi; test -f /etc/agent-rocko-build-id && test ! -L /etc/agent-rocko-build-id && test \"$(stat -c %s /etc/agent-rocko-build-id)\" -ge 2 && test \"$(stat -c %s /etc/agent-rocko-build-id)\" -le 257 && head -c 257 /etc/agent-rocko-build-id",
        ]), "Checking the Linux installation", &[])?;
    parse_wsl_build_identity(output.status.success(), &output.stdout)
}

fn parse_wsl_build_identity(success: bool, stdout: &[u8]) -> Result<Option<String>> {
    // A failed WSL command is not evidence that the build marker is missing.
    // Only the script's successful explicit absence check may authorize migration.
    if !success {
        return Err(fail(
            "could not inspect the installed WSL build identity; existing distro was not replaced",
        ));
    }
    if stdout.len() > 257 {
        return Err(fail("installed WSL build identity exceeds its bound"));
    }
    if stdout.is_empty() {
        return Ok(None);
    }
    let value = std::str::from_utf8(stdout)
        .map_err(|_| fail("installed WSL build identity is not UTF-8"))?
        .trim();
    validate_id(value, "installed WSL build identity")?;
    Ok(Some(value.to_owned()))
}

/// The one ownership rule (`wsl_owner.ps1`): true when exactly one registration has this name and its disk lives in
/// this installation (the install root, or `<state>\wsl-generations\generation-N|recovery-N`); false when none has the
/// name. Another folder's, an ambiguous or an unreadable registration is an error. Read-only.
fn wsl_registration_owned(config: &WslDistroConfig, state_root: &Path) -> Result<bool> {
    Ok(wsl_owned_disk(config, state_root, |cmd| helper::output(cmd, "Checking who owns this Linux installation", &[]))?.is_some())
}

/// The same rule, with the owned registration's disk file itself (its folder joined with the registry's `VhdFileName`,
/// `ext4.vhdx` when absent) for the automatic shrink: an empty path when the script's second line is missing or could
/// not be read, which only the shrink uses (it then leaves the main disk alone).
fn wsl_owned_disk(config: &WslDistroConfig, state_root: &Path,
    run: impl FnOnce(&mut Command) -> io::Result<std::process::Output>) -> io::Result<Option<PathBuf>> {
    let install_root = state_root.parent().ok_or_else(|| io::Error::other("guardian state has no installation directory"))?;
    let output = run(Command::new("powershell.exe")
        .args(["-NoProfile", "-NonInteractive", "-Command", include_str!("wsl_owner.ps1")])
        .env("AR_GUARDIAN_INSTALL", install_root).env("AR_GUARDIAN_STATE", state_root)
        .env("AR_GUARDIAN_DISTRO", &config.distro_name)
        .creation_flags(0x0800_0000))?;
    let report = String::from_utf8_lossy(&output.stdout);
    let mut lines = report.trim().lines().map(str::trim);
    match (output.status.success(), lines.next().unwrap_or_default()) {
        (true, "owned") => Ok(Some(lines.next().and_then(shrink::hex_path).unwrap_or_default())),
        (true, "absent") => Ok(None),
        _ => {
            let detail: String = String::from_utf8_lossy(&output.stderr).chars().take(4096).collect();
            Err(io::Error::other(format!("Agent Rocko Linux ownership could not be confirmed. {detail}")))
        }
    }
}

/// The start's ownership preflight for the maintenance entry points (`--guardian-apply`, `--guardian-rollback`),
/// which do not pass through `run_guardian`: a configured distro must be this installation's or not registered.
fn require_owned_registration(state_root: &Path) -> Result<()> {
    if let Some(config) = load_wsl_config(state_root)? {
        wsl_registration_owned(&config, state_root)?;
    }
    Ok(())
}

/// Terminates the named distro only when it is this installation's (checked just before acting); a missing
/// registration has nothing to stop.
fn terminate_wsl(config: &WslDistroConfig, state_root: &Path) -> Result<()> {
    if !wsl_registration_owned(config, state_root)? {
        return Ok(());
    }
    let status = helper::status(Command::new("wsl.exe").creation_flags(0x0800_0000)
        .args(["--terminate", &config.distro_name]), "Stopping Linux", &[])?;
    if status.success() || !wsl_distribution_registered(config)? {
        return Ok(());
    }
    Err(fail("exact Agent Rocko WSL distro survived termination"))
}

/// `wsl --unregister` deletes the registered disk file, so it runs only on a registration this installation owns,
/// checked just before the call.
fn unregister_wsl(config: &WslDistroConfig, state_root: &Path) -> Result<()> {
    let disk = wsl_owned_disk(config, state_root, |cmd| helper::output(cmd, "Checking Linux ownership", &[]))?
        .ok_or_else(|| fail("Agent Rocko WSL distro is not registered; nothing was unregistered"))?;
    if disk.as_os_str().is_empty() {
        return Err(fail("Cannot identify the disk to unregister"));
    }
    let status = helper::status(Command::new("wsl.exe").creation_flags(0x0800_0000)
        .args(["--unregister", &config.distro_name]), "Removing the Linux installation", &[&disk])?;
    if !status.success() || wsl_distribution_registered(config)? {
        return Err(fail(
            "exact Agent Rocko WSL distro could not be unregistered",
        ));
    }
    Ok(())
}

fn sync_file(path: &Path, description: &str) -> Result<()> {
    if cfg!(test) { flush_nonempty(path) } else {
        let status = helper::status(Command::new(env::current_exe()?).arg("--guardian-flush").arg(path),
            "Saving the Linux backup", &[]).map_err(|e| {
                if e.kind() == std::io::ErrorKind::TimedOut && !confirm_linux_stopped(&[path], false) {
                    return std::io::Error::other(helper::Unsettled);
                }
                e
            })?;
        if status.success() { Ok(()) } else { Err(fail(format!("Windows could not finish saving {description}"))) }
    }
}

fn flush_nonempty(path: &Path) -> Result<()> {
    let file = OpenOptions::new().read(true).write(true).open(path)?;
    file.sync_all()?;
    if file.metadata()?.len() == 0 { return Err(fail("The Linux archive is empty")); }
    Ok(())
}

fn persistent_archive_code() -> String {
    [include_str!("../../../src/agent_rocko/source_tree_identity.py"), "\n",
        include_str!("../../../src/agent_rocko/runtime_storage.py"), "\n",
        include_str!("../../../src/agent_rocko/storage_archive.py")].concat()
}

fn storage_capabilities_json() -> String {
    format!("{{\"schema\":1,\"runtime_archive_sha256\":\"{}\",\"runtime_helper_sha256\":\"{}\"}}",
        hex_sha256(persistent_archive_code().as_bytes()),
        hex_sha256(runtime_volume::helper_code().as_bytes()))
}

fn archive_wsl_persistent_state(install_root: &Path, config: &WslDistroConfig, destination: &Path) -> Result<()> {
    // Verify and bind configured persistent runtimes before authorizing any
    // exclusion. Missing storage stops before exporting or replacing Linux.
    runtime_volume::attach(install_root, config, None)?;
    let runtime_identity = runtime_volume::checked_volume(install_root)?
        .map_or_else(|| "unconfigured".to_owned(), |volume| format!("{}:{}", volume.id, volume.uuid));
    let mut wslenv = merge_wslenv(env::var_os("WSLENV"));
    wslenv.push(":AGENT_ROCKO_RUNTIME_ARCHIVE_IDENTITY");
    let stream = File::create(destination)?;
    // The guardian owns the exact policy even when replacing an older image.
    // A present but unreadable configuration must never become guessed excludes.
    let script = persistent_archive_code();
    let status = helper::status(Command::new("wsl.exe").creation_flags(0x0800_0000)
        .args([
            "--distribution",
            &config.distro_name,
            "--user",
            "root",
            "--exec",
            "/usr/local/bin/python3.14",
            "-I", "-B",
            "-c",
            &script,
        ])
        .env("WSLENV", wslenv)
        .env("AGENT_ROCKO_RUNTIME_ARCHIVE_IDENTITY", runtime_identity)
        .stdout(Stdio::from(stream))
        .stderr(Stdio::inherit()), "Saving your Linux files", &[destination])?;
    if !status.success() {
        return Err(fail("could not archive Agent Rocko persistent WSL state"));
    }
    sync_file(destination, "persistent WSL state archive")
}

fn export_wsl_backup(config: &WslDistroConfig, destination: &Path) -> Result<()> {
    let status = helper::status(Command::new("wsl.exe").creation_flags(0x0800_0000)
        .arg("--export")
        .arg(&config.distro_name)
        .arg(destination)
        .stderr(Stdio::null()), "Backing up Linux", &[destination])?;
    if !status.success() {
        return Err(fail("could not export the prior Agent Rocko WSL distro"));
    }
    sync_file(destination, "prior WSL distro backup")
}

fn import_wsl_archive(
    state_root: &Path,
    config: &WslDistroConfig,
    install_directory: &Path,
    archive: &Path,
) -> Result<()> {
    let disk = install_directory.join("ext4.vhdx");
    let result = helper::output(Command::new("wsl.exe").arg("--import").arg(&config.distro_name)
        .arg(install_directory).arg(archive).args(["--version", "2"]).stdin(Stdio::null()),
        "Installing Linux", &[&disk]);
    if let Ok(out) = &result && !out.status.success() {
        let diagnostic = if out.stderr.is_empty() { &out.stdout } else { &out.stderr };
        let text = backend_check::decode(diagnostic).unwrap_or_else(|| String::from_utf8_lossy(diagnostic).into_owned());
        let _ = atomic_write(&state_root.join("wsl-import-error.log"), text.as_bytes());
    }
    finish_import(result, || wsl_distribution_registered(config),
        || first_import::discard_partial(state_root, config, install_directory))
}

fn finish_import(result: io::Result<std::process::Output>, registered: impl FnOnce() -> Result<bool>,
    discard: impl FnOnce() -> Result<()>) -> Result<()> {
    let error = match result {
        Ok(out) if out.status.success() => {
            // A successful client with a missing or unreadable registration is
            // inconclusive. Never discard its disk or roll back around it.
            return if matches!(registered(), Ok(true)) { Ok(()) }
                else { Err(io::Error::other(helper::Unsettled).into()) };
        }
        Ok(out) => fail(format!("Windows could not install Linux. {}", wsl_diagnostic(&out))),
        Err(error) if error.kind() == io::ErrorKind::TimedOut => error.into(),
        Err(error) => return Err(error.into()), // Unknown retirement: leave the receipt and files for recovery.
    };
    if let Err(cleanup) = discard() {
        if cleanup.1 == ErrorKind::Unconfirmed { return Err(cleanup); }
        return Err(GuardianError(format!("{error} Cleanup needs attention: {cleanup}"), error.1));
    }
    Err(error)
}

fn wsl_diagnostic(output: &std::process::Output) -> String {
    let bytes = if output.stderr.is_empty() { &output.stdout } else { &output.stderr };
    let text = backend_check::decode(bytes).unwrap_or_else(|| String::from_utf8_lossy(bytes).into_owned());
    log_end(text.trim(), 400)
}

fn restore_wsl_persistent_state(config: &WslDistroConfig, archive: &Path) -> Result<()> {
    let path = archive.to_owned();
    let stream = helper::read_disk("Opening the Linux backup", move || File::open(path))?;
    let disk = windows_seam::registered_disk(&config.distro_name).ok().flatten().map(|(_, p)| p);
    let watched: Vec<_> = disk.as_deref().into_iter().collect();
    let status = helper::status(Command::new("wsl.exe").creation_flags(0x0800_0000)
        .args([
            "--distribution",
            &config.distro_name,
            "--user",
            "root",
            "--exec",
            "/bin/sh",
            "-c",
            "tar --numeric-owner -C / -xf - && sync",
        ])
        .stdin(Stdio::from(stream))
        .stderr(Stdio::null()), "Restoring your Linux files", &watched)?;
    if !status.success() {
        return Err(fail("could not restore Agent Rocko persistent WSL state"));
    }
    Ok(())
}

fn prepare_wsl_directory(state_root: &Path, name: &str) -> Result<PathBuf> {
    validate_id(name, "WSL generation directory")?;
    let generations = state_root.join("wsl-generations");
    fs::create_dir_all(&generations)?;
    let metadata = fs::symlink_metadata(&generations)?;
    if metadata.file_type().is_symlink() || !metadata.is_dir() {
        return Err(fail("WSL generation root must be a real directory"));
    }
    let target = generations.join(name);
    if target.exists() {
        return Err(fail("WSL generation directory already exists"));
    }
    fs::create_dir(&target)?;
    managed_child(&generations, &target)?;
    Ok(target)
}

fn cleanup_wsl_temporary(path: &Path) {
    if path.exists() {
        let _ = fs::remove_file(path);
    }
}

fn recover_wsl_backup(config: &WslDistroConfig, state_root: &Path, backup: &Path) -> Result<()> {
    let evidence = first_import::recovery_evidence(state_root, backup)?;
    if wsl_distribution_registered(config)? {
        if let Err(e) = terminate_wsl(config, state_root) && matches!(e.1, ErrorKind::Cancelled | ErrorKind::Unconfirmed) { return Err(e); }
        unregister_wsl(config, state_root)?;
    }
    let recovery_name = format!("recovery-{}", now_ns()?);
    let recovery_root = prepare_wsl_directory(state_root, &recovery_name)?;
    import_wsl_archive(state_root, config, &recovery_root, backup)?;
    first_import::validate_recovery(config, state_root, &recovery_root, &evidence)
}

fn catalog_after_switch(state_root: &Path, journal: &ActivationJournal, phase: &str) -> Result<()> {
    let Some(config) = load_wsl_config(state_root)? else {
        return Ok(());
    };
    if !wsl_distribution_registered(&config)? {
        return Ok(());
    }
    let mut wslenv = merge_wslenv(env::var_os("WSLENV"));
    wslenv.push(":AGENT_ROCKO_RECOVERY_ACTIVE_GUARD/pu");
    let status = helper::status(Command::new("wsl.exe").creation_flags(0x0800_0000)
        .args([
            "--distribution",
            &config.distro_name,
            "--user",
            "root",
            "--exec",
            "/usr/local/bin/python3",
            "-I",
            "-B",
            "-c",
            &format!("{}\n{}", application_source::catalog_validation_code(), include_str!("recover_catalog.py")),
            &journal.candidate_build_id,
            &journal.prior_build_id,
            phase,
        ])
        .env("WSLENV", wslenv)
        .env(
            "AGENT_ROCKO_RECOVERY_ACTIVE_GUARD",
            state_root.join("active.guard"),
        ), "Recovering the catalog", &[])?;
    if !status.success() {
        return Err(fail(
            "component catalog recovery requires review; retained state was not blindly restored",
        ));
    }
    Ok(())
}

fn live_source_updates(config: &WslDistroConfig, installed_build_id: Option<&str>) -> Result<bool> {
    // Fixed paths and embedded data-only code. Stale receipts do not turn an
    // already incorporated source/catalog update into another full live export.
    // Uncertain metadata remains conservative; reusable images are verified later.
    let code = format!("{}\n{}", application_source::catalog_validation_code(),
        include_str!("live_source_recovery.py"));
    let output = helper::output(Command::new("wsl.exe").creation_flags(0x0800_0000)
        .args(["-d", &config.distro_name, "-u", "root", "--exec",
            "/usr/local/bin/python3.14", "-I", "-B", "-c", &code,
            installed_build_id.unwrap_or("")]), "Checking installed updates", &[]);
    match output {
        Ok(result) => Ok(live_source_probe_requires_export(result.status.code(), &result.stdout)),
        Err(error) if error.kind() == io::ErrorKind::TimedOut => Err(error.into()),
        Err(e) if helper::Unsettled::caused(&e) => Err(e.into()),
        Err(_) => Ok(true),
    }
}

fn live_source_probe_requires_export(code: Option<i32>, stdout: &[u8]) -> bool {
    code != Some(42) || stdout != b"AGENT_ROCKO_LIVE_EXPORT_NOT_REQUIRED\n"
}

fn restore_live_wsl_generation(state: &Path, journal: &ActivationJournal, config: &WslDistroConfig) -> Result<()> {
    let Some(backup) = wsl_recovery::load(state, journal)? else { return Ok(()); };
    if !backup.recovering && wsl_distribution_registered(config)?
        && wsl_installed_build_id(config)?.as_deref() == Some(journal.prior_build_id.as_str()) {
        // No replacement occurred, or an interrupted recovery already restored it.
        fs::remove_file(state.join("wsl-replacement/pending.guard")).or_else(|e|
            if e.kind() == io::ErrorKind::NotFound { Ok(()) } else { Err(e) })?;
        return Ok(());
    }
    // The rolling_back journal now owns recovery. Remove only the pending
    // fence already checked against this exact live-backup receipt.
    fs::remove_file(state.join("wsl-replacement/pending.guard")).or_else(|e|
        if e.kind() == io::ErrorKind::NotFound { Ok(()) } else { Err(e) })?;
    let latest = state.join("wsl-replacement").join(format!("state-{}.tar", now_ns()?));
    let persistent = if !backup.recovering && wsl_distribution_registered(config)? {
        archive_wsl_persistent_state(state.parent().ok_or_else(|| fail("Missing installation root for recovery"))?, config, &latest)?;
        wsl_recovery::recovering(state,journal,&backup,&latest)?;
        &latest
    } else {
        if !backup.recovering { wsl_recovery::recovering(state,journal,&backup,&backup.persistent)?; }
        &backup.persistent
    };
    recover_wsl_backup(config, state, &backup.archive)?;
    restore_wsl_persistent_state(config, persistent)?;
    if wsl_installed_build_id(config)?.as_deref() != Some(journal.prior_build_id.as_str()) {
        return Err(fail("Live Linux recovery did not restore its exact prior identity"));
    }
    catalog_after_switch(state, journal, "rollback")?;
    fs::remove_file(state.join("wsl-replacement/pending.guard")).or_else(|e|
        if e.kind() == io::ErrorKind::NotFound { Ok(()) } else { Err(e) })?;
    // The receipt retains this data until rollback itself is durable.
    append_event(state, "guardian.wsl-recovery", "live-source-restored",
        &[("prior_build_id", journal.prior_build_id.clone())])
}

fn verified_prior_wsl_image(
    state_root: &Path,
    active: &ActiveState,
    installed_build_id: Option<&str>,
) -> Result<Option<(PathBuf, String)>> {
    let Some(journal) = load_last_journal(state_root)? else {
        return Ok(None);
    };
    if journal.phase != "activated"
        || journal.candidate_build_id != active.build_id
        || installed_build_id != Some(journal.prior_build_id.as_str())
    {
        return Ok(None);
    }
    let backups = state_root.join("backups");
    if journal.backup_root != backups.join(&journal.transaction_id) {
        return Err(fail("prior WSL image is outside its transaction backup"));
    }
    managed_child(&backups, &journal.backup_root)?;
    let prior = parse_active(&read_bounded(
        &journal.backup_root.join("active.guard"),
        MAX_CONTROL_BYTES,
    )?)?;
    if prior.build_id != journal.prior_build_id {
        return Err(fail(
            "prior WSL image identity differs from its transaction",
        ));
    }
    let image = prior
        .files
        .iter()
        .find(|file| file.relative_path == "linux/rootfs.tar.gz")
        .ok_or_else(|| fail("prior envelope has no WSL image"))?;
    if prior.build_id != format!("build-{}", image.sha256) {
        return Ok(None); // Older non-content-addressed identities retain full export.
    }
    verify_active(&journal.backup_root, &prior)?;
    Ok(Some((
        journal.backup_root.join("linux/rootfs.tar.gz"),
        prior.build_id,
    )))
}

fn recover_verified_wsl_image(
    config: &WslDistroConfig,
    state_root: &Path,
    image: &Path,
    build_id: &str,
    persistent_archive: &Path,
) -> Result<()> {
    recover_wsl_backup(config, state_root, image)?;
    restore_wsl_persistent_state(config, persistent_archive)?;
    // The image digest was proved against the prior guardian envelope. Unlike
    // a full WSL export, a portable image has no installed build marker yet.
    let status = helper::status(Command::new("wsl.exe").creation_flags(0x0800_0000)
        .args([
            "--distribution",
            &config.distro_name,
            "--user",
            "root",
            "--exec",
            "/usr/local/bin/python3",
            "-I",
            "-B",
            "-c",
            include_str!("recovered_image.py"),
            "/etc/agent-rocko-build-id",
            build_id,
        ]), "Checking the restored installation", &[])?;
    if !status.success() || wsl_installed_build_id(config)?.as_deref() != Some(build_id) {
        return Err(fail(
            "restored WSL image did not establish its verified identity",
        ));
    }
    Ok(())
}

fn recovery_notice(error: GuardianError) -> GuardianError {
    if error.1 == ErrorKind::Unconfirmed { return error; }
    cancelled(format!("Keep the recovery archives. Restart Windows and reopen Agent Rocko. If startup still stops, ask for recovery of the saved Linux installation. {error}"))
}

#[allow(clippy::too_many_lines)]
fn ensure_wsl_generation(
    install_root: &Path,
    state_root: &Path,
    active: &ActiveState,
    config: &WslDistroConfig,
    feedback: Option<&startup_status::Status>,
) -> Result<bool> {
    let pending = state_root.join("wsl-replacement").join("pending.guard");
    if pending.exists() || pending.is_symlink() {
        return Err(fail(
            "An interrupted WSL replacement needs recovery. Keep the portable folder and its backups. Restart Windows and open Agent Rocko again. If this message returns, ask for recovery of the saved Linux installation.",
        ));
    }
    if first_import::pending(state_root) {
        application_source::forget_check(state_root);
        if let Some(status) = feedback { status.update("Checking the Linux installation"); }
        verify_active(install_root, active)?;
        if first_import::resume(state_root, config, active)? { return Ok(true); }
    }
    if !wsl_distribution_registered(config)? {
        application_source::forget_check(state_root);
        if let Some(status) = feedback { status.update("Installing the Linux environment; this can take several minutes"); }
        verify_active(install_root, active)?;
        append_event(state_root, "guardian.wsl-import.started", "started",
            &[("build_id", active.build_id.clone())])?;
        let generation = prepare_wsl_directory(state_root, &format!("generation-{}", now_ns()?))?;
        first_import::record(state_root, config, active, &generation)?;
        import_wsl_archive(state_root, config, &generation, &install_root.join("linux/rootfs.tar.gz"))?;
        first_import::initialize(state_root, config, active)?;
        if wsl_installed_build_id(config)?.as_deref() != Some(active.build_id.as_str()) {
            return Err(fail("First-use WSL import completed without the expected build identity; installation was retained for diagnosis"));
        }
        append_event(state_root, "guardian.wsl-import.completed", "completed",
            &[("build_id", active.build_id.clone())])?;
        return Ok(true);
    }
    let installed_build_id = wsl_installed_build_id(config)?;
    if installed_build_id.as_deref() == Some(active.build_id.as_str()) {
        return Ok(true);
    }
    application_source::forget_check(state_root);
    verify_active(install_root, active)?;
    let rootfs = install_root.join("linux").join("rootfs.tar.gz");
    let replacement_root = state_root.join("wsl-replacement");
    fs::create_dir_all(&replacement_root)?;
    let metadata = fs::symlink_metadata(&replacement_root)?;
    if metadata.file_type().is_symlink() || !metadata.is_dir() {
        return Err(fail("WSL replacement root must be a real directory"));
    }
    let attempt = now_ns()?;
    let persistent_archive = replacement_root.join(format!("state-{attempt}.tar"));
    let prior_backup = replacement_root.join(format!("prior-{attempt}.tar"));
    if let Some(status) = feedback { status.update("Checking recovery requirements for the runtime update"); }
    let live_source = live_source_updates(config, installed_build_id.as_deref())?;
    let prior_image = if live_source { None } else {
        verified_prior_wsl_image(state_root, active, installed_build_id.as_deref())?
    };
    let recovery_journal = load_last_journal(state_root)?.filter(|j|
        j.phase == "activated" && j.candidate_build_id == active.build_id
            && installed_build_id.as_deref() == Some(j.prior_build_id.as_str()));

    let _ = append_event(
        state_root,
        "guardian.wsl-replacement.started",
        "started",
        &[
            ("expected_build_id", active.build_id.clone()),
            (
                "installed_build_id",
                installed_build_id.unwrap_or_else(|| "missing".to_owned()),
            ),
        ],
    );
    if let Err(error) = terminate_wsl(config, state_root) {
        if error.1 != ErrorKind::Unconfirmed { cleanup_wsl_temporary(&persistent_archive); }
        return Err(error);
    }
    if let Some(status) = feedback { status.update_file("Saving your work and installed runtimes", &persistent_archive); }
    if let Err(error) = archive_wsl_persistent_state(install_root, config, &persistent_archive) {
        if error.1 != ErrorKind::Unconfirmed { cleanup_wsl_temporary(&persistent_archive); }
        return Err(error);
    }
    let _ = append_event(
        state_root,
        "guardian.wsl-replacement.phase",
        "data-preserved",
        &[(
            "bytes",
            fs::metadata(&persistent_archive)?.len().to_string(),
        )],
    );
    if let Some(status) = feedback { status.update("Preparing the Linux recovery backup"); }
    if let Err(error) = terminate_wsl(config, state_root) {
        if error.1 != ErrorKind::Unconfirmed { cleanup_wsl_temporary(&persistent_archive); }
        return Err(error);
    }
    if prior_image.is_some() {
        let _ = append_event(
            state_root,
            "guardian.wsl-replacement.phase",
            "verified-recovery-image",
            &[],
        );
    } else {
        let _ = append_event(
            state_root,
            "guardian.wsl-replacement.phase",
            "exporting-recovery-distro",
            &[],
        );
        if let Some(status) = feedback { status.update_file("Writing the Linux recovery backup", &prior_backup); }
        if let Err(error) = export_wsl_backup(config, &prior_backup) {
            if error.1 != ErrorKind::Unconfirmed { cleanup_wsl_temporary(&persistent_archive); }
            return Err(error);
        }
    }
    if let Some(status) = feedback { status.update("Checking the Linux recovery backup"); }
    // Keep the exact live distro, not just the pristine base, through health.
    if prior_image.is_none() && let Some(journal) = recovery_journal.as_ref() {
        if let Some(status) = feedback { status.update("Verifying the recovery archives"); }
        wsl_recovery::stage(state_root, journal, &prior_backup, &persistent_archive)?;
    }
    atomic_write(&pending, format!(
        "AGENT_ROCKO_WSL_REPLACEMENT\t1\nexpected_build_id\t{}\npersistent_archive\t{}\nrecovery_archive\t{}\n",
        active.build_id, persistent_archive.display(),
        prior_image.as_ref().map_or(&prior_backup, |(image, _)| image).display(),
    ).as_bytes())?;
    // A nonzero exit does not prove that unregister left the distro intact.
    // Keep both the recovery fence and archives until that is resolved.
    unregister_wsl(config, state_root)?;

    let generation_name = format!("generation-{attempt}");
    let _ = append_event(
        state_root,
        "guardian.wsl-replacement.phase",
        "importing-image",
        &[],
    );
    let replacement =
        prepare_wsl_directory(state_root, &generation_name).and_then(|generation_root| {
            if let Some(status) = feedback { status.update("Installing the updated Linux environment"); }
            import_wsl_archive(state_root, config, &generation_root, &rootfs).and_then(|()| {
                if let Some(status) = feedback { status.update("Checking the updated Linux installation"); }
                first_import::record(state_root, config, active, &generation_root)?;
                first_import::initialize(state_root, config, active)?;
                let _ = append_event(
                    state_root,
                    "guardian.wsl-replacement.phase",
                    "restoring-data",
                    &[],
                );
                if let Some(status) = feedback { status.update("Restoring your work and installed runtimes"); }
                restore_wsl_persistent_state(config, &persistent_archive)
            })
        });
    if let Err(error) = replacement {
        if error.1 == ErrorKind::Unconfirmed { return Err(error); }
        if let Some(status) = feedback { status.update("The update failed; restoring the previous installation"); }
        let recovery = if let Some((image, build_id)) = prior_image.as_ref() {
            recover_verified_wsl_image(config, state_root, image, build_id, &persistent_archive)
        } else {
            recover_wsl_backup(config, state_root, &prior_backup)
        };
        if let Err(stopped) = &recovery && matches!(stopped.1, ErrorKind::Cancelled | ErrorKind::Unconfirmed) {
            return Err(GuardianError(stopped.to_string(), stopped.1));
        }
        if recovery.is_ok() {
            fs::remove_file(&pending)?;
            if let Some(journal) = recovery_journal.as_ref() { wsl_recovery::discard(state_root, journal)?; }
            cleanup_wsl_temporary(&persistent_archive);
            cleanup_wsl_temporary(&prior_backup);
            let _ = append_event(
                state_root,
                "guardian.wsl-replacement.failed",
                "prior-distro-restored",
                &[("expected_build_id", active.build_id.clone())],
            );
            return Err(GuardianError(format!("WSL generation replacement failed and restored the prior distro: {error}"), error.1));
        }
        let _ = append_event(
            state_root,
            "guardian.wsl-replacement.failed",
            "recovery-required",
            &[("expected_build_id", active.build_id.clone())],
        );
        return Err(fail(format!(
            "WSL generation replacement failed; prior backup was retained for recovery: {error}; {}",
            recovery.err().map_or_else(
                || "unknown recovery failure".to_owned(),
                |recovery_error| recovery_error.to_string()
            )
        )));
    }
    fs::remove_file(&pending)?;
    if prior_image.is_some() || recovery_journal.is_none() {
        cleanup_wsl_temporary(&persistent_archive);
        cleanup_wsl_temporary(&prior_backup);
    }
    let _ = append_event(
        state_root,
        "guardian.wsl-replacement.completed",
        "staged",
        &[("expected_build_id", active.build_id.clone())],
    );
    Ok(true)
}

fn merge_wslenv(existing: Option<std::ffi::OsString>) -> std::ffi::OsString {
    let required = [
        "AGENT_ROCKO_EXPECTED_BUILD_ID/u",
        "AGENT_ROCKO_COPY_DISTRO/u",
        "AR_DISTRO_INSTANCE_ID/u",
        "AGENT_ROCKO_GUARDIAN_HEALTH_PORT/u",
        "AGENT_ROCKO_RECOVERY_HANDOFF_PATH/pu",
        "AGENT_ROCKO_RECOVERY_HANDOFF_ACK_PATH/pu",
        "AGENT_ROCKO_RECOVERY_HANDOFF_SHA256/u",
    ];
    let mut values: Vec<String> = existing
        .and_then(|value| value.into_string().ok())
        .unwrap_or_default()
        .split(':')
        .filter(|value| !value.is_empty())
        .map(str::to_owned)
        .collect();
    for value in required {
        if !values.iter().any(|existing| existing == value) {
            values.push(value.to_owned());
        }
    }
    values.join(":").into()
}

fn launch_runtime(
    install_root: &Path,
    state_root: &Path,
    active: &ActiveState,
    rootfs_installed: bool,
    arguments: &[String],
    handoff: Option<&ActivationJournal>,
) -> Result<(Child, u128, u128, String, runtime_job::RuntimeJob)> {
    let verification_started = Instant::now();
    verify_runtime_envelope(install_root, active, rootfs_installed)?;
    let verification_ms = verification_started.elapsed().as_millis();
    let runtime = install_root.join("AgentRockoRuntime.exe");
    let mut command = Command::new(runtime);
    let instance = format!("launch-{}-{}", now_ns()?, std::process::id());
    let ready_path = state_root.join("runtime-ready.guard");
    if ready_path.exists() || ready_path.is_symlink() {
        managed_child(state_root, &ready_path)?;
        fs::remove_file(&ready_path)?;
    }
    command.env("AR_DISTRO_INSTANCE_ID", &instance);
    atomic_write(&state_root.join("runtime-launch.guard"), format!("{instance}\n").as_bytes())?;
    command.env("AGENT_ROCKO_GUARDIAN_READY_PATH", &ready_path);
    command.args(arguments);
    command.current_dir(install_root);
    let log = state_root.join("runtime-launch.log");
    if log.exists() || log.is_symlink() { managed_child(state_root, &log)?; }
    rotate_diagnostic_log(&log, 0)?;
    let output = File::create(log)?;
    command.stdout(Stdio::from(output.try_clone()?)).stderr(Stdio::from(output));
    command.env_remove("AGENT_ROCKO_INSTANCE_NAME").env_remove("AGENT_ROCKO_INSTANCE_DISTRO");
    if let Some(settings) = instance::load(state_root)? {
        command.env("AGENT_ROCKO_INSTANCE_NAME", settings.name)
            .env("AGENT_ROCKO_INSTANCE_DISTRO", settings.distro);
    }
    command.env_remove("AGENT_ROCKO_COPY_DISTRO");
    if let Some(config) = load_wsl_config(state_root)? {
        command.env("AGENT_ROCKO_COPY_DISTRO", config.distro_name);
    }
    command.env("AGENT_ROCKO_EXPECTED_BUILD_ID", &active.build_id);
    command.env("AGENT_ROCKO_GUARDIAN_HEALTH_TIMEOUT_MS", active.health_timeout_ms.to_string());
    command.env(
        "AGENT_ROCKO_GUARDIAN_HEALTH_PORT",
        active.health_port.to_string(),
    );
    let mut wslenv = merge_wslenv(env::var_os("WSLENV"));
    wslenv.push(":AGENT_ROCKO_SOURCE_UPDATE_ROOT/pu:AGENT_ROCKO_SOURCE_UPDATE_HELPER_SHA256");
    command.env("WSLENV", wslenv);
    command.env("AGENT_ROCKO_SOURCE_UPDATE_ROOT", state_root.join("application-source"));
    application_source::prepare_runtime(state_root, &mut command)?;
    if let Some(journal) = handoff {
        let ack = state_root
            .join("handoffs")
            .join(format!("{}.ack", journal.transaction_id));
        command.env("AGENT_ROCKO_RECOVERY_HANDOFF_PATH", &journal.handoff_path);
        command.env("AGENT_ROCKO_RECOVERY_HANDOFF_ACK_PATH", ack);
        command.env(
            "AGENT_ROCKO_RECOVERY_HANDOFF_SHA256",
            &journal.handoff_sha256,
        );
    }
    let spawn_started = Instant::now();
    let (child, job) = runtime_job::RuntimeJob::spawn(&mut command)?;
    let spawn_ms = spawn_started.elapsed().as_millis();
    append_event(
        state_root,
        "guardian.runtime.started",
        "started",
        &[
            ("build_id", active.build_id.clone()),
            ("pid", child.id().to_string()),
        ],
    )?;
    Ok((child, verification_ms, spawn_ms, instance, job))
}

// Separate, short-lived process: a blocked registry, disk open, or WSL broker cannot
// block the clock. The parent already confirmed its original Windows job is empty.
fn confirm_linux_stopped(files: &[&Path], unregistering: bool) -> bool {
    let Ok(exe) = env::current_exe() else { return false };
    // Room for `--terminate`, the worker's bounded wait for WSL to let its disk go
    // (`CONFIRM_SETTLE`) and its two stability pauses on a slow USB drive.
    helper::probe(Command::new(exe).arg("--guardian-confirm-stop").arg(if unregistering { "unregister" } else { "work" }).args(files), Duration::from_secs(30))
        .is_ok_and(|out| out.status.success())
}

/// How long the worker waits, after `--terminate`, for WSL to show the distro stopped and let its disk go.
const CONFIRM_SETTLE: Duration = Duration::from_secs(20);
/// What `--terminate` leaves for a moment: the distro still listed, or its disk still open (sharing violation).
const STILL_CHANGING: &str = "Linux is still changing";
const DISK_STILL_OPEN: &str = "A Linux disk is still open";
const ERROR_SHARING_VIOLATION: i32 = 32;

fn confirm_stop_worker(files: &[PathBuf], unregistering: bool) -> Result<()> {
    use std::os::windows::fs::OpenOptionsExt;
    let exe = env::current_exe()?;
    let state = exe.parent().ok_or_else(|| fail("Missing installation"))?.join("guardian-state");
    let config = load_wsl_config(&state)?.ok_or_else(|| fail("Missing Linux configuration"))?;
    confirm_stop(files, unregistering,
        || Ok(wsl_owned_disk(&config, &state, Command::output)?),
        || Ok(Command::new("wsl.exe").args(["--terminate", &config.distro_name]).status()?.success()),
        || {
            let list = Command::new("wsl.exe").args(["--list", "--running", "--quiet"]).output()?;
            let names = backend_check::decode(&list.stdout).ok_or_else(|| fail("Unreadable Linux state"))?;
            let names = names.trim_end_matches('\0');
            Ok(list.status.success() && !names.contains('\0')
                && !names.lines().any(|n| n.trim().eq_ignore_ascii_case(&config.distro_name)))
        },
        |p| match OpenOptions::new().read(true).share_mode(0).open(p) {
            Ok(f) => { let m = f.metadata()?; Ok(Some((m.len(), m.modified()?))) }
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
            Err(e) if e.raw_os_error() == Some(ERROR_SHARING_VIOLATION) => Err(fail(DISK_STILL_OPEN)),
            Err(e) => Err(e.into()),
        },
        || thread::sleep(Duration::from_secs(1)),
        settle_within(CONFIRM_SETTLE, Duration::from_millis(500)))
}

/// A retry budget for `confirm_stop`, counted from its first use: true after one wait, false once spent.
fn settle_within(budget: Duration, every: Duration) -> impl FnMut() -> bool {
    let mut until = None;
    move || {
        let until = *until.get_or_insert_with(|| Instant::now() + budget);
        if Instant::now() + every > until { return false; }
        thread::sleep(every);
        true
    }
}

// An import invisible to the service could still register after its client dies.
// Only unregister has a verifiable absent end state, including its original disk.
// Each closure is one Windows or WSL action, so tests decide every answer and never sleep.
#[allow(clippy::too_many_arguments)]
fn confirm_stop<T: Eq>(files: &[PathBuf], unregistering: bool,
    mut owned: impl FnMut() -> Result<Option<PathBuf>>, terminate: impl FnOnce() -> Result<bool>,
    mut stopped: impl FnMut() -> Result<bool>, mut sample: impl FnMut(&Path) -> Result<Option<T>>,
    mut pause: impl FnMut(), mut settle: impl FnMut() -> bool) -> Result<()> {
    let before = owned()?;
    if let Some(disk) = &before {
        if disk.as_os_str().is_empty() || !terminate()? { return Err(fail("Windows did not confirm termination")); }
    } else if files.is_empty() || !unregistering {
        return Err(fail("Unknown Linux operation"));
    }
    let mut snapshot = || -> Result<Vec<_>> {
        if owned()? != before || !stopped()? { return Err(fail(STILL_CHANGING)); }
        files.iter().chain(before.iter()).map(|p| sample(p)).collect()
    };
    // `--terminate` can return before WSL shows the distro stopped or lets its disk go. Only those two answers wait
    // (as long as `settle` allows); every other answer, and the stability checks below, decide at once.
    let first = loop {
        match snapshot() {
            Err(error) if (error.0 == STILL_CHANGING || error.0 == DISK_STILL_OPEN) && settle() => {}
            first => break first?,
        }
    };
    if before.is_none() && first.iter().any(Option::is_some) { return Err(fail("Linux still has a disk")); }
    if before.is_some() && first.last().is_none_or(Option::is_none) { return Err(fail("Cannot confirm the registered Linux disk")); }
    for _ in 0..2 {
        pause();
        if snapshot()? != first { return Err(fail("Linux files are still changing")); }
    }
    Ok(())
}

/// The guest's own stop, with the application-source folder the start was given: the shutdown records its
/// state word there even when it was not started by this guardian.
fn guest_stop_command(config: &WslDistroConfig, state_root: &Path) -> Command {
    let mut command = Command::new("wsl.exe");
    // The installed copy, as the host's start uses: it matches the image, and /opt/app may name another folder.
    command.args(["-d", &config.distro_name, "-u", "root", "--exec", "/bin/bash",
        "/usr/local/share/agent-rocko/source/packaging/linux/stop.sh"]);
    let mut wslenv = merge_wslenv(env::var_os("WSLENV"));
    wslenv.push(":AGENT_ROCKO_SOURCE_UPDATE_ROOT/pu");
    command.env("WSLENV", wslenv).env("AGENT_ROCKO_SOURCE_UPDATE_ROOT", state_root.join("application-source"))
        .creation_flags(0x0800_0000).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    command
}

fn request_guest_stop(config: &WslDistroConfig, state_root: &Path) -> Result<bool> {
    let mut child = guest_stop_command(config, state_root).spawn()?;
    let deadline = Instant::now() + Duration::from_secs(45);
    loop {
        if let Some(status) = child.try_wait()? { return Ok(status.success()); }
        if Instant::now() >= deadline {
            if let Some(status) = child.try_wait()? { return Ok(status.success()); }
            if let Err(error) = child.kill() && child.try_wait()?.is_none() { return Err(error.into()); }
            return Ok(child.wait()?.success());
        }
        thread::sleep(Duration::from_millis(100));
    }
}

fn end_host(child: &mut Child) -> Result<()> {
    if child.try_wait()?.is_some() { return Ok(()); }
    if let Err(error) = child.kill() && child.try_wait()?.is_none() { return Err(error.into()); }
    let until = Instant::now() + Duration::from_secs(5);
    while child.try_wait()?.is_none() {
        if Instant::now() >= until { return Err(fail("Windows has not finished closing the app window")); }
        thread::sleep(Duration::from_millis(50));
    }
    Ok(())
}

fn stop_runtime(
    child: &mut Child,
    state_root: &Path,
    reason: &str,
    wsl_config: Option<&WslDistroConfig>,
) -> Result<()> {
    let pid = child.id();
    if reason == "planned-replacement" && application_source::pending(state_root) {
        application_source::stop(state_root, wsl_config)?;
    }
    if let Some(config) = wsl_config { let _ = request_guest_stop(config, state_root); }
    end_host(child)?;
    if let Some(config) = wsl_config {
        terminate_wsl(config, state_root)?;
    }
    append_event(
        state_root,
        "guardian.runtime.stopped",
        "stopped",
        &[("pid", pid.to_string()), ("reason", reason.to_owned())],
    )
}

fn finish_watch<T>(result: Result<T>, job: &runtime_job::RuntimeJob, linux: bool) -> Result<T> {
    if let Err(error) = &result && matches!(error.1, ErrorKind::Cancelled | ErrorKind::Unconfirmed) {
        job.retire().map_err(|_| unsettled_after(error))?;
        if linux && error.1 == ErrorKind::Cancelled && !confirm_linux_stopped(&[], false) {
            return Err(unsettled_after(error));
        }
    }
    result
}

/// Unsettled, still naming what ended the watch first: the person reads the real reason.
fn unsettled_after(error: &GuardianError) -> GuardianError {
    let unsettled = helper::Unsettled.to_string();
    if error.0.contains(&unsettled) {
        return GuardianError(error.0.clone(), ErrorKind::Unconfirmed);
    }
    GuardianError(format!("{} {unsettled}", error.0), ErrorKind::Unconfirmed)
}

/// A start given up at its ceiling or by the person may end as an ordinary stop only when no replacement or
/// source update is on probation; those keep the strict confirmation of `finish_watch`.
fn ordinary_cancelled_start(error: &GuardianError, replacing: bool, source_on_probation: bool) -> bool {
    error.1 == ErrorKind::Cancelled && !replacing && !source_on_probation
}

/// Ends such a start as any other stop (`stop`, then `retire` for what is left in the job) and keeps its real
/// reason and kind, so the close still releases the disks. Only a stop Windows cannot confirm is unsettled.
fn end_cancelled_start(error: GuardianError, stop: impl FnOnce() -> Result<()>,
    retire: impl FnOnce() -> Result<()>) -> GuardianError {
    let stopped = stop();
    let retired = retire();
    match stopped {
        Err(cleanup) if cleanup.1 == ErrorKind::Unconfirmed =>
            GuardianError(format!("{} {}", error.0, cleanup.0), ErrorKind::Unconfirmed),
        _ if retired.is_err() => unsettled_after(&error),
        Ok(()) => error,
        Err(cleanup) => GuardianError(format!("{} Stopping it also failed: {cleanup}", error.0), error.1),
    }
}

enum ReadinessOutcome {
    Ready,
    WindowFailed,
    Exited(ExitStatus),
    PendingReplacement,
    HealthFailed,
    /// The service started in this launch and is gone; `binds_missing` allows one re-bind retry.
    BackendLost { binds_missing: bool },
    /// The quiet window passed after this launch said "stopping": the user's stop, not a failure.
    UserStopped,
}

/// What ends a start before any check or limit: a planned replacement or the
/// child's own exit. Asked again after every slow check, so neither loses to it.
fn start_settled(child: &mut Child, state_root: &Path, revision: Option<&str>) -> Result<Option<ReadinessOutcome>> {
    let state = state_root.to_owned();
    let ordinary = revision.is_none();
    if helper::read_disk("Checking whether the installation changed", move ||
        Ok(state.join("pending.guard").exists() || (ordinary && application_source::pending(&state))))? {
        return Ok(Some(ReadinessOutcome::PendingReplacement));
    }
    Ok(child.try_wait()?.map(ReadinessOutcome::Exited))
}

fn wait_for_readiness(
    child: &mut Child,
    active: &ActiveState,
    state_root: &Path,
    feedback: &mut Option<startup_status::Status>,
    instance: &str,
    checker: &mut dyn backend_check::Probe,
) -> Result<ReadinessOutcome> {
    let config = load_wsl_config(state_root)?;
    let distro = config.as_ref().map(|config| config.distro_name.as_str());
    let limits = startup_progress::Limits::standard(Duration::from_millis(active.health_timeout_ms));
    let mut watch = startup_progress::Watch::launch(state_root, distro, limits);
    watch_readiness(child, active, state_root, feedback, instance, &mut watch, checker)
}

/// The backend checker for this installation; with no distro nothing is ever decided.
fn backend_checker(state_root: &Path, config: Option<&WslDistroConfig>, active: &ActiveState) -> Box<dyn backend_check::Probe> {
    config.map_or_else(|| Box::new(backend_check::Nothing) as Box<dyn backend_check::Probe>, |config| {
        let limits = startup_progress::Limits::standard(Duration::from_millis(active.health_timeout_ms));
        Box::new(backend_check::Wsl::new(state_root, &config.distro_name, limits))
    })
}

/// Ask the three questions in order. This launch's "stopping" word is read
/// first and ends the asking: during a Shut down no wsl command runs, so none
/// can boot or keep awake a distro that is stopping.
fn ask_backend(checker: &mut dyn backend_check::Probe, instance: &str)
    -> (backend_check::Word, Option<bool>, Option<backend_check::Guest>) {
    let said = checker.word(instance);
    if said == backend_check::Word::Stopping {
        return (said, None, None);
    }
    let running = checker.running();
    let guest = if running == Some(true) { checker.guest(false) } else { None };
    (said, running, guest)
}

/// What one backend check during a start carries from round to round.
struct StartCheck {
    /// The guest's service log at the first good answer.
    baseline: Option<String>,
    /// The service log changed in this launch: the service was started.
    service_seen: bool,
    /// A source update is on probation (`active.guard`): the F16 rule may end the start.
    probation: bool,
    dead: backend_check::DeadRounds,
}

/// A start's lost verdict with what was read for it, not yet written anywhere: the caller first checks that no
/// exit, replacement or stop came in while it was read.
struct StartLoss {
    signal: &'static str,
    binds: &'static str,
    /// The F17 rule decided (not a stopped distro, not an older probe's one-round reading): a note is written.
    dead: bool,
    tail: Option<String>,
    waited: Duration,
}

/// One backend check during a start. Only a service that started in this
/// launch and is now gone ends the start. Reads only; `record_start_loss` writes.
fn check_start(
    checker: &mut dyn backend_check::Probe,
    instance: &str,
    seen: &mut StartCheck,
    waited: Duration,
    every: Duration,
) -> Option<StartLoss> {
    let (said, running, guest) = ask_backend(checker, instance);
    match (seen.baseline.as_ref(), guest.as_ref()) {
        // The first guest seen in this launch is the baseline its service log is measured from.
        (None, Some(guest)) => {
            seen.baseline = Some(guest.svc.clone());
            return None;
        }
        (Some(first), Some(guest)) if guest.svc != *first => seen.service_seen = true,
        _ => {}
    }
    let verdict = backend_check::judge(running, guest.as_ref(), waited + every, instance, seen.service_seen, said);
    // F17: one rule for every start, two rounds in a row; the trial only names it and decides what follows.
    let dead = backend_check::dead_on_probation(true, running, guest.as_ref(), waited + every, instance,
        seen.service_seen, said);
    let confirmed = seen.dead.observe(dead);
    let signal = match verdict {
        // A distro stopped after "serving", or a death read from an older probe without `others`: as before.
        backend_check::Judgement::Gone(signal) if !dead => signal,
        _ if !confirmed => return None,
        _ if seen.probation => backend_check::PROBATION_GONE,
        _ if guest.as_ref().is_some_and(|guest| guest.server == backend_check::Server::Dead) => "server-exited",
        _ => "server-absent",
    };
    // A stopped distro has lost its folder binds by definition; a running one is asked.
    let binds = if running == Some(false) {
        "distro-stopped"
    } else {
        match checker.guest(true).map(|guest| guest.binds) {
            Some(backend_check::Binds::Ok) => "ok",
            Some(backend_check::Binds::Missing) => "missing",
            _ => "unknown",
        }
    };
    let tail = if dead { checker.service_tail() } else { None };
    Some(StartLoss { signal, binds, dead, tail, waited })
}

/// Writes a start's lost verdict (one row, and the note for the F17 rule) and returns its outcome.
fn record_start_loss(state_root: &Path, active: &ActiveState, loss: &StartLoss) -> ReadinessOutcome {
    let StartLoss { signal, binds, dead, ref tail, waited } = *loss;
    let _ = append_event(state_root, "guardian.runtime.backend-lost", signal, &[
        ("build_id", active.build_id.clone()),
        ("binds", binds.to_owned()),
        ("waited_ms", waited.as_millis().to_string()),
    ]);
    let binds_missing = matches!(binds, "distro-stopped" | "missing");
    // Advisory: what follows never waits on this note.
    if signal == backend_check::PROBATION_GONE {
        let _ = record_probation_gone(state_root, tail.as_deref(), binds_missing);
    } else if dead {
        let next = if binds_missing {
            "The model folders were missing, so they are bound again and the start is tried once more.".to_owned()
        } else {
            format!("Agent Rocko starts again; after {} failed starts in a row the guardian stops in safe mode.",
                active.max_restart_attempts)
        };
        let _ = record_server_gone(state_root, "guardian.runtime.server-gone", if binds_missing { "rebind" } else { "restart" },
            &format!("the server stopped during the start (it ended or never started, and no start step was running). \
                {next}"), tail.as_deref());
    }
    ReadinessOutcome::BackendLost { binds_missing }
}

/// How much of the service log's end a note keeps, in characters.
const SERVICE_TAIL_CHARS: usize = 1500;

/// The last `limit` characters of a log, from the first whole line in them when the cut falls inside a line.
fn log_end(text: &str, limit: usize) -> String {
    let text = text.trim_end();
    let skip = text.chars().count().saturating_sub(limit);
    let Some((start, _)) = text.char_indices().nth(skip) else { return text.to_owned(); };
    let end = &text[start..];
    if start == 0 || text[..start].ends_with('\n') {
        return end.to_owned();
    }
    match end.split_once('\n') {
        Some((_, rest)) if !rest.is_empty() => rest.to_owned(),
        _ => end.to_owned(),
    }
}

/// F16: say why the start ended, where the person looks (`last-error.log`, `operations.jsonl`), with the end of the
/// service log (an import error lands there). No dialog: the guardian goes on as for any lost backend.
fn record_probation_gone(state_root: &Path, tail: Option<&str>, binds_missing: bool) -> Result<()> {
    let next = if binds_missing {
        "The model folders were missing, so they are bound again and the start is tried once more on the updated source."
    } else {
        "The previous source is restored and Agent Rocko starts again on it."
    };
    record_server_gone(state_root, "guardian.application-source.server-gone",
        if binds_missing { "rebind" } else { "rollback" },
        &format!("the server stopped during the start after a source update (it ended or never started, and no start \
            step was running). {next}"), tail)
}

/// Why the server was given up, where the person looks: one row with the end of the service log (an import error
/// lands there), and `last-error.log` with the same.
fn record_server_gone(state_root: &Path, event_type: &str, outcome: &str, why: &str, tail: Option<&str>) -> Result<()> {
    let tail = log_end(tail.unwrap_or_default(), SERVICE_TAIL_CHARS);
    let text = format!("Agent Rocko guardian: {why}\nEnd of the service log (/tmp/linux_template/svc_app.log):\n{}\n",
        if tail.is_empty() { "(not readable)" } else { tail.as_str() });
    append_event(state_root, event_type, outcome, &[("service_log_tail", tail)])?;
    let path = state_root.join("last-error.log");
    rotate_diagnostic_log(&path, 0)?;
    atomic_write(&path, text.as_bytes())
}

fn settled_or_ready(child: &mut Child, active: &ActiveState, state: &Path, revision: Option<&str>,
    copy: Option<&str>, instance: &str) -> Result<Option<ReadinessOutcome>> {
    if let Some(done) = start_settled(child, state, revision)? { return Ok(Some(done)); }
    if !health_ready(active, revision, copy, Some(instance)) { return Ok(None); }
    atomic_write(&state.join("runtime-ready.guard"), format!("{instance}\n").as_bytes())?;
    append_event(state, "guardian.runtime.ready", "passed", &[("build_id",active.build_id.clone())])?;
    Ok(Some(ReadinessOutcome::Ready))
}

fn readiness_choice(child: &mut Child, active: &ActiveState, state: &Path, revision: Option<&str>,
    copy: Option<&str>, instance: &str, ask: impl FnOnce() -> bool) -> Result<(Option<ReadinessOutcome>, bool)> {
    let keep = ask();
    Ok((settled_or_ready(child, active, state, revision, copy, instance)?, keep))
}

/// Why a start was given up: a start that kept moving past its ceiling is not called silent.
fn startup_timeout_message(reason: &str, quiet: Duration, ceiling: Duration) -> String {
    if reason == "ceiling" {
        let minutes = ceiling.as_secs().div_ceil(60).max(1);
        let unit = if minutes == 1 { "minute" } else { "minutes" };
        return format!("Starting Agent Rocko did not finish within {minutes} {unit}.");
    }
    format!("Starting Agent Rocko stopped after {} seconds without progress.", quiet.as_secs())
}

fn watch_readiness(
    child: &mut Child,
    active: &ActiveState,
    state_root: &Path,
    feedback: &mut Option<startup_status::Status>,
    instance: &str,
    watch: &mut startup_progress::Watch,
    checker: &mut dyn backend_check::Probe,
) -> Result<ReadinessOutcome> {
    let revision = application_source::expected_revision(state_root)?;
    let config = load_wsl_config(state_root)?;
    let copy = config.as_ref().map(|config| config.distro_name.as_str());
    let started = Instant::now();
    let every = watch.limits().sample_every;
    let mut seen = StartCheck { baseline: None, service_seen: false, probation: revision.is_some(),
        dead: backend_check::DeadRounds::default() };
    let mut next_check = started;
    loop {
        if copy.is_some() && windows_seam::window_failed(child.id()) { return Ok(ReadinessOutcome::WindowFailed); }
        if feedback.is_some() && startup_status::runtime_window_visible(child.id()) {
            feedback.take();
        }
        if let Some(outcome) = settled_or_ready(child, active, state_root, revision.as_deref(), copy, instance)? {
            return Ok(outcome);
        }
        // Reached only with the child alive: nothing samples a finished start.
        let now = Instant::now();
        watch.poll(now);
        // Checked only while the start is quiet, and once at the launch for the baseline.
        if now >= next_check && (seen.baseline.is_none() || watch.quiet_for(now) >= every) {
            next_check = now + every;
            if let Some(loss) = check_start(checker, instance, &mut seen, started.elapsed(), every) {
                // A check and its reads take seconds: an exit, a replacement or this launch's "stopping" word in
                // the meantime wins, before anything is written.
                if let Some(outcome) = start_settled(child, state_root, revision.as_deref())? {
                    return Ok(outcome);
                }
                if checker.word(instance) == backend_check::Word::Stopping {
                    append_event(state_root, "guardian.runtime.user-stopped", "stopping-word",
                        &[("build_id", active.build_id.clone()), ("withdrawn", loss.signal.to_owned())])?;
                    return Ok(ReadinessOutcome::UserStopped);
                }
                return Ok(record_start_loss(state_root, active, &loss));
            }
        }
        if let Some(reason) = watch.expired(now) {
            if let Some(outcome) = start_settled(child, state_root, revision.as_deref())? {
                return Ok(outcome);
            }
            let mut details = vec![("build_id", active.build_id.clone())];
            details.extend(watch.details(now));
            if checker.word(instance) == backend_check::Word::Stopping {
                // This launch said "stopping": the user stopped it while it started.
                append_event(state_root, "guardian.runtime.user-stopped", "stopping-word", &details)?;
                return Ok(ReadinessOutcome::UserStopped);
            }
            append_event(state_root, "guardian.runtime.startup-stalled", reason, &details)?;
            if matches!(LAUNCH.load(Ordering::Relaxed), LAUNCH_PERSON | LAUNCH_AUTO_CHILD) {
                let (done, keep) = readiness_choice(child, active, state_root, revision.as_deref(), copy, instance,
                    || helper::keep_waiting("Starting Agent Rocko", watch.quiet_for(now), reason,
                        helper::interactive(), &mut windows_seam::Real))?;
                if let Some(done) = done { return Ok(done); }
                if checker.word(instance) == backend_check::Word::Stopping { return Ok(ReadinessOutcome::UserStopped); }
                let ceiling = watch.expired(Instant::now()) == Some("ceiling");
                if keep && !ceiling {
                    watch.renew();
                    continue;
                }
                let ended = if ceiling { "ceiling" } else { reason };
                return Err(cancelled(startup_timeout_message(ended, watch.quiet_for(now), watch.limits().ceiling)));
            }
            return Ok(settled_or_ready(child, active, state_root, revision.as_deref(), copy, instance)?.unwrap_or(ReadinessOutcome::HealthFailed));
        }
        thread::sleep(Duration::from_millis(200));
    }
}

enum RunningOutcome {
    Exited(ExitStatus),
    PendingReplacement,
    /// AR asked for a plain restart while idle; `check` asks for one more source check.
    RestartRequested { check: bool },
    /// The server is gone or silent: the stop reason, and the last healthy probe.
    BackendLost { reason: &'static str, last_healthy: Instant },
    /// This launch said "stopping" and its backend has since stopped: the user's Shut down, not a failure.
    UserStopped,
}

#[derive(Default)]
struct BackendHealthState {
    failures: u8,
}

impl BackendHealthState {
    /// True from the third missed probe until one passes.
    const fn unavailable(&self) -> bool {
        self.failures == 3
    }

    const fn observe(&mut self, healthy: bool) -> Option<&'static str> {
        if healthy {
            let was_unavailable = self.failures == 3;
            self.failures = 0;
            if was_unavailable {
                return Some("guardian.backend.recovered");
            }
        } else if self.failures < 3 {
            self.failures += 1;
            if self.failures == 3 {
                return Some("guardian.backend.unavailable");
            }
        }
        None
    }
}

/// A lost verdict after ready, not yet acted on: its row is written only once nothing has withdrawn it.
#[derive(Debug, PartialEq, Eq)]
struct Lost {
    reason: &'static str,
    signal: &'static str,
    details: Vec<(&'static str, String)>,
}

/// One round of an outage after ready. Returns the lost verdict when AR must be brought back. Each other
/// decision writes one row naming its signal, once per episode; a lost one is rowed by `lost_after_ready`.
fn backend_round(
    checker: &mut dyn backend_check::Probe,
    episode: &mut backend_check::Episode,
    state_root: &Path,
    active: &ActiveState,
    pid: u32,
    instance: &str,
    window: Duration,
) -> Option<Lost> {
    let (said, running, guest) = ask_backend(checker, instance);
    let now = Instant::now();
    let (event_type, signal, stop) = match episode.round(now, running, guest.as_ref(), window, instance, said) {
        backend_check::Step::Wait => return None,
        backend_check::Step::Held(signal) => ("guardian.backend.held", signal, None),
        backend_check::Step::Lost(signal) => ("guardian.backend.lost", signal, Some("backend-lost")),
        // Recorded only: stopping a live server could end work in progress, and that is the owner's call.
        backend_check::Step::Silent => ("guardian.backend.silent", "no-progress", None),
    };
    let mut details = vec![("build_id", active.build_id.clone()), ("runtime_pid", pid.to_string())];
    details.extend(episode.details(now));
    if event_type == "guardian.backend.silent" {
        details.push(("health_failures", episode.health_failures().to_string()));
        details.push(("guest", guest.as_ref().map_or_else(|| "unread".to_owned(), backend_check::Guest::sample)));
    }
    if let Some(reason) = stop {
        return Some(Lost { reason, signal, details });
    }
    // Diagnostics are best effort and must never stop supervision.
    let _ = append_event(state_root, event_type, signal, &details);
    None
}

/// F17: a lost verdict after ready. The end of the service log is read first (unless the distro itself stopped:
/// reading it would start the distro again); that read and the round before it take seconds, so the person's close,
/// a replacement, a restart AR asked for, or this launch's "stopping" word in the meantime always win. Only then is
/// the lost row and the note written and the server given up. `None`: a stop is under way, so the monitor goes on
/// watching.
fn lost_after_ready(child: &mut Child, state_root: &Path, active: &ActiveState, instance: &str,
    checker: &mut dyn backend_check::Probe, lost: Lost, last_healthy: Instant) -> Result<Option<RunningOutcome>> {
    let Lost { reason, signal, details } = lost;
    let tail = if signal == backend_check::STOPPED_SERVING { None } else { checker.service_tail() };
    if state_root.join("pending.guard").exists() || application_source::pending(state_root) {
        return Ok(Some(RunningOutcome::PendingReplacement));
    }
    if let Some(status) = child.try_wait()? {
        return Ok(Some(RunningOutcome::Exited(status)));
    }
    if let Some(check) = take_restart_request(state_root, instance) {
        return Ok(Some(RunningOutcome::RestartRequested { check }));
    }
    if checker.word(instance) == backend_check::Word::Stopping {
        // Diagnostics are best effort and must never stop supervision.
        let _ = append_event(state_root, "guardian.backend.held", "stopping-word",
            &[("build_id", active.build_id.clone()), ("withdrawn", signal.to_owned())]);
        return Ok(None);
    }
    // Diagnostics are best effort and must never stop supervision.
    let _ = append_event(state_root, "guardian.backend.lost", signal, &details);
    let what = match signal {
        backend_check::STOPPED_SERVING => "the Linux side stopped while Agent Rocko was running, without a Shut down.",
        _ => "the server stopped while Agent Rocko was running (its process ended, and no stop was under way).",
    };
    // Advisory: the restart that follows never waits on this note.
    let _ = record_server_gone(state_root, "guardian.runtime.server-gone", reason, &format!("{what} Agent Rocko \
        starts again on the same source, unless it already stopped {} times within {} minutes after being ready; \
        then the guardian stops in safe mode.", active.max_restart_attempts, LOST_WINDOW.as_secs() / 60),
        tail.as_deref());
    Ok(Some(RunningOutcome::BackendLost { reason, last_healthy }))
}

/// The sliding window for the restarts after a server lost after ready (F17). Nothing existing fits: the `--auto`
/// loop's 10 minutes is shorter than three live starts, so it would never hold three of them.
const LOST_WINDOW: Duration = Duration::from_hours(1);

/// F17: the bound over `LOST_WINDOW` is reached. Safe mode as at the existing limit, and the reason in
/// `last-error.log` (the note before it, with the end of the service log, moves to `last-error.log.1`). Returns the
/// reason, for the error box.
fn lost_bound_reached(state_root: &Path, build_id: &str, lost_count: u32) -> Result<String> {
    enter_safe_mode(state_root, build_id, "repeated-backend-lost", "lost-after-ready", lost_count, None)?;
    let reason = format!("The server stopped {lost_count} times within {} minutes after Agent Rocko was ready, so it \
        was not started again and Agent Rocko is in safe mode. Starting Agent Rocko again gives it one fresh try. \
        last-error.log.1 has the end of the service log from the last stop.", LOST_WINDOW.as_secs() / 60);
    let path = state_root.join("last-error.log");
    rotate_diagnostic_log(&path, 0)?;
    atomic_write(&path, format!("Agent Rocko guardian: {reason}\n").as_bytes())?;
    Ok(reason)
}

/// Notes one server lost after ready and returns how many fell within `LOST_WINDOW`, this one included. A healthy
/// run longer than the window leaves the older ones out.
fn lost_in_window(lost: &mut Vec<Instant>, now: Instant) -> u32 {
    lost.retain(|at| now.saturating_duration_since(*at) < LOST_WINDOW);
    lost.push(now);
    u32::try_from(lost.len()).unwrap_or(u32::MAX)
}

/// The file AR leaves to ask for a plain restart, in the folder it already writes.
const RESTART_REQUEST: &str = "restart.request";

/// Takes a restart request left for this launch: `Some(check)`. Taking is one
/// rename, so AR withdrawing it at the same moment leaves exactly one owner.
/// A request for another launch, or in another form, is removed with one row.
fn take_restart_request(state_root: &Path, instance: &str) -> Option<bool> {
    let folder = state_root.join("application-source");
    let request = folder.join(RESTART_REQUEST);
    if !fs::symlink_metadata(&request).is_ok_and(|meta| meta.is_file()) {
        return None;
    }
    let taken = folder.join("restart.taken");
    if fs::rename(&request, &taken).is_err() {
        return None; // AR withdrew it at this moment.
    }
    let raw = read_bounded(&taken, 256).unwrap_or_default();
    let _ = fs::remove_file(&taken);
    let text = String::from_utf8(raw).unwrap_or_default();
    let line = text.strip_suffix('\n').filter(|line| !line.contains('\n')).unwrap_or("");
    let mut words = line.split(' ');
    let (word, launch, extra) = (words.next(), words.next(), words.next());
    let well_formed = matches!(word, Some("restart" | "restart-check")) && launch.is_some() && extra.is_none();
    if well_formed && launch == Some(instance) {
        return Some(word == Some("restart-check"));
    }
    // Diagnostics are best effort and must never stop supervision.
    let _ = append_event(state_root, "guardian.runtime.restart-refused",
        if well_formed { "other-launch" } else { "invalid" }, &[("launch", instance.to_owned())]);
    None
}

fn monitor_ready_runtime(
    child: &mut Child,
    state_root: &Path,
    active: &ActiveState,
    instance: &str,
    checker: &mut dyn backend_check::Probe,
) -> Result<RunningOutcome> {
    let config = load_wsl_config(state_root)?;
    let copy = config.as_ref().map(|config| config.distro_name.as_str());
    watch_ready_runtime(child, state_root, active, instance, checker, copy, Duration::from_secs(10))
}

/// After this launch said "stopping" and a health probe failed: true once the backend is down with no start, stop
/// or server left. The distro list is read first; the guest is asked only while the distro still runs, so a
/// stopped distro is never started again by the asking.
fn user_stop_finished(checker: &mut dyn backend_check::Probe, instance: &str) -> bool {
    let running = checker.running();
    let guest = if running == Some(true) { checker.guest(false) } else { None };
    backend_check::stop_finished(running, guest.as_ref(), instance)
}

fn watch_ready_runtime(
    child: &mut Child,
    state_root: &Path,
    active: &ActiveState,
    instance: &str,
    checker: &mut dyn backend_check::Probe,
    copy: Option<&str>,
    interval: Duration,
) -> Result<RunningOutcome> {
    let mut health = BackendHealthState::default();
    let mut next_probe = std::time::Instant::now() + interval;
    let mut last_healthy = Instant::now();
    let mut episode = None;
    let mut stopping = None;
    // Kept once seen: AR's word for this launch is never taken back, and a stop that finished is still this one.
    let mut saw_stopping = false;
    let stop_samples = helper::Samples::new(vec![state_root.join("runtime-launch.log")]);
    let limits = startup_progress::Limits::standard(Duration::from_millis(active.health_timeout_ms));
    loop {
        if state_root.join("pending.guard").exists() || application_source::pending(state_root) {
            return Ok(RunningOutcome::PendingReplacement);
        }
        if let Some(status) = child.try_wait()? {
            return Ok(RunningOutcome::Exited(status));
        }
        if copy.is_some() && windows_seam::window_failed(child.id()) {
            let reason = "Windows could not open the Agent Rocko window. Repair Microsoft Edge WebView2 Runtime in Windows Settings, then reopen Agent Rocko.";
            return Err(cancelled(reason));
        }
        if let Some(check) = take_restart_request(state_root, instance) {
            return Ok(RunningOutcome::RestartRequested { check });
        }
        // GC: the person's Settings switch, handled on its own thread while this loop keeps watching.
        options::poll(state_root);
        // The automatic-shrink switch, from AR's chat or Settings: no prompt, so it is taken here.
        shrink::poll(state_root);
        if std::time::Instant::now() >= next_probe {
            if copy.is_some() && checker.word(instance) == backend_check::Word::Stopping {
                saw_stopping = true;
                let now = Instant::now();
                let progress = stopping.get_or_insert_with(|| startup_progress::Progress::new(now, helper::WORK));
                stop_samples.observe(progress, now);
                if let Some(reason) = progress.expired(now) {
                    let keep = helper::keep_waiting("Closing Agent Rocko", progress.quiet_for(now), reason,
                        helper::interactive(), &mut windows_seam::Real);
                    if let Some(status) = child.try_wait()? { return Ok(RunningOutcome::Exited(status)); }
                    if checker.word(instance) != backend_check::Word::Stopping { stopping = None; continue; }
                    if !keep || progress.expired(Instant::now()) == Some("ceiling") {
                        return Err(cancelled("Agent Rocko stopped waiting for Linux to close."));
                    }
                    progress.renew_quiet(Instant::now());
                }
            } else { stopping = None; }
            let healthy = health_ready(active, None, copy, Some(instance));
            if let Some(event_type) = health.observe(healthy) {
                // Diagnostics are best effort and must never stop supervision.
                let _ = append_event(
                    state_root,
                    event_type,
                    if healthy { "recovered" } else { "unavailable" },
                    &[
                        ("build_id", active.build_id.clone()),
                        ("runtime_pid", child.id().to_string()),
                    ],
                );
            }
            if healthy {
                last_healthy = Instant::now();
                episode = None;
            } else if saw_stopping && user_stop_finished(checker, instance) {
                // Diagnostics are best effort and must never stop supervision.
                let _ = append_event(state_root, "guardian.runtime.user-stopped", "backend-stopped",
                    &[("build_id", active.build_id.clone()), ("runtime_pid", child.id().to_string())]);
                return Ok(RunningOutcome::UserStopped);
            } else if health.unavailable() {
                let episode = episode.get_or_insert_with(|| backend_check::Episode::new(Instant::now(), limits));
                // A shutdown row counts back to the last healthy probe, plus one interval.
                if let Some(lost) = backend_round(checker, episode, state_root, active, child.id(),
                    instance, last_healthy.elapsed() + interval)
                    && let Some(outcome) = lost_after_ready(child, state_root, active, instance, checker, lost,
                        last_healthy)? {
                    return Ok(outcome);
                }
            }
            // Schedule from completion: no overlapping probes or catch-up bursts.
            next_probe = std::time::Instant::now() + interval;
            continue;
        }
        thread::sleep(Duration::from_millis(250));
    }
}

fn verify_handoff_ack(state_root: &Path, journal: &ActivationJournal) -> Result<()> {
    let ack = state_root
        .join("handoffs")
        .join(format!("{}.ack", journal.transaction_id));
    let deadline = Instant::now() + Duration::from_secs(10);
    loop {
        if ack.exists() {
            let payload = read_bounded(&ack, 1024)?;
            if payload == format!("{}\n", journal.handoff_sha256).as_bytes() {
                return Ok(());
            }
            return Err(fail("recovery handoff acknowledgment is invalid"));
        }
        if Instant::now() >= deadline { break; }
        thread::sleep(Duration::from_millis(100));
    }
    Err(fail("recovery handoff was not acknowledged"))
}

/// A ready run ended in a failure. One that stayed ready for less time than its
/// own start took counts toward the restart limit; a longer one clears the count.
/// Returns whether it was short; `short_runs` is the new count. One row each.
fn run_ended(state_root: &Path, active: &ActiveState, ready_for: Duration, start_took: Duration,
    short_runs: &mut u32) -> bool {
    let short = ready_for < start_took;
    *short_runs = if short { short_runs.saturating_add(1) } else { 0 };
    // Diagnostics are best effort and must never stop supervision.
    let _ = append_event(state_root, "guardian.runtime.run-ended", if short { "short-run" } else { "long-run" }, &[
        ("build_id", active.build_id.clone()),
        ("ready_ms", ready_for.as_millis().to_string()),
        ("start_ms", start_took.as_millis().to_string()),
        ("short_runs", short_runs.to_string()),
    ]);
    short
}

/// How long ago, in plain words.
fn ago(then_ns: u128) -> String {
    let minutes = now_ns().unwrap_or(then_ns).saturating_sub(then_ns) / 60_000_000_000;
    match minutes {
        0 => "less than a minute".to_owned(),
        1 => "1 minute".to_owned(),
        2..=119 => format!("{minutes} minutes"),
        _ => format!("{} hours", minutes / 60),
    }
}

/// The fresh-try reason when the safe-mode record could not be read.
const GUARD_UNREADABLE: &str = "guard-unreadable";

/// What the user reads when the one fresh try out of safe mode failed too;
/// `stopped_by` is the error that ended it, when it ended in one.
fn safe_mode_notice(prior: &SafeModeState, stopped_by: Option<&str>) -> String {
    let since = if prior.reason == GUARD_UNREADABLE {
        "Its safe-mode record could not be read.".to_owned()
    } else {
        format!("It went into safe mode {} ago, after {} failed runs ({}).",
            ago(prior.entered_at_ns), prior.crash_count, prior.reason)
    };
    let stopped = stopped_by.map_or_else(String::new,
        |why| format!("\n\nWhat stopped it: {}", why.chars().take(600).collect::<String>()));
    format!("Agent Rocko is still in safe mode.\n\n{since} This launch gave it one fresh start, and that start \
        failed too.{stopped}\n\nThe details are in guardian-state\\operations.jsonl. Starting Agent Rocko again \
        gives it another fresh try.")
}

fn enter_safe_mode(
    state_root: &Path,
    build_id: &str,
    reason: &str,
    signal: &str,
    crash_count: u32,
    since: Option<&SafeModeState>,
) -> Result<()> {
    validate_id(build_id, "safe-mode build_id")?;
    validate_id(reason, "safe-mode reason")?;
    // A failed fresh try stays in the same safe mode: first entry time kept, count goes on.
    let (crash_count, entered_at_ns) = match since {
        Some(prior) => (prior.crash_count.saturating_add(crash_count), prior.entered_at_ns),
        None => (crash_count, now_ns()?),
    };
    let state = SafeModeState {
        build_id: build_id.to_owned(),
        reason: reason.to_owned(),
        crash_count,
        entered_at_ns,
    };
    atomic_write(
        &state_root.join("safe-mode.guard"),
        &safe_mode_content(&state),
    )?;
    append_event(
        state_root,
        "guardian.safe-mode.entered",
        "safe-mode",
        &[
            ("build_id", build_id.to_owned()),
            ("reason", reason.to_owned()),
            ("signal", signal.to_owned()),
            ("crash_count", crash_count.to_string()),
        ],
    )
}

fn resume_accepted_activation(state: &Path, mut last: ActivationJournal) -> Result<ActivationJournal> {
    if last.phase == "activated" {
        let path = state.join("transactions").join(format!("{}.guard", last.transaction_id));
        recover_atomic_file(&path)?;
        let recorded = parse_journal(&read_bounded(&path, MAX_CONTROL_BYTES)?)?;
        if matches!(recorded.phase.as_str(), "health_verified" | "completed") {
            last.phase.clone_from(&recorded.phase);
            if last != recorded || read_active(state)?.build_id != recorded.candidate_build_id {
                return Err(fail("Accepted replacement differs from the active transaction"));
            }
            finish_accepted_activation(state, &mut last)?;
        }
    }
    if last.phase == "completed" {
        application_source::advisory_baseline(state, application_source::accept_switch_baseline(
            state, &hex_sha256(last.transaction_id.as_bytes())));
    }
    Ok(last)
}

fn complete_activation(state_root: &Path, journal: &mut ActivationJournal) -> Result<()> {
    verify_handoff_ack(state_root, journal)?;
    "health_verified".clone_into(&mut journal.phase);
    write_journal(state_root, journal)?;
    finish_accepted_activation(state_root, journal)
}

fn finish_accepted_activation(state_root: &Path, journal: &mut ActivationJournal) -> Result<()> {
    "completed".clone_into(&mut journal.phase);
    write_journal(state_root, journal)?;
    atomic_write(
        &state_root.join("last-transaction.guard"),
        &journal_content(journal),
    )?;
    if let Err(error) = catalog_after_switch(state_root, journal, "accepted") {
        if error.1 == ErrorKind::Unconfirmed { return Err(error); }
        let _ = append_event(state_root, "guardian.catalog.retirement", "deferred", &[("reason", error.to_string())]);
    }
    wsl_recovery::cleanup(state_root, journal);
    prune_completed_journals_logged(state_root);
    Ok(())
}

fn record_exit(state_root: &Path, active: &ActiveState, status: ExitStatus) -> Result<bool> {
    let clean = status.success();
    append_event(
        state_root,
        "guardian.runtime.exited",
        if clean { "clean" } else { "crashed" },
        &[
            ("build_id", active.build_id.clone()),
            (
                "exit_code",
                status
                    .code()
                    .map_or_else(|| "none".to_owned(), |code| code.to_string()),
            ),
        ],
    )?;
    if clean {
        // Best effort: a missing marker only means the next start checks fully.
        let _ = application_source::mark_clean_exit(state_root);
    }
    Ok(clean)
}

/// Runs AR. After a clean close the shrink takes over when the person asked for one or turned it on (`shrink.rs`): it
/// takes its own lock, lets the installation go so a new start can begin (that start waits for it), and gives back
/// disk space with its own status window. A one-time request with `restart` then starts AR as the person's own
/// launch does: this program, no arguments, as a new process. A start that came meanwhile means no restart; one
/// that races in after that check finds the installation owned and ends quietly (`ErrorKind::Owned`).
fn run_and_shrink(install_root: &Path, state_root: &Path, arguments: &[String], mutex: GuardianMutex) -> Result<u8> {
    let mut plan = None;
    let code = run_guardian(install_root, state_root, arguments, &mut plan)?;
    if let Some(plan) = plan {
        let distro = load_wsl_config(state_root).ok().flatten().map(|config| config.distro_name).unwrap_or_default();
        let mut disks = shrink_windows::Real::new(state_root, &distro);
        let restart = shrink::after_close(install_root, state_root, &plan, move || drop(mutex), &mut disks);
        if let Some(reason) = disks.stop_reason { return Err(cancelled(reason)); }
        if restart {
            let started = env::current_exe().and_then(|executable| Command::new(executable)
                .current_dir(install_root).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn());
            let _ = append_event(state_root, "guardian.shrink.restart", if started.is_ok() { "started" } else { "failed" },
                &[("error", started.err().map(|error| error.to_string()).unwrap_or_default())]);
        }
    }
    Ok(code)
}

fn run_guardian(install_root: &Path, state_root: &Path, arguments: &[String], shrink_plan: &mut Option<shrink::Plan>)
    -> Result<u8> {
    let config = load_wsl_config(state_root)?;
    let mut feedback = config.as_ref().and_then(|_| startup_status::Status::show(
        "Starting Agent Rocko", "Checking this portable installation"));
    if let Some(config) = config.as_ref()
        && let Err(error) = wsl_registration_owned(config, state_root) {
        return Err(GuardianError(format!("{error} No disk was attached or replaced."), error.1));
    }
    // GC: with an option on, a look at what Windows holds, for AR's Settings. Both off: nothing.
    options::confirm_at_start(install_root, state_root, &mut windows_seam::Real);
    let mut model_attached = false;
    let windowed = config.is_some();
    let mut fresh_try = None;
    let result = run_guardian_inner(install_root, state_root, arguments, &mut model_attached, &mut feedback,
        &mut fresh_try);
    feedback.take();
    let clean_close = matches!(result, Ok(0));
    if matches!(&result, Err(error) if error.1 == ErrorKind::Unconfirmed) { return result; }
    let cleanup = if model_attached {
        config.map_or(Ok(()), |config| {
            let _feedback = startup_status::Status::show("Closing Agent Rocko", "Releasing model storage and Linux");
            // Automatic shrink: each disk is trimmed and measured while Linux still runs; the shrink waits for the end.
            let measure_started = Instant::now();
            if clean_close {
                *shrink_plan = shrink::measure(install_root, state_root,
                    &mut shrink_windows::Real::new(state_root, &config.distro_name));
            }
            let measure_ms = measure_started.elapsed().as_millis();
            let cleanup_started = Instant::now();
            let detached = model_volume::detach(install_root, &config);
            let runtime_detached = runtime_volume::detach(install_root, &config);
            let detached_ms = cleanup_started.elapsed().as_millis();
            let terminated = terminate_wsl(&config, state_root);
            let _ = append_event(state_root, "guardian.shutdown.timing", "measured", &[
                ("model_detach_ms", detached_ms.to_string()),
                ("total_cleanup_ms", cleanup_started.elapsed().as_millis().to_string()),
                ("shrink_measure_ms", measure_ms.to_string()),
            ]);
            detached.and(runtime_detached).and(terminated)
        })
    } else { Ok(()) };
    if matches!(result, Ok(0)) && cleanup.is_ok() {
        match diagnostics::prune_rootfs_backups(state_root) {
            Ok(count) if count > 0 => { let _ = append_event(state_root, "guardian.backups.pruned", "completed", &[("archive_links_removed", count.to_string())]); }
            Err(error) => { let _ = append_event(state_root, "guardian.backups.prune_failed", "failed", &[("error", error.to_string())]); }
            _ => {}
        }
    } else {
        // Only a clean close whose disks were let go is followed by a shrink.
        *shrink_plan = None;
    }
    // A fresh try out of safe mode that ended in an error is a failed fresh try too: the
    // guard stays as it was and the user reads why; the error keeps its exit code.
    if let (Err(error), Some(prior)) = (&result, fresh_try.as_ref()) {
        let _ = append_event(state_root, "guardian.safe-mode.retry", "fresh-try-failed", &[
            ("build_id", prior.build_id.clone()),
            ("signal", "start-error".to_owned()),
        ]);
        if windowed {
            defer_notice(safe_mode_notice(prior, Some(&error.to_string())));
        }
    }
    match (result, cleanup) {
        (Ok(code), Ok(())) => Ok(code),
        (Err(error), Ok(())) | (Ok(_), Err(error)) => Err(error),
        (Err(_), Err(cleanup)) if cleanup.1 == ErrorKind::Unconfirmed => Err(cleanup),
        (Err(error), Err(cleanup)) => Err(GuardianError(format!("{error}; model storage cleanup: {cleanup}"), error.1)),
    }
}

fn prepare_instance_port(state: &Path, active: &ActiveState, config: &WslDistroConfig) -> Result<()> {
    let address = SocketAddr::from(([127,0,0,1], active.health_port));
    if std::net::TcpListener::bind(address).is_ok() { return Ok(()); }
    let path = state.join("runtime-launch.guard");
    if path.is_file() && !path.is_symlink() {
        managed_child(state,&path)?;
        let raw = read_bounded(&path,128)?;
        let prior = std::str::from_utf8(&raw).map_err(|_| fail("Invalid prior runtime identity"))?.trim();
        if prior.starts_with("launch-") && validate_id(prior,"prior runtime identity").is_ok()
            && health_ready(active,None,Some(&config.distro_name),Some(prior)) {
            // Registration ownership was verified before reaching this point.
            // The exact last launch answers; another copy is never stopped.
            let _ = request_guest_stop(config, state);
            terminate_wsl(config, state)?;
            let deadline = Instant::now() + Duration::from_secs(5);
            loop {
                if std::net::TcpListener::bind(address).is_ok() {
                    append_event(state,"guardian.runtime.orphan-recovered","completed",
                        &[("instance_id",prior.to_owned())])?;
                    return Ok(());
                }
                if Instant::now() >= deadline { break; }
                thread::sleep(Duration::from_millis(100));
            }
        }
    }
    Err(fail(format!("Port {} is in use. This copy may already be open; close it or choose another port in instance.ini. No other copy was stopped.", active.health_port)))
}

#[allow(clippy::too_many_lines)]
fn run_guardian_inner(install_root: &Path, state_root: &Path, arguments: &[String], model_attached: &mut bool,
    feedback: &mut Option<startup_status::Status>, fresh_try: &mut Option<SafeModeState>) -> Result<u8> {
    let initial_setup_started = Instant::now();
    let clean_start = application_source::take_clean_exit(state_root)?;
    recover_incomplete(install_root, state_root)?;
    // Safe mode: the user's launch gets one fresh try and is told why (P6).
    // A damaged or unreadable record gets the same one try.
    let guard = state_root.join("safe-mode.guard");
    if guard.exists() {
        let prior = read_bounded(&guard, MAX_CONTROL_BYTES).and_then(|raw| parse_safe_mode(&raw))
            .unwrap_or_else(|_| SafeModeState { build_id: "unknown".to_owned(), reason: GUARD_UNREADABLE.to_owned(),
                crash_count: 0, entered_at_ns: now_ns().unwrap_or_default() });
        // GC P5: a start at sign-in (`--auto`) never takes the fresh try; the person starts it themselves.
        if LAUNCH.load(Ordering::SeqCst) == LAUNCH_AUTO_CHILD {
            let _ = append_event(state_root, "guardian.safe-mode.auto-stopped", "stopped", &[
                ("build_id", prior.build_id),
                ("reason", prior.reason),
            ]);
            return Ok(EXIT_SAFE_MODE);
        }
        let _ = append_event(state_root, "guardian.safe-mode.retry", "fresh-try", &[
            ("build_id", prior.build_id.clone()),
            ("reason", prior.reason.clone()),
            ("crash_count", prior.crash_count.to_string()),
        ]);
        if let Some(status) = feedback.as_ref() {
            status.note(if prior.reason == GUARD_UNREADABLE {
                "In safe mode; its record could not be read. Trying one fresh start".to_owned()
            } else {
                format!("In safe mode for {} after {} failed runs. Trying one fresh start",
                    ago(prior.entered_at_ns), prior.crash_count)
            });
        }
        *fresh_try = Some(prior);
    }
    let wsl_config = load_wsl_config(state_root)?;
    if let Some(config) = wsl_config.as_ref() {
        prepare_instance_port(state_root, &read_active(state_root)?, config)?;
    }
    application_source::recover(state_root, wsl_config.as_ref(), &read_active(state_root)?)?;
    let initial_setup_ms = initial_setup_started.elapsed().as_millis();
    let mut crash_count = 0_u32;
    let mut source_checked = false;
    let mut source_skipped = false;
    // Set by a restart AR asked for with a check: the next pass checks once more, in full.
    let mut full_check = false;
    let mut checker = backend_checker(state_root, wsl_config.as_ref(), &read_active(state_root)?);
    // One re-bind retry per launch, for a start whose model folders were lost.
    let mut rebound = false;
    // Runs in a row that ended before they had stayed ready as long as their start took.
    let mut short_runs = 0_u32;
    // F17: when each server lost after ready was given up, for the bound over `LOST_WINDOW`.
    let mut lost_at: Vec<Instant> = Vec::new();
    // The launch the last pass started. A restart it asked for as its run ended some
    // other way (lost, silent, crash) is honoured by the in-place restart that follows.
    let mut previous_launch: Option<String> = None;
    loop {
        let startup_started = Instant::now();
        // Set when a ready run ends in a failure: Some(true) when it was short.
        let mut run_was_short = None;
        // Servers lost after ready within `LOST_WINDOW`, set when this pass's run ended so.
        let mut lost_count = 0_u32;
        let mut activated = if state_root.join("pending.guard").exists() {
            Some(apply_plan(
                install_root,
                state_root,
                &state_root.join("pending.guard"),
            )?)
        } else {
            load_last_journal(state_root)?.map(|j| resume_accepted_activation(state_root, j))
                .transpose()?.filter(|j| j.phase == "activated")
        };
        let active = read_active(state_root)?;
        if let Some(previous) = previous_launch.take()
            && let Some(check) = take_restart_request(state_root, &previous)
        {
            let _ = append_event(state_root, "guardian.runtime.restart-requested",
                if check { "restart-check" } else { "restart" }, &[
                    ("build_id", active.build_id.clone()),
                    ("launch", previous),
                    ("taken", "after-stop".to_owned()),
                ]);
            if check {
                source_checked = false;
                full_check = true;
            }
        }
        let generation_started = Instant::now();
        if let Some(status) = feedback.as_ref() { status.update("Preparing the Linux environment"); }
        let generation = wsl_config.as_ref().map_or(Ok(false), |config| {
            ensure_wsl_generation(install_root, state_root, &active, config, feedback.as_ref())
        });
        let rootfs_installed = match generation {
            Ok(installed) => installed,
            Err(error) => {
                if error.1 == ErrorKind::Unconfirmed { return Err(error); }
                let _ = append_event(
                    state_root,
                    "guardian.wsl-replacement.blocked",
                    "blocked",
                    &[("error", error.to_string())],
                );
                let pending = state_root.join("wsl-replacement").join("pending.guard");
                if (pending.exists() || pending.is_symlink())
                    && let Some(mut journal) = activated.take() {
                    // Only a verified live backup owned by this unaccepted
                    // transaction authorizes recovery of an interrupted import.
                    if wsl_recovery::load(state_root, &journal).map_err(recovery_notice)?.is_some() {
                        rollback_transaction(install_root, state_root, &mut journal).map_err(recovery_notice)?;
                        if error.1 == ErrorKind::Cancelled { return Err(error); }
                        crash_count = 0;
                        short_runs = 0;
                        continue;
                    }
                    activated = Some(journal);
                }
                if pending.exists() || pending.is_symlink() {
                    // Never let the old host import an empty distro after failed or
                    // interrupted recovery. The saved archives need explicit repair.
                    return Err(recovery_notice(error));
                }
                if let Some(mut journal) = activated.take() {
                    rollback_transaction(install_root, state_root, &mut journal).map_err(recovery_notice)?;
                    if error.1 == ErrorKind::Cancelled { return Err(error); }
                    crash_count = 0;
                    short_runs = 0;
                    continue;
                }
                return Err(error);
            }
        };
        let wsl_identity_ms = generation_started.elapsed().as_millis();
        let model_started = Instant::now();
        if let Some(status) = feedback.as_ref() { status.update("Connecting model storage; Windows may ask permission"); }
        if let Some(config) = wsl_config.as_ref() {
            *model_attached = true;
            model_volume::prepare(install_root, config, feedback.as_ref())?;
            runtime_volume::attach(install_root, config, feedback.as_ref())?;
            model_volume::attach(install_root, config)?;
        }
        let model_storage_ms = model_started.elapsed().as_millis();
        let source_started = Instant::now();
        if let Some(status) = feedback.as_ref() { status.update("Checking source updates"); }
        let switch_baseline = activated.as_ref().map(|j| hex_sha256(j.transaction_id.as_bytes()));
        if !source_checked || activated.is_some() {
            let staging = application_source::stage_startup(install_root, state_root, wsl_config.as_ref(),
                &active.build_id, clean_start && !full_check, switch_baseline.as_deref());
            if let Err(e) = &staging && matches!(e.1, ErrorKind::Cancelled | ErrorKind::Unconfirmed) { return Err(GuardianError(e.to_string(),e.1)); }
            source_skipped = if activated.is_some() {
                application_source::advisory_baseline(state_root, staging)
            } else { staging? };
            source_checked = activated.is_none() || !full_check;
            if activated.is_none() { full_check = false; }
        }
        application_source::apply_pending(state_root, wsl_config.as_ref(), &active)?;
        let source_check_ms = source_started.elapsed().as_millis();
        let generation_ms = generation_started.elapsed().as_millis();
        if let Some(status) = feedback.as_ref() { status.update("Starting the app"); }
        let (mut child, envelope_ms, spawn_ms, instance, runtime_job) = launch_runtime(
            install_root,
            state_root,
            &active,
            rootfs_installed,
            arguments,
            activated.as_ref(),
        )?;
        previous_launch = Some(instance.clone());
        let ready_started = Instant::now();
        let start = wait_for_readiness(&mut child, &active, state_root, feedback, &instance, checker.as_mut());
        let start = match start {
            // An unreadable probation record counts as one: the strict path below decides then.
            Err(error) if ordinary_cancelled_start(&error, activated.is_some(),
                !matches!(application_source::expected_revision(state_root), Ok(None))) => {
                // Diagnostics are best effort; the stop below decides what the person reads.
                let _ = append_event(state_root, "guardian.runtime.start-given-up", "stopping",
                    &[("build_id", active.build_id.clone()), ("reason", error.0.clone())]);
                return Err(end_cancelled_start(error,
                    || stop_runtime(&mut child, state_root, "startup-timeout", wsl_config.as_ref()),
                    || Ok(runtime_job.retire()?)));
            }
            start => start,
        };
        match finish_watch(start, &runtime_job, wsl_config.is_some())? {
            ReadinessOutcome::WindowFailed => {
                append_event(state_root, "guardian.window.failed", "stopped", &[])?;
                stop_runtime(&mut child, state_root, "window-failed", wsl_config.as_ref())?;
                let reason = "Windows could not open the Agent Rocko window. Repair Microsoft Edge WebView2 Runtime in Windows Settings, then reopen Agent Rocko.";
                    return Err(cancelled(reason));
            }
            ReadinessOutcome::PendingReplacement => {
                stop_runtime(
                    &mut child,
                    state_root,
                    "planned-replacement",
                    wsl_config.as_ref(),
                )?;
                crash_count = 0;
                short_runs = 0;
            }
            ReadinessOutcome::UserStopped => {
                // No guest command: the user's own stop already ran in the guest.
                let pid = child.id();
                end_host(&mut child)?;
                append_event(state_root, "guardian.runtime.stopped", "stopped",
                    &[("pid", pid.to_string()), ("reason", "user-stopped".to_owned())])?;
                // As after a clean exit. Best effort: a missing marker only means the next start checks fully.
                let _ = application_source::mark_clean_exit(state_root);
                return Ok(0);
            }
            ReadinessOutcome::BackendLost { binds_missing: true } if !rebound => {
                stop_runtime(&mut child, state_root, "backend-lost", wsl_config.as_ref())?;
                // The next round binds the model folders again; the source stays as it is.
                rebound = true;
                crash_count += 1;
                let _ = append_event(state_root, "guardian.runtime.rebind-retry", "retrying", &[
                    ("build_id", active.build_id.clone()),
                    ("signal", "model-binds-missing".to_owned()),
                    ("crash_count", crash_count.to_string()),
                ]);
            }
            outcome @ (ReadinessOutcome::HealthFailed | ReadinessOutcome::BackendLost { .. }) => {
                let reason = if matches!(outcome, ReadinessOutcome::HealthFailed) { "health-failed" } else { "backend-lost" };
                stop_runtime(&mut child, state_root, reason, wsl_config.as_ref())?;
                if application_source::recover(state_root, wsl_config.as_ref(), &active)? {
                    crash_count = 0;
                    short_runs = 0;
                    continue;
                }
                if let Some(mut journal) = activated {
                    rollback_transaction(install_root, state_root, &mut journal)?;
                    crash_count = 0;
                    short_runs = 0;
                } else {
                    crash_count += 1;
                }
            }
            ReadinessOutcome::Exited(status) => {
                finish_watch(check_window_exit(state_root, status, wsl_config.is_some(), arguments),
                    &runtime_job, wsl_config.is_some())?;
                let clean = record_exit(state_root, &active, status)?;
                if status.code() == Some(86) {
                    stop_runtime(&mut child,state_root,"setup-failed",wsl_config.as_ref())?;
                    if application_source::expected_revision(state_root)?.is_some()
                        && application_source::recover(state_root,wsl_config.as_ref(),&active)? {
                        crash_count = 0;
                        short_runs = 0;
                        continue; // Exactly one retry on the restored base source.
                    }
                    if let Some(mut journal) = activated.take() {
                        rollback_transaction(install_root,state_root,&mut journal)?;
                        crash_count = 0;
                        short_runs = 0;
                        continue;
                    }
                    append_event(state_root,"guardian.runtime.setup-failed","final",
                        &[("build_id",active.build_id.clone())])?;
                    return Err(fail("Base application setup failed. See guardian-state/runtime-launch.log. No further automatic retry was started."));
                }
                if !clean && let Some(config) = wsl_config.as_ref() {
                    let _ = request_guest_stop(config, state_root);
                    terminate_wsl(config, state_root)?;
                }
                if application_source::expected_revision(state_root)?.is_some() {
                    stop_runtime(&mut child, state_root, "source-update-start-failed", wsl_config.as_ref())?;
                    application_source::recover(state_root, wsl_config.as_ref(), &active)?;
                    crash_count = 0;
                    short_runs = 0;
                    continue;
                }
                if clean && activated.is_none() {
                    return Ok(0);
                }
                if let Some(mut journal) = activated.take() {
                    rollback_transaction(install_root, state_root, &mut journal)?;
                    crash_count = 0;
                    short_runs = 0;
                } else {
                    crash_count += 1;
                }
            }
            ReadinessOutcome::Ready => {
                application_source::accept(state_root)?;
                if wsl_config.is_some() {
                    // Advisory: a fault here only means one more full check.
                    let _ = application_source::record_launched_revision(state_root, source_skipped);
                }
                append_event(
                    state_root,
                    "guardian.runtime.startup-timing",
                    "measured",
                    &[
                        ("build_id", active.build_id.clone()),
                        ("initial_setup_ms", initial_setup_ms.to_string()),
                        ("wsl_identity_ms", wsl_identity_ms.to_string()),
                        ("model_storage_ms", model_storage_ms.to_string()),
                        ("source_check_ms", source_check_ms.to_string()),
                        (
                            "preflight_ms",
                            generation_started
                                .duration_since(startup_started)
                                .as_millis()
                                .to_string(),
                        ),
                        ("wsl_generation_ms", generation_ms.to_string()),
                        ("envelope_verify_ms", envelope_ms.to_string()),
                        ("spawn_ms", spawn_ms.to_string()),
                        (
                            "runtime_ready_ms",
                            ready_started.elapsed().as_millis().to_string(),
                        ),
                        (
                            "total_ms",
                            startup_started.elapsed().as_millis().to_string(),
                        ),
                    ],
                )?;
                if let Some(mut journal) = activated.take()
                    && let Err(error) = complete_activation(state_root, &mut journal)
                {
                    if error.1 == ErrorKind::Unconfirmed { return Err(error); }
                    stop_runtime(
                        &mut child,
                        state_root,
                        "handoff-failed",
                        wsl_config.as_ref(),
                    )?;
                    // Keep the handoff cause if acceptance was reached and rollback is refused.
                    rollback_transaction(install_root, state_root, &mut journal).map_err(
                        |rollback| GuardianError(format!("activation handoff failed ({error}); {rollback}"), rollback.1),
                    )?;
                    append_event(
                        state_root,
                        "guardian.handoff.failed",
                        "rolled-back",
                        &[("error", error.to_string())],
                    )?;
                    continue;
                }
                if let Some(id) = switch_baseline {
                    application_source::advisory_baseline(state_root, application_source::accept_switch_baseline(state_root, &id));
                }
                crash_count = 0;
                if let Some(prior) = fresh_try.take() {
                    // The user's fresh try came up: safe mode is over once its record is gone.
                    let (outcome, error) = match fs::remove_file(state_root.join("safe-mode.guard")) {
                        Ok(()) => ("fresh-try-ready", String::new()),
                        Err(error) if error.kind() == std::io::ErrorKind::NotFound => ("fresh-try-ready", String::new()),
                        Err(error) => ("clear-failed", error.kind().to_string()),
                    };
                    let _ = append_event(state_root, "guardian.safe-mode.cleared", outcome, &[
                        ("build_id", active.build_id.clone()),
                        ("reason", prior.reason),
                        ("error", error),
                    ]);
                }
                let start_took = startup_started.elapsed();
                let ready_at = Instant::now();
                // A safety copy made before the main disk's first shrink goes once a start has reached ready; the disk
                // files' sizes go to `shrink.status` for the app's offer (one ownership check, after ready is timed).
                if let (Some(install_root), Ok(Some(config))) = (state_root.parent(), load_wsl_config(state_root)) {
                    shrink::after_ready(install_root, state_root,
                        &mut shrink_windows::Real::new(state_root, &config.distro_name));
                }
                let outcome = monitor_ready_runtime(&mut child, state_root, &active, &instance, checker.as_mut());
                let outcome = finish_watch(outcome, &runtime_job, wsl_config.is_some())?;
                // Measured before any cleanup; a lost server counts only up to its last healthy probe.
                let ready_for = match &outcome {
                    RunningOutcome::BackendLost { last_healthy, .. } => last_healthy.saturating_duration_since(ready_at),
                    _ => ready_at.elapsed(),
                };
                match outcome {
                    RunningOutcome::PendingReplacement => {
                        stop_runtime(
                            &mut child,
                            state_root,
                            "planned-replacement",
                            wsl_config.as_ref(),
                        )?;
                        // A planned replacement starts a new source: its runs count from zero.
                        short_runs = 0;
                    }
                    RunningOutcome::RestartRequested { check } => {
                        // In place: the disks stay attached, so no Windows prompt.
                        let _ = append_event(state_root, "guardian.runtime.restart-requested",
                            if check { "restart-check" } else { "restart" }, &[
                                ("build_id", active.build_id.clone()),
                                ("launch", instance.clone()),
                                ("ready_ms", ready_for.as_millis().to_string()),
                            ]);
                        stop_runtime(&mut child, state_root, "restart-requested", wsl_config.as_ref())?;
                        short_runs = 0;
                        if check {
                            source_checked = false;
                            full_check = true;
                        }
                    }
                    RunningOutcome::Exited(status) => {
                        finish_watch(check_window_exit(state_root, status, wsl_config.is_some(), arguments),
                            &runtime_job, wsl_config.is_some())?;
                        if record_exit(state_root, &active, status)? {
                            return Ok(0);
                        }
                        if let Some(config) = wsl_config.as_ref() {
                            let _ = request_guest_stop(config, state_root);
                            terminate_wsl(config, state_root)?;
                        }
                        run_was_short = Some(run_ended(state_root, &active, ready_for, start_took, &mut short_runs));
                        crash_count = short_runs;
                    }
                    RunningOutcome::UserStopped => {
                        // As for a start the user stopped: their own stop already ran in the guest.
                        let pid = child.id();
                        end_host(&mut child)?;
                        append_event(state_root, "guardian.runtime.stopped", "stopped",
                            &[("pid", pid.to_string()), ("reason", "user-stopped".to_owned())])?;
                        // As after a clean exit. Best effort: a missing marker only means the next start checks fully.
                        let _ = application_source::mark_clean_exit(state_root);
                        return Ok(0);
                    }
                    RunningOutcome::BackendLost { reason, .. } => {
                        stop_runtime(&mut child, state_root, reason, wsl_config.as_ref())?;
                        run_was_short = Some(run_ended(state_root, &active, ready_for, start_took, &mut short_runs));
                        crash_count = short_runs;
                        lost_count = lost_in_window(&mut lost_at, Instant::now());
                    }
                }
            }
        }
        let current = read_active(state_root)?;
        // The user's fresh try out of safe mode is one start: its first failure ends it.
        let limit = if fresh_try.is_some() { 1 } else { current.max_restart_attempts };
        // F17: servers lost after ready are bounded on their own, whatever their runs' length.
        if lost_count >= limit && crash_count < limit {
            let reason = lost_bound_reached(state_root, &current.build_id, lost_count)?;
            if wsl_config.is_some() {
                defer_notice(reason);
            }
            return Ok(EXIT_SAFE_MODE);
        }
        if crash_count >= limit {
            // Failed unaccepted activations roll back at their failure sites.
            // Exhausting retries of an accepted build must preserve its data and
            // identity, not resurrect a completed replacement's old reader.
            enter_safe_mode(
                state_root,
                &current.build_id,
                "repeated-runtime-failure",
                if run_was_short == Some(true) { "short-runs" } else { "start-failures" },
                crash_count,
                fresh_try.as_ref(),
            )?;
            if let Some(prior) = fresh_try.as_ref() && wsl_config.is_some() {
                defer_notice(safe_mode_notice(prior, None));
            }
            return Ok(EXIT_SAFE_MODE);
        }
        // A long run that failed cleared the count, and still pauses as before (one second).
        if crash_count > 0 || run_was_short == Some(false) {
            let delay = 1_u64 << crash_count.saturating_sub(1).min(3);
            thread::sleep(Duration::from_secs(delay));
        }
    }
}

/// Strictly read-only: `--guardian-status` runs before `GuardianMutex` is held,
/// so nothing here may settle, rename, create or delete a file.
fn status_json(state_root: &Path) -> Result<String> {
    let active = read_active_readonly(state_root).ok();
    let safe_mode = read_atomic_file_readonly(&state_root.join("safe-mode.guard"), MAX_CONTROL_BYTES)?
        .map(|raw| parse_safe_mode(&raw))
        .transpose()?;
    let last = load_last_journal_readonly(state_root)?;
    let recovery_required = last
        .as_ref()
        .is_some_and(|journal| journal.phase == "recovery_required")
        || application_source::expected_revision(state_root)?.is_some();
    Ok(format!(
        "{{\"schema_version\":1,\"guardian_id\":\"{}\",\"active_build_id\":{},\"safe_mode\":{},\"pending_replacement\":{},\"recovery_required\":{},\"last_transaction_id\":{},\"crash_count\":{},\"observed_at_ns\":{},\"storage_capabilities\":{}}}",
        GUARDIAN_ID,
        active.as_ref().map_or_else(
            || "null".to_owned(),
            |value| format!("\"{}\"", json_escape(&value.build_id))
        ),
        safe_mode.is_some(),
        state_root.join("pending.guard").exists() || application_source::pending(state_root),
        recovery_required,
        last.as_ref().map_or_else(
            || "null".to_owned(),
            |value| format!("\"{}\"", json_escape(&value.transaction_id))
        ),
        safe_mode.as_ref().map_or(0, |value| value.crash_count),
        now_ns()?, storage_capabilities_json()
    ))
}

fn parse_u16_argument(arguments: &[String], name: &str, default: u16) -> Result<u16> {
    if let Some(index) = arguments.iter().position(|value| value == name) {
        let value = arguments
            .get(index + 1)
            .ok_or_else(|| fail(format!("{name} requires a value")))?
            .parse::<u16>()
            .map_err(|_| fail(format!("{name} is invalid")))?;
        if value == 0 {
            return Err(fail(format!("{name} cannot be zero")));
        }
        Ok(value)
    } else {
        Ok(default)
    }
}

fn parse_u64_argument(arguments: &[String], name: &str, default: u64, maximum: u64) -> Result<u64> {
    if let Some(index) = arguments.iter().position(|value| value == name) {
        let value = arguments
            .get(index + 1)
            .ok_or_else(|| fail(format!("{name} requires a value")))?
            .parse::<u64>()
            .map_err(|_| fail(format!("{name} is invalid")))?;
        if value == 0 || value > maximum {
            return Err(fail(format!("{name} is outside its bound")));
        }
        Ok(value)
    } else {
        Ok(default)
    }
}

fn parse_wsl_distro_argument(arguments: &[String]) -> Result<Option<WslDistroConfig>> {
    let positions: Vec<usize> = arguments
        .iter()
        .enumerate()
        .filter_map(|(index, value)| (value == "--wsl-distro").then_some(index))
        .collect();
    if positions.len() > 1 {
        return Err(fail("--wsl-distro cannot be repeated"));
    }
    let Some(index) = positions.first().copied() else {
        return Ok(None);
    };
    let distro_name = arguments
        .get(index + 1)
        .ok_or_else(|| fail("--wsl-distro requires a value"))?;
    if !supported_wsl_distro(distro_name) {
        return Err(fail("--wsl-distro targets an unsupported distro"));
    }
    Ok(Some(WslDistroConfig {
        distro_name: distro_name.clone(),
    }))
}

fn bootstrap(install_root: &Path, state_root: &Path, arguments: &[String]) -> Result<()> {
    let build_id = arguments
        .get(1)
        .ok_or_else(|| fail("--guardian-bootstrap requires a build ID"))?;
    validate_id(build_id, "bootstrap build_id")?;
    let active_path = state_root.join("active.guard");
    if active_path.exists() {
        return Err(fail("guardian active state is already bootstrapped"));
    }
    let wsl_config = parse_wsl_distro_argument(arguments)?;
    let mut active = inspect_envelope(install_root, build_id)?;
    active.health_port = parse_u16_argument(arguments, "--health-port", 10_190)?;
    active.health_timeout_ms =
        parse_u64_argument(arguments, "--health-timeout-ms", DEFAULT_HEALTH_TIMEOUT_MS, 900_000)?;
    active.max_restart_attempts = u32::try_from(parse_u64_argument(
        arguments,
        "--max-restart-attempts",
        3,
        u64::from(MAX_RESTART_ATTEMPTS),
    )?)
    .map_err(|_| fail("restart attempt count overflow"))?;
    fs::create_dir_all(state_root)?;
    if let Some(config) = wsl_config {
        atomic_write(
            &state_root.join("wsl-distro.guard"),
            &wsl_config_content(&config),
        )?;
    }
    atomic_write(&active_path, &active_content(&active))?;
    append_event(
        state_root,
        "guardian.bootstrap.completed",
        "completed",
        &[("build_id", build_id.clone())],
    )
}

fn terminal_gui_exit(code: Option<i32>, configured: bool, arguments: &[String]) -> bool {
    code == Some(1) && configured && !arguments.iter().any(|arg| arg == "--cli")
}

// In guarded GUI mode 1 means window creation or invalid guarded configuration.
// Both end this launch. Backend setup uses 86 and normal GUI exit uses 0.
fn check_window_exit(state: &Path, status: ExitStatus, configured: bool, arguments: &[String]) -> Result<()> {
    if !terminal_gui_exit(status.code(), configured, arguments) { return Ok(()); }
    let reason = if windows_seam::missing_webview(&mut windows_seam::Real) == Some(true) {
        windows_seam::Prerequisite::WebView.message()
    } else { "Agent Rocko could not open its window. Check guardian-state/runtime-launch.log, then reopen Agent Rocko." };
    append_event(state, "guardian.window.failed", "stopped", &[("reason", reason.to_owned())])?;
    Err(cancelled(reason))
}

// A diagnostic write on a stalled portable drive must not hold up a final notice.
fn try_record(write: impl FnOnce() + Send + 'static) {
    let (sent, done) = std::sync::mpsc::channel();
    thread::spawn(move || { write(); let _ = sent.send(()); });
    let _ = done.recv_timeout(Duration::from_secs(1));
}

fn prerequisite_exit(root: &Path, name: &str, args: &[String], launch: u8, seam: &mut dyn windows_seam::Seam) -> Option<u8> {
    let missing = windows_seam::prerequisite(root, name, !args.iter().any(|a| a == "--cli"), seam)?;
    let reason = missing.message();
    let state = root.join("guardian-state");
    try_record(move || { let _ = append_event(&state, "guardian.prerequisite", "stopped", &[("reason", reason.to_owned())]); });
    if launch == LAUNCH_PERSON { seam.tell(reason); }
    Some(options::EXIT_CANCELLED)
}

#[allow(clippy::too_many_lines)]
fn main_result() -> Result<u8> {
    let executable = env::current_exe()?;
    let install_root = executable
        .parent()
        .ok_or_else(|| fail("guardian executable has no installation directory"))?
        .to_path_buf();
    let state_root = install_root.join("guardian-state");
    let mut arguments: Vec<String> = env::args().skip(1).collect();
    if arguments.first().is_some_and(|arg| arg == "--guardian-approval") {
        LAUNCH.store(LAUNCH_ELEVATED, Ordering::Relaxed);
        if !matches!(arguments.get(2).map(String::as_str), Some("--guardian-disk-work")) { return Err(fail("Invalid permission request")); }
        runtime_job::RuntimeJob::join_approval(&arguments[1])?;
        arguments.drain(..2);
        if arguments[0] == "--guardian-disk-work" && arguments.len() == 3 {
            return elevation::disk_work(&install_root, &arguments[1], &arguments[2]);
        }
    }
    let read_only_status = arguments
        .first()
        .is_some_and(|value| value == "--guardian-status");
    if read_only_status {
        println!("{}", status_json(&state_root)?);
        return Ok(0);
    }
    // GC: these run without owning the installation. Register and unregister run elevated behind the prompt the
    // guardian that owns it raised; `--auto` only runs a guardian as its child.
    match arguments.first().map(String::as_str) {
        Some("--guardian-register-attach") => {
            LAUNCH.store(LAUNCH_ELEVATED, Ordering::SeqCst);
            let sid = arguments.get(1).filter(|_| arguments.len() == 2)
                .ok_or_else(|| fail("--guardian-register-attach requires the user's SID"))?;
            approve_once::register(&install_root, sid, &mut windows_seam::Real)?;
            return Ok(0);
        }
        Some("--guardian-unregister-attach") => {
            LAUNCH.store(LAUNCH_ELEVATED, Ordering::SeqCst);
            approve_once::unregister(&install_root, &mut windows_seam::Real)?;
            return Ok(0);
        }
        Some("--auto") => {
            return Ok(options::auto(&state_root, &mut windows_seam::Real));
        }
        Some("--guardian-auto-child") => LAUNCH.store(LAUNCH_AUTO_CHILD, Ordering::SeqCst),
        Some(value) if value.starts_with("--guardian-") => {}
        _ => LAUNCH.store(LAUNCH_PERSON, Ordering::SeqCst),
    }
    let launch = LAUNCH.load(Ordering::Relaxed);
    // Only observe the configured name here. Full validation and atomic-file
    // recovery belong to the guardian that acquires the installation lock.
    let distro_record = state_root.join("wsl-distro.guard");
    if matches!(launch, LAUNCH_PERSON | LAUNCH_AUTO_CHILD)
        && let Some(config) = helper::read_disk("Reading this installation's Linux settings", move ||
            Ok(read_bounded(&distro_record, 1024).and_then(|raw| parse_wsl_config(&raw)).ok()))?
        && let Some(code) = prerequisite_exit(&install_root, &config.distro_name, &arguments, launch, &mut windows_seam::Real) {
        return Ok(code);
    }
    let mutex = GuardianMutex::acquire(&install_root)?;
    fs::create_dir_all(&state_root)?;
    recover_atomic_file(&state_root.join("active.guard"))?;
    // A shrink the last close still runs is waited for before anything here touches a disk.
    shrink::before_start(&state_root, matches!(LAUNCH.load(Ordering::SeqCst), LAUNCH_PERSON | LAUNCH_AUTO_CHILD)
        && matches!(load_wsl_config(&state_root), Ok(Some(_))))?;
    match arguments.first().map(String::as_str) {
        Some("--guardian-bootstrap") => {
            bootstrap(&install_root, &state_root, &arguments)?;
            Ok(0)
        }
        Some("--guardian-apply") => {
            if application_source::pending(&state_root) || application_source::expected_revision(&state_root)?.is_some() {
                return Err(fail("Complete the pending application source update before runtime replacement"));
            }
            let plan = arguments
                .get(1)
                .ok_or_else(|| fail("--guardian-apply requires a plan path"))?;
            require_owned_registration(&state_root)?;
            recover_incomplete(&install_root, &state_root)?;
            apply_plan(&install_root, &state_root, Path::new(plan))?;
            Ok(0)
        }
        Some("--guardian-rollback") => {
            if application_source::pending(&state_root) || application_source::expected_revision(&state_root)?.is_some() {
                return Err(fail("Complete the pending application source update before runtime rollback"));
            }
            let transaction_id = arguments
                .get(1)
                .ok_or_else(|| fail("--guardian-rollback requires a transaction ID"))?;
            validate_id(transaction_id, "transaction_id")?;
            let path = state_root
                .join("transactions")
                .join(format!("{transaction_id}.guard"));
            let mut journal = parse_journal(&read_bounded(&path, MAX_CONTROL_BYTES)?)?;
            require_owned_registration(&state_root)?;
            rollback_transaction(&install_root, &state_root, &mut journal)?;
            prune_completed_journals_logged(&state_root);
            Ok(0)
        }
        Some("--guardian-clear-safe-mode") => {
            let expected = arguments
                .get(1)
                .ok_or_else(|| fail("--guardian-clear-safe-mode requires a build ID"))?;
            validate_id(expected, "expected build_id")?;
            let active = read_active(&state_root)?;
            if active.build_id != *expected {
                return Err(fail("safe-mode clear build identity mismatch"));
            }
            let safe = state_root.join("safe-mode.guard");
            if safe.exists() {
                fs::remove_file(safe)?;
            }
            append_event(
                &state_root,
                "guardian.safe-mode.cleared",
                "cleared",
                &[("build_id", expected.clone())],
            )?;
            Ok(0)
        }
        Some("--guardian-options") => options::command(&install_root, &state_root, &arguments,
            &mut windows_seam::Real),
        Some("--guardian-auto-child") => run_and_shrink(&install_root, &state_root, &arguments[1..], mutex),
        Some(value) if value.starts_with("--guardian-") => {
            Err(fail("unknown guardian control argument"))
        }
        _ => run_and_shrink(&install_root, &state_root, &arguments, mutex),
    }
}

fn record_final_error(state: &Path, reason: &str, stopped: bool) {
    let path = state.join("last-error.log");
    let payload = format!("Agent Rocko guardian failure: {reason}\n");
    if fs::create_dir_all(state).is_ok() && payload.len() <= 64 * 1024 && rotate_diagnostic_log(&path, 0).is_ok() {
        let _ = atomic_write(&path, payload.as_bytes());
    }
    if stopped { let _ = append_event(state, "guardian.start.stopped", "stopped", &[("reason", reason.to_owned())]); }
}

fn main() -> ExitCode {
    let mut args = env::args_os().skip(1);
    let mode = args.next();
    if mode.as_deref() == Some(OsStr::new("--guardian-confirm-stop")) {
        let unregistering = args.next().as_deref() == Some(OsStr::new("unregister"));
        return if confirm_stop_worker(&args.map(PathBuf::from).collect::<Vec<_>>(), unregistering).is_ok() { ExitCode::SUCCESS } else { ExitCode::FAILURE };
    }
    if mode.as_deref() == Some(OsStr::new("--guardian-flush")) {
        return if args.next().is_some_and(|p| flush_nonempty(Path::new(&p)).is_ok()) { ExitCode::SUCCESS } else { ExitCode::FAILURE };
    }
    if mode.as_deref() == Some(OsStr::new("--guardian-copy-new")) {
        if let (Some(from), Some(to), None) = (args.next(), args.next(), args.next()) {
            match windows_seam::copy_new(Path::new(&from), Path::new(&to)) {
                Ok(()) => return ExitCode::SUCCESS,
                Err(error) => eprintln!("Windows could not copy the installation file: {error}"),
            }
        }
        return ExitCode::FAILURE;
    }
    if mode.as_deref() == Some(OsStr::new("--guardian-wait-shrink")) {
        let result = env::current_exe().ok().and_then(|exe| Some(exe.parent()?.join("guardian-state")))
            .is_some_and(|state| shrink::await_release(&state, Duration::from_millis(500)).is_ok());
        return if result { ExitCode::SUCCESS } else { ExitCode::FAILURE };
    }
    if mode.as_deref() == Some(OsStr::new("--guardian-shrink-io")) {
        return if let Some(action) = args.next() && action.to_str()
            .is_some_and(|action| shrink_windows::io_worker(action, &args.map(PathBuf::from).collect::<Vec<_>>()).is_ok()) { ExitCode::SUCCESS } else { ExitCode::FAILURE };
    }
    if mode.as_deref() == Some(OsStr::new("--guardian-archive-tail")) {
        if let (Some(path), None) = (args.next(), args.next()) {
            match archive_tail::read(Path::new(&path)) {
                Ok(tail) => { print!("{tail}"); return ExitCode::SUCCESS; }
                Err(error) => eprintln!("{error}"),
            }
        }
        return ExitCode::FAILURE;
    }
    if mode.as_deref() == Some(OsStr::new("--guardian-checkout-key")) {
        if let (Some(root), None) = (args.next(), args.next())
            && let Some(key) = source_fingerprint::checkout(Path::new(&root)) { print!("{key}"); return ExitCode::SUCCESS; }
        return ExitCode::FAILURE;
    }
    if mode.as_deref() == Some(OsStr::new("--guardian-envelope")) {
        if let (Some(root), Some(mode), Some(record), None) = (args.next(), args.next(), args.next(), args.next())
            && let Some(record) = record.to_str() {
            match parse_active(record.as_bytes()).and_then(|active|
                verify_envelope_files(Path::new(&root), &active, mode == "installed")) {
                Ok(()) => return ExitCode::SUCCESS,
                Err(error) => eprintln!("{error}"),
            }
        }
        return ExitCode::FAILURE;
    }
    if mode.as_deref() == Some(OsStr::new("--guardian-verify")) {
        if let (Some(root), Some(relative), None) = (args.next(), args.next(), args.next()) && let Some(relative) = relative.to_str() {
            match hash_owned(Path::new(&root), relative) {
                Ok((size, hash)) => { println!("{size} {hash}"); return ExitCode::SUCCESS; }
                Err(e) => eprintln!("{e}"),
            }
        }
        return ExitCode::FAILURE;
    }
    if mode.as_deref() == Some(OsStr::new("--guardian-hash")) {
        if let (Some(limit), Some(path), None) = (args.next(), args.next(), args.next())
            && let Some(limit) = limit.to_str().and_then(|n| n.parse().ok()) {
            match hash_stream(Path::new(&path), limit) {
                Ok((size, hash)) => { println!("{size} {hash}"); return ExitCode::SUCCESS; }
                Err(error) => eprintln!("{error}"),
            }
        }
        return ExitCode::FAILURE;
    }
    finish_launch(main_result())
}

// All process jobs, disk handles and the installation lock have dropped before any final notice.
fn finish_launch(result: Result<u8>) -> ExitCode {
    let notice = FINAL_NOTICE.lock().ok().and_then(|mut slot| slot.take());
    if let Some(text) = &notice { startup_status::tell(text); }
    match result {
        Ok(code) => ExitCode::from(code),
        Err(error) => {
            eprintln!("Agent Rocko guardian error: {error}");
            // GC: the elevated register and unregister write nothing under the installation (a folder a non-admin
            // process can change); their error reaches the asking guardian as the exit code.
            if LAUNCH.load(Ordering::SeqCst) == LAUNCH_ELEVATED {
                return ExitCode::FAILURE;
            }
            let state = env::current_exe().ok()
                .and_then(|executable| executable.parent().map(|root| root.join("guardian-state")));
            if error.1 == ErrorKind::Unconfirmed {
                // The portable volume itself may be stalled. Only a best-effort log write
                // may be outstanding while the final box is open, with no lock or child.
                if let Some(state) = state {
                    let reason = error.to_string();
                    try_record(move || record_final_error(&state, &reason, true));
                }
                if helper::interactive() && notice.is_none() { startup_status::tell(&error.to_string()); }
                return ExitCode::from(options::EXIT_CANCELLED);
            }
            if let Some(state) = state.as_ref() {
                record_final_error(state, &error.to_string(), error.1 == ErrorKind::Cancelled);
            }
            match LAUNCH.load(Ordering::SeqCst) {
                // The `--auto` loop reads these; the person's own launches keep their exit code.
                LAUNCH_AUTO_CHILD => {
                    return ExitCode::from(match error.1 {
                        ErrorKind::Cancelled | ErrorKind::Unconfirmed => options::EXIT_CANCELLED,
                        ErrorKind::Owned => options::EXIT_OWNED,
                        ErrorKind::General => 1,
                    });
                }
                // GC: a launch the person started that ends in an error shows one box after cleanup (see
                // shows_error_box).
                launch => {
                    if let Some(state) = state.as_ref()
                        && shows_error_box(launch, error.1, notice.is_some(),
                            matches!(load_wsl_config(state), Ok(None))) {
                        options::error_box(state, &error.to_string(), "launch", &mut windows_seam::Real);
                    }
                }
            }
            ExitCode::FAILURE
        }
    }
}

struct Sha256 {
    state: [u32; 8],
    buffer: [u8; 64],
    buffer_len: usize,
    total_len: u64,
}

impl Sha256 {
    const INITIAL: [u32; 8] = [
        0x6a09_e667,
        0xbb67_ae85,
        0x3c6e_f372,
        0xa54f_f53a,
        0x510e_527f,
        0x9b05_688c,
        0x1f83_d9ab,
        0x5be0_cd19,
    ];
    const K: [u32; 64] = [
        0x428a_2f98,
        0x7137_4491,
        0xb5c0_fbcf,
        0xe9b5_dba5,
        0x3956_c25b,
        0x59f1_11f1,
        0x923f_82a4,
        0xab1c_5ed5,
        0xd807_aa98,
        0x1283_5b01,
        0x2431_85be,
        0x550c_7dc3,
        0x72be_5d74,
        0x80de_b1fe,
        0x9bdc_06a7,
        0xc19b_f174,
        0xe49b_69c1,
        0xefbe_4786,
        0x0fc1_9dc6,
        0x240c_a1cc,
        0x2de9_2c6f,
        0x4a74_84aa,
        0x5cb0_a9dc,
        0x76f9_88da,
        0x983e_5152,
        0xa831_c66d,
        0xb003_27c8,
        0xbf59_7fc7,
        0xc6e0_0bf3,
        0xd5a7_9147,
        0x06ca_6351,
        0x1429_2967,
        0x27b7_0a85,
        0x2e1b_2138,
        0x4d2c_6dfc,
        0x5338_0d13,
        0x650a_7354,
        0x766a_0abb,
        0x81c2_c92e,
        0x9272_2c85,
        0xa2bf_e8a1,
        0xa81a_664b,
        0xc24b_8b70,
        0xc76c_51a3,
        0xd192_e819,
        0xd699_0624,
        0xf40e_3585,
        0x106a_a070,
        0x19a4_c116,
        0x1e37_6c08,
        0x2748_774c,
        0x34b0_bcb5,
        0x391c_0cb3,
        0x4ed8_aa4a,
        0x5b9c_ca4f,
        0x682e_6ff3,
        0x748f_82ee,
        0x78a5_636f,
        0x84c8_7814,
        0x8cc7_0208,
        0x90be_fffa,
        0xa450_6ceb,
        0xbef9_a3f7,
        0xc671_78f2,
    ];

    const fn new() -> Self {
        Self {
            state: Self::INITIAL,
            buffer: [0; 64],
            buffer_len: 0,
            total_len: 0,
        }
    }

    fn update(&mut self, mut input: &[u8]) {
        self.total_len = self.total_len.saturating_add(input.len() as u64);
        if self.buffer_len > 0 {
            let take = (64 - self.buffer_len).min(input.len());
            self.buffer[self.buffer_len..self.buffer_len + take].copy_from_slice(&input[..take]);
            self.buffer_len += take;
            input = &input[take..];
            if self.buffer_len == 64 {
                let block = self.buffer;
                self.compress(&block);
                self.buffer_len = 0;
            }
        }
        while input.len() >= 64 {
            let mut block = [0_u8; 64];
            block.copy_from_slice(&input[..64]);
            self.compress(&block);
            input = &input[64..];
        }
        if !input.is_empty() {
            self.buffer[..input.len()].copy_from_slice(input);
            self.buffer_len = input.len();
        }
    }

    fn compress(&mut self, block: &[u8; 64]) {
        let mut words = [0_u32; 64];
        for (index, chunk) in block.chunks_exact(4).enumerate() {
            words[index] = u32::from_be_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]);
        }
        for index in 16..64 {
            let s0 = words[index - 15].rotate_right(7)
                ^ words[index - 15].rotate_right(18)
                ^ (words[index - 15] >> 3);
            let s1 = words[index - 2].rotate_right(17)
                ^ words[index - 2].rotate_right(19)
                ^ (words[index - 2] >> 10);
            words[index] = words[index - 16]
                .wrapping_add(s0)
                .wrapping_add(words[index - 7])
                .wrapping_add(s1);
        }
        let mut working = self.state;
        for (index, word) in words.iter().enumerate() {
            let sum1 = working[4].rotate_right(6)
                ^ working[4].rotate_right(11)
                ^ working[4].rotate_right(25);
            let choose = (working[4] & working[5]) ^ (!working[4] & working[6]);
            let temporary1 = working[7]
                .wrapping_add(sum1)
                .wrapping_add(choose)
                .wrapping_add(Self::K[index])
                .wrapping_add(*word);
            let sum0 = working[0].rotate_right(2)
                ^ working[0].rotate_right(13)
                ^ working[0].rotate_right(22);
            let majority =
                (working[0] & working[1]) ^ (working[0] & working[2]) ^ (working[1] & working[2]);
            let temporary2 = sum0.wrapping_add(majority);
            working = [
                temporary1.wrapping_add(temporary2),
                working[0],
                working[1],
                working[2],
                working[3].wrapping_add(temporary1),
                working[4],
                working[5],
                working[6],
            ];
        }
        for (state, value) in self.state.iter_mut().zip(working) {
            *state = state.wrapping_add(value);
        }
    }

    fn finalize(mut self) -> [u8; 32] {
        let bit_len = self.total_len.wrapping_mul(8);
        self.buffer[self.buffer_len] = 0x80;
        self.buffer_len += 1;
        if self.buffer_len > 56 {
            self.buffer[self.buffer_len..].fill(0);
            let block = self.buffer;
            self.compress(&block);
            self.buffer = [0; 64];
            self.buffer_len = 0;
        }
        self.buffer[self.buffer_len..56].fill(0);
        self.buffer[56..64].copy_from_slice(&bit_len.to_be_bytes());
        let block = self.buffer;
        self.compress(&block);
        let mut output = [0_u8; 32];
        for (index, value) in self.state.iter().enumerate() {
            output[index * 4..index * 4 + 4].copy_from_slice(&value.to_be_bytes());
        }
        output
    }

    fn finalize_hex(self) -> String {
        bytes_to_hex(&self.finalize())
    }
}

fn bytes_to_hex(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut output = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        output.push(char::from(HEX[usize::from(byte >> 4)]));
        output.push(char::from(HEX[usize::from(byte & 0x0f)]));
    }
    output
}

fn hex_sha256(payload: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(payload);
    hasher.finalize_hex()
}

#[cfg(test)]
mod test_dir;

#[cfg(test)]
mod replacement_tests;

#[cfg(test)]
mod ownership_tests;

#[cfg(test)]
mod startup_wait_tests;

#[cfg(test)]
mod restart_tests;

#[cfg(test)]
mod options_tests;

#[cfg(test)]
mod shrink_tests;

#[cfg(test)]
mod tests {
    #[test]
    fn live_source_reuse_requires_the_exact_success_code_and_token() {
        let token = b"AGENT_ROCKO_LIVE_EXPORT_NOT_REQUIRED\n";
        for code in [None, Some(0), Some(1), Some(2), Some(-1)] {
            assert!(super::live_source_probe_requires_export(code, token));
        }
        for output in [b"".as_slice(), b"Traceback", b"AGENT_ROCKO_LIVE_EXPORT_NOT_REQUIRED\nextra"] {
            assert!(super::live_source_probe_requires_export(Some(42), output));
        }
        assert!(!super::live_source_probe_requires_export(Some(42), token));
    }

    use super::{
        AGENT_ROCKO_WSL_DISTRO, Sha256, WslDistroConfig, compact_http, health_payload_matches,
        hex_sha256, json_escape, parse_wsl_config, parse_wsl_distro_argument, validate_id,
        wsl_config_content,
    };

    #[test]
    fn backend_transient_failures_do_not_report_an_outage() {
        let mut health = super::BackendHealthState::default();
        for healthy in [true, false, false, true, false, true] {
            assert_eq!(health.observe(healthy), None);
        }
    }

    #[test]
    fn backend_sustained_loss_reports_once() {
        let mut health = super::BackendHealthState::default();
        assert_eq!(health.observe(false), None);
        assert_eq!(health.observe(false), None);
        assert_eq!(health.observe(false), Some("guardian.backend.unavailable"));
        for _ in 0..300 {
            assert_eq!(health.observe(false), None);
        }
    }

    #[test]
    fn backend_restoration_reports_once() {
        let mut health = super::BackendHealthState::default();
        for _ in 0..3 {
            let _ = health.observe(false);
        }
        assert_eq!(health.observe(true), Some("guardian.backend.recovered"));
        assert_eq!(health.observe(true), None);
        assert_eq!(health.observe(false), None);
        assert_eq!(health.observe(true), None);
    }

    #[test]
    fn backend_subsequent_outage_requires_three_new_failures() {
        let mut health = super::BackendHealthState::default();
        for _ in 0..2 {
            assert_eq!(health.observe(false), None);
            assert_eq!(health.observe(false), None);
            assert_eq!(health.observe(false), Some("guardian.backend.unavailable"));
            assert_eq!(health.observe(false), None);
            assert_eq!(health.observe(true), Some("guardian.backend.recovered"));
        }
    }

    #[test]
    fn sha256_matches_published_vectors() {
        assert_eq!(
            hex_sha256(b""),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        assert_eq!(
            hex_sha256(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        let mut hasher = Sha256::new();
        hasher.update(b"a");
        hasher.update(b"b");
        hasher.update(b"c");
        assert_eq!(
            hasher.finalize_hex(),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }

    #[test]
    fn windows_file_hash_matches_vectors_and_chunk_boundaries() -> super::Result<()> {
        for (input, expected) in [
            (
                &b""[..],
                "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            ),
            (
                &b"abc"[..],
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            ),
        ] {
            let mut hash = super::FileSha256::new()?;
            hash.update(input)?;
            assert_eq!(hash.finalize_hex()?, expected);
        }
        let payload = vec![b'a'; 1_000_000];
        for chunk_size in [1, 63, 64, 65, 8192, 1_000_000] {
            let mut hash = super::FileSha256::new()?;
            for chunk in payload.chunks(chunk_size) {
                hash.update(chunk)?;
            }
            assert_eq!(
                hash.finalize_hex()?,
                "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0"
            );
        }
        Ok(())
    }

    #[test]
    fn installed_wsl_skips_only_the_unused_rootfs_archive() -> super::Result<()> {
        let root = crate::test_dir::test_tmp_root().join(format!(
            "agent-rocko-guardian-envelope-{}",
            super::now_ns()?
        ));
        std::fs::create_dir_all(&root)?;
        let files = super::ENVELOPE_PATHS
            .into_iter()
            .map(|relative_path| {
                let path = root.join(relative_path);
                if let Some(parent) = path.parent() {
                    std::fs::create_dir_all(parent)?;
                }
                std::fs::write(path, b"original")?;
                Ok(super::FileIdentity {
                    relative_path: relative_path.to_owned(),
                    bytes: 8,
                    sha256: hex_sha256(b"original"),
                })
            })
            .collect::<super::Result<Vec<_>>>()?;
        let active = super::ActiveState {
            build_id: "build-test".to_owned(),
            activated_at_ns: 1,
            health_host: "127.0.0.1".to_owned(),
            health_port: 10_190,
            health_timeout_ms: 1_000,
            max_restart_attempts: 1,
            files,
        };
        std::fs::write(root.join("linux/rootfs.tar.gz"), b"tampered")?;
        assert!(super::verify_runtime_envelope(&root, &active, false).is_err());
        super::verify_runtime_envelope(&root, &active, true)?;
        std::fs::write(root.join("linux/rootfs.tar.gz"), b"short")?;
        assert!(super::verify_runtime_envelope(&root, &active, true).is_err());
        std::fs::write(root.join("linux/rootfs.tar.gz"), b"tampered")?;
        std::fs::write(root.join("AgentRockoRuntime.exe"), b"tampered")?;
        assert!(super::verify_runtime_envelope(&root, &active, true).is_err());
        std::fs::remove_dir_all(root)?;
        Ok(())
    }

    #[test]
    #[ignore = "one explicit release-build performance comparison"]
    fn windows_file_hash_throughput() -> super::Result<()> {
        let chunk = vec![0xa5; 1024 * 1024];
        let started = std::time::Instant::now();
        let mut old = Sha256::new();
        for _ in 0..128 {
            old.update(&chunk);
        }
        let expected = old.finalize_hex();
        let software_ms = started.elapsed().as_millis();
        let started = std::time::Instant::now();
        let mut native = super::FileSha256::new()?;
        for _ in 0..128 {
            native.update(&chunk)?;
        }
        assert_eq!(native.finalize_hex()?, expected);
        println!(
            "bytes=134217728 software_ms={software_ms} windows_ms={}",
            started.elapsed().as_millis()
        );
        Ok(())
    }

    #[test]
    fn strict_identifiers_and_json_escaping_are_bounded() {
        assert!(validate_id("build-123/ok", "id").is_ok());
        assert!(validate_id("../escape", "id").is_err());
        assert!(validate_id("bad value", "id").is_err());
        assert_eq!(json_escape("a\"b\\c\n"), "a\\\"b\\\\c\\n");
    }

    #[test]
    fn compact_http_removes_only_whitespace_outside_strings() {
        assert_eq!(
            compact_http(b" { \"build_id\" : \"a b\" } "),
            b"{\"build_id\":\"a b\"}"
        );
    }

    #[test]
    fn health_payload_keeps_the_http_status_boundary_and_exact_build() {
        let payload = b"HTTP/1.1 200 OK\r\nContent-Length: 63\r\n\r\n{ \"build_id\": \"build-1\", \"instance_id\": \"instance-1\" }";
        assert!(health_payload_matches(payload, "build-1", None, Some("instance-1")));
        assert!(!health_payload_matches(payload, "build-2", None, Some("instance-1")));
        assert!(health_payload_matches(payload, "build-1", Some("linbox-Agent_Rocko_Tester"), Some("instance-1")));
        assert!(!health_payload_matches(payload, "build-1", None, Some("another-launch")));
        let isolated = b"HTTP/1.1 200 OK\r\n\r\n{\"build_id\":\"build-1\",\"instance_id\":\"instance-1\",\"copy_distro\":\"linbox-Agent_Rocko_Tester\"}";
        assert!(health_payload_matches(isolated, "build-1", Some("linbox-Agent_Rocko_Tester"), Some("instance-1")));
        assert!(!health_payload_matches(isolated, "build-1", Some("linbox-Agent_Rocko_Release"), Some("instance-1")));
        assert!(!health_payload_matches(
            b"HTTP/1.1 503 Service Unavailable\r\n\r\n{\"build_id\":\"build-1\",\"instance_id\":\"instance-1\"}",
            "build-1", None, Some("instance-1")
        ));
    }

    #[test]
    fn wsl_replacement_configuration_is_explicit_and_exact() -> super::Result<()> {
        let arguments = vec![
            "--guardian-bootstrap".to_owned(),
            "build-one".to_owned(),
            "--wsl-distro".to_owned(),
            AGENT_ROCKO_WSL_DISTRO.to_owned(),
        ];
        let parsed = parse_wsl_distro_argument(&arguments)?
            .ok_or_else(|| super::fail("test WSL distro was not configured"))?;
        assert_eq!(
            parsed,
            WslDistroConfig {
                distro_name: AGENT_ROCKO_WSL_DISTRO.to_owned()
            }
        );
        assert_eq!(parse_wsl_config(&wsl_config_content(&parsed))?, parsed);
        assert!(
            parse_wsl_distro_argument(&[
                "--guardian-bootstrap".to_owned(),
                "build-one".to_owned(),
                "--wsl-distro".to_owned(),
                "another-distro".to_owned(),
            ])
            .is_err()
        );
        assert!(parse_wsl_config(b"AGENT_ROCKO_GUARDIAN_WSL\t1\ndistro_name\tUbuntu\n").is_err());
        Ok(())
    }

    #[test]
    fn packaged_ar_editions_accept_only_bounded_owned_namespace() -> super::Result<()> {
        for name in ["linbox-Agent_Rocko", "linbox-Agent_Rocko_Tester"] {
            let payload = format!("AGENT_ROCKO_GUARDIAN_WSL\t1\ndistro_name\t{name}\n");
            let parsed = parse_wsl_config(payload.as_bytes())?;
            assert_eq!(parsed.distro_name, name);
        }
        for suffix in ["", "_bad", "../Ubuntu", "Tester;exit", "Tester\nUbuntu", "Tester ", &"x".repeat(49)] {
            assert!(!super::supported_wsl_distro(&format!("linbox-Agent_Rocko_{suffix}")));
        }
        assert!(!super::supported_wsl_distro("Ubuntu"));
        Ok(())
    }

    #[test]
    fn failed_wsl_probe_never_authorizes_distro_replacement() {
        assert!(super::parse_wsl_build_identity(false, b"").is_err());
        assert!(super::parse_wsl_build_identity(false, b"build-current\n").is_err());
    }

    #[test]
    fn successful_wsl_probe_distinguishes_absence_from_valid_identity() -> super::Result<()> {
        assert_eq!(super::parse_wsl_build_identity(true, b"")?, None);
        assert_eq!(
            super::parse_wsl_build_identity(true, b"build-current\n")?,
            Some("build-current".to_owned())
        );
        assert!(super::parse_wsl_build_identity(true, b"invalid identity").is_err());
        assert!(super::parse_wsl_build_identity(true, b"\n\n").is_err());
        assert!(super::parse_wsl_build_identity(true, &[0xff]).is_err());
        assert!(super::parse_wsl_build_identity(true, &[b'a'; 258]).is_err());
        Ok(())
    }
}
