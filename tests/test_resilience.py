"""健壮性: 断网熔断/临时错误不判死、逐腿落盘、迁移、备份、搜索。"""
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import pytest
from yt_dlp.cookies import CookieLoadError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import downloader, errfmt, multipub, uploader  # noqa: E402
from pipeline.db import DB, MIGRATIONS  # noqa: E402

DNS_ERR = ("ERROR: [youtube] gqVNaKiGIJY: Unable to download API page: [Errno 8] nodename nor "
           "servname provided, or not known (caused by TransportError('[Errno 8] nodename nor "
           "servname provided, or not known'))")
BOT_ERR = ("ERROR: [youtube] x: Sign in to confirm you’re not a bot. This helps protect "
           "our community. Use --cookies-from-browser or --cookies for the authentication.")
HUMAN_ERR = ("ERROR: [youtube] x: Sign in to confirm you’re human. This helps protect "
             "our community from bots. Use --cookies-from-browser or --cookies for the authentication.")


@pytest.fixture
def db(tmp_path):
    return DB(str(tmp_path / "t.db"))


def _add(db, n=1, **kw):
    return [db.insert_item({"platform": "youtube", "source_id": f"s{i}-{id(kw)}",
                            "source_url": "u", "line": "relax",
                            "orig_title": f"t{i}", **kw}) for i in range(n)]


# ---------- 临时性错误判定 ----------

@pytest.mark.parametrize("msg,transient", [
    (DNS_ERR, True),
    ("Read timed out.", True),
    ("Connection reset by peer", True),
    ("HTTP Error 503: Service Unavailable", True),
    ("ERROR: [youtube] x: Sign in to confirm you’re not a bot", False),
    ("ERROR: [youtube] x: Premieres in 3 hours", False),
    ("ERROR: [youtube] x: Private video", False),
    ("Unable to download API page: HTTP Error 403: Forbidden", False),
    ("download produced no video file", False),
    ("", False),
])
def test_is_transient(msg, transient):
    assert errfmt.is_transient(msg) is transient


@pytest.mark.parametrize("msg", [BOT_ERR, HUMAN_ERR])
def test_youtube_botwall_detection_covers_wording_variants(msg):
    assert errfmt.is_youtube_botwall(msg) is True
    assert errfmt.is_youtube_botwall("ERROR: [youtube] x: Private video") is False


# ---------- 下载熔断 ----------

CFG = {"settings": {"precheck_before_download": False, "daily_download_limit": 0,
                    "min_free_gb": 0}}      # 单测关闭水位, 结果不依赖宿主机剩余磁盘


def test_network_outage_breaks_batch_and_keeps_items_queued(db, monkeypatch):
    """回归: 断网时一轮下载曾把 391 条全打成 failed。现在连续 3 条网络错误即中止,
    试过的留在 new 待重试, 没轮到的原封不动。"""
    ids = _add(db, 10)
    calls = []

    def boom(item, cfg):
        calls.append(item["id"])
        raise RuntimeError(DNS_ERR)
    monkeypatch.setattr(downloader, "download_item", boom)
    res = downloader.process_new_items(CFG, db)
    assert len(calls) == downloader._NET_BREAK == 3
    assert "本轮中止" in res[-1]["error"] and res[-1]["id"] is None
    assert db.counts() == {"new": 10}                       # 一条都没判死
    tried = [db.get(i) for i in calls]
    assert all(t["retries"] == 1 and "待重试" in t["fail_reason"] for t in tried)
    assert all(db.get(i)["retries"] == 0 for i in ids if i not in calls)


def test_whisper_device_is_part_of_model_cache_key(monkeypatch):
    """设置页改 whisper_device 必须热生效: 旧设备模型不能因缓存键缺设备而继续用。"""
    from types import SimpleNamespace
    from pipeline import subtitle
    calls = []

    class FakeWhisper:
        def __init__(self, name, device, compute_type, cpu_threads):
            calls.append((name, device, compute_type, cpu_threads))
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=FakeWhisper))
    monkeypatch.setattr(subtitle, "_apply_nice", lambda target: None)
    subtitle._model_cache.clear()
    try:
        cfg = {"subtitles": {"whisper_model": "tiny", "whisper_device": "cpu",
                             "whisper_profile": "balanced"}}
        subtitle._model(cfg); subtitle._model(cfg)
        assert len(calls) == 1 and calls[0][1] == "cpu"
        cfg["subtitles"]["whisper_device"] = "mps"
        subtitle._model(cfg)
        assert [c[1] for c in calls] == ["cpu", "mps"]
    finally:
        subtitle._model_cache.clear()


def test_manual_item_download_does_not_consume_daily_quota(db, tmp_path, monkeypatch):
    """文档语义锁定: 手动点名/勾选下载可越过额度, 且成功后也不占 downloaded_today。"""
    manual, auto = _add(db, 2)
    def fake_download(item, cfg):
        p = tmp_path / f"{item['id']}.mp4"; p.write_bytes(b"v")
        return {"file_path": str(p)}
    monkeypatch.setattr(downloader, "download_item", fake_download)
    from pipeline import assets, dubbing, metagen, subtitle
    monkeypatch.setattr(subtitle, "ensure_zh_subtitle", lambda item, cfg: {})
    monkeypatch.setattr(dubbing, "maybe_dub", lambda item, cfg: {})
    monkeypatch.setattr(assets, "refresh_item_asset", lambda *a, **k: {})
    monkeypatch.setattr(metagen, "maybe_gen_platform_meta", lambda *a, **k: {})
    meta = lambda item, cfg, db: {"title": "t", "desc": "", "tags": [], "tid": 0}

    downloader.process_new_items(CFG, db, metagen=meta, item_ids=[manual], ignore_cap=True)
    assert db.get(manual)["status"] == "ready"
    assert db.get(manual)["download_quota"] == 0
    assert db.downloaded_today() == 0

    downloader.process_new_items(CFG, db, metagen=meta)
    assert db.get(auto)["status"] == "ready"
    assert db.get(auto)["download_quota"] == 1
    assert db.downloaded_today() == 1

    # 同一天手动重下已按批量计费的稿件: 不新增占用, 但也不能把已发生额度退掉
    db.update(auto, status="new", file_path="", downloaded_at=int(time.time()))
    downloader.process_new_items(CFG, db, metagen=meta, item_ids=[auto], ignore_cap=True)
    assert db.get(auto)["download_quota"] == 1
    assert db.downloaded_today() == 1


def test_transient_item_fails_for_real_after_max_retries(db, monkeypatch):
    """"看着像网络错误"的坏稿不能永久堵队头: 单条累计 3 次才判 failed。"""
    (iid,) = _add(db, 1)
    monkeypatch.setattr(downloader, "download_item",
                        lambda item, cfg: (_ for _ in ()).throw(RuntimeError(DNS_ERR)))
    for expect in ("new", "new", "failed"):
        downloader.process_new_items(CFG, db, item_ids=[iid])
        assert db.get(iid)["status"] == expect
    assert "nodename" in db.get(iid)["fail_reason"]


def test_permanent_error_fails_immediately_and_does_not_trip_breaker(db, monkeypatch):
    ids = _add(db, 5)
    monkeypatch.setattr(downloader, "download_item",
                        lambda item, cfg: (_ for _ in ()).throw(
                            RuntimeError("ERROR: [youtube] x: Private video")))
    res = downloader.process_new_items(CFG, db)
    assert db.counts() == {"failed": 5} and len(res) == 5     # 全试完, 没熔断


def test_ready_inventory_cap_pauses_auto_download_but_manual_ignores(db, monkeypatch):
    (new_id,) = _add(db, 1, source_id="cap-new")
    (ready_id,) = _add(db, 1, source_id="cap-ready")
    db.update(ready_id, status="ready")
    calls = []
    monkeypatch.setattr(downloader, "download_item",
                        lambda item, cfg: (calls.append(item["id"]),
                                           (_ for _ in ()).throw(RuntimeError("Private video")))[1])
    cfg = {"settings": {"precheck_before_download": False, "daily_download_limit": 0,
                        "min_free_gb": 0, "download_ready_cap": 1}}
    res = downloader.process_new_items(cfg, db)
    assert calls == []
    assert db.get(new_id)["status"] == "new"
    assert "ready库存满" in res[0]["error"]
    downloader.process_new_items(cfg, db, item_ids=[new_id])
    assert calls == [new_id]


def test_ready_cap_ignores_nonpublishable_nonfocus_stock_in_exclusive_mode(db, monkeypatch):
    (new_id,) = _add(db, 1, source_id="cap-focus-new", line="sports")
    (ready_id,) = _add(db, 1, source_id="cap-nonfocus-ready", line="relax")
    db.update(ready_id, status="ready")
    calls = []
    monkeypatch.setattr(downloader, "download_item",
                        lambda item, cfg: (calls.append(item["id"]),
                                           (_ for _ in ()).throw(RuntimeError("Private video")))[1])
    cfg = {"settings": {"precheck_before_download": False, "daily_download_limit": 0,
                        "min_free_gb": 0, "download_ready_cap": 1,
                        "focus_lines": ["sports"], "focus_mode": "exclusive"}}
    downloader.process_new_items(cfg, db)
    assert calls == [new_id]


def test_ready_inventory_size_cap_pauses_auto_download(db, tmp_path, monkeypatch):
    (new_id,) = _add(db, 1, source_id="sizecap-new")
    (ready_id,) = _add(db, 1, source_id="sizecap-ready")
    fp = tmp_path / "ready.mp4"
    fp.write_bytes(b"0" * 2048)
    db.update(ready_id, status="ready", file_path=str(fp))
    calls = []
    monkeypatch.setattr(downloader, "download_item",
                        lambda item, cfg: (calls.append(item["id"]),
                                           (_ for _ in ()).throw(RuntimeError("Private video")))[1])
    cfg = {"settings": {"precheck_before_download": False, "daily_download_limit": 0,
                        "min_free_gb": 0, "download_ready_gb": 0.000001}}
    res = downloader.process_new_items(cfg, db)
    assert calls == []
    assert db.get(new_id)["status"] == "new"
    assert "GB" in res[0]["error"] and "ready库存满" in res[0]["error"]


def test_ready_inventory_cap_is_rechecked_inside_batch(db, tmp_path, monkeypatch):
    ids = _add(db, 2)
    (ready_id,) = _add(db, 1, source_id="midcap-ready")
    fp = tmp_path / "ready.mp4"
    fp.write_bytes(b"0" * 1000)
    db.update(ready_id, status="ready", file_path=str(fp))
    calls = []

    def fake_download(item, cfg):
        calls.append(item["id"])
        with fp.open("ab") as f:
            f.write(b"0" * 1100)                 # 第一条处理期间库存涨过闸门
        raise RuntimeError("Private video")
    monkeypatch.setattr(downloader, "download_item", fake_download)
    cfg = {"settings": {"precheck_before_download": False, "daily_download_limit": 0,
                        "min_free_gb": 0, "download_ready_gb": 1500 / (1 << 30)}}
    res = downloader.process_new_items(cfg, db)
    assert len(calls) == 1                       # 第二条没有继续吃库存
    remaining = next(i for i in ids if i != calls[0])
    assert db.get(remaining)["status"] == "new"
    assert any("停止本轮后续新稿" in r.get("error", "") for r in res)


def test_cleanup_stale_removes_orphans_and_old_failed_but_keeps_active_stock(db, tmp_path):
    (failed_id,) = _add(db, 1, source_id="cleanup-failed")
    (ready_id,) = _add(db, 1, source_id="cleanup-ready")
    dl = tmp_path / "downloads"
    for name in (str(failed_id), str(ready_id), "999999", "999998", "999997"):
        d = dl / name
        d.mkdir(parents=True)
        (d / "video.mp4").write_bytes(b"x" * 1024)
    clips = dl / str(failed_id) / "clips"
    clips.mkdir()
    (clips / "clip1.mp4").write_bytes(b"keep")
    oclips = dl / "999999" / "clips"
    oclips.mkdir()
    (oclips / "orphan-clip.mp4").write_bytes(b"unreachable")
    failed_fp = str(dl / str(failed_id) / "video.mp4")
    db.update(failed_id, status="failed", file_path=failed_fp, cover_path="cover.jpg")
    db.update(ready_id, status="ready", file_path=str(dl / str(ready_id) / "video.mp4"))
    old = time.time() - 8 * 86400
    for name in (str(failed_id), "999999"):
        tree = dl / name
        for p in [tree, *tree.rglob("*")]:
            os.utime(p, (old, old))
    os.utime(dl / "999997", (old, old))             # 目录很旧但文件刚写过: 仍算活跃残留
    cfg = {"settings": {"download_dir": str(dl)}}
    res = downloader.cleanup_stale(cfg, db, days=7)
    assert set(res["removed"]) == {failed_id, 999999}
    assert not (dl / str(failed_id) / "video.mp4").exists()
    assert (clips / "clip1.mp4").exists()          # 衍生剪辑资产按发布清理同一契约保留
    assert not (dl / "999999").exists()
    assert (dl / "999998").exists()                # 刚出现的孤儿目录不吃立即清理
    assert (dl / "999997").exists()                # 内容 mtime 新, 不被旧目录 mtime 误伤
    assert (dl / str(ready_id)).exists()
    assert db.get(failed_id)["file_path"] == "" and db.get(failed_id)["cover_path"] == ""
    assert downloader.cleanup_stale(cfg, db, days=7)["removed"] == []   # 只剩 clips 不重复报告


def test_youtube_botwall_breaks_batch_after_repeated_failures(db, monkeypatch):
    """YouTube 人机验证是出口/登录态级故障: 单条仍按确定性失败记账,
    但连续命中要中止本轮, 避免整队几百条都被同一环境问题刷成 failed。"""
    ids = _add(db, 10)
    calls = []

    def boom(item, cfg):
        calls.append(item["id"])
        raise RuntimeError(BOT_ERR)
    monkeypatch.setattr(downloader, "download_item", boom)
    res = downloader.process_new_items(CFG, db)
    assert len(calls) == downloader._BOT_BREAK == 3
    assert "YouTube" in res[-1]["error"] and "本轮中止" in res[-1]["error"]
    assert db.counts() == {"new": len(ids) - 3, "failed": 3}
    assert all(db.get(i)["status"] == "failed" for i in calls)
    assert all(db.get(i)["status"] == "new" for i in ids if i not in calls)


def test_botwall_breaker_streak_resets_on_other_failure(db, monkeypatch):
    """中间出现普通确定性失败说明 YouTube 至少还能返回条目级结果, 风控连击清零。"""
    _add(db, 6)
    n = {"i": 0}

    def mixed(item, cfg):
        n["i"] += 1
        raise RuntimeError(BOT_ERR if n["i"] % 3 else "ERROR: [youtube] x: Private video")
    monkeypatch.setattr(downloader, "download_item", mixed)
    res = downloader.process_new_items(CFG, db)
    assert n["i"] == 6 and all(r["id"] for r in res)
    assert db.counts() == {"failed": 6}


def test_botwall_streak_ignores_non_youtube_failures(db, monkeypatch):
    """混线队列里 B站/其他平台结果不能证明 YouTube 风控已恢复, 不应清零连击。"""
    ids = []
    for i in range(3):
        ids += _add(db, 1, source_id=f"yt{i}")
        if i < 2:
            ids += _add(db, 1, platform="bilibili", source_id=f"b{i}", line="other")
    ids += _add(db, 5)
    calls = []

    def mixed(item, cfg):
        calls.append((item["id"], item["platform"]))
        if item["platform"] == "youtube":
            raise RuntimeError(BOT_ERR)
        raise RuntimeError("ERROR: [bilibili] x: video not found")
    monkeypatch.setattr(downloader, "download_item", mixed)
    res = downloader.process_new_items(CFG, db, item_ids=ids)
    assert len(calls) == 5       # yt/bili/yt/bili/yt 后第三次 YouTube botwall 触发熔断
    assert "本轮中止" in res[-1]["error"]
    assert db.counts()["failed"] == 5
    assert db.counts()["new"] == len(ids) - 5


def test_cookie_load_failure_aborts_without_mass_failing_queue(db, monkeypatch):
    """浏览器名/钥匙串授权错误是环境级故障: 首条即中止, 全部留队。"""
    ids = _add(db, 6)
    calls = []

    def boom(item, cfg):
        calls.append(item["id"])
        raise CookieLoadError("failed to load cookies")
    monkeypatch.setattr(downloader, "download_item", boom)
    res = downloader.process_new_items(CFG, db)
    assert len(calls) == 1
    assert "浏览器登录态读取失败" in res[-1]["error"] and "本轮中止" in res[-1]["error"]
    assert db.counts() == {"new": len(ids)}


def test_zero_min_free_gb_disables_waterline():
    """显式 0 是关闭水位, 不能被 `or 10` 吃成默认值。"""
    assert downloader.min_free_gb({"settings": {}}) == 10
    assert downloader.min_free_gb({"settings": {"min_free_gb": 0}}) == 0
    assert downloader._disk_low_message({"settings": {"min_free_gb": 0}}) == ""


def test_disk_waterline_aborts_before_download_and_keeps_queue(db, tmp_path):
    """磁盘水位不足是环境级闸门: 不进入逐条下载, 更不能把整队刷成 failed。"""
    ids = _add(db, 6)
    cfg = {"settings": {"precheck_before_download": False, "daily_download_limit": 0,
                        "download_dir": str(tmp_path / "dl"), "min_free_gb": 10 ** 9}}
    res = downloader.process_new_items(cfg, db, item_ids=ids)
    assert not (tmp_path / "dl").exists()       # 水位闸门必须在建目录/联网下载前生效
    assert len(res) == 1 and res[0]["id"] is None
    assert "磁盘剩余" in res[0]["error"] and "本轮中止" in res[0]["error"]
    assert db.counts() == {"new": len(ids)}
    first = db.get(ids[0])
    assert first["retries"] == 0 and "条目留队" in first["fail_reason"]
    assert all(not db.get(i)["fail_reason"] for i in ids[1:])


def test_disk_low_midbatch_aborts_without_mass_failing_queue(db, monkeypatch):
    """批处理途中磁盘跌破水位(或有并发写入)同样首条中止, 后续条目原样留队。"""
    ids = _add(db, 6)
    calls = []

    def boom(item, cfg):
        calls.append(item["id"])
        raise downloader.DiskLowError("磁盘剩余 8GB < 10GB，先清理再下")
    monkeypatch.setattr(downloader, "download_item", boom)
    res = downloader.process_new_items(CFG, db)
    assert len(calls) == 1
    assert "本轮中止" in res[-1]["error"] and res[-1]["id"] is None
    assert db.counts() == {"new": len(ids)}
    assert all(db.get(i)["retries"] == 0 for i in ids)


def test_poll_source_invalid_cookies_browser_is_source_error_not_crash(db):
    src = {"name": "s", "url": "https://www.youtube.com/@x", "kind": "youtube"}
    out = downloader.poll_source(src, {"settings": {"cookies_browser": "netscape"}}, db)
    assert "不支持的 cookies_browser" in out["error"]


def test_breaker_streak_resets_on_non_network_result(db, monkeypatch):
    """网络错误不连续(中间夹着别的结果)不熔断。"""
    _add(db, 6)
    n = {"i": 0}

    def flaky(item, cfg):
        n["i"] += 1
        raise RuntimeError(DNS_ERR if n["i"] % 3 else "Private video")
    monkeypatch.setattr(downloader, "download_item", flaky)
    res = downloader.process_new_items(CFG, db)
    assert n["i"] == 6 and all(r["id"] for r in res)


# ---------- 逐腿落盘 ----------

def test_publish_all_emits_each_leg_as_it_finishes(monkeypatch):
    cfg = {"settings": {}, "extra_platforms": {"kuaishou": {"enabled": True},
                                                "tencent": {"enabled": True},
                                                "douyin": {"enabled": True}}}
    monkeypatch.setattr(multipub, "logged_in", lambda c, p: p != "douyin")
    seen_at_call = []
    got = []

    def fake_publish_to(p, item, cfg, timeout=1800):
        seen_at_call.append([r["platform"] for r in got])   # 上一条腿此刻必须已回调
        return {"platform": p, "name": p, "ok": True, "msg": "ok"}
    monkeypatch.setattr(multipub, "publish_to", fake_publish_to)
    out = multipub.publish_all({"id": 1}, cfg, on_result=got.append)
    assert [r["platform"] for r in out] == ["kuaishou", "tencent", "douyin"]
    assert seen_at_call == [[], ["kuaishou"]]
    assert got[-1]["ok"] is False and "未登录" in got[-1]["msg"]


def test_leg_saver_persists_before_next_leg(db):
    """模拟: 快手成功后进程被杀——库里必须已经有快手成功的账。"""
    (iid,) = _add(db, 1)
    results = {"bilibili": {"ok": None, "name": "B站", "msg": "未勾选"}}
    save = uploader._leg_saver(iid, db, results)
    save({"platform": "kuaishou", "name": "快手", "ok": True, "msg": "ok", "cover": True})
    stored = json.loads(db.get(iid)["extra_pub"])          # 第二条腿还没跑
    assert stored["kuaishou"] == {"ok": True, "name": "快手", "cover": True}
    save({"platform": "tencent", "name": "视频号", "ok": False, "msg": "超时: x"})
    stored = json.loads(db.get(iid)["extra_pub"])
    assert stored["kuaishou"]["ok"] is True and stored["tencent"]["msg"] == "超时: x"
    att = db.attempts(iid)
    assert [(a["platform"], a["ok"], a["cover"]) for a in att] == \
        [("tencent", 0, None), ("kuaishou", 1, 1)]
    assert att[0]["msg"] == "超时: x" and att[1]["msg"] == ""


def test_publish_survives_crash_between_legs(db, monkeypatch, tmp_path):
    """端到端: sau-only 稿件投到第二条腿时崩溃 → 重试只补投没成功的平台。"""
    cfg = {"settings": {"precheck_before_download": False, "daily_upload_limit": 99},
           "extra_platforms": {"kuaishou": {"enabled": True}, "tencent": {"enabled": True}}}
    (iid,) = _add(db, 1)
    v = tmp_path / "v.mp4"; v.write_bytes(b"x")
    c = tmp_path / "c.jpg"
    from PIL import Image
    Image.new("RGB", (640, 360), (200, 200, 200)).save(c)
    db.update(iid, status="ready", title="标题", file_path=str(v), cover_path=str(c),
              pub_platforms=json.dumps(["kuaishou", "tencent"]))
    monkeypatch.setattr(multipub, "logged_in", lambda c, p: True)
    from pipeline import precheck
    monkeypatch.setattr(precheck, "check_collision", lambda *a, **k: None)
    legs = []

    def crashy(p, item, cfg, timeout=1800):
        legs.append(p)
        if p == "tencent" and legs.count("tencent") == 1:
            raise KeyboardInterrupt            # 进程被杀(非 Exception, 一路冒出去)
        return {"platform": p, "name": p, "ok": True, "msg": "ok"}
    monkeypatch.setattr(multipub, "publish_to", crashy)
    with pytest.raises(KeyboardInterrupt):
        uploader.publish(iid, cfg, db)
    assert json.loads(db.get(iid)["extra_pub"])["kuaishou"]["ok"] is True
    uploader.publish(iid, cfg, db)
    assert legs == ["kuaishou", "tencent", "tencent"]        # 快手没被重投
    assert db.get(iid)["status"] == "published"


def test_same_day_republish_does_not_consume_daily_quota(db, monkeypatch, tmp_path):
    """#7655 回归: 已计入今日额度的 published 条目补投未完成平台,
    不会再让「今日发布条目数」+1, 不应被 4/4 这类已满水位误拦。
    全新条目仍照常受限额。"""
    cfg = {"settings": {"precheck_before_download": False, "daily_upload_limit": 1},
           "extra_platforms": {"kuaishou": {"enabled": True}, "tencent": {"enabled": True}}}
    (iid,) = _add(db, 1)
    v = tmp_path / "v.mp4"; v.write_bytes(b"x")
    c = tmp_path / "c.jpg"
    from PIL import Image
    Image.new("RGB", (640, 360), (200, 200, 200)).save(c)
    db.update(iid, status="ready", title="标题", file_path=str(v), cover_path=str(c),
              pub_platforms=json.dumps(["kuaishou", "tencent"]),
              extra_pub=json.dumps({"kuaishou": {"ok": True, "name": "快手"}}))
    db.mark_published(iid, "", "首轮B站外补投")     # 今天已占 1/1
    monkeypatch.setattr(multipub, "logged_in", lambda c, p: True)
    legs = []

    def ok_leg(p, item, cfg, timeout=1800):
        legs.append(p)
        return {"platform": p, "name": p, "ok": True, "msg": "ok"}
    monkeypatch.setattr(multipub, "publish_to", ok_leg)
    uploader.publish(iid, cfg, db)
    assert legs == ["tencent"]                      # 只补投缺的平台, 未被 1/1 拦下

    (fresh,) = _add(db, 1, source_id="fresh-id", source_url="fresh-url")
    db.update(fresh, status="ready", title="新稿", file_path=str(v), cover_path=str(c),
              pub_platforms=json.dumps(["tencent"]))
    with pytest.raises(uploader.PublishError, match="每日投稿上限"):
        uploader.publish(fresh, cfg, db)            # 新稿仍占额度, 不能借道放行


def test_failed_sau_retry_keeps_published(db, monkeypatch, tmp_path):
    """回归: 已有成功腿的 published 条目补投全败, 不得降级回 failed。
    (#10 实测踩过: B站/抖音已发, 快手+视频号补投全败后条目被标 failed)"""
    cfg = {"settings": {"precheck_before_download": False, "daily_upload_limit": 99},
           "extra_platforms": {"kuaishou": {"enabled": True}, "tencent": {"enabled": True}}}
    (iid,) = _add(db, 1)
    v = tmp_path / "v.mp4"; v.write_bytes(b"x")
    c = tmp_path / "c.jpg"
    from PIL import Image
    Image.new("RGB", (640, 360), (200, 200, 200)).save(c)
    db.update(iid, status="published", title="标题", file_path=str(v), cover_path=str(c),
              pub_platforms=json.dumps(["kuaishou", "tencent"]),
              extra_pub=json.dumps({"kuaishou": {"ok": True, "name": "快手"}}))
    monkeypatch.setattr(multipub, "logged_in", lambda c, p: True)
    monkeypatch.setattr(multipub, "publish_to",
                        lambda p, item, cfg, timeout=1800:
                        {"platform": p, "name": p, "ok": False, "msg": "卡死"})
    with pytest.raises(uploader.PublishError, match="保持 published"):
        uploader.publish(iid, cfg, db)
    assert db.get(iid)["status"] == "published"


def test_reconcile_pipeline_shared_by_web_and_cli(db, tmp_path):
    """CLI/Web 共用一个调和实现: 全平台已投完的 published 残留文件要补删。"""
    root = tmp_path / "downloads"
    item_dir = root / "1"; item_dir.mkdir(parents=True)
    video = item_dir / "video.mp4"; video.write_bytes(b"v")
    (iid,) = _add(db, 1)
    assert iid == 1
    db.update(iid, status="published", file_path=str(video), bvid="BV1x")
    (stuck,) = _add(db, 1, source_id="stuck")
    db.update(stuck, status="downloaded")
    cfg = {"settings": {"download_dir": str(root), "delete_after_publish": True}}
    out = uploader.reconcile_pipeline(cfg, db)
    assert out["orphans"] == [iid] and out["stuck_downloaded"] == [stuck]
    assert not video.exists() and not db.get(iid)["file_path"]

    # 片库分集的本地文件是本地播放资产: series_keep_files 默认保留, 调和绝不能当残留清掉
    sid = db.insert_series("某剧")
    (ep,) = _add(db, 1, source_id="series-ep")
    ep_dir = root / str(ep); ep_dir.mkdir(parents=True)
    ep_video = ep_dir / "video.mp4"; ep_video.write_bytes(b"ep")
    db.update(ep, series_id=sid, status="published", file_path=str(ep_video), bvid="BV1ep")
    out = uploader.reconcile_pipeline(cfg, db)
    assert ep in out["kept_series"] and ep not in out["orphans"]
    assert ep_video.exists() and db.get(ep)["file_path"] == str(ep_video)


# ---------- 迁移 / 备份 / 搜索 ----------

def test_migrations_upgrade_legacy_db(tmp_path):
    """老库(无 user_version、无新列/新表)打开即升级, 数据不丢; 再开一次幂等。"""
    p = tmp_path / "old.db"
    con = sqlite3.connect(p)
    con.executescript("""CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_name TEXT NOT NULL, line TEXT NOT NULL, platform TEXT DEFAULT '',
        source_id TEXT NOT NULL, source_url TEXT DEFAULT '', orig_title TEXT DEFAULT '',
        orig_desc TEXT DEFAULT '', uploader TEXT DEFAULT '', duration REAL DEFAULT 0,
        upload_date TEXT DEFAULT '', status TEXT DEFAULT 'new', fail_reason TEXT DEFAULT '',
        file_path TEXT DEFAULT '', cover_path TEXT DEFAULT '', subtitle_path TEXT DEFAULT '',
        title TEXT DEFAULT '', description TEXT DEFAULT '', tags TEXT DEFAULT '[]',
        tid INTEGER DEFAULT 0, bvid TEXT DEFAULT '', pub_log TEXT DEFAULT '',
        created_at INTEGER, updated_at INTEGER, published_at INTEGER,
        UNIQUE(platform, source_id));
        INSERT INTO items (source_name, line, source_id, orig_title) VALUES ('s','relax','x1','旧数据');""")
    con.commit(); con.close()
    for _ in range(2):
        d = DB(str(p))
        it = d.list_items()[0]
        assert it["orig_title"] == "旧数据" and it["retries"] == 0 and it["stats"] == ""
        assert it["download_quota"] == 1       # 老库无法追溯手动/自动来源, 保守计入额度
        assert d.conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
        d.add_attempt(it["id"], "kuaishou", True)
        d.conn.close()


def test_backup_is_consistent_snapshot(db, tmp_path):
    _add(db, 3)
    dst = tmp_path / "b.db"
    db.backup(str(dst))
    con = sqlite3.connect(dst)
    assert con.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 3
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_search_whole_table_and_escapes_wildcards(db):
    ids = _add(db, 150)
    db.update(ids[0], title="金枪鱼解体秀")              # 最老的一条: 分页第 2 页之后
    db.update(ids[1], uploader="100%_real")
    assert [r["id"] for r in db.list_items(q="金枪鱼", limit=100)] == [ids[0]]
    assert db.count_items(q="金枪鱼") == 1 and db.count_items() == 150
    assert db.count_items(q="100%_r") == 1
    assert db.count_items(q="%") == 1                    # % 是字面量, 不是通配
    assert db.count_items(q="_") == 1
    assert db.count_items(status="new", line="relax", q="t14") == 11   # t14, t140..t149


# ---------- 首映留队 ----------

def test_premiere_stays_queued_with_wider_retry_window(db, monkeypatch):
    """首映未开播: 不是失败也不是网络问题——留队等播出, 窗口放宽到 5 次,
    第 5 次仍没播才判 failed(首播常在数小时~1天后, 3 次窗口等不到)。"""
    (iid,) = _add(db, 1)
    monkeypatch.setattr(downloader, "download_item",
                        lambda item, cfg: (_ for _ in ()).throw(
                            RuntimeError("ERROR: [youtube] x: Premieres in 3 hours")))
    for round_no, expect in enumerate(("new", "new", "new", "new", "failed"), 1):
        downloader.process_new_items(CFG, db, item_ids=[iid])
        it = db.get(iid)
        assert it["status"] == expect
        if expect == "new":     # 留队期间 retries 逐轮爬升, fail_reason 标出宽窗口进度
            assert it["retries"] == round_no
            assert f"首映未开播待重试({round_no}/{downloader._MAX_PREMIERE_RETRIES})" in it["fail_reason"]
    assert "Premieres" in db.get(iid)["fail_reason"]        # 判死后原因留给人工判断


def test_premiere_reason_tagged_and_no_breaker_tripped(db, monkeypatch):
    """整队都是首映也不熔断: 不计网络连击不计风控连击, fail_reason 标明首映待重试。"""
    ids = _add(db, 6)
    monkeypatch.setattr(downloader, "download_item",
                        lambda item, cfg: (_ for _ in ()).throw(
                            RuntimeError("ERROR: [youtube] x: Premieres in 3 hours")))
    res = downloader.process_new_items(CFG, db)
    assert len(res) == 6 and all(r["id"] for r in res)          # 没熔断, 全试完
    assert db.counts() == {"new": 6}                            # 一条都没判死
    assert all("首映未开播" in db.get(i)["fail_reason"] for i in ids)
    assert all(db.get(i)["retries"] == 1 for i in ids)


# ---------- 轮询水位控制 ----------

def _poll_cfg(sources, **settings):
    return {"settings": settings,
            "sources": [{"name": n, "url": "https://www.youtube.com/@x", "line": ln,
                         "enabled": True} for n, ln in sources]}


def _fake_poll(monkeypatch, new_per_call=1):
    caps = {}

    def fake(src, c, d):
        caps[src["name"]] = src.get("limit")
        return {"source": src["name"], "found": new_per_call, "new": new_per_call,
                "skipped": 0, "error": ""}
    monkeypatch.setattr(downloader, "poll_source", fake)
    return caps


def test_poll_line_cap_satiated_line_takes_break(db, monkeypatch):
    """单线待下载达到水位线(默认4)该线本轮休渔——高产线不能挤占其他线的多样性。"""
    for i in range(4):
        _add(db, 1, source_id=f"rl{i}", line="relax")          # relax 已满 4 条
    _fake_poll(monkeypatch)
    out = downloader.poll_all(_poll_cfg([("s1", "relax"), ("s2", "gaming")],
                                        poll_line_queue_cap=4), db)
    assert "线水位满" in out[0]["note"] and out[0]["new"] == 0
    assert not out[0]["error"]                                  # 休渔是调度结果, 不是源故障
    assert out[1]["new"] == 1 and not out[1]["error"]          # 别的线照常


def test_poll_line_cap_clamps_batch_to_remaining_room(db, monkeypatch):
    """线内已有 3 条/水位 4: 源配额再宽, 本批也最多补 1 条空间。"""
    _add(db, 3, line="relax")
    caps = _fake_poll(monkeypatch)
    downloader.poll_all(_poll_cfg([("s1", "relax")],
                                  poll_line_queue_cap=4, poll_limit=15), db)
    assert caps["s1"] == 1


def test_poll_line_cap_accounts_new_items_within_round(db, monkeypatch):
    """同一线多个源: 第一个源灌满水位后, 同线后面的源本轮跟着休渔。"""
    _fake_poll(monkeypatch, new_per_call=2)
    out = downloader.poll_all(_poll_cfg([("s1", "relax"), ("s2", "relax")],
                                        poll_line_queue_cap=2), db)
    assert out[0]["new"] == 2
    assert "线水位满" in out[1]["note"] and not out[1]["error"]


def test_poll_total_cap_is_global_backstop(db, monkeypatch):
    """总水位(默认0=关)开了就是总闸: 满了所有线一起休渔。"""
    _add(db, 5, line="relax")
    _fake_poll(monkeypatch)
    out = downloader.poll_all(_poll_cfg([("s1", "gaming"), ("s2", "food")],
                                        poll_line_queue_cap=0, poll_queue_cap=5), db)
    assert all("总水位满" in o["note"] and not o["error"] for o in out)


def test_poll_caps_zero_means_unlimited(db, monkeypatch):
    """两级水位都关=旧行为: 队列再深也照常轮询。"""
    _add(db, 30, line="relax")
    _fake_poll(monkeypatch)
    out = downloader.poll_all(_poll_cfg([("s1", "relax")],
                                        poll_line_queue_cap=0, poll_queue_cap=0), db)
    assert out[0]["new"] == 1 and not out[0]["error"]


def test_poll_source_limit_key_resolution(db, monkeypatch):
    """源级限量键: limit 是正典(UI/文档都写它), poll_limit 作别名兜底——
    与全局设置同形, 手写容易混, 静默失效过(37 个源写了死键)。"""
    cap = {}

    class FakeYDL:
        def __init__(self, opts):
            cap.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=False):
            return {"entries": []}
    monkeypatch.setattr(downloader, "YoutubeDL", FakeYDL)
    base = {"name": "s", "url": "https://www.youtube.com/@x", "line": "gaming"}
    cfg = {"settings": {"poll_limit": 15}}

    downloader.poll_source({**base, "limit": 3}, cfg, db)
    assert cap["playlistend"] == 3                       # 正典键
    downloader.poll_source({**base, "poll_limit": 2}, cfg, db)
    assert cap["playlistend"] == 2                       # 别名兜底
    downloader.poll_source({**base, "limit": 5, "poll_limit": 2}, cfg, db)
    assert cap["playlistend"] == 5                       # 并存正典优先
    downloader.poll_source(base, cfg, db)
    assert cap["playlistend"] == 15                      # 都没有才落全局


def test_poll_source_level_limit_feeds_water_clamp(db, monkeypatch):
    """水位钳制读同一套键: 别名 poll_limit 的源在门内也被正确节水。"""
    caps = _fake_poll(monkeypatch)
    cfg = {"settings": {"poll_line_queue_cap": 10, "poll_limit": 15},
           "sources": [
               {"name": "a", "url": "u", "line": "gaming", "enabled": True, "limit": 3},
               {"name": "b", "url": "u", "line": "gaming", "enabled": True, "poll_limit": 2},
           ]}
    downloader.poll_all(cfg, db)
    assert caps["a"] == 3 and caps["b"] == 2


def test_poll_total_cap_prioritizes_shallower_lines(db, monkeypatch):
    """总闸开启时的补水顺序不是 yaml 固定序: 深线让浅水线先补, 防队列头部垄断。"""
    for i in range(3):
        _add(db, 1, source_id=f"deep{i}", line="relax")       # relax 已有 3 条
    order = []

    def fake(src, c, d):
        order.append(src["name"])
        return {"source": src["name"], "found": 1, "new": 1, "skipped": 0, "error": ""}
    monkeypatch.setattr(downloader, "poll_source", fake)
    cfg = _poll_cfg([("deep", "relax"), ("shallow", "gaming")],
                    poll_line_queue_cap=10, poll_queue_cap=20)
    downloader.poll_all(cfg, db)
    assert order == ["shallow", "deep"]


def test_interrupted_downloaded_items_resume_before_new_queue(db, monkeypatch):
    """进程重启后 downloaded 中途态必须先续跑: 已下载/转写投入不能排在高分新片后面。"""
    (half,) = _add(db, 1, source_id="half", line="making", view_count=100, duration=3600)
    (fresh,) = _add(db, 1, source_id="fresh", line="gaming", view_count=1_000_000, duration=600)
    db.set_status(half, "downloaded")
    calls = []
    monkeypatch.setattr(downloader, "download_item",
                        lambda item, cfg: (calls.append(item["id"]),
                                           (_ for _ in ()).throw(RuntimeError("Private video")))[1])
    downloader.process_new_items({"settings": {"precheck_before_download": False,
                                                "daily_download_limit": 0,
                                                "min_free_gb": 0,
                                                "download_mix_lines": True}}, db)
    assert calls[0] == half and fresh in calls


def test_focus_total_cap_ignores_nonfocus_backlog_for_focus_lines(db, monkeypatch):
    """非聚焦库存顶住总水位时，聚焦线仍可补水；非聚焦线仍受总闸控制。"""
    _add(db, 5, line="relax")
    _fake_poll(monkeypatch)
    cfg = _poll_cfg([("sport_src", "sports"), ("relax_src", "relax")],
                    poll_line_queue_cap=0, poll_queue_cap=5,
                    focus_lines=["sports"], focus_mode="priority")
    out = downloader.poll_all(cfg, db)
    by_src = {o["source"]: o for o in out}
    assert by_src["sport_src"]["new"] == 1
    assert "总水位满" in by_src["relax_src"]["note"] and not by_src["relax_src"]["error"]


def test_focus_exclusive_skips_nonfocus_sources_even_without_caps(db, monkeypatch):
    _fake_poll(monkeypatch)
    cfg = _poll_cfg([("sport_src", "sports"), ("relax_src", "relax")],
                    poll_line_queue_cap=0, poll_queue_cap=0,
                    focus_lines=["sports"], focus_mode="exclusive")
    out = downloader.poll_all(cfg, db)
    by_src = {o["source"]: o for o in out}
    assert by_src["sport_src"]["new"] == 1
    assert "非聚焦线" in by_src["relax_src"]["note"] and not by_src["relax_src"]["error"]


def test_process_priority_puts_focus_before_high_score_nonfocus(db, monkeypatch):
    (other,) = _add(db, 1, source_id="other", line="relax", view_count=1_000_000, duration=600)
    (focus,) = _add(db, 1, source_id="focus", line="sports", view_count=10, duration=600)
    calls = []
    monkeypatch.setattr(downloader, "download_item",
                        lambda item, cfg: (calls.append(item["id"]),
                                           (_ for _ in ()).throw(RuntimeError("Private video")))[1])
    cfg = {"settings": {"precheck_before_download": False, "daily_download_limit": 0,
                        "min_free_gb": 0, "focus_lines": ["sports"], "focus_mode": "priority"}}
    downloader.process_new_items(cfg, db)
    assert calls and calls[0] == focus and other in calls


def test_process_exclusive_automatic_batch_filters_nonfocus(db, monkeypatch):
    (other,) = _add(db, 1, source_id="other2", line="relax", view_count=1_000_000, duration=600)
    (focus,) = _add(db, 1, source_id="focus2", line="sports", view_count=10, duration=600)
    calls = []
    monkeypatch.setattr(downloader, "download_item",
                        lambda item, cfg: (calls.append(item["id"]),
                                           (_ for _ in ()).throw(RuntimeError("Private video")))[1])
    cfg = {"settings": {"precheck_before_download": False, "daily_download_limit": 0,
                        "min_free_gb": 0, "focus_lines": ["sports"], "focus_mode": "exclusive"}}
    downloader.process_new_items(cfg, db)
    assert calls == [focus]
    assert db.get(other)["status"] == "new"          # 留在库里，不被自动批处理吃掉


def test_poll_sources_are_requested_focus_first_in_priority_mode(db, monkeypatch):
    _fake_poll(monkeypatch)
    cfg = _poll_cfg([("relax_src", "relax"), ("sport_src", "sports")],
                    poll_line_queue_cap=0, poll_queue_cap=0,
                    focus_lines=["sports"], focus_mode="priority")
    out = downloader.poll_all(cfg, db)
    assert [o["source"] for o in out] == ["sport_src", "relax_src"]


# ---------- 同人同标题自动跳过(集锦/连载频道重用标题) ----------

def _fake_ydl(monkeypatch, info):
    class FakeYDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=False):
            return info
    monkeypatch.setattr(downloader, "YoutubeDL", FakeYDL)


def _seed_compilation(db):
    return db.insert_item({"platform": "youtube", "source_id": "oldep1", "source_url": "u",
                           "line": "relax", "orig_title": "ASMR Soap Carving Compilation",
                           "uploader": "Relajante Soap ASMR"})


def test_poll_skips_same_uploader_same_title(db, monkeypatch):
    """视频号全新但同人同标题已在库 → 重用标题的重复内容, 自动跳过不入队。"""
    _seed_compilation(db)
    info = {"extractor": "youtube:tab", "uploader": "Relajante Soap ASMR",
            "entries": [
                {"id": "newep2x", "title": "ASMR Soap Carving Compilation"},   # 同标题新视频 → 跳过
                {"id": "fresh01", "title": "A Totally Different Video"},       # 新标题 → 入队
            ]}
    _fake_ydl(monkeypatch, info)
    stats = downloader.poll_source({"name": "s1", "line": "relax", "url": "https://x"},
                                   {"settings": {}}, db)
    assert stats["new"] == 1 and stats["skipped"] == 1
    assert db.find_source("youtube", "newep2x") is None
    assert db.find_source("youtube", "fresh01") is not None


def test_poll_reencounter_same_video_not_counted_as_skipped(db, monkeypatch):
    """同一视频再遇(视频号已在库)是正常轮询噪音: 不入队也不算 skipped, 统计口径不被污染。"""
    db.insert_item({"platform": "youtube", "source_id": "same1", "source_url": "u",
                    "line": "relax", "orig_title": "Weekly Show", "uploader": "Ch"})
    _fake_ydl(monkeypatch, {"extractor": "youtube:tab", "uploader": "Ch",
                            "entries": [{"id": "same1", "title": "Weekly Show"}]})
    stats = downloader.poll_source({"name": "s1", "line": "relax", "url": "https://x"},
                                   {"settings": {}}, db)
    assert stats["new"] == 0 and stats["skipped"] == 0


def test_poll_same_title_other_uploader_not_blocked(db, monkeypatch):
    """不同UP主的同标题是不同内容(撞名/搬运是另一问题), 不能误伤。"""
    _seed_compilation(db)
    _fake_ydl(monkeypatch, {"extractor": "youtube:tab", "uploader": "Another Channel",
                            "entries": [{"id": "otherv1", "title": "ASMR Soap Carving Compilation"}]})
    stats = downloader.poll_source({"name": "s1", "line": "relax", "url": "https://x"},
                                   {"settings": {}}, db)
    assert stats["new"] == 1 and stats["skipped"] == 0


def test_rss_poll_skips_same_uploader_same_title(db, monkeypatch):
    """RSS 链路与频道订阅同口径: 同人同标题跳过。"""
    from pipeline import rss_src
    _seed_compilation(db)
    xml = """<?xml version="1.0"?><rss version="2.0"><channel>
      <item><title>ASMR Soap Carving Compilation</title><link>https://www.youtube.com/watch?v=newep9x</link><author>Relajante Soap ASMR</author></item>
      <item><title>Fresh Other One</title><link>https://www.youtube.com/watch?v=fresh9xyz</link><author>Relajante Soap ASMR</author></item>
    </channel></rss>"""

    class R:
        text = xml

        def raise_for_status(self):
            pass
    monkeypatch.setattr(rss_src.httpx, "get", lambda *a, **k: R())
    stats = rss_src.poll({"name": "r1", "line": "relax", "url": "https://feed"},
                         {"settings": {}}, db)
    assert stats["new"] == 1 and stats["skipped"] == 1
    assert db.find_source("youtube", "newep9x") is None
    assert db.find_source("youtube", "fresh9xyz") is not None
