//! A test's own scratch folder, removed when the test ends.
//!
//! Windows reuses process ids, so a name built from the id and a counter alone
//! can meet a folder an earlier run left behind. The name adds the clock, and
//! `create_dir` refuses an existing folder, so a test never shares one.
use std::fs;
use std::io::ErrorKind;
use std::ops::Deref;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

static NEXT: AtomicU64 = AtomicU64::new(0);

pub struct TempDir(PathBuf);

impl TempDir {
    /// A new, empty folder under the system temporary folder, named after `prefix`.
    pub fn new(prefix: &str) -> std::io::Result<Self> {
        let parent = std::env::temp_dir();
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
