//! Retain a live Linux backup until the replacement passes health acceptance.
//! A packaged base image cannot reproduce ordinary source updates.
use super::{ActivationJournal, Path, PathBuf, Result, atomic_write, fail,
    hash_file_with_limit, managed_child, read_bounded, validate_id, validate_sha256};
use std::collections::BTreeMap;
use std::fmt::Write;
use std::fs;
use std::os::windows::fs::MetadataExt;

const HEADER: &str = "AGENT_ROCKO_WSL_LIVE_RECOVERY\t1";
const MAX_ARCHIVE: u64 = 1024 * 1024 * 1024 * 1024;

#[derive(Debug)]
pub struct Backup {
    pub archive: PathBuf,
    pub persistent: PathBuf,
    pub recovering: bool,
    receipt_sha256: String,
}

fn plain(root: &Path, path: &Path) -> Result<()> {
    for part in path.ancestors().take_while(|part| part.starts_with(root)) {
        if fs::symlink_metadata(part)?.file_attributes() & 0x400 != 0 {
            return Err(fail("Linked Linux recovery path"));
        }
    }
    managed_child(root, path)
}

fn receipt(state: &Path, journal: &ActivationJournal) -> Result<PathBuf> {
    validate_id(&journal.transaction_id, "Linux recovery transaction")?;
    let expected = state.join("backups").join(&journal.transaction_id);
    if journal.backup_root != expected { return Err(fail("Linux recovery backup owner differs")); }
    plain(state, &expected)?;
    Ok(expected.join("wsl-live.guard"))
}

/// Both files are synced before the receipt is written, before unregister.
pub fn stage(state: &Path, journal: &ActivationJournal, archive: &Path, persistent: &Path) -> Result<()> {
    let path = receipt(state, journal)?;
    if path.exists() || path.is_symlink() { return Err(fail("Linux recovery is already staged")); }
    let root = state.join("wsl-replacement");
    let mut rows = format!("{HEADER}\nphase\tstaged\ntransaction_id\t{}\nprior_build_id\t{}\ncandidate_build_id\t{}\n",
        journal.transaction_id, journal.prior_build_id, journal.candidate_build_id);
    for (key, file) in [("archive", archive), ("persistent", persistent)] {
        plain(&root, file)?;
        if file.parent() != Some(root.as_path()) { return Err(fail("Nested Linux recovery archive")); }
        let name = file.file_name().and_then(|v| v.to_str()).ok_or_else(|| fail("Invalid recovery filename"))?;
        validate_id(name, "recovery filename")?;
        let (bytes, hash) = hash_file_with_limit(file, MAX_ARCHIVE)?;
        let _ = write!(rows, "{key}\t{name}\n{key}_bytes\t{bytes}\n{key}_sha256\t{hash}\n");
    }
    atomic_write(&path, rows.as_bytes())
}

fn validate_if_present(root: &Path, path: &Path) -> Result<bool> {
    match fs::symlink_metadata(path) {
        Ok(meta) => {
            if meta.file_type().is_symlink() || meta.file_attributes() & 0x400 != 0 {
                return Err(fail("Linked Linux recovery path"));
            }
            plain(root, path)?;
            Ok(true)
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(error) => Err(error.into()),
    }
}

fn read(state: &Path, journal: &ActivationJournal, path: &Path, verify: bool) -> Result<Option<Backup>> {
    let previous = path.with_file_name(format!(
        ".{}.previous",
        path.file_name().and_then(|v| v.to_str()).ok_or_else(|| fail("Invalid Linux recovery path"))?
    ));
    let has_live = validate_if_present(state, path)?;
    let has_previous = validate_if_present(state, &previous)?;
    if !has_live && !has_previous { return Ok(None); }
    if has_previous { super::recover_atomic_file(path)?; }
    plain(state, path)?;
    let raw = read_bounded(path, 4096)?;
    let text = std::str::from_utf8(&raw).map_err(|_| fail("Invalid Linux recovery encoding"))?;
    let mut lines = text.lines();
    if lines.next() != Some(HEADER) { return Err(fail("Invalid Linux recovery header")); }
    let mut fields = BTreeMap::new();
    for line in lines {
        let (key, value) = line.split_once('\t').ok_or_else(|| fail("Invalid Linux recovery field"))?;
        if fields.insert(key, value).is_some() { return Err(fail("Duplicate Linux recovery field")); }
    }
    let get = |key: &str| fields.get(key).copied().ok_or_else(|| fail("Missing Linux recovery field"));
    if fields.len() != 10 || !["staged","recovering"].contains(&get("phase")?) || get("transaction_id")? != journal.transaction_id
        || get("prior_build_id")? != journal.prior_build_id || get("candidate_build_id")? != journal.candidate_build_id {
        return Err(fail("Linux recovery belongs to another transaction"));
    }
    let root = state.join("wsl-replacement");
    let file = |key: &str| -> Result<PathBuf> {
        let name = get(key)?;
        validate_id(name, "recovery filename")?;
        let file = root.join(name);
        if verify || file.exists() || file.is_symlink() { plain(&root, &file)?; }
        let size: u64 = get(&format!("{key}_bytes"))?.parse().map_err(|_| fail("Invalid Linux recovery size"))?;
        let hash = get(&format!("{key}_sha256"))?;
        validate_sha256(hash, "Linux recovery digest")?;
        let prefix = if key == "archive" { "prior-" } else { "state-" };
        if !name.strip_prefix(prefix).and_then(|v| v.strip_suffix(".tar"))
            .is_some_and(|v| !v.is_empty() && v.bytes().all(|b| b.is_ascii_digit())) {
            return Err(fail("Unexpected Linux recovery archive name"));
        }
        if size == 0 || size > MAX_ARCHIVE || (verify && hash_file_with_limit(&file, MAX_ARCHIVE)? != (size, hash.to_owned())) {
            return Err(fail("Linux recovery archive changed"));
        }
        Ok(file)
    };
    let backup = Backup { archive: file("archive")?, persistent: file("persistent")?,
        recovering: get("phase")? == "recovering", receipt_sha256: super::hex_sha256(&raw)? };
    let pending = root.join("pending.guard");
    if verify && (pending.exists() || pending.is_symlink()) {
        plain(&root, &pending)?;
        let expected = format!("AGENT_ROCKO_WSL_REPLACEMENT\t1\nexpected_build_id\t{}\npersistent_archive\t{}\nrecovery_archive\t{}\n",
            journal.candidate_build_id, backup.persistent.display(), backup.archive.display());
        if read_bounded(&pending, 4096)? != expected.as_bytes() {
            return Err(fail("Interrupted Linux replacement belongs to another recovery"));
        }
    }
    Ok(Some(backup))
}

pub fn load(state: &Path, journal: &ActivationJournal) -> Result<Option<Backup>> {
    read(state, journal, &receipt(state, journal)?, true)
}

/// Seal the latest retained data before unregister. Retrying an interrupted
/// restore reuses this snapshot instead of overwriting it with a partial import.
pub fn recovering(state: &Path, journal: &ActivationJournal, backup: &Backup, persistent: &Path) -> Result<()> {
    let path = receipt(state, journal)?;
    let raw = read_bounded(&path,4096)?;
    if super::hex_sha256(&raw)? != backup.receipt_sha256 { return Err(fail("Live recovery receipt changed")); }
    let root = state.join("wsl-replacement");
    plain(&root,persistent)?;
    if persistent.parent() != Some(root.as_path()) { return Err(fail("Recovery state escaped its root")); }
    let name = persistent.file_name().and_then(|s|s.to_str()).ok_or_else(||fail("Invalid recovery state name"))?;
    if !name.strip_prefix("state-").and_then(|s|s.strip_suffix(".tar"))
        .is_some_and(|s|!s.is_empty() && s.bytes().all(|b|b.is_ascii_digit())) {
        return Err(fail("Invalid recovery state archive"));
    }
    let (bytes,hash) = hash_file_with_limit(persistent,MAX_ARCHIVE)?;
    let text = std::str::from_utf8(&raw).map_err(|_|fail("Invalid recovery text"))?;
    let mut output = String::new();
    for line in text.lines() {
        match line.split_once('\t') {
            Some(("phase",_)) => output.push_str("phase\trecovering\n"),
            Some(("persistent",_)) => { let _ = writeln!(output,"persistent\t{name}"); },
            Some(("persistent_bytes",_)) => { let _ = writeln!(output,"persistent_bytes\t{bytes}"); },
            Some(("persistent_sha256",_)) => { let _ = writeln!(output,"persistent_sha256\t{hash}"); },
            _ => { output.push_str(line);output.push('\n'); },
        }
    }
    atomic_write(&path,output.as_bytes())?;
    if persistent != backup.persistent { super::cleanup_wsl_temporary(&backup.persistent); }
    Ok(())
}

/// Acceptance is durable first. Unfinished cleanup can be retried on reopen.
pub fn discard(state: &Path, journal: &ActivationJournal) -> Result<()> {
    let live = receipt(state, journal)?;
    let retired = live.with_file_name("wsl-retired.guard");
    if !retired.exists() {
        // Cleanup never executes archive content. Avoid rereading a potentially
        // large export solely to delete its exact owned, confined paths.
        if read(state, journal, &live, false)?.is_none() { return Ok(()); }
        fs::rename(&live, &retired)?;
    }
    let backup = read(state, journal, &retired, false)?.ok_or_else(|| fail("Retired recovery receipt missing"))?;
    for path in [backup.archive, backup.persistent] {
        if path.exists() { fs::remove_file(path)?; }
    }
    fs::remove_file(retired)?;
    Ok(())
}

pub fn cleanup(state: &Path, journal: &ActivationJournal) {
    if let Err(error) = discard(state, journal) {
        let _ = super::append_event(state, "guardian.wsl-recovery.cleanup", "retained",
            &[("transaction_id", journal.transaction_id.clone()), ("error", error.to_string())]);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn live_backup_binds_transaction_and_both_archives() -> Result<()> {
        let state = crate::test_dir::test_tmp_root().join(format!("ar-live-recovery-{}-{}", std::process::id(), super::super::now_ns()?));
        let root = state.join("wsl-replacement");
        let backup_root = state.join("backups/test");
        fs::create_dir_all(&root)?;
        fs::create_dir_all(&backup_root)?;
        let journal = ActivationJournal { transaction_id:"test".into(), prior_build_id:"prior".into(),
            candidate_build_id:"candidate".into(), backup_root, phase:"activated".into(),
            handoff_path:state.join("handoff"), handoff_sha256:"a".repeat(64), request_sha256:"b".repeat(64),
            plan_sha256:"c".repeat(64), next_file_index:6, created_at_ns:1 };
        let archive = root.join("prior-1.tar");
        let persistent = root.join("state-1.tar");
        fs::write(&archive, b"old live source")?;
        fs::write(&persistent, b"persistent state")?;
        stage(&state, &journal, &archive, &persistent)?;
        assert_eq!(load(&state, &journal)?.ok_or_else(|| fail("backup missing"))?.archive, archive);
        assert!(stage(&state, &journal, &archive, &persistent).is_err());
        fs::write(root.join("pending.guard"), b"another replacement")?;
        assert!(load(&state, &journal).is_err());
        fs::remove_file(root.join("pending.guard"))?;
        let mut wrong = journal.clone(); wrong.candidate_build_id = "another".into();
        assert!(load(&state, &wrong).is_err());
        fs::write(&archive, b"tampered source")?;
        assert!(load(&state, &journal).is_err());
        assert!(persistent.exists());
        fs::write(&archive, b"old live source")?;
        let original = load(&state,&journal)?.ok_or_else(||fail("missing staged backup"))?;
        let latest = root.join("state-2.tar");fs::write(&latest,b"latest retained state")?;
        recovering(&state,&journal,&original,&latest)?;
        let replay=load(&state,&journal)?.ok_or_else(||fail("missing recovering backup"))?;
        assert!(replay.recovering);
        assert_eq!(replay.persistent,latest);
        assert!(!persistent.exists());
        discard(&state, &journal)?;
        assert!(!archive.exists() && !persistent.exists());
        assert!(load(&state, &journal)?.is_none());
        // A crash after retirement and one deletion still resumes cleanup.
        fs::write(&archive, b"old live source")?; fs::write(&persistent, b"persistent state")?;
        stage(&state, &journal, &archive, &persistent)?;
        fs::rename(receipt(&state, &journal)?, journal.backup_root.join("wsl-retired.guard"))?;
        fs::remove_file(&archive)?;
        discard(&state, &journal)?;
        assert!(!persistent.exists());
        // A crash between atomic_write's rename to .previous and moving the new receipt into place still recovers.
        fs::write(&archive, b"old live source")?; fs::write(&persistent, b"persistent state")?;
        stage(&state, &journal, &archive, &persistent)?;
        let live_path = receipt(&state, &journal)?;
        fs::rename(&live_path, journal.backup_root.join(".wsl-live.guard.previous"))?;
        let recovered = load(&state, &journal)?.ok_or_else(|| fail("missing .previous recovery backup"))?;
        assert_eq!(recovered.archive, archive);
        assert!(live_path.exists());
        discard(&state, &journal)?;
        assert!(load(&state, &journal)?.is_none());
        fs::remove_dir_all(&state)?;
        Ok(())
    }
}
