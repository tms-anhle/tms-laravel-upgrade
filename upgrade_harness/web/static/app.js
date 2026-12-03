/* TMS Upgrade Agent — Web UI. JS thuần, không build. Mọi dữ liệu động đều qua esc(). */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const main = $("#main");
let handlers = {};
let routeId = 0;
let doctor = null;
const UI_API_VERSION = 5;

async function api(path, { method = "GET", body } = {}) {
  const opts = { method, headers: {} };
  if (method !== "GET") opts.headers["X-TMS"] = "1";
  if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  const r = await fetch(path, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}
const post = (path, body = {}) => api(path, { method: "POST", body });

function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (err ? " err" : "");
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), err ? 8000 : 3500);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const alive = (id) => id === routeId;
const P = (name) => `#/p/${encodeURIComponent(name)}`;

/* ------------------------------------------------------------------ từ ngữ */
const STEPS = [
  { k: "setup", t: "Dự án", d: "Chọn repo cần nâng cấp" },
  { k: "survey", t: "Khảo sát", d: "Xem hiện trạng, package nào phải đổi" },
  { k: "safety", t: "Test đối chiếu", d: "Ghi lại hành vi bản gốc để so sánh" },
  { k: "plan", t: "Kế hoạch", d: "Chia việc nâng cấp thành các chặng" },
  { k: "run", t: "Nâng cấp", d: "Chạy tự động, agent sửa lỗi" },
  { k: "report", t: "Báo cáo", d: "Tổng hợp kết quả gửi khách" },
];
const GATES = {
  boot: ["Khởi động app", "App chạy lên được — không lỗi cấu hình hay package."],
  characterization: ["So với bản gốc", "Từng trang, từng luồng nghiệp vụ cho kết quả giống hệt kết quả mẫu của bản gốc."],
  lint: ["Cú pháp PHP", "Không có file PHP nào lỗi cú pháp."],
  deprecations: ["Hàm sắp bị bỏ", "Code app không dùng hàm/hằng số mà PHP hoặc Laravel đã đánh dấu sắp bỏ."],
  compile: ["Cache route/view", "Lệnh cache route và view chạy được (cần khi chạy production)."],
  smoke: ["Mở thử trên server thật", "Khởi động server thật, đăng nhập và mở các trang chính — đều phải trả về 200."],
  audit: ["Bảo mật package", "Không còn package nào có lỗ hổng bảo mật đã công bố."],
};
const GATE_RISK = {
  boot: ["cao", "App có thể không khởi động được trên production. Gần như không nên bỏ qua."],
  characterization: ["cao", "Một số trang/luồng cho kết quả KHÁC bản gốc — có thể đổi nghiệp vụ. Phải kiểm thử tay các chỗ khác biệt trước khi triển khai."],
  lint: ["cao", "Có file PHP lỗi cú pháp — trang/chức năng dùng file đó sẽ lỗi 500."],
  deprecations: ["thấp", "Code dùng hàm/hằng số sắp bị bỏ: vẫn chạy ở phiên bản này, sẽ hỏng khi nâng tiếp. Nên ghi việc cần làm sau."],
  compile: ["trung bình", "Không cache được route/view: production chạy chậm hơn, hoặc lỗi nếu quy trình deploy có chạy route:cache / view:cache."],
  smoke: ["cao", "Một số trang lỗi khi chạy trên server thật (đăng nhập hoặc trang chính trả mã khác 200)."],
  audit: ["trung bình", "Còn package có lỗ hổng bảo mật đã công bố. Cần theo dõi và cập nhật khi có bản vá."],
};
const RISK_BADGE = { "thấp": "b-ok", "trung bình": "b-maj", "cao": "b-bad" };

const HOPSTATE = { passed: "Xong (tự động)", fixed_by_agent: "Xong (agent đã sửa)", needs_human: "Cần bạn xử lý", needs_agent: "Có lỗi, chưa dùng agent",
  running: "Đang chạy", error: "Lỗi", stopped: "Đã dừng", pending: "Đang chạy", skipped_insecure: "Bỏ qua — bản này có lỗ hổng chưa vá" };
const STEPLBL = { setup: "chuẩn bị", deterministic: "cập nhật package + Rector", gates: "chạy các bước kiểm tra", agent: "agent đang sửa lỗi",
  verify: "kiểm tra lại sau khi agent sửa", build: "chuẩn bị môi trường", done: "xong" };
const RUNSTATE = { running: ["b-run", "Đang chạy"], starting: ["b-run", "Đang khởi động"], done: ["b-ok", "Hoàn tất"],
  needs_human: ["b-maj", "Cần bạn xử lý"], needs_agent: ["b-maj", "Có lỗi — chưa dùng agent"], stopped: ["b-gray", "Đã dừng"], error: ["b-bad", "Lỗi"] };
const badge = (m, s) => { const x = m[s] || ["b-gray", s || "?"]; return `<span class="badge ${x[0]}">${esc(x[1])}</span>`; };

/* ------------------------------------------------------------------ markdown tối giản */
function md(src) {
  const lines = String(src || "").replace(/\r\n/g, "\n").split("\n");
  const out = [];
  const inline = (s) => esc(s)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (/^```/.test(l)) {
      const buf = []; i++;
      while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]);
      i++; out.push(`<pre><code>${esc(buf.join("\n"))}</code></pre>`); continue;
    }
    if (/^<\/?details|^<summary/.test(l)) { i++; continue; }
    const h = l.match(/^(#{1,4})\s+(.*)/);
    if (h) { out.push(`<h${h[1].length}>${inline(h[2])}</h${h[1].length}>`); i++; continue; }
    if (/^\|/.test(l)) {
      const rows = [];
      while (i < lines.length && /^\|/.test(lines[i])) rows.push(lines[i++]);
      const cells = (r) => r.replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      const body = rows.filter((r) => !/^\|\s*:?-{2,}/.test(r));
      out.push("<div class='tablebox'><table>" + body.map((r, k) =>
        "<tr>" + cells(r).map((c) => k === 0 ? `<th>${inline(c)}</th>` : `<td>${inline(c)}</td>`).join("") + "</tr>").join("") + "</table></div>");
      continue;
    }
    if (/^\s*[-*]\s+/.test(l) || /^\s*\d+[.)]\s+/.test(l)) {
      const ordered = /^\s*\d/.test(l); const items = [];
      while (i < lines.length && (/^\s*[-*]\s+/.test(lines[i]) || /^\s*\d+[.)]\s+/.test(lines[i]))) items.push(lines[i++].replace(/^\s*([-*]|\d+[.)])\s+/, ""));
      out.push(`<${ordered ? "ol" : "ul"}>${items.map((x) => `<li>${inline(x)}</li>`).join("")}</${ordered ? "ol" : "ul"}>`);
      continue;
    }
    if (!l.trim()) { i++; continue; }
    const para = [];
    while (i < lines.length && lines[i].trim() && !/^(#|\||```|\s*[-*]\s|\s*\d+[.)]\s)/.test(lines[i])) para.push(lines[i++]);
    out.push(`<p>${inline(para.join(" "))}</p>`);
  }
  return out.join("\n");
}

/* ------------------------------------------------------------------ trạng thái các bước (sidebar, banner, checklist) */
const WAIT_ERR = /không có ở ref|không tồn tại trong|chạy bước lưới an toàn/;

function needPhpQuestion(p) {
  const data = (p.survey || {}).data || {}, det = p.detect || {};
  const floor = data.php_floor || det.php_floor, declared = data.php_declared || det.php_declared;
  if (!floor || !declared || (p.decisions || {}).php_production) return null;
  const minDeclared = Math.min(...[...String(declared).matchAll(/(\d+)\.(\d+)/g)].map((m) => +m[1] * 100 + +m[2]));
  const floorNum = +floor.split(".")[0] * 100 + +floor.split(".")[1];
  return minDeclared < floorNum ? { floor, declared } : null;
}

function safetyTasks(d) {
  const p = d.project, sn = p.safety_net || {}, g = d.git || {}, gold = sn.golden;
  const bugs = sn.bugs || [], ack = sn.bug_ack || {};
  const t1 = !!g.tests_exist;
  const t2 = !!(gold && gold.ok);
  const t3 = t1 && bugs.every((b) => ack[b.id]);
  const t4 = !!(g.start_has_tests && !g.char_dirty_count);
  const skipped = sn.skipped || null;
  return { t1, t2, t3, t4, done: !!skipped || (t1 && t2 && t3 && t4), skipped, bugs, ack, gold, g };
}

function planTasks(d) {
  const plan = d.plan, v = plan.validation || { errors: [], warnings: [] };
  const waiting = v.errors.filter((e) => WAIT_ERR.test(e));
  const hard = v.errors.filter((e) => !WAIT_ERR.test(e));
  return { t1: plan.exists, t2: plan.exists && !v.errors.length, t3: plan.exists && !v.errors.length && plan.approved, hard, waiting, v };
}

function stages(d) {
  const p = d.project, st = {};
  const q = needPhpQuestion(p);
  st.setup = { state: "done" };
  st.survey = !p.survey ? { state: "todo", next: "Chạy khảo sát" } : q ? { state: "todo", next: "Trả lời câu hỏi về PHP production" } : { state: "done" };
  const s = safetyTasks(d);
  st.safety = s.skipped ? { state: "done", skipped: true } : s.done ? { state: "done" } : { state: "todo",
    next: !s.t1 ? "Cho agent viết test đối chiếu" : !s.t2 ? (s.g.head_has_tests ? "Kiểm tra lại kết quả mẫu đang có" : "Chụp kết quả mẫu từ bản gốc") : !s.t3 ? "Xác nhận các lỗi sẵn có" : "Lưu test vào git và tạo tag" };
  const pl = planTasks(d);
  st.plan = pl.t3 ? { state: "done" } : { state: "todo",
    next: !pl.t1 ? "Cho agent soạn kế hoạch" : pl.hard.length ? "Sửa lỗi trong kế hoạch" : pl.waiting.length ? "Hoàn thành bước Test đối chiếu" : "Duyệt kế hoạch" };
  const last = d.runs[0];
  st.run = !last ? { state: "todo", next: "Bắt đầu nâng cấp" } : last.state === "done" ? { state: "done" }
    : ["running", "starting"].includes(last.state) ? { state: "todo", next: "Theo dõi lần chạy đang diễn ra", href: `${P(p.name)}/run/${last.run_id}` }
    : { state: "todo", next: "Xử lý lần chạy đang dừng", href: `${P(p.name)}/run/${last.run_id}` };
  const doneRun = d.runs.find((r) => r.state === "done");
  st.report = doneRun && (doneRun.customer_reports || []).length ? { state: "done" } : { state: "todo", next: "Cho agent soạn báo cáo cho khách" };
  const order = ["survey", "safety", "plan", "run", "report"];
  return { st, nextKey: order.find((k) => st[k].state !== "done") };
}

/* ------------------------------------------------------------------ khung trang */
function renderSteps(name, active, d) {
  const nav = $("#steps");
  if (!name) { nav.hidden = true; $("#project-chip").hidden = true; return; }
  const { st, nextKey } = stages(d);
  nav.hidden = false;
  nav.innerHTML = `<a href="#/" class="back">← Tất cả dự án</a>` + STEPS.map((s, i) => {
    const done = (st[s.k] || {}).state === "done", skipped = (st[s.k] || {}).skipped;
    const cls = skipped ? "skip" : done ? "done" : s.k === nextKey ? "cur" : "";
    return `<a href="${P(name)}/${s.k}" class="${s.k === active ? "active" : ""}"><span class="n ${cls}">${skipped ? "–" : done ? "✓" : i}</span>
      <span class="lbl"><b>${esc(s.t)}</b><small>${esc(skipped ? "⚠ Đã bỏ qua" : s.k === nextKey ? "▶ " + (st[s.k].next || "") : s.d)}</small></span></a>`;
  }).join("");
  const chip = $("#project-chip");
  chip.hidden = false;
  chip.textContent = `${name} · ${d.project.repo || ""}`;
}

function nextBanner(name, d, current) {
  const { st, nextKey } = stages(d);
  if (!nextKey) return `<div class="next done"><b>Đã xong tất cả các bước.</b><span>Báo cáo cho khách nằm ở bước Báo cáo.</span></div>`;
  const step = STEPS.find((s) => s.k === nextKey);
  const href = st[nextKey].href || `${P(name)}/${nextKey}`;
  const here = nextKey === current && !st[nextKey].href;
  return `<div class="next"><span class="lab">Việc tiếp theo</span><span><b>${esc(step.t)}:</b> ${esc(st[nextKey].next || "")}</span>
    ${here ? `<span class="muted" style="font-size:13px">làm ngay bên dưới ↓</span>` : `<a class="btn primary sm" href="${href}">Đi tới →</a>`}</div>`;
}

/* Danh sách việc của một bước. Mục chưa xong đầu tiên = việc đang làm (mở rộng, có nút). */
function checklist(items) {
  const cur = items.findIndex((x) => !x.done);
  return `<ol class="checklist">${items.map((x, i) => {
    const cls = x.done ? "done" : i === cur ? "cur" : "todo";
    const showBody = (i === cur || x.always) && x.body;
    return `<li class="ck ${cls}"><span class="num">${x.done ? "✓" : i + 1}</span><div class="ckb">
      <div class="ckt">${x.title}${x.done ? ' <span class="badge b-ok">xong</span>' : i === cur ? ' <span class="badge b-run">làm bước này</span>' : ""}</div>
      ${x.desc && !x.done ? `<div class="ckd">${x.desc}</div>` : ""}${showBody ? `<div class="ckbody">${x.body}</div>` : ""}
      ${x.done && x.doneBody ? `<div class="ckbody">${x.doneBody}</div>` : ""}</div></li>`;
  }).join("")}</ol>`;
}

async function loadEnv() {
  try {
    doctor = await api("/api/doctor");
    if ((doctor.ui_api_version || 1) < UI_API_VERSION) {
      const w = document.createElement("div");
      w.className = "callout bad"; w.style.margin = "12px 24px 0";
      w.innerHTML = `<div class="txt"><b class="t">Server UI đang chạy bản cũ</b><span>Giao diện đã cập nhật nhưng server chưa khởi động lại, nên một số bước sẽ hiển thị sai (vd không nhận ra test đã viết xong).
        Ở terminal đang chạy UI: nhấn Ctrl+C rồi chạy lại <code>tms-upgrade ui --open</code>.</span></div>`;
      document.querySelector(".topbar").after(w);
    }
    $("#env").innerHTML =
      `<span title="Agent dùng tài khoản Claude Code của terminal đã mở UI"><span class="dot ${doctor.claude_cli ? "ok" : "bad"}"></span>Claude Code: ${doctor.claude_cli ? "sẵn sàng" : "không thấy"}</span>` +
      `<span title="Mọi lệnh PHP/composer đều chạy trong Docker"><span class="dot ${doctor.docker_running ? "ok" : "bad"}"></span>Docker: ${doctor.docker_running ? "đang chạy" : "chưa bật"}</span>`;
  } catch (e) { $("#env").textContent = "Không kết nối được server"; }
}

/* ------------------------------------------------------------------ job nền */
async function followJob(jobId, rid, onDone) {
  while (alive(rid)) {
    let j;
    try { j = await api(`/api/jobs/${encodeURIComponent(jobId)}`); } catch (e) { toast(e.message, true); return; }
    const box = document.getElementById("job");
    if (!box) return;
    const running = j.state === "running";
    box.innerHTML = `<section class="panel job">
      <div class="head" style="align-items:center"><h2>${esc(j.title)} ${running ? '<span class="badge b-run">đang chạy</span>' : j.state === "done" ? '<span class="badge b-ok">xong</span>' : '<span class="badge b-bad">không thành công</span>'}</h2>
      <div class="actions"><span class="muted" style="font-size:13px">${j.turns ? esc(j.turns) + " lượt agent" : ""} ${j.cost_usd ? "· ~$" + esc(j.cost_usd) + " quy đổi" : ""}</span>
      ${running ? `<button class="btn danger sm" data-act="cancelJob" data-id="${esc(jobId)}">Huỷ</button>` : `<button class="btn sm" data-act="closeJob">Đóng</button>`}</div></div>
      ${running ? `<div class="muted" style="font-size:13px">Có thể chuyển trang khác — việc vẫn chạy, quay lại sẽ thấy tiếp.</div>` : ""}
      ${j.error ? `<div class="callout bad"><div class="txt"><b class="t">Không thành công</b>${esc(j.error)}</div></div>` : ""}
      <pre class="term">${esc(j.log || "…")}</pre></section>`;
    const t = box.querySelector(".term"); if (t) t.scrollTop = t.scrollHeight;
    if (!running) { if (j.state === "done" && onDone) onDone(j); return; }
    await sleep(1500);
  }
}
async function startJob(path, body, rid, onDone) {
  try {
    await post(path, body || {});
    if (!alive(rid)) return;
    await route();          // vẽ lại: nút của job đang chạy bị khoá + vòng xoay, khung log tự theo dõi job
    setTimeout(() => document.getElementById("job")?.scrollIntoView({ behavior: "smooth", block: "nearest" }), 300);
  } catch (e) { toast(e.message, true); }
}
function resumeRunningJob(d, kinds, rid, onDone) {
  const j = (d.jobs || []).find((x) => kinds.includes(x.kind) && x.state === "running");
  if (j) followJob(j.id, rid, onDone);
}
const runningJob = (d, kinds) => (d.jobs || []).some((x) => kinds.includes(x.kind) && x.state === "running");

const openHandlers = {
  open: (b) => post("/api/open", { path: b.dataset.path }).catch((e) => toast(e.message, true)),
  openCode: (b) => post("/api/open", { path: b.dataset.path, app: "vscode" }).catch((e) => toast(e.message, true)),
};

/* ------------------------------------------------------------------ chọn thư mục */
function folderPicker(onPick) {
  const ov = document.createElement("div");
  ov.className = "modal";
  ov.innerHTML = `<div class="dialog" role="dialog" aria-modal="true" aria-label="Chọn thư mục"><div class="head" style="align-items:center"><h2>Chọn thư mục dự án</h2>
    <button class="btn sm" data-x="close">Đóng</button></div><div id="fb"></div></div>`;
  document.body.appendChild(ov);
  const close = () => ov.remove();
  const load = async (path) => {
    const fb = ov.querySelector("#fb");
    try {
      const r = await post("/api/fs/list", { path });
      const crumbs = r.path.split("/").filter(Boolean);
      fb.innerHTML = `<div class="crumbs"><button class="link" data-p="/">/</button>${crumbs.map((c, i) => `<button class="link" data-p="/${esc(crumbs.slice(0, i + 1).join("/"))}">${esc(c)}</button>`).join("<span>/</span>")}</div>
        ${r.here ? `<div class="callout ok"><div class="txt"><b>Đây là dự án Laravel</b>${r.here.laravel ? "Laravel " + esc(r.here.laravel) : ""}</div><button class="btn primary" data-pick="${esc(r.path)}">Chọn thư mục này</button></div>` : ""}
        <div class="fblist">${r.parent ? `<button class="fbi" data-p="${esc(r.parent)}">↩ Lên một cấp</button>` : ""}
        ${r.dirs.map((x) => `<button class="fbi ${x.laravel ? "lar" : ""}" data-p="${esc(x.path)}">📁 ${esc(x.name)} ${x.laravel ? `<span class="badge b-ok">Laravel ${esc(x.laravel.laravel || "")}</span>` : ""}</button>`).join("") || '<div class="muted" style="padding:10px">Không có thư mục con</div>'}</div>
        <div class="actions" style="justify-content:space-between"><span class="muted mono" style="font-size:12px">${esc(r.path)}</span><button class="btn" data-pick="${esc(r.path)}">Chọn thư mục đang mở</button></div>`;
    } catch (e) { toast(e.message, true); }
  };
  ov.addEventListener("click", (e) => {
    if (e.target === ov || e.target.closest("[data-x=close]")) return close();
    const pk = e.target.closest("[data-pick]"); if (pk) { close(); return onPick(pk.dataset.pick); }
    const b = e.target.closest("[data-p]"); if (b) load(b.dataset.p);
  });
  load("~");
}

/* ------------------------------------------------------------------ trang: danh sách dự án */
async function pageProjects(rid) {
  renderSteps(null);
  const d = await api("/api/projects");
  if (!alive(rid)) return;
  main.innerHTML = `<div class="head"><div><h1>Dự án nâng cấp</h1><div class="sub">Mỗi dự án đi qua 5 bước: <b>khảo sát → test đối chiếu → kế hoạch → nâng cấp → báo cáo</b>. Trang của từng bước luôn ghi rõ việc cần làm tiếp theo.
    Dữ liệu dùng chung với plugin <span class="mono">/tms-upgrade:*</span> trong Claude Code.</div></div>
    <div class="actions"><a class="btn primary" href="#/new">+ Thêm dự án</a></div></div>
    ${d.projects.length ? `<div class="cards">${d.projects.map((p) => `<a class="card" href="${P(p.name)}/setup">
      <div style="display:flex;justify-content:space-between;gap:8px"><b class="mono">${esc(p.name)}</b>${p.last_run ? badge(RUNSTATE, p.last_run.state) : ""}</div>
      <div class="muted mono" style="font-size:12px;overflow-wrap:anywhere">${esc(p.repo || "")}</div>
      <div style="font-size:13px">${p.last_run ? "Lần nâng cấp gần nhất: " + esc((p.last_run.updated || "").replace("T", " ")) : p.has_plan ? "Đã có kế hoạch" : "Mới tạo"}</div>
      <span class="btn sm" style="align-self:flex-start;margin-top:4px">Mở dự án →</span></a>`).join("")}</div>`
      : `<div class="panel empty"><p><b>Chưa có dự án nào.</b></p><p>Bắt đầu bằng cách chọn thư mục repo Laravel cần nâng cấp.</p><a class="btn primary" href="#/new">+ Thêm dự án đầu tiên</a></div>`}`;
}

/* ------------------------------------------------------------------ trang: thêm dự án */
async function pageNew(rid) {
  renderSteps(null);
  let det = null, scanItems = null, filter = "", sTimer = null;
  const choose = async (path) => {
    if (!path) return toast("Chưa chọn thư mục", true);
    try { det = await post("/api/detect", { repo: path }); draw(); setTimeout(() => $("#info")?.scrollIntoView({ behavior: "smooth" }), 100); }
    catch (e) { toast(e.message, true); }
  };
  const draw = () => {
    const shown = (scanItems || []).filter((x) => !filter || x.path.toLowerCase().includes(filter.toLowerCase()));
    main.innerHTML = `<div class="head"><div><h1>Thêm dự án</h1><div class="sub">Chọn thư mục repo Laravel trên máy. Harness không sửa repo khi nâng cấp — mọi thay đổi làm trên một bản sao riêng.</div></div></div>
      <section class="panel"><h2>1. Chọn thư mục repo</h2>
        <div class="actions"><button class="btn primary" data-act="native"><span aria-hidden="true">📂</span><span> Chọn thư mục trên máy…</span></button><button class="btn" data-act="browse">Duyệt thư mục ngay trong trang</button></div>
        <div class="pathbox"><label class="f"><span>Hoặc gõ đường dẫn — gợi ý hiện ra khi gõ (vd <code>~/Documents/</code>), nhấn Enter để chọn</span>
          <input id="repo" type="text" class="mono" autocomplete="off" placeholder="~/Documents/Projects/ten-du-an" value="${esc(det ? det.repo : "")}"></label>
          <div id="sugg" class="sugg" hidden></div></div>
        <div class="sub-panel"><div class="lbl-sm">Dự án Laravel tìm thấy trên máy ${scanItems ? `(${scanItems.length})` : ""}</div>
          ${scanItems === null ? `<div class="muted" style="padding:8px 0;font-size:13px">Đang tìm trong Documents, Projects, Code, Sites…</div>` : `
          <input id="flt" type="text" placeholder="Lọc theo tên hoặc đường dẫn…" value="${esc(filter)}" style="margin:6px 0">
          <div class="fblist" style="max-height:240px">${shown.map((x) => `<button class="fbi lar ${det && det.repo === x.path ? "sel" : ""}" data-path="${esc(x.path)}"><b>${esc(x.name)}</b> <span class="muted mono" style="font-size:12px">${esc(x.path)}</span> ${x.laravel ? `<span class="badge b-ok">Laravel ${esc(x.laravel)}</span>` : ""}</button>`).join("") || '<div class="muted" style="padding:10px">Không tìm thấy — dùng nút chọn thư mục ở trên.</div>'}</div>`}
        </div></section>
      ${det ? `<div class="row" id="info"><div class="wide" style="display:flex;flex-direction:column;gap:16px">
        <section class="panel"><h2>2. Thông tin dự án</h2><div class="grid g2">
          <label class="f">Tên dự án <span class="hint">Dùng đặt tên thư mục lưu kết quả. Chữ thường, không dấu cách.</span>
            <input id="name" type="text" class="mono" value="${esc(det.repo.split("/").pop().toLowerCase().replace(/[^a-z0-9_-]+/g, "-").slice(0, 40))}"></label>
          <label class="f">Bắt đầu từ branch/tag <span class="hint">Thường là branch đang chạy production. Bước Test đối chiếu sẽ tạo tag làm mốc.</span>
            <select id="start_ref">${det.refs.map((r) => `<option ${r === det.head ? "selected" : ""}>${esc(r)}</option>`).join("")}</select></label>
          <label class="f">Nâng lên Laravel<select id="tl"><option>11</option><option>12</option><option selected>13</option></select></label>
          <label class="f">Nâng lên PHP<select id="tp"><option>8.2</option><option>8.3</option><option>8.4</option><option selected>8.5</option></select></label></div></section>
        <section class="panel"><h2>3. Kiểm thử và giới hạn agent <span class="muted" style="font-weight:400">— có thể để mặc định</span></h2><div class="grid g2">
          <label class="f">Email đăng nhập để mở thử các trang <span class="hint">Tài khoản có trong seeder. Để trống: agent tự tìm trong database/seeders.</span><input id="se" type="text" placeholder="admin@example.com"></label>
          <label class="f">Mật khẩu <span class="hint">Chỉ lưu trên máy này.</span><input id="sp" type="password"></label>
          <label class="f">Hạn mức agent mỗi chặng (USD quy đổi) <span class="hint">Chặn agent chạy quá đà. Trừ vào hạn mức gói Claude, không phải tiền thật.</span><input id="mc" type="number" value="5" min="0.5" step="0.5"></label>
          <label class="f">Số lượt agent tối đa mỗi chặng <span class="hint">Mỗi lượt là một lần agent đọc/sửa/chạy lệnh.</span><input id="ms" type="number" value="40" min="5"></label></div></section></div>
        <aside style="display:flex;flex-direction:column;gap:16px;max-width:420px">
          <section class="panel"><h2>Đọc được từ repo</h2>
            ${[["Laravel hiện tại", det.laravel], ["PHP tối thiểu (theo composer.lock)", det.php_floor], ["PHP khai báo (composer.json)", det.php_declared], ["Database", det.db_driver], ["Branch đang mở", det.head]]
              .map(([k, v]) => `<div class="kv"><span>${esc(k)}</span><span>${esc(v ?? "?")}</span></div>`).join("")}</section>
          <section class="panel checks"><h2>Kiểm tra nhanh</h2>${det.checks.map((c) => `<div class="c"><b style="color:${c.ok ? "var(--ok)" : c.warn ? "var(--warn-ink)" : "var(--bad)"}">${c.ok ? "✓" : c.warn ? "!" : "✗"}</b><span>${esc(c.text)}</span></div>`).join("")}</section>
          <button class="btn primary big" data-act="create" ${det.laravel ? "" : "disabled"}>Tạo dự án và khảo sát →</button>
          ${det.laravel ? "" : `<div class="callout bad">Thư mục này không phải dự án Laravel (thiếu composer.lock hoặc laravel/framework).</div>`}</aside></div>` : ""}`;
    bindPathInput();
    const flt = $("#flt");
    if (flt) flt.addEventListener("input", () => { filter = flt.value; const pos = flt.selectionStart; draw(); const f2 = $("#flt"); f2.focus(); f2.setSelectionRange(pos, pos); });
  };
  function bindPathInput() {
    const inp = $("#repo"), box = $("#sugg");
    inp.addEventListener("input", () => {
      clearTimeout(sTimer);
      sTimer = setTimeout(async () => {
        const q = inp.value.trim();
        if (!q) { box.hidden = true; return; }
        const r = await post("/api/fs/suggest", { q }).catch(() => ({ items: [] }));
        box.innerHTML = r.items.map((x) => `<button class="si" data-sug="${esc(x.path)}" data-lar="${x.laravel ? 1 : 0}"><span class="mono">${esc(x.path)}</span> ${x.laravel ? `<span class="badge b-ok">Laravel ${esc(x.laravel.laravel || "")}</span>` : '<span class="muted" style="font-size:12px">mở thư mục ›</span>'}</button>`).join("");
        box.hidden = !r.items.length;
      }, 180);
    });
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); box.hidden = true; choose(inp.value.trim()); } });
    box.addEventListener("click", (e) => {
      const b = e.target.closest("[data-sug]"); if (!b) return;
      e.stopPropagation();
      if (b.dataset.lar === "1") { box.hidden = true; return choose(b.dataset.sug); }
      inp.value = b.dataset.sug + "/"; inp.dispatchEvent(new Event("input")); inp.focus();
    });
  }
  handlers = {
    native: async (b) => {
      b.lastChild.textContent = " Đang chờ bạn chọn thư mục (hộp thoại có thể nằm sau cửa sổ trình duyệt)…";
      try {
        const r = await post("/api/fs/pick");
        if (!r.supported) { toast("Máy này không có hộp thoại chọn thư mục — dùng Duyệt thư mục"); folderPicker(choose); }
        else if (r.path) await choose(r.path);
      } catch (e) { toast(e.message, true); }
      const b2 = main.querySelector("[data-act=native]"); if (b2) b2.lastChild.textContent = " Chọn thư mục trên máy…";
    },
    browse: () => folderPicker(choose),
    pickScan: (b) => choose(b.dataset.path),
    create: async () => {
      const body = { repo: det.repo, name: $("#name").value.trim(), start_ref: $("#start_ref").value, target_laravel: +$("#tl").value, target_php: $("#tp").value,
        max_cost: +$("#mc").value, max_steps: +$("#ms").value };
      if ($("#se").value.trim()) body.smoke_login = { email: $("#se").value.trim(), password: $("#sp").value };
      try { const p = await post("/api/projects", body); location.hash = `${P(p.name)}/survey`; } catch (e) { toast(e.message, true); }
    },
  };
  draw();
  post("/api/fs/scan").then((r) => { if (alive(rid)) { scanItems = r.items; draw(); } }).catch(() => { scanItems = []; if (alive(rid)) draw(); });
}

/* ------------------------------------------------------------------ tổng quan dự án */
function pageSetup(rid, name, d) {
  const p = d.project, det = p.detect || {};
  const { st } = stages(d);
  main.innerHTML = nextBanner(name, d, "setup") + `<div class="head"><div><h1>${esc(name)}</h1><div class="sub mono">${esc(p.repo)}</div></div>
    <div class="actions"><button class="btn" data-act="open" data-path="${esc(p.repo)}">Mở trong Finder</button><button class="btn" data-act="openCode" data-path="${esc(p.repo)}">Mở bằng VS Code</button></div></div>
    <section class="panel"><h2>Tiến độ</h2><div class="progress">${STEPS.slice(1).map((s, i) => { const x = st[s.k];
      return `<a href="${P(name)}/${s.k}" class="pg ${x.state}"><span class="muted" style="font-size:12px">Bước ${i + 1}</span><b>${x.state === "done" ? "✓ " : ""}${esc(s.t)}</b><small>${esc(x.skipped ? "Đã bỏ qua" : x.state === "done" ? "Xong" : x.next || s.d)}</small></a>`; }).join("")}</div></section>
    <div class="row"><section class="panel"><h2>Cấu hình</h2><div class="grid g2">
      <label class="f">Điểm bắt đầu (branch/tag) <span class="hint">Bước Test đối chiếu tự cập nhật khi tạo tag.</span><input id="sr" type="text" class="mono" value="${esc(p.start_ref || "")}"></label>
      <label class="f">Đích nâng cấp <span class="hint">Laravel / PHP</span><div class="grid g2"><select id="tl">${[11, 12, 13].map((v) => `<option ${+p.target_laravel === v ? "selected" : ""}>${v}</option>`).join("")}</select>
        <select id="tp">${["8.2", "8.3", "8.4", "8.5"].map((v) => `<option ${p.target_php === v ? "selected" : ""}>${v}</option>`).join("")}</select></div></label>
      <label class="f">Hạn mức agent mỗi chặng (USD quy đổi)<input id="mc" type="number" step="0.5" value="${esc(p.max_cost || 5)}"></label>
      <label class="f">Số lượt agent tối đa mỗi chặng<input id="ms" type="number" value="${esc(p.max_steps || 40)}"></label></div>
      <div class="actions"><button class="btn" data-act="save">Lưu cấu hình</button></div></section>
    <section class="panel checks"><div class="head" style="align-items:center"><h2>Đọc từ repo</h2><button class="btn sm" data-act="redetect">Đọc lại</button></div>
      ${[["Laravel hiện tại", det.laravel], ["PHP tối thiểu (lock)", det.php_floor], ["PHP khai báo", det.php_declared], ["Database", det.db_driver]]
        .map(([k, v]) => `<div class="kv"><span>${esc(k)}</span><span>${esc(v ?? "?")}</span></div>`).join("")}
      ${(det.checks || []).map((c) => `<div class="c"><b style="color:${c.ok ? "var(--ok)" : c.warn ? "var(--warn-ink)" : "var(--bad)"}">${c.ok ? "✓" : c.warn ? "!" : "✗"}</b><span>${esc(c.text)}</span></div>`).join("")}</section></div>`;
  handlers = {
    ...openHandlers,
    redetect: async () => { try { await post(`/api/projects/${name}/redetect`); route(); } catch (e) { toast(e.message, true); } },
    save: async () => {
      try { await api(`/api/projects/${name}`, { method: "PATCH", body: { start_ref: $("#sr").value.trim(), target_laravel: +$("#tl").value, target_php: $("#tp").value, max_cost: +$("#mc").value, max_steps: +$("#ms").value } }); toast("Đã lưu"); route(); }
      catch (e) { toast(e.message, true); }
    },
  };
}

/* ------------------------------------------------------------------ bước 1: khảo sát */
const VERDICT = { "🔴": ["b-bad", "Chưa có bản hỗ trợ"], "❓": ["b-gray", "Không tra được"], "🔵": ["b-rep", "Phải thay package khác"], "🟡": ["b-maj", "Phải lên bản lớn"], "🟢": ["b-ok", "OK"], "⚪": ["b-gray", "Không liên quan Laravel"] };

function pageSurvey(rid, name, d) {
  const p = d.project, s = p.survey, data = s ? s.data : null;
  const q = needPhpQuestion(p);
  const pk = data ? data.packages : [];
  const cnt = (e) => pk.filter((x) => (x.verdict || "").startsWith(e)).length;
  const busy = runningJob(d, ["survey"]);
  main.innerHTML = nextBanner(name, d, "survey") + `<div class="head"><div><h1>Khảo sát hiện trạng</h1>
    <div class="sub">Đọc composer.lock và tra từng package trên Packagist (chỉ gửi tên package công khai) để biết package nào phải đổi khi lên Laravel ${esc(p.target_laravel)} / PHP ${esc(p.target_php)}.</div></div></div>
    <div id="job"></div>
    ${checklist([
      { done: !!s, title: "Chạy khảo sát", desc: "Mất khoảng 1 phút.", body: `<button class="btn primary" data-act="survey" ${busy ? "disabled data-busy" : ""}>${busy ? "Đang khảo sát…" : "Chạy khảo sát"}</button>`,
        doneBody: `<span class="muted" style="font-size:13px">Khảo sát lúc ${esc(s && s.at)}.</span> <button class="btn sm" data-act="survey" ${busy ? "disabled data-busy" : ""}>Khảo sát lại</button>` },
      { done: !!s && !q, title: "Trả lời câu hỏi (nếu có)",
        desc: q ? `composer.lock cần PHP ≥ ${esc(q.floor)} nhưng composer.json lại cho phép ${esc(q.declared)}. Production đang chạy PHP bản nào? Câu trả lời dùng để chạy test trên đúng PHP của bản gốc.` : "Không có câu hỏi nào.",
        body: q ? `<div class="actions"><button class="btn warn" data-act="php" data-v="${esc(q.floor)}">Production là PHP ${esc(q.floor)}</button><button class="btn" data-act="phpOther">Bản khác…</button></div>` : "",
        doneBody: (p.decisions || {}).php_production ? `<span class="muted" style="font-size:13px">PHP production: ${esc(p.decisions.php_production)}</span>` : "" },
      { done: false, title: "Sang bước tiếp theo", desc: "Ghi lại hành vi hiện tại của app (test đối chiếu) trước khi đụng vào code.",
        body: `<a class="btn primary" href="${P(name)}/safety">Tiếp: Test đối chiếu →</a>` },
    ])}
    ${data ? `<div class="grid g4">
      <div class="tile"><span class="k">Laravel hiện tại</span><span class="v">${esc(data.laravel)}</span></div>
      <div class="tile"><span class="k">PHP tối thiểu thực tế</span><span class="v">${esc(data.php_floor || "?")}</span><span class="s">composer.json ghi: ${esc(data.php_declared || "?")}</span></div>
      <div class="tile"><span class="k">Quy mô</span><span class="v">${esc(data.php_files)} file PHP</span><span class="s">gồm ${esc(data.blade_files)} view blade</span></div>
      <div class="tile"><span class="k">Test có sẵn</span><span class="v ${data.test_files <= 2 && !data.characterization_dirs.length ? "bad" : ""}">${esc(data.test_files)}</span><span class="s">${data.characterization_dirs.length ? "đã có test đối chiếu" : "chưa có test đối chiếu"}</span></div></div>
    <section class="panel flush"><div class="ph"><h2>Package so với Laravel ${esc(p.target_laravel)}</h2>
      <div class="actions">${["🔴", "🔵", "🟡", "🟢", "⚪"].map((e) => cnt(e) ? `<span class="badge ${VERDICT[e][0]}">${cnt(e)} · ${VERDICT[e][1]}</span>` : "").join("")}</div></div>
      <div class="ph muted" style="font-size:13px;border:0;padding-bottom:0">“Phải thay package khác”: package ngừng phát triển, có bản thay thế. “Phải lên bản lớn”: đổi major version, thường có thay đổi API. Các việc này được đưa vào kế hoạch, agent xử lý khi nâng cấp.</div>
      <div class="tablebox"><table><thead><tr><th>Package</th><th>Đang dùng</th><th>Bản đầu tiên hỗ trợ L${esc(p.target_laravel)}</th><th>Đánh giá</th></tr></thead><tbody>
      ${pk.map((x) => { const v = VERDICT[[...(x.verdict || "")][0]] || ["b-gray", ""]; const note = (x.verdict || "").replace(/^\S+\s*/, "").replace(/^(thay bằng: |phải lên major |OK$|không phụ thuộc Laravel$)/, "");
        return `<tr><td class="mono">${esc(x.name)}</td><td class="mono">${esc(x.locked)}</td><td class="mono">${esc(x.first_ok || "-")}</td><td><span class="badge ${v[0]}">${esc(v[1])}</span> <span class="muted">${esc(note)}</span></td></tr>`; }).join("")}
      </tbody></table></div></section>` : ""}`;
  handlers = {
    survey: () => startJob(`/api/projects/${name}/survey`, {}, rid, () => route()),
    php: async (b) => { await api(`/api/projects/${name}`, { method: "PATCH", body: { decisions: { php_production: b.dataset.v } } }); route(); },
    phpOther: async () => {
      const v = prompt("PHP production đang chạy bản nào? (vd 8.0)");
      if (v) { await api(`/api/projects/${name}`, { method: "PATCH", body: { decisions: { php_production: v.trim() } } }); route(); }
    },
  };
  resumeRunningJob(d, ["survey"], rid, () => route());
}

/* ------------------------------------------------------------------ bước 2: test đối chiếu */
function pageSafety(rid, name, d) {
  const p = d.project, det = p.detect || {};
  const T = safetyTasks(d), g = T.g, gold = T.gold;
  const php = (gold && gold.php) || (p.decisions || {}).php_production || det.php_floor || "8.1";
  const busy = runningJob(d, ["tests", "golden"]);
  const acked = T.bugs.filter((b) => T.ack[b.id]).length;
  if (T.skipped) {
    main.innerHTML = nextBanner(name, d, "safety") + `<div class="head"><div><h1>Test đối chiếu</h1></div></div>
      <div class="callout warn col"><div class="txt"><b class="t">Đã bỏ qua bước này (${esc(T.skipped.at)})</b>
        ${T.skipped.reason ? `<span>Lý do: ${esc(T.skipped.reason)}</span>` : ""}
        <span>Khi nâng cấp, harness <b>không so được hành vi nghiệp vụ với bản gốc</b> — chỉ còn kiểm tra khởi động app, cú pháp, hàm sắp bỏ, cache, mở thử trang trên server thật và bảo mật package. Báo cáo cho khách sẽ ghi rõ rủi ro này; nên kiểm thử nghiệp vụ thủ công trước khi triển khai.</span></div>
        <div class="actions"><a class="btn primary" href="${P(name)}/plan">Tiếp: Kế hoạch →</a><button class="btn" data-act="unskip">Bật lại test đối chiếu</button></div></div>`;
    handlers = { unskip: async () => { await post(`/api/projects/${name}/safety-net/skip`, { skip: false }); toast("Đã bật lại test đối chiếu"); await route(); } };
    return;
  }
  main.innerHTML = nextBanner(name, d, "safety") + `<div class="head"><div><h1>Test đối chiếu</h1>
    <div class="sub">Trước khi nâng cấp, ghi lại <b>hành vi hiện tại</b> của app: mở từng trang, chạy từng luồng nghiệp vụ, lưu kết quả làm <b>kết quả mẫu</b>.
    Sau mỗi chặng nâng cấp, harness chạy lại và so với kết quả mẫu — khác là phát hiện ngay. Lỗi sẵn có của app cũng được giữ nguyên.</div></div></div>
    <div id="job"></div>
    ${checklist([
      { done: T.t1, title: "1. Viết bộ test đối chiếu",
        desc: `Agent đọc route, controller, seeder rồi viết test vào <span class="mono">tests/Feature/Characterization</span>. Chỉ ghi trong thư mục đó, không sửa code app. Thường mất 10–30 phút.`,
        body: `<button class="btn primary" data-act="write" ${busy ? "disabled data-busy" : ""}>Cho agent viết test</button>`,
        doneBody: `<span class="muted" style="font-size:13px">Đã có test trong repo.</span> <button class="btn sm" data-act="write" ${busy ? "disabled data-busy" : ""}>Cho agent bổ sung / sửa test</button>` },
      { done: T.t2, title: "2. Chụp kết quả mẫu từ bản gốc",
        desc: `Chạy bộ test trên code hiện tại (bản gốc) trong Docker, với PHP của production. Lần 1 lưu kết quả làm mẫu, lần 2 chạy lại để chắc kết quả <b>ổn định</b> (không đổi giữa các lần chạy). Mất vài phút.`,
        body: `<div class="actions"><label class="f" style="flex-direction:row;align-items:center;gap:6px">PHP của bản gốc <input id="php" type="text" value="${esc(php)}" style="width:80px"></label>
          <button class="btn primary" data-act="golden" ${busy ? "disabled data-busy" : ""}>Chụp kết quả mẫu</button>
          ${g.head_has_tests ? `<button class="btn" data-act="verify" ${busy ? "disabled data-busy" : ""}>Chỉ kiểm tra lại (giữ kết quả mẫu đang có)</button>` : ""}</div>
          ${g.start_exists && !g.head_is_start ? `<div class="callout warn"><div class="txt"><b class="t">Repo đang không ở điểm bắt đầu</b>
            <span>Repo đang mở branch <span class="mono">${esc(g.branch)}</span>, khác điểm bắt đầu <span class="mono">${esc(p.start_ref)}</span>. Kết quả mẫu phải chụp trên <b>bản gốc</b> — hãy checkout về bản gốc trước (vd <code>git checkout ${esc(p.start_ref)}</code>), rồi bấm “Đọc lại” ở trang Dự án.</span></div></div>` : ""}
          ${gold && !gold.ok ? goldenProblem(gold) : ""}`,
        doneBody: `<span class="muted" style="font-size:13px">${esc(gold && gold.golden_count)} kết quả mẫu, chạy lại khớp 100% (PHP ${esc(gold && gold.php)}, ${esc(gold && gold.at)}).</span>` },
      { done: T.t3, title: "3. Xác nhận các lỗi sẵn có của app", always: T.bugs.length > 0,
        desc: T.bugs.length ? `Agent phát hiện ${T.bugs.length} hành vi có vẻ là lỗi của bản gốc. Chúng được <b>giữ nguyên</b> khi nâng cấp (để không đổi nghiệp vụ) và ghi vào báo cáo cho khách. Tích để xác nhận đã đọc.` : "Không có lỗi nào được ghi nhận.",
        body: T.bugs.length ? `<div class="list">${T.bugs.map((b) => `<label class="it" style="cursor:pointer"><input type="checkbox" data-bug="${esc(b.id)}" ${T.ack[b.id] ? "checked" : ""} style="width:18px;height:18px;margin-top:2px">
          <span><b class="mono">${esc(b.id)}</b> <span class="mono muted" style="font-size:13px">${esc(b.where)}</span><br><span style="font-size:14px">${esc(b.what)}</span></span></label>`).join("")}</div>
          <div class="actions"><span class="muted" style="font-size:13px">${acked}/${T.bugs.length} đã xác nhận</span><button class="btn sm" data-act="ackAll">Xác nhận tất cả</button></div>` : "" },
      { done: T.t4, title: "4. Lưu vào git và đánh dấu điểm bắt đầu",
        desc: `Harness chỉ dùng code <b>đã commit</b>. Bước này commit riêng thư mục test (không đụng thay đổi khác của bạn) và tạo một <b>tag</b> làm mốc bắt đầu nâng cấp. Kế hoạch tự dùng tag này.`,
        body: commitForm(g),
        doneBody: `<span class="muted" style="font-size:13px">Mốc bắt đầu: <span class="mono">${esc(p.start_ref)}</span> (đã chứa bộ test và kết quả mẫu).</span>` },
      { done: false, title: "Sang bước tiếp theo", desc: "Lập kế hoạch nâng cấp.", body: `<a class="btn primary" href="${P(name)}/plan">Tiếp: Kế hoạch →</a>` },
    ])}
    ${(p.safety_net || {}).writer_summary ? `<details class="panel"><summary>Báo cáo của agent viết test</summary><div class="md">${md(p.safety_net.writer_summary)}</div></details>` : ""}
    <section class="panel skipbox"><h2>Không làm được bước này?</h2>
      <div style="font-size:14px;line-height:1.55">Có thể bỏ qua để sang Kế hoạch và Nâng cấp. Khi đó harness <b>không phát hiện được thay đổi nghiệp vụ</b> so với bản gốc —
      chỉ còn các bước kiểm tra khởi động app, cú pháp, hàm sắp bỏ, cache, mở thử trang trên server thật và bảo mật package. Báo cáo cho khách ghi rõ rủi ro này. Có thể bật lại bất cứ lúc nào.</div>
      <div class="actions"><button class="btn warn-outline" data-act="skip">Bỏ qua Test đối chiếu</button></div></section>`;
  handlers = {
    skip: async () => {
      const reason = prompt("Bỏ qua Test đối chiếu — lý do (ghi vào hồ sơ dự án, có thể để trống):", (gold && gold.stage) ? "Test không chạy được trên bản gốc" : "");
      if (reason === null) return;
      await post(`/api/projects/${name}/safety-net/skip`, { skip: true, reason });
      toast("Đã bỏ qua Test đối chiếu"); await route();
    },
    write: () => confirm("Agent sẽ tạo/sửa file trong tests/Feature/Characterization của repo (không đụng code app). Tiếp tục?")
      ? startJob(`/api/projects/${name}/safety-net/write`, {}, rid, () => route()) : null,
    golden: () => {
      if (g.head_has_tests && !confirm("Chụp lại sẽ GHI ĐÈ kết quả mẫu đang có bằng hành vi hiện tại của repo. Chỉ làm khi repo đang ở bản gốc (chưa nâng cấp). Tiếp tục?")) return;
      return startJob(`/api/projects/${name}/safety-net/golden`, { php: $("#php").value.trim() }, rid, () => route());
    },
    verify: () => startJob(`/api/projects/${name}/safety-net/golden`, { php: $("#php").value.trim(), verify_only: true }, rid, () => route()),
    ackAll: async () => { await api(`/api/projects/${name}`, { method: "PATCH", body: { bug_ack: Object.fromEntries(T.bugs.map((b) => [b.id, true])) } }); route(); },
    commit: async (b) => {
      const tag = $("#tag").value.trim(), nb = $("#nb").checked ? $("#nbn").value.trim() : "";
      if (!confirm(`Sẽ chạy trong ${p.repo}:\n${nb ? `• git checkout -b ${nb}\n` : ""}${g.char_dirty_count ? `• commit ${g.char_dirty_count} file trong tests/Feature/Characterization\n` : ""}• git tag ${tag}\n\nTiếp tục?`)) return;
      b.disabled = true;
      try { const r = await post(`/api/projects/${name}/safety-net/commit`, { tag, new_branch: nb }); toast(`Đã commit ${r.commit} và tạo tag ${r.tag}`); route(); }
      catch (e) { toast(e.message, true); b.disabled = false; }
    },
  };
  main.querySelectorAll("input[data-bug]").forEach((cb) => cb.addEventListener("change", async () => {
    try { await api(`/api/projects/${name}`, { method: "PATCH", body: { bug_ack: { [cb.dataset.bug]: cb.checked } } }); route(); } catch (e) { toast(e.message, true); }
  }));
  const nbx = $("#nb"); if (nbx) nbx.addEventListener("change", () => ($("#nbn").disabled = !nbx.checked));
  resumeRunningJob(d, ["tests", "golden"], rid, () => route());
}

function goldenProblem(gold) {
  if (gold.stale) return `<div class="callout warn"><div class="txt"><b class="t">Test vừa được sửa sau lần chụp lúc ${esc(gold.at)}</b>
    <span>Kết quả mẫu cũ không còn khớp với bộ test hiện tại — bấm “Chụp kết quả mẫu” để chụp lại.</span></div></div>`;
  if (gold.stage) return `<div class="callout bad"><div class="txt"><b class="t">Test chưa chạy được (bước ${esc(gold.stage)})</b>
    <span>Bấm “Cho agent bổ sung / sửa test” ở mục 1 — agent sẽ đọc lỗi dưới đây và sửa test. Sau đó chụp lại.</span>
    <span>Không sửa được? Có thể bỏ qua bước này (cuối trang) để chạy các bước tiếp theo.</span></div></div>
    <details><summary>Xem lỗi</summary><pre class="code">${esc(gold.output || gold.test_output || "")}</pre></details>`;
  return `<div class="callout bad"><div class="txt"><b class="t">${esc(gold.unstable_count)} kết quả không ổn định</b>
    <span>Chạy 2 lần ra khác nhau (thường do giờ hiện tại, token, ID ngẫu nhiên). Bấm “Cho agent bổ sung / sửa test” ở mục 1 — agent sẽ xem các khác biệt dưới đây và sửa. Sau đó chụp lại.</span></div></div>
    ${(gold.unstable || []).map((u) => `<details><summary class="mono">${esc(u.name)}</summary><pre class="code">${esc(u.diff)}</pre></details>`).join("")}`;
}

function commitForm(g) {
  if (!g.ok) return `<div class="callout bad">Không đọc được git của repo.</div>`;
  const onMain = /^(main|master|develop|production|prod)$/.test(g.branch || "");
  return `${g.char_dirty_count ? `<div style="font-size:14px">Sẽ commit <b>${g.char_dirty_count} file</b> trong thư mục test.</div>
      <details><summary>Xem danh sách file</summary><pre class="code">${esc(g.char_dirty.join("\n"))}</pre></details>` : `<div style="font-size:14px">Thư mục test không có thay đổi chưa commit — chỉ cần tạo tag.</div>`}
    ${g.other_dirty_count ? `<div class="muted" style="font-size:13px">Repo còn ${g.other_dirty_count} thay đổi khác ngoài thư mục test — sẽ KHÔNG được commit.</div>` : ""}
    <div class="grid g2">
      <label class="f">Tên tag (mốc bắt đầu) <span class="hint">Tên ngắn, không trùng tag có sẵn.</span><input id="tag" type="text" class="mono" value="tms-baseline"></label>
      <label class="f">Branch hiện tại <span class="hint">&nbsp;</span><input type="text" class="mono" value="${esc(g.branch)}" disabled></label></div>
    <label style="display:flex;gap:8px;align-items:center;font-size:14px"><input id="nb" type="checkbox" ${onMain ? "checked" : ""}> Commit vào branch mới ${onMain ? "(khuyên dùng — đang ở branch chính)" : ""}</label>
    <input id="nbn" type="text" class="mono" value="tms/test-doi-chieu" ${onMain ? "" : "disabled"}>
    <div class="actions"><button class="btn primary" data-act="commit">${g.char_dirty_count ? "Commit và tạo tag" : "Tạo tag"}</button></div>`;
}

/* ------------------------------------------------------------------ bước 3: kế hoạch */
let selHop = null;
function pagePlan(rid, name, d) {
  const plan = d.plan, hops = plan.hops || [];
  const T = planTasks(d), sT = safetyTasks(d);
  const busy = runningJob(d, ["plan"]);
  if (!hops.find((h) => h.name === selHop)) selHop = hops[1] ? hops[1].name : hops[0] && hops[0].name;
  const h = hops.find((x) => x.name === selHop);
  const kv = (o) => Object.entries(o || {}).map(([k, x]) => `${k} ${x}`).join("\n");
  main.innerHTML = nextBanner(name, d, "plan") + `<div class="head"><div><h1>Kế hoạch nâng cấp</h1>
    <div class="sub">Chia việc nâng cấp thành các <b>chặng</b> nhỏ (vd: lên Laravel 12 → lên Laravel 13 → đổi PHP). Mỗi chặng: cập nhật package, chạy công cụ tự sửa code (Rector), rồi chạy ${Object.keys(GATES).length} bước kiểm tra. Có lỗi thì agent sửa.</div></div></div>
    ${sT.skipped ? `<div class="callout warn"><div class="txt"><b class="t">Đã bỏ qua Test đối chiếu</b><span>Kế hoạch không có bước “So với bản gốc”. Các bước kiểm tra khác vẫn chạy.</span></div><a class="btn" href="${P(name)}/safety">Xem / bật lại</a></div>` : ""}
    ${!sT.done ? `<div class="callout warn"><div class="txt"><b class="t">Nên làm xong bước Test đối chiếu trước</b><span>Kế hoạch cần mốc bắt đầu chứa sẵn bộ test. Vẫn có thể cho agent soạn trước.</span></div><a class="btn" href="${P(name)}/safety">Tới Test đối chiếu</a></div>` : ""}
    <div id="job"></div>
    ${checklist([
      { done: T.t1, title: "1. Soạn kế hoạch", desc: "Agent đọc kết quả khảo sát và repo để đề xuất các chặng, package cần đổi, gợi ý xử lý. Mất 2–5 phút. Bạn cũng có thể tự viết (mục “Sửa trực tiếp” cuối trang).",
        body: `<button class="btn primary" data-act="draft" ${busy ? "disabled data-busy" : ""}>Cho agent soạn kế hoạch</button>`,
        doneBody: `<button class="btn sm" data-act="draft" ${busy ? "disabled data-busy" : ""}>Cho agent soạn lại / cải thiện</button>` },
      { done: T.t2, title: "2. Sửa hết lỗi kiểm tra", desc: "Harness kiểm tra kế hoạch có chạy được không (mốc bắt đầu, package, cấu hình…).",
        body: `${T.hard.length ? `<div class="callout bad"><div class="txt"><b class="t">${T.hard.length} lỗi cần sửa</b>${T.hard.map((e) => `<span>• ${esc(e)}</span>`).join("")}</div></div>
            <div class="actions"><button class="btn primary" data-act="draft" ${busy ? "disabled data-busy" : ""}>Cho agent sửa lỗi</button><button class="btn" data-act="editToml">Tự sửa</button></div>` : ""}
          ${T.waiting.length ? `<div class="callout warn"><div class="txt"><b class="t">${T.waiting.length} lỗi sẽ tự hết sau bước Test đối chiếu</b>${T.waiting.map((e) => `<span>• ${esc(e)}</span>`).join("")}
            <span>Làm xong mục “Lưu vào git và đánh dấu điểm bắt đầu” — kế hoạch tự cập nhật mốc.</span></div><a class="btn" href="${P(name)}/safety">Tới Test đối chiếu</a></div>` : ""}` },
      { done: T.t3, title: "3. Xem lại và duyệt", desc: "Xem các chặng bên dưới. Duyệt xong mới chạy được. Nếu sau đó sửa kế hoạch thì cần duyệt lại.",
        body: `<div class="actions"><button class="btn primary" data-act="approve">✓ Duyệt kế hoạch</button><span class="muted" style="font-size:13px">${T.v.warnings.length ? T.v.warnings.length + " lưu ý — xem mục Lưu ý bên dưới" : ""}</span></div>`,
        doneBody: `<span class="muted" style="font-size:13px">Đã duyệt lúc ${esc(plan.approved_at)}.</span>` },
      { done: false, title: "Sang bước tiếp theo", desc: "Chạy nâng cấp.", body: `<a class="btn primary" href="${P(name)}/run">Tiếp: Nâng cấp →</a>` },
    ])}
    ${hops.length ? `<h2 style="margin-top:6px">Các chặng (${hops.length})</h2><div class="row"><div style="display:flex;flex-direction:column;gap:8px;flex:1 1 260px">
      ${hops.map((x, i) => `<button class="hop ${x.name === selHop ? "sel" : ""}" data-act="pick" data-h="${esc(x.name)}"><span style="display:flex;justify-content:space-between;gap:8px"><b>Chặng ${i + 1}: <span class="mono">${esc(x.name)}</span></b><span class="badge b-gray">PHP ${esc(x.php)}</span></span>
        <span class="muted" style="font-size:13px">${(x.gates || []).length <= 2 && !x.require ? "Kiểm tra test chạy đúng trên bản gốc" : `${x.require ? Object.keys(x.require).length + " package nâng/đổi" : x.composer_update ? "Chỉ đổi PHP" : ""}${x.rector ? " · tự sửa code bằng Rector" : ""}`}</span></button>`).join("")}</div>
      ${h ? `<section class="panel wide"><div class="head"><h2 class="mono">${esc(h.name)}</h2><span class="muted">Chạy trên PHP ${esc(h.php)}${h.rector ? ` · Rector: <span class="mono">${esc(h.rector)}</span>` : ""}</span></div>
        <div class="grid g2"><div><div class="lbl-sm">Gỡ bỏ</div><pre class="code" style="color:var(--bad-ink)">${esc([...(h.remove || []), ...(h.remove_dev || []).map((x) => x + " (dev)")].join("\n") || "—")}</pre></div>
        <div><div class="lbl-sm">Cài mới / nâng cấp</div><pre class="code" style="color:var(--ok-ink)">${esc([kv(h.require), kv(h.require_dev)].filter(Boolean).join("\n") || (h.composer_update ? "composer update" : "—"))}</pre></div></div>
        <div><div class="lbl-sm">Các bước kiểm tra</div><div class="actions">${(h.gates || []).map((g) => `<span class="badge b-gray" title="${esc((GATES[g] || [g, ""])[1])}">${esc((GATES[g] || [g])[0])}</span>`).join("")}</div></div>
        <div><div class="lbl-sm">Gợi ý cho agent khi gặp lỗi</div><pre class="code">${esc(h.hints || "(không có)")}</pre></div></section>` : ""}</div>` : ""}
    ${T.v.warnings.length ? `<details class="panel"><summary>Lưu ý (${T.v.warnings.length}) — không chặn việc chạy</summary>${T.v.warnings.map((w) => `<div style="font-size:14px">• ${esc(w)}</div>`).join("")}</details>` : ""}
    <details class="panel" id="tomlbox"><summary>Sửa trực tiếp (file TOML)</summary>
      <div class="muted mono" style="font-size:12px">${esc(plan.path)}</div>
      <textarea id="toml" spellcheck="false">${esc(plan.text)}</textarea>
      <div class="actions"><button class="btn primary" data-act="saveToml">Lưu và kiểm tra</button><span class="muted" style="font-size:13px">Bản cũ được lưu thành .toml.bak. Sửa xong cần duyệt lại.</span></div></details>`;
  handlers = {
    pick: (b) => { selHop = b.dataset.h; pagePlan(rid, name, d); },
    draft: () => startJob(`/api/projects/${name}/plan/draft`, {}, rid, () => { toast("Agent đã soạn xong kế hoạch"); route(); }),
    editToml: () => { const b = $("#tomlbox"); b.open = true; b.scrollIntoView({ behavior: "smooth" }); },
    approve: async () => {
      try { await post(`/api/projects/${name}/plan/approve`, { hash: plan.hash }); toast("Đã duyệt kế hoạch"); route(); } catch (e) { toast(e.message, true); }
    },
    saveToml: async () => {
      try { const r = await api(`/api/projects/${name}/plan`, { method: "PUT", body: { text: $("#toml").value } }); toast(r.validation.ok ? "Đã lưu — kế hoạch hợp lệ" : `Đã lưu — còn ${r.validation.errors.length} lỗi`, !r.validation.ok); route(); }
      catch (e) { toast(e.message, true); }
    },
  };
  resumeRunningJob(d, ["plan"], rid, () => route());
}

/* ------------------------------------------------------------------ bước 4: nâng cấp */
function pageRunList(rid, name, d) {
  const hops = d.plan.hops || [];
  const pT = planTasks(d), sT = safetyTasks(d);
  const ready = pT.t3 && doctor && doctor.docker_running;
  const active = d.runs.find((r) => ["running", "starting"].includes(r.state));
  main.innerHTML = nextBanner(name, d, "run") + `<div class="head"><div><h1>Nâng cấp</h1>
    <div class="sub">Harness tạo một bản sao của repo rồi chạy lần lượt từng chặng. Chặng nào qua hết các bước kiểm tra sẽ được commit riêng. Có thể đóng trình duyệt — việc vẫn chạy.</div></div></div>
    ${active ? `<div class="callout info"><div class="txt"><b>Đang có lần chạy: ${esc(active.run_id)}</b></div><a class="btn primary" href="${P(name)}/run/${esc(active.run_id)}">Xem tiến độ →</a></div>` : ""}
    <section class="panel"><h2>Kiểm tra trước khi chạy</h2><div class="checks">
      ${[[sT.done && !sT.skipped, sT.skipped ? "Test đối chiếu: đã bỏ qua — không so được hành vi với bản gốc" : "Test đối chiếu đã xong", "safety", false],
         [pT.t3, "Kế hoạch đã được duyệt", "plan", true],
         [doctor && doctor.docker_running, "Docker đang chạy", null, true]].map(([ok, t, k, block]) =>
        `<div class="c"><b style="color:${ok ? "var(--ok)" : block ? "var(--bad)" : "var(--warn-ink)"}">${ok ? "✓" : "✗"}</b><span>${esc(t)}${!ok && k ? ` — <a href="${P(name)}/${k}">làm ngay</a>` : ""}${!ok && !k ? " — mở Docker Desktop rồi tải lại trang" : ""}</span></div>`).join("")}</div></section>
    <section class="panel"><h2>Chạy mới</h2>
      <div class="lbl-sm">Chặng sẽ chạy</div>
      <div class="actions">${hops.map((h, i) => `<label class="chip-check"><input type="checkbox" class="hopsel" value="${esc(h.name)}" checked> Chặng ${i + 1}: <span class="mono">${esc(h.name)}</span></label>`).join("")}</div>
      <details><summary>Tuỳ chọn nâng cao</summary><div class="grid g2" style="margin-top:10px">
        <label class="f">Agent sửa lỗi<select id="ag"><option value="claude-code">Bật — dùng tài khoản Claude Code</option><option value="none">Tắt — chỉ chạy phần tự động</option></select></label>
        <label class="f">Hạn mức mỗi chặng (USD quy đổi)<input id="mc" type="number" step="0.5" value="${esc(d.project.max_cost || 5)}"></label>
        <label class="f">Lượt agent tối đa mỗi chặng<input id="ms" type="number" value="${esc(d.project.max_steps || 40)}"></label>
        <label class="f">Bắt đầu từ mốc khác <span class="hint">Để trống = mốc của kế hoạch (${esc(d.project.start_ref || "")}). Dùng khi muốn chạy lại từ giữa, vd tag hop-laravel-12 của lần chạy trước.</span><input id="fr" type="text" class="mono"></label></div></details>
      <div class="actions"><button class="btn primary big" data-act="start" ${ready ? "" : "disabled"}>▶ Bắt đầu nâng cấp</button>
        ${ready ? "" : `<span class="muted" style="font-size:13px">Hoàn thành các mục kiểm tra phía trên trước.</span>`}</div></section>
    <section class="panel flush"><div class="ph"><h2>Các lần chạy</h2></div>
      ${d.runs.length ? `<div class="tablebox"><table><thead><tr><th>Lần chạy</th><th>Trạng thái</th><th>Chặng hiện tại</th><th>Cập nhật</th><th></th></tr></thead><tbody>
        ${d.runs.map((r) => `<tr><td class="mono">${esc(r.run_id)}</td><td>${badge(RUNSTATE, r.state)}</td><td class="mono">${esc(r.current_hop || "")}</td><td class="muted">${esc((r.updated || "").replace("T", " "))}</td><td><a class="btn sm" href="${P(name)}/run/${esc(r.run_id)}">Xem</a></td></tr>`).join("")}
        </tbody></table></div>` : `<div class="empty">Chưa chạy lần nào.</div>`}</section>`;
  handlers = {
    start: async (b) => {
      const only = [...main.querySelectorAll(".hopsel")].filter((x) => x.checked).map((x) => x.value);
      if (!only.length) return toast("Chọn ít nhất một chặng", true);
      b.disabled = true;
      try {
        const r = await post(`/api/projects/${name}/runs`, { only: only.length === hops.length ? null : only, agent: $("#ag").value, from_ref: $("#fr").value.trim() || null, max_cost: +$("#mc").value, max_steps: +$("#ms").value });
        location.hash = `${P(name)}/run/${r.run_id}`;
      } catch (e) { toast(e.message, true); b.disabled = false; }
    },
  };
}

const notes = {};
async function pageRun(rid, name, runId) {
  let st = null, agentEv = [], showLog = false, detail = null, stopping = false, lastOpts = [];
  const draw = () => {
    const running = st.state === "running" || st.state === "starting";
    const hopsBy = Object.fromEntries((st.hops || []).map((h) => [h.name, h]));
    const order = st.plan_hops || (st.hops || []).map((h) => h.name);
    const cur = hopsBy[st.current_hop] || {};
    const ag = cur.agent || {};
    const answered = (st.approvals_all || []).filter((a) => a && a.status !== "pending");
    const detGates = detail && (detail.hops || []).find((h) => h.name === st.current_hop);
    const gateDetail = (n) => ((detGates && detGates.gates) || []).find((g) => g.name === n);
    const curStep = STEPLBL[cur.step] || cur.step || "";
    const opts = (cur.agent && (cur.agent.options || []).length) ? cur.agent.options : ((st.advice && st.advice.options) || []);
    lastOpts = opts;
    main.innerHTML = `<div class="head"><div><div style="display:flex;gap:10px;align-items:center"><h1>Nâng cấp</h1>${badge(RUNSTATE, st.state)}</div>
      <div class="sub">Lần chạy <span class="mono">${esc(runId)}</span> · từ mốc <span class="mono">${esc(st.start_ref || "")}</span>${st.options && st.options.agent === "none" ? " · không dùng agent" : ""}</div></div>
      <div class="actions"><a class="btn sm" href="${P(name)}/run">← Các lần chạy</a><button class="btn sm" data-act="open" data-path="${esc(st.workspace || "")}" title="Bản sao của repo mà harness đang nâng cấp">Mở bản sao trong Finder</button><button class="btn sm" data-act="openCode" data-path="${esc(st.workspace || "")}">Mở bằng VS Code</button>
      ${running ? `<button class="btn danger sm" data-act="stop" ${stopping ? "disabled data-busy" : ""}>${stopping ? "Đang dừng…" : "Dừng"}</button>` : ""}</div></div>
    <ol class="timeline">${order.map((n, i) => { const h = hopsBy[n]; const s = h ? h.status : "";
      const skipped = !h && st.selected_hops && !st.selected_hops.includes(n);
      const cls = s === "passed" || s === "fixed_by_agent" ? "ok" : s === "skipped_insecure" ? "skip" : n === st.current_hop && running ? "cur" : ["needs_human", "needs_agent", "error"].includes(s) ? "bad" : "";
      return `<li class="${cls}" ${skipped ? 'style="opacity:.55"' : ""}><span class="muted" style="font-size:12px">Chặng ${i + 1}</span><span class="mono" style="font-size:14px">${esc(n)}</span>
        <span>${skipped ? "Bỏ qua" : h ? esc(HOPSTATE[s] || s) + (h.step && s === "running" ? " — " + esc(STEPLBL[h.step] || h.step) : "") + (h.seconds ? " · " + Math.max(1, Math.round(h.seconds / 60)) + " phút" : "") : "Chờ"}</span>
        ${h && h.commit ? `<span class="mono muted">commit ${esc(h.commit)}</span>` : ""}</li>`; }).join("")}</ol>
    ${(st.hops || []).filter((h) => h.status === "skipped_insecure").map((h) => `<div class="callout info"><div class="txt"><b>Đã tự bỏ qua chặng ${esc(h.name)}</b>
      <span>${esc(h.note || "")}</span><span class="muted" style="font-size:13px">Harness không cài bản framework có lỗ hổng chưa vá. Các thay đổi package, Rector và gợi ý của chặng này được gộp vào chặng kế tiếp — tương đương nhảy thẳng một major.</span></div></div>`).join("")}
    ${running ? `<div class="callout info"><div class="txt"><b>Đang chạy chặng ${esc(st.current_hop || "")}: ${esc(curStep)}</b><span>Trang tự cập nhật. Có thể đóng trình duyệt — quay lại sẽ thấy tiến độ.</span></div></div>` : ""}
    ${(st.pending_approvals || []).map((a) => `<section class="callout warn" style="flex-direction:column;align-items:stretch">
      <div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap"><b class="t">Agent xin phép bỏ qua một khác biệt so với bản gốc (chặng ${esc(a.hop)})</b><span style="font-size:12px">Việc đang tạm dừng chờ bạn — tự từ chối sau 14 phút (từ ${esc((a.requested || "").slice(11, 16))})</span></div>
      <div>Agent giải thích: “${esc(a.reason)}”</div>
      <div style="font-size:13px"><b>Chấp nhận</b> nếu đây chỉ là thay đổi giao diện/định dạng do Laravel hay package mới sinh ra, không đổi nghiệp vụ. <b>Từ chối</b> nếu nghi đây là lỗi thật — agent sẽ phải sửa code cho giống bản gốc.</div>
      <details><summary>Chi tiết kỹ thuật (biểu thức thay thế)</summary><div class="grid g2"><pre class="code"><span class="muted">tìm (regex)</span>\n${esc(a.pattern)}</pre><pre class="code"><span class="muted">thay bằng</span>\n${esc(a.replacement)}</pre></div></details>
      <input type="text" data-note="${esc(a.id)}" placeholder="Ghi chú gửi lại agent (không bắt buộc)" value="${esc(notes[a.id] || "")}">
      <div class="actions"><button class="btn warn" data-act="approve" data-id="${esc(a.id)}" data-v="1">Chấp nhận</button><button class="btn" data-act="approve" data-id="${esc(a.id)}" data-v="0">Từ chối — đây là lỗi thật</button></div></section>`).join("")}
    ${st.state === "done" ? `<div class="callout ok"><div class="txt"><b>Nâng cấp hoàn tất — tất cả chặng đã qua mọi bước kiểm tra và được commit.</b><span>Kết quả nằm trong bản sao làm việc (mỗi chặng một commit + tag hop-*). Bước tiếp: soạn báo cáo.</span></div><a class="btn primary" href="${P(name)}/report/${esc(runId)}">Tiếp: Báo cáo →</a></div>` : ""}
    ${st.state === "stopped" ? `<div class="callout info"><div class="txt"><b>Đã dừng theo yêu cầu.</b><span>Bản sao làm việc giữ nguyên. Bấm Chạy tiếp để làm tiếp chặng đang dở.</span></div><button class="btn primary" data-act="resume">Chạy tiếp</button></div>` : ""}
    ${["needs_human", "needs_agent", "error"].includes(st.state) ? decidePanel(st, cur, name, runId, opts) : ""}
    <div class="row">
      <div style="display:flex;flex-direction:column;gap:16px;flex:1 1 320px">
        <section class="panel"><h2>Các bước kiểm tra · chặng ${esc(st.current_hop || "")}</h2>
          ${(cur.gates || []).length ? cur.gates.map((g) => { const G = GATES[g.name] || [g.name, ""]; const dd = gateDetail(g.name);
            return `<div class="gate ${g.ok ? "ok" : "bad"}"><div style="display:flex;justify-content:space-between;gap:8px"><b>${esc(G[0])}</b><span class="badge ${g.waived ? "b-maj" : g.ok ? "b-ok" : "b-bad"}">${g.waived ? "Bỏ qua (chấp nhận rủi ro)" : g.ok ? "Đạt" : "Không đạt"}</span></div>
              <div class="muted" style="font-size:12px">${esc(G[1])}</div><div style="font-size:13px">${esc(g.summary)}</div>
              ${!g.ok && dd && dd.details ? `<details><summary>Xem chi tiết lỗi</summary><pre class="code">${esc(dd.details)}</pre></details>` : ""}</div>`; }).join("")
            : `<div class="muted" style="font-size:13px">Chưa chạy bước kiểm tra nào ở chặng này.</div>`}</section>
        ${ag.status ? `<section class="panel"><h2>Agent ở chặng này</h2><div class="kv"><span>Kết quả</span><span>${esc({ fixed: "đã sửa xong", budget_exhausted: "hết hạn mức", error: "lỗi", refused: "từ chối", gave_up: "bỏ cuộc" }[ag.status] || ag.status)}</span></div>
          <div class="kv"><span>Số lượt</span><span>${esc(ag.steps)}</span></div><div class="kv"><span>Chi phí quy đổi</span><span>$${esc(ag.cost_usd)}</span></div>
          ${ag.summary ? `<div class="md" style="font-size:13px">${md(ag.summary)}</div>` : ""}</section>` : ""}
        ${answered.length ? `<details class="panel"><summary>${answered.length} khác biệt đã trả lời</summary>${answered.map((a) => `<div style="font-size:13px">${badge({ approved: ["b-ok", "chấp nhận"], rejected: ["b-bad", "từ chối"], expired: ["b-gray", "hết giờ"] }, a.status)} ${esc(a.reason)}</div>`).join("")}</details>` : ""}
      </div>
      <section class="panel wide" style="background:var(--term);border-color:var(--term)">
        <div class="head" style="align-items:center"><h2 style="color:#F2F2EE">${showLog ? "Nhật ký harness" : "Agent đang làm gì"}</h2>
          <div class="seg"><button class="${showLog ? "" : "on"}" data-act="tab" data-v="0">Agent</button><button class="${showLog ? "on" : ""}" data-act="tab" data-v="1">Nhật ký harness</button></div></div>
        <pre class="term" id="term">${showLog ? esc(st.log_tail || "") : agentEv.length ? agentEv.map((e) => e.kind === "tool" ? `<span class="t-tool">🔧 ${esc(e.name)}</span> ${esc(e.text)}` : e.kind === "result" ? `<span class="t-res">✓ ${esc(e.text)}</span>` : `<span class="t-text">🤖 ${esc(e.text)}</span>`).join("\n") : "Agent chưa chạy ở chặng này — agent chỉ được gọi khi có bước kiểm tra không đạt."}</pre></section>
    </div>`;
    const t = $("#term"); if (t) t.scrollTop = t.scrollHeight;
    main.querySelectorAll("input[data-note]").forEach((i) => i.addEventListener("input", () => (notes[i.dataset.note] = i.value)));
  };
  const refresh = async (wait) => {
    st = await api(`/api/runs/${encodeURIComponent(runId)}?wait=${wait}&lines=80`);
    try { agentEv = (await api(`/api/runs/${encodeURIComponent(runId)}/agent?hop=${encodeURIComponent(st.current_hop || "")}`)).events; } catch (e) { agentEv = []; }
    if (!["running", "starting"].includes(st.state)) {
      try { detail = (await api(`/api/runs/${encodeURIComponent(runId)}/report`)).report_json; } catch (e) { detail = null; }
    }
  };
  const doResume = async (body) => {
    try { await post(`/api/runs/${runId}/resume`, body); toast("Đang chạy tiếp"); await refresh(0); draw(); loop(); } catch (e) { toast(e.message, true); }
  };
  handlers = {
    ...openHandlers,
    tab: (b) => { showLog = b.dataset.v === "1"; draw(); },
    stop: async () => {
      if (!confirm("Dừng lần chạy? Bản sao làm việc giữ nguyên, có thể chạy tiếp sau.")) return;
      await post(`/api/runs/${runId}/stop`); stopping = true; toast("Đã gửi lệnh dừng — chờ dừng hẳn"); draw();
    },
    resume: () => doResume($("#rmc") ? { max_cost: +$("#rmc").value } : {}),
    resumeAgent: () => doResume({ agent: "claude-code" }),
    pickOption: (b) => {
      const o = lastOpts[+b.dataset.i]; if (!o) return;
      if (o.kind === "waive") {
        (o.gates || []).forEach((g) => { const cb = main.querySelector(`input[data-waive="${g}"]`); if (cb) cb.checked = true; });
        const r = $("#wreason"); if (r) r.value = `${o.title}${o.risk ? " — rủi ro: " + o.risk : ""}`;
        $("#waivebox")?.scrollIntoView({ behavior: "smooth", block: "center" });
      } else {
        const t = $("#dinstr"); if (t) { t.value = o.instruction || `${o.title}\n${o.detail || ""}`; t.focus(); }
        $("#instrbox")?.scrollIntoView({ behavior: "smooth", block: "center" });
      }
      toast("Đã điền phương án — xem lại rồi bấm nút bên dưới để chạy tiếp");
    },
    advise: async () => {
      const j = await post(`/api/runs/${encodeURIComponent(runId)}/advise`, { hop: st.current_hop });
      await refresh(0); draw(); waitAdvise(j.id);
    },
    resumeInstr: async () => {
      const text = ($("#dinstr")?.value || "").trim();
      if (!text) return toast("Nhập chỉ dẫn cho agent (hoặc chọn một phương án)", true);
      const mc = +($("#dmc")?.value || 0) || undefined;
      await post(`/api/runs/${encodeURIComponent(runId)}/decide`, { hop: st.current_hop, instruction: text, agent: "claude-code", max_cost: mc });
      toast("Đã giao chỉ dẫn — agent đang làm tiếp"); await refresh(0); draw(); loop();
    },
    resumeWaive: async () => {
      const gates = [...main.querySelectorAll("input[data-waive]")].filter((x) => x.checked).map((x) => x.dataset.waive);
      const reason = ($("#wreason")?.value || "").trim();
      if (!gates.length) return toast("Chọn ít nhất một bước kiểm tra để bỏ qua", true);
      if (!reason) return toast("Ghi lý do bỏ qua — lý do sẽ đưa vào báo cáo cho khách", true);
      const risks = gates.map((g) => `• ${(GATES[g] || [g])[0]}: ${(GATE_RISK[g] || ["", ""])[1]}`).join("\n");
      if (!confirm(`Bỏ qua ở chặng ${st.current_hop}:\n${risks}\n\nChặng sẽ được commit dù các bước này không đạt. Rủi ro được ghi vào báo cáo cho khách. Tiếp tục?`)) return;
      await post(`/api/runs/${encodeURIComponent(runId)}/decide`, { hop: st.current_hop, waive: gates.map((g) => ({ gate: g, reason })) });
      toast("Đã ghi quyết định — đang chạy tiếp"); await refresh(0); draw(); loop();
    },
    approve: async (b) => {
      const ok = b.dataset.v === "1";
      if (ok && !confirm("Chấp nhận khác biệt này? Nó sẽ được ghi nhận và đưa vào báo cáo cho khách.")) return;
      try { await post(`/api/runs/${runId}/approve`, { approval_id: b.dataset.id, approve: ok, note: notes[b.dataset.id] || "" }); toast(ok ? "Đã chấp nhận" : "Đã từ chối"); await refresh(0); draw(); }
      catch (e) { toast(e.message, true); }
    },
  };
  const waitAdvise = async (jobId) => {
    while (alive(rid)) {
      await sleep(2500);
      let j; try { j = await api(`/api/jobs/${encodeURIComponent(jobId)}`); } catch (e) { return; }
      if (j.state !== "running") {
        if (j.state === "error") toast(j.error || "Agent phân tích không thành công", true);
        await refresh(0); if (alive(rid)) draw(); return;
      }
    }
  };
  let looping = false;
  const loop = async () => {
    if (looping) return; looping = true;
    try {
      while (alive(rid)) {
        const active = st && (st.state === "running" || st.state === "starting");
        const pend = st && (st.pending_approvals || []).length;
        if (st && !active) break;
        const typing = document.activeElement && document.activeElement.matches("input[data-note]");
        await refresh(pend ? 0 : 20);
        if (!alive(rid)) return;
        if (!typing) draw();
        if (pend) await sleep(3000);
      }
    } catch (e) { toast(e.message, true); } finally { looping = false; }
  };
  await refresh(0);
  if (!alive(rid)) return;
  draw();
  if (st.advise_job) waitAdvise(st.advise_job);
  loop();
}

function decidePanel(st, cur, name, runId, opts) {
  const hop = st.current_hop || "";
  const failing = (cur.gates || []).filter((g) => !g.ok && !g.waived);
  const dec = st.decisions || {};
  const prevInstr = (dec.instructions || {})[hop] || "";
  const prevWaive = ((dec.waivers || {})[hop] || []).map((w) => w.gate);
  const fromAdvice = !(cur.agent && (cur.agent.options || []).length) && st.advice;
  if (st.state === "error") {
    return `<section class="panel attention"><h2>Lần chạy gặp lỗi</h2><div style="font-size:14px">${esc(st.message || "")}</div>
      <div class="actions"><button class="btn primary" data-act="resume">Chạy tiếp</button><a class="btn" href="${P(name)}/report/${esc(runId)}">Xem báo cáo kỹ thuật</a></div></section>`;
  }
  const optCards = opts.length ? opts.map((o, i) => `<div class="opt"><div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap">
      <b>${esc(o.title)}</b><span class="badge ${RISK_BADGE[o.risk_level] || "b-gray"}">Rủi ro: ${esc(o.risk_level || "?")}</span></div>
      ${o.detail ? `<div style="font-size:13px">${esc(o.detail)}</div>` : ""}
      ${o.risk ? `<div class="muted" style="font-size:13px">⚠ ${esc(o.risk)}</div>` : ""}
      <div><button class="btn sm ${o.kind === "waive" ? "warn-outline" : "primary"}" data-act="pickOption" data-i="${i}">${o.kind === "waive" ? "Chọn: bỏ qua bước kiểm tra" : "Chọn phương án này"}</button></div></div>`).join("")
    : `<div class="muted" style="font-size:14px">Agent chưa đưa ra phương án (thường do hết lượt / hạn mức).</div>`;
  return `<section class="panel attention" id="decide">
    <h2>Chặng ${esc(hop)} chưa đạt — chọn cách để tiếp tục</h2>
    <div style="font-size:14px">${st.state === "needs_agent" ? "Lần chạy này đang tắt agent." : "Agent chưa tự sửa được."}
      Bước không đạt: ${failing.length ? failing.map((g) => `<span class="badge b-bad">${esc((GATES[g.name] || [g.name])[0])}</span>`).join(" ") : "(xem log)"}
      — mỗi cách dưới đây đều cho chạy tiếp, bạn quyết định dựa trên rủi ro.</div>

    <div class="lbl-sm">1. Phương án ${fromAdvice ? "agent phân tích đề xuất" : "agent đề xuất"}</div>
    ${fromAdvice && st.advice.analysis ? `<details><summary>Phân tích của agent</summary><div class="md" style="font-size:13px">${md(st.advice.analysis)}</div></details>` : ""}
    <div class="opts-grid">${optCards}</div>
    <div class="actions"><button class="btn sm" data-act="advise" ${st.advise_job ? "disabled data-busy" : ""}>${st.advise_job ? "Agent đang phân tích…" : opts.length ? "Nhờ agent phân tích lại" : "Nhờ agent phân tích và đề xuất phương án"}</button>
      <span class="muted" style="font-size:12px">Agent chỉ đọc code, không sửa — mất 1–3 phút.</span></div>

    <div class="lbl-sm" id="instrbox">2. Giao chỉ dẫn cho agent rồi chạy tiếp</div>
    <textarea id="dinstr" rows="4" style="min-height:96px;font-family:inherit" placeholder="Ví dụ: Thay package X bằng Y theo UPGRADING.md; nếu test khác ở trang /reports do định dạng ngày thì đề xuất chấp nhận khác biệt…">${esc(prevInstr)}</textarea>
    <div class="actions"><label class="f" style="flex-direction:row;align-items:center;gap:6px">Hạn mức chặng này <input id="dmc" type="number" step="1" value="${esc(((st.options || {}).max_cost || 5) * 2)}" style="width:80px;min-height:34px"> USD quy đổi</label>
      <button class="btn primary" data-act="resumeInstr">Giao agent và chạy tiếp</button></div>

    <div class="lbl-sm" id="waivebox">3. Chấp nhận rủi ro: bỏ qua bước kiểm tra không đạt ở chặng này</div>
    ${failing.length ? `<div class="list" style="border:1px solid var(--line2);border-radius:8px">${failing.map((g) => { const R = GATE_RISK[g.name] || ["?", ""];
      return `<label class="it" style="cursor:pointer"><input type="checkbox" data-waive="${esc(g.name)}" ${prevWaive.includes(g.name) ? "checked" : ""} style="width:18px;height:18px;margin-top:2px">
        <span><b>${esc((GATES[g.name] || [g.name])[0])}</b> <span class="badge ${RISK_BADGE[R[0]] || "b-gray"}">rủi ro ${esc(R[0])}</span><br><span style="font-size:13px">${esc(R[1])}</span></span></label>`; }).join("")}</div>
      <input id="wreason" type="text" placeholder="Lý do (bắt buộc, đưa vào báo cáo cho khách) — vd: package X chưa có bản vá, khách đồng ý theo dõi">
      <div class="actions"><button class="btn warn-outline" data-act="resumeWaive">Bỏ qua các bước đã chọn và chạy tiếp</button></div>`
      : `<div class="muted" style="font-size:13px">Không xác định được bước nào không đạt — dùng cách 2 hoặc 4.</div>`}

    <div class="lbl-sm">4. Tự sửa rồi chạy tiếp</div>
    <div style="font-size:14px">Mở bản sao làm việc, sửa code (không sửa thư mục test), lưu file, rồi bấm nút. Harness chỉ chạy lại các bước kiểm tra.</div>
    <div class="actions"><button class="btn sm" data-act="openCode" data-path="${esc(st.workspace || "")}">Mở bằng VS Code</button><button class="btn sm" data-act="resume">Tôi đã sửa — chạy tiếp</button>
      <a class="btn sm ghost" href="${P(name)}/report/${esc(runId)}">Xem báo cáo kỹ thuật</a></div>
  </section>`;
}

/* ------------------------------------------------------------------ bước 5: báo cáo */
let reportLang = "vi";
async function pageReport(rid, name, d, runId) {
  const runs = d.runs;
  if (!runs.length) { main.innerHTML = nextBanner(name, d, "report") + `<div class="panel empty">Chưa có lần nâng cấp nào. <a href="${P(name)}/run">Tới bước Nâng cấp →</a></div>`; return; }
  runId = runId || (runs.find((r) => r.state === "done") || runs[0]).run_id;
  const r = await api(`/api/runs/${encodeURIComponent(runId)}/report`);
  if (!alive(rid)) return;
  const run = runs.find((x) => x.run_id === runId) || {};
  const rj = r.report_json || { hops: [], findings: [], accepted_diffs: [] };
  const total = rj.hops.reduce((s, h) => s + ((h.agent && h.agent.cost_usd) || 0), 0);
  const mins = Math.round(rj.hops.reduce((s, h) => s + (h.seconds || 0), 0) / 60);
  const kinds = { deploy: "Cần làm khi triển khai", bug: "Lỗi sẵn có (giữ nguyên)", decision: "Quyết định kỹ thuật", risk: "Rủi ro" };
  const cust = r.customer[reportLang];
  const busy = runningJob(d, ["report"]);
  main.innerHTML = nextBanner(name, d, "report") + `<div class="head"><div><h1>Báo cáo</h1>
    <div class="sub">Lần chạy <select id="runsel" style="width:auto;min-height:32px;padding:4px 8px">${runs.map((x) => `<option ${x.run_id === runId ? "selected" : ""} value="${esc(x.run_id)}">${esc(x.run_id)} — ${esc((RUNSTATE[x.state] || [0, x.state])[1])}</option>`).join("")}</select></div></div></div>
    <div id="job"></div>
    ${checklist([
      { done: run.state === "done", title: "1. Nâng cấp hoàn tất", desc: "Lần chạy này chưa xong — báo cáo soạn lúc này chỉ là tạm thời.",
        body: `<a class="btn" href="${P(name)}/run/${esc(runId)}">Xem lần chạy</a>` },
      { done: !!cust, title: "2. Soạn báo cáo cho khách", always: true,
        desc: "Agent đọc báo cáo kỹ thuật, các phát hiện và thay đổi code để soạn. Không bịa số liệu — thiếu sẽ ghi [cần bổ sung]. Mất 1–3 phút.",
        body: `<div class="actions"><div class="seg"><button class="${reportLang === "vi" ? "on" : ""}" data-act="lang" data-v="vi">Tiếng Việt</button><button class="${reportLang === "ja" ? "on" : ""}" data-act="lang" data-v="ja">日本語</button></div>
          <button class="btn ${cust ? "" : "primary"}" data-act="gen" ${busy ? "disabled data-busy" : ""}>${cust ? "Soạn lại" : "Cho agent soạn báo cáo"}</button></div>` },
      { done: false, title: "3. Đọc duyệt rồi gửi khách", desc: "Đọc kỹ, sửa nếu cần (mở file bằng VS Code), rồi tải về hoặc copy.",
        body: cust ? `<div class="actions"><button class="btn" data-act="openCode" data-path="${esc(cust.path)}">Mở bằng VS Code để sửa</button><button class="btn" data-act="download">Tải file .md</button><button class="btn" data-act="copy">Copy nội dung</button></div>` : "" },
    ])}
    <div class="grid g4">
      <div class="tile"><span class="k">Chặng đã xong</span><span class="v">${rj.hops.filter((h) => h.commit).length} / ${rj.hops.length}</span></div>
      <div class="tile"><span class="k">Thay đổi code</span><span class="v" style="font-size:15px">${esc(r.shortstat || "—")}</span><span class="s">không tính composer.lock, test</span></div>
      <div class="tile"><span class="k">Thời gian chạy</span><span class="v">~${mins} phút</span></div>
      <div class="tile"><span class="k">Chi phí agent</span><span class="v">~$${total.toFixed(2)}</span><span class="s">quy đổi, trừ vào hạn mức gói</span></div></div>
    ${cust ? `<section class="panel"><div class="head"><h2>Báo cáo cho khách (${reportLang === "ja" ? "日本語" : "Tiếng Việt"})</h2><span class="muted mono" style="font-size:12px">${esc(cust.path)}</span></div><div class="md">${md(cust.text)}</div></section>` : ""}
    <div class="row">
      <section class="panel"><h2>Phát hiện của agent</h2>${rj.findings.length ? Object.keys(kinds).map((k) => { const f = rj.findings.filter((x) => x.kind === k); return f.length ? `<div><b style="font-size:13px">${kinds[k]}</b>${f.map((x) => `<div style="font-size:14px">• ${esc(x.text)}</div>`).join("")}</div>` : ""; }).join("") : `<div class="muted">Không có.</div>`}</section>
      <section class="panel"><h2>Khác biệt đã chấp nhận</h2>${(rj.accepted_diffs || []).length ? rj.accepted_diffs.map((a) => `<div style="font-size:14px">• <span class="mono">${esc(a.hop)}</span>: ${esc(a.reason)}</div>`).join("") : `<div class="muted">Không có.</div>`}</section></div>
    <section class="panel" id="deliver"><h2>Đưa kết quả về repo của bạn</h2><div class="muted" style="font-size:13px">Đang đọc thông tin git…</div></section>
    <details class="panel"><summary>Báo cáo kỹ thuật đầy đủ</summary><div class="md">${md(r.report_md || "")}</div></details>`;
  $("#runsel").addEventListener("change", (e) => (location.hash = `${P(name)}/report/${e.target.value}`));
  loadDeliver(rid, runId);
  handlers = {
    ...openHandlers,
    lang: (b) => { reportLang = b.dataset.v; pageReport(rid, name, d, runId); },
    gen: () => startJob(`/api/runs/${runId}/customer-report`, { lang: reportLang }, rid, () => route()),
    copy: () => { navigator.clipboard && navigator.clipboard.writeText(cust.text); toast("Đã copy"); },
    ...deliverHandlers(rid, runId),
    download: () => {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([cust.text], { type: "text/markdown" }));
      a.download = `bao-cao-${name}-${reportLang}.md`; a.click(); URL.revokeObjectURL(a.href);
    },
  };
  resumeRunningJob(d, ["report"], rid, () => route());
}

/* ------------------------------------------------------------------ đưa kết quả về repo (không push) */
const DELIVER_CHECKS = [
  ["diff", "Đã đọc lại các thay đổi code (nhất là phần agent sửa) và các khác biệt đã chấp nhận"],
  ["tested", "Đã chạy thử bản nâng cấp (trên máy hoặc staging) và kiểm thử các luồng nghiệp vụ chính"],
  ["deploy", "Đã xử lý các mục “Cần làm khi triển khai” trong báo cáo (biến .env mới, PHP trên server…)"],
];
function deliverChecks(runId) {
  try { return JSON.parse(localStorage.getItem("tms-deliver:" + runId) || "{}"); } catch (e) { return {}; }
}
function saveDeliverChecks(runId, v) { try { localStorage.setItem("tms-deliver:" + runId, JSON.stringify(v)); } catch (e) { /* trình duyệt chặn lưu */ } }

const codeBlock = (id, text) => `<div class="cmd"><pre class="code" id="${id}">${esc(text)}</pre><button class="btn sm" data-act="copyCmd" data-id="${id}">Copy</button></div>`;

async function loadDeliver(rid, runId, base) {
  const box = document.getElementById("deliver");
  if (!box) return;
  let d;
  try { d = await api(`/api/runs/${encodeURIComponent(runId)}/deliver${base ? "?base=" + encodeURIComponent(base) : ""}`); }
  catch (e) { box.innerHTML = `<h2>Đưa kết quả về repo của bạn</h2><div class="callout bad">${esc(e.message)}</div>`; return; }
  if (!alive(rid)) return;
  box._data = d;
  const head = `<h2>Đưa kết quả về repo của bạn</h2>
    <div class="muted" style="font-size:13px">Tạo một nhánh mới trong repo của bạn chứa các commit nâng cấp. Không đụng tới nhánh hay file đang mở. <b>Không tự push</b> — bạn tự đẩy lên và mở Pull Request.</div>`;
  if (!d.ok) { box.innerHTML = head + `<div class="callout bad">${esc(d.error || "Không đọc được thông tin git")}</div>`; return; }
  const checks = deliverChecks(runId);
  const auto = [[d.run_state === "done", "Lần chạy đã hoàn tất (mọi chặng qua đủ các bước kiểm tra)"],
                [Object.keys(d.customer_reports).length > 0, "Đã soạn báo cáo cho khách (dùng làm nội dung Pull Request)"]];
  const allChecked = DELIVER_CHECKS.every(([k]) => checks[k]);
  const canCreate = d.run_state === "done" && allChecked && !d.delivered;
  const baseSel = (d.delivered && d.delivered.base) || base || d.base_default;
  box.innerHTML = head + `
    <div class="lbl-sm" style="margin-top:6px">Trước khi đưa về</div>
    <div class="checks">${auto.map(([ok, t]) => `<div class="c"><b style="color:${ok ? "var(--ok)" : "var(--warn-ink)"}">${ok ? "✓" : "!"}</b><span>${esc(t)}</span></div>`).join("")}
      ${DELIVER_CHECKS.map(([k, t]) => `<label class="c" style="cursor:pointer"><input type="checkbox" data-dcheck="${k}" ${checks[k] ? "checked" : ""} style="width:16px;height:16px;margin:2px 0 0"><span>${esc(t)}${k === "deploy" && d.deploy_findings.length ? ` (${d.deploy_findings.length} mục)` : ""}</span></label>`).join("")}</div>
    <div class="grid g2" style="margin-top:6px">
      <div class="kv"><span>Repo của bạn</span><span>${esc(d.target_repo)}</span></div>
      <div class="kv"><span>Remote</span><span>${esc(d.target_remote || "(không có)")}</span></div>
      <div class="kv"><span>Nhánh đang mở</span><span>${esc(d.target_branch)}${d.target_dirty ? " · có thay đổi chưa commit (không bị ảnh hưởng)" : ""}</span></div>
      <div class="kv"><span>Thay đổi code</span><span>${esc(d.shortstat || "—")}</span></div></div>
    <details><summary>${d.harness_commits.length} commit nâng cấp sẽ đưa về</summary><pre class="code">${esc(d.harness_commits.map((c) => `${c.sha}  ${c.subject}`).join("\n"))}</pre></details>
    ${d.extra_commits.length ? `<div class="callout warn"><div class="txt"><b class="t">Kèm ${d.extra_commits.length} commit bộ test đối chiếu chưa có trên remote</b>
      <span>Nhánh mới chứa cả các commit này (bộ test + kết quả mẫu). Nên giữ lại làm test hồi quy; nếu khách không muốn có trong repo, cần tách ra trước khi push.</span>
      <span class="mono" style="font-size:12px">${d.extra_commits.map((c) => esc(`${c.sha} ${c.subject}`)).join("<br>")}</span></div></div>` : ""}
    ${d.delivered ? `<div class="callout ok"><div class="txt"><b>Đã tạo nhánh <span class="mono">${esc(d.delivered.branch)}</span> (${esc(d.delivered.head)}) lúc ${esc((d.delivered.at || "").replace("T", " "))}</b>
        <span>Việc tiếp theo do bạn làm: chạy thử trên nhánh, đẩy lên, mở Pull Request.</span></div></div>` : `
    <div class="grid g2">
      <label class="f">Tên nhánh mới<input id="dbranch" type="text" class="mono" value="${esc(d.suggest_branch)}"></label>
      <label class="f">Nhánh đích của Pull Request<select id="dbase">${[...new Set([d.base_default, ...d.remote_branches])].map((b) => `<option ${b === baseSel ? "selected" : ""}>${esc(b)}</option>`).join("")}</select></label></div>
    <label style="display:flex;gap:8px;align-items:center;font-size:14px"><input id="dreset" type="checkbox" checked> Đổi tác giả các commit nâng cấp thành <span class="mono">${esc(d.git_user)}</span> (thay cho upgrade-harness)</label>
    <label style="display:flex;gap:8px;align-items:center;font-size:14px"><input id="dstrip" type="checkbox"> Bỏ dòng “Co-Authored-By: Claude” trong message commit (nếu quy định với khách không ghi nhận AI)</label>
    <div class="actions"><button class="btn primary" data-act="deliverCreate" ${canCreate ? "" : "disabled"}>Tạo nhánh trong repo</button>
      <span class="muted" style="font-size:13px">${d.run_state !== "done" ? "Lần chạy chưa hoàn tất." : allChecked ? "" : "Tích đủ các mục “Trước khi đưa về” để tạo nhánh."}</span></div>`}
    ${d.commands ? `<div class="lbl-sm" style="margin-top:6px">${d.delivered ? "Lệnh tiếp theo" : "Sau khi tạo nhánh, các lệnh tiếp theo"}</div>
      <div style="font-size:13px">1. Chạy thử trên nhánh mới</div>${codeBlock("cmd-test", d.commands.test)}
      <div style="font-size:13px">2. Đẩy nhánh lên remote</div>${codeBlock("cmd-push", d.commands.push)}
      <div style="font-size:13px">3. Mở Pull Request (cần GitHub CLI <span class="mono">gh</span>)${Object.keys(d.customer_reports).length ? " — dùng báo cáo cho khách làm nội dung" : ""}</div>${codeBlock("cmd-pr", d.commands.pr)}
      <div class="actions">${d.commands.compare_url ? `<a class="btn" href="${esc(d.commands.compare_url)}" target="_blank" rel="noopener">Mở trang tạo Pull Request trên GitHub ↗</a>` : ""}
        <button class="btn" data-act="openCode" data-path="${esc(d.target_repo)}">Mở repo bằng VS Code</button></div>` : ""}`;
  box.querySelectorAll("input[data-dcheck]").forEach((cb) => cb.addEventListener("change", () => {
    const v = deliverChecks(runId); v[cb.dataset.dcheck] = cb.checked; saveDeliverChecks(runId, v); loadDeliver(rid, runId, $("#dbase")?.value);
  }));
  const sel = $("#dbase"); if (sel) sel.addEventListener("change", () => loadDeliver(rid, runId, sel.value));
}

function deliverHandlers(rid, runId) {
  return {
    copyCmd: (b) => { const t = document.getElementById(b.dataset.id)?.textContent || ""; navigator.clipboard && navigator.clipboard.writeText(t); toast("Đã copy lệnh"); },
    deliverCreate: async () => {
      const d = document.getElementById("deliver")._data;
      const branch = $("#dbranch").value.trim(), base = $("#dbase").value;
      const reset = $("#dreset").checked, strip = $("#dstrip").checked;
      if (!confirm(`Tạo nhánh "${branch}" trong\n${d.target_repo}\n\n• ${d.harness_commits.length} commit nâng cấp${d.extra_commits.length ? ` + ${d.extra_commits.length} commit bộ test` : ""}\n${reset ? "• đổi tác giả thành " + d.git_user + "\n" : ""}${strip ? "• bỏ dòng Co-Authored-By: Claude\n" : ""}\nKhông đụng nhánh/file đang mở, KHÔNG push. Tiếp tục?`)) return;
      const r = await post(`/api/runs/${encodeURIComponent(runId)}/deliver`, { branch, base, reset_author: reset, strip_coauthor: strip });
      toast(`Đã tạo nhánh ${r.branch} (${r.head})`);
      await loadDeliver(rid, runId, base);
    },
  };
}

/* ------------------------------------------------------------------ router */
async function route() {
  const rid = ++routeId;
  handlers = {};
  const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  try {
    if (!parts.length) return await pageProjects(rid);
    if (parts[0] === "new") return await pageNew(rid);
    if (parts[0] === "p" && parts[1]) {
      const name = parts[1], step = parts[2] || "setup", arg = parts[3];
      const d = await api(`/api/projects/${encodeURIComponent(name)}`);
      if (!alive(rid)) return;
      renderSteps(name, step, d);
      if (step === "setup") return pageSetup(rid, name, d);
      if (step === "survey") return pageSurvey(rid, name, d);
      if (step === "plan") return pagePlan(rid, name, d);
      if (step === "safety") return pageSafety(rid, name, d);
      if (step === "run") return arg ? await pageRun(rid, name, arg) : pageRunList(rid, name, d);
      if (step === "report") return await pageReport(rid, name, d, arg);
    }
    main.innerHTML = `<div class="panel empty">Không có trang này. <a href="#/">Về danh sách dự án</a></div>`;
  } catch (e) {
    if (alive(rid)) main.innerHTML = `<div class="callout bad"><div class="txt"><b class="t">Lỗi</b>${esc(e.message)}</div><a class="btn" href="#/">Về danh sách</a></div>`;
  }
}

function setBusy(b, on) {
  if (!b || !b.isConnected) return;
  b.disabled = on;
  if (on) b.setAttribute("data-busy", ""); else b.removeAttribute("data-busy");
  b.setAttribute("aria-busy", on ? "true" : "false");
}
function runBusy(b, fn) {
  let r;
  try { r = fn(b); } catch (err) { toast(err.message, true); return; }
  if (r && typeof r.then === "function") {
    setBusy(b, true);
    r.catch((err) => toast(err.message, true)).finally(() => setBusy(b, false));
  }
}
main.addEventListener("click", (e) => {
  const scan = e.target.closest(".fblist [data-path]");
  if (scan && handlers.pickScan) { e.preventDefault(); return runBusy(scan, handlers.pickScan); }
  const b = e.target.closest("[data-act]");
  if (!b || !main.contains(b) || b.hasAttribute("data-busy") || b.disabled) return;
  if (b.dataset.act === "cancelJob") { e.preventDefault(); return runBusy(b, () => post(`/api/jobs/${b.dataset.id}/cancel`).then(() => toast("Đã gửi lệnh huỷ"))); }
  if (b.dataset.act === "closeJob") { b.closest(".job")?.remove(); return; }
  const fn = handlers[b.dataset.act];
  if (fn) { e.preventDefault(); runBusy(b, fn); }
});
document.addEventListener("click", (e) => { const s = $("#sugg"); if (s && !e.target.closest(".pathbox")) s.hidden = true; });
window.addEventListener("hashchange", route);
loadEnv();
route();
