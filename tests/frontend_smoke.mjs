// 前端冒烟: 在 node vm 里用假 DOM 跑 web/static/app.js, 验证纯函数与关键渲染。
// 用法: node tests/frontend_smoke.mjs   (失败 exit 1)
import vm from "node:vm";
import fs from "node:fs";
import assert from "node:assert/strict";

const els = {};
class El {
  constructor(id) { this.id = id; this.innerHTML = ""; this.textContent = ""; this.value = ""; this.scrollTop = 0; this.style = {}; this.dataset = {}; this._cls = new Set(); }
  get classList() { const s = this._cls; return {add: c => s.add(c), remove: c => s.delete(c),
    toggle: (c, on) => (on ?? !s.has(c)) ? s.add(c) : s.delete(c), contains: c => s.has(c)}; }
  addEventListener() {} close() {} showModal() {} focus() {} querySelectorAll() { return []; } querySelector() { return null; }
}
const calls = [];
const RESP = {
  "/api/platforms": {bilibili: {name: "B站", enabled: true, logged_in: true}, douyin: {name: "抖音", enabled: true, logged_in: false}},
  "/api/tids": {"21": "生活-日常"},
  "/api/stats": {counts: {failed: 391, ready: 2, new: 5, downloaded: 1}, login_ok: true, extra_login: {douyin: false},
                 line_icons: {relax: ["🧼", "解压"]}, disk_free_gb: 80, published_today: 1, daily_limit: 3},
  "/api/series": {series: [{id: 3, title: "黑镜<b>", kind: "tv", episodes: 2, ready: 1, published: 0, cover_url: "", poster_url: "/media/_posters/3.jpg?v=1", follow: 1}]},
  "/api/series/3/meta/search": {errors: {tmdb: "ConnectError"}, results: [{source: "douban", id: "1", title: "黑镜 第一季<i>", orig_title: "Black Mirror", year: "2011", poster: "https://img3.doubanio.com/p.jpg", overview: ""}]},
  "/api/series/3/meta/apply": {ok: true, applied: ["note", "poster_path"]},
  "/api/series/3/follow-check": {job_id: "j1"},
  "/api/series/3": {series: {id: 3, title: "黑镜<b>", orig_title: "Black Mirror", kind: "tv", glossary: "Lacie = 蕾西", collection: "",
                             year: "2011", note: "一部<科幻>剧", poster_url: "/media/_posters/3.jpg?v=1", meta_src: "douban:1", follow: 1, follow_q: "Black Mirror", follow_season: 3, followed_at: 0},
    episodes: [{id: 51, status: "ready", season: 3, episode: 1, title: "黑镜 S03E01", duration: 3600, file_path: "/d/51/video_sub.mp4",
                extra_pub: JSON.stringify({youtube: {ok: true, name: "YouTube"}, bilibili: {ok: true, name: "B站", private: true},
                                           kuaishou: {ok: true, name: "快手", private: false, msg: "当前公开"}})},
               {id: 52, status: "new", season: 0, episode: 0, title: "黑镜", duration: 0, file_path: "/d/52/video.mkv", extra_pub: ""},
               {id: 53, status: "downloaded", season: 3, episode: 2, title: "黑镜 S03E02", duration: 60, file_path: "/d/53/video.mkv",
                file_path_url: "/media/53/video.mkv", subtitle_path: "/d/53/video.zh.srt", sub_hold: 1, extra_pub: ""}]},
  "/api/items/53/subtitle": {text: "1\n00:00:01,000 --> 00:00:02,000\n你好<b>\n", held: true, burned: false},
  "/api/series/caps": {env: {subtitles: true, burn: true, llm: false},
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
  window: {open() {}}, console, URLSearchParams, Blob, encodeURIComponent, Date, Math, JSON, Set, Object, String, Number, Promise,
  setInterval() {}, setTimeout: fn => 0, clearTimeout() {}, confirm: () => true,
  fetch: async (url, opt) => { calls.push([url, opt]);
    const body = RESP[url.split("?")[0]] ?? {items: [], total: 0, jobs: [], progress: {}, history: [], done: 1};
    return {ok: true, json: async () => body}; },
});
vm.runInContext(fs.readFileSync(new URL("../web/static/app.js", import.meta.url), "utf8"), ctx, {filename: "app.js"});
const run = code => vm.runInContext(code, ctx);
await new Promise(r => setImmediate(r));      // 让启动 IIFE 跑完(tids/platforms/stats)
await new Promise(r => setImmediate(r));

// —— 启动: 默认落在总览, 侧栏带队列计数, 脚注反映登录失效 ——
assert.equal(run(`view`), "dashboard");
assert.equal(els.title.textContent, "总览");
assert.ok(els.nav.innerHTML.includes("go('queue','failed')") && els.nav.innerHTML.includes(">391<"), "侧栏缺队列计数");
assert.ok(els.nav.innerHTML.includes(">6<"), "待下载应合并 new+downloaded");
assert.ok(els.foot.innerHTML.includes("1 个失效"), els.foot.innerHTML);
assert.ok(els.kpis.innerHTML.includes("其中 1 条处理中"));
assert.ok(els.dashLogin.innerHTML.includes("抖音") && els.dashLogin.innerHTML.includes("badge err"));
assert.ok(els.dashAuto.innerHTML.includes("全天") && !els.dashAuto.innerHTML.includes("不限"), "闲时窗空值应为全天");

// 自动化卡: 配音开时展示模式·后端 + 线级例外 + 自动适配提示, 不是一个干巴巴的开
run(`_auto = {settings: {idle_window: ""}, subtitles: {enabled: true, policy: {relax: "never"}},
     dub: {enabled: true, mode: "commentary", backend: "edge", lines: {music: false, asmr: false}}}; _autoAt = Date.now()`);
await run(`view = "dashboard"; loadAuto()`);
const da = els.dashAuto.innerHTML;
assert.ok(da.includes("commentary · edge"), "配音徽标缺模式·后端");
assert.ok(da.includes("2 线关") && da.includes("自动适配"), "配音例外/适配提示缺失");
assert.ok(da.includes("1 线定制"), "字幕线定制计数缺失");
run(`_auto = null; _autoAt = 0`);

// —— esc: 五个危险字符全转 ——
assert.equal(run(`esc("<img src=x onerror='a(1)'> & \\"q\\"")`),
  "&lt;img src=x onerror=&#39;a(1)&#39;&gt; &amp; &quot;q&quot;");
assert.equal(run(`esc(null)`), "");
assert.equal(run(`esc(0)`), "0");

// —— 格式化 ——
assert.equal(run(`fmtNum(9999)`), "9999");
assert.equal(run(`fmtNum(12345)`), "1.2万");
assert.equal(run(`fmtNum(1234567)`), "123万");
assert.equal(run(`fmtDur(61)`), "1:01");
assert.equal(run(`fmtDur(3725)`), "1:02:05");
assert.equal(run(`fmtPoll(null)`), "未启用");
assert.equal(run(`coverNote({cover:true})`), "");
assert.equal(run(`coverNote({cover:false, cover_msg:"弹窗没关"})`), "封面未设上(弹窗没关)");
assert.equal(run(`coverNote({cover:true, cover_msg:"4:3横版封面位未设上"})`), "4:3横版封面位未设上");
assert.ok(run(`subBadge({file_path:"/d/1/video_dub.mp4"})`).includes("中文配音"));
assert.ok(run(`subBadge({file_path:"/d/1/video_sub.mp4"})`).includes("烧录中字"));
assert.ok(run(`ic("play")`).startsWith("<svg") && run(`ic("nope")`).includes("</svg>"));

// —— setHtml: 内容相同不重写 DOM ——
run(`var _e = {innerHTML: ""}; setHtml(_e, "<b>1</b>"); _e.innerHTML = "TOUCHED"; setHtml(_e, "<b>1</b>");`);
assert.equal(run(`_e.innerHTML`), "TOUCHED");
run(`setHtml(_e, "<b>2</b>")`);
assert.equal(run(`_e.innerHTML`), "<b>2</b>");

// —— 路由: 进队列页记住状态页签, 非法视图回总览 ——
run(`go("queue", "failed")`);
assert.equal(run(`view + "/" + cur`), "queue/failed");
assert.equal(els.title.textContent, "内容队列");
assert.equal(els.crumb.textContent, "失败");
assert.ok(els.qtabs.innerHTML.includes('class="on" onclick="go(\'queue\',\'failed\')"'));
assert.equal(run(`JSON.stringify(parseHash())`), '["dashboard",""]');

// —— 列表渲染: 站外标题/UP主名里的标签和引号不得原样进 HTML ——
run(`curTotal = 391; curItems = [{id: 7, status: "failed", line: "relax", duration: 61,
  title: "<img src=x onerror=alert(1)>", uploader: "a'b\\"c<script>", cover_path_url: "/media/7/video.jpg?v=1",
  extra_pub: JSON.stringify({douyin: {ok: true, name: "抖音", cover: false, cover_msg: "<i>x</i>"},
                             kuaishou: {ok: false, name: "快手", msg: "超时"}}),
  stats: {view: 23456, like: 7, favorite: 3, reply: 1}}]; hasMore = true; renderList();`);
const list = els.list.innerHTML;
assert.ok(!/<img src=x/.test(list) && !/<script>/.test(list) && !/<i>x<\/i>/.test(list), "未转义的站外内容进了 HTML");
assert.ok(list.includes("&lt;img src=x onerror=alert(1)&gt;"));
assert.ok(list.includes("a&#39;b&quot;c&lt;script&gt;"));
assert.ok(list.includes("▶ 2.3万"), "B站数据行没渲染");
assert.ok(list.includes('badge warn') && list.includes("抖音 · 封面"), "封面未设上没有黄标");
assert.ok(list.includes('badge err') && list.includes("✗ 快手"), "失败平台没有红标");
assert.ok(list.includes("🧼 解压"), "内容线显示名没走 line_icons");
assert.ok(list.includes("加载更多（1/391）"));
assert.equal(els.cnt.textContent, "已加载 1 / 共 391 条");
// 失败页出「全部重试」, 待发布页不出
assert.ok(els.bulkbar.innerHTML.includes("全部重试（391）") && els.bulkbar.innerHTML.includes("bulkAct('retry'"));
run(`cur = "ready"; renderList();`);
assert.equal(els.bulkbar.innerHTML, "");

// —— 勾选批量: 勾了就换成按 ids 的动作条, 请求体带 ids 不带 filter ——
run(`cur = "failed"; togglePick(7, true)`);
assert.ok(els.bulkbar.innerHTML.includes("已选 1") && els.bulkbar.innerHTML.includes("bulkSel('retry'"), els.bulkbar.innerHTML);
assert.ok(els["card-7"].classList.contains("sel"));
calls.length = 0;
await run(`bulkSel("retry", "重试")`);
assert.equal(calls[0][0], "/api/items/bulk");
assert.deepEqual(JSON.parse(calls[0][1].body), {action: "retry", ids: [7]});
assert.equal(run(`selIds.size`), 0);

// —— 搜索走后端并带 q; 筛选批量按当前筛选发 filter ——
calls.length = 0;
els.q.value = "金枪鱼 & 寿司";
await run(`cur = "failed"; curLine = "relax"; loadItems()`);
assert.ok(calls[0][0].includes("q=" + encodeURIComponent("金枪鱼 & 寿司")) && calls[0][0].includes("line=relax"), calls[0][0]);
calls.length = 0;
await run(`curTotal = 5; bulkAct("retry", "全部重试")`);
assert.equal(calls[0][0], "/api/items/bulk");
assert.deepEqual(JSON.parse(calls[0][1].body), {action: "retry", filter: {line: "relax", q: "金枪鱼 & 寿司"}});

// —— 封面上传: 文件原样当请求体, 不被 JSON.stringify ——
calls.length = 0;
const blob = new Blob(["png-bytes"]);
ctx._blob = blob;
await run(`api("/api/items/1/cover?mode=upload", "POST", _blob)`);
assert.equal(calls[0][1].body, blob);
assert.equal(JSON.stringify(calls[0][1].headers), "{}");   // vm 跨 realm, 不能 deepEqual

// —— 抽屉封面面板 ——
const box = run(`coverBox({id: 3, file_path: "/x/video.mp4", cover_portrait_path_url: "/media/3/cover_portrait.jpg?v=9"})`);
for (const m of ["text", "llm", "frame", "plain", "upload"]) assert.ok(box.includes(`'${m}'`), m);
assert.ok(box.includes('id="dwPortrait"'));
assert.equal(run(`coverBox({id: 3, file_path: "", cover_path: ""})`), "");
// 已压钩子字回显进输入框(含引号/尖括号需转义), 无记录则空
const box2 = run(`coverBox({id: 3, file_path: "/x/v.mp4", cover_text: {main: '记住<我>', sub: 'a"b'}, cover_portrait_path_url: "/m.jpg"})`);
assert.ok(box2.includes('value="记住&lt;我&gt;"'), box2.slice(0, 400));
assert.ok(box2.includes('value="a&quot;b"'), box2.slice(0, 400));
assert.ok(!run(`coverBox({id: 3, file_path: "/x/v.mp4"})`).match(/value="[^"]+/), "无 cover_text 不应回显");

// —— 抽屉: 可编辑条目出表单+平台勾选, 已发布只读; 未登录平台有提示 ——
await new Promise(r => setImmediate(r));      // 等批量动作触发的后台 loadAll 落定, 免得覆盖下面的 curItems
run(`curItems = [{id: 9, status: "ready", line: "relax", title: 'T"1', tags: ["a"], tid: 21, copyright: 1, duration: 5,
                  file_path: "/x/video.mp4", pub_platforms: '["bilibili"]', extra_pub: "{}"},
                 {id: 10, status: "published", line: "relax", title: "P", tags: [], bvid: "BV1xx", duration: 5,
                  extra_pub: JSON.stringify({bilibili: {ok: true, name: "B站", bvid: "BV1xx"}, douyin: {ok: false, name: "抖音", msg: "x"}})}]`);
await run(`openDrawer(9)`);
let dw = els.drawer.innerHTML;
assert.ok(dw.includes('id="dwt"') && dw.includes('value="T&quot;1"') && dw.includes('type="datetime-local"'));
assert.ok(dw.includes('data-pl="bilibili" checked') && /data-pl="douyin" \s*>/.test(dw.replace(/\n\s*/g, " ")), "平台勾选没按 pub_platforms 回显");
assert.ok(dw.includes("未登录") && dw.includes("publish(9,false,this)") && dw.includes("skip(9)"));
assert.ok(els.drawer.classList.contains("open"));
await run(`openDrawer(10)`);
dw = els.drawer.innerHTML;
assert.ok(!dw.includes('id="dwt"') && dw.includes("补投未成功平台") && dw.includes("loadAttempts(10)"), "已发布抽屉应只读并提供补投");
await run(`openDrawer(12345)`);
assert.ok(!els.drawer.classList.contains("open"), "条目不在列表里应关抽屉");

// —— 本地原创线: 来源筛选进请求与批量范围; 卡片/详情不按搬运稿展示 ——
await new Promise(r => setImmediate(r));
calls.length = 0;
els.q.value = "";
await run(`cur = "failed"; curLine = ""; setOrigin("local")`);
await new Promise(r => setImmediate(r));
assert.ok(calls.some(c => c[0].includes("origin=local")), "来源筛选没进 /api/items 请求");
assert.ok(els.origins.innerHTML.includes("setOrigin('local')") && els.origins.innerHTML.includes("本地原创"));
calls.length = 0;
await run(`curTotal = 2; bulkAct("retry", "全部重试")`);
assert.deepEqual(JSON.parse(calls[0][1].body), {action: "retry", filter: {origin: "local"}});
await new Promise(r => setImmediate(r));
run(`cur = "new"; curTotal = 1; hasMore = false; curItems = [{id: 21, status: "new", platform: "local", line: "local", orig_title: "我的片子", uploader: "",
  source_url: "", tags: [], duration: 30, file_path: "/d/21/video.mp4", extra_pub: "{}"}]; renderList();`);
assert.ok(els.list.innerHTML.includes("本地原创") && els.list.innerHTML.includes(">原创<"), "本地稿卡片没标原创");
await run(`openDrawer(21)`);
dw = els.drawer.innerHTML;
assert.ok(dw.includes("开始处理") && !dw.includes('href="#"') && !dw.includes("未知来源"), "本地稿详情不应出下载/来源链接");
calls.length = 0;
await run(`downloadOne(21)`);
assert.equal(calls[0][0], "/api/items/21/process");      // 本地稿走 import 任务族, 不排订阅源下载队
run(`closeDrawer(); curOrigin = ""`);
run(`openImport()`);                     // 先初始化弹窗元素, 假 DOM 才有 impLine 等
run(`$("impLine").value = "vlog"; $("impTitle").value = " 我的标题 "; $("impTags").value = "a，b"; $("impSub").value = "never"; $("impDesc").value = ""; $("impDub").value = "off"`);
assert.deepEqual(JSON.parse(run(`JSON.stringify(importOpts())`)), {line: "vlog", title: "我的标题", desc: "", tags: "a，b", subtitle: "never", dub: "off"});

// —— 条目级处理策略: 详情表单字幕/配音下拉回显并进 PATCH 体 ——
run(`curItems = [{id: 30, status: "new", platform: "local", line: "local", orig_title: "t", uploader: "", tags: [],
  sub_policy: "never", dub_policy: "off", file_path: "/d/30/v.mp4", extra_pub: "{}"}]; cur = "new"; hasMore = false; renderList()`);
assert.ok(els.list.innerHTML.includes(">不配音<"), "dub_policy=off 卡片徽标缺失");
await run(`openDrawer(30)`);
dw = els.drawer.innerHTML;
assert.ok(dw.includes('id="dwsub"') && dw.includes('id="dwdub"') &&
          dw.includes('value="never" selected') && dw.includes('value="off" selected'), "策略下拉未回显");
// 假 DOM 的表单值要塞进懒创建的 El: 先 $() 触发创建, 再让 save() 读到 off/never
run(`for (const id of ["dwsub","dwdub","dwt","dwg","dwp","dwm","dwcr","dwdt"]) $(id)`);
els.dwsub.value = "never"; els.dwdub.value = "off"; els.dwt.value = "t"; els.dwg.value = "";
els.dwp.value = "21"; els.dwm.value = ""; els.dwcr.value = "1"; els.dwdt.value = "";
calls.length = 0;
await run(`save(30)`);
assert.equal(JSON.parse(calls[0][1].body).dub_policy, "off", "save 没带 dub_policy");
assert.equal(JSON.parse(calls[0][1].body).sub_policy, "never", "save 没带 sub_policy");
run(`closeDrawer()`);


// —— v3 新视图: 素材库/创作工坊/数据运营路由与关键控件 ——
run(`go("library")`);
await new Promise(r => setImmediate(r)); await new Promise(r => setImmediate(r));
assert.equal(run(`view`), "library");
assert.ok(els.view.innerHTML.includes("单链接采集") && els.view.innerHTML.includes("全文搜索"), "素材库骨架缺失");
assert.ok(els.nav.innerHTML.includes("go('library')") && els.nav.innerHTML.includes("创作工坊") && els.nav.innerHTML.includes("数据运营"));
calls.length = 0;
els.libq.value = "拉面"; els.libHasFile.checked = true;
await run(`loadLibrary()`);
assert.ok(calls.some(c => c[0].startsWith("/api/library?") && c[0].includes("q=" + encodeURIComponent("拉面")) && c[0].includes("require_file=true")), calls.map(c=>c[0]).join(","));
assert.ok(els.view.innerHTML.includes("libHasFile") && els.view.innerHTML.includes("重建索引"), "素材库资产过滤/重建索引控件缺失");
run(`go("studio")`);
await new Promise(r => setImmediate(r)); await new Promise(r => setImmediate(r));
assert.equal(run(`view`), "studio");
assert.ok(els.view.innerHTML.includes("选择母素材") && els.view.innerHTML.includes("ffmpeg"), "创作工坊选择页骨架缺失");
run(`go("insights")`);
await new Promise(r => setImmediate(r)); await new Promise(r => setImmediate(r));
assert.equal(run(`view`), "insights");
assert.ok(els.view.innerHTML.includes("发布日历") || els.insCal.innerHTML.includes("没有定时"), "数据运营骨架缺失");
assert.ok(calls.some(c => c[0] === "/api/analytics/overview") && calls.some(c => c[0] === "/api/calendar"), "数据运营没拉分析/日历接口");

// —— 片库: 列表 → 剧集页(找资源/导入/分集/上传) → 请求体 ——
run(`go("shows")`);
await new Promise(r => setImmediate(r)); await new Promise(r => setImmediate(r));
assert.equal(run(`view`), "shows");
assert.ok(els.nav.innerHTML.includes("go('shows')") && els.nav.innerHTML.includes("片库"), "侧栏缺片库入口");
assert.ok(els.view.innerHTML.includes("一律仅自己可见") && els.view.innerHTML.includes("showCreate("), "片库列表骨架缺失");
assert.ok(els.showsGrid.innerHTML.includes("go('shows','3')") && els.showsGrid.innerHTML.includes("黑镜&lt;b&gt;") && els.showsGrid.innerHTML.includes("2 集"), els.showsGrid.innerHTML);
run(`go("shows", "3")`);
await new Promise(r => setImmediate(r)); await new Promise(r => setImmediate(r)); await new Promise(r => setImmediate(r));
let sv = els.view.innerHTML;
assert.ok(sv.includes("找资源") && sv.includes("导入本机文件") && sv.includes("术语表") && sv.includes("仅自己可见"), "剧集页骨架缺失");
assert.ok(sv.includes('value="Black Mirror"') && sv.includes("Lacie = 蕾西"), "搜索框应预填原名, 术语表应回显");
assert.ok(els.showEps.innerHTML.includes("S03E01") && els.showEps.innerHTML.includes("正片") && els.showEps.innerHTML.includes("✓ YouTube")
          && els.showEps.innerHTML.includes("openDrawer(51)"), els.showEps.innerHTML);
assert.ok(els.showEps.innerHTML.includes("✓ B站 · 私密") && els.showEps.innerHTML.includes("⚠ 快手 当前公开"), "私密回读结论没体现在分集行");
assert.equal(els.showEpCnt.textContent, "共 3 集 · 就绪 1 · 已上传 0");
// 待校对的分集: 出「校对字幕」而不是「处理」; 有本地文件的可直接播放
assert.ok(els.showEps.innerHTML.includes("showSubEdit(53)") && !els.showEps.innerHTML.includes("downloadOne(53,this)") && els.showEps.innerHTML.includes("playEp(53)"), "待校对分集行动作不对");
await run(`showSubEdit(53)`);
assert.ok(els.showSubBox.innerHTML.includes("你好&lt;b&gt;") && els.showSubBox.innerHTML.includes("确认并烧录"), els.showSubBox.innerHTML.slice(0, 300));
run(`$("showSubText").value = "1\\n00:00:01,000 --> 00:00:02,000\\n你好呀\\n"`);
calls.length = 0;
await run(`showSubSave(53, null, true)`);
assert.equal(calls[0][1].method, "PUT"); assert.ok(JSON.parse(calls[0][1].body).text.includes("你好呀"));
assert.equal(calls[1][0], "/api/items/53/subtitle/approve");
assert.equal(run(`watchInfo(53)`), "", "没有观看记录不出徽标");
// 不支持私密的平台禁选; B站可用且已登录时默认勾上; 未登录的给提示
const sp = els.showPlats.innerHTML.replace(/\n\s*/g, " ");
assert.ok(/data-pl="bilibili"[^>]*> <input type="checkbox" class="show-plat"\s+checked>/.test(sp), sp);
assert.ok(/data-pl="youtube"[^>]*> <input type="checkbox" class="show-plat"\s+>/.test(sp) && sp.includes("未登录"), sp);
assert.ok(/data-pl="douyin"[^>]*> <input type="checkbox" class="show-plat" disabled\s*>/.test(sp) && sp.includes("上传器暂不支持仅自己可见"), sp);
// 熟肉链路体检: 翻译模型不可用要在页面顶上直说
assert.ok(sv.includes("翻译模型不可用") && !sv.includes("字幕功能未启用"), "熟肉体检提示缺失");
// 分集行动作: 就绪的可单集上传, 未处理的可处理, 都能改集号
const er = els.showEps.innerHTML;
assert.ok(er.includes("showPublish(this,51)") && er.includes("downloadOne(52,this)") && er.includes("showRenumber(52)") && !er.includes("showPublish(this,52)"), er);
// 抽屉: 片库分集带私密徽标, 不支持私密的平台不可勾, 「重生成」换成「复位标题」
run(`platsInfo = {bilibili: {name: "B站", enabled: true, private: true}, douyin: {name: "抖音", enabled: true, private: false}}; platsReady = true;
     curItems = [{id: 51, status: "ready", series_id: 3, platform: "local", line: "series", title: "黑镜 S03E01", tags: [], tid: 21, copyright: 1,
                  file_path: "/d/51/video_sub.mp4", pub_platforms: "", extra_pub: "{}"}]`);
await run(`openDrawer(51)`);
const pdw = els.drawer.innerHTML.replace(/\n\s*/g, " ");
assert.ok(pdw.includes("仅自己可见") && pdw.includes("复位标题") && !pdw.includes("重生成"), "片库分集抽屉缺私密徽标/复位标题");
assert.ok(/class="dwpl" data-pl="bilibili"/.test(pdw) && !/class="dwpl" data-pl="douyin"/.test(pdw) && pdw.includes("该平台不支持仅自己可见"), "抽屉里不支持私密的平台应禁选");
run(`closeDrawer(); platsReady = false`);
assert.equal(run(`isPrivate({visibility: "private"}) && !isPrivate({series_id: 0, visibility: ""})`), true);
// 搜索: 候选表转义站外标题, 单源报错可见
run(`for (const id of ["showQ","showExpand","showPath","showSubPol","showTitle","showOrig","showColl","showKind","showGloss"]) $(id)`);
els.showQ.value = "黑镜"; els.showExpand.checked = true;
calls.length = 0;
await run(`showSearch()`);
assert.deepEqual(JSON.parse(calls[0][1].body), {q: "黑镜", expand: true});
const sc = els.showCands.innerHTML;
assert.ok(sc.includes("Black.Mirror.S03E01.1080p&lt;i&gt;") && !sc.includes("<i>") && sc.includes("1.50 GB") && sc.includes(">120<")
          && sc.includes("prowlarr · magnet") && sc.includes("broken: boom") && sc.includes("showFetch("), sc);
// 导入: 路径+字幕策略进 POST 体
els.showPath.value = "/tv/Black.Mirror.S03"; els.showSubPol.value = "subs_only"; run(`$("showReview")`); els.showReview.checked = true;
calls.length = 0;
await run(`showImport()`);
assert.equal(calls[0][0], "/api/series/3/import");
assert.deepEqual(JSON.parse(calls[0][1].body), {path: "/tv/Black.Mirror.S03", subtitle: "subs_only", process: true, review: true});
// 保存剧集信息
run(`for (const id of ["showFollow","showFollowQ","showFollowS","showTid"]) $(id)`); els.showFollow.checked = true; els.showFollowQ.value = "Black Mirror S03"; els.showFollowS.value = "3";
els.showTitle.value = "黑镜"; els.showOrig.value = "Black Mirror"; els.showColl.value = "黑镜合集"; els.showKind.value = "tv"; els.showGloss.value = "A = 甲";
calls.length = 0;
await run(`showSave()`);
assert.equal(calls[0][1].method, "PATCH");
assert.deepEqual(JSON.parse(calls[0][1].body), {title: "黑镜", orig_title: "Black Mirror", collection: "黑镜合集", kind: "tv", glossary: "A = 甲", tid: 0,
   follow: true, follow_q: "Black Mirror S03", follow_season: 3});
// 追更字段进 PATCH 体(上面 showSave 的 deepEqual 已含); 资料头/候选/立即检查
assert.ok(els.showsGrid.innerHTML.includes('class="poster" src="/media/_posters/3.jpg?v=1"') && els.showsGrid.innerHTML.includes("追更中"), "片库卡片缺海报/追更徽标");
const sm = els.showMeta.innerHTML;
assert.ok(sm.includes("/media/_posters/3.jpg") && sm.includes("一部&lt;科幻&gt;剧") && sm.includes("2011 · Black Mirror") && sm.includes("重新匹配资料") && sm.includes("来源 douban"), sm);
assert.ok(sv.includes('id="showFollow" checked') && sv.includes('value="Black Mirror" placeholder="检索词') && sv.includes("showFollowNow("), "追更控件缺失/未回显");
calls.length = 0;
await run(`showMetaSearch()`);
const mc = els.showMetaCands.innerHTML;
assert.ok(mc.includes("黑镜 第一季&lt;i&gt;") && !mc.includes("<i>") && mc.includes("showMetaApply(0,this)") && mc.includes("tmdb 连不上") && mc.includes("2011 · douban"), mc);
calls.length = 0;
await run(`showMetaApply(0)`);
assert.equal(calls[0][0], "/api/series/3/meta/apply");
assert.equal(JSON.parse(calls[0][1].body).candidate.source, "douban");
calls.length = 0;
await run(`showFollowNow()`);
assert.equal(calls[0][0], "/api/series/3/follow-check");
assert.equal(run(`fmtSize(0)`), "—");
assert.equal(run(`epTag({season: 0, episode: 7})`), "E07");

// —— 分平台文案: 抽屉控件渲染, save 时 platform_meta 进 PATCH ——
run(`curItems = [{id: 40, status: "ready", line: "relax", title: "T", tags: ["a"], tid: 21, copyright: 1,
  file_path: "/x/v.mp4", pub_platforms: "", extra_pub: "{}", platform_meta: JSON.stringify({douyin:{title:"抖音版",tags:["短"]}})}]`);
await run(`openDrawer(40)`);
dw = els.drawer.innerHTML;
assert.ok(dw.includes("分平台文案") && dw.includes('id="pmetaTitle"') && dw.includes('id="pmetaCover"'), "分平台文案面板缺失");
run(`for (const id of ["pmetaPlat","pmetaTitle","pmetaDesc","pmetaTags","pmetaCover","pmetaDtime","dwsub","dwdub","dwt","dwg","dwp","dwm","dwcr","dwdt"]) $(id)`);
els.pmetaPlat.value = "douyin"; run(`pmetaFill()`); els.pmetaTitle.value = "抖音版2"; els.pmetaTags.value = "短, 爆款";
els.dwt.value = "T"; els.dwg.value = "a"; els.dwp.value = "21"; els.dwm.value = ""; els.dwcr.value = "1"; els.dwdt.value = "";
calls.length = 0;
await run(`save(40)`);
const pmBody = JSON.parse(calls[0][1].body);
assert.equal(pmBody.platform_meta.douyin.title, "抖音版2");
assert.deepEqual(pmBody.platform_meta.douyin.tags, ["短", "爆款"]);
run(`closeDrawer()`);

// —— RSS 源表单: 类型选项与过滤字段进入 POST 体 ——
run(`go("sources")`);
await new Promise(r => setImmediate(r)); await new Promise(r => setImmediate(r));
assert.ok(els.view.innerHTML.includes('value="rss"') && els.view.innerHTML.includes("包含关键词"), "RSS 源表单缺失");
run(`for (const id of ["newsrc-name","newsrc-url","newsrc-kind","newsrc-line","newsrc-limit","newsrc-tid","newsrc-sub","newsrc-langcost","newsrc-minh","newsrc-inc","newsrc-exc","newsrc-mind","newsrc-maxd"]) $(id)`);
els["newsrc-name"].value = "rsstest"; els["newsrc-url"].value = "https://rsshub.test/feed"; els["newsrc-kind"].value = "rss";
els["newsrc-line"].value = "vlog"; els["newsrc-inc"].value = "美食,旅行"; els["newsrc-mind"].value = "60";
els["newsrc-langcost"].value = "low"; els["newsrc-minh"].value = "720";
calls.length = 0;
await run(`srcAdd()`);
const srcBody = JSON.parse(calls.find(c => c[0] === "/api/sources")[1].body);
assert.equal(srcBody.kind, "rss");
assert.equal(srcBody.keyword_include, "美食,旅行");
assert.equal(srcBody.min_duration, "60");
assert.equal(srcBody.language_cost, "low");
assert.equal(srcBody.min_height, "720");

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
const keys = run(`JSON.stringify(SGROUPS.flatMap(g => g[2].map(f => f[0])))`);
assert.equal(new Set(JSON.parse(keys)).size, JSON.parse(keys).length, "SGROUPS 有重复键");

console.log("frontend smoke ok");
