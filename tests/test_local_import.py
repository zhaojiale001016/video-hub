"""本地文件导入 + release-plugin 发版命令测试。"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline.db import DB  # noqa: E402
from pipeline import downloader  # noqa: E402
from cli import _release_plugin  # noqa: E402
import cli  # noqa: E402


def _cfg(tmp_path):
    """最小 cfg: download_dir 用 tmp 绝对路径, 不碰真实队列。"""
    dl = tmp_path / "dl"; dl.mkdir()
    return {"settings": {"download_dir": str(dl)},
            "sources": [], "subtitles": {"enabled": False}, "llm": {}}


@pytest.fixture
def env(tmp_path):
    return _cfg(tmp_path), DB(str(tmp_path / "t.db"))


def _vid(tmp_path, name="a.mp4"):
    p = tmp_path / name
    p.write_bytes(b"\x00" * 2048)   # 内容无所谓, 不跑 ffmpeg 真转码
    return str(p)


def test_import_copies_into_download_dir(env, tmp_path):
    cfg, db = env
    r = downloader.import_local_file(_vid(tmp_path), cfg, db, line="vlog")
    assert r["ok"] and r["id"]
    it = db.get(r["id"])
    assert it["status"] == "new"
    assert it["platform"] == "local" and it["source_id"].startswith("local-")
    assert it["line"] == "vlog" and it["copyright"] == 1
    fp = Path(it["file_path"])
    assert fp.exists() and fp.parent == Path(tmp_path / "dl" / str(r["id"]))
    # file_path 在约定布局内 → process_new_items 会跳过下载直接加工


def test_import_dedup(env, tmp_path):
    cfg, db = env
    v = _vid(tmp_path)
    assert downloader.import_local_file(v, cfg, db)["ok"]
    r2 = downloader.import_local_file(v, cfg, db)
    assert not r2["ok"] and "已导入" in r2["error"]


def test_import_dedup_by_content(env, tmp_path):
    """内容指纹判重: 同内容换路径/改名照样挡; 内容不同才放行(治重复发布)。"""
    cfg, db = env
    v1 = _vid(tmp_path, "a.mp4")
    assert downloader.import_local_file(v1, cfg, db)["ok"]
    sub = tmp_path / "sub"; sub.mkdir()                    # 同内容改路径+改名
    v2 = sub / "renamed.mp4"
    v2.write_bytes(Path(v1).read_bytes())
    r = downloader.import_local_file(str(v2), cfg, db)
    assert not r["ok"] and "已导入" in r["error"]
    v3 = _vid(tmp_path, "b.mp4")                           # 不同内容→放行
    Path(v3).write_bytes(b"\x01" * 2048)
    assert downloader.import_local_file(v3, cfg, db)["ok"]


def test_import_rejects(env, tmp_path):
    cfg, db = env
    with pytest.raises(ValueError, match="不存在"):
        downloader.import_local_file("/no/such.mp4", cfg, db)
    bad = tmp_path / "x.txt"; bad.write_text("t")
    with pytest.raises(ValueError, match="类型"):
        downloader.import_local_file(str(bad), cfg, db)
    v = _vid(tmp_path, "b.mp4")
    with pytest.raises(ValueError, match="line"):
        downloader.import_local_file(v, cfg, db, line="Bad Line!")


def test_release_plugin_syncs_files(tmp_path, monkeypatch):
    pkg = tmp_path / "plugins" / "dsh-video-hub"; pkg.mkdir(parents=True)
    (pkg / "package.json").write_text(json.dumps({
        "name": "dsh-video-hub", "version": "0.1.0",
        "engines": {"dsh": ">=0.2.0"}}))
    docs = tmp_path / "docs"; docs.mkdir()
    (docs / "dsh-index.json").write_text(json.dumps({
        "format": 1, "plugins": [{"name": "dsh-video-hub", "versions": [
            {"version": "0.1.0", "commit": "old"}]}]}))
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    r = _release_plugin("0.2.0", commit="abc12345")
    pkg = json.loads((pkg / "package.json").read_text())
    idx = json.loads((docs / "dsh-index.json").read_text())
    assert pkg["version"] == "0.2.0"
    vs = idx["plugins"][0]["versions"]
    assert vs[0]["version"] == "0.2.0" and vs[0]["source"]["commit"] == "abc12345"
    assert vs[0]["engines"] == {"dsh": ">=0.2.0"}
    assert len(vs) == 2 and vs[1]["version"] == "0.1.0"
    # 同版本重跑不重复条目
    _release_plugin("0.2.0", commit="def678")
    vs = json.loads((docs / "dsh-index.json").read_text())["plugins"][0]["versions"]
    assert [v["version"] for v in vs].count("0.2.0") == 1
    assert r["plugin"] == "0.1.0 → 0.2.0"


# ---------- cli.py release-plugin ----------

def test_release_plugin_bumps_pkg_and_index(tmp_path, monkeypatch):
    import cli
    plug_dir = tmp_path / "plugins" / "dsh-video-hub"
    plug_dir.mkdir(parents=True)
    (plug_dir / "package.json").write_text(
        '{"name": "dsh-video-hub", "version": "0.1.0", "engines": {"node": ">=22"}}')
    docs = tmp_path / "docs"; docs.mkdir()
    (docs / "dsh-index.json").write_text(
        '{"plugins": [{"name": "video-hub", "versions": [{"version": "0.1.0"}]}]}')
    monkeypatch.setattr(cli, "ROOT", tmp_path)

    r = cli._release_plugin("0.2.0", commit="deadbeef")

    import json as _j
    assert _j.loads((plug_dir / "package.json").read_text())["version"] == "0.2.0"
    idx = _j.loads((docs / "dsh-index.json").read_text())
    vs = idx["plugins"][0]["versions"]
    assert vs[0]["version"] == "0.2.0"
    assert vs[0]["source"]["commit"] == "deadbeef"
    assert vs[0]["source"]["path"] == "plugins/dsh-video-hub"
    assert vs[1]["version"] == "0.1.0"           # 旧版本保留
    assert "0.1.0 → 0.2.0" in r["plugin"]


def test_release_plugin_rejects_bad_version(tmp_path, monkeypatch):
    import cli, pytest
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    with pytest.raises(SystemExit):
        cli._release_plugin("latest")


# ---------- 本地导入的封面: 显式 / 同名图 / 内容线策略 ----------

def _uvid(d, name):
    """内容各不相同的假视频(导入按内容指纹去重, 同内容第二次会被挡)。"""
    p = d / name
    p.write_bytes(name.encode() * 400)
    return str(p)


def _img(path, size=(1280, 720), color=(220, 30, 30), fmt=None):
    from PIL import Image
    Image.new("RGB", size, color).save(path, fmt)
    return str(path)


@pytest.fixture
def cov(env, tmp_path, monkeypatch):
    """封面相关导入: 需要 ffmpeg(出竖版); LLM 桩成固定文案并记录是否被调用。"""
    import shutil
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    cfg, db = env
    llm_calls, frames = [], []
    monkeypatch.setattr(downloader, "_cover_text",
                        lambda item, cfg: llm_calls.append(item) or {"main": "钩子", "sub": ""})

    def fake_frame(video, dst):                 # 假视频抽不了帧: 桩成一张灰图
        frames.append(video)
        return _img(dst, color=(120, 120, 120))
    monkeypatch.setattr(downloader, "_smart_cover", fake_frame)
    src = tmp_path / "src"; src.mkdir()
    return cfg, db, src, llm_calls, frames


def _red(path):
    from PIL import Image
    r, g, b = Image.open(path).convert("RGB").getpixel((640, 100))
    return r > 200 and g < 60


def test_import_explicit_cover_used_as_is(cov):
    cfg, db, src, llm_calls, frames = cov
    v = _uvid(src, "clip.mp4")
    c = _img(src / "mycover.png")
    r = downloader.import_local_file(v, cfg, db, cover=c)
    it = db.get(r["id"])
    assert r["cover"] == "own" and it["cover_path"].endswith("video.jpg")
    assert _red(it["cover_path"])                       # 是我给的那张
    assert Path(it["cover_portrait_path"]).exists()
    assert not llm_calls and not frames                 # 不抽帧、不压字
    assert not (Path(it["cover_path"]).parent / "cover_src.jpg").exists()


def test_import_sidecar_cover_autodetected(cov):
    """abc.mp4 旁边有 abc.webp → 自动当封面并转成 jpg; 别的图不认。"""
    cfg, db, src, llm_calls, frames = cov
    v = _uvid(src, "abc.mp4")
    _img(src / "abc.webp", fmt="WEBP")
    _img(src / "other.jpg", color=(0, 0, 255))
    r = downloader.import_local_file(v, cfg, db)
    it = db.get(r["id"])
    assert r["cover"] == "own" and _red(it["cover_path"]) and not frames
    from PIL import Image
    assert Image.open(it["cover_path"]).format == "JPEG"


def test_import_no_cover_auto_policy_frames_with_text(cov):
    cfg, db, src, llm_calls, frames = cov
    r = downloader.import_local_file(_uvid(src, "plainname.mp4"), cfg, db, title="修马蹄")
    assert r["cover"] == "auto" and len(frames) == 1
    assert llm_calls and llm_calls[0]["orig_title"] == "修马蹄" and llm_calls[0]["line"] == "local"


def test_import_line_policy_plain_no_text(cov):
    cfg, db, src, llm_calls, frames = cov
    cfg["settings"]["cover_line_policy"] = {"local": "plain"}
    r = downloader.import_local_file(_uvid(src, "p.mp4"), cfg, db)
    assert r["cover"] == "auto" and frames and not llm_calls
    # 策略按线生效: 别的线不受影响
    r2 = downloader.import_local_file(_uvid(src, "q.mp4") , cfg, db, line="vlog")
    assert r2["ok"] and llm_calls


def test_import_line_policy_manual_leaves_cover_empty(cov):
    cfg, db, src, llm_calls, frames = cov
    cfg["settings"]["cover_line_policy"] = {"local": "manual"}
    r = downloader.import_local_file(_uvid(src, "m.mp4"), cfg, db)
    it = db.get(r["id"])
    assert r["cover"] == "none" and it["cover_path"] == "" and not frames and not llm_calls
    # manual 线自带封面照样收
    v2 = _uvid(src, "n.mp4"); _img(src / "n.jpg")
    r2 = downloader.import_local_file(v2, cfg, db)
    assert r2["cover"] == "own" and _red(db.get(r2["id"])["cover_path"])


def test_import_bad_explicit_cover_rejected_cleanly(cov):
    """显式封面有问题: 报错且不留半截条目/目录, 同一视频修好后可重新导入。"""
    cfg, db, src, llm_calls, frames = cov
    v = _uvid(src, "bad.mp4")
    with pytest.raises(ValueError, match="不存在"):
        downloader.import_local_file(v, cfg, db, cover=str(src / "nope.jpg"))
    (src / "fake.jpg").write_bytes(b"not an image")
    with pytest.raises(ValueError, match="不是可识别的图片"):
        downloader.import_local_file(v, cfg, db, cover=str(src / "fake.jpg"))
    with pytest.raises(ValueError, match="太小"):
        downloader.import_local_file(v, cfg, db, cover=_img(src / "tiny.png", size=(200, 100)))
    with pytest.raises(ValueError, match="封面须为"):
        downloader.import_local_file(v, cfg, db, cover=v)
    assert db.counts() == {} and not any(Path(cfg["settings"]["download_dir"]).iterdir())
    assert downloader.import_local_file(v, cfg, db, cover=_img(src / "ok.png"))["cover"] == "own"


def test_import_broken_sidecar_falls_back(cov):
    """同名图是坏的(不是用户显式指定): 不拦导入, 退回默认封面流程。"""
    cfg, db, src, llm_calls, frames = cov
    v = _uvid(src, "s.mp4"); (src / "s.jpg").write_bytes(b"junk")
    r = downloader.import_local_file(v, cfg, db)
    assert r["ok"] and r["cover"] == "auto" and frames


def test_cover_policy_lookup():
    cp = downloader.cover_policy
    assert cp({}, "local") == "auto" and cp({"settings": {}}, None) == "auto"
    cfg = {"settings": {"cover_line_policy": {"local": "manual", "x": "bogus"}}}
    assert cp(cfg, "local") == "manual" and cp(cfg, "x") == "auto" and cp(cfg, "other") == "auto"
    assert cp({"settings": {"cover_line_policy": "oops"}}, "local") == "auto"


def test_publish_manual_line_blocks_without_cover(env, tmp_path):
    """manual 线没封面: 发布被拦下并提示, 不会偷偷抽一帧发出去。"""
    from pipeline import uploader
    cfg, db = env
    cfg["settings"]["cover_line_policy"] = {"local": "manual"}
    cfg["extra_platforms"] = {"kuaishou": {"enabled": True}}
    iid = db.insert_item({"platform": "local", "source_id": "m1", "line": "local",
                          "source_name": "s", "orig_title": "t"})
    v = tmp_path / "v.mp4"; v.write_bytes(b"x")
    db.update(iid, status="ready", title="t", file_path=str(v))
    with pytest.raises(uploader.PublishError, match="手动"):
        uploader.publish(iid, cfg, db)
    assert db.get(iid)["status"] == "ready" and db.get(iid)["cover_path"] == ""


# ---------- 本地原创线: 自带元数据保留 / 不当搬运稿处理 / 清理后可复活 ----------

def test_import_keeps_creator_meta(env, tmp_path):
    cfg, db = env
    r = downloader.import_local_file(_vid(tmp_path), cfg, db, line="vlog",
                                     title="我的标题", desc="我的简介", tags=["a", "#b", ""],
                                     subtitle="never")
    it = db.get(r["id"])
    assert (it["title"], it["description"], it["orig_desc"]) == ("我的标题", "我的简介", "我的简介")
    assert json.loads(it["tags"]) == ["a", "b"] and it["sub_policy"] == "never"
    # 处理阶段: 生成器给什么都不覆盖创作者自己写的
    meta = downloader._keep_own_meta(it, {"title": "LLM标题", "desc": "LLM简介", "tags": ["x"], "tid": 21})
    assert (meta["title"], meta["desc"], meta["tags"]) == ("我的标题", "我的简介", ["a", "b"])
    # 没给的字段才用生成结果; 订阅源条目不受影响
    other = tmp_path / "b.mp4"
    other.write_bytes(b"other-bytes" * 500)
    r2 = downloader.import_local_file(str(other), cfg, db)
    meta2 = downloader._keep_own_meta(db.get(r2["id"]), {"title": "T", "desc": "D", "tags": ["x"], "tid": 21})
    assert (meta2["title"], meta2["desc"], meta2["tags"]) == ("T", "D", ["x"])
    feed = {"platform": "youtube", "title": "旧", "description": "旧", "tags": '["旧"]'}
    assert downloader._keep_own_meta(feed, {"title": "T", "desc": "D", "tags": ["x"], "tid": 1})["title"] == "T"


def test_import_bad_subtitle_policy_rejected(env, tmp_path):
    cfg, db = env
    with pytest.raises(ValueError):
        downloader.import_local_file(_vid(tmp_path), cfg, db, subtitle="sometimes")
    assert db.count_items() == 0


def test_reimport_revives_cleaned_item(env, tmp_path):
    """跳过(文件已删)的本地稿: 同内容再导入 = 原地复活, 而不是被内容指纹永久挡住。"""
    cfg, db = env
    v = _vid(tmp_path)
    r = downloader.import_local_file(v, cfg, db, title="旧标题")
    Path(db.get(r["id"])["file_path"]).unlink()
    db.set_status(r["id"], "skipped")
    r2 = downloader.import_local_file(v, cfg, db, title="新标题")
    assert r2["ok"] and r2["revived"] and r2["id"] == r["id"]
    it = db.get(r["id"])
    assert it["status"] == "new" and it["title"] == "新标题" and Path(it["file_path"]).exists()
    # 已发布的不复活(防重复发稿)
    Path(it["file_path"]).unlink()
    db.set_status(r["id"], "published")
    r3 = downloader.import_local_file(v, cfg, db)
    assert not r3["ok"] and r3["id"] == r["id"]


def test_import_move_consumes_source(env, tmp_path):
    cfg, db = env
    v = _vid(tmp_path)
    r = downloader.import_local_file(v, cfg, db, move=True)
    assert r["ok"] and not Path(v).exists() and Path(r["file_path"]).exists()


def test_local_item_without_file_gives_clear_error(env):
    cfg, db = env
    with pytest.raises(RuntimeError, match="重新导入"):
        downloader.download_item({"id": 1, "platform": "local", "source_url": "",
                                  "source_name": "本地导入"}, cfg)


def test_original_meta_has_no_repost_framing(monkeypatch):
    """原创线: 模板不加侵权免责声明/频道前缀; LLM 走原创提示词, 输出里的免责声明也剥掉。"""
    from pipeline import metagen
    it = {"platform": "local", "orig_title": "周末露营", "title": "", "orig_desc": "记录一次露营",
          "tags": '["露营"]', "line": "vlog"}
    m = metagen.gen_meta(it, {"llm": {"enabled": False}})
    assert m["title"] == "周末露营" and metagen.DISCLAIMER not in m["desc"] and m["tags"] == ["露营"]
    seen = {}
    monkeypatch.setattr(metagen.llm, "is_enabled", lambda cfg: True)
    monkeypatch.setattr(metagen.llm, "gen_json", lambda cfg, system, user, **k: (
        seen.update(system=system, user=user) or
        {"title": "T", "desc": "好看。" + metagen.DISCLAIMER, "tags": ["x"]}))
    m = metagen.gen_meta(it, {})
    assert "搬运号" not in seen["system"] and "原创" in seen["system"]
    assert "免责声明请用" not in seen["user"] and "记录一次露营" in seen["user"]
    assert m["desc"] == "好看。" and m["tags"] == ["x", "露营"]
    # 搬运线不变: 仍带免责声明
    feed = {"platform": "youtube", "orig_title": "x", "line": "vlog"}
    monkeypatch.setattr(metagen.llm, "is_enabled", lambda cfg: False)
    assert metagen.DISCLAIMER in metagen.gen_meta(feed, {})["desc"]


def test_local_item_subtitle_policy_and_dub_default():
    from pipeline import subtitle, dubbing
    cfg = {"subtitles": {"policy": {"vlog": "always"}}, "dub": {"enabled": True}}
    assert subtitle._policy({"line": "vlog", "sub_policy": "never"}, cfg) == "never"   # 条目级覆盖最优先
    assert subtitle._policy({"line": "vlog", "sub_policy": ""}, cfg) == "always"
    # 本地原创带的是创作者原声: 配音缺省不动它, 显式给该线开了才配
    assert not dubbing.enabled_for({"platform": "local", "line": "vlog"}, cfg)
    assert dubbing.enabled_for({"platform": "youtube", "line": "vlog"}, cfg)
    cfg["dub"]["lines"] = {"vlog": True}
    assert dubbing.enabled_for({"platform": "local", "line": "vlog"}, cfg)


def test_chinese_transcript_used_directly(tmp_path, monkeypatch):
    """原片是中文: 转写稿直接当字幕, 不走 LLM "翻译成中文"。"""
    from pipeline import subtitle
    raw = tmp_path / "video.orig.srt"
    raw.write_text("1\n00:00:01,000 --> 00:00:02,000\n大家好\n", encoding="utf-8")
    monkeypatch.setattr(subtitle, "_translate_srt",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不该翻译")))
    # 归一语义: 中文转写稿也过 _adopt_zh 标准化(简繁归一+格式清洗), 产出 video.zh.srt
    zh = str(tmp_path / "video.zh.srt")
    assert subtitle._zh_from_transcript(str(raw), zh, {}) == zh
    assert "大家好" in open(zh, encoding="utf-8").read()
    en = tmp_path / "en.srt"
    en.write_text("1\n00:00:01,000 --> 00:00:02,000\nhello\n", encoding="utf-8")
    monkeypatch.setattr(subtitle, "_translate_srt", lambda *a, **k: True)
    assert subtitle._zh_from_transcript(str(en), "/z.srt", {}) == "/z.srt"
    assert subtitle._zh_from_transcript(None, "/z.srt", {}) is None
