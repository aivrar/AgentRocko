//! The approve-once attach program (GC P4, baby step 7). Built into `agent-rocko-attach.exe` (`src/bin/attach.rs`)
//! and compiled into the guardian's tests.
//!
//! The program takes no arguments and reads nothing from the environment. Its one input is `attach.cfg` in its own
//! folder, which only administrators can change. It checks that it runs as the user named there; holds every folder
//! on each disk's path open without letting it be renamed or deleted, so no folder on the path can be swapped for a
//! junction while it works; refuses a link or junction anywhere on the path, a disk file with a second hard link,
//! and a disk file owned by anyone but that user or the Administrators group (an elevated setup creates the disk
//! files, so Windows makes Administrators their owner). Every disk is checked before any is mounted. Then it runs
//! System32's `wsl.exe` --mount for each disk, with a cleared environment. A disk WSL calls already attached counts as
//! attached. It writes one result file next to itself, which the guardian reads.
use std::ffi::{OsStr, OsString, c_void};
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::os::windows::io::{FromRawHandle, OwnedHandle};
use std::os::windows::process::CommandExt;
use std::path::{Component, Path, PathBuf, Prefix};
use std::process::{Command, Stdio};
use std::ptr;

pub const HEADER: &str = "AGENT_ROCKO_ATTACH\t1";
pub const RESULT_HEADER: &str = "AGENT_ROCKO_ATTACH_RESULT\t1";
pub const RESULT_FILE: &str = "attach-result";
const ADMINISTRATORS: &str = "S-1-5-32-544";
const KINDS: [&str; 2] = ["models", "runtimes"];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Disk {
    pub kind: String,
    pub id: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Config {
    pub user_sid: String,
    pub install_root: PathBuf,
    pub disks: Vec<Disk>,
}

impl Config {
    /// A disk's file: always `<install root>\storage\<kind>.vhdx`, never a path from the settings.
    pub fn image(&self, disk: &Disk) -> PathBuf {
        self.install_root.join("storage").join(format!("{}.vhdx", disk.kind))
    }
}

pub fn valid_sid(sid: &str) -> bool {
    sid.len() <= 184 && sid.starts_with("S-1-") && sid.bytes().all(|byte| byte.is_ascii_alphanumeric() || byte == b'-')
}

/// A plain local path: a drive letter, then ordinary names only (no `..`, `\\?\`, share or device form).
pub fn plain_root(text: &str) -> Option<PathBuf> {
    let path = PathBuf::from(text);
    let mut parts = path.components();
    if !matches!(parts.next()?, Component::Prefix(prefix) if matches!(prefix.kind(), Prefix::Disk(_))) {
        return None;
    }
    if parts.next()? != Component::RootDir || text.len() > 240 || text.ends_with('\\') || text.contains('/')
        || text.chars().any(char::is_control) || !parts.all(|part| matches!(part, Component::Normal(_))) {
        return None;
    }
    Some(path)
}

/// The settings, exactly as the guardian writes them: header, user, install root, the model disk, then the runtime
/// disk when there is one. Anything else is refused.
pub fn parse(raw: &[u8]) -> Option<Config> {
    let text = std::str::from_utf8(raw).ok()?.strip_suffix('\n')?;
    let mut lines = text.split('\n');
    if lines.next()? != HEADER {
        return None;
    }
    let user_sid = lines.next()?.strip_prefix("user_sid\t")?;
    let install_root = plain_root(lines.next()?.strip_prefix("install_root\t")?)?;
    let mut disks = Vec::new();
    for (index, line) in lines.enumerate() {
        let mut fields = line.split('\t');
        let (word, kind, id, extra) = (fields.next(), fields.next()?, fields.next()?, fields.next());
        if word != Some("disk") || extra.is_some() || index >= 2 || kind != KINDS[index] || id.len() != 32
            || !id.bytes().all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)) {
            return None;
        }
        disks.push(Disk { kind: kind.to_owned(), id: id.to_owned() });
    }
    (valid_sid(user_sid) && !disks.is_empty()).then(|| Config { user_sid: user_sid.to_owned(), install_root, disks })
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn CreateFileW(name: *const u16, access: u32, share: u32, security: *const c_void, creation: u32, flags: u32,
        template: *mut c_void) -> *mut c_void;
    fn GetFileInformationByHandle(file: *mut c_void, information: *mut FileInformation) -> i32;
    fn GetCurrentProcess() -> *mut c_void;
    fn CloseHandle(handle: *mut c_void) -> i32;
    fn LocalFree(memory: *mut c_void) -> *mut c_void;
    fn GetSystemDirectoryW(buffer: *mut u16, size: u32) -> u32;
    fn GetWindowsDirectoryW(buffer: *mut u16, size: u32) -> u32;
}

#[link(name = "advapi32")]
unsafe extern "system" {
    fn GetSecurityInfo(handle: *mut c_void, object: u32, information: u32, owner: *mut *mut c_void,
        group: *mut *mut c_void, dacl: *mut *mut c_void, sacl: *mut *mut c_void, descriptor: *mut *mut c_void) -> u32;
    fn ConvertSidToStringSidW(sid: *mut c_void, text: *mut *mut u16) -> i32;
    fn OpenProcessToken(process: *mut c_void, access: u32, token: *mut *mut c_void) -> i32;
    fn GetTokenInformation(token: *mut c_void, class: u32, information: *mut c_void, length: u32,
        returned: *mut u32) -> i32;
}

#[repr(C)]
#[derive(Default)]
struct FileInformation {
    attributes: u32,
    created: [u32; 2],
    accessed: [u32; 2],
    written: [u32; 2],
    volume: u32,
    size_high: u32,
    size_low: u32,
    links: u32,
    index_high: u32,
    index_low: u32,
}

const DIRECTORY: u32 = 0x10;
const REPARSE_POINT: u32 = 0x400;
const INVALID_HANDLE: isize = -1;

fn wide(text: &OsStr) -> Vec<u16> {
    text.encode_wide().chain(Some(0)).collect()
}

/// Opens `path` itself, never what a link points at, with read and write sharing but no delete sharing.
fn open(path: &Path, access: u32) -> Option<OwnedHandle> {
    let name = wide(path.as_os_str());
    // SAFETY: the name is NUL-terminated; a valid handle is owned by the returned value and closed once.
    unsafe {
        let handle = CreateFileW(name.as_ptr(), access, 0x1 | 0x2, ptr::null(), 3,
            0x0200_0000 | 0x0020_0000, ptr::null_mut()); // OPEN_EXISTING; BACKUP_SEMANTICS | OPEN_REPARSE_POINT
        (!handle.is_null() && handle as isize != INVALID_HANDLE).then(|| OwnedHandle::from_raw_handle(handle))
    }
}

fn information(handle: &OwnedHandle) -> Option<FileInformation> {
    use std::os::windows::io::AsRawHandle;
    let mut information = FileInformation::default();
    // SAFETY: the handle is open for this call and the structure is writable.
    (unsafe { GetFileInformationByHandle(handle.as_raw_handle(), &raw mut information) } != 0).then_some(information)
}

fn sid_text(sid: *mut c_void) -> Option<String> {
    let mut text = ptr::null_mut();
    // SAFETY: `sid` is a valid SID for the call; the text Windows allocates is read, then freed once.
    unsafe {
        if ConvertSidToStringSidW(sid, &raw mut text) == 0 || text.is_null() {
            return None;
        }
        let mut length = 0;
        while length < 256 && *text.add(length) != 0 {
            length += 1;
        }
        let value = String::from_utf16_lossy(std::slice::from_raw_parts(text, length));
        LocalFree(text.cast());
        Some(value)
    }
}

/// The SID of the user this program runs as.
pub fn own_sid() -> Option<String> {
    // SAFETY: the token is owned here and closed once; the buffer is 8-byte aligned and starts with the SID pointer.
    unsafe {
        let mut token = ptr::null_mut();
        if OpenProcessToken(GetCurrentProcess(), 0x0008, &raw mut token) == 0 {
            return None;
        }
        let mut buffer = [0_u64; 64];
        let mut returned = 0_u32;
        let read = GetTokenInformation(token, 1, buffer.as_mut_ptr().cast(), 512, &raw mut returned);
        CloseHandle(token);
        if read == 0 {
            return None;
        }
        sid_text(*buffer.as_ptr().cast::<*mut c_void>())
    }
}

fn owner(handle: &OwnedHandle) -> Option<String> {
    use std::os::windows::io::AsRawHandle;
    let (mut owner, mut descriptor) = (ptr::null_mut(), ptr::null_mut());
    // SAFETY: the handle is open; the owner points into the descriptor, which is freed once after it is read.
    unsafe {
        if GetSecurityInfo(handle.as_raw_handle(), 1, 1, &raw mut owner, ptr::null_mut(), ptr::null_mut(),
            ptr::null_mut(), &raw mut descriptor) != 0 {
            return None;
        }
        let value = sid_text(owner);
        LocalFree(descriptor);
        value
    }
}

/// Opens every folder from the drive root down to the disk file's folder and keeps each open. Refuses a link or
/// junction on the way. The handles are the hold: while they are open, none of these folders can be renamed or
/// deleted, so none can be swapped.
pub fn hold_folders(image: &Path) -> Result<Vec<OwnedHandle>, &'static str> {
    let mut held = Vec::new();
    let folders: Vec<&Path> = image.ancestors().skip(1).collect();
    for folder in folders.into_iter().rev() {
        let handle = open(folder, 0x1 | 0x80).ok_or("folder-unreadable")?; // LIST_DIRECTORY | READ_ATTRIBUTES
        let information = information(&handle).ok_or("folder-unreadable")?;
        if information.attributes & REPARSE_POINT != 0 {
            return Err("folder-link");
        }
        if information.attributes & DIRECTORY == 0 {
            return Err("not-a-folder");
        }
        held.push(handle);
    }
    Ok(held)
}

/// Stable NTFS file identity of a checked disk image (volume serial + 64-bit file index).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ImageIdentity {
    volume: u32,
    index_high: u32,
    index_low: u32,
}

fn validate_image_handle(handle: &OwnedHandle, user_sid: &str) -> Result<ImageIdentity, &'static str> {
    let information = information(handle).ok_or("disk-unreadable")?;
    if information.attributes & REPARSE_POINT != 0 {
        return Err("disk-link");
    }
    if information.attributes & DIRECTORY != 0 {
        return Err("disk-not-a-file");
    }
    if information.links != 1 {
        return Err("disk-hard-link");
    }
    match owner(handle) {
        Some(owner) if owner == user_sid || owner == ADMINISTRATORS => Ok(ImageIdentity {
            volume: information.volume,
            index_high: information.index_high,
            index_low: information.index_low,
        }),
        _ => Err("disk-owner"),
    }
}

/// The disk file: a plain file with one name, owned by the user or by Administrators.
pub fn check_image(image: &Path, user_sid: &str) -> Result<(), &'static str> {
    let handle = open(image, 0x80 | 0x0002_0000).ok_or("disk-missing")?; // READ_ATTRIBUTES | READ_CONTROL
    validate_image_handle(&handle, user_sid).map(|_| ())
}

/// Opens the leaf disk file with `FILE_READ_DATA` and without `FILE_SHARE_DELETE`,
/// blocking rename/delete swaps while the returned handle stays open, and records its
/// verified NTFS file identity.
pub fn hold_and_check_image(image: &Path, user_sid: &str) -> Result<(OwnedHandle, ImageIdentity), &'static str> {
    let handle = open(image, 0x1 | 0x80 | 0x0002_0000).ok_or("disk-missing")?; // FILE_READ_DATA | READ_ATTRIBUTES | READ_CONTROL
    let identity = validate_image_handle(&handle, user_sid)?;
    Ok((handle, identity))
}

/// Re-verifies the leaf disk file via metadata-only access (which succeeds while WSL holds
/// the VHDX exclusively) and confirms its NTFS file identity, link count, type, and owner
/// have not changed.
fn verify_image_post_mount(image: &Path, user_sid: &str, expected: ImageIdentity) -> Result<(), &'static str> {
    let handle = open(image, 0x80 | 0x0002_0000).ok_or("disk-missing")?; // READ_ATTRIBUTES | READ_CONTROL
    let actual = validate_image_handle(&handle, user_sid)?;
    if actual != expected {
        return Err("disk-swapped");
    }
    Ok(())
}

/// How one `wsl.exe --mount` ended.
#[derive(Debug, PartialEq, Eq)]
pub enum Mount {
    Done,
    Already,
    Failed(i32),
}

/// WSL's own error codes for a disk that is already attached. They are printed untranslated (`Error code:
/// Wsl/Service/AttachDisk/WSL_E_USER_VHD_ALREADY_ATTACHED`), as UTF-8 or as UTF-16.
fn already_attached(output: &[u8]) -> bool {
    ["WSL_E_USER_VHD_ALREADY_ATTACHED", "WSL_E_DISK_ALREADY_ATTACHED", "WSL_E_DISK_ALREADY_MOUNTED"].iter().any(|code| {
        let wide: Vec<u8> = code.encode_utf16().flat_map(u16::to_le_bytes).collect();
        output.windows(code.len()).any(|part| part == code.as_bytes())
            || output.windows(wide.len()).any(|part| part == wide.as_slice())
    })
}

pub struct Attach {
    /// System32's `wsl.exe`; a stand-in only in tests.
    pub wsl: PathBuf,
    pub system: PathBuf,
    pub windows: PathBuf,
}

fn folder(read: unsafe extern "system" fn(*mut u16, u32) -> u32) -> Option<PathBuf> {
    let mut buffer = [0_u16; 520];
    // SAFETY: the buffer is writable for the length passed.
    let length = unsafe { read(buffer.as_mut_ptr(), 520) } as usize;
    (length > 0 && length < 520).then(|| PathBuf::from(OsString::from_wide(&buffer[..length])))
}

impl Attach {
    /// The real one: System32 and the Windows folder from Windows, not from the environment.
    pub fn system() -> Option<Self> {
        let system = folder(GetSystemDirectoryW)?;
        Some(Self { wsl: system.join("wsl.exe"), windows: folder(GetWindowsDirectoryW)?, system })
    }

    pub fn mount(&self, image: &Path, name: &str) -> Mount {
        let output = Command::new(&self.wsl).args(["--mount", "--vhd"]).arg(image).args(["--name", name, "--type", "ext4"])
            .env_clear().env("SystemRoot", &self.windows).env("WSL_UTF8", "1").current_dir(&self.system)
            .creation_flags(0x0800_0000).stdin(Stdio::null()).output();
        match output {
            Ok(output) if output.status.success() => Mount::Done,
            Ok(output) if already_attached(&output.stdout) || already_attached(&output.stderr) => Mount::Already,
            Ok(output) => Mount::Failed(output.status.code().unwrap_or(-1)),
            Err(_) => Mount::Failed(-2),
        }
    }

    pub fn unmount(&self, image: &Path) {
        let _ = Command::new(&self.wsl).arg("--unmount").arg(image)
            .env_clear().env("SystemRoot", &self.windows).env("WSL_UTF8", "1").current_dir(&self.system)
            .creation_flags(0x0800_0000).stdin(Stdio::null()).output();
    }

    /// The program's work: an exit code and one word for the result file.
    pub fn run(&self, config: &Config, own_sid: Option<&str>) -> (u8, &'static str) {
        if own_sid != Some(config.user_sid.as_str()) {
            return (11, "other-user");
        }
        // Every disk is checked and held against rename/delete before any is mounted; the folders stay held until
        // the last mount has ended, and each disk's leaf lock is held until immediately before its own mount.
        let mut held_folders = Vec::new();
        let mut held_images: Vec<(PathBuf, Option<OwnedHandle>, ImageIdentity)> = Vec::new();
        for disk in &config.disks {
            let image = config.image(disk);
            match hold_folders(&image).and_then(|handles| {
                hold_and_check_image(&image, &config.user_sid).map(|(file_handle, id)| (handles, file_handle, id))
            }) {
                Ok((handles, file_handle, id)) => {
                    held_folders.push(handles);
                    held_images.push((image, Some(file_handle), id));
                }
                Err(word) => return (12, word),
            }
        }
        for (disk, (image, file_handle, expected_id)) in config.disks.iter().zip(held_images.iter_mut()) {
            // Release only this disk's FILE_READ_DATA lock immediately before WSL opens the VHDX exclusively,
            // while keeping all remaining disks locked and all ancestor directories held.
            drop(file_handle.take());
            let mounted = self.mount(image, &format!("agent-rocko-{}-{}", disk.kind, disk.id));
            if let Mount::Failed(_) = mounted {
                return (13, "mount-failed");
            }
            if let Err(word) = verify_image_post_mount(image, &config.user_sid, *expected_id) {
                self.unmount(image);
                return (12, word);
            }
        }
        drop(held_folders);
        (0, "attached")
    }
}

/// The program's whole run: its settings from its own folder, the work, and the result file. Never panics.
pub fn main_run() -> u8 {
    let Some(home) = std::env::current_exe().ok().and_then(|program| program.parent().map(Path::to_path_buf)) else {
        return 10;
    };
    let settings = home.join("attach.cfg");
    let raw = std::fs::symlink_metadata(&settings).ok().filter(|meta| meta.is_file() && meta.len() <= 4096)
        .and_then(|_| std::fs::read(&settings).ok());
    let (code, word) = match (raw.as_deref().and_then(parse), Attach::system()) {
        (Some(config), Some(attach)) => attach.run(&config, own_sid().as_deref()),
        _ => (10, "settings"),
    };
    let finished = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |time| time.as_nanos());
    let _ = std::fs::write(home.join(RESULT_FILE),
        format!("{RESULT_HEADER}\nfinished_ns\t{finished}\nexit_code\t{code}\nword\t{word}\n"));
    code
}

#[cfg(test)]
mod tests {
    use super::{Attach, Config, Disk, Mount, check_image, hold_folders, parse, plain_root};
    use std::path::{Path, PathBuf};

    fn temp(name: &str) -> PathBuf {
        let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("target").join(format!("attach-{name}-{}-{}",
            std::process::id(), std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)
                .map_or(0, |time| time.as_nanos())));
        let _ = std::fs::create_dir_all(path.join("storage"));
        path
    }

    fn sid() -> String {
        super::own_sid().unwrap_or_default()
    }

    fn config(root: &Path) -> Config {
        Config { user_sid: sid(), install_root: root.to_path_buf(),
            disks: vec![Disk { kind: "models".to_owned(), id: "0123456789abcdef0123456789abcdef".to_owned() }] }
    }

    /// A stand-in for `wsl.exe` that records its arguments and answers as told.
    fn stand_in(root: &Path, answer: &str, code: u8) -> Attach {
        let script = root.join("wsl-stand-in.cmd");
        let _ = std::fs::write(&script, format!("@echo off\r\necho %*>>\"{}\"\r\necho {answer}\r\nexit /b {code}\r\n",
            root.join("wsl-calls.txt").display()));
        let attach = Attach::system();
        let (system, windows) = attach.map(|attach| (attach.system, attach.windows)).unwrap_or_default();
        Attach { wsl: script, system, windows }
    }

    #[test]
    fn the_settings_name_only_this_installations_disks() {
        let good = format!("{}\nuser_sid\tS-1-5-21-1-2-3-1001\ninstall_root\tE:\\AgentRocko\ndisk\tmodels\t{}\n",
            super::HEADER, "a".repeat(32));
        let parsed = parse(good.as_bytes());
        assert_eq!(parsed.as_ref().map(|config| config.image(&config.disks[0])),
            Some(PathBuf::from(r"E:\AgentRocko\storage\models.vhdx")));
        let both = format!("{good}disk\truntimes\t{}\n", "b".repeat(32));
        assert_eq!(parse(both.as_bytes()).map(|config| config.disks.len()), Some(2));
        for bad in [good.replace("models", "runtimes"), good.replace("E:\\AgentRocko", "E:\\A\\..\\B"),
            good.replace("E:\\AgentRocko", r"\\server\share"), good.replace("E:\\AgentRocko", r"\\?\E:\AgentRocko"),
            good.replace("S-1-5-21", "S-1-5;21"), format!("{good}disk\tmodels\t{}\n", "c".repeat(32)),
            format!("{both}disk\truntimes\t{}\n", "c".repeat(32)), good.replace(&"a".repeat(32), "../x"),
            good.trim_end().to_owned(), format!("{good}extra\n")] {
            assert!(parse(bad.as_bytes()).is_none(), "{bad}");
        }
        assert!(plain_root(r"E:\").is_none() && plain_root("E:relative").is_none());
    }

    #[test]
    fn a_plain_disk_is_mounted_by_its_fixed_name_and_already_attached_counts_as_attached() {
        let root = temp("plain");
        let _ = std::fs::write(root.join("storage/models.vhdx"), b"disk");
        assert_eq!(stand_in(&root, "ok", 0).run(&config(&root), Some(&sid())), (0, "attached"));
        let calls = std::fs::read_to_string(root.join("wsl-calls.txt")).unwrap_or_default();
        assert!(calls.contains("--mount --vhd") && calls.contains("models.vhdx")
            && calls.contains("--name agent-rocko-models-0123456789abcdef0123456789abcdef --type ext4"), "{calls}");
        let already = stand_in(&root, "Error code: Wsl/Service/AttachDisk/WSL_E_USER_VHD_ALREADY_ATTACHED", 1);
        assert_eq!(already.run(&config(&root), Some(&sid())), (0, "attached"));
        assert_eq!(already.mount(&root.join("storage/models.vhdx"), "x"), Mount::Already);
        let mounted = stand_in(&root, "Error code: Wsl/Service/AttachDisk/WSL_E_DISK_ALREADY_MOUNTED", 1);
        assert_eq!(mounted.run(&config(&root), Some(&sid())), (0, "attached"));
        assert_eq!(mounted.mount(&root.join("storage/models.vhdx"), "x"), Mount::Already);
        assert_eq!(stand_in(&root, "Error code: Wsl/Service/AttachDisk/E_ACCESSDENIED", 5)
            .run(&config(&root), Some(&sid())), (13, "mount-failed"));
    }

    #[test]
    fn another_user_a_junction_or_a_second_hard_link_is_refused_before_any_mount() {
        let root = temp("refused");
        let _ = std::fs::write(root.join("storage/models.vhdx"), b"disk");
        let attach = stand_in(&root, "ok", 0);
        assert_eq!(attach.run(&config(&root), Some("S-1-5-21-0-0-0-500")), (11, "other-user"));
        let _ = std::fs::hard_link(root.join("storage/models.vhdx"), root.join("second-name.vhdx"));
        assert_eq!(attach.run(&config(&root), Some(&sid())), (12, "disk-hard-link"));
        // A junction made inside this test's own folder stands for a swapped folder on the path.
        let other = temp("junction-target");
        let _ = std::fs::write(other.join("storage/models.vhdx"), b"other disk");
        let linked = temp("junction").join("install");
        let made = std::process::Command::new("cmd").args(["/d", "/c", "mklink", "/J"]).arg(&linked).arg(&other)
            .output().is_ok_and(|output| output.status.success());
        assert!(made, "the test's junction could not be made");
        assert_eq!(attach.run(&config(&linked), Some(&sid())), (12, "folder-link"));
        assert!(!root.join("wsl-calls.txt").exists(), "nothing may be mounted after a refusal");
        assert!(hold_folders(&other.join("storage/models.vhdx")).is_ok());
        assert_eq!(check_image(&other.join("storage"), &sid()), Err("disk-not-a-file"));
        let disk = other.join("storage/models.vhdx");
        let disk_owner = super::open(&disk, 0x80 | 0x0002_0000).and_then(|h| super::owner(&h));
        if disk_owner.as_deref() == Some(super::ADMINISTRATORS) {
            assert_eq!(check_image(&disk, "S-1-5-21-0-0-0-500"), Ok(()));
        } else {
            assert_eq!(check_image(&disk, "S-1-5-21-0-0-0-500"), Err("disk-owner"));
        }
    }

    #[test]
    fn a_held_folder_cannot_be_renamed_while_the_program_works() {
        let root = temp("held");
        let _ = std::fs::write(root.join("storage/models.vhdx"), b"disk");
        let held = hold_folders(&root.join("storage/models.vhdx"));
        assert!(held.is_ok());
        assert!(std::fs::rename(root.join("storage"), root.join("swapped")).is_err());
        drop(held);
        assert!(std::fs::rename(root.join("storage"), root.join("swapped")).is_ok());
    }

    #[test]
    fn leaf_vhdx_is_locked_against_rename_and_post_mount_swap_is_rejected_and_unmounted() {
        let root = temp("leaf-toctou");
        let image = root.join("storage").join("models.vhdx");
        let _ = std::fs::write(&image, b"original-disk");
        let held = super::hold_and_check_image(&image, &sid());
        assert!(held.is_ok());
        assert!(std::fs::rename(&image, root.join("storage").join("swapped.vhdx")).is_err());
        drop(held);

        // Simulate a TOCTOU swap occurring during the mount call itself: the stand-in replaces the file
        // with a different NTFS file identity before returning success.
        let script = root.join("wsl-swap.cmd");
        let calls_file = root.join("wsl-swap-calls.txt");
        let replacement = root.join("storage").join("replacement.vhdx");
        let _ = std::fs::write(&replacement, b"attacker-disk");
        let _ = std::fs::write(&script, format!(
            "@echo off\r\necho %*>>\"{}\"\r\nif \"%~1\"==\"--mount\" (\r\n  del /f /q \"{}\"\r\n  move /y \"{}\" \"{}\" >nul\r\n)\r\nexit /b 0\r\n",
            calls_file.display(), image.display(), replacement.display(), image.display()
        ));
        let (system, windows) = Attach::system().map(|a| (a.system, a.windows)).unwrap_or_default();
        let attach = Attach { wsl: script, system, windows };
        assert_eq!(attach.run(&config(&root), Some(&sid())), (12, "disk-swapped"));
        let calls = std::fs::read_to_string(&calls_file).unwrap_or_default();
        assert!(calls.contains("--mount --vhd"), "{calls}");
        assert!(calls.contains("--unmount"), "swapped disk must be unmounted: {calls}");
    }
}
