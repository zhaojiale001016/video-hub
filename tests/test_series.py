"""私人片库: 剧集模型 / 仅自己可见 / 熟肉增强 / 按任务接模型 / 搜索中台 / 下载后端。"""
import json
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pipeline.db import DB  # noqa: E402
from pipeline import downloader, finder, llm, multipub, series, subtitle, uploader  # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    dl = tmp_path / "dl"; dl.mkdir()
    cfg = {"settings": {"download_dir": str(dl)}, "sources": [],
           "subtitles": {"enabled": False}, "llm": {"enabled": False}}
    monkeypatch.setattr(downloader, "build_covers", lambda *a, **k: {})
    return cfg, DB(str(tmp_path / "t.db"))


def _vid(tmp_path, name, fill=b"\x00"):
    p = tmp_path / name
    p.write_bytes(fill * 2048)
    return str(p)


# ---------- 集号解析 / 标题模板 ----------

@pytest.mark.parametrize("name,want", [
    ("Show.S01E03.1080p.WEB-DL.x264.mkv", (1, 3)),
    ("show s2 ep14.mp4", (2, 14)),
    ("Show 1x07 720p.mkv", (1, 7)),
    ("某剧 第2季 第5集.mp4", (2, 5)),
    ("某剧 第12集 1080p.mp4", (0, 12)),
    ("[Sub] Some Anime - 08 [1080p][HEVC].mkv", (0, 8)),
    ("EP05.mp4", (0, 5)),
    ("Movie.2024.2160p.BluRay.x265.mkv", (0, 0)),       # 年份/画质/编码不是集号
])
def test_parse_episode(name, want):
    assert series.parse_episode(name) == want


def test_episode_title():
    s = {"title": "黑镜", "kind": "tv"}
    assert series.episode_title(s, 1, 3) == "黑镜 S01E03"
    assert series.episode_title(s, 0, 12) == "黑镜 E12"
    assert series.episode_title({"title": "奥本海默", "kind": "movie"}, 0, 0) == "奥本海默"


# ---------- 数据层 ----------

def test_db_series_crud_and_counts(env):
    _, db = env
    sid = db.insert_series("黑镜", kind="tv", glossary="Lacie=蕾西", bogus="x")
    assert db.get_series(sid)["glossary"] == "Lacie=蕾西"
    iid = db.insert_item({"platform": "local", "source_id": "a", "line": "series"})
    db.update(iid, series_id=sid, season=1, episode=2, status="ready")
    row = db.list_series()[0]
    assert row["episodes"] == 1 and row["ready"] == 1
    assert [e["id"] for e in db.series_items(sid)] == [iid]
    db.update_series(sid, collection="我的合集", id=999)       # 非白名单列被丢弃
    assert db.get_series(sid)["collection"] == "我的合集"
    db.delete_series(sid)
    assert db.get_series(sid) is None and db.get(iid)["series_id"] == 0   # 分集保留


def test_series_not_counted_in_daily_quota(env):
    _, db = env
    a = db.insert_item({"platform": "local", "source_id": "a", "line": "series"})
    b = db.insert_item({"platform": "yt", "source_id": "b", "line": "x"})
    db.update(a, series_id=1)
    db.mark_published(a, "")
    assert db.published_today() == 0
    db.mark_published(b, "")
    assert db.published_today() == 1


# ---------- 收入分集 ----------

def test_add_file_sets_series_fields_and_sidecar_sub(env, tmp_path, monkeypatch):
    cfg, db = env
    monkeypatch.setattr(downloader, "trim_leading_black",
                        lambda p: (_ for _ in ()).throw(AssertionError("片库分集不能剪片头")))
    sid = db.insert_series("黑镜")
    v = _vid(tmp_path, "Black.Mirror.S03E01.1080p.mkv")
    (tmp_path / "Black.Mirror.S03E01.1080p.en.srt").write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nhello\n", encoding="utf-8")
    (tmp_path / "Black.Mirror.S03E01.1080p.zh-Hans.srt").write_text(
        "1\n00:00:01,000 --> 00:00:02,000\n你好\n", encoding="utf-8")
    r = series.add_file(db, cfg, sid, v)
    assert r["ok"] and (r["season"], r["episode"]) == (3, 1) and r["subtitle"]
    it = db.get(r["id"])
    assert it["platform"] == "local" and it["line"] == "series" and it["series_id"] == sid
    assert it["visibility"] == "private" and it["title"] == "黑镜 S03E01" and it["dub_policy"] == "off"
    assert "你好" in Path(it["subtitle_path"]).read_text(encoding="utf-8")     # 中文外挂优先
    # 标题不经 LLM 改写
    assert series.meta(it, db)["title"] == "黑镜 S03E01"
    with pytest.raises(ValueError, match="不存在"):
        series.add_file(db, cfg, 999, v)


def test_scan_dir_imports_season(env, tmp_path):
    cfg, db = env
    sid = db.insert_series("某剧")
    d = tmp_path / "season"; d.mkdir()
    for n in (1, 2):
        (d / f"某剧.E0{n}.mp4").write_bytes(bytes([n]) * 2048)
    (d / "readme.txt").write_text("x")
    res = series.scan_dir(db, cfg, sid, str(d))
    assert [r["episode"] for r in res] == [1, 2] and all(r["ok"] for r in res)
    assert [e["title"] for e in db.series_items(sid)] == ["某剧 E01", "某剧 E02"]


def test_process_uses_series_meta_not_llm(env, tmp_path, monkeypatch):
    cfg, db = env
    sid = db.insert_series("某剧")
    r = series.add_file(db, cfg, sid, _vid(tmp_path, "某剧.E03.mp4"))
    from pipeline import assets, dubbing
    monkeypatch.setattr(assets, "refresh_item_asset", lambda *a, **k: {})
    monkeypatch.setattr(dubbing, "maybe_dub", lambda *a, **k: {})
    def no_llm(*a, **k):
        raise AssertionError("片库分集不该走 LLM 生成标题")
    downloader.process_new_items(cfg, db, metagen=no_llm, item_ids=[r["id"]], ignore_cap=True)
    it = db.get(r["id"])
    assert it["status"] == "ready" and it["title"] == "某剧 E03"


# ---------- 仅自己可见 ----------

def _sau_cmd(platform, item):
    cap = {}
    def fake_run(cmd, cwd=None, env=None, timeout=None):
        cap["cmd"] = cmd
        return (0, "ok\n", False)
    with patch.object(multipub, "_run_sau", fake_run):
        res = multipub.publish_to(platform, item, {"settings": {}})
    return cap.get("cmd"), res


def _pitem(**kw):
    return {"id": 1, "file_path": "/tmp/v.mp4", "title": "t", "tags": "[]", "dtime": 0, **kw}


def test_private_youtube_passes_visibility_and_playlist():
    cmd, res = _sau_cmd("youtube", _pitem(series_id=3, _collection="黑镜"))
    assert res["ok"] and cmd[cmd.index("--visibility") + 1] == "private"
    assert cmd[cmd.index("--playlist") + 1] == "黑镜"
    cmd, _ = _sau_cmd("youtube", _pitem())
    assert "--visibility" not in cmd and "--playlist" not in cmd


def test_private_refused_on_unsupported_platform():
    """上传器没有私密开关的平台: 直接拒投, 绝不启动上传(否则=公开发出)。"""
    for p in ("douyin", "kuaishou", "tencent", "xiaohongshu"):
        cmd, res = _sau_cmd(p, _pitem(visibility="private"))
        assert cmd is None and not res["ok"] and "仅自己可见" in res["msg"]
    assert multipub.is_private({"series_id": 5, "visibility": ""})      # 片库分集恒私密
    assert not multipub.is_private({"visibility": ""})
    assert set(multipub.PRIVATE_OK) <= set(multipub.SAU_PLATFORMS)


def test_bili_private_flag_or_refuse(monkeypatch):
    cfg = {"settings": {"biliup_bin": "bin/biliup"}}
    it = {"id": 1, "file_path": "/v.mp4", "title": "t", "tags": "[]", "series_id": 2, "mission_id": 9, "copyright": 1}
    monkeypatch.setattr(uploader, "_BILI_HELP", {uploader._bin(cfg): "  --is-only-self <N>  仅自己可见"})
    cmd = uploader.build_upload_cmd(it, cfg)
    assert cmd[cmd.index("--is-only-self") + 1] == "1" and "--mission-id" not in cmd
    # 老版 biliup 没有该参数: 拒投, 不走不可靠的 extra-fields
    monkeypatch.setattr(uploader, "_BILI_HELP", {uploader._bin(cfg): "--extra-fields"})
    with pytest.raises(uploader.PublishError, match="is-only-self"):
        uploader.build_upload_cmd(it, cfg)
    assert "--is-only-self" not in uploader.build_upload_cmd({**it, "series_id": 0}, cfg)


def test_bili_private_readback(monkeypatch, env):
    """投稿后回读 is_only_self; 私密稿不走公共 API 存活复核(对它恒 -404 会误判下架)。"""
    cfg, db = env
    class P:
        def __init__(self, out): self.stdout = out
    monkeypatch.setattr(uploader.subprocess, "run", lambda *a, **k: P('{\n "is_only_self": 1,\n "title": "x"}'))
    assert uploader._bili_verify_private(cfg, "BV1xx") is True
    monkeypatch.setattr(uploader.subprocess, "run", lambda *a, **k: P('"is_only_self": 0'))
    assert uploader._bili_verify_private(cfg, "BV1xx") is False
    monkeypatch.setattr(uploader.subprocess, "run", lambda *a, **k: P("error: unknown command"))
    assert uploader._bili_verify_private(cfg, "BV1xx") is None
    iid = db.insert_item({"platform": "local", "source_id": "a", "line": "series"})
    db.update(iid, series_id=1, status="published", bvid="BV1xx")
    import httpx
    monkeypatch.setattr(httpx, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("私密稿不该查公共 API")))
    assert uploader.verify_published(cfg, db, max_age=0) == []
    assert db.get(iid)["verified_at"] > 0 and not db.get(iid)["fail_reason"]


def test_series_publish_skips_same_title_and_quota_keeps_files(env, tmp_path, monkeypatch):
    """整季标题天生高度相似: 不做同名自查; 不占日限额; delete_after_publish 开着也保留文件。"""
    cfg, db = env
    cfg["settings"].update(daily_upload_limit=0, delete_after_publish=True)
    cfg["extra_platforms"] = {"youtube": {"enabled": True}}
    sid = db.insert_series("某剧", collection="某剧合集")
    ids = [series.add_file(db, cfg, sid, _vid(tmp_path, f"某剧.E0{n}.mp4", bytes([n])))["id"] for n in (1, 2)]
    for i in ids:
        db.update(i, status="ready", cover_path=str(tmp_path / "c.jpg"), pub_platforms='["youtube","douyin"]')
    (tmp_path / "c.jpg").write_bytes(b"x")
    monkeypatch.setattr(downloader, "_frame_luminance", lambda p: 100)
    monkeypatch.setattr(downloader, "_cover_width", lambda p: 1280)
    monkeypatch.setattr(multipub, "logged_in", lambda c, p: True)
    seen = []
    def fake_run(cmd, cwd=None, env=None, timeout=None):
        seen.append(cmd)
        return (0, "ok\n", False)
    monkeypatch.setattr(multipub, "_run_sau", fake_run)
    for i in ids:
        uploader.publish(i, cfg, db)
    assert len(seen) == 2 and all("private" in c and "某剧合集" in c for c in seen)
    for i in ids:
        it = db.get(i)
        assert it["status"] == "published" and Path(it["file_path"]).exists()
        assert json.loads(it["extra_pub"])["youtube"]["ok"] is True


# ---------- 熟肉增强 / 按任务接模型 ----------

def test_llm_for_task_profile_and_inline_key(monkeypatch):
    cfg = {"llm": {"backend": "kscc", "model": "sn",
                   "profiles": {"translate": {"backend": "api", "model": "m2", "api_key": "sk-1", "base_url": ""}}}}
    t = llm.for_task(cfg, "translate")
    assert t["llm"]["backend"] == "api" and t["llm"]["model"] == "m2"
    assert t["llm"].get("base_url") is None            # 空字段不盖全局
    assert llm.is_enabled(t)                            # 直接填的 key 生效, 不依赖环境变量
    assert llm.for_task(cfg, "search") is cfg and cfg["llm"]["backend"] == "kscc"


def test_translate_context_glossary_and_prev(tmp_path, monkeypatch):
    src = tmp_path / "a.srt"
    src.write_text("".join(f"{i}\n00:00:0{i},000 --> 00:00:0{i},500\nline{i}\n\n" for i in range(1, 4)),
                   encoding="utf-8")
    systems = []
    def fake(cfg, system, user, schema=None, timeout=None):
        systems.append(system)
        return {"lines": ["译" + x for x in json.loads(user)["lines"]]}
    monkeypatch.setattr(subtitle.llm, "gen_json", fake)
    assert subtitle._translate_srt(str(src), str(tmp_path / "zh.srt"), {},
                                   ctx={"title": "黑镜", "glossary": "Lacie=蕾西"})
    assert "Lacie=蕾西" in systems[0] and "《黑镜》" in systems[0]
    assert "译line1" in (tmp_path / "zh.srt").read_text(encoding="utf-8")
    systems.clear()
    assert subtitle._translate_srt(str(src), str(tmp_path / "zh2.srt"), {})
    assert systems[0] == subtitle._TRANS_SYSTEM          # 非片库条目提示词不变
    assert subtitle._trans_ctx({"series_id": 0}) is None
    assert subtitle._trans_ctx({"series_id": 2, "_glossary": "g", "_series_title": "T"}) == {"title": "T", "glossary": "g"}
    gloss_cfg = {"llm": {"line_glossaries": {"cs2": "clutch=残局; AWP=狙击枪"}}}
    assert subtitle._trans_ctx({"series_id": 0, "line": "cs2"}, gloss_cfg) == {"glossary": "clutch=残局; AWP=狙击枪"}


def test_embedded_subtitle_preferred_over_transcribe(tmp_path, monkeypatch):
    v = tmp_path / "video.mkv"; v.write_bytes(b"x")
    emb = tmp_path / "video.emb.srt"
    emb.write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n", encoding="utf-8")
    monkeypatch.setattr(subtitle, "extract_embedded", lambda p: str(emb))
    monkeypatch.setattr(subtitle, "_reuse_or_transcribe",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("有内嵌字幕不该转写")))
    out = subtitle.ensure_zh_subtitle(
        {"id": 1, "platform": "local", "file_path": str(v), "sub_policy": "always"},
        {"subtitles": {"enabled": True, "burn": False}})
    # 现成中文字幕统一归一成简体标准 srt(video.zh.srt), 不再原样引用
    zh = tmp_path / "video.zh.srt"
    assert out["subtitle_path"] == str(zh)
    assert "你好" in zh.read_text(encoding="utf-8")


def test_traditional_chinese_subtitle_normalized_to_simplified(tmp_path):
    """油管 zh-TW 轨是繁体: _is_zh 判"是中文"通过, 但烧录必须归一成简体。"""
    v = tmp_path / "video.mkv"; v.write_bytes(b"x")
    emb = tmp_path / "video.emb.srt"
    emb.write_text("1\n00:00:01,000 --> 00:00:02,000\n世界大賽讓所有人念念不忘\n", encoding="utf-8")
    out = subtitle._adopt_zh(str(emb), str(tmp_path / "video.zh.srt"))
    assert out and "世界大赛让所有人念念不忘" in open(out, encoding="utf-8").read()


# ---------- 搜索中台 ----------

TORZNAB = """<?xml version="1.0"?><rss xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel>
<item><title>Show.S01E02.1080p.WEB</title><link>http://idx/dl/1</link>
 <enclosure url="http://idx/dl/1" length="1500000000" type="application/x-bittorrent"/>
 <torznab:attr name="seeders" value="120"/><torznab:attr name="magneturl" value="magnet:?xt=urn:btih:AAA&amp;dn=x"/></item>
<item><title>Show.S01E02.480p</title><enclosure url="http://idx/dl/2" length="300"/>
 <torznab:attr name="seeders" value="1"/></item>
<item><title>bad</title><link>ftp://nope</link></item></channel></rss>"""


class _Resp:
    def __init__(self, text="", data=None):
        self.text, self._d = text, data
    def raise_for_status(self): pass
    def json(self): return self._d


class _Client:
    def __init__(self, resp): self.resp, self.calls = resp, []
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def get(self, url, **kw):
        self.calls.append((url, kw))
        return self.resp


def test_search_torznab_parse_rank_and_errors(monkeypatch):
    cfg = {"llm": {"enabled": False}, "finder": {"providers": {
        "prowlarr": {"kind": "torznab", "url": "http://127.0.0.1:9696/1/api", "api_key": "k"},
        "broken": {"kind": "torznab", "url": "http://x"},
        "off": {"kind": "torznab", "url": "http://y", "enabled": False},
        "junk": {"kind": "nope"}}}}
    cl = _Client(_Resp(TORZNAB))
    def client(c, p):
        if p["url"] == "http://x":
            raise RuntimeError("boom")
        return cl
    monkeypatch.setattr(finder, "_client", client)
    r = finder.search(cfg, "Show")
    assert set(finder.providers(cfg)) == {"prowlarr", "broken"}
    assert cl.calls[0][1]["params"]["q"] == "Show" and cl.calls[0][1]["params"]["apikey"] == "k"
    assert [c["quality"] for c in r["results"]] == ["1080p", "480p"]        # 做种多+1080p 排前
    top = r["results"][0]
    assert top["kind"] == "magnet" and top["url"].startswith("magnet:") and (top["season"], top["episode"]) == (1, 2)
    assert r["results"][1]["kind"] == "torrent" and "boom" in r["errors"]["broken"]
    with pytest.raises(ValueError, match="搜索源"):
        finder.search({"finder": {}}, "x")


def test_search_http_template_and_llm_expand(monkeypatch):
    cfg = {"llm": {"enabled": True}, "finder": {"providers": {"my": {
        "kind": "http", "url": "https://api.test/s?q={q}", "items": "data.list",
        "fields": {"title": "name", "url": "magnet", "seeders": "seeds"}}}}}
    cl = _Client(_Resp(data={"data": {"list": [{"name": "黑镜 第3集", "magnet": "magnet:?xt=urn:btih:B", "seeds": "9"}]}}))
    monkeypatch.setattr(finder, "_client", lambda c, p: cl)
    monkeypatch.setattr(finder.llm, "is_enabled", lambda c: True)
    monkeypatch.setattr(finder.llm, "gen_json", lambda *a, **k: {"queries": ["Black Mirror", "黑镜"]})
    r = finder.search(cfg, "黑镜")
    assert r["queries"] == ["黑镜", "Black Mirror"]
    assert "%E9%BB%91%E9%95%9C" in cl.calls[0][0] and len(r["results"]) == 1       # 两个词命中同一条去重
    assert r["results"][0]["episode"] == 3 and r["results"][0]["seeders"] == 9
    assert finder.url_kind("https://x/a.torrent?k=1") == "torrent" and finder.url_kind("https://x/v") == "page"


def test_fetch_aria2_flow_imports_episodes(env, tmp_path, monkeypatch):
    cfg, db = env
    cfg["_root"] = str(tmp_path)
    monkeypatch.setattr(finder.C, "abs_path", lambda c, p: str(tmp_path / p))
    monkeypatch.setattr(finder.time, "sleep", lambda s: None)
    sid = db.insert_series("某剧")
    calls = []
    def rpc(c, method, *params):
        calls.append(method)
        if method == "addUri":
            dest = Path(params[1]["dir"])
            (dest / "某剧.E01.mkv").write_bytes(b"\x01" * 4096)
            (dest / "sample.mkv").write_bytes(b"\x02" * 16)          # 样片应被剔除
            (dest / "x.nfo").write_text("n")
            rpc.dest = dest
            return "g1"
        if method == "tellStatus":
            return {"status": "complete", "followedBy": ["g2"]} if params[0] == "g1" else {"status": "complete"}
        if method == "getFiles":
            return [{"path": str(p)} for p in rpc.dest.iterdir()]
    monkeypatch.setattr(finder, "_aria2", rpc)
    res = finder.fetch(cfg, db, sid, {"url": "magnet:?xt=urn:btih:AAA", "kind": "magnet"})
    assert [r["file"] for r in res] == ["某剧.E01.mkv"] and res[0]["ok"] and res[0]["episode"] == 1
    assert calls[:3] == ["addUri", "tellStatus", "tellStatus"] and not rpc.dest.exists()   # 临时目录已清
    assert Path(db.get(res[0]["id"])["file_path"]).exists()
    with pytest.raises(finder.FetchError, match="magnet"):
        finder.fetch(cfg, db, sid, {"url": "file:///etc/passwd"})


def test_aria2_unreachable_message(monkeypatch):
    monkeypatch.setattr(finder.httpx, "post", lambda *a, **k: (_ for _ in ()).throw(OSError("refused")))
    with pytest.raises(finder.FetchError, match="aria2"):
        finder._aria2({}, "getVersion")


# ---------- API ----------

@pytest.fixture()
def app_client(tmp_path, monkeypatch):
    import web.app as webapp
    from pipeline import config as C
    tmpdb = DB(str(tmp_path / "t.db"))
    monkeypatch.setattr(webapp, "db", tmpdb)
    monkeypatch.setattr(C, "OVERRIDES", tmp_path / "ov.json")
    monkeypatch.setattr(C, "DEFAULT_CONFIG", tmp_path / "src.yaml")
    (tmp_path / "src.yaml").write_text("sources: []\n", encoding="utf-8")
    monkeypatch.setattr(webapp.C, "update_overrides", lambda f: None)
    for sec in ("llm", "finder"):
        monkeypatch.setitem(webapp.cfg, sec, json.loads(json.dumps(webapp.cfg.get(sec) or {})))
    from fastapi.testclient import TestClient
    return TestClient(webapp.app), tmpdb, webapp


def test_api_series_crud_and_publish_guard(app_client, monkeypatch):
    c, db, webapp = app_client
    assert c.post("/api/series", json={"title": " "}).status_code == 400
    sid = c.post("/api/series", json={"title": "黑镜", "kind": "tv"}).json()["id"]
    assert c.patch(f"/api/series/{sid}", json={"glossary": "A=甲", "kind": "bad"}).status_code == 400
    assert c.patch(f"/api/series/{sid}", json={"glossary": "A=甲"}).status_code == 200
    iid = db.insert_item({"platform": "local", "source_id": "a", "line": "series"})
    db.update(iid, series_id=sid, episode=1, status="ready", title="黑镜 E01")
    d = c.get(f"/api/series/{sid}").json()
    assert d["series"]["glossary"] == "A=甲" and d["episodes"][0]["id"] == iid
    assert c.get("/api/series").json()["series"][0]["ready"] == 1
    monkeypatch.setattr(webapp.uploader, "_bili_private_args", lambda cfg: None)
    caps = c.get("/api/series/caps").json()["platforms"]
    assert caps["bilibili"]["private"] is False and "biliup" in caps["bilibili"]["hint"]
    r = c.post(f"/api/series/{sid}/publish", json={"platforms": ["bilibili"]})
    assert r.status_code == 400 and "仅自己可见" in r.json()["detail"]
    assert c.post(f"/api/series/{sid}/publish", json={"platforms": []}).status_code == 400
    assert c.post(f"/api/series/{sid}/import", json={"path": "/no/such.mkv"}).status_code == 400
    assert c.delete(f"/api/series/{sid}").status_code == 200 and db.get(iid)["series_id"] == 0
    assert c.get(f"/api/series/{sid}").status_code == 404


def test_private_targets_exclude_unsupported_platforms(env):
    """私密稿: 没有私密能力的平台不进目标(不投也不算欠投); 只勾了这类平台直接报错。"""
    cfg, db = env
    cfg["extra_platforms"] = {"douyin": {"enabled": True}, "youtube": {"enabled": True}}
    it = {"series_id": 1, "pub_platforms": ""}
    assert uploader.required_platforms(it, cfg) == {"bilibili", "youtube"}
    assert uploader.required_platforms({"pub_platforms": ""}, cfg) == {"bilibili", "youtube", "douyin"}
    iid = db.insert_item({"platform": "local", "source_id": "a", "line": "series"})
    v = Path(cfg["settings"]["download_dir"]) / "v.mp4"; v.write_bytes(b"x")
    db.update(iid, series_id=1, status="ready", file_path=str(v), cover_path=str(v), title="t", pub_platforms='["douyin"]')
    from pipeline import downloader as dl
    with patch.object(dl, "_frame_luminance", lambda p: 100), patch.object(dl, "_cover_width", lambda p: 1280):
        with pytest.raises(uploader.PublishError, match="都不支持"):
            uploader.publish(iid, cfg, db)
    assert db.get(iid)["status"] == "ready"
    assert downloader.cover_policy(cfg, "series") == "plain" and downloader.cover_policy(cfg, "vlog") == "auto"
    cfg["settings"]["cover_line_policy"] = {"series": "auto"}
    assert downloader.cover_policy(cfg, "series") == "auto"


def test_api_series_publish_scope_renumber_retitle_regen(app_client, monkeypatch):
    c, db, webapp = app_client
    sid = c.post("/api/series", json={"title": "旧名"}).json()["id"]
    ids = []
    for n, (st, ep) in enumerate([("ready", ""), ("failed", '{"bilibili":{"ok":false}}'), ("failed", ""), ("new", "")], 1):
        i = db.insert_item({"platform": "local", "source_id": f"e{n}", "line": "series"})
        db.update(i, series_id=sid, episode=n, status=st, extra_pub=ep, file_path="/x/v.mp4", title=f"旧名 E0{n}")
        ids.append(i)
    db.update(ids[3], title="我手改的标题")
    monkeypatch.setattr(webapp.uploader, "_bili_private_args", lambda cfg: ["--is-only-self", "1"])
    monkeypatch.setattr(webapp, "_login_ok", lambda: True)
    got = []
    monkeypatch.setattr(webapp.uploader, "publish", lambda i, *a, **k: got.append(i) or "BV1")
    r = c.post(f"/api/series/{sid}/publish", json={"platforms": ["bilibili"]}).json()
    assert r["count"] == 2                      # 就绪 + 上传失败过的; 处理失败的/未处理的不带
    for _ in range(50):
        if len(got) == 2: break
        time.sleep(0.05)
    assert got == ids[:2] and json.loads(db.get(ids[0])["pub_platforms"]) == ["bilibili"]
    assert c.get("/api/series/caps").json()["env"].keys() == {"subtitles", "burn", "llm"}
    # 改集号: 模板标题跟着重算
    r = c.patch(f"/api/series/{sid}/episodes/{ids[0]}", json={"season": 2, "episode": 7}).json()
    assert r["title"] == "旧名 S02E07" and db.get(ids[0])["episode"] == 7
    assert c.patch(f"/api/series/{sid}/episodes/999", json={"episode": 1}).status_code == 404
    assert c.patch(f"/api/series/{sid}/episodes/{ids[0]}", json={"episode": "x"}).status_code == 400
    # 改剧名: 模板标题的分集跟着改, 手改过的不动
    assert c.patch(f"/api/series/{sid}", json={"title": "新名"}).json()["retitled"] == 3
    assert db.get(ids[0])["title"] == "新名 S02E07" and db.get(ids[3])["title"] == "我手改的标题"
    # 重生成 = 复位模板, 不走 LLM
    monkeypatch.setattr(webapp.metagen, "gen_meta", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no llm")))
    assert c.post(f"/api/items/{ids[3]}/regen").json()["title"] == "新名 E04"
    assert c.get("/api/platforms").json()["bilibili"]["private"] is True


def test_api_publish_all_skips_series(app_client, monkeypatch):
    c, db, webapp = app_client
    iid = db.insert_item({"platform": "local", "source_id": "a", "line": "series"})
    db.update(iid, series_id=1, status="ready")
    called = []
    monkeypatch.setattr(webapp.uploader, "publish", lambda i, *a, **k: called.append(i) or "")
    webapp._publish_all_job(False)
    assert called == []


def test_api_settings_secrets_masked_and_not_overwritten(app_client):
    c, _, webapp = app_client
    r = c.put("/api/settings", json={
        "llm": {"profiles": {"translate": {"backend": "api", "model": "m", "api_key": "sk-secret"}}},
        "finder": {"providers": {"prowlarr": {"kind": "torznab", "url": "http://127.0.0.1:9696/1/api", "api_key": "abc"}},
                   "aria_secret": "tok"}})
    assert r.status_code == 200, r.text
    got = c.get("/api/settings").json()
    assert got["llm"]["profiles"]["translate"]["api_key"] == "***"
    assert got["finder"]["providers"]["prowlarr"]["api_key"] == "***" and got["finder"]["aria_secret"] == "***"
    # 回显值原样存回: 不得把真密钥盖成 ***
    assert c.put("/api/settings", json={"llm": {"profiles": got["llm"]["profiles"]},
                                        "finder": {"providers": got["finder"]["providers"],
                                                   "aria_secret": got["finder"]["aria_secret"]}}).status_code == 200
    assert webapp.cfg["llm"]["profiles"]["translate"]["api_key"] == "sk-secret"
    assert webapp.cfg["finder"]["providers"]["prowlarr"]["api_key"] == "abc"
    assert webapp.cfg["finder"]["aria_secret"] == "tok"
    assert c.put("/api/settings", json={"finder": {"providers": {"x": {"kind": "ftp"}}}}).status_code == 400
    assert c.put("/api/settings", json={"finder": {"providers": {"y": {"kind": "http", "url": "nope"}}}}).status_code == 400
    assert c.put("/api/settings", json={"llm": {"profiles": {"nope": {}}}}).status_code == 400
    assert c.put("/api/settings", json={"finder": {"providers": {"prowlarr": None}}}).status_code == 200
    assert "prowlarr" not in webapp.cfg["finder"]["providers"]


def test_api_finder_search_requires_provider(app_client):
    c, _, webapp = app_client
    webapp.cfg["finder"]["providers"] = {}
    r = c.post("/api/finder/search", json={"q": "黑镜"})
    assert r.status_code == 400 and "搜索源" in r.json()["detail"]
    assert c.post("/api/finder/fetch", json={"series_id": 999, "candidates": [{"url": "magnet:?x"}]}).status_code == 404


# ---------- 影视片源适配 ----------

def test_is_zh_distinguishes_japanese():
    """日语字幕(汉字+假名)不能被当成中文而跳过翻译; 中文/双语照旧直接用。"""
    srt = lambda *ls: "".join(f"{i}\n00:00:0{i},000 --> 00:00:0{i},500\n{l}\n\n" for i, l in enumerate(ls, 1))
    assert subtitle._is_zh(srt("你好, 欢迎回来", "我们走吧"))
    assert not subtitle._is_zh(srt("こんにちは、お帰りなさい", "結婚式以来ですね", "行きましょう"))
    assert not subtitle._is_zh(srt("Hello there", "Let's go"))
    assert subtitle._is_zh(srt("你好\nHello", "走吧\nLet's go"))                    # 中英双语
    assert subtitle._is_zh(srt("你好\nこんにちは", "走吧\n行きましょう"))            # 中日双语
    assert not subtitle._is_zh("")


def test_audio_args_for_movie_sources(monkeypatch):
    class P:
        def __init__(self, out): self.stdout = out
    probe = lambda out: monkeypatch.setattr(subtitle.subprocess, "run", lambda *a, **k: P(out))
    probe("aac\n")
    assert subtitle._audio_args("v") == ["-map", "0:a?", "-c:a", "copy"]        # 常规片源行为不变
    probe("")
    assert subtitle._audio_args("v")[:2] == ["-map", "0:a?"]
    for out in ("dts\n", "aac\naac\n", "dts,\nac3,\n", "flac\n"):               # DTS/多音轨/无损 → 单轨 AAC
        probe(out)
        a = subtitle._audio_args("v")
        assert a[:2] == ["-map", "0:a:0"] and a[a.index("-c:a") + 1] == "aac"


def test_series_tid_inherited(env, tmp_path):
    cfg, db = env
    sid = db.insert_series("某剧", tid=183)
    r = series.add_file(db, cfg, sid, _vid(tmp_path, "某剧.E01.mp4"))
    assert db.get(r["id"])["tid"] == 183 and series.meta(db.get(r["id"]), db)["tid"] == 183
    assert series.meta({"series_id": db.insert_series("x"), "tid": 0}, db)["tid"] == 21


def test_sidecar_prefers_zh_then_plain_then_english(tmp_path):
    v = tmp_path / "Sintel.mp4"; v.write_bytes(b"x")
    for n in ("Sintel.de.srt", "Sintel.en.srt", "Sintel.fr.srt"):
        (tmp_path / n).write_text("x")
    assert series.find_sidecar_sub(v).name == "Sintel.en.srt"       # 没中文: 英文优先于其他语种
    (tmp_path / "Sintel.srt").write_text("x")
    assert series.find_sidecar_sub(v).name == "Sintel.srt"
    (tmp_path / "Sintel.chs.ass").write_text("x")
    assert series.find_sidecar_sub(v).name == "Sintel.chs.ass"
    (tmp_path / "Other.zh.srt").write_text("x")                      # 别的片子的字幕不能串
    assert series.find_sidecar_sub(tmp_path / "Nope.mp4") is None


def test_aria2_autostart_only_for_local(monkeypatch):
    """本机 aria2 没在跑: 装了 aria2c 就代为拉起并重试一次; rpc 指向远端绝不乱起进程。"""
    spawned, n = [], {"i": 0}
    class R:
        def json(self): return {"result": {"version": "1.37"}}
    def post(url, **k):
        n["i"] += 1
        if n["i"] == 1:
            raise finder.httpx.ConnectError("refused")
        return R()
    monkeypatch.setattr(finder.httpx, "post", post)
    monkeypatch.setattr(finder.shutil, "which", lambda x: "/opt/homebrew/bin/aria2c")
    monkeypatch.setattr(finder.time, "sleep", lambda s: None)
    import subprocess as sp
    monkeypatch.setattr(sp, "run", lambda cmd, **k: spawned.append(cmd))
    assert finder._aria2({"finder": {"aria_secret": "tok"}}, "getVersion")["version"] == "1.37"
    assert spawned and "--rpc-listen-all=false" in spawned[0] and "--rpc-secret=tok" in spawned[0]
    spawned.clear(); n["i"] = 0
    with pytest.raises(finder.FetchError):
        finder._aria2({"finder": {"aria_rpc": "http://10.0.0.5:6800/jsonrpc"}}, "getVersion")
    assert not spawned


def test_series_burn_downscales_4k(monkeypatch, tmp_path):
    """片库分集烧录带 max_h(4K 降到上限); 其他条目不带, 行为不变。"""
    v = tmp_path / "video.mp4"; v.write_bytes(b"x")
    s = tmp_path / "video.ext.srt"; s.write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n", encoding="utf-8")
    seen = []
    monkeypatch.setattr(subtitle, "burn_subtitle", lambda *a, **k: seen.append(k) or None)
    cfg = {"subtitles": {"enabled": True, "burn": True}, "settings": {"max_height": 1080}}
    base = {"id": 1, "platform": "local", "file_path": str(v), "subtitle_path": str(s)}
    subtitle.ensure_zh_subtitle({**base, "series_id": 2}, cfg)
    subtitle.ensure_zh_subtitle(base, cfg)
    assert seen == [{"max_h": 1080}, {}]


# ---------- 烧录前校对字幕 ----------

def test_review_holds_before_burn_then_approve(app_client, tmp_path, monkeypatch):
    """review 导入: 字幕出来后停在烧录前(不 ready、不烧); 改完确认才烧。"""
    c, db, webapp = app_client
    dl = tmp_path / "dl"; dl.mkdir()
    cfg = webapp.cfg
    monkeypatch.setitem(cfg, "settings", {**cfg.get("settings", {}), "download_dir": str(dl)})
    monkeypatch.setitem(cfg, "subtitles", {"enabled": True, "burn": True})
    monkeypatch.setitem(cfg, "dub", {"enabled": False})
    monkeypatch.setattr(downloader, "build_covers", lambda *a, **k: {})
    from pipeline import assets
    monkeypatch.setattr(assets, "refresh_item_asset", lambda *a, **k: {})
    burned = []
    def fake_burn(video, srt, cfg_, iid=0, **k):
        burned.append(Path(srt).read_text(encoding="utf-8"))
        out = Path(video).with_name("video_sub.mp4"); out.write_bytes(b"b"); return str(out)
    monkeypatch.setattr(subtitle, "burn_subtitle", fake_burn)
    sid = db.insert_series("某剧")
    v = _vid(tmp_path, "某剧.E01.mp4")
    (tmp_path / "某剧.E01.zh.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\n泥好\n", encoding="utf-8")
    iid = series.add_file(db, cfg, sid, v, review=True)["id"]
    res = downloader.process_new_items(cfg, db, item_ids=[iid], ignore_cap=True)
    it = db.get(iid)
    assert res[0].get("held") and it["status"] == "downloaded" and not burned and "校对" in it["fail_reason"]
    assert downloader.process_new_items(cfg, db) == []                # 自动批处理不碰待校对的
    g = c.get(f"/api/items/{iid}/subtitle").json()
    assert g["held"] and not g["burned"] and "泥好" in g["text"]
    assert c.put(f"/api/items/{iid}/subtitle", json={"text": "乱写"}).status_code == 400
    assert c.put(f"/api/items/{iid}/subtitle", json={"text": g["text"].replace("泥好", "你好")}).json()["cues"] == 1
    assert c.post(f"/api/items/{iid}/subtitle/approve").status_code == 200
    for _ in range(100):
        if db.get(iid)["status"] == "ready": break
        time.sleep(0.05)
    it = db.get(iid)
    assert it["status"] == "ready" and it["sub_hold"] == 2 and burned and "你好" in burned[0]
    assert c.put(f"/api/items/{iid}/subtitle", json={"text": g["text"]}).status_code == 400      # 烧完不能再改
    assert c.post(f"/api/items/{iid}/subtitle/approve").status_code == 400


# ---------- 追更 ----------

def _mkseries(db, tmp_path, title="测试剧", **kw):
    sid = db.insert_series(title, kind="tv", **kw)
    return sid


def _follow_cfg(tmp_path):
    return {"settings": {"download_dir": str(tmp_path)}, "sources": [],
            "finder": {"providers": {"t": {"kind": "torznab", "url": "http://x", "key": "k"}},
                       "follow_max": 3}}


def _cand(title, url, ep, season=0, seeders=10):
    return {"title": title, "url": url, "episode": ep, "season": season, "seeders": seeders,
            "size": 100, "kind": "magnet", "score": 1.0, "provider": "t"}


def test_follow_pick_only_newer_episodes(env, tmp_path, monkeypatch):
    cfg, db = env
    cfg.update(_follow_cfg(tmp_path))
    sid = _mkseries(db, tmp_path)
    # 已有 E01/E02
    for ep in (1, 2):
        iid = db.insert_item({"platform": "local", "source_id": f"e{ep}", "line": "series"})
        db.update(iid, series_id=sid, season=1, episode=ep)
    s = db.get_series(sid)
    monkeypatch.setattr(finder, "search", lambda c, q: {"results": [
        _cand("测试剧 S01E01 1080p", "magnet:?xt=urn:btih:aaaa", 1, 1),
        _cand("测试剧 S01E02 1080p", "magnet:?xt=urn:btih:bbbb", 2, 1),
        _cand("测试剧 S01E03 1080p", "magnet:?xt=urn:btih:cccc", 3, 1),
        _cand("测试剧 S01E04 1080p", "magnet:?xt=urn:btih:dddd", 4, 1),
    ], "errors": {}, "queries": ["测试剧"]})
    picked = finder.follow_pick(cfg, db, s)
    eps = [c["episode"] for c in picked["picks"]]
    assert eps == [3, 4], f"应只挑比已有最大集号(2)大的: {eps}"


def test_follow_pick_respects_cap_and_filters(env, tmp_path, monkeypatch):
    cfg, db = env
    cfg.update(_follow_cfg(tmp_path))
    sid = _mkseries(db, tmp_path)
    iid = db.insert_item({"platform": "local", "source_id": "e1", "line": "series"})
    db.update(iid, series_id=sid, season=0, episode=1)
    s = db.get_series(sid)
    monkeypatch.setattr(finder, "search", lambda c, q: {"results": [
        _cand("测试剧 E02", "magnet:?xt=urn:btih:e002", 2),
        _cand("测试剧 E03", "magnet:?xt=urn:btih:e003", 3),
        _cand("测试剧 E04", "magnet:?xt=urn:btih:e004", 4),
        _cand("测试剧 E05", "magnet:?xt=urn:btih:e005", 5),
        _cand("测试剧 全集打包", "magnet:?xt=urn:btih:pack", 0),   # 整季包认不出集号
        _cand("别的剧 E02", "magnet:?xt=urn:btih:othr", 2),          # 片名对不上
    ], "errors": {}, "queries": ["测试剧"]})
    picked = finder.follow_pick(cfg, db, s)
    eps = [c["episode"] for c in picked["picks"]]
    assert eps == [2, 3, 4], f"应封顶 3 集且滤掉整季包/片名不对的: {eps}"


def test_follow_pick_season_filter(env, tmp_path, monkeypatch):
    cfg, db = env
    cfg.update(_follow_cfg(tmp_path))
    sid = db.insert_series("测试剧", kind="tv", follow_season=2)
    iid = db.insert_item({"platform": "local", "source_id": "e1", "line": "series"})
    db.update(iid, series_id=sid, season=2, episode=3)
    s = db.get_series(sid)
    monkeypatch.setattr(finder, "search", lambda c, q: {"results": [
        _cand("测试剧 S01E05", "magnet:?xt=urn:btih:s1e5", 5, 1),   # 季不对
        _cand("测试剧 S02E04", "magnet:?xt=urn:btih:s2e4", 4, 2),
        _cand("测试剧 S02E02", "magnet:?xt=urn:btih:s2e2", 2, 2),   # 集号不比已有大
    ], "errors": {}, "queries": ["测试剧"]})
    picked = finder.follow_pick(cfg, db, s)
    assert [c["episode"] for c in picked["picks"]] == [4]


def test_follow_pick_skips_giveup_urls(env, tmp_path, monkeypatch):
    cfg, db = env
    cfg.update(_follow_cfg(tmp_path))
    sid = _mkseries(db, tmp_path)
    url = "magnet:?xt=urn:btih:dead"
    key = finder._ukey(url)
    db.update_series(sid, follow_seen=json.dumps({key: 3}))
    s = db.get_series(sid)
    monkeypatch.setattr(finder, "search", lambda c, q: {"results": [
        _cand("测试剧 E02", url, 2),
    ], "errors": {}, "queries": ["测试剧"]})
    picked = finder.follow_pick(cfg, db, s)
    assert picked["picks"] == [], "失败 3 次的资源不应再试"


def test_follow_check_marks_seen_and_imports(env, tmp_path, monkeypatch):
    cfg, db = env
    cfg.update(_follow_cfg(tmp_path))
    sid = _mkseries(db, tmp_path)
    ok_url = "magnet:?xt=urn:btih:good"
    bad_url = "magnet:?xt=urn:btih:bad0"
    monkeypatch.setattr(finder, "search", lambda c, q: {"results": [
        _cand("测试剧 E02", ok_url, 2),
        _cand("测试剧 E03", bad_url, 3),
    ], "errors": {}, "queries": ["测试剧"]})

    def fake_fetch(c, d, series_id, cand, progress=None):
        if "good" in cand["url"]:
            return [{"ok": True, "id": 1001}]
        raise finder.FetchError("死种")

    monkeypatch.setattr(finder, "fetch", fake_fetch)
    r = finder.follow_check(cfg, db, sid)
    assert r["new"] == [1001]
    assert r["episodes"] == [2]
    assert len(r["failed"]) == 1
    s = db.get_series(sid)
    seen = json.loads(s["follow_seen"])
    assert seen[finder._ukey(ok_url)] == finder._FOLLOW_DONE
    assert seen[finder._ukey(bad_url)] == 1
    assert s["followed_at"] > 0


# ---------- 资料匹配 ----------

def test_showmeta_best_match_normalizes():
    from pipeline import showmeta
    cands = [
        {"title": "权力的游戏 第一季", "orig_title": "Game of Thrones", "source": "douban"},
        {"title": " unrelated ", "orig_title": "", "source": "tvmaze"},
    ]
    hit = showmeta.best_match(cands, "权力的游戏")
    assert hit and hit["source"] == "douban"
    assert showmeta.best_match(cands, "完全不相关") is None
    # 用原名也能对上
    hit2 = showmeta.best_match(cands, "Game of Thrones")
    assert hit2 and hit2["source"] == "douban"


def test_showmeta_save_poster_rejects_bad_host(tmp_path):
    from pipeline import showmeta
    cfg = {"settings": {"download_dir": str(tmp_path)}, "sources": []}
    assert showmeta._save_poster(cfg, 1, "https://evil.com/x.jpg") == ""
    assert showmeta._save_poster(cfg, 1, "http://img3.doubanio.com/x.jpg") == ""  # 非 https
    assert showmeta._save_poster(cfg, 1, "notaurl") == ""


def test_showmeta_save_poster_accepts_allowed_host(tmp_path, monkeypatch):
    from pipeline import showmeta
    cfg = {"settings": {"download_dir": str(tmp_path)}, "sources": []}

    class FakeResp:
        headers = {"content-type": "image/jpeg"}
        content = b"\xff\xd8\xff" * 100

    monkeypatch.setattr(showmeta, "_get", lambda *a, **k: FakeResp())
    p = showmeta._save_poster(cfg, 7, "https://img3.doubanio.com/view/photo/l_ratio_poster/public/x.jpg")
    assert p and Path(p).is_file() and Path(p).name == "7.jpg"


def test_showmeta_apply_writes_fields(env, tmp_path, monkeypatch):
    from pipeline import showmeta
    cfg, db = env
    sid = db.insert_series("权力的游戏", kind="tv")
    monkeypatch.setattr(showmeta, "_save_poster", lambda c, i, u: str(tmp_path / "p.jpg"))
    monkeypatch.setattr(showmeta, "_overview_zh", lambda c, t: t)
    r = showmeta.apply(cfg, db, sid, {"source": "douban", "id": "1", "title": "权力的游戏 第一季",
                                      "orig_title": "Game of Thrones", "year": "2011",
                                      "overview": "史诗奇幻剧", "poster": "https://x"})
    assert r["ok"]
    s = db.get_series(sid)
    assert s["orig_title"] == "Game of Thrones"
    assert s["year"] == "2011"
    assert s["note"] == "史诗奇幻剧"
    assert s["poster_path"] == str(tmp_path / "p.jpg")
    assert s["meta_src"] == "douban:1"


def test_showmeta_apply_preserves_user_orig_title(env, tmp_path, monkeypatch):
    from pipeline import showmeta
    cfg, db = env
    sid = db.insert_series("权力的游戏", kind="tv", orig_title="用户填的")
    monkeypatch.setattr(showmeta, "_save_poster", lambda c, i, u: "")
    monkeypatch.setattr(showmeta, "_overview_zh", lambda c, t: t)
    showmeta.apply(cfg, db, sid, {"source": "douban", "id": "1", "title": "x",
                                  "orig_title": "Game of Thrones", "year": "", "overview": "", "poster": ""})
    assert db.get_series(sid)["orig_title"] == "用户填的"


def test_api_meta_search_and_apply(app_client, tmp_path, monkeypatch):
    from pipeline import showmeta
    client, db, _w = app_client
    sid = db.insert_series("测试剧", kind="tv")
    monkeypatch.setattr(showmeta, "search", lambda c, q: {"results": [
        {"source": "douban", "id": "9", "title": "测试剧", "orig_title": "", "year": "2020",
         "overview": "简介", "poster": ""}], "errors": {}})
    monkeypatch.setattr(showmeta, "apply", lambda c, d, i, cand: {"ok": True, "applied": ["note"]})
    r = client.post(f"/api/series/{sid}/meta/search", json={})
    assert r.status_code == 200 and r.json()["results"][0]["id"] == "9"
    r = client.post(f"/api/series/{sid}/meta/apply", json={"candidate": {"source": "douban", "id": "9"}})
    assert r.status_code == 200 and r.json()["ok"]


def test_api_follow_check_requires_provider(app_client):
    client, db, webapp = app_client
    webapp.cfg["finder"]["providers"] = {}
    sid = db.insert_series("测试剧", kind="tv")
    r = client.post(f"/api/series/{sid}/follow-check")
    assert r.status_code == 400 and "搜索源" in r.json()["detail"]


def test_series_view_hides_follow_seen(app_client, tmp_path):
    client, db, _w = app_client
    sid = db.insert_series("测试剧", kind="tv", follow_seen='{"x": 1}')
    r = client.get("/api/series")
    row = next(s for s in r.json()["series"] if s["id"] == sid)
    assert "follow_seen" not in row
    assert "poster_path" not in row


def test_series_delete_removes_poster(app_client, tmp_path):
    client, db, _w = app_client
    poster = tmp_path / "p.jpg"
    poster.write_bytes(b"x")
    sid = db.insert_series("测试剧", kind="tv", poster_path=str(poster))
    assert client.delete(f"/api/series/{sid}").status_code == 200
    assert not poster.exists(), "海报应随剧集删除"


def test_settings_provider_delete_persists(app_client, monkeypatch, tmp_path):
    """搜索源/模型接入传 null 删除后, overrides 用 null 删除符持久化——重启展开后条目必须消失。"""
    import pipeline.config as C
    client, db, webapp = app_client

    def real_update(mutate):                    # fixture 把 update_overrides stub 掉了, 这里恢复真写盘
        with C._ov_lock:
            over = C.load_overrides()
            mutate(over)
            C.save_overrides(over)
            return over
    monkeypatch.setattr(webapp.C, "update_overrides", real_update)
    src = {"kind": "torznab", "url": "http://user:pass@127.0.0.1:9696/api", "api_key": "k"}
    r0 = client.put("/api/settings", json={"finder": {"providers": {"t1": src}}})
    assert r0.status_code == 200
    assert r0.json()["applied"]["finder.providers"]["t1"]["api_key"] == "***"   # PUT 回包也不泄旧密钥
    over = json.loads((tmp_path / "ov.json").read_text())
    assert over["finder"]["providers"]["t1"]["kind"] == "torznab"
    # 稀疏补丁不能把前端回显掩码落成真实配置: 掩码字段不落盘, 重启后仍保留原 key
    assert client.put("/api/settings", json={"finder": {"providers": {"t1": {"api_key": "***", "url": "http://***@127.0.0.1:9696/api", "enabled": False}}}}).status_code == 200
    assert webapp.cfg["finder"]["providers"]["t1"]["url"] == src["url"]       # 掩码不得写坏运行配置
    over = json.loads((tmp_path / "ov.json").read_text())
    assert "***" not in json.dumps(over, ensure_ascii=False)
    reloaded = C.load_config()
    assert reloaded["finder"]["providers"]["t1"]["api_key"] == "k"
    assert reloaded["finder"]["providers"]["t1"]["url"] == src["url"]
    assert reloaded["finder"]["providers"]["t1"]["enabled"] is False
    assert client.put("/api/settings", json={"finder": {"providers": {"t1": None}}}).status_code == 200
    over = json.loads((tmp_path / "ov.json").read_text())
    assert over["finder"]["providers"]["t1"] is None, "删除必须以 null 删除符持久化(否则 yaml/旧覆盖里的条目会复活)"
    reloaded = C.load_config()
    assert "t1" not in ((reloaded.get("finder") or {}).get("providers") or {})


# ---------- 片库易用性: 猜片名 / 从文件夹直接建 / 目录浏览 / 带资料新建 ----------

@pytest.mark.parametrize("name,want", [
    ("Black.Mirror.S03.1080p.WEB-DL.x264", "Black Mirror"),
    ("Black.Mirror.S03E01.1080p.mkv", "Black Mirror"),
    ("[字幕组] 进击的巨人 第四季 [01-12]", "进击的巨人"),
    ("The.Bear.2022.S01.2160p", "The Bear"),
    ("Oppenheimer.2023.BluRay.1080p.mkv", "Oppenheimer"),
    ("2001.A.Space.Odyssey.1968.1080p.mkv", "2001 A Space Odyssey"),
    ("某剧 第2季", "某剧"),
    ("[进击的巨人][01][1080p].mp4", "进击的巨人"),
    ("我的旅行视频", "我的旅行视频"),
])
def test_guess_title(name, want):
    assert series.guess_title(name) == want


def test_guess_kind(tmp_path):
    d = tmp_path / "Show.S01"; d.mkdir()
    (d / "Show.S01E01.mkv").write_bytes(b"1"); (d / "Show.S01E02.mkv").write_bytes(b"2")
    assert series.guess_kind(d) == "tv"
    m = tmp_path / "Movie.2023"; m.mkdir(); (m / "Movie.2023.1080p.mkv").write_bytes(b"3")
    assert series.guess_kind(m) == "movie" and series.guess_kind(m / "Movie.2023.1080p.mkv") == "movie"
    assert series.guess_kind(d / "Show.S01E01.mkv") == "tv"
    assert set(series.KINDS) >= {"tv", "movie", "anime", "show", "doc", "other"}


def test_api_series_from_path_creates_and_reuses(app_client, tmp_path, monkeypatch):
    c, db, webapp = app_client
    monkeypatch.setattr(webapp, "_series_process", lambda sid, ids: "job1")
    monkeypatch.setattr(webapp, "_series_auto_meta", lambda sid: None)
    monkeypatch.setattr(webapp.downloader, "build_covers", lambda *a, **k: {})
    monkeypatch.setitem(webapp.cfg, "settings", {**(webapp.cfg.get("settings") or {}), "download_dir": str(tmp_path / "dl")})
    d = tmp_path / "Black.Mirror.S03.1080p.WEB-DL"; d.mkdir()
    (d / "Black.Mirror.S03E01.mkv").write_bytes(b"a" * 4096)
    (d / "Black.Mirror.S03E02.mkv").write_bytes(b"b" * 4096)
    r = c.post("/api/series/from-path", json={"path": str(d)})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["created"] and j["title"] == "Black Mirror" and j["imported"] == 2 and j["job_id"] == "job1"
    s = db.get_series(j["id"])
    assert s["kind"] == "tv" and [e["episode"] for e in db.series_items(j["id"])] == [1, 2]
    # 同名的剧已存在 → 收进同一部, 不再新建
    d2 = tmp_path / "Black Mirror S04"; d2.mkdir(); (d2 / "Black.Mirror.S04E01.mkv").write_bytes(b"c" * 4096)
    j2 = c.post("/api/series/from-path", json={"path": str(d2)}).json()
    assert j2["id"] == j["id"] and not j2["created"] and len(db.series_items(j["id"])) == 3
    # 单个没有集号的文件 → 电影; 可显式给片名
    f = tmp_path / "Oppenheimer.2023.1080p.mkv"; f.write_bytes(b"d" * 4096)
    j3 = c.post("/api/series/from-path", json={"path": str(f), "title": "奥本海默"}).json()
    assert db.get_series(j3["id"])["kind"] == "movie" and j3["title"] == "奥本海默"
    assert c.post("/api/series/from-path", json={"path": str(tmp_path / "nope")}).status_code == 400
    empty = tmp_path / "empty"; empty.mkdir()
    r = c.post("/api/series/from-path", json={"path": str(empty)})
    assert r.status_code == 400 and not any(x["title"] == "empty" for x in db.list_series())     # 空目录不留空壳剧


def test_api_fs_browse(app_client, tmp_path):
    c, db, webapp = app_client
    (tmp_path / "Show.S01").mkdir(); (tmp_path / "Show.S01" / "e1.mkv").write_bytes(b"1")
    (tmp_path / ".hidden").mkdir(); (tmp_path / "a.mp4").write_bytes(b"12345"); (tmp_path / "note.txt").write_text("x")
    j = c.get("/api/fs/browse", params={"path": str(tmp_path)}).json()
    assert j["path"] == str(tmp_path.resolve()) and j["parent"] == str(tmp_path.resolve().parent)
    assert [d["name"] for d in j["dirs"]] == ["Show.S01"] and j["dirs"][0]["videos"] == 1
    assert [f["name"] for f in j["files"]] == ["a.mp4"] and j["files"][0]["size"] == 5
    assert c.get("/api/fs/browse").json()["path"]                 # 缺省从用户主目录开始
    assert c.get("/api/fs/browse", params={"path": str(tmp_path / "nope")}).status_code == 400


def test_api_series_create_with_candidate_and_list_counts(app_client, monkeypatch):
    c, db, webapp = app_client
    seen = {}
    from pipeline import showmeta
    monkeypatch.setattr(showmeta, "apply", lambda cfg, d, sid, cand: seen.update(sid=sid, cand=cand) or {"ok": True})
    monkeypatch.setattr(showmeta, "search", lambda cfg, q: {"results": [{"source": "douban", "id": "1", "title": q, "kind": "movie"}], "errors": {}})
    assert c.post("/api/showmeta/search", json={"q": "奥本海默"}).json()["results"][0]["kind"] == "movie"
    assert c.post("/api/showmeta/search", json={"q": " "}).status_code == 400
    sid = c.post("/api/series", json={"title": "奥本海默", "candidate": {"source": "douban", "id": "1", "kind": "movie"}}).json()["id"]
    assert seen["sid"] == sid and db.get_series(sid)["kind"] == "movie"       # 分类跟着资料走, 不用人选
    assert c.post("/api/series", json={"title": "动画", "kind": "anime", "auto_meta": False}).status_code == 200
    for n, st in enumerate(["new", "downloaded", "failed", "ready"]):
        i = db.insert_item({"platform": "local", "source_id": f"x{n}", "line": "series"})
        db.update(i, series_id=sid, episode=n + 1, status=st)
    row = next(s for s in c.get("/api/series").json()["series"] if s["id"] == sid)
    assert (row["episodes"], row["processing"], row["failed"], row["ready"]) == (4, 2, 1, 1)


def test_api_showmeta_poster_proxy_whitelist(app_client, monkeypatch):
    c, db, webapp = app_client
    from pipeline import showmeta

    class R:
        headers = {"content-type": "image/jpeg"}; content = b"\xff\xd8\xffjpg"
    seen = []
    monkeypatch.setattr(showmeta, "_get", lambda cfg, url, **k: seen.append((url, k.get("headers"))) or R())
    r = c.get("/api/showmeta/poster", params={"url": "https://img9.doubanio.com/view/p1.jpg"})
    assert r.status_code == 200 and r.content == b"\xff\xd8\xffjpg" and r.headers["content-type"] == "image/jpeg"
    assert seen[0][1]["Referer"].startswith("https://movie.douban.com")
    for bad in ("https://evil.example/x.jpg", "http://img9.doubanio.com/x.jpg", "file:///etc/passwd"):
        assert c.get("/api/showmeta/poster", params={"url": bad}).status_code == 404     # 不是任意 URL 代理
    assert len(seen) == 1


def test_api_series_caps_lists_search_sources(app_client, monkeypatch):
    """剧集页据此决定显示「搜索」还是「先接一个源」; 页面内联接入走 PUT finder.providers 的合并语义。"""
    c, db, webapp = app_client
    monkeypatch.setitem(webapp.cfg, "finder", {"providers": {}})
    assert c.get("/api/series/caps").json()["sources"] == []
    r = c.put("/api/settings", json={"finder": {"providers": {"yt": {"kind": "ytdlp", "enabled": True, "prefix": "ytsearch"}}}})
    assert r.status_code == 200, r.text
    r = c.put("/api/settings", json={"finder": {"providers": {"jk": {"kind": "torznab", "enabled": True, "url": "http://127.0.0.1:9117/api", "api_key": "k"}}}})
    assert r.status_code == 200, r.text
    assert c.get("/api/series/caps").json()["sources"] == [{"name": "yt", "kind": "ytdlp"}, {"name": "jk", "kind": "torznab"}]   # 再接一个不冲掉已有的
    assert c.put("/api/settings", json={"finder": {"providers": {"bad": {"kind": "torznab", "url": "nope"}}}}).status_code == 400
