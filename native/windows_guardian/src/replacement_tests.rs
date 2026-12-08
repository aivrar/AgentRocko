use super::{
    ActivationJournal, ActiveState, ENVELOPE_PATHS, Result, active_content, fail, inspect_envelope,
    journal_content, load_last_journal, now_ns, read_active, recover_incomplete, switch_one_file,
    verified_prior_wsl_image, verify_active, verify_switched_envelope, write_journal,
};
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};

static NEXT_FIXTURE: AtomicU64 = AtomicU64::new(0);

struct ReplacementFixture {
    root: PathBuf,
    installed: PathBuf,
    state: PathBuf,
    backup: PathBuf,
    prior: ActiveState,
    candidate: ActiveState,
    journal: ActivationJournal,
}

impl ReplacementFixture {
    fn new() -> Result<Self> {
        let root = crate::test_dir::test_tmp_root().join(format!(
            "agent-rocko-guardian-replacement-test-{}-{}-{}",
            std::process::id(),
            now_ns()?,
            NEXT_FIXTURE.fetch_add(1, Ordering::Relaxed),
        ));
        fs::create_dir(&root)?;
        let installed = root.join("installed");
        let state = root.join("state");
        let backup = state.join("backups").join("transaction-test");
        let staged = state.join("staging").join("transaction-test");
        for directory in [&installed, &backup, &staged] {
            fs::create_dir_all(directory.join("linux"))?;
            for relative in ENVELOPE_PATHS {
                let bytes = if directory == &staged {
                    b"new-data"
                } else {
                    b"old-data"
                };
                fs::write(directory.join(relative), bytes)?;
            }
        }
        let prior = inspect_envelope(&installed, "build-prior")?;
        let candidate = inspect_envelope(&staged, "build-candidate")?;
        fs::write(state.join("active.guard"), active_content(&prior))?;
        fs::write(backup.join("active.guard"), active_content(&prior))?;
        let mut journal = ActivationJournal {
            transaction_id: "transaction-test".to_owned(),
            request_sha256: "1".repeat(64),
            plan_sha256: "2".repeat(64),
            prior_build_id: prior.build_id.clone(),
            candidate_build_id: candidate.build_id.clone(),
            phase: "switching".to_owned(),
            next_file_index: 0,
            backup_root: backup.clone(),
            handoff_path: state.join("handoff.json"),
            handoff_sha256: "3".repeat(64),
            created_at_ns: now_ns()?,
        };
        write_journal(&state, &journal)?;
        for (index, identity) in candidate.files.iter().enumerate() {
            switch_one_file(&installed, &staged, identity)?;
            journal.next_file_index = index + 1;
            write_journal(&state, &journal)?;
        }
        Ok(Self {
            root,
            installed,
            state,
            backup,
            prior,
            candidate,
            journal,
        })
    }

    fn verify_final(&mut self) -> Result<()> {
        verify_switched_envelope(
            &self.installed,
            &self.state,
            &self.candidate,
            &mut self.journal,
        )
    }

    fn content_addressed_prior(&mut self) -> Result<()> {
        let image = self
            .prior
            .files
            .iter()
            .find(|file| file.relative_path == "linux/rootfs.tar.gz")
            .ok_or_else(|| fail("fixture image missing"))?;
        self.prior.build_id = format!("build-{}", image.sha256);
        self.journal.prior_build_id.clone_from(&self.prior.build_id);
        "activated".clone_into(&mut self.journal.phase);
        fs::write(
            self.backup.join("active.guard"),
            active_content(&self.prior),
        )?;
        fs::write(
            self.state.join("last-transaction.guard"),
            journal_content(&self.journal),
        )?;
        Ok(())
    }
}

impl Drop for ReplacementFixture {
    fn drop(&mut self) {
        // This exact newly-created test directory is owned by this fixture.
        let _ = fs::remove_dir_all(&self.root);
    }
}

#[test]
fn replacement_final_bytes_verified_before_activation() -> Result<()> {
    let mut fixture = ReplacementFixture::new()?;
    fixture.verify_final()?;
    verify_active(&fixture.installed, &fixture.candidate)?;
    assert_eq!(fixture.journal.phase, "switching");
    assert_eq!(read_active(&fixture.state)?, fixture.prior);
    Ok(())
}

#[test]
fn replacement_final_same_length_tamper_rolls_back_immediately() -> Result<()> {
    let mut fixture = ReplacementFixture::new()?;
    fs::write(fixture.installed.join("linux/rootfs.tar.gz"), b"bad-data")?;
    let error = fixture
        .verify_final()
        .err()
        .ok_or_else(|| fail("tampered final bytes were accepted"))?;
    assert!(
        error
            .to_string()
            .contains("final verification failed and rolled back")
    );
    assert_eq!(fixture.journal.phase, "rolled_back");
    assert_eq!(read_active(&fixture.state)?, fixture.prior);
    verify_active(&fixture.installed, &fixture.prior)?;
    let durable =
        load_last_journal(&fixture.state)?.ok_or_else(|| fail("rollback journal missing"))?;
    assert_eq!(durable.phase, "rolled_back");
    recover_incomplete(&fixture.installed, &fixture.state)?;
    verify_active(&fixture.installed, &fixture.prior)?;
    Ok(())
}

#[test]
fn replacement_final_tamper_with_bad_backup_preserves_recovery_journal() -> Result<()> {
    let mut fixture = ReplacementFixture::new()?;
    fs::write(fixture.installed.join("linux/rootfs.tar.gz"), b"bad-data")?;
    fs::write(fixture.backup.join("linux/rootfs.tar.gz"), b"bad-back")?;
    assert!(fixture.verify_final().is_err());
    assert_eq!(fixture.journal.phase, "rolling_back");
    assert_eq!(read_active(&fixture.state)?, fixture.prior);
    assert!(recover_incomplete(&fixture.installed, &fixture.state).is_err());
    // Recovering the exact retained backup permits the existing next-start repair.
    fs::write(fixture.backup.join("linux/rootfs.tar.gz"), b"old-data")?;
    recover_incomplete(&fixture.installed, &fixture.state)?;
    verify_active(&fixture.installed, &fixture.prior)?;
    let durable =
        load_last_journal(&fixture.state)?.ok_or_else(|| fail("recovery journal missing"))?;
    assert_eq!(durable.phase, "rolled_back");
    Ok(())
}

#[test]
fn verified_prior_image_reuses_exact_retained_envelope_without_export() -> Result<()> {
    let mut fixture = ReplacementFixture::new()?;
    fixture.content_addressed_prior()?;
    assert_eq!(
        verified_prior_wsl_image(
            &fixture.state,
            &fixture.candidate,
            Some(&fixture.prior.build_id)
        )?,
        Some((
            fixture.backup.join("linux/rootfs.tar.gz"),
            fixture.prior.build_id.clone()
        ))
    );
    assert!(!fixture.state.join("wsl-replacement").exists());
    Ok(())
}

#[test]
fn interrupted_wsl_replacement_blocks_before_starting_or_importing_any_distro() -> Result<()> {
    let fixture = ReplacementFixture::new()?;
    let replacement = fixture.state.join("wsl-replacement");
    fs::create_dir(&replacement)?;
    let pending = replacement.join("pending.guard");
    let archive = replacement.join("state-retained.tar");
    fs::write(&pending, b"interrupted replacement")?;
    fs::write(&archive, b"retained user data")?;
    // The guard must refuse before even consulting WSL. This name deliberately
    // does not identify the normal app or any test distro.
    let config = super::WslDistroConfig {
        distro_name: "must-not-be-consulted".to_owned(),
    };
    let error = super::ensure_wsl_generation(
        &fixture.installed,
        &fixture.state,
        &fixture.candidate,
        &config,
        None,
    )
    .err()
    .ok_or_else(|| fail("an interrupted replacement must not reach runtime startup"))?;
    assert!(error.to_string().contains("interrupted WSL replacement"));
    assert_eq!(fs::read(&pending)?, b"interrupted replacement");
    assert_eq!(fs::read(&archive)?, b"retained user data");
    assert!(!fixture.state.join("wsl").exists());
    Ok(())
}

#[test]
fn verified_prior_image_corruption_blocks_before_any_wsl_mutation() -> Result<()> {
    let mut fixture = ReplacementFixture::new()?;
    fixture.content_addressed_prior()?;
    fs::write(fixture.backup.join("linux/rootfs.tar.gz"), b"bad-data")?;
    assert!(
        verified_prior_wsl_image(
            &fixture.state,
            &fixture.candidate,
            Some(&fixture.prior.build_id)
        )
        .is_err()
    );
    assert!(!fixture.state.join("wsl-replacement").exists());
    assert_eq!(
        fs::read(fixture.backup.join("linux/rootfs.tar.gz"))?,
        b"bad-data"
    );
    Ok(())
}

#[test]
fn verified_prior_image_does_not_guess_missing_or_unrelated_runtime_identity() -> Result<()> {
    let mut fixture = ReplacementFixture::new()?;
    fixture.content_addressed_prior()?;
    for installed in [None, Some("build-unrelated")] {
        assert!(verified_prior_wsl_image(&fixture.state, &fixture.candidate, installed)?.is_none());
    }
    let mut other = fixture.candidate.clone();
    "build-other-candidate".clone_into(&mut other.build_id);
    assert!(
        verified_prior_wsl_image(&fixture.state, &other, Some(&fixture.prior.build_id))?.is_none()
    );
    Ok(())
}

#[test]
fn verified_prior_image_keeps_legacy_fallback_and_rejects_relocated_backup() -> Result<()> {
    let mut fixture = ReplacementFixture::new()?;
    assert!(
        verified_prior_wsl_image(
            &fixture.state,
            &fixture.candidate,
            Some(&fixture.prior.build_id)
        )?
        .is_none()
    );
    "activated".clone_into(&mut fixture.journal.phase);
    fs::write(
        fixture.state.join("last-transaction.guard"),
        journal_content(&fixture.journal),
    )?;
    assert!(
        verified_prior_wsl_image(
            &fixture.state,
            &fixture.candidate,
            Some(&fixture.prior.build_id)
        )?
        .is_none()
    );
    fixture.content_addressed_prior()?;
    fixture.journal.backup_root = fixture.root.clone();
    fs::write(
        fixture.state.join("last-transaction.guard"),
        journal_content(&fixture.journal),
    )?;
    assert!(
        verified_prior_wsl_image(
            &fixture.state,
            &fixture.candidate,
            Some(&fixture.prior.build_id)
        )
        .is_err()
    );
    Ok(())
}

#[cfg(windows)]
#[test]
#[ignore = "requires an explicit qualified image and one isolated WSL recovery fixture"]
fn verified_prior_image_real_wsl_recovery_preserves_state_and_identity() -> Result<()> {
    let required = |name| {
        std::env::var(name).map_err(|_| fail(format!("missing explicit test input: {name}")))
    };
    let image = PathBuf::from(required("AR_GUARDIAN_RECOVERY_TEST_IMAGE")?);
    let archive = PathBuf::from(required("AR_GUARDIAN_RECOVERY_TEST_STATE")?);
    let image_hash = required("AR_GUARDIAN_RECOVERY_TEST_IMAGE_SHA256")?;
    let archive_hash = required("AR_GUARDIAN_RECOVERY_TEST_STATE_SHA256")?;
    let (archive_bytes, observed_archive) = super::hash_file(&archive)?;
    if archive_bytes > 65536 || observed_archive != archive_hash {
        return Err(fail(
            "recovery fixture archive differs from the explicit test input",
        ));
    }
    if super::hash_file(&image)?.1 != image_hash {
        return Err(fail(
            "recovery image differs from the explicit qualified digest",
        ));
    }
    let build_id = format!("build-{image_hash}");
    let unique = format!("{}-{}", std::process::id(), now_ns()?);
    let config = super::WslDistroConfig {
        distro_name: format!("linbox-AR-recovery-test-{unique}"),
    };
    if super::wsl_distribution_registered(&config)? {
        return Err(fail("isolated recovery fixture distro already exists"));
    }
    let temp_root = crate::test_dir::test_tmp_root().canonicalize()?;
    let root = temp_root.join(format!("agent-rocko-recovery-test-{unique}"));
    fs::create_dir(&root)?;
    let result = (|| -> Result<()> {
        super::recover_verified_wsl_image(&config, &root, &image, &build_id, &archive)?;
        let output = std::process::Command::new("wsl.exe")
            .args([
                "--distribution",
                &config.distro_name,
                "--user",
                "root",
                "--exec",
                "/bin/cat",
                "/etc/agent-rocko-build-id",
                "/var/lib/agent-rocko/guardian-recovery-probe.txt",
            ])
            .output()?;
        if !output.status.success()
            || output.stdout != format!("{build_id}\nretained-recovery-fixture\n").as_bytes()
        {
            return Err(fail(
                "real WSL recovery did not retain exact state and identity",
            ));
        }
        Ok(())
    })();
    // Only this uniquely named test distro and exclusively created directory
    // belong to this fixture. Failed unregister leaves the directory retained.
    if super::wsl_distribution_registered(&config)? {
        super::terminate_wsl(&config, &root)?;
        super::unregister_wsl(&config, &root)?;
    }
    if root.canonicalize()? != root || root.parent() != Some(temp_root.as_path()) {
        return Err(fail(
            "owned recovery fixture directory changed before cleanup",
        ));
    }
    fs::remove_dir_all(&root)?;
    result
}

#[test]
fn accepted_replacement_refuses_rollback_without_touching_retained_state() -> Result<()> {
    for phase in ["health_verified", "completed"] {
        let mut fixture = ReplacementFixture::new()?;
        phase.clone_into(&mut fixture.journal.phase);
        fs::write(fixture.state.join("active.guard"), active_content(&fixture.candidate))?;
        write_journal(&fixture.state, &fixture.journal)?;
        fs::write(fixture.state.join("last-transaction.guard"), journal_content(&fixture.journal))?;
        let retained = fixture.state.join("conversation.fixture");
        fs::write(&retained, b"accepted build's newer conversation data")?;
        let original_journal = fixture.journal.clone();
        let error = super::rollback_transaction(
            &fixture.installed, &fixture.state, &mut fixture.journal,
        ).err().ok_or_else(|| fail("accepted replacement was rolled back"))?;
        assert!(error.to_string().contains("compatible recovery is required"));
        assert_eq!(fixture.journal, original_journal);
        assert_eq!(read_active(&fixture.state)?, fixture.candidate);
        assert_eq!(load_last_journal(&fixture.state)?, Some(original_journal));
        verify_active(&fixture.installed, &fixture.candidate)?;
        verify_active(&fixture.backup, &fixture.prior)?;
        assert_eq!(fs::read(&retained)?, b"accepted build's newer conversation data");
        recover_incomplete(&fixture.installed, &fixture.state)?;
        assert_eq!(read_active(&fixture.state)?, fixture.candidate);
    }
    Ok(())
}

#[test]
fn unaccepted_activation_still_rolls_back_to_verified_prior() -> Result<()> {
    let mut fixture = ReplacementFixture::new()?;
    "activated".clone_into(&mut fixture.journal.phase);
    fs::write(fixture.state.join("active.guard"), active_content(&fixture.candidate))?;
    super::rollback_transaction(&fixture.installed, &fixture.state, &mut fixture.journal)?;
    assert_eq!(read_active(&fixture.state)?, fixture.prior);
    assert_eq!(fixture.journal.phase, "rolled_back");
    verify_active(&fixture.installed, &fixture.prior)?;
    Ok(())
}

#[test]
fn superseded_transaction_cannot_roll_back_a_later_active_build() -> Result<()> {
    for (phase, refusal) in [
        ("activated", "a later build is active"),
        ("rolled_back", "already rolled back"),
    ] {
        let mut fixture = ReplacementFixture::new()?;
        phase.clone_into(&mut fixture.journal.phase);
        write_journal(&fixture.state, &fixture.journal)?;
        // A later replacement now owns the installation and its retained data.
        let mut later = fixture.candidate.clone();
        "build-later".clone_into(&mut later.build_id);
        fs::write(fixture.state.join("active.guard"), active_content(&later))?;
        let original_journal = fixture.journal.clone();
        let error =
            super::rollback_transaction(&fixture.installed, &fixture.state, &mut fixture.journal)
                .err()
                .ok_or_else(|| fail("superseded transaction rolled back a later build"))?;
        assert!(error.to_string().contains(refusal), "{error}");
        assert_eq!(fixture.journal, original_journal);
        assert_eq!(read_active(&fixture.state)?, later);
        verify_active(&fixture.installed, &later)?;
    }
    Ok(())
}

#[test]
fn stale_activated_copy_cannot_roll_back_a_durably_accepted_transaction() -> Result<()> {
    let mut fixture = ReplacementFixture::new()?;
    fs::write(
        fixture.state.join("active.guard"),
        active_content(&fixture.candidate),
    )?;
    "activated".clone_into(&mut fixture.journal.phase);
    fs::write(
        fixture.state.join("last-transaction.guard"),
        journal_content(&fixture.journal),
    )?;
    // Acceptance reached the transaction record, but last-transaction.guard lagged.
    let mut accepted = fixture.journal.clone();
    "health_verified".clone_into(&mut accepted.phase);
    write_journal(&fixture.state, &accepted)?;
    let mut stale =
        load_last_journal(&fixture.state)?.ok_or_else(|| fail("stale journal missing"))?;
    let error = super::rollback_transaction(&fixture.installed, &fixture.state, &mut stale)
        .err()
        .ok_or_else(|| fail("durably accepted replacement was rolled back"))?;
    assert!(
        error
            .to_string()
            .contains("compatible recovery is required"),
        "{error}"
    );
    assert_eq!(stale.phase, "activated");
    assert_eq!(read_active(&fixture.state)?, fixture.candidate);
    verify_active(&fixture.installed, &fixture.candidate)?;
    verify_active(&fixture.backup, &fixture.prior)?;
    let record = fixture
        .state
        .join("transactions")
        .join("transaction-test.guard");
    assert_eq!(super::parse_journal(&fs::read(record)?)?, accepted);
    Ok(())
}

#[test]
fn accepted_health_record_resumes_publication_across_a_lagging_pointer() -> Result<()> {
    for phase in ["health_verified", "completed"] {
        let mut fixture = ReplacementFixture::new()?;
        let dir = fixture.state.join("application-source");
        fs::create_dir(&dir)?;
        let id = super::hex_sha256(fixture.journal.transaction_id.as_bytes())?;
        fs::write(dir.join(format!("baseline-{id}.json")), "observed before health")?;
        fs::write(fixture.state.join("active.guard"), active_content(&fixture.candidate))?;
        "activated".clone_into(&mut fixture.journal.phase);
        fs::write(fixture.state.join("last-transaction.guard"), journal_content(&fixture.journal))?;
        let mut durable = fixture.journal.clone();
        phase.clone_into(&mut durable.phase);
        write_journal(&fixture.state, &durable)?;
        let result = super::resume_accepted_activation(&fixture.state, fixture.journal.clone())?;
        assert_eq!(result.phase, "completed");
        assert_eq!(load_last_journal(&fixture.state)?, Some(result));
        assert_eq!(fs::read(dir.join("startup.json"))?, b"observed before health");
    }
    Ok(())
}

#[test]
fn staging_failure_is_advisory_and_failed_health_retires_only_its_baseline() -> Result<()> {
    let mut fixture = ReplacementFixture::new()?;
    let dir = fixture.state.join("application-source");
    fs::create_dir(&dir)?;
    let id = super::hex_sha256(fixture.journal.transaction_id.as_bytes())?;
    let staged = dir.join(format!("baseline-{id}.json"));
    fs::write(&staged, "candidate")?;
    fs::write(dir.join("startup.json"), "prior")?;
    let skipped: bool = super::application_source::advisory_baseline(&fixture.state, Err(fail("stage error")));
    assert!(!skipped);
    assert!(fs::read_to_string(fixture.state.join("operations.jsonl"))?.contains("stage error"));
    super::rollback_transaction(&fixture.installed, &fixture.state, &mut fixture.journal)?;
    assert!(!staged.exists());
    assert_eq!(fs::read(dir.join("startup.json"))?, b"prior");
    Ok(())
}

fn transaction_file(fixture: &ReplacementFixture, name: &str) -> PathBuf {
    fixture.state.join("transactions").join(name)
}

fn settled_history(fixture: &ReplacementFixture, id: &str, phase: &str, created_at_ns: u128) -> Result<()> {
    let mut journal = fixture.journal.clone();
    id.clone_into(&mut journal.transaction_id);
    phase.clone_into(&mut journal.phase);
    journal.candidate_build_id = format!("build-{id}");
    journal.backup_root = fixture.state.join("backups").join(id);
    journal.created_at_ns = created_at_ns;
    fs::write(transaction_file(fixture, &format!("{id}.guard")), journal_content(&journal))?;
    Ok(())
}

fn rolling_back_events(fixture: &ReplacementFixture) -> Result<usize> {
    Ok(fs::read_to_string(fixture.state.join("operations.jsonl"))?
        .matches("\"outcome\":\"rolling_back\"")
        .count())
}

#[test]
fn recovery_removes_uncommitted_journal_stages_and_still_rolls_back() -> Result<()> {
    let fixture = ReplacementFixture::new()?;
    let empty = transaction_file(&fixture, ".transaction-test.guard.11.tmp");
    let partial = transaction_file(&fixture, ".transaction-test.guard.12.tmp");
    fs::write(&empty, b"")?;
    fs::write(&partial, b"AGENT_ROCKO_GUARDIAN_JOURNAL\t1\nphase\tswi")?;
    recover_incomplete(&fixture.installed, &fixture.state)?;
    assert!(!empty.exists() && !partial.exists());
    assert_eq!(read_active(&fixture.state)?, fixture.prior);
    verify_active(&fixture.installed, &fixture.prior)?;
    let durable = load_last_journal(&fixture.state)?.ok_or_else(|| fail("rollback journal missing"))?;
    assert_eq!(durable.phase, "rolled_back");
    Ok(())
}

#[test]
fn recovery_restores_a_journal_left_only_as_previous_between_renames() -> Result<()> {
    let fixture = ReplacementFixture::new()?;
    let guard = transaction_file(&fixture, "transaction-test.guard");
    let previous = transaction_file(&fixture, ".transaction-test.guard.previous");
    fs::rename(&guard, &previous)?;
    recover_incomplete(&fixture.installed, &fixture.state)?;
    assert!(guard.is_file() && !previous.exists());
    assert_eq!(super::parse_journal(&fs::read(&guard)?)?.phase, "rolled_back");
    assert_eq!(read_active(&fixture.state)?, fixture.prior);
    verify_active(&fixture.installed, &fixture.prior)?;
    Ok(())
}

#[test]
fn stale_switching_stage_beside_a_rolled_back_journal_never_replays() -> Result<()> {
    let mut fixture = ReplacementFixture::new()?;
    let stale = fixture.journal.clone();
    super::rollback_transaction(&fixture.installed, &fixture.state, &mut fixture.journal)?;
    let leftover = transaction_file(&fixture, ".transaction-test.guard.99.tmp");
    fs::write(&leftover, journal_content(&stale))?;
    let before = rolling_back_events(&fixture)?;
    recover_incomplete(&fixture.installed, &fixture.state)?;
    assert_eq!(rolling_back_events(&fixture)?, before);
    assert!(!leftover.exists());
    // The stale caller copy still says "switching"; the durable record decides.
    let error = super::require_rollback_authority(&fixture.state, &stale)
        .err()
        .ok_or_else(|| fail("rolled-back transaction granted rollback authority"))?;
    assert!(error.to_string().contains("already rolled back"), "{error}");
    let mut replay = stale;
    assert!(super::rollback_transaction(&fixture.installed, &fixture.state, &mut replay).is_err());
    assert_eq!(replay.phase, "switching");
    assert_eq!(rolling_back_events(&fixture)?, before);
    verify_active(&fixture.installed, &fixture.prior)?;
    Ok(())
}

#[test]
fn settled_history_is_pruned_and_never_blocks_recovery() -> Result<()> {
    let fixture = ReplacementFixture::new()?;
    for number in 0..70_u128 {
        settled_history(&fixture, &format!("history-{number:03}"), "completed", number + 1)?;
    }
    // The transaction that installed the active build is kept however old.
    let mut installer = fixture.journal.clone();
    "history-000".clone_into(&mut installer.transaction_id);
    "completed".clone_into(&mut installer.phase);
    installer.candidate_build_id.clone_from(&fixture.prior.build_id);
    installer.backup_root = fixture.state.join("backups/history-000");
    installer.created_at_ns = 1;
    fs::write(transaction_file(&fixture, "history-000.guard"), journal_content(&installer))?;
    // A journal still owning a retained rootfs archive is kept for its pruner.
    let archive = fixture.state.join("backups/history-010/linux/rootfs.tar.gz");
    fs::create_dir_all(archive.parent().ok_or_else(|| fail("archive parent"))?)?;
    fs::write(&archive, b"archive")?;
    let mut unresolved = fixture.journal.clone();
    "pending-old".clone_into(&mut unresolved.transaction_id);
    "activated".clone_into(&mut unresolved.phase);
    unresolved.created_at_ns = 0;
    fs::write(transaction_file(&fixture, "pending-old.guard"), journal_content(&unresolved))?;
    recover_incomplete(&fixture.installed, &fixture.state)?;
    assert_eq!(read_active(&fixture.state)?, fixture.prior);
    let mut kept: Vec<String> = fs::read_dir(fixture.state.join("transactions"))?
        .map(|entry| entry.map(|entry| entry.file_name().to_string_lossy().into_owned()))
        .collect::<std::io::Result<_>>()?;
    kept.sort();
    let mut expected: Vec<String> = (55..70).map(|number| format!("history-{number:03}.guard")).collect();
    expected.extend(["history-000.guard", "history-010.guard", "pending-old.guard", "transaction-test.guard"]
        .map(str::to_owned));
    expected.sort();
    assert_eq!(kept, expected);
    assert_eq!(super::prune_completed_journals(&fixture.state)?, 0);
    Ok(())
}

#[test]
fn more_than_the_bound_of_unresolved_journals_still_refuses() -> Result<()> {
    let fixture = ReplacementFixture::new()?;
    for number in 0..super::MAX_UNRESOLVED_TRANSACTIONS {
        let mut journal = fixture.journal.clone();
        journal.transaction_id = format!("waiting-{number:03}");
        "activated".clone_into(&mut journal.phase);
        fs::write(transaction_file(&fixture, &format!("{}.guard", journal.transaction_id)), journal_content(&journal))?;
    }
    let error = recover_incomplete(&fixture.installed, &fixture.state)
        .err()
        .ok_or_else(|| fail("unbounded unresolved journals were accepted"))?;
    assert!(error.to_string().contains("exceeds its bound"), "{error}");
    // Refused before any rollback: the switched candidate files are untouched.
    verify_active(&fixture.installed, &fixture.candidate)?;
    assert_eq!(rolling_back_events(&fixture)?, 0);
    Ok(())
}

fn snapshot(root: &std::path::Path) -> Result<std::collections::BTreeMap<PathBuf, Option<Vec<u8>>>> {
    let mut files = std::collections::BTreeMap::new();
    let mut pending = vec![root.to_path_buf()];
    while let Some(directory) = pending.pop() {
        for entry in fs::read_dir(&directory)? {
            let path = entry?.path();
            if path.is_dir() {
                files.insert(path.clone(), None);
                pending.push(path);
            } else {
                files.insert(path.clone(), Some(fs::read(&path)?));
            }
        }
    }
    Ok(files)
}

#[test]
fn guardian_status_reads_previous_copies_without_touching_state() -> Result<()> {
    let fixture = ReplacementFixture::new()?;
    fs::rename(fixture.state.join("active.guard"), fixture.state.join(".active.guard.previous"))?;
    fs::write(fixture.state.join(".last-transaction.guard.previous"), journal_content(&fixture.journal))?;
    let before = snapshot(&fixture.state)?;
    let status = super::status_json(&fixture.state)?;
    assert!(status.contains("\"active_build_id\":\"build-prior\""), "{status}");
    assert!(status.contains("\"last_transaction_id\":\"transaction-test\""), "{status}");
    assert_eq!(snapshot(&fixture.state)?, before);
    assert!(!fixture.state.join("active.guard").exists());
    assert!(!fixture.state.join("application-source").exists());
    Ok(())
}
