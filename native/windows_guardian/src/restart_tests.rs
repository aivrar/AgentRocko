//! P2 (a restart AR asks for) and P6 (the notice after a failed fresh try), baby step 7, build GB.
use super::{ActiveState, GUARD_UNREADABLE, MAX_CONTROL_BYTES, Result, RunningOutcome, SafeModeState, ago,
    enter_safe_mode, monitor_ready_runtime, now_ns, parse_safe_mode, read_bounded, safe_mode_notice,
    take_restart_request};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};

static NEXT: AtomicU64 = AtomicU64::new(0);

fn state() -> Result<PathBuf> {
    let path = std::env::temp_dir().join(format!("ar-restart-{}-{}",
        std::process::id(), NEXT.fetch_add(1, Ordering::Relaxed)));
    fs::create_dir_all(path.join("application-source"))?;
    Ok(path)
}

fn request(state: &Path, text: &str) -> Result<PathBuf> {
    let path = state.join("application-source").join("restart.request");
    fs::write(&path, text)?;
    Ok(path)
}

fn events(state: &Path) -> String {
    fs::read_to_string(state.join("operations.jsonl")).unwrap_or_default()
}

#[test]
fn a_request_for_this_launch_is_taken_once_and_says_whether_to_check() -> Result<()> {
    let state = state()?;
    for (text, check) in [("restart launch-7\n", false), ("restart-check launch-7\n", true)] {
        let path = request(&state, text)?;
        assert_eq!(take_restart_request(&state, "launch-7"), Some(check), "{text}");
        assert!(!path.exists() && !state.join("application-source/restart.taken").exists());
        assert_eq!(take_restart_request(&state, "launch-7"), None, "a request is taken once");
    }
    assert_eq!(events(&state), "", "a request taken writes no refusal row");
    Ok(())
}

#[test]
fn a_request_for_another_launch_or_in_another_form_is_removed_with_one_row() -> Result<()> {
    for (text, outcome) in [("restart launch-6\n", "other-launch"), ("restart launch-7", "invalid"),
        ("restart launch-7 now\n", "invalid"), ("stop launch-7\n", "invalid"), ("restart launch-7\nrestart launch-7\n", "invalid")] {
        let state = state()?;
        let path = request(&state, text)?;
        assert_eq!(take_restart_request(&state, "launch-7"), None, "{text:?}");
        assert!(!path.exists(), "{text:?}");
        let log = events(&state);
        assert_eq!(log.matches("guardian.runtime.restart-refused").count(), 1, "{log}");
        assert!(log.contains(&format!("\"outcome\":\"{outcome}\"")), "{text:?}: {log}");
        assert!(log.contains("\"launch\":\"launch-7\""), "the row names the launch it checked for: {log}");
    }
    // No request, or a folder in its place: nothing happens.
    let state = state()?;
    assert_eq!(take_restart_request(&state, "launch-7"), None);
    fs::create_dir(state.join("application-source/restart.request"))?;
    assert_eq!(take_restart_request(&state, "launch-7"), None);
    assert_eq!(events(&state), "");
    Ok(())
}

fn active() -> Result<ActiveState> {
    let port = std::net::TcpListener::bind("127.0.0.1:0")?.local_addr()?.port();
    Ok(ActiveState { build_id: "build-test".into(), activated_at_ns: 1, health_host: "127.0.0.1".into(),
        health_port: port, health_timeout_ms: 900_000, max_restart_attempts: 3, files: vec![] })
}

fn child(seconds: u32) -> Result<Child> {
    Ok(Command::new("ping.exe").args(["-n", &seconds.to_string(), "127.0.0.1"])
        .stdout(Stdio::null()).spawn()?)
}

#[test]
fn a_ready_runtime_ends_its_watch_on_its_own_restart_request() -> Result<()> {
    let state = state()?;
    let mut runtime = child(60)?;
    request(&state, "restart-check launch-test\n")?;
    let started = std::time::Instant::now();
    let outcome = monitor_ready_runtime(&mut runtime, &state, &active()?, "launch-test",
        &mut super::backend_check::Nothing);
    let still_running = runtime.try_wait()?.is_none();
    let _ = runtime.kill();
    let _ = runtime.wait();
    assert!(matches!(outcome?, RunningOutcome::RestartRequested { check: true }));
    assert!(started.elapsed() < std::time::Duration::from_secs(5), "taken on the first pass");
    assert!(still_running, "the watch only reports; the loop stops the runtime");
    Ok(())
}

#[test]
fn the_failed_fresh_try_notice_names_when_why_and_what_to_do() -> Result<()> {
    let ten_minutes = 10 * 60 * 1_000_000_000;
    let prior = SafeModeState { build_id: "build-test".into(), reason: "repeated-runtime-failure".into(),
        crash_count: 3, entered_at_ns: now_ns()? - ten_minutes };
    let notice = safe_mode_notice(&prior, None);
    for words in ["still in safe mode", "10 minutes ago", "after 3 failed runs (repeated-runtime-failure)",
        "one fresh start", "guardian-state\\operations.jsonl", "another fresh try"] {
        assert!(notice.contains(words), "{words}: {notice}");
    }
    assert_eq!(ago(now_ns()?), "less than a minute");
    assert_eq!(ago(now_ns()? - 3 * 3600 * 1_000_000_000), "3 hours");
    Ok(())
}

#[test]
fn a_fresh_try_ended_by_an_error_or_a_damaged_record_is_told_plainly() -> Result<()> {
    let prior = SafeModeState { build_id: "build-test".into(), reason: "repeated-runtime-failure".into(),
        crash_count: 2, entered_at_ns: now_ns()? };
    let notice = safe_mode_notice(&prior, Some("Base application setup failed."));
    assert!(notice.contains("What stopped it: Base application setup failed.") && notice.contains("after 2 failed runs"),
        "{notice}");
    let damaged = SafeModeState { build_id: "unknown".into(), reason: GUARD_UNREADABLE.into(), crash_count: 0,
        entered_at_ns: now_ns()? };
    let notice = safe_mode_notice(&damaged, None);
    assert!(notice.contains("could not be read") && !notice.contains("failed runs"), "{notice}");
    Ok(())
}

#[test]
fn a_failed_fresh_try_keeps_the_first_entry_time_and_the_count_goes_on() -> Result<()> {
    let state = state()?;
    let prior = SafeModeState { build_id: "build-test".into(), reason: "repeated-runtime-failure".into(),
        crash_count: 3, entered_at_ns: 1_700_000_000_000_000_000 };
    enter_safe_mode(&state, "build-test", "repeated-runtime-failure", "start-failures", 1, Some(&prior))?;
    let kept = parse_safe_mode(&read_bounded(&state.join("safe-mode.guard"), MAX_CONTROL_BYTES)?)?;
    assert_eq!((kept.crash_count, kept.entered_at_ns), (4, prior.entered_at_ns));
    enter_safe_mode(&state, "build-test", "repeated-runtime-failure", "start-failures", 2, None)?;
    let fresh = parse_safe_mode(&read_bounded(&state.join("safe-mode.guard"), MAX_CONTROL_BYTES)?)?;
    assert!(fresh.crash_count == 2 && fresh.entered_at_ns > prior.entered_at_ns);
    assert!(events(&state).contains("\"crash_count\":\"4\""), "{}", events(&state));
    Ok(())
}
