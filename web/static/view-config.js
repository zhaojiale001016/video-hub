/* 配置三件套: 订阅源 / 平台 / 设置。
   设置项清单 SGROUPS 与后端 SETTINGS_SCHEMA 由 tests/test_frontend.py 双向核对, 增删配置项两处要一起改。 */

/* ═══ 订阅源 ═══ */
let srcFormOpen = false;
const SRC_KIND_HELP = {
  channel: ["https://www.youtube.com/@channel/videos", "频道 / 播放列表链接，yt-dlp 支持的站点都行。"],
  search: ["ytsearch5:搜索关键词", "格式 ytsearch[数量]:关键词，数量 = 每轮拉取量。"],
  douyin: ["https://www.douyin.com/user/MS4wLjAB…", "抖音用户主页需要 f2 + 抖音 cookie（设置 → 抖音源）；也可填单条视频 / 图集链接，免 cookie。"],
  rss: ["https://rsshub.app/bilibili/user/video/123456", "RSS / Atom feed；可接 RSSHub、博客、频道 feed，下方关键词与时长过滤生效。"]};
VIEWS.sources = {
  title: "订阅源", icon: "rss", sub: "频道 / 搜索词 / 抖音主页 / RSS · 轮询把新视频入库到「待下载」",
  render() {
    $("view").innerHTML = `<div class="page">
      <div class="toolbar"><span class="faint small" id="srcCount"></span><div class="grow"></div>
        <button class="btn" onclick="srcToggleForm()">${ic("plus")}添加源</button>
        <button class="btn primary" onclick="doPoll(this)">${ic("rss")}立即轮询全部</button></div>
      <div class="card ${srcFormOpen ? "" : "hidden"}" id="srcForm"><div class="card-h">添加源</div><div class="card-b col">
        <div class="g4">
          <label class="field"><span class="lab">名称 <small>字母/数字/_</small></span><input id="newsrc-name" class="input"></label>
          <label class="field"><span class="lab">类型</span><select id="newsrc-kind" class="select" onchange="srcKindHint()">
            <option value="channel">频道 channel</option><option value="search">搜索 search</option><option value="douyin">抖音 douyin</option><option value="rss">RSS / Atom</option></select></label>
          <label class="field" style="grid-column:span 2"><span class="lab">URL</span><input id="newsrc-url" class="input"></label></div>
        <div class="hint" id="srcHint"></div>
        <div class="g4">
          <label class="field"><span class="lab">内容线</span><input id="newsrc-line" list="linelist" class="input" placeholder="如 relax"></label>
          <label class="field"><span class="lab">每轮限量</span><input id="newsrc-limit" type="number" min="1" class="input" placeholder="默认"></label>
          <label class="field"><span class="lab">B站分区</span><input id="newsrc-tid" type="number" min="0" class="input" placeholder="可空"></label>
          <label class="field"><span class="lab">字幕策略</span><select id="newsrc-sub" class="select">
            <option value="">跟随内容线</option><option>always</option><option>auto</option><option>subs_only</option><option>never</option></select></label>
          <label class="field"><span class="lab">语言成本 <small>观众看懂的门槛</small></span><select id="newsrc-langcost" class="select">
            <option value="">自动判断</option><option value="low">low 低</option><option value="medium">medium 中</option><option value="high">high 高</option></select></label>
          <label class="field"><span class="lab">清晰度下限 <small>不达标宁可跳过</small></span><input id="newsrc-minh" type="number" min="0" step="1" class="input" placeholder="如 720"></label></div>
        <div class="g4" id="rssFilterBox">
          <label class="field"><span class="lab">包含关键词 <small>逗号分隔</small></span><input id="newsrc-inc" class="input" placeholder="命中任一才入库"></label>
          <label class="field"><span class="lab">排除关键词 <small>逗号分隔</small></span><input id="newsrc-exc" class="input" placeholder="标题命中则跳过"></label>
          <label class="field"><span class="lab">最短时长 (秒)</span><input id="newsrc-mind" type="number" min="0" class="input"></label>
          <label class="field"><span class="lab">最长时长 (秒)</span><input id="newsrc-maxd" type="number" min="0" class="input"></label></div>
        <div class="row end"><button class="btn" onclick="srcToggleForm()">收起</button><button class="btn primary" onclick="srcAdd(this)">${ic("plus")}添加</button></div></div></div>
      <div class="card table-wrap"><table class="table"><thead><tr><th>启用</th><th>名称</th><th>内容线</th><th>类型</th><th>地址</th><th>最近轮询</th><th>发现 / 新增 / 跳过</th><th>状态</th><th></th></tr></thead>
        <tbody id="srcBody"></tbody></table></div></div>`;
    srcKindHint();
    return loadSources();
  },
  refresh: () => loadSources(),
};
function srcToggleForm() { srcFormOpen = !srcFormOpen; $("srcForm")?.classList.toggle("hidden", !srcFormOpen); }
async function loadSources() {
  if (view !== "sources") return;
  try {
    const {sources} = await api("/api/sources");
    sources.forEach(s => s.line && linesSeen.add(s.line));
    drawLineList();
    $("srcCount").textContent = `${sources.length} 个源 · ${sources.filter(s => s.enabled).length} 个启用`;
    setHtml($("srcBody"), sources.length ? sources.map(s => {
      const h = s.health, nm = esc(s.name);
      const st = !s.enabled ? `<span class="tag">停用</span>` : h && h.error ? `<span class="tag err" title="${esc(h.error)}">出错</span>`
        : h && h.note ? `<span class="tag warn" title="${esc(h.note)}">休渔</span>`
        : h ? `<span class="tag ok">正常</span>` : `<span class="tag">未轮询</span>`;
      return `<tr class="${s.enabled ? "" : "off"}">
        <td><label class="switch"><input type="checkbox" ${s.enabled ? "checked" : ""} onchange="srcToggle('${nm}',this.checked)"><i></i></label></td>
        <td><div class="b">${nm}</div>${s.language_cost || s.min_height ? `<div class="faint tiny">${[s.language_cost ? `语言成本 ${esc(s.language_cost)}` : "", s.min_height ? `≥${s.min_height}p` : ""].filter(Boolean).join(" · ")}</div>` : ""}</td>
        <td>${lineTag(s.line)}</td><td>${esc(s.kind || "channel")}</td>
        <td style="max-width:320px"><div class="truncate faint" title="${esc(s.url || "")}">${esc(s.url || "")}</div>
          ${h && h.error ? `<div class="truncate c-err small" title="${esc(h.error)}">${esc(h.error)}</div>` :
            h && h.note ? `<div class="truncate c-warn small" title="${esc(h.note)}">${esc(h.note)}</div>` : ""}</td>
        <td class="faint">${h ? fmtAgo(h.t) : "—"}</td>
        <td class="num">${h ? `${h.found} / ${h.new} / ${h.skipped}` : "—"}</td><td>${st}</td>
        <td><button class="btn ghost icon sm" title="删除源（已入库条目不受影响）" onclick="srcDelete('${nm}')">${ic("trash", "sm")}</button></td></tr>`;
    }).join("") : `<tr><td colspan="9"><div class="empty">${ic("rss")}<span>还没有订阅源</span><button class="btn primary" onclick="srcToggleForm()">添加第一个源</button></div></td></tr>`);
  } catch (e) { toast(e.message, "err"); }
}
function srcKindHint() {
  const k = $("newsrc-kind")?.value || "channel", u = $("newsrc-url"), h = $("srcHint");
  if (!u || !h) return;
  const m = SRC_KIND_HELP[k] || SRC_KIND_HELP.channel;
  u.placeholder = m[0]; h.textContent = m[1];
  $("rssFilterBox")?.classList.toggle("hidden", k !== "rss");
}
async function srcToggle(name, on) {
  await act(null, async () => { await api(`/api/sources/${encodeURIComponent(name)}/toggle?enabled=${on}`, "POST"); toast(`${name} 已${on ? "启用" : "停用"}`, "ok"); });
  loadSources();
}
async function srcDelete(name) {
  if (!await ask({title: `删除源「${name}」？`, body: "只删订阅配置，已入库的条目不受影响。", ok: "删除", danger: true})) return;
  await act(null, async () => { await api(`/api/sources/${encodeURIComponent(name)}`, "DELETE"); toast("已删除", "ok"); await loadSources(); });
}
async function srcAdd(btn) {
  const g = id => $(id).value.trim();
  await act(btn, async () => {
    await api("/api/sources", "POST", {name: g("newsrc-name"), url: g("newsrc-url"), kind: g("newsrc-kind"), line: g("newsrc-line"),
      limit: g("newsrc-limit"), tid: g("newsrc-tid"), subtitle: g("newsrc-sub"), language_cost: g("newsrc-langcost"), min_height: g("newsrc-minh"),
      keyword_include: g("newsrc-inc"), keyword_blacklist: g("newsrc-exc"), min_duration: g("newsrc-mind"), max_duration: g("newsrc-maxd")});
    for (const id of ["newsrc-name", "newsrc-url", "newsrc-limit", "newsrc-tid", "newsrc-minh"]) $(id).value = "";
    toast("已添加, 下一轮轮询生效", "ok"); await loadSources();
  });
}

/* ═══ 平台 ═══ */
VIEWS.platforms = {
  title: "平台", icon: "send", sub: "投递矩阵 · 登录态 · 创作中心直达",
  render() {
    $("view").innerHTML = `<div class="page">
      <div class="page-h"><p>开关打开即进入投递矩阵。「创作中心」等链接在当前浏览器新开标签；「带登录态打开」用本机的自动化浏览器（已登录的那个）。</p></div>
      <div class="card" id="collCard"><div class="row"><div class="grow"><b>合集归集</b>
        <div class="faint small">发布时自动按内容归进对应合集。B站/微博/YouTube 投稿时自动建+挂；抖音/快手需先在这里把合集建出来（抖音平台强制要求合集至少带 2 个已发布同主题作品）。</div></div>
        <button class="btn sm" onclick="collPreview(this)" title="干跑分类器, 看库存稿件会归进哪些合集">预览归集</button>
        <button class="btn sm pri" onclick="collSync(this)" title="为抖音/快手创建缺失合集(浏览器自动化, 每个合集要勾同主题作品, 需一两分钟)">同步合集到平台</button></div>
        <div id="collOut" class="small" style="margin-top:6px"></div></div>
      <div class="pgrid" id="platGrid"></div></div>`;
    return loadPlats();
  },
  refresh: () => loadPlats(),
};
async function loadPlats() {
  if (view !== "platforms") return;
  try {
    plats = await api("/api/platforms"); platsReady = true;
    const LINKS = [["home", "创作中心"], ["manage", "作品管理"], ["publish", "发布页"]];
    const sorted = Object.entries(plats).map(([id, p]) => ({id, ...p})).sort((a, b) =>
      (b.enabled - a.enabled) || ((b.logged_in === true) - (a.logged_in === true)) || ((b.ok_count || 0) - (a.ok_count || 0)));
    setHtml($("platGrid"), sorted.map(p => {
      const id = esc(p.id), bili = p.id === "bilibili";
      const st = !p.enabled ? `<span class="tag">未启用</span>` : p.logged_in ? `<span class="tag ok"><i class="dot ok"></i>已登录</span>` : `<span class="tag err"><i class="dot err"></i>未登录</span>`;
      const links = LINKS.filter(([k]) => p.links?.[k]).map(([k, l]) => `<a class="btn ghost sm" href="${esc(p.links[k])}" target="_blank" rel="noopener">${l}${ic("ext", "sm")}</a>`).join("");
      const cfg = bili ? "" : `<div class="cfg">
          ${p.cover !== undefined ? `<label class="field"><span class="lab">封面来源</span>
            <select class="select sm" title="本地 = 上传本机封面; 平台推荐 = 用平台自带推荐帧" onchange="platSet('${id}','cover',this.value)">
              <option value="file" ${p.cover !== "auto" ? "selected" : ""}>本地封面</option><option value="auto" ${p.cover === "auto" ? "selected" : ""}>平台推荐</option></select></label>` : ""}
          <label class="field"><span class="lab">错峰 (分钟)</span><input type="number" min="0" class="input sm" value="${p.offset_min || 0}"
            title="该平台预约时间相对条目定时整体后移" onchange="platSet('${id}','offset_min',+this.value)"></label>
          <label class="field"><span class="lab">账号</span><input class="input sm" value="${esc(p.account || "main")}" title="cookie 文件名后缀, 换账号需重新扫码" onchange="platSet('${id}','account',this.value.trim())"></label>
          <label class="field"><span class="lab">声明</span><input class="input sm" value="${esc(p.declaration || "")}" placeholder="如: 内容由AI生成" onchange="platSet('${id}','declaration',this.value.trim())"></label>
          ${p.id === "tencent" ? `<label class="field"><span class="lab">声明原创</span>
            <select class="select sm" title="视频号创作者分成以原创声明为前提; 搬运稿勾原创会被平台处罚" onchange="platSet('${id}','declare_original',this.value)">
              <option value="auto" ${(p.declare_original || "auto") === "auto" ? "selected" : ""}>仅原创线自动勾</option>
              <option value="always" ${p.declare_original === "always" ? "selected" : ""}>全部勾</option><option value="never" ${p.declare_original === "never" ? "selected" : ""}>不勾</option></select></label>` : ""}
          <label class="check span2" title="浏览器可见, 可人工过风控验证码"><input type="checkbox" ${p.headed ? "checked" : ""} onchange="platSet('${id}','headed',this.checked)">有头模式（投递时显示浏览器窗口）</label></div>`;
      return `<div class="card pcard ${p.enabled ? "" : "off"}">
        <div class="row"><div class="emo">${esc(p.icon || "")}</div>
          <div class="grow"><div class="b">${esc(p.name)} ${p.custom ? '<span class="tag">自定义</span>' : ""}${p.private ? ' <span class="tag vio" title="支持仅自己可见上传">可私密</span>' : ""}</div>
            <div class="faint small">成功 ${p.ok_count ?? 0}${p.fail_count ? ` · <span class="c-err">失败 ${p.fail_count}</span>` : ""}</div></div>
          ${st}${bili ? "" : `<label class="switch" title="启用后进入投递矩阵"><input type="checkbox" ${p.enabled ? "checked" : ""} onchange="platToggle('${id}',this.checked)"><i></i></label>`}</div>
        ${p.enabled && !p.logged_in ? `<div class="alert warn">已启用但未登录，投到这里的腿会失败。</div>` : ""}
        ${links ? `<div class="row wrap gap-s">${links}</div>` : ""}${cfg}
        <div class="row">${bili ? `<button class="btn sm" onclick="openBiliLogin()">${ic("key", "sm")}扫码登录</button>`
          : `<button class="btn sm" onclick="platLogin('${id}',this)" title="拉起扫码登录浏览器">${ic("key", "sm")}${p.logged_in ? "重新登录" : "扫码登录"}</button>`}
          <button class="btn sm" onclick="platOpen('${id}',this)" title="带登录态在本机浏览器打开创作中心">${ic("ext", "sm")}带登录态打开</button></div></div>`;
    }).join(""));
  } catch (e) { toast(e.message, "err"); }
}
async function collSync(btn) {
  await act(btn, async () => {
    const r = await api("/api/collections/sync", "POST");
    toast(`合集同步任务已启动(#${r.job_id}), 在「任务」页看进度; 抖音每个合集要勾选同主题作品, 请别操作弹出的浏览器`, "ok");
  });
}
async function collPreview(btn) {
  await act(btn, async () => {
    const r = await api("/api/collections/preview");
    const rows = (r.wanted || []).map(n => {
      const cnt = (r.assignments || []).filter(a => a.collection === n).length;
      return `<span class="tag" title="${cnt} 件库存会归进来">${esc(n)} · ${cnt}</span>`;
    }).join(" ");
    const bili = (r.bilibili || []).map(b => `<span class="tag ok">${esc(b.title)}(已有)</span>`).join(" ");
    $("collOut").innerHTML = `<div class="row wrap gap-s" style="margin-top:4px">${rows || '<span class="faint">库存暂无可归集稿件</span>'}</div>
      ${bili ? `<div class="row wrap gap-s" style="margin-top:4px"><span class="faint">B站已有:</span>${bili}</div>` : ""}`;
  });
}
async function platLogin(pid, btn) { await act(btn, async () => { await api(`/api/platforms/${pid}/login`, "POST"); toast("登录浏览器已弹出, 请扫码; 完成后点右上角刷新", "ok"); }); }
async function platOpen(pid, btn) { await act(btn, async () => { const r = await api(`/api/platforms/${pid}/open`, "POST", {target: "home"}); toast(`已在本机浏览器打开 ${r.url || pid}`, "ok"); }); }
async function platToggle(pid, on) {
  await act(null, async () => { await api("/api/settings", "PUT", {extra_platforms: {[pid]: {enabled: on}}}); toast(`${platName(pid)} 已${on ? "启用" : "停用"}`, "ok"); });
  await loadPlats(); loadStats();
}
async function platSet(pid, key, val) {
  try { await api("/api/settings", "PUT", {extra_platforms: {[pid]: {[key]: val}}}); toast(`${platName(pid)} 已保存`, "ok"); }
  catch (e) { toast(e.message, "err"); loadPlats(); }
}
let _biliAuth = "", _biliTimer = null;
function stopBiliTimer() { if (_biliTimer) { clearInterval(_biliTimer); _biliTimer = null; } }
async function openBiliLogin() {
  const st = $("biliQrStatus");
  openModal("biliModal"); $("biliModal").onclose = stopBiliTimer;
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
          setTimeout(() => { closeModal("biliModal"); platsReady = false; refreshAll(); }, 800);
        } else if (p.status === "scanned") st.textContent = "已扫码, 请在 APP 上确认";
        else if (p.status === "expired") { stopBiliTimer(); st.textContent = "二维码已过期, 点「重新生成」"; }
        else if (p.status === "error") { stopBiliTimer(); st.textContent = "登录失败: " + (p.msg || ""); }
      } catch (e) {}
    }, 2000);
  } catch (e) { st.textContent = "生成失败: " + e.message; }
}

/* ═══ 设置 ═══
   [key, label, type, hint]; type: ""文本 | int | float | bool | copy | sel:a|b | csv | lines | dict | policy | platforms | notify | llmprof | providers */
const SGROUPS = [
 ["base", "基础", [
  ["settings.proxy", "外网代理", "", "留空读环境变量, 如 http://127.0.0.1:7890"],
  ["settings.cookies_file", "yt-dlp cookies", "", "cookies.txt 路径, YouTube 风控时填"],
  ["settings.cookies_browser", "浏览器登录态", "", "chrome/edge/firefox/safari, 可 chrome:Default; 直接读浏览器 cookies"],
  ["settings.max_height", "清晰度上限 (px)", "int", "默认 1080"],
  ["settings.prefer_high_fps", "优先 50/60fps", "bool", "体育/电竞建议开: 同清晰度窗口内先选高帧率, 没有高帧率再回退普通格式"],
  ["settings.poll_limit", "每源轮询量", "int", "默认 15"],
  ["settings.per_source_poll_cap", "单源发现封顶", "int", "默认 15"],
  ["settings.poll_line_queue_cap", "单线待下载水位", "int", "默认 4: 待下载达此数该线休渔, 防高产线挤占多样性"],
  ["settings.poll_queue_cap", "总待下载水位", "int", "默认 0=关, 兜底总闸"],
  ["settings.min_free_gb", "磁盘水位 (GB)", "int", "默认 10, 低于则暂停下载; 0 = 关闭"],
  ["settings.line_icons", "内容线图标", "dict", 'JSON: 线名 → ["emoji","显示名","badge样式(可选)"]'],
 ]],
 ["sched", "限额与调度", [
  ["settings.auto_poll_interval_min", "轮询间隔 (分钟)", "int", "默认 360, 0 = 关闭自动轮询"],
  ["settings.idle_window", "闲时下载窗口", "", "如 02:00-07:00(可跨零点); 自动下载只在窗内跑, 手动下载不受限; 留空 = 不限"],
  ["settings.daily_download_limit", "每日下载额度", "int", "默认 5, 0 = 不限; 自动/手动批量共用此每日总闸门, ready 库存满了仍会先暂停进新稿; 单条/勾选点名可强制且不占额度"],
  ["settings.download_ready_cap", "ready库存条数上限", "int", "默认 0=关; ready 达到上限后暂停批量/自动下载新稿, 防体育/电竞库存放过期, 手动点名不受限; 总览会显示当前水位"],
  ["settings.download_ready_gb", "ready库存容量上限 (GB)", "float", "默认 0=关; 按发布主文件实际大小控制磁盘占用, 建议 6-10GB; 条数/容量任一达线都暂停"],
  ["settings.focus_lines", "聚焦内容线", "csv", "逗号分隔。聚焦线在轮询/下载/发布自动调度中优先; 空 = 不启用"],
  ["settings.focus_mode", "聚焦模式", "sel:priority|exclusive", "priority = 聚焦线优先其他线补位; exclusive = 批量轮询/下载/发布只跑聚焦线(手动点名不受限)"],
  ["settings.focus_core_lines", "核心加权内容线", "csv", "聚焦线里的主线(如 basketball,football,lol); 自动轮转时获得更多份额, 空 = 全部聚焦线等权"],
  ["settings.focus_core_weight", "核心线加权倍数", "int", "1-4, 默认 2; 2 表示核心线每轮大约占普通线 2 倍份额"],
  ["settings.download_mix_lines", "按内容线轮转下载", "bool", "每日额度跨线均摊, 避免单一线吃满"],
  ["settings.daily_upload_limit", "每日投稿", "int", "默认 3, 养号期 2-3 / 成熟后常见 5; 8 需观察限流与 21566 风控"],
  ["settings.auto_download_after_poll", "轮询后自动下载", "bool", "轮询发现新条目后接着跑下载加工"],
  ["settings.auto_workdays_only", "仅工作日自动", "bool", "周末暂停自动轮询/下载"],
  ["settings.precheck_before_download", "下载前撞稿预检", "bool", "按目标平台搜(B站/YouTube 可搜), 撞稿不下载"],
  ["settings.delete_after_publish", "发布后删文件", "bool", "勾选平台全部成功才删"],
  ["settings.precheck_threshold", "撞稿阈值", "float", "默认 0.72, 命中即拦截"],
  ["settings.precheck_autoskip", "自动跳过阈值", "float", "默认 0.85, 命中即跳过 + 清理"],
  ["settings.select_w_popularity", "挑选·播放量权重", "float", "默认 0.45; 下载打分还叠加时长与观众适配"],
  ["settings.select_w_audience", "挑选·观众适配权重", "float", "默认 0.3; 奖励集锦/过程/现场, 惩罚分析/访谈/纪录片等高语言成本内容"],
  ["settings.select_w_duration", "挑选·时长权重", "float", "默认 0.25; 4-35分钟甜区, 超长软惩罚"],
  ["settings.select_w_recency", "挑选·新鲜度权重", "float", "默认 0=关闭; 体育/电竞建议 0.2-0.3, 赛事内容越新越优先"],
  ["settings.recency_half_life_h", "新鲜度半衰期 (小时)", "int", "默认 72: 每过 72 小时新鲜度减半; 源级 freshness_half_life_h 可覆盖"],
  ["settings.publish_mission_boost", "活动变现优先权重", "float", "默认 0.15; 批量发布时有B站活动高置信候选在所属聚焦分区内置顶, 有奖活动双倍加权排序; 0=关闭"],
  ["settings.commentary_filter_lines", "解说向硬过滤内容线", "csv", "命中的线按标题硬过滤解说/分析/访谈/纪录片; 填 * 表示全部内容线"],
  ["settings.commentary_keywords", "解说向关键词", "lines", "可空=内置默认; 自定义后整表替换, 英文小写或中文, re: 前缀支持正则; 每行一个(正则可含逗号)"],
  ["settings.ready_stale_days", "待发布老化天数", "int", "加工完毕超 N 天未发布自动跳过 + 清文件, 默认 12, 0 = 关闭"],
  ["settings.ready_stale_by_line", "待发布老化按线收紧", "dict", 'JSON: 线名→天数, 时效线收紧; 源级 evergreen:true 的盘点/技巧库存豁免。例 {"sports":6,"esports":6}'],
  ["settings.publish_slots", "定时档位", "csv", "逗号分隔, 如 12:00,18:00,21:00"],
  ["settings.publish_slot_gap_h", "定时间隔下限 (小时)", "int", "默认 4"],
  ["settings.stale_days", "积压老化天数", "int", "默认 14, 待下载超时自动跳过"],
  ["settings.cleanup_stale_days", "残留文件自动回收天数", "int", "默认 0=关; 孤儿目录/失败或跳过稿件残留超过 N 天自动清理, 建议 7"],
 ]],
 ["pub", "投稿与封面", [
  ["extra_platforms", "发布平台", "platforms", "勾选即启用; 登录/分平台参数在「平台」页"],
  ["settings.default_copyright", "默认版权 (仅 B站)", "copy", "自制/转载需按平台规则自行判断; 转载稿不能参加活动, 误填会影响激励与账号信用"],
  ["settings.submit_api", "B站投稿接口", "sel:app|web", "默认 app; web 接口已被 B站废弃"],
  ["settings.tencent_content_label", "视频号标注", "", "none = 不勾任何标注; 可填如 含AI生成内容"],
  ["missions.enabled", "自动参加 B站活动", "bool", "仅自制稿: 投稿前 LLM 语义复核, 失败回退严格关键词双向匹配"],
  ["missions.llm", "活动 LLM 语义复核", "bool", "开启后由模型判断内容是否真贴合活动; 关闭只走关键词, 错配风险更高"],
  ["settings.platform_meta_auto", "自动生成分平台文案", "bool", "按抖音/快手/视频号等平台分别改写标题简介标签; 失败或未开启时沿用通用文案"],
  ["settings.trim_black_intro", "剪掉片头纯黑段", "bool", "默认开: 0.4~8 秒片头纯黑会剪掉, 防平台取黑首帧当封面"],
  ["settings.cover_hook_text", "封面钩子字", "bool", "给源封面压中文钩子标题; 抽帧兜底封面恒压字"],
  ["settings.cover_strict", "封面必须设上", "bool", "重试 3 次仍失败则发布前中止该平台腿(可重投)"],
  ["settings.watermark_enabled", "去水印总开关", "bool", "按源上配置的 watermark 矩形 delogo(会重编码)"],
  ["settings.sponsorblock", "SponsorBlock 净片", "sel:off|remove|mark", "仅 YouTube(众包段库): remove=切掉广告/求三连/外平台引流段, 降低商业推广误判, 会增加重编码耗时; mark=只标章节不删"],
  ["settings.sponsorblock_cats", "净片类别", "csv", "默认 sponsor,selfpromo,interaction,intro,outro"],
  ["settings.cover_settle_s", "封面落账等待 (秒)", "float", "默认 3: 封面确认后到点「发布」之间的等待"],
  ["settings.sau_upload_min_mb_s", "上传保底速率 (MB/s)", "float", "默认 1.5: sau 平台按文件大小延长上传预算, 防大文件慢上行被误杀"],
  ["settings.sau_upload_timeout_cap_s", "单平台超时上限 (秒)", "int", "默认 10800(3小时); 仅快手/抖音/小红书等浏览器自动化平台"],
  ["missions.match", "活动匹配关键词", "dict", "JSON: 线名 → 关键词数组; 具体项目词比泛词更可靠"],
  ["collections.enabled", "自动归集到合集", "bool", "发布时按分类器归集: B站API全自动建+塞; 微博/YouTube投稿时自建; 抖音/快手需先在「同步合集」创建"],
  ["collections.line_fallback", "线名兜底成合集", "bool", "无规则/前缀命中时用内容线中文名当合集名; 关闭则只有命中规则才归集"],
  ["collections.rules", "合集归类规则", "dict", "JSON对象: {合集名: {keywords:[], exclude:[]}}, 键序=优先级, 匹配标题/标签/来源; exclude 负向词优先"],
  ["settings.cover_line_policy", "内容线封面策略", "dict", 'JSON: 线名 → auto(取图+压字) | plain(不压字) | manual(等人工上传)。例 {"local":"manual"}'],
  ["settings.sau_headed_platforms", "有头浏览器平台", "csv", "高级兜底: 这些 sau 平台弹真实浏览器便于人工过验证码; 优先用「平台」页分平台 headed"],
 ]],
 ["sub", "字幕", [
  ["subtitles.enabled", "启用中文字幕", "bool", "官方字幕翻译, 或 whisper 转写后翻译"],
  ["subtitles.burn", "烧录进画面", "bool", "关则只存 .srt 文件"],
  ["subtitles.burn_crf", "烧录画质 CRF", "int", "16-28, 默认 20; 22 约省 15-20% 空间, 体育/电竞不建议超过 23"],
  ["subtitles.whisper_model", "whisper 模型", "sel:tiny|base|small|medium", "small 平衡速度/质量"],
  ["subtitles.whisper_device", "转写设备", "sel:cpu|mps", "mps = Apple 芯片加速, 失败自动回退 cpu"],
  ["subtitles.whisper_profile", "资源策略", "sel:eco|balanced|performance", "eco = 30% CPU + 最低优先级; balanced = 50%; performance = 80%; 进程优先级只降不升, eco 切回 performance 需重启才恢复"],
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
  ["llm.line_glossaries", "内容线术语表", "dict", "JSON: 线名 → 术语/人名/队名译名表, 字幕翻译时注入, 防同一专有名词反复翻错"],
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
  ["settings.archive_file", "去重存档", "", "默认 data/downloaded.archive"],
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
const PROV_KINDS = [["torznab", "Torznab (Prowlarr / Jackett)"], ["ytdlp", "yt-dlp 站内搜索"], ["http", "自定义 JSON 接口"]];
const POL_OPTS = ["always", "auto", "subs_only", "never"];
let _cfg = null, setSec = "base", setDirty = false;
const dirtyKeys = new Set();

function provRow(n, p, isNew) {
  return `<div class="r prov" data-pl="${esc(n)}">
    <input class="input sm prov-name" value="${esc(n)}" ${isNew ? "" : "readonly"} placeholder="名字 (小写字母/数字)">
    <select class="select sm prov-kind">${PROV_KINDS.map(([k, l]) => `<option value="${k}" ${k === p.kind ? "selected" : ""}>${l}</option>`).join("")}</select>
    <input class="input sm prov-url" value="${esc(p.url || p.prefix || "")}" placeholder="API 地址 / 含 {q} 的接口 / ytsearch">
    <input class="input sm prov-key" type="password" autocomplete="off" value="${esc(p.api_key || "")}" placeholder="API key (可空)">
    <label class="check"><input type="checkbox" class="prov-on" ${p.enabled === false ? "" : "checked"}>启用</label>
    <button type="button" class="btn sm ghost icon" title="删除该搜索源" onclick="provDel(this)">${ic("trash", "sm")}</button></div>`;
}
function provAdd(id) {
  const row = document.createElement("div");
  row.innerHTML = provRow("", {kind: "torznab"}, true);
  $(id).appendChild(row.firstElementChild || row);
  dirtyKeys.add(id.slice(4)); setMarkDirty();
}
function provDel(btn) {
  const r = btn.closest(".prov"); r.dataset.del = "1"; r.style.display = "none";
  const host = btn.closest('[id^="cfg-"]'); if (host) dirtyKeys.add(host.id.slice(4));
  setMarkDirty();
}
function polRow(ln, p) {
  return `<div class="r pol" data-pl="${esc(ln)}"><span class="truncate">${esc(lineLabel(ln))} <span class="faint mono">${esc(ln)}</span></span>
    <select class="select sm pol-sel">${POL_OPTS.map(o => `<option ${o === p ? "selected" : ""}>${o}</option>`).join("")}</select></div>`;
}
function polAdd(id) {
  const inp = $(id + "-new"), ln = (inp.value || "").trim().toLowerCase();
  if (!/^[a-z0-9][a-z0-9_-]{0,19}$/.test(ln)) { toast("线名需小写字母/数字/_/-, ≤20 字符", "err"); return; }
  const box = $(id);
  if (box.querySelector(`[data-pl="${ln}"]`)) { toast("该线已存在", "err"); return; }
  const row = document.createElement("div");
  row.innerHTML = polRow(ln, "auto");
  box.appendChild(row.firstElementChild || row); inp.value = "";
  dirtyKeys.add(id.slice(4)); setMarkDirty();
}
const UI_DEFAULTS = {
  "settings.auto_workdays_only": true,
  "settings.auto_download_after_poll": true,
  "settings.precheck_before_download": true,
  "settings.delete_after_publish": true,
  "settings.download_mix_lines": true,
  "settings.trim_black_intro": true,
  "settings.cover_hook_text": true,
  "settings.cover_strict": true,
  "settings.series_keep_files": true,
  "missions.enabled": true,
  "missions.llm": true,
  "collections.enabled": true,
  "collections.line_fallback": true,
  "subtitles.enabled": false,
  "subtitles.burn": true,
  "dub.enabled": false,
  "dub.mute_orig": false,
  "llm.enabled": true,
  "finder.llm_expand": true,
};
function cfgVal(key) { const [sec, ...rest] = key.split("."); let v = _cfg?.[sec]; for (const k of rest) v = v?.[k]; return v ?? UI_DEFAULTS[key]; }
function listVal(key, v, sep) {
  if (Array.isArray(v)) return v;
  if (typeof v === "string") return v.split(sep || /[\n,，]/).map(x => x.trim()).filter(Boolean);
  // 运行时缺省即全局过滤; 设置页必须显式回显, 否则保存无关设置会把缺省静默写成 []
  if (v == null && key === "settings.commentary_filter_lines") return ["*"];
  return [];
}
function fieldId(key) { return "cfg-" + key; }
function settingField(key, label, type, hint) {
  const id = fieldId(key), v = cfgVal(key), H = hint ? `<span class="hint">${esc(hint)}</span>` : "";
  const S_ = `data-s="${esc((label + " " + key + " " + (hint || "")).toLowerCase())}"`;       // 设置搜索用
  const wrap = (inner, span) => `<div class="field ${span ? "span2" : ""}" ${S_}><span class="lab">${label}</span>${inner}${H}</div>`;
  if (type === "bool")
    return `<div class="field inline" ${S_}><div class="tx"><b>${label}</b>${hint ? `<span>${esc(hint)}</span>` : ""}</div>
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
    return wrap(`<div class="plat-pick" id="${id}">${Object.entries(plats).filter(([p]) => p !== "bilibili").map(([p, c]) =>
      `<label class="check" data-pl="${esc(p)}" title="${c.logged_in === true ? "已登录" : c.logged_in === false ? "未登录" : ""}">
        <input type="checkbox" class="plat-sel" ${c.enabled ? "checked" : ""}><i class="dot ${c.logged_in === true ? "ok" : c.logged_in === false ? "err" : ""}"></i>${esc(c.name)}</label>`).join("")}</div>`, true);
  if (type === "llmprof")
    return `<div class="field span2" ${S_}><span class="lab">${label}</span><div class="rows">${PROF_TASKS.map(([t, tl]) => { const p = (v || {})[t] || {};
      return `<div class="r prof"><b>${tl}</b>
        <select id="prof-${t}-backend" class="select sm">${[["", "跟随全局"], ["api", "api (OpenAI 兼容)"], ["kscc", "kscc"]].map(([o, l]) => `<option value="${o}" ${(p.backend || "") === o ? "selected" : ""}>${l}</option>`).join("")}</select>
        <input id="prof-${t}-model" class="input sm" value="${esc(p.model || "")}" placeholder="模型名">
        <input id="prof-${t}-base_url" class="input sm" value="${esc(p.base_url || "")}" placeholder="base_url, 如 https://api.deepseek.com/v1">
        <input id="prof-${t}-api_key" class="input sm" type="password" autocomplete="off" value="${esc(p.api_key || "")}" placeholder="API key"></div>`; }).join("")}</div>${H}</div>`;
  if (type === "providers")
    return wrap(`<div class="rows" id="${id}">${Object.entries(v || {}).map(([n, p]) => provRow(n, p || {})).join("")}</div>
      <div class="row"><button type="button" class="btn sm" onclick="provAdd('${id}')">${ic("plus", "sm")}添加搜索源</button></div>`, true);
  if (type === "dict")
    return wrap(`<textarea id="${id}" rows="4" class="textarea mono" spellcheck="false">${esc(JSON.stringify(v || {}, null, 1))}</textarea>`, true);
  if (type === "policy")
    return wrap(`<div class="rows" id="${id}">${Object.entries(v || {}).map(([ln, p]) => polRow(ln, p)).join("")}</div>
      <div class="row"><input id="${id}-new" class="input sm" style="width:180px" placeholder="新线名 (如 cooking)">
        <button type="button" class="btn sm" onclick="polAdd('${id}')">${ic("plus", "sm")}加线策略</button></div>`, true);
  if (type === "notify") {
    const n = v || {}, em = (n.email && typeof n.email === "object") ? n.email : {};
    return `<div class="field span2" ${S_}>${H}</div>` + NOTIFY_KEYS.map(([k, l, ph]) =>
      `<label class="field"><span class="lab">${l}</span><input id="ntf-${k}" class="input" autocomplete="off" value="${esc(n[k] || "")}" placeholder="${esc(ph)}"></label>`).join("") +
      `<div class="field span2"><span class="lab">邮件 (SMTP)</span><div class="g3">${EMAIL_KEYS.map(([k, l, ph]) =>
        `<input id="ntf-email-${k}" class="input" autocomplete="off" ${k === "pass" ? 'type="password"' : ""} value="${esc(em[k] ?? "")}" placeholder="${esc(l + (ph ? " · " + ph : ""))}" title="${esc(l)}">`).join("")}</div>
        <label class="check"><input type="checkbox" id="ntf-email-ssl" ${em.ssl === false ? "" : "checked"}>SSL 连接（端口 465）</label></div>
      <div class="field span2"><div class="row"><button type="button" class="btn" onclick="notifyTest(this)">${ic("bell")}发送测试通知</button>
        <span class="faint small">先保存再测试; 测的是已保存的配置</span></div></div>`;
  }
  if (type === "lines")
    return wrap(`<textarea id="${id}" rows="5" class="textarea" placeholder="每行一个">${esc(listVal(key, v, /[\n]/).join("\n"))}</textarea>`);
  if (type === "int" || type === "float")
    return wrap(`<input type="number" id="${id}" min="0" step="${type === "float" ? "any" : "1"}" class="input" value="${esc(v ?? "")}">`);
  return wrap(`<input type="text" id="${id}" class="input" autocomplete="off" value="${esc(String(type === "csv" ? listVal(key, v).join(",") : (v ?? "")))}">`);
}
VIEWS.settings = {
  title: "设置", icon: "sliders", sub: "保存即热更新 · 写入 config/overrides.json",
  async render() {
    $("view").innerHTML = `<div class="page"><div class="faint">加载中…</div></div>`;
    try { await ensurePlats(); _cfg = await api("/api/settings"); _auto = _cfg; _autoAt = Date.now(); }
    catch (e) { toast(e.message, "err"); return; }
    if (view !== "settings") return;
    setDirty = false; dirtyKeys.clear();
    $("view").innerHTML = `<div class="page"><div class="set">
      <div class="set-nav"><div class="search" style="margin-bottom:8px">${ic("search")}<input id="setQ" class="input" placeholder="搜索设置项" oninput="setFilter()"></div>
        ${SGROUPS.map(([id, t, items]) => `<a id="setn-${id}" class="${id === setSec ? "on" : ""}" onclick="setJump('${id}')">${t}<span class="tiny faint">${items.length}</span></a>`).join("")}</div>
      <div class="col gap-l" id="setBody">
        ${SGROUPS.map(([id, t, items]) => `<section class="card set-sec ${id === setSec ? "" : "hidden"}" id="sec-${id}"><div class="card-h">${t}</div>
          <div class="card-b">${items.map(f => settingField(...f)).join("")}</div></section>`).join("")}
        <div class="savebar"><span class="tag warn hidden" id="setDirty">有未保存的修改</span>
          <span class="muted small">只写入改过的项；数值留空恢复 yaml/默认；除特别标注外保存后新任务立即生效，无需重启；运行中的任务按启动时配置跑完</span><div class="grow"></div>
          <button class="btn" onclick="setDiscard()">放弃修改</button>
          <button class="btn primary" onclick="saveSettings(this)">${ic("save")}保存设置</button></div>
      </div></div></div>`;
    const body = $("setBody"); if (body) body.oninput = body.onchange = e => setMarkDirty(e);
  },
  refresh(soft) { if (!soft && !setDirty) return this.render(); },
};
function setMarkDirty(ev) {
  const t = ev?.target;
  let key = "";
  if (t?.id?.startsWith("cfg-")) key = t.id.slice(4);
  else {
    const host = t?.closest?.('[id^="cfg-"]');
    if (host) key = host.id.slice(4);
  }
  if (key.endsWith("-new")) key = key.slice(0, -4);       // “加线策略”的新线名输入框归属该 map 字段
  if (!key && t?.id?.startsWith("ntf-")) key = "settings.notify";
  if (!key && t?.id?.startsWith("prof-")) key = "llm.profiles";
  if (key) dirtyKeys.add(key);
  setDirty = true; $("setDirty")?.classList.remove("hidden");
}
async function setDiscard() {
  if (setDirty && !await ask({title: "放弃未保存的修改？", ok: "放弃", danger: true})) return;
  VIEWS.settings.render();
}
function setJump(id) {
  setSec = id;
  if ($("setQ")) $("setQ").value = "";
  $$("[data-s]").forEach(el => el.classList.remove("hidden"));
  for (const [k] of SGROUPS) { $("sec-" + k)?.classList.toggle("hidden", k !== id); $("setn-" + k)?.classList.toggle("on", k === id); }
  const vw = $("view"); if (vw) vw.scrollTop = 0;
}
// 搜索设置项: 有关键词时展开所有分组, 只留命中的字段
function setFilter() {
  const q = ($("setQ").value || "").trim().toLowerCase();
  if (!q) return setJump(setSec);
  for (const [k] of SGROUPS) {
    const sec = $("sec-" + k); if (!sec) continue;
    let hit = 0;
    $$("[data-s]", sec).forEach(el => { const ok = el.dataset.s.includes(q); el.classList.toggle("hidden", !ok); if (ok) hit++; });
    sec.classList.toggle("hidden", !hit); $("setn-" + k)?.classList.remove("on");
  }
}
// map 型设置在页面上是整表编辑: 旧配置里有、编辑后没有的键要显式提交 null 删除;
// 否则后端为了兼容 API 局部更新的合并语义会让已删项永久复活。
function withDeletedMapKeys(key, v) {
  const old = cfgVal(key);
  if (!old || typeof old !== "object" || Array.isArray(old)) return v;
  for (const k of Object.keys(old)) if (!(k in v)) v[k] = null;
  return v;
}
async function saveSettings(btn) {
  const body = {};
  let bad = "";
  for (const [, , items] of SGROUPS) for (const [key, label, type] of items) {
    if (!dirtyKeys.has(key)) continue;      // 只写改动项: 未触碰字段不得快照进 overrides 遮蔽 yaml 后续编辑
    const [sec, ...rest] = key.split("."), last = rest[rest.length - 1];
    let v;
    if (type === "notify") {
      v = {}; for (const [k] of NOTIFY_KEYS) v[k] = $("ntf-" + k).value.trim();
      const em = {}; for (const [k] of EMAIL_KEYS) em[k] = $("ntf-email-" + k).value.trim();
      v.email = em.host ? {...em, port: +em.port || 465, ssl: $("ntf-email-ssl").checked} : {};
    } else if (type === "llmprof") {
      v = {}; for (const [t] of PROF_TASKS) { v[t] = {}; for (const f of ["backend", "model", "base_url", "api_key"]) v[t][f] = $(`prof-${t}-${f}`).value.trim(); }
    } else if (type === "providers") {
      const el = $(fieldId(key)); if (!el) continue;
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
      const el = $(fieldId(key));
      if (!el) continue;
      if (type === "bool") v = el.checked;
      else if (type === "int" || type === "float") {
        const raw = el.value.trim(), n = +raw;
        if (raw === "") v = null;                     // 数值留空 = 删除 override, 恢复 yaml/默认
        else if (!Number.isFinite(n)) { toast(`「${label}」不是合法数字, 未保存`, "err"); return; }
        else v = n;
      }
      else if (type === "copy") v = +el.value;
      else if (type === "csv") v = splitList(el.value);
      else if (type === "lines") v = el.value.split("\n").map(s => s.trim()).filter(Boolean);
      else if (type === "dict") { try { v = withDeletedMapKeys(key, JSON.parse(el.value || "{}")); } catch (e) { bad = label; continue; } }
      else if (type === "policy") { v = {}; el.querySelectorAll("[data-pl]").forEach(r => v[r.dataset.pl] = r.querySelector(".pol-sel").value); v = withDeletedMapKeys(key, v); }
      else if (type === "platforms") { v = {}; el.querySelectorAll("[data-pl]").forEach(r => {
        const p = r.dataset.pl, on = r.querySelector(".plat-sel")?.checked ?? false, old = _cfg?.extra_platforms?.[p];
        if (on || old) v[p] = {enabled: on}; }); }   // 只写开关: account/cover 等未提交字段由后端合并保留, 防页面旧快照回写
      else v = el.value.trim();
      if (key === "settings.idle_window" && v && !/^\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}$/.test(v)) { toast("闲时下载窗口格式应为 HH:MM-HH:MM", "err"); return; }
    }
    body[sec] = body[sec] || {};
    if (!rest.length) { body[sec] = v; continue; }   // 顶层字段(extra_platforms)
    body[sec][last] = v;
  }
  if (bad) { toast(`「${bad}」不是合法 JSON, 未保存`, "err"); return; }
  if (!Object.keys(body).length) {
    setDirty = false; dirtyKeys.clear(); $("setDirty")?.classList.add("hidden");
    toast("没有需要保存的修改", "ok");
    return;
  }
  await act(btn, async () => {
    const r = await api("/api/settings", "PUT", body);
    await ensurePlats(true);
    _cfg = await api("/api/settings"); _auto = _cfg; _autoAt = Date.now();
    setDirty = false; dirtyKeys.clear(); $("setDirty")?.classList.add("hidden");
    toast(`已保存 ${Object.keys(r.applied || {}).length} 项, 除特别标注外新任务即时生效`, "ok");
    const st = _cfg?.settings || {}, dl = +st.daily_download_limit || 0, rc = +st.download_ready_cap || 0;
    if (dl && rc && dl > rc)
      toast(`提示: 每日下载额度 ${dl} 高于 ready库存上限 ${rc}; 库存没发布前, 批量下载最多先进 ${rc} 条`);
    loadStats();
  });
}
async function notifyTest(btn) {
  await act(btn, async () => {
    const {sent} = await api("/api/notify/test", "POST"), ks = Object.entries(sent || {});
    if (!ks.length) toast("还没有已保存的推送渠道", "err");
    else toast("测试结果: " + ks.map(([k, n]) => `${k} ${n ? "成功" : "失败"}`).join(" · "), ks.some(([, n]) => !n) ? "err" : "ok");
  });
}
