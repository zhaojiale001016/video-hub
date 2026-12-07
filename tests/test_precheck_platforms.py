"""多平台撞稿预检: targets 过滤 / platform 标记 / 无搜索平台跳过 / B站代理探测。"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline import precheck, missions


@pytest.fixture()
def cfg():
    return {"sources_file": "config/sources.example.yaml"}


def _patch(monkeypatch, bili_hit=None, yt_hit=None, sessdata=True):
    monkeypatch.setattr(missions, "_sessdata", lambda c: sessdata)
    calls = []

    def fake_bili(c, q, k, mid, bvs, excl=frozenset()):
        calls.append("bilibili")
        return bili_hit

    def fake_yt(c, q, k, mid, bvs, excl=frozenset()):
        calls.append("youtube")
        return yt_hit

    monkeypatch.setattr(precheck, "_BACKENDS",
                        {"bilibili": fake_bili, "youtube": fake_yt})
    return calls


HIT = {"bvid": "BV9", "title": "撞车稿", "author": "x", "sim": 0.9}


def test_unchecked_bilibili_never_searched_even_with_sessdata(cfg, monkeypatch):
    """实战投诉根因: 只勾选抖音时即使有B站登录态也不搜B站——
    旧逻辑 sessdata 强制注入(代理语料), 取消勾选照样撞稿拦截, 平台语义错误。
    B站撞车检测只比对B站语料, 不投B站就没有检测意义。"""
    calls = _patch(monkeypatch, bili_hit=HIT)
    assert precheck.check_collision(cfg, {"title": "t", "orig_title": "o"},
                                    targets={"douyin"}) is None
    assert calls == []


def test_targets_only_searched(cfg, monkeypatch):
    """勾了B站才搜B站, YouTube 不在目标不搜。"""
    calls = _patch(monkeypatch, bili_hit=HIT)
    hit = precheck.check_collision(cfg, {"title": "t", "orig_title": "o"},
                                   targets={"bilibili", "douyin"})
    assert calls == ["bilibili"]
    assert hit["platform"] == "bilibili"


def test_youtube_searched_when_targeted(cfg, monkeypatch):
    calls = _patch(monkeypatch, yt_hit=HIT, sessdata=False)
    hit = precheck.check_collision(cfg, {"title": "t", "orig_title": "o"},
                                   targets={"youtube", "douyin"})
    assert calls == ["youtube"]
    assert hit["platform"] == "youtube"


def test_no_sessdata_skips_bilibili(cfg, monkeypatch):
    """未勾B站且无登录态 → 无可搜平台 → 不撞。"""
    calls = _patch(monkeypatch, sessdata=False)
    assert precheck.check_collision(
        cfg, {"title": "t", "orig_title": "o"}, targets={"douyin"}) is None
    assert calls == []


def test_nonsearchable_never_called(cfg, monkeypatch):
    """douyin/kuaishou/xhs/tencent 无公开搜索 → 永远不进后端。"""
    calls = _patch(monkeypatch, sessdata=False)
    precheck.check_collision(cfg, {"title": "t", "orig_title": "o"},
                             targets={"douyin", "kuaishou", "xiaohongshu"})
    assert calls == []


def test_below_threshold_passes(cfg, monkeypatch):
    _patch(monkeypatch, bili_hit={**HIT, "sim": 0.5})
    assert precheck.check_collision(cfg, {"title": "t", "orig_title": "o"},
                                    targets={"bilibili"}, threshold=0.72) is None


def test_youtube_search_uses_downloader_proxy_policy(monkeypatch):
    """撞稿预检里的 ytsearch 也必须遵守统一直连/显式代理语义,
    否则 macOS 系统代理会让预检先于下载卡死。"""
    import yt_dlp
    cap = {}

    class FakeYDL:
        def __init__(self, opts):
            cap.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=False):
            return {"entries": []}

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.delenv("https_proxy", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    precheck._search_youtube({"settings": {}}, ["x"], 1, 0, set())
    assert cap.get("proxy") == ""
