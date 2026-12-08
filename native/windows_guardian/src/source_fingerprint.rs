//! Skip the startup source check when nothing it reads has changed.
//!
//! A wrong skip can only delay an operator's edit: it runs bytes that are
//! already installed and installs nothing. Anything uncertain answers `None`
//! and falls through to the full check, which keeps its own link refusal.
use super::{Path, hex_sha256};
use std::fs;
use std::io::ErrorKind;
use std::os::windows::fs::MetadataExt;

/// The checkout paths `prepare-startup` reads. `packaging` and `native` are
/// sealed on a developer start, so they are deliberately not walked.
const ROOTS: [&str; 4] = ["src", "contracts", "engines", "config/product"];
/// The only checkout files an immutable-config refusal reads. Image-sealed runtime metadata is covered by the build
/// in the key; `src/`, component packs and component state are not, so a refusal that reads them is never scoped.
const IMMUTABLE_CONFIG_FILES: [&str; 4] = [
    "pyproject.toml",
    "config/product/optional-components.json",
    "config/product/shared-python-graph.json",
    "config/product/inference-fleet-presets.json",
];
const REPARSE_POINT: u32 = 0x400;

/// The helper checks every ancestor before reading, so a walk does too.
fn plain_ancestors(install: &Path, root: &str) -> Option<()> {
    let path = install.join(root);
    for ancestor in path.ancestors().take_while(|part| part.starts_with(install)) {
        match fs::symlink_metadata(ancestor) {
            Ok(metadata) if metadata.file_attributes() & REPARSE_POINT == 0 => {}
            Err(error) if error.kind() == ErrorKind::NotFound => {}
            _ => return None,
        }
    }
    Some(())
}

fn line(name: &str, metadata: &fs::Metadata) -> String {
    format!("{name}\t{}\t{}", metadata.file_size(), metadata.last_write_time())
}

fn walk(install: &Path, root: &str, lines: &mut Vec<String>) -> Option<()> {
    let mut folders = vec![root.to_owned()];
    while let Some(folder) = folders.pop() {
        for entry in fs::read_dir(install.join(&folder)).ok()? {
            let entry = entry.ok()?;
            let name = entry.file_name().into_string().ok()?;
            // Directory data: no per-file read on the slow drive.
            let metadata = entry.metadata().ok()?;
            if metadata.file_attributes() & REPARSE_POINT != 0 {
                return None;
            }
            let relative = format!("{folder}/{name}");
            if metadata.is_dir() {
                // Fewer skips than the helper: an extra check is the safe side.
                if name != "__pycache__" {
                    folders.push(relative);
                }
            } else if !matches!(Path::new(&name).extension().and_then(|text| text.to_str()), Some("pyc" | "pyo")) {
                lines.push(line(&relative, &metadata));
            }
        }
    }
    Some(())
}

/// Taken before the helper runs, so an edit during the check is seen next time.
pub fn checkout(install: &Path) -> Option<String> {
    let mut lines = Vec::with_capacity(4096);
    for root in ROOTS {
        plain_ancestors(install, root)?;
        match fs::symlink_metadata(install.join(root)) {
            Ok(metadata) if metadata.is_dir() => walk(install, root, &mut lines)?,
            Err(error) if error.kind() == ErrorKind::NotFound => lines.push(format!("{root}\tmissing")),
            _ => return None,
        }
    }
    let project = fs::symlink_metadata(install.join("pyproject.toml")).ok()?;
    if project.file_attributes() & REPARSE_POINT != 0 {
        return None;
    }
    lines.push(line("pyproject.toml", &project));
    lines.push(format!("native/windows_host\t{}", install.join("native/windows_host").is_dir()));
    lines.sort_unstable();
    hex_sha256(lines.join("\n").as_bytes()).ok()
}

/// Only the immutable build and catalog inputs, taken before the helper runs like `checkout`. A refusal the helper
/// scoped to them stays refused across `src/` edits; an edit to any of these four files is seen at once.
/// Anything uncertain (a link or reparse point, a folder, an unreadable entry) answers `None`.
pub fn immutable_config(install: &Path) -> Option<String> {
    // Its own domain, so it can never equal a `checkout` answer.
    let mut lines = vec!["immutable-config".to_owned()];
    for name in IMMUTABLE_CONFIG_FILES {
        plain_ancestors(install, name)?;
        match fs::symlink_metadata(install.join(name)) {
            Ok(metadata) if metadata.is_file() && metadata.file_attributes() & REPARSE_POINT == 0 =>
                lines.push(line(name, &metadata)),
            // As in `checkout`, a checkout without pyproject.toml has no answer.
            Err(error) if error.kind() == ErrorKind::NotFound && name != "pyproject.toml" =>
                lines.push(format!("{name}\tmissing")),
            _ => return None,
        }
    }
    lines.sort_unstable();
    hex_sha256(lines.join("\n").as_bytes()).ok()
}

/// Taken after the helper, which itself writes `startup.json` when it commits
/// a baseline. Any transaction result or new baseline changes this.
pub fn installed(control: &Path) -> Option<String> {
    let startup = fs::symlink_metadata(control.join("startup.json")).ok()?;
    if startup.file_attributes() & REPARSE_POINT != 0 {
        return None;
    }
    let mut lines = vec![line("startup.json", &startup)];
    match fs::read_dir(control.join("results")) {
        Ok(entries) => {
            for entry in entries {
                lines.push(entry.ok()?.file_name().into_string().ok()?);
            }
        }
        Err(error) if error.kind() == ErrorKind::NotFound => {}
        Err(_) => return None,
    }
    lines.sort_unstable();
    hex_sha256(lines.join("\n").as_bytes()).ok()
}

/// The installed side of a refused check: like `installed`, but a first start may have no `startup.json` yet,
/// and the refusal's own notice (`retained-differences.json`) must still be the one the check wrote.
pub fn refused(control: &Path) -> Option<String> {
    let mut lines = vec!["refused".to_owned()];
    for name in ["startup.json", "retained-differences.json"] {
        match fs::symlink_metadata(control.join(name)) {
            Ok(metadata) if metadata.is_file() && metadata.file_attributes() & REPARSE_POINT == 0 =>
                lines.push(line(name, &metadata)),
            Err(error) if error.kind() == ErrorKind::NotFound && name == "startup.json" =>
                lines.push(format!("{name}\tmissing")),
            _ => return None,
        }
    }
    match fs::read_dir(control.join("results")) {
        Ok(entries) => {
            for entry in entries {
                lines.push(format!("results/{}", entry.ok()?.file_name().into_string().ok()?));
            }
        }
        Err(error) if error.kind() == ErrorKind::NotFound => {}
        Err(_) => return None,
    }
    lines.sort_unstable();
    hex_sha256(lines.join("\n").as_bytes()).ok()
}

/// `None` only when the hash itself fails; callers then run the full check.
pub fn key(checkout: &str, installed: &str, build: &str, helper: &str) -> Option<String> {
    hex_sha256(format!("{checkout}\n{installed}\n{build}\n{helper}\n").as_bytes()).ok()
}

/// The source revision of the last start in `runtime-launch.log`.
pub fn launched_revision(log: &[u8]) -> Option<String> {
    let text = String::from_utf8_lossy(log);
    let row = text.lines().rev().find(|row| row.contains(r#""status": "verified_existing""#))?;
    let (_, value) = row.split_once(r#""source_revision": "#)?;
    let token = value.split([',', '}']).next()?.trim();
    (!token.is_empty()).then(|| token.to_owned())
}

/// Only these two outcomes prove the checkout and installed source agree.
pub fn settled(log: &[u8]) -> bool {
    String::from_utf8_lossy(log).lines().any(|text| matches!(text.trim(),
        r#"{"status": "unchanged"}"# | r#"{"status": "previously_completed"}"#))
}

#[cfg(test)]
mod tests {
    use super::super::Result;
    use super::*;
    use std::process::{Command, Stdio};
    use crate::test_dir::TempDir;
    use std::time::{Duration, SystemTime};

    fn tree() -> Result<TempDir> {
        let root = TempDir::new("ar-source-fingerprint")?;
        for folder in ["src/agent_rocko/__pycache__", "contracts/spine", "engines/one/build", "config/product/library"] {
            fs::create_dir_all(root.join(folder))?;
        }
        for (path, body) in [("src/agent_rocko/a.py", "a = 1\n"), ("contracts/spine/b.json", "{}\n"),
            ("engines/one/build/c.py", "c = 1\n"), ("config/product/library/d.json", "[]\n"),
            ("pyproject.toml", "[project]\n")] {
            fs::write(root.join(path), body)?;
        }
        Ok(root)
    }

    fn touch(path: &Path) -> Result<()> {
        let stamp = SystemTime::now() + Duration::from_mins(1);
        fs::File::options().write(true).open(path)?.set_modified(stamp)?;
        Ok(())
    }

    #[test]
    fn the_same_tree_gives_the_same_answer() -> Result<()> {
        let root = tree()?;
        assert!(checkout(&root).is_some());
        assert_eq!(checkout(&root), checkout(&root));
        Ok(())
    }

    #[test]
    fn one_changed_byte_of_the_same_size_with_a_new_time_is_seen() -> Result<()> {
        let root = tree()?;
        let before = checkout(&root);
        let file = root.join("src/agent_rocko/a.py");
        fs::write(&file, "a = 2\n")?;
        touch(&file)?;
        assert_ne!(checkout(&root), before);
        Ok(())
    }

    #[test]
    fn every_read_root_is_watched() -> Result<()> {
        let root = tree()?;
        for file in ["contracts/spine/b.json", "engines/one/build/c.py",
            "config/product/library/d.json", "pyproject.toml"] {
            let before = checkout(&root);
            fs::write(root.join(file), "changed size\n")?;
            assert_ne!(checkout(&root), before, "{file}");
        }
        Ok(())
    }

    #[test]
    fn a_new_file_and_a_deleted_file_are_seen() -> Result<()> {
        let root = tree()?;
        let before = checkout(&root);
        fs::write(root.join("src/agent_rocko/new.py"), "")?;
        let added = checkout(&root);
        assert_ne!(added, before);
        fs::remove_file(root.join("src/agent_rocko/new.py"))?;
        assert_eq!(checkout(&root), before);
        fs::remove_file(root.join("src/agent_rocko/a.py"))?;
        assert_ne!(checkout(&root), before);
        Ok(())
    }

    #[test]
    fn caches_do_not_force_a_check_but_engine_build_folders_do() -> Result<()> {
        let root = tree()?;
        let before = checkout(&root);
        fs::write(root.join("src/agent_rocko/__pycache__/a.cpython-314.pyc"), "x")?;
        fs::write(root.join("src/agent_rocko/z.pyc"), "x")?;
        assert_eq!(checkout(&root), before);
        // The helper reads `build` inside engine trees, so this walk must too.
        fs::write(root.join("engines/one/build/c.py"), "c = 22\n")?;
        assert_ne!(checkout(&root), before);
        Ok(())
    }

    #[test]
    fn a_junction_anywhere_refuses_to_answer() -> Result<()> {
        let root = tree()?;
        let target = root.join("contracts").join("spine");
        let link = root.join("src").join("agent_rocko").join("linked");
        let made = Command::new("cmd.exe").arg("/c").arg("mklink").arg("/J").arg(&link).arg(&target)
            .stdout(Stdio::null()).stderr(Stdio::null()).status()?;
        assert!(made.success());
        assert_eq!(checkout(&root), None);
        Ok(())
    }

    #[test]
    fn a_junction_on_a_root_or_above_it_refuses_to_answer() -> Result<()> {
        let root = tree()?;
        let elsewhere = tree()?;
        fs::remove_dir_all(root.join("config"))?;
        let link = root.join("config");
        let made = Command::new("cmd.exe").arg("/c").arg("mklink").arg("/J").arg(&link).arg(elsewhere.join("config"))
            .stdout(Stdio::null()).stderr(Stdio::null()).status()?;
        assert!(made.success());
        // `config/product` is plain; the link is one level above the walk.
        assert_eq!(checkout(&root), None);
        Ok(())
    }

    #[test]
    fn a_junction_on_the_install_root_refuses_to_answer() -> Result<()> {
        let root = tree()?;
        // The junction lives in its own scratch folder, so it is removed with it (never followed).
        let holder = TempDir::new("ar-source-fingerprint-link")?;
        let link = holder.join("linked");
        let made = Command::new("cmd.exe").arg("/c").arg("mklink").arg("/J").arg(&link).arg(&*root)
            .stdout(Stdio::null()).stderr(Stdio::null()).status()?;
        assert!(made.success());
        assert_eq!(checkout(&link), None);
        Ok(())
    }

    #[test]
    fn an_edit_through_a_closed_handle_is_seen_at_once() -> Result<()> {
        let root = tree()?;
        let before = checkout(&root);
        let file = root.join("src/agent_rocko/a.py");
        let mut stream = fs::File::options().append(true).open(&file)?;
        std::io::Write::write_all(&mut stream, b"# edited\n")?;
        drop(stream);
        assert_ne!(checkout(&root), before);
        Ok(())
    }

    #[test]
    fn the_last_start_gives_the_revision() {
        let older = r#"{"status": "verified_existing", "build_id": "build-a", "source_revision": "aaa", "verified_files": 1}"#;
        let newer = r#"{"status": "verified_existing", "build_id": "build-a", "source_revision": "bbb", "verified_files": 1}"#;
        let none = r#"{"status": "verified_existing", "source_revision": null}"#;
        assert_eq!(launched_revision(format!("{older}\nnoise\n{newer}\nmore\n").as_bytes()).as_deref(), Some("\"bbb\""));
        assert_eq!(launched_revision(none.as_bytes()).as_deref(), Some("null"));
        assert_eq!(launched_revision(b"no such line\n"), None);
        assert_eq!(launched_revision(br#"{"status": "verified_existing"}"#), None);
    }

    #[test]
    fn a_missing_root_is_an_answer_not_a_failure() -> Result<()> {
        let root = tree()?;
        fs::remove_dir_all(root.join("engines"))?;
        assert!(checkout(&root).is_some());
        fs::remove_file(root.join("pyproject.toml"))?;
        assert_eq!(checkout(&root), None);
        Ok(())
    }

    #[test]
    fn a_transaction_result_and_a_new_baseline_are_seen() -> Result<()> {
        let root = tree()?;
        assert_eq!(installed(&root), None);
        fs::write(root.join("startup.json"), "{}")?;
        let before = installed(&root);
        assert!(before.is_some());
        fs::create_dir(root.join("results"))?;
        assert_eq!(installed(&root), before);
        fs::write(root.join("results/source-1.guard"), "x")?;
        let after_result = installed(&root);
        assert_ne!(after_result, before);
        fs::write(root.join("startup.json"), "{\"a\":1}")?;
        assert_ne!(installed(&root), after_result);
        Ok(())
    }

    #[test]
    fn a_refusal_needs_its_notice_and_sees_every_installed_change() -> Result<()> {
        let root = tree()?;
        assert_eq!(refused(&root), None, "no notice, no answer");
        fs::write(root.join("retained-differences.json"), "{\"startup_refusal\":\"x\"}")?;
        let first = refused(&root);
        assert!(first.is_some(), "a first start has no startup.json yet");
        assert_eq!(installed(&root), None, "the ordinary key is unchanged by this");
        fs::write(root.join("startup.json"), "{}")?;
        let baseline = refused(&root);
        assert_ne!(baseline, first);
        fs::create_dir(root.join("results"))?;
        fs::write(root.join("results/source-1.guard"), "x")?;
        let result = refused(&root);
        assert_ne!(result, baseline);
        fs::write(root.join("retained-differences.json"), "{\"startup_refusal\":\"other\"}")?;
        assert_ne!(refused(&root), result);
        fs::remove_file(root.join("retained-differences.json"))?;
        assert_eq!(refused(&root), None);
        Ok(())
    }

    #[test]
    fn the_key_changes_with_the_build_and_the_helper() {
        let base = key("a", "b", "build-1", "helper-1");
        assert!(base.is_some());
        assert_ne!(key("a", "b", "build-2", "helper-1"), base);
        assert_ne!(key("a", "b", "build-1", "helper-2"), base);
        assert_ne!(key("a2", "b", "build-1", "helper-1"), base);
        assert_ne!(key("a", "b2", "build-1", "helper-1"), base);
    }

    /// `tree` plus the three immutable catalog and graph files.
    fn config_tree() -> Result<TempDir> {
        let root = tree()?;
        for name in &IMMUTABLE_CONFIG_FILES[1..] {
            fs::write(root.join(name), "{}\n")?;
        }
        Ok(root)
    }

    /// `cmd.exe` gets native separators only.
    fn native(root: &Path, name: &str) -> std::path::PathBuf {
        name.split('/').fold(root.to_path_buf(), |path, part| path.join(part))
    }

    fn junction(link: &Path, target: &Path) -> Result<()> {
        let made = Command::new("cmd.exe").arg("/c").arg("mklink").arg("/J").arg(link).arg(target)
            .stdout(Stdio::null()).stderr(Stdio::null()).status()?;
        assert!(made.success(), "{}", link.display());
        Ok(())
    }

    #[test]
    fn src_edits_do_not_change_the_immutable_config_answer() -> Result<()> {
        let root = config_tree()?;
        let before = immutable_config(&root);
        assert!(before.is_some());
        let whole = checkout(&root);
        fs::write(root.join("src/agent_rocko/a.py"), "a = 222\n")?;
        fs::write(root.join("src/agent_rocko/new.py"), "n = 1\n")?;
        fs::write(root.join("contracts/spine/b.json"), "{\"v\": 2}\n")?;
        fs::write(root.join("config/product/library/d.json"), "[1]\n")?;
        assert_ne!(checkout(&root), whole, "the whole checkout does see these edits");
        assert_eq!(immutable_config(&root), before);
        assert_ne!(immutable_config(&root), checkout(&root));
        Ok(())
    }

    #[test]
    fn editing_creating_or_deleting_an_immutable_config_file_is_seen() -> Result<()> {
        for name in IMMUTABLE_CONFIG_FILES {
            let root = config_tree()?;
            let before = immutable_config(&root);
            fs::write(root.join(name), "edited to another size\n")?;
            let edited = immutable_config(&root);
            assert!(edited.is_some() && edited != before, "{name} edited");
            let file = root.join(name);
            fs::write(&file, "edited to another SIZE\n")?;
            touch(&file)?;
            assert_ne!(immutable_config(&root), edited, "{name} same size, new time");
            fs::remove_file(root.join(name))?;
            let deleted = immutable_config(&root);
            if name == "pyproject.toml" {
                assert_eq!(deleted, None, "a missing pyproject.toml has no answer");
            } else {
                assert!(deleted.is_some() && deleted != before, "{name} deleted");
                fs::write(root.join(name), "{}\n")?;
                let created = immutable_config(&root);
                assert!(created.is_some() && created != deleted, "{name} created");
            }
        }
        Ok(())
    }

    #[test]
    fn a_missing_pyproject_has_no_immutable_config_answer() -> Result<()> {
        let root = config_tree()?;
        fs::remove_file(root.join("pyproject.toml"))?;
        assert_eq!(immutable_config(&root), None);
        // Missing catalog files are an answer, not a failure.
        let root = tree()?;
        fs::remove_dir_all(root.join("config"))?;
        assert!(immutable_config(&root).is_some());
        Ok(())
    }

    #[test]
    fn a_junction_on_any_immutable_config_path_refuses_to_answer() -> Result<()> {
        let elsewhere = config_tree()?;
        // The install root itself, through a junction in its own scratch folder.
        let root = config_tree()?;
        let holder = TempDir::new("ar-source-fingerprint-immutable-link")?;
        let link = holder.join("linked");
        junction(&link, &root)?;
        assert!(immutable_config(&root).is_some());
        assert_eq!(immutable_config(&link), None, "install");
        for folder in ["config", "config/product"] {
            let root = config_tree()?;
            fs::remove_dir_all(root.join(folder))?;
            junction(&native(&root, folder), &native(&elsewhere, folder))?;
            assert_eq!(immutable_config(&root), None, "{folder}");
        }
        for name in IMMUTABLE_CONFIG_FILES {
            let root = config_tree()?;
            fs::remove_file(root.join(name))?;
            // A directory junction under the file's name is a reparse point there.
            junction(&native(&root, name), &elsewhere.join("src"))?;
            assert_eq!(immutable_config(&root), None, "{name}");
        }
        Ok(())
    }

    #[test]
    fn only_a_clean_outcome_settles_the_check() {
        let trace = "{\"elapsed_ms\": 3, \"stage\": \"startup_plan\"}\n";
        assert!(settled(format!("{trace}{{\"status\": \"unchanged\"}}\n").as_bytes()));
        assert!(settled(format!("{trace}{{\"status\": \"previously_completed\"}}\r\n").as_bytes()));
        for status in ["prepared", "previously_rolled_back", "previously_failed"] {
            assert!(!settled(format!("{trace}{{\"status\": \"{status}\"}}\n").as_bytes()));
        }
        assert!(!settled(trace.as_bytes()));
        assert!(!settled(b"{\"status\": \"prepared\", \"changed_files\": 1}\n"));
    }
}
