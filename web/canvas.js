"use strict";
let canvasDoc, boardTimer, boardPoll;
const nodeKinds = {
  input: ["任务表单", "List"],
  ai: ["技能执行", "Sparkles"],
  text: ["文本模板", "CodeXml"],
  review: ["人工审核", "CircleCheck"],
  output: ["保存结果", "FileText"],
};
function graphReq(op, extra = {}, b = canvasDoc) {
  return api("skill/canvas", { op, id: b.id, hash: b.hash, ...extra });
}
async function openBoard(id, explicit = false) {
  const s = lib.skills.find((x) => x.id === id);
  if (!s?.local && !explicit)
    return ask(
      "手动创建运行画布",
      "<p>这是自带或共享技能。画布单独保存在 SkillDock，不修改原技能。</p>",
      "打开画布",
      () => openBoard(id, true),
    );
  panel.close();
  const data = await api("skill/canvas", { id, op: "open", explicit });
  canvasDoc = {
    ...data,
    form: Object.assign(Object.create(null), data.state?.form || {}),
    mode: data.state?.mode || "local",
    zoom: 1,
    x: 0,
    y: 0,
    selected: null,
    link: null,
    dirty: false,
  };
  const root = $("#board");
  root.innerHTML = `<div class="row cb-head">${i("Workflow", 21)}<div class="grow"><strong>运行画布</strong><small>${esc(data.name)}</small></div>
 ${btn("", "环节", "Plus", "outline", "", "添加环节").replace('data-a=""', 'data-cb="add"')}
 <select id="cb-kind" aria-label="新环节类型">${["ai", "text", "review", "output", "input"].map((k) => `<option value="${k}">${nodeKinds[k][0]}</option>`).join("")}</select>
 <button data-cb="fields">${i("SlidersHorizontal")}表单配置</button>
 <button data-cb="save" title="保存画布">${i("Check")}<span id="cb-saved">${data.saved ? "已保存" : "保存"}</span></button>
 <button data-cb="close" title="关闭画布">${i("X")}</button></div>
 <div class="cb-main"><div id="cb-view"><div id="cb-world"></div>
 <div class="cb-guide" id="cb-guide">拖动环节排版 · 点击左右端口连线 · 右键连线删除</div>
 <div class="cb-zoom row"><button data-cb="fit">适应画布</button><button data-cb="minus">−</button><span id="cb-scale"></span><button data-cb="plus">+</button></div>
 </div><section id="cb-inspector"></section></div>
 <div class="row cb-foot"><span id="cb-status" class="grow"></span><button data-cb="form">${i("List")}任务表单</button><select id="cb-mode" aria-label="运行方式"><option value="local">本地工作单</option><option value="codex" ${data.codex ? "" : "disabled"}>Codex CLI 执行</option></select><button class="primary" data-cb="run"></button></div>`;
  root.showModal();
  $("#cb-mode").value = canvasDoc.mode;
  boardWire();
  boardFit();
  boardShow();
  boardMonitor();
}
const boardActive = () =>
  ["running", "review"].includes(canvasDoc?.state?.status);
const boardChanged = () => {
  const b = canvasDoc;
  b.dirty = true;
  b.state = null;
  $("#cb-saved").textContent = "未保存";
  clearTimeout(boardTimer);
  boardTimer = setTimeout(() => boardSave(b).catch(boardError), 850);
};
function boardError(e) {
  if ($("#cb-status")) {
    $("#cb-status").textContent = e.message;
    $("#cb-status").classList.add("warn");
  } else fail(e);
}
async function boardSave(b = canvasDoc) {
  clearTimeout(boardTimer);
  if (!b || boardActive()) return;
  const graph = JSON.stringify(b.graph);
  const saved = (b.saving || Promise.resolve())
    .catch(() => {})
    .then(() => graphReq("save", { graph: JSON.parse(graph) }, b));
  b.saving = saved;
  await saved;
  if (b === canvasDoc && JSON.stringify(b.graph) === graph) {
    b.dirty = false;
    b.saved = true;
    $("#cb-saved").textContent = "已保存";
  }
}
function boardFit() {
  const b = canvasDoc,
    view = $("#cb-view"),
    ns = b.graph.nodes;
  const left = Math.min(...ns.map((n) => n.x)),
    top = Math.min(...ns.map((n) => n.y)),
    w = Math.max(...ns.map((n) => n.x)) + 224 - left,
    h = Math.max(...ns.map((n) => n.y)) + 100 - top;
  b.zoom = Math.max(
    0.15,
    Math.min(1.2, (view.clientWidth - 100) / w, (view.clientHeight - 144) / h),
  );
  b.x = (view.clientWidth - w * b.zoom) / 2 - left * b.zoom;
  b.y = (view.clientHeight - h * b.zoom) / 2 - top * b.zoom;
  boardTransform();
}
function boardTransform() {
  const b = canvasDoc;
  $("#cb-world").style.transform =
    `translate(${b.x}px,${b.y}px) scale(${b.zoom})`;
  $("#cb-scale").textContent = Math.round(b.zoom * 100) + "%";
}
function boardZoom(mult, x, y) {
  const b = canvasDoc,
    view = $("#cb-view");
  x ??= view.clientWidth / 2;
  y ??= view.clientHeight / 2;
  const z = Math.max(0.15, Math.min(2.2, b.zoom * mult));
  b.x = x - ((x - b.x) * z) / b.zoom;
  b.y = y - ((y - b.y) * z) / b.zoom;
  b.zoom = z;
  boardTransform();
}
function boardLines() {
  const b = canvasDoc,
    g = b.graph;
  $("#cb-lines").innerHTML = '<defs><marker id="cb-arrow" markerWidth="9" markerHeight="9" refX="9" refY="4.5" orient="auto" markerUnits="userSpaceOnUse"><path d="M0 0 L9 4.5 L0 9 Z" fill="var(--muted)"/></marker></defs>' + g.edges
    .map(([from, to], ix) => {
      const s = g.nodes.find((n) => n.id === from),
        t = g.nodes.find((n) => n.id === to);
      const x = s.x + 224,
        y = s.y + 50,
        X = t.x - 7,
        Y = t.y + 50;
      const bend = Math.max(28, Math.abs(X - x) / 2);
      const mid = (y + Y) / 2 + (Math.abs(y - Y) < 110 ? 80 : 0);
      const d =
        X - x >= 34
          ? `M ${x} ${y} C ${x + bend} ${y},${X - bend} ${Y},${X} ${Y}`
          : `M ${x} ${y} C ${x + 56} ${y},${x + 50} ${mid},${x + 16} ${mid} H ${X - 16} C ${X - 50} ${mid},${X - 56} ${Y},${X} ${Y}`;
      return `<path d="${d}" marker-end="url(#cb-arrow)" class="cb-line ${b.state?.outputs?.[from] != null ? "passed" : ""}"/><path d="${d}" data-edge="${ix}" class="cb-hit"/>`;
    })
    .join("");
}
function boardDraw() {
  const b = canvasDoc,
    r = b.state;
  $("#cb-world").innerHTML =
    '<svg id="cb-lines" width="1" height="1"></svg>' +
    b.graph.nodes
      .map((n, ix) => {
        const current = r?.current === n.id,
          status =
            r?.outputs?.[n.id] != null
              ? "已完成"
              : current
                ? {
                    running: "运行中",
                    review: "等待审核",
                    error: "失败",
                    stopped: "已停止",
                  }[r.status]
                : "未开始";
        const [name, icon] = nodeKinds[n.type];
        return `<div class="cb-node ${n.type} ${b.selected === n.id ? "selected" : ""} ${current && boardActive() ? "active" : ""}" data-node="${n.id}" style="left:${n.x}px;top:${n.y}px">
 ${n.type !== "input" ? '<button class="cb-port in" data-port="in" title="输入端口"></button>' : ""}
 <div class="row"><span class="cb-symbol">${i(icon, 21)}</span><div class="grow"><strong>${String(ix + 1).padStart(2, "0")}　${esc(n.title)}</strong><small>${name}</small></div></div>
 <div class="row cb-nodefoot"><span class="${status === "已完成" ? "online" : ""}">${i(status === "已完成" ? "CircleCheck" : "CircleDashed", 13)} ${status}</span><div class="spacer"></div>${n.type === "input" ? b.graph.fields.length + " 个字段" : n.type === "review" ? "人工确认" : n.type === "output" ? "Markdown" : n.type === "ai" && b.mode === "local" ? "本地整理" : n.type === "ai" ? "Codex CLI" : "变量替换"}</div>
 ${n.type !== "output" ? '<button class="cb-port out" data-port="out" title="输出端口"></button>' : ""}</div>`;
      })
      .join("");
  boardLines();
  boardTransform();
  $("#cb-guide").textContent = b.link
    ? "点击另一个环节的输入端口，点击空白处取消"
    : boardActive()
      ? "运行期间锁定编辑，可查看各环节结果"
      : "拖动环节排版 · 从右端口连到左端口 · 右键连线删除";
  $("#cb-status").classList.toggle("warn", r?.status === "error");
  $("#cb-status").textContent =
    r?.error ||
    {
      running: "正在运行…",
      review: "请在右侧审核并继续",
      stopped: "已停止",
      done: b.mode === "local" ? "本地工作单已保存" : "运行结果已保存",
    }[r?.status] ||
    b.graph.nodes.length + " 个环节 · " + b.graph.edges.length + " 条连接";
  $("[data-cb=run]").innerHTML = boardActive()
    ? i("Square") + "停止"
    : i("Workflow") + (b.mode === "local" ? "生成工作单" : "运行");
  $("#cb-mode").disabled = boardActive();
  $$("#board .cb-head button:not([data-cb=close]), #cb-kind").forEach(el=>el.disabled=boardActive());
}
function boardShow() {
  const b = canvasDoc,
    r = b.state,
    g = b.graph;
  boardDraw();
  const inspector = $("#cb-inspector"),
    n = g.nodes.find((n) => n.id === b.selected),
    disabled = boardActive() ? "disabled" : "";
  const head = `<div class="row"><h2 class="grow">${n ? "环节设置" : "运行表单"}</h2>${n ? '<button data-cb="form">返回表单</button>' : ""}</div>`;
  if (r?.status === "review" && !n) {
    const current = g.nodes.find((v) => v.id === r.current);
    const prior = g.edges
      .filter((e) => e[1] === r.current)
      .map(([a]) => r.outputs[a])
      .join("\n\n");
    inspector.innerHTML = `<h2>${esc(current.title)}</h2><p>${esc(current.prompt)}</p><textarea id="cb-review" rows="15">${esc(b.review ?? prior)}</textarea><button class="primary" data-cb="approve">确认并继续</button>`;
    $("#cb-review").oninput = (e) => (b.review = e.target.value);
    return;
  }
  const result = n && r?.outputs?.[n.id];
  const outputs = r
    ? Object.keys(r.paths)
        .map(
          (k) =>
            `<div class="cb-result"><strong>${esc(g.nodes.find((z) => z.id === k)?.title)}</strong><pre>${esc(r.outputs[k])}</pre><small>${esc(r.paths[k])}</small><button class="outline" data-cb="folder" data-key="${k}">打开结果目录</button></div>`,
        )
        .join("")
    : "";
  if (n) {
    inspector.innerHTML =
      head +
      `<label>名称<input id="cb-title" maxlength="90" value="${esc(n.title)}" ${disabled}></label>
 ${["input", "output"].includes(n.type) ? `<p>${esc(n.prompt)}</p>` : `<label>${n.type === "text" ? "文本模板" : "环节说明"}<textarea id="cb-prompt" rows="8" maxlength="12000" ${disabled}>${esc(n.prompt)}</textarea></label><small>使用 {{上游}} 或 {{${esc(g.fields[0])}}} 插入上一步结果或表单内容。</small>`}
 <div class="row"><button class="danger" data-cb="delete" ${disabled}>删除环节</button></div>
 ${result != null ? `<h3>环节输出</h3><pre>${esc(result)}</pre>` : ""}`;
    $("#cb-title").oninput = (e) => {
      n.title = e.target.value;
      boardChanged();
      boardDraw();
    };
    if ($("#cb-prompt"))
      $("#cb-prompt").oninput = (e) => {
        n.prompt = e.target.value;
        boardChanged();
        boardDraw();
      };
  } else {
    inspector.innerHTML =
      head +
      `<small>${b.mode === "local" ? "本地整理表单与技能步骤，不调用模型。" : "通过本机 Codex CLI 按技能文档生成文本，可能消耗模型额度。"}</small>
 ${r?.status === "error" ? '<button class="outline" data-cb="retry">从失败环节重试</button>' : ""}
 ${outputs}${g.fields.map((f, j) => `<label>${esc(f)}${j === 0 ? " *" : ""}<textarea rows="${j === 0 ? 4 : 2}" data-form="${j}" placeholder="填写${esc(f)}" ${disabled}>${esc(b.form[f])}</textarea></label>`).join("")}
 <small>表单内容仅用于本次运行。布局与环节配置自动保存。</small>`;
    $$("[data-form]").forEach(
      (el) =>
        (el.oninput = () => {
          b.form[g.fields[+el.dataset.form]] = el.value;
        }),
    );
  }
}
async function boardMonitor() {
  clearTimeout(boardPoll);
  const b = canvasDoc;
  if (!b || b.state?.status !== "running") return;
  boardPoll = setTimeout(async () => {
    if (canvasDoc !== b) return;
    try {
      const next = await graphReq("status", {}, b);
      if (canvasDoc !== b) return;
      if (next.current !== b.state.current || next.status !== b.state.status) {
        b.state = next;
        if (next.status !== "running") b.selected = null;
        boardShow();
      }
      boardMonitor();
    } catch (e) {
      boardError(e);
    }
  }, 500);
}
async function boardRun(op, extra = {}) {
  const b = canvasDoc;
  if (op === "run") {
    await boardSave(b);
    if(b!==canvasDoc || b.dirty)return;
    b.review = null;
  }
  b.state = await graphReq(op, { ...extra, run: b.state?.run }, b);
  if(op==="approve") b.review=null;
  if (b !== canvasDoc) return;
  b.review = null;
  b.selected = null;
  boardShow();
  boardMonitor();
}
async function boardAct(a, el) {
  const b = canvasDoc,
    g = b.graph;
  if (a === "close") {
    if (b.dirty) {
      try { await boardSave(); }
      catch(err) { return ask("画布尚未保存","<p>"+esc(err.message)+"</p><p>取消可继续编辑。直接关闭将丢失未保存的更改。</p>","放弃更改",()=>$("#board").close(),true); }
    }
    $("#board").close();
    return;
  }
  if (a === "form") {
    b.selected = null;
    boardShow();
    return;
  }
  if (a === "fit") return boardFit();
  if (a === "minus" || a === "plus")
    return boardZoom(a === "plus" ? 1.2 : 0.83);
  if (a === "folder")
    return graphReq("reveal-result", { node: el.dataset.key });
  if (a === "approve")
    return boardRun("approve", {
      text: $("#cb-review").value,
      node: b.state.current,
    });
  if (a === "retry") return boardRun("retry");
  if (a === "run" && boardActive()) return boardRun("stop");
  if (boardActive()) return;
  if (a === "save") return boardSave();
  if (a === "run") {
    if (!b.form[g.fields[0]]?.trim()) throw Error("请填写表单的第一项");
    const start = () =>
      boardRun("run", {
        form: Object.fromEntries(g.fields.map((k) => [k, b.form[k] || ""])),
        graph: g,
        mode: b.mode,
        confirmed: b.mode === "codex",
      });
    if (b.mode === "codex")
      return ask(
        "确认通过 Codex 运行",
        `<p>将技能正文、表单内容和上游结果交给本机 Codex CLI 使用的模型，可能消耗额度。工作目录只读，不自动执行技能附带的脚本。</p><small>${esc(b.path)} · ${g.nodes.filter((x) => x.type === "ai").length} 个模型环节</small>`,
        "确认运行",
        start,
      );
    return start();
  }
  if (a === "fields") {
    return ask(
      "表单配置",
      `<p>每行一个字段，第一项必填。</p><textarea id="cb-fields" rows="8">${esc(g.fields.join("\n"))}</textarea>`,
      "应用",
      () => {
        const names = $("#cb-fields")
          .value.split("\n")
          .map((x) => x.trim())
          .filter(Boolean);
        if (
          !names.length ||
          names.length > 20 ||
          names.some((x) => x.length > 80) ||
          new Set(names).size !== names.length
        )
          throw Error("请输入 1 至 20 个不重复的字段名");
        g.fields = names;
        b.selected = null;
        boardChanged();
        boardShow();
      },
    );
  }
  if (a === "add") {
    if (g.nodes.length >= 48) throw Error("已达到 48 个环节");
    const type = $("#cb-kind").value,
      id = "n" + Date.now();
    const x = b.at?.x ?? Math.max(...g.nodes.map((n) => n.x)) + 294,
      y = b.at?.y ?? g.nodes.at(-1).y;
    g.nodes.push({
      id,
      type,
      title: nodeKinds[type][0],
      prompt: type === "text" ? "{{上游}}" : "",
      x,
      y,
    });
    b.selected = id;
    b.at = null;
    boardChanged();
    boardFit();
    boardShow();
  }
  if (a === "delete") {
    if (g.nodes.length === 1) throw Error("请至少保留一个环节");
    g.nodes = g.nodes.filter((n) => n.id !== b.selected);
    g.edges = g.edges.filter((x) => !x.includes(b.selected));
    b.selected = b.link = null;
    boardChanged();
    boardShow();
  }
}

function boardWire() {
  const b = canvasDoc,
    root = $("#board"),
    view = $("#cb-view"),
    g = b.graph;
  root.oncancel = (e) => {
    e.preventDefault();
    boardAct("close").catch(boardError);
  };
  root.onclose = () => {
    if(canvasDoc!==b)return;
    clearTimeout(boardPoll);
    clearTimeout(boardTimer);
    canvasDoc = null;
    root.innerHTML = "";
  };
  $("#cb-mode").onchange = (e) => {
    b.mode = e.target.value;
    b.state = null;
    boardShow();
  };
  root.onclick = (e) => {
    const el = e.target.closest("[data-cb]");
    if (el) boardAct(el.dataset.cb, el).catch(boardError);
  };
  view.oncontextmenu = (e) => {
    e.preventDefault();
    if (boardActive()) return;
    if (e.target.hasAttribute("data-edge")) {
      g.edges.splice(+e.target.dataset.edge, 1);
      boardChanged();
      boardShow();
    } else if (!e.target.closest(".cb-node,.cb-zoom")) {
      const box = view.getBoundingClientRect();
      b.at = {
        x: (e.clientX - box.left - b.x) / b.zoom,
        y: (e.clientY - box.top - b.y) / b.zoom,
      };
      boardAct("add").catch(boardError);
    }
  };
  view.onwheel = (e) => {
    e.preventDefault();
    const rect = view.getBoundingClientRect();
    boardZoom(
      e.deltaY < 0 ? 1.1 : 0.91,
      e.clientX - rect.left,
      e.clientY - rect.top,
    );
  };
  let drag = null;
  view.onpointerdown = (e) => {
    if (e.button !== 0 || e.target.closest(".cb-zoom")) return;
    const el = e.target.closest(".cb-node"),
      n = el && g.nodes.find((n) => n.id === el.dataset.node);
    if (e.target.dataset.port && !boardActive()) {
      const port = e.target.dataset.port;
      if (port === "out") {
        b.link = n.id;
        boardDraw();
        return;
      }
      if (b.link && n.id !== b.link) {
        const seen = new Set([n.id]);
        for (let z = 0; z < g.nodes.length; z++)
          for (const [i, j] of g.edges) if (seen.has(i)) seen.add(j);
        if (seen.has(b.link)) {
          b.link = null;
          boardError(Error("无法创建循环连线"));
          return;
        }
        if (!g.edges.some(([i, j]) => i === b.link && j === n.id)) {
          g.edges.push([b.link, n.id]);
          boardChanged();
        }
      }
      b.link = null;
      boardShow();
      return;
    }
    b.link = null;
    drag = {
      el,
      n,
      px: e.clientX,
      py: e.clientY,
      x: n ? n.x : b.x,
      y: n ? n.y : b.y,
      moved: false,
    };
    view.setPointerCapture(e.pointerId);
  };
  view.onpointermove = (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.px,
      dy = e.clientY - drag.py;
    if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 4) return;
    drag.moved = true;
    if (!drag.n) {
      b.x = drag.x + dx;
      b.y = drag.y + dy;
      boardTransform();
    } else if (!boardActive()) {
      drag.n.x = Math.round(drag.x + dx / b.zoom);
      drag.n.y = Math.round(drag.y + dy / b.zoom);
      drag.el.style.left = drag.n.x + "px";
      drag.el.style.top = drag.n.y + "px";
      boardLines();
    }
  };
  view.onpointerup = (e) => {
    if (!drag) return;
    if (!drag.moved) {
      b.selected = drag.n?.id || null;
      boardShow();
    } else if (drag.n && !boardActive()) {
      boardChanged();
      boardDraw();
    }
    drag = null;
  };
  view.onpointercancel = () => {
    drag = null;
  };
}
