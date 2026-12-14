"""SponsorBlock 净片: settings.sponsorblock=remove/mark 时下载 opts 要带上
对应类别集, off/未配时不带。YouTube 以外源 yt-dlp 自己会跳过, 不影响。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import downloader


def _capture(monkeypatch):
    """拦 YoutubeDL 捕获构建出来的 opts; 不落任何文件, download_item 返回空路径。"""
    cap = {}

    class FakeYDL:
        def __init__(self, opts):
            cap.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def download(self, urls):
            return 0

    monkeypatch.setattr(downloader, "YoutubeDL", FakeYDL)
    return cap


def _run(tmp_path, monkeypatch, settings):
    cap = _capture(monkeypatch)
    cfg = {"settings": {"download_dir": str(tmp_path), "archive_file": str(tmp_path / "arc.txt"),
                        **settings}}
    item = {"id": 9, "platform": "youtube", "source_url": "https://youtube.com/watch?v=x",
            "source_name": "s", "orig_title": "t"}
    try:
        downloader.download_item(item, cfg)   # FakeYDL 不落文件, 末尾必然 no video file
    except RuntimeError:
        pass
    return cap


def test_off_by_default_no_sponsorblock_opts(tmp_path, monkeypatch):
    cap = _run(tmp_path, monkeypatch, {})
    assert "sponsorblock_remove" not in cap and "sponsorblock_mark" not in cap


def test_cookies_browser_passes_ytdlp_tuple(tmp_path, monkeypatch):
    cap = _run(tmp_path, monkeypatch, {"cookies_browser": "chrome"})
    assert cap.get("cookiesfrombrowser") == ("chrome",)


def test_cookies_browser_supports_profile_suffix(tmp_path, monkeypatch):
    cap = _run(tmp_path, monkeypatch, {"cookies_browser": "chrome:Default"})
    assert cap.get("cookiesfrombrowser") == ("chrome", "Default")


def test_unconfigured_proxy_forces_direct_connection(tmp_path, monkeypatch):
    """macOS 系统代理会被 yt-dlp 隐式拾取; 未显式配置时必须强制直连,
    否则系统代理坏掉会把轮询/下载拖死在 SSL EOF。"""
    monkeypatch.delenv("https_proxy", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    cap = _run(tmp_path, monkeypatch, {})
    assert cap.get("proxy") == ""


def test_explicit_proxy_wins_over_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("https_proxy", "http://env-proxy:7890")
    cap = _run(tmp_path, monkeypatch, {"proxy": "http://cfg-proxy:7890"})
    assert cap.get("proxy") == "http://cfg-proxy:7890"


def test_environment_proxy_is_used_when_setting_is_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("https_proxy", "http://env-proxy:7890")
    cap = _run(tmp_path, monkeypatch, {"proxy": ""})
    assert cap.get("proxy") == "http://env-proxy:7890"


def test_remove_mode_passes_default_categories(tmp_path, monkeypatch):
    cap = _run(tmp_path, monkeypatch, {"sponsorblock": "remove"})
    assert cap.get("sponsorblock_remove") == {"sponsor", "selfpromo", "interaction",
                                              "intro", "outro"}
    assert "sponsorblock_mark" not in cap


def test_mark_mode_marks_without_removing(tmp_path, monkeypatch):
    cap = _run(tmp_path, monkeypatch, {"sponsorblock": "mark"})
    assert cap.get("sponsorblock_mark")
    assert "sponsorblock_remove" not in cap


def test_custom_categories_override(tmp_path, monkeypatch):
    cap = _run(tmp_path, monkeypatch, {"sponsorblock": "remove",
                                       "sponsorblock_cats": ["sponsor"]})
    assert cap.get("sponsorblock_remove") == {"sponsor"}


def test_min_height_is_a_hard_quality_floor_in_format_selector(tmp_path, monkeypatch):
    """源级 min_height 是清晰度下限: 不达标的流不该悄悄下载低清版。"""
    monkeypatch.setattr(downloader.C, "get_source",
                        lambda cfg, name: {"name": "s", "min_height": 720})
    cap = _run(tmp_path, monkeypatch, {})
    fmt = cap.get("format") or ""
    assert "[height>=720]" in fmt
    assert not fmt.endswith("/b")          # 无兜底低清格式


def test_min_height_postprobe_covers_douyin_and_deletes_low_quality_file(tmp_path, monkeypatch):
    """抖音等专用链绕开 yt-dlp format selector: 下载后真实探测高度, 低清同样判质量不达标。"""
    import pytest
    from pipeline import assets

    class FakeYDL:
        def __init__(self, opts): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def download(self, urls):
            (tmp_path / "9" / "video.mp4").write_bytes(b"fake")

    monkeypatch.setattr(downloader, "YoutubeDL", FakeYDL)
    monkeypatch.setattr(downloader.C, "get_source",
                        lambda cfg, name: {"name": "s", "min_height": 720})
    monkeypatch.setattr(assets, "probe_media", lambda p: {"exists": True, "height": 480})
    cfg = {"settings": {"download_dir": str(tmp_path), "archive_file": str(tmp_path / "arc.txt")}}
    item = {"id": 9, "platform": "youtube", "source_url": "https://youtube.com/watch?v=x",
            "source_name": "s", "orig_title": "t"}
    with pytest.raises(downloader.QualityFloorError, match="720p"):
        downloader.download_item(item, cfg)
    assert not (tmp_path / "9" / "video.mp4").exists()


def test_quality_floor_marks_item_skipped_not_failed(tmp_path, monkeypatch):
    """清晰度筛选命中是 skip 语义: 不进 failed, 不诱导人工做确定性无效重试。"""
    from pipeline.db import DB
    db = DB(str(tmp_path / "t.db"))
    iid = db.insert_item({"source_name": "s", "line": "sports", "platform": "youtube",
                          "source_id": "x", "source_url": "https://youtube.com/watch?v=x",
                          "orig_title": "t"})
    cfg = {"settings": {"download_dir": str(tmp_path / "dl"), "precheck_before_download": False,
                        "daily_download_limit": 0, "min_free_gb": 0}}
    monkeypatch.setattr(downloader, "download_item",
                        lambda item, cfg: (_ for _ in ()).throw(downloader.QualityFloorError("清晰度低于源下限 720p")))
    out = downloader.process_new_items(cfg, db, item_ids=[iid], ignore_cap=True)
    assert db.get(iid)["status"] == "skipped"
    assert "清晰度" in (db.get(iid)["fail_reason"] or "")
    assert out and not out[0]["ok"]


def test_prefer_high_fps_selector_falls_back_without_breaking_height_floor(tmp_path, monkeypatch):
    monkeypatch.setattr(downloader.C, "get_source",
                        lambda cfg, name: {"name": "s", "min_height": 720})
    cap = _run(tmp_path, monkeypatch, {"prefer_high_fps": True})
    fmt = cap.get("format") or ""
    high, normal = fmt.split("/bv*[height<=1080][height>=720][ext=mp4]", 1)
    assert "[fps>=50]" in high and "[fps>=50]" not in normal          # 高帧率档在普通档前
    assert "[height>=720]" in fmt
    assert fmt.count("[height>=720]") >= 3                              # 每条回退都守住下限
