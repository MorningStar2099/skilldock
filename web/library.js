"use strict";
let includeAgentSkills = false,
  currentTargets = null,
  uploading = false;
const inLibrary = (s) => includeAgentSkills || s.local;
const pickFolder = () => document.querySelector("#skillFolder").click();
const folderFile = document.querySelector("#skillFolder");
folderFile.addEventListener("change", () => {
  const list = [...folderFile.files];
  folderFile.value = "";
  if (list.length)
    inspectFolder(
      list.map((f) => ({ file: f, path: f.webkitRelativePath })),
    ).catch(fail);
});
async function walkEntry(e, base = "", items = []) {
  const path = base + e.name;
  if (e.isFile) {
    const file = await new Promise((yes, no) => e.file(yes, no));
    items.push({ path, file });
    return items;
  }
  const reader = e.createReader();
  for (;;) {
    const entries = await new Promise((yes, no) => reader.readEntries(yes, no));
    if (!entries.length) break;
    for (const child of entries) await walkEntry(child, path + "/", items);
  }
  return items;
}
let leaveTimer;
document.addEventListener("dragover", (e) => {
  if (![...e.dataTransfer.types].includes("Files")) return;
  e.preventDefault();
  e.dataTransfer.dropEffect = "copy";
  if (tab !== "skills" || document.querySelector("dialog[open]") || uploading)
    return;
  document.body.classList.add("sk-drag");
  clearTimeout(leaveTimer);
  leaveTimer = setTimeout(() => document.body.classList.remove("sk-drag"), 280);
});
document.addEventListener("drop", async (e) => {
  if (![...e.dataTransfer.types].includes("Files")) return;
  e.preventDefault();
  document.body.classList.remove("sk-drag");
  if (tab !== "skills" || document.querySelector("dialog[open]") || uploading)
    return;
  try {
    const dirs = [...e.dataTransfer.items].map((d) => d.webkitGetAsEntry?.());
    if (dirs.length !== 1 || !dirs[0]?.isDirectory)
      throw Error("请一次拖入一个含 SKILL.md 的技能文件夹");
    await inspectFolder(await walkEntry(dirs[0]));
  } catch (e) {
    fail(e);
  }
});
async function inspectFolder(files) {
  const docs = files
    .filter((x) => /(^|\/)skill\.md$/i.test(x.path))
    .sort((a, b) => a.path.split("/").length - b.path.split("/").length);
  if (!docs.length) throw Error("文件夹中没有找到 SKILL.md");
  const parts = docs[0].path.split("/");
  parts.pop();
  const prefix = parts.join("/") + "/";
  if (docs.some((x) => !x.path.startsWith(prefix)))
    throw Error("检测到多个技能，请拖入其中一个技能文件夹");
  const name = parts.at(-1);
  const all = files
    .filter((x) => x.path.startsWith(prefix))
    .map((x) => ({ file: x.file, path: x.path.slice(prefix.length) }));
  const ignored = all.filter((x) =>
    /(^|\/)(\.git|__pycache__|\.venv|\.env(?:\.[^/]*)?)(\/|$)/i.test(x.path),
  );
  const list = all.filter((x) => !ignored.includes(x));
  ask(
    "导入技能文件夹",
    `<div class="planTitle">${i("FolderOpen")}<b>${esc(name)}</b></div><p>复制到本地技能库，保留原文件和目录结构。导入不会执行脚本，也不会自动装到 Agent。</p><small>${list.length} 个文件 · ${size(list.reduce((a, x) => a + x.file.size, 0))}${ignored.length ? " · 忽略 " + ignored.length + " 个环境和缓存文件" : ""}</small><p id="import-progress"></p>`,
    "确认导入",
    async () => {
      uploading = true;
      let ticket;
      try {
        ({ ticket } = await api("skill/import-begin", { name }));
        let count = 0;
        for (const entry of list) {
          $("#import-progress").textContent =
            `正在复制 ${++count} / ${list.length}　${entry.path}`;
          for (
            let offset = 0;
            offset < Math.max(1, entry.file.size);
            offset += 4194304
          ) {
            const res = await fetch(
              "/api/skill/import-part?" +
                new URLSearchParams({ ticket, file: entry.path, offset }),
              {
                method: "POST",
                headers: {
                  "X-Atlas-Token": token,
                  "Content-Type": "application/octet-stream",
                },
                body: entry.file.slice(offset, offset + 4194304),
              },
            );
            if (!res.ok) throw Error((await res.json()).error);
          }
        }
        await api("skill/import-end", { ticket });
        ticket = null;
        await refresh();
        await go("skills", { q: name });
        toast("已导入 " + name + "，可点击装载选择 Agent");
      } finally {
        if (ticket)
          await api("skill/import-cancel", { ticket }).catch(() => {});
        uploading = false;
      }
    },
  );
}
function mountRows() {
  const d = currentTargets,
    needle = $("#targetQ").value.toLowerCase();
  $("#targetList").innerHTML =
    d.targets
      .filter((x) =>
        (x.label + " " + x.agent + " " + x.path).toLowerCase().includes(needle),
      )
      .map((x) => {
        const unload = x.state === "unload";
        const title = {
          load: "装载",
          unload: "卸载",
          restore: "装回",
          protected: "受保护",
        }[x.state];
        return `<div class="row target-row">${logo(x.agent)}<div class="grow"><strong>${esc(x.label)}</strong>${x.verified ? "" : " · 未检测到程序"} <span class="mc-label">${{ load: "未装载", restore: "已暂存", unload: "已装载", protected: "应用管理" }[x.state]}</span><small title="${esc(x.path)}">${esc(x.why || x.path)}</small></div>${x.why ? i("LockKeyhole") : btn("sk-move", title, unload ? "ArchiveRestore" : "Download", unload ? "outline" : "primary", x.key)}</div>`;
      })
      .join("") || "<p>没有匹配的技能目录</p>";
}
async function mountPanel(id) {
  panel.close();
  const box = $("#placements");
  currentTargets = await api("skill/targets", { id });
  const d = currentTargets;
  box.innerHTML = `<div class="row"><h2 class="grow">管理装载 · ${esc(d.name)}</h2>${ib("sk-close", "X", "关闭")}</div><p>卸载仅暂存选中的那份技能，可在这里装回。自带和共享的原件受保护。</p>${d.versions.length > 1 ? `<label>装载来源<select id="mountSource">${d.versions.map((v) => `<option value="${v.key}">${esc(agentName(v.agent) + " · " + v.hash + " · " + v.path)}</option>`).join("")}</select></label>` : ""}<input id="targetQ" placeholder="搜索 Agent、Orca 助手或目录" autocomplete="off"><div id="targetList"></div><small>桌面端与 CLI 共用目录时会同时生效。未列出的 Agent 可通过侧栏「＋」添加其用户 skills 文件夹。</small>`;
  $("#targetQ").oninput = mountRows;
  mountRows();
  if (!box.open) box.showModal();
}
async function skillAct(a, id) {
  if (a === "sk-import") return pickFolder();
  if (a === "sk-target") return mountPanel(id);
  if (a === "sk-close") return $("#placements").close();
  if (a === "sk-board") return openBoard(id);
  if (a === "sk-move") {
    const d = currentTargets,
      x = d.targets.find((z) => z.key === id),
      src = $("#mountSource")?.value || d.versions[0].key;
    const label =
      x.state === "unload" ? "卸载" : x.state === "restore" ? "装回" : "装载";
    ask(
      label + " · " + x.label,
      `<p>${esc(d.name)}</p><p class="mc-path">${esc(x.path)}</p><p>${x.state === "unload" ? "整份技能会移动到 SkillDock 暂存区。其他 Agent 和本地源文件保持原样。" : "只装载你信任的技能。目标有同名文件时不会覆盖。部分 Agent 需要重新打开会话。"}</p>`,
      "确认" + label,
      async () => {
        const res = await api("skill/mount", {
          id: d.id,
          key: x.key,
          op: x.state,
          source: src,
        });
        const q = $("#targetQ").value,
          pos = $("#targetList").scrollTop;
        await refresh();
        await mountPanel(d.id);
        if ($("#mountSource") && currentTargets.versions.some(v=>v.key===src)) $("#mountSource").value=src;
        $("#targetQ").value = q;
        mountRows();
        $("#targetList").scrollTop = pos;
        $("#placements > small").textContent = res.note;
        $("#targetQ").focus();
      },
    );
  }
}
document.addEventListener("change", (e) => {
  if (e.target.id !== "showBuiltin") return;
  includeAgentSkills = e.target.checked;
  counted = null;
  if (!includeAgentSkills) {
    if (["plugin", "builtin", "shared"].includes(fields.origin))
      delete fields.origin;
    if (filter === "on") filter = "all";
  }
  shell();
  render();
});

let scanState={status:"idle"}, scanPath="", scanTick, startingScan=false;
function scanningSkills(){return ["running","indexing","stopping"].includes(scanState.status)}
function scopePanel(){
  queueMicrotask(drawScope);
  return `<section class="scanBox">
  <div class="row"><span class="scanIcon">${i("Search",21)}</span><div class="grow"><h3>扫描本机技能</h3>
    <small>递归查找 SKILL.md，收录到技能库。扫描不会增加写入权限，也不会在启动时重复执行。</small></div>
    ${btn("scope-all","一键扫描整机","HardDrive","primary")}</div>
  <div class="row scanPath"><input id="scanPath" aria-label="指定扫描目录" value="${esc(scanPath)}" placeholder="选择文件夹或粘贴完整路径，包含所有子目录" autocomplete="off">
   ${btn("scope-pick","选择文件夹","FolderOpen","outline")}${btn("scope-here","扫描此区域","Search","outline")}</div>
  <div id="scanLive" role="status"></div></section>`
}
function drawScope(){
  const live=$("#scanLive");
  if(!live)return;
  const s=scanState,active=scanningSkills();
  $$(".scanBox .row >button,#scanPath").forEach(el=>el.disabled=startingScan||active);
  const status={running:"正在扫描",indexing:"正在整理索引",stopping:"正在停止",cancelled:"已停止，原有索引未变",done:"扫描完成",error:"扫描失败"}[s.status];
  live.innerHTML=`<div class="row"><div class="grow">
    ${status?`<strong>${status}</strong>　${s.folders.toLocaleString()} 个目录 · 找到 ${s.found} 份文件${s.status==="done"?" · 新收录 "+s.added+" 份":""}${s.skipped?" · 无法访问 "+s.skipped+" 个目录":""}<small title="${esc(s.current)}">${esc(s.error||s.current||s.roots.join("　"))}</small>`:"整机范围包括本地硬盘和移动盘，跳过系统目录、回收站、链接及无权限的位置。"}
    </div>${s.status==="running"?btn("scope-stop","停止扫描","Square","outline"):s.status==="done"?btn("scope-view","查看技能库","Layers","outline"):""}</div>${active?'<div class="scanLine"></div>':""}`;
}
document.addEventListener("input",e=>{if(e.target.id==="scanPath")scanPath=e.target.value});
document.addEventListener("keydown",e=>{if(e.key==="Enter"&&e.target.id==="scanPath")scopeAction("scope-here").catch(fail)});
async function scopeAction(action){
  if(action==="scope-view")return go("skills");
  if(startingScan)return;
  if(action==="scope-pick"){
    const choice=await api("skill/discover",{op:"pick"});
    if(choice.path){scanPath=choice.path;if($("#scanPath"))$("#scanPath").value=scanPath}
    return;
  }
  const stop=action==="scope-stop";
  if(!stop&&scanningSkills())return;
  if(action==="scope-here"&&!scanPath.trim())throw Error("请先选择文件夹或填写路径");
  startingScan=true;
  clearTimeout(scanTick);
  const command=stop?{op:"stop"}:{op:"start",scope:action==="scope-all"?"all":"folder",path:scanPath};
  try{scanState=await api("skill/discover",command)}
  finally{startingScan=false;drawScope();if(scanningSkills())scanTick=setTimeout(watchScope,450)}
  if(scanState.status==="done")await scopeComplete();
}
async function watchScope(){
  try{
    scanState=await api("skill/discover",{op:"status"});
    drawScope();
    if(scanState.status==="done")await scopeComplete();
  }catch(e){fail(e)}
  if(scanningSkills())scanTick=setTimeout(watchScope,750);
}
async function scopeComplete(){
  lib=await api("skills",null,{compact:1});
  if(["skills","settings","agents"].includes(tab)){shell();render()}
  toast(`扫描完成，找到 ${scanState.found} 份技能文件，新收录 ${scanState.added} 份`);
}
