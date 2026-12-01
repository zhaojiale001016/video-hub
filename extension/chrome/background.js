chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({id: "send-to-videohub", title: "发送到 Video Hub", contexts: ["page", "link", "video"]});
});
chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId !== "send-to-videohub") return;
  const url = info.linkUrl || info.srcUrl || tab?.url;
  if (!/^https?:/.test(url || "")) return;
  const st = await chrome.storage.local.get(["server", "line", "process"]);
  const server = (st.server || "http://127.0.0.1:8600").replace(/\/$/, "");
  try {
    await fetch(server + "/api/import-url", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({url, line: st.line || "url", process: st.process !== false})});
  } catch (e) { console.warn("send to video-hub failed", e); }
});
