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
