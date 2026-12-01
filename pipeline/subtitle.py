"""中文字幕：策略判断 + 翻译/转写 + 烧录。

策略优先级: 源级 subtitle 字段 → subtitles.policy[line] → auto
  always    强制配(没字幕也whisper转写)
  auto      有官方字幕→翻译；没有→whisper探测有语音才配
  subs_only 只翻译官方字幕(音乐线默认: 歌词转写不可靠)
  never     不配

语音探测: 抽取前3分钟音频 whisper 转写，词密度达标才算"有语音"。
"""
import json
import logging
import os
import re
import subprocess
from pathlib import Path

from . import config as C
from . import llm

log = logging.getLogger("subtitle")

SRT_RE = re.compile(
    r"(\d+)\s*\n(\d{2}:\d{2}:\d{2}[,.]\d+)\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d+)\s*\n(.*?)(?=\n\s*\n|\Z)",
    re.S)
_SPEECH_MIN_CPM = 60          # 前3分钟字符/分钟阈值(VAD后)，低于视为无解说
_CHECK_SECS = 180

_model_cache: dict = {}

# Whisper 资源策略(借鉴 cacity/VideoHub resource_policy):
# 后台跑转写别吃满整机, 留余量给前台/上传任务。
_WHISPER_PROFILES = {
    "eco":         {"cpu_ratio": 0.30, "nice": 19},   # 省电让路: 慢但不卡机器
    "balanced":    {"cpu_ratio": 0.50, "nice": 10},   # 默认
    "performance": {"cpu_ratio": 0.80, "nice": 0},    # 独占: 专用机器才用
}


def _whisper_profile(cfg: dict) -> dict:
    name = str(cfg.get("subtitles", {}).get("whisper_profile") or "balanced").lower()
    return _WHISPER_PROFILES.get(name, _WHISPER_PROFILES["balanced"])


def _apply_nice(target: int):
    """POSIX nice 只降不升(升要权限)。一次性降到目标, 已是更低不动。"""
    if os.name == "nt" or target <= 0:
        return
    try:
        cur = os.nice(0)
        if target > cur:
            os.nice(target - cur)
    except (AttributeError, OSError):
        pass


def _parse_blocks(text: str) -> list[tuple[str, str, str]]:
    blocks = []
    for m in SRT_RE.finditer(text):
        body = re.sub(r"<[^>]+>", "", m.group(4)).strip()
        if body:
            blocks.append((m.group(2), m.group(3), body))
    return blocks


def _has_cjk(text: str) -> bool:
    return bool(re.search(r"[一-鿿]", text))


def _ts(sec: float) -> str:
    ms = int(sec * 1000)
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _model(cfg: dict):
    os.environ.setdefault("HF_HOME", str(C.ROOT / "data" / "models" / "hf"))
    from faster_whisper import WhisperModel
    prof = _whisper_profile(cfg)
    threads = max(1, round((os.cpu_count() or 4) * prof["cpu_ratio"]))
    for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ.setdefault(k, str(threads))
    _apply_nice(prof["nice"])          # 进程级一次性降权, 服务整体随之变"闲"
    name = cfg.get("subtitles", {}).get("whisper_model", "small")
    key = (name, threads)              # 线程数进缓存键: 改档位不重启也生效
    if key not in _model_cache:
        _model_cache.clear()           # 只留一份模型, 换档/换模型时释放旧的
        dev = cfg.get("subtitles", {}).get("whisper_device", "cpu")
        try:
            _model_cache[key] = WhisperModel(name, device=dev, compute_type="int8",
                                             cpu_threads=threads)
        except Exception:
            # mps 等实验后端初始化失败时回退 cpu，不炸流水线
            _model_cache[key] = WhisperModel(name, device="cpu", compute_type="int8",
                                             cpu_threads=threads)
    return _model_cache[key]


def _load_audio(video_path: str, secs: int | None = None):
    """ffmpeg 解码成 16kHz 单声道 float32，绕过 PyAV 版本兼容问题。"""
    import numpy as np
    cmd = ["ffmpeg"]
    if secs:
        cmd += ["-t", str(secs)]
    cmd += ["-i", video_path, "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def speech_check(video_path: str, cfg: dict) -> dict:
    """前3分钟语音探测。VAD 挡幻觉，字符/分钟跨语种可比。
    cpm 必须按实际音频时长算——短于3分钟的片子按窗口长度算会被稀释误判无语音。"""
    audio = _load_audio(video_path, _CHECK_SECS)
    segments, _ = _model(cfg).transcribe(audio, beam_size=3, vad_filter=True)
    chars = sum(len(re.sub(r"\s", "", s.text)) for s in segments)
    secs = max(len(audio) / 16000, 5)       # 16kHz 单声道; 5s 下限防极短样本人为放大 cpm
    cpm = chars / (secs / 60)
    return {"speech": cpm >= _SPEECH_MIN_CPM, "cpm": round(cpm, 1)}


def _transcribe_full(video_path: str, cfg: dict, item_id: int = 0) -> str | None:
    """全片转写 → 原文 srt。"""
    from . import progress
    audio = _load_audio(video_path)
    total = len(audio) / 16000                       # 16kHz 单声道
    segments, _ = _model(cfg).transcribe(audio, beam_size=3, vad_filter=True)
    out = str(Path(video_path).with_name("video.orig.srt"))
    lines = []
    for i, s in enumerate(segments, 1):
        if s.text.strip():
            lines.append(f"{i}\n{_ts(s.start)} --> {_ts(s.end)}\n{s.text.strip()}\n")
        if item_id:
            progress.set_stage(item_id, "转写中", min(s.end / max(total, 1), 0.99),
                               f"{int(s.end)}s/{int(total)}s")
    if not lines:
        return None
    Path(out).write_text("\n".join(lines), encoding="utf-8")
    return out


LINES_SCHEMA = {"type": "object",
                "properties": {"lines": {"type": "array", "items": {"type": "string"},
                                         "description": "译文数组，长度必须与输入一致"}},
                "required": ["lines"]}

_TRANS_SYSTEM = (
    "你是字幕翻译。把输入的外文字幕逐行译成自然中文(口语化、简洁、保留专有名词、不合并不拆分行)。"
    "输入JSON: {\"lines\":[原文...]}；输出同结构JSON: {\"lines\":[译文...]}，lines数量必须和输入完全一致。")


def _translate_lines(texts: list[str], cfg: dict, depth: int = 0) -> list[str]:
    """译一批字幕行；行数不符时重试一次，再不符二分递归，单行兜底原文。"""
    for _ in range(2):
        data = llm.gen_json(cfg, _TRANS_SYSTEM, json.dumps(
            {"lines": texts}, ensure_ascii=False), schema=LINES_SCHEMA)
        lines = (data or {}).get("lines") or []
        if len(lines) == len(texts):
            return lines
    if len(texts) == 1 or depth >= 4:
        return texts                                    # 兜底保留原文
    mid = len(texts) // 2
    return (_translate_lines(texts[:mid], cfg, depth + 1)
            + _translate_lines(texts[mid:], cfg, depth + 1))


def _translate_srt(src_path: str, dst_path: str, cfg: dict, item_id: int = 0) -> bool:
    from . import progress
    if src_path.endswith(".vtt"):           # vtt 时间戳格式不同，先转 srt
        conv = str(Path(src_path).with_suffix(".conv.srt"))
        subprocess.run(["ffmpeg", "-y", "-i", src_path, conv], capture_output=True)
        if Path(conv).exists():
            src_path = conv
    blocks = _parse_blocks(Path(src_path).read_text(encoding="utf-8", errors="ignore"))
    if not blocks:
        return False
    zh_lines: list[str] = []
    batch = 20
    for i in range(0, len(blocks), batch):
        zh_lines += _translate_lines([b[2] for b in blocks[i:i + batch]], cfg)
        if item_id:
            progress.set_stage(item_id, "翻译中",
                               min((i + batch) / len(blocks), 0.99),
                               f"{min(i + batch, len(blocks))}/{len(blocks)}块")
    out = [f"{i}\n{b[0]} --> {b[1]}\n{t}\n" for i, (b, t) in enumerate(zip(blocks, zh_lines), 1)]
    Path(dst_path).write_text("\n".join(out), encoding="utf-8")
    return True


def _video_size(video_path: str) -> tuple[int, int]:
    r = subprocess.run(["ffprobe", "-v", "quiet", "-select_streams", "v:0",
                        "-show_entries", "stream=width,height", "-of", "csv=p=0",
                        video_path], capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        w, h = r.stdout.strip().split(",")
        return int(w), int(h)
    except ValueError:
        return 1920, 1080


_FONT_CANDIDATES = [
    # macOS
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    # Linux (fonts-noto-cjk / wqy)
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    # Windows
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
]


def _font(size: int):
    from PIL import ImageFont
    for p in _FONT_CANDIDATES:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _ts_sec(ts: str) -> float:
    h, m, s = ts.replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def _wrap_lines(text: str, max_w: int, font) -> list:
    """逐字符换行，中日英通吃。"""
    from PIL import Image, ImageDraw
    probe = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    lines = []
    for raw in text.split("\n"):
        raw = raw.strip()
        if not raw:
            continue
        cur = ""
        for ch in raw:
            if probe.textlength(cur + ch, font=font) > max_w and cur:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        if cur:
            lines.append(cur)
    return lines


def _render_cue_png(text: str, video_w: int, font, font_size: int, stroke: int):
    """透明背景居中白字黑边 PNG，宽度0.92倍画面。超2行自动缩字号适配。"""
    from PIL import Image, ImageDraw
    max_w = int(video_w * 0.92)
    lines = _wrap_lines(text, max_w, font)
    if not lines:
        return None
    while len(lines) > 2 and font_size > 16:   # 长台词缩字号压回2行
        font_size = int(font_size * 0.82)
        font = _font(font_size)
        stroke = max(2, font_size // 9)
        lines = _wrap_lines(text, max_w, font)
    lh = int(font_size * 1.4)
    img = Image.new("RGBA", (max_w, lh * len(lines) + stroke * 4), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    y = stroke * 2
    for ln in lines:
        x = (max_w - d.textlength(ln, font=font)) / 2
        d.text((x, y), ln, font=font, fill=(255, 255, 255, 255),
               stroke_width=stroke, stroke_fill=(0, 0, 0, 220))
        y += lh
    return img


def _video_duration(video_path: str) -> float:
    r = subprocess.run(["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
                        "-of", "csv=p=0", video_path], capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def _run_ffmpeg_progress(cmd: list[str], total_sec: float, item_id: int,
                         base: float, span: float) -> subprocess.CompletedProcess:
    """跑 ffmpeg 并解析 -progress 输出上报烧录进度。"""
    from . import progress
    import re as _re
    cmd = cmd[:1] + ["-nostats", "-progress", "pipe:2"] + cmd[1:]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="ignore")
    tail = ""
    for line in proc.stderr:
        tail = (tail + line)[-4000:]
        m = _re.match(r"out_time=(\d+):(\d+):([\d.]+)", line.strip())
        if m and total_sec > 0 and item_id:
            cur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
            progress.set_stage(item_id, "烧录中",
                               base + span * min(cur / total_sec, 0.99),
                               f"{int(cur)}s/{int(total_sec)}s")
    proc.wait()
    r = subprocess.CompletedProcess(cmd, proc.returncode, "", tail)
    r.stderr = tail
    return r


def burn_subtitle(video_path: str, srt_path: str, cfg: dict, item_id: int = 0,
                  out_name: str = "video_sub.mp4") -> str | None:
    """中文字幕烧进画面：Pillow 渲染 PNG → ffmpeg overlay(本机ffmpeg无libass)。
    单遍烧录: cue 图写成 image2 序列单输入 + split/select 分支 overlay,
    避免每 cue 一个 -i 输入——~180+输入时 ffmpeg 解码线程耗尽(rc=221)。
    字号按分辨率自适应，位置/样式可配置。out_name 可改输出文件名
    (commentary 配音链烧解说稿字幕时用别的名字, 再原子替换回 video_dub.mp4)。"""
    sc = cfg.get("subtitles", {})
    if srt_path.endswith(".vtt"):          # vtt 时间戳格式不同，先转 srt
        conv = str(Path(srt_path).with_suffix(".forburn.srt"))
        subprocess.run(["ffmpeg", "-y", "-i", srt_path, conv], capture_output=True)
        if Path(conv).exists():
            srt_path = conv
    blocks = _parse_blocks(Path(srt_path).read_text(encoding="utf-8", errors="ignore"))
    if not blocks:
        log.warning("burn skipped: no cues parsed from %s", srt_path)
        return None
    vw, vh = _video_size(video_path)
    # 字幕组惯例: 字高≈画面1/18, 距底≈7.5%高度, 粗描边; 1080p≈60px/margin≈81
    font_size = int(sc.get("font_size") or 0) or max(24, round(vh / 18))
    margin_v = int(sc.get("margin_v") or 0) or round(vh * 0.075)
    font = _font(font_size)
    stroke = max(2, font_size // 9)
    tmp = Path(video_path).parent / ".subimg"
    tmp.mkdir(exist_ok=True)
    out = str(Path(video_path).with_name(out_name))
    total_sec = _video_duration(video_path)
    try:  # 烧录要整片重编码, 峰值磁盘≈1.5倍片源; 余量不足预警留证
        import shutil
        free = shutil.disk_usage(str(Path(video_path).parent)).free
        est = Path(video_path).stat().st_size * 1.5
        if free < est:
            log.warning("burn disk low: free %.1fGB < est %.1fGB",
                        free / 2 ** 30, est / 2 ** 30)
    except Exception:
        pass
    try:
        pngs: list[tuple[str, str]] = []
        n_render_fail = 0
        for st, en, text in blocks:
            img = _render_cue_png(text, vw, font, font_size, stroke)
            if img is None:
                n_render_fail += 1
                continue
            img.save(tmp / f"cue_{len(pngs):04d}.png")
            pngs.append((st, en))
        if n_render_fail:
            log.warning("burn: %d/%d cues failed to render",
                        n_render_fail, len(blocks))
        if not pngs:
            log.warning("burn skipped: no overlay images rendered")
            return None
        n = len(pngs)
        # 单序列输入 + 每 cue 一个 select/tpad-free 分支;
        # overlay eof_action=repeat: 次要流一帧后 EOF, 最后一帧持续可用
        graph = [f"[1:v]split={n}" + "".join(f"[s{j}]" for j in range(n))]
        last = "0:v"
        for j, (st, en) in enumerate(pngs):
            graph.append(
                f"[s{j}]select='eq(n,{j})',setpts=PTS-STARTPTS[p{j}]")
            graph.append(
                f"[{last}][p{j}]overlay=x=(W-w)/2:y=H-h-{margin_v}:"
                f"enable='between(t,{_ts_sec(st)},{_ts_sec(en)})'"
                f":eof_action=repeat[v{j}]")
            last = f"v{j}"
        r = _run_ffmpeg_progress(
            ["ffmpeg", "-y", "-i", video_path,
             "-framerate", "1", "-i", str(tmp / "cue_%04d.png"),
             "-filter_complex", ";\n".join(graph),
             "-map", f"[{last}]", "-map", "0:a?",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
             "-c:a", "copy", out],
            total_sec, item_id, 0, 1)
        if r.returncode != 0:
            log.warning("burn ffmpeg rc=%s: %s", r.returncode, r.stderr[-400:])
            return None
        if not Path(out).exists():
            log.warning("burn produced no output: %s missing", out)
            return None
        return out
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


POLICIES = ("always", "auto", "subs_only", "never")


def _policy(item: dict, cfg: dict) -> str:
    if item.get("sub_policy") in POLICIES:      # 条目级覆盖(本地导入时指定)最优先
        return item["sub_policy"]
    src = C.get_source(cfg, item.get("source_name") or "") or {}
    if src.get("subtitle"):
        return src["subtitle"]
    line_pol = (cfg.get("subtitles", {}).get("policy") or {}).get(item.get("line", ""))
    return line_pol or "auto"


def _zh_from_transcript(raw: str | None, zh_path: str, cfg: dict, iid: int = 0) -> str | None:
    """转写稿 → 中文字幕路径。原片本就是中文(自己拍的原创/中文源)时转写稿直接当字幕,
    不再走一遍 LLM "翻译成中文"(白花钱还可能改掉原话); 外语才翻译成 video.zh.srt。"""
    if not raw:
        return None
    if _has_cjk(Path(raw).read_text(encoding="utf-8", errors="ignore")[:5000]):
        return raw
    from . import progress
    progress.set_stage(iid, "翻译中")
    return zh_path if _translate_srt(raw, zh_path, cfg, iid) else None


def ensure_zh_subtitle(item: dict, cfg: dict) -> dict:
    """{subtitle_path, file_path?}。enabled=false 或不配字幕策略时返回 {}。"""
    sc = cfg.get("subtitles", {})
    if not sc.get("enabled"):
        return {}
    video = item.get("file_path")
    if not video:
        return {}
    policy = _policy(item, cfg)
    if policy == "never":
        return {}

    from . import progress
    iid = item.get("id") or 0
    out = {}
    existing = item.get("subtitle_path") or ""
    zh_path = str(Path(video).with_name("video.zh.srt"))

    if existing and _has_cjk(Path(existing).read_text(encoding="utf-8", errors="ignore")[:5000]):
        out["subtitle_path"] = existing                     # 已是中文字幕
    elif existing:                                          # 有官方外语字幕→翻译
        try:
            progress.set_stage(iid, "翻译官方字幕中")
            if _translate_srt(existing, zh_path, cfg, iid):
                out["subtitle_path"] = zh_path
        except Exception as e:
            log.warning("translate failed: %s", e)
    elif policy == "always":                                # 无条件转写
        try:
            progress.set_stage(iid, "转写中")
            raw = _transcribe_full(video, cfg, iid)
            sp = _zh_from_transcript(raw, zh_path, cfg, iid)
            if sp:
                out["subtitle_path"] = sp
        except Exception as e:
            log.warning("transcribe failed: %s", e)
    elif policy == "auto":                                  # 探测有语音才转写
        try:
            progress.set_stage(iid, "语音探测中")
            chk = speech_check(video, cfg)
            log.info("item %s speech_check: %s", item.get("id"), chk)
            if chk["speech"]:
                progress.set_stage(iid, "转写中")
                raw = _transcribe_full(video, cfg, iid)
                sp = _zh_from_transcript(raw, zh_path, cfg, iid)
                if sp:
                    out["subtitle_path"] = sp
        except Exception as e:
            log.warning("speech check failed: %s", e)
    # subs_only: 没有官方字幕就直接跳过

    # 已烧过(video_sub.mp4)不重复烧——否则输入=输出会毁文件。
    # video_dub 也一样: 配音链路固定在烧录之后, video_dub 必然已带烧录字幕,
    # 重跑时再烧会把字幕叠两层, 且 file_path 退回 video_sub 后配音守卫失效会叠双音轨
    defer_for_commentary = False
    if sc.get("burn", True) and out.get("subtitle_path") and Path(video).stem == "video":
        # commentary 配音会成功时, 转写稿字幕先不烧: 配音步改烧解说稿字幕(音画字句一致)。
        # 预测失败/配音失败也不会裸奔——maybe_dub 出口有回落补烧
        from . import dubbing as _dub
        defer_for_commentary = _dub.will_commentary_dub(
            item, cfg, out["subtitle_path"], _video_duration(video))
    if (sc.get("burn", True) and out.get("subtitle_path")
            and Path(video).stem not in ("video_sub", "video_dub")
            and not defer_for_commentary):
        progress.set_stage(iid, "烧录中", 0)
        burned = burn_subtitle(video, out["subtitle_path"], cfg, iid)
        if burned:
            out["file_path"] = burned
            try:  # 原件删掉省一倍空间(video_sub 就是发布文件, 重跑也不会重复烧)
                Path(video).unlink()
            except OSError:
                pass
        else:
            log.warning("item %s: subtitle ready but burn failed, "
                        "发布文件不含烧录字幕", iid)
    return out
