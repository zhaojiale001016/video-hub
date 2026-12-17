"""任务控制: 协作式终止/跳过当前条目/子进程登记 + 任务操作端点。"""
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline import jobctl, progress  # noqa: E402


@pytest.fixture(autouse=True)
def _installed():
    jobctl.install()
    yield
    jobctl.bind(None)


def _in_job(ctl, fn):
    """在绑定了 ctl 的线程里跑 fn, 返回 (线程, 结果盒)。"""
    box = {}

    def run():
        jobctl.bind(ctl)
        try:
            box["ret"] = fn()
        except BaseException as e:          # noqa: BLE001
            box["exc"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, box


def test_checkpoint_noop_outside_job():
    jobctl.checkpoint(1)
    assert not jobctl.stop_requested()
    with jobctl.shield():
        pass
    assert subprocess.run([sys.executable, "-c", "print(1)"], capture_output=True).returncode == 0


def test_cancel_kills_subprocess_and_raises_cancelled():
    ctl = jobctl.Ctl("j", "download")
    t, box = _in_job(ctl, lambda: subprocess.run([sys.executable, "-c", "import time; time.sleep(60)"]))
    time.sleep(0.5)
    t0 = time.time()
    ctl.request_cancel()
    t.join(10)
    assert not t.is_alive() and time.time() - t0 < 8
    assert isinstance(box.get("exc"), jobctl.JobCancelled)      # 不是 CalledProcessError/普通失败


def test_safe_cancel_waits_for_shielded_leg_force_interrupts():
    ctl = jobctl.Ctl("j", "publish:1")

    def leg():
        with jobctl.shield():
            subprocess.run([sys.executable, "-c", "import time; time.sleep(1.5)"])
            jobctl.checkpoint()             # 区内检查点: 安全终止不打断
        return "leg-done"
    t, box = _in_job(ctl, leg)
    time.sleep(0.4)
    ctl.request_cancel()                    # 安全终止: 上传腿跑完
    t.join(10)
    assert box.get("ret") == "leg-done" and ctl.stop_requested()

    ctl2 = jobctl.Ctl("j2", "publish:2")

    def leg2():
        with jobctl.shield():
            subprocess.run([sys.executable, "-c", "import time; time.sleep(60)"])
    t2, box2 = _in_job(ctl2, leg2)
    time.sleep(0.4)
    ctl2.request_cancel(force=True)         # 强制终止: 区内进程也杀
    t2.join(10)
    assert not t2.is_alive() and isinstance(box2.get("exc"), jobctl.JobCancelled)


def test_skip_item_raises_itemskipped_and_next_item_clears():
    ctl = jobctl.Ctl("j", "download")
    seen = []

    def loop():
        for n, iid in enumerate([11, 12, 13], 1):
            try:
                jobctl.begin_item(iid, n, 3)
                if iid == 11:
                    ctl.request_skip()
                progress.set_stage(iid, "下载中")       # set_stage 是检查点
                seen.append(iid)
            except jobctl.ItemSkipped:
                seen.append(-iid)
            finally:
                progress.clear(iid)
        return seen
    t, box = _in_job(ctl, loop)
    t.join(5)
    assert box.get("ret") == [-11, 12, 13]
    assert ctl.items == [11, 12, 13] and ctl.item["idx"] == 3


def test_cancelled_job_refuses_new_subprocess():
    ctl = jobctl.Ctl("j", "download")
    ctl.request_cancel()
    t, box = _in_job(ctl, lambda: subprocess.run([sys.executable, "-c", "print(1)"]))
    t.join(5)
    assert isinstance(box.get("exc"), jobctl.JobCancelled)


# ---------- 端点 ----------

@pytest.fixture()
def app_client(tmp_path, monkeypatch):
    from pipeline.db import DB
    import web.app as webapp
    tmpdb = DB(str(tmp_path / "t.db"))
    monkeypatch.setattr(webapp, "db", tmpdb)
    monkeypatch.setattr(webapp, "DATA_DIR", tmp_path)
    monkeypatch.setattr(webapp, "_notify", lambda *a: None)
    monkeypatch.setattr(webapp, "JOBS", {})
    from fastapi.testclient import TestClient
    return TestClient(webapp.app), tmpdb, webapp


def _wait(c, jid, status, timeout=8):
    end = time.time() + timeout
    while time.time() < end:
        j = c.get(f"/api/jobs/{jid}").json()
        if j["status"] == status:
            return j
        time.sleep(0.05)
    raise AssertionError(f"job {jid} 未到 {status}: {j}")


def _ins(db, sid):
    return db.insert_item({"source_name": "s", "line": "test", "platform": "yt", "source_id": sid,
                           "source_url": "https://x/v", "orig_title": f"标题{sid}"})


def test_job_cancel_endpoint_stops_job_and_keeps_item_state(app_client):
    c, db, webapp = app_client
    iid = _ins(db, "a")
    started = threading.Event()

    def work():
        for n in range(2000):
            progress.set_stage(iid, "下载中", n / 2000)
            webapp._job_log("download", f"tick {n}")
            started.set()
            time.sleep(0.01)
        return [{"id": iid, "ok": True}]
    jid = webapp.run_job("download", work)
    assert started.wait(5)
    lst = c.get("/api/jobs").json()["jobs"]
    assert lst[0]["id"] == jid and lst[0]["status"] == "running" and lst[0]["can_cancel"]
    r = c.post(f"/api/jobs/{jid}/cancel", json={})
    assert r.status_code == 200 and r.json()["ok"]
    j = _wait(c, jid, "cancelled")
    assert j["ended"] >= j["ts"] and j["items"][0]["id"] == iid
    assert j["items"][0]["title"] == "标题a" and j["log"] and len(j["log"]) == len(j["log_t"])
    assert db.get(iid)["status"] == "new"                 # 终止不是失败
    assert iid not in progress.snapshot()                 # 进度登记清掉, 条目不再「处理中」
    hist = c.get("/api/job-history").json()["history"]
    assert hist[0]["status"] == "cancelled" and hist[0]["id"] == jid
    assert c.post(f"/api/jobs/{jid}/cancel", json={}).status_code == 409     # 已结束不可再终止
    assert c.post("/api/jobs/nope/cancel", json={}).status_code == 404


def test_job_skip_item_endpoint_continues_batch(app_client):
    c, db, webapp = app_client
    ids = [_ins(db, s) for s in "abc"]
    gate = threading.Event()
    done = []

    def work():
        for n, i in enumerate(ids, 1):
            try:
                jobctl.begin_item(i, n, len(ids))
                if n == 1:
                    gate.set()
                    for _ in range(1000):
                        progress.set_stage(i, "转写中")
                        time.sleep(0.01)
                done.append(i)
            except jobctl.ItemSkipped:
                webapp._job_log("download", f"#{i} 已跳过")
            finally:
                progress.clear(i)
        return [{"id": i, "ok": True} for i in done]
    jid = webapp.run_job("download", work)
    assert gate.wait(5)
    j = c.get(f"/api/jobs/{jid}").json()
    assert j["item"]["id"] == ids[0] and j["item"]["total"] == 3 and j["can_skip"]
    assert c.post(f"/api/jobs/{jid}/skip-item").status_code == 200
    j = _wait(c, jid, "done")
    assert done == ids[1:] and any("已跳过" in line for line in j["log"])


def test_job_detail_survives_memory_eviction(app_client):
    """任务出了内存表(重启/裁剪)后, 详情仍能从落盘档案读到。"""
    c, db, webapp = app_client
    jid = webapp.run_job("poll", lambda: [{"source": "x", "found": 1, "new": 1, "skipped": 0}])
    _wait(c, jid, "done")
    webapp.JOBS.clear()
    j = c.get(f"/api/jobs/{jid}").json()
    assert j["status"] == "done" and j["name"] == "poll" and j["result"][0]["source"] == "x"
    assert c.get("/api/jobs/does-not-exist").status_code == 404
    assert c.get("/api/jobs/..%2F..%2Fpipeline").status_code == 404


def test_failed_job_records_error_and_trace(app_client):
    c, db, webapp = app_client

    def boom():
        raise RuntimeError("磁盘满了")
    jid = webapp.run_job("cleanup", boom)
    j = _wait(c, jid, "error")
    assert "磁盘满了" in j["result"] and "RuntimeError" in j["trace"]


def test_items_run_selected_download_and_publish(app_client, monkeypatch):
    """勾选的条目可直接批量下载/发布: 只跑点名的, 状态不对的略过并说明。"""
    c, db, webapp = app_client
    a, b, r1 = _ins(db, "a"), _ins(db, "b"), _ins(db, "c")
    db.update(r1, status="ready", file_path="/x.mp4")
    got = {}
    monkeypatch.setattr(webapp.downloader, "process_new_items",
                        lambda cfg, d, item_ids=None, **k: got.update(dl=item_ids) or [{"id": i, "ok": True} for i in item_ids])
    monkeypatch.setattr(webapp.uploader, "publish", lambda i, cfg, d, **k: got.setdefault("pub", []).append(i) or "BV1")
    r = c.post("/api/items/run", json={"action": "download", "ids": [a, b, r1]}).json()
    assert r["count"] == 2 and r["skipped"] == 1
    _wait(c, r["job_id"], "done")
    assert got["dl"] == [a, b]
    r = c.post("/api/items/run", json={"action": "publish", "ids": [a, r1]}).json()
    j = _wait(c, r["job_id"], "done")
    assert got["pub"] == [r1] and j["name"] == "publish:batch" and j["result"] == [{"id": r1, "bvid": "BV1"}]
    assert c.post("/api/items/run", json={"action": "publish", "ids": [a]}).status_code == 400
    assert c.post("/api/items/run", json={"action": "nuke", "ids": [a]}).status_code == 400


def test_job_brief_is_human_readable():
    import web.app as webapp
    assert webapp._job_brief({"scanned": 3, "refreshed": 2}) == "scanned 3 · refreshed 2"
    assert webapp._job_brief([{"ok": True}, {"error": "x"}]) == "共2条, 成功1"


def test_job_brief_surfaces_batch_stop_reason_instead_of_fake_failure_count():
    """回归: ready 库存闸门/网络熔断这类批级中止原因必须直接进任务摘要。
    旧摘要只写「共1条, 成功0」，用户会误以为稿件失败或设置没生效。"""
    import web.app as webapp
    gate = "ready库存满(10/10条)，停止本轮后续新稿"
    assert webapp._job_brief([{"id": 1, "ok": True}, {"id": None, "ok": False, "error": gate}]) == \
        "共1条, 成功1 · " + gate
    assert webapp._job_brief([{"id": None, "ok": False, "error": gate}]) == gate


def test_job_brief_poll_counts_real_errors_not_throttled_sources():
    """轮询休渔是有意调度，不能再被摘要成「源失败」。"""
    import web.app as webapp
    rows = [
        {"source": "a", "found": 10, "new": 2, "skipped": 1, "error": ""},
        {"source": "b", "found": 0, "new": 0, "skipped": 0, "error": "", "note": "线水位满(4/4), 本轮休渔"},
        {"source": "c", "found": 0, "new": 0, "skipped": 0, "error": "HTTP Error 403"},
    ]
    brief = webapp._job_brief(rows, "poll")
    assert "3源" in brief and "新入队2" in brief and "休渔1" in brief and "失败1" in brief
