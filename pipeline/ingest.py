"""单链接快速采集: 粘贴 URL → 元数据探测 → 标准条目入库。"""
import hashlib
import re

from yt_dlp import YoutubeDL

from . import douyin_src
from .downloader import _base_opts
from .rss_src import canonical_media_id


def inspect_url(url: str, cfg: dict) -> dict:
    """yt-dlp 只读解析; 失败时退化为 URL 哈希条目, 让下载阶段报真实错误。"""
    url = (url or "").strip()
    if not re.match(r"https?://", url):
        raise ValueError("url 须为 http(s) 链接")
    if douyin_src.is_douyin_url(url):
        platform, sid = canonical_media_id(url)
        return {"platform": platform, "source_id": sid, "source_url": url,
                "orig_title": url, "orig_desc": "", "uploader": "", "duration": 0,
                "upload_date": ""}
    try:
        with YoutubeDL(_base_opts(cfg) | {"extract_flat": False, "noplaylist": True}) as ydl:
            info = ydl.extract_info(url, download=False) or {}
        platform = (info.get("extractor") or "url").split(":")[0]
        sid = str(info.get("id") or hashlib.sha1(url.encode()).hexdigest()[:18])
        return {"platform": platform, "source_id": sid,
                "source_url": info.get("webpage_url") or url,
                "orig_title": info.get("title") or url,
                "orig_desc": (info.get("description") or "")[:2000],
                "uploader": info.get("uploader") or info.get("channel") or "",
                "duration": info.get("duration") or 0,
                "upload_date": info.get("upload_date") or ""}
    except Exception:
        platform, sid = canonical_media_id(url)
        if platform == "rss":
            sid = hashlib.sha1(url.encode()).hexdigest()[:18]
        return {"platform": platform, "source_id": sid, "source_url": url,
                "orig_title": url, "orig_desc": "", "uploader": "", "duration": 0,
                "upload_date": ""}


def import_url(url: str, cfg: dict, db, line: str = "url", tid: int = 0,
               source_name: str = "单链接导入") -> dict:
    meta = inspect_url(url, cfg)
    meta.update({"source_name": source_name, "line": line or "url", "tid": tid or 0})
    iid = db.insert_item(meta)
    if iid is None:
        old = db.find_source(meta["platform"], meta["source_id"]) or {}
        return {"ok": False, "id": old.get("id"), "error": f"该链接已在队列中(#{old.get('id')})"}
    return {"ok": True, "id": iid, "platform": meta["platform"], "title": meta["orig_title"]}
