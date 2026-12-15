"""pipeline/watermark: 水印矩形解析 + delogo 端到端(合成视频)。"""
import subprocess
from pathlib import Path

import pytest

from pipeline import watermark


def test_resolve_corner_math():
    r = watermark.resolve_regions(
        [{"corner": "br", "w": 200, "h": 60, "margin": 20}], 1920, 1080)
    assert r == [{"x": 1920 - 200 - 20, "y": 1080 - 60 - 20, "w": 200, "h": 60}]


def test_resolve_pct_and_absolute():
    r = watermark.resolve_regions(
        [{"corner": "tl", "wpct": 0.1, "hpct": 0.1, "margin": 10},
         {"x": 500, "y": 300, "w": 100, "h": 50}], 1000, 800)
    assert r[0] == {"x": 10, "y": 10, "w": 100, "h": 80}
    assert r[1] == {"x": 500, "y": 300, "w": 100, "h": 50}


def test_resolve_edge_clamping():
    """贴边矩形会致 delogo 插值失败——强制内缩到 >=2px。"""
    r = watermark.resolve_regions(
        [{"corner": "tl", "w": 100, "h": 60, "margin": 0}], 1920, 1080)
    assert r[0]["x"] == 2 and r[0]["y"] == 2
    r = watermark.resolve_regions(
        [{"corner": "br", "w": 2000, "h": 1200}], 1920, 1080)      # 超尺寸收缩
    assert r[0]["w"] <= 1916 and r[0]["h"] <= 1076
    assert r[0]["x"] >= 2 and r[0]["y"] >= 2


def test_resolve_skips_invalid():
    assert watermark.resolve_regions(
        [{"corner": "tl", "w": 4, "h": 4}, {"w": "abc"}, {}], 1920, 1080) == []


def _make_marked_video(path: Path):
    """蓝底 + 左上白色块(模拟水印) 320x240, 1s。"""
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "color=blue:size=320x240:duration=1:rate=10",
         "-vf", "drawbox=x=8:y=8:w=60:h=30:color=white:t=fill",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        check=True)


def _corner_luminance(video: Path) -> float:
    out = video.with_suffix(".png")
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-i", str(video), "-frames:v", "1", str(out)], check=True)
    from PIL import Image
    im = Image.open(out).convert("L")
    px = [im.getpixel((x, y)) for x in range(9, 66, 10) for y in range(9, 36, 10)]
    return sum(px) / len(px)


@pytest.mark.skipif(subprocess.run(["which", "ffmpeg"], capture_output=True).returncode != 0,
                    reason="ffmpeg 不可用")
def test_delogo_removes_block(tmp_path):
    v = tmp_path / "video.mp4"
    _make_marked_video(v)
    assert _corner_luminance(v) > 200                       # 水印块在(白)
    out = watermark.delogo_video(
        str(v), [{"corner": "tl", "w": 80, "h": 50, "margin": 4}])
    assert out == str(v)                                    # 原路径被换成干净版
    assert _corner_luminance(v) < 200                       # 白块被抹成模糊蓝


def test_delogo_no_regions_noop(tmp_path):
    v = tmp_path / "video.mp4"
    _make_marked_video(v)
    assert watermark.delogo_video(str(v), [{"w": "abc"}]) is None
    assert not (tmp_path / "video_clean.mp4").exists()


def test_failed_delogo_removes_partial_output(tmp_path, monkeypatch):
    v = tmp_path / "video.mp4"
    v.write_bytes(b"source")
    monkeypatch.setattr(watermark, "_probe_size", lambda _: (320, 240))

    class R:
        returncode = 1
        stderr = "delogo boom"

    def fake_run(cmd, **kwargs):
        (tmp_path / "video_clean.mp4").write_bytes(b"partial")
        return R()
    monkeypatch.setattr(watermark.subprocess, "run", fake_run)
    assert watermark.delogo_video(str(v), [{"corner": "tl", "w": 80, "h": 50}]) is None
    assert not (tmp_path / "video_clean.mp4").exists()
    assert v.read_bytes() == b"source"


def test_delogo_bad_spec_types_noop(tmp_path):
    """watermark: true / 字符串等非列表值不崩, 直接 no-op。"""
    v = tmp_path / "video.mp4"
    _make_marked_video(v)
    assert watermark.delogo_video(str(v), True) is None
    assert watermark.delogo_video(str(v), "tl") is None


def _make_marked_motion(path: Path):
    """运动场景(mandelbrot 每帧都变) + 左上固定半透明白块(模拟水印) 4s。"""
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "mandelbrot=size=320x240:rate=15", "-t", "4",
         "-vf", "drawbox=x=8:y=8:w=60:h=30:color=white@0.4:t=fill",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        check=True)


@pytest.mark.skipif(subprocess.run(["which", "ffmpeg"], capture_output=True).returncode != 0,
                    reason="ffmpeg 不可用")
def test_detect_marks_finds_static_overlay(tmp_path):
    """运动视频里的固定叠加物应被识别为水印(左上)。"""
    v = tmp_path / "marked.mp4"
    _make_marked_motion(v)
    marks = watermark.detect_marks(str(v))
    assert len(marks) == 1
    m = marks[0]
    assert m["x"] < 80 and m["y"] < 80                        # 左上区
    assert m["x"] + m["w"] >= 68                              # 覆盖住 8..68 的块


@pytest.mark.skipif(subprocess.run(["which", "ffmpeg"], capture_output=True).returncode != 0,
                    reason="ffmpeg 不可用")
def test_detect_marks_static_scene_noop(tmp_path):
    """纯静止画面: 边缘位置不动且像素值也冻死(std≈0), 被判为场景而非水印。"""
    v = tmp_path / "still.mp4"
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "color=blue:size=320x240:duration=3:rate=10",
         "-vf", "drawbox=x=8:y=8:w=60:h=30:color=white:t=fill",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(v)],
        check=True)
    assert watermark.detect_marks(str(v)) == []


@pytest.mark.skipif(subprocess.run(["which", "ffmpeg"], capture_output=True).returncode != 0,
                    reason="ffmpeg 不可用")
def test_delogo_auto_end_to_end(tmp_path):
    """auto 模式: 检测到左上水印 → 抹除 → 落回原路径, 角部亮度显著下降。"""
    v = tmp_path / "video.mp4"
    _make_marked_motion(v)
    before = _corner_luminance(v)
    out = watermark.delogo_video(str(v), "auto")
    assert out == str(v)
    assert _corner_luminance(v) < before - 40
