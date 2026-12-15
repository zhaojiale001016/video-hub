"""TTS 配音：给已下好的视频配中文解说音轨。

借鉴 cacity/VideoHub dubbing_engine 的思路，按本仓架构重做:
- 时机: 字幕烧录之后(发布文件已定型), 只换音轨 -c:v copy, 不再重编码
- subtitle   模式: 逐条中文字幕(video.zh.srt)TTS, 落在原 cue 起点;
                   后一条 cue 起点是硬边界, 超长按比例压缩(上限 max_speed)
- commentary 模式: LLM 按转写稿写解说词({t,text} 段落), TTS 后按 t 落位,
                   原声压到 bg_volume 垫底——搬运稿→二创解说稿的最低成本路径
- backend: edge(免费默认,edge-tts) | minimax | doubao | kokoro(本地)
- 配音是增强项: 任一环节失败都跳过, 绝不阻塞流水线
"""
import json
import logging
import os
import re
import subprocess
from pathlib import Path

import numpy as np

from . import config as C
from . import llm
from . import subtitle as _sub

log = logging.getLogger("dubbing")

_SR = 16000                      # 配音轨统一采样率(语音够用, 体积小)

_DEFAULT_VOICE = {
    "edge": "zh-CN-YunxiNeural",
    "minimax": "female-shaonv",
    "doubao": "BV701_streaming",
    "kokoro": "zf_xiaoxiao",
}


def _dub_cfg(cfg: dict) -> dict:
    return cfg.get("dub") or {}


# 条目级: dub_policy —— ''=跟随内容线 / on=强制配音 / off=不配音
_DUB_POLICIES = ("", "on", "off")

# 自动适配性阈值(非配置项——口径稳定, 不折腾设置页):
# 素材里说话内容太少的片配音没意义(纯音乐/ASMR/空镜), 解说稿也写不出东西
_MIN_DURATION = 10          # 片长下限(秒), 再短不折腾
_MIN_SPEECH_CHARS = 30      # 有效口播字符下限(音乐符/纯语气词不算)
_MIN_COVERAGE = 0.04        # 口播总时长占片长下限

_MUSIC_RE = re.compile(r"[♪♫🎵🎶]|\[(?:music|applause)[^\]]*\]", re.I)


def enabled_for(item: dict, cfg: dict) -> bool:
    dc = _dub_cfg(cfg)
    if not dc.get("enabled"):
        return False
    pol = item.get("dub_policy") or ""
    if pol == "off":
        return False
    if pol == "on":
        return True                       # 用户点名要配, 内容线开关不再拦
    lines = dc.get("lines") or {}
    # 本地原创稿带的是创作者自己的原声: 缺省不配, 只有该线显式写 true 才配
    default = (item.get("platform") or "") != "local"
    return bool(lines.get(item.get("line", ""), default))  # 搬运线缺省全开, 可按线关


def _speech_stats(srt_path: str, total_s: float) -> tuple[int, float]:
    """素材的有效口播量: (字符数, 口播时长占片长比)。音乐标记不算口播。"""
    chars, spoken = 0, 0.0
    for st, en, tx in _sub._parse_blocks(
            Path(srt_path).read_text(encoding="utf-8", errors="ignore")):
        tx = re.sub(r"\s+", "", _MUSIC_RE.sub("", tx))
        if not tx:
            continue
        chars += len(tx)
        spoken += max(0.0, _sub._ts_sec(en) - _sub._ts_sec(st))
    return chars, (spoken / total_s if total_s > 0 else 0.0)


def suitability(srt_path: str, total_s: float) -> tuple[bool, str]:
    """自动判断这条素材适不适合配音——不是配置开关, 是素材本身有没有可配的内容。
    dub_policy=on 时不调用(用户显式点名, 阈值让位)。"""
    if total_s < _MIN_DURATION:
        return False, f"片长{total_s:.0f}s太短"
    chars, cov = _speech_stats(srt_path, total_s)
    if chars < _MIN_SPEECH_CHARS:
        return False, f"口播内容过少({chars}字)"
    if cov < _MIN_COVERAGE:
        return False, f"口播覆盖率过低({cov:.0%})"
    return True, ""


def will_commentary_dub(item: dict, cfg: dict, srt: str, total_s: float) -> bool:
    """预测 commentary 模式会不会真配音——字幕烧录步据此推迟转写稿烧录
    (配音成功后改烧解说稿字幕, 音画字句一致); 判定输入必须与 maybe_dub 完全一致,
    两边任何漂移都会导致双重烧录或两头落空。"""
    if str(_dub_cfg(cfg).get("mode") or "subtitle").lower() != "commentary":
        return False
    if not enabled_for(item, cfg):
        return False
    if not srt or not Path(srt).exists() or total_s <= 0:
        return False
    if (item.get("dub_policy") or "") == "on":
        return True                                # 强制点名, 阈值让位
    ok, _ = suitability(srt, total_s)
    return ok


# ---------------- TTS 后端 ----------------

def _tts_backend(cfg: dict):
    """返回 synth(text, out_path)->bool 的函数; 不可用返回 None。"""
    dc = _dub_cfg(cfg)
    backend = str(dc.get("backend") or "edge").lower()
    voice = dc.get("voice") or _DEFAULT_VOICE.get(backend, "")
    speed = float(dc.get("speed") or 1.0)

    if backend == "edge":
        try:
            import edge_tts
        except ImportError:
            log.warning("dub: edge-tts 未安装(pip install edge-tts)")
            return None
        rate = f"{int((speed - 1) * 100):+d}%"
        # pitch 微调(Hz): 男声解说略升调更有精气神; 0=音色本色
        pitch_hz = int(dc.get("pitch") or 0)
        pitch = f"{pitch_hz:+d}Hz"

        def synth(text: str, out: str) -> bool:
            import asyncio
            words: list[dict] = []

            async def _go():
                buf = bytearray()
                # stream 边合成边吐 WordBoundary(offset/duration 单位 100ns,
                # 已在输出音频时间轴上, 含 rate 变速)——配音/字幕逐词对齐的原料
                async for chunk in edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).stream():
                    if chunk["type"] == "audio":
                        buf.extend(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        words.append({"t": round(chunk["offset"] / 1e7, 3),
                                      "dur": round(chunk["duration"] / 1e7, 3),
                                      "text": str(chunk["text"])})
                Path(out).write_bytes(bytes(buf))
            try:
                asyncio.run(_go())
                ok = Path(out).exists() and Path(out).stat().st_size > 0
                synth.last_words = words if ok else []
                return ok
            except Exception as e:
                log.info("edge-tts failed: %s", e)
                synth.last_words = []
                return False
        synth.last_words = []
        return synth

    if backend == "minimax":
        import httpx
        key = os.environ.get(dc.get("minimax_key_env", "MINIMAX_API_KEY"), "")
        if not key:
            log.warning("dub: %s 未设置", dc.get("minimax_key_env", "MINIMAX_API_KEY"))
            return None
        url = dc.get("minimax_url") or "https://api.minimaxi.com/v1/t2a_v2"

        def synth(text: str, out: str) -> bool:
            try:
                r = httpx.post(url, timeout=120,
                               headers={"Authorization": f"Bearer {key}"},
                               json={"model": dc.get("minimax_model") or "speech-2.8-turbo",
                                     "text": text[:9000], "stream": False,
                                     "language_boost": "Chinese",
                                     "output_format": "hex",
                                     "voice_setting": {"voice_id": voice,
                                                       "speed": speed, "vol": 1, "pitch": 0},
                                     "audio_setting": {"sample_rate": 32000, "bitrate": 128000,
                                                       "format": "wav", "channel": 1}})
                d = r.json()
                if (d.get("base_resp") or {}).get("status_code", 0) != 0:
                    log.info("minimax tts: %s", str(d.get("base_resp"))[:200])
                    return False
                hexs = ((d.get("data") or {}).get("audio") or "")
                Path(out).write_bytes(bytes.fromhex(hexs))
                return True
            except Exception as e:
                log.info("minimax tts failed: %s", e)
                return False
        return synth

    if backend == "doubao":
        import httpx
        appid = os.environ.get(dc.get("doubao_appid_env", "DOUBAO_TTS_APP_ID"), "")
        token = os.environ.get(dc.get("doubao_token_env", "DOUBAO_TTS_ACCESS_TOKEN"), "")
        if not appid or not token:
            log.warning("dub: DOUBAO_TTS_APP_ID/ACCESS_TOKEN 未设置")
            return None
        api = (dc.get("doubao_url") or
               "https://openspeech.bytedance.com/api/v1/tts").rstrip("/")

        def synth(text: str, out: str) -> bool:
            try:
                req = {"app": {"appid": appid, "token": token,
                               "cluster": dc.get("doubao_cluster") or "volcano_tts"},
                       "user": {"uid": "video-hub"},
                       "audio": {"voice_type": voice, "encoding": "mp3",
                                 "speed_ratio": speed},
                       "request": {"reqid": __import__("uuid").uuid4().hex,
                                   "text": text[:4900], "operation": "query"}}
                r = httpx.post(api, timeout=60,
                               headers={"Authorization": f"Bearer;{token}"},
                               json=req)
                d = r.json()
                audio = d.get("data")
                if r.status_code != 200 or not audio:
                    log.info("doubao tts: %s", str(d)[:200])
                    return False
                Path(out).write_bytes(__import__("base64").b64decode(audio))
                return True
            except Exception as e:
                log.info("doubao tts failed: %s", e)
                return False
        return synth

    if backend == "kokoro":
        try:
            from kokoro import KPipeline
        except ImportError:
            log.warning("dub: kokoro 未安装(pip install kokoro)")
            return None
        _pipe = {}

        def synth(text: str, out: str) -> bool:
            try:
                if "p" not in _pipe:
                    _pipe["p"] = KPipeline(lang_code="z")
                import soundfile as sf
                chunks = [a for _, _, a in _pipe["p"](text, voice=voice, speed=speed)]
                if not chunks:
                    return False
                sf.write(out, np.concatenate(chunks), 24000)
                return True
            except Exception as e:
                log.info("kokoro tts failed: %s", e)
                return False
        return synth

    log.warning("dub: 未知 backend %r", backend)
    return None


# ---------------- 音频装配 ----------------

def _decode_mono(path: str) -> np.ndarray:
    """任意音频 → 16k 单声道 float32。"""
    raw = subprocess.run(["ffmpeg", "-v", "quiet", "-i", path,
                          "-ac", "1", "-ar", str(_SR), "-f", "f32le", "-"],
                         capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def _fit(arr: np.ndarray, max_len: int, max_speed: float) -> np.ndarray:
    """放进 max_len 采样点: 超了线性重采样压缩(≤max_speed), 再超截断。"""
    if len(arr) <= max_len or max_len <= 0:
        return arr
    ratio = len(arr) / max_len
    if ratio <= max_speed:                      # 重采样压缩进缝
        idx = np.linspace(0, len(arr) - 1, max_len)
        return np.interp(idx, np.arange(len(arr)), arr).astype(np.float32)
    return arr[:max_len]                        # 压不动就截断


def _video_duration(video_path: str) -> float:
    return _sub._video_duration(video_path)


def _has_audio(video_path: str) -> bool:
    r = subprocess.run(["ffprobe", "-v", "quiet", "-select_streams", "a",
                        "-show_entries", "stream=index", "-of", "csv=p=0",
                        video_path], capture_output=True, text=True)
    return bool(r.stdout.strip())


def _synth_all(segs: list[dict], synth, workdir: Path, item_id: int) -> list[dict]:
    """逐段 TTS。segs: [{t, dur_cap, text}] → 补 audio(np.ndarray)。"""
    from . import progress
    out = []
    for i, s in enumerate(segs):
        clip = str(workdir / f"tts_{i:04d}.mp3")
        if synth(s["text"], clip):
            a = _decode_mono(clip)
            if len(a):
                s["audio"] = a
                s["words"] = list(getattr(synth, "last_words", None) or [])
                out.append(s)
        if item_id:
            progress.set_stage(item_id, "配音中", (i + 1) / len(segs) * 0.7,
                               f"TTS {i + 1}/{len(segs)}")
    return out


def _build_narration(segs: list[dict], total_s: float, cfg: dict) -> np.ndarray:
    """配音轨: 段间起点约束, 段长硬边界=下一段起点(或片尾)。"""
    max_speed = float(_dub_cfg(cfg).get("max_speed") or 1.6)
    n = int(total_s * _SR) + _SR
    track = np.zeros(n, dtype=np.float32)
    for i, s in enumerate(segs):
        start = max(0, int(s["t"] * _SR))
        if start >= n:
            continue
        hard_end = int((segs[i + 1]["t"] if i + 1 < len(segs) else total_s) * _SR)
        hard_end = min(n, max(hard_end, start + _SR))      # 至少留 1s
        slot = _fit(s["audio"], hard_end - start, max_speed)
        end = start + len(slot)
        track[start:end] += slot                           # 重叠相加兜底
        # 逐词对齐用的实际放置参数。只有线性重采样才算时间缩放;
        # 截断是原速播放被切断, 词偏移不缩放(越界词由槽边界钳掉)
        s["placed_at"] = round(start / _SR, 3)
        max_len = hard_end - start
        compressed = (0 < max_len < len(s["audio"])
                      and len(s["audio"]) / max_len <= max_speed)
        s["time_ratio"] = round(len(slot) / len(s["audio"]), 4) if compressed else 1.0
    return np.clip(track, -1, 1)


def _mix(video_path: str, narration: np.ndarray, out_path: str, bg_vol: float) -> bool:
    """原声压 bg_vol + 配音轨 amix, 视频 -c:v copy。"""
    raw = str(Path(video_path).with_name("narr.pcm"))
    Path(raw).write_bytes(narration.astype("<f4").tobytes())
    try:
        if _has_audio(video_path):
            # normalize=0: amix 默认按输入数均分音量, 会把配音压掉一半
            fc = (f"[0:a]volume={bg_vol}[a0];"
                  f"[1:a]anull[a1];[a0][a1]amix=inputs=2:duration=first:"
                  f"dropout_transition=0:normalize=0[aout]")
        else:
            fc = "[1:a]anull[aout]"
        try:
            _st = Path(out_path).stat()
            out_before = (_st.st_size, _st.st_mtime_ns)
        except OSError:
            out_before = None
        try:
            r = subprocess.run(
                ["ffmpeg", "-y", "-i", video_path,
                 "-f", "f32le", "-ar", str(_SR), "-ac", "1", "-i", raw,
                 "-filter_complex", fc, "-map", "0:v", "-map", "[aout]",
                 "-c:v", "copy", "-c:a", "aac", out_path],
                capture_output=True, text=True)
        except BaseException:
            try:
                _st = Path(out_path).stat()
                out_after = (_st.st_size, _st.st_mtime_ns)
            except OSError:
                out_after = None
            # Popen 前失败不碰没被动过的旧文件; 一旦 ffmpeg 改写过, 半截 video_dub
            # 会被重跑守卫误认为"已配音", 必须回收。
            if out_before is None or (out_after is not None and out_after != out_before):
                Path(out_path).unlink(missing_ok=True)
            raise
        if (r.returncode != 0 or not Path(out_path).exists()
                or Path(out_path).stat().st_size == 0):
            log.warning("dub mix failed: %s", (r.stderr or "")[-300:])
            try:
                _st = Path(out_path).stat()
                out_after = (_st.st_size, _st.st_mtime_ns)
            except OSError:
                out_after = None
            # 失败半截 video_dub 不可投也不可续; 但 ffmpeg 打开输出前就失败时,
            # 不动仍保持原样的旧文件。
            if out_before is None or (out_after is not None and out_after != out_before):
                Path(out_path).unlink(missing_ok=True)
            return False
        return True
    finally:
        Path(raw).unlink(missing_ok=True)


# ---------------- commentary 解说稿 ----------------

_COMM_SCHEMA = {"type": "object",
                "properties": {"segments": {"type": "array",
                               "items": {"type": "object",
                                         "properties": {"t": {"type": "number"},
                                                        "text": {"type": "string"}},
                                         "required": ["t", "text"]}}},
                "required": ["segments"]}

_COMM_SYSTEM = (
    "你是爆款短视频解说撰稿。根据给定的原片字幕(带秒级时间戳)写中文解说词, "
    "写出来是要给TTS朗读的, 节奏和情绪比文采重要。要求:\n"
    "1. 纯口语, 像跟朋友讲新鲜事, 短句为主, 多用句号/问号/感叹号切出停顿和语气起伏;\n"
    "2. 有情绪: 惊叹/悬念/反转处用感叹句或反问(你猜怎么着/这也太狠了/好家伙), 别全程平铺直叙;\n"
    "3. 开头第一段必须是钩子(冲突/悬念/反差), 把人留住;\n"
    "4. 第三人称旁观叙述, 不照抄原句, 每段≤40字;\n"
    "5. 专有名词优先按给定术语表; 没把握的人名/队名不要硬译或编造, 用『这名选手/这支队伍』等中性称呼; 武器/技能/战术术语绝不能当成人名;\n"
    "6. 段落落在与内容对应的时间点上, 覆盖全片; 段数=片长(秒)/15 取整, 最少3段最多40段。\n"
    "输出JSON: {\"segments\":[{\"t\":起点秒数,\"text\":\"解说句\"}]}。")


def _commentary_segs(item: dict, srt_path: str, total_s: float, cfg: dict) -> list[dict]:
    cues = _sub._parse_blocks(Path(srt_path).read_text(encoding="utf-8", errors="ignore"))
    if not cues:
        return []
    plain = "\n".join(f"[{_sub._ts_sec(s):.0f}s] {t}" for s, _, t in cues)
    glossary = ((cfg.get("llm") or {}).get("line_glossaries") or {}).get(item.get("line", ""), "")
    # 解说稿输出长(最多40段): 慢后端(本地CLI)上要几分钟, 给足 300s 上限
    data = llm.gen_json(cfg, _COMM_SYSTEM,
                        f"片长{int(total_s)}秒, 内容线={item.get('line', '')}, 标题《{item.get('title') or item.get('orig_title')}》\n"
                        f"术语/译名表: {str(glossary)[:1000]}\n"
                        f"字幕:\n{plain[:12000]}", schema=_COMM_SCHEMA, timeout=300)
    segs = []
    for s in ((data or {}).get("segments") or []):
        try:
            t, tx = float(s["t"]), str(s["text"]).strip()
        except (TypeError, ValueError):
            continue
        if tx and 0 <= t < total_s:
            segs.append({"t": t, "text": tx})
    segs.sort(key=lambda x: x["t"])
    return segs


def _subtitle_segs(srt_path: str, total_s: float) -> list[dict]:
    return [{"t": _sub._ts_sec(st), "text": tx}
            for st, _, tx in
            _sub._parse_blocks(Path(srt_path).read_text(encoding="utf-8", errors="ignore"))
            if _sub._ts_sec(st) < total_s]


# ---------------- 入口 ----------------

def _maybe_dub_impl(item: dict, cfg: dict) -> dict:
    """条件满足就给当前发布文件配音轨。返回 {} 或 {file_path}。"""
    if not enabled_for(item, cfg):
        return {}
    video = item.get("file_path") or ""
    if not video or not Path(video).exists():
        return {}
    if Path(video).stem == "video_dub":
        return {}                       # 已配过, 防重跑把配音再叠一层
    mode = str(_dub_cfg(cfg).get("mode") or "subtitle").lower()
    zh = str(Path(video).with_name("video.zh.srt"))
    orig = str(Path(video).with_name("video.orig.srt"))
    if mode == "commentary":            # 解说稿只当素材读, 原文字幕也能用
        srt = next((p for p in (zh, orig, item.get("subtitle_path") or "")
                    if p and Path(p).exists()), "")
    else:
        # subtitle 模式只认译出来的 video.zh.srt: 它存在=原片是外语。
        # 原片本就是中文(无译稿)再配一遍是中文叠中文; 外语原文拿中文音色念更不行
        srt = zh if Path(zh).exists() else ""
    if not srt:
        log.info("dub: #%s 无可用字幕稿(mode=%s), 跳过", item.get("id"), mode)
        return {}
    synth = _tts_backend(cfg)
    if not synth:
        return {}
    total = _video_duration(video)
    if total <= 0:
        return {}
    if (item.get("dub_policy") or "") != "on":      # 未点名强制的才走自动适配性
        ok, why = suitability(srt, total)
        if not ok:
            log.info("dub: #%s 不适合配音(%s), 跳过", item.get("id"), why)
            return {}
    if mode == "commentary":
        segs = _commentary_segs(item, srt, total, cfg)
    else:
        segs = _subtitle_segs(srt, total)
    if not segs:
        log.info("dub: #%s 无配音段落", item.get("id"))
        return {}
    iid = item.get("id") or 0
    workdir = Path(video).parent / ".dubwork"
    workdir.mkdir(exist_ok=True)
    try:
        from . import progress
        progress.set_stage(iid, "配音中", 0, f"{len(segs)}段")
        got = _synth_all(segs, synth, workdir, iid)
        if not got:
            log.warning("dub: #%s TTS 全部失败", iid)
            return {}
        narr = _build_narration(got, total, cfg)
        bgv = _dub_cfg(cfg).get("bg_volume")
        bg = 0.10 if bgv in (None, "") else float(bgv)     # 0 是合法值(全静)
        bg = 0.0 if mode == "commentary" and _dub_cfg(cfg).get("mute_orig") else bg
        out = str(Path(video).with_name("video_dub.mp4"))
        if not _mix(video, narr, out, bg):
            return {}
        # 只烧进"未烧过转写稿"的片: 输入还是 video 说明字幕步推迟了烧录(正常新链);
        # 输入已是 video_sub(上轮烧过转写稿后重跑)再烧解说稿会把两层字幕焊进画面
        if (mode == "commentary" and cfg.get("subtitles", {}).get("burn", True)
                and Path(video).stem == "video"):
            _burn_commentary_subs(out, got, total, cfg, iid)
        log.info("dub: #%s 配音完成 %d/%d段 → %s", iid, len(got), len(segs), out)
        return {"file_path": out, "_dub_old": video}
    finally:
        import shutil
        shutil.rmtree(workdir, ignore_errors=True)


_PUNCT = tuple("，。！？；,.!?;")  # 顿号不断: 并列词内断句会碎


def _phrase_cues(seg: dict, next_t: float, total_s: float) -> list[dict]:
    """单段 → 短语级 cue: edge-tts WordBoundary 词时间戳经压缩比缩放+放置点平移到
    视频时间轴, 标点断句/超 16 字强断。无 words(非 edge 后端)返回 [] 走槽位兜底。"""
    words = seg.get("words") or []
    if not words:
        return []
    placed = float(seg.get("placed_at") if seg.get("placed_at") is not None else seg["t"])
    ratio = float(seg.get("time_ratio") or 1.0)
    slot_end = min(next_t, total_s)
    groups, cur, first = [], [], None
    for w in words:
        if first is None:
            first = w
        cur.append(w)
        txt = "".join(x["text"] for x in cur)
        if txt.rstrip().endswith(_PUNCT) or len(txt) >= 16:
            groups.append((first, cur[-1], txt)); cur, first = [], None
    if cur:
        groups.append((first, cur[-1], "".join(x["text"] for x in cur)))
    out = []
    for f, last, txt in groups:
        st = max(seg["t"], min(placed + f["t"] * ratio, slot_end))
        en = max(st + 0.3, min(placed + (last["t"] + last["dur"]) * ratio, slot_end))
        out.append({"start": round(st, 3), "end": round(en, 3), "text": txt})
    return out


def _commentary_srt(segs: list[dict], total_s: float) -> str:
    """配音段落 → srt 文本。有 WordBoundary 的段(edge 后端)出短语级逐词对齐 cue;
    没有的段退回槽位 cue(本段起点→下一段起点)。"""
    lines, n = [], 0
    for i, sgm in enumerate(segs):
        nxt = segs[i + 1]["t"] if i + 1 < len(segs) else total_s
        cues = _phrase_cues(sgm, nxt, total_s)
        if not cues:
            end = max(sgm["t"] + 0.5, nxt - 0.15)    # 段间微缝, 防叠字
            cues = [{"start": sgm["t"], "end": end, "text": sgm["text"]}]
        for c in cues:
            n += 1
            lines.append(f"{n}\n{_sub._ts(c['start'])} --> {_sub._ts(c['end'])}\n{c['text']}\n")
    return "\n".join(lines)


def _burn_commentary_subs(dub_video: str, segs: list[dict], total_s: float,
                          cfg: dict, iid: int) -> None:
    """commentary 模式: 转写稿字幕没烧(字幕步推迟了), 这里把解说稿字幕烧进配音成片。
    失败只降级为"有配音无字幕", 不回流重烧转写稿——音画字句错位比没字幕更糟。"""
    try:
        srt_path = str(Path(dub_video).with_name("video.comm.srt"))
        Path(srt_path).write_text(_commentary_srt(segs, total_s), encoding="utf-8")
        tmp_name = "video_dub_burn.mp4"
        burned = _sub.burn_subtitle(dub_video, srt_path, cfg, iid, out_name=tmp_name)
        if burned and Path(burned).exists():
            os.replace(burned, dub_video)            # 原子替换, 保持 video_dub 命名(两个守卫都认它)
            log.info("dub: #%s 解说稿字幕已烧录入成片", iid)
        else:
            log.warning("dub: #%s 解说稿字幕烧录失败, 成片仅配音无字幕", iid)
    except Exception as e:                           # 配音主体已成功, 烧字幕是增强
        log.warning("dub: #%s 解说稿字幕烧录异常(仅降级无字幕): %s", iid, e)


def _fallback_transcript_burn(item: dict, cfg: dict) -> dict:
    """配音没成/跳过, 但字幕步为配音推迟了烧录: 把转写稿字幕补烧回去,
    别落得既无配音也无字幕。自校验: 只在片源未烧(stem=video)且有中字时动手。"""
    video = item.get("file_path") or ""
    sp = item.get("subtitle_path") or ""
    if (not video or not Path(video).exists() or Path(video).stem != "video"
            or not sp or not Path(sp).exists()
            or not cfg.get("subtitles", {}).get("burn", True)):
        return {}
    try:
        burned = _sub.burn_subtitle(video, sp, cfg, item.get("id") or 0)
        if burned and Path(burned).exists():
            log.info("dub: #%s 配音未成, 已补烧转写稿字幕", item.get("id"))
            try:
                Path(video).unlink()                 # 与字幕步一致: 烧完原件删除省一倍空间
            except OSError:
                pass
            return {"file_path": burned}
    except Exception as e:
        log.warning("dub: #%s 回落烧录失败: %s", item.get("id"), e)
    return {}


def maybe_dub(item: dict, cfg: dict) -> dict:
    """配音入口: 核心逻辑 + 未成时回落补烧转写稿字幕(字幕步推迟烧录的对称补偿)。"""
    out = _maybe_dub_impl(item, cfg)
    if out.get("file_path"):
        return out
    fb = _fallback_transcript_burn(item, cfg)
    return fb or out
