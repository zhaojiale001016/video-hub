"""回归: platform=local 的条目(本地导入/clip转条目)无论有没有 source_url,
都永远不该走 yt-dlp 重下——文件被清理后重试必须报错而不是把母片/原URL拉下来。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from pipeline.downloader import download_item


def test_local_item_never_redownloads_even_with_source_url(tmp_path, monkeypatch):
    """clip_to_item 会继承母素材 source_url; skip 删文件+unskip 回 new 后,
    若守卫放行, yt-dlp 会把母片全片下载覆盖剪辑语义——必须抛错。"""
    from pipeline import config as C
    cfg = {"settings": {"download_dir": str(tmp_path)}}
    item = {"id": 1, "platform": "local",
            "source_url": "https://youtube.com/watch?v=parent",   # clip 继承母片 URL
            "source_name": "clip:3", "orig_title": "二创剪辑"}
    with pytest.raises(RuntimeError, match="重新导入"):
        download_item(item, cfg)


def test_local_item_without_url_also_raises(tmp_path):
    from pipeline import config as C
    cfg = {"settings": {"download_dir": str(tmp_path)}}
    item = {"id": 2, "platform": "local", "source_url": "", "source_name": "s", "orig_title": "x"}
    with pytest.raises(RuntimeError, match="重新导入"):
        download_item(item, cfg)
