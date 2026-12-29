//! Is AR's server gone, or alive and busy? Asked only after health has failed.
//!
//! Two bounded children, each killed at the existing sample limit: first
//! `wsl --list --verbose` (it never boots a distro), then, only when the
//! distro is listed as running, one read-only guest script. A check that fails
//! or overruns decides nothing that round. In doubt the window is left alone:
//! AR reopening after the user pressed Shut down is worse than a late restart.
//!
//! A stopped distro says nothing by itself: the user's Shut down stops it too.
//! AR's state word, written on the Windows side, tells the two apart.
use super::startup_progress::{Limits, Progress};
use super::{Path, PathBuf, read_bounded};
use std::process::{Command, ExitStatus};
use std::time::{Duration, Instant};

const MAX_OUTPUT_BYTES: u64 = 4096;
/// The list grows with every registered distro (21 here: 3,136 bytes); a cut list would read as unknown.
const MAX_LIST_BYTES: u64 = 65_536;
const GUEST: &str = include_str!("backend_check.py");

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Server { Alive, Dead, Absent, Invalid }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Binds { Ok, Missing, Unknown, Unasked }

/// What the guest showed. `None` in a field means it could not be read.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Guest {
    pub instance: Option<String>,
    pub server: Server,
    /// `start.sh` runs, or (reported only in `others`) the host's `setup.sh`.
    pub starting: bool,
    pub stopping: bool,
    pub serving: bool,
    pub svc: String,
    pub oplog: String,
    pub shutdown_age_ms: Option<u64>,
    /// `Some(u64::MAX)` when the whole log fits in the tail; `None` when unreadable.
    pub tail_span_ms: Option<u64>,
    pub binds: Binds,
    /// A start, stop, setup or server process other than the probe itself (`others`); `None` when not reported.
    /// F17: `starting`, `stopping` and `serving` above are read from `others` too. Only an older probe
    /// without that token leaves them to `procs`, which also matches the probe's own command line.
    pub launch_alive: Option<bool>,
}

impl Guest {
    pub fn logs(&self) -> String {
        format!("{} {}", self.svc, self.oplog)
    }

    /// The sample a row may carry: fixed words and the two logs' size and time, nothing of the user's.
    pub fn sample(&self) -> String {
        let server = match self.server { Server::Alive => "alive", Server::Dead => "dead", Server::Absent => "none",
            Server::Invalid => "invalid" };
        format!("pid={server} starting={} serving={} stopping={} svc={} oplog={}", self.starting, self.serving,
            self.stopping, self.svc, self.oplog)
    }
}

fn number(value: &str) -> Option<u64> {
    value.parse().ok()
}

pub fn parse(raw: &[u8]) -> Option<Guest> {
    let text = std::str::from_utf8(raw).ok()?;
    let mut fields = std::collections::BTreeMap::new();
    for token in text.split_whitespace() {
        let (key, value) = token.split_once('=')?;
        if fields.insert(key, value).is_some() {
            return None;
        }
    }
    let get = |key: &str| fields.get(key).copied();
    let procs = get("procs")?;
    let procs: Vec<&str> = get("others").unwrap_or(procs).split(',').collect();
    let instance = match get("instance")? {
        "none" => None,
        value => Some(value.to_owned()),
    };
    Some(Guest {
        instance,
        server: match get("pid")? {
            "alive" => Server::Alive,
            "dead" => Server::Dead,
            "none" => Server::Absent,
            _ => Server::Invalid,
        },
        starting: procs.contains(&"start") || procs.contains(&"setup"),
        stopping: procs.contains(&"stop"),
        serving: procs.contains(&"serve"),
        svc: get("svc")?.to_owned(),
        oplog: get("oplog")?.to_owned(),
        shutdown_age_ms: match get("shutdown_age_ms")? {
            "none" => None,
            value => Some(number(value)?),
        },
        tail_span_ms: match get("tail_span_ms")? {
            "all" => Some(u64::MAX),
            "unreadable" => None,
            value => Some(number(value)?),
        },
        binds: match get("binds")? {
            "ok" => Binds::Ok,
            "missing" => Binds::Missing,
            "unasked" => Binds::Unasked,
            _ => Binds::Unknown,
        },
        launch_alive: get("others").map(|value| value != "none"),
    })
}

/// AR's last word for this launch, from `application-source\runtime-state`:
/// "serving <instance>" once the server serves, "stopping <instance>" as the
/// first act of its shutdown. Absent, unreadable or another launch's: unknown.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Word { Serving, Stopping, Unknown }

pub const WORD_FILE: &str = "runtime-state";

pub fn word(raw: &[u8], instance: &str) -> Word {
    let Ok(text) = std::str::from_utf8(raw) else { return Word::Unknown; };
    let Some(line) = text.strip_suffix('\n') else { return Word::Unknown; };
    match line.split_once(' ') {
        Some(("serving", seen)) if seen == instance => Word::Serving,
        Some(("stopping", seen)) if seen == instance => Word::Stopping,
        _ => Word::Unknown,
    }
}

/// After this launch said "stopping": its backend is down. Either the distro stopped, or it still runs with no
/// server, start, stop or serve process left, for this launch (or with its identity already removed). Anything
/// unread, or a stop still under way, is not an answer.
pub fn stop_finished(running: Option<bool>, guest: Option<&Guest>, instance: &str) -> bool {
    match (running, guest) {
        (Some(false), _) => true,
        (Some(true), Some(guest)) => matches!(guest.server, Server::Dead | Server::Absent)
            && !guest.serving && !guest.starting && !guest.stopping
            && guest.instance.as_deref().is_none_or(|seen| seen == instance),
        _ => false,
    }
}

/// What one check concluded.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Judgement {
    /// The server is gone; the signal names what showed it.
    Gone(&'static str),
    /// A server or start process is alive; whether it is stuck is judged by progress.
    Alive,
    /// Nothing is decided; the signal names why.
    Hold(&'static str),
}

/// The one `Gone` read from the distro itself (stopped after this launch said "serving"): one round decides it.
pub const STOPPED_SERVING: &str = "distro-stopped-serving";

/// `window` is how far back a shutdown row counts: since the last healthy probe
/// (or the launch), plus one probe interval. `service_seen` is false during a
/// start until the guest's service log has changed in this launch.
pub fn judge(running: Option<bool>, guest: Option<&Guest>, window: Duration, instance: &str,
    service_seen: bool, said: Word) -> Judgement {
    let window_ms = u64::try_from(window.as_millis()).unwrap_or(u64::MAX);
    // The user's Shut down (or any AR shutdown) of this launch is never restarted.
    if said == Word::Stopping {
        return Judgement::Hold("stopping-word");
    }
    match running {
        None => return Judgement::Hold("running-check-failed"),
        // Serving and then stopped without saying so: it died. Anything else may be a Shut down.
        Some(false) if said == Word::Serving => return Judgement::Gone(STOPPED_SERVING),
        Some(false) => return Judgement::Hold("distro-stopped"),
        Some(true) => {}
    }
    let Some(guest) = guest else { return Judgement::Hold("guest-check-failed"); };
    if guest.instance.as_deref().is_some_and(|seen| seen != instance) {
        return Judgement::Hold("other-instance");
    }
    if guest.stopping {
        return Judgement::Hold("stop-running");
    }
    if guest.shutdown_age_ms.is_some_and(|age| age <= window_ms) {
        return Judgement::Hold("shutdown-row");
    }
    if guest.server == Server::Alive || guest.starting || guest.serving {
        return Judgement::Alive;
    }
    if !service_seen {
        return Judgement::Hold("service-not-started");
    }
    if guest.server == Server::Invalid {
        return Judgement::Hold("server-identity-invalid");
    }
    // A shutdown row older than the tail cannot be ruled out: leave it. An absent log has no rows at all.
    if guest.oplog != "missing" && guest.tail_span_ms.is_none_or(|span| span < window_ms) {
        return Judgement::Hold("log-tail-short");
    }
    Judgement::Gone(if guest.server == Server::Dead { "server-exited" } else { "server-absent" })
}

/// The signal of the probation rule below.
pub const PROBATION_GONE: &str = "source-update-server-gone";

/// F16: while a source update is on probation, one round says the server is dead when the distro runs, the host
/// started the service in this launch, this launch's server pid is dead or was never written, no `start.sh`,
/// `stop.sh`, `setup.sh` or `run_service.py` process is alive apart from the probe itself, and no shutdown is under way. Every slow
/// start phase keeps one of those processes alive. Two rounds in a row are needed (`DeadRounds`).
///
/// "Started in this launch": the service log changed since the first sample (`service_seen`), or the guest's instance
/// file names this launch. `start.sh` writes that file from the guardian's per-launch id before its server step, and
/// the server's exec leaves it in place, so a server that died before the first sample still counts.
///
/// No shutdown under way: no `distro.shutdown.started` row within the window, and the operations log's tail reaches
/// back over the window so an older row cannot hide. An absent log has no rows at all; an unreadable one stays in doubt.
///
/// F17: the start watch asks this rule for every start (`probation` true); the trial only decides what follows
/// (the source rolled back, or the same source started again). A probe without `others` never reads dead here.
pub fn dead_on_probation(probation: bool, running: Option<bool>, guest: Option<&Guest>, window: Duration,
    instance: &str, service_seen: bool, said: Word) -> bool {
    let window_ms = u64::try_from(window.as_millis()).unwrap_or(u64::MAX);
    let Some(guest) = guest else { return false; };
    let started = service_seen || guest.instance.as_deref() == Some(instance);
    let no_log = guest.oplog == "missing";
    probation && said != Word::Stopping && running == Some(true) && started
        && guest.launch_alive == Some(false)
        && matches!(guest.server, Server::Dead | Server::Absent)
        && guest.instance.as_deref().is_none_or(|seen| seen == instance)
        && guest.shutdown_age_ms.is_none_or(|age| age > window_ms)
        && (no_log || guest.tail_span_ms.is_some_and(|span| span >= window_ms))
}

/// Consecutive dead rounds of the probation rule; any other round starts the count again.
#[derive(Debug, Default)]
pub struct DeadRounds(u8);

impl DeadRounds {
    pub const fn observe(&mut self, dead: bool) -> bool {
        self.0 = if dead { self.0.saturating_add(1) } else { 0 };
        self.0 >= 2
    }
}

/// The three questions a check asks. A stand-in answers them in tests.
pub trait Probe {
    fn running(&mut self) -> Option<bool>;
    fn guest(&mut self, binds: bool) -> Option<Guest>;
    fn word(&mut self, instance: &str) -> Word;
    /// The end of the guest's service log, for the person; `None` when it cannot be read.
    fn service_tail(&mut self) -> Option<String> { None }
}

/// No distro configured: nothing can be checked, so nothing is ever decided.
pub struct Nothing;

impl Probe for Nothing {
    fn running(&mut self) -> Option<bool> { None }
    fn guest(&mut self, _binds: bool) -> Option<Guest> { None }
    fn word(&mut self, _instance: &str) -> Word { Word::Unknown }
}

pub struct Wsl {
    distro: String,
    word_file: PathBuf,
    word_read: Option<std::sync::mpsc::Receiver<Option<Vec<u8>>>>,
    limit: Duration,
}

impl Wsl {
    pub fn new(state: &Path, distro: &str, limits: Limits) -> Self {
        Self { distro: distro.to_owned(),
            word_file: state.join("application-source").join(WORD_FILE), word_read: None, limit: limits.sample_limit }
    }

    fn run(&self, command: Command) -> Option<(ExitStatus, Vec<u8>)> {
        self.run_bounded(command, MAX_OUTPUT_BYTES)
    }

    fn run_bounded(&self, mut command: Command, maximum: u64) -> Option<(ExitStatus, Vec<u8>)> {
        let out = super::helper::probe(&mut command, self.limit).ok()?;
        (out.stdout.len() as u64 <= maximum).then_some((out.status, out.stdout))
    }
}

/// wsl.exe writes UTF-16LE without a mark, or UTF-8 when `WSL_UTF8` is set.
pub fn decode(raw: &[u8]) -> Option<String> {
    if !raw.starts_with(&[0xff, 0xfe]) && !raw.contains(&0)
        && let Ok(text) = std::str::from_utf8(raw) {
        return Some(text.trim_start_matches('\u{feff}').to_owned());
    }
    if !raw.len().is_multiple_of(2) {
        return None;
    }
    let units: Vec<u16> = raw.chunks_exact(2).map(|pair| u16::from_le_bytes([pair[0], pair[1]])).collect();
    String::from_utf16(&units).ok().map(|text| text.trim_start_matches('\u{feff}').to_owned())
}

/// `wsl --list --verbose`: one line per registered distro, `[*] NAME STATE VERSION`.
/// Only the exact line of our distro counts, and only WSL's words Running and
/// Stopped answer; any other state, a missing or doubled line, or garbage: unknown.
pub fn state(raw: &[u8], distro: &str) -> Option<bool> {
    let text = decode(raw)?;
    let mut found = None;
    for line in text.lines() {
        let line = line.trim();
        let line = line.strip_prefix('*').unwrap_or(line);
        let tokens: Vec<&str> = line.split_whitespace().collect();
        let [name, state, version] = tokens.as_slice() else { continue; };
        if *name != distro || version.is_empty() || !version.bytes().all(|byte| byte.is_ascii_digit()) {
            continue;
        }
        if found.is_some() {
            return None;
        }
        found = Some(match *state { "Running" => Some(true), "Stopped" => Some(false), _ => None });
    }
    found.flatten()
}

impl Probe for Wsl {
    fn running(&mut self) -> Option<bool> {
        let mut command = Command::new(super::windows_seam::system_wsl()?);
        command.args(["--list", "--verbose"]);
        let (status, raw) = self.run_bounded(command, MAX_LIST_BYTES)?;
        if !status.success() {
            return None;
        }
        state(&raw, &self.distro)
    }

    fn word(&mut self, instance: &str) -> Word {
        // At most one read can be outstanding if the portable drive stops answering.
        let receiver = self.word_read.get_or_insert_with(|| {
            let path = self.word_file.clone();
            let (sent, done) = std::sync::mpsc::sync_channel(1);
            std::thread::spawn(move || { let _ = sent.send(read_bounded(&path, 256).ok()); });
            done
        });
        match receiver.recv_timeout(self.limit) {
            Ok(raw) => {
                self.word_read = None;
                raw.map_or(Word::Unknown, |raw| word(&raw, instance))
            }
            Err(_) => Word::Unknown,
        }
    }

    fn guest(&mut self, binds: bool) -> Option<Guest> {
        let mut command = Command::new(super::windows_seam::system_wsl()?);
        command.args(["-d", &self.distro, "-u", "root", "--exec", "/usr/local/bin/python3.14", "-I", "-B", "-c", GUEST,
            if binds { "binds" } else { "plain" }]);
        let (status, raw) = self.run(command)?;
        if !status.success() {
            return None;
        }
        parse(&raw)
    }

    fn service_tail(&mut self) -> Option<String> {
        let mut command = Command::new(super::windows_seam::system_wsl()?);
        command.args(["-d", &self.distro, "-u", "root", "--exec", "/usr/bin/tail", "-c", "2048",
            "/tmp/linux_template/svc_app.log"]);
        let (status, raw) = self.run(command)?;
        status.success().then(|| String::from_utf8_lossy(&raw).into_owned())
    }
}

/// What one round of a backend episode asks the monitor to do.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Step {
    Wait,
    /// First hold of this episode: one row, naming the signal.
    Held(&'static str),
    Lost(&'static str),
    /// Alive, but neither health nor the guest logs moved for the quiet window. Recorded only: a live server is
    /// never stopped for it (the owner's call). At most once per quiet window while it lasts.
    Silent,
}

/// One outage after ready, from the third missed probe until health returns.
pub struct Episode {
    progress: Progress,
    held: bool,
    /// F17: rounds in a row that read the server gone while the distro runs.
    gone: DeadRounds,
    /// Rounds so far: one per failed health probe from the third on.
    rounds: u32,
    quiet: Duration,
    /// When a further Silent may be recorded.
    silent_next: Option<Instant>,
}

impl Episode {
    /// The existing start rule: no ceiling here, only the quiet window.
    pub const fn new(now: Instant, limits: Limits) -> Self {
        Self { progress: Progress::new(now, Limits { ceiling: Duration::MAX, ..limits }), held: false,
            gone: DeadRounds(0), rounds: 0, quiet: limits.quiet, silent_next: None }
    }

    /// Failed health probes in a row: the episode starts at the third, one round each.
    pub const fn health_failures(&self) -> u32 {
        self.rounds.saturating_add(2)
    }

    pub fn round(&mut self, now: Instant, running: Option<bool>, guest: Option<&Guest>, window: Duration,
        instance: &str, said: Word) -> Step {
        self.rounds = self.rounds.saturating_add(1);
        let verdict = judge(running, guest, window, instance, true, said);
        // F17: a server gone in a running distro is lost on the second round in a row; one read from an older
        // probe without `others`, or a distro stopped after "serving", on the first, as before.
        let confirming = guest.is_some_and(|guest| guest.launch_alive.is_some());
        let confirmed = self.gone.observe(matches!(verdict, Judgement::Gone(signal) if signal != STOPPED_SERVING));
        match verdict {
            Judgement::Gone(signal) if confirmed || !confirming || signal == STOPPED_SERVING => Step::Lost(signal),
            Judgement::Alive => {
                if let Some(guest) = guest {
                    self.progress.observe("guest_logs", guest.logs(), now);
                }
                if self.progress.expired(now).is_some() && self.silent_next.is_none_or(|next| now >= next) {
                    self.silent_next = Some(now + self.quiet);
                    Step::Silent
                } else {
                    Step::Wait
                }
            }
            Judgement::Hold(signal) if !self.held => {
                self.held = true;
                Step::Held(signal)
            }
            // The first gone round of two, or a later hold.
            Judgement::Gone(_) | Judgement::Hold(_) => Step::Wait,
        }
    }

    /// Plain numbers only (`waited_ms`, `quiet_ms`): a row value a model may be shown.
    pub fn details(&self, now: Instant) -> Vec<(&'static str, String)> {
        self.progress.details(now).into_iter().filter(|(key, _)| *key != "last_sample").collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const INSTANCE: &str = "launch-1-2";
    const MINUTE: Duration = Duration::from_mins(1);

    fn guest(fields: &str) -> Guest {
        let base = format!("instance={INSTANCE} pid=dead procs=none svc=136:1 oplog=10:1 shutdown_age_ms=none tail_span_ms=all binds=unasked");
        let mut tokens: Vec<String> = base.split(' ').map(str::to_owned).collect();
        for change in fields.split_whitespace() {
            let key = change.split_once('=').map(|(key, _)| key).unwrap_or_default();
            if let Some(token) = tokens.iter_mut().find(|token| token.starts_with(&format!("{key}="))) {
                change.clone_into(token);
            } else {
                tokens.push(change.to_owned());
            }
        }
        parse(tokens.join(" ").as_bytes()).unwrap_or_else(|| Guest {
            instance: None, server: Server::Invalid, starting: false, stopping: false, serving: false,
            svc: String::new(), oplog: String::new(), shutdown_age_ms: None, tail_span_ms: None, binds: Binds::Unknown,
            launch_alive: None })
    }

    #[test]
    fn the_guest_line_parses_and_anything_odd_is_refused() {
        let parsed = guest("");
        assert_eq!(parsed.server, Server::Dead);
        assert_eq!(parsed.tail_span_ms, Some(u64::MAX));
        assert_eq!(parse(b"instance=x pid=alive procs=start,serve svc=1:2 oplog=3:4 shutdown_age_ms=5 tail_span_ms=60000 binds=missing")
            .map(|g| (g.starting, g.serving, g.stopping, g.shutdown_age_ms, g.tail_span_ms, g.binds)),
            Some((true, true, false, Some(5), Some(60_000), Binds::Missing)));
        for bad in [&b""[..], b"pid=alive", b"wsl: The distribution is not running", b"\xff\xfe1",
            b"instance=x pid=alive procs=none svc=1 oplog=1 shutdown_age_ms=soon tail_span_ms=all binds=ok",
            b"instance=x instance=y pid=alive procs=none svc=1 oplog=1 shutdown_age_ms=none tail_span_ms=all binds=ok"] {
            assert_eq!(parse(bad), None, "{}", String::from_utf8_lossy(bad));
        }
    }

    #[test]
    fn a_failed_or_missing_check_never_decides() {
        assert_eq!(judge(None, None, MINUTE, INSTANCE, true, Word::Unknown), Judgement::Hold("running-check-failed"));
        assert_eq!(judge(Some(true), None, MINUTE, INSTANCE, true, Word::Unknown), Judgement::Hold("guest-check-failed"));
    }

    #[test]
    fn a_stopped_distro_is_gone_only_after_this_launch_said_serving() {
        for seen in [true, false] {
            assert_eq!(judge(Some(false), None, MINUTE, INSTANCE, seen, Word::Serving), Judgement::Gone("distro-stopped-serving"));
            // A Shut down, an older AR source that writes no word, a start closed early: never restarted.
            assert_eq!(judge(Some(false), None, MINUTE, INSTANCE, seen, Word::Stopping), Judgement::Hold("stopping-word"));
            assert_eq!(judge(Some(false), None, MINUTE, INSTANCE, seen, Word::Unknown), Judgement::Hold("distro-stopped"));
        }
        // Stopping holds even with the distro running and the server gone.
        assert_eq!(judge(Some(true), Some(&guest("")), MINUTE, INSTANCE, true, Word::Stopping), Judgement::Hold("stopping-word"));
        assert_eq!(judge(Some(true), Some(&guest("")), MINUTE, INSTANCE, true, Word::Serving), Judgement::Gone("server-exited"));
        assert_eq!(judge(None, None, MINUTE, INSTANCE, true, Word::Serving), Judgement::Hold("running-check-failed"));
    }

    #[test]
    fn the_word_counts_only_for_this_launch_and_exactly_written() {
        assert_eq!(word(b"serving launch-1-2\n", INSTANCE), Word::Serving);
        assert_eq!(word(b"stopping launch-1-2\n", INSTANCE), Word::Stopping);
        for raw in [&b""[..], b"serving launch-1-2", b"serving launch-1-3\n", b"stopping launch-9-9\n", b"serving  launch-1-2\n",
            b"Serving launch-1-2\n", b"serving launch-1-2\r\n", b"serving launch-1-2\nmore\n", b"\xffserving launch-1-2\n"] {
            assert_eq!(word(raw, INSTANCE), Word::Unknown, "{}", String::from_utf8_lossy(raw));
        }
    }

    #[test]
    fn a_dead_or_absent_server_is_gone() {
        assert_eq!(judge(Some(true), Some(&guest("")), MINUTE, INSTANCE, true, Word::Unknown), Judgement::Gone("server-exited"));
        assert_eq!(judge(Some(true), Some(&guest("pid=none")), MINUTE, INSTANCE, true, Word::Unknown), Judgement::Gone("server-absent"));
    }

    #[test]
    fn a_live_server_or_start_process_is_alive() {
        for fields in ["pid=alive", "procs=start", "procs=serve", "pid=none procs=start"] {
            assert_eq!(judge(Some(true), Some(&guest(fields)), MINUTE, INSTANCE, true, Word::Unknown), Judgement::Alive, "{fields}");
        }
    }

    #[test]
    fn a_shutdown_or_stop_in_progress_is_never_restarted() {
        assert_eq!(judge(Some(true), Some(&guest("procs=stop")), MINUTE, INSTANCE, true, Word::Unknown), Judgement::Hold("stop-running"));
        assert_eq!(judge(Some(true), Some(&guest("shutdown_age_ms=59000")), MINUTE, INSTANCE, true, Word::Unknown),
            Judgement::Hold("shutdown-row"));
        assert_eq!(judge(Some(true), Some(&guest("pid=none shutdown_age_ms=1")), MINUTE, INSTANCE, true, Word::Unknown),
            Judgement::Hold("shutdown-row"));
        // A shutdown from an earlier session is no reason to wait.
        assert_eq!(judge(Some(true), Some(&guest("shutdown_age_ms=61000")), MINUTE, INSTANCE, true, Word::Unknown),
            Judgement::Gone("server-exited"));
    }

    #[test]
    fn in_doubt_nothing_is_decided() {
        for (fields, signal) in [("tail_span_ms=unreadable", "log-tail-short"), ("tail_span_ms=59999", "log-tail-short"),
            ("instance=launch-9-9", "other-instance"), ("pid=invalid", "server-identity-invalid")] {
            assert_eq!(judge(Some(true), Some(&guest(fields)), MINUTE, INSTANCE, true, Word::Unknown), Judgement::Hold(signal), "{fields}");
        }
        assert_eq!(judge(Some(true), Some(&guest("tail_span_ms=60000")), MINUTE, INSTANCE, true, Word::Unknown), Judgement::Gone("server-exited"));
    }

    #[test]
    fn before_the_service_starts_an_empty_guest_is_not_gone() {
        assert_eq!(judge(Some(true), Some(&guest("pid=none")), MINUTE, INSTANCE, false, Word::Unknown), Judgement::Hold("service-not-started"));
        assert_eq!(judge(Some(true), Some(&guest("instance=none pid=none")), MINUTE, INSTANCE, true, Word::Unknown), Judgement::Gone("server-absent"));
    }

    /// The real output of `wsl --list --verbose` on this PC (2026-11-15), shortened; wsl.exe writes it in UTF-16LE.
    const REAL: &str = concat!(
        "  NAME                                              STATE           VERSION\r\n",
        "* linbox-Brave                                      Stopped         2\r\n",
        "  linbox-Agent_Rocko                                Running         2\r\n",
        "  linbox-Agent_Rocko_Tester                         Stopped         2\r\n",
        "  linbox-Agent_Rocko-build-8592-20260905-045726     Stopped         2\r\n");

    fn utf16(text: &str) -> Vec<u8> {
        text.encode_utf16().flat_map(u16::to_le_bytes).collect()
    }

    #[test]
    fn the_running_check_answers_running_and_stopped_from_our_exact_line() {
        assert_eq!(state(&utf16(REAL), "linbox-Agent_Rocko"), Some(true));
        assert_eq!(state(&utf16(REAL), "linbox-Agent_Rocko_Tester"), Some(false));
        // The default distro's mark is not part of its name.
        assert_eq!(state(&utf16(REAL), "linbox-Brave"), Some(false));
        let stopped = REAL.replace("Rocko                                Running", "Rocko                                Stopped");
        assert_eq!(state(&utf16(&stopped), "linbox-Agent_Rocko"), Some(false));
        // UTF-8 (WSL_UTF8 set) and a byte-order mark read the same.
        assert_eq!(state(REAL.as_bytes(), "linbox-Agent_Rocko"), Some(true));
        assert_eq!(state(&utf16(&format!("\u{feff}{REAL}")), "linbox-Agent_Rocko"), Some(true));
    }

    #[test]
    fn the_running_check_knows_nothing_from_any_other_list() {
        let doubled = format!("{REAL}  linbox-Agent_Rocko                                Stopped         2\r\n");
        let not_registered = REAL.replace("linbox-Agent_Rocko   ", "linbox-Agent_Rocko_2 ");
        let cases = [
            ("not registered", utf16(&not_registered)),
            ("no distros", utf16("Windows Subsystem for Linux has no installed distributions.\r\n")),
            ("doubled", utf16(&doubled)),
            ("other state", utf16(&REAL.replace("Running         2", "Installing      2"))),
            ("no version", utf16("  linbox-Agent_Rocko   Running\r\n")),
            ("empty", Vec::new()),
            ("odd bytes", vec![b'l', 0, b'i']),
            ("bad utf-16", vec![0x00, 0xd8, 0x41, 0x00]),
            ("garbage", b"\xff\xfe\xfd".to_vec()),
        ];
        for (name, raw) in cases {
            assert_eq!(state(&raw, "linbox-Agent_Rocko"), None, "{name}");
        }
    }

    fn short() -> Limits {
        Limits { quiet: Duration::from_millis(100), ceiling: Duration::from_secs(1),
            sample_every: Duration::from_millis(10), sample_limit: Duration::from_millis(10) }
    }

    #[test]
    fn an_episode_rows_its_first_hold_once_and_restarts_only_a_quiet_live_server() {
        let start = Instant::now();
        let mut episode = Episode::new(start, short());
        let held = guest("procs=stop");
        assert_eq!(episode.round(start, Some(true), Some(&held), MINUTE, INSTANCE, Word::Unknown), Step::Held("stop-running"));
        assert_eq!(episode.round(start, None, None, MINUTE, INSTANCE, Word::Unknown), Step::Wait);
        let busy = |svc: &str| guest(&format!("pid=alive svc={svc}"));
        // Moving logs keep a live server alive past the quiet window; the ceiling is not used here.
        for step in 0..20_u32 {
            let now = start + Duration::from_millis(u64::from(step) * 50);
            assert_eq!(episode.round(now, Some(true), Some(&busy(&step.to_string())), MINUTE, INSTANCE, Word::Unknown), Step::Wait);
        }
        let quiet_from = start + Duration::from_secs(1);
        assert_eq!(episode.round(quiet_from, Some(true), Some(&busy("19")), MINUTE, INSTANCE, Word::Unknown), Step::Wait);
        assert_eq!(episode.round(quiet_from + Duration::from_millis(150), Some(true), Some(&busy("19")), MINUTE, INSTANCE, Word::Unknown),
            Step::Silent);
        assert_eq!(episode.round(quiet_from, Some(true), Some(&guest("")), MINUTE, INSTANCE, Word::Unknown), Step::Lost("server-exited"));
        let keys: Vec<&str> = episode.details(quiet_from).iter().map(|(key, _)| *key).collect();
        assert_eq!(keys, ["waited_ms", "quiet_ms"]);
        assert!(episode.details(quiet_from).iter().all(|(_, value)| value.bytes().all(|byte| byte.is_ascii_digit())));
    }

    /// One round of the probation rule with this launch's service seen and nothing said.
    fn dead(fields: &str) -> bool {
        dead_on_probation(true, Some(true), Some(&guest(fields)), MINUTE, INSTANCE, true, Word::Unknown)
    }

    #[test]
    fn the_probe_reports_other_launch_processes_apart_from_itself() {
        assert_eq!(guest("others=none").launch_alive, Some(false));
        assert_eq!(guest("others=serve,start").launch_alive, Some(true));
        assert_eq!(guest("others=setup").launch_alive, Some(true));
        // An older probe without the token: unknown, never "nothing alive".
        assert_eq!(guest("").launch_alive, None);
    }

    #[test]
    fn on_probation_a_server_dead_on_two_rounds_in_a_row_is_lost() {
        let mut rounds = DeadRounds::default();
        // F16: the import failed, the exec'd start process is gone, nothing listens.
        assert!(dead("pid=dead procs=serve,start,stop others=none"));
        assert!(!rounds.observe(dead("pid=dead others=none")), "one round is not enough");
        assert!(rounds.observe(dead("pid=dead others=none")));
        // start.sh refused early and removed its instance and pid files: the server never existed.
        assert!(dead("instance=none pid=none others=none"));
        // Any other round in between starts the count again.
        let mut rounds = DeadRounds::default();
        assert!(!rounds.observe(true));
        assert!(!rounds.observe(false));
        assert!(!rounds.observe(true));
        assert!(rounds.observe(true));
    }

    #[test]
    fn without_probation_or_with_a_live_launch_process_nothing_is_lost() {
        let gone = guest("pid=dead others=none");
        assert!(!dead_on_probation(false, Some(true), Some(&gone), MINUTE, INSTANCE, true, Word::Unknown));
        for fields in ["pid=alive others=none", "pid=dead others=start", "pid=dead others=serve", "pid=none others=setup",
            "pid=dead others=stop", "pid=invalid others=none", "pid=dead"] {
            assert!(!dead(fields), "{fields}");
        }
    }

    /// A round with the service log unchanged since the first sample.
    fn dead_unseen(fields: &str) -> bool {
        dead_on_probation(true, Some(true), Some(&guest(fields)), MINUTE, INSTANCE, false, Word::Unknown)
    }

    #[test]
    fn a_server_that_died_before_the_first_sample_still_counts_by_its_instance_file() {
        // start.sh wrote this launch's instance file, then the exec'd server died before any sample.
        assert!(dead_unseen("pid=dead others=none"));
        let mut rounds = DeadRounds::default();
        assert!(!rounds.observe(dead_unseen("pid=dead others=none")));
        assert!(rounds.observe(dead_unseen("pid=dead others=none")));
        // Nothing of this launch started yet: no instance file and an unchanged log.
        assert!(!dead_unseen("instance=none pid=none others=none"));
        // A file left by another launch is not this launch's start.
        assert!(!dead_unseen("instance=launch-9-9 pid=dead others=none"));
    }

    #[test]
    fn an_absent_operations_log_has_no_shutdown_row_but_an_unreadable_one_stays_in_doubt() {
        let mut rounds = DeadRounds::default();
        let absent = "pid=dead others=none oplog=missing tail_span_ms=unreadable shutdown_age_ms=none";
        assert!(!rounds.observe(dead(absent)));
        assert!(rounds.observe(dead(absent)));
        assert!(!dead("pid=dead others=none oplog=unreadable tail_span_ms=unreadable"));
        assert!(!dead("pid=dead others=none oplog=10:1 tail_span_ms=unreadable"));
        assert!(!dead("pid=dead others=none oplog=10:1 tail_span_ms=59999"));
    }

    #[test]
    fn no_slow_start_shape_looks_dead_on_probation() {
        // Host setup (setup.sh) before the service is started: the service log has not changed yet.
        assert!(!dead_on_probation(true, Some(true), Some(&guest("instance=none pid=none others=setup")), MINUTE, INSTANCE,
            false, Word::Unknown));
        assert!(!dead_on_probation(true, Some(true), Some(&guest("instance=none pid=none others=none")), MINUTE, INSTANCE,
            false, Word::Unknown));
        // start.sh at work (model volume verify, settings, resources, state migration, environment repair).
        assert!(!dead("instance=none pid=none others=start"));
        assert!(!dead("pid=none others=start"));
        // A long first import on a cold disk, or migrations inside the server: its process is alive.
        assert!(!dead("pid=alive others=serve"));
        // The user's Shut down, a shutdown row, another launch, a short log tail, a failed or stopped check.
        let gone = guest("pid=dead others=none");
        assert!(!dead_on_probation(true, Some(true), Some(&gone), MINUTE, INSTANCE, true, Word::Stopping));
        assert!(!dead("pid=dead others=none shutdown_age_ms=59000"));
        assert!(!dead("pid=dead others=none instance=launch-9-9"));
        assert!(!dead("pid=dead others=none tail_span_ms=unreadable"));
        assert!(!dead_on_probation(true, None, Some(&gone), MINUTE, INSTANCE, true, Word::Unknown));
        assert!(!dead_on_probation(true, Some(false), Some(&gone), MINUTE, INSTANCE, true, Word::Serving));
        assert!(!dead_on_probation(true, Some(true), None, MINUTE, INSTANCE, true, Word::Unknown));
    }

    /// The F17 probe line: the probe's own command line names start, stop and serve in `procs`.
    fn f17(fields: &str) -> Guest {
        guest(&format!("procs=serve,start,stop others=none {fields}"))
    }

    fn judged(guest: &Guest, seen: bool) -> Judgement {
        judge(Some(true), Some(guest), MINUTE, INSTANCE, seen, Word::Unknown)
    }

    /// JUDGE-TABLE J1-J13, read from `others`; one assertion per row.
    #[test]
    fn f17_the_judge_table_row_by_row() {
        let gone = f17("pid=dead");
        assert_eq!(judge(Some(true), Some(&gone), MINUTE, INSTANCE, true, Word::Stopping), Judgement::Hold("stopping-word"));
        assert_eq!(judge(None, Some(&gone), MINUTE, INSTANCE, true, Word::Unknown), Judgement::Hold("running-check-failed"));
        assert_eq!(judge(Some(false), None, MINUTE, INSTANCE, true, Word::Serving), Judgement::Gone(STOPPED_SERVING));
        assert_eq!(judge(Some(false), None, MINUTE, INSTANCE, true, Word::Unknown), Judgement::Hold("distro-stopped"));
        assert_eq!(judge(Some(true), None, MINUTE, INSTANCE, true, Word::Unknown), Judgement::Hold("guest-check-failed"));
        assert_eq!(judged(&f17("instance=launch-9-9"), true), Judgement::Hold("other-instance"));
        // J7 only for a real stop.sh: the probe's own `procs=...stop` no longer holds.
        assert_eq!(judged(&guest("procs=serve,start,stop others=stop"), true), Judgement::Hold("stop-running"));
        assert_eq!(judged(&f17("shutdown_age_ms=59000"), true), Judgement::Hold("shutdown-row"));
        for alive in ["pid=alive", "others=start", "others=serve", "others=setup", "pid=none others=start,setup"] {
            assert_eq!(judged(&f17(alive), true), Judgement::Alive, "{alive}");
        }
        assert_eq!(judged(&f17("pid=none"), false), Judgement::Hold("service-not-started"));
        assert_eq!(judged(&f17("pid=invalid"), true), Judgement::Hold("server-identity-invalid"));
        assert_eq!(judged(&f17("tail_span_ms=59999"), true), Judgement::Hold("log-tail-short"));
        assert_eq!(judged(&f17("tail_span_ms=unreadable oplog=unreadable"), true), Judgement::Hold("log-tail-short"));
        assert_eq!(judged(&gone, true), Judgement::Gone("server-exited"));
        assert_eq!(judged(&f17("pid=none"), true), Judgement::Gone("server-absent"));
    }

    /// Without `others` (an older probe) the flags come from `procs`, exactly as before F17.
    #[test]
    fn f17_without_others_procs_is_read_as_before() {
        let old = guest("procs=serve,start,stop");
        assert!(old.starting && old.stopping && old.serving && old.launch_alive.is_none());
        assert_eq!(judged(&old, true), Judgement::Hold("stop-running"));
        assert_eq!(judged(&guest("procs=start"), true), Judgement::Alive);
        assert_eq!(judged(&guest("procs=none"), true), Judgement::Gone("server-exited"));
        let new = f17("");
        assert!(!new.starting && !new.stopping && !new.serving && new.launch_alive == Some(false));
        assert!(f17("others=setup").starting);
    }

    #[test]
    fn f17_after_ready_a_gone_server_is_lost_on_the_second_round_in_a_row() {
        let start = Instant::now();
        let mut episode = Episode::new(start, short());
        let gone = f17("pid=dead");
        assert_eq!(episode.round(start, Some(true), Some(&gone), MINUTE, INSTANCE, Word::Unknown), Step::Wait);
        // Any other round between (a probe that failed, WSL not answering) starts the count again.
        assert_eq!(episode.round(start, Some(true), None, MINUTE, INSTANCE, Word::Unknown), Step::Held("guest-check-failed"));
        assert_eq!(episode.round(start, None, None, MINUTE, INSTANCE, Word::Unknown), Step::Wait);
        assert_eq!(episode.round(start, Some(true), Some(&gone), MINUTE, INSTANCE, Word::Unknown), Step::Wait);
        assert_eq!(episode.round(start, Some(true), Some(&gone), MINUTE, INSTANCE, Word::Unknown), Step::Lost("server-exited"));
        // A stop between two gone rounds holds and starts the count again.
        let mut episode = Episode::new(start, short());
        assert_eq!(episode.round(start, Some(true), Some(&gone), MINUTE, INSTANCE, Word::Unknown), Step::Wait);
        assert_eq!(episode.round(start, Some(true), Some(&f17("pid=dead others=stop")), MINUTE, INSTANCE, Word::Unknown),
            Step::Held("stop-running"));
        assert_eq!(episode.round(start, Some(true), Some(&gone), MINUTE, INSTANCE, Word::Unknown), Step::Wait);
        assert_eq!(episode.round(start, Some(true), Some(&gone), MINUTE, INSTANCE, Word::Stopping), Step::Wait);
        assert_eq!(episode.round(start, Some(true), Some(&gone), MINUTE, INSTANCE, Word::Unknown), Step::Wait);
        // A distro stopped after "serving" is read from the distro itself: one round, as before.
        let mut episode = Episode::new(start, short());
        assert_eq!(episode.round(start, Some(false), None, MINUTE, INSTANCE, Word::Serving), Step::Lost(STOPPED_SERVING));
        // An older probe without `others`: one round, as before.
        let mut episode = Episode::new(start, short());
        assert_eq!(episode.round(start, Some(true), Some(&guest("")), MINUTE, INSTANCE, Word::Unknown), Step::Lost("server-exited"));
    }

    #[test]
    fn f17_after_ready_a_live_server_that_stays_quiet_is_silent_once_per_window_and_a_moving_one_is_not() {
        let start = Instant::now();
        let mut episode = Episode::new(start, short());
        // A reused pid reads alive: never gone, only recorded as silent.
        let alive = f17("pid=alive others=serve");
        let at = |ms: u64| start + Duration::from_millis(ms);
        assert_eq!(episode.round(start, Some(true), Some(&alive), MINUTE, INSTANCE, Word::Unknown), Step::Wait);
        assert_eq!(episode.round(at(150), Some(true), Some(&alive), MINUTE, INSTANCE, Word::Unknown), Step::Silent);
        // Still quiet: not again within the window (100 ms here), then once more.
        assert_eq!(episode.round(at(200), Some(true), Some(&alive), MINUTE, INSTANCE, Word::Unknown), Step::Wait);
        assert_eq!(episode.round(at(240), Some(true), Some(&alive), MINUTE, INSTANCE, Word::Unknown), Step::Wait);
        assert_eq!(episode.round(at(250), Some(true), Some(&alive), MINUTE, INSTANCE, Word::Unknown), Step::Silent);
        assert_eq!(episode.health_failures(), 7);
        assert_eq!(alive.sample(), "pid=alive starting=false serving=true stopping=false svc=136:1 oplog=10:1");
        let mut episode = Episode::new(start, short());
        for step in 0..10_u32 {
            let moving = f17(&format!("pid=alive others=serve svc={step}:1"));
            assert_eq!(episode.round(start + Duration::from_millis(u64::from(step) * 50), Some(true), Some(&moving), MINUTE,
                INSTANCE, Word::Unknown), Step::Wait);
        }
    }

    /// After ready, an absent operations log has no rows: a dead server is still gone. Unreadable or short: hold.
    #[test]
    fn f17_an_absent_operations_log_is_no_shutdown_row_but_an_unreadable_or_short_one_holds() {
        let absent = f17("pid=dead oplog=missing tail_span_ms=all");
        assert_eq!(judged(&absent, true), Judgement::Gone("server-exited"));
        // As an older probe reported an absent log (span unreadable): the absence still counts.
        assert_eq!(judged(&f17("pid=dead oplog=missing tail_span_ms=unreadable"), true), Judgement::Gone("server-exited"));
        assert_eq!(judged(&f17("pid=dead oplog=unreadable tail_span_ms=unreadable"), true), Judgement::Hold("log-tail-short"));
        assert_eq!(judged(&f17("pid=dead oplog=10:1 tail_span_ms=59999"), true), Judgement::Hold("log-tail-short"));
        let start = Instant::now();
        let mut episode = Episode::new(start, short());
        assert_eq!(episode.round(start, Some(true), Some(&absent), MINUTE, INSTANCE, Word::Unknown), Step::Wait);
        assert_eq!(episode.round(start, Some(true), Some(&absent), MINUTE, INSTANCE, Word::Unknown), Step::Lost("server-exited"));
    }
}
