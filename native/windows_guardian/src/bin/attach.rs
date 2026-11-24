//! `agent-rocko-attach.exe`, the approve-once attach program (GC P4, baby step 7). It takes no arguments and reads no
//! environment; its work and every check are in `attach_core.rs`. The guardian carries this program inside itself
//! and writes it, hash-checked, into a folder only administrators can change.
#![windows_subsystem = "windows"]

#[path = "../attach_core.rs"]
mod attach_core;

fn main() -> std::process::ExitCode {
    std::process::ExitCode::from(attach_core::main_run())
}
