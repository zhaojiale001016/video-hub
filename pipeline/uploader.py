"""biliup-rs 投稿封装：转载投稿(copyright=2 + source链接)。"""
import hashlib
import json
import logging
import re
import shutil
import subprocess
import time
import urllib.parse
from pathlib import Path

import httpx

from . import config as C
from . import errfmt
from . import jobctl
from .db import DB

log = logging.getLogger("uploader")


class PublishError(Exception):
    pass


def _bin(cfg: dict) -> str:
    """biliup 二进制: 配置项 > bin/biliup|biliup.exe(Windows) > PATH。"""
    if p := C.get_setting(cfg, "biliup_bin"):
        return C.abs_path(cfg, p)
    for c in ("bin/biliup", "bin/biliup.exe"):
        f = C.abs_path(cfg, c)
        if Path(f).exists():
            return f
    return shutil.which("biliup") or C.abs_path(cfg, "bin/biliup")


def _cookie(cfg: dict) -> str:
    return C.abs_path(cfg, C.get_setting(cfg, "biliup_cookie", "data/cookies.json"))


def _delete_files(item: dict, db=None):
    """删除条目本地文件(视频+封面+字幕整目录)，DB记录保留用于去重。
    目录护栏: 只整删 download_dir/<id>/ 约定布局; 非常规路径只删文件本身,
    防 file_path 异常时 rmtree 误删父目录。
    传 db 时同步清空路径字段——否则库里留着悬空路径, 前端按"有文件"渲染,
    封面编辑/补投/预览全部对不存在的文件操作。"""
    try:
        import shutil
        fp = item.get("file_path")
        if fp:
            parent = Path(fp).parent
            if parent.name == str(item.get("id")):
                # clips/ 里是母素材衍生的独立剪辑资产, 不随发布文件清理;
                # 其余 video/cover/subtitle 临时产物仍整清
                for child in parent.iterdir() if parent.exists() else []:
                    if child.name == "clips":
                        continue
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        child.unlink(missing_ok=True)
                try:
                    cdir = parent / "clips"
                    if cdir.is_dir() and not any(cdir.iterdir()):
                        cdir.rmdir()
                    parent.rmdir()          # 没有 clips 时保持旧行为: 整目录消失
                except OSError:
                    pass
            else:
                Path(fp).unlink(missing_ok=True)
    except OSError:
        pass
    if db is not None and item.get("id"):
        db.update(item["id"], file_path="", cover_path="",
                  cover_portrait_path="", subtitle_path="")
        for k in ("file_path", "cover_path", "cover_portrait_path", "subtitle_path"):
            item[k] = ""


def _to_bytes(v: str, unit: str) -> float:
    return float(v) * {"B": 1, "KiB": 2**10, "MiB": 2**20, "GiB": 2**30,
                       "TiB": 2**40, "KB": 1e3, "MB": 1e6, "GB": 1e9}.get(unit, 1)


def check_daily_limit(db: DB, cfg: dict, item_id: int = 0):
    limit = int(C.get_setting(cfg, "daily_upload_limit", 3))
    done = db.published_today()
    if item_id and done and db.is_published_today(item_id):
        done -= 1          # 补投已计入今日额度的同一条目, 不重复占名额
    if done >= limit:
        raise PublishError(f"已达每日投稿上限 {done}/{limit}")


def effective_copyright(item: dict, cfg: dict) -> int:
    """条目值 > 全局默认 > 1。1=自制(可参加活动) 2=转载(需source,禁活动)。"""
    return int(item.get("copyright")
               or C.get_setting(cfg, "default_copyright", 1) or 1)


_BILI_HELP: dict[str, str] = {}


_BILI_PRIVATE_HINT = ("当前 biliup 不支持 --is-only-self(仅自己可见), 已拒投B站腿(未发出); "
                      "请升级 biliup 到带该参数的版本")


def _bili_private_args(cfg: dict) -> list[str] | None:
    """B站「仅自己可见」投稿参数; 二进制不支持时返回 None(调用方拒投该腿)。
    老版 biliup 只有 --extra-fields 可塞 is_only_self, 但社区有不生效的报告——
    不生效=私密稿被公开发出, 所以不走这条不可靠的路。按 upload --help 探测, 每个二进制只探一次。"""
    b = _bin(cfg)
    if b not in _BILI_HELP:
        try:
            _BILI_HELP[b] = subprocess.run([b, "upload", "--help"], capture_output=True,
                                           text=True, timeout=15).stdout or ""
        except Exception:
            _BILI_HELP[b] = ""
    return ["--is-only-self", "1"] if "--is-only-self" in _BILI_HELP[b] else None


def _bili_verify_private(cfg: dict, bvid: str) -> bool | None:
    """投稿后回读稿件详情(biliup show)核对 is_only_self: True=确认私密 False=B站记录为公开
    None=没读到(网络/老版无 show)。参数被服务端忽略时稿件会公开, 必须回读而不是信命令行。"""
    try:
        out = subprocess.run([_bin(cfg), "-u", _cookie(cfg), "show", bvid],
                             capture_output=True, text=True, timeout=60).stdout or ""
    except Exception:
        return None
    m = re.search(r'"is_only_self"\s*:\s*(\d+)', out)
    return None if not m else m.group(1) == "1"


def _should_delete(item: dict, cfg: dict) -> bool:
    """发布后是否删本地文件: 片库分集默认保留(series_keep_files), 其余跟 delete_after_publish。"""
    if not C.get_setting(cfg, "delete_after_publish", True):
        return False
    from . import series
    return not (series.is_series(item) and series.keep_files(cfg))


def build_upload_cmd(item: dict, cfg: dict) -> list[str]:
    from . import pmeta
    pv = pmeta.variant(item, "bilibili")
    tags = pv["tags"]
    cr = effective_copyright(item, cfg)
    cmd = [_bin(cfg), "-u", _cookie(cfg), "upload", item["file_path"],
           "--copyright", str(cr),
           "--tid", str(item.get("tid") or 21),
           "--title", (pv.get("title") or "")[:80],
           "--desc", (pv.get("desc") or "")[:1500],
           "--tag", ",".join(tags[:12]),
           "--submit", C.get_setting(cfg, "submit_api", "app")]
    if cr == 2:
        cmd += ["--source", item.get("source_url") or ""]
    if pv.get("cover_path") and pv.get("cover_mode") != "auto":
        cmd += ["--cover", pv["cover_path"]]
    # 转载稿(copyright=2)不支持活动(B站 code 21071); 自制稿才传 mission-id
    from . import multipub
    private = multipub.is_private(item)
    if private:
        pa = _bili_private_args(cfg)
        if pa is None:
            raise PublishError(_BILI_PRIVATE_HINT)
        cmd += pa
    if cr == 1 and item.get("mission_id") and not private:
        cmd += ["--mission-id", str(item["mission_id"])]
    dtime = pv.get("dtime") or item.get("dtime")
    # 过期/临期 dtime(重试时原计划已过点)不再传给 biliup, 直接即时发;
    # 否则 B站 API 拒绝会让该稿永远投不出
    if dtime and dtime > __import__("time").time() + 600:
        cmd += ["--dtime", str(dtime)]
    return cmd


def selected_platforms(item: dict) -> set | None:
    """发布目标集合: pub_platforms="" → None(全部, 含B站);
    列表 → 勾选的子集, 可不含 bilibili(只发多平台)。
    空列表 → 用户一个平台都没勾。"""
    sel = (item.get("pub_platforms") or "").strip()
    if not sel:
        return None
    try:
        return set(json.loads(sel))
    except Exception:
        return None


def required_platforms(item: dict, cfg: dict) -> set:
    """实际需要投递成功的平台: 勾选 ∩ 可投递(B站 + 已启用的多平台)。
    勾选但未启用的平台不计入(无法投递, 不应阻塞清理)。"""
    from . import multipub
    sel = selected_platforms(item)
    deliverable = {"bilibili"} | set(multipub.enabled_platforms(cfg))
    if multipub.is_private(item):       # 私密稿: 没有私密能力的平台不算目标(不投, 也不算欠投)
        deliverable = {p for p in deliverable if multipub.supports_private(p)}
    return deliverable if sel is None else (set(sel) & deliverable)


def all_selected_done(item: dict, cfg: dict, res: dict | None = None) -> bool:
    """所有勾选平台是否都已成功(extra_pub ok:true / 有 bvid)。
    res 传入时优先于条目里的 extra_pub(本轮回写前判断用)。"""
    if res is None:
        try:
            res = json.loads(item.get("extra_pub") or "{}")
        except Exception:
            res = {}
    done = {p for p, r in res.items() if r.get("ok") is True}
    if item.get("bvid"):
        done.add("bilibili")
    req = required_platforms(item, cfg)
    return bool(req) and req <= done


def _leg_record(r: dict) -> dict:
    """一条平台腿的结果 → extra_pub 里存的精简记录。"""
    return {"ok": r["ok"], "name": r["name"],
            **({"msg": r["msg"][-200:]} if not r["ok"] else {}),
            # 封面守卫结论: true=确认设上 false=没设上; 缺键=未知
            **{k: r[k] for k in ("cover", "cover_msg") if k in r}}


def _extra_results(item: dict, extra: list[dict]) -> str:
    return json.dumps({r["platform"]: _leg_record(r) for r in extra},
                      ensure_ascii=False)


def _leg_saver(item_id: int, db: DB, results: dict):
    """返回 on_result 回调: 每条腿出结果立即写 extra_pub + 记一行尝试历史。
    全部投完再统一写的话, 进程死在中途 = 前面已成功的平台没账 → 重试重复发稿。"""
    def save(r: dict):
        results[r["platform"]] = _leg_record(r)
        db.update(item_id, extra_pub=json.dumps(results, ensure_ascii=False))
        db.add_attempt(item_id, r["platform"], r["ok"],
                       "" if r["ok"] else r.get("msg", ""), r.get("cover"))
    return save


def publish(item_id: int, cfg: dict, db: DB, dry_run: bool = False,
            force: bool = False) -> str:
    """投稿一个 ready 条目，成功返回 bvid(未投B站则返回"")。force=True 跳过撞稿预检。
    pub_platforms 圈定发布目标: 不含 bilibili → 只投多平台, 与B站流程完全解耦。
    任务被终止/跳过时: 开投前直接停(状态不动); 已开投的腿等它落账, 剩余腿不再起——
    有腿成功照常记 published(其余待补投), 一条都没成则原样留在 ready。"""
    jobctl.checkpoint(item_id)
    with jobctl.shield_scope():
        ret = _publish(item_id, cfg, db, dry_run, force)
    jobctl.clear_skip()
    return ret


def _publish(item_id: int, cfg: dict, db: DB, dry_run: bool, force: bool) -> str:
    item = db.get(item_id)
    if not item:
        raise PublishError(f"item {item_id} not found")
    if item.get("status") not in ("ready", "failed", "published"):
        raise PublishError(f"status={item.get('status')} 不可投稿(需 ready)")
    if not item.get("file_path"):
        raise PublishError("缺少视频文件")
    # 存量黑封面补救: 封面缺失/过暗(视频首帧黑屏类) → 发布前智能抽帧重生成(横+竖)
    from . import downloader as _dl
    cp = item.get("cover_path") or ""
    if _dl.cover_policy(cfg, item.get("line")) == "manual":
        # 手动封面线: 不替用户抽帧。没封面就拦下, 有封面(哪怕偏暗)尊重用户选择
        if not cp or not Path(cp).exists():
            raise PublishError("该内容线封面策略为「手动」, 请先在封面面板上传或选一帧再发布")
    elif not cp or not Path(cp).exists() \
            or 0 <= _dl._frame_luminance(Path(cp)) < 20 \
            or 0 < _dl._cover_width(Path(cp)) < 480:
        item_dir = Path(item["file_path"]).parent
        upd = _dl.build_covers(item["file_path"], item, cfg, item_dir)
        if upd:
            db.update(item_id, **upd)
            item.update(upd)
            log.info("#%s 封面过暗/缺失, 发布前已智能抽帧重生成", item_id)
    sel = selected_platforms(item)
    if sel is not None and not sel:
        raise PublishError("未勾选任何发布平台")
    # 重试去重: extra_pub 里已成功的平台不再重投(防视频号/快手重复稿件)
    try:
        prev = json.loads(item.get("extra_pub") or "{}")
    except Exception:
        prev = {}
    done = {p for p, r in prev.items() if r.get("ok") is True}
    if item.get("bvid"):
        done.add("bilibili")
    from . import multipub
    from . import series as _series
    private = multipub.is_private(item)
    in_series = _series.is_series(item)
    if in_series:
        item["_collection"] = ((db.get_series(item["series_id"]) or {}).get("collection") or "").strip()
    collection_name = ""
    if in_series:
        collection_name = item.get("_collection") or ""
    else:
        # 非片库条目: 智能归集(规则/标题前缀/线级兜底)。sau 各腿发布时按名勾选,
        # 空串=不归集。私密稿也照常算(对 sau 无副作用), 仅B站侧跳过私密挂载。
        # 存局部变量: missions 分支会重取 item, 发布前再断言回 _collection。
        from . import collections as _coll
        if _coll.enabled(cfg):
            collection_name = _coll.classify(item, cfg)
    item["_collection"] = collection_name
    enabled_multi = multipub.enabled_platforms(cfg)
    want_bili = (sel is None or "bilibili" in sel) and "bilibili" not in done
    base = enabled_multi if sel is None else [p for p in sel if p != "bilibili"]
    multi_wanted = {p for p in base if p in enabled_multi and p not in done}
    if private:
        # 私密稿只走有私密能力的平台: 其余平台直接不进目标(publish_to 里还有一道拒投兜底)
        dropped = {p for p in multi_wanted if not multipub.supports_private(p)}
        multi_wanted -= dropped
        if dropped and not multi_wanted and not want_bili and not done:
            raise PublishError("勾选的平台都不支持「仅自己可见」: "
                               + "、".join(multipub.PLATFORMS.get(p, p) for p in sorted(dropped)))

    if not want_bili and not multi_wanted:
        # 勾选平台全部已成功过 → 只补状态不重投;
        # 但 done 为空说明勾的是未启用/未知平台(零腿成功) → 拒绝, 防误标 published 丢文件
        if not done:
            raise PublishError("勾选的平台均未启用或未知，无成功投递腿")
        db.mark_published(item_id, item.get("bvid") or "", "全部平台已投递(去重)")
        if _should_delete(item, cfg):
            _delete_files(item, db)
        return item.get("bvid") or ""

    # —— 条目级拦截(全平台腿生效, 不只B站; 已有成功腿=内容已审过, 补投不重检) ——
    # 片库分集免同名自查: 「剧名 S01E01/E02」天生高度相似, 查了整季只能发一集
    if item.get("title") and not done and not in_series:
        from . import precheck as _pc
        for dup in db.list_items(status="published", limit=1000):
            t = dup.get("title") or ""
            if t and (t == item["title"]
                      or _pc._collision_sim(t, item["title"]) >= 0.9):
                raise PublishError(
                    f"标题与已发布 #{dup['id']} 高度相似(全平台拦截), 请改标题或跳过")
    if not in_series:               # 片库分集手动私密上传, 不占也不受公开投稿日限额
        check_daily_limit(db, cfg, item_id)  # 全局限额: sau-only 稿件同样受控
    # 本地原创稿不做撞稿预检: 它防的是"搬别人搬过的稿", 拿自己的原创标题去搜
    # 只会被别人的相似标题误拦(≥autoskip 还会自动删文件)。同名自查上面照常生效
    if not force and not done and item.get("platform") != "local":      # 撞稿预检: 各目标平台逐平台搜
        from . import precheck
        hit = precheck.check_collision(
            cfg, item, db=db, targets=required_platforms(item, cfg),
            threshold=C.get_setting(cfg, "precheck_threshold", 0.72))
        if hit:
            hp = hit.get("platform", "")
            msg = (f"撞稿[{hp}]"
                   f"(相似度{hit['sim']:.0%}): {hit['bvid']} "
                   f"《{hit['title']}》@{hit['author']}")
            high = hit["sim"] >= C.get_setting(cfg, "precheck_autoskip", 0.85)
            # 逐腿拦截: 撞车检测只比对该平台自家语料(B站有≠抖音有), 命中只废
            # 命中平台那条腿, 不株连其他平台腿。被拦腿写进 prev 随 merged 落账——
            # 自然避开"未勾选"占位覆盖, 重试(非强制)再检再拦, 强制发跳过预检是逃生门
            targeted = ({"bilibili"} if want_bili else set()) | multi_wanted
            if hp not in targeted:
                log.info("#%s %s —— 命中平台不在本次投递目标, 忽略", item_id, msg)
                hit = None
            else:
                if hp == "bilibili":
                    want_bili = False
                else:
                    multi_wanted = multi_wanted - {hp}
                prev[hp] = {"ok": False, "msg": f"{msg} —— 撞稿拦截本腿"
                                              + ("(高度相似)" if high else ""),
                            "collision": True, "sim": round(hit["sim"], 3)}
                if not want_bili and not multi_wanted:
                    if high:
                        # 高度相似且全部目标腿都撞了才配 autoskip+清理
                        # (单平台投放场景的主要保护; 多平台稿件至少留其他腿生机)
                        db.set_status(item_id, "skipped",
                                      fail_reason=f"{msg} —— 已自动清理")
                        db.update(item_id, extra_pub=json.dumps(prev, ensure_ascii=False))
                        _delete_files(item, db)
                        raise PublishError(f"{msg} —— 全部目标平台撞稿, 已自动跳过+删除文件")
                    db.update(item_id, extra_pub=json.dumps(prev, ensure_ascii=False))
                    raise PublishError(f"{msg} —— 目标平台全部撞稿拦截, 确认非重复后「强制发」")
                log.warning("#%s %s —— 仅拦截 %s 腿, 其余平台照常投递", item_id, msg, hp)

    if not want_bili:
        if dry_run:
            return "DRY: sau-only " + ",".join(sorted(multi_wanted))
        merged = dict(prev)
        merged.setdefault("bilibili", {"ok": None, "name": "B站", "msg": "未勾选"})
        item["_collection"] = item.get("_collection") or collection_name
        extra = multipub.publish_all(item, cfg, allow=multi_wanted,
                                     on_result=_leg_saver(item_id, db, merged))
        cut = jobctl.stop_requested() and multi_wanted - {r["platform"] for r in extra}
        if cut and not any(r["ok"] for r in extra):
            from . import progress as _prog
            _prog.clear(item_id)
            jobctl.raise_stop()         # 被终止且没有腿成功: 不判失败, 原样留队
        if not extra:
            raise PublishError("未启用任何已勾选的发布平台")
        db.update(item_id, extra_pub=json.dumps(merged, ensure_ascii=False))
        for r in extra:
            log.info("item %s → %s: %s", item_id, r["name"],
                     "OK" if r["ok"] else r["msg"][-120:])
        from . import progress as _prog
        _prog.clear(item_id)
        # B站合集补挂: sau-only 路径不经过B站腿, 但补投场景常带历史 bvid——
        # 在这里挂载(无合集自动建), 与主路径同一语义: best-effort 只记账。
        if item.get("bvid") and not private and collection_name and not in_series \
                and not (((merged.get("bilibili") or {}).get("collection") or {}).get("ok")):
            from . import collections as _coll
            if _coll.enabled(cfg):
                cr2 = _coll.bili_assign(item, cfg, collection_name, item["bvid"])
                merged.setdefault("bilibili", {"ok": None, "name": "B站"})["collection"] = cr2
                db.update(item_id, extra_pub=json.dumps(merged, ensure_ascii=False))
                log.info("item %s B站合集「%s」(sau-only): %s", item_id, cr2.get("name"),
                         "已归集" if cr2.get("ok") else "未归集-" + str(cr2.get("msg", ""))[:80])
        if any(r["ok"] for r in extra):
            db.mark_published(item_id, item.get("bvid") or "", "仅多平台投递")
            if _should_delete(item, cfg) \
                    and all_selected_done(item, cfg, merged):
                _delete_files(item, db)
            return item.get("bvid") or ""
        if done:  # 已有成功平台(如B站/抖音已发): 保持 published 不回退, 腿失败只记账
            raise PublishError("本轮重试平台全部失败(已有成功平台, 保持 published)")
        db.set_status(item_id, "failed", fail_reason="多平台投递全部失败")
        raise PublishError("多平台投递全部失败")
    cr = effective_copyright(item, cfg)
    results = dict(prev)
    # B站域前置校验: 阻断只记B站失败, 不拦截其他勾选平台
    bili_block = None
    if cr == 2 and not item.get("source_url"):
        bili_block = "转载投稿必须有 source_url"
    elif private and _bili_private_args(cfg) is None:
        bili_block = _BILI_PRIVATE_HINT

    from . import progress
    bvid, out = "", ""
    if bili_block:
        if dry_run:
            return "DRY: B站域阻断: " + bili_block
        results["bilibili"] = {"ok": False, "name": "B站", "msg": bili_block[:200]}
        log.warning("item %s B站域阻断(其余平台照常): %s", item_id, bili_block)
    else:
        # 自制稿(1)才允许参加活动: 转载稿B站 code 21071 拒收
        if cr == 1 and not item.get("mission_id") and not private:   # 私密稿不参加活动
            from . import missions
            m = missions.pick_mission(cfg, item.get("line", ""), item)
            if m:
                tags = json.loads(item.get("tags") or "[]")
                if m.get("tag") and m["tag"] not in tags and len(tags) < 12:
                    tags.append(m["tag"])
                db.update(item_id, mission_id=m["mission_id"],
                          tags=json.dumps(tags, ensure_ascii=False))
                item = db.get(item_id)
                log.info("item %s → mission %s(%s)", item_id, m["name"], m["mission_id"])

        cmd = build_upload_cmd(item, cfg)
        if dry_run:
            return "DRY: " + " ".join(cmd)

        # Popen 流式读输出: biliup 进度条(\r刷新)逐段解析成上传百分比
        import time as _t
        progress.set_stage(item_id, "上传中", 0, "启动 biliup")
        jobctl.shield_enter()       # B站腿从开传到结果落账不可打断(强制终止除外)
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="ignore")
        parts, last, t0 = [], "", _t.time()
        # 上传时限按体积放宽: 基础 1 小时, 每 GB 再加半小时(整集剧 2~4GB 在慢上行下 1 小时传不完)
        try:
            up_limit = 3600 + Path(item["file_path"]).stat().st_size / (1 << 30) * 1800
        except OSError:
            up_limit = 3600
        try:
            import codecs as _cd
            import os as _os
            import select as _sel
            fd = proc.stdout.fileno()
            dec = _cd.getincrementaldecoder("utf-8")("replace")
            while True:
                if _t.time() - t0 > up_limit:
                    proc.kill()
                    break
                # select 轮询: biliup 静默挂死时 read(1) 会永久阻塞,
                # 这里每分钟醒一次让时限真正生效
                r, _, _ = _sel.select([fd], [], [], 60)
                if not r:
                    continue
                b = _os.read(fd, 1)
                if not b:
                    break
                ch = dec.decode(b)
                last += ch
                if ch in "\r\n":
                    parts.append(last)
                    frag = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", last).strip()
                    last = ""
                    m = re.search(r"([\d.]+)\s*([KMGT]i?B)\s*/\s*([\d.]+)\s*([KMGT]i?B)", frag)
                    mp = re.search(r"([\d.]+)\s*%", frag)
                    if m:
                        pct = _to_bytes(m.group(1), m.group(2)) / max(
                            _to_bytes(m.group(3), m.group(4)), 1)
                        progress.set_stage(
                            item_id, "上传中", pct,
                            f"共{_to_bytes(m.group(3), m.group(4))/1e6:.0f}MB")
                    elif mp:
                        progress.set_stage(item_id, "上传中",
                                           float(mp.group(1)) / 100, frag[-60:])
                    elif len(frag) > 4 and "{" not in frag:
                        progress.set_stage(item_id, "上传中", None, frag[-60:])
            proc.wait()
            out = ("".join(parts) + last)
        finally:
            progress.clear(item_id)
        log.info("biliup out: %s", out[-2000:])

        m = re.search(r"BV1[A-Za-z0-9]{9}", out)
        if proc.returncode == 0 and m:
            bvid = m.group(0)
            results["bilibili"] = {"ok": True, "name": "B站", "bvid": bvid}
            if private:
                # 私密回读: False 时稿件已公开在线上, 只能醒目记账让用户立刻去处理
                pv_ok = _bili_verify_private(cfg, bvid)
                if pv_ok is not None:
                    results["bilibili"]["private"] = pv_ok
                if pv_ok is False:
                    results["bilibili"]["msg"] = "B站未按「仅自己可见」收稿, 稿件当前公开! 请立即到稿件管理改为仅自己可见或删除"
                    log.error("item %s %s 私密回读失败: is_only_self=0", item_id, bvid)
        else:
            results["bilibili"] = {"ok": False, "name": "B站",
                                   "msg": errfmt.summarize(out[-1500:])}
        # B站腿结果立即落盘(含 bvid): 后面多平台腿还要跑很久, 进程死在其间
        # 不能丢 B站已成功的账——否则重试会再投一遍 B站
        db.update(item_id, extra_pub=json.dumps(results, ensure_ascii=False),
                  **({"bvid": bvid} if bvid else {}))
        db.add_attempt(item_id, "bilibili", bool(bvid),
                       "" if bvid else results["bilibili"]["msg"])
        jobctl.shield_leave()

    # 多平台投递: 无论B站成败, 剩余勾选平台照常执行
    extra = []
    if multi_wanted:
        item["_collection"] = item.get("_collection") or collection_name
        try:
            extra = multipub.publish_all(item, cfg, allow=multi_wanted,
                                         on_result=_leg_saver(item_id, db, results))
            if extra:
                for r in extra:
                    log.info("item %s → %s: %s", item_id, r["name"],
                             "OK" if r["ok"] else r["msg"][-120:])
        except Exception as e:
            log.warning("multipub error: %s", e)
    # B站合集归集: bvid 确认后 best-effort 挂载(无合集自动建+封面复用)。
    # 必须在最终 extra_pub 落盘前做, 结果一并记账; 失败只影响 collection 字段, 不动发布结论。
    final_bvid = bvid or item.get("bvid") or ""
    bili_leg = results.get("bilibili") or {}
    if final_bvid and not private and collection_name and not in_series \
            and not (bili_leg.get("collection") or {}).get("ok"):
        from . import collections as _coll
        if _coll.enabled(cfg):
            cr = _coll.bili_assign(item, cfg, collection_name, final_bvid)
            results.setdefault("bilibili", {"ok": bool(final_bvid), "name": "B站"})["collection"] = cr
            log.info("item %s B站合集「%s」: %s", item_id, cr.get("name"),
                     "已归集" if cr.get("ok") else "未归集-" + str(cr.get("msg", ""))[:80])
    db.update(item_id, extra_pub=json.dumps(results, ensure_ascii=False))
    progress.clear(item_id)   # multipub 各阶段进度兜底清理

    if not bvid and not any(r["ok"] for r in extra) and jobctl.stop_requested() \
            and multi_wanted - {r["platform"] for r in extra}:
        jobctl.raise_stop()     # 被终止时还有腿没投且没有腿成功: 不判失败, 原样留队
    if bvid or any(r["ok"] for r in extra):
        db.mark_published(item_id, bvid or item.get("bvid") or "",
                          out[-1000:] if bvid else "多平台投递成功(B站未成功)")
        if results.get("bilibili", {}).get("private") is False:
            db.update(item_id, fail_reason=results["bilibili"]["msg"])
        if _should_delete(item, cfg) \
                and all_selected_done(item, cfg, results):
            _delete_files(item, db)
        return bvid or item.get("bvid") or ""
    if done:  # 历史已有平台成功, 保持 published 不回退
        raise PublishError("本轮重试平台全部失败(已有成功平台, 保持 published)")
    db.set_status(item_id, "failed", fail_reason="全部勾选平台投递失败")
    raise PublishError(
        f"投稿失败: B站={results.get('bilibili',{}).get('msg','')[:200]} "
        + "; ".join(f"{r['name']}={r['msg'][-100:]}" for r in extra if not r["ok"]))


def collect_bili_metrics(cfg: dict, db: DB, fresh_hours: int = 72,
                         window_days: int = 30) -> list[dict]:
    """周期快照采集B站稿件指标(与一次性存活校验解耦):
    fresh_hours 内的新稿由调用方高频调用, window_days 外的老稿不再追踪。
    公共 view API 无登录成本, 每次快照存 post_metrics 供趋势/选题分析。"""
    import httpx
    from . import missions
    headers = missions._headers(cfg)
    now = int(time.time())
    cutoff = now - window_days * 86400
    items = [it for it in db.list_items(status="published", limit=2000)
             if it.get("bvid") and (it.get("published_at") or it.get("updated_at") or 0) >= cutoff]
    out = []
    for it in items:
        try:
            r = httpx.get("https://api.bilibili.com/x/web-interface/view",
                          params={"bvid": it["bvid"]}, headers=headers, timeout=15)
            body = r.json()
        except Exception as e:
            log.warning("metrics %s failed: %s", it["bvid"], e)
            continue
        if body.get("code") != 0:
            continue
        st = (body.get("data") or {}).get("stat") or {}
        stats = {k: int(st[k]) for k in ("view", "like", "coin", "favorite",
                                         "reply", "danmaku", "share")
                 if isinstance(st.get(k), (int, float))}
        if stats:
            db.add_metric(it["id"], "bilibili", stats)
            db.update(it["id"], stats=json.dumps({**stats, "t": now}))
            out.append({"id": it["id"], "bvid": it["bvid"], **stats})
    return out


def verify_published(cfg: dict, db: DB, max_age: int = 86400) -> list[dict]:
    """核对已发稿件在B站的存活状态。下架/退回的标 fail_reason。
    每条每 max_age 秒复核一次。"""
    import httpx
    from . import missions
    headers = missions._headers(cfg)  # 带 buvid3 防 412 风控
    out = []
    for it in db.published_unverified(max_age):
        bvid = it.get("bvid")
        # 私密稿对公共 view API 恒为 -404, 走下面的复核会被误判成"已下架"
        if not bvid or it.get("series_id") or it.get("visibility") == "private":
            db.mark_verified(it["id"])   # 仅多平台投递的条目没有bvid, 无需B站复核
            continue
        try:
            r = httpx.get("https://api.bilibili.com/x/web-interface/view",
                          params={"bvid": bvid}, headers=headers, timeout=15)
            body = r.json()
            code = body.get("code")
        except Exception as e:
            log.warning("verify %s failed: %s", bvid, e)
            continue
        if code == 0:
            db.mark_verified(it["id"])
            # 数据回流: 同一接口顺带返回播放/点赞等, 存下来看哪类标题封面有效
            st = (body.get("data") or {}).get("stat") or {}
            stats = {k: int(st[k]) for k in ("view", "like", "coin", "favorite",
                                             "reply", "danmaku", "share")
                     if isinstance(st.get(k), (int, float))}
            if stats:
                db.update(it["id"], stats=json.dumps({**stats, "t": int(time.time())}))
                try:
                    db.add_metric(it["id"], "bilibili", stats)
                except Exception:
                    pass
            out.append({"id": it["id"], "bvid": bvid, "alive": True, **stats})
        elif code in (-404, 62002, 62004):
            db.mark_verified(it["id"],
                             fail_reason="稿件已下架/审核未通过，本地文件可能已清理")
            out.append({"id": it["id"], "bvid": bvid, "alive": False, "code": code})
        else:
            db.mark_verified(it["id"])
            out.append({"id": it["id"], "bvid": bvid, "alive": None, "code": code})
    return out


def login(cfg: dict):
    """交互式扫码登录（在终端跑），写 cookies.json。"""
    subprocess.call([_bin(cfg), "-u", _cookie(cfg), "login"])


# ── B站 TV 扫码登录(Web 版, 不依赖 biliup 二进制/终端) ──
# 与 biliup-rs 登录同一套 BiliTV 接口, 产出的 cookies.json 格式完全兼容
_TV_APPKEY = "4409e2ce8ffd12b8"
_TV_SECKEY = "59b43e04ad6965f34319062b478f83dd"
_TV_UA = {"User-Agent": "Mozilla/5.0 BiliTV/1.0"}


def _tv_sign(p: dict) -> str:
    return hashlib.md5(
        (urllib.parse.urlencode(sorted(p.items())) + _TV_SECKEY).encode()
    ).hexdigest()


def qr_login_start(cfg: dict) -> dict:
    """生成登录二维码: 返回 {url(二维码内容), auth_code}。"""
    body = {"appkey": _TV_APPKEY, "local_id": "0", "ts": int(time.time())}
    body["sign"] = _tv_sign(body)
    d = httpx.post(
        "https://passport.bilibili.com/x/passport-tv-login/qrcode/auth_code",
        data=body, headers=_TV_UA, timeout=10).json()
    if d.get("code") != 0 or not (d.get("data") or {}).get("auth_code"):
        raise RuntimeError(f"二维码生成失败: {d.get('message', d)}")
    return {"url": d["data"]["url"], "auth_code": d["data"]["auth_code"]}


def qr_login_poll(cfg: dict, auth_code: str) -> dict:
    """轮询扫码结果: waiting|scanned|expired|done|error。成功即写 cookies.json。"""
    body = {"appkey": _TV_APPKEY, "local_id": "0", "ts": int(time.time()),
            "auth_code": auth_code}
    body["sign"] = _tv_sign(body)
    d = httpx.post(
        "https://passport.bilibili.com/x/passport-tv-login/qrcode/poll",
        data=body, headers=_TV_UA, timeout=10).json()
    code = d.get("code")
    if code == 0:
        data = d["data"]
        data["platform"] = "BiliTV"            # biliup cookies.json 必填字段
        cp = Path(C.abs_path(cfg, C.get_setting(cfg, "biliup_cookie",
                                                "data/cookies.json")))
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_text(json.dumps(data), encoding="utf-8")
        return {"status": "done"}
    return {"status": {86090: "scanned", 86038: "expired",
                       86039: "waiting"}.get(code, "error"),
            "msg": d.get("message") or str(code)}


def reconcile_pipeline(cfg: dict, db: DB) -> dict:
    """调和上次进程死在任务中途的稿件文件残留(与 Web 任务登记无关的核心部分)。

    published 且全平台已投完但文件还在 = 死在删文件前 → 按 delete_after_publish 补删;
    部分成功的稿件文件是补投材料, 必须保留。供 Web 启动调和与 CLI 共用,
    避免 CLI 为了这个纯流水线动作导入 web.app 而连到默认库。"""
    orphans, pending, kept_series = [], [], []
    auto_del = C.get_setting(cfg, "delete_after_publish", True)
    from . import series
    for it in db.list_items(status="published", limit=10 ** 6):
        fp = it.get("file_path") or ""
        if not (fp and Path(fp).exists()):
            continue
        if all_selected_done(it, cfg):
            if series.is_series(it) and series.keep_files(cfg):
                kept_series.append(it["id"])       # 片库本地文件是播放资产, 不是残留垃圾
                continue
            orphans.append(it["id"])
            if _should_delete(it, cfg):
                _delete_files(it, db)
        else:
            pending.append(it["id"])
    if orphans:
        log.warning("reconcile: 已发布残留文件%s: %s",
                    "已清理" if auto_del else "待清理(开启 delete_after_publish 自动清)", orphans)
    if pending:
        log.info("reconcile: 部分平台未投完, 文件保留待补投: %s", pending)
    stuck = [it["id"] for it in db.list_items(status="downloaded", limit=10 ** 6)]
    if stuck:
        log.info("reconcile: downloaded 中途态条目待续跑: %s", stuck)
    return {"orphans": orphans, "pending_retry": pending,
            "stuck_downloaded": stuck, "kept_series": kept_series}
