"""DB 层: 幂等入库/状态机/日计数。"""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline.db import DB  # noqa: E402


@pytest.fixture
def db(tmp_path):
    return DB(str(tmp_path / "t.db"))


def _add(db, sid="s1", plat="youtube"):
    return db.insert_item({"platform": plat, "source_id": sid,
                           "source_url": "u", "line": "vlog",
                           "orig_title": "o"})


def test_insert_idempotent(db):
    i1 = _add(db)
    assert i1 is not None
    assert _add(db) is None                      # UNIQUE(platform,source_id) 拦截
    assert _add(db, sid="s2") is not None        # 不同 source_id 可入
    assert len(db.list_items(status="new", limit=10)) == 2


def test_status_flow_and_counts(db):
    i = _add(db)
    db.set_status(i, "ready")
    db.mark_published(i, "BV1xx", "ok")
    it = db.get(i)
    assert it["status"] == "published" and it["bvid"] == "BV1xx"
    assert db.published_today() == 1
    assert db.counts()["published"] == 1


def test_platform_pub_counts(db):
    import json
    i = _add(db)
    db.mark_published(i, "BV1xx", "ok")
    db.update(i, extra_pub=json.dumps(
        {"kuaishou": {"ok": True}, "douyin": {"ok": False},
         "bilibili": {"ok": True, "bvid": "BV1xx"}}))
    i2 = _add(db, sid="s2")
    db.update(i2, extra_pub=json.dumps({"kuaishou": {"ok": True}}))
    c = db.platform_pub_counts()
    assert c["bilibili"] == [1, 0]            # bvid 计成功, extra_pub 去重不重复计
    assert c["kuaishou"] == [2, 0]
    assert c["douyin"] == [0, 1]


def test_downloaded_today(db):
    i = _add(db)
    db.update(i, downloaded_at=int(time.time()))
    manual = _add(db, sid="manual")
    db.update(manual, downloaded_at=int(time.time()), download_quota=0)
    assert db.downloaded_today() == 1          # 手动点名/片库下载不占自动批量额度


def test_dup_title_exists(db):
    """同人同标题判重: 集锦频道给不同视频重用同一标题的拦截依据。"""
    iid = db.insert_item({"platform": "youtube", "source_id": "v1", "source_url": "u",
                          "line": "relax", "orig_title": "ASMR Soap Carving Compilation",
                          "uploader": "Relajante Soap ASMR"})
    assert iid is not None
    assert db.dup_title_exists("Relajante Soap ASMR", "ASMR Soap Carving Compilation")
    assert db.dup_title_exists("relajante soap asmr", "asmr soap carving compilation")      # 大小写不敏感
    assert db.dup_title_exists("  Relajante Soap ASMR  ", "  ASMR Soap Carving Compilation  ")  # 首尾空白不敏感
    assert not db.dup_title_exists("Other Channel", "ASMR Soap Carving Compilation")        # 不同人同标题不算
    assert not db.dup_title_exists("", "ASMR Soap Carving Compilation")                     # 空人名不参与
    assert not db.dup_title_exists("Relajante Soap ASMR", "")                               # 空标题不参与
    assert not db.dup_title_exists("Relajante Soap ASMR", "Another Title")
    # 任何状态都算数——已跳过/已发布的同标题同样拦截(用户已消费/拒绝过)
    db.set_status(iid, "skipped")
    assert db.dup_title_exists("Relajante Soap ASMR", "ASMR Soap Carving Compilation")


def test_multi_status_query(db):
    i = _add(db)
    db.set_status(i, "failed")
    rows = db.list_items(status="ready,failed", limit=10)
    assert [r["id"] for r in rows] == [i]


def test_update_arbitrary_fields(db):
    i = _add(db)
    db.update(i, title="新标题", dtime=123)
    it = db.get(i)
    assert it["title"] == "新标题" and it["dtime"] == 123


def test_concurrent_reads_share_connection_safely(db):
    """共享连接上的并发读不能互相打断游标(曾致 /api/stats 约三成 500)。"""
    import threading
    for n in range(50):
        _add(db, sid=f"c{n}", plat="local")
    errs = []

    def reader():
        try:
            for _ in range(400):
                assert db.count_items(status="new", origin="local") == 50
                assert len(db.list_items(status="new", limit=100)) == 50
                assert db.counts()["new"] == 50
        except Exception as e:                   # noqa: BLE001
            errs.append(repr(e))

    def writer():
        try:
            for n in range(200):
                db.update(1, fail_reason=str(n))
        except Exception as e:                   # noqa: BLE001
            errs.append(repr(e))

    ts = [threading.Thread(target=reader) for _ in range(4)] + [threading.Thread(target=writer)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs, errs[:3]
