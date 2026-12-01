const $ = id => document.getElementById(id);
let currentTab = null;
function msg(text, cls) { $("msg").className = cls || ""; $("msg").innerHTML = text; }
async function init() {
  const st = await chrome.storage.local.get(["server", "line", "process"]);
  if (st.server) $("server").value = st.server;
  if (st.line) $("line").value = st.line;
  $("process").checked = st.process !== false;
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  currentTab = tab;
  $("title").textContent = tab?.title || "当前页面";
  $("url").textContent = tab?.url || "";
  if (!/^https?:/.test(tab?.url || "")) { $("send").disabled = true; msg("当前页不是 http(s) 链接", "err"); }
}
async function sendUrl(url, line, process) {
  const server = $("server").value.trim().replace(/\/$/, "") || "http://127.0.0.1:8600";
  await chrome.storage.local.set({server, line, process});
  const r = await fetch(server + "/api/import-url", {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({url, line: line || "url", process})});
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || ("HTTP " + r.status));
  return data;
}
$("send").addEventListener("click", async () => {
  if (!currentTab?.url) return;
  $("send").disabled = true; msg("发送中…");
  try {
    const r = await sendUrl(currentTab.url, $("line").value.trim(), $("process").checked);
    msg(`已入队 <b>#${r.id}</b>${r.job_id ? "，下载处理已启动" : ""}。可回控制台素材库查看。`, "ok");
  } catch (e) { msg("失败：" + String(e.message || e) + "<br>确认 Video Hub 已启动，且插件有权访问 127.0.0.1。", "err"); }
  $("send").disabled = false;
});
init();
