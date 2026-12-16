/* 任务中心: 左列表(进行中 + 历史) / 右详情(当前条目、涉及条目、完整日志、结果)。
   操作: 终止(安全) / 强制终止 / 跳过当前条目 / 重新运行 / 复制日志; 详情里的条目可直接打开或重试。 */

const JOB_ST = {running: ["进行中", "run"], done: ["完成", "ok"], error: ["失败", "err"], cancelled: ["已终止", "warn"], interrupted: ["被中断", "warn"]};
function jobStTag(s, stopping) {
  if (s === "running" && stopping) return `<span class="tag warn"><i class="dot warn"></i>${stopping === "skip" ? "正在跳过当前条目" : stopping === "force" ? "强制终止中" : "正在终止"}</span>`;
  const [n, c] = JOB_ST[s] || [s, ""];
  return `<span class="tag ${c}"><i class="dot ${s === "running" ? "live" : c}"></i>${n}</span>`;
}
// 在跑任务此刻在干什么: 优先当前条目的实时阶段, 否则最后一行日志
function jobNow(j) {
  const ids = [j.item?.id, ...(j.items || []).slice().reverse()].filter(Boolean);
  const id = ids.find(i => J.progress[i]), p = id && J.progress[id];
  if (p) return {id, text: `#${id} ${p.stage}${p.pct != null ? " " + Math.round(p.pct * 100) + "%" : ""}${p.detail ? " · " + p.detail : ""}`, pct: p.pct};
  return {id: j.item?.id, text: (j.log || []).slice(-1)[0] || "启动中…", pct: null};
}
function jobBatch(j) { return j.item && j.item.total > 1 ? `${j.item.idx}/${j.item.total}` : ""; }
// 任务小卡(总览「进行中」用): 标题 + 实时阶段 + 进度条 + 终止/详情
function jobMini(j) {
  const now = jobNow(j), bt = jobBatch(j);
  return `<div class="mini-job"><div class="row"><i class="dot live"></i><b class="grow truncate">${esc(jobTitle(j.name))}</b>
      ${bt ? `<span class="tag run num">${bt}</span>` : ""}${j.stopping ? jobStTag("running", j.stopping) : ""}
      <button class="btn sm ghost" onclick="go('jobs','${j.id}')">详情</button>
      <button class="btn sm danger" onclick="jobCancel('${j.id}')" title="终止任务">${ic("stop", "sm")}终止</button></div>
    <div class="small muted truncate">${esc(now.text)}</div>
    <div class="bar ${now.pct == null ? "ind" : ""}"><i style="${now.pct != null ? `width:${Math.round(now.pct * 100)}%` : ""}"></i></div></div>`;
}

/* ═══ 任务操作 ═══ */
async function jobCancel(id) {
  const j = J.jobs.find(x => x.id === id);
  if (!await ask({title: `终止「${jobTitle(j?.name || id)}」？`, ok: "终止任务", danger: true,
    body: "下载 / 转写 / 烧录等会立即停止，条目原样留在队列里（不记失败）。\n如果正在向平台上传，会等这条平台腿出结果后再停，避免留下半截稿件。"})) return;
  await act(null, async () => {
    const r = await api(`/api/jobs/${id}/cancel`, "POST", {});
    toast(r.waiting_upload ? "已请求终止：正在上传的平台腿跑完后停止" : "已请求终止", "ok");
    await pollJobs();
  });
}
async function jobForce(id) {
  if (!await ask({title: "强制终止？", ok: "强制终止", danger: true,
    body: "会连正在上传的进程 / 浏览器一起杀掉。\n平台侧可能留下半截稿件或草稿，需要你到平台后台自行确认并处理。"})) return;
  await act(null, async () => { await api(`/api/jobs/${id}/cancel`, "POST", {force: true}); toast("已强制终止", "ok"); await pollJobs(); });
}
async function jobSkipItem(id) {
  const j = J.jobs.find(x => x.id === id);
  if (!await ask({title: `跳过当前条目${j?.item?.id ? ` #${j.item.id}` : ""}？`, ok: "跳过这一条",
    body: "本轮不再处理它（状态留在队列，下次还会轮到），任务接着跑下一条。"})) return;
  await act(null, async () => { await api(`/api/jobs/${id}/skip-item`, "POST"); toast("已请求跳过当前条目", "ok"); await pollJobs(); });
}
// 结束的任务能否原样再跑一次: 内部名 → 对应的启动接口
function jobRerunPath(name) {
  const [fam, arg = ""] = String(name).split(":");
  if (name === "download") return "/api/download";
  if (name === "download:auto") return "/api/auto-download";
  if (name === "publish-all") return "/api/publish-all?schedule=false";
  if (name === "poll") return "/api/poll";
  if (name === "assets:refresh") return "/api/assets/refresh";
  if (!/^\d+$/.test(arg)) return "";
  return {download: `/api/items/${arg}/download`, import: `/api/items/${arg}/process`, publish: `/api/items/${arg}/publish`}[fam] || "";
}
async function jobRerun(name) {
  const path = jobRerunPath(name);
  if (!path) return;
  if (!await ask({title: `重新运行「${jobTitle(name)}」？`, ok: "重新运行"})) return;
  await act(null, async () => {
    const r = await api(path, "POST");
    toast("已启动", "ok"); await pollJobs();
    if (r.job_id) go("jobs", r.job_id);
  });
}

/* ═══ 视图 ═══ */
let jobSel = "", jobFilter = "all", jobD = null, _jobSeq = 0, _jobShell = "", _jobAuto = true;
VIEWS.jobs = {
  title: "任务", icon: "pulse", sub: "进行中与历史 · 可终止 / 跳过当前条目 / 看完整日志",
  badge: () => activeCount() ? {n: activeCount(), cls: "run"} : null,
  itemIds: () => (jobD?.items || []).map(x => x.id),
  render(arg) {
    jobSel = arg || ""; jobD = null; _jobShell = ""; _jobAuto = !arg;
    $("view").innerHTML = `<div class="jobs">
      <div class="job-list"><div class="hd">
          <div class="seg" id="jobFilters"></div>
          <div class="small faint">同族任务串行：同一时间只跑一个下载类、一个发布类任务。</div></div>
        <div class="ls" id="jobLs"></div></div>
      <div class="job-detail" id="jobDetail"></div></div>`;
    loadHistory().then(drawJobList);
    drawJobList(); loadJobDetail();
  },
  rearg(arg) { jobSel = arg || ""; _jobAuto = !arg; drawJobList(); loadJobDetail(); },
  refresh: () => loadHistory().then(() => { drawJobList(); return loadJobDetail(); }),
  onJobs() { drawJobList(); if (!jobD || jobD.status === "running" || jobD.id !== jobSel) loadJobDetail(); },
};
// 列表行 = 内存里的任务(在跑的 + 本次启动以来的) ∪ 落盘历史(重启后仍在)
function jobRows() {
  const mem = J.jobs.map(j => ({id: j.id, name: j.name, status: j.status, ts: j.ts, ended: j.ended, j,
    brief: typeof j.result === "string" ? j.result : ""}));
  const seen = new Set(mem.map(r => r.id));
  const hist = J.history.filter(h => !h.id || !seen.has(h.id)).map(h => ({id: h.id || "", name: h.job, status: h.status, ts: h.t - (h.dur || 0),
    ended: h.t, brief: h.brief || "", hist: true}));
  // 落盘历史里有摘要, 内存任务优先用它
  const briefOf = Object.fromEntries(J.history.filter(h => h.id).map(h => [h.id, h.brief || ""]));
  mem.forEach(r => { if (!r.brief && briefOf[r.id]) r.brief = briefOf[r.id]; });
  return mem.concat(hist).filter(r => jobFilter === "all" || (jobFilter === "bad" ? ["error", "interrupted"].includes(r.status) : r.status === jobFilter));
}
function jobSetFilter(f) { jobFilter = f; drawJobList(); }
function jobPick(id) { if (id) go("jobs", id); }
function drawJobList() {
  if (view !== "jobs") return;
  const all = J.jobs.length + J.history.filter(h => !h.id || !J.jobs.some(j => j.id === h.id)).length;
  setHtml($("jobFilters"), [["all", "全部", all], ["running", "进行中", activeCount()], ["bad", "失败", ""], ["cancelled", "已终止", ""]].map(([k, n, c]) =>
    `<a class="${k === jobFilter ? "on" : ""}" onclick="jobSetFilter('${k}')">${n}${c !== "" ? `<span class="n">${c}</span>` : ""}</a>`).join(""));
  const rows = jobRows();
  // 没有手动选过时自动选中: 优先在跑的任务(后来才启动的也会被自动带到), 否则最近一条
  if (!jobSel || _jobAuto) {
    const pick = rows.find(r => r.status === "running") || (!jobSel ? rows.find(r => r.id) : null);
    if (pick && pick.id && pick.id !== jobSel) { jobSel = pick.id; _jobAuto = true; loadJobDetail(); }
  }
  const li = r => {
    const now = r.status === "running" ? jobNow(r.j) : null, bt = r.j ? jobBatch(r.j) : "";
    return `<div class="job-li ${r.id && r.id === jobSel ? "on" : ""}" ${r.id ? `onclick="jobPick('${r.id}')"` : `style="cursor:default" title="较早的历史记录, 没有保存详情"`}>
      <div class="t">${jobStTag(r.status, r.j?.stopping)}<span class="grow truncate">${esc(jobTitle(r.name))}</span>
        ${bt ? `<span class="tag run num">${bt}</span>` : ""}<span class="tiny faint">${r.status === "running" ? fmtSpan(Date.now() / 1000 - r.ts) : fmtAgo(r.ended || r.ts)}</span></div>
      <div class="d">${esc(now ? now.text : r.brief || (r.ended && r.ts ? "耗时 " + fmtSpan(r.ended - r.ts) : ""))}</div>
      ${now ? `<div class="bar ${now.pct == null ? "ind" : ""}"><i style="${now.pct != null ? `width:${Math.round(now.pct * 100)}%` : ""}"></i></div>` : ""}</div>`;
  };
  const run = rows.filter(r => r.status === "running"), rest = rows.filter(r => r.status !== "running");
  setHtml($("jobLs"), rows.length ? (run.length ? `<div class="job-sep">进行中 · ${run.length}</div>` + run.map(li).join("") : "") +
    (rest.length ? `<div class="job-sep">历史</div>` + rest.map(li).join("") : "")
    : `<div class="empty">${ic("pulse")}<span>${jobFilter === "all" ? "还没有任务记录" : "没有符合筛选的任务"}</span></div>`);
}
async function loadJobDetail() {
  if (view !== "jobs") return;
  if (!jobSel) { jobD = null; return drawJobDetail(); }
  const seq = ++_jobSeq, id = jobSel;
  try {
    const d = await api(`/api/jobs/${id}`);
    if (seq !== _jobSeq || id !== jobSel) return;
    jobD = d;
  } catch (e) { if (id === jobSel) jobD = {id, missing: true}; }
  drawJobDetail();
}
function logLine(text, t) {
  const c = /失败|错误|异常|error|Traceback/i.test(text) ? "e" : /成功|完成|→/.test(text) ? "o" : /跳过|终止|等待|重试|上限|额度/.test(text) ? "w" : "";
  return `<div class="l ${c}">${t ? `<time>${fmtClock(t)}</time>` : ""}<span>${esc(text)}</span></div>`;
}
function jobResultHtml(res) {
  if (res == null || res === "") return "";
  if (Array.isArray(res) && res.length && res.every(r => r && typeof r === "object")) {
    const keys = [...new Set(res.flatMap(r => Object.keys(r)))].slice(0, 7);
    return `<div class="table-wrap" style="max-height:320px"><table class="table"><thead><tr>${keys.map(k => `<th>${esc(k)}</th>`).join("")}</tr></thead><tbody>
      ${res.slice(0, 200).map(r => `<tr>${keys.map(k => { const v = r[k];
        return `<td class="${k === "error" && v ? "c-err" : ""}">${v === true ? "✓" : v === false ? "✗" : esc(v == null ? "" : typeof v === "object" ? JSON.stringify(v) : v)}</td>`; }).join("")}</tr>`).join("")}</tbody></table></div>`;
  }
  return `<div class="log">${esc(typeof res === "string" ? res : JSON.stringify(res, null, 1))}</div>`;
}
function drawJobDetail() {
  const box = $("jobDetail"); if (!box) return;
  const d = jobD;
  if (!d || d.missing) {
    _jobShell = "";
    box.innerHTML = `<div class="empty" style="margin-top:80px">${ic("pulse")}<span>${d?.missing ? "这条任务的详情没有保存（较早的记录或已被清理）" : "从左侧选一个任务查看详情"}</span></div>`;
    return;
  }
  if (_jobShell !== d.id) {           // 骨架只画一次: 之后的轮询只更新各分区, 不打断日志滚动/筛选输入
    _jobShell = d.id;
    box.innerHTML = `<div id="jdHead"></div><div id="jdFacts"></div><div id="jdNow"></div><div id="jdErr"></div>
      <div class="card"><div class="card-h">涉及条目 <small id="jdItemsN"></small></div><div id="jdItems"></div></div>
      <div class="card"><div class="card-h">日志 <small id="jdLogN"></small><div class="grow"></div>
          <div class="search" style="width:180px">${ic("search")}<input id="jdLogQ" class="input sm" placeholder="筛选日志" oninput="drawJobLog()"></div>
          <label class="check small"><input type="checkbox" id="jdFollow" checked>跟随最新</label>
          <button class="btn sm ghost" onclick="jobCopyLog()" title="复制完整日志">${ic("copy", "sm")}复制</button></div>
        <div class="card-b"><div class="log" id="jdLog"></div></div></div>
      <div class="card"><div class="card-h">结果</div><div class="card-b" id="jdResult"></div></div>`;
  }
  const run = d.status === "running", rerun = !run && jobRerunPath(d.name);
  setHtml($("jdHead"), `<div class="job-head"><div class="col gap-s grow"><div class="row wrap"><h2>${esc(jobTitle(d.name))}</h2>${jobStTag(d.status, d.stopping)}</div>
      <div class="small faint mono">${esc(d.name)} · ${esc(d.id)}</div></div>
    ${run && d.can_skip ? `<button class="btn" onclick="jobSkipItem('${d.id}')" title="本轮不处理当前这一条, 任务继续跑下一条">${ic("skip")}跳过当前条目</button>` : ""}
    ${run ? `<button class="btn danger" onclick="jobCancel('${d.id}')" title="安全终止: 上传中的平台腿会跑完">${ic("stop")}终止</button>
             <button class="btn ghost danger" onclick="jobForce('${d.id}')" title="连上传进程一起杀, 平台侧可能留半截稿件">强制终止</button>` : ""}
    ${rerun ? `<button class="btn" onclick="jobRerun('${esc(d.name)}')">${ic("refresh")}重新运行</button>` : ""}</div>
    ${run && d.stopping && d.stopping !== "force" && d.shielded ? `<div class="alert warn" style="margin-top:12px">已收到${d.stopping === "skip" ? "跳过" : "终止"}请求。正在向平台上传的这条腿会跑完并记账后再停，避免半截稿件；等不及可以「强制终止」。</div>` : ""}`);
  const fact = (k, v) => `<div><span>${k}</span><b title="${esc(v)}">${esc(v)}</b></div>`;
  setHtml($("jdFacts"), `<div class="facts">${fact("开始", fmtTime(d.ts))}${fact(run ? "已运行" : "耗时", fmtSpan((d.ended || Date.now() / 1000) - d.ts))}
    ${d.item?.total > 1 ? fact("批处理进度", `第 ${d.item.idx} / ${d.item.total} 条`) : ""}${fact("涉及条目", (d.items || []).length + " 条")}
    ${!run ? fact("结束", fmtTime(d.ended || d.ts)) : ""}</div>`);
  const cur = run && d.item?.id ? (d.items || []).find(x => x.id === d.item.id) : null, p = cur && (J.progress[cur.id] || cur.progress);
  setHtml($("jdNow"), cur ? `<div class="now">${cur.cover_url ? `<img class="mini lg" src="${esc(cur.cover_url)}" alt="">` : `<div class="mini lg"></div>`}
      <div class="grow col gap-s"><div class="small faint">正在处理 #${cur.id}</div><div class="b truncate">${esc(cur.title)}</div>
        <div class="prog"><span>${p ? `${esc(p.stage)}${p.pct != null ? " " + Math.round(p.pct * 100) + "%" : ""} <span class="faint">${esc(p.detail || "")}</span>` : "准备中…"}</span>
          <div class="bar ${!p || p.pct == null ? "ind" : ""}"><i style="${p && p.pct != null ? `width:${Math.round(p.pct * 100)}%` : ""}"></i></div></div></div>
      <button class="btn sm" onclick="openItem(${cur.id})">打开条目</button></div>` : "");
  setHtml($("jdErr"), d.status === "error" ? `<div class="alert">${esc(typeof d.result === "string" ? d.result : "任务失败")}</div>
    ${d.trace ? `<details style="margin-top:8px"><summary class="small faint" style="cursor:pointer">错误堆栈</summary><div class="log" style="margin-top:6px">${esc(d.trace)}</div></details>` : ""}` : "");
  // 结果数组里按条目 id 找到各自的成败, 贴到条目行上
  const byId = {}; if (Array.isArray(d.result)) d.result.forEach(r => { if (r && r.id != null) byId[r.id] = r; });
  $("jdItemsN").textContent = (d.items || []).length ? `${d.items.length} 条` : "";
  setHtml($("jdItems"), (d.items || []).length ? d.items.map(x => {
    const r = byId[x.id], pg = J.progress[x.id], pa = primaryAct(x);
    const out = pg ? `<span class="tag run">${esc(pg.stage)}${pg.pct != null ? " " + Math.round(pg.pct * 100) + "%" : ""}</span>`
      : r ? (r.skipped ? `<span class="tag warn">本轮跳过</span>` : r.error ? `<span class="tag err" title="${esc(r.error)}">本轮失败</span>` : `<span class="tag ok">本轮成功</span>`) : "";
    return `<div class="item-li">${x.cover_url ? `<img class="mini" src="${esc(x.cover_url)}" alt="" loading="lazy">` : `<div class="mini"></div>`}
      <div class="grow"><div class="b truncate">#${x.id} ${esc(x.title)}</div>
        <div class="small faint truncate">${esc(lineLabel(x.line))}${r?.error ? ` · <span class="c-err">${esc(r.error)}</span>` : x.fail_reason ? ` · ${esc(x.fail_reason)}` : ""}</div></div>
      ${out}${stTag(x.status)}
      ${pa && !run ? `<button class="btn sm" onclick="itemAct(${x.id},'${pa[0]}',this)">${pa[1]}</button>` : ""}
      <button class="btn sm ghost" onclick="openItem(${x.id})">打开</button></div>`;
  }).join("") : `<div class="empty" style="padding:24px"><span>这个任务不针对具体稿件</span></div>`);
  drawJobLog();
  setHtml($("jdResult"), run ? `<span class="faint">任务结束后显示</span>` : jobResultHtml(d.result) || `<span class="faint">无</span>`);
}
function drawJobLog() {
  const d = jobD, el = $("jdLog"); if (!d || !el) return;
  const q = ($("jdLogQ")?.value || "").trim().toLowerCase(), log = d.log || [], ts = d.log_t || [];
  const rows = log.map((t, i) => [t, ts[i]]).filter(([t]) => !q || String(t).toLowerCase().includes(q));
  $("jdLogN").textContent = q ? `${rows.length} / ${log.length} 行` : `${log.length} 行`;
  const html = rows.length ? rows.map(([t, s]) => logLine(String(t), s)).join("") : `<span class="faint">${q ? "没有匹配的日志行" : "暂无日志"}</span>`;
  if (el._h === html) return;
  setHtml(el, html);
  if ($("jdFollow")?.checked !== false) el.scrollTop = el.scrollHeight;
}
function jobCopyLog() {
  if (!jobD) return;
  copyText((jobD.log || []).map((t, i) => `${jobD.log_t?.[i] ? fmtClock(jobD.log_t[i]) + " " : ""}${t}`).join("\n"));
}
