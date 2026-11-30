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
        "extra_platforms": {"douyin": {"cover": "auto", "offset_min": 30,
                                       "headed": True, "declaration": "AI生成"}}})
    assert r.status_code == 200
    ep = webapp.cfg.get("extra_platforms", {}).get("douyin", {})
    assert ep["cover"] == "auto" and ep["offset_min"] == 30
    assert ep["headed"] is True and ep["declaration"] == "AI生成"
    # 非法值应被 400 拦住
    assert c.put("/api/settings", json={
        "extra_platforms": {"douyin": {"cover": "bogus"}}}).status_code == 400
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
