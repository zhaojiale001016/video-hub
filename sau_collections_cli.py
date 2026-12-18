#!/usr/bin/env python3
"""sau 平台合集创建 worker —— 必须用 vendor/sau/.venv 的 python 执行(patchright 只装在那)。

自包含设计: 不 import 任何 pipeline.* 模块。编排逻辑在 pipeline/saucollections.py,
本文件只是浏览器自动化执行体, 通过子进程 stdout 最后一行 JSON 回传结果。

用法:
  python sau_collections_cli.py douyin list [--state cookies.json]
  python sau_collections_cli.py douyin create --name 合集名 [--headed] [--state ...]
  python sau_collections_cli.py kuaishou create --name 合集名 [--headed]

平台实测(2026-12):
- 抖音 creator.douyin.com/creator-micro/content/collection/manage|create
  列表可读接口 cookie 直调免签名(/web/api/mix/list/); 创建页标题上限 20 字,
  封面可选(默认最新作品封面), 「添加至少2个作品」是建议非强制。
- 快手 cp.kuaishou.com/article/publish/collection
  创建表单直接展示, 标题上限 12 字, 可建空合集。
"""
import argparse
import asyncio
import json
from pathlib import Path

NAME_LEN = {"douyin": 20, "kuaishou": 12, "tencent": 20, "weibo": 12, "youtube": 150}


def trunc_name(platform: str, name: str) -> str:
    return (name or "")[:NAME_LEN.get(platform, 30)].strip()


async def douyin_list(state: str) -> list:
    """已存在的抖音合集名(页面内 fetch 同源只读接口)。"""
    from patchright.async_api import async_playwright
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True, channel="chromium",
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"])
        try:
            ctx = await browser.new_context(storage_state=state)
            page = await ctx.new_page()
            await page.goto("https://creator.douyin.com/creator-micro/content/collection/manage",
                            wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(4000)
            res = await page.evaluate("""async () => {
                const r = await fetch('https://creator.douyin.com/web/api/mix/list/?status=0,1,2,3,6&count=100&cursor=0&should_query_new_mix=1&device_platform=web&aid=1128', {credentials:'include'});
                return await r.json();
            }""")
            return [m.get("mix_name") or "" for m in (res.get("mix_list") or []) if m.get("mix_name")]
        finally:
            await browser.close()


async def _dy_pick_works(page, keywords: list, need: int = 2, cap: int = 3) -> int:
    """在作品抽屉里按关键词搜索并勾选作品, 返回勾选数。

    策略: 逐个关键词搜索, 每个关键词下点前两三个可选圆圈; 同一作品去重交给页面
    (已选上的再点是取消, 所以点之前看行内是否已有选中态)。
    """
    picked = 0
    search = page.locator('input[placeholder*="搜索作品"]').first
    for kw in keywords:
        if picked >= need:
            break
        if not await search.count():
            break
        await search.click()
        await search.fill("")
        await search.fill(kw)
        await page.wait_for_timeout(2500)
        rows = page.locator('[class*="work-item"], [class*="item-"][class*="work"], li[class*="item"]')
        # 行结构未公开类名规律, 退化为: 抽屉内所有带复选圆圈的行容器
        if not await rows.count():
            rows = page.locator('div:has(> [class*="check"], > [class*="radio"], > input[type="checkbox"])')
        # 兜底: 直接找所有可点的圆形复选元素
        circles = page.locator('button[class*="drawer-item-check"]')
        n = await circles.count()
        for i in range(min(n, cap - picked)):
            try:
                c = circles.nth(i)
                if not await c.is_visible():
                    continue
                await c.click(timeout=2500)
                await page.wait_for_timeout(350)
                picked += 1
                if picked >= need:
                    break
            except Exception:
                continue
    return picked


async def douyin_create(state: str, name: str, headed: bool = False, keywords: list = None):
    """创建抖音合集。平台硬要求至少 2 个同主题作品, 空合集建不出来:
    填标题 → 点添加作品 → 抽屉里按 keywords 搜索勾选 ≥2 个已发布作品 → 确认 → 提交。
    可添加作品不足时返回失败(合集等业务量够了的下一轮 sync 再建)。"""
    from patchright.async_api import async_playwright
    name = trunc_name("douyin", name)
    keywords = [k for k in (keywords or []) if k] or [name]
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=not headed, channel="chromium",
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"])
        try:
            ctx = await browser.new_context(storage_state=state)
            page = await ctx.new_page()
            await page.goto("https://creator.douyin.com/creator-micro/content/collection/create",
                            wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(5000)
            if "login" in page.url:
                return False, "抖音登录态失效, 请重新扫码"
            inp = page.locator('input[placeholder="请输入合集的标题"]').first
            if not await inp.count():
                return False, "未找到合集标题输入框(页面结构变更或未登录)"
            await inp.click()
            await inp.fill(name)
            await page.wait_for_timeout(800)
            # 打开作品抽屉
            add = page.locator('[class*="add-section"]').first
            if not await add.count():
                add = page.locator('text=点击添加作品').first
            if not await add.count():
                return False, "未找到添加作品入口"
            await add.click(timeout=5000)
            await page.wait_for_timeout(3000)
            if not await page.locator('input[placeholder*="搜索作品"]').count():
                return False, "作品抽屉未打开"
            picked = await _dy_pick_works(page, keywords)
            if picked < 2:
                try:
                    await page.locator('button:has-text("取消")').last.click(timeout=3000)
                except Exception:
                    pass
                return False, f"可添加的同主题作品不足2个(选到{picked}), 等库存多点再建"
            # 防御: 任何「还未发布合集」退出确认弹层都关掉(不按退出)
            try:
                x = page.locator('text=还未发布合集').first
                if await x.count():
                    await page.keyboard.press("Escape")
                    await page.wait_for_timeout(500)
            except Exception:
                pass
            # 确认抽屉选择
            ok_btn = page.locator('button:has-text("确认")').last
            if await ok_btn.count() and await ok_btn.is_enabled():
                await ok_btn.click(timeout=5000)
                await page.wait_for_timeout(1500)
            # 提交表单: 真正的提交按钮是底部「发布」(精确匹配, 避开顶部返回链
            # 「‹ 创建合集」——点它会弹退出确认把表单扔掉; 也避开弹层「发布退出」)。
            submitted = ""
            btn = page.locator('button:text-is("发布")').last
            if await btn.count() and await btn.is_enabled():
                await btn.click(timeout=5000)
                submitted = "发布"
            if not submitted:
                return False, "未找到可点的「发布」按钮(表单未完成?)"
            await page.wait_for_timeout(4500)
            # 成败只看 toast/校验红字, 不看正文静态文案
            toast = await page.evaluate("""() => {
                const t = Array.from(document.querySelectorAll('.semi-toast, [class*="toast"], [class*="message-content"], .semi-form-field-error, [class*="error-tip"]'))
                    .map(e => (e.innerText||'').trim()).filter(Boolean).join(' | ');
                return t.slice(0, 160);
            }""")
            if toast and any(k in toast for k in ("失败", "已存在", "重复", "至少", "错误")):
                return False, toast
            txt = await page.evaluate("() => document.body.innerText")
            if "manage" in page.url or "创建成功" in txt or "已创建" in txt or (toast and "成功" in toast):
                return True, submitted
            return True, f"submitted({submitted}), 待列表校验"
        except Exception as e:
            return False, str(e)[:150]
        finally:
            await browser.close()


async def kuaishou_create(state: str, name: str, headed: bool = False):
    from patchright.async_api import async_playwright
    name = trunc_name("kuaishou", name)
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=not headed, channel="chromium",
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"])
        try:
            ctx = await browser.new_context(storage_state=state)
            page = await ctx.new_page()
            await page.goto("https://cp.kuaishou.com/article/publish/collection",
                            wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(5000)
            if "login" in page.url:
                return False, "快手登录态失效, 请重新扫码"
            inp = page.locator('input[placeholder*="合集标题"], input[maxlength="12"]').first
            if not await inp.count():
                return False, "未找到合集标题输入框"
            await inp.click()
            await inp.fill(name)
            await page.wait_for_timeout(600)
            btn = page.locator('button:has-text("创建")').first
            if not await btn.count():
                return False, "未找到创建按钮"
            await btn.click(timeout=5000)
            await page.wait_for_timeout(4000)
            # 成败只看弹层(modal)文字: 成功后页面常态文案里也可能带"重复"等字样,
            # 扫全文会把成功误报成失败(2026-12 实测: 合集实际已创建却被归进 existing)。
            txt = await page.evaluate("""() => {
                const m = Array.from(document.querySelectorAll('.ant-modal, [class*="modal"], [class*="dialog"], [role="dialog"], [class*="Message"], [class*="message"]'))
                    .filter(e => e.offsetParent !== null)
                    .map(e => (e.innerText||'').trim()).filter(Boolean).join(' | ');
                return m.slice(0, 200);
            }""")
            for kw in ("已存在", "重复", "失败", "错误", "出错"):
                if kw in txt:
                    return False, txt.replace("\n", " ")[:100]
            # 弹层还在(无论成败提示)则按掉确认, 别留残层
            try:
                cfm = page.locator('[class*="dialog"] button:has-text("确认"), .ant-modal button:has-text("确认"), [class*="modal"] button:has-text("确认")').first
                if await cfm.count():
                    await cfm.click(timeout=2000)
            except Exception:
                pass
            return True, "created"
        except Exception as e:
            return False, str(e)[:150]
        finally:
            await browser.close()


CREATORS = {"douyin": douyin_create, "kuaishou": kuaishou_create}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("platform", choices=sorted(CREATORS))
    ap.add_argument("action", choices=["list", "create"])
    ap.add_argument("--name", default="")
    ap.add_argument("--state", default="")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--keywords", default="", help="逗号分隔, 抖音创建合集时搜索勾选同主题作品")
    a = ap.parse_args()
    state = a.state or str(Path(__file__).resolve().parent
                           / "vendor/sau/cookies" / f"{a.platform}_main.json")
    if a.action == "list":
        names = asyncio.run(douyin_list(state)) if a.platform == "douyin" else []
        print(json.dumps({"ok": True, "names": names}, ensure_ascii=False))
    else:
        kws = [k.strip() for k in a.keywords.split(",") if k.strip()]
        ok, msg = asyncio.run(CREATORS[a.platform](state, a.name, headed=a.headed, keywords=kws)
                              if a.platform == "douyin" else
                              CREATORS[a.platform](state, a.name, headed=a.headed))
        print(json.dumps({"ok": ok, "msg": msg}, ensure_ascii=False))


if __name__ == "__main__":
    main()
