use super::{GuardianMutex, Result, fail, now_ns};
use std::fs;
use std::path::PathBuf;
use std::process::{Command, ExitStatus, Stdio};
use std::time::{Duration, Instant};

struct Fixture(PathBuf);

impl Fixture {
    fn new() -> Result<Self> {
        let root = std::env::temp_dir().join(format!(
            "AR-Guardian-Case-\u{00c4}-{}-{}",
            std::process::id(), now_ns()?
        ));
        fs::create_dir_all(root.join("guardian-state"))?;
        fs::write(root.join("guardian-state/instance.lock"), b"retained marker")?;
        Ok(Self(root))
    }

    fn alias(&self) -> Result<PathBuf> {
        let name = self.0.file_name().ok_or_else(|| fail("fixture name missing"))?;
        Ok(self.0.with_file_name(name.to_string_lossy().to_lowercase()))
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        // Only this unique, direct temporary-directory child belongs to the test.
        if self.0.parent() == Some(std::env::temp_dir().as_path()) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }
}

#[test]
fn guardian_ownership_rejects_case_alias_and_reopens_after_drop() -> Result<()> {
    let fixture = Fixture::new()?;
    let alias = fixture.alias()?;
    assert!(alias.is_dir(), "test requires ordinary Windows case-insensitive paths");
    let owner = GuardianMutex::acquire(&fixture.0)?;
    assert!(GuardianMutex::acquire(&alias).is_err());
    // A different installation remains independent.
    let other = Fixture::new()?;
    let independent = GuardianMutex::acquire(&other.0)?;
    drop(independent);
    drop(owner);
    let reopened = GuardianMutex::acquire(&alias)?;
    drop(reopened);
    assert_eq!(fs::read(fixture.0.join("guardian-state/instance.lock"))?, b"retained marker");
    Ok(())
}

fn powershell_lock(path: &std::path::Path) -> Result<ExitStatus> {
    let mut child = Command::new("powershell.exe")
        .args(["-NoProfile", "-NonInteractive", "-Command", r"
try {
    $stream = [IO.File]::Open($env:AR_TEST_OWNERSHIP_PATH, [IO.FileMode]::OpenOrCreate,
        [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    $stream.Dispose()
    exit 0
} catch {
    if (($_.Exception.InnerException.HResult -band 65535) -in @(32, 33)) { exit 41 }
    exit 42
}"])
        .env("AR_TEST_OWNERSHIP_PATH", path)
        .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null())
        .spawn()?;
    let deadline = Instant::now() + Duration::from_secs(15);
    loop {
        if let Some(status) = child.try_wait()? {
            return Ok(status);
        }
        if Instant::now() >= deadline {
            let _ = child.kill();
            let _ = child.wait();
            return Err(fail("PowerShell ownership probe exceeded its deadline"));
        }
        std::thread::sleep(Duration::from_millis(20));
    }
}

#[test]
fn guardian_ownership_excludes_powershell_file_handle_and_releases_it() -> Result<()> {
    let fixture = Fixture::new()?;
    let owner = GuardianMutex::acquire(&fixture.0)?;
    let path = fixture.alias()?.join("guardian-state/instance.lock");
    assert_eq!(powershell_lock(&path)?.code(), Some(41));
    drop(owner);
    assert!(powershell_lock(&path)?.success());
    assert_eq!(fs::read(&path)?, b"retained marker");
    Ok(())
}
