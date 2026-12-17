/* 内容队列 + 条目详情抽屉 + 新建本地稿件。
   条目动作(下载/发布/重试/跳过…)统一走 itemAct(), 卡片、抽屉、任务中心共用一套语义。 */

/* ═══ 条目展示用的小部件(素材库/片库/任务中心也复用) ═══ */
function isLocal(it) { return it.platform === "local"; }
function isPrivate(it) { return !!it.series_id || it.visibility === "private"; }
function subHeld(it) { return it.sub_hold === 1 && it.status === "downloaded" && !!it.subtitle_path; }
function itemTitle(it) { return it.title || it.orig_title || "未命名"; }
function pubResults(it) { try { return Object.entries(JSON.parse(it.extra_pub || "{}")); } catch (e) { return []; } }
// 封面守卫结论 → 提示文案(""=封面确认设上或未知, 不提示)
function coverNote(r) {
  if (r.cover === false) return "封面未设上" + (r.cover_msg ? `(${r.cover_msg})` : "");
  return r.cover_msg || "";
}
// 各平台投递腿的结果标签: ✓ 成功 / ✗ 失败 / – 未投; 成功但封面没设上标黄
function legTags(it) {
  return pubResults(it).map(([p, r]) => {
    const cv = r.ok === true ? coverNote(r) : "";
    const leak = r.ok === true && r.private === false;          // 私密稿被平台公开收了
    const cls = leak ? "err" : cv ? "warn" : r.ok === true ? "ok" : r.ok === false ? "err" : "";
    const mark = leak ? "⚠" : r.ok === true ? "✓" : r.ok === false ? "✗" : "–";
    const tip = [r.ok === true ? (r.bvid || "投递成功") : (r.msg || (r.ok === false ? "失败" : "未投递")), cv,
                 r.private === true ? "已回读确认仅自己可见" : ""].filter(Boolean).join(" · ");
    return `<span class="tag ${cls}" title="${esc(tip)}">${mark} ${esc(r.name || p)}${leak ? " 当前公开" : r.private ? " · 私密" : ""}${cv ? " · 封面" : ""}</span>`;
  }).join("");
}
function statsLine(it) {
  const s = it.stats || {};
  if (s.view == null) return "";
  return `<div class="small faint num" title="B站数据 · ${s.t ? fmtTime(s.t) : ""} 更新">▶ ${fmtNum(s.view)} · 赞 ${fmtNum(s.like)} · 藏 ${fmtNum(s.favorite)} · 评 ${fmtNum(s.reply)}</div>`;
}
function subTag(it) {
  const f = it.file_path || "";
  if (subHeld(it)) return `<span class="tag warn" title="译文已出, 等你核对后再烧录">待校对字幕</span>`;
  if (f.includes("video_dub")) return `<span class="tag vio">中文配音</span>`;
  if (f.includes("_sub")) return `<span class="tag ok">烧录中字</span>`;
  if (it.subtitle_path) return `<span class="tag warn">外挂字幕</span>`;
  if (it.status === "ready") return `<span class="tag">无字幕</span>`;
  return "";
}
function itemTags(it) {
  return lineTag(it.line) +
    (isLocal(it) && !it.series_id ? `<span class="tag info" title="本地导入, 按原创线处理">原创</span>` : "") +
    (isPrivate(it) ? `<span class="tag vio" title="上传时仅自己可见">私密</span>` : "") + subTag(it) +
    (it.dub_policy === "on" ? `<span class="tag vio" title="该条已指定强制配音">配音</span>` :
     it.dub_policy === "off" ? `<span class="tag" title="该条已指定不配音">不配音</span>` : "") +
    legTags(it) + (it.dtime ? `<span class="tag vio">定时 ${fmtTime(it.dtime)}</span>` : "");
}
// 已发布条目按策略删了本地文件, 封面 URL 会 404: 换成占位而不是裂图
function imgFail(el) { el.outerHTML = `<div class="ph">${ic("image", "lg")}<span>封面文件已清理</span></div>`; }
function coverHtml(it) {
  return it.cover_path_url ? `<img src="${esc(it.cover_path_url)}" id="cimg-${it.id}" loading="lazy" alt="" onerror="imgFail(this)">`
    : `<div class="ph">${ic("image", "lg")}<span>无封面</span></div>`;
}
// 一条稿件此刻最该做的那件事: [动作, 按钮文字, 图标]
function primaryAct(it) {
  if (J.progress[it.id]) return null;
  if (subHeld(it)) return ["review", "校对字幕", "check"];
  const proc = isLocal(it) ? "process" : "download";
  return {new: [proc, isLocal(it) ? "开始处理" : "下载", "download"], downloaded: [proc, "续处理", "play"],
          ready: ["publish", "发布", "send"], failed: ["retry", "重试", "refresh"], skipped: ["unskip", "恢复", "refresh"]}[it.status] || null;
}

/* ═══ 队列视图 ═══ */
const QTABS = [["new", "待下载"], ["ready", "待发布"], ["published", "已发布"], ["failed", "失败"], ["skipped", "已跳过"]];
const QSTATUS = {new: "new,downloaded"};       // 「待下载」页同时含处理到一半的条目
const ORIGINS = [["", "全部来源"], ["feed", "订阅搬运"], ["local", "本地原创"]];
let qTab = "ready", qLine = "", qOrigin = "", qQ = "", qItems = [], qTotal = 0, qSel = new Set(), qMode = "grid", _qSeq = 0, _qTimer = null;
try { qMode = localStorage.getItem("vh-qmode") || "grid"; } catch (e) {}
function tabCount(k) { return (QSTATUS[k] || k).split(",").reduce((a, s) => a + (counts[s] || 0), 0); }

VIEWS.queue = {
  title: "内容队列", icon: "layers",
  normArg(arg) { if (QTABS.some(t => t[0] === arg)) qTab = arg; return qTab; },
  badge: () => counts.failed ? {n: counts.failed, cls: "err"} : null,
  itemIds: () => qItems.map(x => x.id),
  render() {
    qSel = new Set();
    $("view").innerHTML = `<div class="sticky-bar">
        <div class="toolbar"><div class="seg" id="qTabs"></div><div class="grow"></div>
          <div class="search" style="width:260px">${ic("search")}<input id="qSearch" class="input" placeholder="搜索标题 / UP主 / BV号（全库）" oninput="onQSearch()"></div>
          <select id="qOrigin" class="select" style="width:118px" onchange="qSetOrigin(this.value)">${ORIGINS.map(([v, n]) => `<option value="${v}" ${v === qOrigin ? "selected" : ""}>${n}</option>`).join("")}</select>
          <div class="seg" id="qModes"></div></div>
        <div class="toolbar"><div class="chips grow" id="qLines"></div>
          <span id="qCount" class="faint small"></span><span id="qScope" class="row"></span></div>
      </div><div id="qList"></div><div id="qBulk"></div>`;
    $("qSearch").value = qQ;
    drawQueueBar(); loadQueue().catch(e => toast(e.message, "err"));
  },
  refresh: () => loadQueue(),
  onStats: () => drawQueueBar(),
};
function drawQueueBar() {
  if (view !== "queue") return;
  setCrumb(QTABS.find(t => t[0] === qTab)[1]);
  setHtml($("qTabs"), QTABS.map(([k, n]) =>
    `<a class="${k === qTab ? "on" : ""}" onclick="go('queue','${k}')">${n}<span class="n">${tabCount(k) || ""}</span></a>`).join(""));
  setHtml($("qModes"), [["grid", "卡片"], ["list", "列表"]].map(([m, t]) =>
    `<a class="${m === qMode ? "on" : ""}" title="${t}视图" onclick="qSetMode('${m}')">${ic(m)}</a>`).join(""));
  const ls = [...linesSeen].sort();
  setHtml($("qLines"), ls.length ? [["", "全部内容线"], ...ls.map(l => [l, lineLabel(l)])].map(([v, n]) =>
    `<a class="chip ${v === qLine ? "on" : ""}" onclick="qSetLine('${esc(v)}')">${esc(n)}</a>`).join("") : "");
}
function qSetLine(v) { qLine = v; qSel = new Set(); drawQueueBar(); loadQueue(); }
function qSetOrigin(v) { qOrigin = v; qSel = new Set(); loadQueue(); }
function qSetMode(m) { qMode = m; try { localStorage.setItem("vh-qmode", m); } catch (e) {} drawQueueBar(); drawQueue(); }
function qQuery() { const el = $("qSearch"); return ((el && el.value) || "").trim(); }
// 搜索走后端全库查询; 输入防抖
function onQSearch() { qQ = qQuery(); clearTimeout(_qTimer); _qTimer = setTimeout(() => loadQueue(), 250); }
function queueSearch(q) { qQ = q; go("queue", qTab); if ($("qSearch")) { $("qSearch").value = q; loadQueue(); } }

async function loadQueue(append) {
  if (view !== "queue") return;
  const seq = ++_qSeq, q = qQuery();
  const {items, total} = await api(`/api/items?status=${QSTATUS[qTab] || qTab}&limit=100&offset=${append ? qItems.length : 0}` +
    (qLine ? "&line=" + encodeURIComponent(qLine) : "") + (q ? "&q=" + encodeURIComponent(q) : "") + (qOrigin ? "&origin=" + qOrigin : ""));
  if (seq !== _qSeq) return;                // 慢请求晚到: 丢弃, 不覆盖更新的结果
  qItems = append ? qItems.concat(items) : items;
  qTotal = total ?? qItems.length;
  const before = linesSeen.size;
  items.forEach(i => i.line && linesSeen.add(i.line));
  if (linesSeen.size !== before) drawQueueBar();
  drawQueue();
}
function itemCard(it) {
  const pa = primaryAct(it);
  return `<div class="vcard ${qSel.has(it.id) ? "sel" : ""}" id="card-${it.id}" onclick="openItem(${it.id})">
    <div class="cover">${coverHtml(it)}
      ${it.status === "downloaded" ? `<span class="st"><i class="dot live"></i>处理中</span>` : ""}
      ${it.status !== "published" ? `<label class="pick" onclick="event.stopPropagation()" title="勾选后可批量操作"><input type="checkbox" ${qSel.has(it.id) ? "checked" : ""} onchange="qPick(${it.id},this.checked)"></label>` : ""}
      <span class="dur">${fmtDur(it.duration)}</span></div>
    <div class="bd"><div class="ti clamp2">${esc(itemTitle(it))}</div>
      <div class="small faint truncate">${esc(it.uploader || (isLocal(it) ? "本地原创" : "未知来源"))}${it.bvid ? ` · ${esc(it.bvid)}` : ""}</div>
      <div class="tags">${itemTags(it)}</div>${statsLine(it)}
      ${it.fail_reason && it.status !== "published" ? `<div class="small c-err clamp2" title="${esc(it.fail_reason)}">${esc(it.fail_reason)}</div>` : ""}
      <div class="prog hidden" id="prog-${it.id}"></div>
      ${pa ? `<div class="qa" onclick="event.stopPropagation()"><button class="btn sm" onclick="itemAct(${it.id},'${pa[0]}',this)">${ic(pa[2], "sm")}${pa[1]}</button></div>` : ""}</div></div>`;
}
function itemRow(it) {
  const pa = primaryAct(it);
  return `<div class="vrow ${qSel.has(it.id) ? "sel" : ""}" id="card-${it.id}" onclick="openItem(${it.id})">
    ${it.status !== "published" ? `<label class="pick" onclick="event.stopPropagation()"><input type="checkbox" ${qSel.has(it.id) ? "checked" : ""} onchange="qPick(${it.id},this.checked)"></label>` : "<span></span>"}
    ${it.cover_path_url ? `<img class="mini" src="${esc(it.cover_path_url)}" loading="lazy" alt="" onerror="this.style.visibility='hidden'">` : `<div class="mini"></div>`}
    <div class="grow"><div class="b truncate">${esc(itemTitle(it))}</div>
      <div class="small faint truncate">#${it.id} · ${esc(it.uploader || (isLocal(it) ? "本地原创" : "未知来源"))} · ${fmtDur(it.duration)}${it.fail_reason && it.status !== "published" ? ` · <span class="c-err">${esc(it.fail_reason)}</span>` : ""}</div>
      <div class="prog hidden" id="prog-${it.id}"></div></div>
    <div class="tags end" style="max-width:420px">${itemTags(it)}</div>
    <div onclick="event.stopPropagation()">${pa ? `<button class="btn sm" onclick="itemAct(${it.id},'${pa[0]}',this)">${pa[1]}</button>` : ""}</div></div>`;
}
function drawQueue() {
  const el = $("qList"); if (!el) return;
  const q = qQuery(), wrap = $("view"), sy = wrap.scrollTop;
  $("qCount").textContent = qTotal > qItems.length ? `已加载 ${qItems.length} / 共 ${qTotal} 条` : `${qItems.length} 条`;
  drawBulk();
  if (!qItems.length) {
    el.innerHTML = `<div class="empty">${ic("inbox")}<span>${q ? "没有匹配的条目" : qOrigin === "local" ? "还没有本地稿件" : "这里暂时是空的"}</span>
      ${qOrigin === "local" && !q ? `<button class="btn primary" onclick="openImport()">新建本地稿件</button>` : ""}</div>`;
    return;
  }
  el.innerHTML = `<div class="${qMode === "list" ? "vlist" : "vgrid"}">${qItems.map(qMode === "list" ? itemRow : itemCard).join("")}</div>` +
    (qItems.length < qTotal ? `<div class="row" style="justify-content:center;padding:0 0 90px"><button class="btn" onclick="loadQueue(true)">加载更多（${qItems.length}/${qTotal}）</button></div>` : "");
  wrap.scrollTop = sy;
  drawProgress();
}

/* 批量: 勾选范围(显式 ids) 与 筛选范围(当前页签+内容线+来源+搜索词命中的全部) */
function qPick(id, on) {
  on ? qSel.add(id) : qSel.delete(id);
  const c = $("card-" + id); if (c) c.classList.toggle("sel", on);
  drawBulk();
}
function qPickAll() { qItems.filter(it => it.status !== "published").forEach(it => qSel.add(it.id)); drawQueue(); }
function qClear() { qSel = new Set(); drawQueue(); }
function drawBulk() {
  const ALL = {failed: ["retry", "全部重试"], skipped: ["unskip", "全部恢复"]}[qTab];
  const SEL = {failed: [["retry", "重试"], ["skip", "跳过"]], skipped: [["unskip", "恢复"]], new: [["skip", "跳过"]], ready: [["skip", "跳过"]]}[qTab] || [];
  setHtml($("qScope"), ALL && qTotal && !qSel.size ? `<button class="btn sm" onclick="bulkScope('${ALL[0]}','${ALL[1]}')"
    title="作用于当前筛选命中的全部 ${qTotal} 条">${ALL[1]}（${qTotal}）</button>` : "");
  const RUN = {new: ["download", "下载加工"], ready: ["publish", "发布"]}[qTab];      // 只对点名的这几条起一个任务
  setHtml($("qBulk"), qSel.size ? `<div class="bulkbar"><span>已选 ${qSel.size} 条</span>` +
    (RUN ? `<button class="btn sm" onclick="bulkRun('${RUN[0]}','${RUN[1]}')">${RUN[1]}</button>` : "") +
    SEL.map(([a, l]) => `<button class="btn sm ${a === "skip" ? "danger" : ""}" onclick="bulkSel('${a}','${l}')">${l}</button>`).join("") +
    `<button class="btn sm" onclick="qPickAll()">全选已加载</button><button class="btn sm" onclick="qClear()">取消</button></div>` : "");
}
async function bulkSel(action, label) {
  const ids = [...qSel];
  if (!ids.length) return;
  if (!await ask({title: `${label}已勾选的 ${ids.length} 条？`, body: action === "skip" ? "跳过会删除本地文件，保留去重记录（可在「已跳过」里恢复后重新下载）。" : "",
                  ok: label, danger: action === "skip"})) return;
  await act(null, async () => {
    const r = await api("/api/items/bulk", "POST", {action, ids});
    toast(`${label}: ${r.done} 条${r.skipped ? `，${r.skipped} 条处理中已略过` : ""}`, "ok");
    qSel = new Set(); await loadStats(); await loadQueue();
  });
}
async function bulkRun(action, label) {
  const ids = [...qSel];
  if (!ids.length) return;
  if (!await ask({title: `${label}已勾选的 ${ids.length} 条？`, ok: label,
    body: action === "publish" ? "逐条按各自勾选的平台投递（受每日投稿限额约束）。可在任务中心随时终止或跳过某一条。" : "只处理这几条，不占每日批量下载额度。可在任务中心随时终止或跳过某一条。"})) return;
  await act(null, async () => {
    const r = await api("/api/items/run", "POST", {action, ids});
    toast(`已开始${label} ${r.count} 条${r.skipped ? `，${r.skipped} 条状态不符已略过` : ""}`, "ok");
    qSel = new Set(); drawQueue(); await pollJobs();
  });
}
async function bulkScope(action, label) {
  const q = qQuery();
  const scope = [qOrigin ? ORIGINS.find(o => o[0] === qOrigin)[1] : "", qLine ? `「${lineLabel(qLine)}」线` : "", q ? `搜索"${q}"` : ""].filter(Boolean).join(" + ");
  if (!await ask({title: `${label} ${qTotal} 条？`, body: scope ? `范围：${scope}` : "范围：当前页签下的全部条目", ok: label})) return;
  await act(null, async () => {
    const r = await api("/api/items/bulk", "POST", {action, filter: {line: qLine || undefined, q: q || undefined, origin: qOrigin || undefined}});
    toast(`${label}: ${r.done} 条${r.skipped ? `，${r.skipped} 条处理中已略过` : ""}`, "ok");
    await loadStats(); await loadQueue();
  });
}

/* ═══ 条目动作(全站共用) ═══ */
async function itemAct(id, action, btn) {
  if (action === "review") return openItem(id);
  if (action === "publish" && !await ask({title: `发布 #${id}？`, body: "将按该稿件已勾选的平台投递（已成功的平台自动跳过）。", ok: "发布"})) return;
  if (action === "skip" && !await ask({title: `跳过 #${id}？`, body: "会删除本地文件，保留去重记录；之后可在「已跳过」里恢复。", ok: "跳过", danger: true})) return;
  if (action === "clean" && !await ask({title: `清理 #${id} 的本地文件？`, body: "删除本地视频 / 封面 / 字幕，不可恢复，之后无法再补投。", ok: "清理文件", danger: true})) return;
  const CALL = {download: ["download", "POST", "已加入下载任务"], process: ["process", "POST", "已开始处理"], publish: ["publish", "POST", "投稿任务已提交"],
                force: ["publish?force=1", "POST", "已强制提交投稿"], retry: ["retry", "POST", "已回到队列"], unskip: ["unskip", "POST", "已恢复到待下载"],
                skip: ["skip", "POST", "已跳过"], clean: ["files", "DELETE", "文件已清理"]}[action];
  if (!CALL) return;
  return act(btn, async () => {
    const r = await api(`/api/items/${id}/${CALL[0]}`, CALL[1]);
    toast(CALL[2], "ok");
    if (["skip", "unskip", "retry", "clean"].includes(action)) { if (dwItem?.id === id) closeDrawer(); await loadStats(); await VIEWS[view].refresh?.(true); }
    else await pollJobs();
    return r || true;
  });
}

/* ═══ 详情抽屉 ═══ */
let dwItem = null, dwDirty = false, dwSel = null, dwDt0 = "", dwTab = "main", dwPmeta = {}, dwPmetaCur = "";
const DW_TABS = [["main", "稿件"], ["cover", "封面"], ["pmeta", "分平台文案"], ["log", "记录"]];
async function openItem(id, tab) {
  if (dwItem && dwItem.id !== id && dwDirty && !await ask({title: "有未保存的修改", body: "切换后这些修改会丢失。", ok: "放弃修改", danger: true})) return;
  await ensurePlats();          // 平台表未就绪时先拉, 防止勾选框缺平台导致保存误删
  let it;
  try { it = await api(`/api/items/${id}`); } catch (e) { toast(e.message, "err"); closeDrawer(); return; }
  if (tab) dwTab = tab; else if (!dwItem || dwItem.id !== id) dwTab = "main";
  dwItem = it;
  drawDrawer(it);
}
function drawerSoftRefresh() { if (dwItem && !dwDirty) openItem(dwItem.id, dwTab); }
function closeDrawer() {
  const dw = $("drawer"); if (dw) dw.classList.remove("open");
  const sc = $("scrim"); if (sc) sc.classList.remove("open");
  dwItem = null; dwDirty = false; dwSel = null;
}
function dwNav(d) {
  if (!dwItem) return;
  const ids = VIEWS[view].itemIds?.() || [], n = ids[ids.indexOf(dwItem.id) + d];
  if (n) openItem(n);
}
function dwSetTab(t) {
  dwTab = t;
  for (const [k] of DW_TABS) { $("dwp-" + k)?.classList.toggle("hidden", k !== t); $("dwt-" + k)?.classList.toggle("on", k === t); }
  if (t === "log" && dwItem) loadAttempts(dwItem.id);
}
function markDirty(on) { dwDirty = on; $("dwDirty")?.classList.toggle("hidden", !on); }

function drawDrawer(it) {
  const editable = it.status !== "published", priv = isPrivate(it);
  let sel = null;
  try { sel = it.pub_platforms ? new Set(JSON.parse(it.pub_platforms)) : null; } catch (e) {}
  dwSel = sel; dwDt0 = toLocalInput(it.dtime);
  dwPmeta = it.platform_meta_parsed || {}; dwPmetaCur = "";
  const ids = VIEWS[view].itemIds?.() || [], idx = ids.indexOf(it.id);
  const job = jobOfItem(it.id), biliOn = !sel || sel.has("bilibili");
  const head = `<div class="dw-h">${stTag(it.status)}<b>#${it.id}</b>
      ${priv ? `<span class="tag vio" title="上传时一律仅自己可见">仅自己可见</span>` : ""}
      <span class="tag warn hidden" id="dwDirty">未保存</span><div class="grow"></div>
      <button class="btn ghost icon sm" title="上一条" ${idx <= 0 ? "disabled" : ""} onclick="dwNav(-1)">${ic("left")}</button>
      <button class="btn ghost icon sm" title="下一条" ${idx < 0 || idx >= ids.length - 1 ? "disabled" : ""} onclick="dwNav(1)">${ic("right")}</button>
      <button class="btn ghost icon sm" title="关闭 (Esc)" onclick="closeDrawer()">${ic("x")}</button></div>
    <div class="tabs dw-tabs">${DW_TABS.filter(([k]) => editable || k === "main" || k === "log" || (k === "cover" && (it.file_path || it.cover_path)))
      .map(([k, n]) => `<a id="dwt-${k}" class="${k === dwTab ? "on" : ""}" onclick="dwSetTab('${k}')">${n}</a>`).join("")}</div>`;

  const media = `<div class="player cover" onclick="openLb('${esc(it.file_path_url || "")}')" style="cursor:${it.file_path_url ? "pointer" : "default"}">
      ${it.cover_path_url ? `<img src="${esc(it.cover_path_url)}" id="dwCover" alt="" onerror="imgFail(this)">` : `<div class="ph">${ic("image", "lg")}<span>${it.file_path_url ? "无封面 · 点击预览视频" : "无封面"}</span></div>`}
      ${it.file_path_url ? `<div class="play"><span>${ic("play", "lg")}</span></div>` : ""}</div>`;
  const src = `<div class="col gap-s">
      ${isLocal(it) || !it.source_url ? `<div class="b break">${esc(it.orig_title || "")}</div>`
        : `<a href="${esc(it.source_url)}" target="_blank" rel="noopener" class="link break">${esc(it.orig_title || it.source_url)}</a>`}
      <div class="small faint">${esc(it.uploader || (isLocal(it) ? "本地原创" : "未知来源"))} · ${fmtDur(it.duration)}${it.source_name ? " · " + esc(it.source_name) : ""}
        ${it.bvid ? ` · <a href="https://www.bilibili.com/video/${esc(it.bvid)}" target="_blank" rel="noopener" class="link">${esc(it.bvid)}</a>` : ""}</div>
      <div class="tags">${itemTags(it)}</div>${statsLine(it)}</div>`;
  const fail = it.fail_reason ? `<div class="alert ${/撞稿|相似|待校对/.test(it.fail_reason) ? "warn" : ""}">${esc(it.fail_reason)}</div>` : "";
  const live = `<div class="sec ${job || J.progress[it.id] ? "" : "hidden"}" id="dwLive"><div class="sh"><i class="dot live"></i>正在处理<div class="grow"></div>
      ${job ? `<button class="btn sm" onclick="closeDrawer();go('jobs','${job.id}')">查看任务</button>
               <button class="btn sm danger" onclick="jobCancel('${job.id}')">${ic("stop", "sm")}终止</button>` : ""}</div>
      <div class="prog" id="dprog-${it.id}"></div></div>`;
  const sub = subHeld(it) ? `<div class="sec" id="subBox"><div class="sh">校对字幕 <small>只改文字, 不动序号和时间轴; 确认后开始烧录, 烧完不能再改</small></div>
      <div id="subEditor"><button class="btn" onclick="subLoad(${it.id},this)">${ic("check")}打开译文</button></div></div>` : "";

  const form = !editable ? `<div class="sec">
      <div class="field"><span class="lab">标题</span><div class="b" style="font-size:14px">${esc(itemTitle(it))}</div></div>
      <div class="field"><span class="lab">简介</span><div class="muted pre">${esc(it.description || "—")}</div></div>
      <div class="field"><span class="lab">标签</span><div class="tags">${(it.tags || []).map(t => `<span class="tag">${esc(t)}</span>`).join("") || "—"}
        ${it.bvid ? `<span class="tag info">${it.copyright === 1 ? "自制" : "转载"}</span>` : ""}</div></div></div>` : `
    <label class="field"><span class="lab">标题 <small id="fTitleN">${itemTitle(it).length}/80</small></span>
      <input id="fTitle" maxlength="80" class="input b" value="${esc(it.title || it.orig_title || "")}" oninput="titleCount(this)"></label>
    <label class="field"><span class="lab">简介</span><textarea id="fDesc" rows="5" class="textarea">${esc(it.description || "")}</textarea></label>
    <label class="field"><span class="lab">标签 <small>逗号分隔, 最多 12 个</small></span><input id="fTags" class="input" value="${esc((it.tags || []).join(", "))}"></label>
    <div class="sec"><div class="sh">发布到 <small>${priv ? "仅自己可见: 不支持私密的平台不可选" : "至少勾一个"}</small></div>
      <div class="plat-pick">${enabledPlats().map(([p, c]) => priv && !c.private
        ? `<label class="check faint" title="该平台不支持仅自己可见, 不会投递"><input type="checkbox" disabled>${esc(c.icon || "")} ${esc(c.name)}</label>`
        : `<label class="check" title="${c.logged_in === false ? "该平台未登录, 投递会失败" : ""}">
            <input type="checkbox" class="f-plat" data-pl="${esc(p)}" ${(!sel || sel.has(p)) ? "checked" : ""} ${p === "bilibili" ? 'onchange="toggleBiliOpts(this.checked)"' : ""}>${esc(c.icon || "")} ${esc(c.name)}${c.logged_in === false ? ' <span class="tag warn">未登录</span>' : ""}</label>`).join("")}</div>
      <label class="field"><span class="lab">定时发布 <small>留空 = 立即; 需在 4 小时之后</small></span>
        <div class="row"><input type="datetime-local" id="fDtime" class="input" value="${dwDt0}" title="B站定时投稿; 支持定时的平台同步预约">
          <button class="btn sm" type="button" onclick="clearDtime()">清空</button></div></label></div>
    <div class="sec" id="biliBox" style="opacity:${biliOn ? 1 : .45};pointer-events:${biliOn ? "auto" : "none"}">
      <div class="sh">B站选项 <small>分区 / 版权 / 活动仅投 B站时生效</small></div>
      <div class="g2">
        <label class="field"><span class="lab">分区</span><select id="fTid" class="select">${Object.entries(tids).map(([v, n]) =>
          `<option value="${v}" ${+v === it.tid ? "selected" : ""}>${esc(n)} (${v})</option>`).join("")}</select></label>
        <label class="field"><span class="lab">版权</span><select id="fCopy" class="select" title="自制可参加活动; 转载需来源且不能参加活动">
          <option value="1" ${it.copyright === 1 ? "selected" : ""}>自制</option><option value="2" ${it.copyright !== 1 ? "selected" : ""}>转载</option></select></label></div>
      <label class="field"><span class="lab">活动 ID <small>留空 = 自动匹配; 仅自制稿生效</small></span>
        <input id="fMission" list="missionlist" class="input" value="${it.mission_id || ""}" placeholder="输入或选择活动" onfocus="loadMissions()"></label></div>
    <div class="sec"><div class="sh">处理策略 <small>仅未处理的稿件生效; 已带字幕/配音的改这里不重跑</small></div>
      <div class="g2">
        <label class="field"><span class="lab">字幕</span><select id="fSub" class="select">${[["", "跟随内容线"], ["always", "强制转写烧录"], ["auto", "有语音才加"], ["subs_only", "只译官方字幕"], ["never", "不加字幕"]]
          .map(([v, n]) => `<option value="${v}" ${(it.sub_policy || "") === v ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        <label class="field"><span class="lab">配音</span><select id="fDub" class="select">${[["", "跟随内容线"], ["on", "强制配音"], ["off", "不配音"]]
          .map(([v, n]) => `<option value="${v}" ${(it.dub_policy || "") === v ? "selected" : ""}>${n}</option>`).join("")}</select></label></div></div>`;

  const pmeta = !editable ? "" : `<div class="hint">给某个平台单独写一版文案。留空的字段沿用「稿件」页的通用版本；保存时整组一起写入。</div>
    <label class="field"><span class="lab">平台</span><select id="pmPlat" class="select" onchange="pmetaFill()">
      ${enabledPlats().map(([p, c]) => `<option value="${esc(p)}">${esc(c.icon || "")} ${esc(c.name)}</option>`).join("")}</select></label>
    <label class="field"><span class="lab">该平台标题</span><input id="pmTitle" class="input" maxlength="90" placeholder="空 = 通用标题"></label>
    <label class="field"><span class="lab">该平台简介</span><textarea id="pmDesc" class="textarea" rows="4" placeholder="空 = 通用简介"></textarea></label>
    <label class="field"><span class="lab">该平台标签</span><input id="pmTags" class="input" placeholder="逗号分隔, 空 = 通用标签"></label>
    <div class="g2">
      <label class="field"><span class="lab">封面 <small>auto = 平台推荐帧</small></span><input id="pmCover" class="input" placeholder="auto 或图片路径"></label>
      <label class="field"><span class="lab">定时覆盖</span><input id="pmDtime" type="datetime-local" class="input"></label></div>
    <div class="row"><button class="btn sm" type="button" onclick="pmetaCopyBase()">${ic("copy", "sm")}复制通用文案到这里</button></div>`;

  const media_ = it.media || {}, qa = it.qa || {};
  const logPane = `${pubResults(it).length ? `<div class="sec"><div class="sh">各平台投递结果</div><div class="tags">${legTags(it)}</div></div>` : ""}
    <div class="sec"><div class="sh">历次投递记录</div><div id="dwAtt" class="faint small">加载中…</div></div>
    <div class="sec"><div class="sh">资产信息</div><div class="kv">
      <div><span>入库</span><b>${it.created_at ? fmtTime(it.created_at) : "—"}</b></div>
      ${it.published_at ? `<div><span>发布</span><b>${fmtTime(it.published_at)}</b></div>` : ""}
      <div><span>画面</span><b>${media_.width ? `${media_.width}×${media_.height}` : "—"}</b></div>
      <div><span>质检</span><b>${qa.ok === true ? "通过" : qa.ok === false ? `<span class="c-err" title="${esc((qa.problems || []).join(" / "))}">异常: ${esc((qa.problems || []).join(" / ").slice(0, 60))}</span>` : "未检测"}</b></div>
      <div><span>本地文件</span><b class="truncate mono" title="${esc(it.file_path || "")}">${it.file_path ? esc(it.file_path.split("/").slice(-2).join("/")) : "无"}</b></div></div></div>`;

  // 底栏: 按状态给动作, 主动作在最右
  const B = (cls, on, label, tip) => `<button class="btn block ${cls}" onclick="${on}" ${tip ? `title="${tip}"` : ""}>${label}</button>`;
  let foot = "";
  if (editable && it.status !== "skipped") foot += B("danger", `itemAct(${it.id},'skip',this)`, "跳过");
  if (editable) foot += (it.series_id
    ? B("", `regenItem(${it.id},this)`, ic("refresh") + "复位标题", "按「剧名 + 集号」模板复位标题/简介/标签")
    : B("", `regenItem(${it.id},this)`, ic("spark") + "重生成", "LLM 重新生成标题/简介/标签")) + B("", `saveItem(${it.id},this).catch(()=>{})`, ic("save") + "保存");
  if (it.status === "new" || it.status === "downloaded") foot += B("primary", `itemAct(${it.id},'${isLocal(it) ? "process" : "download"}',this)`,
    it.status === "downloaded" ? "续处理" : isLocal(it) ? "开始处理" : "下载");
  if (it.status === "ready") foot += B("primary", `publishItem(${it.id},false,this)`, ic("send") + "发布");
  if (it.status === "published") {
    const done = {bilibili: !!it.bvid}; for (const [p, r] of pubResults(it)) if (r.ok === true) done[p] = true;
    const req = [...(sel || enabledPlats().map(([p]) => p))].filter(p => !priv || plats[p]?.private);
    if (req.some(p => !done[p])) foot += B("primary", `publishItem(${it.id},false,this)`, "补投未成功平台", "已成功平台自动跳过");
    else if (it.file_path) foot += B("", `itemAct(${it.id},'clean',this)`, ic("trash") + "清理本地文件", "全部平台已投递, 删除本地视频/封面/字幕");
  }
  if (it.status === "failed") {
    if (/撞稿/.test(it.fail_reason || "")) foot += B("", `publishItem(${it.id},true,this)`, "强制发布", "跳过撞稿预检");
    foot += B("primary", `itemAct(${it.id},'retry',this)`, ic("refresh") + "重试");
  }
  if (it.status === "skipped") foot += B("primary", `itemAct(${it.id},'unskip',this)`, "恢复");

  const pane = (k, html) => `<div id="dwp-${k}" class="col ${k === dwTab ? "" : "hidden"}">${html}</div>`;
  const dw = $("drawer");
  dw.innerHTML = head + `<div class="dw-b">${pane("main", media + src + fail + live + sub + form)}${pane("cover", coverPane(it))}${pane("pmeta", pmeta)}${pane("log", logPane)}</div>` +
    (foot ? `<div class="dw-f">${foot}</div>` : "");
  dw.classList.add("open"); $("scrim").classList.add("open");
  markDirty(false);
  // 抽屉内任何输入都标脏: 任务结束时的自动刷新不得覆盖未保存编辑(封面/字幕区即时生效, 不算)
  dw.oninput = dw.onchange = e => { if (!e.target.closest?.("#dwp-cover,#subBox")) markDirty(true); };
  pmetaFill(true);
  drawProgress();
  if (dwTab === "log") loadAttempts(it.id);
}
function titleCount(el) { $("fTitleN").textContent = el.value.length + "/80"; }
function clearDtime() { $("fDtime").value = ""; markDirty(true); }
function toggleBiliOpts(on) { const box = $("biliBox"); if (box) { box.style.opacity = on ? 1 : .45; box.style.pointerEvents = on ? "auto" : "none"; } }

/* 分平台文案: 切平台前把当前输入收回 dwPmeta */
function pmetaRead(pid) {
  if (!pid || !$("pmTitle")) return;
  const row = {}, t = $("pmTitle").value.trim(), d = $("pmDesc").value.trim(), g = $("pmTags").value.trim(), c = $("pmCover").value.trim(), dt = $("pmDtime").value;
  if (t) row.title = t; if (d) row.desc = d; if (g) row.tags = splitList(g); if (c) row.cover = c;
  if (dt) row.dtime = Math.floor(new Date(dt).getTime() / 1000);
  if (Object.keys(row).length) dwPmeta[pid] = row; else delete dwPmeta[pid];
}
function pmetaFill(first) {
  if (!$("pmPlat")) return;
  if (!first) pmetaRead(dwPmetaCur);
  dwPmetaCur = $("pmPlat").value;
  const m = dwPmeta[dwPmetaCur] || {};
  $("pmTitle").value = m.title || ""; $("pmDesc").value = m.desc || ""; $("pmTags").value = (m.tags || []).join(", ");
  $("pmCover").value = m.cover || ""; $("pmDtime").value = toLocalInput(m.dtime || 0);
}
function pmetaCopyBase() {
  if (!$("pmTitle")) return;
  $("pmTitle").value = $("fTitle").value; $("pmDesc").value = $("fDesc").value; $("pmTags").value = $("fTags").value;
  markDirty(true);
}
async function loadAttempts(id) {
  try {
    const {attempts} = await api(`/api/items/${id}/attempts`);
    setHtml($("dwAtt"), attempts.length ? attempts.map(a =>
      `<div class="att"><span class="w">${fmtTime(a.ts)}</span>
        <span class="tag ${a.ok === 1 ? "ok" : a.ok === 0 ? "err" : ""}">${a.ok === 1 ? "✓" : a.ok === 0 ? "✗" : "–"} ${esc(platName(a.platform))}</span>
        <span class="muted grow break">${esc(a.msg || "")}${a.cover === 0 ? " · 封面未设上" : ""}</span></div>`).join("") : "还没有投递过");
  } catch (e) { toast(e.message, "err"); }
}

/* 封面: 横/竖版预览 + 压字 / AI 写 / 换帧 / 去字 / 上传; 改完横竖版一起重出, 即时生效 */
function coverPane(it) {
  if (!it.file_path && !it.cover_path) return "";     // 文件已清理的条目没法改
  const b = (mode, label, tip, icon) => `<button class="btn sm" title="${tip}" onclick="setCover(${it.id},'${mode}',this)">${ic(icon, "sm")}${label}</button>`;
  const ct = it.cover_text || {};            // 已压在图上的钩子字回显, 便于微调而不是重敲
  return `<div class="cover-pair">
      <div class="cover" style="border-radius:var(--r)">${it.cover_path_url ? `<img src="${esc(it.cover_path_url)}" id="dwLand" alt="横版封面">` : `<div class="ph">${ic("image", "lg")}<span>无横版</span></div>`}</div>
      ${it.cover_portrait_path_url ? `<img src="${esc(it.cover_portrait_path_url)}" id="dwPortrait" class="pt" alt="竖版封面" title="3:4 竖版封面(快手/抖音/视频号竖封位) · 点击看大图" onclick="window.open(this.src,'_blank')">`
        : `<div id="dwPortraitNone" class="pt">无竖版</div>`}</div>
    <div class="sec"><div class="sh">钩子字 <small>压在封面上的大字, 主标题 ≤8 字最佳</small></div>
      <div class="g2"><input id="cvMain" maxlength="10" class="input" placeholder="主标题" value="${esc(ct.main || "")}">
        <input id="cvSub" maxlength="16" class="input" placeholder="副标题（可空）" value="${esc(ct.sub || "")}"></div>
      <div class="row wrap">${b("text", "压字", "用上面两行文字重压钩子字", "check")}${b("llm", "AI 写", "LLM 重写钩子字并压上", "spark")}${b("plain", "去字", "恢复无字封面", "x")}</div></div>
    <div class="sec"><div class="sh">底图</div><div class="row wrap">${b("frame", "换一帧", "从视频里重新抽一帧当底图", "refresh")}
      <label class="btn sm" title="上传自己的封面图(宽≥480px), 原样使用不压字">${ic("image", "sm")}上传图片
        <input type="file" accept="image/*" class="hidden" onchange="setCover(${it.id},'upload',this.parentElement,this.files[0]); this.value=''"></label></div></div>`;
}
async function setCover(id, mode, btn, file) {
  const qs = new URLSearchParams({mode});
  if (mode === "text") {
    if (!$("cvMain").value.trim()) { toast("先填主标题", "err"); return; }
    qs.set("main", $("cvMain").value.trim()); qs.set("sub", $("cvSub").value.trim());
  }
  if (mode === "upload" && !file) return;
  await act(btn, async () => {
    const r = await api(`/api/items/${id}/cover?${qs}`, "POST", file);
    const li = qItems.find(x => x.id === id);
    if (li) Object.assign(li, {cover_path_url: r.cover_path_url, cover_portrait_path_url: r.cover_portrait_path_url});
    if (dwItem?.id === id) Object.assign(dwItem, {cover_path_url: r.cover_path_url, cover_portrait_path_url: r.cover_portrait_path_url, cover_text: r.cover_text || null});
    for (const [el, url] of [["dwCover", r.cover_path_url], ["dwLand", r.cover_path_url], [`cimg-${id}`, r.cover_path_url], ["dwPortrait", r.cover_portrait_path_url]])
      if ($(el) && url) $(el).src = url;
    if (dwItem?.id === id && (!$("dwPortrait") || !$("dwLand")) && !dwDirty) drawDrawer(dwItem);   // 之前缺图: 重画补出预览
    if ($("cvMain")) { $("cvMain").value = r.text?.main || ""; $("cvSub").value = r.text?.sub || ""; }
    toast("封面已更新", "ok");
  });
}

/* 烧录前校对字幕(片库分集/任何 sub_hold 条目) */
async function subLoad(id, btn) {
  await act(btn, async () => {
    const r = await api(`/api/items/${id}/subtitle`);
    $("subEditor").innerHTML = `<textarea id="subText" class="textarea mono" rows="16" spellcheck="false">${esc(r.text)}</textarea>
      <div class="row" style="margin-top:8px"><button class="btn" onclick="subSave(${id},this)">${ic("save")}保存</button>
        <button class="btn primary" onclick="subSave(${id},this,true)">${ic("check")}确认并烧录</button></div>`;
  });
}
async function subSave(id, btn, approve) {
  await act(btn, async () => {
    const r = await api(`/api/items/${id}/subtitle`, "PUT", {text: $("subText").value});
    if (!approve) { toast(`已保存 ${r.cues} 条字幕`, "ok"); return; }
    await api(`/api/items/${id}/subtitle/approve`, "POST");
    toast("已确认, 开始烧录", "ok"); closeDrawer(); await pollJobs(); await VIEWS[view].refresh?.(true);
  });
}

// 已提示过的错误: 上层(发布前自动保存)据此不重复 toast
function shown(msg) { toast(msg, "err"); const e = new Error(msg); e.shown = true; return e; }
async function saveItem(id, btn) {
  const dt = $("fDtime").value;
  let dtime;
  if (dt !== dwDt0) {                      // 只在用户动过定时框时才写 dtime
    if (!dt) dtime = 0;
    else {
      dtime = Math.floor(new Date(dt).getTime() / 1000);
      if (!(dtime > Date.now() / 1000 + 4 * 3600)) throw shown("定时需在 4 小时之后, 或清空 = 立即发布");
    }
  }
  const boxes = $$(".f-plat");
  const pl = boxes.filter(e => e.checked).map(e => e.dataset.pl)
    // 保留未渲染平台(已禁用/不在平台表)的旧勾选, 防静默丢配置
    .concat(dwSel ? [...dwSel].filter(p => !boxes.some(e => e.dataset.pl === p)) : []);
  if (boxes.length && !boxes.some(e => e.checked)) throw shown("至少勾选一个发布平台");
  pmetaRead(dwPmetaCur);
  const body = {title: $("fTitle").value, description: $("fDesc").value, tags: splitList($("fTags").value),
    tid: +$("fTid").value, mission_id: +($("fMission").value || 0), copyright: +$("fCopy").value || undefined,
    sub_policy: $("fSub").value, dub_policy: $("fDub").value, platform_meta: dwPmeta};
  // 原本无显式勾选(null=跟随启用集)且现在全勾 → 不写字段, 保留动态语义
  if (!(dwSel === null && pl.length === boxes.length)) body.pub_platforms = pl;
  if (dtime !== undefined) body.dtime = dtime;
  busy(btn, true);
  try {
    await api(`/api/items/${id}`, "PATCH", body);   // 单请求原子保存
    if (body.pub_platforms) dwSel = new Set(body.pub_platforms);
    dwDt0 = dt; markDirty(false);
    if (btn) { toast("已保存", "ok"); VIEWS[view].refresh?.(true); }
  } catch (e) { throw e.shown ? e : shown(e.message); }
  finally { busy(btn, false); }
}
async function regenItem(id, btn) {
  await act(btn, async () => {
    const m = await api(`/api/items/${id}/regen`, "POST");
    $("fTitle").value = m.title; $("fDesc").value = m.desc; $("fTags").value = m.tags.join(", ");
    $("fTitleN").textContent = m.title.length + "/80";
    if (m.platform_meta) {          // 后端已刷新分平台版本; 不更新会让下一次保存把旧快照写回去
      dwPmeta = m.platform_meta;
      if (dwItem) dwItem.platform_meta_parsed = m.platform_meta;
      pmetaFill(true);
    }
    markDirty(true);
    toast("已重新生成, 确认后记得保存", "ok");
  });
}
async function publishItem(id, force, btn) {
  await act(btn, async () => {
    if ($("fTitle")) await saveItem(id);          // 已发布稿的抽屉只读, 没有表单
    await api(`/api/items/${id}/publish${force ? "?force=1" : ""}`, "POST");
    toast("投稿任务已提交, 进度见任务中心", "ok");
    await pollJobs(); drawerSoftRefresh();
  });
}
let _missions = null;
async function loadMissions() {
  if (_missions) return;
  try {
    _missions = (await api("/api/missions")).missions || [];
    $("missionlist").innerHTML = _missions.map(m => `<option value="${esc(m.mission_id)}">${esc(m.name || "")}</option>`).join("");
  } catch (e) {}
}

/* ═══ 新建本地稿件(原创线): 浏览器上传 或 本机路径 ═══ */
let impMode = "upload", impFile = null;
function openImport() {
  impFile = null; impTab("upload");
  for (const id of ["impPath", "impCover", "impTitle", "impDesc", "impTags", "impCoverFile"]) if ($(id)) $(id).value = "";
  $("impFileName").textContent = "点击选择视频，或把文件拖到这里";
  $("impFileHint").textContent = "mp4 / mov / mkv / webm / flv / avi / ts / m4v";
  $("impDrop").classList.remove("has"); $("impBar").classList.add("hidden"); $("impStat").textContent = "";
  drawLineList(); openModal("impModal");
}
function impTab(m) {
  impMode = m;
  $("impUpload").classList.toggle("hidden", m !== "upload");
  $("impPathBox").classList.toggle("hidden", m !== "path");
  $$("a", $("impTabs")).forEach(a => a.classList.toggle("on", a.dataset.m === m));
}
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
    closeModal("impModal");
    const cv = {own: "用自带封面", auto: "自动封面", none: "暂无封面, 请在详情的封面页上传"}[r.cover] || "";
    toast(`${r.revived ? "已恢复" : "已创建"} #${r.id}${r.job_id ? ", 处理中…" : ""}${cv ? " · " + cv : ""}`, "ok");
    qOrigin = "local"; route._k = ""; go("queue", "new");
    loadStats(); pollJobs();
  });
  $("impBar").classList.add("hidden"); $("impStat").textContent = "";
}
