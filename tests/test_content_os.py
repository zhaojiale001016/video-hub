"""v3 内容资产/采集扩展底座。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline.db import DB  # noqa: E402
from pipeline.rss_src import canonical_media_id, _entries  # noqa: E402
from pipeline.assets import subtitle_text  # noqa: E402


def mkdb(tmp_path):
    return DB(str(tmp_path / "t.db"))


def test_v6_clips_metrics_schema(tmp_path):
    db = mkdb(tmp_path)
    iid = db.insert_item({"platform": "youtube", "source_id": "x", "source_url": "u", "line": "vlog"})
    cid = db.insert_clip(iid, title="高光", start_sec=1, end_sec=10, aspect="9:16")
    db.update_clip(cid, file_path="/tmp/c.mp4", status="ready")
    clip = db.get_clip(cid)
    assert clip["parent_id"] == iid and clip["status"] == "ready"
    assert db.clips_for_item(iid)[0]["id"] == cid
    db.add_metric(iid, "bilibili", {"view": 10, "like": 2, "bad": object()})
    rows = db.latest_metrics()
    assert rows[0]["metrics"] == {"view": 10, "like": 2}
    assert db.metrics_for_item(iid)[0]["platform"] == "bilibili"


def test_fts_index_and_fallback(tmp_path):
    db = mkdb(tmp_path)
    iid = db.insert_item({"platform": "youtube", "source_id": "x", "source_url": "u",
                          "title": "日本街头美食探店", "orig_title": "Tokyo food",
                          "description": "拉面和寿司", "uploader": "chef"})
    db.update(iid, title="日本街头美食探店", description="拉面和寿司", tags='["美食"]')
    db.reindex_item(db.get(iid), "今天吃到了非常好吃的拉面")
    assert iid in db.search_item_ids("拉面")
    assert iid in db.search_item_ids("chef")
    # FTS 异常/没命中时 LIKE 兜底仍可用
    assert iid in db.search_item_ids("探店")


def test_media_info_columns_and_scheduled(tmp_path):
    db = mkdb(tmp_path)
    iid = db.insert_item({"platform": "youtube", "source_id": "x", "source_url": "u"})
    db.update(iid, media_info='{"width":1920}', qa_report='{"ok":true}', platform_meta='{"bilibili":{"title":"t"}}')
    it = db.get(iid)
    assert "width" in it["media_info"] and "bilibili" in it["platform_meta"]
    db.update(iid, dtime=2000000000)
    assert any(r["id"] == iid for r in db.scheduled_items(1999999999, 2000000001))


def test_rss_parse_and_canonical():
    xml = """<rss><channel><item>
    <title>测试视频</title><link>https://www.youtube.com/watch?v=abc123XYZ</link>
    <guid>g1</guid><description><![CDATA[<p>hello</p>]]></description>
    <pubDate>Mon, 01 Jan 2024 10:00:00 GMT</pubDate></item></channel></rss>"""
    rows = _entries(xml)
    assert rows[0]["title"] == "测试视频" and rows[0]["upload_date"] == "20240101"
    assert canonical_media_id(rows[0]["url"]) == ("youtube", "abc123XYZ")
    assert canonical_media_id("https://www.bilibili.com/video/BV1xx411c7mD")[0] == "bilibili"


def test_subtitle_text_cleaning(tmp_path):
    p = tmp_path / "a.srt"
    p.write_text("1\n00:00:01,000 --> 00:00:02,000\n<b>你好</b> 世界\n", encoding="utf-8")
    txt = subtitle_text(str(p))
    assert "你好 世界" in txt and "-->" not in txt and "<b>" not in txt


def test_platform_variant_and_clean():
    from pipeline.pmeta import variant, clean
    item = {"title": "通用标题", "description": "通用简介", "tags": '["a"]',
            "cover_path": "/none.jpg", "dtime": 100,
            "platform_meta": '{"douyin":{"title":"抖音标题","tags":["x","y"],"dtime":200,"cover":"auto"}}'}
    v = variant(item, "douyin")
    assert v["title"] == "抖音标题" and v["tags"] == ["x", "y"] and v["dtime"] == 200
    assert v["cover_mode"] == "auto"
    assert variant(item, "bilibili")["title"] == "通用标题"
    m = clean({"douyin": {"title": "x", "bad": "drop", "tags": "a,b"}, "BAD!": {"title": "x"}})
    assert m == {"douyin": {"title": "x", "tags": ["a", "b"]}}


def test_rss_poll_inserts_and_filters(tmp_path, monkeypatch):
    from pipeline import rss_src
    db = mkdb(tmp_path)
    xml = """<rss><channel>
      <item><title>保留视频</title><link>https://www.youtube.com/watch?v=abc123XYZ</link><guid>g1</guid></item>
      <item><title>屏蔽视频</title><link>https://www.youtube.com/watch?v=def456XYZ</link><guid>g2</guid></item>
    </channel></rss>"""
    class R:
        text = xml
        def raise_for_status(self): pass
    monkeypatch.setattr(rss_src.httpx, "get", lambda *a, **kw: R())
    src = {"name": "feed1", "kind": "rss", "url": "https://feed", "line": "vlog",
           "keyword_blacklist": ["屏蔽"]}
    st = rss_src.poll(src, {"settings": {}}, db)
    assert st["found"] == 2 and st["new"] == 1 and st["skipped"] == 1
    rows = db.list_items(limit=10)
    assert len(rows) == 1 and rows[0]["platform"] == "youtube" and rows[0]["source_id"] == "abc123XYZ"


def test_rss_duration_parsing():
    from pipeline.rss_src import _parse_dur
    assert _parse_dur("3600") == 3600 and _parse_dur("12:30") == 750
    assert _parse_dur("1:02:30") == 3750 and _parse_dur("bad") == 0 and _parse_dur("") == 0
    xml = """<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
      xmlns:media="http://search.yahoo.com/mrss/"><channel>
      <item><title>A</title><link>https://x/a</link><itunes:duration>12:30</itunes:duration></item>
      <item><title>B</title><link>https://x/b</link><media:content url="https://x/b.mp4" duration="601"/></item>
      <item><title>C</title><link>https://x/c</link></item>
    </channel></rss>"""
    rows = _entries(xml)
    assert rows[0]["duration"] == 750 and rows[1]["duration"] == 601 and rows[2]["duration"] == 0


def test_rss_duration_filter_and_store(tmp_path, monkeypatch):
    # feed 带时长时: min/max_duration 过滤真正生效, 且时长入库喂质量打分
    from pipeline import rss_src
    db = mkdb(tmp_path)
    xml = """<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>
      <item><title>太短</title><link>https://www.youtube.com/watch?v=shortAA11</link>
        <itunes:duration>2:00</itunes:duration></item>
      <item><title>刚好</title><link>https://www.youtube.com/watch?v=goodAA112</link>
        <itunes:duration>10:00</itunes:duration></item>
      <item><title>无时长不过滤</title><link>https://www.youtube.com/watch?v=noneAA112</link></item>
    </channel></rss>"""
    class R:
        text = xml
        def raise_for_status(self): pass
    monkeypatch.setattr(rss_src.httpx, "get", lambda *a, **kw: R())
    src = {"name": "feed1", "kind": "rss", "url": "https://feed",
           "min_duration": 300, "max_duration": 1200}
    st = rss_src.poll(src, {"settings": {}}, db)
    assert st["found"] == 3 and st["new"] == 2 and st["skipped"] == 1
    rows = {r["source_id"]: r for r in db.list_items(limit=10)}
    assert rows["goodAA112"]["duration"] == 600 and rows["noneAA112"]["duration"] == 0


def test_import_url_dedup(tmp_path, monkeypatch):
    from pipeline import ingest
    db = mkdb(tmp_path)
    monkeypatch.setattr(ingest, "inspect_url", lambda url, cfg: {
        "platform": "youtube", "source_id": "u1", "source_url": url, "orig_title": "T"})
    cfg = {"settings": {}}
    r1 = ingest.import_url("https://x", cfg, db)
    r2 = ingest.import_url("https://x", cfg, db)
    assert r1["ok"] is True and r2["ok"] is False and r2["id"] == r1["id"]


def test_items_with_file_paths_filter(tmp_path):
    db = mkdb(tmp_path)
    a = db.insert_item({"source_name": "s", "line": "l", "platform": "youtube", "source_id": "a"})
    b = db.insert_item({"source_name": "s", "line": "l", "platform": "local", "source_id": "b"})
    db.update(a, file_path="/x/a.mp4")
    db.update(b, file_path="/x/b.mp4")
    assert [r["id"] for r in db.items_with_file_paths()] == [b, a]
    assert [r["id"] for r in db.items_with_file_paths(origin="local")] == [b]
