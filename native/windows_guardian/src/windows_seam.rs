//! The one seam between GC's options and Windows (baby step 7, build GC).
//!
//! Every Windows call P4 (approve once), P5 (start with Windows), the `--auto` loop and the error box make goes
//! through `Seam`, so tests run them against a stand-in and nothing in Windows is created, changed or run. `Real`
//! is the only implementation that touches Windows. Paths come from Windows itself (the System32 folder and the
//! Program Files known folder), never from the environment, which the user can change.
use super::elevation::{self, Asked};
use super::startup_status;
use std::ffi::{OsStr, OsString, c_void};
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::ptr;
use std::time::Duration;

/// The per-user startup list Windows reads at sign-in, and the Startup tab's on/off record for it.
const RUN_KEY: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
const STARTUP_APPROVED_KEY: &str = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run";

pub trait Seam {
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

impl Seam for Real {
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
        status == 0 || self.run_value(name).is_none()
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
