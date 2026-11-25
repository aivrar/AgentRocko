//! GC options (baby step 7): P4 approve once and P5 start with Windows. First disk preparation can enable approve
//! once. The person can change either option in Settings or with `AgentRocko.exe --guardian-options`.
//!
//! Only the guardian writes `guardian-state\options.guard`. AR asks by leaving `options.request` in the folder it
//! already shares with the guardian (application-source); the guardian takes it by rename, as `restart.request`,
//! confirms with the person (P4: the Windows prompt; P5: a Yes/No box), then writes `options.guard`, one row, and
//! `options.status`, which AR shows: the guardian's confirmed state, never AR's wish. With both off and no request,
//! nothing here runs, writes or touches Windows.
//!
//! Also here: the `--auto` loop P5 starts at sign-in, and the error box a failed launch shows.
use super::approve_once::{self, Look};
use super::elevation::Asked;
use super::windows_seam::{Real, Seam};
use super::{EXIT_SAFE_MODE, Path, Result, append_event, atomic_write, fail, json_escape, read_bounded};
use std::fs;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;

const FILE: &str = "options.guard";
const UNSAVED: &str = "installed-option-not-saved";
const HEADER: &str = "AGENT_ROCKO_GUARDIAN_OPTIONS\t1";
pub const REQUEST: &str = "options.request";
pub const STATUS: &str = "options.status";
/// The `--auto` child's own exit codes, so the loop never restarts what the person or safe mode stopped.
pub const EXIT_CANCELLED: u8 = 79;
pub const EXIT_OWNED: u8 = 80;
/// At most this many restarts in `CRASH_WINDOW_NS`; one more crash gives up.
const RESTARTS: usize = 3;
const CRASH_WINDOW_NS: u128 = 600_000_000_000;
const START_QUESTION: &str = "Start Agent Rocko when you sign in to Windows?\n\nWindows starts it after you sign \
    in, and it comes back by itself if it stops unexpectedly (up to 3 times in 10 minutes). It never restarts \
    after you shut it down, and it stays stopped in safe mode.\n\nTurn it off in Agent Rocko's Settings or in Task \
    Manager's Startup tab.";
static BUSY: AtomicBool = AtomicBool::new(false);

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Options {
    pub approve_once: bool,
    pub start_with_windows: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Choice {
    ApproveOnce,
    StartWithWindows,
}

impl Choice {
    pub fn parse(word: &str) -> Option<Self> {
        match word {
            "approve-once" => Some(Self::ApproveOnce),
            "start-with-windows" => Some(Self::StartWithWindows),
            _ => None,
        }
    }

    const fn word(self) -> &'static str {
        match self {
            Self::ApproveOnce => "approve-once",
            Self::StartWithWindows => "start-with-windows",
        }
    }
}

fn parse(raw: &[u8]) -> Option<Options> {
    let text = std::str::from_utf8(raw).ok()?.strip_suffix('\n')?;
    let lines: Vec<&str> = text.split('\n').collect();
    let on = |line: &str, key: &str| match line.strip_prefix(key)?.strip_prefix('\t')? {
        "on" => Some(true),
        "off" => Some(false),
        _ => None,
    };
    if lines.len() != 3 || lines[0] != HEADER {
        return None;
    }
    Some(Options { approve_once: on(lines[1], "approve_once")?, start_with_windows: on(lines[2], "start_with_windows")? })
}

/// The person's choices. A missing or damaged file means both off.
pub fn read(state_root: &Path) -> Options {
    read_bounded(&state_root.join(FILE), 256).ok().and_then(|raw| parse(&raw)).unwrap_or_default()
}

fn render(options: Options) -> String {
    let word = |on: bool| if on { "on" } else { "off" };
    format!("{HEADER}\napprove_once\t{}\nstart_with_windows\t{}\n", word(options.approve_once),
        word(options.start_with_windows))
}

/// The prepare prompt already covered registration. Only the unelevated guardian records its result.
pub fn record_first_prepare(root: &Path, registered: bool, seam: &mut dyn Seam) {
    let state = root.join("guardian-state");
    let mut details = vec![("source", "first-prepare".to_owned())];
    let outcome = if registered {
        let path = state.join(FILE);
        let options = Options { approve_once: true, start_with_windows: false };
        let saved = super::stage_atomic_file(&path, render(options).as_bytes()).and_then(|staged| {
            // First preparation may only CREATE this file, even if a choice appeared during the prompt.
            let result = super::shrink_windows::publish_copy(&staged, &path);
            if result.is_err() { let _ = fs::remove_file(staged); }
            result.map_err(Into::into)
        });
        match saved {
            Ok(()) => "on",
            Err(error) => { details.push(("error", error.to_string())); UNSAVED }
        }
    } else { "failed" };
    let _ = append_event(&state, "guardian.options.approve-once", outcome, &details);
    write_status(root, &state, seam, Some((Choice::ApproveOnce, outcome)));
}

pub fn run_value_name(install_root: &Path) -> String {
    format!("Agent Rocko {}", approve_once::id8(install_root))
}

pub fn run_value_data(install_root: &Path) -> String {
    format!("\"{}\" --auto", install_root.join("AgentRocko.exe").display())
}

/// The guardian's confirmed state of one option: what Windows holds now, not what was chosen.
fn confirmed(install_root: &Path, choice: Choice, chosen: bool, seam: &mut dyn Seam) -> &'static str {
    if !chosen {
        return "off";
    }
    match choice {
        Choice::ApproveOnce => match approve_once::look(install_root, seam) {
            Look::Ready => "ready",
            Look::Missing => "missing",
            Look::Changed(_) => "changed",
        },
        Choice::StartWithWindows => {
            let name = run_value_name(install_root);
            match seam.run_value(&name) {
                Some(data) if data == run_value_data(install_root) => {
                    if seam.startup_turned_off(&name) { "turned-off-in-windows" } else { "ready" }
                }
                Some(_) => "changed",
                None => "missing",
            }
        }
    }
}

/// Writes `application-source\options.status` for AR. Best effort: AR then shows the last state it read.
pub fn write_status(install_root: &Path, state_root: &Path, seam: &mut dyn Seam, last: Option<(Choice, &str)>) {
    let options = read(state_root);
    let mut parts = Vec::new();
    for (choice, chosen) in [(Choice::ApproveOnce, options.approve_once), (Choice::StartWithWindows,
        options.start_with_windows)] {
        let check = chosen || (choice == Choice::ApproveOnce && last == Some((choice, UNSAVED)));
        parts.push(format!("\"{}\":{{\"chosen\":\"{}\",\"confirmed\":\"{}\"}}", choice.word().replace('-', "_"),
            if chosen { "on" } else { "off" }, confirmed(install_root, choice, check, seam)));
    }
    if let Some((choice, outcome)) = last {
        let outcome = if outcome == UNSAVED { "failed" } else { outcome };
        parts.push(format!("\"last\":{{\"option\":\"{}\",\"outcome\":\"{}\"}}", choice.word(), json_escape(outcome)));
    }
    let text = format!("{{\"schema_version\":1,{},\"written_at_ns\":\"{}\"}}\n", parts.join(","), seam.now_ns());
    let _ = atomic_write(&state_root.join("application-source").join(STATUS), text.as_bytes());
}

/// At each start: a request an earlier launch left untaken is removed with one row, so no Windows question appears
/// unasked; a request is only ever taken from the launch being watched. Then, when an option is on, the guardian
/// confirms its state for AR (a look only). Both off and no request: nothing.
pub fn confirm_at_start(install_root: &Path, state_root: &Path, seam: &mut dyn Seam) {
    let request = state_root.join("application-source").join(REQUEST);
    if fs::symlink_metadata(&request).is_ok() {
        let outcome = if fs::remove_file(&request).is_ok() { "stale-removed" } else { "stale-kept" };
        let _ = append_event(state_root, "guardian.options.request", outcome, &[]);
    }
    let options = read(state_root);
    if options.approve_once || options.start_with_windows {
        write_status(install_root, state_root, seam, None);
    }
}

/// Turns one option on or off with the person's confirmation. One row; then `options.status`. Returns the outcome:
/// on, off, cancelled, declined or failed.
pub fn change(install_root: &Path, state_root: &Path, choice: Choice, on: bool, source: &str, seam: &mut dyn Seam)
    -> &'static str {
    let before = read(state_root);
    let mut after = before;
    let mut code = String::new();
    let outcome = match (choice, on) {
        (Choice::ApproveOnce, false) if !before.approve_once
            && approve_once::look(install_root, seam) == Look::Missing => "off",
        (Choice::ApproveOnce, _) => {
            let before = approve_once::homes(seam);
            let asked = approve_once::ask_register(seam, on);
            approve_once::record_removals(install_root, &before, seam);
            match asked {
                Asked::Ran(0) => {
                    after.approve_once = on;
                    if on { "on" } else { "off" }
                }
                Asked::Cancelled => "cancelled",
                Asked::Ran(value) | Asked::Failed(value) => {
                    code = value.to_string();
                    "failed"
                }
                Asked::Unfinished => "failed",
            }
        }
        (Choice::StartWithWindows, true) => {
            let name = run_value_name(install_root);
            if !seam.yes_no(START_QUESTION) {
                "declined"
            } else if seam.set_run_value(&name, &run_value_data(install_root)) {
                after.start_with_windows = true;
                "on"
            } else {
                "failed"
            }
        }
        (Choice::StartWithWindows, false) => {
            if seam.delete_run_value(&run_value_name(install_root)) {
                after.start_with_windows = false;
                "off"
            } else {
                "failed"
            }
        }
    };
    let outcome = if after != before && atomic_write(&state_root.join(FILE), render(after).as_bytes()).is_err() {
        "failed"
    } else {
        outcome
    };
    let event = format!("guardian.options.{}", choice.word());
    let _ = append_event(state_root, &event, outcome, &[("source", source.to_owned()),
        ("asked_for", if on { "on" } else { "off" }.to_owned()), ("code", code)]);
    write_status(install_root, state_root, seam, Some((choice, outcome)));
    outcome
}

pub fn parse_request(raw: &[u8]) -> Option<(Choice, bool)> {
    let line = std::str::from_utf8(raw).ok()?.strip_suffix('\n')?;
    let (word, value) = line.split_once(' ')?;
    let on = match value {
        "on" => true,
        "off" => false,
        _ => return None,
    };
    Some((Choice::parse(word)?, on))
}

/// The guardian's monitor loop calls this on each pass. It takes AR's request, if there is one, and handles it on
/// its own thread, so the loop keeps watching AR while the person answers. One at a time: a request that arrives
/// meanwhile waits for the next pass. Without a request it only looks for the file.
pub fn poll(state_root: &Path) {
    let folder = state_root.join("application-source");
    let request = folder.join(REQUEST);
    if !fs::symlink_metadata(&request).is_ok_and(|meta| meta.is_file()) || BUSY.swap(true, Ordering::SeqCst) {
        return;
    }
    let taken = folder.join("options.taken");
    if fs::rename(&request, &taken).is_err() {
        BUSY.store(false, Ordering::SeqCst);
        return; // AR withdrew it at this moment.
    }
    let raw = read_bounded(&taken, 128).unwrap_or_default();
    let _ = fs::remove_file(&taken);
    let Some((choice, on)) = parse_request(&raw) else {
        let _ = append_event(state_root, "guardian.options.request", "invalid", &[]);
        BUSY.store(false, Ordering::SeqCst);
        return;
    };
    let Some(install_root) = state_root.parent().map(Path::to_path_buf) else {
        BUSY.store(false, Ordering::SeqCst);
        return;
    };
    let state = state_root.to_path_buf();
    let spawned = thread::Builder::new().name("agent-rocko-options".to_owned()).spawn(move || {
        change(&install_root, &state, choice, on, "settings", &mut Real);
        BUSY.store(false, Ordering::SeqCst);
    });
    if spawned.is_err() {
        BUSY.store(false, Ordering::SeqCst);
        let _ = append_event(state_root, "guardian.options.request", "failed", &[]);
    }
}

/// `AgentRocko.exe --guardian-options approve-once|start-with-windows on|off`: the same change, from the guardian,
/// for when AR will not start. Exit 0 when the option is now as asked.
pub fn command(install_root: &Path, state_root: &Path, arguments: &[String], seam: &mut dyn Seam) -> Result<u8> {
    let choice = arguments.get(1).and_then(|word| Choice::parse(word));
    let on = match arguments.get(2).map(String::as_str) {
        Some("on") => Some(true),
        Some("off") => Some(false),
        _ => None,
    };
    let (Some(choice), Some(on), 3) = (choice, on, arguments.len()) else {
        return Err(fail("--guardian-options takes approve-once or start-with-windows, then on or off"));
    };
    let outcome = change(install_root, state_root, choice, on, "command", seam);
    println!("{} {outcome}", choice.word());
    Ok(u8::from(outcome != if on { "on" } else { "off" }))
}

/// A reason cut to a readable length.
fn readable(reason: &str) -> String {
    let reason = reason.trim().trim_start_matches("Agent Rocko guardian failure: ");
    if reason.chars().count() > 600 {
        format!("{}...", reason.chars().take(600).collect::<String>())
    } else {
        reason.to_owned()
    }
}

/// The box a launch the person started shows when it ends in an error, after cleanup. One row, then the box,
/// which waits for OK.
pub fn error_box(state_root: &Path, reason: &str, source: &str, seam: &mut dyn Seam) {
    let text = format!("Agent Rocko stopped with an error.\n\n{}\n\nThe details are in {}\\last-error.log and \
        operations.jsonl in the same folder.", readable(reason), state_root.display());
    let _ = append_event(state_root, "guardian.error-box", "shown", &[("source", source.to_owned())]);
    seam.tell(&text);
}

/// `AgentRocko.exe --auto`, which P5 starts at sign-in: runs the guardian as its child and brings it back after a
/// crash or an unexpected exit, at most 3 times in 10 minutes. Never after the person's Shut down (0), their Cancel
/// at the prompt, safe mode, or another guardian owning this installation. Giving up writes a row and, when the
/// installation has a window, shows the error box once. If this loop itself is killed, nothing brings it back
/// before the next sign-in.
pub fn auto(state_root: &Path, windowed: bool, seam: &mut dyn Seam) -> u8 {
    let _ = append_event(state_root, "guardian.auto", "started", &[]);
    let mut crashes: Vec<u128> = Vec::new();
    loop {
        let code = seam.child(&["--guardian-auto-child"]);
        let stop = code.and_then(|code| u8::try_from(code).ok())
            .filter(|code| [0, EXIT_SAFE_MODE, EXIT_CANCELLED, EXIT_OWNED].contains(code));
        if let Some(stop) = stop {
            let _ = append_event(state_root, "guardian.auto", "stopped", &[("exit_code", stop.to_string())]);
            return stop;
        }
        let now = seam.now_ns();
        crashes.retain(|at| now.saturating_sub(*at) < CRASH_WINDOW_NS);
        crashes.push(now);
        let exit_code = code.map_or_else(|| "none".to_owned(), |code| code.to_string());
        if crashes.len() > RESTARTS {
            let _ = append_event(state_root, "guardian.auto", "gave-up", &[("exit_code", exit_code)]);
            if windowed {
                let last = read_bounded(&state_root.join("last-error.log"), 64 * 1024).ok()
                    .map(|raw| String::from_utf8_lossy(&raw).into_owned()).unwrap_or_default();
                let reason = format!("It stopped unexpectedly {} times in 10 minutes, so it was not started again. \
                    Start Agent Rocko yourself to try again.\n\nLast error: {}", crashes.len(), readable(&last));
                error_box(state_root, &reason, "auto", seam);
            }
            return 1;
        }
        let _ = append_event(state_root, "guardian.auto", "restarted", &[("exit_code", exit_code),
            ("restarts", crashes.len().to_string())]);
    }
}
