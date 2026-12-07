"""全局测试隔离: 控制台后端的落盘目录一律指到临时目录。

web.app 的任务历史(jobs.log)、任务详情(job_details/)、在跑清单(jobs_running.json)、
源健康档案都写在 DATA_DIR 下——不隔离的话每跑一次测试, 真实控制台的任务历史里就多出一批
「片库上传 · 剧 #1」「处理本地稿 #1」这样的假记录。
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def _isolate_web_data_dir(tmp_path_factory, monkeypatch):
    import web.app as webapp
    monkeypatch.setattr(webapp, "DATA_DIR", tmp_path_factory.mktemp("vh-data"))
    monkeypatch.setattr(webapp, "_notify", lambda *a, **k: None)      # 测试不弹桌面通知/不推送
    yield
