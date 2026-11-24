//! Read only TAR headers on Windows, seeking over payloads. Never extract.
//! WSL exports ordinary GNU/ustar TAR; POSIX pax long names are also supported.
use super::{Path, Result, fail, json_escape};
use std::collections::{BTreeMap, VecDeque};
use std::fs::File;
use std::io::{BufReader, Read, Seek, SeekFrom};

fn text(bytes: &[u8]) -> Result<String> {
    let end=bytes.iter().position(|&b| b==0).unwrap_or(bytes.len());
    std::str::from_utf8(&bytes[..end]).map(str::to_owned).map_err(|_| fail("TAR names must be UTF-8"))
}
fn number(bytes: &[u8]) -> Result<u64> {
    if bytes[0]==128 {
        return bytes[1..].iter().try_fold(0_u64,|value,&b|
            value.checked_mul(256).and_then(|v|v.checked_add(u64::from(b))).ok_or_else(||fail("TAR size overflow")));
    }
    u64::from_str_radix(text(bytes)?.trim(),8).or_else(|error|
        if bytes.iter().all(|b| *b==0 || *b==b' ') {Ok(0)} else {Err(error)})
        .map_err(|_|fail("Invalid TAR size"))
}
fn pax(bytes: &[u8], values: &mut BTreeMap<String,String>) -> Result<()> {
    let mut offset=0;
    while offset<bytes.len() {
        let space=bytes[offset..].iter().position(|&b| b==b' ').ok_or_else(||fail("Invalid pax length"))?+offset;
        let length=std::str::from_utf8(&bytes[offset..space]).map_err(|_|fail("Invalid pax length"))?
            .parse::<usize>().map_err(|_|fail("Invalid pax length"))?;
        let end=offset.checked_add(length).filter(|&end|length>=5 && end<=bytes.len() && end>space+1)
            .ok_or_else(||fail("Invalid pax extent"))?;
        if bytes[end-1]!=b'\n' {return Err(fail("Invalid pax terminator"));}
        let record=std::str::from_utf8(&bytes[space+1..end-1]).map_err(|_|fail("Invalid pax value"))?;
        let (key,value)=record.split_once('=').ok_or_else(||fail("Invalid pax value"))?;
        if key.starts_with("GNU.sparse") {return Err(fail("Sparse recovery TAR needs an explicitly qualified import"));}
        if matches!(key,"path"|"linkpath"|"size") {values.insert(key.into(),value.into());}
        offset=end;
    }
    Ok(())
}

pub fn read(archive: &Path) -> Result<String> {
    let mut file=BufReader::new(File::open(archive)?);
    let length=file.get_ref().metadata()?.len();
    let mut offset=0_u64;
    let mut global=BTreeMap::new();let mut local=BTreeMap::new();
    let mut long_name=None;let mut long_link=None;
    let mut tail=VecDeque::new();
    loop {
        if offset.checked_add(512).is_none_or(|end|end>length) {return Err(fail("Truncated recovery TAR"));}
        file.seek(SeekFrom::Start(offset))?;
        let mut header=[0_u8;512];file.read_exact(&mut header)?;
        if header.iter().all(|&b| b==0) {break;}
        let checksum=number(&header[148..156])?;
        let observed=header.iter().enumerate().map(|(i,&b)|u64::from(if (148..156).contains(&i){b' '}else{b})).sum::<u64>();
        if checksum!=observed {return Err(fail("Recovery TAR header checksum differs"));}
        let mut name=text(&header[..100])?;
        if &header[257..263]==b"ustar\0" {
            let prefix=text(&header[345..500])?;
            if !prefix.is_empty(){name=format!("{prefix}/{name}");}
        }
        let kind=header[156];let mut size=number(&header[124..136])?;
        let mut link=text(&header[157..257])?;
        if matches!(kind,b'x'|b'g'|b'L'|b'K') {
            if size>65536 {return Err(fail("Recovery TAR extension exceeds its bound"));}
            let mut bytes=vec![0;usize::try_from(size).map_err(|_|fail("Invalid TAR extent"))?];
            file.read_exact(&mut bytes)?;
            match kind {
                b'x'=>pax(&bytes,&mut local)?,b'g'=>pax(&bytes,&mut global)?,
                b'L'=>long_name=Some(text(&bytes)?),b'K'=>long_link=Some(text(&bytes)?),_=>{}
            }
        } else {
            if let Some(value)=long_name.take(){name=value;}
            if let Some(value)=long_link.take(){link=value;}
            for values in [&global,&local] {
                if let Some(value)=values.get("path"){name.clone_from(value);}
                if let Some(value)=values.get("linkpath"){link.clone_from(value);}
                if let Some(value)=values.get("size"){size=value.parse().map_err(|_|fail("Invalid pax size"))?;}
            }
            local.clear();
            let kind=if kind==0 && name.ends_with('/') {b'5'} else {kind};
            name=name.trim_start_matches("./").trim_end_matches('/').to_owned();
            if name.is_empty(){name=".".into();}
            if name.starts_with('/') || name.split('/').any(|part|part=="..") || name.len()>4096 || link.len()>4096
                || !matches!(kind,0|b'0'|b'1'|b'2'|b'3'|b'4'|b'5'|b'6'|b'7') {
                return Err(fail("Unsupported or unsafe recovery TAR member"));
            }
            let kind=if kind==0 {"\\u0000".into()}else{char::from(kind).to_string()};
            tail.push_back(format!("{{\"path\":\"{}\",\"type\":\"{kind}\",\"size\":{size},\"link\":\"{}\"}}",json_escape(&name),json_escape(&link)));
            if tail.len()>64 {tail.pop_front();}
        }
        let padded=size.checked_add(511).map(|value|value/512*512).ok_or_else(||fail("TAR size overflow"))?;
        offset=offset.checked_add(512).and_then(|value|value.checked_add(padded)).ok_or_else(||fail("TAR offset overflow"))?;
        if offset>length {return Err(fail("Truncated recovery TAR member"));}
    }
    if tail.is_empty(){return Err(fail("Empty recovery TAR"));}
    let result=format!("[{}]",tail.into_iter().collect::<Vec<_>>().join(","));
    if result.len()>128*1024 {return Err(fail("Recovery TAR evidence exceeds its bound"));}
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::{number,read};
    #[test]
    fn sizes_accept_octal_and_positive_gnu_and_refuse_negative() {
        assert_eq!(number(b"00000001000\0").ok(),Some(512));
        assert_eq!(number(&[128,0,0,2,0]).ok(),Some(512));
        assert!(number(&[255,0,0,0,0]).is_err());
    }
    #[test]
    #[ignore="explicit host-side TAR comparison against Python-generated fixtures"]
    fn matches_independent_python_tail_fixtures() -> super::Result<()> {
        let path=std::env::var_os("AR_IMPORT_TAR_FIXTURE").ok_or_else(||super::fail("Missing TAR fixture"))?;
        let expected=std::env::var_os("AR_IMPORT_TAR_EXPECTED").ok_or_else(||super::fail("Missing TAR fixture evidence"))?;
        let observed=read(std::path::Path::new(&path))?;
        let expected=std::fs::read_to_string(expected)?;
        assert_eq!(observed,expected.trim());
        Ok(())
    }
}
