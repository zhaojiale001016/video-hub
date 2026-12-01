# vendor/douyindl — 本地补丁登记

来源: `github.com/cacity/VideoHub` 的 `src/douyin/`, 上游 commit
`c5706f04a1c320c8c3b27791d1f18c4166650937`(2026-11-27)。MIT 许可,
版权声明见同目录 `LICENSE`(Copyright (c) 2026 stark)。提供抖音视频/图集下载的解析器链:
F2 → DLPanda → HelloTik → PeanutDL。

## 补丁

### douyinvd_extractor.py — 宿主无关化
- 原代码 `from paths_config import DOUYIN_DOWNLOADS_DIR` 依赖宿主
  project-level 模块。改为 try/except,导入失败时落到
  `vendor/douyindl/downloads/`。
- 实际调用方 `pipeline/douyin_src.py` 始终显式传 `download_dir`,
  该默认值仅兜底。

## 依赖说明

- `requests`: 三个兜底解析器需要(已进 requirements.txt)
- `f2`: 可选依赖,仅用户主页作品列表(`list_user_videos`)需要;
  未安装时单条视频/图集下载不受影响。装: `.venv/bin/pip install f2`
- 浏览器下载器无 Playwright 依赖,均为 HTTP 直链拉取

## 入口

不要直接 import 本包写业务逻辑,统一走 `pipeline/douyin_src.py`
(`is_douyin_source` / `list_douyin_videos` / `download_douyin_video`)。
