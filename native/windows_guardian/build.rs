use std::env;
use std::fs;
use std::io;
use std::path::PathBuf;
use std::process::Command;

fn main() -> io::Result<()> {
    if env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") {
        return Ok(());
    }
    let resources = PathBuf::from(
        env::var_os("CARGO_MANIFEST_DIR")
            .ok_or_else(|| io::Error::other("Cargo manifest directory unavailable"))?,
    )
    .join("../windows_host/resources");
    for name in ["agent-rocko.rc", "agent-rocko.ico"] {
        println!("cargo:rerun-if-changed={}", resources.join(name).display());
    }
    println!("cargo:rerun-if-env-changed=RC");
    let compiler = if let Some(rc) = env::var_os("RC") {
        PathBuf::from(rc)
    } else {
        let sdk = PathBuf::from(
            env::var_os("ProgramFiles(x86)")
                .ok_or_else(|| io::Error::other("Set RC to the Windows SDK resource compiler"))?,
        )
        .join("Windows Kits/10/bin");
        let mut candidates: Vec<_> = fs::read_dir(sdk)?
            .filter_map(Result::ok)
            .map(|entry| entry.path().join("x64/rc.exe"))
            .filter(|path| path.is_file())
            .collect();
        candidates.sort();
        candidates
            .pop()
            .ok_or_else(|| io::Error::other("Windows SDK rc.exe unavailable; set RC"))?
    };
    let output = PathBuf::from(
        env::var_os("OUT_DIR")
            .ok_or_else(|| io::Error::other("Cargo output directory unavailable"))?,
    )
    .join("agent-rocko.res");
    let status = Command::new(&compiler)
        .current_dir(resources)
        .arg("/nologo")
        .arg("/fo")
        .arg(&output)
        .arg("agent-rocko.rc")
        .status()?;
    if !status.success() {
        return Err(io::Error::other(
            "Compiling Agent Rocko icon resource failed",
        ));
    }
    println!("cargo:rustc-link-arg={}", output.display());
    // A content hash instead of link timestamps: the same source builds the same bytes, so the installed guardian can
    // be checked against the manifest by rebuilding.
    println!("cargo:rustc-link-arg=/Brepro");
    let dialog = PathBuf::from(env::var_os("CARGO_MANIFEST_DIR").ok_or_else(|| io::Error::other("Cargo manifest directory unavailable"))?).join("resources/startup.rc");
    println!("cargo:rerun-if-changed={}", dialog.display());
    let dialog_output = output.with_file_name("startup.res");
    if !Command::new(&compiler).arg("/nologo").arg("/fo").arg(&dialog_output).arg(dialog).status()?.success() {
        return Err(io::Error::other("Compiling startup dialog failed"));
    }
    println!("cargo:rustc-link-arg={}", dialog_output.display());
    attach_program(&output.with_file_name("agent-rocko-attach.exe"))
}

/// GC P4: builds the approve-once attach program (`src/bin/attach.rs`) with this build's own compiler, for the
/// guardian to carry (`approve_once.rs`). The C runtime is linked in, so the program loads no runtime library from
/// beside itself. Same size settings as the guardian's release build.
fn attach_program(output: &std::path::Path) -> io::Result<()> {
    let manifest = PathBuf::from(env::var_os("CARGO_MANIFEST_DIR")
        .ok_or_else(|| io::Error::other("Cargo manifest directory unavailable"))?);
    for name in ["src/bin/attach.rs", "src/attach_core.rs"] {
        println!("cargo:rerun-if-changed={}", manifest.join(name).display());
    }
    let compiler = env::var_os("RUSTC").ok_or_else(|| io::Error::other("RUSTC unavailable"))?;
    let target = env::var("TARGET").map_err(|_| io::Error::other("TARGET unavailable"))?;
    let status = Command::new(compiler)
        .args(["--edition", "2024", "--crate-type", "bin", "--crate-name", "agent_rocko_attach", "--target", &target])
        .args(["-C", "opt-level=s", "-C", "panic=abort", "-C", "codegen-units=1", "-C", "lto", "-C", "strip=symbols"])
        .args(["-C", "target-feature=+crt-static", "-C", "link-arg=/Brepro", "-o"])
        .arg(output)
        .arg(manifest.join("src/bin/attach.rs"))
        .status()?;
    if !status.success() {
        return Err(io::Error::other("Building the approve-once attach program failed"));
    }
    Ok(())
}
