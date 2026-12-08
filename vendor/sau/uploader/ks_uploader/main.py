# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import inspect
import os
import re
from datetime import datetime
from pathlib import Path

from patchright.async_api import Page
from patchright.async_api import Playwright
from patchright.async_api import async_playwright

from conf import DEBUG_MODE, LOCAL_CHROME_HEADLESS, LOCAL_CHROME_PATH
from uploader.base_video import BaseVideoUploader
from utils.base_social_media import set_init_script
from utils.files_times import get_absolute_path
from utils.login_qrcode import build_login_qrcode_path
from utils.login_qrcode import decode_qrcode_from_path
from utils.login_qrcode import print_terminal_qrcode
from utils.login_qrcode import remove_qrcode_file
from utils.login_qrcode import save_data_url_image
from utils.log import kuaishou_logger

KUAISHOU_UPLOAD_URL = "https://cp.kuaishou.com/article/publish/video"
KUAISHOU_MANAGE_URL = "https://cp.kuaishou.com/article/manage/video?status=2&from=publish"
KUAISHOU_LOGIN_URL = "https://passport.kuaishou.com/pc/account/login/?sid=kuaishou.web.cp.api&callback=https%3A%2F%2Fcp.kuaishou.com%2Frest%2Finfra%2Fsts%3FfollowUrl%3Dhttps%253A%252F%252Fcp.kuaishou.com%252Farticle%252Fpublish%252Fvideo%26setRootDomain%3Dtrue"
KUAISHOU_UPLOAD_URL_PATTERN = "**/article/publish/video**"
KUAISHOU_MANAGE_URL_PATTERN = "**/article/manage/video?status=2&from=publish**"
KUAISHOU_COOKIE_INVALID_SELECTOR = "div.names div.container div.name:text('机构服务')"
KUAISHOU_PUBLISH_STRATEGY_IMMEDIATE = "immediate"
KUAISHOU_PUBLISH_STRATEGY_SCHEDULED = "scheduled"
KUAISHOU_UPLOAD_TIMEOUT_SECONDS = int(os.getenv("SAU_KS_UPLOAD_TIMEOUT_S", "3600"))  # 原480对大文件不够; multipub 按文件大小注入
# 大文件点「发布」后服务端受理/转码慢, 5s 等跳转会把已提交稿件误成败并诱发重复点击。
KUAISHOU_PUBLISH_WAIT_TIMEOUT_S = int(os.getenv("SAU_KS_PUBLISH_WAIT_TIMEOUT_S", "60"))
KUAISHOU_PUBLISH_ATTEMPTS = 3
# [video-hub patch] 上传限额配置竞态防护: 等真实配置生效的预算 & 拒收后重选次数
KUAISHOU_CONFIG_WAIT_S = int(os.getenv("SAU_KS_CONFIG_WAIT_S", "20"))
KUAISHOU_RESELECT_RETRIES = int(os.getenv("SAU_KS_RESELECT_RETRIES", "2"))
_KS_REJECT_KEYS = ("超过最大限制", "重新选择视频文件")


def _msg(emoji: str, text: str) -> str:
    return f"{emoji} {text}"


async def _dump_page_debug(page, tag: str) -> str:
    """出错时保存整页截图 + 当前 HTML，返回保存目录，便于对照新 DOM 修选择器。"""
    import time
    base = Path("ks_debug")
    base.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    try:
        await page.screenshot(path=str(base / f"{tag}_{ts}.png"), full_page=True)
    except Exception:
        pass
    try:
        (base / f"{tag}_{ts}.html").write_text(await page.content(), encoding="utf-8")
    except Exception:
        pass
    return str(base.resolve())


async def _wait_upload_config_ready(page: Page, timeout_s: float = KUAISHOU_CONFIG_WAIT_S) -> None:
    """[video-hub patch] 等快手上传限额配置生效再选文件。

    实测(2026-12-08, #7622 事故): 发布页内置兜底限额 15分钟/4GB, 账号真实限额
    (该号 1小时/12GB) 靠 /video/pc/upload/config 异步返回后覆盖。配置没到就选文件,
    页面按兜底校验——15分钟以上的片直接弹「选择视频时长超过最大限制, 请重新选择
    视频文件」被拒收, 编辑表单永不渲染, 外层空转十分钟还报错原因(上传通道可能未就绪)。
    规则区「支持时长X以内」文案是配置落地的可见信号: 出现非兜底时长才算就绪。
    超时放行不阻断(真实限额恰为15分钟的账号兜底即真值), 漏网竞态由
    _wait_desc_form 的拒收重选兜底。
    """
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        try:
            txt = await page.evaluate("() => (document.body.innerText || '')")
            m = re.search(r"支持时长\s*([^，,]{1,12}?)\s*以内", txt or "")
            if m and m.group(1) != "15分钟":
                kuaishou_logger.info(_msg("🧭", f"快手上传限额已生效: {m.group(1)}"))
                return
        except Exception:
            pass
        await asyncio.sleep(1)
    kuaishou_logger.warning(_msg(
        "😵", "快手上传限额配置迟迟未生效, 按现状继续(超长稿件可能被按兜底15分钟误拒)"))


async def _ks_visible_reject_text(page) -> str:
    """[video-hub patch] 抓快手客户端拒收 toast 原文(只活~3s), 抓不到返回空串。"""
    try:
        txt = await page.evaluate("() => (document.body.innerText || '')")
    except Exception:
        return ""
    for line in (txt or "").splitlines():
        t = line.strip()
        if t and len(t) < 130 and any(k in t for k in _KS_REJECT_KEYS):
            return t
    return ""


async def _wait_desc_form(page: Page, timeout_s: float = 600, reselect=None) -> None:
    """等快手编辑表单渲染出来再动手。

    实测(2026-12): 文件选择后表单渲染是异步的, 大文件/慢网络/风控叠加时可拖到
    几十秒甚至更久; 纯 dropzone 状态没有任何 contenteditable。旧流程设完文件
    ~4s 就开始找描述区, 4策略x8s≈36s 窗口内表单没出来就直接判死——偶发翻车。
    这里按上传同级预算等表单出现, 命中风控弹窗照旧等扫码。

    [video-hub patch] 客户端拒收快速失败+自愈: 文件被按兜底限额误拒时
    (「选择视频时长超过最大限制」toast 只活~3s), 不再空转十分钟等死——
    命中先等几秒让限额配置落地, 经 reselect 回调重新选文件(此刻校验按真实
    限额走, 大概率放行); 重选次数用尽仍被拒则带 toast 原文抛出真实原因。
    """
    deadline = asyncio.get_running_loop().time() + timeout_s
    editor = page.locator("div[contenteditable='true']").first
    warned = False
    reject_seen = ""
    reselect_left = KUAISHOU_RESELECT_RETRIES if reselect else 0
    while asyncio.get_running_loop().time() < deadline:
        try:
            if await editor.count() and await editor.is_visible():
                return
        except Exception:
            pass
        try:
            if await page.locator("text=扫码验证").first.is_visible():
                await _wait_verify_modal_gone(page)
                continue
        except Exception:
            pass
        rejected = await _ks_visible_reject_text(page)
        if rejected:
            reject_seen = rejected
            if reselect_left > 0:
                reselect_left -= 1
                kuaishou_logger.warning(_msg(
                    "😵", f"快手拒收文件({rejected}), 等限额配置生效后重选文件(剩{reselect_left}次)"))
                await asyncio.sleep(4)
                try:
                    await reselect()
                except Exception as exc:  # noqa: BLE001
                    kuaishou_logger.warning(_msg("😵", f"重新选择文件失败: {str(exc)[:100]}"))
                continue
            raise RuntimeError(f"快手客户端拒收视频文件: {rejected}")
        if not warned:
            kuaishou_logger.info(_msg("⏳", "编辑表单还没渲染出来, 小人等着"))
            warned = True
        await asyncio.sleep(2)
    hint = f"——页面曾提示: {reject_seen}" if reject_seen else ""
    raise TimeoutError(f"等待快手编辑表单渲染超时(文件可能未被平台受理){hint}")


async def _focus_desc_editor(page) -> None:
    """定位并聚焦快手发布页的『描述』编辑区。

    快手创作者中心 DOM 时有改版，旧的
        get_by_text("描述").locator("xpath=following-sibling::div")
    一旦结构变化就会干等 30s 超时。这里按多种策略依次尝试（都锚定在「描述」
    标签附近，避免误点到标题框），每种短超时快速失败；全部失败则保存截图/HTML
    供排查后抛出明确错误，而不是无脑超时。
    """
    label = page.get_by_text("描述")  # 默认子串匹配，"作品描述" 等也能命中
    strategies = [
        # 旧结构：『描述』相邻 div
        lambda: label.locator("xpath=following-sibling::div"),
        # 新版描述区通常是紧随其后的富文本可编辑区
        lambda: label.locator("xpath=following::div[@contenteditable='true'][1]"),
        # 同容器内的可编辑区
        lambda: label.locator("xpath=ancestor::*[1]//div[@contenteditable='true'][1]"),
        # 兜底：其后第一个任意可编辑元素
        lambda: label.locator("xpath=following::*[@contenteditable='true'][1]"),
    ]
    last_err = None
    for i, make in enumerate(strategies):
        try:
            loc = make().first
            await loc.wait_for(state="visible", timeout=8000)
            await loc.click(force=True)
            if i > 0:
                kuaishou_logger.warning(_msg(
                    "⚠️", f"描述区改用回退策略#{i}定位成功（快手可能已改版，建议核对选择器）"))
            return
        except Exception as e:  # noqa: BLE001
            last_err = e
    dbg = await _dump_page_debug(page, "desc_not_found")
    raise RuntimeError(
        f"未能定位快手『描述』编辑区（疑似发布页改版）。已保存截图/HTML 到 {dbg}，"
        f"请据此更新选择器。最后错误: {last_err}")


async def _wait_verify_modal_gone(page: Page, timeout_s: float = 900) -> None:
    """快手风控「扫码验证」弹窗: 挡住页面时上传停在 0%、键盘输入全落空。
    有头模式下用户在弹窗里用快手APP扫码即可; 轮询等它消失, 超时抛错。"""
    modal = page.locator("text=扫码验证").first
    warned = False
    deadline = asyncio.get_running_loop().time() + timeout_s
    while True:
        try:
            visible = await modal.is_visible()
        except Exception:
            visible = False
        if not visible:
            if warned:
                kuaishou_logger.success(_msg("🥳", "扫码验证已完成, 小人继续"))
            return
        if not warned:
            kuaishou_logger.warning(_msg(
                "📱", "快手弹出扫码验证, 请用快手APP扫浏览器窗口里的码完成"))
            warned = True
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError("快手扫码验证等待超时(未在限时内完成)")
        await asyncio.sleep(3)


async def _click_visible_publish_confirm(page: Page) -> bool:
    """Confirm an already-open Ant Design publish dialog before touching the page behind it."""
    modal = page.locator("div.ant-modal-confirm-centered:visible").first
    if not await modal.count():
        return False

    primary_button = modal.locator("button.ant-btn-primary:visible").first
    if not await primary_button.count():
        raise RuntimeError("快手发布确认弹窗已显示，但未找到可点击的主按钮")

    await primary_button.click(timeout=8000)
    return True


def _print_ks_qrcode(qrcode_content: str, qrcode_path: Path) -> None:
    try:
        print_terminal_qrcode(qrcode_content, qrcode_path, "快手APP", compact=False, border=2)
    except TypeError as exc:
        if "unexpected keyword argument 'compact'" not in str(exc):
            raise
        kuaishou_logger.warning(_msg("😵", "检测到旧版二维码打印函数，小人切回兼容模式继续登录"))
        print_terminal_qrcode(qrcode_content, qrcode_path, "快手APP")


async def _emit_qrcode_callback(qrcode_callback, payload: dict):
    if not qrcode_callback:
        return

    callback_result = qrcode_callback(payload)
    if inspect.isawaitable(callback_result):
        await callback_result


def _build_login_result(
    success: bool,
    status: str,
    message: str,
    account_file: str,
    qrcode: dict | None = None,
    current_url: str = "",
) -> dict:
    return {
        "success": success,
        "status": status,
        "message": message,
        "account_file": str(account_file),
        "qrcode": qrcode,
        "current_url": current_url,
    }


async def _is_ks_cookie_invalid(page: Page, timeout: int = 5000) -> bool:
    try:
        await page.wait_for_selector(KUAISHOU_COOKIE_INVALID_SELECTOR, timeout=timeout)
        return True
    except Exception:
        return False


async def _extract_ks_qrcode_src(page: Page) -> str:
    login_form = page.locator("main#login-form").first
    await login_form.wait_for(state="visible", timeout=30000)

    qrcode_img = login_form.locator('div.qr-login img[alt="qrcode"]').first
    try:
        if not await qrcode_img.count() or not await qrcode_img.is_visible():
            platform_switch = login_form.locator("div.platform-switch").first
            await platform_switch.wait_for(state="visible", timeout=10000)
            await platform_switch.click()
            await asyncio.sleep(1)
    except Exception:
        platform_switch = login_form.locator("div.platform-switch").first
        await platform_switch.wait_for(state="visible", timeout=10000)
        await platform_switch.click()
        await asyncio.sleep(1)

    await qrcode_img.wait_for(state="visible", timeout=15000)

    qrcode_src = await qrcode_img.get_attribute("src")
    if not qrcode_src:
        raise RuntimeError("未获取到快手登录二维码地址")

    return qrcode_src


async def _save_ks_qrcode(page: Page, account_file: str, previous_qrcode_path: Path | None = None, qrcode_callback=None) -> dict:
    qrcode_src = await _extract_ks_qrcode_src(page)
    qrcode_path = save_data_url_image(qrcode_src, build_login_qrcode_path(account_file, suffix="ks_login_qrcode"))

    if previous_qrcode_path and previous_qrcode_path != qrcode_path:
        if remove_qrcode_file(previous_qrcode_path):
            kuaishou_logger.info(_msg("🧹", f"临时二维码文件已清理: {previous_qrcode_path}"))

    kuaishou_logger.info(_msg("🖼️", f"二维码已经准备好啦，已保存到: {qrcode_path}"))
    qrcode_content = decode_qrcode_from_path(qrcode_path)
    if qrcode_content:
        _print_ks_qrcode(qrcode_content, qrcode_path)
    else:
        kuaishou_logger.warning(_msg("😵", f"终端没法完整显示二维码，请打开 {qrcode_path} 扫码"))

    qrcode_info = {
        "image_path": str(qrcode_path),
        "image_data_url": qrcode_src,
    }
    await _emit_qrcode_callback(qrcode_callback, qrcode_info)
    return qrcode_info


async def _is_ks_qrcode_expired(page: Page) -> bool:
    expired_box = page.locator("div.qrcode-status.qrcode-status-timeout").first
    try:
        if not await expired_box.count():
            return False
        return await expired_box.is_visible()
    except Exception:
        return False


async def _is_ks_login_page_gone(page: Page) -> bool:
    try:
        login_form = page.locator("main#login-form").first
        if not await login_form.count():
            return True
        return not await login_form.is_visible()
    except Exception:
        return True


async def cookie_auth(account_file):
    async with async_playwright() as playwright:
        if LOCAL_CHROME_PATH:
            browser = await playwright.chromium.launch(headless=True, executable_path=LOCAL_CHROME_PATH)
        else:
            browser = await playwright.chromium.launch(headless=True, channel="chromium")
        try:
            context = await browser.new_context(storage_state=account_file)
            context = await set_init_script(context)
            page = await context.new_page()
            await page.goto(KUAISHOU_UPLOAD_URL)
            await page.wait_for_timeout(3000)

            # 检查是否被重定向到登录页
            if "passport.kuaishou.com" in page.url:
                kuaishou_logger.info(_msg("🥹", "cookie 已失效（跳到登录页）"))
                return False

            # 检查是否停留在介绍页（未登录状态显示"立即登录"按钮）
            login_btn = page.get_by_text("立即登录")
            if await login_btn.count() > 0:
                kuaishou_logger.info(_msg("🥹", "cookie 已失效（介绍页）"))
                return False

            # 正向证明：上传按钮存在 = 真正已登录
            try:
                upload_btn = page.locator("button[class^='_upload-btn']")
                await upload_btn.wait_for(state="visible", timeout=10000)
                kuaishou_logger.success(_msg("🥳", "cookie 有效"))
                return True
            except Exception:
                # 兜底：旧版检测（"机构服务"元素出现在未登录介绍页）
                if await _is_ks_cookie_invalid(page):
                    kuaishou_logger.info(_msg("🥹", "cookie 已失效（机构服务页）"))
                    return False
                # 都没命中：保守判定为失效，避免假阳性
                kuaishou_logger.warning(_msg("😵", "无法确认 cookie 有效性，按失效处理"))
                return False
        except Exception as exc:
            kuaishou_logger.warning(_msg("😵", f"cookie 校验时出错，按失效处理: {exc}"))
            return False
        finally:
            await browser.close()


async def ks_setup(account_file, handle=False, return_detail=False, qrcode_callback=None, headless: bool = LOCAL_CHROME_HEADLESS, cdp_url: str | None = None):
    account_file = get_absolute_path(account_file, "ks_uploader")
    if not os.path.exists(account_file) or not await cookie_auth(account_file):
        if not handle:
            result = _build_login_result(False, "cookie_invalid", "cookie文件不存在或已失效", account_file)
            return result if return_detail else False
        kuaishou_logger.info(_msg("🥹", "cookie 失效了，准备重新登录快手创作者平台"))
        result = await get_ks_cookie(account_file, qrcode_callback=qrcode_callback, headless=headless, cdp_url=cdp_url)
        return result if return_detail else result["success"]

    result = _build_login_result(True, "cookie_valid", "cookie有效", account_file)
    return result if return_detail else True


async def get_ks_cookie(
    account_file,
    qrcode_callback=None,
    headless: bool = LOCAL_CHROME_HEADLESS,
    poll_interval: int = 3,
    max_checks: int = 100,
    cdp_url: str | None = None,
):
    if headless:
        kuaishou_logger.info(_msg("🖼️", "快手登录将以无头模式运行，小人会输出终端二维码并保存本地二维码图片"))

    async with async_playwright() as playwright:
        if cdp_url:
            browser = await playwright.chromium.connect_over_cdp(cdp_url)
            context = browser.contexts[0] if browser.contexts else await browser.new_context()
            should_close_context = False
        else:
            if LOCAL_CHROME_PATH:
                browser = await playwright.chromium.launch(headless=headless, executable_path=LOCAL_CHROME_PATH)
            else:
                browser = await playwright.chromium.launch(headless=headless, channel="chromium")
            context = await browser.new_context()
            should_close_context = True
        context = await set_init_script(context)
        qrcode_path = None
        qrcode_info = None
        result = _build_login_result(False, "failed", "快手登录失败", account_file)
        try:
            page = await context.new_page()
            await page.goto(KUAISHOU_LOGIN_URL)
            kuaishou_logger.info(_msg("🧍", "请在浏览器里扫码登录快手，小人正在耐心等待"))

            qrcode_info = await _save_ks_qrcode(page, account_file, qrcode_callback=qrcode_callback)
            qrcode_path = Path(qrcode_info["image_path"])

            for _ in range(max_checks):
                if page.url.startswith(KUAISHOU_UPLOAD_URL) or await _is_ks_login_page_gone(page):
                    await context.storage_state(path=account_file)
                    if await cookie_auth(account_file):
                        kuaishou_logger.success(_msg("🥳", "快手扫码登录成功，小人开心收工"))
                        result = _build_login_result(True, "success", "快手扫码登录成功", account_file, qrcode_info, page.url)
                    else:
                        kuaishou_logger.error(_msg("😢", "快手扫码完成了，但 cookie 校验失败"))
                        result = _build_login_result(
                            False,
                            "cookie_invalid",
                            "快手扫码流程结束，但 cookie 校验失败",
                            account_file,
                            qrcode_info,
                            page.url,
                        )
                    return result

                if qrcode_info and await _is_ks_qrcode_expired(page):
                    kuaishou_logger.warning(_msg("😵", "二维码失效了，小人马上去刷新"))
                    refresh_button = page.locator("p.qrcode-refresh").first
                    if await refresh_button.count():
                        await refresh_button.click()
                        await asyncio.sleep(1)
                    qrcode_info = await _save_ks_qrcode(
                        page,
                        account_file,
                        qrcode_path,
                        qrcode_callback=qrcode_callback,
                    )
                    qrcode_path = Path(qrcode_info["image_path"])

                await asyncio.sleep(poll_interval)

            result = _build_login_result(
                False,
                "timeout",
                "等待快手扫码登录超时",
                account_file,
                qrcode_info,
                page.url,
            )
        except Exception as exc:
            result = _build_login_result(False, "failed", str(exc), account_file, current_url=page.url if "page" in locals() else "")
        finally:
            if remove_qrcode_file(qrcode_path):
                kuaishou_logger.info(_msg("🧹", f"临时二维码文件已清理: {qrcode_path}"))
            if not result["success"]:
                kuaishou_logger.error(_msg("😢", f"登录失败: {result['message']}"))
            if should_close_context:
                await context.close()
            await browser.close()

    return result


class KSBaseUploader(BaseVideoUploader):
    def __init__(
        self,
        publish_date: datetime | int,
        account_file,
        publish_strategy: str | None = None,
        debug: bool = DEBUG_MODE,
        headless: bool = LOCAL_CHROME_HEADLESS,
    ):
        self.publish_date = publish_date
        self.account_file = str(account_file)
        self.publish_strategy = publish_strategy
        self.debug = debug
        self.headless = headless
        self.local_executable_path = LOCAL_CHROME_PATH
        self.date_format = "%Y-%m-%d %H:%M"

    async def validate_base_args(self):
        if not os.path.exists(self.account_file):
            raise RuntimeError(f"cookie文件不存在，请先完成快手登录: {self.account_file}")
        if not await cookie_auth(self.account_file):
            raise RuntimeError(f"cookie文件已失效，请先完成快手登录: {self.account_file}")

        if self.publish_strategy is None:
            self.publish_strategy = (
                KUAISHOU_PUBLISH_STRATEGY_SCHEDULED
                if self.publish_date != 0
                else KUAISHOU_PUBLISH_STRATEGY_IMMEDIATE
            )

        if self.publish_strategy not in {
            KUAISHOU_PUBLISH_STRATEGY_IMMEDIATE,
            KUAISHOU_PUBLISH_STRATEGY_SCHEDULED,
        }:
            raise ValueError(f"不支持的发布策略: {self.publish_strategy}")

        if self.publish_strategy == KUAISHOU_PUBLISH_STRATEGY_SCHEDULED:
            self.publish_date = self.validate_publish_date(self.publish_date)
        else:
            self.publish_date = 0

    async def set_schedule_time(self, page: Page, publish_date: datetime):
        kuaishou_logger.info(_msg("🕒", "小人准备设置定时发布时间"))
        publish_date_str = publish_date.strftime("%Y-%m-%d %H:%M:%S")

        # 1. 切换到"定时发布"radio (用文本匹配更稳)
        await page.locator('label.ant-radio-wrapper').filter(has_text="定时发布").click()
        await asyncio.sleep(2)

        # 2. 点击 picker 打开下拉面板
        await page.locator('input[placeholder="选择日期时间"]').click()
        await asyncio.sleep(1)

        # 3. 用 React 兼容的方式直接设置 input 的 value
        #    (ant-design DatePicker 是 controlled component, 必须用 native setter + bubbling event)
        js_code = """
        (newValue) => {
            const input = document.querySelector('input[placeholder="选择日期时间"]');
            if (!input) return false;
            const nativeSetter = Object.getOwnPropertyDescriptor(
                window.HTMLInputElement.prototype, 'value'
            ).set;
            nativeSetter.call(input, newValue);
            input.dispatchEvent(new Event('input', { bubbles: true }));
            input.dispatchEvent(new Event('change', { bubbles: true }));
            return true;
        }
        """
        ok = await page.evaluate(js_code, publish_date_str)
        if not ok:
            kuaishou_logger.error("❌ 找不到时间选择器输入框")
            return

        await asyncio.sleep(1)
        # 4. 按 Enter 确认
        await page.keyboard.press("Enter")
        await asyncio.sleep(2)
        kuaishou_logger.info(f"✅ 定时发布时间已设置为 {publish_date_str}")

    async def close_guide_overlay(self, page: Page) -> bool:
        """关闭快手创作者平台的 Joyride 引导遮罩。

        Joyride 有两个关键元素：
        1. tooltip (alertdialog) — 引导提示框，有关闭按钮
        2. spotlight (react-joyride__spotlight) — 聚光灯遮罩层，拦截点击事件
        两者可能独立存在。必须都关掉才能正常操作页面。
        """
        closed = False

        # 方式1：点击 tooltip 的关闭/跳过按钮
        joyride_tooltip = page.locator('div[id^="react-joyride-step"] div[role="alertdialog"]')
        if await joyride_tooltip.count() > 0 and await joyride_tooltip.first.is_visible():
            print("检测到 Joyride 引导遮罩，正在关闭...")
            # 尝试多种关闭按钮 selector
            close_selectors = [
                '[aria-label="Skip"], [data-action="skip"], button[title="Skip"]',
                'button:text("跳过")',
                'button:text("我知道了")',
                'button:text("关闭")',
                'button:text("下一步")',  # 有时需要多步跳过
            ]
            for sel in close_selectors:
                btn = page.locator('div[role="alertdialog"]').locator(sel)
                if await btn.count() > 0:
                    await btn.first.click(force=True)
                    await asyncio.sleep(0.5)
                    break
            closed = True

        # 方式2：直接移除 Joyride portal（兜底，确保 spotlight 不再拦截）
        joyride_portal = page.locator('div#react-joyride-portal')
        if await joyride_portal.count() > 0:
            try:
                await page.evaluate("document.getElementById('react-joyride-portal')?.remove()")
                print("✅ 已移除 Joyride portal 遮罩")
                closed = True
            except Exception:
                pass

        # 方式3：移除 spotlight 元素
        spotlight = page.locator('div.react-joyride__spotlight')
        if await spotlight.count() > 0:
            try:
                await page.evaluate("document.querySelectorAll('.react-joyride__spotlight').forEach(e => e.remove())")
                print("✅ 已移除 Joyride spotlight")
                closed = True
            except Exception:
                pass

        if not closed:
            print("未检测到 Joyride 遮罩，继续执行")
        else:
            await asyncio.sleep(0.5)


class KSVideo(KSBaseUploader):
    def __init__(
        self,
        title,
        file_path,
        tags,
        publish_date: datetime | int,
        account_file,
        publish_strategy: str | None = None,
        debug: bool = DEBUG_MODE,
        headless: bool = LOCAL_CHROME_HEADLESS,
        thumbnail_path=None,
        desc: str | None = None,
        collection_name: str | None = None,
    ):
        super().__init__(
            publish_date=publish_date,
            account_file=account_file,
            publish_strategy=publish_strategy,
            debug=debug,
            headless=headless,
        )
        self.title = title
        self.file_path = file_path
        self.tags = tags or []
        self.thumbnail_path = thumbnail_path
        self.desc = desc or ""
        self.collection_name = collection_name

    async def apply_collection(self, page: Page) -> None:
        """在发布表单页选择"加入合集"下拉框（Ant Design Select，label 属性=合集名）。

        锚点用 label 文字"加入合集"精确定位紧邻的 ant-select 容器，避免误选页面上
        其它下拉框（服务类型/关联热点/作者声明/添加地点，同页面还有好几个 ant-select）。
        找不到匹配名字的合集选项时按 Escape 收起下拉，保持未选状态直接发布（界面允许留空，
        不阻断主发布流程）。
        """
        if not self.collection_name:
            return
        try:
            trigger = page.locator(
                'label:text-is("加入合集")'
            ).locator("xpath=following-sibling::div[contains(@class,'ant-select')]").first
            if await trigger.count() == 0:
                kuaishou_logger.warning(_msg("😵", "未找到\"加入合集\"下拉框，跳过归集"))
                return
            await trigger.locator(".ant-select-selector").click(timeout=8000)
            await page.wait_for_timeout(800)

            option = page.locator(f'div.ant-select-item-option[label="{self.collection_name}"]')
            if await option.count() == 0:
                kuaishou_logger.warning(
                    _msg("😵", f"合集下拉框未找到「{self.collection_name}」，跳过归集，保持未选状态")
                )
                await page.keyboard.press("Escape")
                await page.wait_for_timeout(300)
                return

            await option.first.click(timeout=8000)
            await page.wait_for_timeout(500)
            kuaishou_logger.success(_msg("🥳", f"已选择合集：{self.collection_name}"))
        except Exception as exc:
            kuaishou_logger.warning(_msg("😵", f"选择合集失败，跳过归集继续发布: {exc}"))
            try:
                await page.keyboard.press("Escape")
            except Exception:
                pass

    async def validate_upload_args(self):
        await self.validate_base_args()
        if not self.title or not str(self.title).strip():
            raise ValueError("快手视频上传时，title 是必须的")
        self.file_path = str(self.validate_video_file(self.file_path))
        if self.thumbnail_path:
            self.thumbnail_path = str(self.validate_image_file(self.thumbnail_path))

    async def handle_upload_error(self, page: Page):
        kuaishou_logger.warning(_msg("😵", "视频上传摔了一跤，小人马上重新上传"))
        await page.locator('div.progress-div [class^="upload-btn-input"]').set_input_files(self.file_path)

    async def set_thumbnail(self, page: Page):
        # [video-hub patch] 重试+结果标记+严格模式, 见 utils/cover_guard.py
        if not self.thumbnail_path:
            return
        from utils.cover_guard import ensure_cover
        await ensure_cover(page, lambda: self._set_thumbnail_once(page),
                           kuaishou_logger, "kuaishou")

    async def _set_thumbnail_once(self, page: Page) -> bool:
        kuaishou_logger.info(_msg("🖼️", "小人准备设置封面"))

        modal = page.locator('div[role="document"].ant-modal')
        # 上一轮残留的封面弹窗会挡住入口点击, 先关掉
        if await modal.count() and await modal.first.is_visible():
            close_btn = page.locator(".ant-modal-close").first
            if await close_btn.count():
                await close_btn.click(timeout=3000)
            await modal.wait_for(state="hidden", timeout=5000)

        cover_label = page.locator("span").filter(has_text="封面设置")
        await cover_label.wait_for(state="visible", timeout=30000)
        await cover_label.locator("xpath=../following-sibling::div[1]").locator('div').nth(0).click()

        await modal.wait_for(state="visible", timeout=30000)

        upload_cover_tab = modal.get_by_text("上传封面", exact=True)
        await upload_cover_tab.wait_for(state="visible", timeout=10000)
        await upload_cover_tab.click()

        file_input = modal.locator('input[type="file"]')
        await file_input.wait_for(state="attached", timeout=30000)
        await file_input.set_input_files(self.thumbnail_path)

        # 等封面上传真正受理: 快手把上传图渲成「裁剪画布」(裁剪比例面板+
        # 清空上传按钮出现 = 图已加载), 不是 antd upload-list 结构。
        # 原先固定 sleep(1) 有竞态——大图还在传就点确认, 封面被静默丢弃,
        # 发布后平台回落到视频首帧(黑屏开场→黑封面)
        # [video-hub patch] 原选择器 'text=裁剪比例, text=清空上传' 被 text 引擎当成一整串
        # 字面量, 永不命中(实测面板明明出来了也白等 29s 报"没等到")。「清空上传」只在
        # 图片已载入裁剪画布后才出现, 以它为受理信号; 等不到=图没传上, 判失败交给重试
        # (此时点确认弹窗照关但封面是空的, 属假成功)
        accepted = modal.get_by_text("清空上传").first
        try:
            await accepted.wait_for(state="visible", timeout=30000)
        except Exception:
            raise RuntimeError("封面图上传后裁剪画布未出现(图片未被受理)")
        kuaishou_logger.info(_msg("🖼️", "封面裁剪面板出来了, 小人确认"))
        await asyncio.sleep(0.5)

        # 确认前给弹窗内部留一张: 上传槽到底受理没(空槽/转圈/预览)一看便知
        try:
            import os as _os
            from pathlib import Path as _P
            _dbg_dir = _P(_os.environ.get("SAU_DEBUG_DIR",
                          _P(__file__).parent.parent.parent / "logs"))
            _dbg_dir.mkdir(parents=True, exist_ok=True)
            _dbg = _dbg_dir / f"ks_cover_modal_{int(__import__('time').time())}.png"
            await modal.screenshot(path=str(_dbg))
        except Exception:
            pass

        confirm_button = modal.get_by_role("button", name="确认", exact=True)
        await confirm_button.wait_for(state="visible", timeout=10000)
        # 确认键解禁再点(图片处理中置灰, 置灰点击=没设上)
        for _ in range(20):
            cls = await confirm_button.get_attribute("class") or ""
            if await confirm_button.get_attribute("disabled") is None and "disabled" not in cls:
                break
            await asyncio.sleep(0.5)
        await confirm_button.click()

        try:
            await modal.wait_for(state="hidden", timeout=30000)
        except Exception:
            kuaishou_logger.warning(_msg("🖼️", "封面弹窗没关上, 没设上"))
            return False
        kuaishou_logger.success(_msg("🥳", "封面已经设置完成"))
        # 留证截图由 cover_guard 统一截整页(原先截 [class*=cover] img 首个命中是 14px 小图标, 没法核验)
        return True

    async def _verify_live_cover(self, page) -> None:
        """发布后结果级封面核验: 此时页面已跳作品管理列表, 读最新稿件缩略图,
        和预期封面比亮度——'封面应用成功'toast 不可靠(实测 toast 成功但稿件
        仍是首帧黑图)。结论打 [SAU_COVER_LIVE] ok|suspect|unknown 由 multipub 记账。
        核验失败不影响已发出的稿件本身。"""
        if not self.thumbnail_path:
            return
        try:
            await page.wait_for_load_state("load")
            await page.wait_for_timeout(4000)      # 等列表渲染+新稿入列
            verdict, live, exp = await self._check_live_thumb(page)
            if verdict == "suspect":
                # 列表缩略图可能还在转码/换封面——等15s刷新再核一次, 不误判
                await page.wait_for_timeout(15000)
                try:
                    await page.reload()
                    await page.wait_for_load_state("load")
                except Exception:
                    pass
                verdict, live2, _ = await self._check_live_thumb(page)
                if live2 is not None:
                    live = live2
            from utils.cover_guard import evidence as _shot
            shot = await _shot(page, "kuaishou_live_list")
            print(f"[SAU_COVER_LIVE] {verdict} platform=kuaishou "
                  f"live_lum={live if live is not None else -1:.0f} "
                  f"exp_lum={exp if exp is not None else -1:.0f} shot={shot}", flush=True)
            if verdict == "suspect":
                kuaishou_logger.warning(_msg(
                    "😵", f"作品列表缩略图接近纯黑(亮度{live:.0f}), 封面疑似没落账——"
                          f"请到快手创作中心核对本条稿件"))
        except Exception as exc:
            print(f"[SAU_COVER_LIVE] unknown platform=kuaishou "
                  f"reason={str(exc)[:120]}", flush=True)

    async def _check_live_thumb(self, page) -> tuple[str, float | None, float | None]:
        """读列表顶行: (verdict, 线上缩略图亮度, 预期封面亮度)。
        行文本含描述前缀才算关联到本稿; 未关联时亮度正常也只报 unknown, 不给假确认。"""
        from utils.cover_guard import (
            remote_luminance as _rl, file_luminance as _fl)
        img, row_text = await self._first_work_thumbnail(page)
        exp = _fl(self.thumbnail_path)
        if img is None:
            return "unknown", None, exp
        probe = "".join((self.desc or self.title or "").split())[:10]
        row_norm = "".join((row_text or "").split())
        if probe and row_norm and probe not in row_norm:
            return "unknown", None, exp            # 顶行不是本稿(可能还在审核)
        correlated = bool(probe and row_norm)
        live = await self._thumb_luminance(page, img)
        if live is None or exp is None:
            return "unknown", live, exp
        if live < 20 and exp >= 40:
            return "suspect", live, exp
        return ("ok" if correlated else "unknown"), live, exp

    async def _thumb_luminance(self, page, img) -> float | None:
        """缩略图亮度: 优先对 img 元素截图(所见即所得, 不依赖 src 可直连),
        元素截不到再退带会话拉 src。"""
        try:
            buf = await img.screenshot(timeout=5000)
            if buf:
                from io import BytesIO
                from PIL import Image
                im = Image.open(BytesIO(buf)).convert("L").resize((32, 32))
                return sum(im.getdata()) / 1024.0
        except Exception:
            pass
        try:
            from utils.cover_guard import remote_luminance as _rl
            return await _rl(page, await img.get_attribute("src"))
        except Exception:
            return None

    async def _first_work_thumbnail(self, page):
        """作品管理列表最新一条(顶部)的(缩略图img, 行文本); 找不到返回(None,'')。"""
        for make in (
            lambda: page.locator("tbody tr").first,
            lambda: page.locator("[class*=work]").first,
            lambda: page.locator("[class*=item]").first,
        ):
            try:
                row = make()
                if await row.count() and await row.is_visible():
                    img = row.locator("img").first
                    if await img.count():
                        return img, (await row.inner_text() or "")
            except Exception:
                continue
        # 行定位不到时退化找图——行文本为空, 调用方按未关联处理不给假确认
        for pat in ("img[src*='yximgs']", "img[src*='gifshow']"):
            try:
                loc = page.locator(pat).first
                if await loc.count() and await loc.is_visible():
                    return loc, ""
            except Exception:
                continue
        return None, ""

    async def upload(self, playwright: Playwright) -> None:
        kuaishou_logger.info(_msg("🧍", "小人先检查 cookie、视频文件、封面和发布时间"))
        await self.validate_upload_args()
        kuaishou_logger.info(_msg("🥳", "上传前检查通过"))

        if self.local_executable_path:
            browser = await playwright.chromium.launch(
                headless=self.headless,
                executable_path=self.local_executable_path,
            )
        else:
            browser = await playwright.chromium.launch(
                headless=self.headless,
                channel="chromium",
            )
        context = await browser.new_context(storage_state=self.account_file)
        context = await set_init_script(context)

        upload_success = False
        try:
            page = await context.new_page()
            await page.goto(KUAISHOU_UPLOAD_URL)
            kuaishou_logger.info(_msg("🏃", f"小人开始搬运视频: {self.title}.mp4"))
            kuaishou_logger.info(_msg("🧭", "小人正在赶往快手上传主页"))
            await page.wait_for_url(KUAISHOU_UPLOAD_URL_PATTERN)

            # [video-hub patch] 选文件前先等真实限额配置落地, 避免按兜底15分钟误拒
            await _wait_upload_config_ready(page)

            upload_button = page.locator("button[class^='_upload-btn']")
            await upload_button.wait_for(state="visible", timeout=10000)

            async def _reselect_file() -> None:
                # [video-hub patch] 拒收后页面回到初始 dropzone, 重新走一遍选择流程
                btn = page.locator("button[class^='_upload-btn']")
                await btn.wait_for(state="visible", timeout=8000)
                async with page.expect_file_chooser() as fc_info:
                    await btn.click()
                fc = await fc_info.value
                await fc.set_files(self.file_path)
                kuaishou_logger.info(_msg("🔄", "已重新选择文件, 再看平台受不受理"))

            async with page.expect_file_chooser() as fc_info:
                await upload_button.click()
            file_chooser = await fc_info.value
            await file_chooser.set_files(self.file_path)

            await asyncio.sleep(2)

            know_button = page.locator('button[type="button"] span:text("我知道了")').first
            try:
                if await know_button.count() and await know_button.is_visible():
                    await know_button.click()
            except Exception:
                pass

            await self.close_guide_overlay(page)

            kuaishou_logger.info(_msg("✍️", "小人开始填描述和话题"))
            want_desc = self.desc or self.title
            # 风控「扫码验证」弹窗会挡住整个发布页: 上传停在 0%, 键盘输入全落空。
            # 打字前等弹窗消失(有头模式由用户扫码), 打完回读编辑器校验真打上了
            # 大文件/慢网络下表单渲染滞后: 先等表单出来再进重试循环
            # [video-hub patch] 传入重选回调: 文件被兜底限额误拒时自动重选自愈
            await _wait_desc_form(page, reselect=_reselect_file)
            typed = ""
            for attempt in range(1, 4):
                await _wait_verify_modal_gone(page)
                # 再次检查并关闭 Joyride（可能在文件上传后才弹出）
                await self.close_guide_overlay(page)
                try:
                    await _focus_desc_editor(page)
                except Exception as focus_err:
                    kuaishou_logger.warning(
                        _msg("😵", f"描述区定位失败(重试 {attempt}/3): {str(focus_err)[:120]}"))
                    continue
                await page.keyboard.press("Backspace")
                await page.keyboard.press("Control+KeyA")
                await page.keyboard.press("Delete")
                await page.keyboard.type(want_desc)
                await page.keyboard.press("Enter")
                try:
                    typed = await page.evaluate(
                        "() => (document.activeElement && "
                        "document.activeElement.innerText || '').trim()")
                except Exception:
                    typed = ""
                if typed or not want_desc:
                    break
                kuaishou_logger.warning(
                    _msg("😵", f"描述没打上(可能被弹窗挡住了), 重试 {attempt}/3"))
            if want_desc and not typed:
                raise RuntimeError(
                    "快手描述始终未写入编辑器(疑似弹窗遮挡)——中止发布, 避免发出无标题稿件")

            for index, tag in enumerate(self.tags[:3], start=1):
                kuaishou_logger.info(_msg("🏷️", f"小人正在添加第 {index} 个话题: #{tag}"))
                await page.keyboard.type(f"#{tag} ")
                await asyncio.sleep(2)

            loop = asyncio.get_running_loop()
            upload_deadline = loop.time() + KUAISHOU_UPLOAD_TIMEOUT_SECONDS
            retry_count = 0
            while loop.time() < upload_deadline:
                try:
                    number = await page.locator("text=上传中").count()
                    if number == 0:
                        kuaishou_logger.success(_msg("🥳", "视频已经传完啦"))
                        break

                    if retry_count % 5 == 0:
                        kuaishou_logger.info(_msg("🏃", "小人正在努力上传视频"))

                    # 上传中被风控弹「扫码验证」会停在 0%/卡住——等用户扫完继续
                    try:
                        if await page.locator("text=扫码验证").first.is_visible():
                            await _wait_verify_modal_gone(page)
                            continue
                    except Exception:
                        pass

                    if await page.locator("text=上传失败").count():
                        await self.handle_upload_error(page)

                    await asyncio.sleep(2)
                except Exception as exc:
                    kuaishou_logger.warning(_msg("😵", f"检查上传状态时出错，小人继续重试: {exc}"))
                    await asyncio.sleep(2)
                retry_count += 1
            else:
                raise TimeoutError(
                    f"等待快手视频上传完成超时（>{KUAISHOU_UPLOAD_TIMEOUT_SECONDS}秒），已停止发布"
                )

            await self.set_thumbnail(page)

            await self.apply_collection(page)

            if self.publish_strategy == KUAISHOU_PUBLISH_STRATEGY_SCHEDULED and self.publish_date != 0:
                await self.set_schedule_time(page, self.publish_date)

            last_publish_error = None
            publish_clicked = False
            confirm_clicked = False
            for attempt in range(1, KUAISHOU_PUBLISH_ATTEMPTS + 1):
                try:
                    if not publish_clicked:
                        confirmed = await _click_visible_publish_confirm(page)
                        confirm_clicked = confirm_clicked or confirmed
                        if not confirmed:
                            publish_button = page.get_by_text("发布", exact=True)
                            if await publish_button.count() == 0:
                                raise RuntimeError("未找到快手发布按钮")
                            await publish_button.click()
                        # 初始「发布」/确认只要点出去过, 后续超时等待就不再重复点——
                        # 服务端可能已受理但导航慢, 重复点击有重复发帖风险。
                        publish_clicked = True

                    await asyncio.sleep(1)
                    if not confirm_clicked:
                        confirm_clicked = await _click_visible_publish_confirm(page)

                    await page.wait_for_url(KUAISHOU_MANAGE_URL_PATTERN, timeout=KUAISHOU_PUBLISH_WAIT_TIMEOUT_S * 1000)
                    kuaishou_logger.success(_msg("🥳", "视频发布成功，小人开心收工"))
                    break
                except Exception as exc:
                    last_publish_error = exc
                    # 上一轮点击可能已提交成功但导航漏检——先认已跳转, 不再重复点发布
                    if "/article/manage/video" in (page.url or ""):
                        kuaishou_logger.success(_msg("🥳", "视频发布成功，小人开心收工"))
                        break
                    kuaishou_logger.info(_msg(
                        "🏃", f"小人正在冲刺发布视频（{attempt}/{KUAISHOU_PUBLISH_ATTEMPTS}）: {exc}"
                    ))
                    if self.debug:
                        await page.screenshot(full_page=True)
                    await asyncio.sleep(1)
            else:
                raise RuntimeError(
                    f"快手发布连续失败 {KUAISHOU_PUBLISH_ATTEMPTS} 次，已停止重试: {last_publish_error}"
                )

            upload_success = True
            await self._verify_live_cover(page)   # 页面已在作品管理列表: 结果级封面核验
        finally:
            if upload_success:
                await context.storage_state(path=self.account_file)
                kuaishou_logger.success(_msg("🥳", "cookie 更新完毕"))
                await asyncio.sleep(2)
            await context.close()
            await browser.close()

    async def main(self):
        async with async_playwright() as playwright:
            await self.upload(playwright)


class KSNote(KSBaseUploader):
    def __init__(
        self,
        image_paths,
        note,
        tags,
        publish_date: datetime | int,
        account_file,
        title: str | None = None,
        publish_strategy: str | None = None,
        debug: bool = DEBUG_MODE,
        headless: bool = LOCAL_CHROME_HEADLESS,
    ):
        super().__init__(
            publish_date=publish_date,
            account_file=account_file,
            publish_strategy=publish_strategy,
            debug=debug,
            headless=headless,
        )
        self.image_paths = image_paths
        self.note = note or ""
        self.title = title or (self.note[:20] if self.note else "")
        self.tags = tags or []

    async def validate_upload_args(self):
        await self.validate_base_args()
        if not self.title or not str(self.title).strip():
            raise ValueError("快手图文上传时，title 是必须的")
        if not self.image_paths:
            raise ValueError("快手图文上传时，图片是必须的")

        if isinstance(self.image_paths, (str, Path)):
            self.image_paths = [self.image_paths]

        normalized_image_paths = []
        for image_path in self.image_paths:
            normalized_image_paths.append(str(self.validate_image_file(image_path)))
        self.image_paths = normalized_image_paths

    async def upload_note_content(self, page: Page) -> None:
        kuaishou_logger.info(_msg("🏃", f"小人开始搬运图文，共 {len(self.image_paths)} 张图片"))
        kuaishou_logger.info(_msg("🔀", "小人正在切换到图文发布"))
        await page.locator('div[role="tablist"] div[role="tab"]:has-text("图文")').click()
        await page.wait_for_timeout(1000)

        kuaishou_logger.info(_msg("📤", "小人正在上传图片"))
        upload_button = page.locator("button[class^='_upload-btn']").filter(has_text="上传图片")
        await upload_button.wait_for(state="visible", timeout=10000)

        async with page.expect_file_chooser() as fc_info:
            await upload_button.click()
        file_chooser = await fc_info.value
        await file_chooser.set_files(self.image_paths)

        know_button = page.locator('button[type="button"] span:text("我知道了")').first
        try:
            if await know_button.count() and await know_button.is_visible():
                await know_button.click()
        except Exception:
            pass

        await self.close_guide_overlay(page)

        kuaishou_logger.info(_msg("✍️", "小人开始填写图文内容和话题"))
        await _focus_desc_editor(page)
        await page.keyboard.press("Backspace")
        await page.keyboard.press("Control+KeyA")
        await page.keyboard.press("Delete")
        await page.keyboard.type(self.note)
        await page.keyboard.press("Enter")

        for index, tag in enumerate(self.tags[:3], start=1):
            kuaishou_logger.info(_msg("🏷️", f"小人正在添加第 {index} 个话题: #{tag}"))
            await page.keyboard.type(f"#{tag} ")
            await asyncio.sleep(2)

        max_retries = 60
        retry_count = 0
        while retry_count < max_retries:
            try:
                number = await page.locator("text=上传中").count()
                if number == 0:
                    kuaishou_logger.success(_msg("🥳", "图文素材已经传完啦"))
                    break

                if retry_count % 5 == 0:
                    kuaishou_logger.info(_msg("🏃", "小人正在努力上传图文素材"))

                if await page.locator("text=上传失败").count():
                    kuaishou_logger.warning(_msg("😵", "图文素材上传摔了一跤，小人马上重新上传"))
                    await page.locator('div.progress-div [class^="upload-btn-input"]').set_input_files(self.image_paths)

                await asyncio.sleep(2)
            except Exception as exc:
                kuaishou_logger.warning(_msg("😵", f"检查图文上传状态时出错，小人继续重试: {exc}"))
                await asyncio.sleep(2)
            retry_count += 1

        if retry_count == max_retries:
            kuaishou_logger.warning(_msg("😵", "超过最大重试次数，图文上传可能未完成"))

        if self.publish_strategy == KUAISHOU_PUBLISH_STRATEGY_SCHEDULED and self.publish_date != 0:
            await self.set_schedule_time(page, self.publish_date)

        while True:
            try:
                publish_button = page.get_by_text("发布", exact=True)
                if await publish_button.count() > 0:
                    await publish_button.click()

                await asyncio.sleep(1)
                confirm_button = page.get_by_text("确认发布")
                if await confirm_button.count() > 0:
                    await confirm_button.click()

                await page.wait_for_url(KUAISHOU_MANAGE_URL_PATTERN, timeout=KUAISHOU_PUBLISH_WAIT_TIMEOUT_S * 1000)
                kuaishou_logger.success(_msg("🥳", "图文发布成功，小人开心收工"))
                break
            except Exception as exc:
                kuaishou_logger.info(_msg("🏃", f"小人正在冲刺发布图文: {exc}"))
                if self.debug:
                    await page.screenshot(full_page=True)
                await asyncio.sleep(1)

    async def upload(self, playwright: Playwright) -> None:
        kuaishou_logger.info(_msg("🧍", "小人先检查 cookie、图片和发布时间"))
        await self.validate_upload_args()
        kuaishou_logger.info(_msg("🥳", "图文上传前检查通过"))

        if self.local_executable_path:
            browser = await playwright.chromium.launch(
                headless=self.headless,
                executable_path=self.local_executable_path,
            )
        else:
            browser = await playwright.chromium.launch(
                headless=self.headless,
                channel="chromium",
            )
        context = await browser.new_context(storage_state=self.account_file)
        context = await set_init_script(context)

        upload_success = False
        try:
            page = await context.new_page()
            await page.goto(KUAISHOU_UPLOAD_URL)
            kuaishou_logger.info(_msg("🧭", "小人正在赶往快手图文发布页"))
            await page.wait_for_url(KUAISHOU_UPLOAD_URL_PATTERN)

            await self.upload_note_content(page)
            upload_success = True
        finally:
            if upload_success:
                await context.storage_state(path=self.account_file)
                kuaishou_logger.success(_msg("🥳", "cookie 更新完毕"))
                await asyncio.sleep(2)
            await context.close()
            await browser.close()

    async def main(self):
        async with async_playwright() as playwright:
            await self.upload(playwright)
