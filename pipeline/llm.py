"""LLM 调用层：支持 kscc CLI(本地) / OpenAI兼容API 两种后端。

kscc 后端: `kscc -p --bare --model fb --output-format json --json-schema <s>` 
api 后端: OpenAI /chat/completions (DeepSeek/Kimi/通义等)
"""
import json
import logging
import os
import shutil
import subprocess

import httpx

log = logging.getLogger("llm")

META_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "短视频投稿标题,全中文为主,含标点≤55字"},
        "desc": {"type": "string", "description": "投稿简介,80~200字,看点编号格式正确,语句通顺"},
        "tags": {"type": "array", "items": {"type": "string"},
                 "description": "5~8个标签,优先中文"},
    },
    "required": ["title", "desc", "tags"],
}


def llm_cfg(cfg: dict) -> dict:
    return cfg.get("llm", {})


TASKS = ("translate", "search")    # 可单独接模型的任务; 未配 profile 的任务走全局 llm


def for_task(cfg: dict, task: str) -> dict:
    """按任务取模型: llm.profiles.<task> 的非空字段盖在全局 llm 上, 返回可直接传给
    gen_json/is_enabled 的 cfg 视图。例: 翻译走便宜的大上下文模型, 搜索归一走另一个。"""
    prof = (llm_cfg(cfg).get("profiles") or {}).get(task)
    if not isinstance(prof, dict):
        return cfg
    over = {k: v for k, v in prof.items() if v not in ("", None)}
    return {**cfg, "llm": {**llm_cfg(cfg), **over}} if over else cfg


def backend(cfg: dict) -> str:
    return llm_cfg(cfg).get("backend", "kscc")


def _api_key(cfg: dict) -> str:
    """api 后端密钥: 直接填的 api_key 优先(设置页接模型用), 否则读 api_key_env 指的环境变量。"""
    lc = llm_cfg(cfg)
    return str(lc.get("api_key") or "") or os.environ.get(lc.get("api_key_env", "LLM_API_KEY"), "")


def is_enabled(cfg: dict) -> bool:
    if not llm_cfg(cfg).get("enabled", True):
        return False
    if backend(cfg) == "kscc":
        return shutil.which("kscc") is not None
    return bool(_api_key(cfg))


def gen_json(cfg: dict, system: str, user: str,
             schema: dict | None = None, timeout: int | None = None) -> dict | None:
    """生成 JSON 结果，失败返回 None。schema 可自定义(默认标题schema)。
    timeout 秒覆盖 llm.timeout——长输出任务(解说稿)需要比默认值更大的上限。"""
    if backend(cfg) == "kscc":
        return _kscc_gen_json(cfg, system, user, schema, timeout)
    return _api_gen_json(cfg, system, user, timeout)


# ---------------- kscc CLI 后端 ----------------

def _kscc_gen_json(cfg: dict, system: str, user: str,
                   schema: dict | None = None, timeout: int | None = None) -> dict | None:
    model = llm_cfg(cfg).get("model", "fb")
    timeout = int(timeout or llm_cfg(cfg).get("timeout", 120))
    prompt = f"{system}\n\n{user}"
    cmd = ["kscc", "-p", "--bare", "--model", model,
           "--output-format", "json",
           "--json-schema", json.dumps(schema or META_SCHEMA)]
    try:
        proc = subprocess.run(cmd + [prompt], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=timeout)
        if proc.returncode != 0:
            log.warning("kscc failed: %s", (proc.stderr or proc.stdout)[-300:])
            return None
        out = json.loads(proc.stdout)
        if out.get("is_error"):
            log.warning("kscc error: %s", str(out.get("result"))[:300])
            return None
        data = out.get("structured_output")
        if isinstance(data, dict) and data:
            return data
        # 兜底: result 是 JSON 字符串
        res = out.get("result") or ""
        s, e = res.find("{"), res.rfind("}")
        if s != -1 and e != -1:
            return json.loads(res[s:e + 1])
    except Exception as e:
        log.warning("kscc gen_json failed: %s", e)
    return None


# ---------------- OpenAI 兼容 API 后端 ----------------

def _api_gen_json(cfg: dict, system: str, user: str, timeout: int | None = None) -> dict | None:
    lc = llm_cfg(cfg)
    key = _api_key(cfg)
    if not key:
        return None
    base = lc.get("base_url", "https://api.deepseek.com/v1").rstrip("/")
    try:
        r = httpx.post(f"{base}/chat/completions",
                       headers={"Authorization": f"Bearer {key}"},
                       json={
                           "model": lc.get("model", "deepseek-chat"),
                           "messages": [
                               {"role": "system", "content": system},
                               {"role": "user", "content": user}],
                           "temperature": 0.7,
                           "response_format": {"type": "json_object"},
                       }, timeout=timeout or lc.get("timeout", 120))
        r.raise_for_status()
        text = r.json()["choices"][0]["message"]["content"]
        s, e = text.find("{"), text.rfind("}")
        if s != -1 and e != -1:
            return json.loads(text[s:e + 1])
    except Exception as e:
        log.warning("api gen_json failed: %s", e)
    return None
