/* Video Hub 控制台 — 原生 JS, 无构建。
   结构: 工具 → 状态/路由 → 外壳(侧栏/顶栏) → 总览 → 队列 → 抽屉 → 订阅源 → 平台 → 任务 → 设置 → 弹层 → 启动 */

/* ═══ 工具 ═══ */
const $ = id => document.getElementById(id);
// HTML 转义: 文本节点与单/双引号属性值里都安全(标题/UP主名是站外输入)
function esc(s) { return String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c])); }
// 内容没变就不重写 DOM: 4s 一次的轮询不打断滚动/选中/悬停
function setHtml(el, html) { if (el && el._h !== html) { el.innerHTML = html; el._h = html; } }
function fmtDur(s) { s = Math.round(s || 0); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s % 60).padStart(2, "0"); }
function fmtNum(n) { return n >= 1e4 ? (n / 1e4).toFixed(n >= 1e5 ? 0 : 1) + "万" : String(n || 0); }
function fmtDtime(t) { return new Date(t * 1000).toLocaleString("zh-CN", {month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit"}); }
function fmtAgo(t) { const d = Date.now() / 1000 - t;
  return d < 60 ? "刚刚" : d < 3600 ? Math.floor(d / 60) + " 分钟前" : d < 86400 ? Math.floor(d / 3600) + " 小时前" : fmtDtime(t); }
function fmtPoll(sec) { return sec == null ? "未启用" : sec >= 3600
  ? `${Math.floor(sec / 3600)} 小时${Math.round(sec % 3600 / 60) ? " " + Math.round(sec % 3600 / 60) + " 分" : ""}` : `${Math.ceil(sec / 60)} 分钟`; }
function toLocalInput(ts) { if (!ts) return ""; const d = new Date(ts * 1000), p = n => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`; }

const ICONS = {
  grid: '<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>',
  film: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4"/>',
  rss: '<path d="M4 11a9 9 0 0 1 9 9M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1"/>',
  send: '<path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/>',
  pulse: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
  sliders: '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
  refresh: '<path d="M3 12a9 9 0 0 1 15-6.7L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-15 6.7L3 16"/><path d="M3 21v-5h5"/>',
  download: '<path d="M12 3v12M7 10l5 5 5-5M4 21h16"/>',
  play: '<path d="m7 4 13 8-13 8Z"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 3h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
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
};
function ic(name, cls = "") { return `<svg class="ic ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ""}</svg>`; }

async function api(path, method = "GET", body) {
  // Blob/File 原样发(封面上传); 其余按 JSON
  const raw = body instanceof Blob;
  const r = await fetch(path, {method, headers: raw ? {} : {"Content-Type": "application/json"},
    body: raw ? body : body ? JSON.stringify(body) : undefined});
  if (!r.ok) { const t = await r.text(); let d; try { d = JSON.parse(t).detail; } catch {} throw new Error(typeof d === "string" ? d : t); }
  return r.json();
}
let _toasts = [], _toastSeq = 0;
function toast(msg, kind) {
  const id = ++_toastSeq;
  _toasts.push({id, msg, kind});
  if (_toasts.length > 4) _toasts.shift();
  const draw = () => { const t = $("toast"); if (t) t.innerHTML = _toasts.map(x =>
    `<div class="toast ${x.kind || ""}"><i class="dot"></i>${esc(x.msg)}</div>`).join(""); };
  draw();
  setTimeout(() => { _toasts = _toasts.filter(x => x.id !== id); draw(); }, kind === "err" ? 5200 : 3200);
}
function busy(btn, on) { if (!btn) return; btn.classList.toggle("busy", on); btn.disabled = on; }
// 包一层: 按钮转圈 + 统一报错, 少写 try/catch
async function act(btn, fn) { busy(btn, true); try { return await fn(); } catch (e) { toast(e.message, "err"); } finally { busy(btn, false); } }
function closeModal(id) { $(id).close(); }

/* ═══ 状态 ═══ */
const TABS = [["new", "待下载"], ["ready", "待发布"], ["published", "已发布"], ["failed", "失败"], ["skipped", "已跳过"]];
const TABQ = {new: "new,downloaded"};      // 待下载页同时含处理到一半的条目
const ST = {new: ["待下载", "info"], downloaded: ["处理中", "info"], ready: ["待发布", "ok"],
            published: ["已发布", "vio"], failed: ["失败", "err"], skipped: ["已跳过", ""]};
const VIEWS = {dashboard: ["总览", "流水线实时状态"], queue: ["内容队列", ""], library: ["素材库", "全文检索 · 媒体资产 · QA"],
               studio: ["创作工坊", "证据包 → AI 选段 → 确定性渲染 → 二创发布"], insights: ["数据运营", "发布日历 · 效果回流 · 选题建议"],
               shows: ["片库", "按片名找资源 · 生肉转熟肉 · 仅自己可见上传"],
               sources: ["订阅源", "轮询健康与增删"],
               platforms: ["平台", "投递矩阵 · 登录态 · 创作中心直达"], jobs: ["任务", "进行中与历史"], settings: ["设置", "保存即热更新, 写入 config/overrides.json"]};
// 内容线图标/配色: 由 settings.line_icons 配置 {slug:["emoji","显示名","badge样式(可选)"]}, stats 下发
const lineIcons = {};
const linesSeen = new Set();               // 只收真实数据里出现过的线名
function lineIcon(l) { return (lineIcons[l] || ["", l || ""])[0]; }
function lineName(l) { return (lineIcons[l] || ["", l || ""])[1] || l || "未分线"; }
function lineBadge(l) {                    // 线名哈希给柔和底色(line_icons 第三元素可覆盖)
  if (lineIcons[l] && lineIcons[l][2]) return lineIcons[l][2];
  let h = 0; for (const c of String(l || "")) h = (h * 31 + c.charCodeAt(0)) % 360;
  return `background:hsl(${h} 60% 92%);color:hsl(${h} 45% 28%)`;
}
let view = "", cur = "ready", curLine = "", tids = {}, counts = {}, S = {};
let curItems = [], hasMore = false, curTotal = 0, _qTimer = null, _loadSeq = 0, curQ = "";
let dwItem = null, dwDirty = false, dwSel = null, dwDt0 = "";
let platsInfo = {bilibili: {name: "B站", enabled: true}}, platsReady = false;
let selIds = new Set();
let curOrigin = "";                        // ""全部 | feed 订阅搬运 | local 本地原创
const ORIGINS = [["", "全部来源"], ["feed", "订阅搬运"], ["local", "本地原创"]];
function isLocal(it) { return it.platform === "local"; }
function isPrivate(it) { return !!it.series_id || it.visibility === "private"; }
let J = {running: [], recent: [], progress: {}}, _hist = [], _histAt = 0, _prevProg = new Set(), wasActive = false;
let _cfg = null, _auto = null, _autoAt = 0;
let studioItem = null, studioPlanData = null, dwPmeta = {}, dwPmetaCur = "";

/* ═══ 路由 ═══ */
function parseHash() {
  const [v, a] = String((typeof location !== "undefined" && location.hash) || "").replace(/^#\/?/, "").split("/");
  return [VIEWS[v] ? v : "dashboard", a || ""];
}
function go(v, arg) {
  const h = "#/" + v + (arg ? "/" + arg : "");
  if (typeof location !== "undefined" && location.hash !== h) location.hash = h;
  route(v, arg || "");
}
function route(v, arg) {
  if (v === undefined) [v, arg] = parseHash();
  if (v === "queue") { if (TABS.some(t => t[0] === arg)) cur = arg; arg = cur; }
  const key = v + "/" + arg;
  if (route._k === key) return;
  route._k = key; view = v;
  closeDrawer(); selIds = new Set();
  $("title").textContent = VIEWS[v][0];
  $("crumb").textContent = v === "queue" ? (TABS.find(t => t[0] === cur) || [])[1] || "" : VIEWS[v][1];
  renderNav();
  ({dashboard: renderDash, queue: renderQueue, library: renderLibrary, studio: () => renderStudio(arg),
    insights: renderInsights, shows: () => renderShows(arg), sources: renderSources, platforms: renderPlatPage,
    jobs: renderJobsView, settings: renderSettingsView})[v]();
  const vw = $("view"); if (vw) vw.scrollTop = 0;
}

/* ═══ 外壳: 侧栏 / 脚注 ═══ */
function tabCount(k) { return (TABQ[k] || k).split(",").reduce((a, s) => a + (counts[s] || 0), 0); }
function renderNav() {
  const link = (v, icon, name, n) =>
    `<a class="${view === v ? "on" : ""}" onclick="go('${v}')">${ic(icon)}<span>${name}</span>${n ? `<span class="n">${n}</span>` : ""}</a>`;
  const active = J.running.length + Object.keys(J.progress).length;
  setHtml($("nav"), link("dashboard", "grid", "总览") +
    `<div class="nav-h">内容队列</div>` +
    TABS.map(([k, n]) => `<a class="sub ${view === "queue" && cur === k ? "on" : ""}" onclick="go('queue','${k}')">
      <i class="dot ${ST[k][1]}"></i><span>${n}</span><span class="n">${tabCount(k) || ""}</span></a>`).join("") +
    `<div class="nav-h">运营</div>` +
    link("library", "folder", "素材库") + link("studio", "spark", "创作工坊") + link("insights", "pulse", "数据运营") +
    link("shows", "film", "片库") +
    link("sources", "rss", "订阅源") + link("platforms", "send", "平台") + link("jobs", "pulse", "任务", active || "") +
    `<div class="nav-h">系统</div>` + link("settings", "sliders", "设置"));
}
function loginList() { return [["bilibili", S.login_ok], ...Object.entries(S.extra_login || {})]; }
function renderFoot() {
  const ls = loginList(), bad = ls.filter(([, ok]) => ok === false).length;
  setHtml($("foot"),
    `<div class="kv"><span>登录态</span><b style="${bad ? "color:var(--err)" : ""}">${bad ? bad + " 个失效" : ls.length + " 个正常"}</b></div>
     <div class="kv"><span>磁盘可用</span><b style="${S.disk_free_gb < 15 ? "color:var(--warn)" : ""}">${S.disk_free_gb ?? "—"} GB</b></div>
     <div class="kv"><span>下轮轮询</span><b>${fmtPoll(S.next_poll_in)}</b></div>`);
}
async function loadStats() {
  S = await api("/api/stats");
  counts = S.counts || {};
  Object.assign(lineIcons, S.line_icons || {});
  Object.keys(S.line_icons || {}).forEach(l => linesSeen.add(l));
  renderNav(); renderFoot();
  if (view === "dashboard") { drawDash(); loadAuto(); }   // loadAuto 随 stats 刷新重渲: 首屏竞态自愈
  if (view === "queue") drawQueueBar();
}
async function loadAll(btn) {
  await act(btn, async () => {
    await loadStats();
    if (view === "queue") await loadItems();
    else if (view === "library") await loadLibrary();
    else if (view === "studio" && studioItem) { await loadClipList(studioItem.id); }
    else if (view === "shows") { if (showCur) await loadShow(); else await loadShows(); }
    else if (view === "sources") await renderSources();
    else if (view === "platforms") await renderPlatPage();
    else if (view === "jobs") { _histAt = 0; await pollJobs(); }
  });
}
function toggleTheme() {
  const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("vh-theme", t); } catch (e) {}
  drawTopIcons();
}
function drawTopIcons() {
  $("refreshBtn").innerHTML = ic("refresh");
  $("themeBtn").innerHTML = ic(document.documentElement.dataset.theme === "dark" ? "sun" : "moon");
}

/* ═══ 总览 ═══ */
function renderDash() {
  $("view").innerHTML = `<div class="page">
    <div class="kpis" id="kpis"></div>
    <div class="dash">
      <div class="col">
        <div class="card"><div class="card-h">快捷操作</div><div class="card-b"><div class="acts">
          <button class="act hot" onclick="doPublishAll(false,this)">${ic("play")}<b>发布全部</b><span>把待发布队列按每日限额立即投出</span></button>
          <button class="act" onclick="doPublishAll(true,this)">${ic("clock")}<b>错峰定时</b><span>按定时档位给待发布条目排期</span></button>
          <button class="act" onclick="doDownload(this)">${ic("download")}<b>下载全部</b><span>下载 → 字幕 → 配音 → 元数据</span></button>
          <button class="act" onclick="doPoll(this)">${ic("rss")}<b>轮询订阅源</b><span>拉取全部启用源的新视频</span></button>
          <button class="act" onclick="openImport()">${ic("folder")}<b>新建本地稿件</b><span>上传自己的原创视频, 按原创线处理</span></button>
          <button class="act" onclick="doVerifyCode()">${ic("msg")}<b>投喂验证码</b><span>平台短信验证时送给投递进程</span></button>
        </div></div></div>
        <div class="card"><div class="card-h">进行中 <span class="sub" id="dashJobsSub"></span><div class="grow"></div>
          <a class="btn ghost sm" onclick="go('jobs')">全部任务</a></div><div id="dashJobs"></div></div>
        <div class="card"><div class="card-h">维护</div><div class="card-b"><div class="row wrap">
          <button class="btn" onclick="doVerify(this)" title="核对已发稿件是否仍在线, 下架/退回会标出">${ic("shield")}巡检存活</button>
          <button class="btn" onclick="doReconcile(this)" title="清理已发布残留文件, 报告卡在中途态的条目">${ic("tool")}调和残留</button>
          <button class="btn" onclick="doCleanup(this)" title="清理孤儿目录 / 已跳过 / 超期失败条目的本地文件">${ic("trash")}清理文件</button>
        </div></div></div>
      </div>
      <div class="col">
        <div class="card"><div class="card-h">今日配额与资源</div><div class="card-b" id="dashQuota"></div></div>
        <div class="card"><div class="card-h">平台登录态<div class="grow"></div><a class="btn ghost sm" onclick="go('platforms')">管理</a></div>
          <div class="card-b" id="dashLogin"></div></div>
        <div class="card"><div class="card-h">自动化<div class="grow"></div><a class="btn ghost sm" onclick="go('settings')">设置</a></div>
          <div class="card-b" id="dashAuto"></div></div>
      </div>
    </div></div>`;
  drawDash(); drawDashJobs(); loadAuto();
}
function drawDash() {
  if (view !== "dashboard") return;
  const kpi = (k, sub) => `<div class="card kpi" onclick="go('queue','${k}')">
    <div class="k"><i class="dot ${ST[k][1]}"></i>${ST[k][0]}</div><div class="v">${tabCount(k)}</div><div class="s">${sub}</div></div>`;
  setHtml($("kpis"),
    kpi("new", counts.downloaded ? `其中 ${counts.downloaded} 条处理中` : "等待下载加工") +
    kpi("ready", S.local_counts?.ready ? `其中本地原创 ${S.local_counts.ready} 条` : "审核后可投递") + kpi("published", `今日 ${S.published_today ?? 0} 条`) +
    kpi("failed", "可重试或补投") + kpi("skipped", "保留去重记录"));
  const meter = (label, used, limit) => { const pct = limit ? Math.min(100, used / limit * 100) : 0;
    return `<div class="m"><div class="t"><span>${label}</span><b>${used ?? 0} / ${limit || "不限"}</b></div>
      <div class="bar ${limit && used >= limit ? "full" : ""}"><i style="width:${pct}%"></i></div></div>`; };
  setHtml($("dashQuota"), `<div class="meter">${meter("今日发布", S.published_today, S.daily_limit)}${meter("今日自动下载", S.downloaded_today, S.daily_download_limit)}</div>
    <div class="facts" style="margin-top:12px">
      <div class="f"><span>下轮轮询</span><b>${fmtPoll(S.next_poll_in)}</b></div>
      <div class="f"><span>磁盘可用</span><b style="${S.disk_free_gb < 15 ? "color:var(--warn)" : ""}">${S.disk_free_gb ?? "—"} GB</b></div>
      <div class="f"><span>队列占用</span><b>${S.downloads_gb ?? "—"} GB</b></div>
      <div class="f"><span>外网代理</span><b class="truncate" title="${esc(S.proxy || "")}">${S.proxy ? esc(S.proxy) : "未设置"}</b></div>
    </div>`);
  setHtml($("dashLogin"), `<div class="row wrap">${loginList().map(([p, ok]) =>
    `<span class="badge ${ok === true ? "ok" : ok === false ? "err" : ""}" title="${ok === true ? "已登录" : ok === false ? "未登录, 投递会失败" : "状态未知"}">
      <i class="dot ${ok === true ? "ok" : ok === false ? "err" : ""}"></i>${esc(platsInfo[p]?.name || p)}</span>`).join("") || '<span class="faint">无启用平台</span>'}</div>`);
}
async function loadAuto() {
  if (!_auto || Date.now() - _autoAt > 60000) { try { _auto = await api("/api/settings"); _autoAt = Date.now(); } catch (e) { return; } }
  if (view !== "dashboard") return;
  const s = _auto.settings || {}, on = v => v ? '<span class="badge ok">开</span>' : '<span class="badge">关</span>';
  const f = (k, v) => `<div class="f"><span>${k}</span><b>${v}</b></div>`;
  // 配音不是"一开全开": 徽标旁标出例外, 悬停讲清三级判定
  const dub = _auto.dub || {}, sub = _auto.subtitles || {};
  const dubOff = Object.entries(dub.lines || {}).filter(([, v]) => v === false).map(([k]) => k);
  const dubVal = !dub.enabled ? on(false) :
    `<span class="badge ok" title="三级判定: 内容线开关(设置页) → 条目可单条指定强制/不配 → 口播过少的素材(纯音乐/空镜)自动跳过">${esc(dub.mode || "subtitle")} · ${esc(dub.backend || "edge")}</span>` +
    (dubOff.length ? ` <small class="faint" title="已按线关闭: ${esc(dubOff.join("、"))}">${dubOff.length} 线关</small>` : "") +
    ` <small class="faint" title="片长<10s、有效口播<30字、口播覆盖率<4% 的素材自动判不适合跳过">自动适配</small>`;
  const subPol = Object.entries(sub.policy || {});
  const subVal = !sub.enabled ? on(false) :
    `<span class="badge ok">开</span>` +
    (subPol.length ? ` <small class="faint" title="${esc(subPol.map(([k, v]) => `${k}: ${v}`).join("  "))}">${subPol.length} 线定制</small>` : "");
  setHtml($("dashAuto"), `<div class="facts">
    ${f("自动轮询", s.auto_poll_interval_min ? `每 ${s.auto_poll_interval_min} 分钟` : "关")}
    ${f("轮询后自动下载", on(s.auto_download_after_poll))}
    ${f("闲时下载窗口", s.idle_window ? esc(s.idle_window) : "全天")}
    ${f("仅工作日", on(s.auto_workdays_only))}
    ${f("中文字幕", subVal)}
    ${f("TTS 配音", dubVal)}
    ${f("LLM 元数据", on(S.llm_enabled))}
    ${f("发布后删文件", on(s.delete_after_publish))}</div>`);
}

/* ═══ 队列 ═══ */
function renderQueue() {
  $("view").innerHTML = `<div class="q-bar">
      <div class="row wrap"><div class="seg" id="qtabs"></div><div class="grow"></div>
        <div class="search" style="width:290px">${ic("search")}<input id="q" class="input" placeholder="搜索标题 / UP主 / BV号（全库）" oninput="onSearch()"></div></div>
      <div class="row wrap l2"><div class="chips" id="origins"></div><i class="vsep"></i><div class="chips" id="lines"></div><div class="grow"></div>
        <span id="cnt" class="faint" style="font-size:12px"></span><span id="bulkbar" class="row"></span></div>
    </div><div class="grid" id="list"></div>`;
  $("q").value = curQ;
  drawQueueBar(); loadItems().catch(e => toast(e.message, "err"));
}
function drawQueueBar() {
  setHtml($("qtabs"), TABS.map(([k, n]) =>
    `<a class="${k === cur ? "on" : ""}" onclick="go('queue','${k}')"><i class="dot ${ST[k][1]}"></i>${n}<span class="n">${tabCount(k) || ""}</span></a>`).join(""));
  setHtml($("origins"), ORIGINS.map(([v, n]) =>
    `<a class="chip ${v === curOrigin ? "on" : ""}" onclick="setOrigin('${v}')">${n}${v === "local" && S.local_counts ? ` <span style="opacity:.6">${(TABQ[cur] || cur).split(",").reduce((a, k) => a + (S.local_counts[k] || 0), 0) || ""}</span>` : ""}</a>`).join(""));
  const ls = [...linesSeen].sort();
  setHtml($("lines"), ls.length ? [["", "全部"], ...ls.map(l => [l, `${lineIcon(l)} ${lineName(l)}`.trim()])].map(([v, n]) =>
    `<a class="chip ${v === curLine ? "on" : ""}" onclick="setLine('${esc(v)}')">${esc(n)}</a>`).join("") : "");
}
function switchTab(k) { go("queue", k); }
function setLine(v) { curLine = v; selIds = new Set(); drawQueueBar(); loadItems(); }
function setOrigin(v) { curOrigin = v; selIds = new Set(); drawQueueBar(); loadItems(); }
function curQuery() { const el = $("q"); return ((el && el.value) || "").trim(); }
// 搜索走后端全库查询; 输入防抖 250ms
function onSearch() { curQ = curQuery(); clearTimeout(_qTimer); _qTimer = setTimeout(() => loadItems(), 250); }

async function loadItems(append) {
  const offset = append ? curItems.length : 0;
  const seq = ++_loadSeq, q = curQuery();
  const {items, total} = await api(`/api/items?status=${TABQ[cur] || cur}&limit=100&offset=${offset}` +
    (curLine ? "&line=" + encodeURIComponent(curLine) : "") + (q ? "&q=" + encodeURIComponent(q) : "") +
    (curOrigin ? "&origin=" + curOrigin : ""));
  if (seq !== _loadSeq) return;            // 慢请求晚到: 丢弃, 不覆盖更新的结果
  curItems = append ? curItems.concat(items) : items;
  curTotal = total ?? curItems.length;
  const before = linesSeen.size;
  items.forEach(i => i.line && linesSeen.add(i.line));
  if (linesSeen.size !== before) drawQueueBar();
  hasMore = curItems.length < curTotal;
  renderList();
}

// 批量(筛选范围): 作用于当前标签页+当前线+当前搜索词命中的全部条目(不止已加载的)
async function bulkAct(action, label) {
  const q = curQuery();
  const scope = [curOrigin ? ORIGINS.find(o => o[0] === curOrigin)[1] : "", curLine ? `「${lineName(curLine)}」线` : "", q ? `搜索"${q}"` : ""].filter(Boolean).join(" + ");
  if (!confirm(`${label} ${curTotal} 条${scope ? `（${scope}）` : ""}？`)) return;
  try {
    const r = await api("/api/items/bulk", "POST", {action, filter: {line: curLine || undefined, q: q || undefined, origin: curOrigin || undefined}});
    toast(`${label}: ${r.done} 条${r.skipped ? `，跳过 ${r.skipped} 条(处理中)` : ""}`, "ok");
    loadAll();
  } catch (e) { toast(e.message, "err"); }
}
// 批量(勾选范围): 显式点名 ids
async function bulkSel(action, label) {
  const ids = [...selIds];
  if (!ids.length) return;
  if (!confirm(`${label}已勾选的 ${ids.length} 条？${action === "skip" ? "（会删除本地文件, 保留去重记录）" : ""}`)) return;
  try {
    const r = await api("/api/items/bulk", "POST", {action, ids});
    toast(`${label}: ${r.done} 条${r.skipped ? `，跳过 ${r.skipped} 条` : ""}`, "ok");
    selIds = new Set(); loadAll();
  } catch (e) { toast(e.message, "err"); }
}
function togglePick(id, on) {
  on ? selIds.add(id) : selIds.delete(id);
  const c = $("card-" + id); if (c) c.classList.toggle("sel", on);
  drawBulkBar();
}
function clearPick() { selIds = new Set(); renderList(); }
function drawBulkBar() {
  const ALL = {failed: ["retry", "全部重试"], skipped: ["unskip", "全部恢复"]}[cur];
  const SEL = {failed: [["retry", "重试"], ["skip", "跳过"]], skipped: [["unskip", "恢复"]],
               new: [["skip", "跳过"]], ready: [["skip", "跳过"]]}[cur] || [];
  let h = "";
  if (selIds.size) h = `<span class="badge info">已选 ${selIds.size}</span>` +
    SEL.map(([a, l]) => `<button class="btn sm ${a === "skip" ? "danger" : ""}" onclick="bulkSel('${a}','${l}')">${l}</button>`).join("") +
    `<button class="btn sm ghost" onclick="clearPick()">取消</button>`;
  else if (ALL && curTotal) h = `<button class="btn sm" onclick="bulkAct('${ALL[0]}','${ALL[1]}')"
    title="作用于当前筛选命中的全部 ${curTotal} 条">${ALL[1]}（${curTotal}）</button>`;
  setHtml($("bulkbar"), h);
}

// 封面守卫结论 → 提示文案(""=封面确认设上或未知, 不提示)
function coverNote(r) {
  if (r.cover === false) return "封面未设上" + (r.cover_msg ? `(${r.cover_msg})` : "");
  return r.cover_msg || "";
}
function pubResults(it) { try { return Object.entries(JSON.parse(it.extra_pub || "{}")); } catch (e) { return []; } }
function extraBadges(it) {
  return pubResults(it).map(([p, r]) => {
    const cv = r.ok === true ? coverNote(r) : "";
    const cls = cv ? "warn" : r.ok === true ? "ok" : r.ok === false ? "err" : "";
    const mark = r.ok === true ? "✓" : r.ok === false ? "✗" : "–";
    const tip = [r.ok === true ? (r.bvid || "投递成功") : (r.msg || (r.ok === false ? "失败" : "未投递")), cv].filter(Boolean).join(" · ");
    return `<span class="badge ${cls}" title="${esc(tip)}">${mark} ${esc(r.name || p)}${cv ? " · 封面" : ""}</span>`;
  }).join("");
}
// B站数据回流(每日巡检时顺带抓): 播放/点赞/收藏/评论
function statsLine(it) {
  const s = it.stats || {};
  if (s.view == null) return "";
  return `<div class="stats" title="B站数据 · ${s.t ? fmtDtime(s.t) : ""} 更新">▶ ${fmtNum(s.view)} · 赞 ${fmtNum(s.like)} · 藏 ${fmtNum(s.favorite)} · 评 ${fmtNum(s.reply)}</div>`;
}
function subBadge(it) {
  const f = it.file_path || "";
  if (f.includes("video_dub")) return `<span class="badge vio">中文配音</span>`;
  if (f.includes("_sub")) return `<span class="badge ok">烧录中字</span>`;
  if (it.subtitle_path) return `<span class="badge warn">外挂字幕</span>`;
  if (it.status === "ready") return `<span class="badge">无字幕</span>`;
  return "";
}
function itemTags(it) {
  return `<span class="badge" style="${esc(lineBadge(it.line))}">${esc(`${lineIcon(it.line)} ${lineName(it.line)}`.trim())}</span>` +
    (isLocal(it) ? `<span class="badge info" title="本地导入, 按原创线处理">原创</span>` : "") + subBadge(it) +
    (it.dub_policy === "on" ? `<span class="badge vio" title="该条已指定强制配音">配音</span>` :
     it.dub_policy === "off" ? `<span class="badge" title="该条已指定不配音">不配音</span>` : "") + extraBadges(it) + (it.dtime ? `<span class="badge vio">定时 ${fmtDtime(it.dtime)}</span>` : "");
}
// 已发布条目按策略删了本地文件, 封面 URL 会 404: 换成占位而不是裂图
function imgFail(el) { el.outerHTML = `<div class="nocover">${ic("image", "lg")}<span>封面文件已清理</span></div>`; }
function nocover(it) { return `<div class="nocover">${ic("image", "lg")}<span>${ST[it.status]?.[0] || esc(it.status)} · 无封面</span></div>`; }

function renderList() {
  const el = $("list");
  if (!el) return;
  const q = curQuery(), shown = curItems;
  $("cnt").textContent = curTotal > shown.length ? `已加载 ${shown.length} / 共 ${curTotal} 条` : `${shown.length} 条`;
  drawBulkBar();
  const wrap = $("view"), sy = wrap.scrollTop;
  if (!shown.length) {
    el.innerHTML = `<div class="full empty">${ic("inbox")}${q ? "没有匹配的条目" : curOrigin === "local" ? "还没有本地稿件" : "这里暂时是空的"}
      ${curOrigin === "local" && !q ? `<div style="margin-top:12px"><button class="btn primary" onclick="openImport()">新建本地稿件</button></div>` : ""}</div>`;
    return;
  }
  el.innerHTML = shown.map(it => `
    <div class="vcard st-${it.status} ${selIds.has(it.id) ? "sel" : ""}" id="card-${it.id}" onclick="openDrawer(${it.id})">
      <div class="thumb">
        ${it.cover_path_url ? `<img src="${esc(it.cover_path_url)}" id="cimg-${it.id}" loading="lazy" alt="" onerror="imgFail(this)">` : nocover(it)}
        ${it.status === "downloaded" ? `<span class="st"><i class="dot live"></i>处理中</span>` : ""}
        ${it.status !== "published" ? `<label class="pick" onclick="event.stopPropagation()" title="勾选后可批量操作">
          <input type="checkbox" ${selIds.has(it.id) ? "checked" : ""} onchange="togglePick(${it.id},this.checked)"></label>` : ""}
        <span class="dur">${fmtDur(it.duration)}</span>
      </div>
      <div class="b">
        <div class="ti clamp2">${esc(it.title || it.orig_title || "未命名")}</div>
        <div class="me truncate">${esc(it.uploader || (isLocal(it) ? "本地原创" : "未知来源"))}${it.bvid ? ` · ${esc(it.bvid)}` : ""}</div>
        <div class="tags">${itemTags(it)}</div>
        ${statsLine(it)}
        <div class="prog hidden" id="prog-${it.id}"></div>
        <div class="bar hidden" id="pb-${it.id}"></div>
      </div>
    </div>`).join("") +
    (hasMore ? `<div class="full" style="text-align:center;padding:6px 0 10px"><button class="btn" onclick="loadItems(true)">加载更多（${shown.length}/${curTotal}）</button></div>` : "");
  wrap.scrollTop = sy;
  drawProgress();
}

/* ═══ 抽屉: 条目详情 / 编辑 ═══ */
async function ensurePlats() {
  if (platsReady) return;
  try { platsInfo = await api("/api/platforms"); platsReady = true; } catch (e) {}
}
function enabledPlats() { return Object.entries(platsInfo).filter(([, c]) => c.enabled); }
async function openDrawer(id) {
  await ensurePlats();          // 平台表未就绪时先拉, 防止勾选框缺平台导致保存误删
  const idx = curItems.findIndex(x => x.id === id), it = curItems[idx];
  if (!it) { closeDrawer(); return; }
  dwItem = it;
  const editable = it.status !== "published";
  let sel = null;
  try { sel = it.pub_platforms ? new Set(JSON.parse(it.pub_platforms)) : null; } catch (e) {}
  dwSel = sel; dwDt0 = toLocalInput(it.dtime);
  try { dwPmeta = JSON.parse(it.platform_meta || "{}") || {}; } catch (e) { dwPmeta = {}; }
  dwPmetaCur = "";
  const biliOn = !sel || sel.has("bilibili");
  const priv = isPrivate(it);          // 片库分集/私密稿: 只能勾有私密能力的平台
  const st = ST[it.status] || [it.status, ""];
  const head = `<div class="dw-h">
      <span class="badge ${st[1]}"><i class="dot ${st[1]}"></i>${st[0]}</span><b>#${it.id}</b>
      ${priv ? `<span class="badge vio" title="片库分集: 上传时一律仅自己可见">仅自己可见</span>` : ""}
      <div class="grow"></div>
      <button class="btn ghost icon sm" title="上一条" ${idx <= 0 ? "disabled" : ""} onclick="dwNav(-1)">${ic("left")}</button>
      <button class="btn ghost icon sm" title="下一条" ${idx >= curItems.length - 1 ? "disabled" : ""} onclick="dwNav(1)">${ic("right")}</button>
      <button class="btn ghost icon sm" title="关闭 (Esc)" onclick="closeDrawer()">${ic("x")}</button></div>`;
  const media = it.cover_path_url
    ? `<div class="player" onclick="openLb('${esc(it.file_path_url || "")}')"><img src="${esc(it.cover_path_url)}" id="dwCover" alt="" onerror="imgFail(this)">
        ${it.file_path_url ? `<div class="play"><span>${ic("play", "lg")}</span></div>` : ""}</div>`
    : `<div class="player" style="cursor:${it.file_path_url ? "pointer" : "default"}" onclick="openLb('${esc(it.file_path_url || "")}')">${nocover(it)}</div>`;
  const src = `<div>
      ${isLocal(it) || !it.source_url ? `<div style="font-weight:600;word-break:break-all">${esc(it.orig_title || "")}</div>`
        : `<a href="${esc(it.source_url)}" target="_blank" rel="noopener" class="link" style="word-break:break-all">${esc(it.orig_title || it.source_url)}</a>`}
      <div class="faint" style="font-size:12px;margin-top:3px">${esc(it.uploader || (isLocal(it) ? "本地原创" : "未知来源"))} · ${fmtDur(it.duration)} · ${esc(it.source_name || "")}
        ${it.bvid ? ` · <a href="https://www.bilibili.com/video/${esc(it.bvid)}" target="_blank" rel="noopener" class="link">${esc(it.bvid)}</a>` : ""}</div>
      <div class="row wrap" style="gap:4px;margin-top:8px">${itemTags(it)}</div>${statsLine(it)}</div>`;
  const form = !editable ? `<div class="sec ro">
      <div><div class="k">标题</div><div class="v" style="font-weight:650;font-size:14px">${esc(it.title || it.orig_title || "")}</div></div>
      <div><div class="k">简介</div><div class="v muted">${esc(it.description || "—")}</div></div>
      <div><div class="k">标签</div><div class="row wrap" style="gap:4px">${(it.tags || []).map(t => `<span class="badge line">${esc(t)}</span>`).join("") || "—"}
        ${it.bvid ? `<span class="badge">${it.copyright === 1 ? "自制" : "转载"}</span>` : ""}</div></div></div>` : `
    <label class="field"><span class="lab">标题 <small id="dwtc">${(it.title || it.orig_title || "").length}/80</small></span>
      <input id="dwt" maxlength="80" class="input" style="font-weight:600" value="${esc(it.title || it.orig_title || "")}"
        oninput="$('dwtc').textContent=this.value.length+'/80'"></label>
    <label class="field"><span class="lab">简介</span>
      <textarea id="dwd" rows="5" class="textarea">${esc(it.description || "")}</textarea></label>
    <label class="field"><span class="lab">标签 <small>逗号分隔, 最多 12 个</small></span>
      <input id="dwg" class="input" value="${esc((it.tags || []).join(", "))}"></label>
    <div class="g2">
      <label class="field"><span class="lab">字幕策略 <small>仅未处理的稿件生效; 已带字幕的稿件改此项不重跑</small></span>
        <select id="dwsub" class="select">
          <option value="" ${!it.sub_policy ? "selected" : ""}>跟随内容线</option>
          <option value="always" ${it.sub_policy === "always" ? "selected" : ""}>强制转写烧录</option>
          <option value="auto" ${it.sub_policy === "auto" ? "selected" : ""}>有语音才加</option>
          <option value="subs_only" ${it.sub_policy === "subs_only" ? "selected" : ""}>只译官方字幕</option>
          <option value="never" ${it.sub_policy === "never" ? "selected" : ""}>不加字幕</option></select></label>
      <label class="field"><span class="lab">配音 <small>重新入库/处理时才跑; 口播太少的素材自动跳过</small></span>
        <select id="dwdub" class="select">
          <option value="" ${!it.dub_policy ? "selected" : ""}>跟随内容线</option>
          <option value="on" ${it.dub_policy === "on" ? "selected" : ""}>强制配音</option>
          <option value="off" ${it.dub_policy === "off" ? "selected" : ""}>不配音</option></select></label>
    </div>
    <div class="sec"><div class="sh">发布平台 <small>${priv ? "仅自己可见: 不支持私密的平台不可选" : "至少勾一个"}</small></div>
      <div class="row wrap" style="gap:6px 16px">${enabledPlats().map(([p, c]) => priv && !c.private
        ? `<label class="check" style="opacity:.5" title="该平台不支持仅自己可见, 不会投递"><input type="checkbox" disabled>${esc(c.icon || "")} ${esc(c.name)}</label>`
        : `<label class="check" title="${c.logged_in === false ? "该平台未登录, 投递会失败" : ""}">
          <input type="checkbox" class="dwpl" data-pl="${esc(p)}" ${(!sel || sel.has(p)) ? "checked" : ""}
            ${p === "bilibili" ? 'onchange="toggleBiliOpts(this.checked)"' : ""}>${esc(c.icon || "")} ${esc(c.name)}${c.logged_in === false ? ' <span class="badge warn">未登录</span>' : ""}</label>`).join("")}</div>
      <label class="field"><span class="lab">定时发布 <small>留空 = 立即</small></span>
        <div class="row"><input type="datetime-local" id="dwdt" class="input" value="${dwDt0}"
          title="B站定时投稿; 支持定时的多平台(快手/抖音/视频号等)同步预约">
          <button class="btn sm" type="button" onclick="$('dwdt').value='';dwDirty=true">清空</button></div></label>
    </div>
    <div class="sec"><div class="sh">分平台文案 <small>留空字段 = 用上面通用版本; 封面填 auto 表示平台推荐</small></div>
      <div class="g2" style="grid-template-columns:150px minmax(0,1fr);align-items:end">
        <label class="field"><span class="lab">平台</span><select id="pmetaPlat" class="select" onchange="pmetaFill()">
          ${enabledPlats().map(([p, c]) => `<option value="${esc(p)}">${esc(c.icon || "")} ${esc(c.name)}</option>`).join("")}</select></label>
        <label class="field"><span class="lab">该平台标题</span><input id="pmetaTitle" class="input" maxlength="90" placeholder="空=通用标题"></label>
      </div>
      <label class="field"><span class="lab">该平台简介</span><textarea id="pmetaDesc" class="textarea" rows="3" placeholder="空=通用简介"></textarea></label>
      <div class="g2" style="grid-template-columns:minmax(0,1fr) 170px 140px">
        <label class="field"><span class="lab">该平台标签</span><input id="pmetaTags" class="input" placeholder="逗号分隔, 空=通用标签"></label>
        <label class="field"><span class="lab">封面</span><input id="pmetaCover" class="input" placeholder="auto 或图片路径"></label>
        <label class="field"><span class="lab">定时覆盖</span><input id="pmetaDtime" type="datetime-local" class="input"></label>
      </div>
      <div class="row"><button class="btn sm" type="button" onclick="pmetaCopyBase()">复制通用文案到这里</button>
        <span class="faint grow" style="font-size:11.5px">保存时整组分平台版本一起写入</span></div>
    </div>
    <div class="sec" id="dwbiliBox" style="opacity:${biliOn ? 1 : .45};pointer-events:${biliOn ? "auto" : "none"}">
      <div class="sh">B站选项 <small>分区 / 版权 / 活动仅投 B站时生效</small></div>
      <div class="g2">
        <label class="field"><span class="lab">分区</span><select id="dwp" class="select">${Object.entries(tids).map(([v, n]) =>
          `<option value="${v}" ${+v === it.tid ? "selected" : ""}>${esc(n)} (${v})</option>`).join("")}</select></label>
        <label class="field"><span class="lab">版权</span><select id="dwcr" class="select" title="自制可参加活动; 转载需来源且不能参加活动">
          <option value="1" ${it.copyright === 1 ? "selected" : ""}>自制</option>
          <option value="2" ${it.copyright !== 1 ? "selected" : ""}>转载</option></select></label>
      </div>
      <label class="field"><span class="lab">活动 ID <small>留空 = 自动匹配; 仅自制稿生效</small></span>
        <input id="dwm" list="missionlist" class="input" value="${it.mission_id || ""}" placeholder="输入或选择活动" onfocus="loadMissions()"></label>
    </div>`;
  const fail = it.fail_reason ? `<div class="alert ${/撞稿|相似/.test(it.fail_reason) ? "warn" : ""}">${esc(it.fail_reason)}</div>` : "";
  const res = pubResults(it).length ? `<div class="sec"><div class="sh">投递结果<div class="grow"></div>
      <a class="btn ghost sm" onclick="loadAttempts(${it.id})">查看历次记录</a></div>
      <div class="row wrap" style="gap:4px">${extraBadges(it)}</div><div id="dwAtt"></div></div>` : "";
  // 底栏动作按状态给
  const B = (cls, on, label, tip) => `<button class="btn block ${cls}" onclick="${on}" ${tip ? `title="${tip}"` : ""}>${label}</button>`;
  let foot = "";
  if (editable) foot += B("", `save(${it.id},this).catch(()=>{})`, ic("save") + "保存") + (it.series_id
    ? B("", `regen(${it.id},this)`, ic("refresh") + "复位标题", "按「剧名 + 集号」模板复位标题/简介/标签")
    : B("", `regen(${it.id},this)`, ic("spark") + "重生成", "LLM 重新生成标题/简介/标签"));
  if (it.status === "new") foot += B("primary", `downloadOne(${it.id},this)`, isLocal(it) ? "开始处理" : "下载");
  if (it.status === "downloaded") foot += B("primary", `downloadOne(${it.id},this)`, "续处理");
  if (it.status === "ready") foot += B("accent", `publish(${it.id},false,this)`, ic("play") + "发布");
  if (it.status === "published") {
    const done = {bilibili: !!it.bvid}; for (const [p, r] of pubResults(it)) if (r.ok === true) done[p] = true;
    const req = new Set([...(sel || enabledPlats().map(([p]) => p))].filter(p => !priv || platsInfo[p]?.private));
    if ([...req].some(p => !done[p])) foot += B("accent", `publish(${it.id},false,this)`, "补投未成功平台", "已成功平台自动跳过");
    else if (it.file_path) foot += B("", `cleanFiles(${it.id})`, ic("trash") + "清理本地文件", "全部平台已投递, 删除本地视频/封面/字幕");
  }
  if (it.status === "failed" && /撞稿/.test(it.fail_reason || "")) foot += B("accent", `publish(${it.id},true,this)`, "强制发布", "跳过撞稿预检");
  if (it.status === "failed") foot += B("", `retryItem(${it.id})`, "重试");
  if (it.status === "skipped") foot += B("primary", `unskip(${it.id})`, "恢复");
  if (editable && it.status !== "skipped") foot += B("danger", `skip(${it.id})`, "跳过");
  const dw = $("drawer");
  dw.innerHTML = head + `<div class="dw-b">${media}${coverBox(it)}${src}${fail}
      <div class="prog hidden" id="dprog-${it.id}"></div><div class="bar hidden" id="dpb-${it.id}"></div>
      ${form}${res}</div>` + (foot ? `<div class="dw-f">${foot}</div>` : "");
  dw.classList.add("open"); $("scrim").classList.add("open");
  dwDirty = false;
  // 抽屉内任何输入都标脏: 任务结束时的自动刷新不得覆盖未保存编辑
  // (封面区的输入不算: 它不进「保存」表单, 改完即时生效)
  dw.oninput = dw.onchange = e => { if (!e.target.closest?.("#coverBox")) dwDirty = true; };
  pmetaFill(true);
  drawProgress();
}
function dwNav(d) {
  if (!dwItem) return;
  if (dwDirty && !confirm("有未保存的修改, 确定切换？")) return;
  const n = curItems[curItems.findIndex(x => x.id === dwItem.id) + d];
  if (n) openDrawer(n.id);
}
function closeDrawer() {
  const dw = $("drawer"); if (dw) dw.classList.remove("open");
  const sc = $("scrim"); if (sc) sc.classList.remove("open");
  dwItem = null; dwDirty = false; dwSel = null;
}
function pmetaReadInputs(pid) {
  if (!pid || !$("pmetaTitle")) return;
  const row = {};
  const t = $("pmetaTitle").value.trim(), d = $("pmetaDesc").value.trim(),
        g = $("pmetaTags").value.trim(), c = $("pmetaCover").value.trim(), dt = $("pmetaDtime").value;
  if (t) row.title = t; if (d) row.desc = d;
  if (g) row.tags = g.split(/[,，]/).map(x => x.trim()).filter(Boolean);
  if (c) row.cover = c;
  if (dt) row.dtime = Math.floor(new Date(dt).getTime() / 1000);
  if (Object.keys(row).length) dwPmeta[pid] = row; else delete dwPmeta[pid];
}
function pmetaFill(first) {
  if (!$("pmetaPlat")) return;
  if (!first) pmetaReadInputs(dwPmetaCur);
  dwPmetaCur = $("pmetaPlat").value;
  const m = dwPmeta[dwPmetaCur] || {};
  $("pmetaTitle").value = m.title || ""; $("pmetaDesc").value = m.desc || "";
  $("pmetaTags").value = (m.tags || []).join(", "); $("pmetaCover").value = m.cover || "";
  $("pmetaDtime").value = toLocalInput(m.dtime || 0);
}
function pmetaCopyBase() {
  if (!$("pmetaTitle")) return;
  $("pmetaTitle").value = $("dwt").value; $("pmetaDesc").value = $("dwd").value; $("pmetaTags").value = $("dwg").value;
  dwDirty = true;
}

function toggleBiliOpts(on) {
  const box = $("dwbiliBox");
  if (box) { box.style.opacity = on ? 1 : .45; box.style.pointerEvents = on ? "auto" : "none"; }
}
async function loadAttempts(id) {
  try {
    const {attempts} = await api(`/api/items/${id}/attempts`);
    setHtml($("dwAtt"), attempts.length ? attempts.map(a =>
      `<div class="att"><span class="w">${fmtDtime(a.ts)}</span>
        <span class="badge ${a.ok === 1 ? "ok" : a.ok === 0 ? "err" : ""}">${a.ok === 1 ? "✓" : a.ok === 0 ? "✗" : "–"} ${esc(platsInfo[a.platform]?.name || a.platform)}</span>
        <span class="muted grow" style="word-break:break-all">${esc(a.msg || "")}${a.cover === 0 ? " · 封面未设上" : ""}</span></div>`).join("")
      : '<div class="faint" style="font-size:12px">暂无记录</div>');
  } catch (e) { toast(e.message, "err"); }
}

/* 封面面板: 横/竖版预览 + 改字 / AI 重写 / 换帧 / 去字 / 上传 */
function coverBox(it) {
  if (!it.file_path && !it.cover_path) return "";     // 文件已清理的条目没法改
  const b = (mode, label, tip) =>
    `<button class="btn sm" title="${tip}" onclick="setCover(${it.id},'${mode}',this)">${label}</button>`;
  const ct = it.cover_text || {};            // 已压在图上的钩子字回显, 便于微调而不是重敲
  return `<div id="coverBox" class="sec"><div class="sh">封面 <small>改完横版 + 竖版一起重出, 立即生效</small></div>
    <div class="cover-box">
      ${it.cover_portrait_path_url
        ? `<img src="${esc(it.cover_portrait_path_url)}" id="dwPortrait" class="pt" alt="竖版封面"
             title="3:4 竖版封面(快手/抖音/视频号竖封位) · 点击看大图" onclick="window.open(this.src,'_blank')">`
        : `<div id="dwPortraitNone" class="pt none">无竖版</div>`}
      <div class="grow col" style="gap:7px">
        <input id="cvMain" maxlength="10" class="input sm" placeholder="主标题（≤8 字最佳）" value="${esc(ct.main || "")}">
        <input id="cvSub" maxlength="16" class="input sm" placeholder="副标题（可空）" value="${esc(ct.sub || "")}">
        <div class="row wrap" style="gap:5px">
          ${b("text", "压字", "用上面两行文字重压钩子字")}
          ${b("llm", "AI 写", "LLM 重写钩子字并压上")}
          ${b("frame", "换一帧", "从视频里重新抽一帧当底图")}
          ${b("plain", "去字", "恢复无字封面")}
          <label class="btn sm" title="上传自己的封面图(宽≥480px), 原样使用不压字">上传
            <input type="file" accept="image/*" class="hidden" onchange="setCover(${it.id},'upload',this.parentElement,this.files[0]); this.value=''"></label>
        </div>
      </div>
    </div></div>`;
}
async function setCover(id, mode, btn, file) {
  const qs = new URLSearchParams({mode});
  if (mode === "text") {
    if (!$("cvMain").value.trim()) { toast("先填主标题", "err"); return; }
    qs.set("main", $("cvMain").value.trim()); qs.set("sub", $("cvSub").value.trim());
  }
  if (mode === "upload" && !file) return;
  btn.classList.add("busy");
  try {
    const r = await api(`/api/items/${id}/cover?${qs}`, "POST", file);
    const it = curItems.find(x => x.id === id);
    if (it) Object.assign(it, {cover_path_url: r.cover_path_url, cover_portrait_path_url: r.cover_portrait_path_url,
      updated_at: r.updated_at, cover_text: r.cover_text || null});
    for (const [el, url] of [["dwCover", r.cover_path_url], [`cimg-${id}`, r.cover_path_url], ["dwPortrait", r.cover_portrait_path_url]])
      if ($(el) && url) $(el).src = url;
    if (dwItem && dwItem.id === id && (!$("dwPortrait") || !$("dwCover")) && !dwDirty) openDrawer(id);   // 之前缺图: 重画抽屉补出预览
    if ($("cvMain")) { $("cvMain").value = r.text?.main || ""; $("cvSub").value = r.text?.sub || ""; }
    toast("封面已更新", "ok");
  } catch (e) { toast(e.message, "err"); }
  btn.classList.remove("busy");
}
function openLb(url) {
  if (!url) return;
  const v = $("lbv");
  v.ontimeupdate = null; v.onloadedmetadata = null;
  $("lb").onclose = () => v.pause();        // 关掉预览窗就停播, 不然声音还在后台放
  v.src = url; $("lb").showModal(); v.play().catch(() => {});
}
// 片库本地观看: 记住每集看到哪(存浏览器 localStorage), 下次从断点续播
function watchGet(id) { try { return JSON.parse(localStorage.getItem("vh-pos-" + id) || "null"); } catch (e) { return null; } }
function watchInfo(id) {
  const w = watchGet(id);
  if (!w || !w.d) return "";
  return w.t / w.d > 0.92 ? `<span class="badge ok">已看完</span>` : `<span class="badge info">看到 ${fmtDur(w.t)}</span>`;
}
function playEp(id) {
  const e = showEps.find(x => x.id === id);
  if (!e || !e.file_path_url) { toast("本地文件不在了, 无法播放", "err"); return; }
  const v = $("lbv"), w = watchGet(id);
  let last = 0;
  v.onloadedmetadata = () => { if (w && w.t > 5 && w.t / (w.d || 1) <= 0.92) v.currentTime = w.t; };
  v.ontimeupdate = () => {
    if (Math.abs(v.currentTime - last) < 5 || !v.duration) return;
    last = v.currentTime;
    try { localStorage.setItem("vh-pos-" + id, JSON.stringify({t: Math.floor(v.currentTime), d: Math.floor(v.duration)})); } catch (x) {}
  };
  $("lb").onclose = () => { v.pause(); drawShowEps(); };     // 关窗停播并刷新「看到 xx:xx」
  v.src = e.file_path_url; $("lb").showModal(); v.play().catch(() => {});
}

// 已 toast 过的错误: 上层(发布前自动保存)据此不重复提示
function shown(msg) { toast(msg, "err"); const e = new Error(msg); e.shown = true; return e; }
async function save(id, btn) {
  const dt = $("dwdt").value;
  let dtime;
  if (dt !== dwDt0) {                      // 只在用户动过定时框时才写 dtime
    if (!dt) dtime = 0;
    else {
      dtime = Math.floor(new Date(dt).getTime() / 1000);
      if (!(dtime > Date.now() / 1000 + 4 * 3600)) throw shown("定时需在 4 小时之后, 或清空 = 立即发布");
    }
  }
  const dwplAll = [...document.querySelectorAll(".dwpl")];
  const plats = dwplAll.filter(e => e.checked).map(e => e.dataset.pl)
    // 保留未渲染平台(已禁用/不在平台表)的旧勾选, 防静默丢配置
    .concat(dwSel ? [...dwSel].filter(p => !dwplAll.some(e => e.dataset.pl === p)) : []);
  if (dwplAll.length && !dwplAll.some(e => e.checked)) throw shown("至少勾选一个发布平台");
  pmetaReadInputs(dwPmetaCur);
  const body = {
    title: $("dwt").value, description: $("dwd").value,
    tags: $("dwg").value.split(/[,，]/).map(s => s.trim()).filter(Boolean),
    tid: +$("dwp").value, mission_id: +($("dwm").value || 0), copyright: +$("dwcr").value || undefined,
    sub_policy: $("dwsub").value, dub_policy: $("dwdub").value,
  };
  body.platform_meta = dwPmeta;
  // 原本无显式勾选(null=跟随启用集)且现在全勾 → 不写字段, 保留动态语义
  if (!(dwSel === null && plats.length === dwplAll.length)) body.pub_platforms = plats;
  if (dtime !== undefined) body.dtime = dtime;
  busy(btn, true);
  try {
    await api(`/api/items/${id}`, "PATCH", body);   // 单请求原子保存
    const it = curItems.find(x => x.id === id);
    if (it) Object.assign(it, {title: body.title, description: body.description, tags: body.tags, tid: body.tid,
      mission_id: body.mission_id, copyright: body.copyright || it.copyright,
      sub_policy: body.sub_policy, dub_policy: body.dub_policy,
      ...(body.platform_meta ? {platform_meta: JSON.stringify(body.platform_meta)} : {}),
      ...(body.pub_platforms ? {pub_platforms: JSON.stringify(body.pub_platforms)} : {}),
      ...(dtime !== undefined ? {dtime} : {})});
    if (body.pub_platforms) dwSel = new Set(body.pub_platforms);
    dwDt0 = dt; dwDirty = false;
    if (btn) toast("已保存", "ok");
  } catch (e) { throw shown(e.message); }
  finally { busy(btn, false); }
}
async function regen(id, btn) {
  await act(btn, async () => {
    const m = await api(`/api/items/${id}/regen`, "POST");
    $("dwt").value = m.title; $("dwd").value = m.desc; $("dwg").value = m.tags.join(", ");
    $("dwtc").textContent = m.title.length + "/80";
    dwDirty = true;
    toast("已重新生成, 确认后记得保存", "ok");
  });
}
async function publish(id, force, btn) {
  busy(btn, true);
  try {
    if ($("dwt")) await save(id);          // published 抽屉只读无表单
    await api(`/api/items/${id}/publish${force ? "?force=1" : ""}`, "POST");
    toast("投稿任务已提交, 进度见任务中心", "ok");
    pollJobs();
  } catch (e) { if (!e.shown) toast(e.message, "err"); }
  busy(btn, false);
}
async function skip(id) {
  if (!confirm("跳过此条并删除本地文件？（保留去重记录）")) return;
  try { await api(`/api/items/${id}/skip`, "POST"); closeDrawer(); loadAll(); } catch (e) { toast(e.message, "err"); }
}
async function unskip(id) {
  try { await api(`/api/items/${id}/unskip`, "POST"); toast("已恢复到待下载", "ok"); closeDrawer(); loadAll(); } catch (e) { toast(e.message, "err"); }
}
async function retryItem(id) {
  try { await api(`/api/items/${id}/retry`, "POST"); toast("已回到队列", "ok"); closeDrawer(); loadAll(); } catch (e) { toast(e.message, "err"); }
}
async function cleanFiles(id) {
  if (!confirm("删除该稿件的本地视频/封面/字幕文件？（不可恢复, 之后无法再补投）")) return;
  try { await api(`/api/items/${id}/files`, "DELETE"); toast("文件已清理", "ok"); closeDrawer(); loadAll(); } catch (e) { toast(e.message, "err"); }
}
async function downloadOne(id, btn) {
  const it = curItems.find(x => x.id === id), local = it && isLocal(it);
  // 本地稿走独立的 import 任务族, 不排在订阅源下载后面
  await act(btn, async () => { await api(`/api/items/${id}/${local ? "process" : "download"}`, "POST");
    toast(local ? "已开始处理" : "已加入下载任务", "ok"); pollJobs(); });
}
let _missions = null;
async function loadMissions() {
  if (_missions) return;
  try {
    const {missions} = await api("/api/missions");
    _missions = missions || [];
    $("missionlist").innerHTML = _missions.map(m => `<option value="${esc(m.mission_id)}">${esc(m.name || "")}</option>`).join("");
  } catch (e) {}
}

/* ═══ 全局动作 ═══ */
async function doPoll(btn) { await act(btn, async () => { await api("/api/poll", "POST"); toast("轮询已启动", "ok"); pollJobs(); }); }
async function doDownload(btn) { await act(btn, async () => { await api("/api/download", "POST"); toast("批量下载已启动", "ok"); pollJobs(); }); }
async function doPublishAll(schedule, btn) {
  if (!confirm(schedule ? `按错峰档位给全部待发布条目（${counts.ready || 0} 条）定时发布？` : `立即发布全部待发布条目（${counts.ready || 0} 条, 受每日限额约束）？`)) return;
  await act(btn, async () => { await api(`/api/publish-all?schedule=${schedule}`, "POST"); toast(schedule ? "错峰发布已启动" : "批量发布已启动", "ok"); pollJobs(); });
}
async function doVerify(btn) {
  await act(btn, async () => {
    const r = await api("/api/verify", "POST");
    const dead = (r.results || []).filter(x => x.alive === false).length;
    toast(`巡检完成: ${(r.results || []).length} 条, ${dead} 条失效`, dead ? "err" : "ok"); loadAll();
  });
}
async function doReconcile(btn) {
  await act(btn, async () => {
    const r = await api("/api/reconcile", "POST");
    toast(`调和完成: 清残留 ${(r.orphans || []).length} · 中途态 ${(r.stuck_downloaded || []).length}`, "ok"); loadAll();
  });
}
async function doCleanup(btn) {
  if (!confirm("清理孤儿目录 / 已跳过 / 超过 7 天的失败条目的本地文件？")) return;
  await act(btn, async () => { const r = await api("/api/cleanup?days=7", "POST"); toast(`清理完成: 释放 ${r.freed_gb} GB`, "ok"); loadAll(); });
}
/* 新建本地稿件(原创线): 浏览器上传 或 本机路径 */
let impMode = "upload", impFile = null;
function openImport() {
  impFile = null; impTab("upload");
  for (const id of ["impPath", "impCover", "impTitle", "impDesc", "impTags", "impCoverFile"]) if ($(id)) $(id).value = "";
  $("impFileName").textContent = "点击选择视频，或把文件拖到这里";
  $("impFileHint").textContent = "mp4 / mov / mkv / webm / flv / avi / ts / m4v";
  $("impDrop").classList.remove("has"); $("impBar").classList.add("hidden"); $("impStat").textContent = "";
  drawLineList(); $("impModal").showModal();
}
function impTab(m) {
  impMode = m;
  $("impUpload").classList.toggle("hidden", m !== "upload");
  $("impPathBox").classList.toggle("hidden", m !== "path");
  $("impTabs").querySelectorAll("a").forEach(a => a.classList.toggle("on", a.dataset.m === m));
}
function fmtSize(n) { return n >= 1 << 30 ? (n / (1 << 30)).toFixed(2) + " GB" : (n / (1 << 20)).toFixed(1) + " MB"; }
function impPick(f) {
  if (!f) return;
  impFile = f;
  $("impFileName").textContent = f.name; $("impFileHint").textContent = fmtSize(f.size) + " · 点击可重选";
  $("impDrop").classList.add("has");
}
// fetch 拿不到上传进度, 大文件用 XHR
function xhrUpload(url, file, onProg) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open("POST", url);
    x.upload.onprogress = e => e.lengthComputable && onProg(e.loaded / e.total);
    x.onload = () => { let d = {}; try { d = JSON.parse(x.responseText); } catch (e) {}
      x.status >= 200 && x.status < 300 ? resolve(d) : reject(new Error(typeof d.detail === "string" ? d.detail : x.responseText || `HTTP ${x.status}`)); };
    x.onerror = () => reject(new Error("上传中断(网络或服务不可达)"));
    x.send(file);
  });
}
function importOpts() {
  return {line: $("impLine").value.trim() || "local", title: $("impTitle").value.trim(), desc: $("impDesc").value.trim(),
          tags: $("impTags").value.trim(), subtitle: $("impSub").value, dub: $("impDub").value};
}
async function doImport(btn) {
  const opts = importOpts(), proc = $("impProc").checked;
  if (!/^[a-z0-9][a-z0-9_-]{0,19}$/.test(opts.line)) { toast("内容线需小写字母/数字/_/-, ≤20 字符", "err"); return; }
  if (impMode === "path" ? !$("impPath").value.trim() : !impFile) { toast(impMode === "path" ? "请填文件路径" : "请先选择视频文件", "err"); return; }
  await act(btn, async () => {
    let r;
    if (impMode === "path") {
      r = await api("/api/import", "POST", {path: $("impPath").value.trim(), cover: $("impCover").value.trim(), ...opts, process: proc});
    } else {
      const cover = $("impCoverFile").files?.[0];
      $("impBar").classList.remove("hidden");
      // 自带封面: 先只入库 → 传封面 → 再开始处理(处理中的条目不能改封面)
      r = await xhrUpload("/api/import/upload?" + new URLSearchParams({filename: impFile.name, ...opts, process: proc && !cover}), impFile, p => {
        $("impBar").innerHTML = `<i style="width:${Math.round(p * 100)}%"></i>`;
        $("impStat").textContent = p < 1 ? `上传中 ${Math.round(p * 100)}%` : "上传完成, 入库中…"; });
      if (cover) {
        $("impStat").textContent = "设置封面…";
        try { await api(`/api/items/${r.id}/cover?mode=upload`, "POST", cover); r.cover = "own"; }
        catch (e) { toast("封面没设上: " + e.message + "（稿件已创建, 可在详情里重传）", "err"); }
        if (proc) r.job_id = (await api(`/api/items/${r.id}/process`, "POST")).job_id;
      }
    }
    $("impModal").close();
    const cv = {own: "用自带封面", auto: "自动封面", none: "暂无封面, 请在详情的封面面板上传"}[r.cover] || "";
    toast(`${r.revived ? "已恢复" : "已创建"} #${r.id}${r.job_id ? ", 处理中…" : ""}${cv ? " · " + cv : ""}`, "ok");
    curOrigin = "local"; go("queue", "new");
    loadAll(); pollJobs();
  });
  $("impBar").classList.add("hidden"); $("impStat").textContent = "";
}
function doVerifyCode() { $("vcCode").value = ""; $("vcModal").showModal(); setTimeout(() => $("vcCode").focus(), 80); }
async function submitVerifyCode() {
  try {
    const r = await api("/api/verify-code", "POST", {code: $("vcCode").value.trim()});
    if (r.ok) { $("vcModal").close(); toast("验证码已送达投递进程", "ok"); }
    else toast(r.error || "验证码格式不对", "err");
  } catch (e) { toast(e.message, "err"); }
}
let _biliAuth = "", _biliTimer = null;
function stopBiliTimer() { if (_biliTimer) { clearInterval(_biliTimer); _biliTimer = null; } }
async function openBiliLogin() {
  const st = $("biliQrStatus");
  if (!$("biliModal").open) $("biliModal").showModal();
  st.textContent = "生成中…"; $("biliQr").removeAttribute("src");
  stopBiliTimer();
  try {
    const r = await api("/api/bili/qrcode");
    _biliAuth = r.auth_code; $("biliQr").src = r.img; st.textContent = "等待扫码…";
    _biliTimer = setInterval(async () => {
      try {
        const p = await api("/api/bili/qrcode/poll?auth_code=" + encodeURIComponent(_biliAuth));
        if (p.status === "done") {
          stopBiliTimer(); st.textContent = "登录成功"; toast("B站登录成功", "ok");
          setTimeout(() => { $("biliModal").close(); platsReady = false; loadAll(); }, 800);
        } else if (p.status === "scanned") st.textContent = "已扫码, 请在 APP 上确认";
        else if (p.status === "expired") { stopBiliTimer(); st.textContent = "二维码已过期, 点「重新生成」"; }
        else if (p.status === "error") { stopBiliTimer(); st.textContent = "登录失败: " + (p.msg || ""); }
      } catch (e) {}
    }, 2000);
  } catch (e) { st.textContent = "生成失败: " + e.message; }
}

/* ═══ 素材库: 全文检索 + 资产质量 + 单链接采集 ═══ */
async function renderLibrary() {
  const _libBody = $("libBody");
  if (!_libBody || !_libBody.innerHTML) $("view").innerHTML = `<div class="page">
    <div class="page-h"><div><p>每条素材都是长期资产：标题/简介/标签/UP主/字幕全文可搜, QA 与剪辑子资产挂在母素材上。</p></div></div>
    <div class="card" style="margin-bottom:12px"><div class="card-h">单链接采集</div><div class="card-b">
      <div class="row"><input id="urlImport" class="input grow" placeholder="粘贴 yt-dlp 支持的任意视频链接, 回车入队"
        onkeydown="if(event.key==='Enter')doImportUrl(this.nextElementSibling)">
        <button class="btn primary" onclick="doImportUrl(this)">${ic("plus")}采集链接</button></div>
      <div class="row wrap" style="margin-top:8px;gap:8px">
        <input id="urlLine" class="input sm" style="width:130px" list="linelist" placeholder="内容线(默认 url)">
        <label class="check"><input type="checkbox" id="urlProc" checked>入库后立即下载处理</label>
        <span class="faint" style="font-size:12px">RSS/RSSHub 订阅在「订阅源」里添加</span>
      </div></div></div>
    <div class="card" style="margin-bottom:12px"><div class="card-b row wrap" style="align-items:end">
      <label class="field grow"><span class="lab">全文搜索 <small>字幕也能搜</small></span>
        <input id="libq" class="input" placeholder="标题 / 简介 / 标签 / UP主 / 字幕关键词" oninput="libSearchDeb()"></label>
      <label class="field" style="width:150px"><span class="lab">内容线</span><input id="libline" list="linelist" class="input" oninput="loadLibrary()"></label>
      <label class="field" style="width:150px"><span class="lab">来源</span><select id="liborigin" class="select" onchange="loadLibrary()">
        <option value="">全部</option><option value="feed">订阅/链接</option><option value="local">本地/二创</option></select></label>
      <label class="check" style="padding-bottom:8px"><input type="checkbox" id="libHasFile" checked onchange="loadLibrary()">仅可剪辑素材</label>
      <button class="btn" onclick="loadLibrary()">${ic("refresh")}刷新</button>
      <button class="btn ghost" title="历史资产补建媒体信息/QA/全文索引" onclick="refreshAssetsAll(this)">重建索引</button>
    </div></div>
    <div class="card"><table class="table"><thead><tr><th></th><th>素材</th><th>内容线</th><th>媒体</th><th>QA</th><th>剪辑</th><th>状态</th><th>操作</th></tr></thead>
      <tbody id="libBody"></tbody></table></div></div>`;
  await loadLibrary();
}
let _libT = null;
function libSearchDeb() { clearTimeout(_libT); _libT = setTimeout(loadLibrary, 350); }
async function doImportUrl(btn) {
  const inp = $("urlImport"), url = inp.value.trim();
  if (!url) { toast("先粘贴链接", "err"); return; }
  await act(btn, async () => {
    const r = await api("/api/import-url", "POST", {url, line: $("urlLine").value.trim() || "url", process: $("urlProc").checked});
    inp.value = ""; toast(`已采集 #${r.id}${r.job_id ? ", 下载处理已启动" : ""}`, "ok");
    pollJobs(); loadLibrary();
  });
}
async function loadLibrary() {
  if (view !== "library") return;
  const qs = new URLSearchParams({limit: "80"});
  if ($("libq")?.value.trim()) qs.set("q", $("libq").value.trim());
  if ($("libline")?.value.trim()) qs.set("line", $("libline").value.trim());
  if ($("liborigin")?.value) qs.set("origin", $("liborigin").value);
  qs.set("require_file", $("libHasFile")?.checked ? "true" : "false");
  try {
    const data = await api("/api/library?" + qs);
    curItems = data.items || [];              // 抽屉复用当前列表做上/下一条
    setHtml($("libBody"), curItems.length ? curItems.map(it => {
      const media = it.media || {}, qa = it.qa || {};
      const res = media.width ? `${media.width}×${media.height}` : "—";
      const qab = qa.ok === true ? '<span class="badge ok">QA通过</span>' : qa.ok === false ? `<span class="badge err" title="${esc((qa.problems || []).join(' / '))}">QA异常</span>` : '<span class="badge">未检测</span>';
      const st = ST[it.status] || [it.status, ""];
      return `<tr onclick="openDrawer(${it.id})" style="cursor:pointer">
        <td style="width:74px">${it.cover_path_url ? `<img class="libcover" src="${esc(it.cover_path_url)}" loading="lazy">` : `<div class="libcover none"></div>`}</td>
        <td><div style="font-weight:600" class="clamp2">${esc(it.title || it.orig_title || "未命名")}</div>
          <div class="faint truncate" style="max-width:420px;font-size:11.5px">${esc(it.uploader || it.source_name || "")} · ${esc(it.platform || "")} · ${fmtDur(it.duration)}</div></td>
        <td><span class="badge" style="${esc(lineBadge(it.line))}">${esc(`${lineIcon(it.line)} ${lineName(it.line)}`.trim())}</span></td>
        <td class="faint">${res}<br>${media.duration ? fmtDur(media.duration) : ""}</td>
        <td>${qab}</td>
        <td>${it.clip_count ? `<span class="badge vio">${it.clip_count} 条</span>` : '<span class="faint">—</span>'}</td>
        <td><span class="badge ${st[1]}">${st[0]}</span></td>
        <td onclick="event.stopPropagation()"><div class="row" style="gap:4px">
          ${it.file_path ? `<button class="btn sm accent" title="进入 AI 剪辑工坊" onclick="go('studio','${it.id}')">剪辑</button>` : `<button class="btn sm ghost" disabled title="本地文件不存在, 不能剪辑">无文件</button>`}
          <button class="btn sm ghost" title="重新探测媒体信息/QA/索引" onclick="refreshAsset(${it.id},this)">${ic("refresh")}</button>
        </div></td></tr>`;
    }).join("") : `<tr><td colspan="8"><div class="empty">${ic("folder")}没有匹配素材</div></td></tr>`);
  } catch (e) { toast(e.message, "err"); }
}
async function refreshAsset(id, btn) {
  await act(btn, async () => { await api(`/api/items/${id}/refresh-asset`, "POST"); toast("资产信息已刷新", "ok"); loadLibrary(); });
}
async function refreshAssetsAll(btn) {
  await act(btn, async () => {
    const r = await api("/api/assets/refresh", "POST");
    toast(`索引重建已启动 ${r.job_id}`, "ok"); pollJobs();
  });
}

/* ═══ 片库: 片名找资源 → 下载 → 生肉转熟肉 → 仅自己可见上传 ═══ */
let showCur = null, showEps = [], showCaps = {}, showCands = [], showEnv = {};
const SHOW_KINDS = [["tv", "电视剧"], ["movie", "电影"], ["show", "综艺"]];
const PROV_KINDS = [["torznab", "Torznab (Prowlarr / Jackett)"], ["ytdlp", "yt-dlp 站内搜索"], ["http", "自定义 JSON 接口"]];
function fmtSize(b) { return !b ? "—" : b >= 1e9 ? (b / 1e9).toFixed(2) + " GB" : Math.round(b / 1e6) + " MB"; }
function epTag(e) { return e.episode ? (e.season ? `S${String(e.season).padStart(2, "0")}` : "") + `E${String(e.episode).padStart(2, "0")}` : "正片"; }
async function renderShows(arg) {
  const id = +(arg || 0);
  showCur = null; showEps = []; showCands = [];
  if (id) {
    $("view").innerHTML = `<div class="page"><div class="empty">加载中…</div></div>`;
    showCur = {id};
    return loadShow();
  }
  $("view").innerHTML = `<div class="page">
    <div class="page-h"><div><p>建一部剧 → 按片名搜资源或导入本机文件 → 自动配中文字幕并烧录 → 手动点上传。片库里的分集<b>一律仅自己可见</b>, 不进批量发布。</p></div></div>
    <div class="card" style="margin-bottom:12px"><div class="card-b row wrap" style="align-items:flex-end">
      <label class="field grow"><span class="lab">片名</span><input id="showNewTitle" class="input" placeholder="如 黑镜 / Black Mirror" onkeydown="if(event.key==='Enter')showCreate()"></label>
      <label class="field" style="width:130px"><span class="lab">类型</span><select id="showNewKind" class="select">${SHOW_KINDS.map(([k, n]) => `<option value="${k}">${n}</option>`).join("")}</select></label>
      <button class="btn primary" onclick="showCreate(this)">${ic("plus")}新建</button>
    </div></div>
    <div class="shows-grid" id="showsGrid"></div></div>`;
  await loadShows();
}
async function loadShows() {
  if (view !== "shows" || showCur) return;
  try {
    const {series} = await api("/api/series");
    setHtml($("showsGrid"), (series || []).length ? series.map(s => `<div class="showcard" onclick="go('shows','${s.id}')">
      ${s.poster_url ? `<img class="poster" src="${esc(s.poster_url)}" loading="lazy">` : s.cover_url ? `<img src="${esc(s.cover_url)}" loading="lazy">` : `<div class="ph">${ic("film")}</div>`}
      <div class="t clamp2">${esc(s.title)}${s.follow ? ` <span class="badge info">追更中</span>` : ""}</div>
      <div class="faint" style="font-size:11.5px">${esc((SHOW_KINDS.find(k => k[0] === s.kind) || ["", ""])[1])} · ${s.episodes || 0} 集 · 就绪 ${s.ready || 0} · 已传 ${s.published || 0}</div></div>`).join("")
      : `<div class="empty" style="grid-column:1/-1">${ic("film")}片库还是空的, 先在上面新建一部</div>`);
  } catch (e) { toast(e.message, "err"); }
}
async function showCreate(btn) {
  const title = $("showNewTitle").value.trim();
  if (!title) { toast("先填片名", "err"); return; }
  await act(btn, async () => { const r = await api("/api/series", "POST", {title, kind: $("showNewKind").value}); go("shows", String(r.id)); });
}
async function loadShow() {
  if (view !== "shows" || !showCur) return;
  try {
    const [d, caps] = await Promise.all([api(`/api/series/${showCur.id}`), api("/api/series/caps")]);
    if (!d.series) throw new Error("剧集不存在");
    const first = !showCur.title;
    showCur = d.series; showEps = d.episodes || []; showCaps = caps.platforms || {}; showEnv = caps.env || {};
    curItems = showEps;                        // 抽屉复用: 点分集开详情
    if (first) drawShowShell();
    drawShowMeta(); drawShowEps(); drawShowCaps(first);
  } catch (e) {
    toast(e.message, "err");
    if (showCur && !showCur.title) $("view").innerHTML = `<div class="page"><div class="empty">${ic("film")}打不开这部剧: ${esc(e.message)}
      <div style="margin-top:12px"><button class="btn" onclick="go('shows')">${ic("left")}回片库</button></div></div></div>`;
  }
}
// 熟肉链路体检: 字幕总开关/烧录/翻译模型 任一没就绪就在页面顶上直说, 免得处理完才发现还是生肉
function showEnvAlert() {
  const w = [];
  if (showEnv.subtitles === false) w.push("字幕功能未启用(设置 → 字幕 → 启用中文字幕), 分集不会配字幕");
  else {
    if (showEnv.llm === false) w.push("翻译模型不可用(设置 → LLM), 外语字幕不会被翻译成中文");
    if (showEnv.burn === false) w.push("「烧录进画面」已关闭, 字幕只存 .srt 不会出现在上传的视频里");
  }
  return w.length ? `<div class="alert warn" style="margin-bottom:12px">${w.map(esc).join("<br>")} <a class="link" onclick="go('settings')">去设置</a></div>` : "";
}
function drawShowShell() {
  const s = showCur;
  $("title").textContent = s.title;
  $("view").innerHTML = `<div class="page">
    <div class="page-h"><button class="btn ghost" onclick="go('shows')">${ic("left")}片库</button>
      <span class="badge vio">${ic("shield", "sm")}仅自己可见</span><div class="grow"></div>
      <button class="btn ghost" onclick="showDelete(${s.id})">${ic("trash")}删除分组</button></div>
    ${showEnvAlert()}
    <div class="card" style="margin-bottom:12px"><div class="card-b showmeta" id="showMeta"></div><div id="showMetaCands"></div></div>
    <div class="card" style="margin-bottom:12px"><div class="card-h">找资源<span class="sub">搜索源在 设置 → 片库搜索 里配置, 只搜你自己接入的源</span></div><div class="card-b">
      <div class="row"><input id="showQ" class="input grow" value="${esc(s.orig_title || s.title)}" placeholder="片名 (可带季/集, 如 Black Mirror S03)" onkeydown="if(event.key==='Enter')showSearch()">
        <label class="check" title="用 LLM 把片名扩成原名/英文名再搜"><input type="checkbox" id="showExpand" checked>LLM 扩展片名</label>
        <button class="btn primary" onclick="showSearch(this)">${ic("search")}搜索</button></div>
      <div id="showCands" style="margin-top:10px"></div></div></div>
    <div class="card" style="margin-bottom:12px"><div class="card-h">导入本机文件<span class="sub">单个视频或整季目录; 同名外挂字幕自动带上, 文件名里的 S01E03 / 第3集 自动识别</span></div><div class="card-b row wrap" style="align-items:flex-end">
      <label class="field grow"><span class="lab">绝对路径</span><input id="showPath" class="input" placeholder="/Users/me/Downloads/Show.S01 或 …/Show.S01E01.mkv"></label>
      <label class="field" style="width:190px"><span class="lab">字幕</span><select id="showSubPol" class="select">
        <option value="">自动 (现成字幕优先, 没有再转写)</option><option value="always">强制转写+翻译</option><option value="subs_only">只用现成字幕</option><option value="never">不加字幕</option></select></label>
      <button class="btn" onclick="showImport(this)">${ic("download")}导入并处理</button>
      <label class="check" style="flex-basis:100%" title="字幕翻译完先停下, 你在页面上改好译文再烧进画面; 烧录后原片会删除, 无法重烧">
        <input type="checkbox" id="showReview">烧录前先让我校对字幕 (对搜索下载的资源同样生效)</label></div></div>
    <div class="card" style="margin-bottom:12px"><div class="card-h">分集<span class="sub" id="showEpCnt"></span><div class="grow"></div>
        <button class="btn sm" onclick="showProcess(this)">${ic("spark", "sm")}处理未完成分集</button></div>
      <div id="showEps"></div><div id="showSubBox"></div></div>
    <div class="card" style="margin-bottom:12px"><div class="card-h">上传<span class="sub">只能勾支持「仅自己可见」的平台; 不支持的平台不会被投递</span></div><div class="card-b">
      <div class="plat-pick" id="showPlats"></div>
      <div class="row" style="margin-top:10px"><button class="btn primary" onclick="showPublish(this)">${ic("send")}上传全部就绪分集 (仅自己可见)</button>
        <span class="faint" style="font-size:11.5px">含上次上传失败的分集; 已传成功的平台自动跳过; B站上传后会回读确认确实是私密; 本地文件默认保留</span></div></div></div>
    <div class="card"><div class="card-h">剧集信息与翻译</div><div class="card-b g2">
      <label class="field"><span class="lab">显示片名</span><input id="showTitle" class="input" value="${esc(s.title)}"></label>
      <label class="field"><span class="lab">原名 / 英文名</span><input id="showOrig" class="input" value="${esc(s.orig_title)}" placeholder="搜资源时更容易命中"></label>
      <label class="field"><span class="lab">合集 / 播放列表名</span><input id="showColl" class="input" value="${esc(s.collection)}" placeholder="仅 YouTube 播放列表生效; B站私密稿暂不归入合集"></label>
      <label class="field"><span class="lab">类型</span><select id="showKind" class="select">${SHOW_KINDS.map(([k, n]) => `<option value="${k}" ${k === s.kind ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      <div class="field span2"><span class="lab">追更 <small>定时搜新集 → 下载 → 配字幕烧录, 停在待上传; 只追集号比已有更大的, 每次最多几集在设置里调</small></span>
        <div class="row wrap">
          <label class="switch"><input type="checkbox" id="showFollow" ${s.follow ? "checked" : ""}><i></i></label>
          <input id="showFollowQ" class="input grow" value="${esc(s.follow_q || "")}" placeholder="检索词 (留空 = 用原名/片名)">
          <input id="showFollowS" class="input" style="width:110px" type="number" min="0" value="${s.follow_season || ""}" placeholder="限定第几季" title="0 或留空 = 不限">
          <button type="button" class="btn" onclick="showFollowNow(this)">${ic("refresh")}立即检查</button>
          <span class="faint" style="font-size:11.5px" id="showFollowAt">${s.followed_at ? "上次检查 " + fmtAgo(s.followed_at) : "还没检查过"}</span></div></div>
      <label class="field span2"><span class="lab">B站分区 <small>该剧分集投 B站时用的分区; 改动会同步到未上传的分集</small></span>
        <select id="showTid" class="select"><option value="0">默认 (生活-日常)</option>${Object.entries(tids).map(([v, n]) =>
          `<option value="${v}" ${+v === (s.tid || 0) ? "selected" : ""}>${esc(n)} (${v})</option>`).join("")}</select></label>
      <label class="field span2"><span class="lab">术语表 <small>翻译时强制遵循, 保证人名/称谓全剧一致</small></span>
        <textarea id="showGloss" rows="4" class="textarea mono" placeholder="每行一条: Lacie = 蕾西">${esc(s.glossary)}</textarea></label>
      <div class="field span2"><div class="row"><button class="btn" onclick="showSave(this)">${ic("save")}保存</button></div></div></div></div></div>`;
  drawShowCands();
}
function drawShowEps() {
  if (!$("showEps")) return;
  const done = showEps.filter(e => e.status === "published").length, ready = showEps.filter(e => e.status === "ready").length;
  $("showEpCnt").textContent = `共 ${showEps.length} 集 · 就绪 ${ready} · 已上传 ${done}`;
  setHtml($("showEps"), showEps.length ? `<table class="table"><tbody>${showEps.map(e => {
    const st = ST[e.status] || [e.status, ""], pg = J.progress[e.id];
    let legs = ""; try { legs = Object.values(JSON.parse(e.extra_pub || "{}")).filter(r => r.ok != null).map(r =>
      r.ok && r.private === false ? `<span class="badge err" title="${esc(r.msg || "")}">⚠ ${esc(r.name || "")} 当前公开</span>`
      : `<span class="badge ${r.ok ? "ok" : "err"}" title="${esc(r.msg || (r.private ? "已回读确认仅自己可见" : ""))}">${r.ok ? "✓" : "✗"} ${esc(r.name || "")}${r.private ? " · 私密" : ""}</span>`).join(" "); } catch (x) {}
    return `<tr onclick="openDrawer(${e.id})" style="cursor:pointer"><td style="width:74px"><span class="badge line">${epTag(e)}</span></td>
      <td><div style="font-weight:600" class="truncate">${esc(e.title || e.orig_title || "")}</div>
        <div class="faint" style="font-size:11.5px">${fmtDur(e.duration)} ${watchInfo(e.id)}${pg ? ` · ${esc(pg.stage)}${pg.pct != null ? " " + Math.round(pg.pct * 100) + "%" : ""}` : e.fail_reason ? " · " + esc(e.fail_reason.slice(0, 80)) : ""}</div></td>
      <td>${subBadge(e)}</td><td>${legs}</td><td style="width:80px"><span class="badge ${st[1]}">${st[0]}</span></td>
      <td style="width:210px" onclick="event.stopPropagation()"><div class="row" style="gap:4px;justify-content:flex-end">
        ${e.file_path_url ? `<button class="btn sm ghost" title="在本机直接看 (记住观看进度)" onclick="playEp(${e.id})">${ic("play", "sm")}</button>` : ""}
        ${subHeld(e) ? `<button class="btn sm primary" title="译文已出, 核对后再烧录" onclick="showSubEdit(${e.id})">校对字幕</button>` : ""}
        ${e.status === "ready" || (e.status === "failed" && e.extra_pub) ? `<button class="btn sm accent" title="只上传这一集 (仅自己可见)" onclick="showPublish(this,${e.id})">上传</button>` : ""}
        ${(e.status === "new" || e.status === "downloaded") && !subHeld(e) ? `<button class="btn sm" title="配字幕并烧录" onclick="downloadOne(${e.id},this)">处理</button>` : ""}
        ${e.status !== "published" ? `<button class="btn sm ghost" title="文件名识别错了? 改季/集号" onclick="showRenumber(${e.id})">集号</button>` : ""}</div></td></tr>`;
  }).join("")}</tbody></table>` : `<div class="empty">${ic("inbox")}还没有分集: 上面搜资源下载, 或导入本机文件</div>`);
}
// 资料头: 海报 + 年份/原名/简介; 「匹配资料」列出各资料库候选让用户挑
function drawShowMeta() {
  const s = showCur, box = $("showMeta"); if (!box || !s) return;
  setHtml(box, `${s.poster_url ? `<img class="poster" src="${esc(s.poster_url)}">` : `<div class="poster ph">${ic("image")}</div>`}
    <div class="grow"><div style="font-size:16px;font-weight:650">${esc(s.title)} <span class="faint" style="font-weight:400;font-size:12.5px">${esc([s.year, s.orig_title].filter(Boolean).join(" · "))}</span>
        ${s.follow ? `<span class="badge info">追更中</span>` : ""}</div>
      <p class="muted" style="font-size:12.5px;line-height:1.6;margin:8px 0 10px;white-space:pre-wrap">${esc(s.note || "还没有简介。点「匹配资料」从资料库配上海报、年份和简介。")}</p>
      <button class="btn sm" onclick="showMetaSearch(this)">${ic("search", "sm")}${s.meta_src ? "重新匹配资料" : "匹配资料"}</button>
      ${s.meta_src ? `<span class="faint" style="font-size:11px;margin-left:6px">来源 ${esc(s.meta_src.split(":")[0])}</span>` : ""}</div>`);
}
let showMetaList = [];
async function showMetaSearch(btn) {
  await act(btn, async () => {
    const r = await api(`/api/series/${showCur.id}/meta/search`, "POST", {q: showCur.title});
    showMetaList = r.results || [];
    const errs = Object.entries(r.errors || {}).map(([p, m]) => `<span class="faint" style="font-size:11px;color:var(--err)">${esc(p)} 连不上</span>`).join(" ");
    $("showMetaCands").innerHTML = `<div class="card-b" style="border-top:1px solid var(--line)">
      <div class="row" style="margin-bottom:8px"><b>挑一个对得上的</b>${errs}<div class="grow"></div><button class="btn sm ghost" onclick="$('showMetaCands').innerHTML=''">收起</button></div>
      ${showMetaList.length ? `<div class="metacands">${showMetaList.map((c, i) => `<div class="metacand" onclick="showMetaApply(${i},this)">
        ${c.poster ? `<img src="${esc(c.poster)}" loading="lazy" referrerpolicy="no-referrer">` : `<div class="ph">${ic("image")}</div>`}
        <div class="t clamp2">${esc(c.title)}</div><div class="faint" style="font-size:11px">${esc([c.year, c.source].filter(Boolean).join(" · "))}</div></div>`).join("")}</div>`
        : `<div class="empty" style="padding:20px">没查到, 换个写法或填上原名再试</div>`}</div>`;
  });
}
async function showMetaApply(i, el) {
  const c = showMetaList[i]; if (!c) return;
  el?.classList?.add("busy");
  try {
    const r = await api(`/api/series/${showCur.id}/meta/apply`, "POST", {candidate: c});
    $("showMetaCands").innerHTML = ""; toast(r.warn || "资料已更新", r.warn ? "err" : "ok");
    await loadShow();
    if ($("showOrig") && !$("showOrig").value) $("showOrig").value = showCur.orig_title || "";
  } catch (e) { toast(e.message, "err"); el?.classList?.remove("busy"); }
}
async function showFollowNow(btn) {
  await act(btn, async () => { await api(`/api/series/${showCur.id}/follow-check`, "POST"); toast("开始检查新集, 进度见「任务」页", "ok"); pollJobs(); });
}
function subHeld(e) { return e.sub_hold === 1 && e.status === "downloaded" && !!e.subtitle_path; }
// 烧录前校对: 直接改整份 srt(时间轴别动, 只改文字); 保存后「确认并烧录」才继续
async function showSubEdit(id) {
  const e = showEps.find(x => x.id === id), box = $("showSubBox");
  if (!e || !box) return;
  try {
    const r = await api(`/api/items/${id}/subtitle`);
    box.innerHTML = `<div class="card-b" style="border-top:1px solid var(--line)">
      <div class="row" style="margin-bottom:8px"><b>校对字幕 · ${esc(e.title || epTag(e))}</b><span class="faint" style="font-size:11.5px">只改文字, 不要动序号和时间轴; 确认后开始烧录, 烧完不能再改</span></div>
      <textarea id="showSubText" class="textarea mono" rows="16" spellcheck="false">${esc(r.text)}</textarea>
      <div class="row" style="margin-top:8px"><button class="btn" onclick="showSubSave(${id},this)">${ic("save")}保存</button>
        <button class="btn primary" onclick="showSubSave(${id},this,true)">${ic("check")}确认并烧录</button>
        <button class="btn ghost" onclick="$('showSubBox').innerHTML=''">收起</button></div></div>`;
    $("showSubText").scrollIntoView?.({behavior: "smooth", block: "center"});
  } catch (err) { toast(err.message, "err"); }
}
async function showSubSave(id, btn, approve) {
  await act(btn, async () => {
    const r = await api(`/api/items/${id}/subtitle`, "PUT", {text: $("showSubText").value});
    if (!approve) { toast(`已保存 ${r.cues} 条字幕`, "ok"); return; }
    await api(`/api/items/${id}/subtitle/approve`, "POST");
    $("showSubBox").innerHTML = ""; toast("已确认, 开始烧录", "ok"); pollJobs(); loadShow();
  });
}
function drawShowCaps(first) {
  // 只在首次渲染: 之后的刷新不能冲掉用户手动改过的勾选。B站支持私密且已登录时默认勾上
  if (!$("showPlats") || !first) return;
  $("showPlats").innerHTML = Object.entries(showCaps).map(([p, c]) => `<label class="check" data-pl="${esc(p)}" title="${esc(c.hint || (c.logged_in === false ? "未登录" : ""))}" style="${c.private ? "" : "opacity:.5"}">
    <input type="checkbox" class="show-plat" ${c.private ? "" : "disabled"} ${c.private && p === "bilibili" && c.logged_in !== false ? "checked" : ""}>${esc(c.name)}${
      !c.private ? ` <span class="faint" style="font-size:11px">${esc(c.hint || "不支持私密")}</span>` : c.logged_in === false ? ` <span class="badge warn">未登录</span>` : ""}</label>`).join("");
}
function drawShowCands(errors, queries) {
  const box = $("showCands"); if (!box) return;
  const errs = Object.entries(errors || {}).map(([p, m]) => `<div class="faint" style="font-size:11.5px;color:var(--err)">${esc(p)}: ${esc(m)}</div>`).join("");
  if (!showCands.length) { box.innerHTML = errs + (queries ? `<div class="empty" style="padding:24px">没有搜到结果 (检索词: ${esc(queries.join(" / "))})</div>` : ""); return; }
  box.innerHTML = errs + `<div class="faint" style="font-size:11.5px;margin-bottom:6px">检索词: ${esc((queries || []).join(" / "))} · ${showCands.length} 条, 按做种数/画质/命中度排序</div>
    <table class="table"><thead><tr><th></th><th>资源</th><th>集</th><th>画质</th><th>大小</th><th>做种</th><th>来源</th></tr></thead><tbody>${showCands.map((c, i) => `<tr>
      <td style="width:28px"><input type="checkbox" class="cand-sel" data-i="${i}"></td>
      <td><div class="truncate" style="max-width:520px" title="${esc(c.title)}">${esc(c.title)}</div></td>
      <td class="faint">${c.episode ? epTag(c) : "—"}</td><td>${c.quality ? `<span class="badge info">${esc(c.quality)}</span>` : "—"}</td>
      <td class="faint">${fmtSize(c.size)}</td><td class="faint">${c.seeders ?? "—"}</td>
      <td><span class="badge line">${esc(c.provider)} · ${esc(c.kind)}</span></td></tr>`).join("")}</tbody></table>
    <div class="row" style="margin-top:10px"><button class="btn primary" onclick="showFetch(this)">${ic("download")}下载选中并处理</button>
      <span class="faint" style="font-size:11.5px">磁力/种子走 aria2, 其余链接走 yt-dlp; 进度在「任务」页</span></div>`;
}
async function showSearch(btn) {
  const q = $("showQ").value.trim();
  if (!q) { toast("先填片名", "err"); return; }
  await act(btn, async () => {
    const r = await api("/api/finder/search", "POST", {q, expand: $("showExpand").checked});
    showCands = r.results || []; drawShowCands(r.errors, r.queries);
  });
}
async function showFetch(btn) {
  const picked = [...document.querySelectorAll(".cand-sel")].filter(x => x.checked).map(x => showCands[+x.dataset.i]);
  if (!picked.length) { toast("先勾选要下载的资源", "err"); return; }
  await act(btn, async () => {
    await api("/api/finder/fetch", "POST", {series_id: showCur.id, candidates: picked, process: true, review: !!$("showReview")?.checked});
    toast(`已开始下载 ${picked.length} 个资源`, "ok"); pollJobs();
  });
}
async function showImport(btn) {
  const path = $("showPath").value.trim();
  if (!path) { toast("先填本机路径", "err"); return; }
  await act(btn, async () => {
    const r = await api(`/api/series/${showCur.id}/import`, "POST", {path, subtitle: $("showSubPol").value, process: true, review: !!$("showReview")?.checked});
    const bad = (r.results || []).filter(x => !x.ok).length, warn = (r.results || []).find(x => x.warn);
    $("showPath").value = ""; toast(`已收入 ${r.imported} 集${bad ? `, ${bad} 个失败` : ""}, 开始处理`, bad ? "err" : "ok");
    if (warn) toast(warn.warn, "err");
    pollJobs(); loadShow();
  });
}
async function showProcess(btn) {
  await act(btn, async () => { await api(`/api/series/${showCur.id}/process`, "POST"); toast("开始处理", "ok"); pollJobs(); });
}
async function showPublish(btn, epId) {
  const platforms = [...document.querySelectorAll("#showPlats [data-pl]")].filter(r => r.querySelector(".show-plat")?.checked).map(r => r.dataset.pl);
  if (!platforms.length) { toast("先在下面「上传」里勾选平台", "err"); return; }
  const ep = epId ? showEps.find(e => e.id === epId) : null;
  if (!confirm(`把${ep ? `「${ep.title || epTag(ep)}」` : "全部就绪分集"}以「仅自己可见」上传到: ${platforms.map(p => showCaps[p]?.name || p).join("、")}?`)) return;
  await act(btn, async () => {
    const r = await api(`/api/series/${showCur.id}/publish`, "POST", epId ? {platforms, ids: [epId]} : {platforms});
    toast(`已开始上传 ${r.count} 集, 进度见分集行`, "ok"); pollJobs();
  });
}
async function showRenumber(id) {
  const e = showEps.find(x => x.id === id); if (!e) return;
  const v = prompt("季和集号, 用空格分开 (没有季就填 0), 例: 1 3", `${e.season || 0} ${e.episode || 0}`);
  if (v == null) return;
  const m = v.trim().match(/^(\d{1,2})[\s,，xXeE]+(\d{1,4})$/);
  if (!m) { toast("格式: 季 集, 例 1 3", "err"); return; }
  try { await api(`/api/series/${showCur.id}/episodes/${id}`, "PATCH", {season: +m[1], episode: +m[2]}); loadShow(); } catch (err) { toast(err.message, "err"); }
}
async function showSave(btn) {
  await act(btn, async () => {
    const r = await api(`/api/series/${showCur.id}`, "PATCH", {title: $("showTitle").value.trim(), orig_title: $("showOrig").value.trim(),
      collection: $("showColl").value.trim(), kind: $("showKind").value, glossary: $("showGloss").value, tid: +$("showTid").value || 0,
      follow: !!$("showFollow").checked, follow_q: $("showFollowQ").value.trim(), follow_season: +$("showFollowS").value || 0});
    $("title").textContent = $("showTitle").value.trim() || showCur.title;
    toast(r.retitled ? `已保存, ${r.retitled} 集标题随剧名更新` : "已保存", "ok"); loadShow();
  });
}
async function showDelete(id) {
  if (!confirm("删除这个剧集分组? 分集条目与本地文件会保留, 回到普通本地稿。")) return;
  try { await api(`/api/series/${id}`, "DELETE"); go("shows"); } catch (e) { toast(e.message, "err"); }
}

/* ═══ AI 创作工坊 ═══ */
async function renderStudio(arg) {
  const id = +(arg || 0);
  if (!id) {
    $("view").innerHTML = `<div class="page"><div class="page-h"><div><p>选择一个母素材开始二创。LLM 只能引用真实字幕/场景证据选段, 本地 validator 拒绝越界和重叠, ffmpeg 确定性渲染。</p></div></div>
      <div class="card"><div class="card-h">选择母素材</div><div class="card-b" id="studioPick">加载中…</div></div></div>`;
    try {
      const d = await api("/api/library?limit=100&require_file=true");
      $("studioPick").innerHTML = (d.items || []).filter(x => x.file_path).map(it => `<div class="pickrow" onclick="go('studio','${it.id}')">
        ${it.cover_path_url ? `<img src="${esc(it.cover_path_url)}" class="libcover">` : `<div class="libcover none"></div>`}
        <div class="grow"><b>${esc(it.title || it.orig_title || "未命名")}</b><div class="faint" style="font-size:12px">#${it.id} · ${fmtDur(it.duration)} · ${esc(it.line || "")}</div></div>
        <span class="badge">${(ST[it.status] || [it.status])[0]}</span></div>`).join("") || `<div class="empty">${ic("film")}还没有可剪辑素材</div>`;
    } catch (e) { $("studioPick").textContent = e.message; }
    return;
  }
  if (!$("studioBody") || studioItem?.id !== id) {
    $("view").innerHTML = `<div class="page"><div id="studioBody">加载中…</div></div>`;
  }
  try {
    const it = await api(`/api/items/${id}`);
    studioItem = it; studioPlanData = null;
    drawStudio(it);
    loadClipList(id);
  } catch (e) { $("studioBody").innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}
function drawStudio(it) {
  const media = it.media || {}, qa = it.qa || {};
  $("studioBody").innerHTML = `<div class="studio">
    <div class="col">
      <div class="card"><div class="card-h">母素材 #${it.id}<div class="grow"></div><button class="btn ghost sm" onclick="go('library')">返回素材库</button></div>
        <div class="card-b"><div class="row" style="align-items:flex-start">
          ${it.cover_path_url ? `<img src="${esc(it.cover_path_url)}" class="stcover">` : `<div class="stcover none"></div>`}
          <div class="grow"><b style="font-size:15px">${esc(it.title || it.orig_title || "未命名")}</b>
            <div class="faint" style="font-size:12px;margin-top:4px">${esc(it.uploader || it.source_name || "")} · ${fmtDur(it.duration)} · ${media.width || "?"}×${media.height || "?"}</div>
            <div class="row wrap" style="margin-top:8px">${qa.ok === true ? '<span class="badge ok">QA通过</span>' : qa.ok === false ? '<span class="badge err">QA异常</span>' : '<span class="badge">未检测</span>'}
              <span class="badge">${esc(it.line || "")}</span><span class="badge">${(ST[it.status] || [it.status])[0]}</span></div></div>
        </div></div></div>
      <div class="card"><div class="card-h">剪辑参数</div><div class="card-b">
        <div class="g2" style="grid-template-columns:1fr 1fr 1fr">
          <label class="field"><span class="lab">目标时长(秒)</span><input id="clipTarget" type="number" min="5" max="600" class="input" value="60"></label>
          <label class="field"><span class="lab">画幅</span><select id="clipAspect" class="select"><option value="9:16">9:16 竖屏</option><option value="16:9">16:9 横屏</option><option value="1:1">1:1 方屏</option><option value="4:3">4:3</option></select></label>
          <label class="field"><span class="lab">短片标题 <small>可空</small></span><input id="clipTitle" class="input" maxlength="45" placeholder="AI/母素材标题兜底"></label>
        </div>
        <label class="field" style="margin-top:10px"><span class="lab">人工时间段 <small>可空; 每行 start-end 秒, 填了则跳过 AI 选段</small></span>
          <textarea id="clipSegs" class="textarea" rows="3" placeholder="12.5-28\n65-82"></textarea></label>
        <div class="row wrap" style="margin-top:10px">
          <button class="btn" onclick="studioEvidence(this)">${ic("search")}查看证据包</button>
          <button class="btn" onclick="studioPlan(this)">${ic("spark")}生成剪辑计划</button>
          <button class="btn primary" onclick="studioRender(this)">${ic("film")}直接渲染短片</button>
        </div>
        <div id="studioEvidence" style="margin-top:10px"></div>
        <div id="studioPlan" style="margin-top:10px"></div>
      </div></div>
    </div>
    <div class="col">
      <div class="card"><div class="card-h">剪辑产物<div class="grow"></div><button class="btn ghost sm" onclick="loadClipList(${it.id})">${ic("refresh")}</button></div>
        <div class="card-b" id="clipList"><div class="faint">加载中…</div></div></div>
    </div></div>`;
}
function parseSegsInput() {
  const raw = $("clipSegs")?.value.trim() || "";
  if (!raw) return null;
  const out = [];
  for (const line of raw.split(/[\n,，;；]/)) {
    const m = line.match(/(\d+(?:\.\d+)?)\s*[-~—]\s*(\d+(?:\.\d+)?)/);
    if (m) out.push({start: +m[1], end: +m[2], reason: "人工指定"});
  }
  return out.length ? out : null;
}
function clipBody() {
  return {target_sec: +$("clipTarget").value || 60, aspect: $("clipAspect").value,
          title: $("clipTitle").value.trim(), segments: parseSegsInput()};
}
async function studioEvidence(btn) {
  await act(btn, async () => {
    const ev = await api(`/api/items/${studioItem.id}/evidence`, "POST");
    $("studioEvidence").innerHTML = `<div class="sec"><div class="sh">证据包 <small>字幕/场景/静音喂给 LLM, 不让模型凭空选段</small></div>
      <div class="row wrap">
        <span class="badge">片长 ${fmtDur(ev.duration)}</span><span class="badge">字幕 ${ev.stats?.cue_count || 0} 条</span>
        <span class="badge">场景 ${ev.stats?.scene_count || 0} 个</span><span class="badge">口播占比 ${Math.round((ev.stats?.speech_ratio || 0) * 100)}%</span>
        <span class="badge">静音占比 ${Math.round((ev.stats?.silence_ratio || 0) * 100)}%</span></div>
      <div class="faint" style="font-size:12px;max-height:150px;overflow:auto">${(ev.cues || []).slice(0, 12).map(c => `[${c.start}-${c.end}] ${esc(c.text)}`).join("<br>") || "无字幕证据"}</div></div>`;
  });
}
function drawPlan(plan) {
  studioPlanData = plan;
  $("studioPlan").innerHTML = `<div class="sec"><div class="sh">剪辑计划 <small>${esc(plan.summary || "")}</small></div>
    <b>${esc(plan.title || "未命名")}</b><div class="seglist">${(plan.segments || []).map((s, i) =>
      `<div class="segrow"><span class="badge">${i + 1}</span><code>${s.start}s → ${s.end}s</code><span class="faint grow">${esc(s.reason || "")}</span></div>`).join("")}</div>
    <div class="faint" style="font-size:12px">合计 ${fmtDur(plan.total_duration)} · 通过本地时间线校验</div></div>`;
}
async function studioPlan(btn) {
  await act(btn, async () => {
    const r = await api(`/api/items/${studioItem.id}/clip-plan`, "POST", clipBody());
    drawPlan(r.plan); toast("剪辑计划已生成", "ok");
  });
}
async function studioRender(btn) {
  await act(btn, async () => {
    await api(`/api/items/${studioItem.id}/clips`, "POST", clipBody());
    toast("渲染任务已启动, 完成后产物会出现在右侧", "ok"); pollJobs();
  });
}
async function loadClipList(id) {
  if (!studioItem || studioItem.id !== +id || view !== "studio") return;
  try {
    const {clips} = await api(`/api/items/${id}/clips`);
    setHtml($("clipList"), clips.length ? clips.map(c => `<div class="cliprow">
      ${c.cover_path ? `<img src="${esc(c.cover_url)}" class="clipcover" onclick="openLb('${esc(c.video_url)}')">` : `<div class="clipcover none"></div>`}
      <div class="grow"><b>${esc(c.title || "未命名剪辑")}</b>
        <div class="faint" style="font-size:12px">#${c.id} · ${esc(c.aspect)} · ${fmtDur((c.plan || {}).total_duration || (c.end_sec - c.start_sec))} · ${fmtAgo(c.created_at)}</div>
        <div class="row wrap" style="margin-top:5px">${(c.qa || {}).ok === true ? '<span class="badge ok">QA通过</span>' : '<span class="badge err">QA异常</span>'}
          <span class="badge">${esc(c.status)}</span><span class="badge">${(c.qa || {}).width || "?"}×${(c.qa || {}).height || "?"}</span></div></div>
      <div class="col" style="gap:5px;align-self:center">
        <button class="btn sm" onclick="openLb('${esc(c.video_url)}')">预览</button>
        <button class="btn sm primary" onclick="clipPublish(${c.id},this)">转发布</button></div>
    </div>`).join("") : `<div class="empty">${ic("film")}还没有剪辑产物</div>`);
  } catch (e) { toast(e.message, "err"); }
}
async function clipPublish(cid, btn) {
  await act(btn, async () => {
    const r = await api(`/api/clips/${cid}/publish-item`, "POST");
    toast(`已转为发布条目 #${r.item_id}, 正在补全字幕/元数据`, "ok"); pollJobs();
  });
}

/* ═══ 数据运营: 日历 + 指标 + 选题反哺 ═══ */
async function renderInsights() {
  $("view").innerHTML = `<div class="page">
    <div class="page-h"><div><p>把“发出去”变成“越发越准”：发布日历、平台/内容线/标题风格效果对比、下周动作建议。</p></div><div class="grow"></div>
      <button class="btn" onclick="doVerify(this)">${ic("shield")}立即巡检/回流数据</button></div>
    <div class="kpis" id="insKpis"></div>
    <div class="insights">
      <div class="col"><div class="card"><div class="card-h">下周建议 <small>LLM 优先, 规则兜底</small></div><div class="card-b" id="insSuggest">加载中…</div></div>
        <div class="card"><div class="card-h">发布日历/队列</div><div class="card-b" id="insCal">加载中…</div></div></div>
      <div class="col"><div class="card"><div class="card-h">维度对比</div><div class="card-b" id="insAgg">加载中…</div></div>
        <div class="card"><div class="card-h">Top 稿件</div><div class="card-b" id="insTop">加载中…</div></div></div>
    </div></div>`;
  try {
    // 建议可能跑 LLM, 不阻塞 KPI/日历/对比先出屏; 后端另有 6h 缓存
    const [ov, cal] = await Promise.all([api("/api/analytics/overview"), api("/api/calendar")]);
    drawInsights(ov, {suggestions: ["正在分析历史表现并生成建议…"], llm: false}, cal);
    api("/api/analytics/suggestions").then(sg => {
      const el = $("insSuggest");
      if (el) drawSuggest(el, sg);
    }).catch(() => {
      const el = $("insSuggest");
      if (el) setHtml(el, '<div class="empty">建议生成失败, 点巡检后重试</div>');
    });
  } catch (e) { toast(e.message, "err"); }
}
function drawSuggest(el, sg) {
  setHtml(el, `<ol class="suggest">${(sg.suggestions || []).map(x => `<li>${esc(x)}</li>`).join("")}</ol>
    <div class="faint" style="font-size:11.5px">样本 ${sg.sample_size || 0} · ${sg.llm ? "LLM 已参与" : "LLM 不可用, 使用规则兜底"}${sg.cached ? " · 缓存" : ""}</div>`);
}
function aggTable(title, obj) {
  const rows = Object.entries(obj || {});
  return `<div class="sec"><div class="sh">${title}</div>${rows.length ? `<table class="table smtable"><thead><tr><th></th><th>条数</th><th>播放</th><th>均播</th><th>互动率</th></tr></thead><tbody>
    ${rows.map(([k, a]) => `<tr><td>${esc(k)}</td><td>${a.count}</td><td>${fmtNum(a.views)}</td><td>${fmtNum(a.avg_view)}</td><td>${(a.avg_er * 100).toFixed(1)}%</td></tr>`).join("")}</tbody></table>` : '<div class="faint">暂无数据</div>'}</div>`;
}
function drawInsights(ov, sg, cal) {
  const bp = ov.by_platform || {}, totalViews = Object.values(bp).reduce((a, x) => a + (x.views || 0), 0);
  const totalLikes = Object.values(bp).reduce((a, x) => a + (x.likes || 0), 0);
  setHtml($("insKpis"), [
    ["回流样本", ov.rows?.length || 0, "item×platform 最新快照"], ["总播放", fmtNum(totalViews), "已接入平台"],
    ["总点赞", fmtNum(totalLikes), "B站等可抓取指标"], ["建议", sg.llm ? "LLM" : "规则", sg.llm ? "模型生成" : "无模型时的本地规则"],
  ].map(([k, v, s]) => `<div class="card kpi"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${s}</div></div>`).join(""));
  drawSuggest($("insSuggest"), sg);
  const days = {};
  (cal.items || []).forEach(it => { const d = new Date((it.when || 0) * 1000).toLocaleDateString("zh-CN", {month: "numeric", day: "numeric", weekday: "short"}); (days[d] ||= []).push(it); });
  setHtml($("insCal"), Object.keys(days).length ? Object.entries(days).map(([d, arr]) => `<div class="calday"><div class="cd">${esc(d)}</div>
    ${arr.map(it => `<div class="calrow" onclick="go('queue','${it.status === "ready" ? "ready" : "published"}')">
      <span class="badge ${it.dtime ? "info" : "vio"}">${it.dtime ? "定时" : "已发"}</span><b>${fmtDtime(it.when)}</b>
      <span class="grow truncate">${esc(it.title || it.orig_title || "")}</span><span class="faint">${esc(it.line || "")}</span></div>`).join("")}</div>`).join("")
    : '<div class="empty">近期没有定时/发布记录</div>');
  setHtml($("insAgg"), `<div class="g2">${aggTable("按平台", ov.by_platform)}${aggTable("按内容线", ov.by_line)}
    ${aggTable("按标题风格", ov.by_title_style)}${aggTable("按封面风格", ov.by_cover_style)}</div>`);
  setHtml($("insTop"), (ov.top || []).length ? `<table class="table"><thead><tr><th>稿件</th><th>平台</th><th>播放</th><th>赞</th><th>互动率</th></tr></thead><tbody>
    ${ov.top.slice(0, 12).map(r => `<tr><td><b>#${r.id}</b> ${esc((r.title || "").slice(0, 34))}<div class="faint" style="font-size:11px">${esc(r.line)} · ${esc(r.title_style)}</div></td>
      <td>${esc(platsInfo[r.platform]?.name || r.platform)}</td><td>${fmtNum(r.view)}</td><td>${fmtNum(r.like)}</td><td>${(r.er * 100).toFixed(1)}%</td></tr>`).join("")}</tbody></table>`
    : '<div class="empty">还没有回流指标。先点右上角巡检, 或等自动轮询。</div>');
}

/* ═══ 订阅源 ═══ */
async function renderSources() {
  const _srcBody = $("srcBody");
  if (!_srcBody || !_srcBody.innerHTML) $("view").innerHTML = `<div class="page">
    <div class="page-h"><div><p>频道 / 搜索词 / 抖音主页。轮询把新视频入库到「待下载」。</p></div><div class="grow"></div>
      <button class="btn primary" onclick="doPoll(this)">${ic("rss")}立即轮询全部</button></div>
    <div class="card" style="margin-bottom:12px"><div class="card-h">添加源</div><div class="card-b">
      <div class="g2" style="grid-template-columns:150px 130px minmax(0,1fr)">
        <label class="field"><span class="lab">名称</span><input id="newsrc-name" class="input" placeholder="字母/数字/_"></label>
        <label class="field"><span class="lab">类型</span><select id="newsrc-kind" class="select" onchange="srcKindHint()">
          <option value="channel">频道 channel</option><option value="search">搜索 search</option><option value="douyin">抖音 douyin</option><option value="rss">RSS/Atom</option></select></label>
        <label class="field"><span class="lab">URL</span><input id="newsrc-url" class="input" placeholder="https://www.youtube.com/@channel/videos"></label>
      </div>
      <div class="g2" style="grid-template-columns:150px 110px 110px 130px 130px 120px auto;margin-top:10px;align-items:end">
        <label class="field"><span class="lab">内容线</span><input id="newsrc-line" list="linelist" class="input" placeholder="如 relax"></label>
        <label class="field"><span class="lab">每轮限量</span><input id="newsrc-limit" type="number" min="1" class="input" placeholder="默认"></label>
        <label class="field"><span class="lab">B站分区</span><input id="newsrc-tid" type="number" min="0" class="input" placeholder="可空"></label>
        <label class="field"><span class="lab">字幕策略</span><select id="newsrc-sub" class="select">
          <option value="">跟随内容线</option><option>always</option><option>auto</option><option>subs_only</option><option>never</option></select></label>
        <label class="field"><span class="lab">语言成本</span><select id="newsrc-langcost" class="select">
          <option value="">自动判断</option><option value="low">low 低</option><option value="medium">medium 中</option><option value="high">high 高</option></select></label>
        <label class="field"><span class="lab">清晰度下限</span><input id="newsrc-minh" type="number" min="0" step="1" class="input" placeholder="如 720"></label>
        <button class="btn primary" onclick="srcAdd(this)">${ic("plus")}添加</button>
      </div>
      <div class="g2" id="rssFilterBox" style="grid-template-columns:1fr 1fr 120px 120px;margin-top:10px">
        <label class="field"><span class="lab">包含关键词 <small>RSS, 逗号分隔</small></span><input id="newsrc-inc" class="input" placeholder="命中任一才入库"></label>
        <label class="field"><span class="lab">排除关键词 <small>RSS, 逗号分隔</small></span><input id="newsrc-exc" class="input" placeholder="标题命中则跳过"></label>
        <label class="field"><span class="lab">最短时长秒</span><input id="newsrc-mind" type="number" min="0" class="input"></label>
        <label class="field"><span class="lab">最长时长秒</span><input id="newsrc-maxd" type="number" min="0" class="input"></label>
      </div>
      <div class="hint faint" id="srcHint" style="font-size:11.5px;margin-top:8px"></div>
    </div></div>
    <div class="card"><table class="table"><thead><tr><th>启用</th><th>名称</th><th>内容线</th><th>类型</th><th>地址</th><th>最近轮询</th><th>发现 / 新增 / 跳过</th><th>状态</th><th></th></tr></thead>
      <tbody id="srcBody"></tbody></table></div></div>`;
  srcKindHint();
  try {
    const {sources} = await api("/api/sources");
    sources.forEach(s => s.line && linesSeen.add(s.line));
    drawLineList();
    setHtml($("srcBody"), sources.length ? sources.map(s => {
      const h = s.health;
      const st = !s.enabled ? `<span class="badge">停用</span>`
        : h && h.error ? `<span class="badge err" title="${esc(h.error)}">出错</span>`
        : h ? `<span class="badge ok">正常</span>` : `<span class="badge">未轮询</span>`;
      return `<tr class="${s.enabled ? "" : "off"}">
        <td><label class="switch"><input type="checkbox" ${s.enabled ? "checked" : ""} onchange="srcToggle('${esc(s.name)}',this.checked)"><i></i></label></td>
        <td style="font-weight:600">${esc(s.name)}
          ${s.language_cost || s.min_height ? `<div class="faint" style="font-size:11px">${s.language_cost ? `语言成本 ${esc(s.language_cost)}` : ""}${s.language_cost && s.min_height ? " · " : ""}${s.min_height ? `≥${s.min_height}p` : ""}</div>` : ""}</td>
        <td><span class="badge" style="${esc(lineBadge(s.line))}">${esc(`${lineIcon(s.line)} ${lineName(s.line)}`.trim())}</span></td>
        <td>${esc(s.kind || "channel")}</td>
        <td style="max-width:320px"><div class="truncate faint" title="${esc(s.url || "")}">${esc(s.url || "")}</div>
          ${h && h.error ? `<div class="truncate" style="color:var(--err);font-size:11.5px" title="${esc(h.error)}">${esc(h.error)}</div>` : ""}</td>
        <td class="faint">${h ? fmtAgo(h.t) : "—"}</td>
        <td style="font-variant-numeric:tabular-nums">${h ? `${h.found} / ${h.new} / ${h.skipped}` : "—"}</td>
        <td>${st}</td>
        <td><button class="btn ghost icon sm" title="删除源(已入库条目不受影响)" onclick="srcDelete('${esc(s.name)}')">${ic("trash")}</button></td></tr>`;
    }).join("") : `<tr><td colspan="9"><div class="empty">${ic("rss")}还没有订阅源, 在上方添加一个</div></td></tr>`);
  } catch (e) { toast(e.message, "err"); }
}
function srcKindHint() {
  const k = ($("newsrc-kind")?.value || "channel"), u = $("newsrc-url"), h = $("srcHint");
  if (!u || !h) return;
  const M = {channel: ["https://www.youtube.com/@channel/videos", "频道 / 播放列表链接, yt-dlp 支持的站点都行。"],
             search: ["ytsearch5:搜索关键词", "格式 ytsearch[数量]:关键词, 数量 = 每轮拉取量。"],
             douyin: ["https://www.douyin.com/user/MS4wLjAB…", "抖音用户主页需要 f2 + 抖音 cookie(设置 → 抖音源); 也可填单条视频/图集链接, 免 cookie。"],
             rss: ["https://rsshub.app/bilibili/user/video/123456", "RSS/Atom feed; 可接 RSSHub/博客/频道 feed, 下方关键词与时长过滤生效。"]}[k] || ["https://www.youtube.com/@channel/videos", ""];
  u.placeholder = M[0]; h.textContent = M[1];
  const rf = $("rssFilterBox"); if (rf) rf.style.display = k === "rss" ? "grid" : "none";
}
function drawLineList() { const el = $("linelist"); if (el) el.innerHTML = [...linesSeen].sort().map(l => `<option value="${esc(l)}">${esc(lineName(l))}</option>`).join(""); }
async function srcToggle(name, on) {
  try { await api(`/api/sources/${encodeURIComponent(name)}/toggle?enabled=${on}`, "POST"); toast(`${name} 已${on ? "启用" : "停用"}`, "ok"); }
  catch (e) { toast(e.message, "err"); }
  renderSources();
}
async function srcDelete(name) {
  if (!confirm(`删除源 ${name}？（已入库条目不受影响）`)) return;
  try { await api(`/api/sources/${encodeURIComponent(name)}`, "DELETE"); toast("已删除", "ok"); renderSources(); } catch (e) { toast(e.message, "err"); }
}
async function srcAdd(btn) {
  const g = id => $(id).value.trim();
  await act(btn, async () => {
    await api("/api/sources", "POST", {name: g("newsrc-name"), url: g("newsrc-url"), kind: g("newsrc-kind"), line: g("newsrc-line"),
      limit: g("newsrc-limit"), tid: g("newsrc-tid"), subtitle: g("newsrc-sub"),
      language_cost: g("newsrc-langcost"), min_height: g("newsrc-minh"),
      keyword_include: g("newsrc-inc"), keyword_blacklist: g("newsrc-exc"),
      min_duration: g("newsrc-mind"), max_duration: g("newsrc-maxd")});
    for (const id of ["newsrc-name", "newsrc-url", "newsrc-limit", "newsrc-tid", "newsrc-minh"]) $(id).value = "";
    toast("已添加, 下一轮轮询生效", "ok"); renderSources();
  });
}

/* ═══ 平台 ═══ */
async function renderPlatPage() {
  if (!$("platGrid")) $("view").innerHTML = `<div class="page">
    <div class="page-h"><div><p>启用即进入投递矩阵。创作中心链接在当前浏览器新开标签; 「带登录态打开」用本机自动化浏览器。</p></div></div>
    <div class="pgrid" id="platGrid"></div></div>`;
  try {
    const data = await api("/api/platforms");
    platsInfo = data; platsReady = true;
    const LINKS = [["home", "创作中心"], ["manage", "作品管理"], ["publish", "发布页"]];
    const sorted = Object.entries(data).map(([id, p]) => ({id, ...p})).sort((a, b) =>
      (b.enabled - a.enabled) || ((b.logged_in === true) - (a.logged_in === true)) || (b.ok_count - a.ok_count));
    setHtml($("platGrid"), sorted.map(p => {
      const id = esc(p.id), bili = p.id === "bilibili";
      const st = !p.enabled ? `<span class="badge">未启用</span>`
        : p.logged_in ? `<span class="badge ok"><i class="dot ok"></i>已登录</span>` : `<span class="badge err"><i class="dot err"></i>未登录</span>`;
      const links = LINKS.filter(([k]) => p.links?.[k]).map(([k, l]) =>
        `<a class="btn ghost sm" href="${esc(p.links[k])}" target="_blank" rel="noopener">${l}${ic("ext", "sm")}</a>`).join("");
      const cfg = bili ? "" : `<div class="cfg">
          ${p.cover !== undefined ? `<label class="field"><span class="lab">封面来源</span>
            <select class="select sm" title="本地 = 上传本机封面; 平台推荐 = 用平台自带推荐帧" onchange="platSet('${id}','cover',this.value)">
              <option value="file" ${p.cover !== "auto" ? "selected" : ""}>本地封面</option><option value="auto" ${p.cover === "auto" ? "selected" : ""}>平台推荐</option></select></label>` : ""}
          <label class="field"><span class="lab">错峰（分钟）</span><input type="number" min="0" class="input sm" value="${p.offset_min || 0}"
            title="该平台预约时间相对条目定时整体后移" onchange="platSet('${id}','offset_min',+this.value)"></label>
          <label class="field"><span class="lab">账号</span><input class="input sm" value="${esc(p.account || "main")}"
            title="cookie 文件名后缀, 换账号需重新扫码" onchange="platSet('${id}','account',this.value.trim())"></label>
          <label class="field"><span class="lab">声明</span><input class="input sm" value="${esc(p.declaration || "")}" placeholder="如: 内容由AI生成"
            onchange="platSet('${id}','declaration',this.value.trim())"></label>
          ${p.id === "tencent" ? `<label class="field"><span class="lab">声明原创</span>
            <select class="select sm" title="视频号创作者分成以原创声明为前提; 搬运稿勾原创会被平台处罚"
              onchange="platSet('${id}','declare_original',this.value)">
              <option value="auto" ${(p.declare_original || "auto") === "auto" ? "selected" : ""}>仅原创线自动勾</option>
              <option value="always" ${p.declare_original === "always" ? "selected" : ""}>全部勾</option>
              <option value="never" ${p.declare_original === "never" ? "selected" : ""}>不勾</option></select></label>` : ""}
          <label class="check" style="grid-column:1/-1" title="浏览器可见, 可人工过风控验证码">
            <input type="checkbox" ${p.headed ? "checked" : ""} onchange="platSet('${id}','headed',this.checked)">有头模式（投递时显示浏览器窗口）</label>
        </div>`;
      return `<div class="card pcard ${p.enabled ? "" : "off"}">
        <div class="hd"><div class="emo">${esc(p.icon || "")}</div>
          <div class="grow"><div class="nm">${esc(p.name)} ${p.custom ? '<span class="badge">自定义</span>' : ""}</div>
            <div class="faint" style="font-size:11.5px">成功 ${p.ok_count ?? 0}${p.fail_count ? ` · <span style="color:var(--err)">失败 ${p.fail_count}</span>` : ""}</div></div>
          ${st}
          ${bili ? "" : `<label class="switch" title="启用后进入投递矩阵"><input type="checkbox" ${p.enabled ? "checked" : ""} onchange="platToggle('${id}',this.checked)"><i></i></label>`}</div>
        ${p.enabled && !p.logged_in ? `<div class="alert warn">已启用但未登录, 投递会失败。</div>` : ""}
        ${links ? `<div class="row wrap" style="gap:2px;margin:-2px -6px">${links}</div>` : ""}
        ${cfg}
        <div class="ft">${bili
          ? `<button class="btn sm" onclick="openBiliLogin()">${ic("key", "sm")}扫码登录</button>`
          : `<button class="btn sm" onclick="platLogin('${id}',this)" title="拉起扫码登录浏览器">${ic("key", "sm")}${p.logged_in ? "重新登录" : "扫码登录"}</button>`}
          <button class="btn sm" onclick="platOpen('${id}',this)" title="带登录态在本机浏览器打开创作中心">${ic("ext", "sm")}带登录态打开</button></div>
      </div>`;
    }).join(""));
  } catch (e) { toast(e.message, "err"); }
}
async function platLogin(pid, btn) { await act(btn, async () => { await api(`/api/platforms/${pid}/login`, "POST"); toast("登录浏览器已弹出, 请扫码; 完成后点右上角刷新", "ok"); }); }
async function platOpen(pid, btn) { await act(btn, async () => { const r = await api(`/api/platforms/${pid}/open`, "POST", {target: "home"}); toast(`已在本机浏览器打开 ${r.url || pid}`, "ok"); }); }
async function platToggle(pid, on) {
  try { await api("/api/settings", "PUT", {extra_platforms: {[pid]: {enabled: on}}}); toast(`${platsInfo[pid]?.name || pid} 已${on ? "启用" : "停用"}`, "ok"); }
  catch (e) { toast(e.message, "err"); }
  await renderPlatPage(); loadStats();
}
async function platSet(pid, key, val) {
  try { await api("/api/settings", "PUT", {extra_platforms: {[pid]: {[key]: val}}}); toast(`${platsInfo[pid]?.name || pid} 已保存`, "ok"); }
  catch (e) { toast(e.message, "err"); renderPlatPage(); }
}

/* ═══ 任务 ═══ */
function progBar(pct) { return pct != null ? `<div class="bar"><i style="width:${Math.round(pct * 100)}%"></i></div>` : ""; }
function liveJobsHtml(logLines) {
  return Object.entries(J.progress).map(([id, p]) =>
    `<div class="job"><div class="t"><i class="dot live"></i>#${esc(id)} ${esc(p.stage)}
      <span class="r">${p.pct != null ? Math.round(p.pct * 100) + "%" : ""}</span></div>
      ${p.detail ? `<div class="d">${esc(p.detail)}</div>` : ""}${progBar(p.pct)}</div>`).join("") +
    J.running.map(j => `<div class="job"><div class="t"><i class="dot live"></i>${esc(j.name)}<span class="r">${fmtAgo(j.ts)}开始</span></div>
      ${(j.log || []).length ? `<div class="log">${(j.log || []).slice(-logLines).map(esc).join("\n")}</div>` : ""}</div>`).join("");
}
function doneJobHtml(name, status, brief, t) {
  const c = status === "done" ? "ok" : status === "interrupted" ? "warn" : "err";
  return `<div class="job"><div class="t"><i class="dot ${c}"></i>${esc(name)}
    <span class="badge ${c}">${status === "done" ? "完成" : status === "interrupted" ? "中断" : "失败"}</span><span class="r">${fmtAgo(t)}</span></div>
    ${brief ? `<div class="d">${esc(brief)}</div>` : ""}</div>`;
}
function drawDashJobs() {
  if (view !== "dashboard") return;
  const n = J.running.length + Object.keys(J.progress).length;
  if ($("dashJobsSub")) $("dashJobsSub").textContent = n ? `${n} 个在跑` : "";
  setHtml($("dashJobs"), n ? liveJobsHtml(3)
    : (_hist.length ? _hist.slice(0, 4).map(h => doneJobHtml(h.job, h.status, h.brief, h.t)).join("")
       : `<div class="empty" style="padding:28px">${ic("pulse")}当前没有任务在跑</div>`));
}
function renderJobsView() {
  $("view").innerHTML = `<div class="page">
    <div class="page-h"><div><p>同族任务串行: 同一时间只跑一个下载类、一个发布类任务。</p></div></div>
    <div class="card" style="margin-bottom:12px"><div class="card-h">进行中 <span class="sub" id="jobsLiveSub"></span></div><div id="jobsLive"></div></div>
    <div class="card"><div class="card-h">历史 <span class="sub">持久化于 data/jobs.log, 重启后仍可见</span></div><div id="jobsHist"></div></div></div>`;
  _histAt = 0; drawJobsView(); pollJobs();
}
function drawJobsView() {
  if (view !== "jobs") return;
  const n = J.running.length + Object.keys(J.progress).length;
  if ($("jobsLiveSub")) $("jobsLiveSub").textContent = n ? `${n} 个在跑` : "空闲";
  setHtml($("jobsLive"), (n ? liveJobsHtml(12) : "") +
    J.recent.map(j => doneJobHtml(j.name, j.status, typeof j.result === "string" ? j.result : j.result ? JSON.stringify(j.result).slice(0, 300) : "", j.ts)).join("") ||
    `<div class="empty" style="padding:32px">${ic("pulse")}当前没有任务在跑</div>`);
  setHtml($("jobsHist"), _hist.length ? _hist.map(h => doneJobHtml(h.job, h.status, h.brief, h.t)).join("")
    : `<div class="empty" style="padding:32px">${ic("inbox")}暂无历史</div>`);
}
// 卡片/抽屉上的单条进度(下载/转写/烧录/配音/投递)
function drawProgress() {
  document.querySelectorAll("[id^=prog-],[id^=dprog-]").forEach(e => { e.textContent = ""; e.classList.add("hidden"); });
  document.querySelectorAll("[id^=pb-],[id^=dpb-]").forEach(e => e.classList.add("hidden"));
  for (const [id, p] of Object.entries(J.progress)) {
    for (const [tid, bid] of [[`prog-${id}`, `pb-${id}`], [`dprog-${id}`, `dpb-${id}`]]) {
      const t = $(tid), b = $(bid);
      if (t) { t.classList.remove("hidden"); t.textContent = `${p.stage}${p.pct != null ? " " + Math.round(p.pct * 100) + "%" : ""} ${p.detail || ""}`; }
      if (b && p.pct != null) { b.classList.remove("hidden"); b.innerHTML = `<i style="width:${Math.round(p.pct * 100)}%"></i>`; }
    }
  }
}
async function pollJobs() {
  try {
    const [{jobs}, {progress}] = await Promise.all([api("/api/jobs"), api("/api/progress")]);
    J = {running: jobs.filter(j => j.status === "running"),
         recent: jobs.filter(j => j.status !== "running" && (Date.now() / 1000 - j.ts) < 600),
         progress: progress || {}};
    const n = J.running.length + Object.keys(J.progress).length, active = n > 0;
    // 单条加工完成(进度键消失)即刷新列表: 多任务并行时不必等全部空闲
    const curIds = new Set(Object.keys(J.progress).map(Number));
    const finished = [..._prevProg].some(x => !curIds.has(x)) || (wasActive && !active);
    _prevProg = curIds; wasActive = active;
    if (Date.now() - _histAt > (view === "jobs" ? 8000 : 20000) || finished) {
      _histAt = Date.now();
      api("/api/job-history?limit=60").then(r => { _hist = r.history || []; drawJobsView(); drawDashJobs(); }).catch(() => {});
    }
    const pill = $("jobsPill");
    if (pill) { pill.classList.toggle("live", active); pill.firstElementChild?.classList.toggle("live", active);
      $("jobsPillText").textContent = active ? `${n} 个任务在跑` : "空闲"; }
    renderNav(); drawProgress(); drawJobsView(); drawDashJobs();
    if (view === "shows" && showCur && !finished) drawShowEps();    // 分集行上的阶段/百分比跟着轮询走
    if (finished) {
      await loadStats();
      if (view === "shows" && showCur) { await loadShow(); if (dwItem && !dwDirty) openDrawer(dwItem.id); }
      if (view === "queue") { await loadItems(); if (dwItem && !dwDirty) openDrawer(dwItem.id); }
      if (view === "studio" && studioItem) loadClipList(studioItem.id);
    }
  } catch (e) {}
}

/* ═══ 设置 ═══
   [key, label, type, hint]; type: ""文本 | int | float | bool | copy | sel:a|b | csv | lines | dict | policy | platforms | notify */
const SGROUPS = [
 ["base", "基础", [
  ["settings.proxy", "外网代理", "", "留空读环境变量, 如 http://127.0.0.1:7890"],
  ["settings.cookies_file", "yt-dlp cookies", "", "cookies.txt 路径, YouTube 风控时填"],
  ["settings.cookies_browser", "浏览器登录态", "", "chrome/edge/firefox/safari, 可 chrome:Default; 直接读浏览器 cookies"],
  ["settings.max_height", "清晰度上限 (px)", "int", "默认 1080"],
  ["settings.poll_limit", "每源轮询量", "int", "默认 15"],
  ["settings.per_source_poll_cap", "单源发现封顶", "int", "默认 30"],
  ["settings.min_free_gb", "磁盘水位 (GB)", "int", "默认 10, 低于则暂停下载"],
  ["settings.line_icons", "内容线图标", "dict", 'JSON: 线名 → ["emoji","显示名","badge样式(可选)"]'],
 ]],
 ["sched", "限额与调度", [
  ["settings.auto_poll_interval_min", "轮询间隔 (分钟)", "int", "默认 360, 0 = 关闭自动轮询"],
  ["settings.idle_window", "闲时下载窗口", "", "如 02:00-07:00(可跨零点); 自动下载只在窗内跑, 手动下载不受限; 留空 = 不限"],
  ["settings.daily_download_limit", "每日自动下载", "int", "0 = 不限"],
  ["settings.daily_upload_limit", "每日投稿", "int", "默认 5, 防 B站 21566 风控"],
  ["settings.auto_download_after_poll", "轮询后自动下载", "bool", "轮询发现新条目后接着跑下载加工"],
  ["settings.auto_workdays_only", "仅工作日自动", "bool", "周末暂停自动轮询/下载"],
  ["settings.precheck_before_download", "下载前撞稿预检", "bool", "按目标平台搜(B站/YouTube 可搜), 撞稿不下载"],
  ["settings.delete_after_publish", "发布后删文件", "bool", "勾选平台全部成功才删"],
  ["settings.precheck_threshold", "撞稿阈值", "float", "默认 0.72, 命中即拦截"],
  ["settings.precheck_autoskip", "自动跳过阈值", "float", "默认 0.85, 命中即跳过 + 清理"],
  ["settings.select_w_popularity", "挑选·播放量权重", "float", "默认 0.45; 下载打分还叠加时长与观众适配"],
  ["settings.select_w_audience", "挑选·观众适配权重", "float", "默认 0.3; 奖励集锦/过程/现场, 惩罚分析/访谈/纪录片等高语言成本内容"],
  ["settings.commentary_filter_lines", "解说向硬过滤内容线", "csv", "命中的线按标题硬过滤解说/分析/访谈/纪录片; 填 * 表示全部内容线"],
  ["settings.commentary_keywords", "解说向关键词", "lines", "可空=内置默认; 自定义后整表替换, 英文小写或中文, re: 前缀支持正则; 每行一个(正则可含逗号)"],
  ["settings.ready_stale_days", "ready老化天数", "int", "加工完毕超N天未发布自动跳过+清文件, 默认12, 0=关闭"],
  ["settings.ready_stale_by_line", "ready老化按线收紧", "dict", 'JSON: 线名→天数, 时效线收紧。例 {"sports":6,"esports":6}'],
  ["settings.select_w_duration", "挑选·时长权重", "float", "默认 0.25; 4-35分钟甜区, 超长软惩罚"],
  ["settings.publish_slots", "定时档位", "csv", "逗号分隔, 如 12:00,18:00,21:00"],
  ["settings.publish_slot_gap_h", "定时间隔下限 (小时)", "int", "默认 4"],
  ["settings.stale_days", "积压老化天数", "int", "默认 14, 超时自动跳过"],
 ]],
 ["pub", "投稿与封面", [
  ["extra_platforms", "发布平台", "platforms", "勾选即启用; 登录/分平台参数在「平台」页"],
  ["settings.default_copyright", "默认版权 (仅 B站)", "copy", "转载稿不能参加活动"],
  ["settings.submit_api", "B站投稿接口", "sel:app|web", "默认 app; web 接口已被 B站废弃"],
  ["settings.tencent_content_label", "视频号标注", "", "none = 不勾任何标注; 可填如 含AI生成内容"],
  ["missions.enabled", "自动参加 B站活动", "bool", "仅自制稿: 关键词命中活动即候选, 语境一致加权排前"],
  ["settings.cover_hook_text", "封面钩子字", "bool", "给源封面压中文钩子标题; 抽帧兜底封面恒压字"],
  ["settings.cover_strict", "封面必须设上", "bool", "重试 3 次仍失败则发布前中止该平台腿(可重投)"],
  ["settings.watermark_enabled", "去水印总开关", "bool", "按源上配置的 watermark 矩形 delogo(会重编码)"],
  ["settings.sponsorblock", "SponsorBlock 净片", "sel:off|remove|mark", "仅 YouTube(众包段库): remove=切掉广告/求三连段, mark=只标章节不删"],
  ["settings.sponsorblock_cats", "净片类别", "csv", "默认 sponsor,selfpromo,interaction,intro,outro"],
  ["settings.cover_settle_s", "封面落账等待 (秒)", "float", "默认 3: 封面确认后到点「发布」之间的等待"],
  ["missions.match", "活动匹配关键词", "dict", "JSON: 线名 → 关键词数组"],
  ["settings.cover_line_policy", "内容线封面策略", "dict", 'JSON: 线名 → auto(取图+压字) | plain(不压字) | manual(等人工上传)。例 {"local":"manual"}'],
 ]],
 ["sub", "字幕", [
  ["subtitles.enabled", "启用中文字幕", "bool", "官方字幕翻译, 或 whisper 转写后翻译"],
  ["subtitles.burn", "烧录进画面", "bool", "关则只存 .srt 文件"],
  ["subtitles.whisper_model", "whisper 模型", "sel:tiny|base|small|medium", "small 平衡速度/质量"],
  ["subtitles.whisper_device", "转写设备", "sel:cpu|mps", "mps = Apple 芯片加速, 失败自动回退 cpu"],
  ["subtitles.whisper_profile", "资源策略", "sel:eco|balanced|performance", "eco = 30% CPU + 最低优先级; balanced = 50%; performance = 80%"],
  ["subtitles.font_size", "字号", "int", "0 = 自适应"],
  ["subtitles.margin_v", "下边距", "int", "0 = 自适应"],
  ["subtitles.policy", "各内容线策略", "policy", "always 强制转写 | auto 有语音才配 | subs_only 只译官方字幕 | never 不配"],
 ]],
 ["dub", "配音", [
  ["dub.enabled", "启用 TTS 配音", "bool", "烧录后给发布文件换中文音轨, 不重编码画面; 任一环节失败自动跳过"],
  ["dub.mute_orig", "解说模式静原声", "bool", "仅 commentary: 原声全静, 只留解说"],
  ["dub.mode", "配音模式", "sel:subtitle|commentary", "subtitle = 逐条中字配音(需译出的中文字幕); commentary = LLM 写解说稿再配音"],
  ["dub.backend", "TTS 后端", "sel:edge|minimax|doubao|kokoro", "edge 免费默认; minimax/doubao 需 key; kokoro 本地模型"],
  ["dub.voice", "音色", "", "留空 = 后端默认 (edge: zh-CN-YunxiNeural)"],
  ["dub.speed", "语速", "float", "默认 1.0"],
  ["dub.pitch", "音调微调", "int", "单位Hz, 0=音色本色; 男声解说 +8~+15 更有精气神, 负值压低沉"],
  ["dub.bg_volume", "原声垫底音量", "float", "0~1, 默认 0.10; 0 = 全静"],
  ["dub.max_speed", "单条压缩上限", "float", "默认 1.6: 配音超出字幕间隙时最多加速到此倍率, 再超则截断"],
  ["dub.lines", "按内容线开关", "dict", 'JSON: 线名 → true/false, 缺省全开。例 {"music":false}'],
  ["dub.minimax_key_env", "MiniMax key 环境变量名", "", "默认 MINIMAX_API_KEY(存变量名, 不存密钥)"],
  ["dub.minimax_model", "MiniMax 模型", "", "默认 speech-2.8-turbo"],
  ["dub.minimax_url", "MiniMax 接口地址", "", "留空用官方地址"],
  ["dub.doubao_appid_env", "豆包 AppID 环境变量名", "", "默认 DOUBAO_TTS_APP_ID"],
  ["dub.doubao_token_env", "豆包 Token 环境变量名", "", "默认 DOUBAO_TTS_ACCESS_TOKEN"],
  ["dub.doubao_cluster", "豆包 cluster", "", "默认 volcano_tts"],
  ["dub.doubao_url", "豆包接口地址", "", "留空用官方地址"],
 ]],
 ["llm", "LLM", [
  ["llm.enabled", "启用 LLM", "bool", "生成标题/简介/标签/封面钩子字/解说稿; 关则走模板"],
  ["llm.backend", "后端", "sel:kscc|api", "kscc = 本地 CLI; api = OpenAI 兼容接口"],
  ["llm.model", "模型 / 别名", "", ""],
  ["llm.timeout", "超时 (秒)", "int", "默认 120"],
  ["llm.base_url", "API base_url", "", "backend = api 时必填"],
  ["llm.api_key_env", "API key 环境变量名", "", "存变量名, 不存密钥本体"],
  ["llm.line_styles", "内容线风格", "dict", "JSON: 线名 → 风格描述, 未知线走通用风格"],
  ["llm.profiles", "按任务接模型", "llmprof", "给某个任务单独接一个模型; 留空的项跟随上面的全局配置。API key 可直接填(存本机 overrides.json), 也可继续用环境变量"],
 ]],
 ["finder", "片库搜索", [
  ["finder.providers", "搜索源", "providers", "片库按片名找资源时查询这些源, 只搜你自己接入的。Torznab 填 Prowlarr/Jackett 的 API 地址; yt-dlp 填搜索前缀(如 ytsearch); 自定义接口填含 {q} 的 URL(字段映射在 sources.yaml 里配)"],
  ["finder.llm_expand", "LLM 扩展片名", "bool", "搜索前把中文译名扩成原名/英文名一起搜, 命中率更高"],
  ["finder.aria_rpc", "aria2 RPC 地址", "", "磁力/种子下载用; 默认 http://127.0.0.1:6800/jsonrpc (brew install aria2 && aria2c --enable-rpc -D)"],
  ["finder.aria_secret", "aria2 RPC 密钥", "", "aria2c 启动时带了 --rpc-secret 才需要填"],
  ["finder.fetch_timeout_h", "下载超时 (小时)", "int", "默认 24; 超时自动取消该资源"],
  ["finder.follow_interval_h", "追更检查间隔 (小时)", "int", "默认 6; 0 = 关闭自动追更(剧集页仍可手动检查)。自动追更只在闲时下载窗口内跑"],
  ["finder.follow_max", "追更每次最多几集", "int", "默认 3; 每部剧每轮最多下载的新集数, 防一开追就把整季全拉下来"],
  ["finder.tmdb_key", "TMDB API key", "", "可空。填了资料匹配会先查 TMDB(中文简介最全, 需代理); 不填用豆瓣+TVmaze"],
  ["settings.series_keep_files", "片库上传后保留文件", "bool", "默认开: 片库分集上传后不删本地文件(不受「发布后删文件」影响)"],
 ]],
 ["notify", "通知", [
  ["settings.notify", "推送渠道", "notify", "任务完成/失败、稿件下架时推送。配了哪个渠道就推哪个, 与桌面通知并行。"],
 ]],
 ["douyin", "抖音源", [
  ["settings.douyin_cookie", "抖音 cookie", "", "用户主页订阅源必填(也可用环境变量 DOUYIN_COOKIE, 另需 pip install f2); 单条视频/图集链接不需要"],
 ]],
 ["path", "路径", [
  ["settings.biliup_bin", "biliup 二进制", "", "默认 bin/biliup"],
  ["settings.biliup_cookie", "B站 cookie", "", "默认 data/cookies.json"],
  ["settings.download_dir", "下载目录", "", "默认 data/downloads"],
  ["settings.archive_file", "去重存档", "", "默认 data/archive.txt"],
 ]],
 ["block", "屏蔽名单", [
  ["blacklist.uploaders", "UP主屏蔽", "lines", "每行一个, 命中即跳过"],
  ["blacklist.keywords", "关键词屏蔽", "lines", "每行一个, 命中即跳过"],
 ]],
];
const NOTIFY_KEYS = [
  ["bark", "Bark (iOS)", "https://api.day.app/你的KEY/  多个用逗号分隔"],
  ["ntfy", "ntfy", "https://ntfy.sh/你的topic"],
  ["telegram_token", "Telegram Bot Token", "BotFather 申请"],
  ["telegram_chat", "Telegram Chat ID", "与 Token 同时填才生效"],
  ["dingtalk", "钉钉机器人 Webhook", "https://oapi.dingtalk.com/robot/send?access_token=…"],
  ["xizhi", "息知 (微信)", "https://xizhi.qqoq.net/xxx.send"],
  ["pushplus", "PushPlus Token", "微信推送 token"],
];
const EMAIL_KEYS = [["host", "SMTP 主机", "smtp.qq.com"], ["port", "端口", "465"], ["user", "账号", ""], ["pass", "授权码", ""], ["from", "发件人", ""], ["to", "收件人", "多个用逗号分隔"]];
const PROF_TASKS = [["translate", "字幕翻译"], ["search", "片名搜索归一"]];
function provRow(n, p, isNew) {
  return `<div class="prov" data-pl="${esc(n)}">
    <input class="input sm prov-name" value="${esc(n)}" ${isNew ? "" : "readonly"} placeholder="名字 (小写字母/数字)">
    <select class="select sm prov-kind">${PROV_KINDS.map(([k, l]) => `<option value="${k}" ${k === p.kind ? "selected" : ""}>${l}</option>`).join("")}</select>
    <input class="input sm prov-url" value="${esc(p.url || p.prefix || "")}" placeholder="API 地址 / 含 {q} 的接口 / ytsearch">
    <input class="input sm prov-key" type="password" autocomplete="off" value="${esc(p.api_key || "")}" placeholder="API key (可空)">
    <label class="check"><input type="checkbox" class="prov-on" ${p.enabled === false ? "" : "checked"}>启用</label>
    <button type="button" class="btn sm ghost" title="删除该搜索源" onclick="provDel(this)">${ic("trash", "sm")}</button></div>`;
}
function provAdd(id) {
  const box = $(id), row = document.createElement("div");
  row.innerHTML = provRow("", {kind: "torznab"}, true);
  box.appendChild(row.firstElementChild || row);
}
function provDel(btn) { const r = btn.closest(".prov"); r.dataset.del = "1"; r.style.display = "none"; }
function _cfgVal(key) { const [sec, ...rest] = key.split("."); let v = _cfg?.[sec]; for (const k of rest) v = v?.[k]; return v; }
function _listVal(key, v, sep) {
  if (Array.isArray(v)) return v;
  if (typeof v === "string") return v.split(sep || /[\n,，]/).map(x => x.trim()).filter(Boolean);
  // runtime 缺省即全局过滤; 设置页必须显式回显, 否则保存无关设置会把缺省静默写成 []
  if (v == null && key === "settings.commentary_filter_lines") return ["*"];
  return [];
}
function _fieldId(key) { return "cfg-" + key; }
function settingField(key, label, type, hint) {
  const id = _fieldId(key), v = _cfgVal(key), H = hint ? `<span class="hint">${esc(hint)}</span>` : "";
  const wrap = (inner, span) => `<div class="field ${span ? "span2" : ""}"><span class="lab">${label}</span>${inner}${H}</div>`;
  if (type === "bool")
    return `<div class="field inline"><div class="tx"><b>${label}</b>${hint ? `<span>${esc(hint)}</span>` : ""}</div>
      <label class="switch"><input type="checkbox" id="${id}" ${v ? "checked" : ""}><i></i></label></div>`;
  if (type === "copy")
    return wrap(`<select id="${id}" class="select"><option value="1" ${v === 1 ? "selected" : ""}>自制（可参加活动）</option>
      <option value="2" ${v === 2 ? "selected" : ""}>转载（需来源, 不能参加活动）</option></select>`);
  if (type?.startsWith("sel:")) {
    const opts = type.slice(4).split("|");
    if (v && !opts.includes(v)) opts.push(v);      // 配置文件里手写的非预置值不丢
    return wrap(`<select id="${id}" class="select">${opts.map(o => `<option value="${esc(o)}" ${v === o ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`);
  }
  if (type === "platforms")
    return wrap(`<div class="plat-pick" id="${id}">${Object.entries(platsInfo).filter(([p]) => p !== "bilibili").map(([p, c]) =>
      `<label class="check" data-pl="${esc(p)}" title="${c.logged_in === true ? "已登录" : c.logged_in === false ? "未登录" : ""}">
        <input type="checkbox" class="plat-sel" ${c.enabled ? "checked" : ""}><i class="dot ${c.logged_in === true ? "ok" : c.logged_in === false ? "err" : ""}"></i>${esc(c.name)}</label>`).join("")}</div>`, true);
  if (type === "llmprof")
    return `<div class="field span2"><span class="lab">${label}</span>${PROF_TASKS.map(([t, tl]) => { const p = (v || {})[t] || {};
      return `<div class="prof"><b>${tl}</b>
        <select id="prof-${t}-backend" class="select sm">${[["", "跟随全局"], ["api", "api (OpenAI 兼容)"], ["kscc", "kscc"]].map(([o, l]) => `<option value="${o}" ${(p.backend || "") === o ? "selected" : ""}>${l}</option>`).join("")}</select>
        <input id="prof-${t}-model" class="input sm" value="${esc(p.model || "")}" placeholder="模型名">
        <input id="prof-${t}-base_url" class="input sm" value="${esc(p.base_url || "")}" placeholder="base_url, 如 https://api.deepseek.com/v1">
        <input id="prof-${t}-api_key" class="input sm" type="password" autocomplete="off" value="${esc(p.api_key || "")}" placeholder="API key"></div>`; }).join("")}${H}</div>`;
  if (type === "providers")
    return wrap(`<div class="prov-rows" id="${id}">${Object.entries(v || {}).map(([n, p]) => provRow(n, p || {})).join("")}</div>
      <div class="row"><button type="button" class="btn sm" onclick="provAdd('${id}')">${ic("plus", "sm")}添加搜索源</button></div>`, true);
  if (type === "dict")
    return wrap(`<textarea id="${id}" rows="4" class="textarea mono" spellcheck="false">${esc(JSON.stringify(v || {}, null, 1))}</textarea>`, true);
  if (type === "policy") {
    const OPTS = ["always", "auto", "subs_only", "never"];
    return wrap(`<div class="pol-rows" id="${id}">${Object.entries(v || {}).map(([ln, p]) =>
        `<div class="pr" data-pl="${esc(ln)}"><span class="truncate">${esc(`${lineIcon(ln)} ${ln}`.trim())}</span>
          <select class="select sm pol-sel">${OPTS.map(o => `<option ${o === p ? "selected" : ""}>${o}</option>`).join("")}</select></div>`).join("")}</div>
      <div class="row"><input id="${id}-new" class="input sm" style="width:170px" placeholder="新线名 (如 cooking)">
        <button type="button" class="btn sm" onclick="polAdd('${id}')">${ic("plus", "sm")}加线策略</button></div>`, true);
  }
  if (type === "notify") {
    const n = v || {}, em = (n.email && typeof n.email === "object") ? n.email : {};
    return `<div class="field span2">${H}</div>` + NOTIFY_KEYS.map(([k, l, ph]) =>
      `<label class="field"><span class="lab">${l}</span><input id="ntf-${k}" class="input" autocomplete="off" value="${esc(n[k] || "")}" placeholder="${esc(ph)}"></label>`).join("") +
      `<div class="field span2"><span class="lab">邮件 (SMTP)</span><div class="g2" style="grid-template-columns:repeat(3,minmax(0,1fr))">${EMAIL_KEYS.map(([k, l, ph]) =>
        `<input id="ntf-email-${k}" class="input" autocomplete="off" ${k === "pass" ? 'type="password"' : ""} value="${esc(em[k] ?? "")}" placeholder="${esc(l + (ph ? " · " + ph : ""))}" title="${esc(l)}">`).join("")}</div>
        <label class="check" style="margin-top:4px"><input type="checkbox" id="ntf-email-ssl" ${em.ssl === false ? "" : "checked"}>SSL 连接（端口 465）</label></div>
      <div class="field span2"><div class="row"><button type="button" class="btn" onclick="notifyTest(this)">${ic("bell")}发送测试通知</button>
        <span class="faint" style="font-size:11.5px">先保存再测试; 测的是已保存的配置</span></div></div>`;
  }
  if (type === "lines")
    return wrap(`<textarea id="${id}" rows="5" class="textarea" placeholder="每行一个">${esc(_listVal(key, v, /[\n]/).join("\n"))}</textarea>`);
  if (type === "int" || type === "float")
    return wrap(`<input type="number" id="${id}" min="0" step="${type === "float" ? "any" : "1"}" class="input" value="${esc(v ?? "")}">`);
  return wrap(`<input type="text" id="${id}" class="input" autocomplete="off" value="${esc(String(type === "csv" ? _listVal(key, v).join(",") : (v ?? "")))}">`);
}
async function renderSettingsView() {
  $("view").innerHTML = `<div class="page"><div class="empty">加载中…</div></div>`;
  try {
    await ensurePlats();
    _cfg = await api("/api/settings"); _auto = _cfg; _autoAt = Date.now();
  } catch (e) { toast(e.message, "err"); return; }
  if (view !== "settings") return;
  $("view").innerHTML = `<div class="page"><div class="set">
    <nav class="set-nav">${SGROUPS.map(([id, t], i) => `<a class="${i ? "" : "on"}" data-sec="${id}" onclick="setJump('${id}')">${t}</a>`).join("")}</nav>
    <div>${SGROUPS.map(([id, t, items]) => `<section class="card set-sec" id="sec-${id}"><div class="card-h">${t}</div>
        <div class="card-b">${items.map(f => settingField(...f)).join("")}</div></section>`).join("")}
      <div class="savebar"><span class="muted" style="font-size:12px">保存即热更新, 新任务立即生效; 写入 config/overrides.json</span><div class="grow"></div>
        <button class="btn" onclick="renderSettingsView()">放弃修改</button>
        <button class="btn primary" onclick="saveSettings(this)">${ic("save")}保存设置</button></div>
    </div></div></div>`;
}
function setJump(id) {
  document.querySelectorAll(".set-nav a").forEach(a => a.classList.toggle("on", a.dataset.sec === id));
  $("sec-" + id)?.scrollIntoView({behavior: "smooth", block: "start"});
}
function polAdd(id) {
  const inp = $(id + "-new"), ln = (inp.value || "").trim().toLowerCase();
  if (!/^[a-z0-9][a-z0-9_-]{0,19}$/.test(ln)) { toast("线名需小写字母/数字/_/-, ≤20 字符", "err"); return; }
  const box = $(id);
  if (box.querySelector(`[data-pl="${ln}"]`)) { toast("该线已存在", "err"); return; }
  const row = document.createElement("div");
  row.className = "pr"; row.dataset.pl = ln;
  row.innerHTML = `<span class="truncate">${ln}</span><select class="select sm pol-sel">${["always", "auto", "subs_only", "never"].map(o => `<option ${o === "auto" ? "selected" : ""}>${o}</option>`).join("")}</select>`;
  box.appendChild(row); inp.value = "";
}
async function saveSettings(btn) {
  const body = {};
  let bad = "";
  for (const [, , items] of SGROUPS) for (const [key, label, type] of items) {
    const [sec, ...rest] = key.split("."), last = rest[rest.length - 1];
    let v;
    if (type === "notify") {
      v = {}; for (const [k] of NOTIFY_KEYS) v[k] = $("ntf-" + k).value.trim();
      const em = {}; for (const [k] of EMAIL_KEYS) em[k] = $("ntf-email-" + k).value.trim();
      v.email = em.host ? {...em, port: +em.port || 465, ssl: $("ntf-email-ssl").checked} : {};
    } else if (type === "llmprof") {
      v = {}; for (const [t] of PROF_TASKS) { v[t] = {}; for (const f of ["backend", "model", "base_url", "api_key"]) v[t][f] = $(`prof-${t}-${f}`).value.trim(); }
    } else if (type === "providers") {
      const el = $(_fieldId(key)); if (!el) continue;
      v = {}; let badName = "";
      el.querySelectorAll(".prov").forEach(r => {
        const n = r.querySelector(".prov-name").value.trim().toLowerCase(), kind = r.querySelector(".prov-kind").value, u = r.querySelector(".prov-url").value.trim();
        if (!n) return;
        if (r.dataset.del) { if (r.dataset.pl) v[n] = null; return; }
        if (!/^[a-z0-9][a-z0-9_-]{0,29}$/.test(n)) { badName = n; return; }
        v[n] = {kind, enabled: r.querySelector(".prov-on").checked, api_key: r.querySelector(".prov-key").value.trim(),
                ...(kind === "ytdlp" ? {prefix: u || "ytsearch"} : {url: u})};
      });
      if (badName) { toast(`搜索源名字「${badName}」需为小写字母/数字/_/-`, "err"); return; }
    } else {
      const el = $(_fieldId(key));
      if (!el) continue;
      if (type === "bool") v = el.checked;
      else if (type === "int" || type === "float") { if (el.value.trim() === "") continue; v = +el.value; }
      else if (type === "copy") v = +el.value;
      else if (type === "csv") v = el.value.split(/[,，]/).map(s => s.trim()).filter(Boolean);
      else if (type === "lines") v = el.value.split("\n").map(s => s.trim()).filter(Boolean);
      else if (type === "dict") { try { v = JSON.parse(el.value || "{}"); } catch (e) { bad = label; continue; } }
      else if (type === "policy") { v = {}; el.querySelectorAll("[data-pl]").forEach(r => v[r.dataset.pl] = r.querySelector(".pol-sel").value); }
      else if (type === "platforms") { v = {}; el.querySelectorAll("[data-pl]").forEach(r => {
        const p = r.dataset.pl, on = r.querySelector(".plat-sel")?.checked ?? false, old = _cfg?.extra_platforms?.[p];
        if (on || old) v[p] = {enabled: on, account: old?.account || "main"}; }); }
      else v = el.value.trim();
      if (key === "settings.idle_window" && v && !/^\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}$/.test(v)) { toast("闲时下载窗口格式应为 HH:MM-HH:MM", "err"); return; }
    }
    body[sec] = body[sec] || {};
    if (!rest.length) { body[sec] = v; continue; }   // 顶层字段(extra_platforms)
    body[sec][last] = v;
  }
  if (bad) { toast(`「${bad}」不是合法 JSON, 未保存`, "err"); return; }
  await act(btn, async () => {
    const r = await api("/api/settings", "PUT", body);
    platsReady = false; await ensurePlats();
    _cfg = await api("/api/settings"); _auto = _cfg; _autoAt = Date.now();
    toast(`已保存 ${Object.keys(r.applied || {}).length} 项, 即时生效`, "ok");
    loadStats();
  });
}
async function notifyTest(btn) {
  await act(btn, async () => {
    const {sent} = await api("/api/notify/test", "POST");
    const ks = Object.entries(sent || {});
    if (!ks.length) toast("还没有已保存的推送渠道", "err");
    else toast("测试结果: " + ks.map(([k, n]) => `${k} ${n ? "成功" : "失败"}`).join(" · "), ks.some(([, n]) => !n) ? "err" : "ok");
  });
}

/* ═══ 启动 ═══ */
document.addEventListener("keydown", e => {
  if (e.key === "Escape") { closeDrawer(); return; }
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target?.tagName || "");
  if (e.key === "/" && !typing && $("q")) { e.preventDefault(); $("q").focus(); }
  if (dwItem && !typing && (e.key === "ArrowLeft" || e.key === "ArrowRight")) dwNav(e.key === "ArrowLeft" ? -1 : 1);
});
$("lb").addEventListener("close", () => { const v = $("lbv"); v.pause(); v.removeAttribute("src"); v.load?.(); });
$("biliModal").addEventListener("close", stopBiliTimer);
if (typeof window !== "undefined" && window.addEventListener) window.addEventListener("hashchange", () => route());
setInterval(pollJobs, 4000);
setInterval(() => loadStats().catch(() => {}), 30000);
(async () => {
  drawTopIcons();
  route();
  try { tids = await api("/api/tids"); } catch (e) {}
  await ensurePlats();
  try { await loadStats(); } catch (e) { toast("连接后端失败: " + e.message, "err"); }
  drawLineList();
  pollJobs();
})();
