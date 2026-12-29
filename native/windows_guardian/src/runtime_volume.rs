//! A separately owned optional runtime disk; absence is allowed only unconfigured.
use super::{Path, Result, WslDistroConfig, fail, managed_child, read_bounded};
use super::model_volume::{Volume, parse_volume};
use std::os::windows::process::CommandExt;
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

const HEADER: &str = "AGENT_ROCKO_RUNTIME_VOLUME\t1";

pub fn checked_volume(root: &Path) -> Result<Option<Volume>> {
    let control = root.join("storage/runtimes.guard");
    if !control.exists() && !control.is_symlink() { return Ok(None); }
    managed_child(root, &control)?;
    let volume = parse_volume(&read_bounded(&control, 1024)?, HEADER)?;
    let image = root.join("storage/runtimes.vhdx");
    managed_child(root, &image)?;
    if !image.is_file() { return Err(fail("Configured runtime disk is missing: storage/runtimes.vhdx. No app-disk fallback is allowed")); }
    Ok(Some(volume))
}

fn bounded(mut command: Command) -> Result<bool> {
    command.creation_flags(0x0800_0000).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::inherit());
    let mut child = command.spawn()?;
    let deadline = Instant::now() + Duration::from_mins(5);
    loop {
        if let Some(status) = child.try_wait()? { return Ok(status.success()); }
        if Instant::now() >= deadline {
            child.kill()?; child.wait()?;
            return Err(fail("Runtime storage operation timed out; startup or detachment is unconfirmed"));
        }
        thread::sleep(Duration::from_millis(100));
    }
}

pub fn helper_code() -> String {
    [include_str!("../../../src/agent_rocko/source_tree_identity.py"), "\n",
        include_str!("../../../src/agent_rocko/runtime_storage.py"), "\nruntime_storage_main()\n"].concat()
}

fn linux(config: &WslDistroConfig, volume: &Volume, action: &str) -> Result<Command> {
    // Fixed embedded code works with old images; never import the app to mount it.
    let script = helper_code();
    let mut command = super::wsl_command()?;
    command.args(["-d", &config.distro_name, "-u", "root", "--exec",
        "/usr/local/bin/python3.14", "-I", "-B", "-c", &script, action,
        "--volume-id", &volume.id, "--filesystem-uuid", &volume.uuid]);
    Ok(command)
}

/// A missing attachment asks Windows through the guardian's own prompt (P3).
pub fn attach(root: &Path, config: &WslDistroConfig, feedback: Option<&super::startup_status::Status>) -> Result<()> {
    let Some(volume) = checked_volume(root)? else { return Ok(()); };
    if !bounded(linux(config, &volume, "inspect")?)? {
        super::elevation::attach(root, true, feedback)?;
        if !bounded(linux(config, &volume, "inspect")?)? {
            return Err(fail("Cannot attach the configured runtime disk. Existing software was preserved; startup was refused"));
        }
    }
    if !bounded(linux(config, &volume, "bind")?)? { return Err(fail("Runtime directory binding refused; startup was not attempted")); }
    Ok(())
}

pub fn detach(root: &Path, config: &WslDistroConfig) -> Result<()> {
    let Some(volume) = checked_volume(root)? else { return Ok(()); };
    if !bounded(linux(config, &volume, "inspect")?)? || !bounded(linux(config, &volume, "unbind")?)? {
        return Err(fail("Runtime storage remains in use or its identity differs; do not move the portable folder"));
    }
    let directory = root.join("storage");
    managed_child(root, &directory.join("runtimes.vhdx"))?;
    let mut command = super::wsl_command()?;
    command.current_dir(directory).args(["--unmount", "runtimes.vhdx"]);
    if !bounded(command)? { return Err(fail("Runtime disk detachment is unconfirmed; do not move its file")); }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn runtime_header_cannot_be_confused_with_a_model_volume() {
        let body = format!("{HEADER}\nvolume_id\t{}\nfilesystem_uuid\t01234567-89ab-cdef-0123-456789abcdef\n", "a".repeat(32));
        assert!(parse_volume(body.as_bytes(), HEADER).is_ok());
        assert!(parse_volume(body.as_bytes(), "AGENT_ROCKO_MODEL_VOLUME\t1").is_err());
    }

    #[test]
    fn embedded_storage_scripts_fit_the_windows_command_line_and_report_their_exact_hashes() -> super::super::Result<()> {
        for code in [helper_code(), super::super::persistent_archive_code()] {
            let conservative_quoted_units = code.encode_utf16().count()
                + code.matches('\\').count() + code.matches('"').count();
            assert!(conservative_quoted_units < 30_000);
        }
        let capabilities = super::super::storage_capabilities_json()?;
        assert!(capabilities.contains(&super::super::hex_sha256(helper_code().as_bytes())?));
        assert!(capabilities.contains(&super::super::hex_sha256(super::super::persistent_archive_code().as_bytes())?));
        assert!(capabilities.starts_with("{\"schema\":1,"));
        Ok(())
    }
}
