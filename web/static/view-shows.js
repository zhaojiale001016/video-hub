/* 片库: 私人影视库。
   首页 = 海报墙 + 一个输入框(既搜片库, 也「输入片名 → 挑海报 → 建好」) + 从本机文件夹一步添加 + 继续观看;
   详情 = 分集(按季, 点一下就播, 记住看到哪) / 添加内容(找资源、导入) / 设置。
   上传只是可选的「仅自己可见」备份, 不是主流程。分类只是标签, 由资料或文件自动判断, 随时可改。 */

const SHOW_KINDS = [["tv", "电视剧"], ["movie", "电影"], ["anime", "动漫"], ["show", "综艺"], ["doc", "纪录片"], ["other", "其他"]];
const SHOW_TABS = [["eps", "分集"], ["add", "添加内容"], ["set", "设置"]];
const SHOW_STS = [["", "全部"], ["follow", "追更中"], ["processing", "处理中"], ["held", "待校对字幕"], ["failed", "有失败"]];
let showList = [], showFilter = {kind: "", st: ""}, showAddCands = [], _showFT = null, _showAutoPlay = 0;
let showCur = null, showEps = [], showCaps = {}, showCands = [], showEnv = {}, showTab = "eps", showMetaList = [];
// 资料库候选海报走后端代理(豆瓣图床防盗链, 浏览器直连会裂图)
function posterUrl(u) { return "/api/showmeta/poster?url=" + encodeURIComponent(u); }
function kindName(k) { return (SHOW_KINDS.find(x => x[0] === k) || ["", "其他"])[1]; }
function epTag(e) { return e.episode ? (e.season ? `S${pad2(e.season)}` : "") + `E${pad2(e.episode)}` : "正片"; }

/* 每部剧的页面偏好(上传平台勾选/字幕策略/是否校对): 只存浏览器, 下次进来不用重勾 */
function showPref(id) { try { return JSON.parse(localStorage.getItem("vh-show-" + id) || "{}") || {}; } catch (e) { return {}; } }
function showPrefSave() {
  if (!showCur) return;
  const plats = $$("#showPlats [data-pl]").filter(r => r.querySelector(".show-plat")?.checked).map(r => r.dataset.pl);
  try { localStorage.setItem("vh-show-" + showCur.id, JSON.stringify({plats, sub: $("showSubPol")?.value || "", review: !!$("showReview")?.checked})); } catch (e) {}
}

/* 观看进度: 只存浏览器 localStorage(vh-pos-<条目id>), 后端无状态 */
function watchGet(id) { try { return JSON.parse(localStorage.getItem("vh-pos-" + id) || "null"); } catch (e) { return null; } }
function watchSet(id, w) { try { w ? localStorage.setItem("vh-pos-" + id, JSON.stringify(w)) : localStorage.removeItem("vh-pos-" + id); } catch (e) {} }
function watchSeen(id) { const w = watchGet(id); return !!(w && w.d && w.t / w.d > 0.92); }
function watchInfo(id) {
  const w = watchGet(id);
  if (!w || !w.d) return "";
  return w.t / w.d > 0.92 ? `<span class="tag ok">已看完</span>` : `<span class="tag info">看到 ${fmtDur(w.t)}</span>`;
}
function watchToggle(id) {
  const e = showEps.find(x => x.id === id);
  watchSet(id, watchSeen(id) ? null : {t: e?.duration || 1, d: e?.duration || 1, sid: showCur?.id, name: e ? `${showCur.title} ${epTag(e)}` : "", ts: Date.now()});
  drawShowEps(); drawShowHero();
}
// 「继续观看」: 没看完的, 最近看的在前
function watchRecent() {
  const out = [];
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (!k || !k.startsWith("vh-pos-")) continue;
      const w = JSON.parse(localStorage.getItem(k) || "null");
      if (w && w.sid && w.d && w.t / w.d <= 0.92 && w.t > 5) out.push({id: +k.slice(7), ...w});
    }
  } catch (e) {}
  return out.sort((a, b) => (b.ts || 0) - (a.ts || 0)).slice(0, 6);
}

VIEWS.shows = {
  title: "片库", icon: "film", sub: "私人影视库 · 自动配中文字幕 · 本机直接看",
  itemIds: () => showEps.map(e => e.id),
  async render(arg) {
    const id = +(arg || 0);
    showCur = null; showEps = []; showCands = []; showAddCands = [];
    if (id) {
      $("view").innerHTML = `<div class="page"><div class="faint">加载中…</div></div>`;
      showCur = {id}; showTab = "eps";
      return loadShow();
    }
    $("view").innerHTML = `<div class="page">
      <div class="card"><div class="card-b show-add">
        <div class="row wrap">
          <div class="search grow" style="min-width:260px">${ic("search")}<input id="showFind" class="input big" placeholder="搜索片库，或输入想加的片名后回车（如 黑镜 / Black Mirror）"
            oninput="showFilterDeb()" onkeydown="if(event.key==='Enter')showLookup()"></div>
          <button class="btn primary" id="showLookupBtn" style="height:40px" onclick="showLookup(this)" title="到资料库查这个片名, 挑一张对的海报就建好了">${ic("plus")}查资料并添加</button>
          <button class="btn" style="height:40px" onclick="showAddFolder()" title="选一个下载好的文件夹: 自动识别片名和集号, 建好并开始配字幕">${ic("folder")}从本机文件夹添加</button></div>
        <div id="showAddBox"></div></div></div>
      <div id="showCont"></div>
      <div class="toolbar"><div class="chips" id="showKinds"></div><div class="grow"></div><div class="chips" id="showSts"></div></div>
      <div class="poster-grid" id="showsGrid"></div></div>`;
    await loadShows();
  },
  refresh() { return showCur ? loadShow() : loadShows(); },
  onJobs(finished) { if (showCur && !finished) drawShowEps(); },      // 分集行上的阶段/百分比跟着轮询走
};

/* ═══ 首页: 海报墙 ═══ */
async function loadShows() {
  if (view !== "shows" || showCur) return;
  try { showList = (await api("/api/series")).series || []; drawShows(); } catch (e) { toast(e.message, "err"); }
}
function showFilterDeb() { clearTimeout(_showFT); _showFT = setTimeout(drawShows, 120); }
function showSetKind(k) { showFilter.kind = k; drawShows(); }
function showSetSt(s) { showFilter.st = s; drawShows(); }
function drawShows() {
  if (!$("showsGrid")) return;
  const q = ($("showFind")?.value || "").trim().toLowerCase();
  const kinds = SHOW_KINDS.filter(([k]) => showList.some(s => (s.kind || "tv") === k));
  if (showFilter.kind && !kinds.some(([k]) => k === showFilter.kind)) showFilter.kind = "";
  setHtml($("showKinds"), kinds.length > 1 ? [["", "全部"], ...kinds].map(([k, n]) =>
    `<a class="chip ${k === showFilter.kind ? "on" : ""}" onclick="showSetKind('${k}')">${n}${k ? ` <span class="faint">${showList.filter(s => (s.kind || "tv") === k).length}</span>` : ""}</a>`).join("") : "");
  const stOf = s => ({follow: !!s.follow, processing: s.processing > 0, held: s.held > 0, failed: s.failed > 0});
  const sts = SHOW_STS.filter(([k]) => !k || showList.some(s => stOf(s)[k]));
  setHtml($("showSts"), sts.length > 1 ? sts.map(([k, n]) => `<a class="chip ${k === showFilter.st ? "on" : ""}" onclick="showSetSt('${k}')">${n}</a>`).join("") : "");
  const rows = showList.filter(s => (!showFilter.kind || (s.kind || "tv") === showFilter.kind) && (!showFilter.st || stOf(s)[showFilter.st])
    && (!q || `${s.title} ${s.orig_title || ""}`.toLowerCase().includes(q)));
  setHtml($("showsGrid"), rows.length ? rows.map(s => `<div class="show-card" onclick="go('shows','${s.id}')">
    <div class="po">${s.poster_url || s.cover_url ? `<img src="${esc(s.poster_url || s.cover_url)}" loading="lazy" alt="">` : ic("film", "lg")}
      <div class="bdg">${s.follow ? `<span class="tag info">追更中</span>` : ""}${s.processing ? `<span class="tag run">处理中 ${s.processing}</span>` : ""}
        ${s.held ? `<span class="tag warn">待校对 ${s.held}</span>` : ""}${s.failed ? `<span class="tag err">失败 ${s.failed}</span>` : ""}</div>
      <span class="cnt">${s.kind === "movie" && (s.episodes || 0) <= 1 ? "电影" : `${s.episodes || 0} 集`}</span></div>
    <div class="b clamp2">${esc(s.title)}</div>
    <div class="faint small">${esc([kindName(s.kind), s.year].filter(Boolean).join(" · "))}</div></div>`).join("")
    : `<div class="empty" style="grid-column:1/-1">${ic("film")}<span>${showList.length ? "片库里没有匹配的；回车可以到资料库查这个片名并添加" : "片库还是空的"}</span>
        ${showList.length ? "" : `<span class="small">在上面输入片名查资料添加，或直接选一个下载好的文件夹</span>`}</div>`);
  const rec = watchRecent();
  setHtml($("showCont"), rec.length ? `<div class="col gap-s"><div class="b small muted">继续观看</div><div class="cont-row">${rec.map(w =>
    `<div class="cont-card" onclick="showResume(${+w.sid},${w.id})"><span class="btn icon primary">${ic("play", "sm")}</span>
      <div class="grow"><div class="b truncate">${esc(w.name || "#" + w.id)}</div>
        <div class="bar" style="margin-top:6px"><i style="width:${Math.round(w.t / w.d * 100)}%"></i></div>
        <div class="faint tiny" style="margin-top:3px">看到 ${fmtDur(w.t)} / ${fmtDur(w.d)}</div></div></div>`).join("")}</div></div>` : "");
}
function showResume(sid, id) { _showAutoPlay = id; go("shows", String(sid)); }
// 输入片名 → 查资料库 → 挑一张对的海报 = 建好(海报/年份/简介/分类都跟着资料走)
async function showLookup(btn) {
  const q = $("showFind").value.trim();
  if (!q) { toast("先输入片名", "err"); return; }
  await act(btn || $("showLookupBtn"), async () => {
    const r = await api("/api/showmeta/search", "POST", {q});
    showAddCands = r.results || [];
    const errs = Object.keys(r.errors || {}).map(p => `<span class="tiny c-err">${esc(p)} 连不上</span>`).join(" ");
    $("showAddBox").innerHTML = `<div class="col">
      <div class="row"><b>${showAddCands.length ? "挑一个对得上的，点一下就建好" : "资料库里没查到"}</b>${errs}<div class="grow"></div>
        <button class="btn sm ghost" onclick="showAddClose()">收起</button></div>
      ${showAddCands.length ? `<div class="meta-cands">${showAddCands.map((c, i) => `<div class="meta-cand" onclick="showCreateFrom(${i},this)">
        ${c.poster ? `<img src="${esc(posterUrl(c.poster))}" loading="lazy" alt="">` : `<div class="ph">${ic("image")}</div>`}
        <div class="b clamp2">${esc(c.title)}</div><div class="faint tiny">${esc([c.year, kindName(c.kind || "tv"), c.source].filter(Boolean).join(" · "))}</div></div>`).join("")}</div>` : ""}
      <div class="row wrap"><span class="muted small">${showAddCands.length ? "都不对？" : ""}不配资料，直接建「${esc(q)}」为：</span>
        ${SHOW_KINDS.map(([k, n]) => `<a class="chip" onclick="showCreate('${k}')">${n}</a>`).join("")}</div></div>`;
  });
}
function showAddClose() { $("showAddBox").innerHTML = ""; }
function showExisting(title) { return showList.find(s => s.title.trim().toLowerCase() === String(title || "").trim().toLowerCase()); }
async function showCreateFrom(i, el) {
  const c = showAddCands[i]; if (!c) return;
  const old = showExisting(c.title);
  if (old) { toast(`片库里已经有「${old.title}」`, "ok"); return go("shows", String(old.id)); }
  el?.classList?.add("busy");
  try { const r = await api("/api/series", "POST", {title: c.title, candidate: c}); go("shows", String(r.id)); }
  catch (e) { toast(e.message, "err"); el?.classList?.remove("busy"); }
}
async function showCreate(kind) {
  const title = $("showFind").value.trim();
  if (!title) { toast("先输入片名", "err"); return; }
  const old = showExisting(title);
  if (old) return go("shows", String(old.id));
  await act(null, async () => { const r = await api("/api/series", "POST", {title, kind}); go("shows", String(r.id)); });
}
// 选一个文件夹/视频 → 猜片名 + 识别集号 → 建好并开始处理
function showAddFolder() {
  fsOpen({title: "选择下载好的文件夹（或单个视频）", files: true, onPick: async path => {
    await act(null, async () => {
      const r = await api("/api/series/from-path", "POST", {path, process: true});
      const bad = (r.results || []).filter(x => !x.ok).length;
      toast(`${r.created ? "已建好" : "已收进"}「${r.title}」: ${r.imported} 集${bad ? `, ${bad} 个没收进来` : ""}, 开始配字幕`, bad ? "err" : "ok");
      await pollJobs(); go("shows", String(r.id));
    });
  }});
}

/* ═══ 本机目录选择 ═══ */
let _fs = {path: "", parent: "", files: false, onPick: null};
function fsOpen(o) {
  _fs = {path: "", parent: "", files: !!o.files, onPick: o.onPick};
  $("fsTitle").textContent = o.title || "选择文件夹"; $("fsUp").innerHTML = ic("left", "sm");
  openModal("fsDlg"); fsGo(o.start || "");
}
async function fsGo(path) {
  try {
    const r = await api("/api/fs/browse?path=" + encodeURIComponent(path || ""));
    _fs.path = r.path; _fs.parent = r.parent;
    $("fsPath").value = r.path; $("fsUp").disabled = !r.parent;
    $("fsMarks").innerHTML = (r.shortcuts || []).map((m, i) => `<a class="chip ${m.path === r.path ? "on" : ""}" onclick="fsMark(${i})">${esc(m.name)}</a>`).join("");
    _fs.marks = r.shortcuts || []; _fs.dirs = r.dirs || []; _fs.list = r.files || [];
    const vids = _fs.list.length;
    $("fsHint").textContent = vids ? `这个文件夹里有 ${vids} 个视频` : "这个文件夹里没有视频（不含子文件夹）";
    $("fsOk").disabled = !vids;
    $("fsList").innerHTML = (_fs.dirs.map((d, i) => `<div class="fs-li" onclick="fsEnter(${i})">${ic("folder")}<span class="grow truncate">${esc(d.name)}</span>
        <span class="faint tiny">${d.videos > 0 ? d.videos + " 个视频" : d.videos < 0 ? "无权限" : ""}</span>${ic("right", "sm")}</div>`).join("") +
      _fs.list.map((f, i) => `<div class="fs-li file ${_fs.files ? "pick" : ""}" ${_fs.files ? `onclick="fsPickFile(${i})" title="只导入这一个视频"` : ""}>${ic("film")}<span class="grow truncate">${esc(f.name)}</span>
        <span class="faint tiny num">${fmtSize(f.size)}</span></div>`).join("")) || `<div class="empty"><span>空文件夹</span></div>`;
  } catch (e) { toast(e.message, "err"); }
}
function fsEnter(i) { fsGo(_fs.dirs[i].path); }
function fsMark(i) { fsGo(_fs.marks[i].path); }
function fsUp() { if (_fs.parent) fsGo(_fs.parent); }
function fsDone(path) { closeModal("fsDlg"); _fs.onPick?.(path); }
function fsPick() { fsDone(_fs.path); }
function fsPickFile(i) { fsDone(_fs.list[i].path); }

/* ═══ 详情 ═══ */
async function loadShow() {
  if (view !== "shows" || !showCur) return;
  try {
    const [d, caps] = await Promise.all([api(`/api/series/${showCur.id}`), api("/api/series/caps")]);
    if (!d.series) throw new Error("剧集不存在");
    const first = !showCur.title;
    showCur = d.series; showEps = d.episodes || []; showCaps = caps.platforms || {}; showEnv = caps.env || {};
    showCur._sources = caps.sources || [];
    if (first) { if (!showEps.length) showTab = "add"; drawShowShell(); }
    drawShowHero(); drawShowEps(); drawShowCaps(first); drawShowSrc();
    if (_showAutoPlay) { const id = _showAutoPlay; _showAutoPlay = 0; playEp(id); }
  } catch (e) {
    toast(e.message, "err");
    if (showCur && !showCur.title) $("view").innerHTML = `<div class="page"><div class="empty">${ic("film")}<span>打不开这部: ${esc(e.message)}</span>
      <button class="btn" onclick="go('shows')">${ic("left")}回片库</button></div></div>`;
  }
}
// 熟肉链路体检: 字幕总开关/烧录/翻译模型 任一没就绪就在页面顶上直说, 免得处理完才发现还是生肉
function showEnvAlert() {
  const w = [];
  if (showEnv.subtitles === false) w.push("字幕功能未启用（设置 → 字幕 → 启用中文字幕），分集不会配字幕");
  else {
    if (showEnv.llm === false) w.push("翻译模型不可用（设置 → LLM），外语字幕不会被翻译成中文");
    if (showEnv.burn === false) w.push("「烧录进画面」已关闭，字幕只存 .srt，不会出现在视频里");
  }
  return w.length ? `<div class="alert warn">${w.map(esc).join("<br>")} <a class="link" onclick="go('settings')">去设置</a></div>` : "";
}
function showSetTab(t) {
  showTab = t;
  for (const [k] of SHOW_TABS) { $("showp-" + k)?.classList.toggle("hidden", k !== t); $("showt-" + k)?.classList.toggle("on", k === t); }
}
function drawShowShell() {
  const s = showCur, pf = showPref(s.id);
  setCrumb(s.title);
  const pane = (k, html) => `<div id="showp-${k}" class="col gap-l ${k === showTab ? "" : "hidden"}">${html}</div>`;
  $("view").innerHTML = `<div class="page">
    <div class="page-h"><button class="btn ghost" onclick="go('shows')">${ic("left")}片库</button></div>
    ${showEnvAlert()}
    <div class="card"><div class="card-b show-hero" id="showHero"></div><div id="showMetaCands"></div></div>
    <div class="tabs">${SHOW_TABS.map(([k, n]) => `<a id="showt-${k}" class="${k === showTab ? "on" : ""}" onclick="showSetTab('${k}')">${n}</a>`).join("")}</div>
    ${pane("eps", `<div class="card"><div class="card-h"><span id="showEpCnt"></span><div class="grow"></div><span id="showEpActs" class="row"></span></div>
        <div id="showEps"></div></div>
      <div class="card"><div class="card-h">备份上传 <small>可选 · 一律仅自己可见 · 本地文件默认保留</small></div><div class="card-b col">
        <div class="plat-pick" id="showPlats" onchange="showPrefSave()"></div>
        <div class="row wrap"><button class="btn" onclick="showPublish(this)">${ic("send")}上传全部就绪分集</button>
          <span class="faint small">只能勾支持「仅自己可见」的平台；已传成功的平台自动跳过；B站上传后会回读确认确实私密。单集的「上传」按钮也用这里的勾选。</span></div></div></div>`)}
    ${pane("add", `<div class="card"><div class="card-b row wrap" style="align-items:flex-end">
        <label class="field" style="width:280px"><span class="lab">字幕怎么配 <small>对下面两种添加方式都生效</small></span><select id="showSubPol" class="select" onchange="showPrefSave()">
          ${[["", "自动（现成字幕优先，没有再转写翻译）"], ["always", "强制转写 + 翻译"], ["subs_only", "只用现成字幕"], ["never", "不加字幕"]].map(([v, n]) => `<option value="${v}" ${pf.sub === v ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        <label class="check" style="height:32px" title="译文出来后先停下, 你改好再烧进画面; 烧录后原片会删除, 无法重烧"><input type="checkbox" id="showReview" ${pf.review ? "checked" : ""} onchange="showPrefSave()">烧录前先让我校对字幕</label></div></div>
      <div class="card"><div class="card-h">导入本机文件 <small>单个视频或整季文件夹; 同名外挂字幕自动带上, 集号从文件名识别</small></div><div class="card-b row">
        <input id="showPath" class="input grow mono" placeholder="/Users/me/Downloads/Show.S01">
        <button class="btn" onclick="showBrowse()">${ic("folder")}浏览…</button>
        <button class="btn primary" onclick="showImport(this)">${ic("download")}导入并处理</button></div></div>
      <div class="card"><div class="card-h">粘贴链接下载 <small>磁力 / 种子 / 视频页面链接都行, 不需要配搜索源</small></div><div class="card-b row">
        <input id="showLink" class="input grow mono" placeholder="magnet:?xt=…  或  https://…/xxx.torrent  或  视频页面地址" onkeydown="if(event.key==='Enter')showFetchLink()">
        <button class="btn primary" id="showLinkBtn" onclick="showFetchLink(this)">${ic("download")}下载并处理</button></div></div>
      <div class="card"><div class="card-h">按片名搜资源 <small id="showSrcN"></small><div class="grow"></div>
          <button class="btn sm ghost" onclick="showSrcToggle()">${ic("plus", "sm")}接入搜索源</button>
          <a class="btn sm ghost" onclick="setSec='finder';go('settings')">管理全部</a></div>
        <div class="card-b col">
          <div id="showSrcBox"></div>
          <div class="row"><input id="showQ" class="input grow" value="${esc(s.orig_title || s.title)}" placeholder="片名 (可带季/集, 如 Black Mirror S03)" onkeydown="if(event.key==='Enter')showSearch()">
            <label class="check" title="用 LLM 把片名扩成原名/英文名再搜"><input type="checkbox" id="showExpand" checked>LLM 扩展片名</label>
            <button class="btn primary" id="showSearchBtn" onclick="showSearch(this)">${ic("search")}搜索</button></div>
          <div id="showCands"></div></div></div>`)}
    ${pane("set", `<div class="card"><div class="card-b g2">
        <label class="field"><span class="lab">显示片名</span><input id="showTitle" class="input" value="${esc(s.title)}"></label>
        <label class="field"><span class="lab">原名 / 英文名</span><input id="showOrig" class="input" value="${esc(s.orig_title)}" placeholder="搜资源时更容易命中"></label>
        <label class="field"><span class="lab">分类 <small>只是标签; 「电影」的标题不带集号</small></span><select id="showKind" class="select">${SHOW_KINDS.map(([k, n]) => `<option value="${k}" ${k === (s.kind || "tv") ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        <label class="field"><span class="lab">合集 / 播放列表名</span><input id="showColl" class="input" value="${esc(s.collection)}" placeholder="仅 YouTube 播放列表生效"></label>
        <div class="field span2"><span class="lab">追更 <small>定时搜新集 → 下载 → 配字幕烧录; 只追集号比已有更大的</small></span>
          <div class="row wrap"><label class="switch"><input type="checkbox" id="showFollow" ${s.follow ? "checked" : ""}><i></i></label>
            <input id="showFollowQ" class="input grow" value="${esc(s.follow_q || "")}" placeholder="检索词（留空 = 用原名/片名）">
            <input id="showFollowS" class="input" style="width:120px" type="number" min="0" value="${s.follow_season || ""}" placeholder="限定第几季" title="0 或留空 = 不限">
            <button type="button" class="btn" onclick="showFollowNow(this)">${ic("refresh")}立即检查</button>
            <span class="faint small">${s.followed_at ? "上次检查 " + fmtAgo(s.followed_at) : "还没检查过"}</span></div></div>
        <label class="field span2"><span class="lab">B站分区 <small>备份上传到 B站时用; 改动会同步到未上传的分集</small></span>
          <select id="showTid" class="select"><option value="0">默认（生活-日常）</option>${Object.entries(tids).map(([v, n]) =>
            `<option value="${v}" ${+v === (s.tid || 0) ? "selected" : ""}>${esc(n)} (${v})</option>`).join("")}</select></label>
        <label class="field span2"><span class="lab">术语表 <small>翻译时强制遵循, 保证人名/称谓全剧一致; 每行一条</small></span>
          <textarea id="showGloss" rows="5" class="textarea mono" placeholder="Lacie = 蕾西">${esc(s.glossary)}</textarea></label>
        <div class="span2 row"><button class="btn primary" onclick="showSave(this)">${ic("save")}保存</button><div class="grow"></div>
          <button class="btn ghost danger" onclick="showDelete(${s.id})" title="只解散分组, 分集条目与本地文件保留">${ic("trash")}删除这部（保留文件）</button></div></div></div>`)}
  </div>`;
  drawShowCands();
}
// 下一个该看的: 第一集没看完的(有本地文件)
function showNextEp() { return showEps.find(e => e.file_path_url && !watchSeen(e.id)); }
function drawShowHero() {
  const s = showCur, box = $("showHero"); if (!box || !s) return;
  const nx = showNextEp(), w = nx && watchGet(nx.id);
  setHtml(box, `${s.poster_url ? `<img class="po" src="${esc(s.poster_url)}" alt="">` : `<div class="po">${ic("image", "lg")}</div>`}
    <div class="grow col gap-s"><div class="row wrap"><b style="font-size:18px">${esc(s.title)}</b>
        <span class="faint">${esc([s.year, s.orig_title].filter(Boolean).join(" · "))}</span><span class="tag">${kindName(s.kind)}</span>
        <span class="tag vio" title="片库里的内容上传时一律仅自己可见, 不进批量发布">${ic("shield", "sm")}私人</span></div>
      <p class="muted pre" style="line-height:1.65">${esc(s.note || "还没有简介。点「匹配资料」从资料库配上海报、年份和简介。")}</p>
      <div class="row wrap">${nx ? `<button class="btn primary" onclick="playEp(${nx.id})">${ic("play")}${w && w.t > 5 ? `继续看 ${epTag(nx)} · ${fmtDur(w.t)}` : `播放 ${epTag(nx)}`}</button>` : ""}
        <button class="btn" onclick="showSetTab('add')">${ic("plus")}添加内容</button>
        <button class="btn" onclick="showMetaSearch(this)">${ic("search")}${s.meta_src ? "重新匹配资料" : "匹配资料"}</button>
        <label class="check" title="定时搜新集 → 下载 → 配字幕; 细节在「设置」页"><span class="switch"><input type="checkbox" ${s.follow ? "checked" : ""} onchange="showFollowSet(this.checked)"><i></i></span>追更</label>
        ${s.meta_src ? `<span class="faint tiny">资料来源 ${esc(s.meta_src.split(":")[0])}</span>` : ""}</div></div>`);
}
async function showFollowSet(on) {
  await act(null, async () => { await api(`/api/series/${showCur.id}`, "PATCH", {follow: on}); showCur.follow = on ? 1 : 0; if ($("showFollow")) $("showFollow").checked = on;
    toast(on ? "已开启追更：有新集会自动下载并配好字幕" : "已关闭追更", "ok"); });
}
async function showMetaSearch(btn) {
  await act(btn, async () => {
    const r = await api(`/api/series/${showCur.id}/meta/search`, "POST", {q: showCur.title});
    showMetaList = r.results || [];
    const errs = Object.keys(r.errors || {}).map(p => `<span class="tiny c-err">${esc(p)} 连不上</span>`).join(" ");
    $("showMetaCands").innerHTML = `<div class="card-b col" style="border-top:1px solid var(--line)">
      <div class="row"><b>挑一个对得上的</b>${errs}<div class="grow"></div><button class="btn sm ghost" onclick="showMetaClose()">收起</button></div>
      ${showMetaList.length ? `<div class="meta-cands">${showMetaList.map((c, i) => `<div class="meta-cand" onclick="showMetaApply(${i},this)">
        ${c.poster ? `<img src="${esc(posterUrl(c.poster))}" loading="lazy" alt="">` : `<div class="ph">${ic("image")}</div>`}
        <div class="b clamp2">${esc(c.title)}</div><div class="faint tiny">${esc([c.year, c.source].filter(Boolean).join(" · "))}</div></div>`).join("")}</div>`
        : `<div class="faint">没查到，换个写法或先在「设置」里填上原名再试</div>`}</div>`;
  });
}
function showMetaClose() { $("showMetaCands").innerHTML = ""; }
async function showMetaApply(i, el) {
  const c = showMetaList[i]; if (!c) return;
  el?.classList?.add("busy");
  try {
    const r = await api(`/api/series/${showCur.id}/meta/apply`, "POST", {candidate: c});
    showMetaClose(); toast(r.warn || "资料已更新", r.warn ? "err" : "ok");
    await loadShow();
    if ($("showOrig") && !$("showOrig").value) $("showOrig").value = showCur.orig_title || "";
  } catch (e) { toast(e.message, "err"); el?.classList?.remove("busy"); }
}
async function showFollowNow(btn) {
  await act(btn, async () => { await api(`/api/series/${showCur.id}/follow-check`, "POST"); toast("开始检查新集, 进度见任务中心", "ok"); await pollJobs(); });
}

/* 播放: 从上次的位置续播, 看完自动接下一集 */
function playEp(id) {
  const e = showEps.find(x => x.id === id);
  if (!e || !e.file_path_url) { toast("本地文件不在了, 无法播放", "err"); return; }
  const v = $("lbv"), w = watchGet(id), name = `${showCur.title} ${epTag(e)}`;
  let last = 0;
  const save = (t, d) => watchSet(id, {t: Math.floor(t), d: Math.floor(d), sid: showCur.id, name, ts: Date.now()});
  openLb(e.file_path_url, {
    onmeta: () => { if (w && w.t > 5 && w.t / (w.d || 1) <= 0.92) v.currentTime = w.t; },
    ontime: () => { if (Math.abs(v.currentTime - last) < 5 || !v.duration) return; last = v.currentTime; save(v.currentTime, v.duration); },
    onended: () => {
      save(v.duration || 1, v.duration || 1);
      const rest = showEps.slice(showEps.indexOf(e) + 1), nx = rest.find(x => x.file_path_url);
      if (nx) { toast(`接着播 ${epTag(nx)}`, "ok"); playEp(nx.id); }
    },
    onclose: () => { drawShowEps(); drawShowHero(); },            // 关窗后刷新「看到 xx:xx」
  });
}
// 缺集提示: 每季里集号不连续的地方
function showGaps(eps) {
  const nums = [...new Set(eps.map(e => e.episode).filter(Boolean))].sort((a, b) => a - b), miss = [];
  for (let i = 1; i < nums.length && miss.length < 30; i++) for (let n = nums[i - 1] + 1; n < nums[i] && miss.length < 30; n++) miss.push(n);
  return miss;
}
function drawShowEps() {
  if (!$("showEps")) return;
  const done = showEps.filter(e => e.status === "published").length, ready = showEps.filter(e => e.status === "ready").length;
  const todo = showEps.filter(e => (e.status === "new" || e.status === "downloaded") && !subHeld(e) && !J.progress[e.id]).length;
  const seen = showEps.filter(e => watchSeen(e.id)).length;
  $("showEpCnt").textContent = `共 ${showEps.length} 集 · 可看 ${showEps.filter(e => e.file_path_url).length} · 已看 ${seen} · 已备份 ${done}`;
  setHtml($("showEpActs"), todo ? `<button class="btn sm" onclick="showProcess(this)" title="给还没处理完的分集配字幕并烧录">${ic("spark", "sm")}处理未完成的 ${todo} 集</button>` : "");
  const seasons = [...new Set(showEps.map(e => e.season || 0))].sort((a, b) => a - b);
  const row = e => {
    const pg = J.progress[e.id], held = subHeld(e), can = !!e.file_path_url;
    return `<div class="ep ${watchSeen(e.id) ? "seen" : ""}" onclick="${can ? `playEp(${e.id})` : `openItem(${e.id})`}" title="${can ? "点击播放" : "本地文件不在, 点击看详情"}">
      <span class="tag sq">${epTag(e)}</span>
      <div><div class="b truncate">${esc(e.title || e.orig_title || "")}</div>
        <div class="faint small row gap-s wrap">${fmtDur(e.duration)} ${can ? `<a onclick="event.stopPropagation();watchToggle(${e.id})" title="点击切换已看/未看">${watchInfo(e.id) || `<span class="tag">未看</span>`}</a>` : ""}
          ${pg ? `<span class="tag run">${esc(pg.stage)}${pg.pct != null ? " " + Math.round(pg.pct * 100) + "%" : ""}</span>`
            : e.fail_reason ? `<span class="${held ? "c-warn" : "c-err"}">${esc(e.fail_reason.slice(0, 80))}</span>` : ""}</div></div>
      <div class="tags end">${subTag(e)}${legTags(e)}${e.status === "ready" || e.status === "published" ? "" : stTag(e.status)}</div>
      <div class="row gap-s end" onclick="event.stopPropagation()">
        ${held ? `<button class="btn sm primary" title="译文已出, 核对后再烧录" onclick="openItem(${e.id})">校对字幕</button>` : ""}
        ${(e.status === "new" || e.status === "downloaded") && !held && !pg ? `<button class="btn sm" title="配字幕并烧录" onclick="itemAct(${e.id},'process',this)">处理</button>` : ""}
        ${e.status === "ready" || (e.status === "failed" && e.extra_pub) ? `<button class="btn sm ghost" title="只备份上传这一集（仅自己可见）" onclick="showPublish(this,${e.id})">上传</button>` : ""}
        ${e.status !== "published" ? `<button class="btn sm ghost" title="文件名识别错了？改季/集号" onclick="showRenumber(${e.id})">集号</button>` : ""}
        <button class="btn sm ghost" title="详情 / 字幕 / 封面 / 删除" onclick="openItem(${e.id})">详情</button></div></div>`;
  };
  setHtml($("showEps"), showEps.length ? seasons.map(sn => {
    const eps = showEps.filter(e => (e.season || 0) === sn), miss = showGaps(eps);
    return (seasons.length > 1 || sn || miss.length ? `<div class="season-h">${sn ? `第 ${sn} 季` : seasons.length > 1 ? "未分季" : "全部"} <span class="faint">${eps.length} 集</span>
      ${miss.length ? `<span class="tag warn" title="集号不连续, 可能漏下了">缺第 ${miss.join("、")} 集</span>` : ""}</div>` : "") + eps.map(row).join("");
  }).join("") : `<div class="empty">${ic("inbox")}<span>这部还没有内容</span><button class="btn primary" onclick="showSetTab('add')">${ic("plus")}添加内容</button></div>`);
}
function drawShowCaps(first) {
  // 只在首次渲染: 之后的刷新不能冲掉用户手动改过的勾选。记住上次的勾选; 没记录时 B站可用且已登录就默认勾上
  if (!$("showPlats") || !first) return;
  const pf = showPref(showCur.id).plats;
  $("showPlats").innerHTML = Object.entries(showCaps).map(([p, c]) => `<label class="check ${c.private ? "" : "faint"}" data-pl="${esc(p)}" title="${esc(c.hint || (c.logged_in === false ? "未登录" : ""))}">
    <input type="checkbox" class="show-plat" ${c.private ? "" : "disabled"} ${c.private && (pf ? pf.includes(p) : p === "bilibili" && c.logged_in !== false) ? "checked" : ""}>${esc(c.name)}${
      !c.private ? ` <span class="tiny">${esc(c.hint || "不支持私密")}</span>` : c.logged_in === false ? ` <span class="tag warn">未登录</span>` : ""}</label>`).join("");
}
function drawShowCands(errors, queries) {
  const box = $("showCands"); if (!box) return;
  const errs = Object.entries(errors || {}).map(([p, m]) => `<div class="small c-err">${esc(p)}: ${esc(m)}</div>`).join("");
  if (!showCands.length) { box.innerHTML = errs + (queries ? `<div class="empty" style="padding:24px"><span>没有搜到结果（检索词: ${esc(queries.join(" / "))}）</span></div>` : ""); return; }
  box.innerHTML = errs + `<div class="faint small" style="margin-bottom:6px">检索词: ${esc((queries || []).join(" / "))} · ${showCands.length} 条，按做种数 / 画质 / 命中度排序</div>
    <div class="table-wrap" style="max-height:420px;border:1px solid var(--line)"><table class="table"><thead><tr><th></th><th>资源</th><th>集</th><th>画质</th><th>大小</th><th>做种</th><th>来源</th></tr></thead><tbody>${showCands.map((c, i) => `<tr>
      <td style="width:28px"><input type="checkbox" class="cand-sel" data-i="${i}"></td>
      <td><div class="truncate" style="max-width:520px" title="${esc(c.title)}">${esc(c.title)}</div></td>
      <td class="faint">${c.episode ? epTag(c) : "—"}</td><td>${c.quality ? `<span class="tag info">${esc(c.quality)}</span>` : "—"}</td>
      <td class="faint num">${fmtSize(c.size)}</td><td class="faint num">${c.seeders ?? "—"}</td>
      <td><span class="tag sq">${esc(c.provider)} · ${esc(c.kind)}</span></td></tr>`).join("")}</tbody></table></div>
    <div class="row" style="margin-top:10px"><button class="btn primary" onclick="showFetch(this)">${ic("download")}下载选中并处理</button>
      <span class="faint small">磁力 / 种子走 aria2，其余链接走 yt-dlp；进度在任务中心，可随时终止</span></div>`;
}
/* 搜索源: 系统不内置任何资源站, 源由你自己接。这里能直接接一个, 不用跑去设置页 */
const SRC_HELP = {
  torznab: ["Prowlarr / Jackett 里某个索引器的 Torznab 地址", "http://127.0.0.1:9696/1/api", "本机装 Prowlarr 或 Jackett 后，在它的索引器页面复制 Torznab Feed 地址和 API Key。一个地址就能搜它接的所有站。"],
  ytdlp: ["yt-dlp 搜索前缀", "ytsearch", "用 yt-dlp 的站内搜索，免配置：ytsearch = YouTube，bilisearch = B站。适合找公开视频，不是磁力资源。"],
  http: ["返回 JSON 的搜索接口，用 {q} 代表片名", "https://example.com/api/search?q={q}", "自定义接口：结果列表路径和字段映射需要在 sources.yaml 的 finder.providers 里补（items / fields）。"]};
let showSrcOpen = false;
function showSrcToggle(on) { showSrcOpen = on ?? !showSrcOpen; drawShowSrc(); }
function drawShowSrc() {
  const box = $("showSrcBox"); if (!box) return;
  const srcs = showCur?._sources || [];
  $("showSrcN").textContent = srcs.length ? `已接入 ${srcs.length} 个源: ${srcs.map(x => x.name).join("、")}` : "还没有接入搜索源";
  if (!showSrcOpen && srcs.length) { box.innerHTML = ""; return; }
  const k = $("srcKind")?.value || "torznab", h = SRC_HELP[k];
  box.innerHTML = `<div class="sec">
    <div class="sh">${srcs.length ? "再接一个搜索源" : "先接一个搜索源才能按片名搜"} <small>系统不内置任何资源站，搜哪里由你决定；没有源也可以用上面的「粘贴链接下载」</small></div>
    <div class="g4">
      <label class="field"><span class="lab">类型</span><select id="srcKind" class="select" onchange="drawShowSrc()">
        ${[["torznab", "Torznab (Prowlarr / Jackett)"], ["ytdlp", "yt-dlp 站内搜索"], ["http", "自定义 JSON 接口"]].map(([v, n]) => `<option value="${v}" ${v === k ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      <label class="field"><span class="lab">名字 <small>小写字母/数字</small></span><input id="srcName" class="input" value="${esc($("srcName")?.value || "")}" placeholder="如 prowlarr"></label>
      <label class="field" style="grid-column:span 2"><span class="lab">${h[0]}</span><input id="srcUrl" class="input mono" value="${esc($("srcUrl")?.value || "")}" placeholder="${esc(h[1])}"></label></div>
    ${k === "torznab" ? `<label class="field"><span class="lab">API Key</span><input id="srcKey" class="input mono" type="password" autocomplete="off" placeholder="Prowlarr / Jackett 的 API Key"></label>` : ""}
    <div class="hint">${h[2]}</div>
    <div class="row"><button class="btn primary" onclick="showSrcSave(this)">${ic("check")}保存并启用</button>
      ${srcs.length ? `<button class="btn" onclick="showSrcToggle(false)">收起</button>` : ""}</div></div>`;
}
async function showSrcSave(btn) {
  const kind = $("srcKind").value, name = $("srcName").value.trim().toLowerCase() || (kind === "ytdlp" ? "ytdlp" : kind), u = $("srcUrl").value.trim();
  if (!/^[a-z0-9][a-z0-9_-]{0,29}$/.test(name)) { toast("名字需为小写字母/数字/_/-", "err"); return; }
  if (kind !== "ytdlp" && !/^https?:\/\//.test(u)) { toast("地址需以 http:// 或 https:// 开头", "err"); return; }
  if (kind === "http" && !u.includes("{q}")) { toast("自定义接口地址里要有 {q} 占位片名", "err"); return; }
  await act(btn, async () => {
    const conf = {kind, enabled: true, ...(kind === "ytdlp" ? {prefix: u || "ytsearch"} : {url: u}), ...(kind === "torznab" ? {api_key: $("srcKey").value.trim()} : {})};
    await api("/api/settings", "PUT", {finder: {providers: {[name]: conf}}});
    toast(`搜索源「${name}」已启用`, "ok"); showSrcOpen = false;
    $("srcName").value = ""; $("srcUrl").value = "";
    await loadShow();
  });
}
// 粘贴一个链接直接下: 磁力/种子走 aria2, 视频页面走 yt-dlp
async function showFetchLink(btn) {
  const url = $("showLink").value.trim();
  if (!/^(magnet:\?|https?:\/\/)/i.test(url)) { toast("需要 magnet 链接或 http(s) 地址", "err"); return; }
  await act(btn || $("showLinkBtn"), async () => {
    await api("/api/finder/fetch", "POST", {series_id: showCur.id, candidates: [{url, title: url.slice(0, 80)}], process: true, review: !!$("showReview")?.checked});
    $("showLink").value = ""; toast("已开始下载, 进度在任务中心（可随时终止）", "ok"); await pollJobs();
  });
}
async function showSearch(btn) {
  const q = $("showQ").value.trim();
  if (!q) { toast("先填片名", "err"); return; }
  if (!(showCur?._sources || []).length) { showSrcToggle(true); toast("还没有接入搜索源：先接一个，或用「粘贴链接下载」", "err"); return; }
  await act(btn || $("showSearchBtn"), async () => {
    const r = await api("/api/finder/search", "POST", {q, expand: $("showExpand").checked});
    showCands = r.results || []; drawShowCands(r.errors, r.queries);
  });
}
async function showFetch(btn) {
  const picked = $$(".cand-sel").filter(x => x.checked).map(x => showCands[+x.dataset.i]);
  if (!picked.length) { toast("先勾选要下载的资源", "err"); return; }
  await act(btn, async () => {
    await api("/api/finder/fetch", "POST", {series_id: showCur.id, candidates: picked, process: true, review: !!$("showReview")?.checked});
    toast(`已开始下载 ${picked.length} 个资源`, "ok"); await pollJobs();
  });
}
function showBrowse() { fsOpen({title: "选择要导入的文件夹（或单个视频）", files: true, onPick: p => { $("showPath").value = p; }}); }
async function showImport(btn) {
  const path = $("showPath").value.trim();
  if (!path) { toast("先填路径，或点「浏览…」选一个", "err"); return; }
  await act(btn, async () => {
    const r = await api(`/api/series/${showCur.id}/import`, "POST", {path, subtitle: $("showSubPol").value, process: true, review: !!$("showReview")?.checked});
    const bad = (r.results || []).filter(x => !x.ok).length, warn = (r.results || []).find(x => x.warn);
    $("showPath").value = ""; toast(`已收入 ${r.imported} 集${bad ? `, ${bad} 个失败` : ""}, 开始处理`, bad ? "err" : "ok");
    if (warn) toast(warn.warn, "err");
    showSetTab("eps"); await pollJobs(); await loadShow();
  });
}
async function showProcess(btn) {
  await act(btn, async () => { await api(`/api/series/${showCur.id}/process`, "POST"); toast("开始处理", "ok"); await pollJobs(); });
}
async function showPublish(btn, epId) {
  const platforms = $$("#showPlats [data-pl]").filter(r => r.querySelector(".show-plat")?.checked).map(r => r.dataset.pl);
  if (!platforms.length) { toast("先在下面「备份上传」里勾选平台", "err"); return; }
  const ep = epId ? showEps.find(e => e.id === epId) : null;
  if (!await ask({title: `上传${ep ? `「${ep.title || epTag(ep)}」` : "全部就绪分集"}？`, ok: "上传",
    body: `以「仅自己可见」上传到：${platforms.map(p => showCaps[p]?.name || p).join("、")}`})) return;
  await act(btn, async () => {
    const r = await api(`/api/series/${showCur.id}/publish`, "POST", epId ? {platforms, ids: [epId]} : {platforms});
    toast(`已开始上传 ${r.count} 集, 进度见分集行`, "ok"); await pollJobs();
  });
}
async function showRenumber(id) {
  const e = showEps.find(x => x.id === id); if (!e) return;
  const v = await ask({title: "改季 / 集号", body: "季和集用空格分开，没有季就填 0。例：1 3 表示第 1 季第 3 集。", input: true, value: `${e.season || 0} ${e.episode || 0}`, ok: "保存"});
  if (v == null) return;
  const m = v.trim().match(/^(\d{1,2})[\s,，xXeE]+(\d{1,4})$/);
  if (!m) { toast("格式: 季 集, 例 1 3", "err"); return; }
  await act(null, async () => { await api(`/api/series/${showCur.id}/episodes/${id}`, "PATCH", {season: +m[1], episode: +m[2]}); await loadShow(); });
}
async function showSave(btn) {
  await act(btn, async () => {
    const r = await api(`/api/series/${showCur.id}`, "PATCH", {title: $("showTitle").value.trim(), orig_title: $("showOrig").value.trim(),
      collection: $("showColl").value.trim(), kind: $("showKind").value, glossary: $("showGloss").value, tid: +$("showTid").value || 0,
      follow: !!$("showFollow").checked, follow_q: $("showFollowQ").value.trim(), follow_season: +$("showFollowS").value || 0});
    setCrumb($("showTitle").value.trim() || showCur.title);
    toast(r.retitled ? `已保存, ${r.retitled} 集标题随剧名更新` : "已保存", "ok"); await loadShow();
  });
}
async function showDelete(id) {
  if (!await ask({title: "从片库删除这部？", body: "只解散分组：分集条目与本地文件都会保留，变回普通本地稿（在「内容队列」里能找到）。", ok: "删除", danger: true})) return;
  await act(null, async () => { await api(`/api/series/${id}`, "DELETE"); go("shows"); });
}
