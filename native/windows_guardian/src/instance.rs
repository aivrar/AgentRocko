//! Per-copy identity, outside the unchanged qualified application envelope.
use super::{Path, Result, fail, managed_child, read_bounded, supported_wsl_distro};
use std::collections::BTreeMap;

#[derive(Debug, PartialEq, Eq)]
pub struct Instance {
    pub name: Option<String>,
    pub distro: Option<String>,
    pub port: u16,
}

fn parse(raw: &[u8]) -> Result<Instance> {
    let text = std::str::from_utf8(raw).map_err(|_| fail("Instance settings must be UTF-8"))?;
    let mut fields = BTreeMap::new();
    for line in text.lines().map(str::trim).filter(|line| !line.is_empty() && !line.starts_with('#')) {
        let (key, value) = line.split_once('=').ok_or_else(|| fail("Invalid instance setting"))?;
        if fields.insert(key.trim(), value.trim()).is_some() {
            return Err(fail("Duplicate instance setting"));
        }
    }
    let port_text = fields.get("port").copied().ok_or_else(|| fail("Missing instance setting"))?;
    if port_text.len() > 5 || !port_text.bytes().all(|b| b.is_ascii_digit()) {
        return Err(fail("Invalid instance port"));
    }
    let port = port_text.parse::<u16>().map_err(|_| fail("Invalid instance port"))?;
    if port < 1024 {
        return Err(fail("Instance settings need a port from 1024 to 65535"));
    }
    if fields.len() == 1 {
        return Ok(Instance { name: None, distro: None, port });
    }
    let get = |key| fields.get(key).copied().ok_or_else(|| fail("Missing instance setting"));
    let name = get("name")?;
    let distro = get("distro")?;
    if fields.len() != 3 || name.is_empty() || name.len() > 128 || name.chars().any(char::is_control)
        || !distro.starts_with("linbox-Agent_Rocko_") || !supported_wsl_distro(distro)
    {
        return Err(fail("Instance settings need a name, an owned AR distro suffix and a port from 1024 to 65535"));
    }
    Ok(Instance { name: Some(name.into()), distro: Some(distro.into()), port })
}

pub fn load(state_root: &Path) -> Result<Option<Instance>> {
    let root = state_root.parent().ok_or_else(|| fail("Instance install root is missing"))?;
    let path = root.join("instance.ini");
    if !path.exists() && !path.is_symlink() { return Ok(None); }
    managed_child(root, &path)?;
    parse(&read_bounded(&path, 4096)?).map(Some)
}

#[cfg(test)]
mod tests {
    use super::parse;

    #[test]
    fn names_and_ports_are_independent_of_the_release_envelope() -> super::Result<()> {
        let value = parse(b"# Per-copy settings\nname=Agent Rocko - Tester\nport=10191\ndistro=linbox-Agent_Rocko_Tester\n")?;
        assert_eq!(value.name.as_deref(), Some("Agent Rocko - Tester"));
        assert_eq!(value.port, 10191);
        assert_eq!(value.distro.as_deref(), Some("linbox-Agent_Rocko_Tester"));
        Ok(())
    }

    #[test]
    fn primary_install_port_only_override_is_supported() -> super::Result<()> {
        let value = parse(b"# Primary install port override\nport=10195\n")?;
        assert_eq!(value.name, None);
        assert_eq!(value.distro, None);
        assert_eq!(value.port, 10195);
        assert_eq!(parse(b"port=1024\n")?.port, 1024);
        assert_eq!(parse(b"port=65535\n")?.port, 65535);
        Ok(())
    }

    #[test]
    fn malformed_or_unowned_settings_are_refused() {
        let good = "name=Tester\nport=10191\ndistro=linbox-Agent_Rocko_Tester\n";
        for bad in [
            good.replace("10191", "80"),
            good.replace("10191", "70000"),
            good.replace("10191", "10191;exit"),
            good.replace("10191", "+10191"),
            good.replace("Tester\nport", "\nport"),
            good.replace("linbox-Agent_Rocko_Tester", "Ubuntu"),
            good.replace("linbox-Agent_Rocko_Tester", "linbox-Agent_Rocko"),
            format!("{good}port=10192\n"),
            format!("{good}command=bad\n"),
            "port=80\n".to_owned(),
            "port=1023\n".to_owned(),
            "port=70000\n".to_owned(),
            "port=\n".to_owned(),
            "port=10195\ncommand=bad\n".to_owned(),
            "name=Tester\nport=10195\n".to_owned(),
            "distro=linbox-Agent_Rocko\nport=10195\n".to_owned(),
            "distro=linbox-Agent_Rocko_Tester\nport=10195\n".to_owned(),
            "# comments only\n".to_owned(),
        ] {
            assert!(parse(bad.as_bytes()).is_err(), "{bad}");
        }
    }
}
