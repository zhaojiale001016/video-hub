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


def _clean_cue_text(body: str) -> str:
    r"""cue 正文清洗: 除 HTML 标签外还要清 ASS 残留——上传者用 ASS 压制的源字幕
    (油管会直接原样吐出)经 ffmpeg 转 srt 后 {\an8} 覆写块、\h 硬空格、\N 硬换行
    全成字面文本, 不洗会烧进画面/喂给翻译。"""
    body = re.sub(r"<[^>]+>", "", body)
    body = re.sub(r"\{[^}]*\}", "", body)          # {\an8} 等 ASS 覆写块
    body = body.replace("\\h", " ")                 # ASS 硬空格
    body = body.replace("\\N", "\n")                # ASS 硬换行
    body = re.sub(r"[ \t]{2,}", " ", body)          # \h 成对出现塌出的多余空格
    return "\n".join(ln.strip() for ln in body.split("\n") if ln.strip())


def _parse_blocks(text: str) -> list[tuple[str, str, str]]:
    blocks = []
    for m in SRT_RE.finditer(text):
        body = _clean_cue_text(m.group(4))
        if body:
            blocks.append((m.group(2), m.group(3), body))
    return blocks


def _has_cjk(text: str) -> bool:
    return bool(re.search(r"[一-鿿]", text))


_KANA_RE = re.compile(r"[぀-ヿ]")


def _is_zh(text: str) -> bool:
    """字幕文本是不是(含)中文。只看有没有汉字会把日语(汉字+假名)当成中文而跳过翻译——
    按行判: 有汉字且不含假名的行占到三成才算中文(纯中文/中英双语/中日双语都过, 纯日语不过)。"""
    lines = [l for l in text.splitlines()
             if l.strip() and "-->" not in l and not l.strip().isdigit()]
    if not lines:
        return False
    zh = sum(1 for l in lines if _has_cjk(l) and not _KANA_RE.search(l))
    return zh / len(lines) >= 0.3



def _t2s_conv():
    """OpenCC 繁→简转换器; 未装 opencc 时 None(字幕保持原样, 不阻断链路)。"""
    try:
        import opencc
    except Exception:
        return None
    if not hasattr(_t2s_conv, "_cc"):
        _t2s_conv._cc = opencc.OpenCC("t2s")
    return _t2s_conv._cc


def _adopt_zh(src_path: str, zh_path: str) -> str | None:
    """现成中文字幕归一成简体标准 srt: vtt 先转 srt, cue 文本过 OpenCC t2s。
    油管自带 zh-TW/zh-Hant 轨是繁体——_is_zh 只判"是不是中文"不判简繁, 直接烧不符合
    大陆排版惯例; 顺便统一格式/清洗 ASS 残留, 失败或空轨返回 None 由调用方回退原文件。"""
    if src_path.endswith(".vtt"):
        conv = str(Path(src_path).with_suffix(".conv.srt"))
        subprocess.run(["ffmpeg", "-y", "-i", src_path, conv], capture_output=True)
        if Path(conv).exists():
            src_path = conv
    try:
        blocks = _parse_blocks(Path(src_path).read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return None
    if not blocks:
        return None
    cc = _t2s_conv()
    if cc is not None:
        blocks = [(st, en, cc.convert(body)) for st, en, body in blocks]
    lines = [f"{i}\n{st} --> {en}\n{body}\n" for i, (st, en, body) in enumerate(blocks, 1)]
    try:
        Path(zh_path).write_text("\n".join(lines), encoding="utf-8")
    except Exception:
        return None
    return zh_path

def _audio_args(video_path: str) -> list[str]:
    """烧录输出(mp4)的音轨参数。常规片源(单条 aac/mp3)原样拷贝;
    影视片源常见 DTS/TrueHD/FLAC 或多音轨——这些塞进 mp4 要么封装失败要么播不出声,
    只留第一条音轨并转成 AAC 立体声。"""
    try:
        r = subprocess.run(["ffprobe", "-v", "quiet", "-select_streams", "a", "-show_entries",
                            "stream=codec_name", "-of", "csv=p=0", video_path],
                           capture_output=True, text=True, timeout=60)
        codecs = [c.strip().strip(",") for c in r.stdout.splitlines() if c.strip()]
    except Exception:
        codecs = []
    if not codecs or (len(codecs) == 1 and codecs[0] in ("aac", "mp3")):
        return ["-map", "0:a?", "-c:a", "copy"]
    return ["-map", "0:a:0", "-c:a", "aac", "-b:a", "192k", "-ac", "2"]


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
    dev = cfg.get("subtitles", {}).get("whisper_device", "cpu")
    key = (name, dev, threads)         # 设备/线程数进缓存键: 改档位或后端不重启也生效
    if key not in _model_cache:
        _model_cache.clear()           # 只留一份模型, 换档/换模型/换设备时释放旧的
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
    """全片转写 → 原文 srt。词级时间戳开启, 产出先过 `_resegment_words` 重分句:
    whisper 原生 segment 是 30s 窗口机械切片(句子腰斩/多句挤坨), 直接逐段翻译
    出来的是读不通的碎片; 按句重断后翻译单元完整, cue 时长也贴阅读习惯。
    词级数据缺失(模型/后端异常)时退回原 segment 粒度, 不让转写失败。"""
    from . import progress
    audio = _load_audio(video_path)
    total = len(audio) / 16000                       # 16kHz 单声道
    segments, _ = _model(cfg).transcribe(audio, beam_size=3, vad_filter=True,
                                         word_timestamps=True)
    cues: list[tuple[float, float, str]] = []
    seg_list = list(segments)
    all_words = [w for s in seg_list if s.words for w in
                 ((wd.start, wd.end, wd.word) for wd in s.words)]
    if all_words:
        cues = _resegment_words(all_words)
    if not cues:                                     # 词级缺失兜底: 原 segment 粒度
        cues = [(s.start, s.end, s.text.strip()) for s in seg_list if s.text.strip()]
    out = str(Path(video_path).with_name("video.orig.srt"))
    lines = []
    for i, (st, en, tx) in enumerate(cues, 1):
        if tx.strip():
            lines.append(f"{i}\n{_ts(st)} --> {_ts(en)}\n{tx.strip()}\n")
        if item_id:
            progress.set_stage(item_id, "转写中", min(en / max(total, 1), 0.99),
                               f"{int(en)}s/{int(total)}s")
    if not lines:
        return None
    Path(out).write_text("\n".join(lines), encoding="utf-8")
    return out


def _reuse_or_transcribe(video_path: str, cfg: dict, item_id: int = 0) -> str | None:
    """半成品续跑复用转写稿: video.orig.srt 是转写末尾一次性落盘的, 存在且可解析
    即完整——重启/中断后续跑不再花十几分钟重转整片。不存在/空壳才真转写。"""
    orig = Path(video_path).with_name("video.orig.srt")
    if orig.exists():
        try:
            if _parse_blocks(orig.read_text(encoding="utf-8", errors="ignore")):
                log.info("reuse existing transcript: %s", orig)
                return str(orig)
        except OSError:
            pass
    return _transcribe_full(video_path, cfg, item_id)


LINES_SCHEMA = {"type": "object",
                "properties": {"lines": {"type": "array", "items": {"type": "string"},
                                         "description": "译文数组，长度必须与输入一致"}},
                "required": ["lines"]}

_TRANS_SYSTEM = (
    "你是字幕翻译。把输入的外文字幕逐行译成自然中文(口语化、简洁、保留专有名词、不合并不拆分行)。"
    "输入JSON: {\"lines\":[原文...]}；输出同结构JSON: {\"lines\":[译文...]}，lines数量必须和输入完全一致。")


def _trans_system(ctx: dict | None) -> str:
    """ctx(片库分集才有): 术语表保证人名/称谓全剧一致, 上文译文让跨批的对话接得上。"""
    if not ctx:
        return _TRANS_SYSTEM
    out = _TRANS_SYSTEM
    if ctx.get("title"):
        out += f"\n这是影视剧《{ctx['title']}》的对白, 按人物口吻翻译。"
    if ctx.get("glossary"):
        out += f"\n术语表(人名/队名/地名/项目专有名词必须按此译, 不得另起译名):\n{ctx['glossary'][:2000]}"
    if ctx.get("prev"):
        out += "\n上文译文(仅供衔接语气与指代, 不要输出):\n" + "\n".join(ctx["prev"])
    return out


def _translate_lines(texts: list[str], cfg: dict, depth: int = 0,
                     ctx: dict | None = None) -> list[str]:
    """译一批字幕行；行数不符时重试一次，再不符二分递归，单行兜底原文。"""
    tcfg = llm.for_task(cfg, "translate")
    for _ in range(2):
        data = llm.gen_json(tcfg, _trans_system(ctx), json.dumps(
            {"lines": texts}, ensure_ascii=False), schema=LINES_SCHEMA)
        lines = (data or {}).get("lines") or []
        if len(lines) == len(texts):
            return lines
    if len(texts) == 1 or depth >= 4:
        return texts                                    # 兜底保留原文
    mid = len(texts) // 2
    return (_translate_lines(texts[:mid], cfg, depth + 1, ctx)
            + _translate_lines(texts[mid:], cfg, depth + 1, ctx))


_TEXT_SUB_CODECS = {"subrip", "ass", "ssa", "mov_text", "webvtt", "text"}
_ZH_LANGS = {"chi", "zho", "zh", "cmn", "chs", "cht"}


def extract_embedded(video_path: str) -> str | None:
    """抽视频内嵌的文本字幕轨成 srt(中文轨优先, 否则第一条): 现成字幕比转写准得多。
    图形字幕(PGS/VobSub)抽不成文本, 跳过交给转写。"""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "quiet", "-select_streams", "s", "-show_entries",
             "stream=index,codec_name:stream_tags=language,title", "-of", "json", video_path],
            capture_output=True, text=True, timeout=60)
        streams = [s for s in (json.loads(r.stdout or "{}").get("streams") or [])
                   if s.get("codec_name") in _TEXT_SUB_CODECS]
    except Exception:
        return None
    if not streams:
        return None
    def _zh(s):
        t = s.get("tags") or {}
        return (t.get("language") or "").lower() in _ZH_LANGS \
            or any(k in (t.get("title") or "") for k in ("中", "简", "繁", "Chinese", "CHS", "CHT"))
    pick = next((s for s in streams if _zh(s)), streams[0])
    out = str(Path(video_path).with_name("video.emb.srt"))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", video_path,
                    "-map", f"0:{pick['index']}", out], capture_output=True, timeout=600)
    return out if Path(out).is_file() and Path(out).stat().st_size else None


def _translate_srt(src_path: str, dst_path: str, cfg: dict, item_id: int = 0,
                   ctx: dict | None = None) -> bool:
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
        if ctx is not None:
            ctx = {**ctx, "prev": zh_lines[-6:]}
        zh_lines += _translate_lines([b[2] for b in blocks[i:i + batch]], cfg, ctx=ctx)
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


_FONT_CACHE: dict = {}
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
    """ttc 是多 face 合集: 必须显式挑简体 face(名字含 SC/GB/Hans)——大陆排版规范
    标点沉字脚; 港台 face(TC/HK, 如 STHeiti 下标0的 Heiti TC)标点悬在字腰,
    烧出来 `，`/`。` 垂直居中漂浮。默认下标0在好几个系统字体里恰恰是港台 face。"""
    from PIL import ImageFont
    key = str(size)
    hit = _FONT_CACHE.get(key)
    if hit:
        return hit
    for p in _FONT_CANDIDATES:
        if not Path(p).exists():
            continue
        faces = []
        for idx in range(12):
            try:
                faces.append(ImageFont.truetype(p, size, index=idx))
            except OSError:
                break
        if not faces:
            continue
        sc = [f for f in faces if any(k in (f.getname()[0] or "") for k in ("SC", "GB", "Hans"))]
        font = sc[0] if sc else faces[0]
        if len(_FONT_CACHE) < 16:
            _FONT_CACHE[key] = font
        return font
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
            if _measure(cur + ch, font, probe) > max_w and cur:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        if cur:
            lines.append(cur)
    return lines


# ---- 字幕排版(分句+换行禁则) ----
# 行首禁则: 闭标点/连字符号不许起行; 行尾禁则: 开标点不许留行尾。
_NO_LINE_START = set("，。、！？；：”’）》】」…—·,.!?;:%)]}‰")
# 全角标点压缩: CJK 字体的标点 glyph 悬在 1em 方框中间, 前后全是缝(看着像居中漂着)。
# 排版前进宽压到 0.55em 逼近铅排半角效果; 测量与逐字渲染必须用同一套规则, 否则居中对齐错位。
_PUNCT_CMP = set("，。、！？；：”’“‘（）《》【】「」…—·")
_PUNCT_ADV = 0.55


def _measure(text: str, font, probe) -> float:
    """排版宽度测量: 标点按压缩前进宽累计, 与逐字压缩渲染严格一致。"""
    w = 0.0
    for ch in text:
        cw = probe.textlength(ch, font=font)
        w += cw * _PUNCT_ADV if ch in _PUNCT_CMP else cw
    return w
_NO_LINE_END = set("“‘（《【「([{")
_LATIN_RE = re.compile(r"[A-Za-z0-9]+(?:[-.'/][A-Za-z0-9]+)*")


def _tokenize(text: str) -> list[str]:
    """排版原子单元: 拉丁词/数字串整体原子(防 Deadlock 断成 Deadl+ock),
    空白与闭标点吸入前一单元(行首永不带空格/闭标点), 其余逐字。"""
    units = []
    i, n = 0, len(text)
    while i < n:
        m = _LATIN_RE.match(text, i)
        if m:
            units.append(m.group(0))
            i = m.end()
        else:
            units.append(text[i])
            i += 1
    tokens: list[str] = []
    for u in units:
        if tokens and (u in (" ", "\t") or (len(u) == 1 and u in _NO_LINE_START)):
            tokens[-1] += u                       # 贴前: 断行不会落在标点左侧
        elif len(u) == 1 and u in _NO_LINE_END:
            tokens.append(u)                      # 开标点先自立, 扫描时与后一单元合并
        else:
            tokens.append(u)
    # 开标点并入后一单元(防行尾留开括号/开引号)
    merged: list[str] = []
    for t in tokens:
        if merged and len(merged[-1]) == 1 and merged[-1] in _NO_LINE_END:
            merged[-1] += t
        else:
            merged.append(t)
    return merged


def _layout_lines(text: str, max_w: int, font, probe) -> list | None:
    """单行逻辑文本 → 1~2 行排版; 两行都放不下返回 None(调用方缩字号重试)。
    断点扫描全量 token 边界: 硬规则=两行都≤max_w 且行尾不留开标点;
    评分=两行宽度差(均衡) - 标点/空格边界奖励(短语边界优先)。"""
    raw = text.strip()
    if not raw:
        return []
    if _measure(raw, font, probe) <= max_w:
        return [raw]
    tokens = _tokenize(raw)
    if len(tokens) < 2:
        return [raw]
    best = None
    for k in range(1, len(tokens)):
        l1 = "".join(tokens[:k]).rstrip()
        l2 = "".join(tokens[k:]).lstrip()
        if not l1 or not l2 or l1[-1] in _NO_LINE_END:
            continue
        w1 = _measure(l1, font, probe)
        w2 = _measure(l2, font, probe)
        if w1 > max_w or w2 > max_w:
            continue
        score = abs(w1 - w2)
        if l1[-1] in "，。、！？；：,.!?;: ":
            score -= max_w * 0.3                # 短语边界重赏: 宁失衡也不断在词中
        elif l1[-1].isalnum() and l2[0].isalnum():
            score += max_w * 0.1                # 字母/汉字直接相连处断行轻罚
        if best is None or score < best[0]:
            best = (score, l1, l2)
    if best:
        return [best[1], best[2]]
    return None


# ---- whisper 词级重分句 ----
_SENT_END = (".", "!", "?", "。", "！", "？")
_CLAUSE = (",", ";", ":", "—", "，", "；", "：", "、")


def _words_text(ws: list) -> str:
    return re.sub(r"\s+", " ", "".join(w[2] for w in ws)).strip()


def _split_long(ws: list, max_chars: int, max_dur: float, depth: int = 0) -> list:
    """超长征句按子句标点二分递归; 无子句点时按词数硬切(长 cue 比断句更糟)。"""
    dur = ws[-1][1] - ws[0][0]
    chars = len(_words_text(ws))
    if (dur <= max_dur and chars <= max_chars) or len(ws) < 4 or depth >= 4:
        return [ws]
    total = dur
    # 候选: 子句标点结尾的词位置, 离时间中点越近越好
    mid_t = ws[0][0] + total / 2
    cands = [(abs(ws[i][1] - mid_t), i) for i in range(1, len(ws) - 1)
             if ws[i][2].rstrip().endswith(_CLAUSE)]
    if not cands:                             # 无标点: 词数中点硬切
        cands = [(abs(i - len(ws) / 2), i) for i in range(1, len(ws) - 1)]
    if not cands:
        return [ws]
    _, cut = min(cands)
    return (_split_long(ws[:cut + 1], max_chars, max_dur, depth + 1)
            + _split_long(ws[cut + 1:], max_chars, max_dur, depth + 1))


def _resegment_words(words: list, max_chars: int = 80, max_dur: float = 6.0,
                     min_dur: float = 1.0) -> list:
    """whisper 词级流 [(start,end,text)] → 句子级 cue [(start,end,text)]。
    原生 segment 是 30s 窗口的机械切片: 句子被腰斩(“这个”结尾 dangling)、
    多句挤一坨, 逐行翻译把碎片直译出去根本读不通。按句末标点重断,
    碎句顺并(防闪屏), 长句按子句标点二分。输出只喂翻译/检索, 不上屏。"""
    if not words:
        return []
    sents: list[list] = []
    cur: list = []
    for w in words:
        cur.append(w)
        if w[2].rstrip().endswith(_SENT_END):
            sents.append(cur)
            cur = []
    if cur:
        sents.append(cur)
    # 碎句向后合并: 闪屏 cue(<1s)并入后句, 以不超时长/字数上限为界
    merged: list[list] = []
    for s in sents:
        if (merged and merged[-1][-1][1] - merged[-1][0][0] < min_dur
                and s[-1][1] - merged[-1][0][0] <= max_dur
                and len(_words_text(merged[-1])) + len(_words_text(s)) <= max_chars):
            merged[-1] = merged[-1] + s
        else:
            merged.append(list(s))
    # 前向兜底: 尾句若碎, 回并前句
    if len(merged) >= 2 and merged[-1][-1][1] - merged[-1][0][0] < min_dur:
        if merged[-1][-1][1] - merged[-2][0][0] <= max_dur:
            merged[-2] += merged[-1]
            merged.pop()
    out = []
    for s in merged:
        for piece in _split_long(s, max_chars, max_dur):
            out.append((piece[0][0], piece[-1][1], _words_text(piece)))
    return out


def _layout_text(text: str, max_w: int, font, probe) -> list | None:
    """多行输入逐逻辑行排版汇总。任一逻辑行排不进2行返回 None。"""
    out = []
    for ln in (ln.strip() for ln in text.split("\n") if ln.strip()):
        laid = _layout_lines(ln, max_w, font, probe)
        if laid is None:
            return None
        out += laid
    return out


def _render_cue_png(text: str, video_w: int, font, font_size: int, stroke: int):
    """透明背景居中白字黑边 PNG，宽度0.92倍画面。超2行自动缩字号适配。
    画布高度必须逐 cue 固定(2行初始字号封顶, 文本底部对齐)——所有 PNG 进
    同一条 concat 流喂 ffmpeg, 尺寸混合会让流内帧处理错乱(字幕错位/成片缺失)。
    换行走 `_layout_lines` 排版禁则: 拉丁词原子/闭标点不行首/开标点不行尾/
    标点边界优先, 不再是任意字符硬断。"""
    from PIL import Image, ImageDraw
    max_w = int(video_w * 0.92)
    canvas_h = int(font_size * 1.4) * 2 + stroke * 4   # 固定画布: 与行数/缩字号无关
    if not text.strip():
        return None
    probe = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    lines = []
    while True:
        laid = _layout_text(text, max_w, font, probe)
        if laid is not None and len(laid) <= 2:
            lines = laid
            break
        if font_size <= 16:                   # 缩到头还排不下: 逐字硬断兜底
            lines = laid or _wrap_lines(text, max_w, font)
            break
        font_size = int(font_size * 0.82)     # 长台词缩字号压回2行
        font = _font(font_size)
        stroke = max(2, font_size // 9)
    if not lines:
        return None
    lh = int(font_size * 1.4)
    img = Image.new("RGBA", (max_w, canvas_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    y = canvas_h - stroke * 2 - lh * len(lines)   # 底部对齐: 单行/两行底边同高
    for ln in lines:
        x = (max_w - _measure(ln, font, d)) / 2
        for ch in ln:               # 逐字渲染: 标点压缩前进宽, 其余保持字体原步进
            d.text((x, y), ch, font=font, fill=(255, 255, 255, 255),
                   stroke_width=stroke, stroke_fill=(0, 0, 0, 220))
            cw = d.textlength(ch, font=font)
            x += cw * _PUNCT_ADV if ch in _PUNCT_CMP else cw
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
                  out_name: str = "video_sub.mp4", max_h: int = 0) -> str | None:
    """中文字幕烧进画面：Pillow 渲染 PNG → ffmpeg overlay(本机ffmpeg无libass)。
    单 overlay + concat 时间线: cue PNG 按显示时长写进 concat demuxer 清单,
    间隙填透明 blank——整条字幕轨只是一条稀疏图片流, 一次 overlay 完事。
    不要退回 split/select 多 overlay 链: 每条 overlay 都自动挂一个格式转换 scaler,
    几百条 cue 时 scaler 上下文把线程/内存耗尽(rc=187 swscale 初始化失败),
    且每帧要穿过几百个 filter, CPU 白白放大几百倍。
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
    # concat 时间线要求升序: 手工/转制出来的 srt 偶尔乱序, 排序兜底
    blocks.sort(key=lambda b: _ts_sec(b[0]))
    vw, vh = _video_size(video_path)
    # max_h(片库用): 横屏 4K 片源烧录时顺手降到上限高度——反正要整片重编码,
    # 4K 原样烧一集要一小时起且文件巨大; 字号/边距按降后的尺寸算
    pre = "[0:v]"
    if max_h and vh > max_h and vw >= vh:
        vw, vh = int(round(vw * max_h / vh / 2) * 2), int(max_h)
        pre = f"[0:v]scale={vw}:{vh}[vs];[vs]"
    # 字幕组惯例: 字高≈画面1/18, 距底≈7.5%高度, 粗描边; 1080p≈60px/margin≈81
    # 竖屏另受宽度钳制: 一行至少容15个全角字, 否则抖音竖屏(1080宽)会缩成每行9字没法读
    width_cap = round(vw * 0.92 / 15)
    font_size = int(sc.get("font_size") or 0) or min(max(24, round(vh / 18)), width_cap)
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
        # 与 cue PNG 同尺寸的透明 blank 填充间隙(尺寸不一致会坏流, 见 _render_cue_png)
        from PIL import Image
        first_img = Image.open(tmp / "cue_0000.png")
        Image.new("RGBA", first_img.size, (0, 0, 0, 0)).save(tmp / "blank.png")
        # concat 时间线: blank(间隙)/cue(时长)交替, 尾部压 blank 收掉余量。
        # 收尾垫必须只覆盖到视频末尾——曾经图省事写死 43200s(12h), concat 末条
        # duration 不生效要再压一条无时长 blank 兜底, 兜底帧 pts=末cue+43200s
        # 会被 overlay framesync 在视频 EOF flush 时吐进输出(8s 测试片实测烧出
        # pts=43203s 坏帧); 抖音按包时间戳扫描算时长 → 747min>60min 客户端拒收,
        # 而 ffprobe/chromium 读容器时长正常, 极难排查。total_sec 已知, 精确覆盖。
        entries: list[tuple[str, float]] = []
        t = 0.0
        n_usable = 0
        for j, (st, en) in enumerate(pngs):
            st_s, en_s = _ts_sec(st), _ts_sec(en)
            if en_s <= st_s:
                continue                       # 零/负时长坏 cue 直接丢
            if st_s > t + 0.02:
                entries.append(("blank.png", st_s - t))
            dur = en_s - max(st_s, t)          # 重叠 cue 截首保尾(结束时间对齐)
            if dur <= 0.02:
                continue
            entries.append((f"cue_{j:04d}.png", dur))   # j 与渲染落盘序号一致, 跳过不错位
            t = max(t, en_s)
            n_usable += 1
        tail_pad = max(1.0, total_sec - t + 0.5) if total_sec > 0 else 5.0
        entries.append(("blank.png", tail_pad))   # 收尾透明垫精确覆盖到片尾(+0.5s余量)
        if not n_usable:
            log.warning("burn skipped: no usable cue timings")
            return None
        cl = ["ffconcat version 1.0"]
        for f, dur in entries:
            cl.append(f"file '{tmp}/{f}'\nduration {dur:.3f}")
        cl.append(f"file '{tmp}/blank.png'")   # concat 末条 duration 不生效, 补一条兜底
        (tmp / "cues.concat").write_text("\n".join(cl), encoding="utf-8")
        aud = _audio_args(video_path)
        try:
            crf = int(sc.get("burn_crf") or 20)
        except (TypeError, ValueError):
            crf = 20
        crf = min(max(crf, 16), 28)         # 16=接近无损但巨型; 28以后体育/电竞高速画面明显糊
        try:
            _st = Path(out).stat()
            out_before = (_st.st_size, _st.st_mtime_ns)
        except OSError:
            out_before = None
        try:
            r = _run_ffmpeg_progress(
                ["ffmpeg", "-y", "-i", video_path,
                 "-f", "concat", "-safe", "0", "-i", str(tmp / "cues.concat"),
                 "-filter_complex",
                 f"{pre}[1:v]overlay=x=(W-w)/2:y=H-h-{margin_v}:eof_action=repeat[v]",
                 "-map", "[v]", *aud[:2],
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
                 "-pix_fmt", "yuv420p",          # 10-bit 片源也压成 8-bit: High10 很多端解不了
                 *aud[2:], out],
                total_sec, item_id, 0, 1)
        except BaseException:
            # 任务终止/异常中断不能留下半截 video_sub。若异常发生在 ffmpeg 启动前
            # (如 ffmpeg 缺失), 旧输出 stat 不变则保留; 一旦文件被 ffmpeg 截断/改写过,
            # 它就已经不是完整旧文件, 必须回收。
            try:
                _st = Path(out).stat()
                out_after = (_st.st_size, _st.st_mtime_ns)
            except OSError:
                out_after = None
            if out_before is None or (out_after is not None and out_after != out_before):
                Path(out).unlink(missing_ok=True)
            raise
        if r.returncode != 0:
            log.warning("burn ffmpeg rc=%s: %s", r.returncode, r.stderr[-400:])
            try:
                _st = Path(out).stat()
                out_after = (_st.st_size, _st.st_mtime_ns)
            except OSError:
                out_after = None
            # 半截重编码文件不是可续跑资产; 但 ffmpeg 若在打开输出前就失败,
            # 不动仍保持原样的旧文件。
            if out_before is None or (out_after is not None and out_after != out_before):
                Path(out).unlink(missing_ok=True)
            return None
        if not Path(out).exists() or Path(out).stat().st_size == 0:
            log.warning("burn produced no valid output: %s", out)
            Path(out).unlink(missing_ok=True)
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


def _trans_ctx(item: dict, cfg: dict | None = None) -> dict | None:
    """翻译上下文: 片库分集用剧集术语表(series.with_context)；普通条目可按内容线
    配 llm.line_glossaries，保证运动员/战队/英雄/项目术语译名一致。"""
    ctx = {}
    if item.get("series_id"):
        ctx = {"title": item.get("_series_title") or "",
               "glossary": item.get("_glossary") or ""}
    line_gloss = (((cfg or {}).get("llm") or {}).get("line_glossaries") or {}).get(item.get("line") or "")
    if line_gloss:
        base = ctx.get("glossary") or ""
        ctx["glossary"] = (base + "\n" + str(line_gloss)).strip()
    return ctx or None


def _zh_from_transcript(raw: str | None, zh_path: str, cfg: dict, iid: int = 0,
                        ctx: dict | None = None) -> str | None:
    """转写稿 → 中文字幕路径。原片本就是中文(自己拍的原创/中文源)时转写稿直接当字幕,
    不再走一遍 LLM "翻译成中文"(白花钱还可能改掉原话); 外语才翻译成 video.zh.srt。"""
    if not raw:
        return None
    if _is_zh(Path(raw).read_text(encoding="utf-8", errors="ignore")[:5000]):
        return _adopt_zh(raw, zh_path) or raw
    from . import progress
    progress.set_stage(iid, "翻译中")
    kw = {"ctx": ctx} if ctx is not None else {}
    return zh_path if _translate_srt(raw, zh_path, cfg, iid, **kw) else None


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
    ctx = _trans_ctx(item, cfg)
    ckw = {"ctx": ctx} if ctx is not None else {}
    # 本地导入的片子(mkv 等)常自带字幕轨: 没有外挂字幕时先抽内嵌轨, 抽不到才转写
    if not existing and item.get("platform") == "local" and Path(video).stem == "video":
        existing = extract_embedded(video) or ""

    if existing and _is_zh(Path(existing).read_text(encoding="utf-8", errors="ignore")[:5000]):
        # 已是中文字幕——但 zh-TW/zh-Hant 轨是繁体, 归一成简体标准 srt 再用
        out["subtitle_path"] = _adopt_zh(existing, zh_path) or existing
    elif existing:                                          # 有官方外语字幕→翻译
        try:
            progress.set_stage(iid, "翻译官方字幕中")
            if _translate_srt(existing, zh_path, cfg, iid, **ckw):
                out["subtitle_path"] = zh_path
        except Exception as e:
            log.warning("translate failed: %s", e)
    elif policy == "always":                                # 无条件转写
        try:
            progress.set_stage(iid, "转写中")
            raw = _reuse_or_transcribe(video, cfg, iid)
            sp = _zh_from_transcript(raw, zh_path, cfg, iid, **ckw)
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
                raw = _reuse_or_transcribe(video, cfg, iid)
                sp = _zh_from_transcript(raw, zh_path, cfg, iid, **ckw)
                if sp:
                    out["subtitle_path"] = sp
        except Exception as e:
            log.warning("speech check failed: %s", e)
    # subs_only: 没有官方字幕就直接跳过

    # 已烧过(video_sub.mp4)不重复烧——否则输入=输出会毁文件。
    # video_dub 也一样: 配音链路固定在烧录之后, video_dub 必然已带烧录字幕,
    # 重跑时再烧会把字幕叠两层, 且 file_path 退回 video_sub 后配音守卫失效会叠双音轨
    # 烧录前校对(片库可选): 字幕已出、还没烧 → 停在这里, 人工改完译文确认后(sub_hold=2)再烧。
    # 烧录要整片重编码且原片随后删除, 烧完才发现译错就只能重来
    if item.get("sub_hold") == 1 and sc.get("burn", True) and out.get("subtitle_path") \
            and Path(video).stem == "video":
        out["_held"] = True
        return out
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
        bkw = {"max_h": int(C.get_setting(cfg, "max_height", 1080) or 1080)} \
            if item.get("series_id") else {}
        burned = burn_subtitle(video, out["subtitle_path"], cfg, iid, **bkw)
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
