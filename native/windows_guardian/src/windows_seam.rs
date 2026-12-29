//! The one seam between GC's options and Windows (baby step 7, build GC).
//!
//! Every Windows call P4 (approve once), P5 (start with Windows), the `--auto` loop and the error box make goes
//! through `Seam`, so tests run them against a stand-in and nothing in Windows is created, changed or run. `Real`
//! is the only implementation that touches Windows. Paths come from Windows itself (the System32 folder and the
//! Program Files known folder), never from the environment, which the user can change.
#[path = "helper_wait.rs"]
pub mod helper;
use super::elevation::{self, Asked};
use super::startup_status;
use std::ffi::{OsStr, OsString, c_void};
use std::os::windows::process::CommandExt;
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::ptr;
use std::time::Duration;

/// The per-user startup list Windows reads at sign-in, and the Startup tab's on/off record for it.
const RUN_KEY: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
const STARTUP_APPROVED_KEY: &str = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run";

pub trait Seam {
    fn wsl_service_key(&mut self, name: &str) -> i32;
    fn packaged_wsl_file(&mut self) -> Option<bool>;
    /// On a virtualization-capable CPU: (hypervisor present, firmware virtualization enabled).
    fn virtualization_flags(&mut self) -> Option<(bool, bool)>;
    fn launcher(&mut self) -> Option<bool>;
    fn registration(&mut self, name: &str) -> Option<PathBuf>;
    fn deep_wsl(&mut self) -> (Option<i32>, String);
    fn fixed_browser_folder(&mut self) -> bool;
    fn webview_policy(&mut self, machine: bool, view: u32) -> i32;
    fn version(&mut self, machine: bool, product: &str) -> Option<String>;
    fn wait_choice(&mut self, text: &str) -> bool { self.yes_no(text) }
    /// Runs System32's `schtasks.exe`; its exit code and standard output, or None when it could not run.
    fn schtasks(&mut self, arguments: &[&OsStr]) -> Option<(i32, Vec<u8>)>;
    /// The data of this user's startup value `name`, when there is one.
    fn run_value(&mut self, name: &str) -> Option<String>;
    fn set_run_value(&mut self, name: &str, data: &str) -> bool;
    /// True when the value is gone afterwards (also when it was never there).
    fn delete_run_value(&mut self, name: &str) -> bool;
    /// True when Task Manager's Startup tab has the startup value `name` turned off.
    fn startup_turned_off(&mut self, name: &str) -> bool;
    /// Runs this guardian elevated with `parameters`: one Windows prompt, then waits for it to end.
    fn elevate(&mut self, parameters: &str) -> Asked;
    /// A Yes/No question in front of other windows; waits for the user. True on Yes.
    fn yes_no(&mut self, text: &str) -> bool;
    /// A plain box the user closes with OK; waits for the user.
    fn tell(&mut self, text: &str);
    /// Program Files, from Windows' known-folder record.
    fn program_files(&mut self) -> Option<PathBuf>;
    /// Creates the folder `path` that only administrators can change: SYSTEM and Administrators full control,
    /// `user_sid` read and run, nothing inherited from above.
    fn admin_folder(&mut self, path: &Path, user_sid: &str) -> bool;
    /// This Windows user: the SID and the account name (`COMPUTER\name`).
    fn user(&mut self) -> Option<(String, String)>;
    /// Runs this guardian again with `arguments` and waits for its exit code.
    fn child(&mut self, arguments: &[&str]) -> Option<i32>;
    fn sleep(&mut self, duration: Duration);
    fn now_ns(&mut self) -> u128;
}

pub struct Real;

type Key = *mut c_void;
const HKEY_CURRENT_USER: usize = 0x8000_0001;

#[link(name = "advapi32")]
unsafe extern "system" {
    fn RegGetValueW(key: Key, subkey: *const u16, value: *const u16, flags: u32, kind: *mut u32, data: *mut c_void,
        bytes: *mut u32) -> i32;
    fn RegSetKeyValueW(key: Key, subkey: *const u16, value: *const u16, kind: u32, data: *const c_void,
        bytes: u32) -> i32;
    fn RegDeleteKeyValueW(key: Key, subkey: *const u16, value: *const u16) -> i32;
    fn ConvertStringSecurityDescriptorToSecurityDescriptorW(text: *const u16, revision: u32,
        descriptor: *mut *mut c_void, bytes: *mut u32) -> i32;
    fn ConvertStringSidToSidW(text: *const u16, sid: *mut *mut c_void) -> i32;
    fn LookupAccountSidW(system: *const u16, sid: *mut c_void, name: *mut u16, name_len: *mut u32,
        domain: *mut u16, domain_len: *mut u32, kind: *mut u32) -> i32;
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn CreateDirectoryW(path: *const u16, attributes: *const SecurityAttributes) -> i32;
    fn LocalFree(memory: *mut c_void) -> *mut c_void;
    #[cfg(target_arch = "x86_64")]
    fn IsProcessorFeaturePresent(feature: u32) -> i32;
    fn GetSystemDirectoryW(buffer: *mut u16, size: u32) -> u32;
}

#[link(name = "shell32")]
unsafe extern "system" {
    fn SHGetKnownFolderPath(id: *const Guid, flags: u32, token: *mut c_void, path: *mut *mut u16) -> i32;
}

#[link(name = "ole32")]
unsafe extern "system" {
    fn CoTaskMemFree(memory: *mut c_void);
}

#[repr(C)]
struct SecurityAttributes {
    length: u32,
    descriptor: *mut c_void,
    inherit: i32,
}

#[repr(C)]
struct Guid(u32, u16, u16, [u8; 8]);

/// `FOLDERID_ProgramFiles` {905E63B6-C1BF-494E-B29C-65B732D3D21A}.
static PROGRAM_FILES: Guid = Guid(0x905e_63b6, 0xc1bf, 0x494e, [0xb2, 0x9c, 0x65, 0xb7, 0x32, 0xd3, 0xd2, 0x1a]);

fn wide(text: &OsStr) -> Vec<u16> {
    text.encode_wide().chain(Some(0)).collect()
}

const fn key() -> Key {
    ptr::without_provenance_mut(HKEY_CURRENT_USER)
}

/// The System32 folder, from Windows.
pub fn system_folder() -> Option<PathBuf> {
    let mut buffer = [0_u16; 520];
    // SAFETY: the buffer is writable for its full length, which is passed.
    let length = unsafe { GetSystemDirectoryW(buffer.as_mut_ptr(), 520) } as usize;
    (length > 0 && length < 520).then(|| PathBuf::from(OsString::from_wide(&buffer[..length])))
}

/// System32's `wsl.exe`, resolved from Windows rather than PATH or environment variables.
pub fn system_wsl() -> Option<PathBuf> {
    system_folder().map(|dir| dir.join("wsl.exe"))
}

/// System32's Windows PowerShell, resolved from Windows rather than PATH or environment variables.
pub fn system_powershell() -> Option<PathBuf> {
    system_folder().map(|dir| dir.join("WindowsPowerShell/v1.0/powershell.exe"))
}

/// One registry string value of this user, read through Windows' own type check.
fn read_value(subkey: &str, name: &str, kind: u32) -> Option<Vec<u8>> {
    let (subkey, name) = (wide(OsStr::new(subkey)), wide(OsStr::new(name)));
    let mut buffer = vec![0_u8; 4096];
    let mut bytes = 4096_u32;
    // SAFETY: names are NUL-terminated; the buffer is writable for `bytes`, which Windows updates.
    let status = unsafe { RegGetValueW(key(), subkey.as_ptr(), name.as_ptr(), kind, ptr::null_mut(),
        buffer.as_mut_ptr().cast(), &raw mut bytes) };
    if status != 0 {
        return None;
    }
    buffer.truncate(bytes as usize);
    Some(buffer)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Prerequisite { Wsl, WslAndVirtualization, Launcher, Platform, Feature, Virtualization, Kernel, WebView }

macro_rules! install_wsl_notice {
    ($firmware:literal) => { concat!("WSL is not installed. Open Start, search for PowerShell, choose Run as administrator, and enter wsl --install. ",
        "If Windows does not recognize the command, install Windows updates and try again. ", $firmware,
        "Restart Windows and open Agent Rocko again.") };
}

impl Prerequisite {
    pub const fn message(self) -> &'static str {
        match self {
            Self::Wsl => install_wsl_notice!(""),
            Self::WslAndVirtualization => install_wsl_notice!("Virtualization is also off. In your PC's UEFI settings, turn on Intel Virtualization Technology or AMD SVM. "),
            Self::Launcher => "Windows cannot find the WSL command. Install available Windows updates, restart Windows, and open Agent Rocko again.",
            Self::Platform => "WSL 2 needs Virtual Machine Platform. Open Start, search for Turn Windows features on or off, select Virtual Machine Platform, click OK, then restart Windows.",
            Self::Feature => "The Windows Subsystem for Linux feature is off. Open Start, search for Turn Windows features on or off, select Windows Subsystem for Linux, click OK, then restart Windows.",
            Self::Virtualization => "WSL 2 needs virtualization. In your PC's UEFI settings, turn on Intel Virtualization Technology or AMD SVM, save, then restart Windows. Your PC maker can show you where to find it.",
            Self::Kernel => "The Linux kernel for WSL 2 needs an update. Open Start, search for PowerShell, choose Run as administrator, run wsl --update, then restart Windows.",
            Self::WebView => "Agent Rocko needs Microsoft Edge WebView2 Runtime to open its window. Download and run the Evergreen Bootstrapper from https://developer.microsoft.com/microsoft-edge/webview2/ and reopen Agent Rocko.",
        }
    }
}

const EVERGREEN: &str = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
const CHANNELS: [&str; 4] = [EVERGREEN, "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",
    "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}", "{65C35B14-6C1D-4122-AC46-7148CC9D6497}"];

pub fn missing_webview(seam: &mut dyn Seam) -> Option<bool> {
    if seam.fixed_browser_folder() { return None; }
    for machine in [true, false] {
        for view in [0x100, 0x200] {
            // A policy may be app-ID-specific or use a wildcard. Let the loader
            // resolve any policy, including a key this account cannot inspect.
            if !matches!(seam.webview_policy(machine, view), 2 | 3) { return None; }
        }
    }
    for channel in CHANNELS {
        for machine in [true, false] {
            if version_present(&seam.version(machine, channel)?)? { return Some(false); }
        }
    }
    Some(true)
}

// Microsoft's installer tests LxssManager for the inbox optional component.
fn wsl_installed(seam: &mut dyn Seam) -> Option<bool> {
    for name in ["WslService", "LxssManager"] {
        match seam.wsl_service_key(name) {
            0 => return Some(true),
            2 | 3 => {}
            _ => return None,
        }
    }
    seam.packaged_wsl_file()
}

fn wsl_problem(root: &Path, name: &str, seam: &mut dyn Seam) -> Option<Prerequisite> {
    if !wsl_installed(seam)? {
        return Some(if seam.virtualization_flags() == Some((false, false)) {
            Prerequisite::WslAndVirtualization
        } else { Prerequisite::Wsl });
    }
    match seam.launcher() {
        Some(false) => return Some(Prerequisite::Launcher),
        Some(true) if !seam.registration(name).is_some_and(|base| {
            let path = base.to_string_lossy();
            let base = Path::new(path.strip_prefix(r"\\?\").unwrap_or(&path));
            base == root || base.parent() == Some(root.join("guardian-state/wsl-generations").as_path())
                && base.file_name().and_then(OsStr::to_str).is_some_and(|s| s.split_once('-')
                    .is_some_and(|(kind,n)| matches!(kind,"generation"|"recovery") && !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit())))
        }) => {
            let (status, facts) = seam.deep_wsl();
            if let Some(problem) = status.and_then(status_problem) { return Some(problem); }
            let fields: Vec<_> = facts.split_whitespace().collect();
            match fields.as_slice() {
                ["2" | "3", "False", _] => return Some(Prerequisite::Platform),
                [_, "False", "True"] => return Some(Prerequisite::Virtualization),
                _ => {}
            }
        }
        _ => {}
    }
    None
}

pub fn prerequisite(root: &Path, name: &str, window: bool, seam: &mut dyn Seam) -> Option<Prerequisite> {
    wsl_problem(root, name, seam).or_else(||
        (window && missing_webview(seam) == Some(true)).then_some(Prerequisite::WebView))
}

// The current host has a specific dialog but shares exit code 1 with other
// failures. Look only at the host PID and the exact native dialog caption.
pub fn window_failed(pid: u32) -> bool {
    #[link(name = "user32")]
    unsafe extern "system" {
        fn FindWindowExW(parent: Key, after: Key, class: *const u16, title: *const u16) -> Key;
        fn GetWindowThreadProcessId(window: Key, pid: *mut u32) -> u32;
    }
    let class = wide(OsStr::new("#32770"));
    let title = wide(OsStr::new("WebView2 Required"));
    let mut window = ptr::null_mut();
    for _ in 0..32 {
        window = unsafe { FindWindowExW(ptr::null_mut(), window, class.as_ptr(), title.as_ptr()) };
        if window.is_null() { break; }
        let mut owner = 0;
        unsafe { GetWindowThreadProcessId(window, &raw mut owner); }
        if owner == pid { return true; }
    }
    false
}

// Keep Windows copy semantics (attributes and alternate streams) without ever
// overwriting an existing staging or rollback file.
pub fn copy_new(source: &Path, destination: &Path) -> std::io::Result<()> {
    #[link(name = "kernel32")]
    unsafe extern "system" { fn CopyFileW(from: *const u16, to: *const u16, exclusive: i32) -> i32; }
    let (from, to) = (wide(source.as_os_str()), wide(destination.as_os_str()));
    if unsafe { CopyFileW(from.as_ptr(), to.as_ptr(), 1) } == 0 { return Err(std::io::Error::last_os_error()); }
    Ok(())
}

fn version_present(value: &str) -> Option<bool> {
    if value.is_empty() { return Some(false); }
    let parts: Vec<u32> = value.split('.').map(str::parse).collect::<Result<_, _>>().ok()?;
    (parts.len() == 4).then(|| parts.iter().any(|n| *n != 0))
}

const fn status_problem(code: i32) -> Option<Prerequisite> {
    match code.cast_unsigned() {
        0x8007_019e | 0x8004_0321 => Some(Prerequisite::Feature),
        0x8004_032d => Some(Prerequisite::Platform),
        0x8007_01bc => Some(Prerequisite::Kernel),
        _ => None,
    }
}

const USER: isize = -2_147_483_647;
const MACHINE: isize = -2_147_483_646;
#[link(name = "advapi32")]
unsafe extern "system" {
    fn RegOpenKeyExW(key: Key, sub: *const u16, options: u32, access: u32, out: *mut Key) -> i32;
    fn RegEnumKeyExW(key: Key, index: u32, name: *mut u16, len: *mut u32, reserved: Key, class: Key, size: Key, time: Key) -> i32;
    fn RegCloseKey(key: Key) -> i32;
}

fn reg_text(hive: Key, path: &str, name: &str, flags: u32) -> std::io::Result<String> {
    let mut buffer = [0u16; 4096];
    let mut bytes = u32::try_from(size_of_val(&buffer)).map_err(std::io::Error::other)?;
    let rc = unsafe { RegGetValueW(hive, wide(OsStr::new(path)).as_ptr(), wide(OsStr::new(name)).as_ptr(),
        2 | flags, ptr::null_mut(), buffer.as_mut_ptr().cast(), &raw mut bytes) };
    if rc != 0 { return Err(std::io::Error::from_raw_os_error(rc)); }
    String::from_utf16(&buffer[..bytes as usize / 2]).map(|s| s.trim_end_matches('\0').to_owned())
        .map_err(std::io::Error::other)
}

// Observation only. The original ownership check remains authoritative before any mutation.
pub fn registered_disk(name: &str) -> std::io::Result<Option<(PathBuf, PathBuf)>> {
    let mut key = ptr::null_mut();
    let path = wide(OsStr::new(r"Software\Microsoft\Windows\CurrentVersion\Lxss"));
    let rc = unsafe { RegOpenKeyExW(USER as Key, path.as_ptr(), 0, 9, &raw mut key) };
    if matches!(rc, 2 | 3) { return Ok(None); }
    if rc != 0 { return Err(std::io::Error::from_raw_os_error(rc)); }
    let result = (|| {
        let mut found = None;
        for i in 0..1024 {
            let mut sub = [0u16; 256];
            let mut len = 256;
            let rc = unsafe { RegEnumKeyExW(key, i, sub.as_mut_ptr(), &raw mut len, ptr::null_mut(), ptr::null_mut(), ptr::null_mut(), ptr::null_mut()) };
            if rc == 259 { return Ok(found); }
            if rc != 0 { return Err(std::io::Error::from_raw_os_error(rc)); }
            let sub = String::from_utf16_lossy(&sub[..len as usize]);
            match reg_text(key, &sub, "DistributionName", 0) {
                Ok(value) if value == name => {
                    if found.is_some() { return Err(std::io::Error::other("Ambiguous Linux registration")); }
                    let base = PathBuf::from(reg_text(key, &sub, "BasePath", 0)?);
                    let file = match reg_text(key, &sub, "VhdFileName", 0) {
                        Ok(s) if s.is_empty() => "ext4.vhdx".to_owned(),
                        Ok(s) if Path::new(&s).file_name() == Some(OsStr::new(&s)) => s,
                        Err(e) if e.kind() == std::io::ErrorKind::NotFound => "ext4.vhdx".to_owned(),
                        _ => return Err(std::io::Error::other("Unknown Linux disk name")),
                    };
                    let disk = base.join(file);
                    found = Some((base, disk));
                }
                Ok(_) => {}
                Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
                Err(e) => return Err(e),
            }
        }
        Err(std::io::Error::other("Too many Linux registrations"))
    })();
    unsafe { RegCloseKey(key); }
    result
}

fn launcher_present() -> Option<bool> {
    let path = system_folder()?.join("wsl.exe");
    if path.try_exists().ok()? { return Some(true); }
    // A nonstandard launcher or inaccessible search directory is inconclusive.
    let mut dirs = vec![std::env::current_exe().ok()?.parent()?.to_owned(), std::env::current_dir().ok()?];
    dirs.extend(std::env::split_paths(&std::env::var_os("PATH")?));
    for dir in dirs {
        if dir.join("wsl.exe").try_exists().ok()? { return None; }
    }
    Some(false)
}

// A redirected Program Files folder or PATH entry can be offline. A late
// file observation is discarded; the read-only worker starts no programs.
fn quick_file_fact(read: fn() -> Option<bool>) -> Option<bool> {
    let (send, recv) = std::sync::mpsc::sync_channel(1);
    std::thread::Builder::new().spawn(move || { let _ = send.send(read()); }).ok()?;
    recv.recv_timeout(Duration::from_secs(2)).ok().flatten()
}

impl Seam for Real {
    fn wsl_service_key(&mut self, name: &str) -> i32 {
        let path = wide(OsStr::new(&format!(r"SYSTEM\CurrentControlSet\Services\{name}")));
        let mut key = ptr::null_mut();
        let rc = unsafe { RegOpenKeyExW(MACHINE as Key, path.as_ptr(), 0, 1, &raw mut key) };
        if rc == 0 { unsafe { RegCloseKey(key); } }
        rc
    }

    fn packaged_wsl_file(&mut self) -> Option<bool> {
        quick_file_fact(|| match Self.program_files()?.join("WSL/wsl.exe").metadata() {
            Ok(meta) => Some(meta.is_file()),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Some(false),
            Err(_) => None,
        })
    }

    fn virtualization_flags(&mut self) -> Option<(bool, bool)> {
        #[cfg(target_arch = "x86_64")]
        {
            use std::arch::x86_64::__cpuid;
            let basic = __cpuid(1);
            let vmx = basic.ecx & (1 << 5) != 0;
            let svm = __cpuid(0x8000_0000).eax >= 0x8000_0001 && __cpuid(0x8000_0001).ecx & (1 << 2) != 0;
            // Hyper-V can mask the firmware flag. Without VMX or SVM support,
            // Windows cannot distinguish disabled firmware from incapable hardware.
            (vmx || svm).then(|| (basic.ecx & (1 << 31) != 0, unsafe { IsProcessorFeaturePresent(21) } != 0))
        }
        #[cfg(not(target_arch = "x86_64"))]
        { None }
    }

    fn launcher(&mut self) -> Option<bool> {
        quick_file_fact(launcher_present)
    }
    fn registration(&mut self, name: &str) -> Option<PathBuf> { registered_disk(name).ok().flatten().map(|(base, _)| base) }
    fn deep_wsl(&mut self) -> (Option<i32>, String) {
        let Some(system) = system_folder() else { return (None, String::new()); };
        let limit = Duration::from_secs(2);
        std::thread::scope(|s| {
            let status = s.spawn(|| helper::probe(Command::new(system.join("wsl.exe")).arg("--status"), limit)
                .ok().and_then(|o| o.status.code()));
            let facts = helper::probe(Command::new(system.join("WindowsPowerShell/v1.0/powershell.exe"))
                .args(["-NoProfile","-NonInteractive","-Command",include_str!("prerequisites.ps1")]), limit)
                .ok().filter(|o| o.status.success()).and_then(|o| super::backend_check::decode(&o.stdout));
            (status.join().unwrap_or(None), facts.unwrap_or_default())
        })
    }
    fn fixed_browser_folder(&mut self) -> bool {
        std::env::var_os("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER").is_some()
    }
    fn webview_policy(&mut self, machine: bool, view: u32) -> i32 {
        let path = wide(OsStr::new(r"Software\Policies\Microsoft\Edge\WebView2"));
        let mut key = ptr::null_mut();
        let hive = if machine { MACHINE } else { USER };
        let rc = unsafe { RegOpenKeyExW(hive as Key, path.as_ptr(), 0, 1 | view, &raw mut key) };
        if rc == 0 { unsafe { RegCloseKey(key); } }
        rc
    }
    fn version(&mut self, machine: bool, product: &str) -> Option<String> {
        let path = format!(r"Software\Microsoft\EdgeUpdate\Clients\{product}");
        match reg_text(if machine { MACHINE } else { USER } as Key, &path, "pv", if machine { 0x20000 } else { 0 }) {
            Ok(value) => Some(value),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Some(String::new()),
            _ => None,
        }
    }
    fn wait_choice(&mut self, text: &str) -> bool { startup_status::ask_wait(text) }

    fn schtasks(&mut self, arguments: &[&OsStr]) -> Option<(i32, Vec<u8>)> {
        let output = Command::new(system_folder()?.join("schtasks.exe")).args(arguments)
            .creation_flags(0x0800_0000).stdin(Stdio::null()).stderr(Stdio::null()).output().ok()?;
        Some((output.status.code().unwrap_or(-1), output.stdout))
    }

    fn run_value(&mut self, name: &str) -> Option<String> {
        let raw = read_value(RUN_KEY, name, 0x2)?; // RRF_RT_REG_SZ
        let units: Vec<u16> = raw.chunks_exact(2).map(|pair| u16::from_le_bytes([pair[0], pair[1]]))
            .take_while(|unit| *unit != 0).collect();
        String::from_utf16(&units).ok()
    }

    fn set_run_value(&mut self, name: &str, data: &str) -> bool {
        let (subkey, name, data) = (wide(OsStr::new(RUN_KEY)), wide(OsStr::new(name)), wide(OsStr::new(data)));
        let Ok(bytes) = u32::try_from(data.len() * 2) else { return false };
        // SAFETY: every pointer is NUL-terminated and readable for its length; REG_SZ includes the NUL.
        unsafe { RegSetKeyValueW(key(), subkey.as_ptr(), name.as_ptr(), 1, data.as_ptr().cast(), bytes) == 0 }
    }

    fn delete_run_value(&mut self, name: &str) -> bool {
        let (subkey, wide_name) = (wide(OsStr::new(RUN_KEY)), wide(OsStr::new(name)));
        // SAFETY: both names are NUL-terminated for the call.
        let status = unsafe { RegDeleteKeyValueW(key(), subkey.as_ptr(), wide_name.as_ptr()) };
        delete_run_status_confirmed_absent(status)
    }

    fn startup_turned_off(&mut self, name: &str) -> bool {
        // The Startup tab writes 02 (on) or 03 (off) as the first byte; an odd first byte is off.
        read_value(STARTUP_APPROVED_KEY, name, 0x8).is_some_and(|raw| raw.first().is_some_and(|byte| byte & 1 == 1))
    }

    fn elevate(&mut self, parameters: &str) -> Asked {
        std::env::current_exe().map_or(Asked::Failed(0), |program| elevation::ask_once(&program, parameters))
    }

    fn yes_no(&mut self, text: &str) -> bool {
        startup_status::ask_yes_no(text)
    }

    fn tell(&mut self, text: &str) {
        startup_status::tell(text);
    }

    fn program_files(&mut self) -> Option<PathBuf> {
        let mut path = ptr::null_mut();
        // SAFETY: Windows allocates the path, which is freed once below whatever the result.
        unsafe {
            let status = SHGetKnownFolderPath(&raw const PROGRAM_FILES, 0, ptr::null_mut(), &raw mut path);
            let mut length = 0;
            while status >= 0 && !path.is_null() && length < 1024 && *path.add(length) != 0 {
                length += 1;
            }
            let value = (status >= 0 && !path.is_null() && length > 0)
                .then(|| PathBuf::from(OsString::from_wide(std::slice::from_raw_parts(path, length))));
            CoTaskMemFree(path.cast());
            value
        }
    }

    fn admin_folder(&mut self, path: &Path, user_sid: &str) -> bool {
        if !user_sid.starts_with("S-1-") || !user_sid.bytes().all(|byte| byte.is_ascii_alphanumeric() || byte == b'-') {
            return false;
        }
        // P: nothing inherited from above. 0x1200a9: read and run.
        let text = wide(OsStr::new(&format!("D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;{user_sid})")));
        let folder = wide(path.as_os_str());
        let mut descriptor = ptr::null_mut();
        // SAFETY: the SDDL text is NUL-terminated; the descriptor Windows allocates is freed once after use.
        unsafe {
            if ConvertStringSecurityDescriptorToSecurityDescriptorW(text.as_ptr(), 1, &raw mut descriptor,
                ptr::null_mut()) == 0 {
                return false;
            }
            let attributes = SecurityAttributes {
                length: u32::try_from(size_of::<SecurityAttributes>()).unwrap_or(0),
                descriptor,
                inherit: 0,
            };
            let made = CreateDirectoryW(folder.as_ptr(), &raw const attributes) != 0;
            LocalFree(descriptor);
            made
        }
    }

    fn user(&mut self) -> Option<(String, String)> {
        let sid = elevation::user_sid().ok()?;
        let text = wide(OsStr::new(&sid));
        let mut name = [0_u16; 256];
        let mut domain = [0_u16; 256];
        let (mut name_len, mut domain_len, mut kind) = (256_u32, 256_u32, 0_u32);
        // SAFETY: the binary SID Windows allocates is freed once; both buffers are writable for their lengths.
        let account = unsafe {
            let mut binary = ptr::null_mut();
            if ConvertStringSidToSidW(text.as_ptr(), &raw mut binary) == 0 {
                return None;
            }
            let found = LookupAccountSidW(ptr::null(), binary, name.as_mut_ptr(), &raw mut name_len,
                domain.as_mut_ptr(), &raw mut domain_len, &raw mut kind) != 0;
            LocalFree(binary);
            found.then(|| format!("{}\\{}", String::from_utf16_lossy(&domain[..domain_len as usize]),
                String::from_utf16_lossy(&name[..name_len as usize])))
        };
        Some((sid, account.unwrap_or_default()))
    }

    fn child(&mut self, arguments: &[&str]) -> Option<i32> {
        let program = std::env::current_exe().ok()?;
        Command::new(program).args(arguments).stdin(Stdio::null()).status().ok().map(|status| status.code().unwrap_or(-1))
    }

    fn sleep(&mut self, duration: Duration) {
        std::thread::sleep(duration);
    }

    fn now_ns(&mut self) -> u128 {
        super::now_ns().unwrap_or_default()
    }
}

/// Only `ERROR_SUCCESS` (0), `ERROR_FILE_NOT_FOUND` (2), and `ERROR_PATH_NOT_FOUND` (3)
/// prove the startup value is absent; access or policy failures must return false.
const fn delete_run_status_confirmed_absent(status: i32) -> bool {
    matches!(status, 0 | 2 | 3)
}

#[cfg(test)]
mod delete_run_tests {
    use super::delete_run_status_confirmed_absent;

    #[test]
    fn confirms_only_success_or_not_found() {
        assert!(delete_run_status_confirmed_absent(0));
        assert!(delete_run_status_confirmed_absent(2));
        assert!(delete_run_status_confirmed_absent(3));
        assert!(!delete_run_status_confirmed_absent(5));
        assert!(!delete_run_status_confirmed_absent(1630));
        assert!(!delete_run_status_confirmed_absent(-1));
    }
}
