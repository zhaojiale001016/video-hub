"""抖音源适配层: vendor/douyindl(F2→DLPanda→HelloTik→PeanutDL 解析链)薄封装。

来源: 借鉴 cacity/VideoHub 的 src/douyin 包(vendored, 见 vendor/douyindl/PATCHES.md)。

- 单条视频/图集链接: 公共解析链兜底, 不装 f2 也能跑(F2Provider 自动降级)
- 用户主页订阅(src.type="douyin" 或 url 为 /user/ 链接): 需 `pip install f2`
  + 抖音 cookie(settings.douyin_cookie 或环境变量 DOUYIN_COOKIE)
- 产物命名向 yt-dlp 线看齐(video.<ext>), 黑段/封面/字幕流程完全复用
"""
import asyncio
import logging
import os
import sys
from pathlib import Path

from . import config as C

log = logging.getLogger("douyin_src")

_VENDOR = Path(__file__).resolve().parent.parent / "vendor"
if str(_VENDOR) not in sys.path:
    sys.path.insert(0, str(_VENDOR))

_HOSTS = ("douyin.com", "iesdouyin.com")


def is_douyin_url(url: str) -> bool:
    u = (url or "").lower()
    return any(h in u for h in _HOSTS)


def is_profile_url(url: str) -> bool:
    try:
        from douyindl.utils import DouyinUtils
        return bool(DouyinUtils.is_user_profile_url(url or ""))
    except Exception:
        return "/user/" in (url or "")


def _douyin_cfg(cfg: dict, download_dir: str = "data/downloads/_douyin"):
    from douyindl.config import DouyinConfig
    dc = {"download_dir": download_dir,
          "remove_watermark": True,
          "cookie": (C.get_setting(cfg, "douyin_cookie")
                     or os.environ.get("DOUYIN_COOKIE") or None)}
    proxy = C.proxy(cfg)
    if proxy:
        dc["proxy"] = proxy
    return DouyinConfig(dc)


def download_video(url: str, item_dir: Path, cfg: dict) -> None:
    """下一条抖音视频/图集到 item_dir(video.<ext>[+video.jpg]), 失败抛错。
    与 yt-dlp 产物同布局, 由调用方继续走黑段/封面/字幕统一流程。"""
    from douyindl.downloader import DouyinDownloader
    raw_dir = item_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    dl = DouyinDownloader(config=_douyin_cfg(cfg, str(raw_dir)))
    res = dl.download_video(url, download_dir=str(raw_dir))
    if not res.get("success"):
        raise RuntimeError(f"抖音下载失败: {res.get('error', 'unknown')[:200]}")
    files = [Path(e["path"]) for e in (res.get("downloaded_files") or [])
             if e.get("path") and Path(e["path"]).exists()]
    if not files:                       # 兼容返回里没清单的情况: 目录里找
        files = [p for p in raw_dir.rglob("*") if p.is_file()]
    vids = sorted((p for p in files if p.suffix.lower() in
                   (".mp4", ".mov", ".webm", ".mkv")), key=lambda p: -p.stat().st_size)
    imgs = sorted((p for p in files if p.suffix.lower() in
                   (".jpg", ".jpeg", ".png", ".webp")), key=lambda p: -p.stat().st_size)
    if not vids:
        raise RuntimeError("抖音下载完成但无视频文件(可能是图集)")
    import shutil
    shutil.move(str(vids[0]), item_dir / f"video{vids[0].suffix.lower()}")
    if imgs and not (item_dir / "video.jpg").exists():
        shutil.move(str(imgs[0]), item_dir / f"video{imgs[0].suffix.lower()}")
    shutil.rmtree(raw_dir, ignore_errors=True)


def list_user_videos(user_url: str, cfg: dict, limit: int = 20) -> list[dict]:
    """f2 拉用户主页作品元数据。返回 [{aweme_id,title,duration,create_time}]。"""
    cookie = (C.get_setting(cfg, "douyin_cookie")
              or os.environ.get("DOUYIN_COOKIE") or "")
    if not cookie:
        raise RuntimeError("抖音主页订阅需要 cookie: 设置 douyin_cookie 或环境变量 DOUYIN_COOKIE")
    try:
        from f2.apps.douyin.handler import DouyinHandler
        from f2.apps.douyin.utils import SecUserIdFetcher
        from f2.utils.utils import extract_valid_urls
    except ImportError:
        raise RuntimeError("抖音主页订阅需要 f2: pip install f2 "
                           "(单条视频链接不需要)")

    kwargs = {"headers": {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 "
                          "Safari/537.36 Edg/130.0.0.0",
                          "Referer": "https://www.douyin.com/"},
              "proxies": {"http://": None, "https://": None},
              "timeout": 10, "cookie": cookie}

    async def _go():
        urls = extract_valid_urls([user_url])
        if not urls:
            raise RuntimeError("无法从输入提取抖音主页链接")
        sec = await SecUserIdFetcher.get_sec_user_id(urls[0])
        if not sec:
            raise RuntimeError("解析 sec_user_id 失败(主页非公开或链接有误)")
        handler = DouyinHandler(kwargs)
        out = []
        async for page in handler.fetch_user_post_videos(
                sec_user_id=sec, page_counts=20,
                max_counts=limit if limit > 0 else None):
            for it in page._to_list():
                if it.get("aweme_id"):
                    out.append({"aweme_id": str(it["aweme_id"]),
                                "title": it.get("desc") or "",
                                "duration": (it.get("duration") or 0) / 1000
                                if (it.get("duration") or 0) > 1000
                                else (it.get("duration") or 0),
                                "create_time": it.get("create_time") or 0})
        return out
    return asyncio.run(_go())


def poll(src: dict, cfg: dict, db) -> dict:
    """轮询一个抖音源: 主页→拉作品列表入库; 视频/图集链接→单条入库。"""
    stats = {"source": src["name"], "found": 0, "new": 0, "skipped": 0, "error": ""}
    url = (src.get("url") or "").strip()
    try:
        if is_profile_url(url):
            limit = int(src.get("limit") or src.get("poll_limit") or C.get_setting(cfg, "poll_limit", 15))
            entries = [{"id": v["aweme_id"], "title": v["title"],
                        "url": f"https://www.douyin.com/video/{v['aweme_id']}",
                        "duration": v.get("duration") or 0,
                        "uploader": ""}
                       for v in list_user_videos(url, cfg, limit)]
        else:
            entries = [{"id": url, "title": src.get("title") or "",
                        "url": url, "duration": 0, "uploader": ""}]
    except Exception as e:
        stats["error"] = str(e)[:300]
        log.warning("douyin poll %s failed: %s", src["name"], e)
        return stats
    stats["found"] = len(entries)
    from .downloader import _blocked
    for e in entries:
        if not e["id"]:
            continue
        reason = _blocked(e, cfg, src)
        if reason:
            stats["skipped"] += 1
            continue
        item = {"source_name": src["name"], "line": src.get("line", ""),
                "platform": "douyin", "source_id": str(e["id"]),
                "source_url": e["url"], "orig_title": e["title"] or url,
                "orig_desc": "", "uploader": e.get("uploader") or "",
                "duration": e.get("duration") or 0, "upload_date": "",
                "tid": src.get("tid") or 0}
        # 与其他源同口径: 视频号新但同人同标题已存在 → 重用标题的重复内容, 不入队
        if (db.find_source("douyin", str(e["id"])) is None
                and db.dup_title_exists(item["uploader"], item["orig_title"])):
            stats["skipped"] += 1
            continue
        if db.insert_item(item) is not None:
            stats["new"] += 1
    return stats
