"""撞稿预检：发布/下载前搜各目标平台看是否已有高度相似的稿件。

支持外部搜索的平台注册表 SEARCHABLE：
- bilibili: web-interface 搜索 API(需 SESSDATA 防风控)
- youtube: yt-dlp ytsearch 公开搜索(免登录)
抖音/快手/小红书/视频号无公开搜索 API——靠本地防线兜底：
UNIQUE(source_id) + 内容指纹 + 发布前"与已发布稿相似标题"拦截(全平台生效)。
"""
import json
import logging
import re
import time
from pathlib import Path

import httpx

from . import config as C
from . import missions

log = logging.getLogger("precheck")

SEARCH_URL = "https://api.bilibili.com/x/web-interface/search/type"
SEARCHABLE = {"bilibili", "youtube"}        # 有可用公开搜索的平台
_TAG_RE = re.compile(r"<[^>]+>")
_NON_WORD = re.compile(r"[^0-9a-z一-鿿]+")


def _norm(s: str) -> str:
    return _NON_WORD.sub("", (s or "").lower())


def _bigrams(s: str) -> set:
    return {s[i:i + 2] for i in range(len(s) - 1)} or {s}


_EP_PATTERNS = [
    re.compile(r"#\s*(\d{1,4})(?![\dkK])"),                   # #6/#12分集; 排除#4K/#8K清晰度tag
    re.compile(r"第\s*(\d{1,4})\s*[期集话部卷弹]"),              # 第6期/第12集
    re.compile(r"\b(?:ep|episode|part|pt|vol|volume)\s*\.?\s*(\d{1,4})(?!\d)", re.I),
    re.compile(r"\bcompilation\s*#?\s*(\d{1,4})(?![\dkK])", re.I),  # Compilation 109 裸编号合集
]


def _episode_no(title: str) -> int | None:
    """提取系列分集号。集锦/合集类内容(GTA FAILS #6、挖掘机#34、第N期)共享标题模板,
    归一化后只差1-2个数字字符——纯文本相似度必然97%+, 但它们是完全不同的视频。"""
    t = title or ""
    for pat in _EP_PATTERNS:
        m = pat.search(t)
        if m:
            return int(m.group(1))
    return None


def _collision_sim(a: str, b: str) -> float:
    """撞稿语义相似度: 双方都有集数且集数不同 → 同系列不同集=不同内容, 直接0。
    真实事故: 挖掘机#1被B站#34以98%相似误杀; 本地自查会把自己发的#6/#7互撞。"""
    ea, eb = _episode_no(a), _episode_no(b)
    if ea is not None and eb is not None and ea != eb:
        return 0.0
    return _sim(a, b)


def _sim(a: str, b: str) -> float:
    """标题相似度: 编辑距离 ∪ 字符bigram Jaccard 取大。
    前者抓改写, 后者抓语序重排("全过程X" vs "X全过程")。"""
    if not (a and b):
        return 0.0
    from difflib import SequenceMatcher
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return 0.0
    edit = SequenceMatcher(None, na, nb).ratio()
    A, B = _bigrams(na), _bigrams(nb)
    jac = len(A & B) / len(A | B)
    return max(edit, jac)


def _own_mid(cfg: dict) -> int:
    """自己的 mid，用于排除自己已发的稿。"""
    p = Path(C.abs_path(cfg, C.get_setting(cfg, "biliup_cookie", "data/cookies.json")))
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        stack = [data]
        while stack:
            n = stack.pop()
            if isinstance(n, dict):
                if n.get("name") == "DedeUserID":
                    return int(n["value"])
                stack += list(n.values())
            elif isinstance(n, list):
                stack += n
    except Exception:
        pass
    return 0


def _search_bilibili(cfg: dict, queries: list, topk: int,
                     own_mid: int, own_bvids: set, exclude_ids: set = frozenset()) -> dict | None:
    """B站搜索后端: 同账号已发稿排除。"""
    best = None
    for q in queries:
        try:
            r = httpx.get(SEARCH_URL, headers=missions._headers(cfg), timeout=15,
                          params={"search_type": "video", "keyword": q, "page": 1})
            data = r.json()
        except Exception as e:
            log.warning("precheck bilibili query failed: %s", e)
            continue
        if data.get("code") not in (0, None):
            log.warning("precheck bilibili api code=%s", data.get("code"))
            continue
        results = (data.get("data") or {}).get("result") or []
        for v in results[:topk]:
            if v.get("bvid") in own_bvids or (own_mid and v.get("mid") == own_mid):
                continue
            # 源视频自身排除: B站来源的稿子搜自己必然100%, 不是撞稿
            if str(v.get("bvid") or "") in exclude_ids or str(v.get("aid") or "") in exclude_ids:
                continue
            v_title = _TAG_RE.sub("", v.get("title") or "")
            sim = max(_collision_sim(v_title, queries[0]), _collision_sim(v_title, queries[-1]))
            if best is None or sim > best["sim"]:
                best = {"bvid": v.get("bvid", ""), "title": v_title,
                        "author": v.get("author", ""), "sim": sim}
        time.sleep(1)  # 防风控
    return best


def _search_youtube(cfg: dict, queries: list, topk: int,
                    own_mid: int, own_bvids: set, exclude_ids: set = frozenset()) -> dict | None:
    """YouTube 搜索后端: yt-dlp ytsearch 公开搜索, 免登录。"""
    from yt_dlp import YoutubeDL
    best = None
    for q in queries:
        try:
            with YoutubeDL({"quiet": True, "no_warnings": True,
                            "extract_flat": True, "noplaylist": True}) as y:
                data = y.extract_info(f"ytsearch{topk}:{q}", download=False) or {}
        except Exception as e:
            log.warning("precheck youtube query failed: %s", e)
            continue
        for v in (data.get("entries") or [])[:topk]:
            # 源视频自身排除: YouTube来源稿搜自己必然100%, 一开YouTube投递会全灭
            if str(v.get("id") or v.get("url") or "") in exclude_ids:
                continue
            t = v.get("title") or ""
            sim = max(_collision_sim(t, queries[0]), _collision_sim(t, queries[-1]))
            if best is None or sim > best["sim"]:
                best = {"bvid": v.get("id") or v.get("url", ""),
                        "title": t,
                        "author": v.get("channel") or v.get("uploader", ""),
                        "sim": sim}
        time.sleep(1)
    return best


_BACKENDS = {"bilibili": _search_bilibili, "youtube": _search_youtube}


def check_collision(cfg: dict, item: dict, topk: int = 8,
                    threshold: float = 0.72, db=None,
                    targets: set | None = None) -> dict | None:
    """按条目目标平台逐平台搜相似稿，命中返回
    {platform,bvid,title,author,sim}。自己已发的稿不算撞稿。
    targets: 实际要投递的平台集; None=按启用平台自动判定。
    B站登录态在时始终参与(中文最大公开语料, 作全平台代理撞稿探测)。
    无公开搜索的平台(抖音/快手/小红书/视频号)不搜——由本地防线兜底。"""
    queries = [q for q in (item.get("title"), item.get("orig_title")) if q]
    if not queries:
        return None
    queries = list(dict.fromkeys([queries[0], queries[-1]]))  # 标题+原标题两词去重(同词不搜两遍)
    if targets is None:
        from . import multipub
        targets = {"bilibili"} | set(multipub.enabled_platforms(cfg))
    if missions._sessdata(cfg):
        targets = set(targets) | {"bilibili"}
    own_mid = _own_mid(cfg)
    own_bvids = {i["bvid"] for i in (db.list_items(status="published", limit=2000)
                                     if db else [])}
    exclude_ids = {str(item.get("source_id") or "")} - {""}
    best, best_p = None, ""
    for p in sorted(set(targets) & SEARCHABLE):
        hit = _BACKENDS[p](cfg, queries, topk, own_mid, own_bvids, exclude_ids)
        if hit and (best is None or hit["sim"] > best["sim"]):
            best, best_p = hit, p
    if best and best["sim"] >= threshold:
        best["platform"] = best_p
        return best
    return None
