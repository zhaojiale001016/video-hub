"""yt-dlp 订阅源轮询与视频下载。"""
import glob
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from yt_dlp import YoutubeDL
from yt_dlp.cookies import CookieLoadError, SUPPORTED_BROWSERS
from yt_dlp.utils import DownloadError, YoutubeDLError

from . import audience
from . import config as C
from . import errfmt
from . import jobctl
from .db import DB

log = logging.getLogger("downloader")


class QualityFloorError(RuntimeError):
    """源配置了 min_height, 实际可用/下载结果低于清晰度下限。"""


class CookieConfigError(ValueError):
    """cookies_browser 配置非法——环境级故障, 不该逐条刷死队列。"""


class DiskLowError(RuntimeError):
    """磁盘水位不足——环境级闸门, 不是单条稿件失败。"""

# SponsorBlock 默认切掉类别: 赞助广告/自我推广/求三连互动/片头/片尾(众包库仅覆盖 YouTube)
SB_DEFAULT_CATS = ["sponsor", "selfpromo", "interaction", "intro", "outro"]


def _cookies_browser_spec(raw: str) -> tuple | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    browser, sep, profile = raw.partition(":")
    browser = browser.strip().lower()
    if browser not in SUPPORTED_BROWSERS:
        raise CookieConfigError(f"不支持的 cookies_browser: {browser!r}")
    profile = profile.strip()
    return (browser, profile) if sep and profile else (browser,)


def _cookie_env_error(exc: Exception) -> bool:
    """浏览器 cookie 配置/钥匙串读取失败是环境级故障, 不是单稿故障。"""
    return (isinstance(exc, (CookieLoadError, CookieConfigError))
            or "failed to load cookies" in str(exc).lower())


def _base_opts(cfg: dict) -> dict:
    opts = {"quiet": True, "no_warnings": True, "ignoreerrors": True,
            "noplaylist": True, "socket_timeout": 30}
    opts["proxy"] = C.proxy(cfg) or ""
    cookies = C.get_setting(cfg, "cookies_file")
    if cookies:
        opts["cookiefile"] = C.abs_path(cfg, cookies)
    if spec := _cookies_browser_spec(C.get_setting(cfg, "cookies_browser", "")):
        opts["cookiesfrombrowser"] = spec
    return opts


def _line_list_setting(cfg: dict, key: str) -> list[str]:
    raw = C.get_setting(cfg, key, []) or []
    if isinstance(raw, str):
        raw = raw.split(",")
    out = []
    for x in raw if isinstance(raw, list) else []:
        ln = str(x).strip()
        if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,19}", ln) and ln not in out:
            out.append(ln)
    return out


def focus_lines(cfg: dict) -> list[str]:
    """经营聚焦线。空列表=不启用聚焦调度；列表顺序只作配置表达，线内仍按质量/水位公平轮转。"""
    return _line_list_setting(cfg, "focus_lines")


def focus_core_lines(cfg: dict) -> list[str]:
    """聚焦线里的核心经营线。用于加权轮转，通常应是 focus_lines 子集。"""
    return _line_list_setting(cfg, "focus_core_lines")


def focus_core_weight(cfg: dict) -> int:
    """核心线每轮加权倍数，限制在 1~4，防手写配置把长线彻底饿死。"""
    try:
        w = int(C.get_setting(cfg, "focus_core_weight", 2) or 2)
    except (TypeError, ValueError):
        w = 2
    return min(max(w, 1), 4)


def focus_mode(cfg: dict) -> str:
    """priority=聚焦线优先、其他线补位; exclusive=批量轮询/下载/发布只跑聚焦线。

    exclusive 只影响批量调度；手动点名下载/发布仍是用户显式操作，不被拦截。
    源本身不删不停，留在线路资产里，随时可把模式调回 priority。"""
    mode = str(C.get_setting(cfg, "focus_mode", "priority") or "priority").strip()
    return mode if mode in ("priority", "exclusive") else "priority"


def partition_focus(items: list[dict], cfg: dict) -> tuple[list[dict], list[dict]]:
    """稳定二分聚焦/非聚焦；调用方通常先按质量排好，分区内保持原顺序。"""
    focus = set(focus_lines(cfg))
    if not focus:
        return list(items), []
    return ([it for it in items if (it.get("line") or "") in focus],
            [it for it in items if (it.get("line") or "") not in focus])


def prioritize_focus(items: list[dict], cfg: dict) -> list[dict]:
    """聚焦线整体靠前，非聚焦线保留在原队列尾部补位。"""
    focus, rest = partition_focus(items, cfg)
    return focus + rest


def interleave_focus_first(items: list[dict], cfg: dict, rotate: int = 0) -> list[dict]:
    """先跨线轮转聚焦线，再跨线轮转非聚焦补位线。

    不能先合并再统一轮转——否则「优先」会被线间公平立即抹平；
    分两段轮转则焦点方向内部仍保多样性，非焦点只在焦点清空后轮到。
    focus_core_lines 在聚焦组内加权(如篮球/足球/LOL)，权重槽位穿插在轮转里，
    不是简单复制到队头连发。"""
    focus, rest = partition_focus(items, cfg)
    weights = ({ln: focus_core_weight(cfg) for ln in focus_core_lines(cfg)}
               if focus_lines(cfg) else {})
    return (_interleave_by_line(focus, rotate=rotate, weights=weights)
            + _interleave_by_line(rest, rotate=rotate))


def _title_date(title: str) -> str:
    """从标题里提取明确的比赛/集锦日期，返回 YYYYMMDD。

    YouTube flat playlist 经常完全没有日期字段；体育/电竞标题却常写
    "December 13, 2026" / "2026-12-13" / "2026年12月13日"。只接受完整年月日，
    不解析单独的赛季年份(2024)或赛季区间(2026/2027)，避免把年度盘点误判成新货。"""
    import datetime as _dt
    t = re.sub(r"\s+", " ", title or "").strip()
    if not t:
        return ""
    mon = ("jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
           "jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?")
    pats = (
        rf"\b(?P<m1>{mon})\.?\s+(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?(?:,\s*|\s+)(?P<y1>20\d{{2}})\b",
        rf"\b(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<m2>{mon})\.?(?:,\s*|\s+)(?P<y2>20\d{{2}})\b",
        r"\b(?P<y3>20\d{2})[-/](?P<m3>\d{1,2})[-/](?P<d3>\d{1,2})\b",
        r"(?<!\d)(?P<y4>20\d{2})\s*年\s*(?P<m4>\d{1,2})\s*月\s*(?P<d4>\d{1,2})\s*日?(?!\d)",
    )
    month_names = ("january", "february", "march", "april", "may", "june",
                   "july", "august", "september", "october", "november", "december")
    for pat in pats:
        m = re.search(pat, t, re.IGNORECASE)
        if not m:
            continue
        gd = m.groupdict()
        try:
            if gd.get("m3") or gd.get("m4"):
                y = int(gd.get("y3") or gd.get("y4"))
                mo = int(gd.get("m3") or gd.get("m4"))
                d = int(gd.get("d3") or gd.get("d4"))
            else:
                y = int(gd.get("y1") or gd.get("y2"))
                d = int(gd.get("d1") or gd.get("d2"))
                token = (gd.get("m1") or gd.get("m2") or "").lower().rstrip(".")
                mo = next(i + 1 for i, name in enumerate(month_names) if name.startswith(token[:3]))
            return _dt.date(y, mo, d).strftime("%Y%m%d")
        except (ValueError, TypeError, StopIteration):
            continue
    return ""


def _entry_upload_date(e: dict) -> str:
    """flat entry 里没有统一日期字段: YouTube 常缺 upload_date, 但部分提取器给
    timestamp/release_timestamp/release_date。统一保留原始值( epoch 或 YYYYMMDD/ISO ),
    后续 _upload_ts 解析；仍无字段时兜底读标题里的完整比赛日期。"""
    for k in ("upload_date", "release_date", "timestamp", "release_timestamp"):
        v = e.get(k)
        if v:
            # epoch 偶发是 float; 存成整数字符串, 否则 TEXT 亲和性下的 "xxx.0" 解析不回时间戳
            return str(int(v)) if isinstance(v, (int, float)) else str(v)
    return _title_date(e.get("title") or "")


def _entry_url(e: dict) -> str:
    """从 flat entry 提取可访问的原视频链接。"""
    for k in ("webpage_url", "url", "original_url"):
        u = e.get(k)
        if u and str(u).startswith("http"):
            return u
    vid = e.get("id")
    if vid and "youtube" in (e.get("ie_key") or "").lower():
        return f"https://www.youtube.com/watch?v={vid}"
    return e.get("url") or ""


def _blocked(e: dict, cfg: dict, src: dict) -> str | None:
    """命中黑名单/关键词/时长过滤时返回原因，否则 None。"""
    title = (e.get("title") or "").lower()
    uploader = (e.get("uploader") or e.get("channel") or "").lower()
    for bad in C.blacklist_uploaders(cfg):
        if bad.lower() in uploader:
            return f"屏蔽UP主: {bad}"
    for kw in C.blacklist_keywords(cfg) + (src.get("keyword_blacklist") or []):
        if kw.lower() in title:
            return f"屏蔽关键词: {kw}"
    inc = src.get("keyword_include") or []
    if inc and not any(k.lower() in title for k in inc):
        return "未命中包含关键词"
    if kw := audience.commentary_filter_reason(title, src.get("line") or "", cfg):
        return f"解说向过滤: {kw}"
    dur = e.get("duration") or 0
    if dur:
        if src.get("min_duration") and dur < src["min_duration"]:
            return f"时长过短 {dur}s"
        if src.get("max_duration") and dur > src["max_duration"]:
            return f"时长过长 {dur}s"
    return None


def poll_source(src: dict, cfg: dict, db: DB) -> dict:
    """拉取一个订阅源的最新条目，新视频入库。返回统计。"""
    from . import douyin_src, rss_src
    if rss_src.is_rss_source(src):
        return rss_src.poll(src, cfg, db)             # RSS/Atom 源走 feed 解析链
    if (src.get("kind") == "douyin" or src.get("type") == "douyin"
            or douyin_src.is_douyin_url(src.get("url") or "")):
        return douyin_src.poll(src, cfg, db)          # 抖音源走专用解析链
    # 每源可自定义 limit(搜索源调小防同类内容刷屏)，再被全局 per_source_poll_cap 封顶
    limit = int(src.get("limit") or src.get("poll_limit") or C.get_setting(cfg, "poll_limit", 15))
    limit = min(limit, int(C.get_setting(cfg, "per_source_poll_cap", 15) or 15))
    stats = {"source": src["name"], "found": 0, "new": 0, "skipped": 0, "error": ""}
    try:
        opts = _base_opts(cfg) | {"extract_flat": "in_playlist",
                                  "playlistend": limit}
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(src["url"], download=False)
    except (YoutubeDLError, CookieConfigError) as e:
        stats["error"] = str(e)[:300]
        log.warning("poll %s failed: %s", src["name"], e)
        return stats
    if not info:
        stats["error"] = "empty result"
        return stats

    entries = list(info.get("entries") or [])
    stats["found"] = len(entries)
    platform = (info.get("extractor") or "").split(":")[0]
    for e in entries:
        if not e:
            continue
        vid = str(e.get("id") or "")
        if not vid:
            continue
        reason = _blocked(e, cfg, src)
        if reason:
            stats["skipped"] += 1
            continue
        item = {
            "source_name": src["name"], "line": src.get("line", ""),
            "platform": platform or (e.get("ie_key") or "").lower(),
            "source_id": vid, "source_url": _entry_url(e),
            "orig_title": e.get("title") or "",
            "orig_desc": (e.get("description") or "")[:2000],
            "uploader": e.get("uploader") or e.get("channel") or info.get("uploader") or "",
            "duration": e.get("duration") or 0,
            "upload_date": _entry_upload_date(e),
            "view_count": e.get("view_count"),
            "tid": src.get("tid") or 0,
        }
        # 视频号是新版但同人同标题已存在(任何状态) → 集锦/连载频道重用标题的重复内容, 不入队。
        # 同视频再遇(find_source 命中)不受影响: 走原 INSERT OR IGNORE 静默忽略+播放量回填。
        if (db.find_source(item["platform"], vid) is None
                and db.dup_title_exists(item["uploader"], item["orig_title"])):
            stats["skipped"] += 1
            continue
        if db.insert_item(item) is not None:
            stats["new"] += 1
        elif item["view_count"] is not None:
            # 老条目回填/刷新播放量: flat数据本轮反正已拉, 零额外请求——
            # backlog里view_count=NULL的库存条目逐轮获得质量信号, 挑选打分随之生效
            db.touch_view_count(item["platform"], vid, item["view_count"])
    return stats


def poll_all(cfg: dict, db: DB) -> list[dict]:
    """流量闭环控制: 待下载队列是水库, 下载配额是出水口——入库必须追随出水量,
    否则队列无限堆积(实测曾积到 647 条, 绝大多数放到过期都轮不到下载)。
    两级水位: 单线 poll_line_queue_cap(默认4, 保障线间多样性不被高产线挤占)
    + 总量 poll_queue_cap(默认0=关, 作兜底)。水位满则该线本轮休渔,
    等下载消耗腾出空间再进新货——队列因此收敛在 数日下载量 量级。"""
    line_cap = int(C.get_setting(cfg, "poll_line_queue_cap", 4) or 0)
    total_cap = int(C.get_setting(cfg, "poll_queue_cap", 0) or 0)
    focus_order = focus_lines(cfg)
    focus_set = set(focus_order)
    exclusive = bool(focus_set) and focus_mode(cfg) == "exclusive"
    line_depth: dict[str, int] = {}
    total_new = 0
    focus_new = 0
    if line_cap or total_cap:
        for row in db.conn.execute(
                "SELECT COALESCE(line,''), COUNT(*) FROM items WHERE status='new' GROUP BY line"):
            line_depth[row[0]] = row[1]
            total_new += row[1]
            if row[0] in focus_set:
                focus_new += row[1]
    out = []
    sources = list(C.enabled_sources(cfg))
    if len(sources) > 1 and (total_cap or focus_set):
        # 总闸开启时先补浅水区: 按各线当前待下载深度升序排，平局按天轮庄；
        # 否则 yaml 靠前的线每轮都先吃总水位，靠后的线长期饿死。
        # 聚焦线只改「优先组别」，组内仍按浅水优先/天级轮庄，防焦点内部再制造新的头部垄断。
        day = int(time.time() // 86400)
        grouped = {}
        line_order = []
        for src in sources:
            ln = src.get("line") or ""
            if ln not in grouped:
                grouped[ln] = []
                line_order.append(ln)
            grouped[ln].append(src)
        nlines = len(line_order)
        def _line_key(ln):
            pos = line_order.index(ln)
            nonfocus = 1 if focus_set and ln not in focus_set else 0
            return nonfocus, line_depth.get(ln, 0), (pos - day) % nlines
        ordered = []
        for ln in sorted(line_order, key=_line_key):
            group = grouped[ln]
            rot = day % len(group) if len(group) > 1 else 0
            ordered.extend(group[rot:] + group[:rot])
        sources = ordered
    for src in sources:
        jobctl.checkpoint()
        ln = src.get("line") or ""
        if exclusive and ln not in focus_set:
            out.append({"source": src["name"], "found": 0, "new": 0, "skipped": 0,
                        "error": "", "note": "非聚焦线，本轮休渔"})
            continue
        if total_cap:
            if focus_set and ln in focus_set:
                if focus_new >= total_cap:
                    out.append({"source": src["name"], "found": 0, "new": 0, "skipped": 0,
                                "error": "", "note": f"聚焦线总水位满({focus_new}/{total_cap}), 本轮休渔"})
                    continue
            elif total_new >= total_cap:
                out.append({"source": src["name"], "found": 0, "new": 0, "skipped": 0,
                            "error": "", "note": f"总水位满({total_new}/{total_cap}), 本轮休渔"})
                continue
        if line_cap and line_depth.get(ln, 0) >= line_cap:
            out.append({"source": src["name"], "found": 0, "new": 0, "skipped": 0,
                        "error": "", "note": f"线水位满({line_depth[ln]}/{line_cap}), 本轮休渔"})
            continue
        if line_cap:
            # 门内也要节水: 源单批次最多补到水位线, 防一个批次越过 cap 超额灌水
            src = dict(src)
            room = line_cap - line_depth.get(ln, 0)
            src["limit"] = min(int(src.get("limit") or src.get("poll_limit") or C.get_setting(cfg, "poll_limit", 15)), room)
        st = poll_source(src, cfg, db)
        if line_cap or total_cap:
            line_depth[ln] = line_depth.get(ln, 0) + st.get("new", 0)
            total_new += st.get("new", 0)
            if ln in focus_set:
                focus_new += st.get("new", 0)
        out.append(st)
    return out


def idle_window_open(cfg: dict, now: float | None = None) -> bool:
    """settings.idle_window="HH:MM-HH:MM" 内才返回 True; 留空/格式错=不限。
    借鉴闲时队列: 下载/转写这类重活只塞进闲时窗, 跨零点窗口(22:00-06:00)支持。
    手动触发的下载不受此限(由调用方决定是否检查)。"""
    import time as _t
    w = str(C.get_setting(cfg, "idle_window") or "").strip()
    if not w:
        return True
    m = re.fullmatch(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})", w)
    if not m:
        return True
    lt = _t.localtime(now if now is not None else _t.time())
    cur = lt.tm_hour * 60 + lt.tm_min
    start = int(m.group(1)) * 60 + int(m.group(2))
    end = int(m.group(3)) * 60 + int(m.group(4))
    if start == end:
        return False                       # 起止相同视为"不要跑"而非全天
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end       # 跨零点


def _format_selector(max_h: int, min_h: int = 0, prefer_fps: bool = False) -> str:
    """清晰度窗口。min_h 是硬下限: 源要求 720p 时不悄悄下载 480p 低清版。
    prefer_fps 时先尝试 50/60fps 档，再逐级回退普通帧率——体育/电竞的快速运动
    对帧率敏感，但不能为了高帧率突破清晰度窗口或放弃可下载格式。"""
    ceil = f"[height<={max_h}]"
    floor = f"[height>={min_h}]" if min_h > 0 else ""
    win = ceil + floor
    normal = (f"bv*{win}[ext=mp4]+ba[ext=m4a]/"
              f"bv*{win}+ba/b{win}")
    if min_h <= 0:
        normal += "/b"                         # 无下限场景保留旧兜底行为
    if not prefer_fps:
        return normal
    fps = "[fps>=50]"
    return (f"bv*{win}{fps}[ext=mp4]+ba[ext=m4a]/"
            f"bv*{win}{fps}+ba/b{win}{fps}/"
            + normal)


def _download_root(cfg: dict) -> Path:
    return Path(C.abs_path(cfg, C.get_setting(cfg, "download_dir") or "data/downloads"))


def min_free_gb(cfg: dict) -> float:
    """磁盘水位。缺省 10GB; 显式 0 = 关闭(不能用 or 把 0 吃成默认值)。"""
    v = C.get_setting(cfg, "min_free_gb", 10)
    return 10.0 if v in (None, "") else float(v)


def _disk_low_message(cfg: dict) -> str:
    """磁盘水位不足时返回可读原因; 够用时返回空串。"""
    min_free = min_free_gb(cfg)
    if min_free <= 0:
        return ""
    root = _download_root(cfg)
    free_gb = shutil.disk_usage(str(root if root.exists() else ".")).free / (1 << 30)
    if free_gb >= min_free:
        return ""
    return f"磁盘剩余 {free_gb:.0f}GB < {min_free}GB，先清理再下"


def download_item(item: dict, cfg: dict) -> dict:
    """下载视频+封面+字幕到 data/downloads/<id>/，返回文件路径。"""
    if item.get("platform") == "local":
        # local 条目(本地导入/clip 转条目)的内容只存在于本机——source_url 可能是
        # clip 继承的母片链接, 放行重下会把母片全片拉下来覆盖剪辑语义
        raise RuntimeError("本地稿件的视频文件已清理, 无处可重下——请重新导入原文件(同内容会复活本条目)")
    item_dir = _download_root(cfg) / str(item["id"])
    if msg := _disk_low_message(cfg):
        raise DiskLowError(msg)
    item_dir.mkdir(parents=True, exist_ok=True)
    src = C.get_source(cfg, item.get("source_name") or "") or {}
    min_h = int(src.get("min_height") or 0)
    h = int(src.get("max_height") or C.get_setting(cfg, "max_height", 1080))
    outtmpl = str(item_dir / "video.%(ext)s")
    maxd = src.get("max_duration")
    def _yt_prog(d):
        if d.get("status") != "downloading":
            return
        from . import progress as prog
        tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        dl = d.get("downloaded_bytes") or 0
        spd = (d.get("speed") or 0) / 2 ** 20
        if tot:
            prog.set_stage(item["id"], "下载中", dl / tot,
                           f"{dl/2**20:.0f}/{tot/2**20:.0f}MB {spd:.1f}MB/s")
        elif dl:
            prog.set_stage(item["id"], "下载中", None, f"{dl/2**20:.0f}MB")
    opts = _base_opts(cfg) | {
        "ignoreerrors": False,   # 下载报错要抛出来，不能吞成"no video file"
        "format": _format_selector(h, min_h,
                                   prefer_fps=bool(C.get_setting(cfg, "prefer_high_fps", False))),
        "outtmpl": outtmpl,
        "merge_output_format": "mp4",
        "writethumbnail": True,
        "writesubtitles": True,
        "writeautomaticsub": False,
        "subtitleslangs": ["zh.*", "en.*", "en"],
        "download_archive": C.abs_path(cfg, C.get_setting(cfg, "archive_file")),
        "retries": 3,
        "fragment_retries": 3,
        "noplaylist": True,
        "progress_hooks": [_yt_prog],
    }
    mind = src.get("min_duration")
    if maxd or mind:  # flat阶段缺时长时，完整解析阶段再拦一遍长短(未下载前生效)
        def _dur_filter(info):
            dur = info.get("duration") or 0
            if not dur:
                return None
            if maxd and dur > maxd:
                return f"时长超限 {int(dur)}s"
            if mind and dur < mind:
                return f"时长不足 {int(dur)}s"
            return None
        opts["match_filter"] = _dur_filter
    # SponsorBlock 净片(仅 YouTube 有众包段库, 其余源 yt-dlp 自行跳过):
    # remove=ffmpeg 直接切掉广告/求三连/片头片尾段; mark=只标章节不删(无损,不增耗时)
    sb = str(C.get_setting(cfg, "sponsorblock") or "").strip().lower()
    if sb in ("remove", "mark"):
        cats = C.get_setting(cfg, "sponsorblock_cats") or SB_DEFAULT_CATS
        opts[f"sponsorblock_{sb}"] = set(cats)
    url = item["source_url"]
    if not url:
        raise RuntimeError("no source_url")
    from . import douyin_src
    if item.get("platform") == "douyin" or douyin_src.is_douyin_url(url):
        douyin_src.download_video(url, item_dir, cfg)  # 抖音: 专用解析链下载
    else:
        try:
            with YoutubeDL(opts) as ydl:
                ydl.download([url])
        except DownloadError as e:
            if min_h and "requested format is not available" in str(e).lower():
                raise QualityFloorError(f"清晰度低于源下限 {min_h}p, 无可用格式") from e
            raise

    files = {"file_path": "", "cover_path": "", "subtitle_path": ""}
    for ext in ("mp4", "mkv", "webm", "mov"):
        hits = sorted(glob.glob(str(item_dir / f"video.{ext}")))
        if hits:
            files["file_path"] = hits[0]
            break
    for ext in ("jpg", "jpeg", "png", "webp"):
        hits = sorted(glob.glob(str(item_dir / f"video.{ext}")))
        if hits:
            cover = hits[0]
            if cover.endswith(".webp"):  # B站封面不认webp，转jpg
                jpg = cover[:-5] + ".jpg"
                r = subprocess.run(["ffmpeg", "-y", "-i", cover, jpg],
                                   capture_output=True)
                if r.returncode == 0:
                    os.remove(cover)
                    cover = jpg
            files["cover_path"] = cover
            break
    if files["file_path"] and min_h:
        from . import assets
        media = assets.probe_media(files["file_path"])
        height = int(media.get("height") or 0)
        if height and height < min_h:
            try:
                Path(files["file_path"]).unlink()
            except OSError:
                pass
            raise QualityFloorError(f"清晰度低于源下限 {min_h}p(实际 {height}p)")
    if files["file_path"]:
        # 片头纯黑段: 不止封面黑, 快手等平台播放器直接显首帧。默认剪掉
        if C.get_setting(cfg, "trim_black_intro", True) is not False:
            trim_leading_black(files["file_path"])
        # 按源配的水印矩形抹除(delogo)——在封面抽帧之前, 封面才拿到干净画面。
        # 总开关 watermark_enabled 关掉时即使源上配了也不动原片。
        if C.get_setting(cfg, "watermark_enabled", False) and src.get("watermark"):
            from . import watermark
            watermark.delogo_video(files["file_path"], src["watermark"])
        # 封面总装: 源缩略图优先(过质量门) → 抽帧兜底 → 竖版 → 横竖各自压字
        covers = build_covers(files["file_path"], item, cfg, item_dir,
                              src_cover=files["cover_path"])
        files["cover_path"] = ""
        files.update(covers)
    subs = sorted(glob.glob(str(item_dir / "video.*.srt")) +
                  glob.glob(str(item_dir / "video.*.vtt")))
    if subs:
        # 优先中文字幕
        zh = [s for s in subs if ".zh" in os.path.basename(s)]
        files["subtitle_path"] = (zh or subs)[0]
    if not files["file_path"]:
        raise RuntimeError("download produced no video file")
    return files


def _leading_black_end(video_path: str) -> float:
    """探测开头纯黑段的结束时刻(s); 开头不黑返回0。只扫前12s。"""
    import re
    r = subprocess.run(
        ["ffmpeg", "-t", "12", "-i", video_path, "-an",
         "-vf", "blackdetect=d=0.08:pix_th=0.10", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    m = re.search(r"black_start:0(?:\.0+)?\s+black_end:([\d.]+)", r.stderr or "")
    return float(m.group(1)) if m else 0.0


def trim_leading_black(video_path: str) -> float:
    """剪掉开头纯黑段并返回剪掉的秒数(0=没动)。
    只对 0.4s~8s 的黑段动手: <0.4s 不值得重编码, >8s 更像有内容的开场;
    仅处理 mp4/mov(yt-dlp merge 恒出 mp4)。重编码保证剪点精确——
    -c copy 只能贴关键帧, 会把残余黑帧留在开头。"""
    end = _leading_black_end(video_path)
    if not (0.4 <= end <= 8):
        return 0.0
    src = Path(video_path)
    if src.suffix.lower() not in (".mp4", ".mov"):
        log.info("trim black intro: 跳过非mp4容器 %s", src.name)
        return 0.0
    tmp = src.with_name(src.stem + "_trimmed.mp4")
    r = subprocess.run(
        ["ffmpeg", "-y", "-ss", f"{end:.2f}", "-i", video_path,
         "-c:v", "libx264", "-preset", "fast", "-crf", "18",
         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
         str(tmp)], capture_output=True)
    ok = r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0
    if ok:
        tmp.replace(src)
    else:
        tmp.unlink(missing_ok=True)
    log.info("trim black intro: cut=%.2fs %s", end,
             "OK" if ok else f"FAILED(rc={r.returncode})")
    return end if ok else 0.0


def _frame_luminance(img_path: Path) -> float:
    """灰度均值 0~255; <25 基本可视为黑屏/暗场帧。读不了返回 -1
    (不可评估≠黑帧: PIL 缺失的宿主不该把每张源封面都判死走 AI 兜底)。"""
    try:
        from PIL import Image, ImageStat
        with Image.open(img_path) as im:
            return ImageStat.Stat(im.convert("L").resize((32, 18))).mean[0]
    except Exception:
        return -1.0


def _smart_cover(video_path: str, dst: Path) -> str:
    """跳过黑屏帧抽封面: 多个候选时间点抽小样, 亮度评分取第一张非黑帧;
    全黑则兜底最亮帧 → dst 全分辨率输出。失败返回""。"""
    dur = _probe_duration(video_path) or 0
    cands = [t for t in (0.5, 1, 2, 3, 5, 8, dur * .1, dur * .25, dur * .5)
             if 0 <= t <= max(dur - .2, 0)] or [0]
    tmp = dst.parent / "_cv_probe.jpg"
    best_ts, best_score = cands[0], -1.0
    for ts in cands:
        r = subprocess.run(
            ["ffmpeg", "-y", "-ss", f"{ts:.2f}", "-i", video_path,
             "-frames:v", "1", "-vf", "scale=160:-2", "-q:v", "6", str(tmp)],
            capture_output=True)
        if r.returncode != 0 or not tmp.exists():
            continue
        score = _frame_luminance(tmp)
        if score >= 28:                    # 非黑屏帧 → 直接用
            best_ts, best_score = ts, score
            break
        if score > best_score:
            best_ts, best_score = ts, score
    tmp.unlink(missing_ok=True)
    r = subprocess.run(
        ["ffmpeg", "-y", "-ss", f"{best_ts:.2f}", "-i", video_path,
         "-frames:v", "1", "-q:v", "3", str(dst)], capture_output=True)
    ok = r.returncode == 0 and dst.exists() and dst.stat().st_size > 0
    log.info("smart cover: ts=%.2fs score=%.0f -> %s", best_ts,
             max(best_score, 0), dst if ok else "FAILED")
    return str(dst) if ok else ""


_COVER_SCHEMA = {"type": "object",
                 "properties": {"main": {"type": "string"},
                                "sub": {"type": "string"}},
                 "required": ["main"], "additionalProperties": False}
_COVER_SYS = ("你是短视频封面文案师。根据视频原标题写中文封面文字。"
              "main=主标题(≤8字,口语化有冲击力); sub=副标题(≤14字,补充信息可空)。"
              "不要标点堆砌,不要英文。")


def _cover_text(item: dict, cfg: dict) -> dict | None:
    """LLM 写封面文案 {main, sub}; LLM 不可用/失败返回 None。"""
    from . import llm
    if not llm.is_enabled(cfg):
        return None
    data = llm.gen_json(cfg, _COVER_SYS, item.get("orig_title") or "",
                        schema=_COVER_SCHEMA)
    if not data:
        return None
    main = str(data.get("main") or "").strip()
    if not main:
        return None
    return {"main": main[:10], "sub": str(data.get("sub") or "").strip()[:16]}


def _fit_font(text: str, start: int, max_w: int):
    """从 start 递减字号直到文本宽度<=max_w。"""
    from PIL import Image, ImageDraw
    from .subtitle import _font
    probe = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    size = start
    while size > 14:
        f = _font(size)
        if probe.textlength(text, font=f) <= max_w:
            return f, size
        size = int(size * 0.88)
    return _font(14), 14


def _overlay_cover_text(img_path: Path, txt: dict,
                        band: tuple[int, int] | None = None) -> bool:
    """黄主标题/白副题压字(热门封面风格)。成功改写原图返回True。
    band=None: 压在底部 34% 并垫渐变遮罩; band=(y0,y1): 压进该留白带
    (竖版封面的模糊顶栏, 不挡画面, 字号放大)。"""
    try:
        from PIL import Image, ImageDraw
        from .subtitle import _font
        im = Image.open(img_path).convert("RGBA")
        w, h = im.size
        if band:
            y0, bar_h = band[0], band[1] - band[0]
            start = min(int(w * 0.14), int(bar_h * 0.45))
        else:
            bar_h = int(h * 0.34)
            y0, start = h - bar_h, int(w * 0.085)
            mask = Image.new("RGBA", (w, bar_h), (0, 0, 0, 0))
            md = ImageDraw.Draw(mask)
            for y in range(bar_h):          # 底部渐深遮罩保证文字可读
                md.line([(0, y), (w, y)],
                        fill=(0, 0, 0, int(175 * (y / bar_h) ** 1.5)))
            im.alpha_composite(mask, (0, y0))
        max_tw = int(w * 0.92)
        f_main, ms = _fit_font(txt["main"], start, max_tw)
        sub = txt.get("sub") or ""
        if sub:
            f_sub, ss = _fit_font(sub, int(ms * 0.55), max_tw)
        else:
            f_sub, ss = _font(int(ms * 0.5)), int(ms * 0.5)
        d = ImageDraw.Draw(im)
        block_h = int(ms * 1.15) + (int(ss * 1.3) if sub else 0)
        y = y0 + max(0, (bar_h - block_h) // 2) + int(ms * 0.08)
        mw = d.textlength(txt["main"], font=f_main)
        d.text(((w - mw) / 2, y), txt["main"], font=f_main,
               fill=(255, 213, 0, 255), stroke_width=max(2, ms // 9),
               stroke_fill=(0, 0, 0, 255))
        if sub:
            y += int(ms * 1.15)
            sw = d.textlength(sub, font=f_sub)
            d.text(((w - sw) / 2, y), sub, font=f_sub,
                   fill=(255, 255, 255, 255), stroke_width=max(2, ss // 9),
                   stroke_fill=(0, 0, 0, 230))
        im.convert("RGB").save(img_path, "JPEG", quality=92)
        return True
    except Exception as e:
        log.warning("cover text overlay failed: %s", e)
        return False


def _cover_width(p: Path) -> int:
    """封面宽度 px; 读不了返回 0(不用于拦截)。"""
    try:
        from PIL import Image
        return Image.open(p).size[0]
    except Exception:
        return 0


_PORTRAIT_W, _PORTRAIT_H = 1080, 1440


def _portrait_band(cover_path: str) -> tuple[int, int] | None:
    """竖版封面里整图上方的模糊留白带 (y0,y1); 留白不足 180px(源图本身偏竖)
    或读不了尺寸返回 None → 压字退回底部渐变条。"""
    try:
        from PIL import Image
        with Image.open(cover_path) as im:
            w, h = im.size
    except Exception:
        return None
    top = (_PORTRAIT_H - round(_PORTRAIT_W * h / w)) // 2
    return (0, top) if top >= 180 else None


def _make_portrait_cover(cover_path: str, item_dir: Path) -> str:
    """横版封面 → 3:4 竖版(视频号个人主页卡/抖音竖位/快手/小红书信息流用)。
    整图等宽居中 + 自身放大模糊压暗作背景: 主体一律不裁(中心裁会把偏置的
    人脸/物体切掉); 源图比 3:4 更竖时等价于上下居中裁。输出恒为 1080x1440;
    失败退回中心裁, 再失败返回""不阻断主流程。"""
    dst = item_dir / "cover_portrait.jpg"
    W, H = _PORTRAIT_W, _PORTRAIT_H
    fit = (f"[0:v]split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,"
           f"crop={W}:{H},gblur=sigma=28,colorchannelmixer=rr=.7:gg=.7:bb=.7[bg];"
           f"[b]scale={W}:-2[fg];[bg][fg]overlay=0:(H-h)/2")
    crop = ["-vf", f"crop='min(iw,ih*3/4)':'min(ih,iw*4/3)',scale={W}:{H}"]
    for flt in (["-filter_complex", fit], crop):
        try:
            r = subprocess.run(
                ["ffmpeg", "-y", "-i", cover_path, *flt, "-frames:v", "1",
                 "-q:v", "3", str(dst)], capture_output=True)
            if r.returncode == 0 and dst.exists() and dst.stat().st_size > 0:
                return str(dst)
        except Exception:
            pass
    return ""


COVER_POLICIES = ("auto", "plain", "manual")


def cover_policy(cfg: dict, line: str | None) -> str:
    """内容线的封面策略 settings.cover_line_policy = {线slug: 策略}, 未配=auto。
    auto   = 源缩略图优先/抽帧兜底, 并压 LLM 钩子字(现行默认);
    plain  = 同上取图, 但一律不压字;
    manual = 不自动抽帧也不压字: 有源图/自带封面就原样用, 没有就留空等人工在
             封面面板上传——发布时没封面会被拦下而不是悄悄抽一帧顶上。"""
    pol = (C.get_setting(cfg, "cover_line_policy") or {})
    v = pol.get(line or "") if isinstance(pol, dict) else None
    if v in COVER_POLICIES:
        return v
    return "plain" if line == "series" else "auto"   # 片库分集: 抽帧即可, 不花 LLM 压钩子字


def build_covers(video_path: str, item: dict, cfg: dict, item_dir: Path,
                 src_cover: str = "", as_is: bool = False) -> dict:
    """封面总装, 返回 {cover_path, cover_portrait_path, cover_text}(产不出的键不含)。
    底图: 源缩略图(过暗/宽<480 弃用) → 智能抽帧兜底;
    竖版: 从无字底图出(整图+模糊底), 再横竖各自压 LLM 钩子字——横版压底部,
    竖版压顶部留白带(先压字再出竖版会把字裁断/缩小)。
    抽帧底图必压字; 源缩略图按 settings.cover_hook_text(默认开)。
    LLM 不可用/压字失败保留无字图; 压字前无字底图另存 cover_src.jpg 备查。
    as_is=True: src_cover 是用户自己给的封面(本地导入自带/同名图)——不过质量门、
    不压字, 原样用。内容线策略见 cover_policy()。"""
    policy = cover_policy(cfg, item.get("line"))
    base, framed = src_cover, False
    if base and as_is:
        return _dress(base, item_dir, None)
    if base:
        lum, w = _frame_luminance(Path(base)), _cover_width(Path(base))
        if 0 <= lum < 20 or (0 < w < 480):
            log.info("源缩略图不合格(lum=%.0f w=%d), 改抽帧兜底: %s", lum, w, base)
            base = ""
    if not base and policy != "manual":
        base = _smart_cover(video_path, item_dir / "video.jpg")
        framed = True
    if not base:
        return {}
    txt = None
    if policy == "auto" and (
            framed or C.get_setting(cfg, "cover_hook_text", True) is not False):
        txt = _cover_text(item, cfg)
    return _dress(base, item_dir, txt)


def _dress(base: str, item_dir: Path, txt: dict | None) -> dict:
    """无字底图 base → 出竖版 → 横竖各自压字(txt 为空则都不压)。
    cover_text 记实际压上的钩子字(JSON)——抽屉回显用; 没压/压失败为空串。"""
    out = {"cover_path": base, "cover_text": ""}
    pc = _make_portrait_cover(base, item_dir)
    if txt:
        try:
            shutil.copy2(base, item_dir / "cover_src.jpg")
        except OSError:
            pass
        band = _portrait_band(base)
        if _overlay_cover_text(Path(base), txt):
            out["cover_text"] = json.dumps(txt, ensure_ascii=False)
            log.info("cover hook text: %s", txt)
        if pc:
            _overlay_cover_text(Path(pc), txt, band=band)
    if pc:
        out["cover_portrait_path"] = pc
    return out


def rebuild_covers(item: dict, cfg: dict, mode: str = "llm", main: str = "",
                   sub: str = "", image: bytes | None = None) -> dict:
    """人工改封面(管理台抽屉用), 返回 {cover_path, cover_portrait_path, cover_text, text?}。
    mode: text=用给定 main/sub 压字 | llm=LLM 重写钩子字 | plain=不压字
          | frame=从视频重新抽一帧当底图(再 LLM 压字) | upload=image 字节当底图(不压字, 原样用)。
    底图恒取无字版(cover_src.jpg 优先), 所以可反复改字不会叠字。"""
    fp = item.get("file_path") or ""
    item_dir = Path(fp).parent if fp else Path(item.get("cover_path") or "").parent
    if not (fp or item.get("cover_path")) or not item_dir.is_dir():
        raise ValueError("该条目没有本地文件目录, 无法改封面")
    base, src = item_dir / "video.jpg", item_dir / "cover_src.jpg"
    if mode == "upload":
        from io import BytesIO
        from PIL import Image
        try:
            im = Image.open(BytesIO(image or b""))
            im.load()
        except Exception:
            raise ValueError("上传的不是可识别的图片")
        if im.size[0] < 480:
            raise ValueError(f"图片太小(宽 {im.size[0]}px), 至少 480px")
        im.convert("RGB").save(base, "JPEG", quality=92)
        src.unlink(missing_ok=True)
    elif mode == "frame":
        if not (fp and Path(fp).exists()):
            raise ValueError("视频文件不在了, 无法抽帧")
        if not _smart_cover(fp, base):
            raise ValueError("抽帧失败")
        src.unlink(missing_ok=True)
    elif src.exists():
        shutil.copy2(src, base)             # 回到无字底图再压, 不叠字
    elif not base.exists():
        cur = Path(item.get("cover_path") or "")
        if not cur.is_file():
            raise ValueError("没有可用的封面底图, 先用「换一帧」或上传")
        base = cur
    if mode == "text":
        main = (main or "").strip()[:10]
        if not main:
            raise ValueError("主标题不能为空(不要字请用「去字」)")
        txt = {"main": main, "sub": (sub or "").strip()[:16]}
    elif mode in ("llm", "frame"):
        txt = _cover_text(item, cfg)
        if mode == "llm" and not txt:
            raise ValueError("LLM 不可用或没写出文案")
    elif mode in ("plain", "upload"):
        txt = None
    else:
        raise ValueError(f"未知 mode: {mode}")
    out = _dress(str(base), item_dir, txt)
    if out.get("cover_text"):           # 只有真压上了才回显(字体缺失等压失败不算数)
        out["text"] = txt
    return out


def cleanup_stale(cfg: dict, db: DB, days: int = 7) -> dict:
    """清理无效条目的本地文件: 孤儿目录 / skipped / failed 且超 days 天未动。

    与发布后清理同一套契约: 仍存在于 DB 的条目保 clips/ 衍生剪辑资产; DB 路径同步清空。
    孤儿目录没有可达母条目, clips/ 也不再可引用, 年龄窗后随目录整体回收。
    days 在函数内钳制 1~60——HTTP/CLI 传 0 也不能变成"立即全清"。"""
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(days, 60))
    dl = Path(C.abs_path(cfg, C.get_setting(cfg, "download_dir") or "data/downloads"))
    cut = time.time() - days * 86400
    freed, removed = 0, []
    if not dl.exists():
        return {"freed_gb": 0, "removed": []}

    def _tree_stats(d: Path) -> dict:
        """目录统计。目录mtime不跟随覆盖写文件, 必须看内容; nonclip_entries
        用来识别"只剩 clips/"的目录, 避免每次 tick 都重复报告已清过。"""
        if not d.exists():
            return {"bytes": 0, "latest": 0.0, "nonclip_bytes": 0, "nonclip_entries": 0}
        total = nonclip_bytes = nonclip_entries = 0
        latest = d.stat().st_mtime
        for f in d.rglob("*"):
            try:
                st = f.stat()
                rel = f.relative_to(d)
            except (OSError, ValueError):
                continue
            latest = max(latest, st.st_mtime)
            in_clips = bool(rel.parts) and rel.parts[0] == "clips"
            if not in_clips:
                nonclip_entries += 1
                if f.is_file():
                    nonclip_bytes += st.st_size
            if f.is_file():
                total += st.st_size
        return {"bytes": total, "latest": latest,
                "nonclip_bytes": nonclip_bytes, "nonclip_entries": nonclip_entries}

    import shutil
    from . import progress as _progress
    from . import uploader as _uploader
    busy = set(_progress.snapshot())
    for d in dl.iterdir():
        if not d.is_dir() or not d.name.isdigit():
            continue
        iid = int(d.name)
        if iid in busy:
            continue
        it = db.get(iid)
        if it is not None and it["status"] not in ("skipped", "failed"):
            continue
        stats = _tree_stats(d)
        if stats["latest"] >= cut:
            continue                    # 孤儿目录也按同一天龄, 防启动瞬间误删刚落盘的新目录
        # 删掉前重读一次状态: 用户可能刚 retry/unskip, 不能把已回队稿件的文件抹掉。
        it = db.get(iid)
        if it is not None and it["status"] not in ("skipped", "failed"):
            continue
        if it is None:
            # 孤儿目录没有可达的母条目, clips/ 也无法在素材/剪辑工作流中引用;
            # 保留反而会被 sqlite 复用 rowid 后的新条目继承。年龄窗之后整体回收。
            shutil.rmtree(d, ignore_errors=True)
            if not d.exists():
                freed += stats["bytes"]
                removed.append(iid)
            continue
        db_dirty = any(it.get(k) for k in ("file_path", "cover_path", "cover_portrait_path", "subtitle_path"))
        if not stats["nonclip_entries"] and not db_dirty:
            continue                    # 只剩保留的 clips/ 衍生资产, 没有可清残留
        victim = dict(it)
        # cleanup 的职责边界是 download_dir/<id>; 即使 DB file_path 指向异常位置,
        # 也只按约定布局清这个目录, 不顺着路径碰外部文件。clips/ 由 _delete_files 保留。
        victim["file_path"] = str(d / "video.mp4")
        before_entries, before_bytes = stats["nonclip_entries"], stats["nonclip_bytes"]
        _uploader._delete_files(victim, db)
        after = _tree_stats(d)
        if after["nonclip_entries"] < before_entries or db_dirty:
            freed += max(0, before_bytes - after["nonclip_bytes"])
            removed.append(iid)
    return {"freed_gb": round(freed / (1 << 30), 2), "removed": removed}


def _keep_own_meta(item: dict, meta: dict) -> dict:
    """本地原创稿: 创作者导入时自己给的标题/简介/标签原样保留, 生成结果只补空缺。
    (之后在详情里点「重生成」是用户主动要改写, 不走这里。)"""
    if item.get("platform") != "local":
        return meta
    out = dict(meta)
    if (item.get("title") or "").strip():
        out["title"] = item["title"]
    if (item.get("description") or "").strip():
        out["desc"] = item["description"]
    try:
        own = [t for t in json.loads(item.get("tags") or "[]") if str(t).strip()]
    except ValueError:
        own = []
    if own:
        out["tags"] = own
    return out


def _ready_inventory(db: DB, cfg: dict) -> dict:
    """可进入自动发布出水口的 ready 库存: 条数 + 发布主文件字节数。

    exclusive 聚焦模式下，非聚焦 ready 本来不会被自动发布，不应反向堵住
    聚焦线下载；片库分集有独立保留语义，也不占普通投稿库存。封面/字幕很小，
    只统计视频主文件，避免把 clips 衍生资产误算成待发布库存。"""
    sql = "SELECT id, line, file_path FROM items WHERE status='ready' AND COALESCE(series_id,0)=0"
    args: list = []
    focus = set(focus_lines(cfg))
    if focus and focus_mode(cfg) == "exclusive":
        sql += " AND line IN (" + ",".join("?" for _ in focus) + ")"
        args = sorted(focus)
    rows = db.conn.execute(sql, args).fetchall()
    size = 0
    for r in rows:
        fp = r["file_path"]
        if not fp:
            continue
        try:
            size += Path(fp).stat().st_size
        except OSError:
            pass
    return {"count": len(rows), "bytes": size}


def ready_limit_state(cfg: dict, db: DB) -> dict:
    """ready 库存闸门状态: 供下载循环与控制台总览共用同一份口径。"""
    try:
        ready_cap = int(C.get_setting(cfg, "download_ready_cap", 0) or 0)
    except (TypeError, ValueError):
        ready_cap = 0
    try:
        ready_gb = float(C.get_setting(cfg, "download_ready_gb", 0) or 0)
    except (TypeError, ValueError):
        ready_gb = 0.0
    inv = _ready_inventory(db, cfg)
    used_gb = inv["bytes"] / (1 << 30)
    bits = []
    if ready_cap and inv["count"] >= ready_cap:
        bits.append(f"{inv['count']}/{ready_cap}条")
    if ready_gb and used_gb >= ready_gb:
        bits.append(f"{used_gb:.1f}/{ready_gb:g}GB")
    return {"count": inv["count"], "gb": round(used_gb, 2),
            "cap": ready_cap, "gb_limit": ready_gb,
            "detail": "+".join(bits) if (ready_cap or ready_gb) else ""}


def _ready_limit_detail(cfg: dict, db: DB) -> str:
    """ready 库存超限描述(如 "11/10条+8.4/8GB"); 未启用/未超限返回空串。"""
    return ready_limit_state(cfg, db)["detail"]


def process_new_items(cfg: dict, db: DB, metagen=None, limit: int | None = None,
                      progress=None, item_ids: list[int] | None = None,
                      ignore_cap: bool = False) -> list[dict]:
    """下载 status=new 条目并生成元数据。limit=None 处理整队。
    item_ids 指定条目(手动触发)；daily_download_limit 限每日自动/批量下载量，
    ignore_cap=True 时不受额度限制且不新增 downloaded_today 占用(手动单条/片库处理用)。
    progress(msg) 可选回调，逐条汇报进度。"""
    import time
    from . import metagen as mg  # 延迟导入避免环
    gen = metagen or mg.gen_meta
    if item_ids:
        items = [it for i in item_ids
                 if (it := db.get(i)) and it.get("status") in ("new", "downloaded")]
    else:
        # downloaded=上次中途被杀的半成品(文件在但没字幕/元数据)，一并捞回来续跑
        rows = [it for s in ("new", "downloaded")
                for it in db.list_items(status=s, limit=limit or 10 ** 6)
                if it.get("sub_hold") != 1]          # 等人工校对字幕的不进自动批处理
        focus_set = set(focus_lines(cfg))
        if focus_set and focus_mode(cfg) == "exclusive":
            rows = [it for it in rows if (it.get("line") or "") in focus_set]
        # downloaded=上次中断时已下载/已转写了一半的半成品: 先续跑清账,
        # 再排 new——已投入的下载和算力不能被新队列挤到后面。
        half_done = prioritize_focus(
            rank_for_download([it for it in rows if it.get("status") == "downloaded"], cfg), cfg)
        fresh_items = prioritize_focus(
            rank_for_download([it for it in rows if it.get("status") == "new"], cfg), cfg)
        items = half_done + fresh_items
        # 按内容线轮转混排: 每日额度跨线均摊, 不被刚轮询完的单一线吃满。
        # 聚焦模式先把聚焦线整组排到前面，再在组内跨线轮转——否则「优先」会被公平轮转抹平。
        if C.get_setting(cfg, "download_mix_lines", True) is not False:
            rot = int(time.time() // 86400)
            items = (interleave_focus_first(half_done, cfg, rotate=rot)
                     + interleave_focus_first(fresh_items, cfg, rotate=rot))
    if not items:
        return []
    if not ignore_cap and not item_ids:
        # ready 是发布前库存。体育/电竞强时效, 发布出水口(daily_upload_limit)有限时,
        # 继续下载只会让库存放到过期; 达上限后自动批处理暂停新稿, 但仍续跑 downloaded
        # 半成品——那些下载/转写成本已经投入, 不应该反复卡在半路。手动点名不受限。
        if detail := _ready_limit_detail(cfg, db):
            half_items = [it for it in items if it.get("status") == "downloaded"]
            if not half_items:
                msg = f"ready库存满({detail})，暂停自动下载新稿"
                if progress:
                    progress(msg)
                return [{"id": None, "ok": False, "error": msg}]
            if len(half_items) != len(items):
                msg = f"ready库存满({detail})，本轮仅续跑半成品"
                if progress:
                    progress(msg)
            items = half_items
    cap = int(C.get_setting(cfg, "daily_download_limit", 5) or 0)
    results = []
    net_streak = 0      # 连续临时性(网络类)失败数: 到 _NET_BREAK 即判定"是网断了不是稿子坏了"
    bot_streak = 0      # 连续 YouTube 人机验证数: 到 _BOT_BREAK 即判定缺登录态/出口被风控
    for idx, item in enumerate(items, 1):
        if cap > 0 and not ignore_cap and db.downloaded_today() >= cap:
            msg = f"今日下载额度用完 {db.downloaded_today()}/{cap}，剩余明天自动续跑"
            if progress:
                progress(msg)
            results.append({"id": None, "ok": False, "error": msg})
            break
        if (item.get("status") == "new" and not ignore_cap and not item_ids
                and (detail := _ready_limit_detail(cfg, db))):
            # 库存闸门不能只在本轮开头算一次: 每加工完一条 ready 都会继续涨。
            # 达线后停止后续新稿；已 downloaded 的半成品不受此闸门拦截。
            msg = f"ready库存满({detail})，停止本轮后续新稿"
            if progress:
                progress(msg)
            results.append({"id": None, "ok": False, "error": msg})
            break
        is_yt = item.get("platform") == "youtube"
        yt_attempt = False       # 只有真正打进 YouTube 下载器的结果才能证实/证伪风控状态
        try:
            jobctl.begin_item(item["id"], idx, len(items))
            if progress:
                progress(f"[{idx}/{len(items)}] 下载 #{item['id']} {item['orig_title'][:40]}")
            has_file = bool(item.get("file_path") and Path(item["file_path"]).exists())
            # 撞稿预检前移: 下载前先按目标平台搜相似稿, 高相似直接跳过省下载+转写+烧录
            if (C.get_setting(cfg, "precheck_before_download", True)
                    and not has_file):
                from . import precheck, progress as prog, uploader as _up
                prog.set_stage(item["id"], "撞稿预检中")
                req = _up.required_platforms(item, cfg)
                hit = precheck.check_collision(
                    cfg, item, db=db, threshold=0.85, targets=req)
                if hit:
                    # 逐平台语义: 撞B站只废B站腿, 不代表其他平台也撞(各家语料独立)。
                    # 只有可检索目标全部覆盖(实际=单平台投放)才配下载前整个跳过;
                    # 多平台稿件留给发布时逐腿精确拦截, 不为省一点算力白丢库存。
                    if set(req) & precheck.SEARCHABLE == {hit.get("platform")}:
                        db.set_status(item["id"], "skipped",
                                      fail_reason=(f"撞稿[{hit.get('platform','')}]"
                                                   f"(相似度{hit['sim']:.0%}): {hit['bvid']} "
                                                   f"《{hit['title']}》@{hit['author']} —— 下载前自动跳过"))
                        msg = f"#{item['id']} 撞稿跳过({hit['sim']:.0%}): {hit['bvid']}"
                        results.append({"id": item["id"], "ok": False, "error": msg})
                        if progress:
                            progress(msg)
                        continue
                    log.info("#%s 撞稿[%s](%.0f%%)但其他平台可投, 留待发布逐腿拦截",
                             item["id"], hit.get("platform", ""), hit["sim"] * 100)
            if not has_file:
                yt_attempt = is_yt
                files = download_item(item, cfg)
                now = int(time.time())
                today0 = int(time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d")))
                # 手动重下不新增/不占额度, 但也不能把同一天的批量下载额度"退掉":
                # 该额度对应的带宽和加工成本已经发生。跨天后重下则按手动下载不计。
                counted_today = (int(item.get("download_quota") or 0) == 1
                                 and int(item.get("downloaded_at") or 0) >= today0)
                db.update(item["id"], status="downloaded",
                          downloaded_at=now,
                          download_quota=1 if (not ignore_cap or counted_today) else 0, **files)
            elif item.get("status") == "new":   # 文件在但还标new(异常情况)，补状态
                db.update(item["id"], status="downloaded")
            # 中文字幕(可选): 翻译/转写+烧录，可能替换 file_path
            from . import subtitle
            from . import series as _series
            sub_fields = subtitle.ensure_zh_subtitle(
                _series.with_context(db.get(item["id"]), db), cfg)
            held = bool(sub_fields and sub_fields.pop("_held", None))
            if sub_fields:
                db.update(item["id"], **sub_fields)
            if held:        # 字幕待人工校对: 停在 downloaded, 确认后续跑直接进烧录
                db.update(item["id"], fail_reason="字幕待校对: 到片库页核对译文后点「确认并烧录」")
                msg = f"#{item['id']} 字幕已出, 等待校对"
                results.append({"id": item["id"], "ok": True, "held": True})
                if progress:
                    progress(msg)
                continue
            # TTS 配音(可选): 字幕/解说稿→配音轨混入, 替换 file_path
            from . import dubbing
            dub_fields = dubbing.maybe_dub(db.get(item["id"]), cfg)
            if dub_fields:
                old = dub_fields.pop("_dub_old", "")
                db.update(item["id"], **dub_fields)
                if old and old != dub_fields.get("file_path"):
                    try:
                        Path(old).unlink()
                    except OSError:
                        pass
            from . import progress as prog
            prog.set_stage(item["id"], "生成标题中")
            cur = db.get(item["id"])            # 重取: 字幕步骤可能改了file_path/subtitle_path
            # 片库分集: 固定「剧名 SxxEyy」, 不让 LLM 改写成投稿标题
            meta = _series.meta(cur, db) if _series.is_series(cur) \
                else _keep_own_meta(cur, gen(cur, cfg, db))
            db.set_meta(item["id"], meta["title"], meta["desc"], meta["tags"], meta["tid"])
            if not _series.is_series(cur):
                pm = mg.maybe_gen_platform_meta(cur, cfg, meta)
                if pm:
                    from . import pmeta as _pmeta
                    merged_pm = _pmeta.merge_variants(_pmeta.raw(cur), pm, overwrite=False)
                    if merged_pm:
                        db.update(item["id"], platform_meta=json.dumps(merged_pm, ensure_ascii=False))
            from . import assets
            assets.refresh_item_asset(db, cfg, item["id"])
            db.set_status(item["id"], "ready")
            msg = f"#{item['id']} 完成 → {meta['title'][:45]}"
            results.append({"id": item["id"], "ok": True, "title": meta["title"]})
            net_streak = 0
            if yt_attempt:
                bot_streak = 0
            if item.get("retries"):
                db.update(item["id"], retries=0)
        except jobctl.ItemSkipped:
            # 用户在任务面板跳过了这一条: 状态原样留队(不算失败), 接着跑下一条
            msg = f"#{item['id']} 已手动跳过本轮(留在队列)"
            results.append({"id": item["id"], "ok": False, "skipped": True, "error": "手动跳过本轮"})
        except Exception as e:
            reason = errfmt.summarize(e, 300)
            tries = int(item.get("retries") or 0) + 1
            if isinstance(e, DiskLowError):
                # 水位不足是整批的环境闸门: 继续往下只会把每条都刷成同一个失败。
                # 当前条不增加 retries——它不是稿件级失败, 清磁盘/调水位后下轮直接重跑。
                msg = f"{str(e)}；本轮中止，条目留队(清理磁盘或调低磁盘水位后重跑)"
                db.update(item["id"], fail_reason=msg[:300])
                log.warning("download: %s", msg)
                results.append({"id": None, "ok": False, "error": msg})
                if progress:
                    progress(msg)
                break
            if _cookie_env_error(e):
                # 浏览器配置名写错/钥匙串拒绝/浏览器不存在会让每条都以同一方式失败;
                # 这是环境级故障, 首条即中止并留队, 不把整队刷成 failed。
                msg = ("浏览器登录态读取失败, 本轮中止(检查 cookies_browser 浏览器/配置名, "
                       "并确认系统钥匙串授权): " + reason[:140])
                db.update(item["id"], fail_reason=msg[:300])
                log.warning("download: %s", msg)
                results.append({"id": None, "ok": False, "error": msg})
                if progress:
                    progress(msg)
                break
            if isinstance(e, QualityFloorError):
                # 清晰度不达标是内容筛选结果, 不是可重试故障; 标 skipped 防止
                # 失败列表污染/人工重试后确定性再失败。
                net_streak = 0
                if yt_attempt:
                    bot_streak = 0
                db.set_status(item["id"], "skipped", fail_reason=reason)
                msg = f"#{item['id']} 清晰度不达标跳过: {str(e)[:100]}"
            elif errfmt.is_upcoming_premiere(e) and tries < _MAX_PREMIERE_RETRIES:
                # 首映未开播: 留队等播出——不是网络问题, 不计 net/bot 熔断;
                # 重试窗口放宽(首播常在数小时后), 满次数才判死
                db.update(item["id"], retries=tries,
                          fail_reason=f"首映未开播待重试({tries}/{_MAX_PREMIERE_RETRIES}): {reason}"[:300])
                msg = f"#{item['id']} 首映未开播, 留队待重试({tries}/{_MAX_PREMIERE_RETRIES})"
            elif errfmt.is_transient(e) and tries < _MAX_NET_RETRIES:
                # 网络抖动/断网: 状态不动(new/downloaded), 下轮自动再试——
                # 一次断网不该把整队打成 failed(实测曾一口气判死 391 条)
                net_streak += 1
                if yt_attempt:
                    bot_streak = 0
                db.update(item["id"], retries=tries,
                          fail_reason=f"网络问题待重试({tries}/{_MAX_NET_RETRIES}): {reason}"[:300])
                msg = f"#{item['id']} 网络错误, 留队待重试({tries}/{_MAX_NET_RETRIES})"
            else:
                net_streak = 0
                if yt_attempt:
                    bot_streak = bot_streak + 1 if errfmt.is_youtube_botwall(e) else 0
                db.set_status(item["id"], "failed", fail_reason=reason)
                msg = f"#{item['id']} 失败: {str(e)[:120]}"
            results.append({"id": item["id"], "ok": False, "error": str(e)[:300]})
        finally:
            from . import progress as prog
            prog.clear(item["id"])
        if progress:
            progress(msg)
        if net_streak >= _NET_BREAK:
            msg = f"连续 {net_streak} 条网络错误, 判定网络不通, 本轮中止(条目留队, 网络恢复后自动续跑)"
            log.warning("download: %s", msg)
            results.append({"id": None, "ok": False, "error": msg})
            if progress:
                progress(msg)
            break
        if bot_streak >= _BOT_BREAK:
            msg = (f"连续 {bot_streak} 条 YouTube 人机验证, 判定缺登录态或出口 IP 被风控, "
                   "本轮中止(配好 cookies/代理后到失败页批量重试)")
            log.warning("download: %s", msg)
            results.append({"id": None, "ok": False, "error": msg})
            if progress:
                progress(msg)
            break
    return results


_NET_BREAK = 3          # 连续 N 条网络类失败 → 熔断本轮
_BOT_BREAK = 3          # 连续 N 条 YouTube 人机验证 → 熔断本轮, 防整队被同一环境问题刷死
_MAX_NET_RETRIES = 3    # 单条累计 N 次网络类失败 → 才判 failed(防"看着像网络"的坏稿永久堵队头)
_MAX_PREMIERE_RETRIES = 5  # 首映留队窗口放宽: 首播常在数小时~1天后, 3 次可能等不到播出

def _interleave_by_line(items: list[dict], rotate: int = 0,
                        weights: dict[str, int] | None = None) -> list[dict]:
    """内容线轮转混排: 每线轮流取一条(a,b,c,a,b,c…), 任一线耗尽自然让位。
    线内保持传入顺序。日额度因此跨线均摊。
    rotate>0 时轮转起点线偏移——额度>线数时多余的奖励槽位不再永远喂给固定前几线,
    按天旋转后一周内各线均沾(类型多样性在时间维度上也摊平)。
    weights 可给核心线 >1 的份额；加权槽按平滑轮转穿插(a,b,c,a)，
    不把同一线连续弹出，尽可能保留观看/发布侧的品类间隔。"""
    lanes: dict[str, list[dict]] = {}
    order: list[str] = []
    for it in items:
        ln = it.get("line") or "default"
        if ln not in lanes:
            lanes[ln] = []
            order.append(ln)
        lanes[ln].append(it)
    if rotate and len(order) > 1:
        k = rotate % len(order)
        order = order[k:] + order[:k]
    weights = weights or {}
    weight_of = {}
    for ln in order:
        try:
            weight_of[ln] = min(max(int((weights or {}).get(ln, 1) or 1), 1), 4)
        except (TypeError, ValueError):
            weight_of[ln] = 1
    # 平滑加权轮转: 每条线按权重累计信用，信用最高者出队；若会与前一条同线
    # 且还有其他线可选，则让位给信用最高的其他线。这样 2x 核心线拿到的是
    # 穿插的奖励槽，而不是 a,b,c,c 这种相邻连发；无线可让时才允许同线相连。
    credits = {ln: 0 for ln in order}
    pos = {ln: i for i, ln in enumerate(order)}
    last = None
    out: list[dict] = []
    while True:
        active = [ln for ln in order if lanes[ln]]
        if not active:
            return out
        active_weight = sum(weight_of[ln] for ln in active)
        for ln in active:
            credits[ln] += weight_of[ln]
        choices = active
        if last in active and len(active) > 1:
            choices = [ln for ln in active if ln != last]
        chosen = max(choices, key=lambda ln: (credits[ln], -pos[ln]))
        out.append(lanes[chosen].pop(0))
        credits[chosen] -= active_weight
        last = chosen


def _pop_score(vc) -> float:
    """播放量得分 0-1: log10 压缩量级差(1M=1.0, 100k≈0.83, 10k≈0.67, 1k=0.5)。
    None(刚发布无数据/未捕获)取中性0.5——不歧视新片, 也不奖励。"""
    import math
    if vc is None:
        return 0.5
    return min(math.log10(max(vc, 0) + 1) / 6.0, 1.0)


def _dur_score(dur) -> float:
    """时长适配分 0-1: 4-35分钟是搬运甜区(信息密度够+处理成本可控);
    过长软惩罚——60min+的下载/转写/烧录成本是甜区的3倍+, 命中率却不更高。"""
    m = (dur or 0) / 60
    if m <= 0:
        return 0.6
    if m < 2:
        return 0.3
    if m < 4:
        return 0.7
    if m <= 35:
        return 1.0
    if m <= 60:
        return 0.7
    return 0.4


def _upload_ts(v) -> float | None:
    """yt-dlp upload_date 常见是 YYYYMMDD；兼容 ISO/epoch，失败返回 None。"""
    if not v:
        return None
    import datetime as _dt
    s = str(v).strip()
    try:
        # 8 位整数优先按 YYYYMMDD 日期解析；若先走 epoch 分支，
        # 20261213 会被当成 1970-08 的时间戳，新稿直接被 freshness 打死。
        if re.fullmatch(r"\d{8}", s):
            return _dt.datetime.strptime(s, "%Y%m%d").replace(
                tzinfo=_dt.timezone.utc).timestamp()
        if isinstance(v, (int, float)) and v > 10 ** 8:
            return float(v)
        if re.fullmatch(r"\d{10,}(?:\.\d+)?", s):
            return float(s)
        return _dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError):
        return None


def _recency_score(item: dict, cfg: dict | None = None, now: float | None = None) -> float:
    """新鲜度 0-1: 指数衰减，默认半衰期 72h；无日期/常青源取中性 .55。

    体育/电竞的赛事高光强时效——昨天集锦和上月集锦不该同权竞争；
    但年度盘点/历史名场面是常青库存，源级 `evergreen: true` 或
    `freshness: evergreen` 可显式关闭时效奖惩。源级 `freshness_half_life_h`
    可覆盖 settings.recency_half_life_h。"""
    src = C.get_source(cfg or {}, item.get("source_name") or "") or {}
    if src.get("evergreen") or str(src.get("freshness") or "").lower() == "evergreen":
        return 0.55
    ts = _upload_ts(item.get("upload_date"))
    if ts is None:
        # 已入库 backlog 也可能是 flat playlist 无日期；标题里的完整比赛日期比
        # 首次发现时间更诚实——否则昨天才被抓到的「三天前每日集锦」会被错当新货。
        ts = _upload_ts(_title_date(item.get("orig_title") or ""))
    if ts is None:
        # YouTube flat playlist 常不带给 upload_date。此时用首次发现时间作时效代理:
        # 对官方频道/每日高光源, 新发现通常就是新发布; 对常青源已在上面的 evergreen
        # 分支中和掉, 不会把历史盘点错当新货。
        ts = _upload_ts(item.get("created_at"))
    if ts is None:
        return 0.55
    st = (cfg or {}).get("settings") or {}
    try:
        half = float(src.get("freshness_half_life_h")
                   or st.get("recency_half_life_h") or 72)
    except (TypeError, ValueError):
        half = 72.0
    half = min(max(half, 1.0), 24.0 * 180)
    age_h = max(0.0, ((now if now is not None else time.time()) - ts) / 3600.0)
    return max(0.05, min(1.0, 0.5 ** (age_h / half)))


def select_score(item: dict, cfg: dict | None = None) -> float:
    """下载挑选综合分 = 流行度×w_p + 时长适配×w_d + 观众适配×w_a + 新鲜度×w_r。
    观众适配分惩罚解说/访谈/分析这类高语言成本内容，奖励集锦/过程/现场等视觉驱动内容。
    权重 settings.select_w_popularity/select_w_duration/select_w_audience/select_w_recency
    可调(默认 .45/.25/.30/0——新鲜度默认关闭，显式配置后生效)。"""
    st = (cfg or {}).get("settings") or {}
    try:
        wp = max(0.0, float(st["select_w_popularity"])) if st.get("select_w_popularity") is not None else 0.45
        wd = max(0.0, float(st["select_w_duration"])) if st.get("select_w_duration") is not None else 0.25
        wa = max(0.0, float(st["select_w_audience"])) if st.get("select_w_audience") is not None else 0.30
        wr = max(0.0, float(st["select_w_recency"])) if st.get("select_w_recency") is not None else 0.0
    except (TypeError, ValueError):
        wp, wd, wa, wr = 0.45, 0.25, 0.30, 0.0
    if wp + wd + wa + wr <= 0:
        wp, wd, wa, wr = 0.45, 0.25, 0.30, 0.0
    # 本地原创不存在"外语观看成本": 观众适配项取中性 .55,
    # 防止原创解说/教程被面向搬运内容的低语言成本策略误伤。
    afit = 0.55 if item.get("platform") == "local" else audience.fit_score(item, cfg)
    return (wp * _pop_score(item.get("view_count")) + wd * _dur_score(item.get("duration"))
            + wa * afit + wr * _recency_score(item, cfg))


def rank_for_download(items: list[dict], cfg: dict | None = None) -> list[dict]:
    """下载挑选排序: 综合分降序, 同分按发现顺序(id倒序=新发现的先)。
    替代原纯id倒序——此前不分内容质量, backlog深了以后先到先得纯属运气。"""
    return sorted(items, key=lambda it: (-select_score(it, cfg), -(it.get("id") or 0)))


LOCAL_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".flv", ".avi", ".ts", ".m4v"}


def _probe_duration(p: Path) -> int:
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(p)],
            capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=15)
        return int(float(r.stdout.strip()))
    except Exception:
        return 0


def _local_fingerprint(p: Path) -> str:
    """本地文件内容指纹: 大小+头/中/尾各2MB采样。
    按内容判重——改路径/改名/mtime变化/多副本都挡不住, 治重复导入→重复发布。"""
    st = p.stat()
    h = hashlib.md5(str(st.st_size).encode())
    chunk = 2 * 1024 * 1024
    with open(p, "rb") as f:
        h.update(f.read(chunk))
        if st.st_size > chunk * 2:
            f.seek(st.st_size // 2)
            h.update(f.read(chunk))
            f.seek(max(0, st.st_size - chunk))
            h.update(f.read(chunk))
    return h.hexdigest()[:12]


_COVER_EXTS = (".jpg", ".jpeg", ".png", ".webp")


def _sidecar_cover(video: Path) -> Path | None:
    """视频同目录的同名图片(abc.mp4 ↔ abc.jpg/png/webp), 没有返回 None。"""
    for f in sorted(video.parent.glob(glob.escape(video.stem) + ".*")):
        if f.suffix.lower() in _COVER_EXTS and f.is_file():
            return f
    return None


def _adopt_cover(src: Path, item_dir: Path) -> str:
    """用户给的封面图 → item_dir/video.jpg(统一转 JPEG, B站不认 webp)。
    不是图片/太小抛 ValueError。"""
    from PIL import Image
    try:
        im = Image.open(src)
        im.load()
    except Exception:
        raise ValueError(f"封面不是可识别的图片: {src}")
    if im.size[0] < 480:
        raise ValueError(f"封面太小(宽 {im.size[0]}px), 至少 480px: {src}")
    dst = item_dir / "video.jpg"
    im.convert("RGB").save(dst, "JPEG", quality=92)
    return str(dst)


def import_local_file(path: str, cfg: dict, db: DB, line: str = "local",
                      title: str = "", source_name: str = "本地导入",
                      cover: str = "", desc: str = "", tags: list | None = None,
                      subtitle: str = "", dub: str = "", move: bool = False,
                      trim: bool = True) -> dict:
    """把本地视频文件收进流水线: 复制进 download_dir/<id>/ 约定布局 + 封面。
    封面: cover 显式指定 → 否则视频同目录同名图片 → 都没有按内容线策略
    (auto/plain 抽帧, manual 留空)。自带封面原样使用不压字。
    入库 status=new 但 file_path 已就位——process_new_items 会跳过下载直接
    字幕+元数据→ready。source_id=内容指纹, 同内容重复导入被唯一键挡住。
    本地线按「自己的原创」对待: title/desc/tags 是创作者自己给的, 处理时原样保留
    (LLM 只补没给的字段); subtitle 是该条的字幕策略覆盖(always/auto/subs_only/never);
    move=True 用移动代替复制(上传临时文件用, 省一倍磁盘)。
    同内容的旧条目若文件已被清理(跳过/失败后清理)且未发布 → 原地复活而不是拒绝。"""
    import re
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise ValueError(f"文件不存在: {p}")
    if p.suffix.lower() not in LOCAL_EXTS:
        raise ValueError(f"不支持的类型 {p.suffix}(支持: {', '.join(sorted(LOCAL_EXTS))})")
    if line and not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,19}", line):
        raise ValueError("line 须为小写字母/数字/_/- 的内容线名, ≤20字符")
    own = None                              # 入库前先验封面: 坏封面不留半截条目
    if cover:
        own = Path(cover).expanduser().resolve()
        if not own.is_file():
            raise ValueError(f"封面文件不存在: {own}")
        if own.suffix.lower() not in _COVER_EXTS:
            raise ValueError(f"封面须为 {'/'.join(_COVER_EXTS)}")
    else:
        own = _sidecar_cover(p)
    if subtitle and subtitle not in ("always", "auto", "subs_only", "never"):
        raise ValueError("subtitle 须为 always/auto/subs_only/never")
    if dub and dub not in ("on", "off"):
        raise ValueError("dub 须为 on/off(空=跟随内容线)")
    tags = [str(t).strip().lstrip("#")[:20] for t in (tags or []) if str(t).strip()][:12]
    sid = "local-" + _local_fingerprint(p)
    item_id = db.insert_item({
        "source_name": source_name, "line": line or "local", "platform": "local",
        "source_id": sid, "source_url": "",
        "orig_title": title or p.stem, "orig_desc": desc or "", "uploader": "",
        "duration": _probe_duration(p), "upload_date": "", "tid": 0,
    })
    revived = False
    if item_id is None:
        old = db.find_source("local", sid) or {}
        gone = not (old.get("file_path") and Path(old["file_path"]).exists())
        if not old or old.get("status") == "published" or not gone:
            return {"ok": False, "id": old.get("id"),
                    "error": f"该视频内容已导入过(#{old.get('id')}, 同文件内容指纹)"}
        # 旧条目的文件已清理(跳过/失败后清理) → 用这次的文件原地复活
        item_id, revived = old["id"], True
        db.update(item_id, status="new", fail_reason="", retries=0, line=line or "local",
                  orig_title=title or p.stem, orig_desc=desc or "",
                  file_path="", cover_path="", cover_portrait_path="", subtitle_path="",
                  cover_text="")
    item_dir = Path(C.abs_path(cfg, C.get_setting(cfg, "download_dir") or "data/downloads")) / str(item_id)
    item_dir.mkdir(parents=True, exist_ok=True)
    dst = item_dir / ("video" + p.suffix.lower())
    (shutil.move if move else shutil.copy2)(str(p), str(dst))
    files = {"file_path": str(dst), "copyright": 1,   # 本地文件无出处→默认自制, 可抽屉改
             "title": title[:80], "description": desc or "",
             "tags": json.dumps(tags, ensure_ascii=False), "sub_policy": subtitle or "",
             "dub_policy": dub or ""}
    # trim=False: 片库分集不剪片头——剪了时间轴就和外挂/内嵌字幕对不上
    if trim and C.get_setting(cfg, "trim_black_intro", True) is not False:
        trim_leading_black(str(dst))            # 片头纯黑→平台首帧兜底全黑, 先剪掉
    it = {"orig_title": title or p.stem, "line": line or "local"}
    src_cover = ""
    if own:
        try:
            src_cover = _adopt_cover(own, item_dir)
        except ValueError as e:
            if cover:                       # 显式指定的封面坏了: 整条回滚, 让用户知道
                shutil.rmtree(item_dir, ignore_errors=True)
                db.delete(item_id)
                raise
            log.warning("同名封面不可用, 改走默认封面流程: %s", e)
    files.update(build_covers(str(dst), it, cfg, item_dir,
                              src_cover=src_cover, as_is=bool(src_cover)))
    db.update(item_id, **files)
    try:
        from . import assets
        assets.refresh_item_asset(db, cfg, item_id)
    except Exception:
        pass
    return {"ok": True, "id": item_id, "file_path": str(dst), "revived": revived,
            "cover": ("own" if src_cover else "auto") if files.get("cover_path") else "none"}
