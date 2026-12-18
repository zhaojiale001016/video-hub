"""collections 智能归集: 分类器规则/B站API适配/发布接线。"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
from pipeline import collections


@pytest.fixture()
def app_client(tmp_path, monkeypatch):
    """与 test_integration 同款隔离 db; 这里只用 db 不用 client。"""
    from pipeline.db import DB
    import web.app as webapp
    tmpdb = DB(str(tmp_path / "t.db"))
    monkeypatch.setattr(webapp, "db", tmpdb)
    from pipeline import config as C
    monkeypatch.setattr(C, "OVERRIDES", tmp_path / "ov.json")
    monkeypatch.setattr(C, "DEFAULT_CONFIG", tmp_path / "src.yaml")
    (tmp_path / "src.yaml").write_text("sources: []\n", encoding="utf-8")
    from fastapi.testclient import TestClient
    return TestClient(webapp.app), tmpdb


def _cfg(rules=None, sources=None, line_fb=True):
    return {"settings": {"line_icons": {"lol": ["🐉", "英雄联盟"], "cs2": ["💣", "CS2"]}},
            "sources": sources or [],
            "collections": {"enabled": True, "line_fallback": line_fb,
                            "rules": rules or []}}


RULES = {
    "游戏动画剧场": {"keywords": ["terminalmontage", "animation"]},
    "LOL电竞高光": {"keywords": ["lol", "英雄联盟"], "exclude": ["动画", "真人剧", "animation"]},
    "CS2高光时刻": {"keywords": ["cs2"], "exclude": ["动画", "animation"]},
}


def test_rule_hit_beats_line_fallback():
    cfg = _cfg(RULES)
    it = {"title": "【LOL高光】五杀", "tags": '["英雄联盟"]', "line": "lol"}
    assert collections.classify(it, cfg) == "LOL电竞高光"


def test_exclude_keeps_drama_out_of_esports_collection():
    cfg = _cfg(RULES)
    it = {"title": "【游戏动画剧场】LOL同人动画", "tags": '["LOL","动画"]',
          "line": "gdrama", "orig_title": "lol animation parody"}
    assert collections.classify(it, cfg) == "游戏动画剧场"


def test_bracket_prefix_when_no_rule():
    cfg = _cfg(RULES)
    it = {"title": "【英超全进球】第12轮", "tags": "[]", "line": "football"}
    assert collections.classify(it, cfg) == "英超全进球"


def test_generic_bracket_falls_to_line():
    cfg = _cfg(RULES)
    it = {"title": "【高光】一些内容", "tags": "[]", "line": "cs2"}
    assert collections.classify(it, cfg) == "CS2"


def test_source_override_wins():
    cfg = _cfg(RULES, sources=[{"name": "vldl", "collection": "NPC真人剧"}])
    it = {"title": "随便", "source_name": "vldl", "line": "gdrama", "tags": "[]"}
    assert collections.classify(it, cfg) == "NPC真人剧"


def test_no_fallback_returns_empty():
    cfg = _cfg([], line_fb=False)
    it = {"title": "没有前缀的标题", "tags": "[]", "line": "lol"}
    assert collections.classify(it, cfg) == ""


def test_name_length_capped():
    cfg = _cfg(RULES)
    it = {"title": "【" + "长" * 40 + "】x", "tags": "[]", "line": "lol"}
    assert len(collections.classify(it, cfg)) <= 30


# ---------- B站 API 适配(全 mock httpx) ----------

class FakeResp:
    def __init__(self, data):
        self._d = data
        self.status_code = 200
        self.text = json.dumps(data)
    def json(self):
        return self._d


def _fake_auth(monkeypatch):
    monkeypatch.setattr(collections, "_bili_auth",
                        lambda cfg: ({"SESSDATA": "x", "bili_jct": "y"}, "y"))
    collections.invalidate_cache()


def test_bili_assign_creates_then_adds(monkeypatch, tmp_path):
    _fake_auth(monkeypatch)
    calls = []

    def fake_req(method, url, **kw):
        calls.append((method, url))
        if "seasons?pn" in url:
            return FakeResp({"code": 0, "data": {"seasons": [], "total": 0}})
        if "cover/up" in url:
            return FakeResp({"code": 0, "data": {"url": "https://archive.biliimg.com/bfs/x.jpg"}})
        if "season/add" in url:
            return FakeResp({"code": 0, "data": 111})
        if "web-interface/view" in url:
            return FakeResp({"code": 0, "data": {"aid": 222, "cid": 333}})
        if "episodes/add" in url:
            return FakeResp({"code": 0, "data": {}})
        raise AssertionError("unexpected url " + url)

    import httpx
    monkeypatch.setattr(httpx, "request", lambda m, u, **kw: fake_req(m, u, **kw))
    cover = tmp_path / "cover.jpg"
    cover.write_bytes(b"\xff\xd8\xff")  # 假JPEG头就够, 不上真网
    # seasons 创建后重拉需要有 sections: 让第二次 list 返回带小节的合集
    state = {"listed": 0}
    real_fake = fake_req
    def fake_req2(method, url, **kw):
        if "seasons?pn" in url:
            state["listed"] += 1
            if state["listed"] > 1:
                return FakeResp({"code": 0, "data": {"total": 1, "seasons": [
                    {"season": {"id": 111, "title": "LOL电竞高光"},
                     "sections": {"sections": [{"id": 444, "title": "正片"}]}}]}})
        return real_fake(method, url, **kw)
    monkeypatch.setattr(httpx, "request", lambda m, u, **kw: fake_req2(m, u, **kw))
    it = {"id": 1, "title": "【LOL高光】x", "cover_path": str(cover)}
    monkeypatch.setattr(collections.time, "sleep", lambda s: None)
    r = collections.bili_assign(it, {}, "LOL电竞高光", "BV1xx000000")
    assert r["ok"] and r["season_id"] == 111
    urls = [u for _, u in calls]
    assert any("season/add" in u for u in urls), "没命中合集时必须创建"
    assert any("episodes/add" in u for u in urls)


def test_bili_assign_uses_existing_season(monkeypatch):
    _fake_auth(monkeypatch)
    def fake_req(method, url, **kw):
        if "seasons?pn" in url:
            return FakeResp({"code": 0, "data": {"total": 1, "seasons": [
                {"season": {"id": 99, "title": "CS2高光时刻"},
                 "sections": {"sections": [{"id": 55, "title": "正片"}]}}]}})
        if "web-interface/view" in url:
            return FakeResp({"code": 0, "data": {"aid": 1, "cid": 2}})
        if "episodes/add" in url:
            return FakeResp({"code": 0, "data": {}})
        raise AssertionError("不应创建合集: " + url)
    import httpx
    monkeypatch.setattr(httpx, "request", lambda m, u, **kw: fake_req(m, u, **kw))
    r = collections.bili_assign({"id": 1, "title": "t"}, {}, "CS2高光时刻", "BV1xx000000")
    assert r["ok"] and r["season_id"] == 99


def test_bili_assign_failure_is_soft(monkeypatch):
    _fake_auth(monkeypatch)
    import httpx
    monkeypatch.setattr(httpx, "request", lambda m, u, **kw: FakeResp(
        {"code": -1, "message": "风控"}))
    r = collections.bili_assign({"id": 1, "title": "t"}, {}, "X", "BV1xx000000")
    assert not r["ok"] and r["msg"], "失败必须带原因但不能抛异常"


# ---------- 发布接线 ----------

def test_publish_passes_collection_to_sau_and_records_bili(app_client, monkeypatch, tmp_path):
    import web.app as webapp
    from pipeline import uploader, multipub, collections as coll
    c, db = app_client
    vid = tmp_path / "v.mp4"
    vid.write_bytes(b"0" * 100)
    cover = tmp_path / "c.jpg"
    cover.write_bytes(b"\xff\xd8\xff")
    iid = db.insert_item({"source_name": "s", "line": "lol", "platform": "youtube",
                          "source_id": "x1", "orig_title": "lol plays"})
    db.update(iid, status="ready", title="【LOL高光】测试", tags='["LOL"]',
              file_path=str(vid), cover_path=str(cover))
    monkeypatch.setitem(webapp.cfg, "collections",
                        {"enabled": True, "line_fallback": True,
                         "rules": [{"name": "LOL电竞高光", "keywords": ["lol"]}]})
    monkeypatch.setattr(webapp, "cfg", {**webapp.cfg, "extra_platforms": {"douyin": {"enabled": True}}})
    seen = {}
    def fake_publish_all(item, cfg, allow=None, on_result=None):
        seen["collection"] = item.get("_collection")
        return [{"platform": "douyin", "ok": True, "name": "抖音"}]
    monkeypatch.setattr(multipub, "publish_all", fake_publish_all)
    monkeypatch.setattr(multipub, "enabled_platforms", lambda cfg: ["douyin"])
    monkeypatch.setattr(uploader, "build_upload_cmd", lambda *a, **kw: ["true"])
    # 勾选里不含 bilibili → 无B站腿, 不测 biliup 链
    db.update(iid, pub_platforms='["douyin"]')
    assign = {}
    monkeypatch.setattr(coll, "bili_assign", lambda item, cfg, name, bvid: assign.update(name=name) or {"ok": True, "name": name})
    bv = uploader.publish(iid, webapp.cfg, db)
    assert seen["collection"] == "LOL电竞高光", "sau 腿必须收到合集名"
    item = db.get(iid)
    assert item["status"] == "published"
    # 无 bvid 时不应调 B站挂载
    assert not assign


def test_bili_assign_invoked_when_bvid_present(app_client, monkeypatch, tmp_path):
    import web.app as webapp
    from pipeline import uploader, multipub, collections as coll
    c, db = app_client
    vid = tmp_path / "v.mp4"
    vid.write_bytes(b"0" * 100)
    cover = tmp_path / "c.jpg"
    cover.write_bytes(b"\xff\xd8\xff")
    iid = db.insert_item({"source_name": "s", "line": "lol", "platform": "youtube",
                          "source_id": "x2", "orig_title": "lol plays"})
    # 已有 bvid 的补投场景: 不再重投B站但应补挂合集
    db.update(iid, status="published", title="【LOL高光】测试", tags='["LOL"]',
              file_path=str(vid), cover_path=str(cover), bvid="BV1xx000000",
              pub_platforms='["douyin"]')
    monkeypatch.setitem(webapp.cfg, "collections",
                        {"enabled": True, "line_fallback": True,
                         "rules": [{"name": "LOL电竞高光", "keywords": ["lol"]}]})
    monkeypatch.setattr(multipub, "publish_all", lambda *a, **kw: [{"platform": "douyin", "ok": True, "name": "抖音"}])
    monkeypatch.setattr(multipub, "enabled_platforms", lambda cfg: ["douyin"])
    monkeypatch.setitem(webapp.cfg, "extra_platforms", {"douyin": {"enabled": True}})
    assign = {}
    monkeypatch.setattr(coll, "bili_assign",
                        lambda item, cfg, name, bvid: assign.update(name=name, bvid=bvid) or {"ok": True, "name": name, "season_id": 5})
    uploader.publish(iid, webapp.cfg, db)
    assert assign.get("bvid") == "BV1xx000000", "补投场景必须补挂B站合集"
    ep = json.loads(db.get(iid)["extra_pub"])
    assert ep["bilibili"]["collection"]["ok"] is True


def test_trunc_name_platform_limits():
    from pipeline import saucollections as sc
    assert sc.trunc_name("kuaishou", "英雄联盟电竞高光时刻") == "英雄联盟电竞高光时刻"  # 10字不截断
    assert len(sc.trunc_name("kuaishou", "x" * 30)) == 12
    assert len(sc.trunc_name("douyin", "x" * 30)) == 20
    assert sc.trunc_name("bilibili", "x" * 10) == "x" * 10


def test_collections_preview_endpoint(app_client, monkeypatch):
    c, db = app_client
    import web.app as webapp
    from pipeline import collections as coll
    monkeypatch.setitem(webapp.cfg, "collections",
                        {"enabled": True, "line_fallback": True,
                         "rules": [{"name": "LOL电竞高光", "keywords": ["lol"]}]})
    iid = db.insert_item({"source_name": "s", "line": "lol", "platform": "yt",
                          "source_id": "pv1", "orig_title": "t"})
    db.update(iid, status="ready", title="【LOL高光】x", tags='["LOL"]')
    monkeypatch.setattr(coll, "bili_list_seasons", lambda cfg: [{"id": 1, "title": "已有合集", "sections": []}])
    r = c.get("/api/collections/preview")
    assert r.status_code == 200, r.text
    d = r.json()
    assert "LOL电竞高光" in d["wanted"]
    assert d["bilibili"][0]["title"] == "已有合集"


def test_sync_job_handles_string_extra_pub(app_client, monkeypatch):
    """extra_pub 在 DB 是 JSON 字符串: kw_map 构造必须解析, 不能当 dict 直接 .get。"""
    c, db = app_client
    import web.app as webapp
    from pipeline import saucollections as scoll
    monkeypatch.setitem(webapp.cfg, "collections",
                        {"enabled": True, "line_fallback": True,
                         "rules": {"LOL电竞高光": {"keywords": ["lol"]}}})
    iid = db.insert_item({"source_name": "s", "line": "lol", "platform": "yt",
                          "source_id": "sp1", "orig_title": "t"})
    import json as _j, time as _t
    db.update(iid, status="published", title="【LOL高光】Canyon开团", tags='["LOL"]',
              published_at=int(_t.time()),
              extra_pub=_j.dumps({"douyin": {"ok": True}}, ensure_ascii=False),
              platform_meta=_j.dumps({"douyin": {"title": "Canyon这波开团炸了"}}, ensure_ascii=False))
    captured = {}

    def fake_sync(platform, names, cfg, headed=False, kw_map=None):
        captured[platform] = {"names": names, "kw_map": kw_map}
        return {"created": [], "existing": [], "failed": []}
    monkeypatch.setattr(scoll, "sync_platform", fake_sync)
    monkeypatch.setattr(webapp.multipub, "enabled_platforms", lambda cfg: ["douyin"])
    r = webapp._collections_sync_job()
    assert r["ok"]
    kws = (captured["douyin"]["kw_map"] or {}).get("LOL电竞高光") or []
    assert any("Canyon" in k for k in kws), kws
