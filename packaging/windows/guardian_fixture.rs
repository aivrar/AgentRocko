//! Test-only no-UI runtime used by the Windows guardian qualification.

use std::env;
use std::fs;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::Path;
use std::process::ExitCode;
use std::thread;
use std::time::Duration;

fn main() -> ExitCode {
    match run() {
        Ok(code) => ExitCode::from(code),
        Err(error) => {
            eprintln!("guardian fixture error: {error}");
            ExitCode::FAILURE
        }
    }
}

fn run() -> Result<u8, Box<dyn std::error::Error>> {
    let mode = fs::read_to_string("app.json")?;
    if mode.contains("\"fixture_mode\":\"setup-failed\"") { return Ok(86); }
    if mode.contains("\"fixture_mode\":\"fail\"") {
        return Ok(9);
    }
    // "restart": the first launch asks the guardian for a restart, the next one serves (P2).
    // "heal": the first two launches fail, later ones serve (P6's fresh try).
    // "setup-once": the first launch fails its setup (the guardian ends with an error), later ones serve (GC --auto).
    let restart = mode.contains("\"fixture_mode\":\"restart\"");
    let setup_once = mode.contains("\"fixture_mode\":\"setup-once\"");
    if mode.contains("\"fixture_mode\":\"heal\"") || setup_once {
        let counter = Path::new(&env::var("AGENT_ROCKO_SOURCE_UPDATE_ROOT")?).join("fixture-launches");
        let launches = fs::read_to_string(&counter).map_or(0, |text| text.trim().parse::<u32>().unwrap_or(0)) + 1;
        if let Some(folder) = counter.parent() { fs::create_dir_all(folder)?; }
        fs::write(&counter, launches.to_string())?;
        if setup_once && launches == 1 { return Ok(86); }
        if !setup_once && launches <= 2 { return Ok(9); }
    } else if !restart && !mode.contains("\"fixture_mode\":\"healthy\"") {
        return Err("fixture mode is invalid".into());
    }
    let build_id = env::var("AGENT_ROCKO_EXPECTED_BUILD_ID")?;
    let port = env::var("AGENT_ROCKO_GUARDIAN_HEALTH_PORT")?.parse::<u16>()?;
    if let (Ok(ack), Ok(expected)) = (
        env::var("AGENT_ROCKO_RECOVERY_HANDOFF_ACK_PATH"),
        env::var("AGENT_ROCKO_RECOVERY_HANDOFF_SHA256"),
    ) {
        let temporary = format!("{ack}.fixture.tmp");
        fs::write(&temporary, format!("{expected}\n"))?;
        fs::rename(temporary, ack)?;
    }
    if let Ok(handoff) = env::var("AGENT_ROCKO_RECOVERY_HANDOFF_PATH") {
        if !Path::new(&handoff).is_file() {
            return Err("fixture recovery handoff is missing".into());
        }
    }
    let listener = TcpListener::bind(("127.0.0.1", port))?;
    let instance = env::var("AR_DISTRO_INSTANCE_ID")?;
    for _ in 0..8 {
        let (stream, _) = listener.accept()?;
        if respond(stream, &build_id, &instance)? {
            if restart {
                let folder = Path::new(&env::var("AGENT_ROCKO_SOURCE_UPDATE_ROOT")?).to_path_buf();
                let marker = folder.join("fixture-restarted");
                if !marker.exists() {
                    fs::create_dir_all(&folder)?;
                    fs::write(&marker, b"1")?;
                    let temporary = folder.join("restart.request.fixture.tmp");
                    fs::write(&temporary, format!("restart {instance}\n"))?;
                    fs::rename(temporary, folder.join("restart.request"))?;
                    // The guardian stops this launch; still running after 30 s is a failure.
                    thread::sleep(Duration::from_secs(30));
                    return Ok(7);
                }
            }
            thread::sleep(Duration::from_millis(300));
            return Ok(0);
        }
    }
    Err("fixture received too many empty connection probes".into())
}

fn respond(mut stream: TcpStream, build_id: &str, instance: &str) -> Result<bool, Box<dyn std::error::Error>> {
    stream.set_read_timeout(Some(Duration::from_secs(2)))?;
    // TCP may split even a short request across reads.
    let mut request = [0_u8; 4096];
    let mut count = 0;
    while !request[..count].windows(4).any(|bytes| bytes == b"\r\n\r\n") {
        if count == request.len() {
            return Err("fixture request headers exceed their bound".into());
        }
        let received = stream.read(&mut request[count..])?;
        if received == 0 {
            // A port-availability probe may connect without issuing HTTP.
            // It is not readiness: keep listening for the actual identity GET.
            if count == 0 { return Ok(false); }
            return Err("fixture request ended before its headers".into());
        }
        count += received;
    }
    if !request[..count].starts_with(b"GET /api/runtime-identity HTTP/1.1\r\n") {
        return Err("fixture received an unexpected request".into());
    }
    let body = format!(
        "{{\"service_id\":\"agent_rocko\",\"build_id\":\"{build_id}\",\"instance_id\":\"{instance}\"}}"
    );
    let response = format!(
        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    );
    stream.write_all(response.as_bytes())?;
    stream.flush()?;
    Ok(true)
}
