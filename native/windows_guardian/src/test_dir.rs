//! A test's own scratch folder, removed when the test ends.
//!
//! Windows reuses process ids, so a name built from the id and a counter alone
//! can meet a folder an earlier run left behind. The name adds the clock, and
//! `create_dir` refuses an existing folder, so a test never shares one.
//!
//! Scratch folders live under `test_tmp_root()`, beside the build output, not
//! in the Windows profile's `%TEMP%` (the project keeps its working data off C:).
use std::ffi::OsString;
use std::fs;
use std::io::ErrorKind;
use std::ops::Deref;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

static NEXT: AtomicU64 = AtomicU64::new(0);

fn non_empty(value: Option<OsString>) -> Option<OsString> {
    value.filter(|value| !value.is_empty())
}

/// Precedence: `AR_TEST_TMP`, then `<CARGO_TARGET_DIR>/test-tmp`, then
/// `<CARGO_MANIFEST_DIR>/target/test-tmp`, and only then the system temp folder.
fn resolve_test_tmp_root(explicit: Option<OsString>, target: Option<OsString>, manifest: Option<OsString>) -> PathBuf {
    if let Some(explicit) = non_empty(explicit) {
        return PathBuf::from(explicit);
    }
    if let Some(target) = non_empty(target) {
        return PathBuf::from(target).join("test-tmp");
    }
    non_empty(manifest).map_or_else(std::env::temp_dir, |manifest| PathBuf::from(manifest).join("target").join("test-tmp"))
}

/// The parent of every test scratch folder; created when missing.
pub fn test_tmp_root() -> PathBuf {
    let root = resolve_test_tmp_root(
        std::env::var_os("AR_TEST_TMP"),
        std::env::var_os("CARGO_TARGET_DIR"),
        std::env::var_os("CARGO_MANIFEST_DIR").or_else(|| option_env!("CARGO_MANIFEST_DIR").map(OsString::from)),
    );
    // A failure here surfaces as the caller's own create error under this root.
    let _ = fs::create_dir_all(&root);
    root
}

pub struct TempDir(PathBuf);

impl TempDir {
    /// A new, empty folder under `test_tmp_root()`, named after `prefix`.
    pub fn new(prefix: &str) -> std::io::Result<Self> {
        let parent = test_tmp_root();
        loop {
            let nanos = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |elapsed| elapsed.as_nanos());
            let path = parent.join(format!("{prefix}-{}-{nanos}-{}",
                std::process::id(), NEXT.fetch_add(1, Ordering::Relaxed)));
            match fs::create_dir(&path) {
                Ok(()) => return Ok(Self(path)),
                Err(error) if error.kind() == ErrorKind::AlreadyExists => {}
                Err(error) => return Err(error),
            }
        }
    }
}

impl Deref for TempDir {
    type Target = Path;

    fn deref(&self) -> &Path {
        &self.0
    }
}

impl AsRef<Path> for TempDir {
    fn as_ref(&self) -> &Path {
        &self.0
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        // Best effort: a child the test left running may still hold a file open.
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[cfg(test)]
mod tests {
    use super::{resolve_test_tmp_root, test_tmp_root};
    use std::ffi::OsString;
    use std::path::PathBuf;

    fn os(value: &str) -> OsString {
        OsString::from(value)
    }

    #[test]
    fn test_tmp_root_prefers_explicit_then_target_then_manifest() {
        assert_eq!(resolve_test_tmp_root(Some(os(r"E:\scratch")), Some(os(r"E:\target")), Some(os(r"E:\crate"))),
            PathBuf::from(r"E:\scratch"));
        assert_eq!(resolve_test_tmp_root(Some(os("")), Some(os(r"E:\target")), Some(os(r"E:\crate"))),
            PathBuf::from(r"E:\target").join("test-tmp"));
        assert_eq!(resolve_test_tmp_root(None, Some(os("")), Some(os(r"E:\crate"))),
            PathBuf::from(r"E:\crate").join("target").join("test-tmp"));
        assert_eq!(resolve_test_tmp_root(None, None, None), std::env::temp_dir());
    }

    #[test]
    fn test_tmp_root_is_not_the_profile_temp_folder_under_cargo() {
        // Cargo always sets CARGO_MANIFEST_DIR, so tests never default to %TEMP%.
        let root = test_tmp_root();
        assert!(root.is_dir());
        if std::env::var_os("AR_TEST_TMP").is_none_or(|value| value.is_empty()) {
            assert_ne!(root, std::env::temp_dir());
            assert!(root.ends_with("test-tmp"));
        }
    }
}
