"""多渠道推送通知：任务完成/失败/稿件下架等事件推到手机/群。

借鉴 cacity/VideoHub 的 msg_push，传输层换 httpx(项目现有依赖)。
settings.notify 里配哪个渠道就推哪个，全部可选、可多路并发:

  notify:
    bark:      "https://api.day.app/KEY/"          # iOS Bark, 逗号分隔多个
    ntfy:      "https://ntfy.sh/你的topic"          # ntfy, 逗号分隔多个
    telegram_token: "123:ABC"   telegram_chat: "123456"   # TG bot
    dingtalk:  "https://oapi.dingtalk.com/robot/send?access_token=xxx"
    xizhi:     "https://xizhi.qqoq.net/xxx.send"    # 微信单点推送
    pushplus:  "你的token"                          # pushplus 微信推送
    email:     {host: "smtp.qq.com", port: 465, user: "a@qq.com",
                pass: "授权码", from: "a@qq.com", to: "b@x.com", ssl: true}

推送永不抛异常——通知是附属行为, 渠道挂了不能让流水线陪葬。
"""
import json
import logging
import re
import smtplib
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import httpx

from . import config as C

log = logging.getLogger("notify")


def _split(v) -> list[str]:
    return [x.strip() for x in str(v or "").replace("，", ",").split(",") if x.strip()]


def _post(url: str, payload: dict, ok) -> bool:
    try:
        r = httpx.post(url, json=payload, timeout=10)
        return ok(r)
    except Exception as e:
        # Bark/钉钉/PushPlus 的 token 就在 URL 路径里——日志只留 host, 不落密钥
        host = re.sub(r"^(https?://[^/]+).*", r"\1/…", url)
        log.info("push %s failed: %s", host, e)
        return False


def _bark(urls: str, title: str, msg: str) -> int:
    n = 0
    for u in _split(urls):
        n += _post(u, {"title": title, "body": msg, "level": "active",
                       "autoCopy": 1, "isArchive": 1},
                   lambda r: r.status_code == 200 and r.json().get("code") == 200)
    return n


def _ntfy(urls: str, title: str, msg: str) -> int:
    n = 0
    for u in _split(urls):
        server, _, topic = u.rpartition("/")
        if not server:
            continue
        n += _post(server, {"topic": topic, "title": title, "message": msg,
                            "tags": ["tada"], "priority": 3, "markdown": False},
                   lambda r: r.status_code == 200 and "error" not in r.json())
    return n


def _telegram(token: str, chat: str, msg: str) -> int:
    return sum(_post(f"https://api.telegram.org/bot{t}/sendMessage",
                     {"chat_id": chat, "text": msg},
                     lambda r: r.status_code == 200)
               for t in _split(token))


def _dingtalk(urls: str, msg: str) -> int:
    return sum(_post(u, {"msgtype": "text", "text": {"content": msg},
                         "at": {"isAtAll": False}},
                     lambda r: r.status_code == 200 and r.json().get("errcode") == 0)
               for u in _split(urls))


def _xizhi(urls: str, title: str, msg: str) -> int:
    return sum(_post(u, {"title": title, "content": msg},
                     lambda r: r.status_code == 200 and r.json().get("code") == 200)
               for u in _split(urls))


def _pushplus(tokens: str, title: str, msg: str) -> int:
    return sum(_post("https://www.pushplus.plus/send",
                     {"token": t, "title": title, "content": msg},
                     lambda r: r.status_code == 200 and r.json().get("code") == 200)
               for t in _split(tokens))


def _email(spec: dict, title: str, msg: str) -> int:
    try:
        m = MIMEMultipart()
        m["From"] = f'=?UTF-8?B?{__import__("base64").b64encode("video-hub".encode()).decode()}?= <{spec["from"]}>'
        m["Subject"] = Header(title, "utf-8")
        m["To"] = spec["to"]
        m.attach(MIMEText(msg, "plain", "utf-8"))
        cls = smtplib.SMTP_SSL if spec.get("ssl", True) else smtplib.SMTP
        with cls(spec["host"], int(spec.get("port") or (465 if spec.get("ssl", True) else 25))) as s:
            s.login(spec["user"], spec["pass"])
            s.sendmail(spec["from"], _split(spec["to"]), m.as_string())
        return 1
    except Exception as e:
        log.info("email push failed: %s", e)
        return 0


def push(cfg: dict, title: str, msg: str) -> dict:
    """按 settings.notify 配置扇出推送。返回 {渠道: 成功数}。"""
    n = C.get_setting(cfg, "notify") or {}
    if not isinstance(n, dict):
        return {}
    sent = {}
    try:
        if n.get("bark"):
            sent["bark"] = _bark(n["bark"], title, msg)
        if n.get("ntfy"):
            sent["ntfy"] = _ntfy(n["ntfy"], title, msg)
        if n.get("telegram_token") and n.get("telegram_chat"):
            sent["telegram"] = _telegram(n["telegram_token"], n["telegram_chat"],
                                         f"{title}\n{msg}")
        if n.get("dingtalk"):
            sent["dingtalk"] = _dingtalk(n["dingtalk"], f"{title}\n{msg}")
        if n.get("xizhi"):
            sent["xizhi"] = _xizhi(n["xizhi"], title, msg)
        if n.get("pushplus"):
            sent["pushplus"] = _pushplus(n["pushplus"], title, msg)
        if isinstance(n.get("email"), dict) and n["email"].get("host"):
            sent["email"] = _email(n["email"], title, msg)
    except Exception:
        log.exception("notify push failed")
    return sent
