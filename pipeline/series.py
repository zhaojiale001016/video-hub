"""私人片库: 剧/季/集分组。分集是 platform=local 的普通条目(走原处理链),
多出三条语义: 标题固定「剧名 SxxEyy」不经 LLM 改写; 一律仅自己可见; 只手动上传。"""
import json
import re
import shutil
import subprocess
from pathlib import Path

from . import config as C

LINE = "series"
KINDS = ("tv", "movie", "anime", "show", "doc", "other")     # 只是分类标签; 唯一的行为差异: movie 标题不带集号
SUB_EXTS = (".srt", ".ass", ".ssa", ".vtt")
_ZH_HINTS = ("zh", "chs", "cht", "chi", ".sc", ".tc", "简", "繁", "中")

_EP_PATTERNS = [
    re.compile(r"[Ss](\d{1,2})[\s._-]*[Ee][Pp]?(\d{1,3})"),         # S01E03 / s1.ep3
    re.compile(r"(?<!\d)(\d{1,2})x(\d{1,3})(?!\d)"),                # 1x03
    re.compile(r"第\s*(\d{1,2})\s*季.*?第\s*(\d{1,3})\s*[集话話回期]"),  # 第1季 第3集
]
_EP_ONLY = [
    re.compile(r"第\s*(\d{1,4})\s*[集话話回期]"),
    re.compile(r"(?<![A-Za-z])[Ee][Pp]?[\s._-]*(\d{1,4})(?!\d)"),
]
_EP_BARE = re.compile(r"(?:^|[\s._\-\[【(])(\d{1,3})(?:v\d)?(?=$|[\s._\-\]】)])")   # 孤立数字: xxx - 03 [1080p]


def is_series(item: dict | None) -> bool:
    return bool((item or {}).get("series_id"))


def parse_episode(name: str) -> tuple[int, int]:
    """文件名 → (season, episode); 认不出的部分为 0。只看文件名主干。"""
    stem = Path(name or "").stem
    for pat in _EP_PATTERNS:
        if m := pat.search(stem):
            return int(m.group(1)), int(m.group(2))
    # 去掉画质/年份/编码数字再找孤立集号, 防 1080p / 2024 / x264 被当成第几集
    clean = re.sub(r"(?i)\b(19|20)\d{2}\b|\d{3,4}[pi]\b|[xh]\.?26[45]|\b\d+(bit|ch|k)\b|aac\d(\.\d)?|ddp?\d(\.\d)?",
                   " ", stem)
    for pat in _EP_ONLY:
        if m := pat.search(clean.strip()):
            return 0, int(m.group(1))
    bare = _EP_BARE.findall(clean)
    return (0, int(bare[-1])) if bare else (0, 0)


_REL_CUT = re.compile(
    r"(?i)(?:\bS\d{1,2}(?:\s*E\d{1,3})?\b|\bseason\s*\d+|\bEP?\d{1,3}\b|\d{1,2}x\d{1,3}\b"
    r"|第\s*[\d一二三四五六七八九十]+\s*[季集话話回期部]|全\s*\d+\s*[集话話]|\b(?:19|20)\d{2}\b|\b\d{3,4}[pi]\b"
    r"|\b(?:web-?dl|webrip|blu-?ray|bdrip|hdtv|hdrip|dvdrip|remux|x26[45]|h\.?26[45]|hevc|aac|complete|uhd|4k)\b)")
_BRACKETS = re.compile(r"[\[【(（]([^\]】)）]*)[\]】)）]")


def guess_title(name: str) -> str:
    """发布名/文件夹名 → 片名: 「Black.Mirror.S03.1080p.WEB-DL」→「Black Mirror」,
    「[字幕组] 进击的巨人 第四季 [01-12]」→「进击的巨人」。猜不出就返回清理后的原名。"""
    from .downloader import LOCAL_EXTS
    p = Path(name or "")
    stem = p.stem if p.suffix.lower() in LOCAL_EXTS else p.name
    s = re.sub(r"[._]+", " ", _BRACKETS.sub(" ", stem))
    cut = next((m.start() for m in _REL_CUT.finditer(s) if s[:m.start()].strip(" -–—")), None)
    if cut is not None:                       # 片名本身以数字开头(2001 太空漫游)时不从 0 截
        s = s[:cut]
    s = re.sub(r"\s+", " ", s).strip(" -–—")
    if not s:                                 # 整个名字都在括号里: [进击的巨人][01] → 取第一个不像标记的括号内容
        s = next((g.strip() for g in _BRACKETS.findall(stem)
                  if g.strip() and not _REL_CUT.fullmatch(g.strip()) and not g.strip().isdigit()), "")
    return (s or re.sub(r"[._]+", " ", stem).strip())[:80]


def guess_kind(path: Path) -> str:
    """单个没有集号的视频 → movie; 其余按剧集处理(之后可在页面上改分类)。"""
    from .downloader import LOCAL_EXTS
    if path.is_dir():
        vids = [f for f in path.iterdir() if f.is_file() and f.suffix.lower() in LOCAL_EXTS]
        return "movie" if len(vids) == 1 and not any(parse_episode(vids[0].name)) else "tv"
    return "tv" if any(parse_episode(path.name)) else "movie"


def episode_title(series: dict, season: int = 0, episode: int = 0) -> str:
    title = (series.get("title") or "未命名").strip()
    if series.get("kind") == "movie" or not episode:
        return title[:80]
    tag = f"S{season:02d}E{episode:02d}" if season else f"E{episode:02d}"
    return f"{title[:70]} {tag}"


def meta(item: dict, db) -> dict:
    """分集投稿元数据: 标题按模板重算(用户改过标题则尊重), 简介/标签取自剧集。"""
    s = db.get_series(item["series_id"]) or {}
    title = (item.get("title") or "").strip() or \
        episode_title(s, item.get("season") or 0, item.get("episode") or 0)
    try:
        tags = [t for t in json.loads(item.get("tags") or "[]") if str(t).strip()]
    except ValueError:
        tags = []
    return {"title": title[:80],
            "desc": (item.get("description") or "").strip() or s.get("note") or title,
            "tags": tags or [t for t in (s.get("title"), s.get("orig_title")) if t][:2],
            "tid": item.get("tid") or s.get("tid") or 21}


def with_context(item: dict | None, db) -> dict | None:
    """给处理链用的条目视图: 片库分集挂上术语表(_glossary), 翻译时保证人名/称谓前后一致。"""
    if is_series(item):
        s = db.get_series(item["series_id"]) or {}
        item["_glossary"] = (s.get("glossary") or "").strip()
        item["_series_title"] = s.get("title") or ""
    return item


def find_sidecar_sub(video: Path) -> Path | None:
    """视频同目录同名外挂字幕(中文优先): a.mkv → a.zh.srt / a.chs.ass / a.srt …"""
    try:
        cands = [f for f in video.parent.iterdir()
                 if f.is_file() and f.suffix.lower() in SUB_EXTS
                 and (f.stem == video.stem or f.name.startswith(video.stem + "."))]
    except OSError:
        return None
    def rank(f: Path):
        # 中文 > 无语言标记 > 英文(翻译质量最稳) > 其他语种
        tag = f.stem[len(video.stem):].lower()
        return (0 if any(h in tag for h in _ZH_HINTS) else 1 if not tag
                else 2 if re.search(r"(^|[._-])(en|eng|english)($|[._-])", tag) else 3, f.name)
    return min(cands, key=rank) if cands else None


def _adopt_subtitle(src: Path, item_dir: Path) -> str:
    """外挂字幕收进条目目录并统一成 srt(烧录/翻译链只认 srt)。失败返回 ""。"""
    dst = item_dir / "video.ext.srt"
    if src.suffix.lower() == ".srt":
        shutil.copy2(str(src), str(dst))
    else:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), str(dst)],
                       capture_output=True)
    return str(dst) if dst.is_file() and dst.stat().st_size else ""


def add_file(db, cfg: dict, series_id: int, path: str, season: int = 0, episode: int = 0,
             subtitle_file: str = "", sub_policy: str = "", move: bool = False,
             review: bool = False) -> dict:
    """把一个本地视频收为某部剧的一集。季/集号缺省从文件名解析。
    同名外挂字幕自动带上(显式 subtitle_file 优先); 不剪片头(保字幕时间轴)。"""
    from . import downloader
    s = db.get_series(series_id)
    if not s:
        raise ValueError(f"剧集 #{series_id} 不存在")
    p = Path(path).expanduser().resolve()
    if not (season or episode):
        season, episode = parse_episode(p.name)
    sub = Path(subtitle_file).expanduser().resolve() if subtitle_file else find_sidecar_sub(p)
    if subtitle_file and not sub.is_file():
        raise ValueError(f"字幕文件不存在: {sub}")
    r = downloader.import_local_file(
        str(p), cfg, db, line=LINE, title=episode_title(s, season, episode),
        source_name=s["title"], subtitle=sub_policy, dub="off", move=move, trim=False)
    if not r.get("ok"):
        return r
    fields = {"series_id": series_id, "season": int(season or 0),
              "episode": int(episode or 0), "visibility": "private", "tid": int(s.get("tid") or 0),
              "sub_hold": 1 if review else 0}      # review: 字幕出来后先停, 人工校对再烧
    if sub:
        if sp := _adopt_subtitle(sub, Path(r["file_path"]).parent):
            fields["subtitle_path"] = sp
    db.update(r["id"], **fields)
    db.update_series(series_id)             # 顶一下 updated_at, 列表按最近活动排序
    out = {**r, "season": fields["season"], "episode": fields["episode"],
           "subtitle": bool(fields.get("subtitle_path"))}
    if _is_hdr(r["file_path"]):
        out["warn"] = "HDR 片源: 烧录字幕后颜色会发灰(本机 ffmpeg 不带 HDR 转换), 建议换 SDR 版本"
    return out


def _is_hdr(video: str) -> bool:
    try:
        r = subprocess.run(["ffprobe", "-v", "quiet", "-select_streams", "v:0", "-show_entries",
                            "stream=color_transfer", "-of", "csv=p=0", video],
                           capture_output=True, text=True, timeout=30)
        return r.stdout.strip() in ("smpte2084", "arib-std-b67")
    except Exception:
        return False


def scan_dir(db, cfg: dict, series_id: int, directory: str, sub_policy: str = "",
             review: bool = False) -> list[dict]:
    """整季导入: 目录下(不递归)全部视频按文件名解析集号逐个收入, 单个失败不中断。"""
    from . import downloader
    d = Path(directory).expanduser().resolve()
    if not d.is_dir():
        raise ValueError(f"目录不存在: {d}")
    out = []
    for f in sorted(x for x in d.iterdir()
                    if x.is_file() and x.suffix.lower() in downloader.LOCAL_EXTS):
        try:
            out.append({"file": f.name, **add_file(db, cfg, series_id, str(f), sub_policy=sub_policy, review=review)})
        except Exception as e:
            out.append({"file": f.name, "ok": False, "error": str(e)[:200]})
    return out


def keep_files(cfg: dict) -> bool:
    """片库分集上传后是否保留本地文件(默认保留: 片库本体在本地, 平台只是备份)。"""
    return C.get_setting(cfg, "series_keep_files", True) is not False
