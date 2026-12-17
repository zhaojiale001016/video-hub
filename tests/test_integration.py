"""集成级测试: 真实 FastAPI TestClient + 临时 sqlite, 覆盖端点冒烟、
状态机流转分支、错误边界 —— 单测之外的链路面。"""
import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture()
def app_client(tmp_path, monkeypatch):
    """TestClient + 隔离的临时 db。"""
    from pipeline.db import DB
    import web.app as webapp
    tmpdb = DB(str(tmp_path / "t.db"))
    monkeypatch.setattr(webapp, "db", tmpdb)
    from pipeline import config as C
    monkeypatch.setattr(C, "OVERRIDES", tmp_path / "ov.json")
    monkeypatch.setattr(C, "DEFAULT_CONFIG", tmp_path / "src.yaml")  # 防测试写入真实 sources.yaml
    (tmp_path / "src.yaml").write_text("sources: []\n", encoding="utf-8")
    from fastapi.testclient import TestClient
    return TestClient(webapp.app), tmpdb


def _ins(db, **kw):
    return db.insert_item({"source_name": "s", "line": "test", "platform": "yt",
                           "source_id": f"s{time.time_ns()}",
                           "source_url": "https://x/v", "orig_title": "t", **kw})


# ---------- 端点冒烟 ----------

def test_index_shell_integrity(app_client):
    """回归: 页面外壳完好——无孤儿 <style>/<script> 开标签吞文档, 外部资源引用在。"""
    c, _ = app_client
    r = c.get("/")
    assert r.status_code == 200
    h = r.text
    for t in ("style", "script", "body", "html"):
        assert h.count("<" + t) <= h.count("</" + t + ">") or h.count(f"<{t} ") == 0, \
            f"孤儿 <{t}> 开标签(会把后续 HTML 吞成文本导致页面空白)"
    import re
    assert re.search(r'src="/static/app\.js\?v=\d+"', h)        # 带 mtime 版本号防旧缓存
    assert re.search(r'href="/static/style\.css\?v=\d+"', h)
    assert r.headers["cache-control"] == "no-cache"


def test_static_assets_served(app_client):
    """拆分后的 css/js 可访问且非空。"""
    c, _ = app_client
    for u in ("/static/app.js", "/static/style.css"):
        r = c.get(u)
        assert r.status_code == 200 and len(r.content) > 1000, u
        # 回归: 资源没缓存头时浏览器启发式缓存, 页面更新了脚本还是旧的
        assert r.headers["cache-control"] == "no-cache", u
        assert c.get(u, headers={"If-None-Match": r.headers["etag"]}).status_code == 304

def test_api_stats_shape(app_client):
    c, db = app_client
    _ins(db)
    r = c.get("/api/stats")
    assert r.status_code == 200
    d = r.json()
    assert "counts" in d and "published_today" in d


def test_api_platforms_dict_shape(app_client):
    """回归: /api/platforms 必须是 dict(前端 Object.entries 依赖), 含富字段。"""
    c, _ = app_client
    d = c.get("/api/platforms").json()
    assert isinstance(d, dict)
    assert "bilibili" in d and "kuaishou" in d
    for k in ("name", "enabled", "logged_in", "ok_count", "fail_count", "links"):
        assert k in d["bilibili"]


def test_api_platform_open_rejects_unknown(app_client):
    c, _ = app_client
    assert c.post("/api/platforms/not-a-platform/open").status_code == 404


def test_put_settings_extra_platform_fields_persist(app_client, monkeypatch):
    """回归: cover/offset_min/headed/declaration 不再被 enabled/account 白名单吞掉。
    PUT 时 overrides 持久化写文件——stub 掉, 只看内存热更新与回显。"""
    c, _ = app_client
    import web.app as webapp
    monkeypatch.setattr(webapp.C, "update_overrides", lambda f: None)
    r = c.put("/api/settings", json={
        "extra_platforms": {"douyin": {"cover": "auto", "offset_min": 30, "account": "main",
                                       "headed": True, "declaration": "AI生成"},
                            "tencent": {"declare_original": "always"}}})
    assert r.status_code == 200
    ep = webapp.cfg.get("extra_platforms", {}).get("douyin", {})
    assert ep["cover"] == "auto" and ep["offset_min"] == 30
    assert ep["headed"] is True and ep["declaration"] == "AI生成"
    # declare_original 也不能被白名单吞掉(视频号原创声明=创作者分成前提)
    tc = webapp.cfg.get("extra_platforms", {}).get("tencent", {})
    assert tc.get("declare_original") == "always"
    assert c.put("/api/settings", json={
        "extra_platforms": {"tencent": {"declare_original": "bogus"}}}).status_code == 400
    # 非法值应被 400 拦住
    assert c.put("/api/settings", json={
        "extra_platforms": {"douyin": {"cover": "bogus"}}}).status_code == 400
    # 设置页平台开关只提交 enabled; 后端必须保留 account/cover/offset 等未提交字段,
    # 不能用设置页加载时的旧快照回写平台页后来改过的配置
    assert c.put("/api/settings", json={
        "extra_platforms": {"douyin": {"enabled": False}}}).status_code == 200
    ep = webapp.cfg.get("extra_platforms", {}).get("douyin", {})
    assert ep["enabled"] is False and ep["account"] == "main" and ep["cover"] == "auto" and ep["offset_min"] == 30
    # 平台接口回显这些字段, 前端平台卡依赖
    row = c.get("/api/platforms").json()["douyin"]
    for k in ("account", "offset_min", "headed", "declaration", "cover"):
        assert k in row


def test_api_items_list_and_patch(app_client):
    c, db = app_client
    iid = _ins(db)
    db.update(iid, status="ready", file_path="v.mp4")
    assert any(i["id"] == iid for i in c.get("/api/items").json()["items"])
    r = c.patch(f"/api/items/{iid}", json={"title": "改名"})
    assert r.status_code == 200
    assert db.get(iid)["title"] == "改名"


def test_api_item_404(app_client):
    c, _ = app_client
    assert c.patch("/api/items/999999", json={"title": "x"}).status_code == 404


# ---------- 状态机流转 ----------

def test_status_flow_happy_path(app_client):
    """new → downloaded → ready → published 全链。"""
    c, db = app_client
    iid = _ins(db)
    assert db.get(iid)["status"] == "new"
    db.set_status(iid, "downloaded")
    db.update(iid, file_path="v.mp4")
    db.set_status(iid, "ready")
    db.mark_published(iid, "BV1")
    it = db.get(iid)
    assert it["status"] == "published" and it["bvid"] == "BV1"


def test_extra_pub_partial_keeps_ledger(app_client):
    """一条腿成功一条腿失败 → extra_pub 逐腿独立记账、计数不错位。"""
    c, db = app_client
    iid = _ins(db)
    db.update(iid, status="published", bvid="BV1", file_path="v.mp4",
              published_at=int(time.time()),
              extra_pub=json.dumps({"douyin": {"ok": False, "msg": "风控"},
                                    "kuaishou": {"ok": True}}))
    res = json.loads(db.get(iid)["extra_pub"])
    assert res["douyin"]["ok"] is False and res["kuaishou"]["ok"] is True
    counts = db.platform_pub_counts()
    assert counts["kuaishou"] == [1, 0]
    assert counts["douyin"] == [0, 1]


def test_bvid_not_double_counted(app_client):
    """bvid 已计 B站, extra_pub.bilibili 不再重复计。"""
    c, db = app_client
    iid = _ins(db)
    db.update(iid, status="published", bvid="BV1", published_at=int(time.time()),
              extra_pub=json.dumps({"bilibili": {"ok": True}, "douyin": {"ok": True}}))
    counts = db.platform_pub_counts()
    assert counts["bilibili"] == [1, 0]   # bvid 计一次, extra_pub.bilibili 不重复计
    assert counts["douyin"] == [1, 0]


def test_skip_unskip_roundtrip(app_client):
    c, db = app_client
    iid = _ins(db)
    db.update(iid, status="ready", file_path="nonexist.mp4")
    assert c.post(f"/api/items/{iid}/skip").status_code == 200
    assert db.get(iid)["status"] == "skipped"
    assert c.post(f"/api/items/{iid}/unskip").status_code == 200
    assert db.get(iid)["status"] == "new"  # unskip 回 new 重新走下载


# ---------- 错误边界 ----------

def test_patch_published_rejected(app_client):
    """已发布稿件禁止编辑(防与线上脱节)——状态机保护分支。"""
    c, db = app_client
    iid = _ins(db)
    db.update(iid, status="published", bvid="BV1")
    assert c.patch(f"/api/items/{iid}", json={"title": "x"}).status_code == 400


def test_unskip_requires_skipped(app_client):
    """非 skipped 条目 unskip → 400(状态机防漏分支)。"""
    c, db = app_client
    iid = _ins(db)
    assert c.post(f"/api/items/{iid}/unskip").status_code == 400


# ---------- 请求来源守卫 ----------

def test_cross_site_post_rejected(app_client):
    """回归: 任意网页都能向 127.0.0.1 发 POST 触发 skip(删文件)/publish-all。"""
    c, db = app_client
    iid = _ins(db)
    evil = {"Origin": "https://evil.example"}
    assert c.post(f"/api/items/{iid}/skip", headers=evil).status_code == 403
    assert c.post("/api/publish-all", headers=evil).status_code == 403
    assert c.post(f"/api/items/{iid}/skip", headers={"Origin": "null"}).status_code == 403
    assert c.post(f"/api/items/{iid}/skip",
                  headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert db.get(iid)["status"] == "new"                       # 没被动到


def test_same_origin_and_non_browser_allowed(app_client):
    c, db = app_client
    a, b = _ins(db), _ins(db)
    assert c.post(f"/api/items/{a}/skip",
                  headers={"Origin": "http://testserver"}).status_code == 200
    assert c.post(f"/api/items/{b}/skip").status_code == 200    # CLI/MCP 不带 Origin
    # 经本机反向代理/IDE 预览: Host 是上游 8600, Origin 是代理端口——仍是本机页面, 放行
    via_proxy = {"Host": "127.0.0.1:8600", "Origin": "http://127.0.0.1:60261"}
    assert c.post("/api/items/bulk", json={"action": "retry", "ids": []},
                  headers=via_proxy).status_code == 200
    assert c.post("/api/items/bulk", json={"action": "retry", "ids": []},
                  headers={"Host": "127.0.0.1:8600", "Origin": "http://localhost:3000"}).status_code == 200
    # 伪装成回环的域名不算回环
    assert c.post("/api/poll", headers={"Origin": "http://127.0.0.1.evil.example"}).status_code == 403
    assert c.post("/api/poll", headers={"Origin": "http://localhost.evil.example:8600"}).status_code == 403
    assert c.get("/api/stats", headers={"Origin": "https://evil.example"}).status_code == 200


def test_dns_rebinding_host_rejected(app_client, monkeypatch):
    c, _ = app_client
    assert c.get("/api/stats", headers={"Host": "evil.example:8600"}).status_code == 403
    assert c.get("/api/stats", headers={"Host": "127.0.0.1:8600"}).status_code == 200
    assert c.get("/api/stats", headers={"Host": "[::1]:8600"}).status_code == 200
    monkeypatch.setenv("VIDEOHUB_ALLOW_REMOTE", "1")            # 显式放开远程才认其他 Host
    assert c.get("/api/stats", headers={"Host": "nas.lan:8600"}).status_code == 200
    assert c.post("/api/poll", headers={"Host": "nas.lan:8600",
                                        "Origin": "https://evil.example"}).status_code == 403


# ---------- 搜索 / 批量 ----------

def test_items_search_and_total(app_client):
    c, db = app_client
    ids = [_ins(db) for _ in range(3)]
    db.update(ids[0], title="巨型金枪鱼")
    d = c.get("/api/items", params={"q": "金枪鱼"}).json()
    assert [i["id"] for i in d["items"]] == [ids[0]] and d["total"] == 1
    assert c.get("/api/items").json()["total"] == 3


def test_bulk_retry_by_filter(app_client):
    c, db = app_client
    f1, f2, n1 = _ins(db, line="a"), _ins(db, line="b"), _ins(db, line="a")
    for i in (f1, f2):
        db.update(i, status="failed", fail_reason="x", retries=2)
    r = c.post("/api/items/bulk", json={"action": "retry", "filter": {"line": "a"}}).json()
    assert r["done"] == 1 and r["ids"] == [f1]
    assert db.get(f1)["status"] == "new" and db.get(f1)["retries"] == 0 \
        and db.get(f1)["fail_reason"] == ""
    assert db.get(f2)["status"] == "failed" and db.get(n1)["status"] == "new"
    r = c.post("/api/items/bulk", json={"action": "retry", "filter": {}}).json()
    assert r["done"] == 1 and db.get(f2)["status"] == "new"


def test_bulk_guards(app_client):
    c, db = app_client
    a, pub = _ins(db), _ins(db)
    db.update(pub, status="published")
    assert c.post("/api/items/bulk", json={"action": "nuke", "ids": [a]}).status_code == 400
    assert c.post("/api/items/bulk", json={"action": "retry"}).status_code == 400
    # skip 会删文件: 不许用 filter 一把梭
    assert c.post("/api/items/bulk", json={"action": "skip", "filter": {}}).status_code == 400
    assert c.post("/api/items/bulk", json={"action": "skip", "ids": ["1"]}).status_code == 400
    r = c.post("/api/items/bulk", json={"action": "skip", "ids": [a, pub, 99999]}).json()
    assert r["done"] == 1 and r["skipped"] == 1                 # published 不可跳过
    assert db.get(a)["status"] == "skipped" and db.get(pub)["status"] == "published"
    r = c.post("/api/items/bulk", json={"action": "unskip", "ids": [a]}).json()
    assert r["done"] == 1 and db.get(a)["status"] == "new"


# ---------- 改封面 ----------

@pytest.fixture()
def cover_item(app_client, tmp_path):
    import shutil
    from PIL import Image
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    c, db = app_client
    iid = _ins(db)
    d = tmp_path / str(iid); d.mkdir()
    (d / "video.mp4").write_bytes(b"x")
    Image.new("RGB", (1280, 720), (90, 140, 200)).save(d / "video.jpg", quality=95)
    db.update(iid, status="ready", file_path=str(d / "video.mp4"),
              cover_path=str(d / "video.jpg"))
    return c, db, iid, d


def test_cover_text_then_retext_does_not_stack(cover_item):
    """改两次字: 第二次必须从无字底图重压, 不能叠在第一次的字上。"""
    from PIL import Image, ImageChops
    c, db, iid, d = cover_item
    clean = Image.open(d / "video.jpg").convert("RGB").copy()
    r = c.post(f"/api/items/{iid}/cover", params={"mode": "text", "main": "第一版标题", "sub": "副"})
    assert r.status_code == 200 and r.json()["text"] == {"main": "第一版标题", "sub": "副"}
    it = db.get(iid)
    assert Path(it["cover_portrait_path"]).exists()
    assert Image.open(it["cover_portrait_path"]).size == (1080, 1440)
    first = Image.open(d / "video.jpg").convert("RGB").copy()
    assert ImageChops.difference(clean, first).getbbox() is not None      # 真压上了字
    assert c.post(f"/api/items/{iid}/cover", params={"mode": "plain"}).status_code == 200
    back = Image.open(d / "video.jpg").convert("RGB")
    assert max(ImageChops.difference(clean, back).convert("L").getextrema()) < 12   # 回到无字
    c.post(f"/api/items/{iid}/cover", params={"mode": "text", "main": "第一版标题", "sub": "副"})
    again = Image.open(d / "video.jpg").convert("RGB")
    assert max(ImageChops.difference(first, again).convert("L").getextrema()) < 12  # 幂等不叠字


def test_cover_upload_and_validation(cover_item):
    import io
    from PIL import Image
    c, db, iid, d = cover_item
    buf = io.BytesIO(); Image.new("RGB", (1600, 900), (250, 10, 10)).save(buf, "PNG")
    r = c.post(f"/api/items/{iid}/cover", params={"mode": "upload"}, content=buf.getvalue())
    assert r.status_code == 200
    px = Image.open(d / "video.jpg").convert("RGB").getpixel((800, 450))
    assert px[0] > 230 and px[1] < 40                           # 用的是上传那张
    assert c.post(f"/api/items/{iid}/cover", params={"mode": "upload"},
                  content=b"not an image").status_code == 400
    small = io.BytesIO(); Image.new("RGB", (200, 100)).save(small, "PNG")
    assert c.post(f"/api/items/{iid}/cover", params={"mode": "upload"},
                  content=small.getvalue()).status_code == 400
    assert c.post(f"/api/items/{iid}/cover", params={"mode": "text", "main": " "}).status_code == 400
    assert c.post(f"/api/items/{iid}/cover", params={"mode": "bogus"}).status_code == 400
    assert c.post("/api/items/99999/cover").status_code == 404


def test_cover_text_persisted_for_drawer_echo(cover_item):
    """回归: 压上的钩子字入库(cover_text 列), 重拉条目能回显; 去字/上传清空。"""
    import io, json
    from PIL import Image
    c, db, iid, d = cover_item
    r = c.post(f"/api/items/{iid}/cover", params={"mode": "text", "main": "记住我", "sub": "副"})
    assert r.status_code == 200 and r.json()["cover_text"] == {"main": "记住我", "sub": "副"}
    assert json.loads(db.get(iid)["cover_text"]) == {"main": "记住我", "sub": "副"}
    got = c.get("/api/items", params={"status": "ready"}).json()["items"]
    assert [x for x in got if x["id"] == iid][0]["cover_text"] == {"main": "记住我", "sub": "副"}
    # 去字 → 清空回显(图上没字, 输入框也不能有)
    r = c.post(f"/api/items/{iid}/cover", params={"mode": "plain"})
    assert r.json()["cover_text"] is None and db.get(iid)["cover_text"] == ""
    # 上传自定义图(原样不压字) → 同样清空
    c.post(f"/api/items/{iid}/cover", params={"mode": "text", "main": "再压", "sub": ""})
    buf = io.BytesIO(); Image.new("RGB", (1600, 900), (9, 9, 9)).save(buf, "PNG")
    r = c.post(f"/api/items/{iid}/cover", params={"mode": "upload"}, content=buf.getvalue())
    assert r.json()["cover_text"] is None and db.get(iid)["cover_text"] == ""


def test_items_expose_portrait_url_with_cache_buster(cover_item):
    c, db, iid, d = cover_item
    c.post(f"/api/items/{iid}/cover", params={"mode": "plain"})
    it = c.get("/api/items", params={"status": "ready"}).json()["items"][0]
    assert "kind=portrait" in it["cover_portrait_path_url"] and "v=" in it["cover_portrait_path_url"]
    assert c.get(it["cover_portrait_path_url"]).status_code == 200
    assert "v=" in it["cover_path_url"] and "v=" not in it["file_path_url"]


# ---------- 任务中断留痕 / 投递历史 ----------

def test_interrupted_jobs_reported_once(app_client, tmp_path, monkeypatch):
    import web.app as webapp
    monkeypatch.setattr(webapp, "DATA_DIR", tmp_path)
    monkeypatch.setattr(webapp, "_notify", lambda *a: None)
    (tmp_path / "jobs_running.json").write_text(
        json.dumps([{"name": "publish:7", "ts": 1}, {"name": "download", "ts": 2}]))
    assert webapp._report_interrupted() == ["publish:7", "download"]
    rows = [json.loads(l) for l in (tmp_path / "jobs.log").read_text().splitlines()]
    assert [(r["job"], r["status"]) for r in rows] == [("publish:7", "interrupted"),
                                                       ("download", "interrupted")]
    assert webapp._report_interrupted() == []                   # 报过即清, 不重复报


def test_attempts_endpoint(app_client):
    c, db = app_client
    iid = _ins(db)
    db.add_attempt(iid, "douyin", False, "封面未设上", cover=False)
    a = c.get(f"/api/items/{iid}/attempts").json()["attempts"]
    assert a[0]["platform"] == "douyin" and a[0]["ok"] == 0 and a[0]["cover"] == 0


def test_settings_cover_line_policy_validated(app_client, monkeypatch):
    import web.app as webapp
    monkeypatch.setattr(webapp.C, "update_overrides", lambda fn: {})
    monkeypatch.setitem(webapp.cfg, "settings", dict(webapp.cfg.get("settings") or {}))
    c, _ = app_client
    r = c.put("/api/settings", json={"settings": {"cover_line_policy": {"local": "manual"}}})
    assert r.status_code == 200
    assert webapp.downloader.cover_policy(webapp.cfg, "local") == "manual"
    assert c.put("/api/settings", json={
        "settings": {"cover_line_policy": {"local": "whatever"}}}).status_code == 400


def test_settings_focus_and_recency_validated(app_client, monkeypatch):
    import web.app as webapp
    monkeypatch.setattr(webapp.C, "update_overrides", lambda fn: {})
    monkeypatch.setitem(webapp.cfg, "settings", dict(webapp.cfg.get("settings") or {}))
    c, _ = app_client
    ok = {"focus_lines": ["basketball", "cs2"], "focus_mode": "exclusive",
          "focus_core_lines": ["basketball"], "focus_core_weight": 2,
          "select_w_recency": 0.25, "recency_half_life_h": 48,
          "download_ready_gb": 8, "cleanup_stale_days": 7}
    r = c.put("/api/settings", json={"settings": ok})
    assert r.status_code == 200, r.text
    assert webapp.cfg["settings"]["focus_lines"] == ["basketball", "cs2"]
    assert webapp.cfg["settings"]["focus_core_lines"] == ["basketball"]
    assert c.put("/api/settings", json={"settings": {"focus_mode": "only"}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"focus_lines": ["Bad Line"]}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"focus_core_lines": ["Bad Line"]}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"focus_core_weight": 5}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"select_w_recency": 1.5}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"recency_half_life_h": 0}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"download_ready_gb": 201}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"cleanup_stale_days": 61}}).status_code == 400


def test_poll_health_records_throttle_as_note_not_error(app_client, monkeypatch):
    """源健康档案必须区分调度休渔和真实故障, 否则订阅源页/任务摘要会把蓄水策略误报成大批量报错。"""
    c, _ = app_client
    import web.app as webapp
    row = {"source": "s1", "found": 0, "new": 0, "skipped": 0,
           "error": "", "note": "线水位满(4/4), 本轮休渔"}
    monkeypatch.setattr(webapp.downloader, "poll_all", lambda cfg, db: [row])
    webapp._poll_and_record()
    saved = json.loads((webapp.DATA_DIR / "source_health.json").read_text(encoding="utf-8"))
    assert saved["s1"]["error"] == "" and saved["s1"]["note"] == row["note"]
    # 老档案里误写进 error 的休渔, 接口回显时也要归一成 note
    saved["s1"] = {"t": 1, "found": 0, "new": 0, "skipped": 0, "error": row["note"]}
    (webapp.DATA_DIR / "source_health.json").write_text(json.dumps(saved), encoding="utf-8")
    monkeypatch.setitem(webapp.cfg, "sources", [{"name": "s1", "url": "https://x", "line": "test", "enabled": True}])
    h = c.get("/api/sources").json()["sources"][0]["health"]
    assert h["note"] == row["note"] and not h.get("error")


def test_stats_exposes_ready_inventory_gate(app_client, monkeypatch):
    """总览必须能解释「每日下载还有额度为什么不继续下」: ready 库存闸门要结构化下发。"""
    c, db = app_client
    import web.app as webapp
    iid = _ins(db)
    db.update(iid, status="ready")
    monkeypatch.setitem(webapp.cfg, "settings",
                        {**(webapp.cfg.get("settings") or {}),
                         "download_ready_cap": 1, "download_ready_gb": 0,
                         "focus_lines": [], "focus_mode": "priority"})
    d = c.get("/api/stats").json()
    assert d["ready_stock"] == 1
    assert d["download_ready_cap"] == 1
    assert "1/1条" in d["download_gate"]


def test_stats_masks_proxy_credentials(app_client, monkeypatch):
    """总览可以展示代理地址, 但不能把 http://user:pass@host 的凭据泄进页面/API。"""
    c, _ = app_client
    import web.app as webapp
    monkeypatch.setitem(webapp.cfg, "settings",
                        {**(webapp.cfg.get("settings") or {}), "proxy": "http://user:pass@proxy.local:7890"})
    assert c.get("/api/stats").json()["proxy"] == "http://***@proxy.local:7890"


def test_daily_download_limit_hot_applies_to_next_download_job(app_client, monkeypatch):
    """回归/语义锁定: 设置页 PUT 后, 下一个批量下载任务必须读到新每日下载额度。"""
    c, _ = app_client
    import web.app as webapp
    monkeypatch.setattr(webapp.C, "update_overrides", lambda fn: {})
    old_cfg = webapp.cfg
    seen = []

    def fake_process(cfg, d, **kw):
        seen.append(int(webapp.C.get_setting(cfg, "daily_download_limit", 5) or 0))
        return []
    monkeypatch.setattr(webapp.downloader, "process_new_items", fake_process)
    try:
        assert c.put("/api/settings", json={"settings": {"daily_download_limit": 20}}).status_code == 200
        jid = c.post("/api/download").json()["job_id"]
        end = time.time() + 5
        while time.time() < end and webapp.JOBS.get(jid, {}).get("status") == "running":
            time.sleep(0.02)
        assert webapp.JOBS[jid]["status"] == "done"
        assert seen == [20]
        assert c.get("/api/stats").json()["daily_download_limit"] == 20
    finally:
        webapp.cfg = old_cfg


def test_scalar_setting_null_deletes_override_and_restores_yaml(app_client):
    """设置页数值留空必须是「恢复默认」: 删除 override; yaml 手写值优先于程序缺省。"""
    c, _ = app_client
    import web.app as webapp
    Path(webapp.C.DEFAULT_CONFIG).write_text(
        "sources: []\nsettings:\n  daily_download_limit: 7\n", encoding="utf-8")
    r = c.put("/api/settings", json={"settings": {"daily_download_limit": 20}})
    assert r.status_code == 200, r.text
    assert webapp.cfg["settings"]["daily_download_limit"] == 20
    r = c.put("/api/settings", json={"settings": {"daily_download_limit": None}})
    assert r.status_code == 200, r.text
    assert webapp.cfg["settings"]["daily_download_limit"] == 7
    over = json.loads(Path(webapp.C.OVERRIDES).read_text(encoding="utf-8"))
    assert "daily_download_limit" not in over.get("settings", {})

    # yaml 也没写时, null 恢复为键不存在(运行时走程序缺省), 而不是把 null 留在配置里
    Path(webapp.C.DEFAULT_CONFIG).write_text("sources: []\n", encoding="utf-8")
    assert c.put("/api/settings", json={"settings": {"daily_download_limit": 20}}).status_code == 200
    assert c.put("/api/settings", json={"settings": {"daily_download_limit": None}}).status_code == 200
    assert "daily_download_limit" not in (webapp.cfg.get("settings") or {})

    # 整个 map/平台传 null 也必须是删除覆盖, 不能因为 typ=dict 落成 400
    assert c.put("/api/settings", json={"settings": {"line_icons": {"sports": ["⚽", "体育"]}}}).status_code == 200
    assert c.put("/api/settings", json={"settings": {"line_icons": None}}).status_code == 200
    assert "line_icons" not in (webapp.cfg.get("settings") or {})
    assert c.put("/api/settings", json={"extra_platforms": {"douyin": {"enabled": True, "account": "main"}}}).status_code == 200
    assert c.put("/api/settings", json={"extra_platforms": {"douyin": None}}).status_code == 200
    assert "douyin" not in (webapp.cfg.get("extra_platforms") or {})


def test_settings_commit_preserves_sources_changed_during_save(app_client, monkeypatch):
    """settings 快照保存期间源列表被改动时, 原子换引用不能把新源从内存里覆盖掉。"""
    c, _ = app_client
    import web.app as webapp
    real_update = webapp.C.update_overrides

    def inject_source(fn):
        webapp.cfg.setdefault("sources", []).append(
            {"name": "race-injected", "kind": "channel", "url": "https://x", "line": "test", "enabled": True})
        return real_update(fn)
    monkeypatch.setattr(webapp.C, "update_overrides", inject_source)
    assert c.put("/api/settings", json={"settings": {"daily_download_limit": 20}}).status_code == 200
    assert any(s.get("name") == "race-injected" for s in webapp.cfg.get("sources", []))


def test_settings_save_repairs_non_dict_section(app_client, monkeypatch):
    """手写 yaml/旧配置把段落写成标量时, 设置保存应重建该段而不是 500。"""
    c, _ = app_client
    import web.app as webapp
    monkeypatch.setitem(webapp.cfg, "blacklist", "oops")
    r = c.put("/api/settings", json={"blacklist": {"uploaders": ["x"]}})
    assert r.status_code == 200, r.text
    assert webapp.cfg["blacklist"]["uploaders"] == ["x"]


def test_settings_dict_entries_can_be_deleted_with_null(app_client, monkeypatch):
    """设置页里的 map 型配置必须能删项: 前端提交 null 表示删除, 不能只合并不删除。"""
    c, _ = app_client
    import web.app as webapp
    monkeypatch.setattr(webapp.C, "update_overrides", lambda fn: {})
    monkeypatch.setitem(webapp.cfg, "settings",
                        {**(webapp.cfg.get("settings") or {}),
                         "line_icons": {"sports": ["⚽", "体育"], "cs2": ["🎮", "CS2"]},
                         "ready_stale_by_line": {"sports": 6, "cs2": 4},
                         "cover_line_policy": {"local": "manual", "sports": "plain"}})
    monkeypatch.setitem(webapp.cfg, "subtitles",
                        {**(webapp.cfg.get("subtitles") or {}), "policy": {"music": "never", "sports": "auto"}})
    r = c.put("/api/settings", json={
        "settings": {"line_icons": {"sports": None},
                     "ready_stale_by_line": {"sports": None},
                     "cover_line_policy": {"local": None}},
        "subtitles": {"policy": {"music": None}}})
    assert r.status_code == 200, r.text
    assert webapp.cfg["settings"]["line_icons"] == {"cs2": ["🎮", "CS2"]}
    assert webapp.cfg["settings"]["ready_stale_by_line"] == {"cs2": 4}
    assert webapp.cfg["settings"]["cover_line_policy"] == {"sports": "plain"}
    assert webapp.cfg["subtitles"]["policy"] == {"sports": "auto"}


def test_settings_map_updates_persist_sparsely_and_reload_deletes(app_client):
    """map 型设置不能把合并后的整表快照进 overrides:  sparse patch + null 删除符重启后仍生效。"""
    c, _ = app_client
    import web.app as webapp
    Path(webapp.C.DEFAULT_CONFIG).write_text(
        "sources: []\nsettings:\n  line_icons:\n    sports: [\"⚽\", \"体育\"]\n", encoding="utf-8")
    assert c.put("/api/settings", json={
        "settings": {"line_icons": {"zz_sparse_test": ["🎮", "CS2"]}}}).status_code == 200
    over = json.loads(Path(webapp.C.OVERRIDES).read_text(encoding="utf-8"))
    assert over["settings"]["line_icons"] == {"zz_sparse_test": ["🎮", "CS2"]}     # yaml 里的 sports 不被快照
    assert c.put("/api/settings", json={
        "settings": {"line_icons": {"zz_sparse_test": None}}}).status_code == 200
    over = json.loads(Path(webapp.C.OVERRIDES).read_text(encoding="utf-8"))
    assert over["settings"]["line_icons"] == {"zz_sparse_test": None}
    reloaded = webapp.C.load_config()
    assert reloaded["settings"]["line_icons"] == {"sports": ["⚽", "体育"]}


def test_follow_interval_hours_parse_and_default():
    import web.app as webapp
    assert webapp._follow_interval_hours({}) == 6
    assert webapp._follow_interval_hours({"finder": {"follow_interval_h": 2}}) == 2
    assert webapp._follow_interval_hours({"finder": {"follow_interval_h": "bad"}}) == 6
    assert webapp._follow_interval_hours({"finder": {"follow_interval_h": 0}}) == 0


def test_poll_cycle_due_is_recomputed_from_current_interval():
    """调度器每轮睡眠中也要按当前配置重算到期点, 改轮询间隔不等上一个长间隔睡完。"""
    import web.app as webapp
    cfg = {"settings": {"auto_poll_interval_min": 30}}
    assert webapp._poll_cycle_due(cfg, 1000, first=True) == 1120     # 启动补一轮仍是 2 分钟
    assert webapp._poll_cycle_due(cfg, 1000, first=False) == 2800
    cfg["settings"]["auto_poll_interval_min"] = 60
    assert webapp._poll_cycle_due(cfg, 1000, first=False) == 4600
    cfg["settings"]["auto_poll_interval_min"] = 0
    assert webapp._poll_cycle_due(cfg, 1000, first=False) == 0


# ---------- 新增: 抖音源 / 配音与通知设置 / 测试推送 ----------

def test_add_douyin_source_validation(app_client, monkeypatch, tmp_path):
    c, _ = app_client
    import web.app as webapp
    from pipeline import config as C
    monkeypatch.setattr(C, "OVERRIDES", tmp_path / "ov.json")
    monkeypatch.setitem(webapp.cfg, "sources", [])
    bad = c.post("/api/sources", json={"name": "dy", "kind": "douyin", "line": "vlog",
                                       "url": "https://www.youtube.com/@x"})
    assert bad.status_code == 400 and "douyin" in bad.json()["detail"]
    ok = c.post("/api/sources", json={"name": "dy", "kind": "douyin", "line": "vlog",
                                      "url": "https://www.douyin.com/user/MS4wLjAB"})
    assert ok.status_code == 200
    assert webapp.cfg["sources"][0]["kind"] == "douyin"
    assert c.post("/api/sources", json={"name": "z", "kind": "bogus", "line": "vlog",
                                        "url": "https://x"}).status_code == 400


def test_settings_dub_and_notify_roundtrip(app_client, monkeypatch, tmp_path):
    c, _ = app_client
    import web.app as webapp
    from pipeline import config as C
    monkeypatch.setattr(C, "OVERRIDES", tmp_path / "ov.json")
    monkeypatch.setitem(webapp.cfg, "dub", {})
    monkeypatch.setitem(webapp.cfg, "settings", dict(webapp.cfg.get("settings") or {}))
    r = c.put("/api/settings", json={
        "dub": {"enabled": True, "speed": 1.2, "max_speed": 1.8, "bg_volume": 0,
                "backend": "edge", "lines": {"music": False}},
        "settings": {"idle_window": "22:00-06:00", "cover_settle_s": 5,
                     "sau_upload_min_mb_s": 1.5, "sau_upload_timeout_cap_s": 7200,
                     "notify": {"bark": "https://api.day.app/k/"}}})
    assert r.status_code == 200, r.text
    got = c.get("/api/settings").json()
    assert got["dub"]["speed"] == 1.2 and got["dub"]["max_speed"] == 1.8   # >1 的浮点键放行
    assert got["dub"]["bg_volume"] == 0 and got["dub"]["lines"] == {"music": False}
    assert got["settings"]["idle_window"] == "22:00-06:00"
    assert got["settings"]["cover_settle_s"] == 5
    assert got["settings"]["sau_upload_min_mb_s"] == 1.5       # >1 的速率键不能被比例校验误拦
    assert got["settings"]["sau_upload_timeout_cap_s"] == 7200
    assert got["settings"]["notify"]["bark"] == "https://api.day.app/k/"
    # 比例语义的键仍卡 0~1
    assert c.put("/api/settings", json={"dub": {"bg_volume": 3}}).status_code == 400
    saved = json.loads((tmp_path / "ov.json").read_text())
    assert saved["dub"]["enabled"] is True


def test_download_dir_hot_change_moves_media_root(app_client, tmp_path):
    """下载目录是设置项: 改完后 /media 必须按新根目录出流, 不要求重启。"""
    c, db = app_client
    d = tmp_path / "new-downloads"
    d.mkdir()
    f = d / "v.mp4"
    f.write_bytes(b"video")
    assert c.put("/api/settings", json={"settings": {"download_dir": str(d)}}).status_code == 200
    iid = _ins(db)
    db.update(iid, status="ready", file_path=str(f))
    item = c.get(f"/api/items/{iid}").json()
    assert item["file_path_url"].startswith("/media/")
    r = c.get(item["file_path_url"].split("?")[0])
    assert r.status_code == 200 and r.content == b"video"
    assert c.get("/media/../pipeline.db").status_code == 404


def test_settings_masked_notify_url_does_not_clobber_runtime_or_disk(app_client):
    """通知 webhook 里的 user:pass 回显会脱敏; 只改别的渠道时, 掩码原样提交不得覆盖真值。"""
    c, _ = app_client
    import web.app as webapp
    real = "https://user:pass@example.com/hook"
    assert c.put("/api/settings", json={"settings": {"notify": {"bark": real}}}).status_code == 200
    assert c.get("/api/settings").json()["settings"]["notify"]["bark"] == "https://***@example.com/hook"
    assert c.put("/api/settings", json={"settings": {"notify": {
        "bark": "https://***@example.com/hook", "serverchan": "sct-key"}}}).status_code == 200
    assert webapp.cfg["settings"]["notify"]["bark"] == real
    assert webapp.cfg["settings"]["notify"]["serverchan"] == "sct-key"
    saved = json.loads(Path(webapp.C.OVERRIDES).read_text(encoding="utf-8"))
    assert saved["settings"]["notify"]["bark"] == real
    assert "***@" not in json.dumps(saved, ensure_ascii=False)


def test_notify_test_endpoint(app_client, monkeypatch):
    c, _ = app_client
    from pipeline import notify
    monkeypatch.setattr(notify, "push", lambda cfg, title, msg: {"bark": 1})
    assert c.post("/api/notify/test").json() == {"sent": {"bark": 1}}
    assert c.get("/api/notify/test").status_code == 405     # 有副作用的端点不接 GET


# ---------- 本地原创线: 上传导入 / 来源筛选 / 不撞稿预检 / 不被积压清理 ----------

def test_import_upload_roundtrip(app_client, monkeypatch, tmp_path):
    c, db = app_client
    import web.app as webapp
    dl = tmp_path / "dl"
    dl.mkdir()
    monkeypatch.setattr(webapp, "DATA_DIR", tmp_path)
    monkeypatch.setitem(webapp.cfg, "settings",
                        {**(webapp.cfg.get("settings") or {}), "download_dir": str(dl),
                         "min_free_gb": 0, "trim_black_intro": False,
                         "cover_line_policy": {"mine": "manual"}})
    bad = c.post("/api/import/upload", params={"filename": "../../x.exe"}, content=b"x")
    assert bad.status_code == 400
    r = c.post("/api/import/upload", content=b"\x00" * 4096, params={
        "filename": "../evil/我的片子.mp4", "line": "mine", "title": "我的标题",
        "desc": "要点", "tags": "露营，vlog", "subtitle": "never", "process": "false"})
    assert r.status_code == 200, r.text
    it = db.get(r.json()["id"])
    assert it["platform"] == "local" and it["title"] == "我的标题" and it["sub_policy"] == "never"
    assert json.loads(it["tags"]) == ["露营", "vlog"] and it["copyright"] == 1
    assert Path(it["file_path"]).parent.parent == dl          # 文件名里的路径段没被采信
    assert not (tmp_path / "uploads").exists() or not any((tmp_path / "uploads").iterdir())
    # 同内容再传: 文件还在 → 拒绝并指出是哪条
    again = c.post("/api/import/upload", content=b"\x00" * 4096,
                   params={"filename": "copy.mp4", "process": "false"})
    assert again.status_code == 400 and f"#{it['id']}" in again.json()["detail"]
    assert c.post("/api/import/upload", content=b"", params={"filename": "e.mp4"}).status_code == 400


def test_items_origin_filter_and_local_counts(app_client):
    c, db = app_client
    _ins(db)
    _ins(db, platform="local")
    assert c.get("/api/items", params={"origin": "local"}).json()["total"] == 1
    assert c.get("/api/items", params={"origin": "feed"}).json()["total"] == 1
    assert c.get("/api/items").json()["total"] == 2
    assert c.get("/api/items", params={"origin": "nope"}).status_code == 400
    assert c.get("/api/stats").json()["local_counts"]["new"] == 1


def test_stale_prune_spares_local_items(app_client):
    c, db = app_client
    import web.app as webapp
    a, b = _ins(db), _ins(db, platform="local")
    db.conn.execute("UPDATE items SET created_at=1")
    db.conn.commit()
    webapp._prune_stale_new(max_age_days=1)
    assert db.get(a)["status"] == "skipped" and db.get(b)["status"] == "new"


def test_publish_local_item_skips_collision_check(app_client, monkeypatch, tmp_path):
    """本地原创稿不拿去撞稿预检(会被别人的相似标题误拦甚至自动删文件); 搬运稿照常检。"""
    c, db = app_client
    import web.app as webapp
    from pipeline import precheck, uploader
    v = tmp_path / "video.mp4"
    v.write_bytes(b"x")
    cover = tmp_path / "video.jpg"
    cover.write_bytes(b"x")
    calls = []
    monkeypatch.setattr(precheck, "check_collision", lambda *a, **k: calls.append(1) or
                        {"platform": "kuaishou", "bvid": "BVx", "title": "t", "author": "a", "sim": 0.99})
    monkeypatch.setattr(uploader._dl if hasattr(uploader, "_dl") else __import__("pipeline.downloader", fromlist=["x"]),
                        "_frame_luminance", lambda p: 100)
    monkeypatch.setattr(__import__("pipeline.downloader", fromlist=["x"]), "_cover_width", lambda p: 1280)
    # 平台启用名单来自本机私有配置(overrides.json 不入库): CI 干净配置里 kuaishou 未启用,
    # publish 会在撞稿预检前就因"勾选平台均未启用"抛出——与配置解耦钉死
    from pipeline import multipub as _mp
    monkeypatch.setattr(_mp, "enabled_platforms", lambda cfg: ["kuaishou"])
    ids = {}
    for plat in ("local", "youtube"):
        i = _ins(db, platform=plat)
        db.update(i, status="ready", title=f"标题{plat}", file_path=str(v), cover_path=str(cover),
                  pub_platforms='["kuaishou"]')
        ids[plat] = i
    for plat in ("local", "youtube"):
        try:
            uploader.publish(ids[plat], webapp.cfg, db, dry_run=True)
        except uploader.PublishError:
            pass
    assert len(calls) == 1                     # 只有搬运稿走了撞稿预检
    assert db.get(ids["local"])["status"] == "ready"
    assert db.get(ids["youtube"])["status"] == "skipped"


def test_process_endpoint_only_for_local(app_client, monkeypatch):
    c, db = app_client
    import web.app as webapp
    started = []
    monkeypatch.setattr(webapp, "_process_imported", lambda i: started.append(i) or "job1")
    feed, loc = _ins(db), _ins(db, platform="local")
    assert c.post(f"/api/items/{feed}/process").status_code == 400
    assert c.post(f"/api/items/{loc}/process").json() == {"job_id": "job1"}
    db.set_status(loc, "ready")
    assert c.post(f"/api/items/{loc}/process").status_code == 400
    assert c.post("/api/items/999999/process").status_code == 404
    assert started == [loc]


def test_patch_item_policies(app_client):
    """条目级处理策略: sub_policy/dub_policy 可改, 非法值 400。"""
    c, db = app_client
    i = _ins(db, platform="local")
    r = c.patch(f"/api/items/{i}", json={"dub_policy": "on", "sub_policy": "never"})
    assert r.status_code == 200
    it = db.get(i)
    assert it["dub_policy"] == "on" and it["sub_policy"] == "never"
    assert c.patch(f"/api/items/{i}", json={"dub_policy": "bogus"}).status_code == 400
    assert c.patch(f"/api/items/{i}", json={"sub_policy": "bogus"}).status_code == 400
    assert db.get(i)["dub_policy"] == "on"           # 非法值没写进去


def test_import_accepts_dub_policy(app_client, monkeypatch, tmp_path):
    c, db = app_client
    import web.app as webapp
    dl = tmp_path / "dl"
    dl.mkdir()
    monkeypatch.setattr(webapp, "DATA_DIR", tmp_path)
    monkeypatch.setitem(webapp.cfg, "settings",
                        {**(webapp.cfg.get("settings") or {}),
                         "download_dir": str(dl), "min_free_gb": 0,
                         "trim_black_intro": False,
                         "cover_line_policy": {"mine": "manual"}})
    r = c.post("/api/import/upload", content=b"\x00" * 2048,
               params={"filename": "v.mp4", "dub": "off", "process": "false"})
    assert r.status_code == 200 and db.get(r.json()["id"])["dub_policy"] == "off"
    bad = c.post("/api/import/upload", content=b"\x00" * 2048,
                 params={"filename": "v2.mp4", "dub": "xx", "process": "false"})
    assert bad.status_code == 400


def test_delete_files_clears_db_paths(app_client, tmp_path):
    """删文件必须同步清库路径字段: 悬空路径会让前端按"有文件"渲染(封面编辑/补投全对空气操作)。"""
    c, db = app_client
    from pipeline import uploader
    assert db.insert_item({"platform": "youtube", "source_id": "x1", "source_name": "s",
                           "orig_title": "t"}) is not None
    row0 = db.conn.execute("SELECT id FROM items WHERE source_id='x1'").fetchone()
    d = tmp_path / str(row0["id"])     # 目录护栏只整删 download_dir/<id>/ 约定布局
    d.mkdir()
    (d / "video_sub.mp4").write_bytes(b"x")
    (d / "cover.jpg").write_bytes(b"x")
    item = {"id": row0["id"], "file_path": str(d / "video_sub.mp4"), "cover_path": str(d / "cover.jpg"),
            "cover_portrait_path": str(d / "cover_p.jpg"), "subtitle_path": str(d / "a.srt")}
    db.update(row0["id"], file_path=item["file_path"], cover_path=item["cover_path"],
              cover_portrait_path=item["cover_portrait_path"],
              subtitle_path=item["subtitle_path"], status="ready")
    uploader._delete_files(item, db)
    row = db.get(item["id"])
    assert row["file_path"] == "" and row["cover_path"] == ""
    assert row["cover_portrait_path"] == "" and row["subtitle_path"] == ""
    assert not d.exists()          # 约定布局整目录已删


def test_decorate_zeroes_dangling_paths(app_client, tmp_path):
    """_decorate 对悬空路径(文件已不在)按无文件回话, 不给可预览 URL。"""
    c, db = app_client
    assert db.insert_item({"platform": "youtube", "source_id": "x2", "source_name": "s",
                           "orig_title": "t"}) is not None
    row0 = db.conn.execute("SELECT id FROM items WHERE source_id='x2'").fetchone()
    db.update(row0["id"], file_path=str(tmp_path / "gone.mp4"),
              cover_path=str(tmp_path / "gone.jpg"), status="published")
    r = c.get("/api/items?status=published&limit=200")
    assert r.status_code == 200
    it = next(x for x in r.json()["items"] if x["id"] == row0["id"])
    assert it["file_path"] == "" and it["cover_path"] == ""
    assert it["file_path_url"] == "" and it["cover_path_url"] == ""


# ---------- v3 采集扩展 ----------

def test_import_url_endpoint_process_false(app_client, monkeypatch):
    c, db = app_client
    import web.app as webapp
    monkeypatch.setattr(webapp.ingest, "import_url",
                        lambda url, cfg, db, line="url", tid=0, source_name="单链接导入": {
                            "ok": db.insert_item({"source_name": source_name, "line": line,
                                                  "platform": "youtube", "source_id": "u1",
                                                  "source_url": url, "orig_title": "T"}) is not None,
                            "id": 1})
    r = c.post("/api/import-url", json={"url": "https://youtube.com/watch?v=x", "process": False})
    assert r.status_code == 200 and r.json()["ok"] is True
    bad = c.post("/api/import-url", json={"url": "notaurl", "process": False})
    # stub 不验 URL, 这里只验证端点形状已存在; 格式错误由 ingest.inspect_url 单测覆盖
    assert bad.status_code in (200, 400, 409)


def test_add_rss_source_accepts_filters(app_client, monkeypatch, tmp_path):
    c, _ = app_client
    import web.app as webapp
    from pipeline import config as C
    monkeypatch.setattr(C, "OVERRIDES", tmp_path / "ov.json")
    monkeypatch.setitem(webapp.cfg, "sources", [])
    r = c.post("/api/sources", json={
        "name": "rsshub-test", "kind": "rss", "line": "vlog",
        "url": "https://rsshub.test/feed.xml", "keyword_include": "美食,旅行",
        "min_duration": "60", "max_duration": 7200})
    assert r.status_code == 200, r.text
    rows = c.get("/api/sources").json()["sources"]
    src = next(x for x in rows if x["name"] == "rsshub-test")
    assert src["kind"] == "rss"
    saved = next(x for x in webapp.cfg["sources"] if x["name"] == "rsshub-test")
    assert saved["keyword_include"] == ["美食", "旅行"] and saved["min_duration"] == 60


def test_library_api_fts_and_asset_shape(app_client):
    c, db = app_client
    iid = _ins(db, platform="youtube", uploader="chef")
    db.update(iid, title="东京美食探店", description="拉面", media_info='{"width":1920,"height":1080}',
              qa_report='{"ok":true}', status="ready")
    db.reindex_item(db.get(iid), "今天吃到拉面")
    # 默认只展示真实文件资产; 全文检索历史元数据需显式 require_file=false
    r0 = c.get("/api/library", params={"q": "拉面"})
    assert r0.status_code == 200 and not any(x["id"] == iid for x in r0.json()["items"])
    r = c.get("/api/library", params={"q": "拉面", "require_file": "false"})
    assert r.status_code == 200
    rows = r.json()["items"]
    assert any(x["id"] == iid for x in rows)
    row = next(x for x in rows if x["id"] == iid)
    assert row["media"]["width"] == 1920 and row["qa"]["ok"] is True and "clip_count" in row
    r2 = c.post(f"/api/items/{iid}/refresh-asset")
    assert r2.status_code in (200, 400)     # 文件缺失时刷新仍返回结构化结果, 409/404 才算异常
    assert "ok" in r2.json() or "detail" in r2.json()


def test_clip_plan_and_list_api(app_client, monkeypatch, tmp_path):
    c, db = app_client
    import web.app as webapp
    iid = _ins(db, platform="local")
    fp = tmp_path / "v.mp4"; fp.write_bytes(b"0" * 2048)
    db.update(iid, file_path=str(fp), status="ready")
    monkeypatch.setattr(webapp.clips, "build_evidence",
                        lambda it, cfg: {"duration": 30, "stats": {"cue_count": 1}, "cues": []})
    monkeypatch.setattr(webapp.clips, "make_plan",
                        lambda ev, cfg, **kw: {"title": "高光", "segments": [{"start": 1, "end": 5}], "total_duration": 4})
    r = c.post(f"/api/items/{iid}/clip-plan", json={"target_sec": 20, "aspect": "9:16"})
    assert r.status_code == 200 and r.json()["plan"]["title"] == "高光"
    cid = db.insert_clip(iid, title="高光", file_path=str(fp), cover_path="")
    rows = c.get(f"/api/items/{iid}/clips").json()["clips"]
    assert rows[0]["id"] == cid and rows[0]["video_url"].endswith("kind=video")
    assert c.get(f"/api/clips/{cid}/file").status_code == 200


def test_patch_platform_meta(app_client):
    c, db = app_client
    iid = _ins(db)
    r = c.patch(f"/api/items/{iid}", json={"platform_meta": {
        "douyin": {"title": "抖音版", "desc": "短一点", "tags": ["美食"], "cover": "auto"}}})
    assert r.status_code == 200
    import json as js
    pm = js.loads(db.get(iid)["platform_meta"])
    assert pm["douyin"]["title"] == "抖音版" and pm["douyin"]["cover"] == "auto"


def test_calendar_and_analytics_api(app_client, monkeypatch):
    c, db = app_client
    iid = _ins(db)
    db.update(iid, status="published", published_at=int(time.time()), title="【美食】东京拉面",
              stats='{"view":1000,"like":50,"coin":5,"favorite":10,"reply":3,"share":2}')
    r = c.get("/api/calendar")
    assert r.status_code == 200 and any(x["id"] == iid for x in r.json()["items"])
    ov = c.get("/api/analytics/overview").json()
    assert ov["by_platform"]["bilibili"]["views"] >= 1000
    assert ov["by_title_style"]["bracket"]["count"] >= 1
    import web.app as webapp
    from pipeline import llm
    monkeypatch.setattr(llm, "is_enabled", lambda cfg: False)
    sg = c.get("/api/analytics/suggestions").json()
    assert sg["suggestions"] and sg["sample_size"] >= 1


def test_import_url_extension_origin_allowed(app_client, monkeypatch):
    """浏览器插件只允许访问 import-url 合约口; 其他写接口仍按跨站拒绝。"""
    c, db = app_client
    import web.app as webapp
    monkeypatch.setattr(webapp.ingest, "import_url", lambda *a, **kw: {"ok": True, "id": 999})
    h = {"Origin": "chrome-extension://abcdef", "Sec-Fetch-Site": "none"}
    r = c.post("/api/import-url", json={"url": "https://x", "process": False}, headers=h)
    assert r.status_code == 200
    bad = c.post("/api/poll", headers=h)
    assert bad.status_code == 403


def test_extension_manifest_shape():
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    m = json.loads((root / "extension/chrome/manifest.json").read_text())
    assert m["manifest_version"] == 3 and "activeTab" in m["permissions"]
    assert any("127.0.0.1" in x for x in m["host_permissions"])
    assert (root / "extension/chrome/popup.js").exists()


def test_refresh_assets_all_endpoint(app_client, monkeypatch):
    c, db = app_client
    import web.app as webapp
    import pipeline.assets as assets_mod
    monkeypatch.setattr(assets_mod, "refresh_all_assets", lambda db, cfg: {"scanned": 1, "refreshed": 1})
    r = c.post("/api/assets/refresh")
    assert r.status_code == 200 and r.json()["job_id"]


def test_auto_download_chains_poll_then_download(app_client, monkeypatch):
    """一键今日自动下载: 先同步轮询再批量下载(顺序反了下载快照拿不到刚入队的条目)。"""
    c, _ = app_client
    import web.app as webapp
    from pipeline import downloader
    seq = []
    monkeypatch.setattr(downloader, "poll_all",
                        lambda cfg, db: (seq.append("poll"),
                                         [{"source": "s", "found": 1, "new": 1, "skipped": 0}])[1])
    monkeypatch.setattr(downloader, "process_new_items",
                        lambda *a, **k: (seq.append("download"), [{"id": 1, "ok": True}])[1])
    r = c.post("/api/auto-download")
    assert r.status_code == 200 and r.json()["job_id"]
    jid = r.json()["job_id"]
    for _ in range(200):
        if webapp.JOBS.get(jid, {}).get("status") != "running":
            break
        time.sleep(0.02)
    assert seq == ["poll", "download"]
    assert webapp.JOBS[jid]["status"] == "done"


def test_auto_download_conflicts_with_download_family(app_client):
    """download:auto 与 download 同族——任一方在跑另一方必须 409, 不能并发双加工同一批条目。"""
    c, _ = app_client
    import web.app as webapp
    fake = {"status": "running", "log": [], "log_t": [], "ts": time.time()}
    webapp.JOBS["fake1"] = {"id": "fake1", "name": "download", **fake}
    try:
        assert c.post("/api/auto-download").status_code == 409
    finally:
        webapp.JOBS.pop("fake1", None)
    webapp.JOBS["fake2"] = {"id": "fake2", "name": "download:auto", **fake}
    try:
        assert c.post("/api/download").status_code == 409
    finally:
        webapp.JOBS.pop("fake2", None)

def test_persist_sources_writes_yaml_not_overrides(app_client, monkeypatch, tmp_path):
    """回归: UI加源必须写回 sources.yaml——若写进 overrides 会快照遮蔽 yaml 手工编辑。"""
    c, _ = app_client
    import web.app as webapp
    monkeypatch.setitem(webapp.cfg, "sources", [])
    r = c.post("/api/sources", json={"name": "persisttest", "kind": "channel", "line": "vlog",
                                     "url": "https://www.youtube.com/@x/videos"})
    assert r.status_code == 200
    import yaml as y
    from pipeline import config as C
    written = y.safe_load((tmp_path / "src.yaml").read_text(encoding="utf-8"))
    assert any(s["name"] == "persisttest" for s in written.get("sources", [])), "yaml 应含新源"
    ov = tmp_path / "ov.json"
    if ov.exists():
        assert "sources" not in json.loads(ov.read_text(encoding="utf-8")), "overrides 不应再持有 sources 快照"



def test_prune_stale_ready(app_client, monkeypatch, tmp_path):
    """ready老化: 超期feed稿跳过+删文件; 新稿/本地稿不碰; 按线收紧生效。"""
    c, db = app_client
    import web.app as webapp
    import time as _t
    v = tmp_path / "v.mp4"
    v.write_bytes(b"x")
    now = int(_t.time())
    old_feed = _ins(db)
    db.update(old_feed, status="ready", file_path=str(v), downloaded_at=now - 15 * 86400)
    new_feed = _ins(db)
    db.update(new_feed, status="ready", downloaded_at=now - 2 * 86400)
    old_local = _ins(db, platform="local")
    db.update(old_local, status="ready", downloaded_at=now - 30 * 86400)
    monkeypatch.setattr(webapp.C, "get_setting",
                        lambda cfg, k, d=None: {"ready_stale_days": 12}.get(k, d))
    webapp._prune_stale_ready()
    assert db.get(old_feed)["status"] == "skipped"
    assert not v.exists(), "超期ready的文件应被清理"
    assert db.get(new_feed)["status"] == "ready"
    assert db.get(old_local)["status"] == "ready", "本地导入稿不受老化影响"

    # 按线收紧: sports 6天 → 7天的sports稿被清, 同岁数的music留下
    v2 = tmp_path / "v2.mp4"
    v2.write_bytes(b"x")
    sp = _ins(db, line="sports")
    db.update(sp, status="ready", file_path=str(v2), downloaded_at=now - 7 * 86400)
    mu = _ins(db, line="music")
    db.update(mu, status="ready", downloaded_at=now - 7 * 86400)
    ev = _ins(db, line="sports", source_name="evsrc")
    db.update(ev, status="ready", downloaded_at=now - 30 * 86400)
    monkeypatch.setitem(webapp.cfg, "sources", [{"name": "evsrc", "evergreen": True}])
    monkeypatch.setattr(webapp.C, "get_setting",
                        lambda cfg, k, d=None: {"ready_stale_days": 12,
                                                "ready_stale_by_line": {"sports": 6}}.get(k, d))
    webapp._prune_stale_ready()
    assert db.get(sp)["status"] == "skipped"
    assert db.get(mu)["status"] == "ready"
    assert db.get(ev)["status"] == "ready", "evergreen 盘点/技巧源不应按赛事时效强清"


def test_publish_all_quality_order(app_client, monkeypatch):
    """发布排序: 一键发布按质量分+混线, 不再是纯id倒序。"""
    c, db = app_client
    import web.app as webapp
    from pipeline import uploader
    # 三条ready: id最新的是低质, id最旧的是爆款 → 爆款应先发
    lo = _ins(db, view_count=50, duration=5400)                       # id小+低质+超长
    hi = _ins(db, view_count=800000, duration=600)                      # 爆款甜区
    mid = _ins(db, view_count=None, duration=600)
    for i in (lo, hi, mid):
        db.update(i, status="ready")
    order = []
    monkeypatch.setattr(uploader, "publish",
                        lambda iid, cfg, db, **kw: order.append(iid) or "")
    monkeypatch.setattr(webapp.db, "published_today", lambda: 0)
    monkeypatch.setattr(webapp.C, "get_setting",
                        lambda cfg, k, d=None: 99 if k == "daily_upload_limit" else d)
    webapp._publish_all_job(schedule=False)
    assert order[0] == hi, f"爆款应第一个发, 实际顺序 {order}"
    assert order[-1] == lo, "低质超长应最后"


def test_publish_all_exclusive_filters_nonfocus_ready(app_client, monkeypatch):
    """聚焦 exclusive 的批量发布只跑聚焦线; 非聚焦 ready 留在库里等用户手动决策。"""
    c, db = app_client
    import web.app as webapp
    from pipeline import uploader
    other = _ins(db, line="relax", view_count=900000, duration=600)
    focus = _ins(db, line="sports", view_count=100, duration=600)
    for i in (other, focus):
        db.update(i, status="ready")
    calls = []
    monkeypatch.setattr(uploader, "publish",
                        lambda iid, cfg, db, **kw: calls.append(iid) or "")
    monkeypatch.setattr(webapp.db, "published_today", lambda: 0)
    st = dict(webapp.cfg.get("settings") or {})
    st.update({"daily_upload_limit": 99, "focus_lines": ["sports"], "focus_mode": "exclusive"})
    monkeypatch.setitem(webapp.cfg, "settings", st)
    webapp._publish_all_job(schedule=False)
    assert calls == [focus]
    assert db.get(other)["status"] == "ready"


def test_source_language_cost_roundtrip(app_client, monkeypatch, tmp_path):
    """源级 language_cost 是人工先验: UI/API 添加后必须持久保存并回显。"""
    c, _ = app_client
    import web.app as webapp
    from pipeline import config as C
    monkeypatch.setattr(C, "OVERRIDES", tmp_path / "ov.json")
    monkeypatch.setitem(webapp.cfg, "sources", [])
    bad = c.post("/api/sources", json={"name": "badcost", "kind": "channel", "line": "sports",
                                       "url": "https://www.youtube.com/@x/videos",
                                       "language_cost": "zero"})
    assert bad.status_code == 400
    ok = c.post("/api/sources", json={"name": "costtest", "kind": "channel", "line": "sports",
                                      "url": "https://www.youtube.com/@x/videos",
                                      "language_cost": "low"})
    assert ok.status_code == 200, ok.text
    rows = c.get("/api/sources").json()["sources"]
    assert next(x for x in rows if x["name"] == "costtest")["language_cost"] == "low"
    assert webapp.cfg["sources"][0]["language_cost"] == "low"


def test_cookies_browser_validated_at_settings_boundary(app_client, monkeypatch):
    c, _ = app_client
    import web.app as webapp
    monkeypatch.setitem(webapp.cfg, "settings", dict(webapp.cfg.get("settings") or {}))
    before_proxy = webapp.cfg.get("settings", {}).get("proxy")
    bad = c.put("/api/settings", json={"settings": {
        "proxy": "http://partial-write-should-not-apply", "cookies_browser": "netscape"}})
    assert bad.status_code == 400
    assert webapp.cfg.get("settings", {}).get("proxy") == before_proxy
    ok = c.put("/api/settings", json={"settings": {"cookies_browser": "chrome:Default"}})
    assert ok.status_code == 200, ok.text
    assert webapp.cfg["settings"]["cookies_browser"] == "chrome:Default"
    masked = c.put("/api/settings", json={"settings": {"cookies_browser": "***"}})
    assert masked.status_code == 200, masked.text       # 回显掩码不写回, 更不能被批量预检误判成非法浏览器名
    assert webapp.cfg["settings"]["cookies_browser"] == "chrome:Default"


def test_commentary_keyword_regex_validated_at_settings_boundary(app_client):
    c, _ = app_client
    bad = c.put("/api/settings", json={"settings": {"commentary_keywords": ["re:["]}})
    assert bad.status_code == 400
    ok = c.put("/api/settings", json={"settings": {"commentary_keywords": ["re:^why\\b", "访谈"]}})
    assert ok.status_code == 200, ok.text


def test_collision_hit_only_blocks_hit_platform_leg(app_client, monkeypatch, tmp_path):
    """实战投诉: 撞B站不该株连其他平台腿——B站语料的证据只管B站。
    bilibili+快手双投, 撞B站 → B站腿落账拦截, 快手腿照常进投递流程, 不抛错。"""
    c, db = app_client
    import web.app as webapp
    from pipeline import precheck, uploader
    from pipeline import multipub as _mp
    v = tmp_path / "video.mp4"; v.write_bytes(b"x")
    cover = tmp_path / "video.jpg"; cover.write_bytes(b"x")
    monkeypatch.setattr(precheck, "check_collision", lambda *a, **k:
                        {"platform": "bilibili", "bvid": "BVx", "title": "t", "author": "a", "sim": 0.80})
    monkeypatch.setattr(__import__("pipeline.downloader", fromlist=["x"]), "_frame_luminance", lambda p: 100)
    monkeypatch.setattr(__import__("pipeline.downloader", fromlist=["x"]), "_cover_width", lambda p: 1280)
    monkeypatch.setattr(_mp, "enabled_platforms", lambda cfg: ["kuaishou"])
    ran = []
    def fake_pub_all(item, cfg, allow=None, on_result=None):
        ran.append(sorted(allow or []))
        rs = [{"platform": p, "ok": True, "msg": "mock", "name": p} for p in sorted(allow or [])]
        for r in rs:
            if on_result:
                on_result(r)
        return rs
    monkeypatch.setattr(_mp, "publish_all", fake_pub_all)
    i = _ins(db, platform="youtube")
    db.update(i, status="ready", title="标题x", file_path=str(v), cover_path=str(cover),
              pub_platforms='["bilibili","kuaishou"]')
    uploader.publish(i, webapp.cfg, db, dry_run=False)
    assert ran == [["kuaishou"]], f"快手腿应照常投递, 实际 {ran}"   # bilibili腿被摘出, 快手独投
    ep = json.loads(db.get(i)["extra_pub"] or "{}")
    assert ep.get("bilibili", {}).get("collision") is True, "B站腿应落账撞稿拦截"
    assert "撞稿" in (ep.get("bilibili", {}).get("msg") or "")


def test_collision_hit_all_legs_raises_mid_sim(app_client, monkeypatch, tmp_path):
    """唯一目标腿被撞(中相似) → 无腿可投, 拦截报错但不autoskip删文件。"""
    c, db = app_client
    import web.app as webapp
    from pipeline import precheck, uploader
    from pipeline import multipub as _mp
    v = tmp_path / "video.mp4"; v.write_bytes(b"x")
    cover = tmp_path / "video.jpg"; cover.write_bytes(b"x")
    monkeypatch.setattr(precheck, "check_collision", lambda *a, **k:
                        {"platform": "kuaishou", "bvid": "BVx", "title": "t", "author": "a", "sim": 0.80})
    monkeypatch.setattr(__import__("pipeline.downloader", fromlist=["x"]), "_frame_luminance", lambda p: 100)
    monkeypatch.setattr(__import__("pipeline.downloader", fromlist=["x"]), "_cover_width", lambda p: 1280)
    monkeypatch.setattr(_mp, "enabled_platforms", lambda cfg: ["kuaishou"])
    i = _ins(db, platform="youtube")
    db.update(i, status="ready", title="标题y", file_path=str(v), cover_path=str(cover),
              pub_platforms='["kuaishou"]')
    try:
        uploader.publish(i, webapp.cfg, db, dry_run=True)
        raise AssertionError("全部目标腿撞稿应抛错")
    except uploader.PublishError as e:
        assert "强制发" in str(e)
    assert db.get(i)["status"] == "ready"          # 中相似不autoskip
    assert v.exists()                              # 文件不删


def test_collision_hit_not_in_targets_ignored(app_client, monkeypatch, tmp_path):
    """命中平台不在本次投递目标(如未勾选) → 完全忽略, 不拦任何腿。"""
    c, db = app_client
    import web.app as webapp
    from pipeline import precheck, uploader
    from pipeline import multipub as _mp
    v = tmp_path / "video.mp4"; v.write_bytes(b"x")
    cover = tmp_path / "video.jpg"; cover.write_bytes(b"x")
    monkeypatch.setattr(precheck, "check_collision", lambda *a, **k:
                        {"platform": "youtube", "bvid": "yv", "title": "t", "author": "a", "sim": 0.95})
    monkeypatch.setattr(__import__("pipeline.downloader", fromlist=["x"]), "_frame_luminance", lambda p: 100)
    monkeypatch.setattr(__import__("pipeline.downloader", fromlist=["x"]), "_cover_width", lambda p: 1280)
    monkeypatch.setattr(_mp, "enabled_platforms", lambda cfg: ["kuaishou"])
    i = _ins(db, platform="youtube")
    db.update(i, status="ready", title="标题z", file_path=str(v), cover_path=str(cover),
              pub_platforms='["kuaishou"]')
    r = uploader.publish(i, webapp.cfg, db, dry_run=True)
    assert "DRY" in r                              # 照常进投递流程不拦截
    assert db.get(i)["status"] == "ready"


def test_settings_domain_validation_ranges(app_client, monkeypatch):
    """配置治理: UI/API 写入要有语义边界, 防止误输造成静默停摆/资源失控。"""
    c, _ = app_client
    import web.app as webapp
    monkeypatch.setattr(webapp.C, "update_overrides", lambda f: None)
    # 格式与枚举
    assert c.put("/api/settings", json={"settings": {"publish_slots": ["25:00"]}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"publish_slots": ["12:00", "12:00"]}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"idle_window": "7pm-9pm"}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"submit_api": "web2"}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"sponsorblock_cats": ["ads"]}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"sau_headed_platforms": ["Bad Platform!"]}}).status_code == 400
    # 数值范围: 0/负数在部分键是合法语义, 其余必须限制在系统可承载范围
    assert c.put("/api/settings", json={"settings": {"poll_limit": 0}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"auto_poll_interval_min": 5}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"precheck_threshold": 0.2}}).status_code == 400
    assert c.put("/api/settings", json={"dub": {"speed": 3}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"sau_upload_min_mb_s": 0.1}}).status_code == 400
    assert c.put("/api/settings", json={"settings": {"sau_upload_timeout_cap_s": 60}}).status_code == 400
    # dub.pitch 允许负值(低沉音调), 不能被通用"整数不能为负"误拦
    old_pitch = (webapp.cfg.get("dub") or {}).get("pitch")
    try:
        assert c.put("/api/settings", json={"dub": {"pitch": -8}}).status_code == 200
        assert webapp.cfg["dub"]["pitch"] == -8
    finally:
        webapp.cfg.setdefault("dub", {})["pitch"] = old_pitch
    assert c.put("/api/settings", json={"dub": {"pitch": -60}}).status_code == 400
    # 高级 whisper 设备值不被 UI 常用选项误杀
    old_dev = (webapp.cfg.get("subtitles") or {}).get("whisper_device")
    try:
        assert c.put("/api/settings", json={"subtitles": {"whisper_device": "cuda"}}).status_code == 200
    finally:
        webapp.cfg.setdefault("subtitles", {})["whisper_device"] = old_dev


def test_settings_put_is_atomic_and_cross_field_validated(app_client, monkeypatch):
    """批量 PUT 先整体校验再热提交: 不能前面键已进内存、后面键 400 后留下半截配置。"""
    c, _ = app_client
    import web.app as webapp
    monkeypatch.setattr(webapp.C, "update_overrides", lambda f: None)
    st = webapp.cfg.setdefault("settings", {})
    old_limit = st.get("poll_limit")
    try:
        st["poll_limit"] = 6
        r = c.put("/api/settings", json={"settings": {"poll_limit": 20, "publish_slots": ["bad"]}})
        assert r.status_code == 400
        assert webapp.cfg["settings"]["poll_limit"] == 6
        # 撞稿阈值组合: 单值都在范围内, 但 autoskip 低于 threshold 没意义
        assert c.put("/api/settings", json={"settings": {
            "precheck_threshold": 0.90, "precheck_autoskip": 0.80}}).status_code == 400
        # 三项权重同时为 0 会让所有候选同分, 批量校验拦截
        assert c.put("/api/settings", json={"settings": {
            "select_w_popularity": 0, "select_w_duration": 0, "select_w_audience": 0}}).status_code == 400
    finally:
        st["poll_limit"] = old_limit

def test_publish_all_mission_reward_priority(app_client, monkeypatch):
    """有奖活动高置信候选在质量分接近时优先发布; 只抬顺序, 不改版权/不决定是否参加。"""
    c, db = app_client
    import web.app as webapp
    from pipeline import downloader, missions, uploader
    normal = _ins(db, line="valorant", view_count=100000, duration=600,
                  title="【瓦罗兰特高光】残局一穿五", tags='["无畏契约"]')
    activity = _ins(db, line="lol", view_count=100000, duration=600,
                    title="【LOL高光】英雄联盟世界赛五杀", tags='["英雄联盟"]')
    db.update(normal, title="【瓦罗兰特高光】残局一穿五", tags='["无畏契约"]')
    db.update(activity, title="【LOL高光】英雄联盟世界赛五杀", tags='["英雄联盟"]')
    for i in (normal, activity):
        db.update(i, status="ready")
    order = []
    monkeypatch.setattr(uploader, "publish",
                        lambda iid, cfg, db, **kw: order.append(iid) or "")
    monkeypatch.setattr(webapp.db, "published_today", lambda: 0)
    monkeypatch.setattr(missions, "fetch_missions", lambda cfg, force=False: [
        {"mission_id": 4075584, "name": "2026英雄联盟年终盘点", "tag": "2026英雄联盟年终盘点",
         "desc": "投稿即可参与瓜分万元激励", "activity_text": "有奖活动"}])
    scores = {normal: 0.90, activity: 0.80}
    monkeypatch.setattr(downloader, "select_score",
                        lambda it, cfg=None: scores.get(it.get("id"), 0.5))
    st = dict(webapp.cfg.get("settings") or {})
    st.update({"daily_upload_limit": 99, "default_copyright": 1,
               "publish_mission_boost": 0.15, "focus_lines": [], "focus_mode": "priority"})
    monkeypatch.setitem(webapp.cfg, "settings", st)
    monkeypatch.setitem(webapp.cfg, "missions",
                        {"enabled": True, "match": {"lol": ["英雄联盟", "LOL", "电竞", "赛事"]}})
    webapp._publish_all_job(schedule=False)
    assert order and order[0] == activity, f"活动候选应优先, 实际顺序 {order}"


def test_regen_generates_and_persists_platform_meta(app_client, monkeypatch):
    """重生成通用文案时同步产出分平台版本; 前端仍可按平台手动覆盖。"""
    c, db = app_client
    import web.app as webapp
    from pipeline import metagen
    iid = _ins(db, platform="youtube", line="cs2", orig_title="Best AWP plays")
    db.update(iid, status="ready", platform_meta=json.dumps({
        "douyin": {"title": "旧标题", "desc": "旧简介", "tags": ["旧"], "cover": "auto", "dtime": 123},
        "kuaishou": {"title": "人工快手", "desc": "人工简介", "tags": ["人工"]},
    }, ensure_ascii=False))

    def fake_gen(cfg, system, user, schema=None, timeout=None, **kw):
        if system == metagen.SYSTEM_PLATFORM_META:
            return {"douyin": {"title": "这一枪真的离谱", "desc": "残局还能这么打？",
                               "tags": ["CS2", "残局"]}}
        return {"title": "【CS2高光】年度AWP名场面", "desc": "通用简介", "tags": ["CS2"]}

    monkeypatch.setattr(metagen.llm, "is_enabled", lambda cfg: True)
    monkeypatch.setattr(metagen.llm, "gen_json", fake_gen)
    st = dict(webapp.cfg.get("settings") or {})
    st["platform_meta_auto"] = True
    monkeypatch.setitem(webapp.cfg, "settings", st)
    ep = dict(webapp.cfg.get("extra_platforms") or {})
    ep["douyin"] = {**(ep.get("douyin") or {}), "enabled": True}
    monkeypatch.setitem(webapp.cfg, "extra_platforms", ep)
    r = c.post(f"/api/items/{iid}/regen")
    assert r.status_code == 200, r.text
    assert r.json()["platform_meta"]["douyin"]["title"] == "这一枪真的离谱"
    saved = json.loads(db.get(iid)["platform_meta"])
    assert saved["douyin"]["tags"][:2] == ["CS2", "残局"]
    assert saved["douyin"]["cover"] == "auto" and saved["douyin"]["dtime"] == 123
    assert saved["kuaishou"]["title"] == "人工快手", "LLM未返回的平台版本不能被重生成清掉"


def test_mission_opportunities_radar(app_client, monkeypatch):
    """活动雷达: 只暴露具体项目词相关的有奖活动, 泛词不把瓦稿吸进CS活动。"""
    c, db = app_client
    import web.app as webapp
    from pipeline import missions
    cs = _ins(db, line="cs2", orig_title="CS2 AWP clutch")
    val = _ins(db, line="valorant", orig_title="Valorant clutch")
    db.update(cs, status="ready", title="【CS2高光】AWP残局", copyright=1, tags='["CS2"]')
    db.update(val, status="ready", title="【瓦罗兰特高光】残局", copyright=1, tags='["无畏契约"]')
    monkeypatch.setattr(missions, "fetch_missions", lambda cfg, force=False: [
        {"mission_id": 4073093, "name": "PGL新加坡Major", "desc": "10万奖金开启CS赛事狂欢！",
         "activity_text": "有奖活动"},
        {"mission_id": 4075584, "name": "2026英雄联盟年终盘点", "desc": "投稿即可参与瓜分万元激励",
         "activity_text": "有奖活动"}])
    st = dict(webapp.cfg.get("settings") or {})
    st.update({"focus_lines": ["cs2", "valorant", "lol"], "default_copyright": 1})
    monkeypatch.setitem(webapp.cfg, "settings", st)
    monkeypatch.setitem(webapp.cfg, "missions", {"enabled": True, "match": {
        "cs2": ["CS2", "CS", "电竞", "赛事"], "valorant": ["无畏契约", "VALORANT", "电竞", "赛事"],
        "lol": ["英雄联盟", "LOL", "电竞", "赛事"]}})
    real = _ins(db, line="cs2", orig_title="real")
    fake = _ins(db, line="cs2", orig_title="fake")
    db.update(real, status="published", mission_id=4073093, bvid="BV1real00000", published_at=1)
    db.update(fake, status="published", mission_id=4073093, bvid="", published_at=1,
              extra_pub='{"douyin":{"ok":true}}')
    r = c.get("/api/missions/opportunities")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["mission_published"] == 1, "B站腿未成功的人工mission_id不能计入已参与活动"
    by_id = {a["mission_id"]: a for a in d["activities"]}
    assert 4073093 in by_id and 4075584 in by_id
    assert [x["id"] for x in by_id[4073093]["ready"]] == [cs]
    assert all(m["item_id"] != val for m in d["matches"]), "瓦稿不应被CS活动泛词误配"
    db.update(cs, pub_platforms='["douyin"]')
    d2 = c.get("/api/missions/opportunities").json()
    assert all(m["item_id"] != cs for m in d2["matches"]), "发布目标排除B站时不能算B站活动候选"


def test_platform_meta_backfill_preserves_manual_variants(app_client, monkeypatch):
    """库存补齐只写缺失平台; 已有分平台文案视作人工资产, 不被批量任务覆盖。"""
    c, db = app_client
    import web.app as webapp
    from pipeline import metagen
    iid = _ins(db, platform="youtube", line="cs2", orig_title="Best AWP plays")
    manual = {"douyin": {"title": "人工标题", "desc": "人工简介", "tags": ["人工"]}}
    db.update(iid, status="ready", title="【CS2高光】年度AWP名场面", description="通用简介",
              tags='["CS2"]', platform_meta=json.dumps(manual, ensure_ascii=False))
    monkeypatch.setattr(metagen.llm, "is_enabled", lambda cfg: True)
    monkeypatch.setattr(metagen.llm, "gen_json", lambda cfg, system, user, schema=None, timeout=None, **kw: {
        "kuaishou": {"title": "快手标题", "desc": "快手简介", "tags": ["CS2"]},
        "douyin": {"title": "不应覆盖", "desc": "不应覆盖", "tags": ["错"]},
    })
    ep = dict(webapp.cfg.get("extra_platforms") or {})
    ep["douyin"] = {**(ep.get("douyin") or {}), "enabled": True}
    ep["kuaishou"] = {**(ep.get("kuaishou") or {}), "enabled": True}
    monkeypatch.setitem(webapp.cfg, "extra_platforms", ep)
    out = webapp._platform_meta_backfill_job()
    assert out["updated"] == 1 and out["failed"] == 0
    saved = json.loads(db.get(iid)["platform_meta"])
    assert saved["kuaishou"]["title"] == "快手标题"
    assert saved["douyin"]["title"] == "人工标题"


def test_missions_match_settings_validation(app_client, monkeypatch):
    """活动词表必须保持数组结构; 字符串会按字符遍历造成全命中, 后端要在边界拦下。"""
    c, db = app_client
    import copy
    import web.app as webapp
    monkeypatch.setitem(webapp.cfg, "missions", copy.deepcopy(webapp.cfg.get("missions") or {}))
    bad = c.put("/api/settings", json={"missions": {"match": {"cs2": "CS2,Major"}}})
    assert bad.status_code == 400
    good = c.put("/api/settings", json={"missions": {"llm": False, "match": {"cs2": ["CS2", "Major", 4073093]}}})
    assert good.status_code == 200, good.text
    out = c.get("/api/settings").json()
    assert out["missions"]["llm"] is False
    assert out["missions"]["match"]["cs2"] == ["CS2", "Major", "4073093"]


def test_series_regen_never_generates_platform_meta(app_client, monkeypatch):
    """片库分集标题固定「剧名 SxxEyy」; 复位标题不能让分平台 LLM 改写绕过这个契约。"""
    c, db = app_client
    import web.app as webapp
    from pipeline import metagen
    iid = _ins(db, platform="local", line="tv", orig_title="episode file")
    db.update(iid, status="ready", series_id=3, season=1, episode=2)
    called = []
    monkeypatch.setattr(metagen, "maybe_gen_platform_meta",
                        lambda *a, **kw: called.append(1) or {"douyin": {"title": "不应生成"}})
    st = dict(webapp.cfg.get("settings") or {})
    st["platform_meta_auto"] = True
    monkeypatch.setitem(webapp.cfg, "settings", st)
    r = c.post(f"/api/items/{iid}/regen")
    assert r.status_code == 200, r.text
    assert not called and not (db.get(iid).get("platform_meta") or "")


def test_publish_all_mission_priority_does_not_jump_focus_partition(app_client, monkeypatch):
    """活动优先不能破坏聚焦线经营语义: 非聚焦活动稿只在非聚焦分区内置顶。"""
    c, db = app_client
    import web.app as webapp
    from pipeline import downloader, missions, uploader
    focus_item = _ins(db, line="lol", view_count=100000, duration=600,
                      title="【LOL高光】普通高光", tags='["英雄联盟"]')
    activity = _ins(db, line="food", view_count=100000, duration=600,
                    title="【美食】英雄联盟主题甜点", tags='["美食"]')
    for i in (focus_item, activity):
        db.update(i, status="ready")
    order = []
    monkeypatch.setattr(uploader, "publish", lambda iid, cfg, db, **kw: order.append(iid) or "")
    monkeypatch.setattr(webapp.db, "published_today", lambda: 0)
    monkeypatch.setattr(missions, "fetch_missions", lambda cfg, force=False: [
        {"mission_id": 1, "name": "美食创作激励", "tag": "美食", "desc": "瓜分万元激励", "activity_text": "有奖活动"}])
    scores = {focus_item: 0.9, activity: 0.8}
    monkeypatch.setattr(downloader, "select_score", lambda it, cfg=None: scores.get(it.get("id"), 0.5))
    st = dict(webapp.cfg.get("settings") or {})
    st.update({"daily_upload_limit": 99, "default_copyright": 1, "publish_mission_boost": 0.15,
               "focus_lines": ["lol"], "focus_mode": "priority"})
    monkeypatch.setitem(webapp.cfg, "settings", st)
    monkeypatch.setitem(webapp.cfg, "missions", {"enabled": True, "match": {"food": ["美食"]}})
    webapp._publish_all_job(schedule=False)
    assert order[:2] == [focus_item, activity], order
