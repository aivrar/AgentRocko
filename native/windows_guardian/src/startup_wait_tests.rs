//! The readiness loop end to end, with a fake child and short limits.
use super::startup_progress::{Limits, Watch};
use super::{ActiveState, ENVELOPE_PATHS, FileIdentity, ReadinessOutcome, Result, active_content, parse_active, watch_readiness};
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::thread;
use std::time::{Duration, Instant};

static NEXT: AtomicU64 = AtomicU64::new(0);

fn state() -> Result<PathBuf> {
    let path = std::env::temp_dir().join(format!("ar-startup-wait-{}-{}",
        std::process::id(), NEXT.fetch_add(1, Ordering::Relaxed)));
    fs::create_dir_all(&path)?;
    Ok(path)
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
        assert_eq!(super::backend_round(&mut shutting, &mut episode, &state, &active, 7, "launch-test", Duration::from_secs(40)), None);
    }
    let log = events(&state)?;
    assert_eq!(log.matches("guardian.backend.held").count(), 1, "{log}");
    assert!(log.contains("\"outcome\":\"shutdown-row\""), "{log}");
    let mut gone = Scripted { answers: vec![(Some(true), "pid=dead svc=1:1")], next: 0, binds: "ok", said: Word::Unknown };
    let mut fresh = super::backend_check::Episode::new(Instant::now(), limits);
    assert_eq!(super::backend_round(&mut gone, &mut fresh, &state, &active, 7, "launch-test", Duration::from_secs(40)),
        Some("backend-lost"));
    assert!(events(&state)?.contains("\"event_type\":\"guardian.backend.lost\",\"outcome\":\"server-exited\""));
    Ok(())
}

#[test]
fn after_ready_a_stopped_distro_is_restarted_only_when_this_launch_said_serving() -> Result<()> {
    let active = active()?;
    let limits = limits(30_000, 60_000);
    for (said, expected, event) in [
        (Word::Serving, Some("backend-lost"), "\"event_type\":\"guardian.backend.lost\",\"outcome\":\"distro-stopped-serving\""),
        (Word::Stopping, None, "\"event_type\":\"guardian.backend.held\",\"outcome\":\"stopping-word\""),
        (Word::Unknown, None, "\"event_type\":\"guardian.backend.held\",\"outcome\":\"distro-stopped\""),
    ] {
        let state = state()?;
        let mut episode = super::backend_check::Episode::new(Instant::now(), limits);
        let mut stopped = Scripted { answers: vec![(Some(false), "")], next: 0, binds: "ok", said };
        assert_eq!(super::backend_round(&mut stopped, &mut episode, &state, &active, 7, "launch-test",
            Duration::from_secs(40)), expected, "{said:?}");
        assert!(events(&state)?.contains(event), "{said:?}");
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
            Duration::from_secs(40)), None);
    }
    assert_eq!(probe.asked, 0);
    let log = events(&state)?;
    assert_eq!(log.matches("\"event_type\":\"guardian.backend.held\",\"outcome\":\"stopping-word\"").count(), 1, "{log}");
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
fn without_a_source_update_the_same_death_keeps_todays_quiet_rule() -> Result<()> {
    let state = state()?;
    let mut child = child(60)?;
    let mut watch = Watch::with_probe(&state, None, limits(600, 30_000));
    let mut guest = f16();
    let outcome = watch_readiness(&mut child, &active()?, &state, &mut None, "launch-test", &mut watch, &mut guest)?;
    let _ = child.kill();
    let _ = child.wait();
    assert!(matches!(outcome, ReadinessOutcome::HealthFailed));
    let log = events(&state)?;
    assert!(log.contains("guardian.runtime.startup-stalled") && !log.contains("backend-lost"), "{log}");
    assert!(!state.join("last-error.log").exists());
    Ok(())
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
