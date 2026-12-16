/* Video Hub 控制台 — 核心(原生 JS, 无构建)。
   本文件: 工具 → 弹层 → 全局状态 → 路由 → 外壳 → 数据轮询 → 快速跳转 → 启动。
   各视图在 view-*.js 里往 VIEWS 登记 {title, sub, icon, render(arg), refresh?, onStats?, onJobs?, badge?};
   HTML 里内联事件引用的函数必须是这些文件里的顶层函数(tests/test_frontend.py 会核对)。 */

/* ═══ 工具 ═══ */
const $ = id => document.getElementById(id);
const $$ = (sel, root) => [...(root || document).querySelectorAll(sel)];
// HTML 转义: 文本节点与单/双引号属性值里都安全(标题/UP主名是站外输入)
function esc(s) { return String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c])); }
// 内容没变就不重写 DOM: 定时轮询不打断滚动/选中/输入
function setHtml(el, html) { if (el && el._h !== html) { el.innerHTML = html; el._h = html; } }
const pad2 = n => String(n).padStart(2, "0");
function fmtDur(s) { s = Math.round(s || 0); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
  return (h ? h + ":" + pad2(m) : m) + ":" + pad2(s % 60); }
function fmtNum(n) { return n >= 1e4 ? (n / 1e4).toFixed(n >= 1e5 ? 0 : 1) + "万" : String(n || 0); }
function fmtTime(t) { const d = new Date(t * 1000); return `${d.getMonth() + 1}/${d.getDate()} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`; }
function fmtClock(t) { const d = new Date(t * 1000); return `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`; }
function fmtAgo(t) { const d = Date.now() / 1000 - t;
  return d < 60 ? "刚刚" : d < 3600 ? Math.floor(d / 60) + " 分钟前" : d < 86400 ? Math.floor(d / 3600) + " 小时前" : fmtTime(t); }
// 时长口语化: 任务耗时用
function fmtSpan(sec) { sec = Math.max(0, Math.round(sec || 0));
  return sec < 60 ? sec + " 秒" : sec < 3600 ? `${Math.floor(sec / 60)} 分 ${sec % 60} 秒` : `${Math.floor(sec / 3600)} 小时 ${Math.floor(sec % 3600 / 60)} 分`; }
function fmtSize(b) { return !b ? "—" : b >= 1e9 ? (b / 1e9).toFixed(2) + " GB" : (b / 1e6).toFixed(b >= 1e7 ? 0 : 1) + " MB"; }
function fmtPoll(sec) { return sec == null ? "未启用" : sec < 60 ? "马上" : sec >= 3600
  ? `${Math.floor(sec / 3600)} 小时${Math.round(sec % 3600 / 60) ? " " + Math.round(sec % 3600 / 60) + " 分" : ""}` : `${Math.ceil(sec / 60)} 分钟`; }
function toLocalInput(ts) { if (!ts) return ""; const d = new Date(ts * 1000);
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`; }
function splitList(s) { return String(s || "").split(/[,，]/).map(x => x.trim()).filter(Boolean); }

const ICONS = {
  home: '<path d="M3 11 12 3l9 8"/><path d="M5 10v10h5v-6h4v6h5V10"/>',
  layers: '<path d="m12 3 9 5-9 5-9-5Z"/><path d="m3 13 9 5 9-5"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 3h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
  scissors: '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M20 4 8.1 15.9M14.5 14.5 20 20M8.1 8.1 12 12"/>',
  film: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4"/>',
  chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  rss: '<path d="M4 11a9 9 0 0 1 9 9M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1"/>',
  send: '<path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/>',
  pulse: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
  sliders: '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
  refresh: '<path d="M3 12a9 9 0 0 1 15-6.7L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-15 6.7L3 16"/><path d="M3 21v-5h5"/>',
  download: '<path d="M12 3v12M7 10l5 5 5-5M4 21h16"/>',
  play: '<path d="m7 4 13 8-13 8Z"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
  skip: '<path d="m5 4 10 8-10 8Z"/><path d="M19 5v14"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  shield: '<path d="M12 3 4 6v6c0 5 3.4 8 8 9 4.6-1 8-4 8-9V6Z"/><path d="m9 12 2 2 4-4"/>',
  moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  trash: '<path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"/>',
  ext: '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
  spark: '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9Z"/><path d="M19 15v4M17 17h4"/>',
  msg: '<path d="M21 15a2 2 0 0 1-2 2H8l-5 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2Z"/>',
  tool: '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18v3h3l6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-2.4Z"/>',
  check: '<path d="m5 12 5 5L20 7"/>',
  image: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-5-5L5 21"/>',
  inbox: '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5h13L22 12v6a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-6Z"/>',
  left: '<path d="m15 18-6-6 6-6"/>', right: '<path d="m9 18 6-6-6-6"/>',
  save: '<path d="M5 3h11l5 5v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Z"/><path d="M8 3v6h8M8 21v-7h8v7"/>',
  bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 8 3 8H3s3-1 3-8M10 21h4"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="m11 12 9-9M17 6l3 3M14 9l2 2"/>',
  copy: '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  alert: '<path d="M12 3 2 20h20Z"/><path d="M12 10v4M12 17h.01"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
};
function ic(name, cls = "") { return `<svg class="ic ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ""}</svg>`; }

async function api(path, method = "GET", body) {
  // Blob/File 原样发(封面上传); 其余按 JSON
  const raw = body instanceof Blob;
  const r = await fetch(path, {method, headers: raw ? {} : {"Content-Type": "application/json"},
    body: raw ? body : body ? JSON.stringify(body) : undefined});
  if (!r.ok) { const t = await r.text(); let d; try { d = JSON.parse(t).detail; } catch (e) {} throw new Error(typeof d === "string" ? d : t || `HTTP ${r.status}`); }
  return r.json();
}
let _toasts = [], _toastSeq = 0;
function toast(msg, kind) {
  const id = ++_toastSeq;
  _toasts.push({id, msg, kind});
  if (_toasts.length > 4) _toasts.shift();
  const draw = () => { const t = $("toast"); if (t) t.innerHTML = _toasts.map(x =>
    `<div class="toast ${x.kind || ""}"><i class="dot"></i><span>${esc(x.msg)}</span></div>`).join(""); };
  draw();
  setTimeout(() => { _toasts = _toasts.filter(x => x.id !== id); draw(); }, kind === "err" ? 6000 : 3200);
}
function busy(btn, on) { if (!btn || !btn.classList) return; btn.classList.toggle("busy", on); btn.disabled = on; }
// 包一层: 按钮转圈 + 统一报错。成功返回 fn 的结果, 失败返回 undefined
async function act(btn, fn) { busy(btn, true); try { return await fn(); } catch (e) { if (!e.shown) toast(e.message, "err"); } finally { busy(btn, false); } }
async function copyText(t) { try { await navigator.clipboard.writeText(t); toast("已复制", "ok"); } catch (e) { toast("复制失败: 浏览器未授权剪贴板", "err"); } }

/* ═══ 弹层 ═══ */
function openModal(id) { const d = $(id); if (d && !d.open) d.showModal(); }
function closeModal(id) { $(id).close(); }
function backdropClose(e) { if (e.target === e.currentTarget) e.currentTarget.close(); }
// 统一的确认/输入框。ask({title, body, ok, danger}) → true/false; 带 input:true → 字符串/null
let _ask = null;
function ask(o) {
  if (typeof o === "string") o = {title: o};
  return new Promise(res => {
    _ask = {res, input: !!o.input};
    $("askTitle").textContent = o.title || "确认";
    $("askBody").textContent = o.body || ""; $("askBody").classList.toggle("hidden", !o.body);
    const inp = $("askInput"); inp.classList.toggle("hidden", !o.input); inp.value = o.value || ""; inp.placeholder = o.placeholder || "";
    const ok = $("askOk"); ok.textContent = o.ok || "确定"; ok.className = "btn " + (o.danger ? "danger solid" : "primary");
    const d = $("askDlg"); d.onclose = () => askDone(false); d.showModal();
    setTimeout(() => (o.input ? inp : ok).focus(), 30);
  });
}
function askDone(yes) {
  const a = _ask; if (!a) return;
  _ask = null; $("askDlg").close();
  a.res(a.input ? (yes ? $("askInput").value : null) : !!yes);
}
function openLb(url, hooks) {
  if (!url) return;
  const v = $("lbv");
  v.ontimeupdate = hooks?.ontime || null; v.onloadedmetadata = hooks?.onmeta || null; v.onended = hooks?.onended || null;
  $("lb").onclose = () => { v.pause(); hooks?.onclose?.(); };     // 关窗即停播
  v.src = url; $("lb").showModal(); v.play().catch(() => {});
}

/* ═══ 全局状态 ═══ */
const STATUS = {new: ["待下载", "info"], downloaded: ["处理中", "run"], ready: ["待发布", "ok"],
                published: ["已发布", "vio"], failed: ["失败", "err"], skipped: ["已跳过", ""]};
function stName(s) { return (STATUS[s] || [s])[0]; }
function stTag(s) { const [n, c] = STATUS[s] || [s, ""]; return `<span class="tag ${c}"><i class="dot ${c}"></i>${esc(n)}</span>`; }
let S = {}, counts = {}, tids = {};
let plats = {bilibili: {name: "B站", enabled: true}}, platsReady = false;
let J = {jobs: [], progress: {}, history: []};
// 内容线: settings.line_icons 配 {slug: ["emoji", "显示名", "自定义样式(可选)"]}, 由 /api/stats 下发
const lineIcons = {}, linesSeen = new Set();
function lineLabel(l) { const [e, n] = lineIcons[l] || ["", ""]; return `${e || ""} ${n || l || "未分线"}`.trim(); }
function lineTag(l) {
  if (lineIcons[l] && lineIcons[l][2]) return `<span class="tag" style="${esc(lineIcons[l][2])}">${esc(lineLabel(l))}</span>`;
  let h = 0; for (const c of String(l || "")) h = (h * 31 + c.charCodeAt(0)) % 360;
  return `<span class="tag line" style="--h:${h}">${esc(lineLabel(l))}</span>`;
}
function drawLineList() { const el = $("linelist"); if (el) el.innerHTML = [...linesSeen].sort().map(l => `<option value="${esc(l)}">${esc(lineLabel(l))}</option>`).join(""); }
function platName(p) { return plats[p]?.name || p; }
function enabledPlats() { return Object.entries(plats).filter(([, c]) => c.enabled); }
async function ensurePlats(force) {
  if (platsReady && !force) return;
  try { plats = await api("/api/platforms"); platsReady = true; } catch (e) {}
}
function loginList() { return [["bilibili", S.login_ok], ...Object.entries(S.extra_login || {})]; }
function activeCount() { return J.jobs.filter(j => j.status === "running").length; }
// 正在处理某条目的任务(条目卡片/抽屉上的「查看任务」「终止」用)
function jobOfItem(id) {
  return J.jobs.find(j => j.status === "running" && (j.item?.id === id || j.name.endsWith(":" + id) || (j.items || []).includes(id) && J.progress[id]));
}
const JOB_KINDS = {download: "下载加工", publish: "发布", import: "处理本地稿", clip: "渲染剪辑", poll: "轮询订阅源",
                   fetch: "片库资源下载", assets: "重建资产索引"};
// 任务内部名 → 人话: download:12 → 「下载加工 #12」, publish-all → 「批量发布」
function jobTitle(name) {
  const [fam, arg = ""] = String(name).split(":");
  if (name === "download") return "批量下载加工";
  if (name === "download:auto") return "今日自动下载";
  if (name === "publish-all") return "批量发布";
  if (fam === "publish" && /^s\d+$/.test(arg)) return `片库上传 · 剧 #${arg.slice(1)}`;
  if (fam === "fetch" && arg.startsWith("follow")) return "追更检查" + (arg.length > 6 ? ` · 剧 #${arg.slice(6)}` : "");
  if (fam === "fetch") return `片库资源下载 · 剧 #${arg.replace(/^s/, "")}`;
  if (fam === "import" && /^s\d+$/.test(arg)) return `片库分集处理 · 剧 #${arg.slice(1)}`;
  if (arg === "batch") return `${fam === "publish" ? "发布" : "下载加工"} · 所选条目`;
  const base = JOB_KINDS[fam] || name;
  return /^\d+$/.test(arg) ? `${base} #${arg}` : base;
}

/* ═══ 路由 ═══ */
const VIEWS = {};
const NAV = [["工作台", ["dashboard", "jobs"]], ["内容", ["queue", "library", "studio", "shows"]],
             ["运营", ["insights"]], ["配置", ["sources", "platforms", "settings"]]];
let view = "", viewArg = "";
function parseHash() {
  const [v, ...a] = String((typeof location !== "undefined" && location.hash) || "").replace(/^#\/?/, "").split("/");
  return [VIEWS[v] ? v : "dashboard", a.join("/")];
}
function go(v, arg) {
  const h = "#/" + v + (arg ? "/" + arg : "");
  if (typeof location !== "undefined" && location.hash !== h) location.hash = h;
  route(v, arg || "");
}
function route(v, arg) {
  if (v === undefined) [v, arg] = parseHash();
  if (!VIEWS[v]) v = "dashboard";
  if (VIEWS[v].normArg) arg = VIEWS[v].normArg(arg);
  const key = v + "/" + arg;
  if (route._k === key) return;
  const same = view === v;
  route._k = key; view = v; viewArg = arg;
  closeDrawer();
  $("title").textContent = VIEWS[v].title;
  setCrumb(VIEWS[v].sub || "");
  renderNav();
  // 同一视图只换参数(如任务中心切换选中任务): 视图自己局部更新, 不整页重画
  if (same && VIEWS[v].rearg) return VIEWS[v].rearg(arg);
  VIEWS[v].render(arg);
  const vw = $("view"); if (vw) vw.scrollTop = 0;
}
function setCrumb(t) { $("crumb").textContent = t || ""; }

/* ═══ 外壳: 侧栏 / 脚注 / 顶栏 ═══ */
function renderNav() {
  setHtml($("nav"), NAV.map(([grp, ids]) => `<div class="grp">${grp}</div>` + ids.filter(v => VIEWS[v]).map(v => {
    const b = VIEWS[v].badge?.();
    return `<a class="${view === v ? "on" : ""}" onclick="go('${v}')">${ic(VIEWS[v].icon)}<span>${VIEWS[v].title}</span>${b && b.n ? `<span class="n ${b.cls || ""}">${b.n}</span>` : ""}</a>`;
  }).join("")).join(""));
}
function renderFoot() {
  const ls = loginList(), bad = ls.filter(([, ok]) => ok === false).length;
  setHtml($("foot"),
    `<a onclick="go('platforms')" title="平台登录态"><span>登录态</span><b class="${bad ? "c-err" : ""}">${bad ? bad + " 个失效" : ls.length + " 个正常"}</b></a>
     <a onclick="go('dashboard')" title="下载目录所在磁盘"><span>磁盘可用</span><b class="${S.disk_free_gb < 15 ? "c-warn" : ""}">${S.disk_free_gb ?? "—"} GB</b></a>
     <a onclick="go('settings')" title="自动轮询"><span>下轮轮询</span><b>${fmtPoll(S.next_poll_in)}</b></a>`);
}
function drawTop() {
  $("refreshBtn").innerHTML = ic("refresh");
  $("themeBtn").innerHTML = ic(document.documentElement.dataset.theme === "dark" ? "sun" : "moon");
}
function toggleTheme() {
  const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("vh-theme", t); } catch (e) {}
  drawTop();
}
async function refreshAll(btn) {
  await act(btn, async () => { await Promise.all([loadStats(), pollJobs()]); await VIEWS[view].refresh?.(); });
}

/* ═══ 数据轮询 ═══ */
async function loadStats() {
  S = await api("/api/stats");
  counts = S.counts || {};
  Object.assign(lineIcons, S.line_icons || {});
  Object.keys(S.line_icons || {}).forEach(l => linesSeen.add(l));
  renderNav(); renderFoot();
  VIEWS[view]?.onStats?.();
}
let _histAt = 0, _prevProg = new Set(), _wasActive = false, _prevRunning = new Set();
async function loadHistory() {
  _histAt = Date.now();
  try { J.history = (await api("/api/job-history?limit=120")).history || []; } catch (e) {}
}
// 卡片/抽屉上的单条实时进度(下载/转写/烧录/配音/投递): 元素 id = prog-<条目id> / dprog-<条目id>
function drawProgress() {
  $$("[id^=prog-],[id^=dprog-]").forEach(e => { e.innerHTML = ""; e._h = ""; e.classList.add("hidden"); });
  for (const [id, p] of Object.entries(J.progress)) for (const eid of [`prog-${id}`, `dprog-${id}`]) {
    const el = $(eid); if (!el) continue;
    el.classList.remove("hidden");
    setHtml(el, `<span>${esc(p.stage)}${p.pct != null ? " " + Math.round(p.pct * 100) + "%" : ""} <span class="faint">${esc(p.detail || "")}</span></span>
      <div class="bar ${p.pct == null ? "ind" : ""}"><i style="${p.pct != null ? `width:${Math.round(p.pct * 100)}%` : ""}"></i></div>`);
  }
}
async function pollJobs() {
  try {
    const [{jobs}, {progress}] = await Promise.all([api("/api/jobs"), api("/api/progress")]);
    J.jobs = jobs || []; J.progress = progress || {};
    const running = new Set(J.jobs.filter(j => j.status === "running").map(j => j.id));
    const n = running.size, active = n > 0 || Object.keys(J.progress).length > 0;
    // 单条加工完成(进度键消失)或有任务收尾 → 触发各视图软刷新, 不必等全部空闲
    const curIds = new Set(Object.keys(J.progress).map(Number));
    const finished = [..._prevProg].some(x => !curIds.has(x)) || [..._prevRunning].some(x => !running.has(x)) || (_wasActive && !active);
    _prevProg = curIds; _prevRunning = running; _wasActive = active;
    if (finished || Date.now() - _histAt > (view === "jobs" ? 10000 : 30000)) await loadHistory();
    const pill = $("jobsPill");
    if (pill) { pill.classList.toggle("live", n > 0); pill.firstElementChild?.classList.toggle("live", n > 0);
      $("jobsPillText").textContent = n ? `${n} 个任务在跑` : "空闲"; }
    renderNav(); drawProgress();
    VIEWS[view]?.onJobs?.(finished);
    if (finished) {
      await loadStats();
      await VIEWS[view]?.refresh?.(true);
      if (typeof drawerSoftRefresh === "function") drawerSoftRefresh();
    }
  } catch (e) {}
}

/* ═══ 快速跳转(⌘K) ═══ */
let _palSel = 0, _palRows = [];
function paletteRows(q) {
  const rows = NAV.flatMap(([grp, ids]) => ids.filter(v => VIEWS[v]).map(v => ({icon: VIEWS[v].icon, name: VIEWS[v].title, hint: grp, run: () => go(v)})));
  rows.push(
    {icon: "rss", name: "轮询订阅源", hint: "操作", run: () => doPoll()},
    {icon: "download", name: "下载加工全部待下载", hint: "操作", run: () => doDownloadAll()},
    {icon: "play", name: "发布全部待发布", hint: "操作", run: () => doPublishAll(false)},
    {icon: "plus", name: "新建本地稿件", hint: "操作", run: () => openImport()},
    {icon: "msg", name: "投喂验证码", hint: "操作", run: () => openVerifyCode()},
    {icon: "moon", name: "切换明暗主题", hint: "操作", run: () => toggleTheme()});
  const k = q.trim().toLowerCase();
  const hit = k ? rows.filter(r => r.name.toLowerCase().includes(k)) : rows;
  if (k) hit.push({icon: "search", name: `在内容队列搜索「${q.trim()}」`, hint: "搜索", run: () => queueSearch(q.trim())},
                  {icon: "folder", name: `在素材库全文搜索「${q.trim()}」`, hint: "搜索", run: () => librarySearch(q.trim())});
  return hit;
}
function openPalette() { $("palQ").value = ""; _palSel = 0; drawPalette(); openModal("palette"); setTimeout(() => $("palQ").focus(), 30); }
function drawPalette() {
  _palRows = paletteRows($("palQ").value || "");
  _palSel = Math.min(_palSel, Math.max(0, _palRows.length - 1));
  $("palList").innerHTML = _palRows.map((r, i) =>
    `<a class="${i === _palSel ? "on" : ""}" onclick="paletteRun(${i})">${ic(r.icon)}<span>${esc(r.name)}</span><small>${r.hint}</small></a>`).join("");
}
function paletteRun(i) { const r = _palRows[i]; if (!r) return; closeModal("palette"); r.run(); }
function paletteKey(e) {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); _palSel = (_palSel + (e.key === "ArrowDown" ? 1 : -1) + _palRows.length) % Math.max(1, _palRows.length); drawPalette(); }
  else if (e.key === "Enter") { e.preventDefault(); paletteRun(_palSel); }
}

/* ═══ 启动 ═══ */
async function boot() {
  drawTop();
  if (typeof window !== "undefined" && window.addEventListener) window.addEventListener("hashchange", () => route());
  document.addEventListener("keydown", e => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); }
    else if (e.key === "Escape" && !$$("dialog[open]").length) closeDrawer();
    else if (!$$("dialog[open]").length && !/^(INPUT|TEXTAREA|SELECT)$/.test(e.target?.tagName || "")) {
      const box = ["qSearch", "libq", "showFind", "setQ", "jdLogQ"].map($).find(x => x && x.offsetParent !== null);
      if (e.key === "/" && box) { e.preventDefault(); box.focus(); }                       // / 聚焦当前页的搜索框
      else if (dwItem && (e.key === "ArrowLeft" || e.key === "ArrowRight")) dwNav(e.key === "ArrowLeft" ? -1 : 1);   // 详情里左右键切条目
    }
  });
  route();
  try { tids = await api("/api/tids"); } catch (e) {}
  await ensurePlats();
  await loadStats().catch(e => toast("加载失败: " + e.message, "err"));
  pollJobs();
  setInterval(pollJobs, 3000);
  setInterval(() => loadStats().catch(() => {}), 20000);
}
