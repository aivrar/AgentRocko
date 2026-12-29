//! The readiness loop end to end, with a fake child and short limits.
use super::startup_progress::{Limits, Watch};
use super::test_dir::TempDir;
use super::{ActiveState, ENVELOPE_PATHS, FileIdentity, ReadinessOutcome, Result, active_content, parse_active, watch_readiness};
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};

fn state() -> Result<TempDir> {
    Ok(TempDir::new("ar-startup-wait")?)
}

fn active() -> Result<ActiveState> {
    // A port nothing listens on: readiness never arrives.
    let port = std::net::TcpListener::bind("127.0.0.1:0")?.local_addr()?.port();
    Ok(ActiveState { build_id: "build-test".into(), activated_at_ns: 1, health_host: "127.0.0.1".into(),
        health_port: port, health_timeout_ms: 900_000, max_restart_attempts: 3, files: vec![] })
}

fn child(seconds: u32) -> Result<Child> {
    Ok(Command::new("ping.exe").args(["-n", &seconds.to_string(), "127.0.0.1"])
        .stdout(Stdio::null()).spawn()?)
}

const fn limits(quiet_ms: u64, ceiling_ms: u64) -> Limits {
    Limits {
        quiet: Duration::from_millis(quiet_ms),
        ceiling: Duration::from_millis(ceiling_ms),
        sample_every: Duration::from_millis(100),
        sample_limit: Duration::from_secs(10),
    }
}

/// Keeps `runtime-launch.log` growing until told to stop.
struct Writer { stop: Arc<AtomicBool>, thread: Option<thread::JoinHandle<()>> }

impl Writer {
    fn start(state: &Path) -> Self {
        let stop = Arc::new(AtomicBool::new(false));
        let log = state.join("runtime-launch.log");
        let flag = Arc::clone(&stop);
        let thread = thread::spawn(move || {
            while !flag.load(Ordering::Relaxed) {
                if let Ok(mut stream) = OpenOptions::new().create(true).append(true).open(&log) {
                    let _ = stream.write_all(b"x");
                }
                thread::sleep(Duration::from_millis(100));
            }
        });
        Self { stop, thread: Some(thread) }
    }
}

impl Drop for Writer {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

fn wait(child: &mut Child, active: &ActiveState, state: &Path, watch: &mut Watch) -> Result<ReadinessOutcome> {
    watch_readiness(child, active, state, &mut None, "launch-test", watch, &mut super::backend_check::Nothing)
}

fn events(state: &Path) -> Result<String> {
    Ok(fs::read_to_string(state.join("operations.jsonl"))?)
}

#[test]
fn a_silent_start_stops_at_the_window_with_its_reason_and_last_sample() -> Result<()> {
    let state = state()?;
    fs::write(state.join("runtime-launch.log"), b"seven")?;
    let mut child = child(60)?;
    let mut watch = Watch::with_probe(&state, None, limits(1500, 30_000));
    let started = Instant::now();
    let outcome = wait(&mut child, &active()?, &state, &mut watch)?;
    let elapsed = started.elapsed();
    let _ = child.kill();
    let _ = child.wait();
    assert!(matches!(outcome, ReadinessOutcome::HealthFailed));
    assert!(elapsed >= Duration::from_millis(1500) && elapsed < Duration::from_secs(10), "{elapsed:?}");
    let log = events(&state)?;
    assert!(log.contains("\"event_type\":\"guardian.runtime.startup-stalled\""), "{log}");
    assert!(log.contains("\"outcome\":\"no-progress\""), "{log}");
    assert!(log.contains("launch_log=5"), "{log}");
    assert!(log.contains("\"quiet_ms\""), "{log}");
    Ok(())
}

#[test]
fn a_slow_moving_start_outlives_the_window() -> Result<()> {
    let state = state()?;
    let mut child = child(5)?;
    let writer = Writer::start(&state);
    let mut watch = Watch::with_probe(&state, None, limits(1500, 60_000));
    let started = Instant::now();
    let outcome = wait(&mut child, &active()?, &state, &mut watch)?;
    drop(writer);
    assert!(matches!(outcome, ReadinessOutcome::Exited(_)));
    assert!(started.elapsed() > Duration::from_millis(1500));
    assert!(!state.join("operations.jsonl").exists());
    Ok(())
}

#[test]
fn a_growing_log_on_a_stuck_start_hits_the_ceiling() -> Result<()> {
    let state = state()?;
    let mut child = child(60)?;
    let writer = Writer::start(&state);
    let mut watch = Watch::with_probe(&state, None, limits(1500, 4000));
    let started = Instant::now();
    let outcome = wait(&mut child, &active()?, &state, &mut watch)?;
    let elapsed = started.elapsed();
    drop(writer);
    let _ = child.kill();
    let _ = child.wait();
    assert!(matches!(outcome, ReadinessOutcome::HealthFailed));
    assert!(elapsed >= Duration::from_secs(4) && elapsed < Duration::from_secs(12), "{elapsed:?}");
    assert!(events(&state)?.contains("\"outcome\":\"ceiling\""));
    Ok(())
}

#[test]
fn a_child_that_exits_during_a_sample_gets_no_further_samples() -> Result<()> {
    let state = state()?;
    let count = state.join("samples.txt");
    let target = count.clone();
    let probe = Box::new(move || {
        let _ = OpenOptions::new().create(true).append(true).open(&target)
            .and_then(|mut stream| stream.write_all(b"x"));
        let mut command = Command::new("ping.exe");
        command.args(["-n", "60", "127.0.0.1"]);
        command
    });
    let mut child = child(2)?;
    let mut watch = Watch::with_probe(&state, Some(probe), limits(30_000, 60_000));
    let outcome = wait(&mut child, &active()?, &state, &mut watch)?;
    assert!(matches!(outcome, ReadinessOutcome::Exited(_)));
    assert_eq!(fs::read(&count)?.len(), 1);
    assert!(watch.sampling());
    let dropped = Instant::now();
    drop(watch);
    assert!(dropped.elapsed() < Duration::from_secs(2));
    assert_eq!(fs::read(&count)?.len(), 1);
    Ok(())
}

#[test]
fn an_existing_active_file_keeps_its_saved_limit() -> Result<()> {
    let mut saved = active()?;
    saved.files = ENVELOPE_PATHS.iter().map(|path| FileIdentity {
        relative_path: (*path).to_owned(), bytes: 1, sha256: "a".repeat(64) }).collect();
    saved.health_timeout_ms = 300_000;
    assert_eq!(parse_active(&active_content(&saved))?.health_timeout_ms, 300_000);
    saved.health_timeout_ms = 900_000;
    assert_eq!(parse_active(&active_content(&saved))?.health_timeout_ms, 900_000);
    saved.health_timeout_ms = 900_001;
    assert!(parse_active(&active_content(&saved)).is_err());
    Ok(())
}

#[test]
fn a_new_install_starts_with_the_full_ceiling() {
    assert_eq!(super::DEFAULT_HEALTH_TIMEOUT_MS, 900_000);
}

#[test]
fn a_start_stopped_at_its_ceiling_is_not_called_silent() {
    use super::startup_timeout_message as message;
    // Live case: progress 4.9 s before the 15-minute ceiling.
    assert_eq!(message("ceiling", Duration::from_millis(4961), Duration::from_mins(15)),
        "Starting Agent Rocko did not finish within 15 minutes.");
    assert_eq!(message("ceiling", Duration::from_secs(4), Duration::from_mins(1)),
        "Starting Agent Rocko did not finish within 1 minute.");
    assert_eq!(message("ceiling", Duration::ZERO, Duration::from_secs(61)),
        "Starting Agent Rocko did not finish within 2 minutes.");
    assert_eq!(message("ceiling", Duration::ZERO, Duration::from_millis(300)),
        "Starting Agent Rocko did not finish within 1 minute.");
    assert_eq!(message("no-progress", Duration::from_secs(421), Duration::from_mins(15)),
        "Starting Agent Rocko stopped after 421 seconds without progress.");
}

/// A stand-in guest: answers in order, then repeats the last answer.
struct Scripted { answers: Vec<(Option<bool>, &'static str)>, next: usize, binds: &'static str, said: Word }

impl Scripted {
    fn answer(&mut self) -> (Option<bool>, &'static str) {
        let index = self.next.min(self.answers.len() - 1);
        self.next += 1;
        self.answers[index]
    }
}

impl super::backend_check::Probe for Scripted {
    fn running(&mut self) -> Option<bool> {
        let (running, _) = self.answer();
        self.next -= 1;
        running
    }

    fn guest(&mut self, binds: bool) -> Option<super::backend_check::Guest> {
        let (_, fields) = if binds { (None, "") } else { self.answer() };
        let mut values = std::collections::BTreeMap::from([("instance", "launch-test"), ("pid", "none"),
            ("procs", "none"), ("svc", "0:0"), ("oplog", "1:1"), ("shutdown_age_ms", "none"),
            ("tail_span_ms", "all"), ("binds", self.binds)]);
        for field in fields.split_whitespace() {
            let (key, value) = field.split_once('=')?;
            values.insert(key, value);
        }
        let line = values.iter().map(|(key, value)| format!("{key}={value}")).collect::<Vec<_>>().join(" ");
        super::backend_check::parse(line.as_bytes())
    }

    fn word(&mut self, _instance: &str) -> Word {
        self.said
    }
}

use super::backend_check::Word;

#[test]
fn a_service_that_started_and_died_ends_the_start_at_once_and_names_lost_binds() -> Result<()> {
    let state = state()?;
    let mut child = child(60)?;
    let mut watch = Watch::with_probe(&state, None, limits(30_000, 60_000));
    // The launch baseline, the service starting, then gone with the start process ended.
    let mut guest = Scripted { answers: vec![(Some(true), "pid=none svc=missing"), (Some(true), "pid=none svc=136:2"),
        (Some(true), "pid=none svc=136:2")], next: 0, binds: "missing", said: Word::Unknown };
    let started = Instant::now();
    let outcome = watch_readiness(&mut child, &active()?, &state, &mut None, "launch-test", &mut watch, &mut guest)?;
    let _ = child.kill();
    let _ = child.wait();
    assert!(matches!(outcome, ReadinessOutcome::BackendLost { binds_missing: true }));
    assert!(started.elapsed() < Duration::from_secs(10), "{:?}", started.elapsed());
    let log = events(&state)?;
    assert!(log.contains("\"event_type\":\"guardian.runtime.backend-lost\",\"outcome\":\"server-absent\""), "{log}");
    assert!(log.contains("\"binds\":\"missing\""), "{log}");
    Ok(())
}

#[test]
fn a_start_whose_service_never_started_is_left_to_the_quiet_rule() -> Result<()> {
    let state = state()?;
    let mut child = child(60)?;
    let mut watch = Watch::with_probe(&state, None, limits(600, 30_000));
    // Nothing runs in the guest and the service log never changes: not proof of a death.
    let mut guest = Scripted { answers: vec![(Some(true), "pid=none svc=missing")], next: 0, binds: "ok", said: Word::Unknown };
    let outcome = watch_readiness(&mut child, &active()?, &state, &mut None, "launch-test", &mut watch, &mut guest)?;
    let _ = child.kill();
    let _ = child.wait();
    assert!(matches!(outcome, ReadinessOutcome::HealthFailed));
    let log = events(&state)?;
    assert!(log.contains("guardian.runtime.startup-stalled") && !log.contains("backend-lost"), "{log}");
    Ok(())
}

#[test]
fn a_live_or_stopping_service_or_a_failed_check_never_ends_the_start() -> Result<()> {
    // One child for every case: each case ends at the quiet window, never at the child.
    let mut child = child(60)?;
    let cases: [&[(Option<bool>, &'static str)]; 5] = [
        &[(Some(true), "pid=none svc=missing"), (Some(true), "pid=alive svc=136:2")],
        &[(Some(true), "pid=none svc=missing"), (Some(true), "procs=stop svc=136:2")],
        &[(Some(true), "pid=none svc=missing"), (Some(true), "procs=serve svc=136:2")],
        &[(Some(true), "pid=none svc=missing"), (Some(true), "shutdown_age_ms=1 svc=136:2")],
        // A running-check that fails after the service was seen decides nothing either.
        &[(Some(true), "pid=none svc=missing"), (Some(true), "pid=alive svc=136:2"), (None, "")],
    ];
    for answers in cases {
        let state = state()?;
        let mut watch = Watch::with_probe(&state, None, limits(600, 30_000));
        let mut guest = Scripted { answers: answers.to_vec(), next: 0, binds: "ok", said: Word::Unknown };
        let outcome = watch_readiness(&mut child, &active()?, &state, &mut None, "launch-test", &mut watch, &mut guest)?;
        assert!(matches!(outcome, ReadinessOutcome::HealthFailed), "{answers:?}");
        assert!(!events(&state)?.contains("backend-lost"), "{answers:?}");
    }
    let _ = child.kill();
    let _ = child.wait();
    Ok(())
}

#[test]
fn a_stopped_distro_is_lost_with_its_binds_only_after_this_launch_said_serving() -> Result<()> {
    let mut child = child(60)?;
    let answers = vec![(Some(true), "pid=none svc=missing"), (Some(true), "pid=alive svc=136:2"), (Some(false), "")];
    let serving = state()?;
    let mut watch = Watch::with_probe(&serving, None, limits(30_000, 60_000));
    let mut guest = Scripted { answers: answers.clone(), next: 0, binds: "ok", said: Word::Serving };
    let outcome = watch_readiness(&mut child, &active()?, &serving, &mut None, "launch-test", &mut watch, &mut guest)?;
    assert!(matches!(outcome, ReadinessOutcome::BackendLost { binds_missing: true }));
    let log = events(&serving)?;
    assert!(log.contains("\"outcome\":\"distro-stopped-serving\"") && log.contains("\"binds\":\"distro-stopped\""), "{log}");
    // Stopping (a Shut down while starting) ends as the user's stop; no word (an older source) is left
    // to the quiet rule. Neither is a lost backend.
    for (said, user_stop) in [(Word::Stopping, true), (Word::Unknown, false)] {
        let state = state()?;
        let mut watch = Watch::with_probe(&state, None, limits(600, 30_000));
        let mut guest = Scripted { answers: answers.clone(), next: 0, binds: "ok", said };
        let outcome = watch_readiness(&mut child, &active()?, &state, &mut None, "launch-test", &mut watch, &mut guest)?;
        if user_stop {
            assert!(matches!(outcome, ReadinessOutcome::UserStopped), "{said:?}");
        } else {
            assert!(matches!(outcome, ReadinessOutcome::HealthFailed), "{said:?}");
        }
        assert!(!events(&state)?.contains("backend-lost"), "{said:?}");
    }
    let _ = child.kill();
    let _ = child.wait();
    Ok(())
}

#[test]
fn after_ready_a_lost_server_is_restarted_once_and_a_shutdown_only_rowed_once() -> Result<()> {
    let state = state()?;
    let active = active()?;
    let limits = limits(30_000, 60_000);
    let mut episode = super::backend_check::Episode::new(Instant::now(), limits);
    let mut shutting = Scripted { answers: vec![(Some(true), "pid=none svc=1:1 shutdown_age_ms=5000")], next: 0, binds: "ok", said: Word::Unknown };
    for _ in 0..3 {
        assert_eq!(super::backend_round(&mut shutting, &mut episode, &state, &active, 7, "launch-test", Duration::from_secs(40)).map(|lost| lost.reason), None);
    }
    let log = events(&state)?;
    assert_eq!(log.matches("guardian.backend.held").count(), 1, "{log}");
    assert!(log.contains("\"outcome\":\"shutdown-row\""), "{log}");
    let mut gone = Scripted { answers: vec![(Some(true), "pid=dead svc=1:1")], next: 0, binds: "ok", said: Word::Unknown };
    let mut fresh = super::backend_check::Episode::new(Instant::now(), limits);
    assert_eq!(super::backend_round(&mut gone, &mut fresh, &state, &active, 7, "launch-test", Duration::from_secs(40)).map(|lost| lost.reason),
        Some("backend-lost"));
    // Not rowed yet: `lost_after_ready` rows it once nothing has withdrawn it.
    assert!(!events(&state)?.contains("guardian.backend.lost"));
    Ok(())
}

#[test]
fn after_ready_a_stopped_distro_is_restarted_only_when_this_launch_said_serving() -> Result<()> {
    let active = active()?;
    let limits = limits(30_000, 60_000);
    for (said, expected, event) in [
        (Word::Serving, Some("backend-lost"), ""),
        (Word::Stopping, None, "\"event_type\":\"guardian.backend.held\",\"outcome\":\"stopping-word\""),
        (Word::Unknown, None, "\"event_type\":\"guardian.backend.held\",\"outcome\":\"distro-stopped\""),
    ] {
        let state = state()?;
        let mut episode = super::backend_check::Episode::new(Instant::now(), limits);
        let mut stopped = Scripted { answers: vec![(Some(false), "")], next: 0, binds: "ok", said };
        assert_eq!(super::backend_round(&mut stopped, &mut episode, &state, &active, 7, "launch-test",
            Duration::from_secs(40)).map(|lost| lost.reason), expected, "{said:?}");
        let log = fs::read_to_string(state.join("operations.jsonl")).unwrap_or_default();
        assert!(log.contains(event) && !log.contains("guardian.backend.lost"), "{said:?}");
    }
    Ok(())
}

#[test]
fn ready_runs_shorter_than_their_start_count_and_a_longer_one_clears_the_count() -> Result<()> {
    let state = state()?;
    let active = active()?;
    let start = Duration::from_secs(200);
    let mut short_runs = 0;
    // Three short-lived runs in a row reach the existing limit of three.
    for expected in 1..=3 {
        assert!(super::run_ended(&state, &active, Duration::from_secs(199), start, &mut short_runs));
        assert_eq!(short_runs, expected);
    }
    // A run that stayed ready at least as long as its start took clears the count.
    assert!(!super::run_ended(&state, &active, start, start, &mut short_runs));
    assert_eq!(short_runs, 0);
    let log = events(&state)?;
    assert_eq!(log.matches("\"outcome\":\"short-run\"").count(), 3, "{log}");
    assert!(log.contains("\"outcome\":\"long-run\"") && log.contains("\"ready_ms\":\"199000\"")
        && log.contains("\"start_ms\":\"200000\"") && log.contains("\"short_runs\":\"3\""), "{log}");
    Ok(())
}

/// A stand-in that says one word and counts every wsl question it is asked.
struct Counting { said: Word, asked: usize, running: Option<bool>, delay: Duration }

impl super::backend_check::Probe for Counting {
    fn running(&mut self) -> Option<bool> {
        self.asked += 1;
        thread::sleep(self.delay);
        self.running
    }

    fn guest(&mut self, _binds: bool) -> Option<super::backend_check::Guest> {
        self.asked += 1;
        None
    }

    fn word(&mut self, _instance: &str) -> Word {
        self.said
    }
}

#[test]
fn a_stopping_word_asks_no_wsl_question_and_holds_after_ready() -> Result<()> {
    let state = state()?;
    let mut episode = super::backend_check::Episode::new(Instant::now(), limits(30_000, 60_000));
    let mut probe = Counting { said: Word::Stopping, asked: 0, running: Some(true), delay: Duration::ZERO };
    for _ in 0..3 {
        assert_eq!(super::backend_round(&mut probe, &mut episode, &state, &active()?, 7, "launch-test",
            Duration::from_secs(40)).map(|lost| lost.reason), None);
    }
    assert_eq!(probe.asked, 0);
    let log = events(&state)?;
    assert_eq!(log.matches("\"event_type\":\"guardian.backend.held\",\"outcome\":\"stopping-word\"").count(), 1, "{log}");
    Ok(())
}

#[test]
fn a_start_the_user_stopped_skips_wsl_progress_probe() -> Result<()> {
    use std::sync::{Arc, atomic::{AtomicUsize, Ordering}};
    let first = state()?;
    let mut first_child = child(60)?;
    let probe_launches = Arc::new(AtomicUsize::new(0));
    let counter = Arc::clone(&probe_launches);
    let mut watch = Watch::with_probe(
        &first,
        Some(Box::new(move || {
            counter.fetch_add(1, Ordering::SeqCst);
            Command::new("cmd.exe")
        })),
        limits(600, 30_000),
    );
    let mut probe = Counting { said: Word::Stopping, asked: 0, running: Some(false), delay: Duration::ZERO };
    let outcome = watch_readiness(&mut first_child, &active()?, &first, &mut None, "launch-test", &mut watch, &mut probe)?;
    let _ = first_child.kill();
    let _ = first_child.wait();
    assert!(matches!(outcome, ReadinessOutcome::UserStopped));
    assert_eq!(probe.asked, 0);
    assert_eq!(probe_launches.load(Ordering::SeqCst), 0, "stopping marker must prevent WSL progress probe launches");
    Ok(())
}

#[test]
fn a_start_the_user_stopped_ends_as_the_user_stop_with_no_wsl_question() -> Result<()> {
    let first = state()?;
    let mut first_child = child(60)?;
    let mut watch = Watch::with_probe(&first, None, limits(600, 30_000));
    let mut probe = Counting { said: Word::Stopping, asked: 0, running: Some(false), delay: Duration::ZERO };
    let outcome = watch_readiness(&mut first_child, &active()?, &first, &mut None, "launch-test", &mut watch, &mut probe)?;
    let _ = first_child.kill();
    let _ = first_child.wait();
    assert!(matches!(outcome, ReadinessOutcome::UserStopped));
    assert_eq!(probe.asked, 0);
    let log = events(&first)?;
    assert!(log.contains("\"event_type\":\"guardian.runtime.user-stopped\",\"outcome\":\"stopping-word\""), "{log}");
    assert!(!log.contains("startup-stalled") && !log.contains("backend-lost"), "{log}");
    // With no word the old path stays: the quiet window is a failed start.
    let other = state()?;
    let mut second = child(60)?;
    let mut watch = Watch::with_probe(&other, None, limits(600, 30_000));
    let mut probe = Counting { said: Word::Unknown, asked: 0, running: Some(false), delay: Duration::ZERO };
    let outcome = watch_readiness(&mut second, &active()?, &other, &mut None, "launch-test", &mut watch, &mut probe)?;
    let _ = second.kill();
    let _ = second.wait();
    assert!(matches!(outcome, ReadinessOutcome::HealthFailed));
    assert!(events(&other)?.contains("guardian.runtime.startup-stalled"));
    Ok(())
}

#[test]
fn a_child_that_exits_during_a_slow_check_wins_over_its_lost_verdict() -> Result<()> {
    let state = state()?;
    // ping -n 2 ends after about one second; the check takes two and then says "lost".
    let mut child = child(2)?;
    let mut watch = Watch::with_probe(&state, None, limits(30_000, 60_000));
    let mut probe = Counting { said: Word::Serving, asked: 0, running: Some(false), delay: Duration::from_secs(2) };
    let outcome = watch_readiness(&mut child, &active()?, &state, &mut None, "launch-test", &mut watch, &mut probe)?;
    assert!(matches!(outcome, ReadinessOutcome::Exited(_)), "the exit must win");
    assert_eq!(probe.asked, 1);
    Ok(())
}

/// A Scripted guest that can also show the end of its service log.
struct Tailing(Scripted);

impl super::backend_check::Probe for Tailing {
    fn running(&mut self) -> Option<bool> { self.0.running() }
    fn guest(&mut self, binds: bool) -> Option<super::backend_check::Guest> { self.0.guest(binds) }
    fn word(&mut self, instance: &str) -> Word { self.0.word(instance) }
    fn service_tail(&mut self) -> Option<String> {
        Some("Traceback (most recent call last):\nSyntaxError: source code string cannot contain null bytes\n".into())
    }
}

/// F16 as the probe reports it: the probe's own command line names start, stop and serve.
fn f16() -> Tailing {
    Tailing(Scripted { answers: vec![(Some(true), "pid=none svc=missing procs=serve,start,stop others=none"),
        (Some(true), "pid=dead svc=136:2 procs=serve,start,stop others=none")], next: 0, binds: "ok", said: Word::Unknown })
}

#[test]
fn on_probation_a_server_that_died_ends_the_start_with_its_reason() -> Result<()> {
    let state = state()?;
    on_probation(&state)?;
    let mut child = child(60)?;
    let mut watch = Watch::with_probe(&state, None, limits(30_000, 60_000));
    let mut guest = f16();
    let started = Instant::now();
    let outcome = watch_readiness(&mut child, &active()?, &state, &mut None, "launch-test", &mut watch, &mut guest)?;
    let _ = child.kill();
    let _ = child.wait();
    assert!(matches!(outcome, ReadinessOutcome::BackendLost { binds_missing: false }));
    assert!(started.elapsed() < Duration::from_secs(10), "{:?}", started.elapsed());
    // Baseline, service seen and dead once, dead again: the third round decides.
    assert_eq!(guest.0.next, 3);
    let log = events(&state)?;
    assert!(log.contains("\"event_type\":\"guardian.runtime.backend-lost\",\"outcome\":\"source-update-server-gone\""), "{log}");
    assert!(log.contains("\"event_type\":\"guardian.application-source.server-gone\",\"outcome\":\"rollback\""), "{log}");
    assert!(log.contains("cannot contain null bytes"), "{log}");
    let last = fs::read_to_string(state.join("last-error.log"))?;
    assert!(last.contains("after a source update") && last.contains("previous source is restored")
        && last.contains("cannot contain null bytes"), "{last}");
    Ok(())
}

#[test]
fn without_a_source_update_the_same_death_ends_the_start_promptly_with_its_reason() -> Result<()> {
    let state = state()?;
    let mut child = child(60)?;
    // F17: before, this start sat out the quiet window (7 minutes live) and ended as a stall.
    let mut watch = Watch::with_probe(&state, None, limits(30_000, 60_000));
    let mut guest = f16();
    let started = Instant::now();
    let outcome = watch_readiness(&mut child, &active()?, &state, &mut None, "launch-test", &mut watch, &mut guest)?;
    let _ = child.kill();
    let _ = child.wait();
    assert!(matches!(outcome, ReadinessOutcome::BackendLost { binds_missing: false }));
    assert!(started.elapsed() < Duration::from_secs(10), "{:?}", started.elapsed());
    // Baseline, then two dead rounds in a row.
    assert_eq!(guest.0.next, 3);
    let log = events(&state)?;
    assert!(log.contains("\"event_type\":\"guardian.runtime.backend-lost\",\"outcome\":\"server-exited\""), "{log}");
    assert!(log.contains("\"event_type\":\"guardian.runtime.server-gone\",\"outcome\":\"restart\""), "{log}");
    assert!(!log.contains("source-update-server-gone") && !log.contains("startup-stalled"), "{log}");
    let last = fs::read_to_string(state.join("last-error.log"))?;
    assert!(last.contains("the server stopped during the start") && last.contains("after 3 failed starts in a row")
        && last.contains("cannot contain null bytes") && !last.contains("source update"), "{last}");
    Ok(())
}

#[test]
fn f17_a_shutdown_or_a_stop_during_a_start_never_ends_it() -> Result<()> {
    let mut child = child(60)?;
    let baseline = (Some(true), "pid=none svc=missing procs=serve,start,stop others=none");
    for (name, answers) in [
        ("stop.sh running", vec![baseline, (Some(true), "pid=dead svc=136:2 procs=serve,start,stop others=stop")]),
        ("shutdown row", vec![baseline, (Some(true), "pid=dead svc=136:2 procs=serve,start,stop others=none shutdown_age_ms=900")]),
        ("operations log tail short", vec![baseline,
            (Some(true), "pid=dead svc=136:2 procs=serve,start,stop others=none tail_span_ms=10")]),
        ("guest probe failing", vec![baseline, (Some(true), "pid=dead svc=136:2 procs=serve,start,stop others=none"),
            (None, "")]),
    ] {
        let state = state()?;
        let mut watch = Watch::with_probe(&state, None, limits(600, 30_000));
        let mut guest = Scripted { answers, next: 0, binds: "ok", said: Word::Unknown };
        let outcome = watch_readiness(&mut child, &active()?, &state, &mut None, "launch-test", &mut watch, &mut guest)?;
        assert!(matches!(outcome, ReadinessOutcome::HealthFailed), "{name}");
        let log = events(&state)?;
        assert!(!log.contains("backend-lost") && !state.join("last-error.log").exists(), "{name}: {log}");
    }
    let _ = child.kill();
    let _ = child.wait();
    Ok(())
}

#[test]
fn f17_after_an_in_place_restart_the_previous_launch_never_ends_the_new_start() -> Result<()> {
    let mut child = child(60)?;
    for (name, answers) in [
        // The previous launch's instance and pid files are still there, its server dead.
        ("previous launch's files", vec![(Some(true), "instance=launch-old pid=dead svc=136:1 procs=serve,start,stop others=none"),
            (Some(true), "instance=launch-old pid=dead svc=136:2 procs=serve,start,stop others=none")]),
        // The distro was terminated by the restart: nothing of this launch yet, then start.sh and its server.
        ("fresh distro", vec![(Some(true), "instance=none pid=none svc=missing procs=serve,start,stop others=none"),
            (Some(true), "instance=launch-test pid=none svc=136:1 procs=serve,start,stop others=start"),
            (Some(true), "instance=launch-test pid=alive svc=136:2 procs=serve,start,stop others=serve")]),
    ] {
        let state = state()?;
        let mut watch = Watch::with_probe(&state, None, limits(600, 30_000));
        let mut guest = Scripted { answers, next: 0, binds: "ok", said: Word::Unknown };
        let outcome = watch_readiness(&mut child, &active()?, &state, &mut None, "launch-test", &mut watch, &mut guest)?;
        assert!(matches!(outcome, ReadinessOutcome::HealthFailed), "{name}");
        assert!(!events(&state)?.contains("backend-lost"), "{name}");
    }
    let _ = child.kill();
    let _ = child.wait();
    Ok(())
}

/// A Scripted guest in which, while its service log is read, something happens meanwhile: the person closes
/// the window (the child is ended), this launch says "stopping", or AR leaves a restart request.
struct SlowTail { inner: Scripted, then_word: Option<Word>, request: Option<PathBuf>, reads: usize,
    close: Option<u32> }

impl SlowTail {
    fn new(answers: Vec<(Option<bool>, &'static str)>) -> Self {
        Self { inner: Scripted { answers, next: 0, binds: "ok", said: Word::Unknown },
            then_word: None, request: None, reads: 0, close: None }
    }
}

impl super::backend_check::Probe for SlowTail {
    fn running(&mut self) -> Option<bool> { self.inner.running() }
    fn guest(&mut self, binds: bool) -> Option<super::backend_check::Guest> { self.inner.guest(binds) }
    fn word(&mut self, instance: &str) -> Word { self.inner.word(instance) }
    fn service_tail(&mut self) -> Option<String> {
        self.reads += 1;
        if let Some(pid) = self.close {
            let _ = Command::new("taskkill.exe").args(["/PID", &pid.to_string(), "/F"]).stdout(Stdio::null())
                .stderr(Stdio::null()).status();
            thread::sleep(Duration::from_millis(300));
        }
        if let Some(word) = self.then_word {
            self.inner.said = word;
        }
        if let Some(folder) = self.request.as_ref() {
            let _ = fs::create_dir_all(folder);
            let _ = fs::write(folder.join("restart.request"), "restart launch-test\n");
        }
        Some("Traceback (most recent call last):\nSyntaxError: source code string cannot contain null bytes\n".into())
    }
}

const DEAD: &str = "pid=dead svc=1:1 procs=serve,start,stop others=none";

/// A lost verdict after ready, as `backend_round` returns it.
fn lost(signal: &'static str) -> super::Lost {
    super::Lost { reason: "backend-lost", signal, details: vec![("build_id", "build-test".to_owned())] }
}

#[test]
fn f17_after_ready_a_dead_server_is_lost_on_two_rounds_with_its_reason() -> Result<()> {
    let state = state()?;
    let active = active()?;
    let mut child = child(60)?;
    let mut episode = super::backend_check::Episode::new(Instant::now(), limits(30_000, 60_000));
    let mut guest = SlowTail::new(vec![(Some(true), DEAD)]);
    assert_eq!(super::backend_round(&mut guest, &mut episode, &state, &active, 7, "launch-test", Duration::from_secs(40)),
        None);
    let verdict = super::backend_round(&mut guest, &mut episode, &state, &active, 7, "launch-test", Duration::from_secs(40))
        .ok_or_else(|| super::fail("no verdict"))?;
    assert_eq!((verdict.reason, verdict.signal), ("backend-lost", "server-exited"));
    let outcome = super::lost_after_ready(&mut child, &state, &active, "launch-test", &mut guest, verdict, Instant::now())?;
    assert!(matches!(outcome, Some(super::RunningOutcome::BackendLost { reason: "backend-lost", .. })));
    let log = events(&state)?;
    assert_eq!(log.matches("\"event_type\":\"guardian.backend.lost\",\"outcome\":\"server-exited\"").count(), 1, "{log}");
    assert!(log.contains("\"event_type\":\"guardian.runtime.server-gone\",\"outcome\":\"backend-lost\""), "{log}");
    let last = fs::read_to_string(state.join("last-error.log"))?;
    assert!(last.contains("while Agent Rocko was running") && last.contains("on the same source")
        && last.contains("unless it already stopped 3 times within 60 minutes") && last.contains("cannot contain null bytes"),
        "{last}");
    // A stopped distro is not woken to read its log.
    let reads = guest.reads;
    let outcome = super::lost_after_ready(&mut child, &state, &active, "launch-test", &mut guest,
        lost(super::backend_check::STOPPED_SERVING), Instant::now())?;
    assert!(matches!(outcome, Some(super::RunningOutcome::BackendLost { .. })));
    assert_eq!(guest.reads, reads);
    let last = fs::read_to_string(state.join("last-error.log"))?;
    assert!(last.contains("Linux side stopped") && last.contains("(not readable)"), "{last}");
    let _ = child.kill();
    let _ = child.wait();
    Ok(())
}

#[test]
fn f17_after_ready_a_close_a_stop_or_a_restart_request_during_the_slow_read_wins() -> Result<()> {
    let active = active()?;
    // The person closes the window while the service log is read.
    let closed = state()?;
    let mut closing = child(60)?;
    let mut guest = SlowTail::new(vec![(Some(true), DEAD)]);
    guest.close = Some(closing.id());
    let outcome = super::lost_after_ready(&mut closing, &closed, &active, "launch-test", &mut guest, lost("server-exited"), Instant::now())?;
    assert!(matches!(outcome, Some(super::RunningOutcome::Exited(_))), "the close must win");
    assert!(!closed.join("last-error.log").exists() && !closed.join("operations.jsonl").exists());
    let mut runtime = child(60)?;
    // This launch says "stopping" meanwhile (the person's Shut down): no verdict, the monitor goes on watching.
    let stopped = state()?;
    let mut guest = SlowTail::new(vec![(Some(true), DEAD)]);
    guest.then_word = Some(Word::Stopping);
    let outcome = super::lost_after_ready(&mut runtime, &stopped, &active, "launch-test", &mut guest, lost("server-exited"), Instant::now())?;
    assert!(outcome.is_none());
    let log = events(&stopped)?;
    assert!(log.contains("\"event_type\":\"guardian.backend.held\",\"outcome\":\"stopping-word\"")
        && log.contains("\"withdrawn\":\"server-exited\"") && !log.contains("server-gone")
        && !log.contains("guardian.backend.lost"), "{log}");
    assert!(!stopped.join("last-error.log").exists());
    // AR asks for its own restart meanwhile: that restart, not a lost server.
    let asked = state()?;
    let mut guest = SlowTail::new(vec![(Some(true), DEAD)]);
    guest.request = Some(asked.join("application-source"));
    let outcome = super::lost_after_ready(&mut runtime, &asked, &active, "launch-test", &mut guest, lost("server-exited"), Instant::now())?;
    assert!(matches!(outcome, Some(super::RunningOutcome::RestartRequested { check: false })));
    assert!(!asked.join("last-error.log").exists()
        && !fs::read_to_string(asked.join("operations.jsonl")).unwrap_or_default().contains("guardian.backend.lost"));
    let _ = runtime.kill();
    let _ = runtime.wait();
    Ok(())
}

#[test]
fn f17_at_start_a_close_or_a_stop_during_the_slow_read_wins_before_anything_is_written() -> Result<()> {
    let answers = vec![(Some(true), "pid=none svc=missing procs=serve,start,stop others=none"),
        (Some(true), "pid=dead svc=136:2 procs=serve,start,stop others=none")];
    // This launch says "stopping" while the service log is read: the user's stop.
    let stopped = state()?;
    let mut runtime = child(60)?;
    let mut watch = Watch::with_probe(&stopped, None, limits(30_000, 60_000));
    let mut guest = SlowTail::new(answers.clone());
    guest.then_word = Some(Word::Stopping);
    let outcome = watch_readiness(&mut runtime, &active()?, &stopped, &mut None, "launch-test", &mut watch, &mut guest)?;
    let _ = runtime.kill();
    let _ = runtime.wait();
    assert!(matches!(outcome, ReadinessOutcome::UserStopped));
    let log = events(&stopped)?;
    assert!(log.contains("\"event_type\":\"guardian.runtime.user-stopped\",\"outcome\":\"stopping-word\"")
        && log.contains("\"withdrawn\":\"server-exited\"") && !log.contains("backend-lost"), "{log}");
    assert!(!stopped.join("last-error.log").exists());
    // The person closes the window while it is read.
    let closed = state()?;
    let mut closing = child(60)?;
    let mut watch = Watch::with_probe(&closed, None, limits(30_000, 60_000));
    let mut guest = SlowTail::new(answers);
    guest.close = Some(closing.id());
    let outcome = watch_readiness(&mut closing, &active()?, &closed, &mut None, "launch-test", &mut watch, &mut guest)?;
    assert!(matches!(outcome, ReadinessOutcome::Exited(_)), "the close must win");
    assert_eq!(guest.reads, 1);
    assert!(!events(&closed).unwrap_or_default().contains("backend-lost") && !closed.join("last-error.log").exists());
    Ok(())
}

#[test]
fn f17_servers_lost_after_ready_are_bounded_within_the_hour_whatever_their_runs_length() -> Result<()> {
    let start = Instant::now();
    let minutes = |n: u64| start + Duration::from_secs(n * 60);
    let mut lost = Vec::new();
    // Each run outlived its own start, so the short-run rule never counts them; this bound does.
    assert_eq!(super::lost_in_window(&mut lost, minutes(0)), 1);
    assert_eq!(super::lost_in_window(&mut lost, minutes(20)), 2);
    assert_eq!(super::lost_in_window(&mut lost, minutes(59)), 3);
    // A healthy stretch longer than the window forgets the older ones.
    assert_eq!(super::lost_in_window(&mut lost, minutes(130)), 1);
    assert_eq!(super::lost_in_window(&mut lost, minutes(150)), 2);
    assert_eq!(super::lost_in_window(&mut lost, minutes(191)), 2);
    // At the bound: safe mode, its row, and the reason where the person looks; the last note is kept as .1.
    let state = state()?;
    fs::write(state.join("last-error.log"), "Agent Rocko guardian: the server stopped while Agent Rocko was running\n")?;
    let reason = super::lost_bound_reached(&state, "build-test", 3)?;
    assert!(reason.contains("stopped 3 times within 60 minutes") && reason.contains("safe mode")
        && reason.contains("one fresh try"), "{reason}");
    assert!(state.join("safe-mode.guard").exists());
    let log = events(&state)?;
    assert!(log.contains("\"event_type\":\"guardian.safe-mode.entered\"") && log.contains("\"reason\":\"repeated-backend-lost\"")
        && log.contains("\"signal\":\"lost-after-ready\"") && log.contains("\"crash_count\":\"3\""), "{log}");
    assert!(fs::read_to_string(state.join("last-error.log"))?.contains("stopped 3 times"));
    assert!(fs::read_to_string(state.join("last-error.log.1"))?.contains("while Agent Rocko was running"));
    Ok(())
}

#[test]
fn after_ready_a_live_but_silent_server_is_only_recorded_once_per_window() -> Result<()> {
    let state = state()?;
    let active = active()?;
    // A quiet window of 1 s stands in for the 7 minutes.
    let mut episode = super::backend_check::Episode::new(Instant::now(), limits(1_000, 60_000));
    let mut guest = Tailing(Scripted { answers: vec![(Some(true), "pid=alive svc=1:1 procs=serve,start,stop others=serve")],
        next: 0, binds: "ok", said: Word::Serving });
    let round = |guest: &mut Tailing, episode: &mut super::backend_check::Episode| {
        super::backend_round(guest, episode, &state, &active, 7, "launch-test", Duration::from_secs(40))
    };
    assert_eq!(round(&mut guest, &mut episode), None);
    thread::sleep(Duration::from_millis(1_100));
    // Silent: one row, and no stop (None), so the monitor goes on watching; no restart, no count.
    assert_eq!(round(&mut guest, &mut episode), None);
    assert_eq!(round(&mut guest, &mut episode), None);
    assert_eq!(events(&state)?.matches("guardian.backend.silent").count(), 1);
    thread::sleep(Duration::from_millis(1_100));
    assert_eq!(round(&mut guest, &mut episode), None);
    let log = events(&state)?;
    assert_eq!(log.matches("\"event_type\":\"guardian.backend.silent\",\"outcome\":\"no-progress\"").count(), 2, "{log}");
    assert!(log.contains("\"health_failures\":\"4\"") && log.contains("\"health_failures\":\"6\"")
        && log.contains("\"guest\":\"pid=alive starting=false serving=true stopping=false svc=1:1 oplog=1:1\"")
        && log.contains("\"quiet_ms\":"), "{log}");
    assert!(!log.contains("server-gone") && !log.contains("backend.lost") && !state.join("last-error.log").exists(), "{log}");
    Ok(())
}

#[test]
fn the_note_keeps_the_end_of_the_service_log_from_a_whole_line() {
    let lines: Vec<String> = (0..200).map(|n| format!("line {n:03} {}", "x".repeat(20))).collect();
    let log = format!("{}\nRuntimeError: F16 live test: deliberate import failure\n\n", lines.join("\n"));
    let end = super::log_end(&log, 1500);
    assert!(end.ends_with("RuntimeError: F16 live test: deliberate import failure"), "{end}");
    assert!(end.starts_with("line ") && end.chars().count() <= 1500, "{end}");
    // Short logs are kept whole; a single long line is cut, not dropped.
    assert_eq!(super::log_end("one\ntwo\n", 1500), "one\ntwo");
    assert_eq!(super::log_end(&"y".repeat(2000), 1500), "y".repeat(1500));
    // A cut on a line start keeps that line.
    assert_eq!(super::log_end("aaaa\nbbbb", 4), "bbbb");
    assert_eq!(super::log_end("aaaa\nbbbb\ncc", 7), "bbbb\ncc");
    assert_eq!(super::log_end("", 1500), "");
}

/// A source update on probation: `active.guard` names an applied, not yet accepted request.
fn on_probation(state: &Path) -> Result<()> {
    fs::create_dir_all(state.join("application-source"))?;
    fs::write(state.join("application-source/active.guard"), format!(
        "AGENT_ROCKO_APPLICATION_SOURCE_UPDATE\t1\nrequest_id\tstartup-test\nbase_build_id\tbuild-{}\n\
         manifest_sha256\t{}\ncheckpoint_id\tstartup-test\n", "a".repeat(64), "b".repeat(64)))?;
    Ok(())
}

#[test]
fn on_probation_a_server_dead_before_the_first_sample_with_no_operations_log_still_ends_the_start() -> Result<()> {
    let state = state()?;
    on_probation(&state)?;
    let mut child = child(60)?;
    let mut watch = Watch::with_probe(&state, None, limits(30_000, 60_000));
    // The fast failure: the first sample already shows the dead launch's final service log, which never changes,
    // with this launch's instance file left behind; the operations log does not exist.
    let mut guest = Tailing(Scripted { answers: vec![(Some(true),
        "pid=dead svc=136:2 procs=serve,start,stop others=none oplog=missing tail_span_ms=unreadable")],
        next: 0, binds: "ok", said: Word::Unknown });
    let outcome = watch_readiness(&mut child, &active()?, &state, &mut None, "launch-test", &mut watch, &mut guest)?;
    let _ = child.kill();
    let _ = child.wait();
    assert!(matches!(outcome, ReadinessOutcome::BackendLost { binds_missing: false }));
    // The baseline round, then two dead rounds.
    assert_eq!(guest.0.next, 3);
    assert!(events(&state)?.contains("source-update-server-gone"));
    Ok(())
}

#[test]
fn on_probation_a_start_that_has_not_started_its_server_is_left_to_the_quiet_rule() -> Result<()> {
    let state = state()?;
    on_probation(&state)?;
    let mut child = child(60)?;
    let mut watch = Watch::with_probe(&state, None, limits(600, 30_000));
    let mut guest = f16();
    guest.0.answers = vec![(Some(true), "instance=none pid=none svc=missing procs=serve,start,stop others=none")];
    let outcome = watch_readiness(&mut child, &active()?, &state, &mut None, "launch-test", &mut watch, &mut guest)?;
    let _ = child.kill();
    let _ = child.wait();
    assert!(matches!(outcome, ReadinessOutcome::HealthFailed));
    let log = events(&state)?;
    assert!(log.contains("guardian.runtime.startup-stalled") && !log.contains("backend-lost"), "{log}");
    Ok(())
}

#[test]
fn ready_while_stop_choice_is_open_wins() -> Result<()> {
    use std::io::{Read, Write};
    let mut config = active()?;
    let state = state()?;
    let listener = std::net::TcpListener::bind("127.0.0.1:0")?;
    config.health_port = listener.local_addr()?.port();
    let mut host = child(10)?;
    let (outcome, keep) = super::readiness_choice(&mut host, &config, &state, None, None, "launch-test", || {
        std::thread::spawn(move || {
            if let Ok((mut stream, _)) = listener.accept() {
                let mut request = [0; 1024];
                let _ = stream.read(&mut request);
                let _ = stream.write_all(b"HTTP/1.1 200 OK\r\n\r\n{\"build_id\":\"build-test\",\"instance_id\":\"launch-test\"}");
            }
        });
        false
    })?;
    let _ = host.kill();
    let _ = host.wait();
    assert!(!keep && matches!(outcome, Some(ReadinessOutcome::Ready)));
    assert_eq!(fs::read_to_string(state.join("runtime-ready.guard"))?, "launch-test\n");
    Ok(())
}

#[test]
fn the_guest_stop_carries_the_folder_its_start_was_given() {
    let config = super::WslDistroConfig { distro_name: "linbox-Agent_Rocko".to_owned() };
    let state = Path::new("E:/portable/guardian-state");
    let command = super::guest_stop_command(&config, state).expect("resolve System32\\wsl.exe");
    assert_eq!(command.get_program(), super::windows_seam::system_wsl().expect("System32\\wsl.exe").as_os_str());
    let args: Vec<String> = command.get_args().map(|arg| arg.to_string_lossy().into_owned()).collect();
    assert_eq!(args, ["-d", "linbox-Agent_Rocko", "-u", "root", "--exec", "/bin/bash",
        "/usr/local/share/agent-rocko/source/packaging/linux/stop.sh"]);
    let envs: std::collections::BTreeMap<String, Option<String>> = command.get_envs()
        .map(|(key, value)| (key.to_string_lossy().into_owned(), value.map(|value| value.to_string_lossy().into_owned())))
        .collect();
    assert_eq!(envs.get("AGENT_ROCKO_SOURCE_UPDATE_ROOT").cloned().flatten().map(PathBuf::from),
        Some(state.join("application-source")));
    let wslenv = envs.get("WSLENV").cloned().flatten().unwrap_or_default();
    assert!(wslenv.split(':').any(|entry| entry == "AGENT_ROCKO_SOURCE_UPDATE_ROOT/pu"), "{wslenv}");
}

#[test]
fn a_start_given_up_with_nothing_on_probation_stops_like_a_close_and_keeps_its_reason() {
    use super::{ErrorKind, GuardianError, cancelled, end_cancelled_start, fail, ordinary_cancelled_start, unsettled_after};
    use std::cell::Cell;
    const TIMEOUT: &str = "Starting Agent Rocko did not finish within 5 minutes.";
    let unsettled = super::helper::Unsettled.to_string();
    assert!(ordinary_cancelled_start(&cancelled(TIMEOUT), false, false));
    assert!(!ordinary_cancelled_start(&cancelled(TIMEOUT), true, false), "a replacement keeps the strict path");
    assert!(!ordinary_cancelled_start(&cancelled(TIMEOUT), false, true), "a source update on probation too");
    assert!(!ordinary_cancelled_start(&fail(TIMEOUT), false, false));
    assert!(!ordinary_cancelled_start(&GuardianError(TIMEOUT.into(), ErrorKind::Unconfirmed), false, false));
    // Stopped and retired: the real reason and its kind, so the close releases the disks.
    let (stops, retires) = (Cell::new(0), Cell::new(0));
    let ended = end_cancelled_start(cancelled(TIMEOUT), || { stops.set(stops.get() + 1); Ok(()) },
        || { retires.set(retires.get() + 1); Ok(()) });
    assert_eq!((ended.0.as_str(), ended.1, stops.get(), retires.get()), (TIMEOUT, ErrorKind::Cancelled, 1, 1));
    // An ordinary stop failure is added to the reason; the job is still retired.
    let ended = end_cancelled_start(cancelled(TIMEOUT),
        || Err(fail("exact Agent Rocko WSL distro survived termination")), || { retires.set(retires.get() + 1); Ok(()) });
    assert!(ended.0.starts_with(TIMEOUT) && ended.0.contains("survived termination"), "{}", ended.0);
    assert_eq!((ended.1, retires.get()), (ErrorKind::Cancelled, 2));
    // A stop Windows cannot confirm stays unconfirmed, still naming the reason first.
    let ended = end_cancelled_start(cancelled(TIMEOUT), || Err(GuardianError(unsettled.clone(), ErrorKind::Unconfirmed)),
        || Ok(()));
    assert_eq!(ended.1, ErrorKind::Unconfirmed);
    assert!(ended.0.starts_with(TIMEOUT) && ended.0.contains(&unsettled), "{}", ended.0);
    // A job that cannot be retired is unsettled too.
    let ended = end_cancelled_start(cancelled(TIMEOUT), || Ok(()), || Err(fail("Windows is still stopping the helper")));
    assert_eq!(ended.1, ErrorKind::Unconfirmed);
    assert!(ended.0.starts_with(TIMEOUT) && ended.0.ends_with(&unsettled), "{}", ended.0);
    // The strict path keeps the reason as well, and never repeats the unsettled words.
    let strict = unsettled_after(&cancelled(TIMEOUT));
    assert_eq!((strict.0, strict.1), (format!("{TIMEOUT} {unsettled}"), ErrorKind::Unconfirmed));
    let again = unsettled_after(&GuardianError(unsettled.clone(), ErrorKind::Unconfirmed));
    assert_eq!(again.0, unsettled);
}

fn guest_of(fields: &str) -> Option<super::backend_check::Guest> {
    let line = format!("instance=launch-test svc=0:0 oplog=1:1 shutdown_age_ms=none tail_span_ms=all binds=ok {fields}");
    super::backend_check::parse(line.as_bytes())
}

#[test]
fn a_user_stop_is_finished_only_when_nothing_of_it_is_left() {
    use super::backend_check::stop_finished;
    assert!(stop_finished(Some(false), None, "launch-test"));
    for done in ["pid=dead procs=none", "pid=none procs=none", "pid=dead procs=serve others=none"] {
        assert!(stop_finished(Some(true), guest_of(done).as_ref(), "launch-test"), "{done}");
    }
    assert!(stop_finished(Some(true), guest_of("pid=none procs=none").map(|mut guest| { guest.instance = None; guest })
        .as_ref(), "launch-test"), "an identity removed by the stop");
    for busy in ["pid=alive procs=none", "pid=dead procs=stop", "pid=dead procs=serve", "pid=dead procs=start",
        "pid=none procs=none others=setup", "pid=invalid procs=none"] {
        assert!(!stop_finished(Some(true), guest_of(busy).as_ref(), "launch-test"), "{busy}");
    }
    assert!(!stop_finished(Some(true), guest_of("pid=dead procs=none").as_ref(), "launch-other"), "another launch");
    assert!(!stop_finished(Some(true), None, "launch-test"), "an unread guest");
    assert!(!stop_finished(None, None, "launch-test"), "an unread distro list");
}

fn watch_stop(answers: Vec<(Option<bool>, &'static str)>, said: Word, seconds: u32)
    -> Result<(super::RunningOutcome, usize, String)> {
    let state = state()?;
    let mut runtime = child(seconds)?;
    let mut guest = Scripted { answers, next: 0, binds: "ok", said };
    let outcome = super::watch_ready_runtime(&mut runtime, &state, &active()?, "launch-test", &mut guest,
        Some("linbox-Agent_Rocko"), Duration::from_millis(50));
    let still_running = runtime.try_wait()?.is_none();
    let _ = runtime.kill();
    let _ = runtime.wait();
    let outcome = outcome?;
    if matches!(outcome, super::RunningOutcome::UserStopped) {
        assert!(still_running, "the watch only reports; the loop closes the runtime");
    }
    Ok((outcome, guest.next, fs::read_to_string(state.join("operations.jsonl")).unwrap_or_default()))
}

#[test]
fn after_ready_a_finished_user_stop_ends_the_watch_cleanly() -> Result<()> {
    // The distro itself stopped after "stopping": the guest is never asked, so it is not started again.
    let (outcome, asked, log) = watch_stop(vec![(Some(false), "")], Word::Stopping, 60)?;
    assert!(matches!(outcome, super::RunningOutcome::UserStopped));
    assert_eq!(asked, 0);
    assert!(log.contains("\"event_type\":\"guardian.runtime.user-stopped\",\"outcome\":\"backend-stopped\""), "{log}");
    // A running distro: not while the stop, the server or a start is still there; then at once.
    let (outcome, asked, _) = watch_stop(vec![(Some(true), "pid=alive procs=stop others=stop"),
        (Some(true), "pid=alive procs=serve others=serve"), (Some(true), "pid=dead procs=start others=start"),
        (Some(true), "pid=dead procs=none others=none")], Word::Stopping, 60)?;
    assert!(matches!(outcome, super::RunningOutcome::UserStopped));
    assert_eq!(asked, 4, "each unfinished answer was waited through");
    Ok(())
}

#[test]
fn after_ready_a_stopped_backend_without_the_stopping_word_is_never_a_user_stop() -> Result<()> {
    let (outcome, _, log) = watch_stop(vec![(Some(false), "")], Word::Unknown, 3)?;
    assert!(!matches!(outcome, super::RunningOutcome::UserStopped));
    assert!(!log.contains("guardian.runtime.user-stopped"), "{log}");
    Ok(())
}
