//! Record the chosen generation before import so an interrupted first start can resume.
use super::{ActiveState, Path, PathBuf, Result, WslDistroConfig, atomic_write, fail,
    managed_child, read_bounded, supported_wsl_distro, validate_id};
use std::os::windows::process::CommandExt;
use std::process::Command;
use std::io::{Seek, Write};
use std::os::windows::fs::{MetadataExt, OpenOptionsExt};
use super::helper;

#[derive(Debug, PartialEq, Eq)]
struct Pending { build: String, distro: String, generation: String }

fn parse(raw: &[u8]) -> Result<Pending> {
    let text = std::str::from_utf8(raw).map_err(|_| fail("Invalid first-import receipt"))?;
    let lines: Vec<_> = text.lines().collect();
    if lines.len() != 4 || lines[0] != "AGENT_ROCKO_FIRST_IMPORT\t1" { return Err(fail("Invalid first-import receipt")); }
    let field = |index: usize, prefix: &str| lines[index].strip_prefix(prefix).map(str::to_owned).ok_or_else(|| fail("Invalid first-import field"));
    let value = Pending { build: field(1,"build_id\t")?, distro: field(2,"distro_name\t")?, generation: field(3,"generation\t")? };
    validate_id(&value.build,"first-import build")?;
    if !supported_wsl_distro(&value.distro) || !value.generation.strip_prefix("generation-")
        .is_some_and(|tail| !tail.is_empty() && tail.len() <= 32 && tail.bytes().all(|b| b.is_ascii_digit())) {
        return Err(fail("First-import receipt is outside the owned namespace"));
    }
    Ok(value)
}

pub fn record(state: &Path, config: &WslDistroConfig, active: &ActiveState, generation: &Path) -> Result<()> {
    let name = generation.file_name().and_then(|v| v.to_str()).ok_or_else(|| fail("Invalid first-import generation"))?;
    let text = format!("AGENT_ROCKO_FIRST_IMPORT\t1\nbuild_id\t{}\ndistro_name\t{}\ngeneration\t{name}\n",active.build_id,config.distro_name);
    parse(text.as_bytes())?;
    atomic_write(&state.join("first-import.guard"),text.as_bytes())
}

pub fn pending(state: &Path) -> bool { let path = state.join("first-import.guard"); path.exists() || path.is_symlink() }

fn registration_owned(config: &WslDistroConfig, root: &Path) -> Result<()> {
    let script = r"$ErrorActionPreference='Stop'; $r=@(Get-ChildItem HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss | Get-ItemProperty | Where-Object DistributionName -CEQ $env:AR_IMPORT_DISTRO); if($r.Count -ne 1){exit 1}; $a=[IO.Path]::GetFullPath($r[0].BasePath.Replace('\\?\','')).TrimEnd('\'); $b=[IO.Path]::GetFullPath($env:AR_IMPORT_ROOT).TrimEnd('\'); if(-not $a.Equals($b,[StringComparison]::OrdinalIgnoreCase)){exit 1}";
    let status = helper::status(Command::new("powershell.exe").creation_flags(0x0800_0000)
        .args(["-NoProfile","-NonInteractive","-Command",script])
        .env("AR_IMPORT_DISTRO",&config.distro_name).env("AR_IMPORT_ROOT",root), "Checking the new Linux folder", &[])?;
    if !status.success() { return Err(fail("First-import registration belongs to another folder; nothing was initialized")); }
    Ok(())
}

/// The receipt is written before starting WSL. After an interrupted import,
/// validate a registered generation; if WSL removed it, allow a fresh import.
pub fn resume(state: &Path, config: &WslDistroConfig, active: &ActiveState) -> Result<bool> {
    if super::wsl_distribution_registered(config)? {
        initialize(state, config, active)?;
        return Ok(true);
    }
    let path = state.join("first-import.guard");
    managed_child(state, &path)?;
    let receipt = parse(&read_bounded(&path, 1024)?)?;
    if receipt.build != active.build_id || receipt.distro != config.distro_name {
        return Err(fail("First-import receipt differs from the active image"));
    }
    let root = state.join("wsl-generations").join(receipt.generation);
    // An old receipt can accompany a moved disk whose registration stayed on
    // the previous PC. Only the operation that made a partial disk can delete it.
    if root.try_exists()? {
        managed_child(state, &root)?;
        let _ = std::fs::remove_dir(&root); // empty generation only
        if root.try_exists()? {
            super::append_event(state, "guardian.wsl-import.unregistered", "retained",
                &[("folder", root.display().to_string())])?;
        }
    }
    std::fs::remove_file(path)?;
    Ok(false)
}

pub fn initialize(state: &Path, config: &WslDistroConfig, active: &ActiveState) -> Result<()> {
    let path = state.join("first-import.guard"); managed_child(state,&path)?;
    let receipt = parse(&read_bounded(&path,1024)?)?;
    if receipt.build != active.build_id || receipt.distro != config.distro_name { return Err(fail("First-import receipt differs from the active image")); }
    let root: PathBuf = state.join("wsl-generations").join(&receipt.generation);
    managed_child(state,&root)?;
    registration_owned(config,&root)?;
    let install = state.parent().ok_or_else(|| fail("Missing import envelope"))?;
    let manifest = install.join("artifact-manifest.json");
    let identity = active.files.iter().find(|file| file.relative_path == "artifact-manifest.json")
        .ok_or_else(|| fail("Import envelope identity is missing"))?;
    super::verify_identity(install, identity)?;
    if let Err(error) = validate(config, state, &root, &install.join("linux/rootfs.tar.gz"),
        &active.build_id, &manifest, &identity.sha256) {
        if error.1 == super::ErrorKind::Unconfirmed { return Err(error); }
        if !super::wsl_distribution_registered(config)? { std::fs::remove_file(&path)?; }
        return Err(error);
    }
    super::terminate_wsl(config, state)?;
    if super::wsl_installed_build_id(config)?.as_deref() != Some(active.build_id.as_str()) { return Err(fail("New image initialization did not establish its exact build identity")); }
    std::fs::remove_file(path)?;
    Ok(())
}

fn archive_tail(archive: &Path) -> Result<String> {
    let output = helper::output(Command::new(std::env::current_exe()?).arg("--guardian-archive-tail").arg(archive),
        "Checking the Linux archive", &[])?;
    if !output.status.success() { return Err(fail(super::wsl_diagnostic(&output))); }
    String::from_utf8(output.stdout).map_err(|_| fail("Unreadable archive check"))
}

/// Identical extraction checks for new images and restored backup imports.
/// Only the exact newly-created registration may be removed on failure.
pub fn validate(config: &WslDistroConfig, state: &Path, root: &Path, archive: &Path,
    build: &str, manifest: &Path, manifest_sha: &str) -> Result<()> {
    registration_owned(config, root)?;
    let mut evidence = if manifest.as_os_str().is_empty() { Vec::new() }
        else { read_bounded(manifest, super::MAX_CONTROL_BYTES)? };
    if !evidence.is_empty() && super::hex_sha256(&evidence)? != manifest_sha {
        return Err(fail("Import evidence differs from the exact verified envelope"));
    }
    if !evidence.windows(b"\"import_tail\"".len()).any(|value|value==b"\"import_tail\"") {
        // Recovery and older editions: seek over payloads on Windows, not
        // through a freshly booted Linux drive mount. Nothing is extracted.
        let tail = archive_tail(archive)?;
        let hash = build.strip_prefix("build-").unwrap_or("");
        evidence = format!("{{\"rootfs_sha256\":\"{hash}\",\"import_tail\":{tail}}}").into_bytes();
    }
    validate_evidence(config, state, root, build, &evidence)
}

/// A user's exported system can contain formats outside the metadata reader.
/// Inspect before replacing any registration, and retain RECORD/loader checks
/// when a tail cannot be represented. Published fresh images never use this.
pub fn recovery_evidence(state: &Path, archive: &Path) -> Result<Vec<u8>> {
    std::fs::File::open(archive)?;
    match archive_tail(archive) {
        Ok(tail) => Ok(format!("{{\"import_tail\":{tail}}}").into_bytes()),
        Err(error) if matches!(error.1, super::ErrorKind::Cancelled | super::ErrorKind::Unconfirmed) => Err(error),
        Err(error) => {
            super::append_event(state,"guardian.wsl-recovery.tail-unavailable","limited",
                &[("reason",error.to_string()),("checks","loader and application RECORD remain mandatory".to_owned())])?;
            Ok(b"{\"import_tail\":null}".to_vec())
        }
    }
}

pub fn clear_if_present(state: &Path) -> Result<()> {
    let path = state.join("first-import.guard");
    if !path.exists() && !path.is_symlink() {
        return Ok(());
    }
    managed_child(state, &path)?;
    match std::fs::remove_file(&path) {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(error.into()),
    }
}

pub fn validate_recovery(config: &WslDistroConfig, state: &Path, root: &Path, evidence: &[u8]) -> Result<()> {
    validate_evidence(config, state, root, "", evidence)?;
    clear_if_present(state)
}

fn validate_evidence(config: &WslDistroConfig, state: &Path, root: &Path, build: &str, evidence: &[u8]) -> Result<()> {
    registration_owned(config, root)?;
    let code = format!("{}\n{}", include_str!("../../../packaging/linux/import_completeness.py"),
        include_str!("initialize_import.py"));
    let evidence_sha = super::hex_sha256(evidence)?;
    // The loader is invoked directly only to diagnose extraction. Missing
    // links or package files are refused, never recreated.
    // A real file prevents a guest which never reads stdin from blocking the watchdog.
    let input_path = state.join(format!("import-evidence-{}.tmp", super::now_ns()?));
    let mut input = std::fs::OpenOptions::new().read(true).write(true).create_new(true)
        .custom_flags(0x0400_0000).open(input_path)?; // FILE_FLAG_DELETE_ON_CLOSE
    input.write_all(evidence)?;
    input.rewind()?;
    let result = helper::output(Command::new("wsl.exe")
        .args(["-d",&config.distro_name,"-u","root","--cd","/","--exec",
            "/usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2","--library-path",
            "/usr/local/lib:/usr/lib/x86_64-linux-gnu","/usr/local/bin/python3.14","-I","-B","-c",
            &code, if build.is_empty() { "-" } else { build }, &evidence_sha])
        .stdin(input), "Checking the new Linux installation", &[&root.join("ext4.vhdx")]);
    let output = match result {
        Ok(output) if output.status.success() => output,
        failed => {
            let error = match failed {
                Ok(output) => fail(super::wsl_diagnostic(&output)),
                Err(error) => super::GuardianError::from(error),
            };
            if error.1 == super::ErrorKind::Unconfirmed { return Err(error); }
            let detail = error.to_string();
            super::append_event(state,"guardian.wsl-import.incomplete","refused", &[("error",detail.clone())])?;
            discard_partial(state, config, root)?;
            return Err(super::GuardianError(format!("Linux import incomplete. The partial installation was removed. {detail}"), error.1));
        }
    };
    super::append_event(state,"guardian.wsl-import.validated","passed",
        &[("checks",String::from_utf8_lossy(&output.stdout).trim().to_owned())])?;
    Ok(())
}

/// Only called for a newly allocated generation. Check its exact registered
/// path again immediately before removing it; leave foreign registrations alone.
pub fn discard_partial(state: &Path, config: &WslDistroConfig, root: &Path) -> Result<()> {
    discard_with(state, root, || super::wsl_distribution_registered(config), || {
        registration_owned(config, root)?;
        super::terminate_wsl(config, state)?;
        registration_owned(config, root)?;
        super::unregister_wsl(config, state)
    })
}

pub fn discard_with(state: &Path, root: &Path, registered: impl FnOnce() -> Result<bool>,
    unregister_owned: impl FnOnce() -> Result<()>) -> Result<()> {
    let generations = state.join("wsl-generations");
    if root.parent() != Some(generations.as_path()) { return Err(fail("Unexpected import folder")); }
    if root.try_exists()? {
        managed_child(state, &generations)?;
        managed_child(&generations, root)?;
        if std::fs::symlink_metadata(root)?.file_attributes() & 0x400 != 0 {
            return Err(fail("The new Linux folder is a link"));
        }
    }
    if registered()? { unregister_owned()?; }
    if root.try_exists()? {
        let disk = root.join("ext4.vhdx");
        if disk.try_exists()? { managed_child(root, &disk)?; std::fs::remove_file(disk)?; }
        std::fs::remove_dir(root)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::{clear_if_present, parse, pending};
    #[test]
    fn first_import_receipt_is_bounded_to_an_owned_generation() {
        let good = "AGENT_ROCKO_FIRST_IMPORT\t1\nbuild_id\tbuild-abc\ndistro_name\tlinbox-Agent_Rocko_Tester\ngeneration\tgeneration-123\n";
        assert!(parse(good.as_bytes()).is_ok());
        for bad in [good.replace("generation-123","../other"),good.replace("generation-123","generation-"),good.replace("linbox-Agent_Rocko_Tester","Ubuntu"),format!("{good}extra\tbad\n")] { assert!(parse(bad.as_bytes()).is_err()); }
    }

    #[test]
    fn clear_if_present_removes_stale_receipt_after_recovery() -> super::Result<()> {
        let state = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join(format!("first-import-clear-{}-{}", std::process::id(), super::super::now_ns()?));
        std::fs::create_dir_all(&state)?;
        assert!(!pending(&state));
        clear_if_present(&state)?;
        let guard = state.join("first-import.guard");
        std::fs::write(&guard, b"AGENT_ROCKO_FIRST_IMPORT\t1\nbuild_id\tbuild-abc\ndistro_name\tlinbox-Agent_Rocko\ngeneration\tgeneration-123\n")?;
        assert!(pending(&state));
        clear_if_present(&state)?;
        assert!(!pending(&state));
        let _ = std::fs::remove_dir_all(&state);
        Ok(())
    }

    #[test]
    #[ignore="explicit small user-backup fixture; creates and removes one isolated WSL registration"]
    fn unusual_user_backup_recovery_preserves_files_and_checks_record() -> super::Result<()> {
        use std::path::PathBuf;
        let archive=PathBuf::from(std::env::var_os("AR_USER_BACKUP_FIXTURE").ok_or_else(||super::fail("Missing explicit backup fixture"))?);
        let root=PathBuf::from(std::env::var_os("AR_USER_BACKUP_TEST_ROOT").ok_or_else(||super::fail("Missing explicit owned test root"))?);
        if !root.is_absolute() || root.exists() || archive.metadata()?.len()>80*1024*1024 {
            return Err(super::fail("Recovery fixture is outside its explicit small bounds"));
        }
        let config=super::WslDistroConfig{distro_name:format!("linbox-AR-backup-format-test-{}",super::super::now_ns()?)};
        std::fs::create_dir(&root)?;
        let result=(|| -> super::Result<()> {
            super::super::recover_wsl_backup(&config,&root,&archive)?;
            let code="import os; from pathlib import Path; assert Path('/etc/agent-rocko-build-id').read_bytes()==b'preserved-backup\\n'; assert os.stat(b'/var/lib/odd-\\xff').st_size==1; s=os.stat('/var/lib/sparse.bin'); assert s.st_size==16777216 and s.st_blocks*512<s.st_size; print('backup content and sparse extent retained')";
            let output=std::process::Command::new("wsl.exe").args(["-d",&config.distro_name,"-u","root","--exec","/usr/local/bin/python3.14","-I","-B","-c",code]).output()?;
            if !output.status.success(){return Err(super::fail(String::from_utf8_lossy(&output.stderr).into_owned()));}
            let events=std::fs::read_to_string(root.join("operations.jsonl"))?;
            if !events.contains("tail-unavailable") || !events.contains("wsl-import.validated") || !events.contains("tail_members") {
                return Err(super::fail("Recovery did not record both its limit and completeness result"));
            }
            Ok(())
        })();
        if super::super::wsl_distribution_registered(&config)? {
            super::super::terminate_wsl(&config, &root)?;
            super::super::unregister_wsl(&config, &root)?;
        }
        // Retain the small log, with no registered or bootable Linux disk.
        result
    }
}
