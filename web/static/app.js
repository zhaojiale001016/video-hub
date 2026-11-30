const TABS = [["new","待下载","#00a1d6"],["ready","待发布","#22c55e"],["published","已发布","#a78bfa"],["failed","失败","#f43f5e"],["skipped","已跳过","#94a3b8"]];
// 内容线图标/配色: 全部由 settings.line_icons 配置 {slug:["emoji","显示名","badge样式(可选)"]},
// stats 下发; 未配置的线名 🏷兜底, 颜色按哈希
const lineIcons = {};
function lineIcon(l){return (lineIcons[l]||["🏷",l||""])[0]}
function lineName(l){return (lineIcons[l]||["🏷",l||""])[1]}
const linesSeen = new Set();   // 只收真实数据里出现过的线名, 不预置示例名
function lineBadge(l){  // 线名哈希给柔和底色(line_icons 第三元素可覆盖)
  if (lineIcons[l] && lineIcons[l][2]) return lineIcons[l][2];
  let h=0; for (const c of String(l||"")) h=(h*31+c.charCodeAt(0))%360;
  return `background:hsl(${h} 65% 92%);color:hsl(${h} 45% 30%)`;
}
const TABQ = {new: "new,downloaded"};
const STNAME = {new:"待下载",downloaded:"处理中",ready:"待发布",published:"已发布",failed:"失败",skipped:"已跳过"};
const STCOLOR = {new:"#00a1d6",downloaded:"#00a1d6",ready:"#22c55e",published:"#a78bfa",failed:"#f43f5e",skipped:"#94a3b8"};
let cur = "ready", curLine = "", tids = {}, counts = {};
let curItems = [], hasMore = false, dwItem = null, dwDirty = false;
let curTotal = 0, _qTimer = null, _loadSeq = 0;

async function api(path, method="GET", body) {
  // Blob/File 原样发(封面上传); 其余按 JSON
  const raw = body instanceof Blob;
  const r = await fetch(path, {method, headers: raw ? {} : {"Content-Type":"application/json"},
    body: raw ? body : body ? JSON.stringify(body) : undefined});
  if (!r.ok) { const t = await r.text(); let d; try { d = JSON.parse(t).detail; } catch {} throw new Error(d || t); }
  return r.json();
}
function toast(msg, kind) {
  const t = document.getElementById("toast");
  const cls = kind === "ok" ? "alert-success" : kind === "err" ? "alert-error" : "alert-info";
  t.innerHTML = `<div class="alert ${cls} text-sm py-2.5 shadow-lg">${esc(msg)}</div>`;
  t.classList.remove("hidden");
  setTimeout(() => t.classList.add("hidden"), 3200);
}
function busy(btn, on) { btn.classList.toggle("busy", on); btn.disabled = on; }
function fmtDur(s) { s = Math.round(s||0); return Math.floor(s/60) + ":" + String(s%60).padStart(2,"0"); }
// HTML 转义: 文本节点与单/双引号属性值里都安全(标题/UP主名是站外输入)
function esc(s){ return String(s??"").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c])); }
// 内容没变就不重写 DOM: 4s 一次的轮询不再打断滚动/选中/悬停
function setHtml(el, html){ if (el && el._h !== html) { el.innerHTML = html; el._h = html; } }
function fmtNum(n){ return n >= 1e4 ? (n/1e4).toFixed(n >= 1e5 ? 0 : 1) + "万" : String(n||0); }
function fmtDtime(t) { return new Date(t*1000).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"}); }

async function loadStats() {
  const s = await api("/api/stats");
  counts = s.counts || {};
  Object.assign(lineIcons, s.line_icons || {});
  renderNav();
  const stat = (icon, label, val, color, bar) =>
    `<div class="flex items-center gap-2.5 bg-base-100 border border-base-300 rounded-lg px-3.5 py-2 min-w-[118px]">
      <span class="text-[17px]" ${color?`style="color:${color}"`:""}>${icon}</span>
      <div class="min-w-[52px]">
        <div class="text-[10px] text-base-content/45 leading-none">${label}</div>
        <div class="text-[13.5px] font-bold mt-1 leading-none" ${color?`style="color:${color}"`:""}>${val}</div>
        ${bar?`<div class="h-[3px] rounded-full bg-base-300 mt-1.5 overflow-hidden"><div class="h-full rounded-full" style="width:${Math.min(100,bar)}%;background:${bar>=100?"#f43f5e":"#00a1d6"}"></div></div>`:""}
      </div>
    </div>`;
  const logins = [["bilibili", s.login_ok], ...Object.entries(s.extra_login || {})];
  const loginDots = logins.map(([p, ok]) =>
    `<span class="inline-flex items-center gap-1 mr-2" title="${esc(platsInfo[p]?.name||p)}${ok===true?" 已登录":ok===false?" 未登录":" 未知"}">
      <i class="inline-block w-[7px] h-[7px] rounded-full" style="background:${ok===true?"#22c55e":ok===false?"#f43f5e":"#94a3b8"}"></i><span class="text-[11.5px]">${esc(platsInfo[p]?.name||p)}</span></span>`).join("");
  const fmtPoll = sec => sec==null ? "—" : sec>=3600
    ? `${Math.floor(sec/3600)}h${Math.round(sec%3600/60)?Math.round(sec%3600/60)+"m":""}`
    : `${Math.ceil(sec/60)}分钟`;
  const pubPct = s.daily_limit ? s.published_today/s.daily_limit*100 : 0;
  const dlPct = s.daily_download_limit ? s.downloaded_today/s.daily_download_limit*100 : 0;
  document.getElementById("stats").innerHTML = [
    `<div class="flex items-center gap-2.5 bg-base-100 border border-base-300 rounded-lg px-3.5 py-2">
      <span class="text-[17px]">🔑</span>
      <div>
        <div class="text-[10px] text-base-content/45 leading-none">登录态</div>
        <div class="mt-1.5 leading-none">${loginDots||'<span class="text-[11px] opacity-50">无启用平台</span>'}</div>
      </div>
    </div>`,
    stat("📤", "今日发布", `${s.published_today}/${s.daily_limit||"∞"}`,
         s.published_today>=s.daily_limit?"#f43f5e":null, pubPct),
    stat("⬇️", "今日下载", `${s.downloaded_today}/${s.daily_download_limit||"∞"}`,
         s.downloaded_today>=s.daily_download_limit?"#f43f5e":null, dlPct),
    stat("⏰", "下轮轮询", fmtPoll(s.next_poll_in)),
    stat("💾", "磁盘可用", `${s.disk_free_gb}G`, s.disk_free_gb<15?"#f59e0b":null),
    stat("🤖", "LLM", s.llm_enabled?"开启":"关闭", s.llm_enabled?"#22c55e":"#94a3b8"),
  ].join("");
  document.getElementById("foot").innerHTML = `队列占用 ${s.downloads_gb}G<br>${new Date().toLocaleDateString()} 周${"日一二三四五六"[new Date().getDay()]}`;
}

function renderNav() {
  document.getElementById("nav").innerHTML = TABS.map(([k,n,c]) => {
    const cnt = (TABQ[k]||k).split(",").reduce((a,s)=>a+(counts[s]||0),0);
    return `<div class="flex items-center gap-2.5 px-3 py-2 rounded-lg cursor-pointer text-[13px]
      ${k===cur ? "nav-act font-semibold" : "text-base-content/60 hover:bg-base-200"}"
      onclick="switchTab('${k}')">
      <span class="w-1.5 h-1.5 rounded-full" style="background:${c}"></span>
      <span class="flex-1">${n}</span>
      ${cnt?`<span class="badge badge-xs ${k===cur?"":"badge-ghost"}" ${k===cur?'style="background:#111;color:#fff;border:0"':""}>${cnt}</span>`:""}
    </div>`;
  }).join("");
  const lineOpts = [["","全部"], ...[...linesSeen].sort().map(l => [l, `${lineIcon(l)} ${lineName(l)}`])];
  document.getElementById("lines").innerHTML = lineOpts.map(([v,n]) =>
    `<div class="px-3 py-1.5 rounded-lg cursor-pointer text-[12.5px]
      ${v===curLine ? "nav-act font-semibold" : "text-base-content/60 hover:bg-base-200"}"
      onclick="setLine('${v}')">${n}</div>`).join("");
}
function switchTab(k) { cur = k; renderNav(); closeDrawer(); loadItems(); }
function setLine(v) { curLine = v; renderNav(); loadItems(); }

function curQuery() { return (document.getElementById("q")?.value || "").trim(); }
// 搜索走后端全库查询(原先只在已加载的 100 条里筛); 输入防抖 250ms
function onSearch() { clearTimeout(_qTimer); _qTimer = setTimeout(() => loadItems(), 250); }

async function loadItems(append) {
  const offset = append ? curItems.length : 0;
  const seq = ++_loadSeq, q = curQuery();
  const {items, total} = await api(`/api/items?status=${TABQ[cur]||cur}&limit=100&offset=${offset}` +
    (curLine ? "&line=" + encodeURIComponent(curLine) : "") + (q ? "&q=" + encodeURIComponent(q) : ""));
  if (seq !== _loadSeq) return;           // 慢请求晚到: 丢弃, 不覆盖更新的结果
  curItems = append ? curItems.concat(items) : items;
  curTotal = total ?? curItems.length;
  items.forEach(i => i.line && linesSeen.add(i.line));
  hasMore = curItems.length < curTotal;
  renderList();
}

// 批量: 作用于当前标签页+当前线+当前搜索词命中的全部条目(不止已加载的)
async function bulkAct(action, label) {
  const q = curQuery();
  const scope = [curLine ? `「${lineName(curLine)}」线` : "", q ? `搜索"${q}"` : ""].filter(Boolean).join(" + ");
  if (!confirm(`${label} ${curTotal} 条${scope ? `（${scope}）` : ""}？`)) return;
  try {
    const r = await api("/api/items/bulk", "POST",
      {action, filter: {line: curLine || undefined, q: q || undefined}});
    toast(`${label}: ${r.done} 条${r.skipped ? `，跳过 ${r.skipped} 条(处理中)` : ""}`, "ok");
    loadAll();
  } catch(e) { toast(e.message, "err"); }
}

// 封面守卫结论 → 提示文案(""=封面确认设上或未知, 不提示)
function coverNote(r) {
  if (r.cover === false) return "封面未设上" + (r.cover_msg ? `(${r.cover_msg})` : "");
  return r.cover_msg || "";
}

function extraBadges(it) {
  try {
    return Object.entries(JSON.parse(it.extra_pub||"{}")).map(([p,r]) => {
      const ok = r.ok === true ? ["badge-success text-white","✓", r.bvid||""]
             : r.ok === false ? ["badge-error text-white","✗", r.msg||"失败"]
             : ["badge-ghost","−", r.msg||"未投递"];
      const cv = coverNote(r);
      return `<span class="badge badge-xs ${cv&&r.ok===true?"badge-warning":ok[0]}" title="${esc([ok[2],cv].filter(Boolean).join(" · "))}">${ok[1]} ${esc(r.name||p)}${cv&&r.ok===true?" 🖼":""}</span>`;
    }).join("");
  } catch(e) { return ""; }
}
// B站数据回流(每日巡检时顺带抓): 播放/点赞/收藏
function statsLine(it) {
  const s = it.stats || {};
  if (s.view == null) return "";
  return `<div class="text-[11px] text-base-content/55 mt-1.5" title="B站数据 · ${s.t ? fmtDtime(s.t) : ""} 更新">▶ ${fmtNum(s.view)} · 👍 ${fmtNum(s.like)} · ⭐ ${fmtNum(s.favorite)} · 💬 ${fmtNum(s.reply)}</div>`;
}
function subBadge(it) {
  if ((it.file_path||"").includes("_sub")) return `<span class="badge badge-xs badge-success text-white">烧录中字</span>`;
  if (it.subtitle_path) return `<span class="badge badge-xs badge-warning">外挂字幕</span>`;
  if (it.status==="ready") return `<span class="badge badge-xs b-nosub">无字幕</span>`;
  return "";
}

function renderList() {
  const q = curQuery();
  const shown = curItems;
  document.getElementById("cnt").textContent =
    curTotal > shown.length ? `已加载 ${shown.length} / 共 ${curTotal} 条` : `${shown.length} 条`;
  const BULK = {failed: ["retry", "↻ 全部重试"], skipped: ["unskip", "↩ 全部恢复"]}[cur];
  setHtml(document.getElementById("bulkbar"), BULK && curTotal
    ? `<button class="btn btn-xs btn-outline" onclick="bulkAct('${BULK[0]}','${BULK[1].slice(2)}')"
         title="作用于当前筛选命中的全部 ${curTotal} 条">${BULK[1]}（${curTotal}）</button>` : "");
  const el = document.getElementById("list");
  const wrap = document.getElementById("gridwrap"), sy = wrap.scrollTop;
  if (!shown.length) {
    el.innerHTML = `<div class="col-span-full text-center py-20 text-base-content/40">
      <div class="text-4xl mb-3 opacity-50">📭</div>${q?"没有匹配条目":"暂无条目"}</div>`;
    return;
  }
  el.innerHTML = shown.map(it => `
    <div class="gcard st-${it.status} card bg-base-100 border border-base-300 cursor-pointer
      hover:shadow-lg hover:-translate-y-0.5 transition-all" id="card-${it.id}" onclick="openDrawer(${it.id})">
      <figure class="relative aspect-video overflow-hidden rounded-t-xl">
        ${it.cover_path_url ? `<img src="${esc(it.cover_path_url)}" id="cimg-${it.id}" loading="lazy" class="w-full h-full object-cover">`
          : `<div class="no-cover w-full h-full"><span style="font-size:26px;opacity:.5">📺</span><span>${STNAME[it.status]||it.status} · 无封面</span></div>`}
        <span class="absolute right-1.5 bottom-1.5 bg-black/75 text-white text-[10px] px-1.5 py-0.5 rounded">${fmtDur(it.duration)}</span>
      </figure>
      <div class="p-3">
        <div class="line-clamp-2 text-[13px] font-semibold leading-snug min-h-[37px]">${esc(it.title||it.orig_title||"未命名")}</div>
        <div class="text-[11px] text-base-content/45 mt-1 truncate">📺 ${esc(it.uploader||"")}${it.bvid?` · ${esc(it.bvid)}`:""}</div>
        <div class="flex gap-1 mt-2 flex-wrap">
          <span class="badge badge-xs" style="${lineBadge(it.line)}">${esc(lineName(it.line))}</span>
          ${subBadge(it)}${extraBadges(it)}
          ${it.dtime?`<span class="badge badge-xs b-dtime">⏰${fmtDtime(it.dtime)}</span>`:""}
        </div>
        ${statsLine(it)}
        <div class="text-[11px] text-info mt-2 hidden" id="prog-${it.id}"></div>
        <progress class="progress progress-primary w-full h-1 mt-1.5 hidden" id="pb-${it.id}" value="0" max="100"></progress>
      </div>
    </div>`).join("") +
    (hasMore ? `<div class="col-span-full text-center pb-6"><button class="btn btn-sm btn-outline" onclick="loadItems(true)">加载更多（${shown.length}/${curTotal}）</button></div>` : "");
  wrap.scrollTop = sy;
}

/* ═══ 抽屉 ═══ */
let platsReady = false;
let dwSel = null;   // 当前抽屉条目的平台勾选集(供 save 保留未渲染平台)
async function ensurePlats() {
  if (platsReady) return;
  try { platsInfo = await api("/api/platforms"); platsReady = true; renderPlatSub(); } catch(e) {}
}
async function openDrawer(id) {
  await ensurePlats();          // 平台表未就绪时先拉, 防止勾选框缺平台导致保存误删
  const it = curItems.find(x => x.id === id);
  if (!it) return;
  dwItem = it;
  const dw = document.getElementById("drawer");
  const editable = it.status !== "published";
  let sel = null;
  try { sel = it.pub_platforms ? new Set(JSON.parse(it.pub_platforms)) : null; } catch(e) {}
  dwSel = sel;
  dw.innerHTML = `
    <div class="flex items-center gap-2 px-4 py-3 border-b border-base-300">
      <span class="text-[13px] font-bold" style="color:${STCOLOR[it.status]}">#${it.id} · ${STNAME[it.status]||it.status}</span>
      <button class="btn btn-xs btn-ghost btn-circle ml-auto" onclick="closeDrawer()">✕</button>
    </div>
    <div class="flex-1 overflow-y-auto p-4">
      ${it.cover_path_url ? `
        <figure class="relative aspect-video bg-black rounded-xl overflow-hidden cursor-pointer group" onclick="openLb('${esc(it.file_path_url||"")}')">
          <img src="${esc(it.cover_path_url)}" id="dwCover" class="w-full h-full object-cover">
          ${it.file_path_url?`<span class="absolute inset-0 flex items-center justify-center text-white text-4xl bg-black/40 opacity-0 group-hover:opacity-100 transition-opacity">▶</span>`:""}
        </figure>` :
        `<div class="no-cover aspect-video rounded-xl"><span style="font-size:26px;opacity:.5">📺</span><span>${STNAME[it.status]||it.status} · 无封面</span></div>`}
      ${coverBox(it)}
      <div class="text-[11.5px] text-base-content/50 mt-2.5 leading-relaxed break-all">
        <a href="${esc(it.source_url||"#")}" target="_blank" class="link link-primary">${esc(it.orig_title||"")}</a><br>
        ${esc(it.uploader||"")} · ${fmtDur(it.duration)}
        ${it.bvid ? ` · <a href="https://bilibili.com/video/${esc(it.bvid)}" target="_blank" class="link link-primary">${esc(it.bvid)}</a>` : ""}
        ${statsLine(it)}
        <div class="flex gap-1 mt-1.5 flex-wrap">
          <span class="badge badge-xs" style="${lineBadge(it.line)}">${esc(lineName(it.line))}</span>
          ${subBadge(it)}${extraBadges(it)}
          ${it.dtime?`<span class="badge badge-xs b-dtime">⏰ ${fmtDtime(it.dtime)}</span>`:""}
        </div>
      </div>
      ${it.status==="published" ? `
        <div class="mt-4">
          <div class="text-[11px] text-base-content/40 mb-1">标题</div>
          <div class="font-bold text-[14.5px] leading-snug">${esc(it.title||it.orig_title||"")}</div>
          <div class="text-[11px] text-base-content/40 mt-3 mb-1">简介</div>
          <div class="text-[12.5px] text-base-content/70 whitespace-pre-line leading-relaxed">${esc(it.description||"")}</div>
          <div class="text-[12px] text-base-content/45 mt-3">🏷 ${(it.tags||[]).map(t=>esc(t)).join(" · ")}${it.bvid?` · ${it.copyright===1?"自制":"转载"}`:""}</div>
        </div>` : `
        <div class="mt-4 space-y-3">
          <div>
            <div class="flex justify-between text-[11px] text-base-content/40 mb-1">
              <span>标题</span><span id="dwtc">${(it.title||it.orig_title||"").length}/80</span></div>
            <input type="text" id="dwt" maxlength="80" class="input input-sm input-bordered w-full font-semibold"
              value="${esc(it.title||it.orig_title||"")}"
              oninput="document.getElementById('dwtc').textContent=this.value.length+'/80'">
          </div>
          <div>
            <div class="text-[11px] text-base-content/40 mb-1">简介</div>
            <textarea id="dwd" rows="5" class="textarea textarea-bordered w-full text-[12.5px]">${esc(it.description||"")}</textarea>
          </div>
          <div>
            <div class="text-[11px] text-base-content/40 mb-1">标签（逗号分隔）</div>
            <input type="text" id="dwg" class="input input-sm input-bordered w-full" value="${esc((it.tags||[]).join(", "))}">
          </div>
          <div>
            <div class="text-[11px] text-base-content/40 mb-1.5">发布平台（至少勾一个）</div>
            <div class="flex gap-4 flex-wrap">${Object.entries(platsInfo).filter(([,c])=>c.enabled).map(([p,c])=>
              `<label class="flex items-center gap-1.5 text-[12.5px] cursor-pointer" title="${c.logged_in===false?"该平台未登录, 投递会失败":""}">
                <input type="checkbox" class="checkbox checkbox-primary checkbox-sm dwpl" data-pl="${p}" ${(!sel||sel.has(p))?"checked":""}
                  ${p==="bilibili"?'onchange="toggleBiliOpts(this.checked)"':""}>${esc(c.icon||"")}${esc(c.name)}${c.logged_in===false?'<span class="text-warning text-[10px]">未登录</span>':""}</label>`).join("")}
            </div>
          </div>
          <div id="dwbiliBox" class="rounded-lg border border-base-300/60 bg-base-200/40 p-2.5 transition-opacity" style="opacity:${(!sel||sel.has("bilibili"))?1:.4};pointer-events:${(!sel||sel.has("bilibili"))?"auto":"none"}">
            <div class="text-[10px] font-bold text-base-content/45 mb-2">ⓑ B站选项 <span class="font-normal">（分区/版权/活动仅投B站生效）</span></div>
            <div class="grid grid-cols-2 gap-2">
              <div>
                <div class="text-[11px] text-base-content/40 mb-1">分区</div>
                <select id="dwp" class="select select-sm select-bordered w-full">${Object.entries(tids).map(([v,n]) =>
                  `<option value="${v}" ${+v===it.tid?"selected":""}>${n}(${v})</option>`).join("")}</select>
              </div>
              <div>
                <div class="text-[11px] text-base-content/40 mb-1">版权</div>
                <select id="dwcr" class="select select-sm select-bordered w-full"
                  title="自制可参加活动;转载需来源但禁活动">
                  <option value="1" ${it.copyright===1?"selected":""}>自制</option>
                  <option value="2" ${it.copyright!==1?"selected":""}>转载</option>
                </select>
              </div>
            </div>
            <div class="grid grid-cols-2 gap-2 mt-2">
              <div>
                <div class="text-[11px] text-base-content/40 mb-1">活动ID(空=自动)</div>
                <input type="text" id="dwm" list="missionlist" class="input input-sm input-bordered w-full" value="${it.mission_id||""}"
                  placeholder="输入或选择活动" title="仅自制稿生效;转载稿B站禁止参加活动"
                  onfocus="loadMissions()">
              </div>
              <div>
                <div class="text-[11px] text-base-content/40 mb-1">定时(如19:30)</div>
                <input type="text" id="dwdt" class="input input-sm input-bordered w-full"
                  value="${it.dtime?new Date(it.dtime*1000).toTimeString().slice(0,5):""}" placeholder="留空=立即"
                  title="B站定时投稿; 支持定时的多平台(快手/抖音/视频号等)也会同步预约">
              </div>
            </div>
          </div>
        </div>`}
      ${(()=>{ let pr={}; try{pr=JSON.parse(it.extra_pub||"{}")}catch(e){};
        const chips=Object.entries(pr).map(([p,r])=>{
          const icon=r.ok===true?"✅":r.ok===false?"❌":"➖";
          const cv=r.ok===true?coverNote(r):"";
          const tip=[r.ok===false?(r.msg||"失败"):(r.bvid||r.msg||""),cv].filter(Boolean).join(" · ");
          return `<span class="badge badge-xs ${cv?"badge-warning":r.ok===true?"badge-success":r.ok===false?"badge-error":"badge-ghost"} gap-1" title="${esc(tip)}">${icon}${esc(r.name||p)}${cv?" 🖼":""}</span>`;
        }).join("");
        return chips?`<div class="flex flex-wrap gap-1.5 mt-3"><span class="text-[11px] text-base-content/40">投递:</span>${chips}</div>`:"";})()}
      ${it.fail_reason ? `<div class="alert ${/撞稿|相似/.test(it.fail_reason)?"alert-warning":"alert-error"} text-xs mt-3 py-2.5" title="${esc(it.fail_reason)}">⚠ ${esc(it.fail_reason)}</div>` : ""}
      <div class="text-[12px] text-info mt-3" id="dprog-${it.id}"></div>
      <progress class="progress progress-primary w-full h-1.5 mt-1.5 hidden" id="dpb-${it.id}" value="0" max="100"></progress>
    </div>
    <div class="flex gap-2 p-3.5 border-t border-base-300 bg-base-100">
      ${editable ? `<button class="btn btn-sm btn-outline flex-1" onclick="save(${it.id})">💾 保存</button>
                    <button class="btn btn-sm btn-outline flex-1" onclick="regen(${it.id})" title="LLM重新生成标题/简介/标签">✨ 重生成</button>` : ""}
      ${it.status==="new" ? `<button class="btn btn-sm btn-primary flex-1" onclick="downloadOne(${it.id},this)">下载</button>` : ""}
      ${it.status==="downloaded" ? `<button class="btn btn-sm btn-primary flex-1" onclick="downloadOne(${it.id},this)">续处理</button>` : ""}
      ${it.status==="ready" ? `<button class="btn btn-sm btn-primary flex-1" onclick="publish(${it.id},false,this)">▶ 发布</button>` : ""}
      ${it.status==="published" ? (()=>{ let pr={}; try{pr=JSON.parse(it.extra_pub||"{}")}catch(e){}
        const done={bilibili:!!it.bvid}; for(const[p,r]of Object.entries(pr)) if(r.ok===true) done[p]=true;
        const req=sel||new Set(Object.keys(platsInfo).filter(p=>platsInfo[p].enabled));
        return [...req].some(p=>!done[p])
          ? `<button class="btn btn-sm btn-primary flex-1" onclick="publish(${it.id},false,this)" title="只补投未成功平台，已成功平台自动跳过">↻ 补投失败平台</button>`
          : (it.file_path?`<button class="btn btn-sm btn-ghost flex-1" onclick="cleanFiles(${it.id})" title="全部平台已投递，删除本地视频/封面/字幕文件">🗑 清理文件</button>`:""); })() : ""}
      ${it.status==="failed" && /撞稿/.test(it.fail_reason||"") ? `<button class="btn btn-sm btn-primary flex-1" onclick="publish(${it.id},true,this)">强制发</button>` : ""}
      ${it.status==="failed" ? `<button class="btn btn-sm btn-outline flex-1" onclick="retryItem(${it.id})">重试</button>` : ""}
      ${it.status==="skipped" ? `<button class="btn btn-sm btn-outline flex-1" onclick="unskip(${it.id})">恢复</button>` : ""}
      ${editable && it.status!=="skipped" ? `<button class="btn btn-sm btn-error btn-outline flex-1" onclick="skip(${it.id})">跳过</button>` : ""}
    </div>`;
  dw.classList.add("open");
  dwDirty = false;
  // 抽屉内任何输入都标脏: 任务结束时的自动刷新不得覆盖未保存编辑
  // (封面区的输入不算: 它不进「保存」表单, 改完即时生效)
  dw.oninput = dw.onchange = e => { if (!e.target.closest?.("#coverBox")) dwDirty = true; };
}

/* ═══ 封面面板: 横/竖版预览 + 改字/AI重写/换帧/去字/上传 ═══ */
function coverBox(it) {
  if (!it.file_path && !it.cover_path) return "";     // 文件已清理的条目没法改
  const b = (mode, label, tip) =>
    `<button class="btn btn-xs btn-outline" title="${tip}" onclick="setCover(${it.id},'${mode}',this)">${label}</button>`;
  const ct = it.cover_text || {};            // 已压在图上的钩子字回显, 便于微调而不是重敲
  return `
    <div id="coverBox" class="mt-2.5 rounded-lg border border-base-300/60 bg-base-200/40 p-2.5 flex gap-2.5">
      ${it.cover_portrait_path_url
        ? `<img src="${esc(it.cover_portrait_path_url)}" id="dwPortrait" class="w-[78px] h-[104px] rounded object-cover border border-base-300 cursor-zoom-in"
             title="3:4 竖版封面(快手/抖音/视频号竖封位) · 点击看大图" onclick="window.open(this.src,'_blank')">`
        : `<div id="dwPortraitNone" class="w-[78px] h-[104px] rounded border border-dashed border-base-300 text-[10px] text-base-content/40 flex items-center justify-center text-center">无竖版</div>`}
      <div class="flex-1 min-w-0 space-y-1.5">
        <div class="text-[10px] font-bold text-base-content/45">🖼 封面 <span class="font-normal">（改完横版+竖版一起重出，立即生效）</span></div>
        <input type="text" id="cvMain" maxlength="10" class="input input-xs input-bordered w-full" placeholder="主标题（≤8字最佳）" value="${esc(ct.main || "")}">
        <input type="text" id="cvSub" maxlength="16" class="input input-xs input-bordered w-full" placeholder="副标题（可空）" value="${esc(ct.sub || "")}">
        <div class="flex gap-1 flex-wrap">
          ${b("text","压字","用上面两行文字重压钩子字")}
          ${b("llm","✨ AI写","LLM 重写钩子字并压上")}
          ${b("frame","换一帧","从视频里重新抽一帧当底图")}
          ${b("plain","去字","恢复无字封面")}
          <label class="btn btn-xs btn-outline" title="上传自己的封面图(宽≥480px), 原样使用不压字">上传
            <input type="file" accept="image/*" class="hidden" onchange="setCover(${it.id},'upload',this.parentElement,this.files[0]); this.value=''"></label>
        </div>
      </div>
    </div>`;
}
async function setCover(id, mode, btn, file) {
  const g = n => document.getElementById(n);
  const qs = new URLSearchParams({mode});
  if (mode === "text") {
    if (!g("cvMain").value.trim()) { toast("先填主标题", "err"); return; }
    qs.set("main", g("cvMain").value.trim()); qs.set("sub", g("cvSub").value.trim());
  }
  if (mode === "upload" && !file) return;
  btn.classList.add("busy"); toast(mode === "llm" || mode === "frame" ? "生成中…" : "处理中…");
  try {
    const r = await api(`/api/items/${id}/cover?${qs}`, "POST", file);
    const it = curItems.find(x => x.id === id);
    if (it) Object.assign(it, {cover_path_url: r.cover_path_url,
      cover_portrait_path_url: r.cover_portrait_path_url, updated_at: r.updated_at,
      cover_text: r.cover_text || null});
    for (const [el, url] of [["dwCover", r.cover_path_url], [`cimg-${id}`, r.cover_path_url],
                             ["dwPortrait", r.cover_portrait_path_url]])
      if (g(el) && url) g(el).src = url;
    if (dwItem && dwItem.id === id && !g("dwPortrait") && r.cover_portrait_path_url && !dwDirty)
      openDrawer(id);                      // 之前没有竖版: 重画抽屉把预览补出来
    if (g("cvMain")) { g("cvMain").value = r.text?.main || ""; g("cvSub").value = r.text?.sub || ""; }
    toast("封面已更新", "ok");
  } catch(e) { toast(e.message, "err"); }
  btn.classList.remove("busy");
}
function closeDrawer() { document.getElementById("drawer").classList.remove("open"); dwItem = null; dwDirty = false; dwSel = null; }
function toggleBiliOpts(on) {
  const box = document.getElementById("dwbiliBox");
  if (box) { box.style.opacity = on ? 1 : .4; box.style.pointerEvents = on ? "auto" : "none"; }
}
document.addEventListener("keydown", e => {
  if (e.key === "Escape") { closeDrawer(); document.getElementById("lb").close(); }
});

function openLb(url) {
  if (!url) return;
  const v = document.getElementById("lbv");
  v.src = url; document.getElementById("lb").showModal(); v.play();
}
document.getElementById("lb").addEventListener("close", () => {
  const v = document.getElementById("lbv"); v.pause(); v.src = "";
});

async function save(id) {
  const g = n => document.getElementById(n);
  const dt = g("dwdt").value.trim();
  const m = dt.match(/^(\d{1,2}):(\d{2})$/);
  let dtime;
  if (m) {
    const d = new Date(); d.setHours(+m[1], +m[2], 0, 0);
    if (d.getTime() - Date.now() < 4*3600*1000) d.setDate(d.getDate()+1);
    dtime = Math.floor(d.getTime()/1000);
  } else if (!dt) dtime = 0;
  const dwplAll = [...document.querySelectorAll(".dwpl")];
  const plats = dwplAll.filter(e=>e.checked).map(e=>e.dataset.pl)
    // 保留未渲染平台(已禁用/不在平台表)的旧勾选, 防静默丢配置
    .concat(dwSel ? [...dwSel].filter(p => !dwplAll.some(e=>e.dataset.pl===p)) : []);
  const body = {
    title: g("dwt").value,
    description: g("dwd").value,
    tags: g("dwg").value.split(/[,，]/).map(s=>s.trim()).filter(Boolean),
    tid: +g("dwp").value,
    mission_id: +(g("dwm").value||0),
    copyright: +g("dwcr").value || undefined,
  };
  // 原本无显式勾选(null=跟随启用集)且现在全勾 → 不写字段, 保留动态语义
  if (!(dwSel === null && plats.length === dwplAll.length))
    body.pub_platforms = plats;
  if (dtime !== undefined) body.dtime = dtime;   // 非法时间格式则保留原值
  await api(`/api/items/${id}`, "PATCH", body);   // 单请求原子保存
  dwDirty = false;
  toast("已保存", "ok");
}

async function regen(id) {
  toast("LLM 生成中…");
  let m;
  try { m = await api(`/api/items/${id}/regen`, "POST"); }
  catch(e) { toast(e.message, "err"); return; }
  document.getElementById("dwt").value = m.title;
  document.getElementById("dwd").value = m.desc;
  document.getElementById("dwg").value = m.tags.join(", ");
  document.getElementById("dwtc").textContent = m.title.length + "/80";
  toast("已重新生成，记得保存", "ok");
}

async function publish(id, force, btn) {
  if (btn) busy(btn, true);
  try {
    if (document.getElementById("dwt")) await save(id);   // published 抽屉只读无表单
    await api(`/api/items/${id}/publish${force?"?force=1":""}`, "POST");
    toast("投稿任务已提交");
  } catch(e) { toast(e.message, "err"); }
  if (btn) busy(btn, false);
}

async function skip(id) {
  if (!confirm("跳过此条并删除本地文件？（保留去重记录）")) return;
  try { await api(`/api/items/${id}/skip`, "POST"); closeDrawer(); loadAll(); } catch(e){ toast(e.message, "err"); }
}
async function unskip(id) { try { await api(`/api/items/${id}/unskip`, "POST"); toast("已恢复，将重新下载","ok"); closeDrawer(); loadAll(); } catch(e){ toast(e.message, "err"); } }
let _missions = null;
async function loadMissions() {
  if (_missions) return;
  try {
    const {missions} = await api("/api/missions");
    _missions = missions || [];
    document.getElementById("missionlist").innerHTML =
      _missions.map(m => `<option value="${m.mission_id}">${esc(m.name||"")}</option>`).join("");
  } catch(e) {}
}
async function doVerify() {
  try {
    const r = await api("/api/verify","POST");
    const dead = (r.results||[]).filter(x => x.alive === false).length;
    toast(`巡检完成: ${dead} 条失效`, dead ? "err" : "ok"); loadAll();
  } catch(e){ toast(e.message, "err"); }
}
async function doReconcile() {
  try {
    const r = await api("/api/reconcile","POST");
    toast(`调和完成: 清残留${(r.orphans||[]).length} · 中途态${(r.stuck_downloaded||[]).length}`,"ok");
    loadAll();
  } catch(e){ toast(e.message,"err"); }
}
/* ═══ 设置面板 ═══
   [key, label, type, hint]  hint=字段级小字(常为后端默认值/语义) */
const SGROUPS = [
 ["⚙️ 基础", [
  ["settings.proxy","外网代理","","留空读环境变量, 如 http://127.0.0.1:7890"],
  ["settings.cookies_file","yt-dlp cookies","","cookies.txt 路径, YouTube 风控时填"],
  ["settings.max_height","清晰度上限(px)","int","默认 1080"],
  ["settings.poll_limit","每源轮询量","int","默认 15"],
  ["settings.per_source_poll_cap","单源发现封顶","int","默认 8"],
  ["settings.min_free_gb","磁盘水位 GB","int","默认 10, 低于则暂停下载"],
 ]],
 ["📊 限额与调度", [
  ["settings.daily_download_limit","每日自动下载","int","默认 10, 0=不限"],
  ["settings.daily_upload_limit","每日投稿","int","默认 5, 防 21566 风控"],
  ["settings.auto_poll_interval_min","轮询间隔(分钟)","int","默认 360"],
  ["settings.auto_workdays_only","仅工作日自动","bool","周末暂停自动轮询/下载"],
  ["settings.auto_download_after_poll","轮询后自动下载","bool"],
  ["settings.precheck_before_download","下载前撞检","bool","按目标平台搜(B站/YouTube可搜), 撞稿不下载"],
  ["settings.delete_after_publish","发布后删文件","bool","全平台成功才删"],
  ["settings.default_copyright","默认版权(仅B站腿)","copy","转载禁参加活动"],
  ["settings.publish_slots","定时档位","csv","逗号分隔, 如 12:00,18:00,21:00"],
  ["settings.publish_slot_gap_h","定时间隔下限(h)","int","默认 4, B站要求≥4h后"],
  ["settings.stale_days","积压老化天数","int","默认 14, 超时自动跳过"],
  ["settings.precheck_threshold","撞稿阈值","float","默认 0.72, 命中即拦截"],
  ["settings.precheck_autoskip","自动跳过阈值","float","默认 0.85, 命中即跳过+清理"],
  ["extra_platforms","发布平台","platforms","勾选即启用; 新平台先 cli.py login-extra <id> 扫码"],
  ["missions.enabled","自动参加B站活动","bool"],
  ["missions.match","活动匹配关键词","dict","JSON: 线名 → 关键词数组"],
 ]],
 ["📤 投稿", [
  ["settings.submit_api","B站投稿接口","sel:app|web","默认 app; web接口已被B站废弃(会WARN降级)"],
  ["settings.tencent_content_label","视频号标注","","none=不勾任何标注; 可填如 含AI生成内容"],
  ["settings.cover_hook_text","封面钩子字","bool","默认开: 给源封面压中文钩子标题(横版压底部/竖版压顶栏); 抽帧兜底封面恒压字"],
  ["settings.cover_line_policy","内容线封面策略","dict","JSON: 线名 → auto(默认:取图+压钩子字) | plain(取图不压字) | manual(不自动抽帧, 无封面时等人工上传, 发布前会拦)。例 {\"local\":\"manual\"}"],
  ["settings.cover_strict","封面必须设上","bool","默认开: 多平台设封面重试3次仍失败则发布前中止该腿(可重投); 关=照发并标记封面未设上"],
  ["settings.cover_settle_s","封面落账等待秒","float","默认3: 封面确认后到点「发布」的等待, 给平台后端处理封面图留时间; 太快发可能赶在封面落账前发出无封面稿"],
  ["settings.watermark_enabled","去水印总开关","bool","默认关: 关掉时源上配了 watermark 也跳过(delogo 会重编码一次, 抹除区留插值糊痕); 开=按源配置执行"],
 ]],
 ["💬 字幕", [
  ["subtitles.enabled","启用中文字幕","bool"],
  ["subtitles.whisper_model","whisper 模型","sel:tiny|base|small|medium","small 平衡速度/质量"],
  ["subtitles.whisper_device","转写设备","sel:cpu|mps","mps=Apple芯片加速"],
  ["subtitles.burn","烧录进画面","bool","关则只存 .srt 文件"],
  ["subtitles.font_size","字号","int","0=自适应(默认)"],
  ["subtitles.margin_v","下边距","int","0=自适应(默认)"],
  ["subtitles.policy","各内容线策略","policy","线名自定义, 与 sources 里 line 对应"],
 ]],
 ["🤖 LLM", [
  ["llm.enabled","启用 LLM","bool"],
  ["llm.backend","后端","sel:kscc|api","kscc=本地, api=OpenAI兼容"],
  ["llm.model","模型/别名","","如 qwen2.5-7b"],
  ["llm.timeout","超时(秒)","int","默认 120"],
  ["llm.base_url","API base_url","","backend=api 时必填"],
  ["llm.api_key_env","API key 环境变量","","存环境变量名, 不存密钥本体"],
  ["llm.line_styles","内容线风格","dict","JSON: 线名 → 风格描述, 未知线走通用风格"],
 ]],
 ["📁 路径", [
  ["settings.biliup_bin","biliup 二进制","","默认 bin/biliup"],
  ["settings.biliup_cookie","B站 cookie","","默认 data/cookies.json"],
  ["settings.download_dir","下载目录","","默认 data/downloads"],
  ["settings.archive_file","去重存档","","默认 data/archive.txt"],
 ]],
 ["🚫 屏蔽名单", [
  ["blacklist.uploaders","UP主屏蔽","lines","每行一个, 命中即跳过"],
  ["blacklist.keywords","关键词屏蔽","lines","每行一个, 命中即跳过"],
 ]],
];
let _cfg = null;
let platsInfo = {"bilibili":{name:"B站",enabled:true}};   // /api/platforms 缓存(抽屉/设置共用)
function _cfgVal(key) {
  const [sec, ...rest] = key.split(".");
  let v = _cfg?.[sec];
  for (const k of rest) v = v?.[k];
  return v;
}
function _fieldId(key) { return "cfg-" + key; }
function renderSettings(cfg) {
  _cfg = cfg;
  const lab = (label, hint) =>
    `<div class="flex items-baseline gap-1.5 mb-1"><span class="text-[11px] font-medium text-base-content/55">${label}</span>${hint?`<span class="text-[10px] text-base-content/35 leading-snug">${hint}</span>`:""}</div>`;
  const inp = (key, label, type, hint) => {
    const id = _fieldId(key), v = _cfgVal(key);
    if (type === "bool")
      return `<div>${lab(label,hint)}
        <label class="flex items-center h-8 cursor-pointer">
        <input type="checkbox" id="${id}" class="toggle toggle-primary toggle-sm" ${v?"checked":""}></label></div>`;
    if (type === "copy")
      return `<div>${lab(label,hint)}
        <select id="${id}" class="select select-sm select-bordered w-full">
          <option value="1" ${v===1?"selected":""}>自制（可参加活动）</option>
          <option value="2" ${v===2?"selected":""}>转载（需来源，禁活动）</option></select></div>`;
    if (type?.startsWith("sel:")) {
      const opts = type.slice(4).split("|");
      return `<div>${lab(label,hint)}
        <select id="${id}" class="select select-sm select-bordered w-full">${opts.map(o =>
          `<option value="${o}" ${v===o?"selected":""}>${o}</option>`).join("")}</select></div>`;
    }
    if (type === "platforms") {
      const rows = Object.entries(platsInfo).filter(([p])=>p!=="bilibili").map(([p,c]) =>
        `<label class="flex items-center gap-1.5 text-[12px] cursor-pointer py-0.5" data-pl="${esc(p)}" title="${c.logged_in===true?"已登录":c.logged_in===false?"未登录":""}"><input type="checkbox"
          class="checkbox checkbox-primary checkbox-xs plat-sel"
          ${c.enabled?"checked":""}><i class="inline-block w-[6px] h-[6px] rounded-full" style="background:${c.logged_in===true?"#22c55e":c.logged_in===false?"#f43f5e":"#94a3b8"}"></i><span class="whitespace-nowrap">${esc(c.name)}</span><code class="text-[9.5px] opacity-40">${esc(p)}</code></label>`).join("");
      return `<div class="col-span-2" id="${id}">${lab(label,hint)}
        <div class="grid grid-cols-3 gap-x-4 rounded-lg bg-base-100/60 border border-base-300/40 p-2.5">${rows}</div></div>`;
    }
    if (type === "dict")
      return `<div class="col-span-2">${lab(label,hint)}
        <textarea id="${id}" rows="3" class="textarea textarea-bordered textarea-sm w-full font-mono text-[11px] leading-relaxed">${esc(JSON.stringify(v||{},null,1))}</textarea></div>`;
    if (type === "policy") {
      const pol = _cfgVal("subtitles.policy") || {}, OPTS = ["always","auto","subs_only","never"];
      const rows = Object.entries(pol).map(([ln,p]) =>
        `<div class="flex gap-2 items-center" data-pl="${esc(ln)}">
          <span class="text-[12px] w-28 truncate">${lineIcon(ln)} ${esc(ln)}</span>
          <select class="select select-xs select-bordered flex-1 pol-sel">${OPTS.map(o=>`<option ${o===p?"selected":""}>${o}</option>`).join("")}</select></div>`).join("");
      return `<div class="col-span-2" id="${id}">${lab(label,hint)}
        <div class="space-y-1.5 rounded-lg bg-base-100/60 border border-base-300/40 p-2.5">${rows}</div>
        <div class="flex gap-1.5 mt-1.5"><input id="${id}-new" class="input input-xs input-bordered w-36" placeholder="新线名(如 cooking)">
        <button type="button" class="btn btn-xs btn-outline" onclick="polAdd('${id}')">＋加线策略</button></div></div>`;
    }
    if (type === "lines")
      return `<div>${lab(label,hint)}
        <textarea id="${id}" rows="3" class="textarea textarea-bordered textarea-sm w-full text-[12px] font-mono" placeholder="每行一个">${esc((v||[]).join("\n"))}</textarea></div>`;
    if (type === "int" || type === "float")
      return `<div>${lab(label,hint)}
        <input type="number" id="${id}" min="0" ${type==="float"?'step="0.01"':'step="1"'}
          class="input input-sm input-bordered w-full" value="${v??""}" placeholder="${esc(hint||"")}"></div>`;
    const val = type === "csv" ? (v||[]).join(",") : (v ?? "");
    return `<div>${lab(label,hint)}
      <input type="text" id="${id}" class="input input-sm input-bordered w-full" value="${esc(String(val))}" placeholder="${esc(hint||"")}"></div>`;
  };
  document.getElementById("setbody").innerHTML = SGROUPS.map(([t, items]) =>
    `<div class="rounded-xl border border-base-300/50 bg-base-200/30 px-4 py-3 mb-3">
      <div class="text-[12px] font-bold text-primary mb-2.5 flex items-center gap-1.5">${t}</div>
      <div class="grid grid-cols-2 gap-x-4 gap-y-3">${items.map(([k,l,ty,h]) => inp(k,l,ty,h)).join("")}</div></div>`).join("") +
    `<div class="rounded-xl border border-base-300/50 bg-base-200/30 px-4 py-3">
      <div class="text-[12px] font-bold text-primary mb-2.5">📡 源管理</div><div id="srcadmin" class="text-[12px]"></div></div>`;
}
async function openSettings() {
  try {
    const [s, src] = await Promise.all([api("/api/settings"), api("/api/sources")]);
    renderSettings(s);
    renderSrcAdmin(src.sources);
    document.getElementById("setModal").showModal();
  } catch(e) { toast(e.message, "err"); }
}
function renderSrcAdmin(list) {
  list.forEach(s => s.line && linesSeen.add(s.line));
  document.getElementById("srcadmin").innerHTML =
    list.map(s => `<div class="flex items-center gap-2 py-1 border-b border-base-300/50">
      <input type="checkbox" class="checkbox checkbox-primary checkbox-xs" ${s.enabled?"checked":""}
        onchange="srcToggle('${s.name}',this.checked)" title="启用">
      <span class="font-medium">${esc(s.name)}</span>
      <span class="text-base-content/40">${lineIcon(s.line)}${s.kind||""}</span>
      <span class="text-base-content/35 truncate flex-1 text-[11px]">${esc(s.url||"")}</span>
      <button class="btn btn-xs btn-ghost text-error" onclick="srcDelete('${s.name}')">删</button></div>`).join("") +
    `<div class="flex gap-1.5 mt-2 items-center">
      <input id="newsrc-name" class="input input-xs input-bordered w-24" placeholder="名称">
      <input id="newsrc-url" class="input input-xs input-bordered flex-1" placeholder="URL(频道或搜索词)">
      <select id="newsrc-kind" class="select select-xs select-bordered"><option value="channel">channel</option><option value="search">search</option></select>
      <input id="newsrc-line" list="linelist" class="input input-xs input-bordered w-20" placeholder="内容线">
      <datalist id="linelist">${[...linesSeen].map(l=>`<option value="${l}">${lineName(l)}</option>`).join("")}</datalist>
      <input id="newsrc-limit" class="input input-xs input-bordered w-14" placeholder="限量">
      <button class="btn btn-xs btn-primary" onclick="srcAdd()">＋加源</button></div>`;
}
async function srcToggle(name, on) {
  try { await api(`/api/sources/${name}/toggle?enabled=${on}`, "POST"); toast(`${name} ${on?"启用":"停用"}`,"ok"); }
  catch(e) { toast(e.message, "err"); const {sources}=await api("/api/sources"); renderSrcAdmin(sources); }
}
async function srcDelete(name) {
  if (!confirm(`删除源 ${name}？(已入库条目不受影响)`)) return;
  try { await api(`/api/sources/${name}`, "DELETE");
    const {sources} = await api("/api/sources"); renderSrcAdmin(sources); toast("已删除","ok");
  } catch(e) { toast(e.message, "err"); }
}
async function srcAdd() {
  const g = id => document.getElementById(id).value.trim();
  try {
    await api("/api/sources", "POST", {
      name: g("newsrc-name"), url: g("newsrc-url"), kind: g("newsrc-kind"),
      line: g("newsrc-line"), limit: g("newsrc-limit") ? +g("newsrc-limit") : ""});
    const {sources} = await api("/api/sources"); renderSrcAdmin(sources); toast("已添加","ok");
  } catch(e) { toast(e.message, "err"); }
}
function polAdd(id) {
  const inp = document.getElementById(id + "-new"), ln = (inp.value || "").trim().toLowerCase();
  if (!/^[a-z0-9][a-z0-9_-]{0,19}$/.test(ln)) { toast("线名需小写字母/数字/_/-, ≤20字符", "err"); return; }
  const box = document.getElementById(id);
  if (box.querySelector(`[data-pl="${ln}"]`)) { toast("该线已存在", "err"); return; }
  const OPTS = ["always","auto","subs_only","never"];
  const row = document.createElement("div");
  row.className = "flex gap-2 items-center"; row.dataset.pl = ln;
  row.innerHTML = `<span class="text-[12px] w-28 truncate">🏷 ${ln}</span>
    <select class="select select-xs select-bordered flex-1 pol-sel">${OPTS.map(o=>`<option>${o}</option>`).join("")}</select>`;
  box.querySelector(".space-y-1\\.5").appendChild(row); inp.value = "";
}
async function saveSettings() {
  const body = {};
  for (const [, items] of SGROUPS) for (const [key,,type] of items) {
    const [sec, ...rest] = key.split("."), last = rest[rest.length-1];
    const el = document.getElementById(_fieldId(key));
    if (!el) continue;
    let v;
    if (type === "bool") v = el.checked;
    else if (type === "int" || type === "float") { if (el.value.trim()==="") continue; v = +el.value; }
    else if (type === "copy") v = +el.value;
    else if (type === "csv") v = el.value.split(",").map(s=>s.trim()).filter(Boolean);
    else if (type === "lines") v = el.value.split("\n").map(s=>s.trim()).filter(Boolean);
    else if (type === "dict") { try { v = JSON.parse(el.value || "{}"); } catch(e) { toast(`${key} JSON 格式错误`, "err"); continue; } }
    else if (type === "policy") { v = {}; el.querySelectorAll("[data-pl]").forEach(r =>
      v[r.dataset.pl] = r.querySelector(".pol-sel").value); }
    else if (type === "platforms") { v = {}; el.querySelectorAll("[data-pl]").forEach(r => {
      const p = r.dataset.pl, on = r.querySelector(".plat-sel")?.checked ?? false, old = _cfg?.extra_platforms?.[p];
      if (on || old) v[p] = {enabled: on, account: old?.account || "main"}; }); }
    else if (type?.startsWith("sel:")) v = el.value;
    else v = el.value;
    body[sec] = body[sec] || {};
    if (!rest.length) { body[sec] = v; continue; }   // 顶层字段(extra_platforms等)
    let t = body[sec];
    for (let i = 0; i < rest.length - 1; i++) t = t[rest[i]] = t[rest[i]] || {};
    t[last] = v;
  }
  try {
    const r = await api("/api/settings", "PUT", body);
    try { platsInfo = await api("/api/platforms"); platsReady = true; renderPlatSub(); } catch(e) {}
    toast(`已保存 ${Object.keys(r.applied||{}).length} 项，即时生效`, "ok");
  } catch(e) { toast(e.message, "err"); }
}
async function showSources() {
  try {
    const {sources} = await api("/api/sources");
    sources.forEach(s => s.line && linesSeen.add(s.line));
    document.getElementById("srctbody").innerHTML = sources.map(s => {
      const h = s.health;
      const t = h ? new Date(h.t*1000).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"}) : "—";
      const st = !s.enabled ? `<span class="badge badge-xs">停用</span>`
        : h && h.error ? `<span class="badge badge-xs badge-error" title="${esc(h.error)}">出错</span>`
        : h ? `<span class="badge badge-xs badge-success">正常</span>`
        : `<span class="badge badge-xs badge-ghost">未轮询</span>`;
      return `<tr class="${s.enabled?"":"opacity-40"}"><td class="font-medium">${esc(s.name)}</td>` +
        `<td>${lineIcon(s.line)} ${esc(lineName(s.line))}</td><td>${esc(s.kind||"")}</td>` +
        `<td>${t}</td><td>${h?`${h.found}/${h.new}/${h.skipped}`:"—"}</td><td>${st}</td></tr>`;
    }).join("");
    document.getElementById("srcModal").showModal();
  } catch(e){ toast(e.message,"err"); }
}

// ══ 平台中枢页 ══
async function showPlatPage() {
  document.getElementById("mainPage").classList.add("hidden");
  document.getElementById("platPage").classList.remove("hidden");
  document.getElementById("platBtn").classList.add("btn-active");
  await renderPlatPage();
}
function showMain() {
  document.getElementById("platPage").classList.add("hidden");
  document.getElementById("mainPage").classList.remove("hidden");
  document.getElementById("platBtn").classList.remove("btn-active");
  platsReady = false; ensurePlats();        // 回主视图前刷新平台缓存
}
async function renderPlatPage() {
  try {
    const data = await api("/api/platforms");
    const LINK_LABELS = [["home","创作中心"],["manage","作品管理"],["publish","发布页"]];
    const sorted = Object.entries(data).map(([id,p])=>({id,...p})).sort((a,b) =>
      (b.enabled-a.enabled) || (b.logged_in-a.logged_in) || (b.ok_count-a.ok_count));
    document.getElementById("platPageGrid").innerHTML = sorted.map(p => {
      const st = p.enabled
        ? (p.logged_in ? `<span class="badge badge-xs badge-success">已登录</span>`
                       : `<span class="badge badge-xs badge-error">未登录</span>`)
        : `<span class="badge badge-xs badge-ghost">未启用</span>`;
      const links = LINK_LABELS.filter(([k]) => p.links[k]).map(([k,l]) =>
        `<a class="btn btn-xs btn-ghost" href="${p.links[k]}" target="_blank" rel="noopener">${l} ↗</a>`).join("");
      const ops = p.id === "bilibili"
        ? `<button class="btn btn-xs btn-ghost" onclick="openBiliLogin()">📱 扫码登录</button>`
        : `<button class="btn btn-xs btn-ghost" onclick="platLogin('${p.id}')" title="拉起扫码登录浏览器">🔐 ${p.logged_in?"重新登录":"扫码登录"}</button>` +
          `<button class="btn btn-xs btn-ghost btn-square" onclick="platOpen('${p.id}')" title="带 sau 登录态在本机浏览器打开创作中心">🖥</button>` +
          `<button class="btn btn-xs btn-ghost btn-square" title="分平台参数: 错峰/有头/声明/账号"
             onclick="document.getElementById('pcfg-${p.id}').classList.toggle('hidden')">⚙</button>` +
          (p.cover !== undefined
            ? `<select class="select select-xs select-ghost text-[11px] ml-auto"
                 title="auto=用平台自带推荐封面(抖音推荐帧/快手自动封面等); file=上传本机封面(源缩略图优先,缺图AI文案压字兜底)"
                 onchange="platCover('${p.id}',this.value)">
                 <option value="file" ${p.cover!=="auto"?"selected":""}>封面: 本地</option>
                 <option value="auto" ${p.cover==="auto"?"selected":""}>封面: 平台推荐</option></select>` : "") +
          `<label class="flex items-center gap-1 text-[11px] cursor-pointer ${p.cover===undefined?"ml-auto":""}" title="启用后进入投递矩阵">
             <input type="checkbox" class="toggle toggle-xs toggle-primary" ${p.enabled?"checked":""}
               onchange="platToggle('${p.id}',this.checked)"><span class="${p.enabled?"":"opacity-40"}">投递</span></label>`;
      const cfgRow = p.id === "bilibili" ? "" :
        `<div id="pcfg-${p.id}" class="hidden pt-2 mt-0.5 border-t border-base-300/50 grid grid-cols-2 gap-x-3 gap-y-1.5">
          <label class="flex items-center gap-1.5 text-[11px]" title="该平台预约时间相对条目定时整体后移分钟数">错峰(min)
            <input type="number" min="0" class="input input-xs input-bordered w-14" value="${p.offset_min||0}"
              onchange="platSet('${p.id}','offset_min',+this.value)"></label>
          <label class="flex items-center gap-1.5 text-[11px] cursor-pointer" title="有头模式: 浏览器可见, 可人工过风控验证码">
            <input type="checkbox" class="toggle toggle-xs" ${p.headed?"checked":""}
              onchange="platSet('${p.id}','headed',this.checked)">有头</label>
          <label class="flex items-center gap-1.5 text-[11px] col-span-2">声明
            <input type="text" class="input input-xs input-bordered flex-1" value="${esc(p.declaration||"")}"
              placeholder="如: 内容由AI生成" onchange="platSet('${p.id}','declaration',this.value.trim())"></label>
          <label class="flex items-center gap-1.5 text-[11px] col-span-2">账号
            <input type="text" class="input input-xs input-bordered w-24" value="${esc(p.account||"main")}"
              title="cookie 文件名后缀, 换账号需重新扫码" onchange="platSet('${p.id}','account',this.value.trim())"></label>
        </div>`;
      const cnt = `<span class="text-[11px] text-base-content/45">发稿 <b>${p.ok_count}</b>` +
        (p.fail_count ? ` · <span class="text-error">失败 ${p.fail_count}</span>` : "") + `</span>`;
      const hint = p.enabled && !p.logged_in
        ? `<div class="text-[10px] text-warning">⚠ 启用但未登录, 投递会失败</div>` : "";
      return `<div class="card bg-base-100 border border-base-300 ${p.enabled?"":"opacity-60"}">
        <div class="card-body p-4 gap-1.5">
          <div class="flex items-center gap-2">
            <span class="text-[22px]">${p.icon}</span>
            <span class="font-bold text-[14px]">${esc(p.name)}</span>
            ${p.custom?'<span class="badge badge-xs badge-ghost">自定义</span>':""}
            <div class="flex-1"></div>${st}${cnt}
          </div>
          <div class="flex gap-1 flex-wrap">${links}</div>
          <div class="flex items-center gap-1.5 pt-2 mt-0.5 border-t border-base-300/50">${ops}</div>
          ${cfgRow}
          ${hint}
        </div></div>`;
    }).join("");
  } catch(e){ toast(e.message,"err"); }
}
async function platLogin(pid) {
  try {
    await api(`/api/platforms/${pid}/login`, "POST");
    toast("登录浏览器已弹出, 请扫码", "ok");
  } catch(e){ toast(e.message,"err"); }
}
async function platToggle(pid, on) {
  try {
    await api("/api/settings", "PUT", {extra_platforms: {[pid]: {enabled: on}}});
    toast(`${pid} 已${on?"启用":"停用"}`, "ok");
    platsReady = false;
    renderPlatPage();
  } catch(e){ toast(e.message,"err"); }
}
async function platCover(pid, mode) {
  await platSet(pid, "cover", mode, `封面策略 → ${mode==="auto"?"平台推荐":"本地"}`);
}
async function platSet(pid, key, val, msg) {
  try {
    await api("/api/settings", "PUT", {extra_platforms: {[pid]: {[key]: val}}});
    toast(`${pid} ${msg || `${key} 已保存`}`, "ok");
  } catch(e){ toast(e.message,"err"); renderPlatPage(); }
}
async function platOpen(pid) {
  try {
    const r = await api(`/api/platforms/${pid}/open`, "POST", {target: "home"});
    toast(`已在本机浏览器打开 ${r.url || pid} 创作中心`, "ok");
  } catch(e){ toast(e.message,"err"); }
}
async function doCleanup() {
  if (!confirm("清理孤儿/skipped/超期 failed 的本地文件？")) return;
  try {
    const r = await api("/api/cleanup?days=7", "POST");
    toast(`清理完成: 释放 ${r.freed_gb}GB`, "ok"); loadAll();
  } catch(e){ toast(e.message, "err"); }
}
async function retryItem(id) { try { await api(`/api/items/${id}/retry`, "POST"); closeDrawer(); loadAll(); } catch(e){ toast(e.message, "err"); } }
async function cleanFiles(id) {
  if (!confirm("删除该稿件的本地视频/封面/字幕文件？(不可恢复，无法再补投)")) return;
  try { await api(`/api/items/${id}/files`, "DELETE"); toast("文件已清理","ok"); closeDrawer(); loadAll(); }
  catch(e){ toast(e.message, "err"); }
}
async function doPoll() { try { await api("/api/poll","POST"); toast("轮询已启动","ok"); } catch(e){ toast(e.message, "err"); } }
async function downloadOne(id, btn) {
  if (btn) busy(btn, true);
  try { await api(`/api/items/${id}/download`,"POST"); toast("已加入下载任务","ok"); }
  catch(e){ toast(e.message, "err"); }
  if (btn) busy(btn, false);
}
async function doImport(btn) {
  const path = document.getElementById("impPath").value.trim();
  if (!path) { toast("请填文件路径", "err"); return; }
  busy(btn, true);
  try {
    const r = await api("/api/import", "POST", {
      path, line: document.getElementById("impLine").value.trim() || "local",
      title: document.getElementById("impTitle").value.trim(),
      cover: document.getElementById("impCover").value.trim(),
      process: document.getElementById("impProc").checked });
    document.getElementById("impModal").close();
    const cv = {own: "用自带封面", auto: "自动封面", none: "暂无封面, 请在封面面板上传"}[r.cover] || "";
    toast((r.job_id ? `已导入 #${r.id}, 处理中…` : `已导入 #${r.id}`) + (cv ? ` · ${cv}` : ""), "ok");
    loadAll();
  } catch(e) { toast(e.message, "err"); }
  busy(btn, false);
}
let _biliAuth = "", _biliTimer = null;

function doVerifyCode() {
  document.getElementById("vcCode").value = "";
  document.getElementById("vcModal").showModal();
  setTimeout(() => document.getElementById("vcCode").focus(), 80);
}
async function submitVerifyCode() {
  const code = document.getElementById("vcCode").value.trim();
  try {
    const r = await api("/api/verify-code", "POST", {code});
    if (r.ok) {
      document.getElementById("vcModal").close();
      toast("验证码已送达投递进程", "ok");
    } else toast(r.error || "验证码格式不对", "err");
  } catch(e) { toast(e.message, "err"); }
}

async function openBiliLogin() {
  const st = document.getElementById("biliQrStatus");
  document.getElementById("biliModal").showModal();
  st.textContent = "生成中…"; document.getElementById("biliQr").src = "";
  if (_biliTimer) { clearInterval(_biliTimer); _biliTimer = null; }
  try {
    const r = await api("/api/bili/qrcode");
    _biliAuth = r.auth_code;
    document.getElementById("biliQr").src = r.img;
    st.textContent = "等待扫码…";
    _biliTimer = setInterval(async () => {
      try {
        const p = await api("/api/bili/qrcode/poll?auth_code=" + _biliAuth);
        const s = p.status;
        if (s === "done") {
          clearInterval(_biliTimer); _biliTimer = null;
          st.textContent = "✅ 登录成功";
          toast("B站登录成功", "ok");
          setTimeout(() => { document.getElementById("biliModal").close(); loadStats(); }, 800);
        } else if (s === "scanned") { st.textContent = "已扫码, 请在APP上确认"; }
        else if (s === "expired") {
          clearInterval(_biliTimer); _biliTimer = null;
          st.textContent = "二维码已过期, 点「重新生成」";
        } else if (s === "error") {
          clearInterval(_biliTimer); _biliTimer = null;
          st.textContent = "登录失败: " + (p.msg || "");
        }
      } catch(e) {}
    }, 2000);
  } catch(e) { st.textContent = "生成失败: " + e.message; }
}
document.getElementById("biliModal").addEventListener("close",
  () => { if (_biliTimer) { clearInterval(_biliTimer); _biliTimer = null; } });
async function doDownload() { try { await api("/api/download","POST"); toast("批量下载已启动","ok"); } catch(e){ toast(e.message, "err"); } }
async function doPublishAll(schedule) {
  if (!confirm(schedule ? "按错峰档位批量定时发布全部 ready 条目？" : "立即批量发布全部 ready 条目？")) return;
  try { await api(`/api/publish-all?schedule=${schedule}`,"POST"); toast(schedule?"错峰发布已启动":"批量发布已启动","ok"); }
  catch(e){ toast(e.message, "err"); }
}

let wasActive = false, _hist = [], _histAt = 0, _prevProg = new Set();
async function pollJobs() {
  try {
    const [{jobs}, {progress}] = await Promise.all(
      [api("/api/jobs"), api("/api/progress")]);
    const running = jobs.filter(j => j.status === "running");
    const recent = jobs.filter(j => j.status !== "running" && (Date.now()/1000 - j.ts) < 120);
    const active = running.length > 0 || Object.keys(progress).length > 0;
    // 单条加工完成(进度键消失)即刷新列表: 多任务并行时不必等全部空闲
    const curIds = new Set(Object.keys(progress).map(Number));
    if ([..._prevProg].some(x => !curIds.has(x))) {
      loadAll();
      if (dwItem && !dwDirty) openDrawer(dwItem.id);
    }
    _prevProg = curIds;
    const box = document.getElementById("jobs"), fab = document.getElementById("jobsfab");
    if (Date.now() - _histAt > 15000) {
      _histAt = Date.now();
      api("/api/job-history?limit=20").then(r => { _hist = r.history || []; }).catch(() => {});
    }
    fab.classList.toggle("hidden", !(active || recent.length || _hist.length));
    document.getElementById("jobsn").textContent = running.length + Object.keys(progress).length || "";
    const histHtml = _hist.length ?
      `<div class="px-3 py-1.5 font-bold text-base-content/40 border-b border-base-300 bg-base-200/60">📋 历史任务</div>` +
      _hist.map(h =>
        `<div class="px-3 py-1 opacity-45 flex items-center gap-1.5"><span class="${h.status==="done"?"text-success":h.status==="interrupted"?"text-warning":"text-error"}" title="${esc(h.status)}">●</span>` +
        `<span>${esc(h.job)}</span><span class="text-base-content/40 truncate flex-1">${esc(h.brief||"")}</span>` +
        `<span class="text-base-content/35 whitespace-nowrap">${new Date(h.t*1000).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"})}</span></div>`).join("") : "";
    if (active || recent.length) {
      setHtml(box, `<div class="px-3 py-2 font-bold text-base-content/60 border-b border-base-300 sticky top-0 bg-base-100">任务中心 · ${running.length + Object.keys(progress).length} 在跑</div>` +
        Object.entries(progress).map(([id, p]) =>
          `<div class="px-3 py-2 border-b border-base-300">⏳ <b>#${id}</b> ${esc(p.stage)}` +
          (p.pct != null ? ` <b class="text-primary">${Math.round(p.pct * 100)}%</b>` : "") +
          ` <span class="text-base-content/45 text-[11px] block mt-0.5">${esc(p.detail || "")}</span></div>`).join("") +
        running.map(j =>
          `<div class="px-3 py-2 border-b border-base-300"><span class="text-info">●</span> ${esc(j.name)}` +
          (j.log || []).slice(-4).map(l => `<div class="text-base-content/45 text-[11px] mt-0.5">${esc(l)}</div>`).join("") + `</div>`).join("") +
        recent.map(j =>
          `<div class="px-3 py-2 opacity-55"><span class="${j.status==="done"?"text-success":"text-error"}">●</span> ${esc(j.name)} — ${esc(j.status)}` +
          (j.result ? `<div class="text-base-content/45 text-[11px] mt-0.5">${esc(JSON.stringify(j.result).slice(0,120))}</div>` : "") + `</div>`).join("") + histHtml);
      document.querySelectorAll("[id^=prog-],[id^=dprog-]").forEach(e => { e.textContent = ""; e.classList.add("hidden"); });
      document.querySelectorAll("[id^=pb-],[id^=dpb-]").forEach(e => e.classList.add("hidden"));
      for (const [id, p] of Object.entries(progress)) {
        for (const [tid, bid] of [[`prog-${id}`,`pb-${id}`],[`dprog-${id}`,`dpb-${id}`]]) {
          const t = document.getElementById(tid), b = document.getElementById(bid);
          if (t) { t.classList.remove("hidden"); t.textContent = `⏳ ${p.stage}${p.pct != null ? " " + Math.round(p.pct * 100) + "%" : ""} ${p.detail || ""}`; }
          if (b && p.pct != null) { b.classList.remove("hidden"); b.value = Math.round(p.pct * 100); }
        }
      }
    } else {
      box.classList.add("hidden");
      if (_hist.length)
        setHtml(box, `<div class="px-3 py-2 font-bold text-base-content/60 border-b border-base-300 sticky top-0 bg-base-100">任务中心 · 空闲</div>` + histHtml);
      if (wasActive) { loadAll(); if (dwItem && !dwDirty) openDrawer(dwItem.id); }
    }
    wasActive = active;
  } catch (e) {}
}
setInterval(pollJobs, 4000);
setInterval(loadStats, 30000);

async function loadAll() { renderNav(); await loadStats(); await loadItems(); }
function renderPlatSub() {
  const names = Object.entries(platsInfo).filter(([,c])=>c.enabled).map(([,c])=>c.name);
  const el = document.getElementById("platSub");
  if (el && names.length) el.textContent = `视频搬运中台 · ${names.join("/")}`;
}
(async () => { tids = await api("/api/tids");
  try { platsInfo = await api("/api/platforms"); platsReady = true; } catch(e) {}
  renderPlatSub();
  await loadAll(); })();
