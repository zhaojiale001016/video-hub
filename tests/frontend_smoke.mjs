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
run(`_cfg = {settings: {notify: {bark: "https://b/k/", email: {host: "smtp.x", ssl: false}}, idle_window: "02:00-07:00"}, dub: {enabled: true, backend: "edge"}, subtitles: {policy: {relax: "never"}}}`);
const allFields = run(`SGROUPS.map(g => g[2].map(f => settingField(...f)).join("")).join("")`);
assert.ok(allFields.includes('id="ntf-bark"') && allFields.includes('value="https://b/k/"'));
assert.ok(allFields.includes('id="ntf-email-host"') && allFields.includes('value="smtp.x"') && allFields.includes('id="ntf-email-ssl" >'));
assert.ok(allFields.includes('id="cfg-dub.enabled" checked') && allFields.includes('value="02:00-07:00"'));
assert.ok(allFields.includes('data-pl="relax"') && allFields.includes("<option selected>never</option>"));
assert.ok(allFields.includes('id="cfg-settings.commentary_filter_lines"') && allFields.includes('value="*"'), "解说硬过滤缺省值必须显式回显*, 防保存无关设置静默关闭");
assert.ok(!allFields.includes("undefined"), "设置表单里渲染出了 undefined");
const keys = run(`JSON.stringify(SGROUPS.flatMap(g => g[2].map(f => f[0])))`);
assert.equal(new Set(JSON.parse(keys)).size, JSON.parse(keys).length, "SGROUPS 有重复键");

console.log("frontend smoke ok");
