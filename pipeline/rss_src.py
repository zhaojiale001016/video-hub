"""RSS/Atom 订阅源: 兼容 RSSHub/博客/频道 feed, 把条目转成 yt-dlp 可下载 URL。"""
import hashlib
import logging
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

import httpx

from . import config as C

log = logging.getLogger("rss_src")


def is_rss_source(src: dict) -> bool:
    return (src.get("kind") or src.get("type") or "").lower() in ("rss", "atom", "feed")


def _text(el, names):
    for n in names:
        x = el.find(n)
        if x is not None and (x.text or "").strip():
            return x.text.strip()
    # Atom namespace
    for ch in list(el):
        tag = ch.tag.rsplit("}", 1)[-1]
        if tag in names and (ch.text or "").strip():
            return ch.text.strip()
    return ""


def _link(el) -> str:
    for ch in list(el):
        if ch.tag.rsplit("}", 1)[-1] != "link":
            continue
        href = ch.attrib.get("href") or (ch.text or "").strip()
        rel = ch.attrib.get("rel", "alternate")
        if href and rel in ("alternate", ""):
            return href.strip()
    return ""


def _parse_dur(text: str) -> int:
    """itunes:duration 三种写法('HH:MM:SS'/'MM:SS'/秒数) → 秒, 解析失败 0。"""
    parts = (text or "").strip().split(":")
    try:
        if len(parts) == 1:
            return int(float(parts[0]))
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(float(parts[1]))
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(float(parts[2]))
    except (ValueError, TypeError):
        return 0
    return 0


def _duration(el) -> int:
    """摘条目时长秒数: itunes:duration 文本 或 media:content 等元素的 duration 属性(秒)。
    feed 不带时长则 0——时长过滤与质量打分对空值都按无数据处理。"""
    for ch in el.iter():
        tag = ch.tag.rsplit("}", 1)[-1].lower()
        if tag == "duration" and (ch.text or "").strip():
            d = _parse_dur(ch.text)
            if d:
                return d
        attr = (ch.attrib.get("duration") or "").strip()
        if attr and attr.replace(".", "", 1).isdigit():
            d = int(float(attr))
            if d:
                return d
    return 0


def _entries(xml_text: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    nodes = root.findall(".//item") or root.findall(".//{*}entry")
    out = []
    for e in nodes:
        link = _text(e, ["link"]) or _link(e)
        enc = e.find("enclosure")
        if enc is not None and (enc.attrib.get("type") or "").startswith("video"):
            link = enc.attrib.get("url") or link
        guid = _text(e, ["guid", "id"]) or link
        title = _text(e, ["title"])
        desc = _text(e, ["description", "summary", "content", "encoded"])
        author = _text(e, ["author", "creator"])
        pub = _text(e, ["pubDate", "published", "updated"])
        upload = ""
        if pub:
            try:
                upload = parsedate_to_datetime(pub).strftime("%Y%m%d")
            except Exception:
                pass
        if link:
            out.append({"id": guid or link, "url": link, "title": title or link,
                        "desc": re.sub(r"<[^>]+>", " ", desc)[:2000],
                        "uploader": author, "upload_date": upload,
                        "duration": _duration(e)})
    return out


def canonical_media_id(url: str) -> tuple[str, str]:
    """尽量把 RSS 链接归一到平台真实视频 id, 与频道订阅去重。"""
    u = url or ""
    m = re.search(r"[?&]v=([\w-]{6,20})", u) or re.search(r"youtu\.be/([\w-]{6,20})", u)
    if m:
        return "youtube", m.group(1)
    m = re.search(r"(BV[0-9A-Za-z]{8,12})", u)
    if m:
        return "bilibili", m.group(1)
    m = re.search(r"douyin\.com/(?:video|note)/(\d+)", u)
    if m:
        return "douyin", m.group(1)
    return "rss", hashlib.sha1(u.encode()).hexdigest()[:18]


def poll(src: dict, cfg: dict, db) -> dict:
    stats = {"source": src["name"], "found": 0, "new": 0, "skipped": 0, "error": ""}
    url = (src.get("url") or "").strip()
    try:
        headers = {"User-Agent": "video-hub/3.0 RSS reader"}
        r = httpx.get(url, headers=headers, timeout=25, follow_redirects=True,
                      proxy=C.proxy(cfg) or None)
        r.raise_for_status()
        entries = _entries(r.text)
    except Exception as e:
        stats["error"] = str(e)[:300]
        return stats
    from .downloader import _blocked
    limit = int(src.get("limit") or src.get("poll_limit") or C.get_setting(cfg, "poll_limit", 15))
    limit = min(limit, int(C.get_setting(cfg, "per_source_poll_cap", 15) or 15))
    entries = entries[:limit]
    stats["found"] = len(entries)
    for e in entries:
        reason = _blocked(e, cfg, src)
        if reason:
            stats["skipped"] += 1
            continue
        platform, sid = canonical_media_id(e["url"])
        item = {"source_name": src["name"], "line": src.get("line", ""),
                "platform": platform, "source_id": sid,
                "source_url": e["url"], "orig_title": e["title"],
                "orig_desc": e["desc"], "uploader": e["uploader"],
                "duration": e.get("duration") or 0, "upload_date": e["upload_date"],
                "tid": src.get("tid") or 0}
        # 同频道订阅的口径一致: 视频号新但同人同标题已存在 → 重用标题的重复内容, 不入队
        if (db.find_source(platform, sid) is None
                and db.dup_title_exists(item["uploader"], item["orig_title"])):
            stats["skipped"] += 1
            continue
        if db.insert_item(item) is not None:
            stats["new"] += 1
    return stats
