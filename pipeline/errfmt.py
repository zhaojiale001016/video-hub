"""子进程/第三方错误摘要: 把原始 stderr/异常归类成一行可读原因进 UI。
日志里仍保留完整输出(调用方自行 log), 这里只管"给人看的那一行"。
"""
import re

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_NOISE = re.compile(
    r"^\s*(Traceback |File \"|  +\S+\s*$|await |raise |Deprecation|warnings\.warn)")
_RULES = [
    (r"(?i)(SESSDATA.*(invalid|expire)|登录.*(失效|过期)|not.?logged.?in|请.*登录|扫码|qr.?code.*expired|401|403.*login)",
     "登录失效"),
    (r"(?i)(风控|验证码|captcha|滑块|verify|risk|challenge|人机)", "风控/验证拦截"),
    (r"(?i)(timeout|timed.?out|超时)", "超时"),
    (r"(?i)(no space|disk.*full|errno 28)", "磁盘不足"),
    (r"(?i)(connection|refused|unreachable|network|reset by peer|DNS)", "网络错误"),
    (r"(?i)(sign.*(invalid|expired)|签名.*失效|cookie.*invalid)", "签名/凭证失效"),
    (r"(?i)(rate.?limit|too many|频繁|限流|429)", "限流"),
    (r"(?i)(copyright|版权|审核|review.*fail|驳回)", "平台审核拦截"),
]


def summarize(raw, limit: int = 200) -> str:
    """raw: 子进程合并输出或异常文本 → '归类: 关键行' 单行。
    无匹配归类时取最后一条有效行(跳过 traceback 噪音行)。"""
    text = _ANSI.sub("", str(raw or "")).strip()
    if not text:
        return "未知错误(无输出)"
    for pat, tag in _RULES:
        m = re.search(pat, text)
        if m:
            line = next((l.strip() for l in text.splitlines()
                         if re.search(pat, l)), m.group(0))
            return f"{tag}: {line.strip()[:limit - len(tag) - 2]}"
    lines = [l.strip() for l in text.splitlines()
             if l.strip() and not _NOISE.match(l)]
    tail = lines[-1] if lines else text.replace("\n", " ")[:limit]
    return tail[:limit]


_TRANSIENT = re.compile(
    r"(?i)(nodename nor servname|name or service not known|temporary failure in name resolution"
    r"|getaddrinfo|network is unreachable|no route to host|connection (reset|refused|aborted|timed out)"
    r"|timed? ?out|transporterror|remote ?disconnected|incompleteread|ssl(error|:)| eof occurred"
    r"|http error 5\d\d|proxyerror|unable to connect to proxy)")
_PERMANENT = re.compile(
    r"(?i)(sign in to confirm|private video|video unavailable|members-only"
    r"|removed by|copyright|http error 4\d\d|时长(超限|不足))")
_PREMIERE = re.compile(r"(?i)premieres in")


def is_upcoming_premiere(raw) -> bool:
    """首映尚未开播——现在不存在但不是永久失败, 播出后重试可成。
    不进 transient: 它不是网络问题, 不该算进连续网络失败熔断。"""
    text = _ANSI.sub("", str(raw or ""))
    return bool(_PREMIERE.search(text))


def is_transient(raw) -> bool:
    """网络抖动/断网/DNS/超时类错误——换个时间重试大概率能过, 不该把条目判死。
    登录墙/下架/4xx 等确定性失败不算(重试也没用)。"""
    text = _ANSI.sub("", str(raw or ""))
    return bool(_TRANSIENT.search(text)) and not _PERMANENT.search(text)


_BOTWALL = re.compile(r"(?i)sign in to confirm[^\n]*(not a bot|human)")


def is_youtube_botwall(raw) -> bool:
    """YouTube 匿名下载人机验证墙——单条是确定性失败, 连续出现则是出口/登录态故障。"""
    text = _ANSI.sub("", str(raw or ""))
    return bool(_BOTWALL.search(text))
