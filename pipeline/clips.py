"""AI 二创剪辑工厂: 证据包 → 受约束高光计划 → 确定性 FFmpeg 渲染 → QA。

设计红线: LLM 只产出"引用真实时间范围"的剪辑计划; 时间越界/重叠/无时长
一律被 validator 拒绝或修正, 渲染命令完全由本地代码确定性生成。
"""
import json
import logging
import math
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import assets, audience, config as C, llm

log = logging.getLogger("clips")

ASPECTS = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "4:3": (1440, 1080)}

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "高光短片标题, 中文, ≤45字"},
        "summary": {"type": "string", "description": "为什么这样剪, ≤120字"},
        "hook": {"type": "string", "description": "开头3秒钩子文案, ≤30字"},
        "segments": {"type": "array", "items": {"type": "object", "properties": {
            "start": {"type": "number"}, "end": {"type": "number"},
            "reason": {"type": "string", "description": "该段证据/看点"}}, "required": ["start", "end", "reason"]},
            "description": "按时间顺序的高光片段"}},
    "required": ["title", "segments"],
}


def parse_time(s: str) -> float:
    m = re.match(r"(?:(\d+):)?(\d+):(\d+(?:[.,]\d+)?)", (s or "").strip())
    if not m:
        return 0.0
    h = int(m.group(1) or 0)
    return h * 3600 + int(m.group(2)) * 60 + float(m.group(3).replace(",", "."))


def fmt_time(sec: float, sep: str = ",") -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600); sec -= h * 3600
    m = int(sec // 60); sec -= m * 60
    return f"{h:02d}:{m:02d}:{sec:06.3f}".replace(".", sep)


def parse_srt(path: str, limit: int = 1200) -> list[dict]:
    p = Path(path or "")
    if not p.is_file():
        return []
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    cues = []
    blocks = re.split(r"\n\s*\n", raw.replace("\r\n", "\n"))
    for b in blocks:
        m = re.search(r"(\d{1,2}:\d{2}:\d{2}[,.]\d+)\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,.]\d+)", b)
        if not m:
            continue
        text = " ".join(x.strip() for x in b[m.end():].splitlines() if x.strip())
        text = re.sub(r"<[^>]+>|\{[^}]*\}", "", text)
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            cues.append({"start": round(parse_time(m.group(1)), 2),
                         "end": round(parse_time(m.group(2)), 2), "text": text[:300]})
        if len(cues) >= limit:
            break
    return cues


def detect_scenes(video: str, duration: float, threshold: float = 0.32) -> list[float]:
    """ffmpeg scene score 抽场景边界; 失败/过长时退化为均匀锚点。"""
    try:
        r = subprocess.run([
            "ffmpeg", "-hide_banner", "-i", video,
            "-vf", f"scale=320:-2,select='gt(scene,{threshold})',metadata=print",
            "-an", "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=min(180, max(20, int(duration / 4))))
        pts = sorted({round(float(x), 2) for x in re.findall(r"pts_time:([0-9.]+)", r.stderr or "")})
        pts = [x for x in pts if 0.2 < x < duration - 0.2]
        if pts:
            return pts[:300]
    except Exception as e:
        log.info("scene detect fallback: %s", e)
    step = 20 if duration > 300 else 10
    return [float(x) for x in range(step, int(duration), step)] if duration > step else []


def detect_silences(video: str, duration: float) -> list[dict]:
    try:
        r = subprocess.run([
            "ffmpeg", "-hide_banner", "-i", video,
            "-af", "silencedetect=n=-35dB:d=0.55", "-vn", "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=min(120, max(15, int(duration / 5))))
        err = r.stderr or ""
        starts = [float(x) for x in re.findall(r"silence_start: ([0-9.]+)", err)]
        ends = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", err)]
        out = []
        for i, st in enumerate(starts):
            en = ends[i] if i < len(ends) else min(duration, st + 2)
            out.append({"start": round(st, 2), "end": round(en, 2)})
        return out[:200]
    except Exception:
        return []


def read_chapters(video: str) -> list[dict]:
    """读 mp4 内嵌章节(yt-dlp 默认嵌入 YouTube 章节)。章节标题是现成的语义分段线索,
    比纯场景边界高一层——LLM 选段可以直接按"正片/高光"章节名取舍。"""
    try:
        r = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json",
                            "-show_chapters", video],
                           capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            return []
        out = []
        for c in (json.loads(r.stdout or "{}").get("chapters") or []):
            out.append({"start": round(float(c.get("start_time") or 0), 2),
                        "end": round(float(c.get("end_time") or 0), 2),
                        "title": str((c.get("tags") or {}).get("title") or "")})
        return out[:100]
    except Exception:
        return []


def _evidence_cache(video: str, subtitle: str = "") -> tuple[Path, dict]:
    """证据包缓存签名: 视频/字幕的大小+mtime 任一变化即失效。"""
    def sig(path):
        try:
            st = Path(path).stat()
            return [st.st_size, st.st_mtime_ns]
        except OSError:
            return [0, 0]
    vp = Path(video)
    return vp.with_suffix(".evidence.json"), {"video": sig(video), "subtitle": sig(subtitle)}


def build_evidence(item: dict, cfg: dict | None = None) -> dict:
    """生成 evidence pack。场景/静音检测重, 按文件签名缓存; 元数据变化不 invalidate。"""
    fp = item.get("file_path") or ""
    media = assets.probe_media(fp)
    duration = float(media.get("duration") or item.get("duration") or 0)
    if not fp or not Path(fp).exists() or duration <= 0:
        raise ValueError("视频文件不存在或无法探测时长")
    sub = item.get("subtitle_path") or ""
    cache_p, sig = _evidence_cache(fp, sub)
    dynamic = {"item_id": item.get("id"),
               "title": item.get("title") or item.get("orig_title") or "",
               "orig_title": item.get("orig_title") or "",
               "orig_desc": item.get("orig_desc") or "",
               "uploader": item.get("uploader") or "", "line": item.get("line") or "",
               "source_name": item.get("source_name") or ""}
    try:
        cached = json.loads(cache_p.read_text(encoding="utf-8"))
        if cached.get("signature") == sig and cached.get("evidence"):
            ev = dict(cached["evidence"]); ev.update(dynamic); ev["cached"] = True
            return ev
    except Exception:
        pass
    cues = parse_srt(sub)
    scenes = detect_scenes(fp, duration)
    silences = detect_silences(fp, duration)
    chapters = read_chapters(fp)
    spoken = sum(max(0, c["end"] - c["start"]) for c in cues)
    silence_total = sum(max(0, x["end"] - x["start"]) for x in silences)
    ev = {
        **dynamic, "duration": round(duration, 2),
        "width": media.get("width") or 0, "height": media.get("height") or 0,
        "cues": cues, "scenes": scenes, "silences": silences, "chapters": chapters,
        "stats": {"cue_count": len(cues), "scene_count": len(scenes),
                  "speech_ratio": round(min(1, spoken / max(duration, 1)), 3),
                  "silence_ratio": round(min(1, silence_total / max(duration, 1)), 3)},
        "generated_at": int(time.time()),
    }
    try:
        cache_p.write_text(json.dumps({"signature": sig, "evidence": ev}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return ev


def _compress_cues(cues: list[dict], max_chars: int = 7000) -> str:
    lines, used = [], 0
    for c in cues:
        line = f"[{c['start']:.1f}-{c['end']:.1f}] {c['text']}"
        if used + len(line) > max_chars:
            break
        lines.append(line); used += len(line)
    return "\n".join(lines)


def validate_plan(plan: dict, duration: float, target_sec: int = 60,
                  max_segments: int = 8) -> dict:
    """硬约束校验: 时间必须在片长内, 不重叠, 每段≥1.5秒; 返回可渲染计划或抛错。"""
    if not isinstance(plan, dict):
        raise ValueError("剪辑计划不是对象")
    raw = plan.get("segments") or []
    segs = []
    for x in raw:
        try:
            st, en = float(x.get("start")), float(x.get("end"))
        except Exception:
            continue
        st, en = max(0.0, st), min(float(duration), en)
        if en - st >= 1.5:
            segs.append({"start": round(st, 2), "end": round(en, 2),
                         "reason": str(x.get("reason") or "")[:120]})
    segs.sort(key=lambda x: x["start"])
    clean, last_end = [], 0.0
    for x in segs:
        if x["start"] + 0.05 < last_end:
            continue                       # 重叠段丢弃, 不让模型拼出非法时间线
        clean.append(x); last_end = x["end"]
        if len(clean) >= max_segments:
            break
    total = sum(x["end"] - x["start"] for x in clean)
    if not clean or total < max(1.5, min(5, target_sec * 0.35)):
        raise ValueError("剪辑计划没有足够有效片段")
    out = dict(plan)
    out.update({"title": str(plan.get("title") or "高光剪辑")[:60],
                "summary": str(plan.get("summary") or "")[:200],
                "hook": str(plan.get("hook") or "")[:60],
                "segments": clean, "total_duration": round(total, 2)})
    return out


def _fallback_plan(evidence: dict, target_sec: int, visual_first: bool = False) -> dict:
    """无 LLM/LLM 失败兜底: 根据字幕密度和场景锚点选不重叠窗口。
    visual_first=True 时场景变化权重压倒语音密度, 避免集锦/过程类内容被旁白牵着走。"""
    dur = float(evidence["duration"]); cues = evidence.get("cues") or []
    seg_len = min(max(8, target_sec / 3), 25)
    candidates = []
    step = max(5, int(seg_len / 2))
    t = 0.0
    while t + min(seg_len, 6) <= dur and len(candidates) < 200:
        en = min(dur, t + seg_len)
        text = " ".join(c["text"] for c in cues if c["end"] >= t and c["start"] <= en)
        scene_bonus = sum(1 for s in evidence.get("scenes") or [] if t < s < en)
        if visual_first:
            score = len(text) / max(1, en - t) * 0.15 + scene_bonus * 2.0
        else:
            score = len(text) / max(1, en - t) + scene_bonus * 0.8
        candidates.append((score, t, en, text[:80]))
        t += step
    candidates.sort(reverse=True)
    picked, occupied = [], []
    need = max(1, math.ceil(target_sec / seg_len))
    for score, st, en, text in candidates:
        if any(st < oe and en > os for os, oe in occupied):
            continue
        occupied.append((st, en))
        picked.append({"start": round(st, 2), "end": round(en, 2),
                       "reason": (("场景/动作密度较高" if visual_first else "字幕/场景密度较高") +
                                  (": " + text if text else ""))[:120]})
        if len(picked) >= need:
            break
    picked.sort(key=lambda x: x["start"])
    return {"title": (evidence.get("title") or "高光剪辑")[:45] + "｜高光",
            "summary": ("本地场景变化优先自动选段(LLM 不可用时的视觉集锦兜底)" if visual_first
                        else "本地字幕密度与场景变化自动选段(LLM 不可用时的兜底)"),
            "hook": "高能部分从这里开始", "segments": picked}


def make_plan(evidence: dict, cfg: dict, target_sec: int = 60,
              manual_segments: list[dict] | None = None, title: str = "") -> dict:
    """优先使用人工指定 segments; 否则 LLM 生成, 失败走确定性兜底。"""
    if manual_segments:
        plan = {"title": title or (evidence.get("title") or "手动剪辑")[:45],
                "summary": "人工指定时间段", "hook": "", "segments": manual_segments}
        return validate_plan(plan, evidence["duration"], target_sec)
    probe = {"source_name": evidence.get("source_name") or "", "line": evidence.get("line") or "",
             "title": evidence.get("title") or "", "orig_title": evidence.get("orig_title") or "",
             "orig_desc": evidence.get("orig_desc") or "", "uploader": evidence.get("uploader") or ""}
    visual_first = audience.is_visual_first(probe, cfg)
    if visual_first:
        system = """你是低语言成本视觉集锦剪辑师。只能根据给定字幕时间戳和场景边界选段。
输出 JSON: title/summary/hook/segments。segments 每段 start/end 必须是输入证据范围内的真实秒数,
不得重叠, 总时长接近目标时长。优先保留进球/扣篮/击杀/操作/过程变化等动作密集、画面变化明显的片段;
避开解说、采访、战术分析、赛前赛后发布会等需要听懂语言才有价值的段落。"""
    else:
        system = """你是短视频高光剪辑师。只能根据给定字幕时间戳和场景边界选段。
输出 JSON: title/summary/hook/segments。segments 每段 start/end 必须是输入证据范围内的真实秒数,
不得重叠, 总时长接近目标时长。优先保留信息密度高、情绪强、画面变化明显的片段。"""
    chs = evidence.get("chapters") or []
    ch_hint = ("章节(作者标注的语义分段, 选段优先对齐章节边界): "
               + "; ".join(f"{c['start']:.0f}-{c['end']:.0f}s {c['title']}" for c in chs[:30]) + "\n") if chs else ""
    user = (f"片长: {evidence['duration']}秒, 目标成片: {target_sec}秒\n"
            f"标题: {evidence.get('title','')}\n{ch_hint}场景边界: {evidence.get('scenes', [])[:120]}\n"
            f"静音段: {evidence.get('silences', [])[:80]}\n字幕证据:\n{_compress_cues(evidence.get('cues') or [])}")
    data = llm.gen_json(cfg, system, user, PLAN_SCHEMA, timeout=int((cfg.get("llm") or {}).get("timeout", 120) or 120)) if llm.is_enabled(cfg) else None
    if data:
        try:
            if title:
                data["title"] = title
            return validate_plan(data, evidence["duration"], target_sec)
        except Exception as e:
            log.warning("llm clip plan rejected: %s", e)
    return validate_plan(_fallback_plan(evidence, target_sec, visual_first) | ({"title": title} if title else {}),
                         evidence["duration"], target_sec)


def aspect_filter(src_w: int, src_h: int, aspect: str) -> str:
    """目标画幅: 先 cover 裁剪再缩放到固定画布; 目前是中心构图, 后续可换说话人跟踪。"""
    tw, th = ASPECTS.get(aspect, ASPECTS["9:16"])
    if not src_w or not src_h:
        return f"scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th}"
    src_ratio = src_w / src_h; dst_ratio = tw / th
    if src_ratio > dst_ratio:             # 太宽 → 裁左右
        crop = f"crop=ih*{dst_ratio:.6f}:ih"
    elif src_ratio < dst_ratio:           # 太高 → 裁上下
        crop = f"crop=iw:iw/{dst_ratio:.6f}"
    else:
        crop = "crop=iw:ih"
    return f"{crop},scale={tw}:{th},setsar=1"


def _ffmpeg_concat_cmd(src: str, dst: str, segments: list[dict], aspect: str,
                       width: int, height: int, has_audio: bool = True) -> list[str]:
    """多段拼接命令。每段独立输入seek, 只解码选中窗口;
    旧 trim 方案会从头解码整部母片, 长视频剪短片时完全不可接受。"""
    cmd = ["ffmpeg", "-y"]
    parts, labels = [], []
    for i, s in enumerate(segments):
        st, en = float(s["start"]), float(s["end"])
        cmd += ["-ss", f"{st:.3f}", "-t", f"{max(0.1, en - st):.3f}", "-i", src]
        parts.append(f"[{i}:v]setpts=PTS-STARTPTS[v{i}]")
        labels.append(f"[v{i}]")
        if has_audio:
            parts.append(f"[{i}:a]asetpts=PTS-STARTPTS[a{i}]")
            labels.append(f"[a{i}]")
    if has_audio:
        parts.append("".join(labels) + f"concat=n={len(segments)}:v=1:a=1[vc][ac]")
        parts.append(f"[vc]{aspect_filter(width, height, aspect)}[v]")
        maps = ["-map", "[v]", "-map", "[ac]"]
    else:
        parts.append("".join(labels) + f"concat=n={len(segments)}:v=1:a=0[vc]")
        parts.append(f"[vc]{aspect_filter(width, height, aspect)}[v]")
        maps = ["-map", "[v]"]
    return [*cmd, "-filter_complex", ";".join(parts), *maps,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            *( ["-c:a", "aac", "-b:a", "128k"] if has_audio else ["-an"]),
            "-movflags", "+faststart", dst]


def render_clip(item: dict, plan: dict, cfg: dict, aspect: str = "9:16") -> dict:
    """确定性渲染 + QA + clips 表登记。调用方负责传已 validate 的 plan。"""
    src = item.get("file_path") or ""
    if not Path(src).is_file():
        raise ValueError("源视频文件不存在")
    if aspect not in ASPECTS:
        raise ValueError(f"aspect 须为 {'/'.join(ASPECTS)}")
    media = assets.probe_media(src)
    has_audio = bool(media.get("acodec"))
    parent_dir = Path(src).parent
    out_dir = parent_dir / "clips"
    out_dir.mkdir(exist_ok=True)
    stamp = int(time.time() * 1000)
    dst = out_dir / f"clip_{stamp}_{aspect.replace(':', 'x')}.mp4"
    cmd = _ffmpeg_concat_cmd(src, str(dst), plan["segments"], aspect,
                             int(media.get("width") or 0), int(media.get("height") or 0), has_audio)
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=900)
    if r.returncode != 0 or not dst.exists():
        raise RuntimeError("ffmpeg 渲染失败: " + (r.stderr or "")[-500:])
    cover = out_dir / f"clip_{stamp}_{aspect.replace(':', 'x')}.jpg"
    at = max(0.5, float(plan.get("total_duration") or 5) * 0.18)
    subprocess.run(["ffmpeg", "-y", "-ss", f"{at:.2f}", "-i", str(dst), "-frames:v", "1",
                    "-q:v", "3", str(cover)], capture_output=True, timeout=30)
    qa = assets.qa_media(str(dst), full_decode=True)
    qa.update({"aspect": aspect, "segments": len(plan["segments"]),
               "target_duration": plan.get("total_duration"),
               "source_item": item.get("id")})
    return {"file_path": str(dst), "cover_path": str(cover) if cover.exists() else "",
            "qa": qa, "ffmpeg_tail": (r.stderr or "")[-500:]}


def create_clip(db, cfg: dict, item_id: int, target_sec: int = 60, aspect: str = "9:16",
                title: str = "", manual_segments: list[dict] | None = None) -> dict:
    item = db.get(item_id)
    if not item:
        raise ValueError("条目不存在")
    evidence = build_evidence(item, cfg)
    plan = make_plan(evidence, cfg, target_sec=target_sec, manual_segments=manual_segments, title=title)
    rendered = render_clip(item, plan, cfg, aspect=aspect)
    cid = db.insert_clip(item_id, title=plan["title"], start_sec=plan["segments"][0]["start"],
                         end_sec=plan["segments"][-1]["end"], aspect=aspect,
                         status="rendered" if rendered["qa"].get("ok") else "qa_failed",
                         file_path=rendered["file_path"], cover_path=rendered["cover_path"],
                         plan_json=json.dumps(plan, ensure_ascii=False),
                         qa_json=json.dumps(rendered["qa"], ensure_ascii=False))
    return {"id": cid, "plan": plan, "evidence_stats": evidence.get("stats"), **rendered}


def clip_to_item(db, cfg: dict, clip_id: int) -> int:
    """把剪辑产物转成一条新的待处理发布条目(本地原创线语义, 可复制/字幕/元数据)。"""
    clip = db.get_clip(clip_id)
    if not clip:
        raise ValueError("clip 不存在")
    parent = db.get(clip["parent_id"]) or {}
    src = Path(clip.get("file_path") or "")
    if not src.is_file():
        raise ValueError("clip 文件不存在")
    iid = db.insert_item({"source_name": f"clip:{clip_id}", "line": parent.get("line") or "clip",
                          "platform": "local", "source_id": f"clip-{clip_id}",
                          "source_url": parent.get("source_url") or "",
                          "orig_title": clip.get("title") or "二创剪辑",
                          "orig_desc": f"母素材 #{clip['parent_id']} 的 AI 二创剪辑",
                          "uploader": "", "duration": 0, "upload_date": "", "tid": parent.get("tid") or 0})
    if iid is None:
        old = db.find_source("local", f"clip-{clip_id}") or {}
        return int(old.get("id") or 0)
    item_dir = Path(C.abs_path(cfg, C.get_setting(cfg, "download_dir") or "data/downloads")) / str(iid)
    item_dir.mkdir(parents=True, exist_ok=True)
    dst = item_dir / ("video" + src.suffix.lower())
    shutil.copy2(src, dst)
    cover_path = ""
    if clip.get("cover_path") and Path(clip["cover_path"]).is_file():
        cover = item_dir / ("cover" + Path(clip["cover_path"]).suffix.lower())
        shutil.copy2(clip["cover_path"], cover)
        cover_path = str(cover)
    db.update(iid, file_path=str(dst), cover_path=cover_path, status="new",
              title=(clip.get("title") or "")[:80], copyright=int(C.get_setting(cfg, "default_copyright", 2) or 2),
              description=f"基于母素材 #{clip['parent_id']} 的 AI 二创剪辑。",
              tags=json.dumps(["二创剪辑", parent.get("line") or "clip"], ensure_ascii=False))
    return iid
