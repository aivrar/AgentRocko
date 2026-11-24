//! Retire the exact native child tree even if the guardian process crashes.
use super::{Child, Handle, Result, fail};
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
    fn CreateJobObjectW(attributes: *const c_void, name: *const u16) -> Handle;
    fn SetInformationJobObject(job: Handle, class: i32, info: *const c_void, length: u32) -> i32;
    fn AssignProcessToJobObject(job: Handle, process: Handle) -> i32;
    fn GetExitCodeProcess(process: Handle, code: *mut u32) -> i32;
}

pub struct RuntimeJob(Handle);
impl RuntimeJob {
    pub fn attach(child: &Child) -> Result<Self> {
        // SAFETY: unnamed non-inheritable handle, owned by this RAII object.
        let job = Self(unsafe { CreateJobObjectW(std::ptr::null(), std::ptr::null()) });
        if job.0.is_null() { return Err(fail("Could not create the native runtime job")); }
        let mut limits = ExtendedLimits::default();
        limits.basic.flags = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        // SAFETY: repr(C) layout matches JOBOBJECT_EXTENDED_LIMIT_INFORMATION;
        // both handles and the entire information structure remain live.
        let length = u32::try_from(std::mem::size_of_val(&limits)).map_err(|_| fail("Native job structure exceeds its bound"))?;
        let set = unsafe { SetInformationJobObject(job.0,9,(&raw const limits).cast(),length) };
        if set == 0 { return Err(fail("Could not configure the native runtime job")); }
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
impl Drop for RuntimeJob {
    fn drop(&mut self) {
        if !self.0.is_null() {
            // SAFETY: this object owns the handle; children cannot inherit it.
            unsafe { super::CloseHandle(self.0); }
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
