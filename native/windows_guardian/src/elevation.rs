//! The Windows permission prompt for the portable disks (P3, baby step 7).
//!
//! The guardian asks Windows itself, owned by its own window brought to the
//! front, so the prompt is not left behind other windows. It waits as long as
//! the prompt stays open: there is no time limit on the user. Every refusal or
//! failure asks the user "Retry" or "Cancel" and waits for the answer, so a
//! start with nobody at the PC ends with a plain reason on screen, never a
//! silent exit. The elevated program is the same fixed helper the unelevated
//! one started before (`manage_model_storage.ps1 -Action Attach`), which does
//! its own work when it runs elevated; only who asks Windows changed. A helper
//! still working after its limit is kept: Retry waits for that same helper, and
//! Windows is asked again only once it has ended. Never two helpers at once.
use super::{Handle, Path, Result, append_event, cancelled, fail, managed_child, startup_status::{self, Status}};
use std::ffi::{OsStr, c_void};
use std::os::windows::ffi::OsStrExt;
use std::os::windows::process::CommandExt;
use std::ptr;
use std::time::{Duration, Instant};

const EVENT: &str = "guardian.model-storage.elevation";
/// The elevated helper's own work (a mount) keeps the limit the old wait had.
const WORK_LIMIT: Duration = Duration::from_mins(5);

/// What one request for permission came to.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Asked {
    /// Permission was given and the helper ended with this exit code.
    Ran(u32),
    /// The prompt was refused or closed (Windows error 1223).
    Cancelled,
    /// Windows could not show the prompt; the Windows error code.
    Failed(u32),
    /// Permission was given, but the helper did not end within its limit; it is
    /// still running, and the next `ask` waits for it instead of asking Windows.
    Unfinished,
}

pub trait Elevator {
    /// Brings the asking window to the front; true when Windows allowed it.
    fn front(&mut self) -> bool;
    fn ask(&mut self) -> Asked;
    fn finished_successfully(&mut self) -> bool { false }
}

pub trait Chooser {
    /// Shows why and returns true when the user chose to ask again.
    fn again(&mut self, why: &str) -> bool;
}

/// Asks until the helper succeeds or the user closes Agent Rocko. One row per
/// request, per answer and per choice; rows never stop the attach.
pub fn attach_with(state_root: &Path, disk: &str, elevator: &mut dyn Elevator, chooser: &mut dyn Chooser) -> Result<()> {
    let mut round = 1_u32;
    loop {
        let in_front = elevator.front();
        let _ = append_event(state_root, EVENT, "requested", &[("disk", disk.to_owned()),
            ("round", round.to_string()), ("in_front", if in_front { "yes" } else { "no" }.to_owned())]);
        let (outcome, code, why) = match elevator.ask() {
            Asked::Ran(0) => {
                let _ = append_event(state_root, EVENT, "answered", &[("disk", disk.to_owned()),
                    ("round", round.to_string()), ("exit_code", "0".to_owned())]);
                return Ok(());
            }
            Asked::Ran(code) => ("answered", code,
                format!("Windows permission was given, but connecting the {disk} disk ended with error {code}.")),
            Asked::Cancelled => ("cancelled", 1223,
                format!("Windows permission to connect the {disk} disk was not given: the prompt was refused or closed.")),
            Asked::Failed(code) => ("failed", code,
                format!("Windows could not show its permission prompt for the {disk} disk (error {code}).")),
            Asked::Unfinished => ("unfinished", 0,
                format!("Connecting the {disk} disk did not finish within 5 minutes; it is still working.")),
        };
        let _ = append_event(state_root, EVENT, outcome, &[("disk", disk.to_owned()),
            ("round", round.to_string()), ("code", code.to_string())]);
        let retry = if outcome == "unfinished" { "Retry waits for it again" } else { "Retry asks Windows again" };
        let again = chooser.again(&format!("{why}\n\n{retry}. Cancel closes Agent Rocko; nothing was removed."));
        if outcome == "unfinished" && elevator.finished_successfully() {
            let _ = append_event(state_root, EVENT, "answered", &[("disk", disk.to_owned()),
                ("round", round.to_string()), ("exit_code", "0".to_owned())]);
            return Ok(());
        }
        if !again {
            let _ = append_event(state_root, EVENT, "closed", &[("disk", disk.to_owned()), ("round", round.to_string())]);
            let message = format!("{why} Agent Rocko was closed at the user's choice; start it again to retry.");
            if outcome == "unfinished" {
                return Err(super::GuardianError(message, super::ErrorKind::Unconfirmed));
            }
            return Err(cancelled(message));
        }
        round += 1;
        let _ = append_event(state_root, EVENT, "asked-again", &[("disk", disk.to_owned()), ("round", round.to_string())]);
    }
}

/// Attaches one or both portable disks with the user's permission.
/// `runtime_only` attaches the runtime disk alone, as `-RuntimeOnly` did.
pub fn attach(root: &Path, runtime_only: bool, feedback: Option<&Status>) -> Result<()> {
    // GC P4, approve once: only when the person turned it on; otherwise nothing of it runs and Windows is asked.
    if super::approve_once::attached_without_asking(root, feedback, &mut super::windows_seam::Real) {
        return Ok(());
    }
    if super::LAUNCH.load(std::sync::atomic::Ordering::Relaxed) == super::LAUNCH_AUTO_CHILD {
        return Err(cancelled("Open Agent Rocko yourself to give Windows permission to connect storage."));
    }
    let helper = root.join("packaging/windows/manage_model_storage.ps1");
    managed_child(root, &helper)?;
    let mut parameters = format!(
        "-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File {} -Action Attach -InstallRoot {} -ExpectedUserSid {}",
        quote(&helper.to_string_lossy()), quote(&root.to_string_lossy()), user_sid()?);
    if runtime_only {
        parameters.push_str(" -RuntimeOnly");
    }
    let system = std::env::var_os("SystemRoot").map_or_else(|| "C:\\Windows".into(), std::path::PathBuf::from);
    let program = system.join("System32/WindowsPowerShell/v1.0/powershell.exe");
    // A restart after ready has no window left: the prompt gets one of its own.
    let own = if feedback.is_none() { Status::show("Agent Rocko", "Connecting storage") } else { None };
    let mut elevator = Windows {
        status: feedback.or(own.as_ref()),
        program: wide(program.as_os_str()),
        parameters: wide(OsStr::new(&parameters)),
        running: None, preparation: None,
    };
    attach_with(&root.join("guardian-state"), if runtime_only { "runtime" } else { "model" },
        &mut elevator, &mut Ask)
}

pub fn prepare(root: &Path, first: bool, feedback: Option<&Status>) -> Result<Option<i32>> {
    let task = if first { "prepare-first" } else { "prepare" };
    let (id, job) = super::runtime_job::RuntimeJob::for_approval(super::now_ns()?)?;
    let parameters = format!("--guardian-approval {id} --guardian-disk-work {task} {}", user_sid()?);
    let mut request = Windows { status: feedback, program: wide(std::env::current_exe()?.as_os_str()),
        parameters: wide(OsStr::new(&parameters)), running: None, preparation: Some((root, job)) };
    request.front();
    match request.ask() {
        Asked::Ran(code) => Ok(i32::try_from(code).ok()),
        Asked::Cancelled => Err(fail("Windows permission was declined. Reopen Agent Rocko to prepare the model disk.")),
        Asked::Unfinished | Asked::Failed(1460) => Err(super::GuardianError(
            "Storage preparation stopped. Restart Windows and open Agent Rocko again. Keep the model disk and its recovery files in place.".into(),
            super::ErrorKind::Unconfirmed)),
        Asked::Failed(_) => Err(fail("Windows could not prepare the model disk. See guardian-state/model-storage.log.")),
    }
}

/// Runs inside the approval job, under the same elevated account. Only the
/// original fixed helper and its four original argument combinations are allowed.
pub fn disk_work(root: &Path, action: &str, sid: &str) -> Result<u8> {
    if user_sid()? != sid || unsafe { IsUserAnAdmin() } == 0 {
        return Err(fail("Storage permission must come from the same Windows account"));
    }
    let script = root.join("packaging/windows/manage_model_storage.ps1");
    managed_child(root, &script)?;
    let ps = super::windows_seam::system_folder().ok_or_else(|| fail("Cannot find Windows PowerShell"))?
        .join("WindowsPowerShell/v1.0/powershell.exe");
    let mut command = std::process::Command::new(ps);
    command.args(["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File"]).arg(script)
        .arg("-InstallRoot").arg(root).arg("-ExpectedUserSid").arg(sid).arg("-Action");
    match action {
        "prepare-first" => { command.args(["Prepare", "-ApproveOnce", "-GuardianPath"]).arg(std::env::current_exe()?); }
        "prepare" => { command.arg("Prepare"); }
        _ => return Err(fail("Unknown storage operation")),
    }
    // The asking guardian monitors and owns this entire job, including this wait.
    let code = command.creation_flags(0x0800_0000).stdin(std::process::Stdio::null()).status()?.code();
    Ok(code.and_then(|code| u8::try_from(code).ok()).unwrap_or(1))
}

/// One Windows prompt for `program` with `parameters` and no Retry (GC's options: the person may simply turn the
/// option on again). See `once_with` for a program still working after its limit.
pub fn ask_once(program: &Path, parameters: &str) -> Asked {
    let mut elevator = Windows {
        status: None,
        program: wide(program.as_os_str()),
        parameters: wide(OsStr::new(parameters)),
        running: None, preparation: None,
    };
    once_with(&mut elevator)
}

/// How many more times `once_with` waits for a helper still working after its limit.
const MORE_WAITS: usize = 3;

/// One prompt. A helper still working after its limit is waited for again, the same helper (never a second prompt),
/// up to `MORE_WAITS` more times; still working then counts as failed (Windows' timeout error, 1460).
fn once_with(elevator: &mut dyn Elevator) -> Asked {
    let mut asked = elevator.ask();
    for _ in 0..MORE_WAITS {
        if asked != Asked::Unfinished {
            return asked;
        }
        asked = elevator.ask();
    }
    if asked == Asked::Unfinished { Asked::Failed(1460) } else { asked }
}

struct Ask;

impl Chooser for Ask {
    fn again(&mut self, why: &str) -> bool {
        startup_status::ask_again(why)
    }
}

struct Windows<'a> {
    preparation: Option<(&'a Path, super::runtime_job::RuntimeJob)>,
    status: Option<&'a Status>,
    program: Vec<u16>,
    parameters: Vec<u16>,
    /// The elevated helper still working after its limit; closed once, when it ends or on drop.
    running: Option<Handle>,
}

impl Windows<'_> {
    fn close(&mut self) {
        if let Some(process) = self.running.take() {
            // SAFETY: the handle is ours (NOCLOSEPROCESS) and taken out before it is closed once.
            unsafe { CloseHandle(process) };
        }
    }
}

impl Drop for Windows<'_> {
    fn drop(&mut self) {
        self.close();
    }
}

/// How one wait for the helper ended.
#[derive(Debug, PartialEq, Eq)]
enum Waited {
    Ended(u32),
    Running,
    Failed(u32),
}

/// Waits up to `limit` for a process; never closes its handle. Errors are read
/// before the caller closes anything.
fn wait(process: Handle, limit: Duration) -> Waited {
    let started = Instant::now();
    // SAFETY: the caller owns `process` and keeps it open for this call.
    unsafe {
        loop {
            match WaitForSingleObject(process, 200) {
                0 => break,
                0x102 if started.elapsed() < limit => {}
                0x102 => return Waited::Running,
                _ => return Waited::Failed(GetLastError()),
            }
        }
        let mut code = 0_u32;
        if GetExitCodeProcess(process, &raw mut code) == 0 { Waited::Failed(GetLastError()) } else { Waited::Ended(code) }
    }
}

#[repr(C)]
struct ShellExecuteInfo {
    size: u32,
    mask: u32,
    window: Handle,
    verb: *const u16,
    file: *const u16,
    parameters: *const u16,
    directory: *const u16,
    show: i32,
    instance: Handle,
    id_list: *mut c_void,
    class: *const u16,
    class_key: Handle,
    hot_key: u32,
    icon: Handle,
    process: Handle,
}

#[link(name = "shell32")]
unsafe extern "system" {
    fn IsUserAnAdmin() -> i32;
    fn ShellExecuteExW(info: *mut ShellExecuteInfo) -> i32;
}

#[link(name = "ole32")]
unsafe extern "system" {
    fn CoInitializeEx(reserved: *mut c_void, flags: u32) -> i32;
    fn CoUninitialize();
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetLastError() -> u32;
    fn CloseHandle(handle: Handle) -> i32;
    fn WaitForSingleObject(handle: Handle, milliseconds: u32) -> u32;
    fn GetExitCodeProcess(process: Handle, code: *mut u32) -> i32;
    fn GetCurrentProcess() -> Handle;
    fn LocalFree(memory: *mut c_void) -> *mut c_void;
}

#[link(name = "advapi32")]
unsafe extern "system" {
    fn OpenProcessToken(process: Handle, access: u32, token: *mut Handle) -> i32;
    fn GetTokenInformation(token: Handle, class: u32, information: *mut c_void, length: u32, returned: *mut u32) -> i32;
    fn ConvertSidToStringSidW(sid: *mut c_void, text: *mut *mut u16) -> i32;
}

impl Elevator for Windows<'_> {
    fn finished_successfully(&mut self) -> bool {
        self.running.is_some_and(|process| matches!(wait(process, Duration::ZERO), Waited::Ended(0)))
    }

    fn front(&mut self) -> bool {
        self.status.is_some_and(Status::to_front)
    }

    fn ask(&mut self) -> Asked {
        if let Some(process) = self.running {
            // The helper from the last round is still working: wait for it, never start a second.
            if let Some(status) = self.status {
                status.update("Connecting storage");
            }
            return self.finish(process);
        }
        if let Some(status) = self.status {
            status.update("Waiting for Windows permission. Look for the shield on the taskbar");
        }
        let verb = wide(OsStr::new("runas"));
        let mut info = ShellExecuteInfo {
            size: u32::try_from(size_of::<ShellExecuteInfo>()).unwrap_or(0),
            mask: 0x40 | 0x100 | 0x400, // NOCLOSEPROCESS | NOASYNC | FLAG_NO_UI
            window: self.status.map_or(ptr::null_mut(), |status| status.handle() as Handle),
            verb: verb.as_ptr(),
            file: self.program.as_ptr(),
            parameters: self.parameters.as_ptr(),
            directory: ptr::null(),
            show: 0,
            instance: ptr::null_mut(),
            id_list: ptr::null_mut(),
            class: ptr::null(),
            class_key: ptr::null_mut(),
            hot_key: 0,
            icon: ptr::null_mut(),
            process: ptr::null_mut(),
        };
        // SAFETY: every pointer in `info` outlives the call; COM is paired on this thread.
        let (asked, error) = unsafe {
            let com = CoInitializeEx(ptr::null_mut(), 0x2 | 0x4); // APARTMENTTHREADED | DISABLE_OLE1DDE
            let asked = ShellExecuteExW(&raw mut info);
            let error = if asked == 0 { GetLastError() } else { 0 };
            if com >= 0 {
                CoUninitialize();
            }
            (asked, error)
        };
        if asked == 0 {
            return if error == 1223 { Asked::Cancelled } else { Asked::Failed(error) };
        }
        if info.process.is_null() {
            return Asked::Failed(0);
        }
        if let Some(status) = self.status {
            status.update("Connecting storage");
        }
        self.running = Some(info.process);
        self.finish(info.process)
    }
}

impl Windows<'_> {
    /// Waits for the helper in `running`; an ended one is closed, a working one kept.
    fn finish(&mut self, process: Handle) -> Asked {
        if let Some((root, job)) = &self.preparation {
            let paths = ["guardian-state/model-storage.log", "storage/models.vhdx", "storage/models.pending.json"].map(|p| root.join(p));
            let samples = super::helper::Samples::new(paths.to_vec());
            let mut progress = super::startup_progress::Progress::new(Instant::now(), super::helper::WORK);
            loop {
                match wait(process, Duration::from_secs(1)) {
                    Waited::Ended(code) => return Asked::Ran(code),
                    Waited::Failed(code) => return Asked::Failed(code),
                    Waited::Running => {}
                }
                let now = Instant::now();
                samples.observe(&mut progress, now);
                if let Some(reason) = progress.expired(now) {
                    let keep = super::helper::keep_waiting("Preparing the model disk", progress.quiet_for(now), reason,
                        true, &mut super::windows_seam::Real);
                    if let Waited::Ended(code) = wait(process, Duration::ZERO) { return Asked::Ran(code); }
                    if !keep || progress.expired(Instant::now()) == Some("ceiling") {
                        if job.retire().is_err() { return Asked::Failed(1460); }
                        if let Waited::Ended(code @ (0 | 2 | 3)) = wait(process, Duration::ZERO) { return Asked::Ran(code); }
                        return Asked::Unfinished;
                    }
                    progress.renew_quiet(Instant::now());
                }
            }
        }
        match wait(process, WORK_LIMIT) {
            Waited::Running => Asked::Unfinished,
            Waited::Ended(code) => {
                self.close();
                Asked::Ran(code)
            }
            Waited::Failed(error) => {
                self.close();
                Asked::Failed(error)
            }
        }
    }
}

fn wide(text: &OsStr) -> Vec<u16> {
    text.encode_wide().chain(Some(0)).collect()
}

/// One argument quoted for the Windows command line (`CommandLineToArgvW` rules).
pub fn quote(argument: &str) -> String {
    let mut quoted = String::from("\"");
    let mut slashes = 0_usize;
    for character in argument.chars() {
        match character {
            '\\' => slashes += 1,
            '"' => {
                quoted.push_str(&"\\".repeat(slashes * 2 + 1));
                quoted.push('"');
                slashes = 0;
            }
            _ => {
                quoted.push_str(&"\\".repeat(slashes));
                quoted.push(character);
                slashes = 0;
            }
        }
    }
    quoted.push_str(&"\\".repeat(slashes * 2));
    quoted.push('"');
    quoted
}

/// This Windows user's SID, as the helper checks it after elevation.
pub fn user_sid() -> Result<String> {
    let unreadable = || fail("Cannot read this Windows user's identity; no disk was attached");
    // SAFETY: the token and the SID text are owned here and released once; the
    // buffer is 8-byte aligned and its first field is the SID pointer (`TOKEN_USER`).
    let sid = unsafe {
        let mut token = ptr::null_mut();
        if OpenProcessToken(GetCurrentProcess(), 0x0008, &raw mut token) == 0 {
            return Err(unreadable());
        }
        let mut buffer = [0_u64; 64];
        let mut returned = 0_u32;
        let read = GetTokenInformation(token, 1, buffer.as_mut_ptr().cast(), 512, &raw mut returned);
        CloseHandle(token);
        if read == 0 {
            return Err(unreadable());
        }
        let mut text = ptr::null_mut();
        if ConvertSidToStringSidW(*buffer.as_ptr().cast::<*mut c_void>(), &raw mut text) == 0 || text.is_null() {
            return Err(unreadable());
        }
        let mut length = 0;
        while length < 256 && *text.add(length) != 0 {
            length += 1;
        }
        let value = String::from_utf16_lossy(std::slice::from_raw_parts(text, length));
        LocalFree(text.cast());
        value
    };
    if !sid.starts_with("S-1-") || !sid.bytes().all(|byte| byte.is_ascii_alphanumeric() || byte == b'-') {
        return Err(unreadable());
    }
    Ok(sid)
}

#[cfg(test)]
mod tests {
    use super::{Asked, Chooser, Elevator, Waited, attach_with, once_with, quote, user_sid, wait};
    use std::path::PathBuf;

    struct Script { answers: Vec<Asked>, asked: usize }
    impl Elevator for Script {
        fn front(&mut self) -> bool { true }
        fn ask(&mut self) -> Asked {
            self.asked += 1;
            self.answers.remove(0)
        }
    }
    struct Choices { again: Vec<bool>, shown: Vec<String> }
    impl Chooser for Choices {
        fn again(&mut self, why: &str) -> bool {
            self.shown.push(why.to_owned());
            self.again.remove(0)
        }
    }

    fn state() -> super::Result<PathBuf> {
        let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("target").join(format!(
            "elevation-{}-{}", std::process::id(), super::super::now_ns()?));
        std::fs::create_dir_all(&path)?;
        Ok(path)
    }

    fn rows(state: &std::path::Path) -> String {
        std::fs::read_to_string(state.join("operations.jsonl")).unwrap_or_default()
    }

    #[test]
    fn a_refused_prompt_is_asked_again_and_a_later_yes_attaches() -> super::Result<()> {
        let state = state()?;
        let mut elevator = Script { answers: vec![Asked::Cancelled, Asked::Failed(5), Asked::Ran(0)], asked: 0 };
        let mut choices = Choices { again: vec![true, true], shown: Vec::new() };
        attach_with(&state, "model", &mut elevator, &mut choices)?;
        assert_eq!(elevator.asked, 3);
        assert!(choices.shown[0].contains("was not given") && choices.shown[1].contains("error 5"), "{:?}", choices.shown);
        let log = rows(&state);
        for (outcome, count) in [("requested", 3), ("cancelled", 1), ("failed", 1), ("asked-again", 2), ("answered", 1)] {
            assert_eq!(log.matches(&format!("\"outcome\":\"{outcome}\"")).count(), count, "{outcome}: {log}");
        }
        assert!(log.contains("\"round\":\"3\"") && log.contains("\"in_front\":\"yes\""), "{log}");
        Ok(())
    }

    #[test]
    fn closing_after_a_refusal_ends_with_the_plain_reason_and_one_closed_row() -> super::Result<()> {
        for (answer, words) in [(Asked::Cancelled, "was not given"), (Asked::Ran(3), "ended with error 3"),
            (Asked::Unfinished, "did not finish within 5 minutes")] {
            let state = state()?;
            let mut elevator = Script { answers: vec![answer], asked: 0 };
            let mut choices = Choices { again: vec![false], shown: Vec::new() };
            let error = attach_with(&state, "runtime", &mut elevator, &mut choices)
                .err().map(|error| error.to_string()).unwrap_or_default();
            assert!(error.contains(words) && error.contains("runtime disk") && error.contains("start it again"), "{error}");
            assert!(choices.shown[0].contains("Cancel closes Agent Rocko"), "{:?}", choices.shown);
            let log = rows(&state);
            assert_eq!(log.matches("\"outcome\":\"closed\"").count(), 1, "{log}");
            assert!(!log.contains("asked-again"), "{log}");
        }
        Ok(())
    }

    #[test]
    fn closing_while_helper_is_still_working_returns_unconfirmed() -> super::Result<()> {
        let state1 = state()?;
        let mut elevator = Script { answers: vec![Asked::Unfinished], asked: 0 };
        let mut choices = Choices { again: vec![false], shown: Vec::new() };
        let Err(error) = attach_with(&state1, "model", &mut elevator, &mut choices) else {
            return Err(super::fail("expected unconfirmed error"));
        };
        assert_eq!(error.1, super::super::ErrorKind::Unconfirmed);

        let state2 = state()?;
        let mut elevator2 = Script { answers: vec![Asked::Cancelled], asked: 0 };
        let mut choices2 = Choices { again: vec![false], shown: Vec::new() };
        let Err(error2) = attach_with(&state2, "model", &mut elevator2, &mut choices2) else {
            return Err(super::fail("expected cancelled error"));
        };
        assert_eq!(error2.1, super::super::ErrorKind::Cancelled);
        Ok(())
    }

    #[test]
    fn an_unfinished_helper_is_waited_for_again_not_asked_again() -> super::Result<()> {
        let state = state()?;
        let mut elevator = Script { answers: vec![Asked::Unfinished, Asked::Ran(0)], asked: 0 };
        let mut choices = Choices { again: vec![true], shown: Vec::new() };
        attach_with(&state, "model", &mut elevator, &mut choices)?;
        assert!(choices.shown[0].contains("still working") && choices.shown[0].contains("Retry waits for it again"),
            "{:?}", choices.shown);
        Ok(())
    }

    #[test]
    fn gc_one_prompt_waits_again_for_a_working_helper_three_times_then_fails() {
        // Windows' ask() waits for the same helper when one is still running: one prompt, never a second.
        let mut elevator = Script { answers: vec![Asked::Unfinished, Asked::Unfinished, Asked::Ran(0)], asked: 0 };
        assert_eq!(once_with(&mut elevator), Asked::Ran(0));
        assert_eq!(elevator.asked, 3);
        let mut elevator = Script { answers: vec![Asked::Unfinished; 4], asked: 0 };
        assert_eq!(once_with(&mut elevator), Asked::Failed(1460));
        assert_eq!(elevator.asked, 4);
        for answer in [Asked::Cancelled, Asked::Failed(5), Asked::Ran(2)] {
            let mut elevator = Script { answers: vec![answer], asked: 0 };
            assert_eq!(once_with(&mut elevator), answer);
            assert_eq!(elevator.asked, 1);
        }
    }

    #[test]
    fn a_wait_past_its_limit_keeps_the_process_and_a_later_wait_reads_its_exit_code() -> super::Result<()> {
        use std::os::windows::io::AsRawHandle;
        let mut child = std::process::Command::new("cmd")
            .args(["/d", "/c", "ping -n 3 127.0.0.1 >nul & exit 3"]).spawn()?;
        let process = child.as_raw_handle().cast();
        assert_eq!(wait(process, std::time::Duration::from_millis(100)), Waited::Running);
        assert_eq!(wait(process, std::time::Duration::from_secs(30)), Waited::Ended(3));
        child.wait()?;
        Ok(())
    }

    #[test]
    fn arguments_survive_the_windows_command_line() {
        assert_eq!(quote(r"E:\Agent Rocko"), r#""E:\Agent Rocko""#);
        assert_eq!(quote(r"E:\"), r#""E:\\""#);
        assert_eq!(quote(r#"a\"b"#), r#""a\\\"b""#);
        assert_eq!(quote(""), r#""""#);
    }

    #[test]
    fn this_users_sid_is_read_from_the_process_token() -> super::Result<()> {
        let sid = user_sid()?;
        assert!(sid.starts_with("S-1-5-"), "{sid}");
        Ok(())
    }
}
