//! GC options (baby step 7): approve once, start with Windows, the `--auto` loop and the error box, against a
//! stand-in for Windows. Nothing here creates, changes or runs anything in Windows: Program Files is a folder in
//! this test's own target folder, schtasks and the startup list are recorded, and the prompts are scripted.
use super::approve_once::{self, Look};
use super::elevation::Asked;
use super::options::{self, Choice};
use super::windows_seam::{self, Seam};
use std::collections::{BTreeMap, VecDeque};
use std::ffi::OsStr;
use std::fs::{self, OpenOptions};
use std::os::windows::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::time::Duration;

const SID: &str = "S-1-5-21-1111-2222-3333-1001";
const MODEL_ID: &str = "0123456789abcdef0123456789abcdef";
const RUNTIME_ID: &str = "fedcba9876543210fedcba9876543210";

#[derive(Default)]
struct Fake {
    service_keys: [i32; 2],
    packaged_file: Option<bool>,
    virtualization: Option<(bool, bool)>,
    launcher: Option<bool>,
    base: Option<PathBuf>,
    status: Option<i32>,
    facts: String,
    overridden: bool,
    policy_status: Option<i32>,
    versions: [Option<String>; 2],
    answer_delay: Duration,
    calls: Vec<String>,
    program_files: PathBuf,
    /// The registered task's definition, as /query /xml answers it; None: no such task.
    task: Option<Vec<u8>>,
    own_task: String,
    home: PathBuf,
    /// When set, /run writes the program's result file with this exit code, as the task would.
    run_code: Option<u32>,
    values: BTreeMap<String, String>,
    turned_off: bool,
    yes: bool,
    elevated: VecDeque<Asked>,
    told: Vec<String>,
    children: VecDeque<Option<i32>>,
    /// Folders the elevated side removes when the person says yes (a stale installation's leftovers).
    removes_on_elevate: Vec<PathBuf>,
    now: u128,
    step: u128,
}

impl Seam for Fake {
    fn wsl_service_key(&mut self, name: &str) -> i32 {
        match name { "WslService" => self.service_keys[0], "LxssManager" => self.service_keys[1], _ => 87 }
    }
    fn packaged_wsl_file(&mut self) -> Option<bool> { self.packaged_file }
    fn virtualization_flags(&mut self) -> Option<(bool, bool)> { self.virtualization }
    fn launcher(&mut self) -> Option<bool> { self.launcher }
    fn registration(&mut self, _: &str) -> Option<PathBuf> { self.base.clone() }
    fn deep_wsl(&mut self) -> (Option<i32>, String) { self.calls.push("deep".into()); (self.status, self.facts.clone()) }
    fn fixed_browser_folder(&mut self) -> bool { self.overridden }
    fn webview_policy(&mut self, _: bool, _: u32) -> i32 { self.policy_status.unwrap_or(2) }
    fn version(&mut self, machine: bool, _: &str) -> Option<String> {
        self.calls.push("pv".into()); self.versions[usize::from(machine)].clone()
    }
    fn wait_choice(&mut self, text: &str) -> bool {
        std::thread::sleep(self.answer_delay);
        self.yes_no(text)
    }

    fn schtasks(&mut self, arguments: &[&OsStr]) -> Option<(i32, Vec<u8>)> {
        let words: Vec<String> = arguments.iter().map(|word| word.to_string_lossy().into_owned()).collect();
        self.calls.push(format!("schtasks {}", words.join(" ")));
        match words[0].as_str() {
            "/create" => {
                self.task = fs::read(&words[4]).ok();
                Some((0, Vec::new()))
            }
            "/query" if words.len() == 4 => Some(self.task.clone().map_or((1, Vec::new()), |xml| (0, xml))),
            "/query" => Some((i32::from(self.task.is_none()), Vec::new())),
            "/delete" => {
                if words[2] == self.own_task {
                    self.task = None;
                }
                Some((0, Vec::new()))
            }
            "/run" => {
                if let Some(code) = self.run_code {
                    let _ = fs::write(self.home.join("attach-result"), format!(
                        "AGENT_ROCKO_ATTACH_RESULT\t1\nfinished_ns\t{}\nexit_code\t{code}\nword\tx\n", self.now + 1));
                }
                Some((0, Vec::new()))
            }
            _ => Some((1, Vec::new())),
        }
    }
    fn run_value(&mut self, name: &str) -> Option<String> {
        self.calls.push(format!("run_value {name}"));
        self.values.get(name).cloned()
    }
    fn set_run_value(&mut self, name: &str, data: &str) -> bool {
        self.calls.push(format!("set_run_value {name} = {data}"));
        self.values.insert(name.to_owned(), data.to_owned());
        true
    }
    fn delete_run_value(&mut self, name: &str) -> bool {
        self.calls.push(format!("delete_run_value {name}"));
        self.values.remove(name);
        true
    }
    fn startup_turned_off(&mut self, name: &str) -> bool {
        self.calls.push(format!("startup_turned_off {name}"));
        self.turned_off
    }
    fn elevate(&mut self, parameters: &str) -> Asked {
        self.calls.push(format!("elevate {parameters}"));
        let asked = self.elevated.pop_front().unwrap_or(Asked::Cancelled);
        if asked == Asked::Ran(0) {
            for folder in self.removes_on_elevate.drain(..) {
                let _ = fs::remove_dir_all(folder);
            }
            if parameters == "--guardian-unregister-attach" {
                let root = self.program_files.parent().unwrap_or(&self.program_files).to_owned();
                if approve_once::unregister(&root, self).is_err() { return Asked::Ran(1); }
            }
        }
        asked
    }
    fn yes_no(&mut self, text: &str) -> bool {
        self.calls.push(format!("yes_no {}", text.lines().next().unwrap_or_default()));
        self.yes
    }
    fn tell(&mut self, text: &str) {
        self.calls.push("tell".to_owned());
        self.told.push(text.to_owned());
    }
    fn program_files(&mut self) -> Option<PathBuf> {
        self.calls.push("program_files".to_owned());
        Some(self.program_files.clone())
    }
    fn admin_folder(&mut self, path: &Path, user_sid: &str) -> bool {
        self.calls.push(format!("admin_folder {} {user_sid}", path.display()));
        fs::create_dir(path).is_ok()
    }
    fn user(&mut self) -> Option<(String, String)> {
        self.calls.push("user".to_owned());
        Some((SID.to_owned(), "PC\\person".to_owned()))
    }
    fn child(&mut self, arguments: &[&str]) -> Option<i32> {
        self.calls.push(format!("child {}", arguments.join(" ")));
        self.children.pop_front().unwrap_or(Some(0))
    }
    fn sleep(&mut self, _duration: Duration) {}
    fn now_ns(&mut self) -> u128 {
        self.now += self.step.max(1);
        self.now
    }
}

/// An installation in this test's own folder: storage guards for both disks and an empty guardian-state.
fn install(name: &str) -> super::Result<(PathBuf, Fake)> {
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("target").join(format!("options-{name}-{}-{}",
        std::process::id(), super::now_ns()?));
    fs::create_dir_all(root.join("storage"))?;
    fs::create_dir_all(root.join("guardian-state"))?;
    fs::write(root.join("storage/models.guard"), format!(
        "AGENT_ROCKO_MODEL_VOLUME\t1\nvolume_id\t{MODEL_ID}\nfilesystem_uuid\t01234567-89ab-cdef-0123-456789abcdef\n"))?;
    fs::write(root.join("storage/runtimes.guard"), format!(
        "AGENT_ROCKO_RUNTIME_VOLUME\t1\nvolume_id\t{RUNTIME_ID}\nfilesystem_uuid\t11234567-89ab-cdef-0123-456789abcdef\n"))?;
    let program_files = root.join("program-files");
    fs::create_dir_all(&program_files)?;
    let id8 = approve_once::id8(&root)?;
    let fake = Fake { home: program_files.join("Agent Rocko").join(format!("attach-{id8}")),
        own_task: approve_once::task_name(&id8), program_files, ..Fake::default() };
    Ok((root, fake))
}

fn rows(root: &Path) -> String {
    fs::read_to_string(root.join("guardian-state/operations.jsonl")).unwrap_or_default()
}

fn turn_on(root: &Path, approve_once: bool, start_with_windows: bool) -> super::Result<()> {
    let word = |on: bool| if on { "on" } else { "off" };
    fs::write(root.join("guardian-state/options.guard"), format!(
        "AGENT_ROCKO_GUARDIAN_OPTIONS\t1\napprove_once\t{}\nstart_with_windows\t{}\n", word(approve_once),
        word(start_with_windows)))?;
    Ok(())
}

fn utf16(text: &str) -> Vec<u8> {
    [0xff_u8, 0xfe].into_iter().chain(text.encode_utf16().flat_map(u16::to_le_bytes)).collect()
}

#[test]
fn with_both_options_off_nothing_of_gc_runs_writes_or_touches_windows() -> super::Result<()> {
    let (root, mut fake) = install("off")?;
    let state = root.join("guardian-state");
    // Where GB asks Windows for the disks, at each start, and on each pass of the monitor loop.
    super::model_volume::prepare_if_missing(&root, |_, _| Err(super::fail("existing disk was prepared again")), &mut fake)?;
    assert!(!approve_once::attached_without_asking(&root, None, &mut fake));
    options::confirm_at_start(&root, &state, &mut fake);
    options::poll(&state);
    // A damaged options file is both off too.
    fs::write(state.join("options.guard"), "AGENT_ROCKO_GUARDIAN_OPTIONS\t1\napprove_once\tyes\n")?;
    assert!(!approve_once::attached_without_asking(&root, None, &mut fake));
    options::confirm_at_start(&root, &state, &mut fake);
    assert!(fake.calls.is_empty(), "{:?}", fake.calls);
    let written: Vec<_> = fs::read_dir(&state)?.flatten().map(|entry| entry.file_name()).collect();
    assert_eq!(written, ["options.guard"], "only the test's own file");
    assert!(!state.join("application-source").exists() && rows(&root).is_empty());
    Ok(())
}

#[test]
fn first_prepare_records_the_registrar_result_and_settings_can_turn_it_off() -> super::Result<()> {
    for (code, registered) in [(0, true), (2, false)] {
        let (root, mut fake) = install("first-prepare")?;
        let state = root.join("guardian-state");
        let guard = root.join("storage/models.guard");
        let identity = fs::read(&guard)?;
        fs::remove_file(&guard)?;
        super::model_volume::prepare_if_missing(&root, |first, seam| {
            assert!(first);
            fs::write(&guard, &identity)?;
            if registered { approve_once::register(&root, SID, seam)?; }
            Ok(Some(code))
        }, &mut fake)?;
        assert_eq!(fs::read(&guard)?, identity);
        let options = options::read(&state);
        assert_eq!(options.approve_once, registered);
        assert!(!options.start_with_windows);
        assert_eq!(state.join("options.guard").exists(), registered);
        let outcome = if registered { "on" } else { "failed" };
        let log = rows(&root);
        assert!(log.contains(&format!("\"event_type\":\"guardian.options.approve-once\",\"outcome\":\"{outcome}\"")));
        assert!(log.contains("\"source\":\"first-prepare\""));
        assert!(!fake.calls.iter().any(|call| call.starts_with("elevate")));
        if registered {
            assert_eq!(approve_once::look(&root, &mut fake), Look::Ready);
            fake.run_code = Some(0);
            assert!(approve_once::attached_without_asking(&root, None, &mut fake));
            fake.elevated.push_back(Asked::Ran(0));
            assert_eq!(options::change(&root, &state, Choice::ApproveOnce, false, "settings", &mut fake), "off");
            assert_eq!(fake.calls.iter().filter(|call| call.starts_with("elevate")).collect::<Vec<_>>(),
                ["elevate --guardian-unregister-attach"]);
            assert!(fake.task.is_none() && !fake.home.exists());
        }
        assert!(!options::read(&state).approve_once);
        assert!(!approve_once::attached_without_asking(&root, None, &mut fake));
    }
    Ok(())
}

#[test]
fn recovery_and_saved_choices_use_plain_prepare() -> super::Result<()> {
    for (disk, pending, saved) in [(true, false, false), (false, true, false), (false, false, true), (true, true, true)] {
        let (root, mut fake) = install("plain-prepare")?;
        let guard = root.join("storage/models.guard");
        let identity = fs::read(&guard)?;
        fs::remove_file(&guard)?;
        let option = root.join("guardian-state/options.guard");
        if disk { fs::write(root.join("storage/models.vhdx"), b"existing disk")?; }
        if pending { fs::write(root.join("storage/models.pending.json"), b"existing metadata")?; }
        if saved { turn_on(&root, false, true)?; }
        let before = fs::read(&option).ok();
        super::model_volume::prepare_if_missing(&root, |first, _| {
            assert!(!first);
            fs::write(&guard, identity)?;
            Ok(Some(0))
        }, &mut fake)?;
        assert_eq!(fs::read(option).ok(), before);
        assert!(rows(&root).is_empty() && fake.calls.is_empty());
    }
    Ok(())
}

#[test]
fn a_missing_or_invalid_guard_never_records_the_registration_result() -> super::Result<()> {
    for code in [0, 2] {
        for missing in [true, false] {
            let (root, mut fake) = install("missing-first-guard")?;
            let guard = root.join("storage/models.guard");
            fs::remove_file(&guard)?;
            let result = super::model_volume::prepare_if_missing(&root, |first, _| {
                assert!(first);
                if !missing { fs::write(&guard, b"invalid")?; }
                Ok(Some(code))
            }, &mut fake);
            assert!(result.is_err());
            assert!(rows(&root).is_empty() && !root.join("guardian-state/options.guard").exists());
            assert!(!root.join("guardian-state/application-source/options.status").exists());
        }
    }
    Ok(())
}

#[test]
fn a_failed_first_prepare_speaks_plainly_and_a_later_one_keeps_the_migration_words() -> super::Result<()> {
    for first in [true, false] {
        let (root, mut fake) = install("failed-prepare-words")?;
        fs::remove_file(root.join("storage/models.guard"))?;
        if !first { fs::write(root.join("storage/models.vhdx"), b"existing disk")?; }
        let result = super::model_volume::prepare_if_missing(&root, |asked_first, _| {
            assert_eq!(asked_first, first);
            Ok(Some(1))
        }, &mut fake);
        let error = result.err().map(|error| error.to_string()).unwrap_or_default();
        if first {
            assert!(error.contains("could not create its portable model disk") && error.contains("Nothing was removed"),
                "{error}");
            assert!(error.contains("check guardian-state/model-storage.log for details."), "{error}");
            assert!(!error.contains("migrate") && !error.contains("existing models"), "{error}");
        } else {
            assert!(error.contains("Prepare/migrate portable model storage before startup; no existing models were removed"),
                "{error}");
        }
    }
    Ok(())
}

#[test]
fn an_installed_task_with_an_unsaved_option_is_confirmed_and_logged() -> super::Result<()> {
    let (root, mut fake) = install("unsaved-first-option")?;
    let guard = root.join("storage/models.guard");
    let identity = fs::read(&guard)?;
    fs::remove_file(&guard)?;
    super::model_volume::prepare_if_missing(&root, |first, seam| {
        assert!(first);
        fs::write(&guard, identity)?;
        approve_once::register(&root, SID, seam)?;
        turn_on(&root, false, true)?; // A choice appeared before the guardian could publish the new file.
        Ok(Some(0))
    }, &mut fake)?;
    assert_eq!(options::read(&root.join("guardian-state")), options::Options { approve_once: false, start_with_windows: true });
    assert!(rows(&root).contains("\"outcome\":\"installed-option-not-saved\""));
    let status = fs::read_to_string(root.join("guardian-state/application-source/options.status"))?;
    assert!(status.contains("\"approve_once\":{\"chosen\":\"off\",\"confirmed\":\"ready\"}"));
    assert!(status.contains("\"last\":{\"option\":\"approve-once\",\"outcome\":\"failed\"}"));
    Ok(())
}

#[test]
fn register_writes_the_program_its_settings_and_the_exact_task_in_an_admin_only_folder() -> super::Result<()> {
    let (root, mut fake) = install("register")?;
    approve_once::register(&root, SID, &mut fake)?;
    let program = fake.home.join("agent-rocko-attach.exe");
    assert_eq!(fs::read(&program)?, approve_once::PROGRAM);
    assert!(approve_once::PROGRAM.starts_with(b"MZ") && approve_once::PROGRAM.len() > 10_000);
    let settings = fs::read(fake.home.join("attach.cfg"))?;
    let parsed = super::attach_core::parse(&settings).ok_or_else(|| super::fail("settings unreadable"))?;
    assert_eq!((parsed.user_sid.as_str(), parsed.install_root.as_path()), (SID, root.as_path()));
    assert_eq!(parsed.disks.iter().map(|disk| (disk.kind.as_str(), disk.id.as_str())).collect::<Vec<_>>(),
        [("models", MODEL_ID), ("runtimes", RUNTIME_ID)]);
    assert!(fake.calls.contains(&format!("admin_folder {} {SID}", fake.home.display())), "{:?}", fake.calls);
    let system = windows_seam::system_folder().ok_or_else(|| super::fail("no System32"))?;
    let hash = approve_once::program_sha256()?;
    // The exact text, line by line (Windows line ends), as Task Scheduler receives it.
    let expected = [
        "<?xml version=\"1.0\" encoding=\"UTF-16\"?>",
        "<Task version=\"1.2\" xmlns=\"http://schemas.microsoft.com/windows/2004/02/mit/task\">",
        "  <RegistrationInfo>",
        "    <Description>Agent Rocko approve once: attaches this installation's disks without a Windows prompt. Turn it off in Agent Rocko's Settings.</Description>",
        "    <Documentation>AGENT_ROCKO_ATTACH 1 / AGENT_ROCKO_ATTACH_RESULT 1 / SHA-256 @HASH@</Documentation>",
        "  </RegistrationInfo>",
        "  <Principals>",
        "    <Principal id=\"Author\">",
        "      <UserId>@SID@</UserId>",
        "      <LogonType>InteractiveToken</LogonType>",
        "      <RunLevel>HighestAvailable</RunLevel>",
        "    </Principal>",
        "  </Principals>",
        "  <Settings>",
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>",
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>",
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>",
        "    <AllowHardTerminate>true</AllowHardTerminate>",
        "    <StartWhenAvailable>false</StartWhenAvailable>",
        "    <AllowStartOnDemand>true</AllowStartOnDemand>",
        "    <Enabled>true</Enabled>",
        "    <Hidden>false</Hidden>",
        "    <ExecutionTimeLimit>PT5M</ExecutionTimeLimit>",
        "    <Priority>7</Priority>",
        "  </Settings>",
        "  <Actions Context=\"Author\">",
        "    <Exec>",
        "      <Command>@PROGRAM@</Command>",
        "      <WorkingDirectory>@SYSTEM@</WorkingDirectory>",
        "    </Exec>",
        "  </Actions>",
        "</Task>",
    ].map(|line| line.replace("@SID@", SID).replace("@HASH@", hash).replace("@PROGRAM@", &program.display().to_string())
        .replace("@SYSTEM@", &system.display().to_string()) + "\r\n").concat();
    assert_eq!(fake.task.as_deref(), Some(utf16(&expected).as_slice()), "the task is registered byte for byte");
    let create = fake.calls.iter().find(|call| call.starts_with("schtasks /create")).cloned().unwrap_or_default();
    assert!(create.starts_with(&format!("schtasks /create /tn {} /xml ", fake.own_task)) && create.ends_with(" /f"),
        "{create}");
    assert!(!fake.home.join("task.xml").exists(), "the definition file is removed after registering");
    assert_eq!(approve_once::look(&root, &mut fake), Look::Ready);
    // Only the same Windows user: another SID sets nothing up.
    let (other, mut fake) = install("register-other")?;
    assert!(approve_once::register(&other, "S-1-5-21-9-9-9-500", &mut fake).is_err());
    assert!(!fake.home.exists() && fake.task.is_none());
    Ok(())
}

#[test]
fn register_rejects_invalid_install_root_paths_before_creating_task_or_settings() -> super::Result<()> {
    let long_ascii = format!("E:\\{}", "a".repeat(240));
    let long_utf8 = format!("E:\\{}", "é".repeat(120)); // 123 chars, 243 UTF-8 bytes
    let cases = [
        (r"E:\", "drive root"),
        (r"E:\AgentRocko\", "drive root"),
        (long_ascii.as_str(), "240 UTF-8 bytes"),
        (long_utf8.as_str(), "240 UTF-8 bytes"),
        (r"\\server\share\AgentRocko", "plain local folder path"),
        (r"\\?\E:\AgentRocko", "plain local folder path"),
        ("E:/AgentRocko", "plain local folder path"),
        (r"E:\A\..\AgentRocko", "plain local folder path"),
    ];
    for (bad_path, expected_phrase) in cases {
        let (_root, mut fake) = install("register-bad-path")?;
        let error = approve_once::register(Path::new(bad_path), SID, &mut fake)
            .err()
            .map(|err| err.to_string())
            .unwrap_or_default();
        assert!(error.contains(expected_phrase), "{bad_path}: {error}");
        assert!(fake.task.is_none(), "{bad_path} must not register a task");
        assert!(!fake.program_files.join("Agent Rocko").exists(), "{bad_path} must not touch Program Files");
        assert_eq!(fake.calls, ["user"], "{bad_path}: {:?}", fake.calls);
    }
    Ok(())
}

#[test]
fn an_update_uses_the_exact_helper_approved_for_this_protocol() -> super::Result<()> {
    let (root, mut fake) = install("update")?;
    approve_once::register(&root, SID, &mut fake)?;
    turn_on(&root, true, false)?;
    let program = fake.home.join("agent-rocko-attach.exe");
    let registered = approve_once::task_xml(SID, &program, Path::new(r"C:\Windows\System32"))?;
    let earlier = b"MZ earlier build";
    fs::write(&program, earlier)?;
    let xml = registered.replace(approve_once::program_sha256()?, &super::hex_sha256(earlier)?);
    fake.task = Some(utf16(&xml));
    fake.run_code = Some(0);
    assert!(approve_once::attached_without_asking(&root, None, &mut fake));
    fake.task = Some(utf16(&xml.replace("AGENT_ROCKO_ATTACH 1", "AGENT_ROCKO_ATTACH 2")));
    assert_eq!(approve_once::look(&root, &mut fake), Look::Changed("program"));
    let legacy = registered.lines().filter(|line| !line.contains("<Documentation>")).collect::<Vec<_>>().join("\r\n");
    fake.task = Some(utf16(&legacy));
    assert_eq!(approve_once::look(&root, &mut fake), Look::Changed("program"));
    fs::write(program, approve_once::PROGRAM)?;
    assert_eq!(approve_once::look(&root, &mut fake), Look::Ready);
    Ok(())
}

#[test]
fn a_missing_or_changed_task_falls_back_to_the_prompt_with_its_row_and_runs_nothing() -> super::Result<()> {
    let (root, mut registered) = install("look")?;
    approve_once::register(&root, SID, &mut registered)?;
    turn_on(&root, true, false)?;
    let good = String::from_utf16_lossy(&registered.task.clone().unwrap_or_default().chunks_exact(2)
        .map(|pair| u16::from_le_bytes([pair[0], pair[1]])).collect::<Vec<_>>());
    let changed = [
        (None, "missing", ""),
        (Some(good.replace(SID, "S-1-5-21-9-9-9-500")), "changed", "user"),
        (Some(good.replace("HighestAvailable", "LeastPrivilege")), "changed", "run-level"),
        (Some(good.replace("</Command>", "</Command>\r\n      <Arguments>--other</Arguments>")), "changed", "arguments"),
        (Some(good.replace("</Exec>", "</Exec>\r\n    <Exec><Command>cmd.exe</Command></Exec>")), "changed", "actions"),
        (Some(good.replace("agent-rocko-attach.exe", "other.exe")), "changed", "program"),
    ];
    for (task, outcome, detail) in changed {
        let before = rows(&root).lines().count();
        let mut fake = Fake { task: task.map(|xml| utf16(&xml)), ..install("look-each")?.1 };
        fake.program_files.clone_from(&registered.program_files);
        fake.home.clone_from(&registered.home);
        assert!(!approve_once::attached_without_asking(&root, None, &mut fake), "{outcome} {detail}");
        assert!(!fake.calls.iter().any(|call| call.starts_with("schtasks /run")), "{:?}", fake.calls);
        let log = rows(&root);
        let row = log.lines().nth(before).unwrap_or_default();
        assert!(row.contains("\"event_type\":\"guardian.model-storage.approve-once\"")
            && row.contains(&format!("\"outcome\":\"{outcome}\"")) && row.contains(&format!("\"detail\":\"{detail}\"")),
            "{row}");
    }
    // A program file that differs from the one the guardian carries is changed too, as are its settings.
    fs::write(registered.home.join("agent-rocko-attach.exe"), b"MZ other")?;
    assert_eq!(approve_once::look(&root, &mut registered), Look::Changed("program"));
    fs::write(registered.home.join("agent-rocko-attach.exe"), approve_once::PROGRAM)?;
    fs::write(registered.home.join("attach.cfg"), b"AGENT_ROCKO_ATTACH\t1\n")?;
    assert_eq!(approve_once::look(&root, &mut registered), Look::Changed("settings"));
    Ok(())
}

#[test]
fn a_ready_task_is_used_and_a_failed_one_falls_back_to_the_prompt() -> super::Result<()> {
    let (root, mut fake) = install("run")?;
    approve_once::register(&root, SID, &mut fake)?;
    turn_on(&root, true, false)?;
    fake.run_code = Some(0);
    assert!(approve_once::attached_without_asking(&root, None, &mut fake));
    assert!(rows(&root).contains("\"outcome\":\"used\""), "{}", rows(&root));
    fake.run_code = Some(13);
    assert!(!approve_once::attached_without_asking(&root, None, &mut fake));
    assert!(rows(&root).contains("\"outcome\":\"failed\",\"details\":{\"detail\":\"exit-13\"}"), "{}", rows(&root));
    // A task that never writes its result is failed after the task's own limit, not waited on for ever.
    fake.run_code = None;
    assert_eq!(approve_once::run_task(&root, &mut fake), Err("no-result".to_owned()));
    Ok(())
}

#[test]
fn unregister_removes_the_task_and_folder_and_the_leftovers_of_a_moved_installation_only() -> super::Result<()> {
    let (root, mut fake) = install("unregister")?;
    approve_once::register(&root, SID, &mut fake)?;
    let base = fake.program_files.join("Agent Rocko");
    for (id8, named_root) in [("deadbeef", root.join("moved-away")), ("cafebabe", root.clone())] {
        fs::create_dir_all(base.join(format!("attach-{id8}")))?;
        fs::write(base.join(format!("attach-{id8}/attach.cfg")), approve_once::settings_text(SID, &named_root,
            &[("models", MODEL_ID.to_owned())]))?;
    }
    approve_once::unregister(&root, &mut fake)?;
    assert!(!fake.home.exists() && fake.task.is_none());
    assert!(!base.join("attach-deadbeef").exists(), "an installation that is gone loses its leftovers");
    assert!(base.join("attach-cafebabe").exists(), "an installation that still exists is never touched");
    assert!(fake.calls.contains(&"schtasks /delete /tn \\Agent Rocko\\Attach disks deadbeef /f".to_owned()));
    assert!(!fake.calls.iter().any(|call| call.contains("cafebabe")), "{:?}", fake.calls);
    assert!(rows(&root).is_empty(), "the elevated side writes no row: {}", rows(&root));
    Ok(())
}

#[test]
fn turning_options_on_and_off_asks_the_person_and_reports_what_windows_holds() -> super::Result<()> {
    let (root, mut fake) = install("change")?;
    let state = root.join("guardian-state");
    let status = || fs::read_to_string(state.join("application-source/options.status")).unwrap_or_default();
    // P5: a No leaves everything as it was.
    assert_eq!(options::change(&root, &state, Choice::StartWithWindows, true, "settings", &mut fake), "declined");
    assert!(fake.values.is_empty() && !options::read(&state).start_with_windows);
    fake.yes = true;
    assert_eq!(options::change(&root, &state, Choice::StartWithWindows, true, "settings", &mut fake), "on");
    let name = options::run_value_name(&root)?;
    assert_eq!(fake.values.get(&name), Some(&format!("\"{}\" --auto", root.join("AgentRocko.exe").display())));
    assert!(status().contains("\"start_with_windows\":{\"chosen\":\"on\",\"confirmed\":\"ready\"}"), "{}", status());
    fake.turned_off = true;
    options::confirm_at_start(&root, &state, &mut fake);
    assert!(status().contains("\"confirmed\":\"turned-off-in-windows\""), "{}", status());
    assert_eq!(options::change(&root, &state, Choice::StartWithWindows, false, "command", &mut fake), "off");
    assert!(fake.values.is_empty() && !options::read(&state).start_with_windows);
    // P4: the Windows prompt is the confirmation; Cancel keeps it off.
    fake.elevated = VecDeque::from([Asked::Cancelled, Asked::Ran(0)]);
    assert_eq!(options::change(&root, &state, Choice::ApproveOnce, true, "settings", &mut fake), "cancelled");
    assert!(!options::read(&state).approve_once);
    assert_eq!(options::change(&root, &state, Choice::ApproveOnce, true, "settings", &mut fake), "on");
    assert!(options::read(&state).approve_once);
    assert!(fake.calls.contains(&format!("elevate --guardian-register-attach {SID}")), "{:?}", fake.calls);
    // The stand-in did not really register, so the confirmed state is what Windows holds: missing.
    assert!(status().contains("\"approve_once\":{\"chosen\":\"on\",\"confirmed\":\"missing\"}"), "{}", status());
    let log = rows(&root);
    for outcome in ["declined", "on", "off", "cancelled"] {
        assert!(log.contains(&format!("\"outcome\":\"{outcome}\"")), "{outcome}: {log}");
    }
    // Off when nothing is registered needs no prompt.
    fake.elevated.clear();
    turn_on(&root, false, false)?;
    let prompts = fake.calls.iter().filter(|call| call.starts_with("elevate")).count();
    assert_eq!(options::change(&root, &state, Choice::ApproveOnce, false, "settings", &mut fake), "off");
    assert_eq!(fake.calls.iter().filter(|call| call.starts_with("elevate")).count(), prompts);
    Ok(())
}

#[test]
fn ar_requests_are_one_plain_line_and_anything_else_is_refused_with_a_row() -> super::Result<()> {
    assert_eq!(options::parse_request(b"approve-once on\n"), Some((Choice::ApproveOnce, true)));
    assert_eq!(options::parse_request(b"start-with-windows off\n"), Some((Choice::StartWithWindows, false)));
    for bad in [b"approve-once on".as_slice(), b"approve-once yes\n", b"other on\n", b"approve-once on\nx\n",
        b"approve-once  on\n"] {
        assert_eq!(options::parse_request(bad), None);
    }
    let (root, _fake) = install("request")?;
    let state = root.join("guardian-state");
    fs::create_dir_all(state.join("application-source"))?;
    fs::write(state.join("application-source/options.request"), b"approve-once maybe\n")?;
    options::poll(&state);
    assert!(!state.join("application-source/options.request").exists());
    assert!(rows(&root).contains("\"event_type\":\"guardian.options.request\",\"outcome\":\"invalid\""));
    Ok(())
}

#[test]
fn the_auto_loop_restarts_a_crash_at_most_three_times_in_ten_minutes_and_never_a_stop() -> super::Result<()> {
    let (root, mut fake) = install("auto")?;
    let state = root.join("guardian-state");
    fake.children = VecDeque::from([Some(1), None, Some(-1_073_741_819), Some(0)]);
    assert_eq!(options::auto(&state, &mut fake), 0);
    assert_eq!(rows(&root).matches("\"outcome\":\"restarted\"").count(), 3);
    assert!(fake.told.is_empty());
    for stop in [78, 79, 80] {
        let (root, mut fake) = install("auto-stop")?;
        fake.children = VecDeque::from([Some(stop), Some(0)]);
        assert_eq!(options::auto(&root.join("guardian-state"), &mut fake), u8::try_from(stop).unwrap_or(0));
        assert_eq!(fake.calls, ["child --guardian-auto-child"], "{stop} is never restarted");
    }
    let (root, mut fake) = install("auto-give-up")?;
    let state = root.join("guardian-state");
    fs::write(state.join("last-error.log"), "Agent Rocko guardian failure: the runtime would not start\n")?;
    fake.children = VecDeque::from([Some(1); 5]);
    assert_eq!(options::auto(&state, &mut fake), 1);
    assert_eq!(fake.calls.iter().filter(|call| call.starts_with("child")).count(), 4);
    assert!(fake.told.is_empty());
    assert!(rows(&root).contains("gave-up"));
    // Crashes further apart than 10 minutes never add up.
    let (root, mut fake) = install("auto-spread")?;
    fake.step = 400_000_000_000;
    fake.children = VecDeque::from([Some(1), Some(1), Some(1), Some(1), Some(1), Some(0)]);
    assert_eq!(options::auto(&root.join("guardian-state"), &mut fake), 0);
    Ok(())
}

#[test]
fn the_error_box_gives_the_reason_cut_to_a_readable_length_and_where_the_details_are() -> super::Result<()> {
    let (root, mut fake) = install("box")?;
    let state = root.join("guardian-state");
    options::error_box(&state, &format!("Agent Rocko guardian failure: {}", "x".repeat(900)), "launch", &mut fake);
    assert_eq!(fake.told.len(), 1);
    let text = &fake.told[0];
    assert!(text.starts_with("Agent Rocko stopped with an error.\n\nxxx") && text.contains(&format!("{}...",
        "x".repeat(600))) && !text.contains(&"x".repeat(601)), "{text}");
    assert!(text.contains("last-error.log") && text.contains(&state.display().to_string()), "{text}");
    assert_eq!(rows(&root).matches("\"event_type\":\"guardian.error-box\",\"outcome\":\"shown\"").count(), 1);
    // The command form refuses anything but an option and on or off, and changes nothing.
    let refused = options::command(&root, &state, &["--guardian-options".to_owned(), "approve-once".to_owned()],
        &mut fake);
    assert!(refused.is_err() && !state.join("options.guard").exists());
    fake.yes = true;
    let done = options::command(&root, &state, &["--guardian-options".to_owned(), "start-with-windows".to_owned(),
        "on".to_owned()], &mut fake)?;
    assert_eq!(done, 0);
    Ok(())
}

/// The first drive letter Windows does not have now, for an installation on an unplugged disk.
fn absent_drive() -> Option<String> {
    ('D'..='Z').rev().map(|letter| format!("{letter}:\\")).find(|drive| !Path::new(drive).exists())
}

#[test]
fn gc_leftovers_of_an_installation_on_an_absent_drive_are_kept() -> super::Result<()> {
    let Some(drive) = absent_drive() else { return Ok(()) };
    let (root, mut fake) = install("absent-drive")?;
    let base = fake.program_files.join("Agent Rocko");
    for (id8, named_root) in [("0badd15c", PathBuf::from(format!("{drive}AgentRocko"))), ("deadbeef", root.join("gone"))] {
        fs::create_dir_all(base.join(format!("attach-{id8}")))?;
        fs::write(base.join(format!("attach-{id8}/attach.cfg")), approve_once::settings_text(SID, &named_root,
            &[("models", MODEL_ID.to_owned())]))?;
    }
    approve_once::unregister(&root, &mut fake)?;
    assert!(base.join("attach-0badd15c").exists(), "an unplugged drive says nothing; its installation is kept");
    assert!(!fake.calls.iter().any(|call| call.contains("0badd15c")), "{:?}", fake.calls);
    assert!(!base.join("attach-deadbeef").exists(), "a root missing on a drive that is there is gone");
    Ok(())
}

#[test]
fn gc_the_asking_guardian_writes_the_rows_for_leftovers_the_prompt_removed() -> super::Result<()> {
    let (root, mut fake) = install("stale-rows")?;
    let state = root.join("guardian-state");
    let base = fake.program_files.join("Agent Rocko");
    for id8 in ["deadbeef", "cafebabe"] {
        fs::create_dir_all(base.join(format!("attach-{id8}")))?;
    }
    turn_on(&root, true, false)?;
    fake.elevated = VecDeque::from([Asked::Ran(0)]);
    fake.removes_on_elevate = vec![base.join("attach-deadbeef")];
    assert_eq!(options::change(&root, &state, Choice::ApproveOnce, false, "settings", &mut fake), "off");
    let log = rows(&root);
    assert_eq!(log.matches("\"outcome\":\"stale-removed\"").count(), 1, "{log}");
    assert!(log.contains("\"id8\":\"deadbeef\"") && !log.contains("cafebabe"), "{log}");
    Ok(())
}

#[test]
fn gc_a_request_an_earlier_launch_left_is_removed_at_start_with_one_row() -> super::Result<()> {
    let (root, mut fake) = install("stale-request")?;
    let state = root.join("guardian-state");
    fs::create_dir_all(state.join("application-source"))?;
    fs::write(state.join("application-source/options.request"), b"start-with-windows on\n")?;
    options::confirm_at_start(&root, &state, &mut fake);
    assert!(!state.join("application-source/options.request").exists());
    assert!(fake.calls.is_empty(), "nothing asked: {:?}", fake.calls);
    let log = rows(&root);
    assert_eq!(log.matches("\"event_type\":\"guardian.options.request\",\"outcome\":\"stale-removed\"").count(), 1,
        "{log}");
    options::poll(&state);
    assert!(fake.calls.is_empty() && !log.contains("guardian.options.start-with-windows"));
    Ok(())
}

#[test]
fn gc_a_second_launch_while_a_guardian_owns_the_installation_is_owned_and_quiet() -> super::Result<()> {
    let (root, _fake) = install("owned")?;
    let _held = OpenOptions::new().read(true).write(true).create(true).truncate(false).share_mode(0)
        .open(root.join("guardian-state/instance.lock"))?;
    let owned = super::GuardianMutex::acquire(&root).err().ok_or_else(|| super::fail("the second acquire won"))?;
    assert_eq!(owned.1, super::ErrorKind::Owned, "{owned}");
    assert!(owned.to_string().contains("another guardian already owns this installation"), "{owned}");
    assert!(!super::shows_error_box(super::LAUNCH_PERSON, owned.1, false, false), "a double-click stays quiet");
    // Any other error at that open stays general and shows the box.
    let (other, _fake) = install("general")?;
    fs::remove_dir_all(other.join("guardian-state"))?;
    fs::write(other.join("guardian-state"), b"a file where the folder should be")?;
    let general = super::GuardianMutex::acquire(&other).err().ok_or_else(|| super::fail("acquire won"))?;
    assert_eq!(general.1, super::ErrorKind::General, "{general}");
    assert!(super::shows_error_box(super::LAUNCH_PERSON, general.1, false, false));
    Ok(())
}

#[test]
fn gc_the_error_box_shows_unless_the_configuration_is_cleanly_absent() -> super::Result<()> {
    use super::{ErrorKind, LAUNCH_AUTO_CHILD, LAUNCH_COMMAND, LAUNCH_ELEVATED, LAUNCH_PERSON, shows_error_box};
    assert!(shows_error_box(LAUNCH_PERSON, ErrorKind::General, false, false));
    assert!(!shows_error_box(LAUNCH_PERSON, ErrorKind::General, false, true), "a stand-in runtime: no box");
    assert!(!shows_error_box(LAUNCH_PERSON, ErrorKind::General, true, false), "a notice told them already");
    assert!(shows_error_box(LAUNCH_PERSON, ErrorKind::Cancelled, false, false));
    assert!(!shows_error_box(LAUNCH_PERSON, ErrorKind::Owned, false, false));
    for launch in [LAUNCH_COMMAND, LAUNCH_AUTO_CHILD, LAUNCH_ELEVATED] {
        assert!(!shows_error_box(launch, ErrorKind::General, false, false));
    }
    // What main() passes: only a cleanly absent configuration reads as absent; a damaged one gets the box.
    let (root, _fake) = install("config")?;
    let state = root.join("guardian-state");
    assert!(matches!(super::load_wsl_config(&state), Ok(None)));
    fs::write(state.join("wsl-distro.guard"), b"not a configuration\n")?;
    assert!(!matches!(super::load_wsl_config(&state), Ok(None)));
    Ok(())
}

#[test]
fn prerequisite_checks_use_launcher_registration_feature_status_and_versions() {
    use windows_seam::{prerequisite as check, Prerequisite::*};
    let root = Path::new(r"E:\Portable");
    let mut f = Fake { launcher: Some(false), service_keys: [2, 2], packaged_file: Some(false), ..Fake::default() };
    assert_eq!(check(root,"copy",true,&mut f), Some(Wsl));
    f.service_keys = [0, 2];
    assert_eq!(check(root,"copy",false,&mut f), Some(Launcher));
    f.launcher = Some(true);
    for (code, facts, want) in [(None,"",None), (Some(1),"",None),
        (None,"2 False False",Some(Platform)), (None,"1 False True",Some(Virtualization)),
        (None,"2 True True",None), (Some(0x8007_01bc_u32.cast_signed()),"",Some(Kernel)),
        (Some(0x8007_019e_u32.cast_signed()),"",Some(Feature)), (Some(0x8004_032d_u32.cast_signed()),"",Some(Platform))] {
        f.status = code; f.facts = facts.into(); assert_eq!(check(root,"copy",false,&mut f),want);
    }
    f.base = Some(root.join("guardian-state/wsl-generations/generation-1"));
    f.calls.clear();
    f.versions = [Some(String::new()), Some("0.0.0.0".into())];
    assert_eq!(check(root,"copy",false,&mut f), None);
    assert!(f.calls.is_empty());
    assert_eq!(check(root,"copy",true,&mut f), Some(WebView));
    f.overridden = true;
    assert_eq!(check(root,"copy",true,&mut f), None);
    f.overridden = false;
    for status in [0, 5] {
        f.policy_status = Some(status);
        assert_eq!(check(root,"copy",true,&mut f), None);
    }
    f.policy_status = Some(3);
    for pv in [Some("120.0.1.4".to_string()), None, Some("bad".to_string())] {
        f.versions[1] = pv; assert_eq!(check(root,"copy",true,&mut f), None);
    }
    assert!(!f.calls.iter().any(|c| c == "deep"));
}

#[test]
fn an_inbox_launcher_alone_is_missing_wsl_even_after_a_move_or_uninstall() {
    use windows_seam::{prerequisite as check, Prerequisite::*};
    let root = Path::new(r"E:\Portable");
    let mut f = Fake { launcher: Some(true), service_keys: [2, 3], packaged_file: Some(false),
        facts: "2 False False".into(), ..Fake::default() };
    for registration in [None, Some(PathBuf::from(r"D:\OldCopy")), Some(root.to_owned())] {
        f.base = registration;
        for code in [-1, 1, 0, 0x8007_019e_u32.cast_signed()] {
            f.status = Some(code);
            for (flags, expected) in [(None, Wsl), (Some((true, false)), Wsl), (Some((false, true)), Wsl),
                (Some((false, false)), WslAndVirtualization)] {
                f.virtualization = flags;
                assert_eq!(check(root, "copy", false, &mut f), Some(expected));
                let text = expected.message();
                assert!(text.starts_with("WSL is not installed.") && text.contains("wsl --install") && text.len() < 350);
                assert_eq!(text.contains("Virtualization is also off"), flags == Some((false, false)));
            }
        }
    }
    assert!(f.calls.is_empty(), "the missing installation must never run the status or feature probes");
}

#[test]
fn packaged_and_inbox_wsl_are_recognized_and_unknown_installation_facts_defer() {
    use windows_seam::prerequisite as check;
    let root = Path::new(r"E:\Portable");
    // Store service without the inbox feature, inbox service alone, and MSI file alone.
    for (services, file) in [([0, 2], Some(false)), ([2, 0], Some(false)), ([2, 3], Some(true))] {
        let mut f = Fake { service_keys: services, packaged_file: file, launcher: Some(true),
            status: Some(0), facts: "1 True False".into(), ..Fake::default() };
        assert_eq!(check(root, "copy", false, &mut f), None);
        assert_eq!(f.calls, ["deep"]);
    }
    for (services, file) in [([5, 2], Some(false)), ([2, 5], Some(false)), ([2, 3], None)] {
        let mut f = Fake { service_keys: services, packaged_file: file, launcher: Some(true),
            status: Some(0x8007_019e_u32.cast_signed()), facts: "2 False True".into(), ..Fake::default() };
        assert_eq!(check(root, "copy", false, &mut f), None);
        assert!(f.calls.is_empty());
    }
}

fn import_stand_in(action: &str, file: &Path) -> std::io::Result<std::process::Command> {
    use std::process::{Command, Stdio};
    let mut command = Command::new(std::env::current_exe()?);
    command.args(["--exact", "options_tests::import_child", "--ignored"]).env("AR_IMPORT_TEST", action)
        .env("AR_IMPORT_TEST_FILE", file).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    Ok(command)
}

#[test]
#[ignore = "child process for the import watchdog tests"]
fn import_child() -> std::io::Result<()> {
    use std::io::Write;
    let file = PathBuf::from(std::env::var_os("AR_IMPORT_TEST_FILE").unwrap_or_default());
    match std::env::var("AR_IMPORT_TEST").as_deref() {
        Ok("growing") => {
            let mut disk = fs::File::create(file)?;
            for _ in 0..24 {
                disk.write_all(b"x")?;
                std::thread::sleep(Duration::from_millis(100));
            }
        }
        Ok("stalled") => {
            let mut child = import_stand_in("sleep", &file)?.spawn()?;
            fs::write(file, child.id().to_string())?;
            child.wait()?;
        }
        Ok("pause") => std::thread::sleep(Duration::from_secs(3)),
        Ok("sleep") => std::thread::sleep(Duration::from_secs(30)),
        _ => {}
    }
    Ok(())
}

#[test]
fn an_idle_import_stops_its_tree_and_discards_its_registration() -> super::Result<()> {
    use std::process::Command;
    use super::startup_progress::Limits;
    for person in [true, false] {
        let (root, mut fake) = install("stalled-import")?;
        let state = root.join("guardian-state");
        let generation = super::prepare_wsl_directory(&state, "generation-1")?;
        let partial = generation.join("ext4.vhdx");
        fs::write(&partial, b"partial")?;
        let registration = root.join("registered");
        fs::write(&registration, generation.to_string_lossy().as_bytes())?;
        let pid = root.join("child.pid");
        let mut command = import_stand_in("stalled", &pid)?;
        let limits = Limits { quiet: Duration::from_millis(1500), ceiling: Duration::from_secs(15),
            sample_every: Duration::from_millis(50), sample_limit: Duration::from_secs(1) };
        let result = windows_seam::helper::run(&mut command, "Installing Linux", &[&partial], limits, person, &mut fake);
        let stopped = super::finish_import(result, || Ok(registration.exists()), || {
            super::first_import::discard_with(&state, &generation, || Ok(registration.exists()), || {
                assert_eq!(fs::read_to_string(&registration)?, generation.to_string_lossy());
                Ok(fs::remove_file(&registration)?)
            })
        });
        assert!(matches!(stopped, Err(super::GuardianError(_, super::ErrorKind::Cancelled))));
        assert!(!registration.exists() && !partial.exists());
        assert_eq!(fake.calls.iter().any(|c| c.starts_with("yes_no Installing Linux")), person);
        let child = fs::read_to_string(pid)?;
        assert!(child.parse::<u32>().is_ok());
        let checked = Command::new("powershell.exe").args(["-NoProfile", "-NonInteractive", "-Command",
            "if(Get-Process -Id $env:AR_PID -ErrorAction SilentlyContinue){exit 1};exit 0"])
            .env("AR_PID", child).status()?;
        assert!(checked.success(), "grandchild survived cancellation");
    }
    Ok(())
}

#[test]
fn an_import_that_keeps_growing_outlives_the_quiet_window() -> super::Result<()> {
    let (root, mut fake) = install("moving-import")?;
    let file = root.join("ext4.vhdx");
    let mut command = import_stand_in("growing", &file)?;
    let limits = super::startup_progress::Limits { quiet: Duration::from_millis(1500), ceiling: Duration::from_secs(30),
        sample_every: Duration::from_millis(50), sample_limit: Duration::from_secs(1) };
    let result = windows_seam::helper::run(&mut command, "Installing Linux", &[&file], limits, true, &mut fake);
    super::finish_import(result, || Ok(true), || Err(super::fail("moving import discarded")))?;
    assert_eq!(fs::metadata(file)?.len(), 24);
    assert!(fake.calls.is_empty());
    Ok(())
}

#[test]
fn choosing_to_wait_keeps_the_same_import() -> super::Result<()> {
    let (root, mut fake) = install("keep-import")?;
    fake.yes = true;
    let disk = root.join("ext4.vhdx");
    fs::write(&disk, b"partial")?;
    let mut child = import_stand_in("pause", &disk)?;
    let limits = super::startup_progress::Limits { quiet: Duration::from_millis(900), ceiling: Duration::from_secs(10),
        sample_every: Duration::from_millis(50), sample_limit: Duration::from_secs(1) };
    let output = windows_seam::helper::run(&mut child, "Installing Linux", &[&disk], limits, true, &mut fake)?;
    assert!(output.status.success());
    assert!(fake.calls.iter().any(|call| call.starts_with("yes_no Installing Linux")));
    Ok(())
}

#[test]
fn import_finishing_while_stop_is_displayed_keeps_its_registration() -> super::Result<()> {
    let (root, mut fake) = install("finish-during-box")?;
    fake.answer_delay = Duration::from_secs(4);
    let disk = root.join("ext4.vhdx");
    fs::write(&disk, b"partial")?;
    let mut child = import_stand_in("pause", &disk)?;
    let limits = super::startup_progress::Limits { quiet: Duration::from_millis(500), ceiling: Duration::from_secs(15),
        sample_every: Duration::from_millis(50), sample_limit: Duration::from_secs(1) };
    let out = windows_seam::helper::run(&mut child, "Installing Linux", &[&disk], limits, true, &mut fake);
    let finished = out?;
    assert!(matches!(super::finish_import(Ok(finished.clone()), || Ok(false),
        || Err(super::fail("discarded a finished import"))), Err(super::GuardianError(_, super::ErrorKind::Unconfirmed))));
    super::finish_import(Ok(finished), || Ok(true), || Err(super::fail("discarded a finished import")))?;
    assert!(fake.calls.iter().any(|c| c.starts_with("yes_no")));
    Ok(())
}

#[test]
fn only_the_guarded_gui_treats_window_exit_one_as_final() {
    assert!(super::terminal_gui_exit(Some(1), true, &[]));
    assert!(!super::terminal_gui_exit(Some(86), true, &[]));
    assert!(!super::terminal_gui_exit(Some(1), true, &["--cli".into()]));
    assert!(!super::terminal_gui_exit(Some(1), false, &[]));
}

#[test]
fn stopping_requires_ownership_a_stopped_distro_and_quiet_exclusively_readable_files() {
    use super::{confirm_stop, fail};
    let disk = PathBuf::from("ext4.vhdx");
    let owned = || Ok(Some(disk.clone()));
    let yes = || Ok(true);
    assert!(confirm_stop(&[], false, owned, yes, yes, |_| Ok(Some(1)), || {}, || false).is_ok());
    for check in [0, 1, 2, 3] {
        let mut reads = 0;
        assert!(confirm_stop(&[], false, owned, || Ok(check != 0), || Ok(check != 1), |_| {
            reads += 1;
            if check == 2 { Err(fail("file in use")) } else { Ok(Some(reads)) }
        }, || {}, || false).is_err());
    }
    let unexpected_call = std::cell::Cell::new(false);
    let unexpected = |message| {
        unexpected_call.set(true);
        fail(message)
    };
    let never = || Err(unexpected("cannot terminate an unowned registration"));
    assert!(confirm_stop(&[], false, || Err(fail("registered elsewhere")), never, yes, |_| Ok(Some(1)), || {}, || false).is_err());
    let absent = || Ok(None);
    let missing = |_: &Path| Ok(None::<u64>);
    let files = [disk];
    assert!(confirm_stop(&files, false, absent, never, yes, missing, || {}, || false).is_err());
    assert!(confirm_stop(&files, true, absent, never, yes, missing, || {}, || false).is_ok());
    assert!(super::finish_import(Err(std::io::Error::other(windows_seam::helper::Unsettled)),
        || Err(unexpected("queried incomplete registration")), || Err(unexpected("discarded unconfirmed import"))).is_err());
    assert!(!unexpected_call.get());
}

#[test]
fn stopping_waits_a_bounded_time_for_wsl_to_let_its_disk_go() {
    use super::{DISK_STILL_OPEN, STILL_CHANGING, confirm_stop, fail};
    use std::cell::Cell;
    let disk = PathBuf::from("ext4.vhdx");
    let owned = || Ok(Some(disk.clone()));
    // Each transient answer clears after two waits, within a budget of three.
    for transient in [DISK_STILL_OPEN, STILL_CHANGING] {
        let (busy, waits, terminated) = (Cell::new(2), Cell::new(0), Cell::new(0));
        let still = || busy.get() > 0;
        let result = confirm_stop(&[], false, owned,
            || { terminated.set(terminated.get() + 1); Ok(true) },
            || Ok(!(transient == STILL_CHANGING && still())),
            |_| if transient == DISK_STILL_OPEN && still() { Err(fail(DISK_STILL_OPEN)) } else { Ok(Some(1)) },
            || {},
            || { busy.set(busy.get() - 1); waits.set(waits.get() + 1); waits.get() <= 3 });
        assert!(result.is_ok(), "{transient}");
        assert_eq!((waits.get(), terminated.get()), (2, 1), "{transient}");
    }
    // A budget that runs out keeps the transient answer as the refusal.
    let waits = Cell::new(0);
    let refused = confirm_stop(&[], false, owned, || Ok(true), || Ok(true),
        |_| Err::<Option<u8>, _>(fail(DISK_STILL_OPEN)), || {},
        || { waits.set(waits.get() + 1); waits.get() <= 3 });
    assert_eq!(refused.err().map(|error| error.0), Some(DISK_STILL_OPEN.to_owned()));
    assert_eq!(waits.get(), 4);
    // Any other refusal never waits, and the stability checks after the first answer never wait either.
    let waits = Cell::new(0);
    assert!(confirm_stop(&[], false, owned, || Ok(true), || Ok(true), |_| Err::<Option<u8>, _>(fail("file in use")),
        || {}, || { waits.set(waits.get() + 1); true }).is_err());
    let reads = Cell::new(0);
    assert!(confirm_stop(&[], false, owned, || Ok(true), || Ok(true), |_| {
        reads.set(reads.get() + 1);
        if reads.get() > 1 { Err(fail(DISK_STILL_OPEN)) } else { Ok(Some(1)) }
    }, || {}, || { waits.set(waits.get() + 1); true }).is_err());
    assert_eq!(waits.get(), 0);
}

#[test]
fn a_settle_budget_is_counted_from_its_first_use() {
    let mut settle = super::settle_within(std::time::Duration::from_millis(30), std::time::Duration::from_millis(10));
    std::thread::sleep(std::time::Duration::from_millis(40));
    let mut waits = 0;
    while settle() { waits += 1; }
    assert!((1..=3).contains(&waits), "{waits}");
    assert!(!settle());
}

#[test]
fn prerequisite_exit_preserves_recovery_and_the_next_start_for_person_and_auto() -> super::Result<()> {
    use windows_seam::Prerequisite::*;
    let (root, mut fake) = install("refusal-order")?;
    let state = root.join("guardian-state");
    let files = ["clean-exit.guard", "pending.guard", "application-source/active.guard"];
    fs::create_dir_all(state.join("application-source"))?;
    for file in files { fs::write(state.join(file), b"retain")?; }
    for (launcher, code, facts, reason) in [(false, 0, "", Wsl), (true, 1, "2 False False", Platform),
        (true, 1, "1 False True", Virtualization), (true, 0x8007_019e_u32.cast_signed(), "", Feature),
        (true, 0x8007_01bc_u32.cast_signed(), "", Kernel), (true, 0, "", WebView)] {
        fake.service_keys = if launcher { [0, 2] } else { [2, 2] };
        fake.packaged_file = Some(false);
        fake.launcher = Some(launcher); fake.status = Some(code); fake.facts = facts.into();
        fake.versions = [Some(String::new()), Some("0.0.0.0".into())];
        for launch in [super::LAUNCH_PERSON, super::LAUNCH_AUTO_CHILD] {
            fake.told.clear();
            assert_eq!(super::prerequisite_exit(&root, "copy", &[], launch, &mut fake), Some(options::EXIT_CANCELLED));
            assert_eq!(fake.told, if launch == super::LAUNCH_PERSON { vec![reason.message()] } else { vec![] });
            assert!(!state.join("safe-mode.guard").exists());
            for file in files { assert_eq!(fs::read(state.join(file))?, b"retain"); }
        }
    }
    Ok(())
}
