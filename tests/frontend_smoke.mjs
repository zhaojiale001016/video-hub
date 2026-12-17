// 前端冒烟: 在 node vm 里用假 DOM 跑 web/static/app.js + view-*.js, 验证纯函数、关键渲染与请求体。
// 用法: node tests/frontend_smoke.mjs   (失败 exit 1)
import vm from "node:vm";
import fs from "node:fs";
import assert from "node:assert/strict";

const els = {};
class El {
  constructor(id) { this.id = id; this.innerHTML = ""; this.textContent = ""; this.value = ""; this.scrollTop = 0; this.scrollHeight = 0;
    this.style = {}; this.dataset = {}; this._cls = new Set(); this.checked = false; }
  get classList() { const s = this._cls; return {add: c => s.add(c), remove: c => s.delete(c),
    toggle: (c, on) => (on ?? !s.has(c)) ? s.add(c) : s.delete(c), contains: c => s.has(c)}; }
  addEventListener() {} close() {} showModal() {} focus() {} removeAttribute() {} appendChild() {} scrollIntoView() {}
  querySelectorAll() { return []; } querySelector() { return null; }
}
const calls = [];
const RESP = {
  "/api/platforms": {bilibili: {name: "B站", enabled: true, logged_in: true, private: true}, douyin: {name: "抖音", enabled: true, logged_in: false, private: false}},
  "/api/tids": {"21": "生活-日常"},
  "/api/stats": {counts: {failed: 391, ready: 2, new: 5, downloaded: 1}, login_ok: true, extra_login: {douyin: false},
                 line_icons: {relax: ["🧼", "解压"]}, disk_free_gb: 80, published_today: 1, daily_limit: 3, llm_enabled: true,
                 downloaded_today: 6, daily_download_limit: 20, ready_stock: 10, download_ready_cap: 10,
                 ready_stock_gb: 7.5, download_ready_gb_limit: 8, download_gate: "10/10条"},
  "/api/sources": {sources: [{name: "nba", line: "basketball", kind: "channel", url: "https://x", enabled: true,
                              health: {t: 1, found: 0, new: 0, skipped: 0, error: "", note: "线水位满(4/4), 本轮休渔"}}]},
  "/api/settings": {settings: {idle_window: "", line_icons: {sports: ["⚽", "体育"]}}, subtitles: {enabled: true, policy: {relax: "never"}},
                    dub: {enabled: true, mode: "commentary", backend: "edge", lines: {music: false, asmr: false}}},
  "/api/missions/opportunities": {enabled: true, fetched: 2, activities: [
    {mission_id: 4073093, name: "PGL新加坡Major<x>", desc: "10万奖金开启CS赛事狂欢", rewarded: true, lines: ["cs2"],
     ready: [{id: 8226, title: "【CS2高光】AWP残局", line: "cs2"}]}], matches: []},
  "/api/series": {series: [{id: 3, title: "黑镜<b>", kind: "tv", episodes: 2, ready: 1, published: 0, cover_url: "", poster_url: "/media/_posters/3.jpg?v=1", follow: 1}]},
  "/api/series/3/meta/search": {errors: {tmdb: "ConnectError"}, results: [{source: "douban", id: "1", title: "黑镜 第一季<i>", orig_title: "Black Mirror", year: "2011", poster: "https://img3.doubanio.com/p.jpg", overview: ""}]},
  "/api/series/3/meta/apply": {ok: true, applied: ["note", "poster_path"]},
  "/api/series/3/follow-check": {job_id: "j1"},
  "/api/series/3": {series: {id: 3, title: "黑镜<b>", orig_title: "Black Mirror", kind: "tv", glossary: "Lacie = 蕾西", collection: "",
                             year: "2011", note: "一部<科幻>剧", poster_url: "/media/_posters/3.jpg?v=1", meta_src: "douban:1", follow: 1, follow_q: "Black Mirror", follow_season: 3, followed_at: 0},
    episodes: [{id: 51, status: "ready", season: 3, episode: 1, title: "黑镜 S03E01", duration: 3600, file_path: "/d/51/video_sub.mp4", series_id: 3, platform: "local",
                extra_pub: JSON.stringify({youtube: {ok: true, name: "YouTube"}, bilibili: {ok: true, name: "B站", private: true},
                                           kuaishou: {ok: true, name: "快手", private: false, msg: "当前公开"}})},
               {id: 52, status: "new", season: 0, episode: 0, title: "黑镜", duration: 0, file_path: "/d/52/video.mkv", extra_pub: "", series_id: 3, platform: "local"},
               {id: 53, status: "downloaded", season: 3, episode: 2, title: "黑镜 S03E02", duration: 60, file_path: "/d/53/video.mkv", series_id: 3, platform: "local",
                file_path_url: "/media/53/video.mkv", subtitle_path: "/d/53/video.zh.srt", sub_hold: 1, extra_pub: ""}]},
  "/api/items/53/subtitle": {text: "1\n00:00:01,000 --> 00:00:02,000\n你好<b>\n", held: true, burned: false},
  "/api/series/caps": {env: {subtitles: true, burn: true, llm: false}, sources: [{name: "prowlarr", kind: "torznab"}],
                       platforms: {bilibili: {name: "B站", private: true, logged_in: true}, youtube: {name: "YouTube", private: true, logged_in: false},
                                   douyin: {name: "抖音", private: false, hint: "上传器暂不支持仅自己可见"}}},
  "/api/finder/search": {queries: ["黑镜", "Black Mirror"], errors: {broken: "boom"},
    results: [{provider: "prowlarr", kind: "magnet", title: "Black.Mirror.S03E01.1080p<i>", url: "magnet:?xt=urn:btih:A", size: 1500000000, seeders: 120, season: 3, episode: 1, quality: "1080p"}]},
};
const ctx = vm.createContext({
  document: {
    documentElement: {dataset: {theme: "light"}},
    getElementById: id => (els[id] ??= new El(id)),
    querySelectorAll: () => [], addEventListener() {}, createElement: () => new El(""),
  },
  window: {open() {}}, console, URLSearchParams, Blob, encodeURIComponent, Date, Math, JSON, Set, Object, String, Number, Promise, Array,
  setInterval() {}, setTimeout: fn => 0, clearTimeout() {},
  fetch: async (url, opt) => { calls.push([url, opt]);
    const body = RESP[url.split("?")[0]] ?? {items: [], total: 0, jobs: [], progress: {}, history: [], done: 1, attempts: []};
    return {ok: true, json: async () => body}; },
});
const STATIC = new URL("../web/static/", import.meta.url);
const FILES = ["app.js", ...fs.readdirSync(STATIC).filter(f => /^view-.*\.js$/.test(f)).sort()];
for (const f of FILES) vm.runInContext(fs.readFileSync(new URL(f, STATIC), "utf8"), ctx, {filename: f});
const run = code => vm.runInContext(code, ctx);
const tick = async (n = 3) => { for (let i = 0; i < n; i++) await new Promise(r => setImmediate(r)); };
const bodyOf = c => JSON.parse(c[1].body);
run(`ask = async o => (o && o.input) ? "1 3" : true`);       // 确认框一律点确定
await run(`boot()`);
await tick();

// —— 外壳: index.html 里引用的脚本都存在, 且恰好是加载的这些 ——
const html = fs.readFileSync(new URL("index.html", STATIC), "utf8");
assert.deepEqual([...html.matchAll(/src="\/static\/([\w.-]+\.js)"/g)].map(m => m[1]).sort(), [...FILES].sort(), "index.html 的脚本清单与 static 目录不一致");
assert.ok(html.includes("boot()"), "index.html 没有调用 boot()");

// —— 启动: 默认落在总览; 侧栏分组 + 失败数角标; 脚注反映登录失效 ——
assert.equal(run(`view`), "dashboard");
assert.equal(els.title.textContent, "总览");
const nav = els.nav.innerHTML;
for (const g of ["工作台", "内容", "运营", "配置"]) assert.ok(nav.includes(`>${g}<`), "侧栏缺分组 " + g);
for (const v of ["dashboard", "jobs", "queue", "library", "studio", "shows", "insights", "sources", "platforms", "settings"]) assert.ok(nav.includes(`go('${v}')`), "侧栏缺入口 " + v);
assert.ok(nav.includes('class="n err">391<'), "队列入口应带失败数角标");
assert.ok(els.foot.innerHTML.includes("1 个失效"), els.foot.innerHTML);
// 总览: 漏斗六段 + 待办只列需要人处理的事
const fn = els.dashFunnel.innerHTML;
assert.ok(fn.includes("go('queue','failed')") && fn.includes(">391<") && fn.includes(">5<") && fn.includes("今日 1 条"), fn);
const todo = els.dashTodo.innerHTML;
assert.ok(todo.includes("抖音 登录失效") && todo.includes("391 条稿件失败") && todo.includes("2 条待发布") && !todo.includes("LLM 未启用"), todo);
assert.ok(todo.includes("ready库存满(10/10条)"), "ready 库存闸门必须进待办, 否则用户会误判每日下载额度没生效");
assert.ok(els.dashQuota.innerHTML.includes("ready库存(条)") && els.dashQuota.innerHTML.includes("ready容量(GB)") && els.dashQuota.innerHTML.includes("批量下载暂停"), els.dashQuota.innerHTML);
assert.ok(els.dashLogin.innerHTML.includes("抖音") && els.dashLogin.innerHTML.includes("tag err"));
const da = els.dashAuto.innerHTML;
assert.ok(da.includes("全天") && da.includes("commentary · edge") && da.includes("2 线关") && da.includes("自动适配") && da.includes("1 线定制"), da);
assert.ok(els.dashMissions.innerHTML.includes("PGL新加坡Major&lt;x&gt;") && els.dashMissions.innerHTML.includes("1 条库存候选") && els.dashMissions.innerHTML.includes("openItem(8226)"), els.dashMissions.innerHTML);
assert.ok(els.view.innerHTML.includes("doAutoDownload(this)") && els.view.innerHTML.includes("今日自动下载"), "总览快捷操作缺今日自动下载按钮");
// 库存满时仍可确认续跑半成品; 但已有下载族任务时重复点击不再打出一个笼统 409
calls.length = 0;
await run(`doAutoDownload()`);
assert.ok(calls.some(c => c[0] === "/api/auto-download" && c[1].method === "POST"), "确认库存闸门后应能启动今日自动下载");
run(`J.jobs = [{id: "jrun", name: "download:auto", status: "running"}]`);
calls.length = 0;
await run(`doDownloadAll()`);
assert.ok(!calls.some(c => c[0] === "/api/download" && c[1].method === "POST"), "下载族任务在跑时不应重复发批量下载");
run(`J.jobs = []`); run(`go("dashboard")`); await tick();
assert.ok(fs.readFileSync("web/static/view-queue.js", "utf8").includes("dwPmeta = m.platform_meta"), "重生成后必须同步 dwPmeta, 否则保存会覆盖分平台文案");
assert.ok(fs.readFileSync("web/static/view-config.js", "utf8").includes('"missions.llm": true'), "missions.llm 前端缺省必须为 true, 否则保存无关设置会静默关闭语义复核");

// —— esc: 五个危险字符全转 ——
assert.equal(run(`esc("<img src=x onerror='a(1)'> & \\"q\\"")`), "&lt;img src=x onerror=&#39;a(1)&#39;&gt; &amp; &quot;q&quot;");
assert.equal(run(`esc(null)`), "");
assert.equal(run(`esc(0)`), "0");

// —— 格式化 / 小部件 ——
assert.equal(run(`fmtNum(9999)`), "9999");
assert.equal(run(`fmtNum(12345)`), "1.2万");
assert.equal(run(`fmtNum(1234567)`), "123万");
assert.equal(run(`fmtDur(61)`), "1:01");
assert.equal(run(`fmtDur(3725)`), "1:02:05");
assert.equal(run(`fmtSpan(59)`), "59 秒");
assert.equal(run(`fmtSpan(192)`), "3 分 12 秒");
assert.equal(run(`fmtSpan(3725)`), "1 小时 2 分");
assert.equal(run(`fmtPoll(null)`), "未启用");
assert.equal(run(`fmtSize(0)`), "—");
assert.equal(run(`fmtSize(1500000000)`), "1.50 GB");
assert.equal(run(`epTag({season: 0, episode: 7})`), "E07");
assert.equal(run(`coverNote({cover:true})`), "");
assert.equal(run(`coverNote({cover:false, cover_msg:"弹窗没关"})`), "封面未设上(弹窗没关)");
assert.ok(run(`subTag({file_path:"/d/1/video_dub.mp4"})`).includes("中文配音"));
assert.ok(run(`subTag({file_path:"/d/1/video_sub.mp4"})`).includes("烧录中字"));
assert.ok(run(`subTag({sub_hold: 1, status: "downloaded", subtitle_path: "/x.srt"})`).includes("待校对字幕"));
assert.ok(run(`ic("play")`).startsWith("<svg") && run(`ic("nope")`).includes("</svg>"));
assert.ok(run(`lineTag("relax")`).includes("🧼 解压") && run(`lineTag("zzz")`).includes("--h:"));
assert.equal(run(`isPrivate({visibility: "private"}) && !isPrivate({series_id: 0, visibility: ""})`), true);

// —— setHtml: 内容相同不重写 DOM ——
run(`var _e = {innerHTML: ""}; setHtml(_e, "<b>1</b>"); _e.innerHTML = "TOUCHED"; setHtml(_e, "<b>1</b>");`);
assert.equal(run(`_e.innerHTML`), "TOUCHED");
run(`setHtml(_e, "<b>2</b>")`);
assert.equal(run(`_e.innerHTML`), "<b>2</b>");

// —— 路由: 进队列页记住状态页签, 非法视图回总览 ——
run(`go("queue", "failed")`);
await tick();
assert.equal(run(`view + "/" + qTab`), "queue/failed");
assert.equal(els.title.textContent, "内容队列");
assert.equal(els.crumb.textContent, "失败");
assert.ok(els.qTabs.innerHTML.includes('class="on" onclick="go(\'queue\',\'failed\')"'));
assert.equal(run(`JSON.stringify(parseHash())`), '["dashboard",""]');

// —— 列表渲染: 站外标题/UP主名里的标签和引号不得原样进 HTML ——
run(`qTotal = 391; qItems = [{id: 7, status: "failed", line: "relax", duration: 61, fail_reason: "<u>boom</u>",
  title: "<img src=x onerror=alert(1)>", uploader: "a'b\\"c<script>", cover_path_url: "/media/7/video.jpg?v=1",
  extra_pub: JSON.stringify({douyin: {ok: true, name: "抖音", cover: false, cover_msg: "<i>x</i>"},
                             kuaishou: {ok: false, name: "快手", msg: "超时"}}),
  stats: {view: 23456, like: 7, favorite: 3, reply: 1}}]; drawQueue();`);
for (const mode of ["grid", "list"]) {
  run(`qMode = "${mode}"; drawQueue()`);
  const list = els.qList.innerHTML;
  assert.ok(!/<img src=x/.test(list) && !/<script>/.test(list) && !/<i>x<\/i>/.test(list) && !/<u>boom/.test(list), mode + ": 未转义的站外内容进了 HTML");
  assert.ok(list.includes("&lt;img src=x onerror=alert(1)&gt;") && list.includes("a&#39;b&quot;c&lt;script&gt;"), mode);
  assert.ok(list.includes('tag warn') && list.includes("抖音 · 封面"), mode + ": 封面未设上没有黄标");
  assert.ok(list.includes('tag err') && list.includes("✗ 快手"), mode + ": 失败平台没有红标");
  assert.ok(list.includes("🧼 解压"), mode + ": 内容线显示名没走 line_icons");
  assert.ok(list.includes("itemAct(7,'retry',this)"), mode + ": 失败稿应给「重试」快捷动作");
  assert.ok(list.includes("加载更多（1/391）"), mode);
}
run(`qMode = "grid"; drawQueue()`);
assert.ok(els.qList.innerHTML.includes("▶ 2.3万"), "B站数据行没渲染");
assert.equal(els.qCount.textContent, "已加载 1 / 共 391 条");
// 失败页出「全部重试」, 待发布页不出
assert.ok(els.qScope.innerHTML.includes("全部重试（391）") && els.qScope.innerHTML.includes("bulkScope('retry'"));
run(`qTab = "ready"; drawQueue();`);
assert.equal(els.qScope.innerHTML, "");

// —— 勾选批量: 勾了出浮动条, 请求体带 ids 不带 filter ——
run(`qTab = "failed"; qPick(7, true)`);
assert.ok(els.qBulk.innerHTML.includes("已选 1 条") && els.qBulk.innerHTML.includes("bulkSel('retry'") && els.qBulk.innerHTML.includes("bulkSel('skip'"), els.qBulk.innerHTML);
assert.ok(els["card-7"].classList.contains("sel"));
assert.equal(els.qScope.innerHTML, "", "有勾选时不再出筛选范围按钮");
calls.length = 0;
await run(`bulkSel("retry", "重试")`);
assert.equal(calls[0][0], "/api/items/bulk");
assert.deepEqual(bodyOf(calls[0]), {action: "retry", ids: [7]});
assert.equal(run(`qSel.size`), 0);

// —— 搜索走后端并带 q; 筛选批量按当前筛选发 filter ——
calls.length = 0;
els.qSearch.value = "金枪鱼 & 寿司";
await run(`qTab = "failed"; qLine = "relax"; loadQueue()`);
assert.ok(calls[0][0].includes("q=" + encodeURIComponent("金枪鱼 & 寿司")) && calls[0][0].includes("line=relax") && calls[0][0].includes("status=failed"), calls[0][0]);
calls.length = 0;
await run(`qTotal = 5; bulkScope("retry", "全部重试")`);
assert.equal(calls[0][0], "/api/items/bulk");
assert.deepEqual(bodyOf(calls[0]), {action: "retry", filter: {line: "relax", q: "金枪鱼 & 寿司"}});
// 「待下载」页签同时查处理到一半的
calls.length = 0; els.qSearch.value = "";
await run(`qTab = "new"; qLine = ""; loadQueue()`);
assert.ok(calls[0][0].includes("status=new,downloaded"), calls[0][0]);

// —— 封面上传: 文件原样当请求体, 不被 JSON.stringify ——
calls.length = 0;
const blob = new Blob(["png-bytes"]);
ctx._blob = blob;
await run(`api("/api/items/1/cover?mode=upload", "POST", _blob)`);
assert.equal(calls[0][1].body, blob);
assert.equal(JSON.stringify(calls[0][1].headers), "{}");   // vm 跨 realm, 不能 deepEqual

// —— 封面页 ——
const box = run(`coverPane({id: 3, file_path: "/x/video.mp4", cover_portrait_path_url: "/media/3/cover_portrait.jpg?v=9"})`);
for (const m of ["text", "llm", "frame", "plain", "upload"]) assert.ok(box.includes(`'${m}'`), m);
assert.ok(box.includes('id="dwPortrait"'));
assert.equal(run(`coverPane({id: 3, file_path: "", cover_path: ""})`), "");
// 已压钩子字回显进输入框(含引号/尖括号需转义), 无记录则空
const box2 = run(`coverPane({id: 3, file_path: "/x/v.mp4", cover_text: {main: '记住<我>', sub: 'a"b'}, cover_portrait_path_url: "/m.jpg"})`);
assert.ok(box2.includes('value="记住&lt;我&gt;"') && box2.includes('value="a&quot;b"'), box2.slice(0, 600));
assert.ok(!run(`coverPane({id: 3, file_path: "/x/v.mp4"})`).match(/value="[^"]+/), "无 cover_text 不应回显");

// —— 抽屉: 详情始终现取(任何视图都能开); 可编辑出表单+平台勾选, 已发布只读; 未登录平台有提示 ——
RESP["/api/items/9"] = {id: 9, status: "ready", line: "relax", title: 'T"1', tags: ["a"], tid: 21, copyright: 1, duration: 5,
  file_path: "/x/video.mp4", pub_platforms: '["bilibili"]', extra_pub: "{}", platform_meta_parsed: {}};
RESP["/api/items/10"] = {id: 10, status: "published", line: "relax", title: "P", tags: [], bvid: "BV1xx", duration: 5,
  extra_pub: JSON.stringify({bilibili: {ok: true, name: "B站", bvid: "BV1xx"}, douyin: {ok: false, name: "抖音", msg: "x"}})};
run(`qItems = [{id: 9}, {id: 10}]`);
await run(`openItem(9)`);
let dw = els.drawer.innerHTML;
assert.ok(dw.includes('id="fTitle"') && dw.includes('value="T&quot;1"') && dw.includes('type="datetime-local"'));
const dwf = dw.replace(/\n\s*/g, " ");
assert.ok(/data-pl="bilibili" checked/.test(dwf) && /data-pl="douyin"\s+>/.test(dwf), "平台勾选没按 pub_platforms 回显");
assert.ok(dw.includes("未登录") && dw.includes("publishItem(9,false,this)") && dw.includes("itemAct(9,'skip',this)"));
for (const t of ["稿件", "封面", "分平台文案", "记录"]) assert.ok(dw.includes(`>${t}</a>`), "抽屉缺页签 " + t);
assert.ok(dw.includes('disabled onclick="dwNav(-1)"') && dw.includes('onclick="dwNav(1)"') && !dw.includes('disabled onclick="dwNav(1)"'), "上一条/下一条应按当前列表位置启用");
assert.ok(els.drawer.classList.contains("open"));
await run(`openItem(10)`);
dw = els.drawer.innerHTML;
assert.ok(!dw.includes('id="fTitle"') && dw.includes("补投未成功平台") && !dw.includes(">分平台文案</a>"), "已发布抽屉应只读并提供补投");
calls.length = 0;
run(`dwSetTab("log")`); await tick();
assert.ok(calls.some(c => c[0] === "/api/items/10/attempts"), "切到「记录」页应拉历次投递");
// 取不到条目: 关抽屉并提示, 不留半截界面
ctx.fetch404 = true;
const realFetch = ctx.fetch;
ctx.fetch = async (url, opt) => url === "/api/items/12345" ? {ok: false, status: 404, text: async () => '{"detail":"条目不存在"}'} : realFetch(url, opt);
await run(`openItem(12345)`);
assert.ok(!els.drawer.classList.contains("open"), "条目不存在应关抽屉");
ctx.fetch = realFetch;

// —— 本地原创线: 来源筛选进请求与批量范围; 卡片/详情不按搬运稿展示 ——
calls.length = 0;
await run(`qTab = "failed"; qSetOrigin("local")`);
await tick();
assert.ok(calls.some(c => c[0].includes("origin=local")), "来源筛选没进 /api/items 请求");
calls.length = 0;
await run(`qTotal = 2; bulkScope("retry", "全部重试")`);
assert.deepEqual(bodyOf(calls[0]), {action: "retry", filter: {origin: "local"}});
await tick();
const local21 = {id: 21, status: "new", platform: "local", line: "local", orig_title: "我的片子", uploader: "", source_url: "", tags: [], duration: 30,
  file_path: "/d/21/video.mp4", extra_pub: "{}"};
ctx._it = local21;
run(`qTab = "new"; qTotal = 1; qItems = [_it]; drawQueue();`);
assert.ok(els.qList.innerHTML.includes("本地原创") && els.qList.innerHTML.includes(">原创<") && els.qList.innerHTML.includes("itemAct(21,'process',this)"), "本地稿卡片没标原创/没走 process");
RESP["/api/items/21"] = local21;
await run(`openItem(21)`);
dw = els.drawer.innerHTML;
assert.ok(dw.includes("开始处理") && !dw.includes('href="#"') && !dw.includes("未知来源"), "本地稿详情不应出下载/来源链接");
calls.length = 0;
await run(`itemAct(21, "process")`);
assert.equal(calls[0][0], "/api/items/21/process");      // 本地稿走 import 任务族, 不排订阅源下载队
assert.equal(calls[0][1].method, "POST");
calls.length = 0;
await run(`itemAct(21, "clean")`);
assert.equal(calls[0][0], "/api/items/21/files"); assert.equal(calls[0][1].method, "DELETE");
run(`closeDrawer(); qOrigin = ""`);
run(`openImport()`);
run(`$("impLine").value = "vlog"; $("impTitle").value = " 我的标题 "; $("impTags").value = "a，b"; $("impSub").value = "never"; $("impDesc").value = ""; $("impDub").value = "off"`);
assert.deepEqual(JSON.parse(run(`JSON.stringify(importOpts())`)), {line: "vlog", title: "我的标题", desc: "", tags: "a，b", subtitle: "never", dub: "off"});

// —— 条目级处理策略 + 分平台文案: 回显并进 PATCH 体 ——
RESP["/api/items/30"] = {id: 30, status: "new", platform: "local", line: "local", orig_title: "t", uploader: "", tags: ["a"], tid: 21, copyright: 1,
  sub_policy: "never", dub_policy: "off", file_path: "/d/30/v.mp4", extra_pub: "{}", platform_meta_parsed: {douyin: {title: "抖音版", tags: ["短"]}}};
ctx._it = RESP["/api/items/30"];
run(`qItems = [_it]; qTab = "new"; drawQueue()`);
assert.ok(els.qList.innerHTML.includes(">不配音<"), "dub_policy=off 卡片标签缺失");
await run(`openItem(30)`);
dw = els.drawer.innerHTML;
assert.ok(dw.includes('id="fSub"') && dw.includes('id="fDub"') && dw.includes('value="never" selected') && dw.includes('value="off" selected'), "策略下拉未回显");
assert.ok(dw.includes('id="pmTitle"') && dw.includes('id="pmCover"'), "分平台文案页缺失");
run(`for (const id of ["fSub","fDub","fTitle","fDesc","fTags","fTid","fMission","fCopy","fDtime","pmPlat","pmTitle","pmDesc","pmTags","pmCover","pmDtime"]) $(id)`);
els.fSub.value = "never"; els.fDub.value = "off"; els.fTitle.value = "t"; els.fTags.value = "a"; els.fDesc.value = "";
els.fTid.value = "21"; els.fMission.value = ""; els.fCopy.value = "1"; els.fDtime.value = "";
els.pmPlat.value = "douyin"; run(`pmetaFill()`);
assert.equal(els.pmTitle.value, "抖音版", "切平台应回显该平台已存文案");
els.pmTitle.value = "抖音版2"; els.pmTags.value = "短, 爆款";
calls.length = 0;
await run(`saveItem(30)`);
assert.equal(calls[0][0], "/api/items/30"); assert.equal(calls[0][1].method, "PATCH");
const pb = bodyOf(calls[0]);
assert.equal(pb.dub_policy, "off"); assert.equal(pb.sub_policy, "never");
assert.equal(pb.platform_meta.douyin.title, "抖音版2");
assert.deepEqual(pb.platform_meta.douyin.tags, ["短", "爆款"]);
assert.ok(!("dtime" in pb), "没动过定时框不应写 dtime");
run(`closeDrawer()`);

// —— 任务中心: 列表/详情/终止/强制终止/跳过当前条目/重跑 ——
assert.equal(run(`jobTitle("download")`), "批量下载加工");
assert.equal(run(`jobTitle("download:auto")`), "今日自动下载");
assert.equal(run(`jobTitle("download:12")`), "下载加工 #12");
assert.equal(run(`jobTitle("publish-all")`), "批量发布");
assert.equal(run(`jobTitle("publish:s3")`), "片库上传 · 剧 #3");
assert.equal(run(`jobTitle("fetch:follow3")`), "追更检查 · 剧 #3");
assert.equal(run(`jobTitle("import:8")`), "处理本地稿 #8");
assert.equal(run(`jobRerunPath("download:12")`), "/api/items/12/download");
assert.equal(run(`jobRerunPath("import:8")`), "/api/items/8/process");
assert.equal(run(`jobRerunPath("poll")`), "/api/poll");
assert.equal(run(`jobRerunPath("download:auto")`), "/api/auto-download");
assert.equal(run(`jobRerunPath("publish:s3")`), "", "片库上传没有可原样重跑的接口");
const now = Math.floor(Date.now() / 1000);
RESP["/api/jobs"] = {jobs: [
  {id: "aaaa1111", name: "download", status: "running", ts: now - 30, log: ["[2/5] 下载 #7 <x>"], log_t: [now], items: [6, 7], item: {id: 7, idx: 2, total: 5},
   can_cancel: true, can_skip: true, stopping: "", shielded: false},
  {id: "bbbb2222", name: "publish:9", status: "error", ts: now - 600, ended: now - 500, result: "全部勾选平台投递失败", log: [], items: [9]}]};
RESP["/api/progress"] = {progress: {7: {stage: "转写中", pct: 0.43, detail: "<b>small</b>"}}};
RESP["/api/job-history"] = {history: [{t: now - 500, job: "publish:9", status: "error", brief: "全部勾选平台投递失败", id: "bbbb2222", dur: 100},
                                      {t: now - 9000, job: "poll", status: "done", brief: "共3条, 成功3"}]};
RESP["/api/jobs/aaaa1111"] = {id: "aaaa1111", name: "download", status: "running", ts: now - 30, log: ["[1/5] 下载 #6", "#6 失败: <script>", "[2/5] 下载 #7"], log_t: [now - 30, now - 20, now - 10],
  item: {id: 7, idx: 2, total: 5}, can_cancel: true, can_skip: true, stopping: "", shielded: false,
  items: [{id: 6, title: "六号<i>", status: "failed", line: "relax", cover_url: "", fail_reason: "下载失败"}, {id: 7, title: "七号", status: "downloaded", line: "relax", cover_url: "/c7.jpg"}]};
RESP["/api/jobs/bbbb2222"] = {id: "bbbb2222", name: "publish:9", status: "error", ts: now - 600, ended: now - 500, result: "全部勾选平台投递失败", trace: "Traceback <x>",
  log: ["发布 #9"], log_t: [now - 600], can_cancel: false, can_skip: false, items: [{id: 9, title: "九号", status: "failed", line: "relax", cover_url: ""}]};
run(`go("jobs")`);
await tick(6);
await run(`pollJobs()`); await tick(6);
assert.equal(run(`view`), "jobs");
assert.ok(els.nav.innerHTML.includes('class="n run">1<'), "任务入口应带在跑数角标");
assert.equal(els.jobsPillText.textContent, "1 个任务在跑");
const jl = els.jobLs.innerHTML;
assert.ok(jl.includes("进行中 · 1") && jl.includes("批量下载加工") && jl.includes("#7 转写中 43%") && jl.includes(">2/5<"), jl);
assert.ok(jl.includes("发布 #9") && jl.includes("全部勾选平台投递失败") && jl.includes("轮询订阅源") && jl.includes("jobPick('bbbb2222')"), jl);
assert.ok(!jl.includes("<b>small</b>") && jl.includes("&lt;b&gt;small&lt;/b&gt;"), "进度详情未转义");
assert.equal(run(`jobSel`), "aaaa1111", "默认选中在跑的任务");
const jh = els.jdHead.innerHTML;
assert.ok(jh.includes("jobCancel('aaaa1111')") && jh.includes("jobForce('aaaa1111')") && jh.includes("jobSkipItem('aaaa1111')") && !jh.includes("jobRerun("), jh);
assert.ok(els.jdFacts.innerHTML.includes("第 2 / 5 条"));
assert.ok(els.jdNow.innerHTML.includes("正在处理 #7") && els.jdNow.innerHTML.includes("转写中 43%") && els.jdNow.innerHTML.includes("openItem(7)"), els.jdNow.innerHTML);
const ji = els.jdItems.innerHTML;
assert.ok(ji.includes("六号&lt;i&gt;") && !ji.includes("<i>") && ji.includes("openItem(6)") && ji.includes("下载失败"), ji);
const jlog = els.jdLog.innerHTML;
assert.ok(jlog.includes("&lt;script&gt;") && !jlog.includes("<script>") && jlog.includes('class="l e"') && jlog.includes("<time>"), jlog);
assert.equal(els.jdLogN.textContent, "3 行");
els.jdLogQ.value = "失败"; run(`drawJobLog()`);
assert.equal(els.jdLogN.textContent, "1 / 3 行");
els.jdLogQ.value = "";
calls.length = 0;
await run(`jobCancel("aaaa1111")`);
assert.equal(calls[0][0], "/api/jobs/aaaa1111/cancel"); assert.deepEqual(bodyOf(calls[0]), {});
calls.length = 0;
await run(`jobForce("aaaa1111")`);
assert.deepEqual(bodyOf(calls[0]), {force: true});
calls.length = 0;
await run(`jobSkipItem("aaaa1111")`);
assert.equal(calls[0][0], "/api/jobs/aaaa1111/skip-item"); assert.equal(calls[0][1].method, "POST");
// 失败的任务: 错误 + 堆栈 + 可重跑; 条目行给「重试」
run(`go("jobs", "bbbb2222")`); await tick(6);
assert.ok(els.jdHead.innerHTML.includes(`jobRerun('publish:9')`) && !els.jdHead.innerHTML.includes("jobCancel("), els.jdHead.innerHTML);
assert.ok(els.jdErr.innerHTML.includes("全部勾选平台投递失败") && els.jdErr.innerHTML.includes("Traceback &lt;x&gt;"));
assert.ok(els.jdItems.innerHTML.includes("itemAct(9,'retry',this)"), els.jdItems.innerHTML);
calls.length = 0;
await run(`jobRerun("publish:9")`);
assert.equal(calls[0][0], "/api/items/9/publish");
// 筛选
run(`jobSetFilter("bad")`);
assert.ok(els.jobLs.innerHTML.includes("发布 #9") && !els.jobLs.innerHTML.includes("批量下载加工"));
run(`jobSetFilter("all")`);
// 总览的任务卡 + 处理中条目的抽屉都能直接终止
run(`go("dashboard")`); await tick();
assert.ok(els.dashJobs.innerHTML.includes("jobCancel('aaaa1111')") && els.dashJobs.innerHTML.includes("go('jobs','aaaa1111')") && els.dashJobs.innerHTML.includes("#7 转写中 43%"), els.dashJobs.innerHTML);
RESP["/api/items/7"] = {id: 7, status: "downloaded", line: "relax", title: "七号", tags: [], duration: 5, file_path: "/x/7.mp4", extra_pub: "{}"};
await run(`openItem(7)`);
dw = els.drawer.innerHTML;
assert.ok(dw.includes("正在处理") && dw.includes("jobCancel('aaaa1111')") && dw.includes("go('jobs','aaaa1111')") && dw.includes('id="dprog-7"'), "处理中条目的抽屉应能查看/终止任务");
run(`closeDrawer()`);
RESP["/api/jobs"] = {jobs: []}; RESP["/api/progress"] = {progress: {}};
await run(`pollJobs()`); await tick(6);
assert.equal(els.jobsPillText.textContent, "空闲");

// —— 素材库 / 创作工坊 / 数据 ——
run(`go("library")`);
await tick();
assert.equal(run(`view`), "library");
assert.ok(els.view.innerHTML.includes("采集单个链接") && els.view.innerHTML.includes("全文搜索") && els.view.innerHTML.includes("重建索引") && els.view.innerHTML.includes("libHasFile"), "素材库骨架缺失");
calls.length = 0;
els.libq.value = "拉面"; els.libHasFile.checked = true;
await run(`loadLibrary()`);
assert.ok(calls.some(c => c[0].startsWith("/api/library?") && c[0].includes("q=" + encodeURIComponent("拉面")) && c[0].includes("require_file=true")), calls.map(c => c[0]).join(","));
run(`for (const id of ["urlImport", "urlLine", "urlProc", "urlBtn"]) $(id)`);
els.urlImport.value = "https://x/v"; els.urlLine.value = ""; els.urlProc.checked = true;
RESP["/api/import-url"] = {ok: true, id: 77, job_id: "j"};
calls.length = 0;
await run(`doImportUrl()`);
assert.deepEqual(bodyOf(calls[0]), {url: "https://x/v", line: "url", process: true});
run(`go("studio")`);
await tick();
assert.equal(run(`view`), "studio");
assert.ok(els.view.innerHTML.includes("母素材") && els.view.innerHTML.includes("ffmpeg"), "创作工坊选择页骨架缺失");
run(`$("clipSegs").value = "12.5-28\\n65 ~ 82"; $("clipTarget").value = "45"; $("clipAspect").value = "9:16"; $("clipTitle").value = " 短 "`);
assert.deepEqual(JSON.parse(run(`JSON.stringify(clipBody())`)), {target_sec: 45, aspect: "9:16", title: "短",
  segments: [{start: 12.5, end: 28, reason: "人工指定"}, {start: 65, end: 82, reason: "人工指定"}]});
calls.length = 0;
run(`go("insights")`);
await tick();
assert.equal(run(`view`), "insights");
assert.ok(calls.some(c => c[0] === "/api/analytics/overview") && calls.some(c => c[0] === "/api/calendar"), "数据页没拉分析/日历接口");

// —— 片库: 海报墙(搜索/筛选/一步添加) → 详情(分集 / 添加内容 / 设置) → 请求体 ——
RESP["/api/series"].series[0] = {...RESP["/api/series"].series[0], processing: 1, held: 1, failed: 0, year: "2011", orig_title: "Black Mirror"};
RESP["/api/series"].series.push({id: 4, title: "奥本海默", kind: "movie", episodes: 1, ready: 1, published: 0, processing: 0, held: 0, failed: 0, poster_url: "", cover_url: ""});
run(`go("shows")`);
await tick();
assert.equal(run(`view`), "shows");
assert.ok(els.view.innerHTML.includes("showLookup(") && els.view.innerHTML.includes("showAddFolder()") && els.view.innerHTML.includes('id="showFind"'), "片库首页骨架缺失");
assert.ok(!els.view.innerHTML.includes("showNewKind"), "新建不该再强制先选类型");
const sg = els.showsGrid.innerHTML;
assert.ok(sg.includes("go('shows','3')") && sg.includes("黑镜&lt;b&gt;") && sg.includes("2 集") && sg.includes('src="/media/_posters/3.jpg?v=1"'), sg);
assert.ok(sg.includes("追更中") && sg.includes("处理中 1") && sg.includes("待校对 1") && sg.includes("电视剧 · 2011") && sg.includes(">电影<"), "海报卡缺状态角标/分类");
// 分类只列片库里实际有的; 状态筛选同理
assert.ok(els.showKinds.innerHTML.includes("showSetKind('movie')") && els.showKinds.innerHTML.includes("showSetKind('tv')") && !els.showKinds.innerHTML.includes("anime"), els.showKinds.innerHTML);
assert.ok(els.showSts.innerHTML.includes("showSetSt('held')") && !els.showSts.innerHTML.includes("showSetSt('failed')"), els.showSts.innerHTML);
run(`showSetKind("movie")`);
assert.ok(els.showsGrid.innerHTML.includes("奥本海默") && !els.showsGrid.innerHTML.includes("黑镜"), "分类筛选没生效");
run(`showSetKind("")`);
els.showFind.value = "black mi"; run(`drawShows()`);       // 输入框同时是片库搜索: 原名也能搜到
assert.ok(els.showsGrid.innerHTML.includes("黑镜") && !els.showsGrid.innerHTML.includes("奥本海默"), "片库搜索没按原名/片名过滤");
// 输入片名 → 查资料 → 点海报即建好(分类跟着资料走); 也可以不配资料直接按分类建
RESP["/api/showmeta/search"] = {errors: {tmdb: "x"}, results: [{source: "douban", id: "9", title: "绝命毒师<i>", year: "2008", kind: "tv", poster: "https://img3.doubanio.com/p.jpg"}]};
RESP["/api/series/9"] = {series: {id: 9, title: "绝命毒师", kind: "tv"}, episodes: []};
els.showFind.value = "绝命毒师";
calls.length = 0;
await run(`showLookup()`);
assert.deepEqual(bodyOf(calls[0]), {q: "绝命毒师"});
const ab = els.showAddBox.innerHTML;
assert.ok(ab.includes("绝命毒师&lt;i&gt;") && !ab.includes("<i>") && ab.includes("showCreateFrom(0,this)") && ab.includes("tmdb 连不上") && ab.includes("2008 · 电视剧 · douban"), ab);
for (const k of ["tv", "movie", "anime", "show", "doc", "other"]) assert.ok(ab.includes(`showCreate('${k}')`), "直接新建缺分类 " + k);
const seriesGet = RESP["/api/series"];
RESP["/api/series"] = {ok: true, id: 9, series: seriesGet.series};
calls.length = 0;
await run(`showCreateFrom(0)`);
assert.equal(calls[0][0], "/api/series"); assert.equal(bodyOf(calls[0]).candidate.id, "9"); assert.equal(bodyOf(calls[0]).title, "绝命毒师<i>");
await tick(5);
assert.equal(run(`showTab`), "add", "空的新剧应直接落在「添加内容」");
run(`go("shows")`); await tick();
els.showFind.value = "某动画";
calls.length = 0;
await run(`showCreate("anime")`);
assert.deepEqual(bodyOf(calls[0]), {title: "某动画", kind: "anime"});
RESP["/api/series"] = seriesGet;
// 从本机文件夹一步添加: 目录浏览 → 选定 → from-path
RESP["/api/fs/browse"] = {path: "/Users/me/Downloads", parent: "/Users/me", shortcuts: [{name: "下载", path: "/Users/me/Downloads"}],
  dirs: [{name: "Black.Mirror.S03<b>", path: "/Users/me/Downloads/Black.Mirror.S03", videos: 6}], files: [{name: "a.mkv", path: "/Users/me/Downloads/a.mkv", size: 1500000000}]};
RESP["/api/series/from-path"] = {ok: true, id: 3, title: "Black Mirror", created: true, imported: 6, results: []};
run(`go("shows")`); await tick();
run(`showAddFolder()`); await tick();
const fl = els.fsList.innerHTML;
assert.ok(fl.includes("Black.Mirror.S03&lt;b&gt;") && !fl.includes("<b>") && fl.includes("6 个视频") && fl.includes("fsEnter(0)") && fl.includes("fsPickFile(0)") && fl.includes("1.50 GB"), fl);
assert.equal(els.fsPath.value, "/Users/me/Downloads");
calls.length = 0;
run(`fsPick()`); await tick(6);
const fp = calls.find(c => c[0] === "/api/series/from-path");
assert.deepEqual(bodyOf(fp), {path: "/Users/me/Downloads", process: true});

run(`go("shows", "3")`);
await tick(5);
const sv = els.view.innerHTML;
for (const t of ["分集", "添加内容", "设置"]) assert.ok(sv.includes(`>${t}</a>`), "详情页缺页签 " + t);
assert.ok(sv.includes("术语表") && sv.includes('value="Black Mirror"') && sv.includes("Lacie = 蕾西"), "搜索框应预填原名, 术语表应回显");
assert.ok(sv.includes('id="showFollow" checked') && sv.includes("showFollowNow(") && sv.includes("showBrowse()"), "追更控件/浏览按钮缺失");
for (const k of ["tv", "movie", "anime", "show", "doc", "other"]) assert.ok(sv.includes(`<option value="${k}"`), "分类下拉缺 " + k);
// 熟肉链路体检: 翻译模型不可用要在页面顶上直说
assert.ok(sv.includes("翻译模型不可用") && !sv.includes("字幕功能未启用"), "熟肉体检提示缺失");
const hero = els.showHero.innerHTML;
assert.ok(hero.includes("/media/_posters/3.jpg") && hero.includes("一部&lt;科幻&gt;剧") && hero.includes("2011 · Black Mirror") && hero.includes("重新匹配资料") && hero.includes("来源 douban"), hero);
assert.ok(hero.includes("playEp(53)") && hero.includes("播放 S03E02") && hero.includes("showFollowSet(this.checked)") && hero.includes("showSetTab('add')"), "资料头应给「播放下一集/追更/添加内容」: " + hero);
const er = els.showEps.innerHTML;
assert.ok(er.includes("S03E01") && er.includes("正片") && er.includes("✓ YouTube") && er.includes("第 3 季") && er.includes("未分季"), er);
assert.ok(er.includes("✓ B站 · 私密") && er.includes("⚠ 快手 当前公开"), "私密回读结论没体现在分集行");
assert.equal(els.showEpCnt.textContent, "共 3 集 · 可看 1 · 已看 0 · 已备份 0");
assert.ok(els.showEpActs.innerHTML.includes("处理未完成的 1 集"), els.showEpActs.innerHTML);
// 有本地文件的分集: 点整行就播; 没文件的点开详情。待校对出「校对字幕」而不是「处理」; 就绪的可单集上传; 都能改集号
assert.ok(er.includes('onclick="playEp(53)"') && er.includes('onclick="openItem(51)"') && er.includes("watchToggle(53)"), "分集行主动作不对");
assert.ok(er.includes("校对字幕") && !er.includes("itemAct(53,'process'"), "待校对分集行动作不对");
assert.ok(er.includes("showPublish(this,51)") && er.includes("itemAct(52,'process',this)") && er.includes("showRenumber(52)") && !er.includes("showPublish(this,52)"), er);
assert.equal(run(`watchInfo(53)`), "", "没有观看记录不出徽标");
assert.deepEqual(JSON.parse(run(`JSON.stringify(showGaps([{episode: 1}, {episode: 2}, {episode: 5}]))`)), [3, 4]);
// 不支持私密的平台禁选; B站可用且已登录时默认勾上; 未登录的给提示
const sp = els.showPlats.innerHTML.replace(/\n\s*/g, " ");
assert.ok(/data-pl="bilibili"[^>]*> <input type="checkbox" class="show-plat"\s+checked>/.test(sp), sp);
assert.ok(/data-pl="youtube"[^>]*> <input type="checkbox" class="show-plat"\s+>/.test(sp) && sp.includes("未登录"), sp);
assert.ok(/data-pl="douyin"[^>]*> <input type="checkbox" class="show-plat" disabled\s*>/.test(sp) && sp.includes("上传器暂不支持仅自己可见"), sp);
// 追更开关在资料头上一点即存
calls.length = 0;
await run(`showFollowSet(false)`);
assert.equal(calls[0][0], "/api/series/3"); assert.deepEqual(bodyOf(calls[0]), {follow: false});
// 校对字幕在条目抽屉里: 打开译文 → 保存 → 确认并烧录
RESP["/api/items/53"] = RESP["/api/series/3"].episodes[2];
await run(`openItem(53)`);
dw = els.drawer.innerHTML;
assert.ok(dw.includes("校对字幕") && dw.includes("subLoad(53,this)") && dw.includes("仅自己可见"), "待校对分集的抽屉缺字幕校对入口");
await run(`subLoad(53)`);
assert.ok(els.subEditor.innerHTML.includes("你好&lt;b&gt;") && els.subEditor.innerHTML.includes("确认并烧录"), els.subEditor.innerHTML.slice(0, 300));
run(`$("subText").value = "1\\n00:00:01,000 --> 00:00:02,000\\n你好呀\\n"`);
calls.length = 0;
await run(`subSave(53, null, true)`);
assert.equal(calls[0][1].method, "PUT"); assert.ok(bodyOf(calls[0]).text.includes("你好呀"));
assert.equal(calls[1][0], "/api/items/53/subtitle/approve");
// 片库分集抽屉: 不支持私密的平台不可勾, 「重生成」换成「复位标题」
RESP["/api/items/51"] = {id: 51, status: "ready", series_id: 3, platform: "local", line: "series", title: "黑镜 S03E01", tags: [], tid: 21, copyright: 1,
  file_path: "/d/51/video_sub.mp4", pub_platforms: "", extra_pub: "{}"};
await run(`openItem(51)`);
const pdw = els.drawer.innerHTML.replace(/\n\s*/g, " ");
assert.ok(pdw.includes("仅自己可见") && pdw.includes("复位标题") && !pdw.includes("重生成"), "片库分集抽屉缺私密标/复位标题");
assert.ok(/class="f-plat" data-pl="bilibili"/.test(pdw) && !/class="f-plat" data-pl="douyin"/.test(pdw) && pdw.includes("该平台不支持仅自己可见"), "抽屉里不支持私密的平台应禁选");
run(`closeDrawer()`);
// 搜索: 候选表转义站外标题, 单源报错可见
run(`for (const id of ["showQ","showExpand","showPath","showSubPol","showTitle","showOrig","showColl","showKind","showGloss","showReview","showFollow","showFollowQ","showFollowS","showTid"]) $(id)`);
els.showQ.value = "黑镜"; els.showExpand.checked = true;
calls.length = 0;
await run(`showSearch()`);
assert.deepEqual(bodyOf(calls[0]), {q: "黑镜", expand: true});
const sc = els.showCands.innerHTML;
assert.ok(sc.includes("Black.Mirror.S03E01.1080p&lt;i&gt;") && !sc.includes("<i>") && sc.includes("1.50 GB") && sc.includes(">120<")
          && sc.includes("prowlarr · magnet") && sc.includes("broken: boom") && sc.includes("showFetch("), sc);
// 搜索源: 已接入的列出来; 页面上能直接再接一个(写 finder.providers), 不用跑设置页
assert.equal(els.showSrcN.textContent, "已接入 1 个源: prowlarr");
assert.equal(els.showSrcBox.innerHTML, "", "已有源时接入表单默认收起");
run(`showSrcToggle(true)`);
assert.ok(els.showSrcBox.innerHTML.includes('id="srcKind"') && els.showSrcBox.innerHTML.includes("showSrcSave(this)") && els.showSrcBox.innerHTML.includes("Prowlarr"), els.showSrcBox.innerHTML.slice(0, 300));
run(`for (const id of ["srcKind", "srcName", "srcUrl", "srcKey", "showLink"]) $(id)`);
els.srcKind.value = "torznab"; els.srcName.value = "Jackett"; els.srcUrl.value = "http://127.0.0.1:9117/api"; els.srcKey.value = "k1";
calls.length = 0;
await run(`showSrcSave()`);
assert.equal(calls[0][0], "/api/settings"); assert.equal(calls[0][1].method, "PUT");
assert.deepEqual(bodyOf(calls[0]), {finder: {providers: {jackett: {kind: "torznab", enabled: true, url: "http://127.0.0.1:9117/api", api_key: "k1"}}}});
els.srcKind.value = "ytdlp"; els.srcName.value = ""; els.srcUrl.value = "";
calls.length = 0;
await run(`showSrcSave()`);
assert.deepEqual(bodyOf(calls[0]), {finder: {providers: {ytdlp: {kind: "ytdlp", enabled: true, prefix: "ytsearch"}}}});
els.srcKind.value = "http"; els.srcName.value = "mine"; els.srcUrl.value = "https://x/api?kw=abc";
calls.length = 0;
await run(`showSrcSave()`);
assert.ok(!calls.some(c => c[1]?.method === "PUT"), "自定义接口地址缺 {q} 不应保存");
// 粘贴链接直接下载: 不需要任何搜索源
els.showLink.value = "magnet:?xt=urn:btih:ABC"; els.showReview.checked = false;
calls.length = 0;
await run(`showFetchLink()`);
assert.equal(calls[0][0], "/api/finder/fetch");
assert.deepEqual(bodyOf(calls[0]), {series_id: 3, candidates: [{url: "magnet:?xt=urn:btih:ABC", title: "magnet:?xt=urn:btih:ABC"}], process: true, review: false});
els.showLink.value = "ftp://nope";
calls.length = 0;
await run(`showFetchLink()`);
assert.equal(calls.length, 0, "非 magnet/http 链接不应提交");
// 一个源都没接时: 点搜索不发请求, 直接展开接入表单
run(`showCur._sources = []; showSrcOpen = false; drawShowSrc()`);
assert.equal(els.showSrcN.textContent, "还没有接入搜索源");
assert.ok(els.showSrcBox.innerHTML.includes("先接一个搜索源才能按片名搜") && els.showSrcBox.innerHTML.includes("粘贴链接下载"));
els.showQ.value = "黑镜";
calls.length = 0;
await run(`showSearch()`);
assert.ok(!calls.some(c => c[0] === "/api/finder/search"), "没有搜索源时不应发搜索请求");
run(`showCur._sources = [{name: "prowlarr", kind: "torznab"}]`);
// 导入: 路径+字幕策略+校对开关进 POST 体(一处设置, 找资源与导入共用)
els.showPath.value = "/tv/Black.Mirror.S03"; els.showSubPol.value = "subs_only"; els.showReview.checked = true;
RESP["/api/series/3/import"] = {imported: 2, results: [{ok: true}, {ok: true}]};
calls.length = 0;
await run(`showImport()`);
assert.equal(calls[0][0], "/api/series/3/import");
assert.deepEqual(bodyOf(calls[0]), {path: "/tv/Black.Mirror.S03", subtitle: "subs_only", process: true, review: true});
// 保存设置(含分类与追更字段)
els.showFollow.checked = true; els.showFollowQ.value = "Black Mirror S03"; els.showFollowS.value = "3"; els.showTid.value = "0";
els.showTitle.value = "黑镜"; els.showOrig.value = "Black Mirror"; els.showColl.value = "黑镜合集"; els.showKind.value = "anime"; els.showGloss.value = "A = 甲";
calls.length = 0;
await run(`showSave()`);
assert.equal(calls[0][1].method, "PATCH");
assert.deepEqual(bodyOf(calls[0]), {title: "黑镜", orig_title: "Black Mirror", collection: "黑镜合集", kind: "anime", glossary: "A = 甲", tid: 0,
   follow: true, follow_q: "Black Mirror S03", follow_season: 3});
calls.length = 0;
await run(`showMetaSearch()`);
const mc = els.showMetaCands.innerHTML;
assert.ok(mc.includes("黑镜 第一季&lt;i&gt;") && !mc.includes("<i>") && mc.includes("showMetaApply(0,this)") && mc.includes("tmdb 连不上") && mc.includes("2011 · douban"), mc);
calls.length = 0;
await run(`showMetaApply(0)`);
assert.equal(calls[0][0], "/api/series/3/meta/apply");
assert.equal(bodyOf(calls[0]).candidate.source, "douban");
calls.length = 0;
await run(`showFollowNow()`);
assert.equal(calls[0][0], "/api/series/3/follow-check");
// 改集号走自家输入框(假 ask 返回 "1 3")
calls.length = 0;
await run(`showRenumber(52)`);
assert.equal(calls[0][0], "/api/series/3/episodes/52"); assert.deepEqual(bodyOf(calls[0]), {season: 1, episode: 3});


// —— 订阅源: RSS 类型与过滤字段进入 POST 体 ——
run(`go("sources")`);
await tick();
assert.ok(els.view.innerHTML.includes('value="rss"') && els.view.innerHTML.includes("包含关键词") && els.view.innerHTML.includes("srcToggleForm()"), "订阅源表单缺失");
assert.ok(els.srcBody.innerHTML.includes("休渔") && els.srcBody.innerHTML.includes("线水位满(4/4)"), "调度休渔必须显示为休渔, 不能混同源故障");
run(`for (const id of ["newsrc-name","newsrc-url","newsrc-kind","newsrc-line","newsrc-limit","newsrc-tid","newsrc-sub","newsrc-langcost","newsrc-minh","newsrc-inc","newsrc-exc","newsrc-mind","newsrc-maxd"]) $(id)`);
els["newsrc-name"].value = "rsstest"; els["newsrc-url"].value = "https://rsshub.test/feed"; els["newsrc-kind"].value = "rss";
els["newsrc-line"].value = "vlog"; els["newsrc-inc"].value = "美食,旅行"; els["newsrc-mind"].value = "60";
els["newsrc-langcost"].value = "low"; els["newsrc-minh"].value = "720";
calls.length = 0;
await run(`srcAdd()`);
const srcBody = bodyOf(calls.find(c => c[0] === "/api/sources" && c[1].method === "POST"));
assert.equal(srcBody.kind, "rss");
assert.equal(srcBody.keyword_include, "美食,旅行");
assert.equal(srcBody.min_duration, "60");
assert.equal(srcBody.language_cost, "low");
assert.equal(srcBody.min_height, "720");

// —— 平台: 卡片渲染 + 开关写 extra_platforms ——
run(`go("platforms")`);
await tick();
const pg = els.platGrid.innerHTML;
assert.ok(pg.includes("openBiliLogin()") && pg.includes("platLogin('douyin',this)") && pg.includes("platToggle('douyin',this.checked)") && pg.includes("已启用但未登录"), pg.slice(0, 800));
calls.length = 0;
await run(`platSet("douyin", "offset_min", 30)`);
assert.deepEqual(bodyOf(calls[0]), {extra_platforms: {douyin: {offset_min: 30}}});

// —— 设置: 每个字段都能渲染; 通知是结构化表单 ——
run(`_cfg = {settings: {notify: {bark: "https://b/k/", email: {host: "smtp.x", ssl: false}}, idle_window: "02:00-07:00"}, dub: {enabled: true, backend: "edge"}, subtitles: {policy: {relax: "never"}},
  llm: {profiles: {translate: {backend: "api", model: "deepseek-chat", api_key: "***"}}},
  finder: {providers: {prowlarr: {kind: "torznab", url: "http://127.0.0.1:9696/1/api", api_key: "***"}, yt: {kind: "ytdlp", prefix: "ytsearch", enabled: false}}}}`);
const allFields = run(`SGROUPS.map(g => g[2].map(f => settingField(...f)).join("")).join("")`);
// 按任务接模型: 结构化表单回显; 搜索源: 每源一行, yt-dlp 前缀回显在地址栏, 停用的不勾
assert.ok(allFields.includes('id="prof-translate-model"') && allFields.includes('value="deepseek-chat"') && allFields.includes('id="prof-search-api_key"'), "llm.profiles 表单缺失");
assert.ok(allFields.includes('<option value="api" selected>'), "任务模型后端未回显");
const af = allFields.replace(/\n\s*/g, " ");
assert.ok(/data-pl="prowlarr">.*?value="http:\/\/127\.0\.0\.1:9696\/1\/api".*?class="prov-on" checked/.test(af), "搜索源行缺失");
assert.ok(/data-pl="yt">.*?value="ytsearch".*?class="prov-on" >/.test(af) && allFields.includes("provAdd('cfg-finder.providers')"), "yt-dlp 搜索源行/添加按钮缺失");
assert.ok(allFields.includes('id="ntf-bark"') && allFields.includes('value="https://b/k/"'));
assert.ok(allFields.includes('id="ntf-email-host"') && allFields.includes('value="smtp.x"') && allFields.includes('id="ntf-email-ssl" >'));
assert.ok(allFields.includes('id="cfg-dub.enabled" checked') && allFields.includes('value="02:00-07:00"'));
assert.ok(allFields.includes('data-pl="relax"') && allFields.includes("<option selected>never</option>"));
assert.ok(allFields.includes('id="cfg-settings.commentary_filter_lines"') && allFields.includes('value="*"'), "解说硬过滤缺省值必须显式回显*, 防保存无关设置静默关闭");
assert.ok(!allFields.includes("undefined"), "设置表单里渲染出了 undefined");
const keys = JSON.parse(run(`JSON.stringify(SGROUPS.flatMap(g => g[2].map(f => f[0])))`));
assert.equal(new Set(keys).size, keys.length, "SGROUPS 有重复键");
assert.equal((allFields.match(/data-s="/g) || []).length >= keys.length - 2, true, "设置字段应带 data-s 供搜索");
// 设置页: 分组导航 + 搜索框 + 保存条
run(`go("settings")`);
await tick(5);
assert.ok(els.view.innerHTML.includes('id="setQ"') && els.view.innerHTML.includes("setJump('dub')") && els.view.innerHTML.includes("saveSettings(this)"), "设置页骨架缺失");
// 保存: 数值/布尔/列表按类型进请求体, 空数值不写
run(`for (const [, , items] of SGROUPS) for (const [key] of items) $(fieldId(key));
     for (const [k] of NOTIFY_KEYS) $("ntf-" + k); for (const [k] of EMAIL_KEYS) $("ntf-email-" + k); $("ntf-email-ssl");
     for (const [t] of PROF_TASKS) for (const f of ["backend", "model", "base_url", "api_key"]) $("prof-" + t + "-" + f);`);
for (const k of keys) { const e = els["cfg-" + k]; e.value = ""; }
for (const k of ["settings.line_icons", "settings.ready_stale_by_line", "missions.match", "settings.cover_line_policy", "dub.lines", "llm.line_styles"]) els["cfg-" + k].value = "{}";
els["cfg-settings.max_height"].value = "720"; els["cfg-settings.publish_slots"].value = "12:00, 18:00"; els["cfg-dub.enabled"].checked = true;
els["cfg-settings.idle_window"].value = "02:00-07:00"; els["cfg-settings.default_copyright"].value = "2";
// 脏键追踪: 普通 cfg 输入、通知表单、按任务模型表单都必须能定位到自己所属的设置键
run(`dirtyKeys.clear();
     setMarkDirty({target: {id: "cfg-settings.max_height"}});
     setMarkDirty({target: {id: "ntf-bark"}});
     setMarkDirty({target: {id: "prof-translate-model"}})`);
assert.ok(run(`dirtyKeys.has("settings.max_height") && dirtyKeys.has("settings.notify") && dirtyKeys.has("llm.profiles")`), "输入事件没有登记正确脏键");
run(`dirtyKeys.clear()`);
// 假 DOM 直接改 value 不触发 input/change; 显式登记脏键, 同时覆盖「留空数值恢复默认」
run(`for (const k of ["settings.max_height", "settings.publish_slots", "dub.enabled", "settings.idle_window", "settings.default_copyright",
     "settings.line_icons", "subtitles.policy", "settings.poll_limit"]) dirtyKeys.add(k)`);
calls.length = 0;
await run(`saveSettings()`);
const put = calls.find(c => c[0] === "/api/settings" && c[1].method === "PUT");
assert.ok(put, "保存设置没有发 PUT");
const sb = bodyOf(put);
assert.equal(sb.settings.max_height, 720); assert.deepEqual(sb.settings.publish_slots, ["12:00", "18:00"]);
assert.equal(sb.dub.enabled, true); assert.equal(sb.settings.default_copyright, 2);
assert.equal(sb.settings.line_icons.sports, null, "整表编辑删掉的 map 键必须提交 null 删除");
assert.equal(sb.subtitles.policy.relax, null, "策略表里删掉的线必须提交 null 删除");
assert.equal(sb.settings.poll_limit, null, "数值项留空必须提交 null, 让后端删除 override 恢复 yaml/默认");
assert.ok(!("auto_workdays_only" in sb.settings), "未触碰的设置不得被快照写进 overrides");
// 保存成功后脏集合清空: 再点保存不应发空 PUT/重新快照
calls.length = 0;
await run(`saveSettings()`);
assert.ok(!calls.some(c => c[1]?.method === "PUT"), "没有修改时不应发 PUT");
els["cfg-settings.max_height"].value = "abc";
run(`dirtyKeys.add("settings.max_height")`);
calls.length = 0;
await run(`saveSettings()`);
assert.ok(!calls.some(c => c[1]?.method === "PUT"), "数字项非法时不应保存(更不能被 JSON null 误当成恢复默认)");
els["cfg-settings.idle_window"].value = "凌晨两点";
run(`dirtyKeys.add("settings.idle_window")`);
calls.length = 0;
await run(`saveSettings()`);
assert.ok(!calls.some(c => c[1]?.method === "PUT"), "闲时窗格式非法时不应保存");

// —— 勾选后直接「下载加工 / 发布」这几条: 起一个可终止的任务 ——
run(`go("queue", "ready")`); await tick();
run(`qItems = [{id: 61, status: "ready", line: "relax", title: "a", extra_pub: "{}"}]; qTotal = 1; drawQueue(); qPick(61, true)`);
assert.ok(els.qBulk.innerHTML.includes("bulkRun('publish','发布')") && els.qBulk.innerHTML.includes("qPickAll()"), els.qBulk.innerHTML);
RESP["/api/items/run"] = {job_id: "j9", count: 1, skipped: 0};
calls.length = 0;
await run(`bulkRun("publish", "发布")`);
assert.equal(calls[0][0], "/api/items/run"); assert.deepEqual(bodyOf(calls[0]), {action: "publish", ids: [61]});
run(`qTab = "new"; qPick(61, true)`);
assert.ok(els.qBulk.innerHTML.includes("bulkRun('download','下载加工')"));
assert.equal(run(`jobTitle("publish:batch")`), "发布 · 所选条目");
assert.equal(run(`jobTitle("import:s3")`), "片库分集处理 · 剧 #3");

console.log("frontend smoke ok");
