"use strict";
let mc = { apps: [], warnings: [] },
  mcApp = "codex",
  mcScope = "default",
  mcLimit = 20,
  mcRev = 0;
const mcNames = {
  lazy: "按需",
  on: "常驻",
  off: "关闭",
  inherit: "跟随上级",
  restore: "恢复原配置",
  rescan: "更新工具目录",
};
const mcCurrent = () => mc.apps.find((x) => x.id === mcApp);
const mcTarget = () => mcCurrent()?.targets.find((t) => t.id === mcScope);
const mcPolicy = (r, scope = mcScope) =>
  r.rules[scope] ||
  (scope.startsWith("bot:") && r.rules.orca) ||
  r.rules.default;
function mcpRail() {
  const app = mcCurrent();
  const entry = (a, t) =>
    btn(
      "mcp-pick",
      logo(t.icon) + "<span>" + esc(t.name) + "</span>",
      "",
      "" + (mcApp === a.id && t.id === mcScope ? "active" : ""),
      a.id + "|" + t.id,
      t.name,
    );
  const c = mc.apps.find((a) => a.id === "codex");
  return `<section class="agents"><small>配置来源</small><div class="providers mc-list">
 ${
   c
     ? c.targets
         .slice(0, 3)
         .map((v) => entry(c, v))
         .join("")
     : ""
 }
 ${mc.apps
   .filter((a) => a !== c)
   .map((a) => entry(a, a.targets[0]))
   .join("")}
 ${
   c
     ? `<small>Orca 助手</small>${c.targets
         .slice(3)
         .map((t) => entry(c, t))
         .join("")}`
     : ""
 }
 </div></section>`;
}
async function mcpEnter(options = {}) {
  mcScope = options.scope || "default";
  mcApp = options.app || "codex";
  mcLimit = 20;
  shell();
  $("#scroll").scrollTop = 0;
  page.innerHTML =
    '<div class="loading"></div><p class="helper center">正在读取本机 MCP 设置…</p>';
  return mcpReload();
}
async function mcpReload() {
  const rev = ++mcRev;
  try {
    const response = await api("mcp", { op: "state" });
    if (tab !== "mcp" || rev !== mcRev) return;
    mc = response;
    if (!mcCurrent()) mcApp = mc.apps[0]?.id;
    if (!mcTarget()) mcScope = "default";
    shell();
    mcpRender();
  } catch (e) {
    if (tab === "mcp")
      page.innerHTML = empty(esc(e.message), "mcp-reload", "重新读取");
  }
}
function mcRow(r) {
  const group = mcScope === "default",
    shared = !group && !r.lazy;
  const p = mcPolicy(r),
    local = !!r.rules[mcScope];
  const parent =
    mcScope.startsWith("bot:") && r.rules.orca ? "Orca" : "公共配置";
  const a = r.active.filter(
    (v) =>
      group ||
      mcScope === v.scope ||
      (mcScope === "orca" && v.scope.startsWith("bot:")),
  );
  const live = a.filter((v) => v.worker).length,
    busyCount = a.filter((v) => v.pending).length,
    last = Math.max(...a.map((v) => v.last || 0), 0);
  const icon = r.name.includes("jianying")
    ? "Video"
    : r.remote
      ? "Cloud"
      : r.locked
        ? "LockKeyhole"
        : "Terminal";
  const choices = r.lazy ? ["off", "lazy", "on"] : ["off", "on"];
  const controls = r.locked
    ? `<span class="mc-reason">${r.conflict ? "配置已在外部更改" : "内置或受保护"}</span>`
    : shared
      ? btn(
          "mcp-pick",
          "公共设置",
          "ArrowUpRight",
          "outline",
          mcApp + "|default",
        )
      : `<div class="mc-switch" aria-label="${esc(r.title)}">${choices.map((m) => btn("mcp-mode", m === "on" && !r.lazy ? "开启" : mcNames[m], "", p.mode === m ? "picked " + m : "", r.key + "|" + m)).join("")}</div>`;
  const timer =
    p.mode === "lazy" && r.lazy && !r.locked
      ? btn(
          "mcp-mode",
          p.seconds / 60 + " 分钟",
          "Clock3",
          "mc-time",
          r.key + "|lazy",
          "设置空闲关闭时间",
        )
      : "";
  const desc = r.locked
    ? r.conflict
      ? "配置与上次保存时不一致，已暂停写入。"
      : "由对应应用管理"
    : p.mode === "off"
      ? "新连接不提供工具"
      : p.mode === "lazy"
        ? "调用时启动，空闲 " + p.seconds / 60 + " 分钟后退出"
        : r.remote
          ? "由应用连接远程服务"
          : "连接时启动，随客户端退出";
  return `<article class="mc-row">
 <div class="mc-main"><div class="mc-symbol ${p.mode}">${i(icon, 21)}</div>
 <div class="grow"><div class="row wrap"><strong>${esc(r.title)}</strong>${!group ? `<span class="mc-label">${local ? "单独设置" : "跟随" + parent}</span>` : ""}</div>
 <small>${esc([r.name !== r.title ? r.name : "", r.remote ? "远程" : r.cmd || "本地", r.tools ? r.tools + " 个工具" : ""].filter(Boolean).join(" · "))}</small></div>
 <div class="row wrap mc-controls">${timer}${controls}</div></div>
 <div class="mc-foot row wrap">
 <span>${esc(desc)}</span>
 ${a.length ? `<span class="mc-label">${busyCount ? busyCount + " 个调用中" : live ? live + " 个实例运行中" : "连接待命 · 服务未启动"}${last ? " · 最近调用 " + esc(clock(last)) : ""}</span>` : ""}
 <div class="spacer"></div>
 ${!r.locked && local && !group ? btn("mcp-mode", "跟随上级", "RotateCcw", "mc-link", r.key + "|inherit") : ""}
 ${group && r.managed && !r.locked ? (r.tools ? btn("mcp-mode", "更新工具目录", "RefreshCw", "mc-link", r.key + "|rescan") : "") + btn("mcp-mode", "恢复原配置", "RotateCcw", "mc-link", r.key + "|restore") : ""}
 </div></article>`;
}
function mcpRender() {
  if (tab !== "mcp") return;
  const app = mcCurrent(),
    target = mcTarget();
  const warnings = mc.warnings.length
    ? `<p class="warn">${esc(mc.warnings.join("　"))}</p>`
    : "";
  if (!target || !app) {
    page.innerHTML =
      warnings + empty("未发现支持的用户级 MCP 配置", "mcp-reload", "重新读取");
    return;
  }
  const rows = app.rows
    .filter((v) =>
      (v.name + " " + v.title + " " + v.cmd)
        .toLowerCase()
        .includes(q.toLowerCase()),
    )
    .sort(
      (a, b) =>
        Number(a.locked) - Number(b.locked) ||
        Number(b.lazy) - Number(a.lazy) ||
        Number(mcPolicy(a).mode === "off") -
          Number(mcPolicy(b).mode === "off") ||
        Number(b.name.includes("jianying")) -
          Number(a.name.includes("jianying")),
    );
  const group = mcScope === "default";
  const text =
    mcApp !== "codex"
      ? "仅影响此应用的新连接"
      : group
        ? "桌面端、CLI 和 Orca 助手默认跟随这里的设置"
        : mcScope === "orca"
          ? "只影响使用 Codex 的 Orca 助手，保留单独设置"
          : "独立设置仅影响此来源，其他来源保持不变";
  const peers =
    mc.apps
      .find((a) => a.id === "codex")
      ?.rows.filter(
        (r) => r.shareable && !app.rows.some((v) => v.name === r.name),
      ) || [];
  page.innerHTML = `<div class="mc">
 ${warnings}<div class="mc-head"><div class="row"><span class="mc-app">${logo(target.icon)}</span><div class="grow"><h2>${esc(target.name)}</h2><small>${text}</small></div>
 ${btn("mcp-status", "查看运行实例", "Workflow", "outline")}</div>
 <div class="mc-digest">${[
   ["Network", "已配置", app.rows.length],
   [
     "Zap",
     "按需启动",
     app.rows.filter((r) => mcPolicy(r).mode === "lazy").length,
   ],
   [
     "CircleCheck",
     "已开启",
     app.rows.filter((r) => mcPolicy(r).mode === "on").length,
   ],
   [
     "ShieldOff",
     "已关闭",
     app.rows.filter((r) => mcPolicy(r).mode === "off").length,
   ],
 ]
   .map(([ic, n, num]) => `<div>${i(ic, 16)}${n}<b>${num}</b></div>`)
   .join("")}</div></div>
 <div class="row mc-title"><h2>服务设置</h2><div class="spacer"></div><small>配置变更在下次连接时生效</small></div>
 ${rows.slice(0, mcLimit).map(mcRow).join("") || (app.rows.length ? empty("没有匹配的服务", "clear", "清空搜索") : '<div class="tc-note">该应用的用户配置中还没有 MCP 服务。</div>')}
 ${rows.length > mcLimit ? btn("mcp-more", "再显示 20 项", "ArrowDown", "outline") : ""}
 ${["claude", "opencode", "agy", "gemini", "cursor", "claude-desktop"].includes(app.id) && peers.length && !q ? `<h2 class="mc-addtitle">可从 Codex 接入</h2>${peers.map((r) => `<div class="row mc-row">${i("Terminal")}<span class="grow">${esc(r.title)}</span>${btn("mcp-add", "接入并按需启动", "Plus", "outline", r.key)}</div>`).join("")}` : ""}
 <div class="mc-guide">${i("CircleAlert", 16)}<span>按需模式会保留轻量连接，打开工具列表不会启动实际服务。调用结束后才计时，空闲退出会清空服务的临时状态。旧连接请在当前任务结束后重新连接。</span></div></div>`;
}
async function mcpAct(action, id) {
  if (action === "mcp-status") {
    await go("tasks");
    return taskAct("task-mode", "services");
  }
  if (action === "mcp-reload") return mcpReload();
  if (action === "mcp-more") {
    mcLimit += 20;
    return mcpRender();
  }
  const [key, mode] = id.split("|");
  if (action === "mcp-pick") {
    mcApp = key;
    mcScope = mode;
    mcLimit = 20;
    q = "";
    shell();
    $("#scroll").scrollTop = 0;
    return mcpRender();
  }
  const adding = action === "mcp-add";
  const r = (
    adding ? mc.apps.find((a) => a.id === "codex") : mcCurrent()
  ).rows.find((v) => v.key === key);
  if (!r) return;
  const p = mcPolicy(r);
  const lazy = mode === "lazy" || adding;
  const label = adding
    ? "接入并按需启动"
    : mode === "on" && !r.lazy
      ? "开启"
      : mcNames[mode];
  const opt = lazy
    ? `<label class="row mc-delay">空闲后关闭<select id="mc-delay">${[60, 180, 300, 600, 900, 1800].map((n) => `<option value="${n}" ${n === (p.seconds || 300) ? "selected" : ""}>${n / 60} 分钟</option>`).join("")}</select></label>`
    : "";
  const message =
    mode === "restore"
      ? "移除本服务的所有独立规则，恢复首次修改前的设置。"
      : mode === "inherit"
        ? "取消这项单独设置，跟随上级策略。"
        : lazy || mode === "rescan"
          ? "会使用已配置的本机入口读取工具目录。未保存的服务内状态可能在空闲退出后丢失。"
          : "当前运行中的任务不会被停止。";
  const target = mcTarget().name;
  const scope = mcScope,
    app = mcApp;
  ask(
    label + " · " + r.title,
    `<p>作用范围　<strong>${esc(target)}</strong></p>${opt}<p>${esc(message)}</p>${r.entry ? `<p class="mc-path">${esc(r.entry)}</p>` : ""}<small>保存后在下次连接时生效。</small>`,
    "确认" + (mode === "restore" ? "恢复" : "保存"),
    async () => {
      const data = {
        op: adding ? "add" : "set",
        key,
        version: r.version,
        scope,
        mode: adding ? "lazy" : mode,
        seconds: +($("#mc-delay")?.value || 300),
      };
      if (adding) {
        data.dest = app;
        data.destVersion = mcCurrent().version;
      }
      const resp = await api("mcp", data);
      toast(resp.message);
      await mcpReload();
    },
    mode === "restore" || mode === "off",
  );
}
