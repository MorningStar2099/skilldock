"use strict";
let tasks = null;
const taskBrand = (src) =>
  ({ desk: "codex", anti: "antigravity", agy: "antigravity" })[src] ||
  src.replace(/-(desktop|cli)$/, "");
const taskName = (src) => tasks.data.apps[src] || src;
const taskAge = (n) =>
  n >= 3600
    ? Math.floor(n / 3600) + " 小时 " + Math.floor((n % 3600) / 60) + " 分"
    : n >= 60
      ? Math.floor(n / 60) + " 分钟"
      : Math.max(0, Math.floor(n)) + " 秒";
const taskMB = (n) =>
  n >= 1024 ? (n / 1024).toFixed(2) + " GB" : Math.round(n * 10) / 10 + " MB";
const taskCpu = (nodes) =>
  nodes.some((n) => n.cpu != null)
    ? nodes.reduce((t, n) => t + (n.cpu || 0), 0).toFixed(2) + "%"
    : "—";
function taskHeader() {
  return (
    btn(
      "task-live",
      tasks?.live ? "监控中 · 5 秒" : "自动监控",
      "Zap",
      tasks?.live ? "primary" : "outline",
      "",
      "仅当前页面可见时每 5 秒采样进程",
    ) + btn("task-refresh", "刷新任务", "RefreshCw", "primary")
  );
}
function taskLeave() {
  clearTimeout(tasks?.timer);
  tasks = null;
}
function taskEnter() {
  tasks = {
    live: false,
    loading: false,
    data: null,
    plans: null,
    mode: "running",
    error: "",
  };
  shell();
  $("#scroll").scrollTop = 0;
  return taskRead();
}
function taskWatch(t) {
  clearTimeout(t.timer);
  if (t !== tasks || !t.live || document.hidden || t.mode === "plans") return;
  t.timer = setTimeout(() => {
    if (t !== tasks) return;
    if (busy || modal.open || panel.open || t.loading) return taskWatch(t);
    taskRead();
  }, 5000);
}
document.addEventListener("visibilitychange", () => {
  if (tasks) taskWatch(tasks);
});
async function taskRead() {
  const t = tasks;
  if (!t || t.loading) return;
  t.loading = true;
  t.error = "";
  clearTimeout(t.timer);
  const button = $("[data-a=task-refresh]");
  if (button) {
    button.disabled = true;
    button.classList.add("rotate");
  }
  if (!t.data) taskRender();
  try {
    if (!t.data || t.mode !== "plans")
      t.data = await api("tasks", { op: "state" });
    if (t.mode === "plans") t.plans = await api("tasks", { op: "plans" });
  } catch (e) {
    t.error = e.message;
    t.live = false;
  } finally {
    t.loading = false;
    if (t === tasks) {
      if (button) {
        button.disabled = false;
        button.classList.remove("rotate");
      }
      if (t.error) shell();
      taskRender();
      taskWatch(t);
    }
  }
}
function taskMatches(src, ...text) {
  if (
    fields.source &&
    taskBrand(src) !== fields.source &&
    src !== fields.source
  )
    return false;
  return (
    !q ||
    [taskName(src), src, ...text]
      .join(" ")
      .toLowerCase()
      .includes(q.trim().toLowerCase())
  );
}
function taskCommand(c) {
  const at = new Date(c.when * 1000).toLocaleTimeString("zh-CN", {
    hour12: false,
  });
  const ops = c.end
    ? btn("task-action", "请求中断", "Square", "outline", c.cancel) +
      btn("task-action", "结束此命令", "", "danger", c.end)
    : "";
  return `<article class="tc-command">
 <div class="tc-icon">${i("Terminal", 21)}</div>
 <div class="grow"><div class="row wrap"><strong>${esc(c.title)}</strong>${c.pid ? '<span class="tc-pid">PID ' + c.pid + "</span>" : ""}</div>
 <div class="tc-file">${esc(c.files || c.name || "未匹配的命令")}</div>
 <small>${esc(at)} 启动 · ${c.pid ? esc(c.name) + " · " + taskMB(c.mb) + " · CPU " + taskCpu([c]) : "仅有记录"}</small>
 ${c.reason ? `<small class="warn">${esc(c.reason)}</small>` : ""}</div>
 <div class="tc-duration">${c.pid ? taskAge(Date.now() / 1000 - c.when) : "待核对"}<small>${c.pid ? "已运行" : "未确认运行"}</small></div>
 <div class="row tc-ops">${ops}</div></article>`;
}
function taskCommands(list) {
  const groups = new Map();
  for (const c of list) {
    const k = [c.bot, c.chat, c.owner].join("|");
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(c);
  }
  return [...groups.values()]
    .map((rows) => {
      const c = rows[0];
      return `<section class="tc-card tc-bot"><div class="tc-head row">${logo("orca")}<strong>${esc(c.bot)}</strong>${i("ChevronRight", 14)}${esc(c.chat)}<div class="spacer"></div>${logo("codex")} Codex · PID ${c.owner}</div>${rows.map(taskCommand).join("")}</section>`;
    })
    .join("");
}
function taskSlot(slot) {
  const s = slot.src,
    demo = s === "demo";
  const action = (op, title, icon, css = "outline") =>
    btn("task-slot", title, icon, css, op + "|" + s);
  return `<article class="tc-card tc-tile"><div class="row">${demo ? i("CircuitBoard", 25) : logo(taskBrand(s))}<strong class="grow">${esc(taskName(s))}</strong><span class="${slot.live ? "online" : "meta"}">${slot.live ? "运行中" : "未启动"}</span></div>
 <small>${demo ? "离线父子进程，10 分钟后自动退出" : slot.chosen ? esc(slot.project) : "启动前请选择可信的项目目录"}</small>
 <div class="row wrap">${slot.live ? (!slot.valid ? "进程身份有变化，操作已锁定" : action("restart", "重启", "RotateCcw") + action("stop", "停止", "Square") + (slot.force ? action("force", "强制结束", "", "danger") : "")) : (demo ? "" : action("choose", "选目录", "FolderOpen")) + (demo || slot.chosen ? action("start", "启动", "Terminal", "primary") : "")}</div></article>`;
}
function taskGroup(g, opened) {
  const nodes = g.nodes,
    r = nodes[0],
    s = g.source,
    brand = taskBrand(s);
  const desk = tasks.data.desktops.find((v) => v.pid === r.pid);
  const role = g.managed
    ? "托管"
    : g.orca
      ? "受保护"
      : {
          宿主: "桌面端",
          辅助: "辅助服务",
          未知: "归属已识别",
          任务: "独立命令",
          终端: "CLI",
        }[g.role] || g.role;
  const ops = desk?.focus
    ? btn("task-action", "切回", "", "outline", desk.focus) +
      btn("task-action", "关窗口", "", "outline", desk.close)
    : g.external
      ? btn("task-action", "请求中断", "Square", "outline", g.external)
      : g.managed
        ? btn("task-mode", "托管控制", "Terminal", "outline", "managed")
        : "";
  return `<article class="tc-card tc-group"><div class="tc-grid">
 <button class="tc-expand" data-a="task-expand" data-id="${g.key}" aria-expanded="${opened.has(g.key)}">${i("ChevronRight", 15)}${logo(brand)}<span>${esc(taskName(s))}<small>${esc(r.name)} · ${r.pid}</small></span></button>
 <span class="tc-role">${role}${g.risks.map((x) => " · " + esc(x)).join("")}</span><span>${nodes.length}</span><span>${taskCpu(nodes)}</span><span>${taskMB(nodes.reduce((v, x) => v + x.mb, 0))}</span><div class="row tc-ops">${ops || `<small>${i("LockKeyhole", 13)} 仅查看</small>`}</div></div>
 <div class="tc-body" ${opened.has(g.key) ? "" : "hidden"}><div class="tc-note">${esc(g.why.join("。"))}</div>
 <div class="tc-tree">${nodes.map((n) => `<div class="tc-grid"><span>${esc("　".repeat(Math.min(n.depth, 5)) + (n.depth ? "↳ " : "") + n.name)}</span><span>${esc(n.role)}</span><span>${n.pid}</span><span>${taskCpu([n])}</span><span>${taskMB(n.mb)}</span><span>${taskAge(n.age)}</span></div>`).join("")}</div></div></article>`;
}
function taskDesktop(d) {
  return `<article class="tc-card tc-tile"><div class="row">${logo(taskBrand(d.src))}<strong>${esc(taskName(d.src))}</strong></div>
 <small>${esc(d.status)}${d.pid ? " · PID " + d.pid : ""}</small><div class="row">${["open", "focus", "close"].map((op) => (d[op] ? btn("task-action", { open: "打开", focus: "切回窗口", close: "关闭窗口" }[op], "", "outline", d[op]) : "")).join("") || "主窗口未核验，暂不可控"}</div></article>`;
}
function taskPlans() {
  const p = tasks.plans;
  if (!p) return tasks.error ? "" : "正在读取计划…";
  const cards = p.windowsJobs
    .concat(p.plans)
    .filter((v) => taskMatches(v.src, v.name, v.key, v.rule, v.proj))
    .map(
      (v) =>
        `<div class="row tc-card tc-plan">${logo(taskBrand(v.src))}<div class="grow"><strong>${esc(v.name || taskName(v.src) + " · " + v.rule + " · " + v.key)}</strong><small>${esc([v.proj, v.when, v.next ? "下次 " + v.next : ""].filter(Boolean).join(" · "))}</small></div>${esc(v.status || (v.enabled ? "已启用" : "已暂停"))}${v.action ? btn("task-action", v.enabled ? "暂停计划" : "恢复计划", "", "outline", v.action) : "<small>应用内管理</small>"}</div>`,
    )
    .join("");
  return `<h2>唤醒来源</h2><div class="tc-note">${esc(p.system.join("　·　") || "未检测到匹配的 Windows 启动项")}<br>${esc(p.summary.join("　·　"))}${p.missing.length ? "　部分记录不可读" : ""}</div><h2>计划任务</h2>${cards || empty("未发现匹配计划", "")}`;
}

function taskRail() {
  const items = new Map();
  for (const g of tasks?.data?.groups || []) {
    const key = taskBrand(g.source);
    items.set(key, (items.get(key) || 0) + g.nodes.length);
  }
  return `<section class="agents"><small>按进程来源筛选</small><div class="providers">${[...items].map(([k, n]) => btn("task-filter", logo(k) + "<span>" + esc(k === "demo" ? "本地演练" : agentName(k)) + "</span><em>" + n + "</em>", "", fields.source === k ? "active" : "", k)).join("")}</div></section>`;
}
function taskServices(list) {
  return `<h2>工具服务 <em>${list.length}</em><div class="spacer"></div>${btn("nav", "管理 MCP", "Network", "outline", "mcp")}</h2><p class="tc-note">按本机 MCP 配置和启动参数匹配服务。相同服务可能由多个 Agent 独立启动。仅支持结束已核验的独立脚本，应用可能自动重启服务。</p>${list.map((v) => `<article class="row tc-card tc-plan">${logo(taskBrand(v.src))}<div class="grow"><strong>${esc(v.title || v.name)}</strong>　<span class="tc-pid">${esc(v.name)}</span><small>${esc(v.bot || taskName(v.src))} · ${esc(v.agent)} PID ${v.owner} → 服务 PID ${v.pid}${v.wrapper ? " · 启动器 " + v.wrapper : ""}</small></div><div class="tc-duration">${taskMB(v.mb)}<small>${taskAge(Date.now() / 1000 - v.when)}</small></div>${v.stop ? btn("task-action", "结束实例", "Square", "outline", v.stop) : "<small>受保护</small>"}</article>`).join("") || empty("未匹配到正在运行的工具服务", "")}`;
}
function taskRender() {
  const t = tasks;
  if (!t || tab !== "tasks") return;
  const d = t.data;
  if (!d) {
    page.innerHTML = t.error
      ? empty(esc(t.error), "task-refresh", "重试")
      : '<div class="loading"></div><p class="helper center">正在核对后台命令和进程…</p>';
    return;
  }
  const rail = $("aside .agents");
  if (rail) {
    const y = rail.querySelector(".providers")?.scrollTop || 0;
    rail.outerHTML = taskRail();
    $(".providers").scrollTop = y;
  }
  const opened = new Set(
    $$('.tc-expand[aria-expanded="true"]').map((x) => x.dataset.id),
  );
  const commands = d.commands.filter((c) =>
    taskMatches(
      fields.source === "codex" ? "codex" : "orca",
      "Codex",
      c.title,
      c.bot,
      c.files,
      c.name,
      c.chat,
      c.pid,
      c.owner,
    ),
  );
  const groups = d.groups.filter((g) =>
    taskMatches(
      g.source,
      g.title,
      g.role,
      g.project,
      ...g.nodes.map((n) => n.pid + " " + n.name),
    ),
  );
  const nodes = groups.flatMap((g) => g.nodes);
  const modes = {
    running: ["运行概览", "Workflow"],
    services: ["工具服务", "Network"],
    desktop: ["桌面端", "Monitor"],
    managed: ["CLI 托管", "Terminal"],
    plans: ["启动与计划", "Clock3"],
  };
  let body = "";
  if (t.mode === "running") {
    const total = commands.filter((x) => x.pid).length;
    body = `<div class="tc-stats">${[
      ["Terminal", "会话命令", total + " 条"],
      ["Layers", "进程组", groups.length + " 组"],
      ["CircuitBoard", "CPU 占用", taskCpu(nodes)],
      ["HardDrive", "内存合计", taskMB(nodes.reduce((v, n) => v + n.mb, 0))],
    ]
      .map(
        ([icon, label, val]) =>
          `<div class="row"><span class="tc-icon">${i(icon, 19)}</span><span>${label}<strong>${val}</strong></span></div>`,
      )
      .join("")}</div>
 ${d.warning ? `<div class="tc-note">${esc(d.warning)}</div>` : ""}
 ${commands.length ? `<h2>会话命令 <em>${total}</em><span>仅操作选中的命令，保留 Bot 和其他会话</span></h2>${taskCommands(commands)}` : ""}
 <h2>进程组 <em>${groups.length}</em><span>展开查看子进程和来源 · 第二次采样后显示 CPU</span></h2>
 ${groups.length ? `<div class="tc-grid tc-labels"><span>应用 / 根进程</span><span>类型</span><span>进程</span><span>CPU</span><span>内存</span><span>操作</span></div>` + groups.map((g) => taskGroup(g, opened)).join("") : empty("未发现匹配的进程组", "")}`;
  }
  if (t.mode === "services")
    body = taskServices(
      d.services.filter((v) =>
        taskMatches(
          v.src,
          v.title,
          v.agent,
          v.owner,
          v.wrapper,
          v.name,
          v.pid,
          v.bot,
        ),
      ),
    );
  if (t.mode === "desktop")
    body = `<h2>桌面应用</h2><p class="tc-note">仅操作已核验的主窗口。关闭窗口后，应用可能继续驻留在托盘。Orca 的单条命令请在运行概览中管理。</p><div class="tc-cards">${
      d.desktops
        .filter((x) => taskMatches(x.src, x.pid))
        .map(taskDesktop)
        .join("") || "没有匹配的桌面端"
    }</div>`;
  if (t.mode === "managed")
    body = `<h2>CLI 托管</h2><p class="tc-note">在独立进程组中启动和停止终端。重启会打开空白实例。外部已启动的 CLI 请在运行概览中查看。</p>${d.problem ? esc(d.problem) : ""}<div class="tc-cards">${
      d.slots
        .filter((x) => (x.live || x.ready) && taskMatches(x.src))
        .map(taskSlot)
        .join("") || "没有匹配的托管入口"
    }</div>`;
  if (t.mode === "plans") body = taskPlans();
  page.innerHTML = `<div class="tc">
 <div class="row wrap tc-nav"><div class="row tc-tabs">${Object.entries(modes)
   .map(([id, [name, icon]]) =>
     btn("task-mode", name, icon, id === t.mode ? "picked" : "", id),
   )
   .join("")}</div>
 <div class="spacer"></div><small>${t.mode === "plans" ? "手动读取计划" : (t.live ? "自动监控" : "手动刷新") + " · " + esc(d.at)}</small></div>
 ${fields.source ? btn("task-source", esc(agentName(fields.source)) + " ×", "", "outline") : ""}
 ${t.error ? `<div class="warn">刷新失败，以下为上次结果。${esc(t.error)}</div>` : ""}
 ${body}</div>`;
}
async function taskAct(a, id) {
  if (a === "task-filter" || (a === "task-source" && tasks)) {
    fields.source = fields.source === id ? "" : id;
    $("#scroll").scrollTop = 0;
    return taskRender();
  }
  if (a === "task-source")
    return go("tasks", { fields: id ? { source: id } : {} });
  const t = tasks;
  if (!t) return;
  if (a === "task-live") {
    t.live = !t.live;
    if (t.live && t.mode === "plans") t.mode = "running";
    shell();
    taskRender();
    if (t.live) return taskRead();
    return taskWatch(t);
  }
  if (a === "task-refresh") return taskRead();
  if (a === "task-expand") {
    const el = $$(".tc-expand").find((x) => x.dataset.id === id);
    if (!el) return;
    const body = el.closest(".tc-group").querySelector(".tc-body");
    body.hidden = !body.hidden;
    el.setAttribute("aria-expanded", !body.hidden);
    return;
  }
  if (t.loading && a !== "task-mode") return toast("正在核对进程，请稍候");
  if (a === "task-mode") {
    if (t.loading && (!t.data || id === "plans" || t.mode === "plans"))
      return toast("正在读取，请稍候");
    t.mode = id;
    $("#scroll").scrollTop = 0;
    if (id === "plans") {
      t.live = false;
      shell();
      taskRender();
      return taskRead();
    }
    return taskRender();
  }
  const d = t.data;
  async function apply(data) {
    try {
      const reply = await api("tasks", data);
      toast(reply.message);
    } catch (e) {
      modal.close();
      toast(e.message);
    } finally {
      if (tasks === t) await taskRead();
    }
  }
  if (a === "task-slot") {
    const [op, src] = id.split("|"),
      slot = d.slots.find((s) => s.src === src);
    const data = {
      op,
      src,
      generation: slot.generation,
      force: op === "force" ? slot.force : "",
    };
    if (op === "choose") return apply(data);
    const label = {
      start: "启动",
      stop: "停止",
      restart: "重启",
      force: "强制结束",
    }[op];
    const members = d.groups
      .filter((g) => g.managed === src)
      .flatMap((g) => g.nodes.map((n) => n.name + " · " + n.pid));
    return ask(
      label + taskName(src),
      `<p>${esc(src === "demo" ? "只影响离线演练进程。" : src === "dsh" ? "使用独立本地配置的 Web 实例。" : "项目 " + slot.project)}${op === "restart" ? "将停止现有任务并重新打开空白实例。" : ""}</p>${members.length ? "<p>" + esc(members.join("、")) + "</p>" : ""}${op === "force" ? '<p class="warn">未保存的内容可能丢失。</p>' : ""}`,
      label,
      () => apply(data),
      slot.live,
    );
  }
  if (a !== "task-action" || !id) return;
  const cmd = d.commands.find((c) => c.cancel === id || c.end === id);
  const desk = d.desktops.find(
    (x) => x.open === id || x.focus === id || x.close === id,
  );
  const group = d.groups.find((g) => g.external === id);
  const job = t.plans?.windowsJobs.find((x) => x.action === id);
  let label,
    body,
    danger = true;
  const service = d.services.find((v) => v.stop === id);
  if (service) {
    label = "结束此服务实例";
    body = `<p>${esc(service.title || service.name)} · PID ${service.pid}</p><p>所属应用　${esc(service.bot || taskName(service.src))} · ${esc(service.agent)} PID ${service.owner}</p><p class="warn">会立即结束这个工具进程。该 Agent 正在使用它的所有会话都可能中断调用，未完成的工作可能丢失。保留宿主和其他实例。</p>`;
  } else if (cmd) {
    const hard = cmd.end === id;
    label = hard ? "结束此命令" : "请求中断";
    body = `<p><strong>${esc(cmd.bot)} · ${esc(cmd.chat)}</strong></p><p>${esc(cmd.title)} · PID ${cmd.pid}<br>${esc(cmd.files)}<br>启动于 ${esc(date(cmd.when))}</p><p>${hard ? "将直接终止选中的命令，未保存的数据可能丢失。建议先请求中断。" : "仅向该命令的独占控制台发送 Ctrl+C。无法确认独占时会拒绝操作。"}不会结束 Bot 或另一条命令。</p>${cmd.export ? '<p class="warn">PDF 可能尚未写完。Word 会保留，请检查导出结果。</p>' : ""}`;
  } else if (desk) {
    label =
      desk.open === id
        ? "打开应用"
        : desk.focus === id
          ? "切回窗口"
          : "关闭窗口";
    danger = desk.close === id;
    body =
      "<p>" +
      esc(taskName(desk.src)) +
      (desk.pid ? " · PID " + desk.pid : "") +
      "</p>" +
      (danger ? "<p>将请求正常关闭主窗口。请在应用内处理保存提示。</p>" : "");
  } else if (group) {
    label = "请求中断";
    body =
      "<p>" +
      esc(taskName(group.source)) +
      " · PID " +
      group.nodes[0].pid +
      "，仅在独占控制台中发送 Ctrl+C。</p>";
  } else if (job) {
    label = job.enabled ? "暂停计划" : "恢复计划";
    body =
      "<p>" +
      esc(job.name) +
      " · " +
      esc(taskName(job.src)) +
      "</p><p>修改 Windows 计划的启用状态，当前运行的任务不受影响。</p>";
  } else return toast("状态已变化，请刷新");
  const { ticket } = await api("tasks", {
    op: "prepare",
    action: id,
    ticket: "",
  });
  if (t !== tasks) return;
  const fn = () => apply({ op: "apply", action: id, ticket });
  if (desk?.focus === id) return fn();
  ask(label, body, label, fn, danger);
}
