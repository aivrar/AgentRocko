//! Retire the exact native child tree even if the guardian process crashes.
use std::process::Child;
use std::io::{Error, Result};
type Handle = *mut c_void;
fn fail(message: &str) -> Error { Error::other(message) }
use std::ffi::c_void;
use std::os::windows::io::AsRawHandle;

#[repr(C)]
#[derive(Default)]
struct BasicLimits {
    process_time: i64, job_time: i64, flags: u32,
    minimum_working_set: usize, maximum_working_set: usize,
    active_processes: u32, affinity: usize, priority: u32, scheduling: u32,
}
#[repr(C)]
#[derive(Default)]
struct ExtendedLimits {
    basic: BasicLimits, io: [u64; 6],
    process_memory: usize, job_memory: usize, peak_process: usize, peak_job: usize,
}
#[link(name="kernel32")]
unsafe extern "system" {
    fn CloseHandle(handle: Handle) -> i32;
    fn GetLastError() -> u32;
    fn TerminateJobObject(job: Handle, code: u32) -> i32;
    fn OpenJobObjectW(access: u32, inherit: i32, name: *const u16) -> Handle;
    fn GetCurrentProcess() -> Handle;
    fn CreateJobObjectW(attributes: *const c_void, name: *const u16) -> Handle;
    fn SetInformationJobObject(job: Handle, class: i32, info: *const c_void, length: u32) -> i32;
    fn AssignProcessToJobObject(job: Handle, process: Handle) -> i32;
    fn GetExitCodeProcess(process: Handle, code: *mut u32) -> i32;
}

fn approval_name(id: &str) -> Result<Vec<u16>> {
    if id.len() > 64 || !id.split_once('-').is_some_and(|(pid, time)| pid.parse::<u32>().is_ok() && time.parse::<u128>().is_ok()) {
        return Err(fail("Invalid guardian permission request"));
    }
    Ok(format!(r"Local\AgentRockoApproval-{id}").encode_utf16().chain(Some(0)).collect())
}

pub struct RuntimeJob(Handle);
impl RuntimeJob {
    fn create(name: *const u16) -> Result<Self> {
        let job = Self(unsafe { CreateJobObjectW(std::ptr::null(), name) });
        if job.0.is_null() || !name.is_null() && unsafe { GetLastError() } == 183 {
            return Err(fail("Could not create an exclusive guardian process group"));
        }
        let mut limits = ExtendedLimits::default();
        limits.basic.flags = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        // SAFETY: repr(C) layout matches JOBOBJECT_EXTENDED_LIMIT_INFORMATION;
        // both handles and the entire information structure remain live.
        let length = u32::try_from(std::mem::size_of_val(&limits)).map_err(|_| fail("Native job structure exceeds its bound"))?;
        let set = unsafe { SetInformationJobObject(job.0,9,(&raw const limits).cast(),length) };
        if set == 0 { return Err(fail("Could not configure the native runtime job")); }
        Ok(job)
    }

    pub fn for_approval(nonce: u128) -> Result<(String, Self)> {
        let id = format!("{}-{}", std::process::id(), nonce);
        let name = approval_name(&id)?;
        Ok((id, Self::create(name.as_ptr())?))
    }

    /// UAC starts the same guardian through a Windows service. Join before
    /// doing any work, then drop this handle: the caller owns the job lifetime.
    pub fn join_approval(id: &str) -> Result<()> {
        Self::join(&approval_name(id)?)
    }

    fn join(name: &[u16]) -> Result<()> {
        let job = Self(unsafe { OpenJobObjectW(1, 0, name.as_ptr()) });
        if job.0.is_null() || unsafe { AssignProcessToJobObject(job.0, GetCurrentProcess()) } == 0 {
            return Err(fail("The guardian that requested permission is no longer available"));
        }
        Ok(())
    }

    pub fn attach(child: &Child) -> Result<Self> {
        let job = Self::create(std::ptr::null())?;
        // SAFETY: Child owns a live process handle, including until reaping.
        if unsafe { AssignProcessToJobObject(job.0,child.as_raw_handle()) } == 0 {
            let mut code = 259;
            // A short-lived failed setup can exit before assignment. Preserve
            // its real exit code; there is no running tree left to contain.
            if unsafe { GetExitCodeProcess(child.as_raw_handle(),&raw mut code) } != 0 && code != 259 {
                return Ok(job);
            }
            return Err(fail("Could not contain the exact native runtime child"));
        }
        Ok(job)
    }
}
// Spawn suspended so even a short-lived launcher cannot fork before assignment.
impl RuntimeJob {
    pub fn spawn(command: &mut std::process::Command) -> std::io::Result<(Child, Self)> {
        use std::os::windows::process::CommandExt;
        let mut child = command.creation_flags(0x0800_0004).spawn()?;
        let attached = Self::attach(&child)
            .and_then(|job| { resume(child.id())?; Ok(job) });
        match attached {
            Ok(job) => Ok((child, job)),
            Err(error) => { child.kill()?; Err(error) }
        }
    }

    /// End every member before the caller inspects a half-created file. Keep
    /// kill-on-close as the fallback on every error and on guardian exit.
    pub fn retire(&self) -> Result<()> {
        if unsafe { TerminateJobObject(self.0, 1) } == 0 { return Err(Error::last_os_error()); }
        let until = std::time::Instant::now() + std::time::Duration::from_secs(5);
        loop {
            let mut basic = [0_u32; 12];
            let read = unsafe { QueryInformationJobObject(self.0, 1, basic.as_mut_ptr().cast(), 48, std::ptr::null_mut()) };
            if read == 0 { return Err(Error::last_os_error()); }
            if basic[10] == 0 { return Ok(()); }
            if std::time::Instant::now() >= until { return Err(fail("Windows is still stopping the helper")); }
            std::thread::sleep(std::time::Duration::from_millis(25));
        }
    }

    pub fn activity(&self) -> Option<[u64; 5]> {
        // JOBOBJECT_BASIC_AND_IO_ACCOUNTING_INFORMATION: 48 bytes of basic
        // accounting followed by the six 64-bit IO_COUNTERS. Includes descendants.
        let mut info = [0_u64; 12];
        let ok = unsafe { QueryInformationJobObject(self.0, 8, info.as_mut_ptr().cast(), 96, std::ptr::null_mut()) };
        (ok != 0).then(|| [info[0], info[1], info[9], info[10], info[4] >> 32])
    }
}

#[repr(C)]
#[derive(Default)]
struct ThreadEntry {
    size: u32, uses: u32, thread: u32, process: u32, priority: i32, delta: i32, flags: u32,
}
#[link(name="kernel32")]
unsafe extern "system" {
    fn QueryInformationJobObject(job: Handle, class: i32, info: *mut c_void, size: u32, used: *mut u32) -> i32;
    fn CreateToolhelp32Snapshot(flags: u32, process: u32) -> Handle;
    fn Thread32First(snapshot: Handle, entry: *mut ThreadEntry) -> i32;
    fn Thread32Next(snapshot: Handle, entry: *mut ThreadEntry) -> i32;
    fn OpenThread(access: u32, inherit: i32, id: u32) -> Handle;
    fn ResumeThread(thread: Handle) -> u32;
}

fn resume(pid: u32) -> std::io::Result<()> {
    use std::os::windows::io::{FromRawHandle, OwnedHandle};
    // The just-created process has exactly one suspended thread. Keeping the
    // process handle throughout also prevents its PID from being recycled.
    unsafe {
        let snapshot = CreateToolhelp32Snapshot(4, 0);
        if snapshot as isize == -1 { return Err(std::io::Error::last_os_error()); }
        let snapshot = OwnedHandle::from_raw_handle(snapshot);
        let size = u32::try_from(size_of::<ThreadEntry>()).map_err(std::io::Error::other)?;
        let mut entry = ThreadEntry { size, ..ThreadEntry::default() };
        let mut found = Thread32First(snapshot.as_raw_handle(), &raw mut entry);
        while found != 0 {
            if entry.process == pid {
                let thread = OpenThread(2, 0, entry.thread);
                if thread.is_null() { return Err(std::io::Error::last_os_error()); }
                let thread = OwnedHandle::from_raw_handle(thread);
                if ResumeThread(thread.as_raw_handle()) == u32::MAX { return Err(std::io::Error::last_os_error()); }
                return Ok(());
            }
            found = Thread32Next(snapshot.as_raw_handle(), &raw mut entry);
        }
        Err(std::io::Error::last_os_error())
    }
}

impl Drop for RuntimeJob {
    fn drop(&mut self) {
        if !self.0.is_null() {
            // SAFETY: this object owns the handle; children cannot inherit it.
            unsafe { CloseHandle(self.0); }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::RuntimeJob;
    use std::os::windows::process::CommandExt;
    use std::process::{Command,Stdio};
    use std::time::{Duration,Instant};

    #[test]
    fn closing_guardian_job_retires_its_live_native_child() -> super::Result<()> {
        let mut child=Command::new("powershell.exe").creation_flags(0x0800_0000)
            .args(["-NoProfile","-NonInteractive","-Command","Start-Sleep -Seconds 30"])
            .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn()?;
        let job=RuntimeJob::attach(&child)?;
        drop(job);
        let deadline=Instant::now()+Duration::from_secs(3);
        while Instant::now()<deadline {
            if child.try_wait()?.is_some(){return Ok(());}
            std::thread::sleep(Duration::from_millis(20));
        }
        let _=child.kill();let _=child.wait();
        Err(super::fail("Native child survived closing its guardian job"))
    }
}
