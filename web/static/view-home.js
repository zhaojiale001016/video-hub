/* 总览 + 数据运营 + 全局动作(轮询/批量下载/批量发布/巡检/调和/清理/验证码)。 */

/* ═══ 全局动作 ═══ */
function downloadJobRunning() {
  return J.jobs.find(j => j.status === "running" && String(j.name || "").split(":")[0].split("-")[0] === "download");
}
function noteDownloadJobRunning() {
  const j = downloadJobRunning();
  if (!j) return false;
  toast(`${jobTitle(j.name)}正在跑，重复点击不会套用新设置；等本轮结束后再启动`);
  go("jobs", j.id);
  return true;
}
async function confirmDownloadGate() {
  if (!S.download_gate) return true;
  return await ask({
    title: "ready库存已满",
    body: `当前库存 ${S.download_gate}。批量/自动下载只会续跑已下载半成品，不会继续进新稿；可先发布/清理库存，或调高 ready 库存上限。仍要启动吗？`,
    ok: "仍启动", cancel: "取消",
  });
}
async function doAutoDownload(btn) {
  if (noteDownloadJobRunning() || !await confirmDownloadGate()) return;
  await act(btn, async () => { await api("/api/auto-download", "POST"); toast("今日自动下载已启动: 先轮询再下载加工", "ok"); await pollJobs(); });
}
async function doPoll(btn) { await act(btn, async () => { await api("/api/poll", "POST"); toast("轮询已启动", "ok"); await pollJobs(); }); }
async function doDownloadAll(btn) {
  if (noteDownloadJobRunning() || !await confirmDownloadGate()) return;
  await act(btn, async () => { await api("/api/download", "POST"); toast("批量下载加工已启动", "ok"); await pollJobs(); });
}
async function doPlatformMetaBackfill(btn) {
  if (!await ask({title: "补齐待发布库存的分平台文案？", body: "会用 LLM 按抖音/快手/视频号分别改写标题、简介和标签；B站主稿沿用通用文案；已经人工写好的平台版本不会被覆盖。", ok: "开始补齐"})) return;
  await act(btn, async () => { await api("/api/platform-meta/backfill", "POST"); toast("分平台文案补齐已启动", "ok"); await pollJobs(); });
}
async function doPublishAll(schedule, btn) {
  const n = counts.ready || 0;
  if (!await ask(schedule ? {title: `给 ${n} 条待发布稿件错峰定时？`, body: "按「设置 → 限额与调度」里的定时档位逐条排期，受每日投稿限额约束。片库分集不参与。", ok: "开始排期"}
    : {title: `立即发布全部待发布稿件（${n} 条）？`, body: "按质量打分从高到低投递，到每日投稿限额为止。片库分集不参与。", ok: "开始发布"})) return;
  await act(btn, async () => { await api(`/api/publish-all?schedule=${!!schedule}`, "POST"); toast(schedule ? "错峰发布已启动" : "批量发布已启动", "ok"); await pollJobs(); });
}
async function doVerify(btn) {
  await act(btn, async () => {
    const r = await api("/api/verify", "POST"), dead = (r.results || []).filter(x => x.alive === false).length;
    toast(`巡检完成: ${(r.results || []).length} 条, ${dead} 条失效`, dead ? "err" : "ok"); await refreshAll();
  });
}
async function doReconcile(btn) {
  await act(btn, async () => {
    const r = await api("/api/reconcile", "POST");
    toast(`调和完成: 清残留 ${(r.orphans || []).length} · 中途态 ${(r.stuck_downloaded || []).length}`, "ok"); await refreshAll();
  });
}
async function doCleanup(btn) {
  if (!await ask({title: "清理本地文件？", body: "清理孤儿目录、已跳过条目、超过 7 天的失败条目的本地文件。不影响数据库里的去重记录。", ok: "清理", danger: true})) return;
  await act(btn, async () => { const r = await api("/api/cleanup?days=7", "POST"); toast(`清理完成: 释放 ${r.freed_gb} GB`, "ok"); await refreshAll(); });
}
function openVerifyCode() { $("vcCode").value = ""; openModal("vcModal"); setTimeout(() => $("vcCode").focus(), 80); }
async function submitVerifyCode() {
  try {
    const r = await api("/api/verify-code", "POST", {code: $("vcCode").value.trim()});
    if (r.ok) { closeModal("vcModal"); toast("验证码已送达投递进程", "ok"); }
    else toast(r.error || "验证码格式不对", "err");
  } catch (e) { toast(e.message, "err"); }
}

/* ═══ 总览 ═══ */
let _auto = null, _autoAt = 0;
VIEWS.dashboard = {
  title: "总览", icon: "home", sub: "流水线现在什么状态、有什么需要你处理",
  render() {
    $("view").innerHTML = `<div class="page">
      <div class="funnel" id="dashFunnel"></div>
      <div class="dash">
        <div class="col gap-l">
          <div class="card"><div class="card-h">需要你处理 <small id="dashTodoN"></small></div><div id="dashTodo"></div></div>
          <div class="card"><div class="card-h">任务 <small id="dashJobsN"></small><div class="grow"></div><a class="btn ghost sm" onclick="go('jobs')">任务中心</a></div><div id="dashJobs"></div></div>
          <div class="card"><div class="card-h">快捷操作</div><div class="card-b"><div class="acts">
            <button class="act" onclick="doAutoDownload(this)"><b>${ic("play")}今日自动下载</b><span>轮询全部源 → 按每日额度与库存闸门下载加工</span></button>
            <button class="act" onclick="doPoll(this)"><b>${ic("rss")}轮询订阅源</b><span>拉取全部启用源的新视频</span></button>
            <button class="act" onclick="doDownloadAll(this)"><b>${ic("download")}下载加工</b><span>下载 → 字幕 → 配音 → 元数据; 受每日额度与库存闸门约束</span></button>
            <button class="act" onclick="doPublishAll(false,this)"><b>${ic("send")}发布全部</b><span>按每日限额把待发布投出去</span></button>
            <button class="act" onclick="doPublishAll(true,this)"><b>${ic("clock")}错峰定时</b><span>按定时档位给待发布排期</span></button>
            <button class="act" onclick="doPlatformMetaBackfill(this)"><b>${ic("doc")}补齐分平台文案</b><span>按平台重写标题/简介/标签，保留人工版本</span></button>
            <button class="act" onclick="openImport()"><b>${ic("plus")}新建本地稿件</b><span>上传自己的原创视频</span></button>
            <button class="act" onclick="go('library')"><b>${ic("link")}采集单个链接</b><span>粘贴任意视频链接入队</span></button>
            <button class="act" onclick="openVerifyCode()"><b>${ic("msg")}投喂验证码</b><span>平台短信验证时送给投递进程</span></button>
          </div></div></div>
        </div>
        <div class="col gap-l">
          <div class="card"><div class="card-h">今日配额与资源</div><div class="card-b col" id="dashQuota"></div></div>
          <div class="card"><div class="card-h">变现机会 <small>B站活动雷达</small><div class="grow"></div><a class="btn ghost sm" onclick="go('settings')">匹配词</a></div><div class="card-b" id="dashMissions"><span class="faint">加载中…</span></div></div>
          <div class="card"><div class="card-h">平台登录态<div class="grow"></div><a class="btn ghost sm" onclick="go('platforms')">管理</a></div><div class="card-b" id="dashLogin"></div></div>
          <div class="card"><div class="card-h">自动化<div class="grow"></div><a class="btn ghost sm" onclick="go('settings')">设置</a></div><div class="card-b" id="dashAuto"></div></div>
          <div class="card"><div class="card-h">维护</div><div class="card-b row wrap">
            <button class="btn" onclick="doVerify(this)" title="核对已发稿件是否仍在线, 下架/退回会标出">${ic("shield")}巡检存活</button>
            <button class="btn" onclick="doReconcile(this)" title="清理已发布残留文件, 报告卡在中途态的条目">${ic("tool")}调和残留</button>
            <button class="btn" onclick="doCleanup(this)" title="清理孤儿目录 / 已跳过 / 超期失败条目的本地文件">${ic("trash")}清理文件</button></div></div>
        </div>
      </div></div>`;
    drawDash(); drawDashJobs(); loadAuto(); loadMissionOps();
  },
  onStats() { drawDash(); loadAuto(); },      // loadAuto 随 stats 刷新重渲: 首屏竞态自愈
  onJobs: () => drawDashJobs(),
};
function drawDash() {
  if (view !== "dashboard") return;
  const stage = (st, tab, n, sub) => `<div class="stage" onclick="go('queue','${tab}')"><div class="k"><i class="dot ${STATUS[st][1]}"></i>${STATUS[st][0]}</div>
    <div class="v">${n ?? 0}</div><div class="s">${sub}</div></div>`;
  const lc = S.local_counts || {};
  setHtml($("dashFunnel"),
    stage("new", "new", counts.new, "等待下载") + stage("downloaded", "new", counts.downloaded, counts.downloaded ? "下载完, 加工中 / 待续跑" : "下载后的加工") +
    stage("ready", "ready", counts.ready, lc.ready ? `其中本地原创 ${lc.ready} 条` : "审核后可投递") +
    stage("published", "published", counts.published, `今日 ${S.published_today ?? 0} 条`) +
    stage("failed", "failed", counts.failed, "可重试或补投") + stage("skipped", "skipped", counts.skipped, "保留去重记录"));

  // 待办: 只列真正需要人介入的事, 按严重程度排
  const todo = [];
  for (const [p, ok] of loginList()) if (ok === false)
    todo.push(["err", `${platName(p)} 登录失效`, "投到该平台的腿会失败，重新扫码即可", "去登录", "go('platforms')"]);
  if (counts.failed) todo.push(["err", `${counts.failed} 条稿件失败`, "看失败原因后重试、强制发布或跳过", "查看", "go('queue','failed')"]);
  if (S.disk_free_gb != null && S.disk_free_gb < 15) todo.push(["warn", `磁盘只剩 ${S.disk_free_gb} GB`, "低于水位会暂停下载；可清理已跳过/失败条目的文件", "清理文件", "doCleanup(this)"]);
  if (S.download_gate) todo.push(["warn", `ready库存满(${S.download_gate})`, "批量/自动下载已暂停进新稿；先发布或清理库存，也可调高 ready 库存上限。单条点名下载不受限", "去发布", "go('queue','ready')"]);
  if (counts.ready) todo.push(["info", `${counts.ready} 条待发布`, S.daily_limit && S.published_today >= S.daily_limit ? "今日投稿限额已用完，明天继续" : "审核标题/封面后发布", "去审核", "go('queue','ready')"]);
  if (S.llm_enabled === false) todo.push(["info", "LLM 未启用", "标题/简介走模板、外语字幕不会翻译", "去设置", "go('settings')"]);
  $("dashTodoN").textContent = todo.length ? `${todo.length} 项` : "";
  setHtml($("dashTodo"), todo.length ? todo.map(([c, t, d, b, on]) =>
    `<div class="todo-li"><i class="dot ${c}"></i><div class="grow"><div class="b">${esc(t)}</div><div class="small faint">${esc(d)}</div></div>
      <button class="btn sm" onclick="${on}">${b}</button></div>`).join("")
    : `<div class="empty" style="padding:28px">${ic("check")}<span>没有需要处理的事</span></div>`);

  const meter = (label, used, limit) => `<div class="meter"><div class="t"><span>${label}</span><b class="num">${used ?? 0} / ${limit || "不限"}</b></div>
    <div class="bar ${limit && used >= limit ? "full" : ""}"><i style="width:${limit ? Math.min(100, used / limit * 100) : 0}%"></i></div></div>`;
  const gateNote = S.download_gate ? `<div class="alert warn">批量下载暂停：ready库存满(${esc(S.download_gate)})。每日额度还有余量也不会继续自动进新稿；先发布/清理库存，或调高「设置 → ready库存」上限。</div>` : "";
  setHtml($("dashQuota"), meter("今日发布", S.published_today, S.daily_limit) + meter("今日批量下载", S.downloaded_today, S.daily_download_limit) +
    (S.download_ready_cap ? meter("ready库存(条)", S.ready_stock, S.download_ready_cap) : "") +
    (S.download_ready_gb_limit ? meter("ready容量(GB)", S.ready_stock_gb, S.download_ready_gb_limit) : "") + gateNote +
    `<div class="kv"><div><span>下轮轮询</span><b>${fmtPoll(S.next_poll_in)}</b></div>
      <div><span>磁盘可用</span><b class="${S.disk_free_gb < 15 ? "c-warn" : ""}">${S.disk_free_gb ?? "—"} GB</b></div>
      <div><span>下载目录占用</span><b>${S.downloads_gb ?? "—"} GB</b></div>
      <div><span>外网代理</span><b class="truncate" title="${esc(S.proxy || "")}">${S.proxy ? esc(S.proxy) : "未设置"}</b></div></div>`);
  setHtml($("dashLogin"), `<div class="tags">${loginList().map(([p, ok]) =>
    `<span class="tag ${ok === true ? "ok" : ok === false ? "err" : ""}" title="${ok === true ? "已登录" : ok === false ? "未登录, 投递会失败" : "状态未知"}">
      <i class="dot ${ok === true ? "ok" : ok === false ? "err" : ""}"></i>${esc(platName(p))}</span>`).join("") || '<span class="faint">无启用平台</span>'}</div>`);
}
function drawDashJobs() {
  if (view !== "dashboard") return;
  const run = J.jobs.filter(j => j.status === "running");
  $("dashJobsN").textContent = run.length ? `${run.length} 个在跑` : "最近";
  const hist = h => { const [n, c] = JOB_ST[h.status] || [h.status, ""];
    return `<div class="todo-li" ${h.id ? `style="cursor:pointer" onclick="go('jobs','${h.id}')"` : ""}><span class="tag ${c}">${n}</span>
      <div class="grow"><div class="b truncate">${esc(jobTitle(h.job))}</div><div class="small faint truncate">${esc(h.brief || "")}</div></div>
      <span class="tiny faint">${fmtAgo(h.t)}</span></div>`; };
  setHtml($("dashJobs"), run.length ? run.map(jobMini).join("")
    : J.history.length ? J.history.slice(0, 4).map(hist).join("") : `<div class="empty" style="padding:28px">${ic("pulse")}<span>当前没有任务在跑</span></div>`);
}
let _missionOps = null, _missionOpsAt = 0;
async function loadMissionOps() {
  if (!_missionOps || Date.now() - _missionOpsAt > 60000) {
    try { _missionOps = await api("/api/missions/opportunities"); _missionOpsAt = Date.now(); }
    catch (e) { if ($("dashMissions")) setHtml($("dashMissions"), '<span class="faint">活动雷达加载失败</span>'); return; }
  }
  if (view !== "dashboard" || !$("dashMissions")) return;
  const acts = (_missionOps.activities || []).slice(0, 5);
  if (!_missionOps.enabled) {
    setHtml($("dashMissions"), '<div class="faint small">B站活动自动匹配未开启，可在设置里打开</div>');
    return;
  }
  if (!acts.length) {
    setHtml($("dashMissions"), `<div class="empty" style="padding:20px"><span>当前没有与你内容线强相关的B站活动<br><small>已参与活动 ${_missionOps.mission_published || 0} 稿 · 近7天 ${_missionOps.mission_published_7d || 0} 稿</small></span></div>`);
    return;
  }
  setHtml($("dashMissions"), acts.map(a => {
    const rs = a.ready || [], first = rs[0];
    const lines = (a.lines || []).map(lineLabel).join(" / ");
    const state = rs.length ? `<span class="tag ok">${rs.length} 条库存候选</span>` : `<span class="tag warn">有活动无库存</span>`;
    const btn = first ? `<button class="btn sm" onclick="openItem(${first.id})">看稿件</button>` :
      `<button class="btn sm" onclick="go('queue','ready')">去库存</button>`;
    return `<div class="todo-li"><i class="dot ${rs.length ? "ok" : "warn"}"></i><div class="grow">
      <div class="b truncate">${esc(a.name)}${a.rewarded ? ' <span class="tag vio">有奖</span>' : ""}</div>
      <div class="small faint truncate">${esc(lines)} · ${esc((a.desc || "").slice(0, 42))} ${state}</div></div>${btn}</div>`;
  }).join("") + `<div class="tiny faint" style="margin-top:8px">已参与活动 ${_missionOps.mission_published || 0} 稿 · 近7天 ${_missionOps.mission_published_7d || 0} 稿<br>高置信预估；真正参加活动前仍会由 LLM 复核，避免错配蹭活动</div>`);
}
async function loadAuto() {
  if (!_auto || Date.now() - _autoAt > 60000) { try { _auto = await api("/api/settings"); _autoAt = Date.now(); } catch (e) { return; } }
  if (view !== "dashboard") return;
  const s = _auto.settings || {}, on = v => v ? '<span class="tag ok">开</span>' : '<span class="tag">关</span>';
  const f = (k, v) => `<div><span>${k}</span><b>${v}</b></div>`;
  // 配音不是「一开全开」: 标出按线关闭的例外, 悬停讲清三级判定
  const dub = _auto.dub || {}, sub = _auto.subtitles || {};
  const dubOff = Object.entries(dub.lines || {}).filter(([, v]) => v === false).map(([k]) => k);
  const dubVal = !dub.enabled ? on(false) :
    `<span class="tag ok" title="三级判定: 内容线开关 → 条目可单条指定强制/不配 → 口播过少的素材自动跳过">${esc(dub.mode || "subtitle")} · ${esc(dub.backend || "edge")}</span>` +
    (dubOff.length ? ` <small class="faint" title="已按线关闭: ${esc(dubOff.join("、"))}">${dubOff.length} 线关</small>` : "") +
    ` <small class="faint" title="片长<10s、有效口播<30字、口播覆盖率<4% 的素材自动判不适合跳过">自动适配</small>`;
  const subPol = Object.entries(sub.policy || {});
  const subVal = !sub.enabled ? on(false) : `<span class="tag ok">开</span>` +
    (subPol.length ? ` <small class="faint" title="${esc(subPol.map(([k, v]) => `${k}: ${v}`).join("  "))}">${subPol.length} 线定制</small>` : "");
  setHtml($("dashAuto"), `<div class="kv">
    ${f("自动轮询", s.auto_poll_interval_min ? `每 ${s.auto_poll_interval_min} 分钟` : "关")}
    ${f("轮询后自动下载", on(s.auto_download_after_poll))}
    ${f("闲时下载窗口", s.idle_window ? esc(s.idle_window) : "全天")}
    ${f("仅工作日", on(s.auto_workdays_only))}
    ${f("中文字幕", subVal)}${f("TTS 配音", dubVal)}
    ${f("LLM 元数据", on(S.llm_enabled))}${f("发布后删文件", on(s.delete_after_publish))}</div>`);
}

/* ═══ 数据运营: 日历 + 指标回流 + 选题建议 ═══ */
VIEWS.insights = {
  title: "数据", icon: "chart", sub: "发布日历 · 效果回流 · 下周选题建议",
  async render() {
    $("view").innerHTML = `<div class="page">
      <div class="page-h"><p>把「发出去」变成「越发越准」：平台 / 内容线 / 标题风格的效果对比，和基于历史表现的下周动作建议。</p><div class="grow"></div>
        <button class="btn" onclick="doVerify(this)">${ic("shield")}立即巡检并回流数据</button></div>
      <div class="kpis" id="insKpis"></div>
      <div class="cols2">
        <div class="col gap-l"><div class="card"><div class="card-h">下周建议 <small>LLM 优先, 规则兜底</small></div><div class="card-b" id="insSuggest"><span class="faint">加载中…</span></div></div>
          <div class="card"><div class="card-h">发布日历 <small>定时稿与近期已发</small></div><div class="card-b" id="insCal"><span class="faint">加载中…</span></div></div></div>
        <div class="col gap-l"><div class="card"><div class="card-h">维度对比</div><div class="card-b col" id="insAgg"><span class="faint">加载中…</span></div></div>
          <div class="card"><div class="card-h">Top 稿件</div><div id="insTop"><div class="card-b faint">加载中…</div></div></div></div>
      </div></div>`;
    try {
      // 建议可能跑 LLM, 不阻塞 KPI/日历/对比先出屏; 后端另有 6h 缓存
      const [ov, cal] = await Promise.all([api("/api/analytics/overview"), api("/api/calendar")]);
      drawInsights(ov, {suggestions: ["正在分析历史表现并生成建议…"], llm: false}, cal);
      api("/api/analytics/suggestions").then(sg => { if ($("insSuggest")) drawSuggest($("insSuggest"), sg); })
        .catch(() => { if ($("insSuggest")) setHtml($("insSuggest"), '<span class="faint">建议生成失败, 点巡检后重试</span>'); });
    } catch (e) { toast(e.message, "err"); }
  },
  refresh(soft) { if (!soft) return this.render(); },
};
function drawSuggest(el, sg) {
  setHtml(el, `<ol class="suggest">${(sg.suggestions || []).map(x => `<li>${esc(x)}</li>`).join("")}</ol>
    <div class="faint small" style="margin-top:10px">样本 ${sg.sample_size || 0} · ${sg.llm ? "LLM 已参与" : "LLM 不可用, 使用规则兜底"}${sg.cached ? " · 缓存" : ""}</div>`);
}
function aggTable(title, obj) {
  const rows = Object.entries(obj || {});
  return `<div><div class="b small" style="margin-bottom:6px">${title}</div>${rows.length ? `<table class="table"><thead><tr><th></th><th>条数</th><th>播放</th><th>均播</th><th>互动率</th></tr></thead><tbody>
    ${rows.map(([k, a]) => `<tr><td>${esc(k)}</td><td class="num">${a.count}</td><td class="num">${fmtNum(a.views)}</td><td class="num">${fmtNum(a.avg_view)}</td><td class="num">${(a.avg_er * 100).toFixed(1)}%</td></tr>`).join("")}</tbody></table>` : '<div class="faint small">暂无数据</div>'}</div>`;
}
function drawInsights(ov, sg, cal) {
  const bp = Object.values(ov.by_platform || {}), views = bp.reduce((a, x) => a + (x.views || 0), 0), likes = bp.reduce((a, x) => a + (x.likes || 0), 0);
  setHtml($("insKpis"), [["回流样本", ov.rows?.length || 0, "稿件 × 平台 的最新快照"], ["总播放", fmtNum(views), "已接入平台合计"],
    ["总点赞", fmtNum(likes), "B站等可抓取指标"], ["建议来源", sg.llm ? "LLM" : "规则", sg.llm ? "模型生成" : "无模型时的本地规则"]]
    .map(([k, v, s]) => `<div class="card kpi"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${s}</div></div>`).join(""));
  drawSuggest($("insSuggest"), sg);
  const days = {};
  (cal.items || []).forEach(it => { const d = new Date((it.when || 0) * 1000).toLocaleDateString("zh-CN", {month: "numeric", day: "numeric", weekday: "short"}); (days[d] ||= []).push(it); });
  setHtml($("insCal"), Object.keys(days).length ? Object.entries(days).map(([d, arr]) => `<div class="cal-day"><div class="cd">${esc(d)}</div>
    ${arr.map(it => `<div class="cal-row" onclick="openItem(${it.id})"><span class="tag ${it.status === "published" ? "vio" : "info"}">${it.status === "published" ? "已发" : "定时"}</span>
      <b class="num">${fmtTime(it.when)}</b><span class="grow truncate">${esc(it.title || it.orig_title || "")}</span><span class="faint small">${esc(lineLabel(it.line))}</span></div>`).join("")}</div>`).join("")
    : '<div class="empty" style="padding:24px"><span>近期没有定时或发布记录</span></div>');
  setHtml($("insAgg"), aggTable("按平台", ov.by_platform) + aggTable("按内容线", ov.by_line) + aggTable("按标题风格", ov.by_title_style) + aggTable("按封面风格", ov.by_cover_style));
  setHtml($("insTop"), (ov.top || []).length ? `<table class="table"><thead><tr><th>稿件</th><th>平台</th><th>播放</th><th>赞</th><th>互动率</th></tr></thead><tbody>
    ${ov.top.slice(0, 12).map(r => `<tr class="click" onclick="openItem(${r.id})"><td><b>#${r.id}</b> ${esc((r.title || "").slice(0, 34))}<div class="faint tiny">${esc(r.line)} · ${esc(r.title_style)}</div></td>
      <td>${esc(platName(r.platform))}</td><td class="num">${fmtNum(r.view)}</td><td class="num">${fmtNum(r.like)}</td><td class="num">${(r.er * 100).toFixed(1)}%</td></tr>`).join("")}</tbody></table>`
    : '<div class="empty" style="padding:24px"><span>还没有回流指标。先点右上角巡检, 或等自动轮询。</span></div>');
}
