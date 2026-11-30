// 前端冒烟: 在 node vm 里用假 DOM 跑 web/static/app.js, 验证纯函数与关键渲染。
// 用法: node tests/frontend_smoke.mjs   (失败 exit 1)
import vm from "node:vm";
import fs from "node:fs";
import assert from "node:assert/strict";

const els = {};
class El {
  constructor(id) { this.id = id; this.innerHTML = ""; this.textContent = ""; this.value = ""; this.scrollTop = 0; this.style = {}; this.dataset = {}; }
  get classList() { return {add() {}, remove() {}, toggle() {}, contains: () => false}; }
  addEventListener() {} close() {} showModal() {} focus() {} querySelectorAll() { return []; }
}
const calls = [];
const ctx = vm.createContext({
  document: {
    getElementById: id => (els[id] ??= new El(id)),
    querySelectorAll: () => [], addEventListener() {},
  },
  window: {open() {}}, console, URLSearchParams, Blob, encodeURIComponent, Date, Math, JSON, Set, Object, String, Number,
  setInterval() {}, setTimeout: fn => 0, clearTimeout() {}, confirm: () => true,
  fetch: async (url, opt) => { calls.push([url, opt]); return {ok: true, json: async () => ({items: [], total: 0, jobs: [], progress: {}, counts: {}})}; },
});
vm.runInContext(fs.readFileSync(new URL("../web/static/app.js", import.meta.url), "utf8"), ctx, {filename: "app.js"});
const run = code => vm.runInContext(code, ctx);

// —— esc: 五个危险字符全转 ——
assert.equal(run(`esc("<img src=x onerror='a(1)'> & \\"q\\"")`),
  "&lt;img src=x onerror=&#39;a(1)&#39;&gt; &amp; &quot;q&quot;");
assert.equal(run(`esc(null)`), "");
assert.equal(run(`esc(0)`), "0");

// —— fmtNum / coverNote ——
assert.equal(run(`fmtNum(9999)`), "9999");
assert.equal(run(`fmtNum(12345)`), "1.2万");
assert.equal(run(`fmtNum(1234567)`), "123万");
assert.equal(run(`coverNote({cover:true})`), "");
assert.equal(run(`coverNote({cover:false, cover_msg:"弹窗没关"})`), "封面未设上(弹窗没关)");
assert.equal(run(`coverNote({cover:true, cover_msg:"4:3横版封面位未设上"})`), "4:3横版封面位未设上");

// —— setHtml: 内容相同不重写 DOM ——
run(`var _e = {innerHTML: ""}; setHtml(_e, "<b>1</b>"); _e.innerHTML = "TOUCHED"; setHtml(_e, "<b>1</b>");`);
assert.equal(run(`_e.innerHTML`), "TOUCHED");
run(`setHtml(_e, "<b>2</b>")`);
assert.equal(run(`_e.innerHTML`), "<b>2</b>");

// —— 列表渲染: 站外标题/UP主名里的标签和引号不得原样进 HTML ——
run(`cur = "failed"; curTotal = 391; curItems = [{id: 7, status: "failed", line: "relax", duration: 61,
  title: "<img src=x onerror=alert(1)>", uploader: "a'b\\"c<script>", cover_path_url: "/media/7/video.jpg?v=1",
  extra_pub: JSON.stringify({douyin: {ok: true, name: "抖音", cover: false, cover_msg: "<i>x</i>"}}),
  stats: {view: 23456, like: 7, favorite: 3, reply: 1}}]; hasMore = true; renderList();`);
const list = els.list.innerHTML;
assert.ok(!/<img src=x/.test(list) && !/<script>/.test(list) && !/<i>x<\/i>/.test(list), "未转义的站外内容进了 HTML");
assert.ok(list.includes("&lt;img src=x onerror=alert(1)&gt;"));
assert.ok(list.includes("a&#39;b&quot;c&lt;script&gt;"));
assert.ok(list.includes("▶ 2.3万"), "B站数据行没渲染");
assert.ok(list.includes("badge-warning") && list.includes("🖼"), "封面未设上没有黄标");
assert.ok(list.includes("加载更多（1/391）"));
assert.equal(els.cnt.textContent, "已加载 1 / 共 391 条");
// 失败页出「全部重试」, 待发布页不出
assert.ok(els.bulkbar.innerHTML.includes("全部重试（391）") && els.bulkbar.innerHTML.includes("bulkAct('retry'"));
run(`cur = "ready"; renderList();`);
assert.equal(els.bulkbar.innerHTML, "");

// —— 搜索走后端并带 q; 批量按当前筛选发 filter ——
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

console.log("frontend smoke ok");
