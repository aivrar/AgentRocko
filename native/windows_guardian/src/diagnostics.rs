//! Bounded native failure evidence and conservative retired-payload retention.
use super::{Path, Result, fs, managed_child, read_bounded, parse_active, parse_journal,
            MAX_CONTROL_BYTES, load_last_journal};

fn plain_log_file(path: &Path) -> Result<()> {
    match fs::symlink_metadata(path) {
        Ok(meta) if !meta.is_file() || meta.file_type().is_symlink() => Err(super::fail("diagnostic log must be a plain file")),
        Ok(_) => Ok(()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(error.into()),
    }
}

pub fn rotate(path: &Path, threshold: u64) -> Result<()> {
    let parent = path.parent().ok_or_else(|| super::fail("diagnostic log has no parent"))?;
    if fs::symlink_metadata(parent)?.file_type().is_symlink() { return Err(super::fail("diagnostic log parent cannot be a link")); }
    plain_log_file(path)?;
    if !path.exists() || fs::metadata(path)?.len() < threshold { return Ok(()); }
    let name = path.file_name().ok_or_else(|| super::fail("diagnostic log has no name"))?.to_string_lossy();
    for index in (1..=3).rev() {
        let to = parent.join(format!("{name}.{index}"));
        plain_log_file(&to)?;
        if index == 3 && to.exists() { fs::remove_file(&to)?; }
        let from = if index == 1 { path.to_path_buf() } else { parent.join(format!("{name}.{}", index - 1)) };
        plain_log_file(&from)?;
        if from.exists() { fs::rename(from, to)?; }
    }
    Ok(())
}

/// Delete only obsolete, journal-owned rootfs archive links. Never recursively
/// delete a directory, virtual disk, active/unresolved transaction or unknown file.
pub fn prune_rootfs_backups(state: &Path) -> Result<u64> {
    if state.join("pending.guard").exists() || state.join("wsl-replacement/pending.guard").exists() {
        return Ok(0);
    }
    let transactions = state.join("transactions");
    if !transactions.is_dir() { return Ok(0); }
    managed_child(state, &transactions)?;
    let last = load_last_journal(state)?.map(|row| row.transaction_id);
    let mut completed = Vec::new();
    for (index, entry) in fs::read_dir(&transactions)?.enumerate() {
        if index >= 4096 { return Err(super::fail("retention inventory exceeds its bound")); }
        let path = entry?.path();
        managed_child(&transactions, &path)?;
        if path.extension().is_none_or(|ext| ext != "guard") { continue; }
        let row = parse_journal(&read_bounded(&path, MAX_CONTROL_BYTES)?)?;
        if !matches!(row.phase.as_str(), "completed" | "rolled_back") { continue; }
        let owned = state.join("backups").join(&row.transaction_id);
        if row.backup_root != owned { return Err(super::fail("backup retention ownership mismatch")); }
        completed.push(row);
    }
    completed.sort_by_key(|row| std::cmp::Reverse(row.created_at_ns));
    let mut removed = 0;
    for row in completed.iter().skip(2) {
        if last.as_ref() == Some(&row.transaction_id) { continue; }
        let root = &row.backup_root;
        if !root.exists() { continue; }
        managed_child(state, root)?;
        let archive = root.join("linux/rootfs.tar.gz");
        if !archive.exists() { continue; }
        managed_child(root, &archive)?;
        managed_child(root, &root.join("active.guard"))?;
        let prior = parse_active(&read_bounded(&root.join("active.guard"), MAX_CONTROL_BYTES)?)?;
        if prior.build_id != row.prior_build_id { return Err(super::fail("retired backup identity mismatch")); }
        // Link removal may reclaim no physical bytes while build/ retains its
        // other hard link. Report links removed, never invented space savings.
        fs::remove_file(archive)?;
        removed += 1;
    }
    Ok(removed)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn diagnostics_rotate_three_attempts_and_preserve_small_active_file() -> Result<()> {
        let root = crate::test_dir::test_tmp_root().join(format!("ar-diagnostic-{}", super::super::now_ns()?));
        fs::create_dir_all(&root)?;
        let log = root.join("startup.log");
        for index in 0..5 { fs::write(&log, index.to_string())?; rotate(&log, 0)?; }
        assert_eq!(fs::read_to_string(root.join("startup.log.1"))?, "4");
        assert_eq!(fs::read_to_string(root.join("startup.log.3"))?, "2");
        fs::write(&log, "current")?; rotate(&log, 100)?;
        assert_eq!(fs::read_to_string(&log)?, "current");
        // All removals are explicit files within this unique test directory.
        for name in ["startup.log", "startup.log.1", "startup.log.2", "startup.log.3"] { fs::remove_file(root.join(name))?; }
        fs::remove_dir(root)?;
        Ok(())
    }

    #[test]
    fn retention_preserves_recent_pending_and_last_rollback_links() -> Result<()> {
        let root = crate::test_dir::test_tmp_root().join(format!("ar-retention-{}", super::super::now_ns()?));
        fs::create_dir_all(root.join("transactions"))?;
        for number in 1..=4 {
            let id = format!("transaction-{number}");
            let backup = root.join("backups").join(&id);
            fs::create_dir_all(backup.join("linux"))?;
            fs::write(backup.join("linux/rootfs.tar.gz"), b"archive")?;
            let archive_sha256 = super::super::hex_sha256(b"archive")?;
            let active = super::super::ActiveState {
                build_id: format!("build-old-{number}"), activated_at_ns: 1,
                health_host: "127.0.0.1".to_owned(), health_port: 10190,
                health_timeout_ms: 1000, max_restart_attempts: 1,
                files: super::super::ENVELOPE_PATHS.iter().map(|name| super::super::FileIdentity {
                    relative_path: (*name).to_owned(), bytes: 7, sha256: archive_sha256.clone(),
                }).collect(),
            };
            fs::write(backup.join("active.guard"), super::super::active_content(&active))?;
            let journal = super::super::ActivationJournal {
                transaction_id: id.clone(), request_sha256: "a".repeat(64), plan_sha256: "b".repeat(64),
                prior_build_id: active.build_id, candidate_build_id: format!("build-new-{number}"),
                phase: "completed".to_owned(), next_file_index: 6, backup_root: backup,
                handoff_path: root.join(format!("handoff-{number}.json")), handoff_sha256: "c".repeat(64),
                created_at_ns: number,
            };
            let bytes = super::super::journal_content(&journal);
            fs::write(root.join("transactions").join(format!("{id}.guard")), &bytes)?;
            if number == 1 { fs::write(root.join("last-transaction.guard"), &bytes)?; }
        }
        fs::write(root.join("pending.guard"), b"pending")?;
        assert_eq!(prune_rootfs_backups(&root)?, 0);
        fs::remove_file(root.join("pending.guard"))?;
        // Retained build copies can still share the old archive's physical bytes.
        fs::hard_link(root.join("backups/transaction-2/linux/rootfs.tar.gz"), root.join("retained-build-link"))?;
        assert_eq!(prune_rootfs_backups(&root)?, 1);
        assert!(!root.join("backups/transaction-2/linux/rootfs.tar.gz").exists());
        for number in [1, 3, 4] { assert!(root.join(format!("backups/transaction-{number}/linux/rootfs.tar.gz")).exists()); }
        assert_eq!(fs::read(root.join("retained-build-link"))?, b"archive");
        assert_eq!(prune_rootfs_backups(&root)?, 0);
        assert_eq!(root.canonicalize()?.parent(), Some(crate::test_dir::test_tmp_root().canonicalize()?.as_path()));
        fs::remove_dir_all(root)?;
        Ok(())
    }
}
