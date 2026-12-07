"""内容资产底座: 媒体信息探测、轻量 QA、字幕文本入库索引。"""
import json
import logging
import subprocess
from pathlib import Path

log = logging.getLogger("assets")


def probe_media(path: str) -> dict:
    p = Path(path or "")
    if not p.is_file():
        return {"exists": False}
    out = {"exists": True, "size": p.stat().st_size}
    try:
        r = subprocess.run([
            "ffprobe", "-v", "quiet", "-print_format", "json",
            "-show_format", "-show_streams", str(p)
        ], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
        data = json.loads(r.stdout or "{}")
    except Exception as e:
        out["probe_error"] = str(e)[:200]
        return out
    fmt = data.get("format") or {}
    out.update({
        "duration": float(fmt.get("duration") or 0),
        "bit_rate": int(fmt.get("bit_rate") or 0),
        "format": fmt.get("format_name") or "",
    })
    for st in data.get("streams") or []:
        if st.get("codec_type") == "video" and "width" not in out:
            out.update({"width": st.get("width") or 0, "height": st.get("height") or 0,
                        "vcodec": st.get("codec_name") or "", "fps": st.get("avg_frame_rate") or ""})
        elif st.get("codec_type") == "audio" and "acodec" not in out:
            out["acodec"] = st.get("codec_name") or ""
    return out


def qa_media(path: str, full_decode: bool = False) -> dict:
    """轻量产物验收: 文件存在/可探测/有视频流/时长合理; clip 可要求完整解码。"""
    info = probe_media(path)
    problems, warnings = [], []
    if not info.get("exists"):
        problems.append("文件不存在")
    else:
        if not info.get("duration"):
            problems.append("无法探测时长")
        if not info.get("width") or not info.get("height"):
            problems.append("缺少视频流")
        if not info.get("acodec"):
            warnings.append("缺少音频流")
        if info.get("size", 0) < 1024:
            problems.append("文件过小")
    decode = {"checked": False, "ok": None, "mode": "full" if full_decode else "sample"}
    if info.get("exists") and info.get("width"):
        cmd = ["ffmpeg", "-v", "error"]
        if not full_decode:
            cmd += ["-t", "3"]
        cmd += ["-i", path, "-f", "null", "-"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=180 if full_decode else 25)
            decode.update({"checked": True, "ok": r.returncode == 0,
                           "error": (r.stderr or "")[-300:]})
            if r.returncode != 0:
                problems.append("解码失败")
        except Exception as e:
            decode.update({"checked": True, "ok": None, "error": str(e)[:200]})
            warnings.append("解码检查未完成")
    return {"ok": not problems, "problems": problems, "warnings": warnings,
            "decode": decode, "duration": info.get("duration") or 0,
            "width": info.get("width") or 0, "height": info.get("height") or 0,
            "size": info.get("size") or 0}


def subtitle_text(path: str, limit: int = 20000) -> str:
    """读字幕文本(去时间轴/标签), 供 FTS; 只取前 limit 字符防止长课撑爆索引写入。"""
    p = Path(path or "")
    if not p.is_file() or p.suffix.lower() not in (".srt", ".vtt", ".ass", ".ssa"):
        return ""
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""
    import re
    raw = re.sub(r"(?m)^\s*\d+\s*$", " ", raw)
    raw = re.sub(r"\d{1,2}:\d{2}:\d{2}[,.]\d+\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d+", " ", raw)
    raw = re.sub(r"(?m)^(Dialogue|Comment|Format|ScriptType|Title|\[).*?$", " ", raw)
    raw = re.sub(r"<[^>]+>|\\N|\{[^}]*\}", " ", raw)
    return re.sub(r"\s+", " ", raw).strip()[:limit]


def refresh_item_asset(db, cfg: dict, item_id: int) -> dict:
    """探测当前 file_path 并重建该条全文索引。失败不阻断主流程。"""
    it = db.get(item_id) or {}
    fp = it.get("file_path") or ""
    try:
        info = probe_media(fp) if fp else {"exists": False}
        qa = qa_media(fp, full_decode=False) if fp and Path(fp).exists() else {}
        fields = {"media_info": json.dumps(info, ensure_ascii=False),
                  "qa_report": json.dumps(qa, ensure_ascii=False)}
        if info.get("duration") and not it.get("duration"):
            fields["duration"] = round(float(info["duration"]), 2)
        db.update(item_id, **fields)
        cur = db.get(item_id) or it
        db.reindex_item(cur, subtitle_text(cur.get("subtitle_path") or ""))
        return {"ok": True, "media_info": info, "qa_report": qa}
    except Exception as e:
        log.warning("refresh asset #%s failed: %s", item_id, e)
        return {"ok": False, "error": str(e)[:200]}


def refresh_all_assets(db, cfg: dict, limit: int = 5000) -> dict:
    """历史资产补建: 对有 file_path 记录的条目统一探测 QA 并重建 FTS。
    缺文件的旧记录也会写入 exists=false/空 QA, 避免每次启动重复扫描。"""
    rows = db.items_with_file_paths(limit=limit)
    out = {"scanned": len(rows), "refreshed": 0, "missing": 0, "errors": 0}
    from . import jobctl
    for it in rows:
        jobctl.checkpoint()
        if not Path(it.get("file_path") or "").exists():
            out["missing"] += 1
        r = refresh_item_asset(db, cfg, it["id"])
        if r.get("ok"):
            out["refreshed"] += 1
        else:
            out["errors"] += 1
    return out
