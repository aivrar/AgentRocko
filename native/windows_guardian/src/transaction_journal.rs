//! Activation transaction journal: durable records, atomic state files,
//! rollback authority, crash recovery and settled-journal retention.
//!
//! Every state file goes through `atomic_write`, whose `.previous` copy keeps
//! one committed version on disk at each instant; `recover_atomic_file` settles
//! an interrupted swap and `read_atomic_file_readonly` reads without settling.
//! The journal in `transactions/<id>.guard` is the durable authority for each
//! replacement; `last-transaction.guard` is a caller-facing copy only.

use std::collections::{BTreeMap, BTreeSet};
use std::ffi::OsStr;
use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::path::{Path, PathBuf};

use super::{
    ENVELOPE_PATHS, ErrorKind, FileIdentity, MAX_CONTROL_BYTES, Result, append_event, application_source,
    catalog_after_switch, fail, hex_sha256, load_wsl_config, managed_child, materialize_file, now_ns,
    parse_active, read_active, read_bounded, recovery_notice, restore_live_wsl_generation, utf8_lines,
    validate_id, validate_sha256, verify_active, verify_handoff_ack, verify_identity, wsl_recovery,
};

const JOURNAL_HEADER: &str = "AGENT_ROCKO_GUARDIAN_JOURNAL\t1";

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct ActivationJournal {
    pub transaction_id: String,
    pub request_sha256: String,
    pub plan_sha256: String,
    pub prior_build_id: String,
    pub candidate_build_id: String,
    pub phase: String,
    pub next_file_index: usize,
    pub backup_root: PathBuf,
    pub handoff_path: PathBuf,
    pub handoff_sha256: String,
    pub created_at_ns: u128,
}

pub fn journal_content(journal: &ActivationJournal) -> Vec<u8> {
    let rows = [
        JOURNAL_HEADER.to_owned(),
        format!("transaction_id\t{}", journal.transaction_id),
        format!("request_sha256\t{}", journal.request_sha256),
        format!("plan_sha256\t{}", journal.plan_sha256),
        format!("prior_build_id\t{}", journal.prior_build_id),
        format!("candidate_build_id\t{}", journal.candidate_build_id),
        format!("phase\t{}", journal.phase),
        format!("next_file_index\t{}", journal.next_file_index),
        format!("backup_root\t{}", journal.backup_root.display()),
        format!("handoff_path\t{}", journal.handoff_path.display()),
        format!("handoff_sha256\t{}", journal.handoff_sha256),
        format!("created_at_ns\t{}", journal.created_at_ns),
    ];
    (rows.join("\n") + "\n").into_bytes()
}

pub fn parse_journal(payload: &[u8]) -> Result<ActivationJournal> {
    let lines = utf8_lines(payload, JOURNAL_HEADER)?;
    let mut fields = BTreeMap::new();
    for line in lines {
        let parts: Vec<&str> = line.split('\t').collect();
        if parts.len() != 2 || fields.insert(parts[0], parts[1]).is_some() {
            return Err(fail("activation journal contains an invalid record"));
        }
    }
    let take = |name: &'static str, fields: &mut BTreeMap<&str, &str>| {
        fields
            .remove(name)
            .map(str::to_owned)
            .ok_or_else(|| fail(format!("activation journal omitted {name}")))
    };
    let transaction_id = take("transaction_id", &mut fields)?;
    let request_sha256 = take("request_sha256", &mut fields)?;
    let plan_sha256 = take("plan_sha256", &mut fields)?;
    let prior_build_id = take("prior_build_id", &mut fields)?;
    let candidate_build_id = take("candidate_build_id", &mut fields)?;
    let phase = take("phase", &mut fields)?;
    for (name, value) in [
        ("transaction_id", transaction_id.as_str()),
        ("prior_build_id", prior_build_id.as_str()),
        ("candidate_build_id", candidate_build_id.as_str()),
    ] {
        validate_id(value, name)?;
    }
    validate_sha256(&request_sha256, "request_sha256")?;
    validate_sha256(&plan_sha256, "plan_sha256")?;
    if !matches!(
        phase.as_str(),
        "prepared"
            | "switching"
            | "activated"
            | "health_verified"
            | "completed"
            | "rolling_back"
            | "rolled_back"
            | "recovery_required"
    ) {
        return Err(fail("activation journal phase is invalid"));
    }
    let next_file_index = take("next_file_index", &mut fields)?
        .parse::<usize>()
        .map_err(|_| fail("journal file index is invalid"))?;
    if next_file_index > ENVELOPE_PATHS.len() {
        return Err(fail("journal file index exceeds its bound"));
    }
    let backup_root = PathBuf::from(take("backup_root", &mut fields)?);
    let handoff_path = PathBuf::from(take("handoff_path", &mut fields)?);
    if !backup_root.is_absolute() || !handoff_path.is_absolute() {
        return Err(fail("journal paths must be absolute"));
    }
    let handoff_sha256 = take("handoff_sha256", &mut fields)?;
    validate_sha256(&handoff_sha256, "handoff_sha256")?;
    let created_at_ns = take("created_at_ns", &mut fields)?
        .parse::<u128>()
        .map_err(|_| fail("journal created_at_ns is invalid"))?;
    if !fields.is_empty() {
        return Err(fail("activation journal contains an unknown field"));
    }
    Ok(ActivationJournal {
        transaction_id,
        request_sha256,
        plan_sha256,
        prior_build_id,
        candidate_build_id,
        phase,
        next_file_index,
        backup_root,
        handoff_path,
        handoff_sha256,
        created_at_ns,
    })
}

pub fn stage_atomic_file(path: &Path, payload: &[u8]) -> Result<PathBuf> {
    let parent = path
        .parent()
        .ok_or_else(|| fail("state path has no parent directory"))?;
    fs::create_dir_all(parent)?;
    if fs::symlink_metadata(parent)?.file_type().is_symlink() {
        return Err(fail("state parent cannot be a link"));
    }
    let temporary = parent.join(format!(
        ".{}.{}.tmp",
        path.file_name()
            .and_then(OsStr::to_str)
            .ok_or_else(|| fail("state filename is not UTF-8"))?,
        now_ns()?
    ));
    let mut stream = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&temporary)?;
    stream.write_all(payload)?;
    stream.sync_all()?;
    Ok(temporary)
}

/// The committed prior copy `atomic_write` keeps while it swaps `path`.
fn previous_atomic_path(path: &Path) -> Result<PathBuf> {
    Ok(path.with_file_name(format!(
        ".{}.previous",
        path.file_name().and_then(OsStr::to_str).ok_or_else(|| fail("state filename is not UTF-8"))?
    )))
}

pub fn atomic_write(path: &Path, payload: &[u8]) -> Result<()> {
    let temporary = stage_atomic_file(path, payload)?;
    let previous = previous_atomic_path(path)?;
    if previous.exists() {
        fs::remove_file(&previous)?;
    }
    if path.exists() {
        fs::rename(path, &previous)?;
    }
    if let Err(error) = fs::rename(&temporary, path) {
        if previous.exists() && !path.exists() {
            let _ = fs::rename(&previous, path);
        }
        let _ = fs::remove_file(&temporary);
        return Err(error.into());
    }
    if previous.exists() {
        fs::remove_file(previous)?;
    }
    Ok(())
}

/// Settles an interrupted `atomic_write`. Mutates the directory, so only a
/// caller holding `GuardianMutex` may use it.
pub fn recover_atomic_file(path: &Path) -> Result<()> {
    let previous = previous_atomic_path(path)?;
    if !path.exists() && previous.exists() {
        fs::rename(&previous, path)?;
    } else if path.exists() && previous.exists() {
        fs::remove_file(previous)?;
    }
    Ok(())
}

/// Reads the committed copy of an atomically written file without settling it:
/// `path` first, then the `.previous` copy an interrupted swap left. Nothing is
/// renamed, created or deleted, so callers that do not own the installation
/// (`--guardian-status`) can use it. `None` means neither copy exists.
pub fn read_atomic_file_readonly(path: &Path, limit: u64) -> Result<Option<Vec<u8>>> {
    let previous = previous_atomic_path(path)?;
    // A concurrent owner's swap can move the committed copy between the two
    // reads; at every instant one of them exists, so a short retry settles it.
    for _ in 0..3 {
        for candidate in [path, previous.as_path()] {
            match fs::symlink_metadata(candidate) {
                Ok(_) => match read_bounded(candidate, limit) {
                    Ok(raw) => return Ok(Some(raw)),
                    Err(_) if !candidate.exists() => {}
                    Err(error) => return Err(error),
                },
                Err(error) if error.kind() == io::ErrorKind::NotFound => {}
                Err(error) => return Err(error.into()),
            }
        }
        if !path.exists() && !previous.exists() {
            return Ok(None);
        }
    }
    Err(fail("state file changed while it was read"))
}

pub fn write_journal(state_root: &Path, journal: &ActivationJournal) -> Result<PathBuf> {
    validate_id(&journal.transaction_id, "transaction_id")?;
    let path = state_root
        .join("transactions")
        .join(format!("{}.guard", journal.transaction_id));
    atomic_write(&path, &journal_content(journal))?;
    append_event(
        state_root,
        "guardian.replacement.phase",
        &journal.phase,
        &[
            ("transaction_id", journal.transaction_id.clone()),
            ("candidate_build_id", journal.candidate_build_id.clone()),
            ("next_file_index", journal.next_file_index.to_string()),
        ],
    )?;
    Ok(path)
}

fn restore_file(install_root: &Path, backup_root: &Path, identity: &FileIdentity) -> Result<()> {
    verify_identity(backup_root, identity)?;
    let destination = install_root.join(Path::new(&identity.relative_path));
    let temporary = install_root.join(format!("{}.guardian-restore", identity.relative_path));
    if let Some(parent) = temporary.parent() {
        fs::create_dir_all(parent)?;
    }
    if temporary.exists() {
        fs::remove_file(&temporary)?;
    }
    materialize_file(
        &backup_root.join(Path::new(&identity.relative_path)),
        &temporary,
    )?;
    if destination.exists() {
        fs::remove_file(&destination)?;
    }
    fs::rename(&temporary, &destination)?;
    verify_identity(install_root, identity)
}

pub fn require_rollback_authority(state_root: &Path, journal: &ActivationJournal) -> Result<()> {
    // Only an explicit --guardian-rollback can name a settled transaction.
    if journal.phase == "rolled_back" {
        return Err(fail("replacement transaction is already rolled back"));
    }
    // Once accepted, the candidate may have written data the prior reader cannot
    // understand. A retained binary backup is not retained-data compatibility.
    // The durable record also decides: a caller's copy, such as a lagging
    // last-transaction.guard, can still say "activated" after acceptance.
    validate_id(&journal.transaction_id, "transaction_id")?;
    let path = state_root
        .join("transactions")
        .join(format!("{}.guard", journal.transaction_id));
    recover_atomic_file(&path)?;
    let recorded = parse_journal(&read_bounded(&path, MAX_CONTROL_BYTES)?)?;
    let accepted = |phase: &str| matches!(phase, "health_verified" | "completed");
    if accepted(&journal.phase) || accepted(&recorded.phase) {
        return Err(fail(
            "accepted replacement cannot be rolled back against retained data; compatible recovery is required",
        ));
    }
    // The durable record settles a finished rollback too: a stale caller copy
    // or leftover must never replay the restore over the live Linux state.
    if recorded.phase == "rolled_back" {
        return Err(fail("replacement transaction is already rolled back"));
    }
    if recorded.prior_build_id != journal.prior_build_id
        || recorded.candidate_build_id != journal.candidate_build_id
        || recorded.backup_root != journal.backup_root
    {
        return Err(fail("rollback journal differs from its transaction record"));
    }
    // A later replacement owns the installation; restoring this backup would
    // downgrade it against data this transaction never saw.
    let active = read_active(state_root)?;
    if active.build_id != journal.prior_build_id && active.build_id != journal.candidate_build_id {
        return Err(fail(
            "a later build is active; this replacement can no longer be rolled back",
        ));
    }
    Ok(())
}

pub fn rollback_transaction(
    install_root: &Path,
    state_root: &Path,
    journal: &mut ActivationJournal,
) -> Result<()> {
    require_rollback_authority(state_root, journal)?;
    let prior_payload = read_bounded(&journal.backup_root.join("active.guard"), MAX_CONTROL_BYTES)?;
    let prior = parse_active(&prior_payload)?;
    if prior.build_id != journal.prior_build_id {
        "recovery_required".clone_into(&mut journal.phase);
        write_journal(state_root, journal)?;
        return Err(fail("rollback active identity differs from the journal"));
    }
    "rolling_back".clone_into(&mut journal.phase);
    write_journal(state_root, journal)?;
    for identity in &prior.files {
        restore_file(install_root, &journal.backup_root, identity)?;
    }
    verify_active(install_root, &prior)?;
    atomic_write(&state_root.join("active.guard"), &prior_payload)?;
    if let Err(error) = catalog_after_switch(state_root, journal, "rollback") {
        if error.1 == ErrorKind::Unconfirmed { return Err(error); }
        "recovery_required".clone_into(&mut journal.phase);
        write_journal(state_root, journal)?;
        return Err(error);
    }
    // Catalog recovery above refuses later component work before replacing
    // Linux. Preserve the corrected, latest persistent state across recovery.
    if let Some(config) = load_wsl_config(state_root)? {
        restore_live_wsl_generation(state_root, journal, &config)?;
    }
    application_source::advisory_baseline(state_root, hex_sha256(journal.transaction_id.as_bytes())
        .and_then(|id| application_source::discard_switch_baseline(state_root, &id)));
    "rolled_back".clone_into(&mut journal.phase);
    write_journal(state_root, journal)?;
    atomic_write(
        &state_root.join("last-transaction.guard"),
        &journal_content(journal),
    )?;
    wsl_recovery::cleanup(state_root, journal);
    Ok(())
}

pub fn load_last_journal(state_root: &Path) -> Result<Option<ActivationJournal>> {
    let path = state_root.join("last-transaction.guard");
    recover_atomic_file(&path)?;
    if !path.exists() { return Ok(None); }
    parse_journal(&read_bounded(&path, MAX_CONTROL_BYTES)?).map(Some)
}

/// `load_last_journal` for callers that do not own the installation: never settles files.
pub fn load_last_journal_readonly(state_root: &Path) -> Result<Option<ActivationJournal>> {
    read_atomic_file_readonly(&state_root.join("last-transaction.guard"), MAX_CONTROL_BYTES)?
        .map(|raw| parse_journal(&raw))
        .transpose()
}

/// Only this many unsettled journals may wait for recovery at one start.
pub const MAX_UNRESOLVED_TRANSACTIONS: usize = 64;
/// Settled journals kept as history; older ones are pruned.
const MAX_RETAINED_COMPLETED_JOURNALS: usize = 16;
/// Upper bound on directory entries inspected in `transactions/`.
const MAX_TRANSACTION_INVENTORY: usize = 4096;

fn journal_settled(phase: &str) -> bool {
    matches!(phase, "completed" | "rolled_back")
}

/// Journal ids named by `<id>.guard` or by the `.<id>.guard.previous` copy a
/// crash between `atomic_write`'s two renames leaves alone. Uncommitted
/// `.*.tmp` stages never carried journal authority and are removed. Neither a
/// stage nor a `.previous` copy is ever parsed directly as a journal.
fn transaction_journal_ids(transaction_root: &Path) -> Result<BTreeSet<String>> {
    let mut ids = BTreeSet::new();
    for (index, entry) in fs::read_dir(transaction_root)?.enumerate() {
        if index >= MAX_TRANSACTION_INVENTORY {
            return Err(fail("guardian transaction inventory exceeds its bound"));
        }
        let entry = entry?;
        if !entry.file_type()?.is_file() {
            continue;
        }
        let name = entry.file_name();
        let Some(name) = name.to_str() else { continue };
        let id = if let Some(stage) = name.strip_prefix('.') {
            if let Some(id) = stage.strip_suffix(".guard.previous") {
                id
            } else {
                if Path::new(stage).extension().is_some_and(|extension| extension.eq_ignore_ascii_case("tmp")) {
                    fs::remove_file(entry.path())?;
                }
                continue;
            }
        } else if let Some(id) = name.strip_suffix(".guard") {
            id
        } else {
            continue;
        };
        if validate_id(id, "transaction_id").is_ok() {
            ids.insert(id.to_owned());
        }
    }
    Ok(ids)
}

pub fn recover_incomplete(install_root: &Path, state_root: &Path) -> Result<()> {
    let transaction_root = state_root.join("transactions");
    if !transaction_root.exists() {
        return Ok(());
    }
    let mut journals = Vec::new();
    let mut unresolved = 0_usize;
    for id in transaction_journal_ids(&transaction_root)? {
        let path = transaction_root.join(format!("{id}.guard"));
        recover_atomic_file(&path)?;
        let journal = parse_journal(&read_bounded(&path, MAX_CONTROL_BYTES)?)?;
        if !journal_settled(&journal.phase) {
            unresolved += 1;
            // Settled history never counts: only unresolved work can refuse a start.
            if unresolved > MAX_UNRESOLVED_TRANSACTIONS {
                return Err(fail("guardian transaction count exceeds its bound"));
            }
        }
        journals.push(journal);
    }
    for mut journal in journals {
        if matches!(
            journal.phase.as_str(),
            "prepared" | "switching" | "rolling_back"
        ) {
            rollback_transaction(install_root, state_root, &mut journal)?;
        } else if journal_settled(&journal.phase) {
            // Settled: never replayed, only its leftover recovery files are cleaned.
            wsl_recovery::cleanup(state_root, &journal);
        } else if journal.phase == "recovery_required" {
            return Err(recovery_notice(fail("a replacement transaction requires operator recovery")));
        }
    }
    prune_completed_journals_logged(state_root);
    Ok(())
}

/// Delete only old settled (`completed`/`rolled_back`) journal files, keeping
/// the newest `MAX_RETAINED_COMPLETED_JOURNALS`. Never deletes an unresolved
/// journal, the last transaction, the one that installed the active build, or
/// one whose retained rootfs archive `diagnostics::prune_rootfs_backups` still
/// needs to find. Requires `GuardianMutex`.
pub fn prune_completed_journals(state_root: &Path) -> Result<usize> {
    if state_root.join("pending.guard").exists()
        || state_root.join("wsl-replacement/pending.guard").exists()
    {
        return Ok(0);
    }
    let transaction_root = state_root.join("transactions");
    if !transaction_root.is_dir() {
        return Ok(0);
    }
    managed_child(state_root, &transaction_root)?;
    let last = load_last_journal(state_root)?.map(|journal| journal.transaction_id);
    // Without a readable active record nothing can be proven unreferenced.
    let Ok(active) = read_active(state_root) else { return Ok(0) };
    let mut settled = Vec::new();
    for id in transaction_journal_ids(&transaction_root)? {
        let path = transaction_root.join(format!("{id}.guard"));
        recover_atomic_file(&path)?;
        let journal = parse_journal(&read_bounded(&path, MAX_CONTROL_BYTES)?)?;
        if journal_settled(&journal.phase) {
            settled.push((journal, path));
        }
    }
    settled.sort_by(|(left, _), (right, _)| {
        right.created_at_ns.cmp(&left.created_at_ns)
            .then_with(|| right.transaction_id.cmp(&left.transaction_id))
    });
    let mut removed = 0;
    for (journal, path) in settled.iter().skip(MAX_RETAINED_COMPLETED_JOURNALS) {
        if last.as_ref() == Some(&journal.transaction_id)
            || journal.candidate_build_id == active.build_id
            || journal.backup_root.join("linux/rootfs.tar.gz").exists()
        {
            continue;
        }
        managed_child(&transaction_root, path)?;
        fs::remove_file(path)?;
        let previous = previous_atomic_path(path)?;
        if previous.is_file() {
            fs::remove_file(previous)?;
        }
        removed += 1;
    }
    Ok(removed)
}

/// Retention is housekeeping: a failure is recorded, never fatal to the caller.
pub fn prune_completed_journals_logged(state_root: &Path) {
    match prune_completed_journals(state_root) {
        Ok(0) => {}
        Ok(count) => {
            let _ = append_event(state_root, "guardian.journals.pruned", "completed",
                &[("journals_removed", count.to_string())]);
        }
        Err(error) => {
            let _ = append_event(state_root, "guardian.journals.prune_failed", "failed",
                &[("error", error.to_string())]);
        }
    }
}

pub fn resume_accepted_activation(state: &Path, mut last: ActivationJournal) -> Result<ActivationJournal> {
    if last.phase == "activated" {
        let path = state.join("transactions").join(format!("{}.guard", last.transaction_id));
        recover_atomic_file(&path)?;
        let recorded = parse_journal(&read_bounded(&path, MAX_CONTROL_BYTES)?)?;
        if matches!(recorded.phase.as_str(), "health_verified" | "completed") {
            last.phase.clone_from(&recorded.phase);
            if last != recorded || read_active(state)?.build_id != recorded.candidate_build_id {
                return Err(fail("Accepted replacement differs from the active transaction"));
            }
            finish_accepted_activation(state, &mut last)?;
        }
    }
    if last.phase == "completed" {
        application_source::advisory_baseline(state, hex_sha256(last.transaction_id.as_bytes())
            .and_then(|id| application_source::accept_switch_baseline(state, &id)));
    }
    Ok(last)
}

pub fn complete_activation(state_root: &Path, journal: &mut ActivationJournal) -> Result<()> {
    verify_handoff_ack(state_root, journal)?;
    "health_verified".clone_into(&mut journal.phase);
    write_journal(state_root, journal)?;
    finish_accepted_activation(state_root, journal)
}

fn finish_accepted_activation(state_root: &Path, journal: &mut ActivationJournal) -> Result<()> {
    "completed".clone_into(&mut journal.phase);
    write_journal(state_root, journal)?;
    atomic_write(
        &state_root.join("last-transaction.guard"),
        &journal_content(journal),
    )?;
    if let Err(error) = catalog_after_switch(state_root, journal, "accepted") {
        if error.1 == ErrorKind::Unconfirmed { return Err(error); }
        let _ = append_event(state_root, "guardian.catalog.retirement", "deferred", &[("reason", error.to_string())]);
    }
    wsl_recovery::cleanup(state_root, journal);
    prune_completed_journals_logged(state_root);
    Ok(())
}
