"""封面亮度评分: 黑屏帧识别。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import downloader  # noqa: E402


def test_luminance_black_frame(tmp_path):
    from PIL import Image
    p = tmp_path / "b.png"
    Image.new("RGB", (64, 64), (0, 0, 0)).save(p)
    assert downloader._frame_luminance(p) < 20


def test_luminance_bright_frame(tmp_path):
    from PIL import Image
    p = tmp_path / "w.png"
    Image.new("RGB", (64, 64), (200, 200, 200)).save(p)
    assert downloader._frame_luminance(p) > 150


def test_luminance_missing_file(tmp_path):
    assert downloader._frame_luminance(tmp_path / "nope.png") == -1.0


def _make_video(dst: Path, black_secs: float = 0.0, body_secs: float = 1.0):
    """黑场+白场拼接测试视频(需 ffmpeg, 无则跳过)。"""
    import shutil
    import subprocess
    import pytest
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    if black_secs > 0:
        r = subprocess.run(
            ["ffmpeg", "-y",
             "-f", "lavfi", "-i", f"color=black:s=64x64:d={black_secs}",
             "-f", "lavfi", "-i", f"color=white:s=64x64:d={body_secs}",
             "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]",
             "-map", "[v]", str(dst)], capture_output=True)
    else:
        r = subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i",
             f"color=white:s=64x64:d={body_secs}", str(dst)],
            capture_output=True)
    assert r.returncode == 0 and dst.exists(), r.stderr.decode()[-300:]


def test_leading_black_detect(tmp_path):
    v = tmp_path / "v.mp4"
    _make_video(v, black_secs=1.5, body_secs=1.5)
    end = downloader._leading_black_end(str(v))
    assert 1.0 < end < 3.0


def test_leading_black_none(tmp_path):
    v = tmp_path / "v.mp4"
    _make_video(v, black_secs=0.0, body_secs=1.5)
    assert downloader._leading_black_end(str(v)) == 0.0


def test_trim_leading_black(tmp_path):
    v = tmp_path / "video.mp4"
    _make_video(v, black_secs=1.5, body_secs=2.0)
    cut = downloader.trim_leading_black(str(v))
    assert 1.0 < cut < 3.0
    assert v.exists() and not (v.parent / "video_trimmed.mp4").exists()
    # 修剪后开头不再黑
    assert downloader._leading_black_end(str(v)) < 0.4


def test_trim_skips_tiny_black(tmp_path):
    v = tmp_path / "video.mp4"
    _make_video(v, black_secs=0.2, body_secs=1.5)   # <0.4s 不值得重编码
    assert downloader.trim_leading_black(str(v)) == 0.0


def _mk_items(spec: dict[str, int]) -> list[dict]:
    """{line: 条数} → id 递减的假条目列表。"""
    i, out = 100, []
    for ln, n in spec.items():
        for _ in range(n):
            out.append({"id": i, "line": ln})
            i -= 1
    return out


def test_interleave_round_robin():
    items = _mk_items({"a": 3, "b": 3, "c": 3})
    got = [it["line"] for it in downloader._interleave_by_line(items)]
    assert got == ["a", "b", "c"] * 3


def test_interleave_uneven_lines():
    items = _mk_items({"a": 4, "b": 1, "c": 2})
    got = [it["line"] for it in downloader._interleave_by_line(items)]
    assert got[:3] == ["a", "b", "c"]          # 首轮每线各一
    assert got.count("b") == 1 and got.count("c") == 2
    assert len(got) == 7                        # 耗尽线自然让位


def test_interleave_preserves_intra_order():
    items = [{"id": 5, "line": "a"}, {"id": 3, "line": "a"},
             {"id": 4, "line": "b"}]
    got = [(it["line"], it["id"]) for it in downloader._interleave_by_line(items)]
    assert got == [("a", 5), ("b", 4), ("a", 3)]   # 线内保持原序


def test_interleave_missing_line_key():
    items = [{"id": 1}, {"id": 2, "line": "x"}]
    got = downloader._interleave_by_line(items)
    assert len(got) == 2                          # 无线名归 default, 不丢


# ---------- AI 封面兜底: 抽帧 + LLM文案压字 ----------

def test_cover_text_llm_disabled(monkeypatch):
    from pipeline import llm
    monkeypatch.setattr(llm, "is_enabled", lambda cfg: False)
    assert downloader._cover_text({"orig_title": "x"}, {}) is None


def test_cover_text_ok(monkeypatch):
    from pipeline import llm
    monkeypatch.setattr(llm, "is_enabled", lambda cfg: True)
    monkeypatch.setattr(llm, "gen_json",
                        lambda *a, **k: {"main": "超解压修蹄", "sub": "全程舒适"})
    t = downloader._cover_text({"orig_title": "hoof"}, {})
    assert t == {"main": "超解压修蹄", "sub": "全程舒适"}


def test_cover_text_empty_main(monkeypatch):
    from pipeline import llm
    monkeypatch.setattr(llm, "is_enabled", lambda cfg: True)
    monkeypatch.setattr(llm, "gen_json", lambda *a, **k: {"main": "  "})
    assert downloader._cover_text({"orig_title": "x"}, {}) is None
    monkeypatch.setattr(llm, "gen_json", lambda *a, **k: None)
    assert downloader._cover_text({"orig_title": "x"}, {}) is None


def test_cover_text_truncates(monkeypatch):
    from pipeline import llm
    monkeypatch.setattr(llm, "is_enabled", lambda cfg: True)
    monkeypatch.setattr(llm, "gen_json", lambda *a, **k:
                        {"main": "一二三四五六七八九十一二", "sub": "s" * 30})
    t = downloader._cover_text({"orig_title": "x"}, {})
    assert len(t["main"]) == 10 and len(t["sub"]) == 16


def test_overlay_cover_text(tmp_path):
    import pytest
    try:
        from PIL import Image
    except ImportError:
        pytest.skip("PIL not installed")
    p = tmp_path / "c.jpg"
    Image.new("RGB", (320, 180), (30, 80, 160)).save(p)
    assert downloader._overlay_cover_text(p, {"main": "测试标题", "sub": "副题"})
    im = Image.open(p); assert im.size == (320, 180)


def test_overlay_cover_text_long_main(tmp_path):
    import pytest
    try:
        from PIL import Image
    except ImportError:
        pytest.skip("PIL not installed")
    p = tmp_path / "c.jpg"
    Image.new("RGB", (320, 180), (200, 200, 200)).save(p)
    assert downloader._overlay_cover_text(p, {"main": "超长的主标题一二三四五六七八", "sub": ""})


def test_build_covers_frame_fallback_no_llm(tmp_path, monkeypatch):
    """无源缩略图+LLM 不可用: 仍产出裸抽帧横版+竖版(不阻断封面生成)。"""
    import pytest, shutil
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    from pipeline import llm
    monkeypatch.setattr(llm, "is_enabled", lambda cfg: False)
    v = tmp_path / "v.mp4"
    _make_video(v, body_secs=1.0)
    out = downloader.build_covers(str(v), {"orig_title": "t"}, {}, tmp_path)
    assert out["cover_path"].endswith("video.jpg") and Path(out["cover_path"]).exists()
    assert Path(out["cover_portrait_path"]).exists()
    assert not (tmp_path / "cover_src.jpg").exists()   # 没压字就不留底图副本


def test_build_covers_frame_always_gets_text(tmp_path, monkeypatch):
    """抽帧底图必压字, 即便 cover_hook_text 关。"""
    import pytest, shutil
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    monkeypatch.setattr(downloader, "_cover_text",
                        lambda item, cfg: {"main": "AI标题", "sub": "副"})
    calls = []
    real = downloader._overlay_cover_text
    monkeypatch.setattr(downloader, "_overlay_cover_text",
                        lambda p, t, band=None: calls.append((Path(p).name, band)) or real(p, t, band=band))
    v = tmp_path / "v.mp4"
    _make_video(v, body_secs=1.0)
    out = downloader.build_covers(str(v), {"orig_title": "t"},
                                  {"settings": {"cover_hook_text": False}}, tmp_path)
    assert out["cover_path"] and [c[0] for c in calls] == ["video.jpg", "cover_portrait.jpg"]


def test_cover_width(tmp_path):
    import pytest
    try:
        from PIL import Image
    except ImportError:
        pytest.skip("PIL not installed")
    p = tmp_path / "c.jpg"
    Image.new("RGB", (640, 360), (50, 50, 50)).save(p)
    assert downloader._cover_width(p) == 640
    assert downloader._cover_width(tmp_path / "none.jpg") == 0


def _src_cover(tmp_path, size=(1280, 720), color=(200, 200, 200)):
    import pytest, shutil
    try:
        from PIL import Image
    except ImportError:
        pytest.skip("PIL not installed")
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    p = tmp_path / "video.jpg"
    Image.new("RGB", size, color).save(p)
    return p


def test_portrait_keeps_whole_image_not_center_crop(tmp_path):
    """回归: 主体偏置的横封面(左红右蓝)做竖版, 两侧都必须还在——
    旧的中心裁只留中间 42%, 人脸/物体被切掉。"""
    from PIL import Image
    p = _src_cover(tmp_path)
    im = Image.new("RGB", (1280, 720), (128, 128, 128))
    im.paste((255, 0, 0), (0, 0, 200, 720))
    im.paste((0, 0, 255), (1080, 0, 1280, 720))
    im.save(p, quality=95)
    pc = downloader._make_portrait_cover(str(p), tmp_path)
    out = Image.open(pc).convert("RGB")
    assert out.size == (1080, 1440)
    l, r = out.getpixel((40, 720)), out.getpixel((1040, 720))
    assert l[0] > 200 and l[2] < 60, l       # 左缘红块完整保留
    assert r[2] > 200 and r[0] < 60, r       # 右缘蓝块完整保留


def test_portrait_from_tall_source(tmp_path):
    """源图比 3:4 更竖: 仍恒出 1080x1440, 无留白带。"""
    from PIL import Image
    p = _src_cover(tmp_path, size=(720, 1280))
    pc = downloader._make_portrait_cover(str(p), tmp_path)
    assert Image.open(pc).size == (1080, 1440)
    assert downloader._portrait_band(str(p)) is None


def test_portrait_band_for_landscape(tmp_path):
    p = _src_cover(tmp_path)
    assert downloader._portrait_band(str(p)) == (0, 416)   # (1440-608)//2
    assert downloader._portrait_band(str(tmp_path / "none.jpg")) is None


def test_overlay_band_text_stays_in_band(tmp_path):
    """竖版压字只动顶部留白带, 中间画面一个像素都不碰。"""
    from PIL import Image, ImageChops
    p = _src_cover(tmp_path, size=(1080, 1440), color=(40, 40, 40))
    before = Image.open(p).convert("RGB").copy()
    assert downloader._overlay_cover_text(p, {"main": "八个字的主标题啊", "sub": "副标题补充信息"},
                                          band=(0, 416))
    diff = ImageChops.difference(before, Image.open(p).convert("RGB"))
    assert diff.crop((0, 0, 1080, 416)).getbbox() is not None      # 带内有字
    assert max(diff.crop((0, 440, 1080, 1440)).convert("L").getextrema()) < 30  # 带外仅 JPEG 噪声


def test_build_covers_source_hook_default_on(tmp_path, monkeypatch):
    """源缩略图默认压钩子字: 横版压底部, 竖版压顶栏; 无字底图留 cover_src.jpg。"""
    p = _src_cover(tmp_path)
    monkeypatch.setattr(downloader, "_cover_text",
                        lambda item, cfg: {"main": "钩子标题", "sub": "副"})
    calls = []
    real = downloader._overlay_cover_text
    monkeypatch.setattr(downloader, "_overlay_cover_text",
                        lambda q, t, band=None: calls.append((Path(q).name, band)) or real(q, t, band=band))
    out = downloader.build_covers("nope.mp4", {"orig_title": "t"}, {}, tmp_path,
                                  src_cover=str(p))
    import json
    assert set(out) == {"cover_path", "cover_portrait_path", "cover_text"}
    assert json.loads(out["cover_text"]) == {"main": "钩子标题", "sub": "副"}
    assert calls == [("video.jpg", None), ("cover_portrait.jpg", (0, 416))]
    assert (tmp_path / "cover_src.jpg").exists()


def test_build_covers_source_hook_off(tmp_path, monkeypatch):
    """cover_hook_text 关: 不打 LLM, 源封面原样, 竖版照出。"""
    p = _src_cover(tmp_path)
    raw = p.read_bytes()
    called = []
    monkeypatch.setattr(downloader, "_cover_text",
                        lambda *a, **k: called.append(1) or {"main": "x", "sub": ""})
    out = downloader.build_covers("nope.mp4", {"orig_title": "t"},
                                  {"settings": {"cover_hook_text": False}}, tmp_path,
                                  src_cover=str(p))
    assert not called and p.read_bytes() == raw
    assert Path(out["cover_portrait_path"]).exists()


def test_build_covers_rejects_dark_source(tmp_path, monkeypatch):
    """过暗源缩略图弃用 → 走抽帧; 视频也抽不出则返回空(不带坏封面)。"""
    p = _src_cover(tmp_path, color=(0, 0, 0))
    monkeypatch.setattr(downloader, "_cover_text", lambda item, cfg: None)
    seen = []
    monkeypatch.setattr(downloader, "_smart_cover",
                        lambda v, dst: seen.append(v) or "")
    assert downloader.build_covers("v.mp4", {"orig_title": "t"}, {}, tmp_path,
                                   src_cover=str(p)) == {}
    assert seen == ["v.mp4"]


# ---------- 钩子字入库回显(cover_text) ----------

def test_cover_text_recorded_when_overlaid(tmp_path, monkeypatch):
    """压字成功 → cover_text 存 JSON; 没压字(hook off/自带封面) → 空串。"""
    import json
    p = _src_cover(tmp_path)
    monkeypatch.setattr(downloader, "_cover_text",
                        lambda item, cfg: {"main": "钩子标题", "sub": "副"})
    out = downloader.build_covers("nope.mp4", {"orig_title": "t"}, {}, tmp_path,
                                  src_cover=str(p))
    assert json.loads(out["cover_text"]) == {"main": "钩子标题", "sub": "副"}

    p2 = _src_cover(tmp_path)
    out = downloader.build_covers("nope.mp4", {"orig_title": "t"},
                                  {"settings": {"cover_hook_text": False}},
                                  tmp_path, src_cover=str(p2))
    assert out["cover_text"] == ""
    out = downloader.build_covers("nope.mp4", {"orig_title": "t"}, {}, tmp_path,
                                  src_cover=str(p2), as_is=True)
    assert out["cover_text"] == ""          # 自带封面原样用, 无字可回显


def test_rebuild_text_records_plain_clears(tmp_path):
    """压字/AI写把字存进 cover_text, 去字/上传清空——抽屉重开回显一致。"""
    import json, pytest
    pytest.importorskip("PIL")
    p = _src_cover(tmp_path)
    item = {"id": 1, "cover_path": str(p), "line": "x"}
    out = downloader.rebuild_covers(item, {}, "text", "新主标题", "副题")
    assert json.loads(out["cover_text"]) == {"main": "新主标题", "sub": "副题"}
    assert out["text"] == {"main": "新主标题", "sub": "副题"}
    out = downloader.rebuild_covers(item, {}, "plain")
    assert out["cover_text"] == "" and "text" not in out


def test_rebuild_overlay_failure_records_nothing(tmp_path, monkeypatch):
    """压字失败(字体缺失等)不能把没压上的字记成已压——否则回显骗人。"""
    import pytest
    pytest.importorskip("PIL")
    p = _src_cover(tmp_path)
    monkeypatch.setattr(downloader, "_overlay_cover_text", lambda *a, **k: False)
    item = {"id": 1, "cover_path": str(p)}
    out = downloader.rebuild_covers(item, {}, "text", "标题", "")
    assert out["cover_text"] == "" and "text" not in out
