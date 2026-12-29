//! Optional portable model VHD; model bytes never enter the runtime envelope.
use super::{Path, Result, WslDistroConfig, fail, managed_child, read_bounded, startup_status::Status, windows_seam::Seam};
use std::os::windows::process::CommandExt;
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

#[derive(Debug, PartialEq, Eq)]
pub struct Volume {
    pub id: String,
    pub uuid: String,
}

fn parse(raw: &[u8]) -> Result<Volume> {
    parse_volume(raw, "AGENT_ROCKO_MODEL_VOLUME\t1")
}

pub fn parse_volume(raw: &[u8], header: &str) -> Result<Volume> {
    let text = std::str::from_utf8(raw).map_err(|_| fail("Invalid model-volume encoding"))?;
    let lines: Vec<_> = text.lines().collect();
    if lines.len() != 3 || lines[0] != header {
        return Err(fail("Invalid model-volume configuration"));
    }
    let id = lines[1].strip_prefix("volume_id\t").ok_or_else(|| fail("Missing volume ID"))?;
    let uuid = lines[2].strip_prefix("filesystem_uuid\t").ok_or_else(|| fail("Missing filesystem UUID"))?;
    let hex = |value: &str| value.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b));
    let groups: Vec<_> = uuid.split('-').collect();
    if id.len() != 32 || !hex(id) || groups.len() != 5
        || groups.iter().zip([8, 4, 4, 4, 12]).any(|(s, len)| s.len() != len || !hex(s))
    {
        return Err(fail("Invalid model-volume identity"));
    }
    Ok(Volume { id: id.into(), uuid: uuid.into() })
}

fn bounded(mut command: Command) -> Result<bool> {
    command.creation_flags(0x0800_0000).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::inherit());
    let mut child = command.spawn()?;
    let deadline = Instant::now() + Duration::from_mins(5);
    loop {
        if let Some(status) = child.try_wait()? {
            return Ok(status.success());
        }
        if Instant::now() >= deadline {
            child.kill()?;
            child.wait()?;
            return Err(fail("Model-volume attachment timed out; application was not started"));
        }
        thread::sleep(Duration::from_millis(100));
    }
}

fn linux(config: &WslDistroConfig, volume: &Volume, action: &str) -> Result<Command> {
    let mut command = super::wsl_command()?;
    command.args(["-d", &config.distro_name, "-u", "root", "--exec",
        "/usr/local/bin/python3.14", "-I", "-B",
        "/usr/local/share/agent-rocko/source/packaging/linux/model_volume.py", action,
        "--volume-id", &volume.id, "--filesystem-uuid", &volume.uuid]);
    Ok(command)
}

fn windows(root: &Path, action: &str) -> Result<Command> {
    let helper = root.join("packaging/windows/manage_model_storage.ps1");
    managed_child(root, &helper)?;
    let mut command = super::powershell_command()?;
    command.args(["-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]).arg(helper)
        .arg("-InstallRoot").arg(root).arg("-Action").arg(action);
    Ok(command)
}

/// Binds the model folders. The caller runs `prepare` first, in its own order
/// (model disk, then runtime disk, then these binds), so it is not repeated here.
pub fn attach(root: &Path, config: &WslDistroConfig) -> Result<()> {
    let control = root.join("storage/models.guard");
    let volume = parse(&read_bounded(&control, 1024)?)?;
    if !bounded(linux(config, &volume, "bind")?)? {
        return Err(fail("Model-volume binding refused; application was not started"));
    }
    Ok(())
}

/// The elevated preparation ran and failed. A declined Windows prompt never gets here (`elevation::prepare` reports
/// it). On a brand-new installation there is nothing to migrate and no model to keep, so say so plainly.
const fn prepare_failed(first: bool) -> &'static str {
    if first {
        "Agent Rocko could not create its portable model disk, so it did not start. Nothing was removed. \
         Open Agent Rocko again to try once more and check guardian-state/model-storage.log for details."
    } else {
        "Prepare/migrate portable model storage before startup; no existing models were removed"
    }
}

/// Prepare alone can take as long as the user or the drive needs. Wait for the single elevated operation to finish.
pub fn prepare_if_missing(root: &Path, run: impl FnOnce(bool, &mut dyn Seam) -> Result<Option<i32>>,
    seam: &mut dyn Seam) -> Result<Volume> {
    let control = root.join("storage/models.guard");
    let read_guard = || {
        managed_child(root, &control)?;
        parse(&read_bounded(&control, 1024)?)
    };
    let absent = |path: &Path| std::fs::symlink_metadata(path)
        .is_err_and(|err| err.kind() == std::io::ErrorKind::NotFound);
    if !absent(&control) {
        return read_guard();
    }
    let first = ["storage/models.vhdx", "storage/models.pending.json", "guardian-state/options.guard"]
        .iter().all(|name| absent(&root.join(name)));
    let before = first.then(|| super::approve_once::homes(seam));
    let code = run(first, seam)?;
    if !(code == Some(0) || first && matches!(code, Some(2 | 3))) {
        return Err(fail(prepare_failed(first)));
    }
    let volume = read_guard()?;
    if let Some(before) = before && code != Some(3) {
        super::approve_once::record_removals(root, &before, seam);
        super::options::record_first_prepare(root, code == Some(0), seam);
    }
    Ok(volume)
}

/// Attach disks first so runtime and model directory bindings stay ordered.
/// A missing attachment asks Windows through the guardian's own prompt (P3).
pub fn prepare(root: &Path, config: &WslDistroConfig, feedback: Option<&Status>) -> Result<()> {
    const APPROVAL: &str = "Approve once to create the model disk and let Agent Rocko connect it at later starts \
        without asking again. Turn this off in Settings.";
    let volume = prepare_if_missing(root, |first, _| {
        if super::LAUNCH.load(std::sync::atomic::Ordering::Relaxed) == super::LAUNCH_AUTO_CHILD {
            return Err(super::cancelled("Open Agent Rocko yourself to approve preparing the model disk."));
        }
        let explanation = if first { Status::explain(feedback, APPROVAL)? } else { None };
        super::elevation::prepare(root, first, explanation.as_ref().or(feedback))
    }, &mut super::windows_seam::Real)?;
    let image = root.join("storage/models.vhdx");
    managed_child(root, &image)?;
    if !image.is_file() {
        return Err(fail("Portable model disk is missing: storage/models.vhdx"));
    }
    if !bounded(linux(config, &volume, "inspect")?)? {
        super::elevation::attach(root, false, feedback)?;
        if !bounded(linux(config, &volume, "inspect")?)? {
            return Err(fail("Cannot attach the portable ext4 model disk; check WSL mount permissions and storage"));
        }
    }
    Ok(())
}

pub fn detach(root: &Path, config: &WslDistroConfig) -> Result<()> {
    let control = root.join("storage/models.guard");
    if !control.exists() && !control.is_symlink() {
        return Ok(());
    }
    managed_child(root, &control)?;
    let volume = parse(&read_bounded(&control, 1024)?)?;
    let directory = root.join("storage");
    managed_child(root, &directory.join("models.vhdx"))?;
    detach_checked(|action| match action {
        "inspect" | "unbind" => bounded(linux(config, &volume, action)?),
        _ => bounded(windows(root, "Detach")?),
    })
}

fn detach_checked(mut execute: impl FnMut(&str) -> Result<bool>) -> Result<()> {
    if !execute("inspect")? {
        return Err(fail("Model disk inspection failed; detachment is unconfirmed. Do not move the portable folder yet"));
    }
    if !execute("unbind")? {
        return Err(fail("Model storage remains in use; it was not detached"));
    }
    if !execute("detach")? {
        return Err(fail("Could not detach the owned model VHD; do not move its file yet"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::parse;

    #[test]
    fn identity_is_portable_and_contains_no_host_paths() -> super::Result<()> {
        let parsed = parse(b"AGENT_ROCKO_MODEL_VOLUME\t1\nvolume_id\t0123456789abcdef0123456789abcdef\nfilesystem_uuid\t01234567-89ab-cdef-0123-456789abcdef\n")?;
        assert_eq!(parsed.id.len(), 32);
        assert_eq!(parsed.uuid.len(), 36);
        Ok(())
    }

    #[test]
    fn malformed_or_extra_fields_are_refused() {
        let good = "AGENT_ROCKO_MODEL_VOLUME\t1\nvolume_id\t0123456789abcdef0123456789abcdef\nfilesystem_uuid\t01234567-89ab-cdef-0123-456789abcdef\n";
        for bad in [good.replace("volume_id", "path"), good.replace("01234567-", "bad-"),
            good.replace("0123456789abcdef0123456789abcdef", "../../outside"), format!("{good}extra\tvalue\n")]
        {
            assert!(parse(bad.as_bytes()).is_err());
        }
    }

    #[test]
    fn failed_inspection_or_unbind_never_reports_detachment() -> super::Result<()> {
        for failed in ["inspect", "unbind", "detach"] {
            let mut calls = Vec::new();
            let result = super::detach_checked(|action| {
                calls.push(action.to_owned());
                Ok(action != failed)
            });
            assert!(result.is_err(), "failure must be reported");
            let error = result.err().map(|error| error.to_string()).unwrap_or_default();
            assert_eq!(calls.last().map(String::as_str), Some(failed));
            if failed == "inspect" {
                assert!(error.contains("unconfirmed"));
                assert_eq!(calls, ["inspect"]);
            }
        }
        let mut calls = Vec::new();
        super::detach_checked(|action| {
            calls.push(action.to_owned());
            Ok(true)
        })?;
        assert_eq!(calls, ["inspect", "unbind", "detach"]);
        Ok(())
    }
}
