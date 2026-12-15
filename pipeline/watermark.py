"""水印抹除: 按订阅源配置的矩形区域跑 ffmpeg delogo 边缘插值。

sources.yaml 里给需要去水印的源配 watermark, 两种形态:
  watermark: auto                       # 四角自动检测(搜索源水印位置不固定时)
  watermark:                            # 显式矩形列表
  - {corner: tl|tr|bl|br, w, h, margin} #   四角预设, margin 距边距 px
  - {corner: tl, wpct: 0.12, hpct: 0.08}#   或按视频宽高比例
  - {x, y, w, h}                        #   或绝对坐标
多水印配多段, 串成一条 delogo 链一次重编码完成。
delogo 插值要用矩形周边像素, 区域贴边会失败——统一内缩 2px。
注意: delogo 必然重编码(H.264/crf20), 抹除区会留插值糊痕; 检测失败宁可不抹。
"""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

log = logging.getLogger("pipeline")

_EDGE = 2  # delogo 插值需周边像素, 矩形各边至少留 2px


def _probe_size(video_path: str) -> tuple[int, int] | None:
    r = subprocess.run(
        ["ffprobe", "-v", "quiet", "-show_entries", "stream=width,height",
         "-of", "csv=p=0", video_path], capture_output=True, text=True)
    try:
        w, h = (r.stdout or "").strip().splitlines()[0].split(",")[:2]
        return int(w), int(h)
    except Exception:
        return None


def _probe_duration(video_path: str) -> float | None:
    r = subprocess.run(
        ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
         "-of", "csv=p=0", video_path], capture_output=True, text=True)
    try:
        return float((r.stdout or "").strip())
    except Exception:
        return None


def _sample_frames(video_path: str, n: int, sw: int = 480, sh: int = 270) -> list:
    """均匀抽 n 帧缩到 sw×sh 灰度 np 数组。"""
    import numpy as np
    from io import BytesIO
    from PIL import Image
    dur = _probe_duration(video_path) or 0
    ts = [dur * (i + .5) / n for i in range(n)] if dur else list(range(1, n + 1))
    frames = []
    for t in ts:
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.1f}",
             "-i", video_path, "-frames:v", "1", "-vf", f"scale={sw}:{sh}",
             "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
        if r.returncode == 0 and r.stdout:
            try:
                frames.append(np.asarray(
                    Image.open(BytesIO(r.stdout)).convert("L"), dtype=np.uint8))
            except Exception:
                pass
    return frames


def detect_marks(video_path: str, n: int = 10) -> list[dict]:
    """四角水印自动检测: 水印是半透明叠加——镜头在切, 它的边缘不动。
    抽 n 帧, 多帧边缘逻辑与累积出静态边缘, 在四角检测区取持久边缘包围盒。
    返回绝对像素矩形(可能为空)。误判防线: 画面边缘带剔除; 角区密度须显著
    高于全帧密度(静止镜头全帧都持久, 不算富集); 标记尺寸不能铺满整个检测区。"""
    size = _probe_size(video_path)
    frames = _sample_frames(video_path, n)
    if not size or len(frames) < 5:
        return []
    import numpy as np
    a = np.stack(frames).astype(np.int16)
    ex = np.abs(np.diff(a, axis=2)) > 24
    ey = np.abs(np.diff(a, axis=1)) > 24
    ex = np.pad(ex, ((0, 0), (0, 0), (0, 1)))
    ey = np.pad(ey, ((0, 0), (0, 1), (0, 0)))
    persist = (ex | ey).sum(axis=0) >= max(4, int(len(frames) * 0.85))
    persist[:3, :] = persist[-3:, :] = persist[:, :3] = persist[:, -3:] = False
    # 像素值时间方差: 半透明水印下场景在动(std>0); 静止画面边缘位置不动
    # 且值也冻死(std≈0)——用来区分"水印"和"静止场景", 防静态镜头误报。
    stdmap = a.std(axis=0)
    H, W = persist.shape
    zw, zh = int(W * .32), int(H * .16)
    # 静止画面全帧持久边都多——角区密度须是全帧密度的 3 倍才算"富集"(水印特有)
    global_density = persist[4:-4, 4:-4].sum() / max(1, (H - 8) * (W - 8))
    out = []
    sx, sy = size[0] / W, size[1] / H
    for ys, xs, y2, x2 in (
            (0, 0, zh, zw), (0, W - zw, zh, W),
            (H - zh, 0, H, zw), (H - zh, W - zw, H, W)):
        zone = persist[ys:y2, xs:x2]
        cnt = int(zone.sum())
        if cnt < 30:
            continue
        ys_, xs_ = np.where(zone)
        x1, x2_ = xs_.min(), xs_.max() + 1
        y1, y2_ = ys_.min(), ys_.max() + 1
        bw, bh = x2_ - x1, y2_ - y1
        if bw > zw * 0.9 or bh > zh * 0.9:
            continue                              # 铺满检测区=场景持久边, 不是标
        # 两条合格线: 密度富集(大标) | 小而紧的簇(细字标边少但抱团)
        enriched = cnt >= global_density * 3 * zw * zh
        compact = cnt / max(1, bw * bh) >= 0.10 and bw * bh <= zw * zh * 0.5
        if not (enriched or compact):
            continue
        if float(stdmap[ys:y2, xs:x2][zone].mean()) < 3.0:
            continue                              # 边缘不动且像素值也冻死=静止场景
        pad = 4
        out.append({
            "x": int((xs + x1 - pad) * sx),
            "y": int((ys + y1 - pad) * sy),
            "w": int((x2_ - x1 + 2 * pad) * sx),
            "h": int((y2_ - y1 + 2 * pad) * sy)})
    return out


def resolve_regions(specs: list[dict], w: int, h: int) -> list[dict]:
    """配置矩形 → 绝对像素矩形 [{x,y,w,h}]。越界/过小自动收边, 无法解析的跳过。"""
    out = []
    for s in specs or []:
        try:
            rw = s.get("w") or (float(s["wpct"]) * w if s.get("wpct") else 0)
            rh = s.get("h") or (float(s["hpct"]) * h if s.get("hpct") else 0)
            rw, rh = int(rw), int(rh)
            if rw < 8 or rh < 8:
                continue
            rw, rh = min(rw, w - 2 * _EDGE), min(rh, h - 2 * _EDGE)
            m = max(_EDGE, int(s.get("margin", _EDGE)))
            if "x" in s and "y" in s:
                x, y = int(s["x"]), int(s["y"])
            else:
                corner = str(s.get("corner", "tl")).lower()
                x = m if corner.endswith("l") else w - rw - m
                y = m if corner.startswith("t") else h - rh - m
            # 收边: 保证矩形完整落在画面内且不贴边
            x = min(max(_EDGE, x), w - rw - _EDGE)
            y = min(max(_EDGE, y), h - rh - _EDGE)
            out.append({"x": x, "y": y, "w": rw, "h": rh})
        except (TypeError, ValueError, KeyError):
            continue
    return out


def _delogo_filter(regions: list[dict]) -> str:
    return ",".join(
        f"delogo=x={r['x']}:y={r['y']}:w={r['w']}:h={r['h']}" for r in regions)


def delogo_video(video_path: str, spec) -> str | None:
    """抹水印: 重编码后 os.replace 落回原路径, 返回 video_path; 无有效区域/失败
    返回 None(不改动原文件)。spec: 矩形列表(显式配置) | 'auto'(四角自动检测)。"""
    size = _probe_size(video_path)
    if not size:
        log.warning("watermark: probe size failed %s", video_path)
        return None
    if spec == "auto":
        detected = detect_marks(video_path)
        log.info("watermark: auto-detect %s -> %s", video_path, detected)
        regions = resolve_regions(detected, *size)
    else:
        regions = resolve_regions(spec if isinstance(spec, list) else [], *size)
    if not regions:
        return None
    dst = str(Path(video_path).with_name("video_clean.mp4"))
    try:
        _st = Path(dst).stat()
        out_before = (_st.st_size, _st.st_mtime_ns)
    except OSError:
        out_before = None
    try:
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", video_path,
             "-vf", _delogo_filter(regions),
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
             "-c:a", "copy", dst],
            capture_output=True, text=True)
    except BaseException:
        try:
            _st = Path(dst).stat()
            out_after = (_st.st_size, _st.st_mtime_ns)
        except OSError:
            out_after = None
        # 与烧录/配音同一约定: ffmpeg 没动过的旧文件保留, 被改写过的半截净片回收。
        if out_before is None or (out_after is not None and out_after != out_before):
            Path(dst).unlink(missing_ok=True)
        raise
    if r.returncode != 0 or not Path(dst).exists() or Path(dst).stat().st_size == 0:
        log.warning("watermark: delogo failed: %s", (r.stderr or "")[:200])
        try:
            _st = Path(dst).stat()
            out_after = (_st.st_size, _st.st_mtime_ns)
        except OSError:
            out_after = None
        # 失败净片半成品无续跑价值; ffmpeg 打开输出前失败时不动未改写的旧文件。
        if out_before is None or (out_after is not None and out_after != out_before):
            Path(dst).unlink(missing_ok=True)
        return None
    log.info("watermark: %s -> %s (%d regions)", video_path, dst, len(regions))
    os.replace(dst, video_path)     # 落回 video.mp4, 下游(封面/字幕)直接吃干净版
    return video_path
