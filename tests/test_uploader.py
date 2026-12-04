"""uploader 核心分支逻辑: 平台选择/完成判定/版权/命令构造。"""
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import uploader  # noqa: E402


@pytest.fixture
def cfg(monkeypatch):
    """最小可用配置: extra_platforms 启用 kuaishou+tencent。"""
    c = {"settings": {"biliup_bin": "bin/biliup",
                      "biliup_cookie": "data/cookies.json"},
         "extra_platforms": {"kuaishou": {"enabled": True},
                             "tencent": {"enabled": True},
                             "douyin": {"enabled": False},
                             "bilibili": {"enabled": True}}}  # 保留字应被过滤
    return c


def _item(**kw):
    base = {"id": 1, "file_path": "/tmp/v.mp4", "title": "标题",
            "tags": "[]", "pub_platforms": "", "extra_pub": "",
            "bvid": "", "copyright": 0, "dtime": 0}
    base.update(kw)
    return base


# ---------- 平台选择 ----------

def test_selected_default_all(cfg):
    assert uploader.selected_platforms(_item()) is None  # None=跟随启用集


def test_selected_subset(cfg):
    it = _item(pub_platforms=json.dumps(["bilibili", "douyin"]))
    assert uploader.selected_platforms(it) == {"bilibili", "douyin"}


def test_selected_empty_list(cfg):
    it = _item(pub_platforms="[]")
    assert uploader.selected_platforms(it) == set()


def test_required_filters_disabled_and_reserved(cfg):
    # bilibili 在内置集合, douyin 未启用被过滤, 保留字 bilibili 在 ep 中不重复
    req = uploader.required_platforms(_item(), cfg)
    assert req == {"bilibili", "kuaishou", "tencent"}


def test_required_subset_intersect_enabled(cfg):
    it = _item(pub_platforms=json.dumps(["bilibili", "douyin", "kuaishou"]))
    req = uploader.required_platforms(it, cfg)
    assert req == {"bilibili", "kuaishou"}   # douyin 未启用不阻塞


# ---------- 完成判定(删除语义) ----------

def test_all_done_partial_fails(cfg):
    it = _item(extra_pub=json.dumps({
        "kuaishou": {"ok": True}, "tencent": {"ok": False}}))
    assert uploader.all_selected_done(it, cfg) is False


def test_all_done_full(cfg):
    it = _item(bvid="BV1xx", extra_pub=json.dumps({
        "kuaishou": {"ok": True}, "tencent": {"ok": True}}))
    assert uploader.all_selected_done(it, cfg) is True


def test_all_done_res_overrides_item(cfg):
    it = _item(bvid="BV1xx")
    res = {"kuaishou": {"ok": True}, "tencent": {"ok": True}}
    assert uploader.all_selected_done(it, cfg, res) is True


# ---------- 版权 ----------

def test_copyright_item_overrides_default(cfg):
    cfg["settings"]["default_copyright"] = 1
    assert uploader.effective_copyright(_item(copyright=2), cfg) == 2
    assert uploader.effective_copyright(_item(copyright=0), cfg) == 1
    assert uploader.effective_copyright(_item(copyright=0), {"settings": {}}) == 1


# ---------- 命令构造 ----------

def test_cmd_repost_needs_source(cfg):
    it = _item(copyright=2, source_url="https://youtu.be/x")
    cmd = uploader.build_upload_cmd(it, cfg)
    assert "--copyright" in cmd and "2" in cmd
    assert "--source" in cmd
    assert "--mission-id" not in cmd          # 转载禁活动


def test_cmd_original_with_mission(cfg):
    it = _item(copyright=1, mission_id=12345)
    cmd = uploader.build_upload_cmd(it, cfg)
    assert "--mission-id" in cmd


def test_cmd_past_dtime_dropped(cfg):
    it = _item(dtime=int(time.time()) - 600)
    assert "--dtime" not in uploader.build_upload_cmd(it, cfg)


def test_cmd_future_dtime_kept(cfg):
    it = _item(dtime=int(time.time()) + 5 * 3600)
    cmd = uploader.build_upload_cmd(it, cfg)
    assert "--dtime" in cmd


def test_cmd_cover_and_truncate(cfg):
    it = _item(cover_path="/tmp/c.jpg", title="x" * 200)
    cmd = uploader.build_upload_cmd(it, cfg)
    assert "--cover" in cmd
    assert len(cmd[cmd.index("--title") + 1]) == 80


# ---------- 单位换算 ----------

def test_to_bytes():
    assert uploader._to_bytes("100", "MB") == 100e6
    assert uploader._to_bytes("1", "GiB") == 2 ** 30
    assert uploader._to_bytes("512", "KiB") == 512 * 2 ** 10


# ---------- 删文件护栏 ----------

def test_delete_files_guard(tmp_path):
    # 约定布局 <dl>/<id>/x.mp4 → 整目录删
    d = tmp_path / "42"; d.mkdir(); (d / "v.mp4").write_text("x")
    uploader._delete_files({"id": 42, "file_path": str(d / "v.mp4")})
    assert not d.exists()
    # 非常规路径 → 只删文件不碰父目录
    parent = tmp_path / "keep"; parent.mkdir()
    f = parent / "v.mp4"; f.write_text("x")
    uploader._delete_files({"id": 1, "file_path": str(f)})
    assert parent.exists() and not f.exists()

def test_cmd_submit_defaults_app(cfg):
    cmd = uploader.build_upload_cmd(_item(), cfg)
    assert cmd[cmd.index("--submit") + 1] == "app"


def test_cmd_submit_override(cfg):
    cfg = dict(cfg); cfg.setdefault("settings", {})["submit_api"] = "web"
    cmd = uploader.build_upload_cmd(_item(), cfg)
    assert cmd[cmd.index("--submit") + 1] == "web"


def test_build_upload_cmd_uses_platform_meta(monkeypatch, tmp_path):
    import json
    from pipeline.uploader import build_upload_cmd
    video = tmp_path / "v.mp4"; video.write_bytes(b"x" * 2048)
    cover = tmp_path / "c.jpg"; cover.write_bytes(b"x" * 100)
    item = {"id": 1, "file_path": str(video), "cover_path": "", "title": "通用", "description": "通用简介",
            "tags": '["a"]', "source_url": "https://x", "copyright": 2,
            "platform_meta": json.dumps({"bilibili": {"title": "B站专属", "desc": "B站简介", "tags": ["b"], "cover": str(cover)}}, ensure_ascii=False)}
    cfg = {"settings": {"biliup_bin": "biliup", "biliup_cookie": "cookies.json", "submit_api": "app"}}
    cmd = " ".join(build_upload_cmd(item, cfg))
    assert "B站专属" in cmd and "B站简介" in cmd and "--tag b" in cmd and str(cover) in cmd



def test_collect_bili_metrics(tmp_path, monkeypatch):
    """B站指标周期采集: 快照落 post_metrics 且兼容重跑; 窗口外老稿/无bvid条目跳过。"""
    import time
    from pipeline import db as dbmod
    from pipeline.uploader import collect_bili_metrics
    conn = dbmod.DB(str(tmp_path / "t.db"))
    now = int(time.time())

    def mk(source_id, bvid=None, age_h=1):
        iid = conn.insert_item({"source_name": "s", "line": "sports", "source_id": source_id,
                                "orig_title": "t"})
        upd = {"status": "published", "published_at": now - age_h * 3600}
        if bvid:
            upd["bvid"] = bvid
        conn.update(iid, **upd)
        return iid

    id1 = mk("x1", bvid="BV1aaa")               # 窗口内, 应采
    mk("x2", bvid="BV1bbb", age_h=40 * 24)      # 30天窗口外
    mk("x3")                                     # 无bvid
    stat = {"view": 100, "like": 5, "coin": 1, "favorite": 2,
            "reply": 3, "danmaku": 4, "share": 6}

    class R:
        def json(self):
            return {"code": 0, "data": {"stat": stat}}

    import httpx
    monkeypatch.setattr(httpx, "get", lambda *a, **k: R())
    got = collect_bili_metrics({}, conn)
    assert len(got) == 1 and got[0]["bvid"] == "BV1aaa"
    assert got[0]["view"] == 100
    ms = conn.metrics_for_item(id1)
    assert len(ms) == 1 and ms[0]["metrics"]["like"] == 5
    # 重跑=新快照(趋势点递增)
    collect_bili_metrics({}, conn)
    assert len(conn.metrics_for_item(id1)) == 2
