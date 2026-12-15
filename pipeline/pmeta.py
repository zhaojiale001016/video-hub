"""分平台文案版本: item.platform_meta JSON 的统一读取/裁剪。

结构: {"bilibili": {"title","desc","tags","cover","dtime"}, "douyin": {...}}
缺字段回退条目级 title/description/tags/cover_path; cover="auto" 表示该平台推荐封面接管。
"""
import json
from pathlib import Path


def raw(item: dict) -> dict:
    try:
        v = json.loads(item.get("platform_meta") or "{}")
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def variant(item: dict, platform: str) -> dict:
    m = raw(item).get(platform) or {}
    if not isinstance(m, dict):
        m = {}
    tags = m.get("tags")
    if isinstance(tags, str):
        tags = [x.strip() for x in tags.replace("，", ",").split(",") if x.strip()]
    if not isinstance(tags, list):
        try:
            tags = json.loads(item.get("tags") or "[]")
        except Exception:
            tags = []
    cover = m.get("cover")
    cover_path = item.get("cover_path") or ""
    cover_mode = "file"
    if isinstance(cover, str) and cover.strip():
        if cover.strip() == "auto":
            cover_mode = "auto"
        elif Path(cover).is_file():
            cover_path = cover.strip()
    out = {
        "title": str(m.get("title") or item.get("title") or item.get("orig_title") or ""),
        "desc": str(m.get("desc") or item.get("description") or ""),
        "tags": [str(t).strip().lstrip("#") for t in tags if str(t).strip()],
        "cover_path": cover_path,
        "cover_mode": cover_mode,
        "cover_explicit": bool(isinstance(cover, str) and cover.strip()),
    }
    try:
        out["dtime"] = int(m.get("dtime") or item.get("dtime") or 0)
    except Exception:
        out["dtime"] = int(item.get("dtime") or 0)
    return out


def merge_variants(old: dict, new: dict, overwrite: bool = False) -> dict:
    """合并分平台文案并统一清洗。

    overwrite=False 用于自动生成/库存回填: 已有 title/desc/tags 视作可能的人工资产,
    只补空字段; overwrite=True 用于用户显式「重生成」: 刷新三类文案。
    两种模式都保留 cover/dtime 等非文案字段, 以及本次 LLM 没返回的平台版本。
    """
    out = {str(p): dict(v) for p, v in (old or {}).items() if isinstance(v, dict)}
    for pid, variant in (new or {}).items():
        if not isinstance(variant, dict):
            continue
        row = dict(out.get(pid) or {})
        for key in ("title", "desc", "tags"):
            if variant.get(key) is None:
                continue
            if overwrite or not row.get(key):
                row[key] = variant.get(key)
        if row:
            out[str(pid)] = row
    return clean(out)


def clean(meta: dict) -> dict:
    """PATCH 入参清洗: 未知平台/未知字段不存, 字符串限长, tags 限个数。"""
    out = {}
    if not isinstance(meta, dict):
        return out
    for pid, v in meta.items():
        if not isinstance(pid, str) or not __import__("re").fullmatch(r"[a-z][a-z0-9_-]{0,23}", pid) or not isinstance(v, dict):
            continue
        row = {}
        if v.get("title") is not None:
            row["title"] = str(v.get("title") or "")[:90]
        if v.get("desc") is not None:
            row["desc"] = str(v.get("desc") or "")[:1600]
        if v.get("tags") is not None:
            tags = v.get("tags")
            if isinstance(tags, str):
                tags = tags.replace("，", ",").split(",")
            if isinstance(tags, list):
                row["tags"] = [str(t).strip().lstrip("#")[:20] for t in tags if str(t).strip()][:12]
        if v.get("cover") is not None:
            row["cover"] = str(v.get("cover") or "")[:300]
        if v.get("dtime") is not None:
            try:
                row["dtime"] = max(0, int(v.get("dtime") or 0))
            except Exception:
                pass
        if row:
            out[pid] = row
    return out
