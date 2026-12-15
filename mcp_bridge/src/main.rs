//! Single stdio connection. No sockets, no task payloads on disk.
mod scope;
use serde_json::{json, Value};
use std::{
    collections::{HashMap, HashSet},
    env, fs,
    io::{self, BufRead, BufReader, Write},
    os::windows::process::CommandExt,
    path::PathBuf,
    process::{Child, Command, Stdio},
    ptr::null_mut,
    sync::mpsc::{self, RecvTimeoutError, Sender},
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use windows_sys::Win32::{Foundation::LocalFree, Security::Cryptography::*};

fn config(bytes: &mut [u8]) -> Option<Value> {
    unsafe {
        let input = CRYPT_INTEGER_BLOB {
            cbData: bytes.len().try_into().ok()?,
            pbData: bytes.as_mut_ptr(),
        };
        let mut out = CRYPT_INTEGER_BLOB::default();
        if CryptUnprotectData(
            &input,
            null_mut(),
            null_mut(),
            null_mut(),
            null_mut(),
            1,
            &mut out,
        ) == 0
        {
            return None;
        }
        let result =
            serde_json::from_slice(std::slice::from_raw_parts(out.pbData, out.cbData as usize))
                .ok();
        LocalFree(out.pbData.cast());
        result
    }
}

enum Event {
    Line(u64, Value),
    Closed(u64),
}
fn feed(reader: impl io::Read + Send + 'static, sender: Sender<Event>, epoch: u64) {
    thread::spawn(move || {
        for line in BufReader::new(reader).lines() {
            let Ok(line) = line else { break };
            if let Ok(v) = serde_json::from_str::<Value>(&line) {
                if v.is_object() && sender.send(Event::Line(epoch, v)).is_err() {
                    return;
                }
            }
        }
        let _ = sender.send(Event::Closed(epoch));
    });
}
fn write(w: &mut dyn Write, v: &Value) -> io::Result<()> {
    serde_json::to_writer(&mut *w, v)?;
    w.write_all(b"\n")?;
    w.flush()
}
fn emit(v: &Value) -> io::Result<()> {
    write(&mut io::stdout().lock(), v)
}
fn reply(q: &Value, r: Value) -> io::Result<()> {
    emit(&json!({"jsonrpc":"2.0","id":q["id"],"result":r}))
}
fn error(id: &Value, msg: &str) -> io::Result<()> {
    emit(&json!({"jsonrpc":"2.0","id":id,"error":{"code":-32000,"message":msg}}))
}

struct Status {
    file: PathBuf,
    scope: String,
    key: String,
    last: u64,
}
impl Status {
    fn mark(&self, child: &Option<Child>, busy: usize) {
        let data = json!({"scope":self.scope,"key":self.key,"pid":std::process::id(),"worker":child.as_ref().map(|c|c.id()),"pending":busy,"last":self.last});
        let _ = fs::write(&self.file, data.to_string());
    }
}
impl Drop for Status {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.file);
    }
}

fn launch(cfg: &Value, tx: Sender<Event>, epoch: u64) -> io::Result<Child> {
    let exe = cfg["exe"].as_str().ok_or(io::ErrorKind::InvalidInput)?;
    if !std::path::Path::new(exe).is_absolute() {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    let mut command = Command::new(exe);
    for arg in cfg["args"].as_array().ok_or(io::ErrorKind::InvalidInput)? {
        command.arg(arg.as_str().ok_or(io::ErrorKind::InvalidInput)?);
    }
    let mut child = command
        .creation_flags(0x08000000)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()?;
    feed(child.stdout.take().unwrap(), tx, epoch);
    Ok(child)
}
fn send(c: &mut Child, v: &Value) -> io::Result<()> {
    write(c.stdin.as_mut().ok_or(io::ErrorKind::BrokenPipe)?, v)
}
fn shutdown(child: &mut Option<Child>) {
    if let Some(mut c) = child.take() {
        drop(c.stdin.take());
        for _ in 0..60 {
            if let Ok(Some(_)) = c.try_wait() {
                return;
            }
            thread::sleep(Duration::from_millis(50));
        }
        let _ = c.kill();
        let _ = c.wait();
    }
}
fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}
fn run() -> io::Result<()> {
    let key = env::args().nth(1).ok_or(io::ErrorKind::InvalidInput)?;
    if key.len() != 32 || !key.chars().all(|c| c.is_ascii_hexdigit()) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let root = env::current_exe()?.parent().unwrap().to_path_buf();
    let cfg = config(&mut fs::read(root.join(format!("{key}.bin")))?)
        .ok_or(io::ErrorKind::InvalidData)?;
    if cfg["key"] != key {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    let (sc, rule) = scope::resolve(&cfg);
    let mode = rule["mode"].as_str().unwrap_or("off");
    let lazy = mode == "lazy";
    let timeout = Duration::from_secs(rule["seconds"].as_u64().unwrap_or(300).clamp(1, 86400));
    let mut status = Status {
        file: root.join(format!("active-{}.json", std::process::id())),
        scope: sc,
        key,
        last: 0,
    };
    let (tx, rx) = mpsc::channel();
    feed(io::stdin(), tx.clone(), 0);
    let mut child = None;
    let mut epoch = 0;
    let mut init = Value::Null;
    let mut starting = false;
    let mut queue = Vec::new();
    let mut pending: HashMap<String, Value> = HashMap::new();
    let mut server_pending = HashSet::new();
    let mut last = Instant::now();
    status.mark(&child, 0);
    loop {
        let idle =
            lazy && child.is_some() && !starting && pending.is_empty() && server_pending.is_empty();
        let event = match rx.recv_timeout(if starting {
            Duration::from_secs(25).saturating_sub(last.elapsed())
        } else if idle {
            timeout.saturating_sub(last.elapsed())
        } else {
            Duration::from_secs(3600)
        }) {
            Err(RecvTimeoutError::Timeout) if starting || idle => Event::Closed(epoch),
            Err(RecvTimeoutError::Timeout) => continue,
            Err(_) => break,
            Ok(e) => e,
        };
        match event {
            Event::Closed(0) => break,
            Event::Closed(n) if n == epoch => {
                shutdown(&mut child);
                epoch += 1;
                for (_, id) in pending.drain() {
                    error(
                        &id,
                        "MCP service disconnected. The request was not replayed.",
                    )?
                }
                server_pending.clear();
                queue.clear();
                starting = false;
                status.mark(&child, 0);
                if !lazy {
                    break;
                }
            }
            Event::Line(0, v) => {
                let method = v["method"].as_str().unwrap_or("");
                let request = v.get("id").is_some() && !method.is_empty();
                if mode == "off" {
                    match method {
                        "initialize" => reply(
                            &v,
                            json!({"protocolVersion":v["params"]["protocolVersion"],"capabilities":{"tools":{}},"serverInfo":{"name":"SkillDock-disabled","version":"1.0"}}),
                        )?,
                        "tools/list" => reply(&v, json!({"tools":[]}))?,
                        "ping" => reply(&v, json!({}))?,
                        _ if request => error(&v["id"], "Disabled for this Agent in SkillDock")?,
                        _ => {}
                    }
                    continue;
                }
                if lazy {
                    if method == "initialize" {
                        init = v.clone();
                        let mut answer = cfg["catalog"]["initialize"].clone();
                        if !answer.is_object() {
                            error(&v["id"], "Missing MCP catalog")?;
                            break;
                        }
                        if matches!(
                            v["params"]["protocolVersion"].as_str(),
                            Some("2024-11-05" | "2025-03-26" | "2025-06-18" | "2025-11-25")
                        ) {
                            answer["protocolVersion"] = v["params"]["protocolVersion"].clone()
                        }
                        reply(&v, answer)?;
                        continue;
                    }
                    if method == "ping" {
                        reply(&v, json!({}))?;
                        continue;
                    }
                    if cfg["catalog"].get(method).is_some()
                        && method.ends_with("/list")
                        && v["params"]["cursor"].is_null()
                    {
                        reply(&v, cfg["catalog"][method].clone())?;
                        continue;
                    }
                    if child.is_none() {
                        if !request {
                            continue;
                        }
                        if init.is_null() {
                            error(&v["id"], "Initialize first")?;
                            continue;
                        }
                    }
                }
                if child.is_none() {
                    epoch += 1;
                    match launch(&cfg, tx.clone(), epoch) {
                        Ok(mut c) => {
                            if lazy {
                                send(&mut c, &init)?;
                                starting = true;
                            }
                            child = Some(c);
                            last = Instant::now();
                        }
                        Err(_) => {
                            if request {
                                error(&v["id"], "Cannot start configured MCP service")?
                            }
                            continue;
                        }
                    }
                }
                if request {
                    pending.insert(v["id"].to_string(), v["id"].clone());
                    if method == "tools/call" {
                        status.last = now();
                    }
                } else if method.is_empty() {
                    server_pending.remove(&v["id"].to_string());
                }
                if starting {
                    queue.push(v)
                } else {
                    last = Instant::now();
                    send(child.as_mut().unwrap(), &v)?;
                }
                if request {
                    status.mark(&child, pending.len())
                }
            }
            Event::Line(n, v) if n == epoch => {
                let id = v["id"].to_string();
                if starting && v.get("method").is_none() && v["id"] == init["id"] {
                    if v.get("error").is_some() {
                        let _ = tx.send(Event::Closed(n));
                        continue;
                    }
                    let c = child.as_mut().unwrap();
                    send(
                        c,
                        &json!({"jsonrpc":"2.0","method":"notifications/initialized"}),
                    )?;
                    for q in queue.drain(..) {
                        send(c, &q)?
                    }
                    starting = false;
                    last = Instant::now();
                    continue;
                }
                if v.get("id").is_some() {
                    if v.get("method").is_some() {
                        server_pending.insert(id);
                    } else {
                        pending.remove(&id);
                        last = Instant::now();
                        status.mark(&child, pending.len());
                    }
                }
                emit(&v)?;
            }
            _ => {}
        }
    }
    if pending.is_empty() {
        shutdown(&mut child)
    }
    Ok(())
}
fn main() {
    if run().is_err() {
        eprintln!("SkillDock MCP connection closed. Check the local service configuration.");
        std::process::exit(1)
    }
}
