"use strict";
const $ = (q) => document.querySelector(q),
  $$ = (q) => [...document.querySelectorAll(q)];
const token = location.hash.slice(1),
  panel = $("#panel"),
  modal = $("#modal"),
  page = $("#page");
const esc = (x) =>
  String(x ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const i = (n, size = 17) =>
  `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[n] || icons.Box}</svg>`;
const btn = (a, label, icon = "", cls = "", id = "", tip = "") =>
  `<button class="${cls}" data-a="${a}" data-id="${esc(id)}" ${tip ? `title="${esc(tip)}" aria-label="${esc(tip)}"` : ""}>${icon ? i(icon) : ""}${label}</button>`;
const ib = (a, icon, tip, id = "", cls = "") =>
  btn(a, "", icon, "icon " + cls, id, tip);
const sel = (key, options, v = "", tip = "筛选") =>
  `<select data-field="${key}" aria-label="${tip}">${Object.entries(options)
    .map(
      ([id, n]) =>
        `<option value="${esc(id)}" ${v === id ? "selected" : ""}>${esc(n)}</option>`,
    )
    .join("")}</select>`;
const size = (b) =>
  b >= 1048576
    ? (b / 1048576).toFixed(1) + " MB"
    : b >= 1024
      ? Math.round(b / 1024) + " KB"
      : (b || 0) + " B";
const date = (t) =>
  t ? new Date(t * 1000).toLocaleString("zh-CN", { hour12: false }) : "—";
const off = (s) => !["enabled", "symlink"].includes(s);
const nav = {
  mcp: ["MCP 管理", "Network"],
  tasks: ["后台任务", "Workflow"],
  agents: ["本机 Agent", "Monitor"],
  skills: ["技能库", "Layers"],
  sessions: ["会话记录", "MessagesSquare"],
  files: ["产物文件", "FolderOpen"],
  events: ["操作记录", "History"],
  trash: ["回收站", "Trash2"],
  settings: ["偏好设置", "Settings"],
};
let tab = "skills",
  lib = { agents: [], skills: [], settings: {}, stats: {} },
  prefs = { stars: [] },
  overview = {},
  result = {},
  q = "",
  agent = "",
  filter = "all",
  fields = {},
  offset = 0,
  checked = new Set(),
  stack = [],
  request = 0,
  details = 0,
  timer,
  typing,
  confirmFn,
  busy = false;
async function api(route, body, params) {
  const res = await fetch(
    "/api/" + route + (params ? "?" + new URLSearchParams(params) : ""),
    {
      headers: { "X-Atlas-Token": token, "Content-Type": "application/json" },
      method: body ? "POST" : "GET",
      body: body ? JSON.stringify(body) : undefined,
    },
  );
  const d = await res.json();
  if (!res.ok) throw Error(d.error || res.statusText);
  return d;
}
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(timer);
  timer = setTimeout(() => t.classList.remove("show"), 3500);
}
function fail(error) {
  if (modal.open) {
    $("#problem").textContent = error.message;
  } else if (panel.open) {
    panel.querySelector(".problem").textContent = error.message;
  } else toast(error.message);
}
async function save(change) {
  Object.assign(prefs, change);
  document.body.classList.toggle("dark", !!prefs.dark);
  shell();
  if ("stars" in change || "layout" in change || tab === "settings") render();
  await api("preferences", change);
}
const agentName = (id) =>
  lib.agents.find((a) => a.id === id)?.label ||
  overview.sources?.find((a) => a.id === id)?.name ||
  id;
let runtime = "desktop";
const originTypes = {
  discovered: ["扫描发现", "Search"],
  builtin: ["软件自带", "Package"],
  plugin: ["插件提供", "Box"],
  user: ["用户目录", "FolderOpen"],
  shared: ["共享链接", "Network"],
  local: ["本地技能包", "HardDrive"],
  parked: ["已暂存", "History"],
  copy: ["手动分发", "Copy"],
};
const categories = {
  图像与设计: ["Palette", 3],
  影音创作: ["Video", 5],
  文档与办公: ["FileText", 1],
  开发与测试: ["CodeXml", 4],
  浏览与检索: ["Globe", 0],
  系统与设备: ["Monitor", 4],
  助手与自动化: ["Workflow", 2],
  其他: ["Box", 4],
};
const marks = new Set(
  "antigravity claude codebuddy codex coze deepseek devin doubao doubao-work dsh ego folia gemini hermes kimi-code kimi maibot marvis minimax mmcode openai openclaw opencode openfilm orca qoder qwen tapnow trae workbuddy-ai workbuddy".split(
    " ",
  ),
);
const keyFor = (id) => (id === "deepseek" ? "dsh" : id);
const apps = () => lib.programs || [];
function logo(id) {
  const k = keyFor(id),
    file = apps().find((a) => a.id === k)?.logo || k;
  if (marks.has(file))
    return `<img class="logo" src="/logos/${file}.png" alt="${esc(agentName(id))}">`;
  return `<span class="generic">${i(k === "local" || k === "custom" ? "FolderOpen" : k === "shared" ? "Network" : apps().some((a) => a.id === k && a.kind === "cli") ? "Terminal" : "Monitor", 16)}</span>`;
}
const badge = (id) =>
  `<span class="badge b-${esc(id)}">${logo(id)}${esc(agentName(id))}</span>`;
let counted, agentCounts;
function count(id) {
  if (counted !== lib) {
    counted = lib;
    agentCounts = new Map();
    for (const s of lib.skills.filter(inLibrary))
      for (const key of s.origins)
        agentCounts.set(key, (agentCounts.get(key) || 0) + 1);
  }
  return agentCounts.get(id) || 0;
}
const appList = (kind) =>
  apps()
    .filter((x) => x.kind === kind)
    .sort((a, b) => Number(b.verified) - Number(a.verified));
function rail() {
  if (tab === "mcp") return mcpRail();
  if (tab === "tasks") return taskRail();
  const current = appList(runtime),
    items = current;
  const entry = (id, name) =>
    btn(
      "agent",
      logo(id) + `<span>${esc(name)}</span><em>${count(id)}</em>`,
      "",
      agent === id ? "active" : "",
      id,
      name,
    );
  return `<section class="agents"><small>按来源浏览 ${ib("root", "Plus", "添加技能目录")}</small>
 <div class="platform">${["desktop", "cli"].map((k) => btn("runtime", k === "desktop" ? "桌面端" : "CLI", k === "desktop" ? "Monitor" : "Terminal", runtime === k ? "on" : "", k)).join("")}</div>
 <div class="providers">${items.map((x) => entry(x.id, x.name)).join("")}${lib.agents
   .filter((a) => ["shared", "local", "custom"].includes(a.id) && count(a.id))
   .map((a) => entry(a.id, a.label))
   .join("")}</div></section>`;
}
function programs() {
  const rows = apps()
    .filter(
      (p) => !fields.install || (fields.install === "installed") === p.verified,
    )
    .filter((p) =>
      (p.name + " " + p.path).toLowerCase().includes(q.toLowerCase()),
    );
  function group(kind, name, icon) {
    const found = rows
      .filter((x) => x.kind === kind)
      .sort((a, b) => Number(b.verified) - Number(a.verified));
    return `<section class="product-list"><h2>${i(icon, 19)} ${name}<em>${found.length}</em></h2>${
      found
        .map((x) => {
          const shared = apps().filter((a) => a.id === x.id).length > 1;
          const s = overview.sources?.find((y) => keyFor(y.id) === x.id);
          return `<div class="product"><div class="row">${logo(x.id)}<h3 class="grow">${esc(x.name)}</h3><span class="${x.verified ? "online" : "meta"}">${x.verified ? "已检测" : "仅有数据"}</span></div>
 <details><summary title="${esc(x.path)}">${esc(x.path)}</summary><p>${esc(x.path)}</p>${
   lib.agents
     .find((a) => a.id === x.id)
     ?.roots.map((r) => `<small>${esc(r)}</small>`)
     .join("") || ""
 }</details>
 <div class="row appOps">${x.verified ? btn("task-source", "后台", "Workflow", "outline", x.id) : ""}${count(x.id) ? btn("jump", count(x.id) + " 项技能", "Layers", "outline", kind + ":" + x.id) : "<small>未发现技能</small>"}
 ${s?.count ? btn("chats", s.count + (["agy", "antigravity"].includes(s.id) ? " 条摘要" : s.id === "orca" ? " 条索引" : " 段会话"), "MessagesSquare", "outline", s.id) : ""}${shared ? "<small>两端共用</small>" : ""}<div class="spacer"></div>${btn("program", x.verified ? "卸载" : "安全清理", x.verified ? "Trash2" : "ShieldCheck", x.verified ? "danger" : "outline clean", apps().indexOf(x))}</div></div>`;
        })
        .join("") || empty("未检测到匹配项", "")
    }</section>`;
  }
  page.innerHTML = `<div class="heading"><h1>本机 Agent</h1><span>${apps().filter((x) => x.verified).length} 个程序或命令 · ${apps().filter((x) => !x.verified).length} 个仅发现数据</span><div class="spacer"></div>${sel("install", { "": "全部状态", installed: "已安装", data: "仅有数据" }, fields.install, "按安装状态筛选")}</div>
 <p class="helper">展开路径可核对来源。两端共用的技能和会话只统计一次。仅有数据表示未找到启动程序，可能是卸载后的残留。</p>
 <div class="products">${group("desktop", "桌面端", "Monitor")}${group("cli", "命令行 CLI", "Terminal")}</div>${rows.some((x) => x.kind === "unknown") ? group("unknown", "其他本地目录", "FolderOpen") : ""}`;
}
function sourceOf(s, id = agent) {
  const keys = s.origins;
  const owner =
    id && keys.includes(id)
      ? id
      : (fields.origin &&
          keys.find((k) => s.cells[k]?.origin === fields.origin)) ||
        keys.find((k) =>
          ["local", "copy", "user"].includes(s.cells[k]?.origin),
        ) ||
        keys[0];
  const cell = s.cells[owner] || {};
  return {
    owner,
    origin: cell.origin || "parked",
    note: cell.note || "已停用，保存在本机暂存区",
  };
}
function card(s) {
  const star = prefs.stars.includes(s.id),
    { owner, origin, note } = sourceOf(s);
  const source = originTypes[origin];
  const extra = s.origins.filter((id) => id !== owner);
  const label = s.location_count>1
    ? `<span class="copiesFlag" title="${s.version_count>1?"SKILL.md 正文不同":"SKILL.md 正文相同"}，点击卡片查看所在位置">${s.location_count} 份文件${s.version_count>1?" · 多版本":""}</span>`
    : s.conflict
    ? '<span class="warn">多版本</span>'
    : !s.enabled
      ? "已卸载"
      : s.parked ? "有暂存副本" : origin === "local"
        ? "本地技能"
        : '<span class="online">已收录</span>';
  return `<article class="card" data-a="skill" data-id="${esc(s.id)}" tabindex="0" role="button">
 <div class="row">${iconFor(s)}<div class="grow"><h3 title="${esc(s.name)}">${esc(s.name)}</h3><div class="meta">${s.category} · ${label}</div></div>${ib("star", "Star", star ? "取消收藏" : "收藏", s.id, star ? "gold" : "")}</div>
 <p title="${esc(s.meaning)}">${esc(s.meaning)}</p>
 <div class="row foot"><span class="origin o-${origin}" title="${esc(note)}">${i(source[1], 13)}${source[0]}</span>
 <span class="brand-stack" title="${esc(s.origins.map(agentName).join(" · "))}">${[owner, ...extra.slice(0, 2)].map(logo).join("")}${extra.length > 2 ? " +" + (extra.length - 2) : ""}</span>
 <div class="spacer"></div>${btn("sk-board", s.local ? "画布" : "", "Workflow", "sk-mini", s.id, s.local ? "运行画布" : "手动创建画布")}${btn("sk-target", "装卸", "Package", "sk-mini", s.id, "管理装载与卸载")}${skillAction(s)}</div></article>`;
}
function filters() {
  return `<div class="facets">${btn("category", "全部类别", "LayoutGrid", !fields.category ? "on" : "", "")}${Object.entries(
    categories,
  )
    .filter(([k]) => lib.skills.some((s) => inLibrary(s) && s.category === k))
    .map(([k, [icon, n]]) =>
      btn(
        "category",
        k,
        icon,
        (fields.category === k ? "on " : "") + "cat" + n,
        k,
      ),
    )
    .join("")}</div>`;
}
function sourceList(x) {
  const locations=x.locations||[];
  const versions=new Set(locations.map(l=>l.hash)).size;
  const copies=locations.length>1?`<section class="copyBox"><div class="row"><strong>${i("Copy",16)} ${locations.length} 份文件</strong><span>${versions===1?"SKILL.md 内容相同":"SKILL.md 有 "+versions+" 个版本"}</span></div>${locations.map(l=>`<div class="copyRow row">${logo(l.agent)}<div class="grow"><b>${esc(agentName(l.agent))} · ${esc(l.hash.slice(0,8))}</b><small>${esc(l.dir)}</small></div>${btn("skill","查看","","outline",l.id)}${btn("revealSkill","定位","FolderOpen","outline",l.dir)}</div>`).join("")}</section>`:"";
  return copies+`<h2>技能来源</h2><div class="box">${x.origins
    .map((id) => {
      const c = x.cells[id],
        label = c.note || "已停用，保存在本机暂存区";
      return item(
        logo(id),
        agentName(id) + " · " + label,
        c.path,
        !c.readonly && ["codex","claude","dsh","gemini","workbuddy"].includes(id) && c.state==="enabled" && !x.conflict && !c.path.includes("profiles")
          ? btn("toggle","卸载","ArchiveRestore","outline",id)
          : c.origin==="discovered" ? "<small>只读收录</small>" : c.readonly && !["user","copy"].includes(c.origin)
          ? "<small>应用管理</small>"
          : btn(
              "sk-target",
              off(c.state) ? "装回" : "管理",
              "Package",
              "outline",
              x.id,
            ),
      );
    })
    .join(
      "",
    )}</div>`;
}

function shell() {
  const pos = $(".providers")?.scrollTop || 0;
  const active = (k) => (k === tab ? "active" : ""),
    link = (k) =>
      btn(
        "nav",
        nav[k][0] +
          (k === "skills"
            ? `<em>${lib.skills.filter(inLibrary).length}</em>`
            : ""),
        nav[k][1],
        active(k),
        k,
      );
  $("aside").innerHTML =
    `<div class="brand"><img src="/icon.svg" alt="">SkillDock${ib("compact", "PanelLeft", "收起或展开侧栏")}</div>
 <section><small>工作台</small>${["skills", "agents", "tasks", "mcp", "sessions", "files"].map(link).join("")}</section>
 ${rail()}
 <section class="bottom">${["events", "trash", "settings"].map(link).join("")}</section>
 <footer><span class="dot ${overview.scanning ? "pulse" : ""}"></span><div>${overview.scanning ? "正在索引" : "本地工作区"}<small>${esc(overview.scanning ? overview.progress : overview.last_scan || lib.stats.scanned_at ? "更新于 " + dayName(overview.last_scan || lib.stats.scanned_at) + " " + clock(overview.last_scan || lib.stats.scanned_at) : "手动刷新索引")}</small></div></footer>`;
  $("aside")
    .querySelectorAll("[data-a=nav]")
    .forEach((el) => (el.title = nav[el.dataset.id][0]));
  document.body.classList.toggle("compact", !!prefs.compact);
  if ($(".providers")) $(".providers").scrollTop = pos;
  const search = [
    "skills",
    "agents",
    "tasks",
    "mcp",
    "sessions",
    "files",
  ].includes(tab);
  $("header").innerHTML =
    `<div class="crumb">工作台 ${i("ChevronRight", 14)}<strong>${nav[tab][0]}</strong></div><div class="spacer"></div>
 ${search ? `<label class="search">${i("Search")}<input id="q" aria-label="搜索" placeholder="${{ agents: "搜索应用、命令或路径", tasks: "搜索 Bot、程序、脚本或 PID", mcp: "搜索当前 Agent 的 MCP", skills: "搜索技能、中文功能或来源", sessions: "搜索会话或工作区", files: "搜索文件或路径" }[tab]}" value="${esc(q)}"><kbd>Ctrl K</kbd>${ib("clear", "X", "清空搜索")}</label>` : ""}
 ${ib("theme", prefs.dark ? "Sun" : "Moon", "切换明暗主题")}${tab === "mcp" ? btn("mcp-reload", "刷新配置", "RefreshCw", "primary") : tab === "tasks" ? taskHeader() : ib("refresh", "RefreshCw", "重新扫描", "", overview.scanning ? "rotate" : "")}
 ${["tasks", "mcp"].includes(tab) ? "" : btn(tab === "skills" ? "create" : "root", tab === "skills" ? "新建技能" : tab === "sessions" ? "导入会话" : "添加目录", "Plus", "primary")}`;
  if (!["tasks", "mcp"].includes(tab))
    $("header [data-a=refresh]").disabled = !!overview.scanning;
}
function art() {
  return `<svg class="art" viewBox="0 0 540 190" aria-hidden="true"><defs>
 <linearGradient id="glass" x2=".85" y2="1"><stop stop-color="#84ffec"/><stop offset=".58" stop-color="#37dabf"/><stop offset="1" stop-color="#0b908b"/></linearGradient>
 <linearGradient id="side"><stop stop-color="#35f0c4"/><stop offset=".5" stop-color="#13aaa7"/><stop offset=".51" stop-color="#0c716f"/><stop offset="1" stop-color="#57f8dd"/></linearGradient>
 <pattern id="grid" width="76" height="38" patternUnits="userSpaceOnUse"><path d="M0 0L76 38M0 38L76 0" stroke="#76cbff" stroke-opacity=".17" fill="none"/><circle cx="38" cy="19" r="1.4" fill="#acedef" opacity=".36"/></pattern>
 <path id="slab" d="M-76 -4L-8 -38Q0 -42 8 -38L76 -4Q84 0 76 4L8 38Q0 42 -8 38L-76 4Q-84 0 -76 -4Z"/>
 <g id="chip"><path fill="url(#side)" d="M-80 0V9Q-80 11 -76 13L-8 47Q0 51 8 47L76 13Q80 11 80 9V0Z"/><use href="#slab" fill="url(#glass)" stroke="#b2fff1"/><use href="#slab" transform="scale(.87)" fill="none" stroke="#dcfffa" stroke-opacity=".52"/></g></defs>
 <rect width="540" height="190" fill="url(#grid)"/>
 <g stroke="#67dbc9" stroke-width="1" fill="none" opacity=".72"><path d="M0 133l114-57 66 33 114-57M89 190l135-68M368 103l67-34 34 17 90-45M385 122l57 29 117-59M48 5l91 46 54-27 55 27"/><path stroke-dasharray="3 6" d="M12 157l124-62 170 85 167-83 80 40M350 51l80-40"/></g>
 ${[
   [114, 76],
   [180, 109],
   [139, 51],
   [435, 69],
   [469, 86],
   [442, 151],
   [193, 24],
   [136, 95],
 ]
   .map(
     ([x, y], j) =>
       `<circle class="beacon" style="animation-delay:-${j * 0.6}s" cx="${x}" cy="${y}" r="3" fill="#94ffed"/>`,
   )
   .join("")}
 <g transform="translate(300 130)"><use href="#slab" transform="scale(1.34)" fill="#163b51" stroke="#57dbeb" stroke-opacity=".5"/><use href="#chip" opacity=".45"/><use href="#chip" y="-26" opacity=".72"/><g class="float"><use href="#chip" y="-55"/><g transform="translate(0 -55) scale(1 .52)" fill="none" stroke="white" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"><path d="M-18-13L-32 1-18 15M18-13L32 1 18 15M7-23L-7 23"/></g></g></g></svg>`;
}
function hero() {
  const visible = lib.skills.filter(inLibrary),
    metrics = [
      [visible.length, includeAgentSkills ? "全部技能" : "本地技能", "all"],
      [
        visible.filter((s) => prefs.stars.includes(s.id)).length,
        "已收藏",
        "stars",
      ],
      [visible.filter((s) => s.parked).length, "已卸载", "off"],
      [visible.filter((s) => s.location_count>1).length, "多份文件", "copies"],
    ];
  return `<div class="hero">${art()}<div class="eyebrow"><span></span> SKILL LIBRARY</div><h1>技能库</h1><div class="metrics">${metrics.map(([n, t, k]) => btn("filter", `<b>${n}</b>${t}`, "", k === filter ? "current" : "", k)).join("")}</div></div>`;
}
function iconFor(s) {
  return tile(...(categories[s.category] || categories["其他"]));
}
const tile = (icon, n) => `<span class="tile t${n}">${i(icon, 22)}</span>`;
const empty = (label = "没有匹配的结果", action = "reset", text = "清除筛选") =>
  `<div class="empty">${i("Box", 34)}<h3>${label}</h3>${action ? btn(action, text, "", "outline") : ""}</div>`;

// Keep the full scrollbar and tab order, but only mount cards near the viewport.
let cardObserver;
const indexedSkills = new WeakMap();
const comparer = new Intl.Collator("zh-CN");
function searchKey(s) {
  if (!indexedSkills.has(s)) {
    indexedSkills.set(
      s,
      [
        s.name,
        s.display_name,
        s.description,
        s.source_dir,
        s.category,
        s.meaning,
        ...s.origins.map((k) => agentName(k) + " " + sourceOf(s, k).note),
      ]
        .join(" ")
        .toLowerCase(),
    );
  }
  return indexedSkills.get(s);
}
function mountCards(list) {
  const grid = page.querySelector(".grid");
  if (!grid) return;
  if (list.length <= 32) {
    grid.innerHTML = list.map(card).join("");
    return;
  }
  const first = prefs.layout ? 20 : 15;
  grid.innerHTML = list
    .map((_, n) => `<div class="slot" data-slot="${n}" tabindex="0"></div>`)
    .join("");
  const mount = (slot) => {
    if (slot.firstChild) return;
    slot.innerHTML = card(list[+slot.dataset.slot]);
    slot.removeAttribute("tabindex");
  };
  const observer = new IntersectionObserver(
    (entries) => {
      if (observer !== cardObserver) return;
      for (const { target, isIntersecting } of entries) {
        if (isIntersecting) mount(target);
        else if (
          target.firstChild &&
          !target.contains(document.activeElement)
        ) {
          target.replaceChildren();
          target.tabIndex = 0;
        }
      }
    },
    { root: $("#scroll"), rootMargin: "520px 0px" },
  );
  cardObserver = observer;
  grid.onfocusin = (e) => {
    if (e.target.matches(".slot")) {
      mount(e.target);
      e.target.firstElementChild.focus({ preventScroll: true });
    }
  };
  for (const slot of grid.children) {
    if (+slot.dataset.slot < first) mount(slot);
    observer.observe(slot);
  }
}
function library() {
  const term = q.trim().toLowerCase();

  let list = lib.skills.filter(
    (s) =>
      inLibrary(s) &&
      (!agent || s.origins.includes(agent)) &&
      (!fields.category || fields.category === s.category) &&
      (!fields.origin ||
        (agent
          ? sourceOf(s).origin === fields.origin
          : s.origins.some(
              (id) => sourceOf(s, id).origin === fields.origin,
            ))) &&
      {
        all: true,
        on: !s.local,
        off: s.parked,
        copies: s.location_count>1,
        conflict: !!s.conflict,
        stars: prefs.stars.includes(s.id),
        manageable: removable(s),
      }[filter] &&
      (!term || searchKey(s).includes(term)),
  );
  if (fields.sort === "time") list.sort((a, b) => b.mtime - a.mtime);
  else if (fields.sort === "size") list.sort((a, b) => b.dir_size - a.dir_size);
  else if (fields.sort === "name")
    list.sort((a, b) => comparer.compare(a.name, b.name));
  else {
    const rank = (x) => (prefs.stars.includes(x.id) ? 0 : 1);
    const order = [
      "imagegen",
      "video-understanding",
      "ego-browser",
      "spreadsheets",
      "skill-creator",
      "computer-use",
      "impeccable",
      "google-drive",
      "orca-cli",
      "openai-docs",
      "pdf",
    ];
    const priority = (x) =>
      order.includes(x.name) ? order.indexOf(x.name) : order.length;
    list.sort(
      (a, b) =>
        rank(a) - rank(b) ||
        priority(a) - priority(b) ||
        comparer.compare(a.name, b.name),
    );
  }
  const tabs = {
    all: "全部",
    stars: "已收藏",
    manageable: "可删除",
    ...(includeAgentSkills ? { on: "自带与插件" } : {}),
    off: "已卸载",
    copies: "多份文件",
    conflict: "多版本",
  };
  page.innerHTML =
    hero() +
    `<div class="row sk-tools"><button class="sk-drop" data-a="sk-import">${i("FolderPlus")}<strong>导入技能</strong><span>拖入含 SKILL.md 的文件夹，或点击选择</span></button><label><input id="showBuiltin" type="checkbox" ${includeAgentSkills ? "checked" : ""}>显示 Agent 自带与插件 <em>${lib.skills.filter((s) => !s.local).length}</em></label></div>` +
    filters() +
    `<div class="bar"><div class="tabs">${Object.entries(tabs)
      .map(([k, t]) =>
        btn(
          "filter",
          t + (filter === k ? `<em>${list.length}</em>` : ""),
          "",
          filter === k ? "selected" : "",
          k,
        ),
      )
      .join("")}</div>
 <div class="spacer"></div>${sel(
   "origin",
   {
     "": "所有来源",
     ...Object.fromEntries(
       Object.entries(originTypes)
         .filter(
           ([k]) =>
             includeAgentSkills || !["builtin", "plugin", "shared"].includes(k),
         )
         .map(([k, v]) => [k, v[0]]),
     ),
   },
   fields.origin,
   "技能来源",
 )}${sel("sort", { smart: "收藏优先", name: "名称排序", time: "最近更新", size: "占用空间" }, fields.sort, "技能排序")}<div class="switch">${["LayoutGrid", "List"].map((n, k) => ib("layout", n, k ? "列表视图" : "网格视图", k, (prefs.layout || 0) === k ? "chosen" : "")).join("")}</div></div>
 ${agent ? btn("agent", esc(agentName(agent)), "X", "chip", agent) : ""}${lib.stats.error ? `<p class="warn">${esc(lib.stats.error)}</p>` : ""}
 ${list.length ? `<div class="grid ${prefs.layout ? "list" : ""}"></div>` : lib.skills.length ? empty() : empty("尚未发现技能", "root", "添加技能目录")}`;
  mountCards(list);
}

const item = (icon, title, sub = "", end = "", a = "", id = "") =>
  `<div class="item row" ${a ? `data-a="${a}" data-id="${esc(id)}" tabindex="0" role="button"` : ""}>${icon}<div class="grow"><h3>${esc(title)}</h3><small>${esc(sub)}</small></div>${end}</div>`;
const heading = (note = "") =>
  `<div class="heading"><h1>${nav[tab][0]}</h1><span>${esc(note)}</span></div>`;
const fileIcon = (f) =>
  tile(
    {
      text: "FileText",
      image: "Image",
      video: "Video",
      audio: "AudioLines",
      pdf: "BookOpen",
      office: "Layers",
    }[f.kind] || "File",
    Math.max(
      0,
      ["image", "office", "audio", "video", "text", "pdf"].indexOf(f.kind),
    ),
  );
const pageSize = () => (tab === "files" ? 16 : 12);
const names = {
  all: "LayoutGrid",
  image: "Image",
  video: "Video",
  audio: "AudioLines",
  pdf: "BookOpen",
  text: "FileText",
  office: "Layers",
  binary: "Box",
};
const dayName = (t) => {
  if (!t) return "日期未知";
  const day = new Date(t * 1000),
    today = new Date(),
    yesterday = new Date();
  yesterday.setDate(today.getDate() - 1);
  if (day.toDateString() === today.toDateString()) return "今天";
  if (day.toDateString() === yesterday.toDateString()) return "昨天";
  return day.toLocaleDateString("zh-CN", {
    ...(today.getFullYear() !== day.getFullYear() ? { year: "numeric" } : {}),
    month: "long",
    day: "numeric",
  });
};
const clock = (t) =>
  t
    ? new Date(t * 1000).toLocaleTimeString("zh-CN", {
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      })
    : "";
const leaf = (x) =>
  (x || "").split(/[\\/]/).filter(Boolean).pop() || "未指定项目";
function cardRow(x, files) {
  const picked = checked.has(x.id),
    check =
      !files && x.readonly
        ? ""
        : `<input type="checkbox" data-check="${esc(x.id)}" aria-label="选择条目" ${picked ? "checked" : ""}>`;
  let content;
  if (files) {
    const image =
      x.kind === "image" &&
      x.owner &&
      x.size < 12 * 1024 * 1024 &&
      /^(png|jpe?g|gif|webp|bmp|avif|ico)$/i.test(x.ext);
    const thumb = image
      ? `<img loading="lazy" decoding="async" src="/api/content?${esc(new URLSearchParams({ id: x.owner, file: x.id, token }))}" alt="">`
      : "";
    content = `<div class="artwork kind-${esc(x.kind)}">${i(names[x.kind] || "File", 34)}<b>${esc((x.ext || result.kind_names[x.kind]).slice(0, 10))}</b>${thumb}${x.product ? "<span>关联产物</span>" : ""}</div>
   <div class="fileMeta"><strong title="${esc(x.path)}">${esc(x.name)}</strong><small title="${esc(x.path)}">${esc(x.folder_name || leaf(x.folder))}</small>
   <div>${size(x.size)}<time>${dayName(x.modified)} ${clock(x.modified)}</time></div></div>`;
  } else {
    content = `<div class="talkTop">${badge(x.source)}<time title="${date(x.updated)}">${clock(x.updated)}</time>${x.subagent ? "<small>子任务</small>" : ""}${x.archived ? "<small>已归档</small>" : ""}${x.readonly ? "<small>只读</small>" : ""}</div>
   <strong title="${esc(x.title)}">${esc(x.title || "未命名会话")}</strong>
   <div class="talkFoot">${i("FolderOpen", 15)}<span title="${esc(x.cwd)}">${esc(leaf(x.cwd))}</span>${i("Paperclip", 14)}${x.file_count}</div>`;
  }
  return `<article class="shelfCard ${files ? "artifact" : "talk"} ${picked ? "picked" : ""}">${check}<div role="button" tabindex="0" data-a="${files ? "file" : "session"}" data-id="${esc(x.id)}">${content}</div><div class="cardActions">${files ? btn("locateAsset", "定位", "FolderOpen", "", x.id) : btn("export", "导出", "Download", "", x.id)}<div class="spacer"></div>${files ? dangerAction("removeFile", "删除", x.id) : sessionAction(x)}</div></article>`;
}
function records() {
  const files = tab === "files",
    rows = files ? result.files : result.sessions;
  if (!rows) return;
  const sources = {
    all: "全部来源",
    ...Object.fromEntries((overview.sources || []).map((x) => [x.id, x.name])),
  };
  const dirs = files ? result.folders : result.projects,
    dirKey = files ? "folder" : "project";
  const directory = sel(
    dirKey,
    {
      "": files ? "所有目录" : "全部项目",
      ...Object.fromEntries(
        dirs.map((f) => [f.path, `${f.name}  (${f.count})`]),
      ),
    },
    fields[dirKey],
    files ? "按目录筛选" : "按项目筛选",
  );
  const controls = files
    ? sel(
        "scope",
        { all: "全部文件", product: "关联产物", workspace: "工作区文件" },
        fields.scope,
      )
    : sel(
        "scope",
        {
          all: "全部会话",
          main: "主会话",
          writable: "可删除",
          active: "未归档",
          files: "包含文件",
        },
        fields.scope,
      ) +
      sel(
        "has",
        {
          "": "不限内容",
          subagent: "子任务",
          archived: "已归档",
          products: "包含产物",
          workspace: "有工作区",
        },
        fields.has,
      );
  const groups = files
    ? [
        ["all", "全部", result.totals.files],
        ...Object.entries(result.kind_names).map(([k, v]) => [
          k,
          v,
          result.kind_counts[k],
        ]),
      ]
    : [
        ["", "全部项目", dirs.reduce((s, f) => s + f.count, 0)],
        ...dirs.map((f) => [f.path, f.name, f.count]),
      ];
  const active = files ? fields.kind || "all" : fields.project || "";
  const strips = groups
    .filter(([key], idx) => files || idx <= 9 || key === active)
    .map(([k, v, n]) =>
      btn(
        "facet",
        `<span>${esc(v)}</span><b>${n}</b>`,
        files ? names[k] : k ? "FolderOpen" : "LayoutGrid",
        `facet ${k === active ? "chosen" : ""} ${files ? "kind-" + k : ""}`,
        k,
        files ? v : k || v,
      ),
    )
    .join("");
  const pages = Math.max(1, Math.ceil(result.total / pageSize()));
  const pageChooser =
    pages > 1
      ? `<label>第 <input class="pageInput" type="number" aria-label="跳到页码" min="1" max="${pages}" value="${1 + Math.floor(offset / pageSize())}"> / ${pages} 页</label>`
      : "";
  const byDay = new Map();
  for (const x of rows) {
    const day = files
      ? ""
      : dayName(fields.sort === "created" ? x.created : x.updated);
    const key = !files && ["files", "title"].includes(fields.sort) ? "" : day;
    if (!byDay.has(key)) byDay.set(key, []);
    byDay.get(key).push(x);
  }
  const cards = [...byDay]
    .map(
      ([day, items]) =>
        `${day ? `<div class="dayGroup">${day}<small>${items.length}</small></div>` : ""}<div class="shelf ${files ? "gallery" : ""}">${items.map((x) => cardRow(x, files)).join("")}</div>`,
    )
    .join("");
  page.innerHTML =
    heading(
      `${result.total} ${files ? "个文件 · " + size(result.filtered.bytes) : "段会话 · " + dirs.length + " 个项目"}`,
    ) +
    `<div class="shelfFacets">${strips}</div>
 <div class="tools">${directory}${sel("source", sources, fields.source)}${controls}${sel("sort", files ? { modified: "修改时间", size: "文件大小", name: "文件名", folder: "目录" } : { updated: "更新时间", created: "创建时间", files: "文件数", title: "标题" }, fields.sort)}${ib("order", fields.dir === "asc" ? "ArrowUp" : "ArrowDown", "切换排序方向")}${ib("advanced", "SlidersHorizontal", "时间及数量筛选")}${btn("reset", "重置")}</div>
 <div class="pickBar"><label><input type="checkbox" aria-label="选择本页" id="all" ${rows.some((r) => !r.readonly) && rows.every((r) => r.readonly || checked.has(r.id)) ? "checked" : ""}>本页全选</label>${checked.size ? `已选 ${checked.size} 项 ${btn("delete", "移至回收站", "Trash2", "danger")}` : ""}<div class="spacer"></div>
 ${offset ? ib("prev", "ChevronLeft", "上一页") : ""}${pageChooser}${result.next_offset != null ? ib("next", "ChevronRight", "下一页") : ""}</div>
 ${cards || empty()}
 ${pages > 1 ? `<div class="bar">${offset ? btn("prev", "上一页", "ChevronLeft") : ""}<div class="spacer"></div>${result.next_offset != null ? btn("next", "下一页", "ChevronRight") : ""}</div>` : ""}`;
  const strip = $(".shelfFacets"),
    chosen = strip.querySelector(".chosen");
  if (chosen)
    strip.scrollLeft =
      chosen.offsetLeft - strip.clientWidth / 2 + chosen.clientWidth / 2;
  strip.onwheel = (e) => {
    if (
      strip.scrollWidth > strip.clientWidth &&
      Math.abs(e.deltaY) > Math.abs(e.deltaX)
    ) {
      const prev = strip.scrollLeft;
      strip.scrollLeft += e.deltaY;
      if (strip.scrollLeft !== prev) e.preventDefault();
    }
  };
  page
    .querySelectorAll(".artwork img")
    .forEach((el) => (el.onerror = () => el.remove()));
}
function render() {
  cardObserver?.disconnect();
  cardObserver = null;
  if (!lib.stats.scanned_at && ["skills", "agents"].includes(tab)) {
    page.innerHTML =
      heading() +
      (tab === "skills"
        ? btn("sk-import", "导入技能文件夹", "FolderPlus", "primary")
        : "") +
      empty(
        overview.scanning
          ? "正在建立本机索引…"
          : "首次使用，请手动刷新以读取本机应用和技能",
        overview.scanning ? "" : "refresh",
        "刷新索引",
      );
    return;
  }
  if (tab === "mcp") return mcpRender();
  if (tab === "tasks") return taskRender();
  if (tab === "agents") return programs();
  if (tab === "skills") return library();
  if (tab === "sessions" || tab === "files") return records();
  if (tab === "settings") {
    page.innerHTML =
      heading() +
      scopePanel()+`<div class="box">${item(i("ShieldCheck"), "技能写入权限", "控制技能启停、复制、删除和版本覆盖。会话与文件清理单独确认。", btn("write", lib.settings.write_enabled ? "允许写入" : "只读模式", "", "outline"))}
 ${item(i("Moon"), "深色主题", "", btn("theme", prefs.dark ? "已开启" : "已关闭", "", "outline"))}
 ${item(i("FolderPlus"), "自定义技能目录", "新增目录也会加入技能写入白名单", btn("root", "添加目录", "Plus", "outline"))}
 ${lib.agents.map((a) => item(badge(a.id), a.roots.join(" · ") || "尚无本地目录")).join("")}</div>
 <h2>会话数据源</h2><div class="box">${(overview.sources || []).map((x) => item(i(x.error ? "CircleAlert" : "Database"), x.name, x.error || x.coverage, x.count + " 段")).join("")}${item(i("FolderOpen"), "本地会话导入", "", btn("import", "导入会话", "Plus", "outline"))}</div>`;
    return;
  }
  if (tab === "events")
    page.innerHTML =
      heading() +
      `<h2>技能快照</h2><div class="box">${result.snapshots?.map((x) => item(i("History"), x.action + " · " + date(x.created), x.moves.map((m) => m.src).join("，"), ["enable", "disable"].includes(x.action) ? btn("restore", "恢复", "RotateCcw", "outline", x.id) : btn("backup", "备份位置", "FolderOpen", "outline", x.id))).join("") || empty("还没有技能快照", "")}</div><h2>最近操作</h2><div class="box">${result.events?.map((x) => item(i(x.result === "ok" ? "CircleCheck" : "CircleAlert"), x.action + " · " + x.target, x.detail, date(x.time))).join("") || empty("还没有操作记录", "")}</div>`;
  if (tab === "trash") return trashView();
}
const recentPages = new Map();
async function load(reset = false) {
  const id = ++request;
  if (reset) {
    offset = 0;
    checked.clear();
    $("#scroll").scrollTop = 0;
  }
  if (tab === "mcp") return mcpRender();
  if (tab === "tasks") return taskRender();
  const params = { ...fields, q, limit: pageSize(), offset };
  let next = {};
  if (tab === "files" || tab === "sessions") {
    const key = tab + JSON.stringify(params);
    next = recentPages.get(key);
    if (!next) {
      next = await api(tab === "files" ? "assets" : "overview", null, {
        ...params,
        compact: 1,
      });
      if (id !== request) return;
      if (recentPages.size >= 16)
        recentPages.delete(recentPages.keys().next().value);
      recentPages.set(key, next);
    }
  }
  if (tab === "trash") next = await api("history/trash");
  if (tab === "events") {
    const [s, a, h] = await Promise.all(
      ["skill/snapshots", "skill/audit", "history/audit"].map((r) => api(r)),
    );
    next = {
      ...s,
      events: a.events.concat(h.events).sort((a, b) => b.time - a.time),
    };
  }
  if (id !== request) return;
  if (offset && next.total != null && offset >= next.total) {
    offset = Math.max(0, Math.ceil(next.total / pageSize()) - 1) * pageSize();
    return load();
  }
  result = next;
  render();
}
let watching = false;
async function refresh(scan = false) {
  if (scan) {
    if (watching || overview.scanning) return;
    const action = $("header [data-a=refresh]");
    if (action) action.disabled = true;
    try {
      await api("scan", {});
    } catch (err) {
      if (action) action.disabled = false;
      throw err;
    }
    toast("正在更新索引，可以继续浏览");
  }
  if (scan) overview = await api("status");
  else {
    [overview, lib] = await Promise.all([
      api("status"),
      api("skills", null, { compact: 1 }),
    ]);
    recentPages.clear();
  }
  shell();
  if (!scan || !lib.stats.scanned_at) await load();
  if ((scan || overview.scanning) && !watching) {
    watching = true;
    try {
      while (overview.scanning) {
        await new Promise((r) => setTimeout(r, 900));
        overview = await api("status");
        const status = $("aside footer small");
        if (status) status.textContent = overview.progress;
      }
      lib = await api("skills", null, { compact: 1 });
      recentPages.clear();
      shell();
      await load();
      toast(overview.progress || "已更新本机应用、技能、会话和文件");
    } finally {
      watching = false;
      overview.scanning = false;
      shell();
    }
  }
}
function ask(title, html, label, fn, danger = false) {
  confirmFn = fn;
  modal.innerHTML = `<div class="row"><h2 class="grow">${esc(title)}</h2>${ib("cancel", "X", "关闭")}</div><div class="inner">${html}</div><div class="warn" id="problem" role="alert"></div><div class="row actions">${btn("cancel", "取消", "", "outline")}${btn("ok", label, "", danger ? "danger" : "primary")}</div>`;
  if (!modal.open) modal.showModal();
  modal.querySelector("input:not([type=checkbox])")?.focus();
  if (danger)
    modal.querySelector("[data-a=cancel]")?.focus({ preventScroll: true });
}
function confirm(title, body, fn, danger = false) {
  ask(title, `<p>${esc(body)}</p>`, "确认", fn, danger);
}
async function mutate(route, data) {
  const d = await api(route, data);
  panel.close();
  checked.clear();
  await refresh();
  const errors = [...(d.failures || []), ...(d.skipped || [])];
  if (errors.length)
    toast("部分项目未处理 · " + errors.map((x) => x.reason || x).join("，"));
  else if (route === "skill/restore" && !d.restored)
    toast("原位置已占用或暂存项不存在，没有改动文件");
  else if (d.trash || (route === "skill/toggle" && d.snapshot)) {
    toast(d.trash ? "已移至回收站" : d.note || "状态已更新");
    const undo = document.createElement("button");
    undo.textContent = "撤销";
    undo.onclick = async () => {
      undo.disabled = true;
      try {
        if (d.trash) await mutate("history/undo", { id: d.trash });
        else
          await mutate("skill/restore", {
            snapshotId: d.snapshot,
            keep: false,
          });
      } catch (e) {
        fail(e);
      }
    };
    $("#toast").append(undo);
    clearTimeout(timer);
    timer = setTimeout(() => $("#toast").classList.remove("show"), 10000);
  } else toast(d.note || "操作已完成");
  return d;
}
function drawer(title, html) {
  panel.innerHTML = `<div class="row cap">${stack.length > 1 ? ib("back", "ChevronLeft", "返回") : ""}<h2 class="grow">${esc(title)}</h2>${ib("close", "X", "关闭")}</div><div class="problem warn"></div><div class="detail">${html}</div>`;
  if (!panel.open) panel.showModal();
}
function skillView(x) {
  return `<div class="row">${iconFor(x)}<div class="grow"><h3>${esc(x.display_name || x.name)}</h3><small>${size(x.dir_size)} · ${date(x.mtime)}</small></div>${btn("sk-board", "运行画布", "Workflow", "outline", x.id)}${btn("sk-target", "装载与卸载", "Package", "primary", x.id)}${skillAction(x)}</div>
 <div class="explanation"><b>${esc(x.category)}</b><p>${esc(x.meaning)}</p></div>
 ${sourceList(x)}
 <details><summary>原始说明</summary><p>${esc(x.description || "没有填写描述")}</p></details>
 <div class="row wrap">${x.local && ["custom","claude","codex","dsh","gemini","workbuddy"].includes(x.agent) && !x.conflict ? btn("send","批量装载","Send","outline",x.id) : ""}${btn("revealSkill", "所在目录", "FolderOpen", "outline", x.source_dir)}${btn("open", "打开文档", "SquareArrowOutUpRight", "outline", x.id)}${x.conflict ? btn("diff", "对比版本", "Columns3", "outline", x.id) : ""}</div>
 <h2>SKILL.md ${x.truncated ? "（内容已截断）" : ""}</h2>${x.copies.length > 1 ? `<div class="row wrap">${x.copies.map((c) => btn("skill", esc(agentName(c.agent)) + " · " + esc(c.hash.slice(0, 7)), "", "outline", c.id)).join("")}</div>` : ""}<pre>${esc(x.text || "暂无正文")}</pre>`;
}
function sessionView(d) {
  const { session: s, questions: qs } = d;
  const turns = new Map(qs.map((x, n) => [x.index, n]));
  let body = "",
    steps = [];
  function flush() {
    if (!steps.length) return;
    body += `<details class="steps"><summary>${i("Terminal", 14)} 工具与上下文 · ${steps.length} 条</summary>${steps.map(({ m, j }) => `<details data-step="${j}"><summary>${esc(m.label || { tool: "工具记录", context: "上下文", developer: "运行说明", system: "系统信息" }[m.role] || m.role)}</summary></details>`).join("")}</details>`;
    steps = [];
  }
  d.messages.forEach((m, j) => {
    if (!["user", "assistant"].includes(m.role)) {
      steps.push({ m, j });
      return;
    }
    flush();
    const user = m.role === "user",
      n = turns.get(j + d.from);
    const long =
      m.deferred || m.text.length > 900 || m.text.split("\n").length > 14;
    body += `<article class="message ${user ? "user" : "reply"}" ${user ? `data-turn="${n}"` : ""}>
   <div class="speaker">${user ? `第 ${n + 1} 问 · 我` : logo(s.source) + esc(s.source === "imported" ? "AI 助手" : agentName(s.source))}<time>${m.time ? dayName(m.time) + " " + clock(m.time) : ""}</time></div>
   <div class="bubble"><p class="${long ? "folded" : ""}">${esc(m.text)}</p>${long ? btn("expand", "展开全文", "ArrowDown", "expand", j) : ""}</div></article>`;
  });
  flush();
  return `<div class="readerBar">
 ${
   qs.length
     ? btn("directory", `问题目录 <b id="position"></b>`, "List", "outline") +
       ib("beforeQuestion", "ArrowUp", "上一问  Alt + ↑") +
       ib("afterQuestion", "ArrowDown", "下一问  Alt + ↓")
     : ""
 }
 <span class="subtle">${d.message_count} 条记录</span><div class="spacer"></div>
 ${btn("attachments", `文件 ${d.file_count}`, "Paperclip")}${btn("export", "导出", "Download", "", s.id)}${s.cwd ? ib("workspace", "FolderOpen", "打开工作区 · " + s.cwd, s.id) : ""}${sessionAction(s)}</div>
 <div class="reader">
 ${qs.length ? `<div class="navigator"><div class="dots">${qs.map((x, j) => `<button data-a="turn" data-id="${j}" aria-label="第 ${j + 1} 问 ${esc(x.title)}"><span></span></button>`).join("")}</div></div><div class="hint" hidden></div>` : ""}
 <div class="transcript" tabindex="0">
 ${d.note ? `<p>${esc(d.note)}</p>` : ""}${d.from ? btn("older", "前 100 条记录", "ArrowUp", "flip") : ""}
 ${body}${d.next_offset != null ? btn("more", "继续阅读", "ArrowDown", "flip") : ""}<div class="endSpace"></div>
 </div><div class="findPane" hidden></div></div>`;
}
async function messageText(cur, index) {
  const m = cur.d.messages[index];
  if (m.deferred) {
    const full = await api("message", null, {
      id: cur.id,
      index: cur.from + index,
      revision: cur.d.revision,
    });
    m.excerpt = m.text;
    m.text = full.text;
    m.deferred = false;
  }
  return m.text;
}
function wireReader(cur, target) {
  const { d } = cur,
    qs = d.questions,
    sc = $(".transcript"),
    dots = $$(".dots button"),
    pane = $(".findPane"),
    hint = $(".hint");
  const markers = $$(".message.user");
  const base = qs.findLastIndex((x) => x.index <= d.from);
  let current = -2;
  function mark(n) {
    if (!qs.length || current === n) return;
    dots[current]?.removeAttribute("aria-current");
    current = n;
    cur.turn = n;
    const dot = dots[n];
    dot?.setAttribute("aria-current", "true");
    $("#position").textContent = `${Math.max(0, n + 1)} / ${qs.length}`;
    $("[data-a=beforeQuestion]").disabled = n <= 0;
    $("[data-a=afterQuestion]").disabled = n === qs.length - 1;
    if (dot) {
      const rail = $(".dots"),
        y = dot.offsetTop - rail.scrollTop;
      if (y < 0 || y + dot.offsetHeight > rail.clientHeight)
        rail.scrollTop = dot.offsetTop - rail.clientHeight / 2;
    }
  }
  const sync = () => {
    const top =
      sc.getBoundingClientRect().top + Math.min(sc.clientHeight * 0.2, 84);
    const m = markers.findLast((x) => x.getBoundingClientRect().top <= top);
    mark(
      m
        ? +m.dataset.turn
        : base >= 0
          ? base
          : markers.length
            ? +markers[0].dataset.turn
            : -1,
    );
    cur.scroll = sc.scrollTop;
  };
  let frame = 0;
  sc.onscroll = () => {
    if (!frame)
      frame = requestAnimationFrame(() => {
        frame = 0;
        if (sc.isConnected) sync();
      });
  };
  sc.querySelectorAll("details[data-step]").forEach(
    (el) =>
      (el.ontoggle = () => {
        if (el.open && !el.querySelector("pre")) {
          const pre = document.createElement("pre");
          pre.textContent = "正在读取…";
          messageText(cur, +el.dataset.step)
            .then((text) => (pre.textContent = text))
            .catch((err) => {
              pre.textContent = err.message;
            });
          el.append(pre);
        }
      }),
  );
  if (qs.length) {
    function preview(e) {
      const el = e.target.closest("[data-a=turn]");
      if (!el) return;
      hint.textContent = el.ariaLabel || el.getAttribute("aria-label");
      hint.hidden = false;
      const rect = $(".reader").getBoundingClientRect();
      hint.style.top =
        Math.max(
          8,
          Math.min(
            rect.height - hint.offsetHeight - 8,
            el.getBoundingClientRect().top - rect.top - 8,
          ),
        ) + "px";
    }
    const rail = $(".dots");
    rail.onmouseover = rail.onfocusin = preview;
    rail.onscroll =
      rail.onmouseleave =
      rail.onfocusout =
        () => (hint.hidden = true);
  }
  cur.jump = (n) => {
    if (!qs[n]) return;
    pane.hidden = true;
    hint.hidden = true;
    const el = markers.find((x) => +x.dataset.turn === n);
    if (!el)
      return inspect(
        "session",
        cur.id,
        Math.floor(qs[n].index / 100) * 100,
        cur,
        n,
      );
    const tail = sc.querySelector(".endSpace");
    tail.style.height = "0";
    tail.style.height =
      Math.max(
        0,
        sc.clientHeight -
          (sc.scrollHeight -
            (sc.scrollTop +
              el.getBoundingClientRect().top -
              sc.getBoundingClientRect().top)) -
          18,
      ) + "px";
    sc.scrollTop +=
      el.getBoundingClientRect().top - sc.getBoundingClientRect().top - 20;
    cur.tail = tail.style.height;
    mark(n);
    cur.scroll = sc.scrollTop;
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches)
      el.querySelector(".bubble").animate(
        [
          { boxShadow: "0 0 0 3px var(--accent)" },
          { boxShadow: "0 0 0 0 transparent" },
        ],
        500,
      );
    sc.focus({ preventScroll: true });
  };
  cur.find = async (files) => {
    if (files && !d.files?.length && d.file_count) {
      const data = await api("files", null, { id: cur.id });
      if (!pane.isConnected) return;
      d.files = data.files;
    }
    if (!pane.hidden && pane.dataset.kind === String(files)) {
      pane.hidden = true;
      return;
    }
    pane.hidden = false;
    pane.dataset.kind = String(files);
    pane.innerHTML = `<div class="row"><input type="search" placeholder="${files ? "搜索文件" : "搜索问题或输入序号"}">${ib("hideFind", "X", "收起")}</div><div class="matches"></div>`;
    const input = pane.querySelector("input"),
      list = pane.querySelector(".matches");
    const search = () => {
      const term = input.value.trim().toLowerCase();
      list.innerHTML =
        (files ? d.files : qs)
          .map((x, j) => ({ x, j }))
          .filter(({ x, j }) =>
            files
              ? x.name.toLowerCase().includes(term)
              : /^\d+$/.test(term)
                ? String(j + 1) === term
                : x.title.toLowerCase().includes(term),
          )
          .map(({ x, j }) =>
            files
              ? item(fileIcon(x), x.name, x.evidence, "", "file", x.id)
              : btn(
                  "turn",
                  `<b>${j + 1}</b><span>${esc(x.title)}</span>`,
                  "",
                  j === current ? "now" : "",
                  j,
                ),
          )
          .join("") || "<p>没有匹配结果</p>";
    };
    input.oninput = search;
    input.onkeydown = (e) => {
      if (e.key === "Enter" && !e.isComposing)
        list.querySelector("[data-a]")?.click();
    };
    search();
    input.focus();
    if (!files && list.querySelector(".now"))
      list.scrollTop =
        list.querySelector(".now").offsetTop - list.clientHeight / 2;
  };
  sc.onpointerdown = () => (pane.hidden = true);
  if (cur.tail) sc.querySelector(".endSpace").style.height = cur.tail;
  sc.scrollTop = cur.scroll || 0;
  sync();
  if (target != null) cur.jump(target);
}
document.addEventListener("keydown", (e) => {
  if (!panel.open || modal.open || stack.at(-1)?.type !== "session") return;
  if (e.key === "Escape" && !$(".findPane").hidden) {
    e.preventDefault();
    $(".findPane").hidden = true;
  }
  if (e.altKey && ["ArrowUp", "ArrowDown"].includes(e.key)) {
    e.preventDefault();
    act(e.key === "ArrowUp" ? "beforeQuestion" : "afterQuestion").catch(fail);
  }
});
function preview(d) {
  const x = d.file,
    url =
      "/api/content?" + new URLSearchParams({ id: d.owner, file: x.id, token });
  const media = {
    image: `<img src="${url}" alt="预览">`,
    video: `<video controls src="${url}"></video>`,
    audio: `<audio controls src="${url}"></audio>`,
    pdf: `<iframe title="PDF" src="${url}"></iframe>`,
  };
  return `<div class="row">${fileIcon(x)}${size(x.size)}<div class="spacer"></div>${btn("locate", "定位文件", "FolderOpen", "outline")}${dangerAction("removeFile", "删除", x.id)}</div><p>${esc(x.path)}</p>${(d.owners || []).map((o) => btn("session", esc(o.title || "查看会话"), "MessagesSquare", "chip", o.id)).join("")}<p>${esc(d.note)} ${d.truncated ? "已截断" : ""}</p>${media[x.kind] || `<pre>${esc(d.text ?? "此格式暂不支持预览")}</pre>`}`;
}
async function inspect(type, id, from = 0, back = false, target = null) {
  const seq = ++details,
    prev = stack.at(-1);
  if (!panel.open) stack = [];
  let d, title, html;
  if (type === "skill") {
    d = await api("skill", null, { id });
    title = d.name;
    html = skillView(d);
  }
  if (type === "session") {
    d =
      back && back.from === from && back.id === id
        ? back.d
        : await api("session", null, { id, offset: from, compact: 1 });
    if (!back) recentPages.clear();
    d.from = from;
    title = d.session.title;
    html = sessionView(d);
  }
  if (type === "file") {
    const f = back
      ? back.file
      : panel.open && prev?.type === "session"
        ? { owner: prev.id }
        : result.files.find((x) => x.id === id);
    d = {
      ...(await api("preview", null, { id: f.owner, file: id })),
      owner: f.owner,
      owners: f.owners,
    };
    title = d.file.name;
    html = preview(d);
  }
  if (type === "diff") {
    d = await api("skill/conflict", { id });
    title = "对比 · " + d.skill;
    const row = lib.skills.find((x) => x.id === id);
    const canResolve =
      row && row.origins.every((k) => row.cells[k]?.readonly === false);
    html = `<div class="diff">${["left", "right"].map((k) => `<div><strong>${esc(d[k].label)}</strong><p>${esc(d[k].dir)}</p>${canResolve ? btn("resolve", "使用此版本", "Check", "outline", k) : "由应用管理，仅供比较"}</div>`).join("")}${d.rows.map((r) => `<code class="${r.kind === "same" ? "" : "removed"}">${esc(r.left)}</code><code class="${r.kind === "same" ? "" : "added"}">${esc(r.right)}</code>`).join("")}</div>`;
  }
  if (seq !== details) return;
  if (back || (from !== 0 && type === "session")) stack.pop();
  stack.push({
    type,
    id,
    from,
    d,
    file: type === "file" ? { owner: d.owner, owners: d.owners } : null,
  });
  panel.classList.toggle("reading", type === "session");
  drawer(title, html);
  if (type === "session") {
    const cur = stack.at(-1);
    if (back && back.from === from) {
      cur.scroll = back.scroll;
      cur.tail = back.tail;
    }
    wireReader(cur, target);
  }
}

function createSkill() {
  ask(
    "新建 Skill",
    `<label>目标 Agent ${sel("newAgent", Object.fromEntries(lib.agents.filter((x) => x.managed).map((x) => [x.id, x.label])), "codex")}</label><label>名称<input id="skillName" placeholder="my-skill" maxlength="64"></label><label>描述<input id="description" placeholder="说明用途和触发条件"></label><label>使用说明<textarea id="instructions" rows="6" placeholder="输入 SKILL.md 正文"></textarea></label><small>在所选 Agent 默认技能目录下新建文件夹，不覆盖同名目录。</small>`,
    "创建",
    () =>
      mutate("skill/create", {
        agent: $("[data-field=newAgent]").value,
        name: $("#skillName").value.trim(),
        description: $("#description").value.trim(),
        text: $("#instructions").value.trim(),
      }),
  );
}
function distribute(id, target) {
  const s = lib.skills.find((x) => x.id === id),
    targets = lib.agents.filter(
      (a) => a.managed && s.cells[a.id]?.state === "missing",
    );
  if (!targets.length)
    throw Error("没有未安装的 Agent，已停用的副本可直接启用");
  ask(
    "分发技能",
    `<p>将 ${esc(s.name)} 的可用副本复制到所选 Agent。${s.conflict ? "当前存在多个版本，建议先处理冲突。" : ""}</p>${targets.map((a) => `<label class="item row"><input type="checkbox" name="targets" value="${a.id}" ${target === a.id ? "checked" : ""}><div>${esc(a.label)}<small>${esc(a.roots[0] || "默认技能目录")}</small></div></label>`).join("")}`,
    "复制到所选目录",
    () => {
      const targets = $$("[name=targets]:checked").map((x) => x.value);
      if (!targets.length) throw Error("请选择目标 Agent");
      return mutate("skill/distribute", { id, targets });
    },
  );
}
const dangerAction = (action, label, id) =>
  btn(action, label, "Trash2", "danger removeOne", id);
const hideAction = (type, id) =>
  btn(
    "hide-" + type,
    "隐藏",
    "LockKeyhole",
    "outline removeOne",
    id,
    "由原应用管理，仅从 SkillDock 隐藏",
  );
function removable(s) {
  return s.origins.some((k) => {
    const cell = s.cells[k];
    return (
      cell &&
      (!cell.readonly ||
        (k === "local" && cell.origin === "local") ||
        (cell.origin === "user" && ["orca", "qwen"].includes(k)))
    );
  });
}
function skillAction(s) {
  return removable(s)
    ? dangerAction("removeSkill", "删除", s.id)
    : hideAction("skill", s.id);
}
function sessionAction(s) {
  return s.readonly
    ? hideAction("session", s.id)
    : dangerAction("removeSession", "删除", s.id);
}
function visibility(type, id, restore = false) {
  const title = type === "skill" ? "技能" : "会话";
  if (restore) return mutate("manage/visibility", { type, id, restore });
  return ask(
    "隐藏" + title,
    `<p>该${title}由来源应用管理。隐藏只影响 SkillDock 列表，保留原始数据和应用功能。可在「回收站 → 已隐藏」恢复显示。</p>`,
    "确认隐藏",
    () => mutate("manage/visibility", { type, id }),
  );
}
function trashView() {
  const entries = result.items || [],
    hidden = result.hidden || [];
  const labels = {
    skill: "技能",
    clean: "应用数据",
    uninstall: "独立 CLI",
    assets: "产物",
    sessions: "会话",
  };
  page.innerHTML =
    heading(`${entries.length} 项可还原 · ${hidden.length} 项已隐藏`) +
    `<div class="box">${
      entries
        .map((x) => {
          const title =
            x.title ||
            x.sessions.map((s) => s.title || s).join("，") ||
            x.paths?.map(leaf).join("，") ||
            x.id;
          return item(
            i(
              x.kind === "skill"
                ? "Layers"
                : x.kind === "sessions"
                  ? "MessagesSquare"
                  : "FolderOpen",
            ),
            (labels[x.kind] || "其他") + " · " + title,
            date(x.created) +
              " · " +
              (x.paths?.[0] || x.rows + " 条数据库记录"),
            btn("undo", "还原", "ArchiveRestore", "outline", x.id) +
              btn("purge", "永久删除", "", "danger", x.id),
          );
        })
        .join("") || empty("回收站是空的", "")
    }</div>
 <h2>已隐藏</h2><div class="box">${hidden.map((x) => item(i(x.type === "skill" ? "Layers" : "MessagesSquare"), x.title, x.type === "skill" ? "技能 · 原文件保留" : "会话 · 原记录保留", btn("unhide-" + x.type, "恢复显示", "RotateCcw", "outline", x.id))).join("") || empty("没有隐藏项目", "")}</div>`;
}
let previewSequence = 0;
async function planDialog(path, params, title) {
  const seq = ++previewSequence;
  ask(
    title,
    '<p class="checkNote">正在核对本机状态和影响范围…</p>',
    "核对中",
    () => {},
    false,
  );
  modal.querySelector("[data-a=ok]").disabled = true;
  try {
    const d = await api(path, params);
    if (seq !== previewSequence || !modal.open) return;
    return d;
  } catch (e) {
    if (seq === previewSequence && modal.open) {
      modal.querySelector(".inner").innerHTML =
        `<p class="warn">${esc(e.message)}</p>`;
      modal.querySelector("[data-a=ok]").remove();
    }
  }
}
async function manage(request, retained = null) {
  const op = request.op,
    skill = op === "skill";
  const title = { skill: "删除技能", clean: "安全清理", uninstall: "卸载程序" }[
    op
  ];
  const d = await planDialog("manage/plan", request, title);
  if (!d) return;
  const apply = async (selected) => {
    if (op !== "uninstall")
      return mutate("manage/apply", { ticket: d.ticket, selected });
    // Renew only an identical preview, and only before attempting any launch.
    const fresh = await api("manage/plan", request);
    if (
      fresh.method !== d.method ||
      fresh.title !== d.title ||
      fresh.target !== d.target ||
      fresh.fingerprint !== d.fingerprint
    )
      throw Error("卸载入口已更改，请关闭后重新核对");
    const out = await api("manage/apply", { ticket: fresh.ticket, selected });
    toast(out.note || "已处理");
    if (fresh.method === "standalone" || fresh.method === "npm")
      await refresh();
  };
  const prefix =
    request.kind === "cli" ? "CLI" : request.kind === "desktop" ? "桌面端" : "";
  const heading = `<div class="planTitle">${i(skill ? "Layers" : request.kind === "cli" ? "Terminal" : "Monitor", 22)}<strong>${esc(d.title)}</strong><small>${prefix}</small></div>`;
  if (op === "uninstall") {
    const [label, note] = {
      standalone: [
        "移除独立 CLI",
        "将此命令的独立可执行文件移入回收站，保留配置和会话。其他调用该命令的工具也会受影响。",
      ],
      npm: [
        "卸载 npm 包",
        "通过 npm 卸载这个全局 CLI 包。依赖此命令的工具将无法继续调用它。",
      ],
      installer: [
        "启动卸载向导",
        "已核对该应用注册的卸载器。请保存工作并关闭程序，后续步骤在原软件的卸载向导中完成。",
      ],
      windows: [
        "打开系统卸载页",
        "未匹配到可直接调用的独立卸载器。将在 Windows 已安装的应用中继续，请核对名称。若命令由其他程序附带，请通过所属程序或原包管理器卸载。",
      ],
    }[d.method];
    ask(
      title,
      heading +
        `<p>${note}</p><p class="planPath">${esc(d.target)}</p><p class="warn">${d.method === "standalone" ? "可从回收站还原此命令。" : "卸载不进入 SkillDock 回收站。不会额外清理用户数据，完成后请刷新核对。"}</p>`,
      label,
      () => apply([]),
      d.method !== "windows",
    );
    return;
  }
  const selectedSkill =
    skill &&
    (d.items.length === 1 ||
      d.items.filter((x) => x.agent === agent).length === 1);
  const list = d.items.map((x,j)=>{
    const selected=retained ? retained.has(x.path) : skill ? selectedSkill && (d.items.length===1||x.agent===agent) : x.cache;
    const changed=retained?.has(x.path)&&retained.get(x.path)!==x.signature;
    return `<div class="choice cleanChoice">
      <label><input type="checkbox" name="pickMove" value="${j}" ${selected?"checked":""}>
      <div class="grow"><strong>${esc(x.label)}</strong><small>${esc(x.path)}</small>
      <small>${skill?"技能目录":x.cache?"缓存或日志":"应用数据 · 请核对"} · ${x.count} 个文件${changed?' <span class="warn">内容有更新</span>':""}</small></div>
      <b>${size(x.size)}</b></label>
      <button type="button" data-locate="${j}" class="outline" title="在文件资源管理器中选中此项" aria-label="定位 ${esc(x.label)}">${i("FolderOpen",15)}定位</button></div>`
  }).join("");
  const choices=()=>$$("#modal [name=pickMove]");
  const chosen=()=>choices().filter(x=>x.checked).map(x=>+x.value);
  const selectedPaths=()=>new Map(chosen().map(n=>[d.items[n].path,d.items[n].signature]));
  const recheck=()=>{if(!busy)manage(request,selectedPaths()).catch(fail)};
  const submit=async()=>{
    if(skill)return apply(chosen());
    const selected=chosen();
    const block=$("#modal .movePick");
    const feedback=$("#modal .moveFeedback");
    const ok=$("#modal [data-a=ok]");
    block.inert=true;
    const preventClose=e=>e.preventDefault();
    modal.addEventListener("cancel",preventClose);
    const cancelButtons=$$("#modal [data-a=cancel]");
    cancelButtons.forEach(x=>x.disabled=true);
    try {
      const result=await api("manage/apply",{ticket:d.ticket,selected,report:true});
      if(result.moved) {
        checked.clear();
        await refresh().catch(()=>toast("清理已完成，请手动刷新列表"));
      }
      if(!result.failures.length) {
        toast(`已将 ${result.moved} 项移至回收站，可在回收站还原`);
        const undo=document.createElement("button");
        undo.textContent="撤销";
        undo.onclick=()=>{undo.disabled=true;mutate("history/undo",{id:result.trash}).catch(fail)};
        $("#toast").append(undo);
        clearTimeout(timer);
        timer=setTimeout(()=>$("#toast").classList.remove("show"),10000);
        return;
      }
      const kept=new Set(result.failures.map(f=>f.path));
      choices().forEach(x=>x.checked=kept.has(d.items[+x.value].path));
      block.hidden=true;
      feedback.innerHTML=`<div class="moveOutcome">${i("CircleCheck")}<strong>已移至回收站 ${result.moved} 项 · 保留 ${kept.size} 项</strong></div>
       <p>请重新核对保留项，再决定是否清理。${result.moved?"已移动的项目可以在回收站还原。":""}</p>${result.failures.map(f=>`<div class="planPath"><strong>${esc(f.label)}</strong><small>${esc(f.path)}</small><span class="warn">${esc(f.reason)}</span></div>`).join("")}`;
      feedback.hidden=false;
      $("#modal .inner").scrollTop=0;
      $("#modal .actions [data-a=cancel]").textContent="关闭";
      ok.hidden=true;
      const retry=document.createElement("button");
      retry.className="primary";
      retry.id="moveRetry";
      retry.textContent="重新核对保留项";
      retry.onclick=recheck;
      ok.after(retry);
      return false;
    } finally {
      block.inert=false;
      modal.removeEventListener("cancel",preventClose);
      cancelButtons.forEach(x=>x.disabled=false);
    }
  };
  ask(title,heading+`<section class="movePick">
    <p>${skill?"选中的技能目录将移至回收站，受保护的原件会保留。":"默认只选缓存和日志。全选将包含设置、会话等应用数据。变动或被占用的项目会保留。"}</p>
    ${retained?' <small>已重新核对，按原路径保留勾选。请确认有更新的项目。</small>':""}
    <div class="moveBar row">
    <label><input type="checkbox" id="moveAll"> 全选 <span>${d.items.length}</span></label>
    ${!skill?'<button id="moveCache">只选缓存和日志</button>':""}
    <button id="moveClear">清空选择</button><div class="spacer"></div>
    <button id="moveRecheck">${i("RefreshCw",14)}重新核对</button></div>
    <div class="choiceList">${list||"<p>没有可以安全移动的项目。</p>"}
    ${d.skipped.length?`<details><summary>保留 ${d.skipped.length} 项</summary>${d.skipped.map(x=>`<p>${esc(x)}</p>`).join("")}</details>`:""}</div>
    <p class="moveSummary" aria-live="polite"></p></section><div hidden class="moveFeedback" role="status"></div>`,
    "移至回收站",submit,true);
  const all=$("#moveAll");
  const update=()=>{
    const selection=chosen();
    all.disabled=!d.items.length;
    all.checked=!!selection.length&&selection.length===d.items.length;
    all.indeterminate=!!selection.length&&!all.checked;
    $("#modal .moveSummary").textContent=`已选 ${selection.length} / ${d.items.length} 项 · ${size(selection.reduce((a,n)=>a+d.items[n].size,0))} · 可在回收站还原`;
    $("#modal [data-a=ok]").disabled=!selection.length;
  };
  const select=fn=>{choices().forEach(x=>x.checked=fn(d.items[+x.value]));update()};
  all.onchange=()=>select(()=>all.checked);
  $("#moveClear").onclick=()=>select(()=>false);
  if(!skill)$("#moveCache").onclick=()=>select(x=>x.cache);
  $("#moveRecheck").onclick=recheck;
  choices().forEach(x=>x.onchange=update);
  $$("#modal [data-locate]").forEach(el=>el.onclick=async()=>{
    el.disabled=true;
    try{await api("manage/reveal",{ticket:d.ticket,index:+el.dataset.locate})}
    catch(e){fail(e)}
    finally{el.disabled=false}
  });
  update();
}
let pendingDelete;
async function deletion(
  products = false,
  workspace = false,
  kind = tab,
  ids = [...checked],
) {
  const files = kind === "files",
    path = files ? "asset" : "history";
  if (!ids.length) return toast("请先选择要删除的项目");
  pendingDelete = { kind, ids };
  const payload = { ids, dropProducts: products, dropWorkspace: workspace };
  const plan = await planDialog(
    path + "/plan",
    payload,
    files ? "删除产物" : "删除会话",
  );
  if (!plan) return;
  const count = files ? plan.totals.files : plan.totals.sessions;
  const entries = files
    ? plan.files
    : [...plan.sessions, ...plan.records, ...plan.products, ...plan.workspaces];
  const list = entries
    .map(
      (x) =>
        `<div class="planPath"><strong>${esc(x.title || x.name || x.why || "目录")}</strong>${x.path ? `<small>${esc(x.path)}</small>` : ""}${x.shared > 1 ? `<small class="warn">所在工作区由 ${x.shared} 段会话共用</small>` : ""}</div>`,
    )
    .join("");
  ask(
    files ? "删除产物" : "删除会话",
    `<p>${files ? count + " 个本地文件 · " + size(plan.totals.bytes) + "。将移动磁盘上的原文件，其他引用它的项目也会受到影响。" : count + " 段本地会话。默认只删除原应用中的会话记录。"}可在 SkillDock 回收站还原。</p>
 ${
   files
     ? ""
     : `<label><input type="checkbox" id="products" ${products ? "checked" : ""}> 同时移除有关联证据的产物 ${products ? "（" + plan.totals.products + "）" : ""}</label>
 <label><input type="checkbox" id="workspace" ${workspace ? "checked" : ""}> 同时移除独占工作区整个目录 ${workspace ? "（" + plan.totals.workspaces + "）" : ""}</label>${workspace ? '<p class="warn">包括该目录内与本次会话无关的文件，请仔细核对。</p>' : ""}`
 }
 ${list}${plan.skipped.map((x) => `<p class="warn">已跳过 · ${esc(x.path || "")} ${esc(x.reason)}</p>`).join("")}`,
    "移至回收站",
    () => mutate(path + "/delete", payload),
    true,
  );
  $("#modal [data-a=ok]").disabled = !count;
}
function advanced() {
  const files = tab === "files",
    keys = files
      ? ["since", "until", "minSize", "maxSize"]
      : ["after", "before", "minFiles"];
  ask(
    "精细筛选",
    keys
      .map(
        (k, j) =>
          `<label>${["开始日期", "结束日期", files ? "最小字节数" : "最少文件数", "最大字节数"][j]}<input type="${j < 2 ? "date" : "number"}" min="0" id="adv${j}" value="${fields[k] ? (j < 2 ? new Date((fields[k] + (j === 1 ? -43200 : 43200)) * 1000).toISOString().slice(0, 10) : fields[k]) : ""}"></label>`,
      )
      .join(""),
    "应用",
    () => {
      keys.forEach((k, j) => {
        const v = $("#adv" + j).value;
        fields[k] = !v
          ? 0
          : j < 2
            ? Math.floor(
                new Date(v + (j ? "T23:59:59" : "T00:00:00")).getTime() / 1000,
              )
            : Math.max(0, Math.floor(+v));
      });
      return load(true);
    },
  );
}
function go(to, options = {}) {
  clearTimeout(typing);
  taskLeave();
  tab = to;
  filter = "all";
  agent = options.agent || "";
  q = options.q || "";
  fields = options.fields || {};
  result = {};
  if (tab === "mcp") return mcpEnter(options);
  if (tab === "tasks") return taskEnter();
  shell();
  page.innerHTML =
    '<div class="loading"></div><p class="helper center">正在读取本地索引…</p>';
  return load(true);
}
async function act(a, id) {
  if (a.startsWith("scope-")) return scopeAction(a);
  if (a.startsWith("sk-")) return skillAct(a, id);
  if (a.startsWith("mcp-")) return mcpAct(a, id);
  if (a.startsWith("task-")) return taskAct(a, id);
  const cur = stack.at(-1),
    d = cur?.d;
  switch (a) {
    case "nav":
      return go(id);
    case "runtime":
      runtime = id;
      agent = "";
      shell();
      if (tab === "skills") render();
      return;
    case "category":
      fields.category = fields.category === id ? "" : id;
      return render();
    case "jump": {
      const [kind, k] = id.split(":");
      runtime = kind;
      return go("skills", { agent: k });
    }
    case "chats":
      return go("sessions", { fields: { source: id } });
    case "agent": {
      if (!count(id) && !lib.skills.some((s) => s.origins.includes(id))) {
        const source = overview.sources?.find(
          (y) => keyFor(y.id) === id && y.count,
        );
        if (source) return act("chats", source.id);
        return go("agents", { q: apps().find((x) => x.id === id)?.name });
      }
      const chosen = agent === id ? "" : id;
      return go("skills", { agent: chosen });
    }
    case "filter":
      filter = id;
      return render();
    case "theme":
      return save({ dark: !prefs.dark });
    case "compact":
      return save({ compact: !prefs.compact });
    case "layout":
      return save({ layout: +id });
    case "star":
      return save({
        stars: prefs.stars.includes(id)
          ? prefs.stars.filter((x) => x !== id)
          : prefs.stars.concat(id),
      });
    case "refresh":
      return refresh(true);
    case "facet":
      fields[tab === "files" ? "kind" : "project"] = id;
      return load(true);
    case "turn":
      return cur.jump(+id);
    case "beforeQuestion":
      return cur.jump(cur.turn - 1);
    case "afterQuestion":
      return cur.jump(cur.turn + 1);
    case "directory":
      return cur.find(false);
    case "attachments":
      return cur.find(true);
    case "hideFind":
      $(".findPane").hidden = true;
      return;

    case "clear":
      clearTimeout(typing);
      q = "";
      $("#q").value = "";
      $("#q").focus();
      return load(true);
    case "reset":
      return go(tab);
    case "order":
      fields.dir = fields.dir === "asc" ? "desc" : "asc";
      return load(true);
    case "advanced":
      return advanced();
    case "prev":
    case "next":
      offset += a === "prev" ? -pageSize() : pageSize();
      $("#scroll").scrollTop = 0;
      return load();
    case "cancel":
      return modal.close();
    case "ok":
      if (busy) return;
      busy = true;
      const submit = modal.querySelector("[data-a=ok]");
      if (!submit || submit.disabled) {
        busy = false;
        return;
      }
      submit.disabled = true;
      const previous = submit.innerHTML;
      submit.textContent = "处理中…";
      try {
        if ((await confirmFn()) !== false) modal.close();
      } finally {
        busy = false;
        submit.disabled = false;
        submit.innerHTML = previous;
      }
      return;
    case "close":
      return panel.close();
    case "back":
      stack.pop();
      {
        const b = stack.at(-1);
        return inspect(b.type, b.id, b.from, b);
      }
    case "skill":
    case "session":
    case "file":
    case "diff":
      return inspect(a, id);
    case "more":
    case "older":
      return inspect(
        "session",
        cur.id,
        cur.from + (a === "more" ? 100 : -100),
        cur,
      );
    case "open":
      return api("skill/open", { id });
    case "revealSkill":
      return api("skill/reveal", { path: id });
    case "workspace":
      return api("reveal", { id });
    case "locate":
      return api("reveal", { id: d.owner, file: d.file.id });
    case "create":
      return createSkill();
    case "export": {
      const out = await api("export", { id });
      return toast("已导出到 " + out.path);
    }
    case "send":
      return distribute(id);
    case "target":
      return distribute(d.id, id);
    case "toggle": {
      const c = d.cells[id],
        enable = off(c.state);
      return confirm(
        (enable ? "装回" : "卸载") + " · " + d.name,
        agentName(id) +
          (enable
            ? " 将从暂存区恢复技能。"
            : " 的此技能将移入 SkillDock 暂存区。") +
          "\n" +
          c.path,
        () => mutate("skill/toggle", { id: c.skillId, agent: id, enable }),
      );
    }
    case "resolve":
      return confirm(
        "覆盖另一个版本",
        "将用 " +
          d[id].dir +
          " 覆盖 " +
          d[id === "left" ? "right" : "left"].dir +
          "，操作前会创建快照。",
        () => mutate("skill/resolve", { id: cur.id, action: "use_" + id }),
        true,
      );
    case "backup": {
      const snap = result.snapshots.find((x) => x.id === id);
      drawer(
        "快照备份",
        "<p>分发或覆盖前保留的源文件。请复制路径到文件资源管理器中查看。</p>" +
          (snap.files?.map((x) => "<pre>" + esc(x.path) + "</pre>").join("") ||
            "没有可用的文件备份"),
      );
      return;
    }
    case "restore":
      return confirm(
        "恢复技能快照",
        "将尝试把技能移回原位置。如果该位置已被占用则跳过。",
        () => mutate("skill/restore", { snapshotId: id, keep: false }),
        true,
      );
    case "write":
      return mutate("skill/write", { enabled: !lib.settings.write_enabled });
    case "removeSkill":
      return manage({ op: "skill", id });
    case "removeSession":
      return deletion(false, false, "sessions", [id]);
    case "removeFile":
      return deletion(false, false, "files", [id]);
    case "locateAsset":
      return api("asset/reveal", { id });
    case "hide-session":
      return visibility("session", id);
    case "hide-skill":
      return visibility("skill", id);
    case "unhide-session":
      return visibility("session", id, true);
    case "unhide-skill":
      return visibility("skill", id, true);
    case "program": {
      const app = apps()[Number(id)];
      return manage({
        id: app.id,
        kind: app.kind,
        ref: app.path,
        op: app.verified ? "uninstall" : "clean",
      });
    }
    case "delete":
      return deletion();
    case "undo":
      return confirm(
        "还原项目",
        "恢复到原位置。若原位置已有同名文件，将保留现有文件。",
        () => mutate("history/undo", { id }),
      );
    case "purge":
      return confirm(
        "永久删除",
        "将彻底清除此批回收站数据，操作无法撤销。",
        () => mutate("history/purge", { id }),
        true,
      );
    case "root":
    case "import": {
      const skill = a === "root" && tab !== "sessions";
      return ask(
        skill ? "添加技能目录" : "导入会话目录",
        `<p>${skill ? "选择包含技能子目录的文件夹。该路径将加入扫描范围和写入白名单。其他 Agent 可添加自己的 skills 文件夹作为装载目标。" : "读取本地记录并加入会话索引。"}</p><input id="path" type="text" placeholder="输入完整文件夹路径">`,
        "确认添加",
        () =>
          mutate(skill ? "skill/add-root" : "add-root", {
            path: $("#path").value.trim(),
          }),
      );
    }
  }
}
document.addEventListener("click", async (e) => {
  if (e.target.matches("input,select")) return;
  const el = e.target.closest("[data-a]");
  if (el?.dataset.a === "expand") {
    const para = el.previousElementSibling;
    const cur = stack.at(-1),
      index = +el.dataset.id;
    if (cur.d.messages[index].deferred) {
      el.disabled = true;
      try {
        para.textContent = await messageText(cur, index);
      } catch (err) {
        fail(err);
        return;
      } finally {
        el.disabled = false;
      }
    }
    const folded = para.classList.toggle("folded");
    const msg = cur.d.messages[index];
    if (msg.excerpt) para.textContent = folded ? msg.excerpt : msg.text;
    el.innerHTML = folded ? i("ArrowDown") + "展开全文" : i("ArrowUp") + "收起";
    if (folded) para.closest(".message").scrollIntoView({ block: "start" });
    return;
  }
  if (el && !busy) act(el.dataset.a, el.dataset.id).catch(fail);
});
for (const dialog of [modal, panel]) {
  dialog.addEventListener("cancel", (e) => {
    if (busy) e.preventDefault();
  });
  dialog.onclick = (e) => {
    if (e.target === dialog && !busy) {
      const b = dialog.getBoundingClientRect();
      if (
        e.clientX < b.left ||
        e.clientX > b.right ||
        e.clientY < b.top ||
        e.clientY > b.bottom
      )
        dialog.close();
    }
  };
}
panel.onclose = () => {
  details++;
  stack = [];
  panel.innerHTML = "";
};
document.addEventListener("input", (e) => {
  if (e.target.id !== "q") return;
  q = e.target.value;
  clearTimeout(typing);
  typing = setTimeout(() => load(true).catch(fail), tab === "skills" ? 16 : 65);
});
document.addEventListener("change", (e) => {
  const el = e.target;
  if (el.classList.contains("pageInput")) {
    const index = Math.max(
      1,
      Math.min(Math.floor(Number(el.value)) || 1, Number(el.max)),
    );
    offset = (index - 1) * pageSize();
    $("#scroll").scrollTop = 0;
    return load().catch(fail);
  }
  if (el.dataset.field && el.closest("dialog")) return;
  if (el.dataset.field) {
    fields[el.dataset.field] = el.value;
    load(true).catch(fail);
  }
  if (el.dataset.check || el.id === "all") {
    const ids =
      el.id === "all"
        ? (result.sessions || result.files)
            .filter((x) => !x.readonly)
            .map((x) => x.id)
        : [el.dataset.check];
    ids.forEach((id) => (el.checked ? checked.add(id) : checked.delete(id)));
    render();
  }
  if (["products", "workspace"].includes(el.id))
    deletion(
      $("#products").checked,
      $("#workspace").checked,
      pendingDelete.kind,
      pendingDelete.ids,
    ).catch(fail);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.target.matches("[role=button]")) e.target.click();
  if (e.key === "Enter" && e.target.classList.contains("pageInput"))
    e.target.blur();
  if (e.key === "Enter" && e.target.id === "path") act("ok").catch(fail);
  if (document.querySelector("dialog[open]")) return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    $("#q")?.focus();
    $("#q")?.select();
  }
  if (e.key === "Escape" && $("#q:focus")) act("clear").catch(fail);
});
(async () => {
  page.innerHTML =
    '<div class="loading"></div><p class="helper center">正在读取本地索引…</p>';
  Object.assign(prefs, await api("preferences"));
  document.body.classList.toggle("dark", !!prefs.dark);
  await refresh();
})().catch((e) => {
  page.innerHTML = empty(esc(e.message), "refresh", "重试");
});
