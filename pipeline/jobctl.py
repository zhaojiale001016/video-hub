"""后台任务控制: 协作式终止 / 跳过当前条目 / 子进程登记。

任务跑在线程里, 线程杀不掉——只能在检查点让它自己停:
  · 检查点 = progress.set_stage / 任务日志 / 批处理循环每条开头 / 子进程 wait 返回处;
  · 终止时把该任务起的子进程(ffmpeg/yt-dlp/kscc…)杀掉, 阻塞在 wait 上的线程随即醒来走到检查点。

两档终止:
  · 安全终止: 投递腿(shield 区)不打断——半截投稿比多等几分钟贵得多; 等这条腿出结果后不再往下走。
  · 强制终止: shield 区内的上传进程也杀, 平台侧可能留下半截稿件, 由用户自行确认。

JobCancelled / ItemSkipped 继承 BaseException: 管线里到处是「except Exception → 判该条失败」,
终止不是失败, 必须穿透这些处理直达任务外壳, 条目状态原样留队。
"""
import os
import signal
import subprocess
import threading
import time
from contextlib import contextmanager


class JobCancelled(BaseException):
    """任务被用户终止。"""


class ItemSkipped(BaseException):
    """批处理任务里用户跳过了当前条目, 循环应继续下一条。"""


class Ctl:
    def __init__(self, job_id: str = "", name: str = ""):
        self.job_id, self.name = job_id, name
        self.cancel = False
        self.force = False
        self.skip = False
        self.shield = 0
        self.item: dict | None = None          # 当前条目 {id, idx, total}
        self.items: list[int] = []             # 本任务碰过的条目 id(按首次出现顺序)
        self._procs: dict = {}                 # Popen → 是否在 shield 区内启动
        self._lock = threading.Lock()

    # —— 用户侧(HTTP 线程调用) ——
    def request_cancel(self, force: bool = False):
        self.cancel = True
        self.force = self.force or force
        self._kill(shielded=self.force)

    def request_skip(self):
        self.skip = True
        self._kill(shielded=False)

    # —— 任务线程侧 ——
    def stop_requested(self) -> bool:
        return self.cancel or self.skip

    def check(self):
        if self.cancel and (self.force or not self.shield):
            raise JobCancelled()
        if self.skip and not self.shield:
            self.skip = False           # 抛出即消费: 循环的 except 分支里再过检查点不会二次触发
            raise ItemSkipped()

    def raise_stop(self):
        """已知该停了(不看 shield): 终止优先于跳过。"""
        if self.cancel:
            raise JobCancelled()
        if self.skip:
            self.skip = False
            raise ItemSkipped()

    def touch(self, item_id):
        if isinstance(item_id, int) and item_id > 0 and item_id not in self.items and len(self.items) < 2000:
            self.items.append(item_id)

    def _add_proc(self, proc):
        with self._lock:
            self._procs[proc] = self.shield > 0

    def _drop_proc(self, proc):
        with self._lock:
            self._procs.pop(proc, None)

    def _kill(self, shielded: bool):
        with self._lock:
            procs = [p for p, sh in self._procs.items() if shielded or not sh]
        for p in procs:
            kill_tree(p)


def kill_tree(proc) -> None:
    """杀进程; 自成进程组(start_new_session)的连组杀, 不留浏览器/驱动孙进程。"""
    try:
        if proc.poll() is not None:
            return
        pgid = os.getpgid(proc.pid) if hasattr(os, "getpgid") else None
        if pgid is not None and pgid == proc.pid and pgid != os.getpgrp():
            os.killpg(pgid, signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


_tls = threading.local()


def bind(ctl: Ctl | None):
    _tls.ctl = ctl


def current() -> Ctl | None:
    return getattr(_tls, "ctl", None)


def checkpoint(item_id=None):
    """检查点: 不在任务线程里是空操作。"""
    ctl = current()
    if ctl is None:
        return
    if item_id is not None:
        ctl.touch(item_id)
    ctl.check()


def stop_requested() -> bool:
    ctl = current()
    return bool(ctl and ctl.stop_requested())


def raise_stop():
    ctl = current()
    if ctl is not None:
        ctl.raise_stop()


def clear_skip():
    """当前条目已经处理完(如投递腿跑完并成功): 迟到的「跳过」请求作废。"""
    ctl = current()
    if ctl is not None:
        ctl.skip = False


def begin_item(item_id, idx: int = 0, total: int = 0):
    """批处理循环每条开头调用: 清掉上一条的「跳过」请求, 登记当前条目, 并过一次检查点。"""
    ctl = current()
    if ctl is None:
        return
    ctl.skip = False
    ctl.item = {"id": item_id, "idx": idx, "total": total, "ts": time.time()}
    ctl.touch(item_id)
    ctl.check()


@contextmanager
def shield():
    """不可打断区(平台投递腿): 安全终止/跳过在区内不生效, 强制终止才打断。"""
    ctl = current()
    if ctl is None:
        yield
        return
    ctl.shield += 1
    try:
        yield
    finally:
        ctl.shield -= 1


def shield_enter():
    """进入不可打断区(配 shield_leave; 外层须有 shield_scope 兜底异常路径)。"""
    ctl = current()
    if ctl is not None:
        ctl.shield += 1


def shield_leave():
    ctl = current()
    if ctl is not None and ctl.shield > 0:
        ctl.shield -= 1


@contextmanager
def shield_scope():
    """退出时把 shield 深度复位到进入时的值: 区内 shield_enter 后抛异常也不会把任务永久锁成不可终止。"""
    ctl = current()
    depth = ctl.shield if ctl is not None else 0
    try:
        yield
    finally:
        if ctl is not None:
            ctl.shield = depth


_OrigPopen = subprocess.Popen


class _Popen(_OrigPopen):
    """任务线程里起的子进程自动登记到该任务; wait 返回处是检查点
    (被终止杀掉的进程不会被当成「命令失败」而把条目判 failed)。"""

    def __init__(self, *args, **kwargs):
        ctl = current()
        if ctl is not None:
            ctl.check()                # 已要求停止就别再起新进程
        super().__init__(*args, **kwargs)
        self._vh_ctl = ctl
        if ctl is not None:
            ctl._add_proc(self)

    def wait(self, timeout=None):
        rc = super().wait(timeout)
        ctl = getattr(self, "_vh_ctl", None)
        if ctl is not None:
            ctl._drop_proc(self)
            if current() is ctl:
                ctl.check()
        return rc


def install():
    """把登记版 Popen 装进 subprocess(幂等)。subprocess.run/check_output 内部也走它。"""
    if subprocess.Popen is not _Popen:
        subprocess.Popen = _Popen
