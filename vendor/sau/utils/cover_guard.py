"""[video-hub patch] 封面设置守卫: 重试 + 机读结果标记 + 严格模式。

各平台 set_thumbnail 原先失败只记 warning 继续发布——稿件带着平台首帧发出去,
事后无从得知。这里统一成:
  1. attempt() 必须明确返回 True(弹窗开了/文件传了/确认点了/弹窗关了)才算设上;
  2. 没设上先 Esc 收掉残留弹窗再重试, 共 SAU_COVER_RETRIES 次(默认 3);
  3. 结论打一行 `[SAU_COVER] ok|failed ...` 到 stdout, 调用方(multipub)解析记账;
  4. SAU_COVER_STRICT=1 时仍失败直接抛错——在点「发布」之前中止, 稿件不会
     带错封面发出, 整条腿可重投。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

MARK = "[SAU_COVER]"


class CoverNotSetError(RuntimeError):
    pass


def _retries() -> int:
    try:
        return max(1, int(os.environ.get("SAU_COVER_RETRIES", "3")))
    except ValueError:
        return 3


def _strict() -> bool:
    return os.environ.get("SAU_COVER_STRICT", "").lower() in ("1", "true", "yes", "on")


def _settle_s() -> float:
    """封面确认后到点「发布」之间的落账等待(s)。
    弹窗关闭只代表 UI 受理, 平台后端裁剪/转码封面图还要几秒——太快点发布
    可能赶在封面落账前, 发出无封面稿。SAU_COVER_SETTLE_S 可调, 默认 3s。"""
    try:
        return max(0.0, float(os.environ.get("SAU_COVER_SETTLE_S", "3")))
    except ValueError:
        return 3.0


async def evidence(page, name: str) -> str:
    """整页视口截图落 SAU_DEBUG_DIR(缺省 vendor/sau/logs), 返回路径; 失败返回""。"""
    try:
        dbg_dir = Path(os.environ.get(
            "SAU_DEBUG_DIR", Path(__file__).resolve().parent.parent / "logs"))
        dbg_dir.mkdir(parents=True, exist_ok=True)
        path = dbg_dir / f"{name}_{int(time.time())}.png"
        await page.screenshot(path=str(path))
        return str(path)
    except Exception:
        return ""


def file_luminance(path: str) -> float | None:
    """本地图片平均亮度(0-255, 32x32 缩样均值); 读不了返回 None。"""
    try:
        from io import BytesIO  # noqa: F401  (PIL 只依赖 BytesIO 路径, 留作显式标记)
        from PIL import Image
        with Image.open(path) as im:
            im = im.convert("L").resize((32, 32))
            return sum(im.getdata()) / 1024.0
    except Exception:
        return None


async def remote_luminance(page, src: str | None) -> float | None:
    """带会话上下文下载远程图片算平均亮度; src 非 http 或取不到返回 None。"""
    if not src or not src.startswith("http"):
        return None
    try:
        resp = await page.context.request.get(src, timeout=15000)
        if not resp.ok:
            return None
        from io import BytesIO
        from PIL import Image
        im = Image.open(BytesIO(await resp.body())).convert("L").resize((32, 32))
        return sum(im.getdata()) / 1024.0
    except Exception:
        return None


async def ensure_cover(page, attempt, logger, platform: str) -> bool:
    """跑 attempt()(返回 True=确认设上; False/抛错=没设上)直到成功或用完次数。"""
    total, reason = _retries(), ""
    for i in range(1, total + 1):
        ok = False
        try:
            ok = bool(await attempt())
            if not ok:
                reason = "未确认生效"
        except Exception as exc:
            reason = (str(exc).strip().splitlines() or [type(exc).__name__])[0][:160]
        if ok:
            settle = _settle_s()
            if settle > 0:
                logger.info(f"🖼️ 封面已受理, 等 {settle:g}s 落账再发布")
                await page.wait_for_timeout(int(settle * 1000))
            shot = await evidence(page, f"{platform}_cover_ok")
            print(f"{MARK} ok platform={platform} attempt={i} shot={shot}", flush=True)
            return True
        logger.warning(f"🖼️ 封面第{i}/{total}次没设上: {reason}")
        if i < total:
            try:
                await page.keyboard.press("Escape")
                await page.wait_for_timeout(1000)
            except Exception:
                pass
    shot = await evidence(page, f"{platform}_cover_failed")
    print(f"{MARK} failed platform={platform} reason={reason} shot={shot}", flush=True)
    if _strict():
        raise CoverNotSetError(f"封面设置失败, 已在发布前中止(稿件未发出, 可重投): {reason}")
    return False
