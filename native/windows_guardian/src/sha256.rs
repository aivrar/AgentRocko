//! The guardian's single SHA-256, backed by Windows CNG (`bcrypt.dll`).
//!
//! The guardian used to have two: this one for multi-GB files (`rootfs.tar.gz`,
//! `ext4.vhdx`) and a hand-written software hasher for small in-memory payloads.
//! CNG is the one that remains: it needs no external crate, it uses the CPU's
//! SHA extensions where present (several times faster than software on
//! multi-GB disks), and it removes about 200 lines of hand-written crypto. The
//! cost is that every hash is fallible: a CNG failure is returned as an error,
//! never a panic, and a caller that cannot fail treats it like unreadable input.
//!
//! Each hasher owns its provider and hash handles and releases both on drop,
//! whether hashing succeeded or failed.

use std::ffi::OsStr;
use std::os::windows::ffi::OsStrExt;
use std::ptr;

use super::{Handle, Result, fail};

#[link(name = "bcrypt")]
unsafe extern "system" {
    fn BCryptOpenAlgorithmProvider(
        algorithm: *mut Handle,
        name: *const u16,
        implementation: *const u16,
        flags: u32,
    ) -> i32;
    fn BCryptCreateHash(
        algorithm: Handle,
        hash: *mut Handle,
        object: *mut u8,
        object_bytes: u32,
        secret: *mut u8,
        secret_bytes: u32,
        flags: u32,
    ) -> i32;
    fn BCryptHashData(hash: Handle, input: *const u8, bytes: u32, flags: u32) -> i32;
    fn BCryptFinishHash(hash: Handle, output: *mut u8, bytes: u32, flags: u32) -> i32;
    fn BCryptDestroyHash(hash: Handle) -> i32;
    fn BCryptCloseAlgorithmProvider(algorithm: Handle, flags: u32) -> i32;
}

/// The largest slice passed to one `BCryptHashData` call, whose length is a `u32`.
const MAX_UPDATE_BYTES: usize = 1 << 30;

/// Streaming SHA-256; every input byte is hashed.
pub struct Sha256 {
    algorithm: Handle,
    hash: Handle,
}

impl Sha256 {
    fn status(status: i32, operation: &str) -> Result<()> {
        if status < 0 {
            return Err(fail(format!(
                "Windows SHA-256 {operation} failed: {status:08x}"
            )));
        }
        Ok(())
    }

    pub fn new() -> Result<Self> {
        let mut value = Self {
            algorithm: ptr::null_mut(),
            hash: ptr::null_mut(),
        };
        let name: Vec<u16> = OsStr::new("SHA256").encode_wide().chain(Some(0)).collect();
        // SAFETY: output handles and the NUL-terminated name remain valid for the calls.
        // Windows owns the hash object's allocation when its buffer is null/zero.
        unsafe {
            Self::status(
                BCryptOpenAlgorithmProvider(
                    &raw mut value.algorithm,
                    name.as_ptr(),
                    ptr::null(),
                    0,
                ),
                "open",
            )?;
            Self::status(
                BCryptCreateHash(
                    value.algorithm,
                    &raw mut value.hash,
                    ptr::null_mut(),
                    0,
                    ptr::null_mut(),
                    0,
                    0,
                ),
                "create",
            )?;
        }
        Ok(value)
    }

    pub fn update(&mut self, input: &[u8]) -> Result<()> {
        for chunk in input.chunks(MAX_UPDATE_BYTES) {
            let bytes = u32::try_from(chunk.len()).map_err(|_| fail("hash input chunk exceeds u32"))?;
            // SAFETY: this object owns the live hash; chunk is readable for exactly bytes.
            Self::status(
                unsafe { BCryptHashData(self.hash, chunk.as_ptr(), bytes, 0) },
                "update",
            )?;
        }
        Ok(())
    }

    pub fn finalize_hex(self) -> Result<String> {
        let mut digest = [0_u8; 32];
        // SAFETY: SHA-256 writes exactly 32 bytes into this live output buffer.
        Self::status(
            unsafe { BCryptFinishHash(self.hash, digest.as_mut_ptr(), 32, 0) },
            "finish",
        )?;
        Ok(bytes_to_hex(&digest))
    }
}

impl Drop for Sha256 {
    fn drop(&mut self) {
        // SAFETY: destroy the owned hash before its provider. Null means not acquired.
        unsafe {
            if !self.hash.is_null() {
                BCryptDestroyHash(self.hash);
            }
            if !self.algorithm.is_null() {
                BCryptCloseAlgorithmProvider(self.algorithm, 0);
            }
        }
    }
}

fn bytes_to_hex(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut output = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        output.push(char::from(HEX[usize::from(byte >> 4)]));
        output.push(char::from(HEX[usize::from(byte & 0x0f)]));
    }
    output
}

/// Lowercase hex SHA-256 of an in-memory payload.
pub fn hex_sha256(payload: &[u8]) -> Result<String> {
    let mut hasher = Sha256::new()?;
    hasher.update(payload)?;
    hasher.finalize_hex()
}

#[cfg(test)]
mod tests {
    use super::{Sha256, hex_sha256};
    use crate::Result;

    const MILLION_A: &str = "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0";

    /// NIST FIPS 180-4 / CAVP SHA-256 examples.
    const VECTORS: [(&[u8], &str); 4] = [
        (b"", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
        (b"abc", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"),
        (
            b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq",
            "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1",
        ),
        (
            b"abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmnhijklmnoijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu",
            "cf5b16a778af8380036ce59e7b0492370b249b11e8f07a51afac45037afee9d1",
        ),
    ];

    #[test]
    fn one_shot_matches_published_vectors() -> Result<()> {
        for (input, expected) in VECTORS {
            assert_eq!(hex_sha256(input)?, expected);
        }
        Ok(())
    }

    #[test]
    fn streaming_matches_published_vectors_byte_by_byte() -> Result<()> {
        for (input, expected) in VECTORS {
            let mut hasher = Sha256::new()?;
            for byte in input.chunks(1) {
                hasher.update(byte)?;
            }
            hasher.update(b"")?;
            assert_eq!(hasher.finalize_hex()?, expected);
        }
        Ok(())
    }

    #[test]
    fn million_a_matches_across_chunk_boundaries() -> Result<()> {
        let payload = vec![b'a'; 1_000_000];
        assert_eq!(hex_sha256(&payload)?, MILLION_A);
        for chunk_size in [1, 63, 64, 65, 8192, 1_000_000] {
            let mut hasher = Sha256::new()?;
            for chunk in payload.chunks(chunk_size) {
                hasher.update(chunk)?;
            }
            assert_eq!(hasher.finalize_hex()?, MILLION_A, "chunk size {chunk_size}");
        }
        Ok(())
    }

    #[test]
    #[ignore = "one explicit release-build throughput measurement"]
    fn windows_hash_throughput() -> Result<()> {
        let chunk = vec![0xa5; 1024 * 1024];
        let started = std::time::Instant::now();
        let mut hasher = Sha256::new()?;
        for _ in 0..128 {
            hasher.update(&chunk)?;
        }
        let digest = hasher.finalize_hex()?;
        println!("bytes=134217728 windows_ms={} sha256={digest}", started.elapsed().as_millis());
        Ok(())
    }
}
