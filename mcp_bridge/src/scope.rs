//! Bind a Codex connection to its verified parent, falling back to the shared rule.
use serde_json::Value;
use std::{
    env,
    ffi::{c_char, c_void, CStr, CString},
    path::PathBuf,
    ptr::{null, null_mut},
};
use windows_sys::Win32::{
    Foundation::{CloseHandle, FILETIME, INVALID_HANDLE_VALUE},
    System::{Diagnostics::ToolHelp::*, Threading::*},
};

#[link(name = "winsqlite3", kind = "raw-dylib")]
extern "C" {
    fn sqlite3_open_v2(
        f: *const c_char,
        db: *mut *mut c_void,
        flags: i32,
        vfs: *const c_char,
    ) -> i32;
    fn sqlite3_prepare_v2(
        db: *mut c_void,
        q: *const c_char,
        n: i32,
        stmt: *mut *mut c_void,
        end: *mut *const c_char,
    ) -> i32;
    fn sqlite3_step(stmt: *mut c_void) -> i32;
    fn sqlite3_column_text(stmt: *mut c_void, i: i32) -> *const c_char;
    fn sqlite3_finalize(stmt: *mut c_void) -> i32;
    fn sqlite3_close(db: *mut c_void) -> i32;
}

fn home() -> Option<PathBuf> {
    let exe = env::current_exe().ok()?;
    let parent = exe.parent()?;
    if parent.file_name()?.to_str()? == "MCP"
        && parent.parent()?.file_name()?.to_str()? == ".skilldock"
    {
        return Some(parent.ancestors().nth(2)?.to_owned());
    }
    env::var_os("USERPROFILE").map(PathBuf::from)
}

fn bot_dir(path: PathBuf) -> Option<String> {
    let root = home()?.join(".orca").join("bots");
    if path.parent()? != root || !path.join("bot.json").is_file() {
        return None;
    }
    Some(format!("bot:{}", path.file_name()?.to_str()?))
}

fn lookup(pid: u32, start: u64) -> Option<String> {
    let path = home()?
        .join("AppData")
        .join("Roaming")
        .join("Orca")
        .join("agent-session-domain.db");
    if !path.is_file() {
        return None;
    }
    let file = CString::new(path.to_str()?).ok()?;
    let query = CString::new(format!(
        "SELECT record_json FROM agent_session_records WHERE instr(record_json,'{pid}')>0"
    ))
    .ok()?;
    let mut value = None;
    unsafe {
        let mut db = null_mut();
        let mut stmt = null_mut();
        if sqlite3_open_v2(file.as_ptr(), &mut db, 1, null()) == 0
            && sqlite3_prepare_v2(db, query.as_ptr(), -1, &mut stmt, null_mut()) == 0
        {
            loop {
                let rc = sqlite3_step(stmt);
                if rc == 101 {
                    break;
                }
                if rc != 100 {
                    value = None;
                    break;
                }
                let text = sqlite3_column_text(stmt, 0);
                if text.is_null() {
                    continue;
                }
                let Ok(rec) = serde_json::from_slice::<Value>(CStr::from_ptr(text).to_bytes())
                else {
                    continue;
                };
                let a = &rec["lastRunPlacement"]["agent"];
                if a["hostId"] != "local"
                    || a["pid"] != pid
                    || a["processStartTimeMs"]
                        .as_u64()
                        .unwrap_or(0)
                        .abs_diff(start)
                        >= 10
                {
                    continue;
                }
                let found = rec["launchDirectory"]
                    .as_str()
                    .and_then(|s| bot_dir(PathBuf::from(s)));
                if found.is_none() || (value.is_some() && found != value) {
                    value = None;
                    break;
                }
                value = found;
            }
        }
        if !stmt.is_null() {
            sqlite3_finalize(stmt);
        }
        if !db.is_null() {
            sqlite3_close(db);
        }
    }
    value
}
fn parents() -> Option<(u32, u64, String)> {
    unsafe {
        let snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if snap == INVALID_HANDLE_VALUE {
            return None;
        }
        let mut entry: PROCESSENTRY32W = std::mem::zeroed();
        entry.dwSize = std::mem::size_of::<PROCESSENTRY32W>() as u32;
        let mut map = std::collections::HashMap::new();
        let mut ok = Process32FirstW(snap, &mut entry);
        while ok != 0 {
            let len = entry
                .szExeFile
                .iter()
                .position(|&c| c == 0)
                .unwrap_or(entry.szExeFile.len());
            map.insert(
                entry.th32ProcessID,
                (
                    entry.th32ParentProcessID,
                    String::from_utf16_lossy(&entry.szExeFile[..len]).to_lowercase(),
                ),
            );
            ok = Process32NextW(snap, &mut entry);
        }
        CloseHandle(snap);
        let p = map.get(&std::process::id())?.0;
        let (g, name) = map.get(&p)?;
        if name != "codex.exe" {
            return None;
        }
        let h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, p);
        if h.is_null() {
            return None;
        }
        let mut stamp = FILETIME::default();
        let mut a = FILETIME::default();
        let mut b = FILETIME::default();
        let mut c = FILETIME::default();
        let ok = GetProcessTimes(h, &mut stamp, &mut a, &mut b, &mut c);
        CloseHandle(h);
        if ok == 0 {
            return None;
        }
        let start = ((stamp.dwHighDateTime as u64) << 32 | stamp.dwLowDateTime as u64) / 10000
            - 11644473600000;
        Some((
            p,
            start,
            map.get(g).map(|e| e.1.clone()).unwrap_or_default(),
        ))
    }
}
pub fn resolve(config: &Value) -> (String, Value) {
    let rules = &config["rules"];
    let mut scope = "default".to_string();
    if config["src"] == "codex" {
        if let Some((pid, stamp, grand)) = parents() {
            if grand == "orca.exe" || grand == "orca-sidecar.exe" {
                scope = "orca".into();
                for _ in 0..12 {
                    if let Some(k) = lookup(pid, stamp) {
                        scope = k;
                        break;
                    }
                    std::thread::sleep(std::time::Duration::from_millis(120));
                }
                if scope == "orca" {
                    if let Some(name) = env::current_dir().ok().and_then(bot_dir) {
                        scope = name;
                    } else if rules
                        .as_object()
                        .is_some_and(|r| r.keys().any(|s| s.starts_with("bot:")))
                    {
                        return (scope, serde_json::json!({"mode":"off"}));
                    }
                }
            } else if grand == "chatgpt.exe" || grand == "codexdesktop.exe" {
                scope = "desktop".into()
            } else {
                scope = "cli".into()
            }
        }
    }
    let choice = if !rules[&scope].is_null() {
        &rules[&scope]
    } else if scope.starts_with("bot:") && !rules["orca"].is_null() {
        &rules["orca"]
    } else {
        &rules["default"]
    };
    (scope, choice.clone())
}
