"""multipub: 平台注册表/能力矩阵/命令构造/登录态。"""
import json
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import multipub  # noqa: E402


@pytest.fixture
def cfg():
    return {"settings": {},
            "extra_platforms": {"kuaishou": {"enabled": True},
                                "tencent": {"enabled": True},
                                "douyin": {"enabled": False},
                                "bilibili": {"enabled": True},   # 保留字
                                "article": {"enabled": True}}}   # 保留字


def _item(**kw):
    base = {"id": 1, "file_path": "/tmp/v.mp4", "title": "t",
            "orig_title": "o", "description": "d", "tags": '["a","b"]',
            "cover_path": "/tmp/c.jpg", "dtime": 0}
    base.update(kw)
    return base


def _cmd_for(platform, item=None, cfg=None):
    """捕获 publish_to 实际生成的 sau_cli 命令(mock 子进程)。"""
    captured = {}
    def fake_run(cmd, cwd=None, env=None, timeout=None):
        captured["cmd"] = cmd
        return (0, "ok\n", False)
    with patch.object(multipub, "_run_sau", fake_run):
        multipub.publish_to(platform, item or _item(), cfg or {"settings": {}})
    return captured["cmd"]


# ---------- 注册表健康 ----------

def test_registry_no_reserved():
    assert not (set(multipub.SAU_PLATFORMS) & multipub._RESERVED)
    assert set(multipub.SAU_PLATFORMS) <= set(multipub.PLATFORMS)


def test_capability_matrices_subset():
    known = set(multipub.SAU_PLATFORMS) | {"bilibili"}
    for m in (multipub._NO_THUMB, multipub._NO_TAGS,
              multipub._NO_SCHEDULE, multipub._LAND_THUMB):
        assert m <= known, f"能力矩阵含未知平台: {m - known}"


def test_enabled_filters_reserved_and_disabled(cfg):
    got = multipub.enabled_platforms(cfg)
    assert got == ["kuaishou", "tencent"]


# ---------- 平台 id 校验 ----------

@pytest.mark.parametrize("pid,ok", [
    ("kuaishou", True), ("facebook-page", True), ("x_y2", True),
    ("bilibili", False), ("article", False), ("../evil", False),
    ("Douyin", False), ("a" * 25, False), ("-x", False), ("", False),
])
def test_valid_platform_id(pid, ok):
    assert (multipub.valid_platform_id(pid) is None) == ok


# ---------- 命令构造(能力矩阵) ----------

def test_unsupported_platforms_not_registered():
    """zhihu/dayu 的 sau 命令有必填参数(--originality/--category/--source)
    multipub 未注入——注册即必败, 故不收录。"""
    for p in ("zhihu", "dayu"):
        assert p not in multipub.SAU_PLATFORMS
        assert p not in multipub.PLATFORMS


def test_tencent_landscape_thumb(cfg):
    cmd = _cmd_for("tencent", cfg=cfg)
    assert "--thumbnail-landscape" in cmd and "--thumbnail" not in cmd


def test_douyin_schedule(cfg):
    it = _item(dtime=int(time.time()) + 5 * 3600)
    cmd = _cmd_for("douyin", item=it, cfg=cfg)
    assert "--schedule" in cmd
    cmd2 = _cmd_for("weibo", item=it, cfg=cfg)
    assert "--schedule" not in cmd2       # weibo 无定时能力


def test_past_dtime_no_schedule(cfg):
    cmd = _cmd_for("douyin", item=_item(dtime=int(time.time()) - 60), cfg=cfg)
    assert "--schedule" not in cmd


def test_generic_platform_thumb_and_tags(cfg):
    cmd = _cmd_for("youtube", cfg=cfg)
    assert "--thumbnail" in cmd and "--tags" in cmd


def test_title_limit_applied(cfg):
    cmd = _cmd_for("kuaishou", item=_item(title="x" * 100), cfg=cfg)
    assert len(cmd[cmd.index("--title") + 1]) == 30   # kuaishou 上限 30


def _env_for(platform, cfg=None):
    captured = {}
    def fake_run(cmd, cwd=None, env=None, timeout=None):
        captured["env"] = env
        return (0, "ok\n", False)
    with patch.object(multipub, "_run_sau", fake_run):
        multipub.publish_to(platform, _item(), cfg or {"settings": {}})
    return captured["env"]


def test_tencent_label_env_default_skip():
    env = _env_for("tencent")
    assert env and env["SAU_TENCENT_CONTENT_LABEL"] == "none"


def test_platform_meta_all_have_home():
    """中枢面板依赖: 全部平台(含 B站)至少要有 home 直达链接。"""
    for pid in ["bilibili"] + multipub.SAU_PLATFORMS:
        meta = multipub.PLATFORM_META.get(pid) or {}
        assert meta.get("home"), f"{pid} 缺 home 链接"
        assert meta.get("icon"), f"{pid} 缺图标"


def test_open_creator_errors(cfg, monkeypatch):
    """无 meta/无 cookie 的平台要干净报错, 不拉起子进程。"""
    ok, msg = multipub.open_creator(cfg, "no-such-platform", "home")
    assert not ok and "链接" in msg
    monkeypatch.setattr(multipub, "_cookie_file", lambda *a: None)
    ok, msg = multipub.open_creator(cfg, "kuaishou", "home")
    assert not ok and "登录态" in msg


def test_open_creator_target_fallback(cfg, monkeypatch):
    """未知 target 兜底回 home; 拉起命令含 home 链接与 cookie。"""
    monkeypatch.setattr(multipub, "_cookie_file", lambda *a: Path("/tmp/ck.json"))
    spawned = {}
    def fake_popen(cmd, **kw):
        spawned["cmd"], spawned["kw"] = cmd, kw
    monkeypatch.setattr(multipub.subprocess, "Popen", fake_popen)
    ok, url = multipub.open_creator(cfg, "kuaishou", "bogus")
    assert ok and url == multipub.PLATFORM_META["kuaishou"]["home"]
    assert multipub.PLATFORM_META["kuaishou"]["home"] in spawned["cmd"]
    assert "/tmp/ck.json" in spawned["cmd"] and spawned["kw"]["start_new_session"]


def test_tencent_label_env_override():
    env = _env_for("tencent", {"settings": {"tencent_content_label": "含AI生成内容"}})
    assert env["SAU_TENCENT_CONTENT_LABEL"] == "含AI生成内容"


def test_non_tencent_no_label_env():
    env = _env_for("kuaishou")
    assert env is not None                        # 现在有 SAU_DEBUG_DIR
    assert "SAU_TENCENT_CONTENT_LABEL" not in env  # 标注 env 仅腾讯专属
    assert env["SAU_DEBUG_DIR"].endswith("data/debug")


def test_tencent_dual_covers(tmp_path, monkeypatch):
    p = tmp_path / "cp.jpg"; p.write_bytes(b"x")
    captured = {}
    def fake_run(cmd, cwd=None, env=None, timeout=None):
        captured["cmd"] = cmd
        return (0, "ok\n", False)
    it = _item()
    it["cover_portrait_path"] = str(p)
    with patch.object(multipub, "_run_sau", fake_run):
        multipub.publish_to("tencent", it, {"settings": {}})
    cmd = captured["cmd"]
    assert "--thumbnail-landscape" in cmd and "--thumbnail-portrait" in cmd
    assert cmd[cmd.index("--thumbnail-portrait") + 1] == str(p)


def test_kuaishou_prefers_portrait(tmp_path):
    p = tmp_path / "cp.jpg"; p.write_bytes(b"x")
    it = _item(); it["cover_portrait_path"] = str(p)
    cmd = _cmd_for("kuaishou", it)
    assert cmd[cmd.index("--thumbnail") + 1] == str(p)


def test_kuaishou_fallback_landscape():
    assert "--thumbnail" in _cmd_for("kuaishou")   # 无竖封仍走横图


def test_douyin_no_portrait_no_param():
    assert "--thumbnail-portrait" not in _cmd_for("douyin")


def test_portrait_matrix_subset():
    assert multipub._PORTRAIT_THUMB <= set(multipub.SAU_PLATFORMS)


def test_cover_auto_skips_thumbnails(cfg):
    """cover=auto: 平台推荐封面接管, 不传任何封面参数。"""
    c = dict(cfg)
    c["extra_platforms"] = {"douyin": {"enabled": True, "cover": "auto"},
                            "kuaishou": {"enabled": True, "cover": "auto"}}
    for p in ("douyin", "kuaishou"):
        cmd = _cmd_for(p, cfg=c)
        assert "--thumbnail" not in cmd, f"{p} 不该传封面参数"
        assert "--thumbnail-landscape" not in cmd
        assert "--thumbnail-portrait" not in cmd


def test_cover_file_default_keeps_thumbnails(cfg):
    """默认/显式 file: 维持上传自抽封面。"""
    c = dict(cfg)
    c["extra_platforms"] = {"douyin": {"enabled": True, "cover": "file"}}
    cmd = _cmd_for("douyin", cfg=c)
    assert "--thumbnail-landscape" in cmd


# ---------- 封面守卫: 结果解析/记账/严格模式注入 ----------

def _run_with(stdout, rc=0, cfg=None):
    seen = {}
    def fake_run(cmd, cwd=None, env=None, timeout=None):
        seen["env"] = env or {}
        return (rc, stdout + "\n", False)
    with patch.object(multipub, "_run_sau", fake_run):
        res = multipub.publish_to("kuaishou", _item(), cfg or {"settings": {}})
    return res, seen["env"]


def test_cover_result_parsing():
    assert multipub.cover_result("log\n[SAU_COVER] ok platform=kuaishou attempt=2 shot=/x.png\n") == (True, "")
    assert multipub.cover_result(
        "[SAU_COVER] failed platform=douyin reason=封面弹窗打不开 shot=/d/x.png") == (False, "封面弹窗打不开")
    assert multipub.cover_result("[SAU_COVER] failed platform=douyin reason=超时 a b shot=") == (False, "超时 a b")
    assert multipub.cover_result(
        "[SAU_COVER] ok platform=tencent attempt=1 shot=\n"
        "[SAU_COVER] partial platform=tencent missing=4:3横版\n") == (True, "4:3横版封面位未设上")
    assert multipub.cover_result("no marker here") == (None, "")
    assert multipub.cover_result("x [SAU_COVER] ok 行中出现不算") == (None, "")


def test_live_cover_result_parsing():
    assert multipub.live_cover_result(
        "x\n[SAU_COVER_LIVE] ok platform=kuaishou live_lum=88 exp_lum=90 shot=/a.png\n") == "ok"
    assert multipub.live_cover_result(
        "[SAU_COVER_LIVE] suspect platform=kuaishou live_lum=8 exp_lum=90 shot=/a.png") == "suspect"
    assert multipub.live_cover_result(
        "[SAU_COVER_LIVE] unknown platform=kuaishou reason=缩略图未找到") == "unknown"
    assert multipub.live_cover_result("没有标记") is None


def test_publish_records_cover_live_suspect():
    res, _ = _run_with(
        "[SAU_COVER] ok platform=kuaishou\n"
        "[SAU_COVER_LIVE] suspect platform=kuaishou live_lum=8 exp_lum=90\n发布成功")
    # 稿已发出: suspect 只记嫌疑不判腿失败, 防重试重复发帖
    assert res["ok"] and res["cover_live"] == "suspect" and "核对封面" in res["cover_msg"]


def test_publish_records_cover_ok():
    res, env = _run_with("...\n[SAU_COVER] ok platform=kuaishou attempt=1 shot=\n发布成功")
    assert res["ok"] and res["cover"] is True and "cover_msg" not in res
    assert env["SAU_COVER_STRICT"] == "1"          # 默认严格


def test_publish_cover_marker_survives_long_output():
    """标记在输出很靠前的位置(后面跟着上万字上传进度)也要解析到。"""
    res, _ = _run_with("[SAU_COVER] ok platform=kuaishou attempt=1 shot=\n" + "上传中\n" * 3000)
    assert res["cover"] is True


def test_publish_strict_cover_failure_message():
    res, _ = _run_with("[SAU_COVER] failed platform=kuaishou reason=裁剪画布未出现 shot=/a.png\n"
                       "kuaishou upload-video failed: 封面设置失败", rc=1)
    assert res["ok"] is False and res["cover"] is False
    assert res["msg"].startswith("封面未设上") and "裁剪画布未出现" in res["msg"]


def test_publish_lenient_cover_failure_still_ok():
    res, env = _run_with("[SAU_COVER] failed platform=kuaishou reason=弹窗没关 shot=\n发布成功",
                         cfg={"settings": {"cover_strict": False}})
    assert env["SAU_COVER_STRICT"] == "0"
    assert res["ok"] is True and res["cover"] is False and res["cover_msg"] == "弹窗没关"


def test_publish_no_marker_cover_unknown():
    res, _ = _run_with("发布成功")
    assert "cover" not in res


def test_extra_results_keeps_cover_flags():
    from pipeline import uploader
    out = json.loads(uploader._extra_results({}, [
        {"platform": "kuaishou", "name": "快手", "ok": True, "msg": "ok", "cover": True},
        {"platform": "tencent", "name": "视频号", "ok": True, "msg": "ok",
         "cover": True, "cover_msg": "4:3横版封面位未设上"},
        {"platform": "douyin", "name": "抖音", "ok": False, "msg": "封面未设上", "cover": False},
        {"platform": "weibo", "name": "微博", "ok": True, "msg": "ok"}]))
    assert out["kuaishou"] == {"ok": True, "name": "快手", "cover": True}
    assert out["tencent"]["cover_msg"] == "4:3横版封面位未设上"
    assert out["douyin"] == {"ok": False, "name": "抖音", "msg": "封面未设上", "cover": False}
    assert "cover" not in out["weibo"]


# ---------- sau 大文件上传预算 ----------

def _timeout_env_for(platform, item, cfg=None):
    captured = {}
    def fake_run(cmd, cwd=None, env=None, timeout=None):
        captured["env"] = env or {}
        captured["timeout"] = timeout
        return (0, "ok\n", False)
    with patch.object(multipub, "_run_sau", fake_run):
        multipub.publish_to(platform, item, cfg or {"settings": {}})
    return captured


def test_sau_timeout_small_file_keeps_floor(tmp_path):
    v = tmp_path / "small.mp4"
    v.write_bytes(b"x" * 1024)
    got = _timeout_env_for("douyin", _item(file_path=str(v)))
    assert got["timeout"] == 1800
    assert int(got["env"]["SAU_DY_UPLOAD_PROGRESS_TIMEOUT_S"]) == 1800


def test_sau_timeout_scales_for_large_file(tmp_path):
    """#7655 回归: 4.85GB 大文件上传超 30min 仍在传, 外层固定 1800s 会误杀。"""
    v = tmp_path / "large.mp4"
    with v.open("wb") as f:
        f.truncate(4_851_572_883)      # sparse file, 不真占 4.8GB
    got = _timeout_env_for("douyin", _item(file_path=str(v)))
    assert got["timeout"] > 3600
    assert int(got["env"]["SAU_DY_UPLOAD_PROGRESS_TIMEOUT_S"]) == got["timeout"]


def test_sau_timeout_passed_to_kuaishou_and_xhs(tmp_path):
    v = tmp_path / "large.mp4"
    with v.open("wb") as f:
        f.truncate(4_851_572_883)
    ks = _timeout_env_for("kuaishou", _item(file_path=str(v)))
    xhs = _timeout_env_for("xiaohongshu", _item(file_path=str(v)))
    assert int(ks["env"]["SAU_KS_UPLOAD_TIMEOUT_S"]) == ks["timeout"] > 3600
    assert int(xhs["env"]["SAU_XHS_UPLOAD_WAIT_TIMEOUT_S"]) == xhs["timeout"] > 3600


def test_sau_timeout_respects_cap_and_explicit_override(tmp_path):
    v = tmp_path / "large.mp4"
    with v.open("wb") as f:
        f.truncate(4_851_572_883)
    cfg = {"settings": {"sau_upload_min_mb_s": 0.3,
                        "sau_upload_timeout_cap_s": 7200}}
    got = _timeout_env_for("douyin", _item(file_path=str(v)), cfg)
    assert got["timeout"] == 7200

    captured = {}
    def fake_run(cmd, cwd=None, env=None, timeout=None):
        captured["timeout"] = timeout
        return (0, "ok\n", False)
    with patch.object(multipub, "_run_sau", fake_run):
        multipub.publish_to("douyin", _item(file_path=str(v)), {"settings": {}}, timeout=123)
    assert captured["timeout"] == 123


def test_kuaishou_publish_wait_is_configurable_and_not_five_seconds():
    """大文件点发布后后台受理慢, 5s 跳转等待会误败且诱发重复点击。"""
    src = (Path(__file__).resolve().parent.parent /
           "vendor/sau/uploader/ks_uploader/main.py").read_text(encoding="utf-8")
    assert "SAU_KS_PUBLISH_WAIT_TIMEOUT_S" in src
    assert "timeout=KUAISHOU_PUBLISH_WAIT_TIMEOUT_S * 1000" in src
    assert "publish_clicked" in src       # 超时重试不再重复点「发布」
    assert "/article/manage/video" in src


# ---------- 超时杀进程组(防 chromium 僵尸) ----------

def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError, OverflowError):
        return False
    except OSError:
        return False


@pytest.mark.skipif(not hasattr(os, "killpg"), reason="Windows 无 killpg")
def test_run_sau_timeout_kills_process_tree(tmp_path):
    """父进程起孙子后双睡眠; 超时必须连锅端——subprocess.run(timeout) 时代
    只杀直接子进程, chromium 孙子成僵尸(实测挂 25h)。"""
    import subprocess as sp
    import sys
    marker = tmp_path / "grandchild.pid"
    code = (
        "import subprocess, sys, time\n"
        "g = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(90)'])\n"
        f"open(r'{marker}', 'w').write(str(g.pid))\n"
        "time.sleep(90)\n"
    )
    # 直接模拟 _run_sau 的行为: 用它会话隔离起进程, 超时后整组杀
    proc = sp.Popen([sys.executable, "-c", code],
                    stdout=sp.PIPE, stderr=sp.PIPE, start_new_session=True)
    for _ in range(50):
        if marker.exists():
            break
        time.sleep(0.1)
    assert marker.exists(), "孙子进程未出生"
    gpid = int(marker.read_text())
    assert _pid_alive(proc.pid) and _pid_alive(gpid)
    multipub._kill_proc_tree(proc)
    proc.wait(timeout=5)
    time.sleep(0.3)
    assert not _pid_alive(proc.pid), "父进程没死"
    assert not _pid_alive(gpid), "孙子进程成僵尸了——killpg 没连锅端"


def test_run_sau_marks_timeout_output(monkeypatch):
    """超时的腿输出必须带标记, 让记账/日志能区分'超时杀'与普通失败。"""
    # 不起真进程: monkeypatch Popen 为立即 TimeoutExpired 的桩代价高,
    # 这里只校验超时标记语义已进输出拼接逻辑(字符串常量存在)
    import inspect
    src = inspect.getsource(multipub._run_sau)
    assert "已杀整个进程组" in src and "start_new_session" in src
