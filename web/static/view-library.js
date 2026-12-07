/* 素材库(全文检索 + 资产质检 + 单链接采集) 与 创作工坊(证据包 → 选段 → 渲染 → 转发布)。 */

/* ═══ 素材库 ═══ */
let libItems = [], libQ = "", _libT = null, _libSeq = 0;
VIEWS.library = {
  title: "素材库", icon: "folder", sub: "全文检索 · 媒体资产 · 质检",
  itemIds: () => libItems.map(x => x.id),
  render() {
    $("view").innerHTML = `<div class="page">
      <div class="card"><div class="card-b col">
        <div class="row"><div class="search grow">${ic("link")}<input id="urlImport" class="input" placeholder="采集单个链接：粘贴 yt-dlp 支持的任意视频链接，回车入队" onkeydown="if(event.key==='Enter')doImportUrl()"></div>
          <input id="urlLine" class="input" style="width:140px" list="linelist" placeholder="内容线 (默认 url)">
          <label class="check"><input type="checkbox" id="urlProc" checked>入库后立即下载处理</label>
          <button class="btn primary" id="urlBtn" onclick="doImportUrl(this)">${ic("plus")}采集</button></div>
        <div class="hint">频道 / RSS 这类持续更新的来源在「订阅源」里添加；自己的视频用右上角「新建稿件」。</div></div></div>
      <div class="toolbar">
        <div class="search grow" style="max-width:420px">${ic("search")}<input id="libq" class="input" placeholder="全文搜索：标题 / 简介 / 标签 / UP主 / 字幕里的话" oninput="libSearchDeb()"></div>
        <input id="libline" list="linelist" class="input" style="width:140px" placeholder="内容线" oninput="libSearchDeb()">
        <select id="liborigin" class="select" style="width:130px" onchange="loadLibrary()"><option value="">全部来源</option><option value="feed">订阅 / 链接</option><option value="local">本地 / 二创</option></select>
        <label class="check" title="只列本地文件还在、能直接剪辑的素材"><input type="checkbox" id="libHasFile" checked onchange="loadLibrary()">仅可剪辑素材</label>
        <div class="grow"></div><span class="faint small" id="libCount"></span>
        <button class="btn ghost" title="给历史资产补建媒体信息 / 质检 / 全文索引" onclick="refreshAssetsAll(this)">${ic("refresh")}重建索引</button></div>
      <div class="card table-wrap"><table class="table"><thead><tr><th></th><th>素材</th><th>内容线</th><th>画面</th><th>质检</th><th>剪辑</th><th>状态</th><th></th></tr></thead>
        <tbody id="libBody"></tbody></table></div></div>`;
    $("libq").value = libQ; drawLineList();
    loadLibrary();
  },
  refresh: () => loadLibrary(),
};
function libSearchDeb() { libQ = $("libq").value; clearTimeout(_libT); _libT = setTimeout(loadLibrary, 300); }
function librarySearch(q) { libQ = q; route._k = ""; go("library"); }
async function doImportUrl(btn) {
  const inp = $("urlImport"), url = inp.value.trim();
  if (!url) { toast("先粘贴链接", "err"); return; }
  await act(btn || $("urlBtn"), async () => {
    const r = await api("/api/import-url", "POST", {url, line: $("urlLine").value.trim() || "url", process: $("urlProc").checked});
    inp.value = ""; toast(`已采集 #${r.id}${r.job_id ? ", 下载处理已启动" : ""}`, "ok");
    await pollJobs(); await loadLibrary();
  });
}
function qaTag(qa) {
  return qa?.ok === true ? '<span class="tag ok">通过</span>' : qa?.ok === false ? `<span class="tag err" title="${esc((qa.problems || []).join(" / "))}">异常</span>` : '<span class="tag">未检测</span>';
}
async function loadLibrary() {
  if (view !== "library") return;
  const seq = ++_libSeq, qs = new URLSearchParams({limit: "80"});
  if ($("libq")?.value.trim()) qs.set("q", $("libq").value.trim());
  if ($("libline")?.value.trim()) qs.set("line", $("libline").value.trim());
  if ($("liborigin")?.value) qs.set("origin", $("liborigin").value);
  qs.set("require_file", $("libHasFile")?.checked ? "true" : "false");
  try {
    const data = await api("/api/library?" + qs);
    if (seq !== _libSeq) return;
    libItems = data.items || [];
    $("libCount").textContent = `${libItems.length}${data.total > libItems.length ? " / " + data.total : ""} 条`;
    setHtml($("libBody"), libItems.length ? libItems.map(it => {
      const m = it.media || {};
      return `<tr class="click" onclick="openItem(${it.id})">
        <td style="width:88px">${it.cover_path_url ? `<img class="mini" src="${esc(it.cover_path_url)}" loading="lazy" alt="">` : `<div class="mini"></div>`}</td>
        <td><div class="b clamp2">${esc(itemTitle(it))}</div>
          <div class="faint small truncate" style="max-width:440px">#${it.id} · ${esc(it.uploader || it.source_name || "")} · ${esc(it.platform || "")} · ${fmtDur(it.duration)}</div></td>
        <td>${lineTag(it.line)}</td>
        <td class="faint small num">${m.width ? `${m.width}×${m.height}` : "—"}</td>
        <td>${qaTag(it.qa)}</td>
        <td>${it.clip_count ? `<span class="tag vio">${it.clip_count} 条</span>` : '<span class="faint">—</span>'}</td>
        <td>${stTag(it.status)}</td>
        <td onclick="event.stopPropagation()"><div class="row gap-s end">
          ${it.file_path ? `<button class="btn sm" title="进创作工坊剪短片" onclick="go('studio','${it.id}')">${ic("scissors", "sm")}剪辑</button>` : `<span class="faint small" title="本地文件不在了, 不能剪辑">无文件</span>`}
          <button class="btn sm ghost icon" title="重新探测媒体信息 / 质检 / 索引" onclick="refreshAsset(${it.id},this)">${ic("refresh", "sm")}</button></div></td></tr>`;
    }).join("") : `<tr><td colspan="8"><div class="empty">${ic("folder")}<span>没有匹配的素材</span></div></td></tr>`);
  } catch (e) { toast(e.message, "err"); }
}
async function refreshAsset(id, btn) {
  await act(btn, async () => { await api(`/api/items/${id}/refresh-asset`, "POST"); toast("资产信息已刷新", "ok"); await loadLibrary(); });
}
async function refreshAssetsAll(btn) {
  await act(btn, async () => { const r = await api("/api/assets/refresh", "POST"); toast("索引重建已启动, 进度见任务中心", "ok"); await pollJobs(); return r; });
}

/* ═══ 创作工坊 ═══ */
let studioItem = null, studioPlanData = null;
VIEWS.studio = {
  title: "创作工坊", icon: "scissors", sub: "证据包 → AI 选段 → 本地确定性渲染 → 转成发布稿",
  async render(arg) {
    const id = +(arg || 0);
    if (!id) {
      studioItem = null;
      $("view").innerHTML = `<div class="page"><div class="page-h"><p>选一条母素材开始二创。LLM 只能引用真实的字幕 / 场景证据来选段，本地校验器拒绝越界和重叠的时间段，再由 ffmpeg 按固定命令渲染。</p></div>
        <div class="pick-grid" id="studioPick"><div class="faint">加载中…</div></div></div>`;
      try {
        const d = await api("/api/library?limit=100&require_file=true");
        $("studioPick").innerHTML = (d.items || []).filter(x => x.file_path).map(it => `<div class="pick-card" onclick="go('studio','${it.id}')">
          <div class="cover">${it.cover_path_url ? `<img src="${esc(it.cover_path_url)}" loading="lazy" alt="">` : `<div class="ph">${ic("film", "lg")}</div>`}</div>
          <div class="bd"><div class="b clamp2">${esc(itemTitle(it))}</div>
            <div class="faint small">#${it.id} · ${fmtDur(it.duration)} · ${esc(lineLabel(it.line))}${it.clip_count ? ` · 已剪 ${it.clip_count}` : ""}</div></div></div>`).join("")
          || `<div class="empty" style="grid-column:1/-1">${ic("film")}<span>还没有可剪辑的素材（需要本地文件还在）</span><button class="btn" onclick="go('library')">去素材库</button></div>`;
      } catch (e) { $("studioPick").textContent = e.message; }
      return;
    }
    $("view").innerHTML = `<div class="page"><div id="studioBody"><div class="faint">加载中…</div></div></div>`;
    try {
      studioItem = await api(`/api/items/${id}`); studioPlanData = null;
      drawStudio(studioItem); loadClips(id);
    } catch (e) { $("studioBody").innerHTML = `<div class="empty">${ic("alert")}<span>${esc(e.message)}</span><button class="btn" onclick="go('studio')">重新选择</button></div>`; }
  },
  refresh() { if (studioItem) return loadClips(studioItem.id); },
};
function drawStudio(it) {
  const m = it.media || {};
  setCrumb(`#${it.id} ${itemTitle(it)}`);
  $("studioBody").innerHTML = `<div class="studio">
    <div class="col gap-l">
      <div class="card"><div class="card-b row top">
        ${it.cover_path_url ? `<img src="${esc(it.cover_path_url)}" class="mini lg" alt="">` : `<div class="mini lg"></div>`}
        <div class="grow col gap-s"><b style="font-size:14px">${esc(itemTitle(it))}</b>
          <div class="faint small">母素材 #${it.id} · ${esc(it.uploader || it.source_name || "")} · ${fmtDur(it.duration)} · ${m.width || "?"}×${m.height || "?"}</div>
          <div class="tags">${qaTag(it.qa)}${lineTag(it.line)}${stTag(it.status)}</div></div>
        <button class="btn ghost sm" onclick="go('studio')">${ic("left", "sm")}换一条</button></div></div>
      <div class="card"><div class="card-h">剪辑参数</div><div class="card-b col">
        <div class="g3">
          <label class="field"><span class="lab">目标时长 (秒)</span><input id="clipTarget" type="number" min="5" max="600" class="input" value="60"></label>
          <label class="field"><span class="lab">画幅</span><select id="clipAspect" class="select"><option value="9:16">9:16 竖屏</option><option value="16:9">16:9 横屏</option><option value="1:1">1:1 方屏</option><option value="4:3">4:3</option></select></label>
          <label class="field"><span class="lab">短片标题 <small>可空</small></span><input id="clipTitle" class="input" maxlength="45" placeholder="空 = AI 起 / 沿用母素材"></label></div>
        <label class="field"><span class="lab">人工时间段 <small>可空; 每行 起-止(秒), 填了就跳过 AI 选段</small></span>
          <textarea id="clipSegs" class="textarea mono" rows="3" placeholder="12.5-28&#10;65-82"></textarea></label>
        <div class="row wrap">
          <button class="btn" onclick="studioEvidence(this)" title="看喂给 LLM 的字幕/场景/静音证据">${ic("search")}看证据包</button>
          <button class="btn" onclick="studioPlan(this)" title="只出选段计划, 不渲染">${ic("spark")}生成剪辑计划</button>
          <button class="btn primary" onclick="studioRender(this)">${ic("film")}渲染短片</button></div>
        <div id="studioEvidence"></div><div id="studioPlan"></div></div></div>
    </div>
    <div class="card"><div class="card-h">剪辑产物<div class="grow"></div><button class="btn ghost sm icon" title="刷新" onclick="loadClips(${it.id})">${ic("refresh", "sm")}</button></div>
      <div id="clipList"><div class="card-b faint">加载中…</div></div></div></div>`;
}
function parseSegsInput() {
  const out = [];
  for (const line of ($("clipSegs")?.value.trim() || "").split(/[\n,，;；]/)) {
    const m = line.match(/(\d+(?:\.\d+)?)\s*[-~—]\s*(\d+(?:\.\d+)?)/);
    if (m) out.push({start: +m[1], end: +m[2], reason: "人工指定"});
  }
  return out.length ? out : null;
}
function clipBody() {
  return {target_sec: +$("clipTarget").value || 60, aspect: $("clipAspect").value, title: $("clipTitle").value.trim(), segments: parseSegsInput()};
}
async function studioEvidence(btn) {
  await act(btn, async () => {
    const ev = await api(`/api/items/${studioItem.id}/evidence`, "POST"), st = ev.stats || {};
    $("studioEvidence").innerHTML = `<div class="sec"><div class="sh">证据包 <small>LLM 只能从这些真实片段里选, 不能凭空编时间点</small></div>
      <div class="tags"><span class="tag">片长 ${fmtDur(ev.duration)}</span><span class="tag">字幕 ${st.cue_count || 0} 条</span><span class="tag">场景 ${st.scene_count || 0} 个</span>
        <span class="tag">口播占比 ${Math.round((st.speech_ratio || 0) * 100)}%</span><span class="tag">静音占比 ${Math.round((st.silence_ratio || 0) * 100)}%</span></div>
      <div class="log" style="max-height:170px">${(ev.cues || []).slice(0, 12).map(c => `[${c.start}-${c.end}] ${esc(c.text)}`).join("\n") || "没有字幕证据"}</div></div>`;
  });
}
function drawPlan(plan) {
  studioPlanData = plan;
  $("studioPlan").innerHTML = `<div class="sec"><div class="sh">剪辑计划 <small>${esc(plan.summary || "")}</small></div>
    <b>${esc(plan.title || "未命名")}</b>
    <div>${(plan.segments || []).map((s, i) => `<div class="seg-li"><span class="tag sq">${i + 1}</span><code>${s.start}s → ${s.end}s</code><span class="faint small grow">${esc(s.reason || "")}</span></div>`).join("")}</div>
    <div class="faint small">合计 ${fmtDur(plan.total_duration)} · 已通过本地时间线校验</div></div>`;
}
async function studioPlan(btn) {
  await act(btn, async () => { const r = await api(`/api/items/${studioItem.id}/clip-plan`, "POST", clipBody()); drawPlan(r.plan); toast("剪辑计划已生成", "ok"); });
}
async function studioRender(btn) {
  await act(btn, async () => {
    await api(`/api/items/${studioItem.id}/clips`, "POST", clipBody());
    toast("渲染任务已启动, 完成后产物出现在右侧", "ok"); await pollJobs();
  });
}
async function loadClips(id) {
  if (!studioItem || studioItem.id !== +id || view !== "studio") return;
  try {
    const {clips} = await api(`/api/items/${id}/clips`);
    setHtml($("clipList"), clips.length ? clips.map(c => { const qa = c.qa || {};
      return `<div class="item-li">${c.cover_path ? `<img src="${esc(c.cover_url)}" class="mini lg" style="cursor:pointer" alt="" onclick="openLb('${esc(c.video_url)}')">` : `<div class="mini lg"></div>`}
        <div class="grow col gap-s"><b class="truncate">${esc(c.title || "未命名剪辑")}</b>
          <div class="faint small">#${c.id} · ${esc(c.aspect)} · ${fmtDur((c.plan || {}).total_duration || (c.end_sec - c.start_sec))} · ${fmtAgo(c.created_at)}</div>
          <div class="tags">${qaTag(qa)}<span class="tag">${esc(c.status)}</span><span class="tag">${qa.width || "?"}×${qa.height || "?"}</span></div></div>
        <div class="col gap-s"><button class="btn sm" onclick="openLb('${esc(c.video_url)}')">${ic("play", "sm")}预览</button>
          <button class="btn sm primary" title="复制成一条本地稿件, 走字幕/元数据处理后进待发布" onclick="clipPublish(${c.id},this)">转发布</button></div></div>`; }).join("")
      : `<div class="empty">${ic("film")}<span>还没有剪辑产物</span></div>`);
  } catch (e) { toast(e.message, "err"); }
}
async function clipPublish(cid, btn) {
  await act(btn, async () => {
    const r = await api(`/api/clips/${cid}/publish-item`, "POST");
    toast(`已转为发布稿件 #${r.item_id}, 正在补全字幕 / 元数据`, "ok"); await pollJobs();
  });
}
