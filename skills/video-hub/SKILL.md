---
name: video-hub
description: 驱动本地 video-hub 视频搬运中台(订阅源→下载→字幕→LLM标题→审核→多平台投递)。当用户要查看队列/发布稿件/编辑标题/加订阅源/查任务进度/补投失败平台时触发。
---

# video-hub 操作指南

本地视频搬运中台。**优先级**: DeepSeek Harness 装了 `dsh-video-hub` 插件 → 直接用 23 个 hub_* 原生工具;
若配置了 video-hub MCP server → 同名 hub_* MCP 工具;
否则用 REST API(http://127.0.0.1:8600, 可用 `curl`/httpx);
兜底用 CLI(`<项目>/.venv/bin/python3 cli.py <cmd>`, 项目根目录问用户或找 `config/sources.yaml`)。

DSH 插件安装: `dsh plugin --profile <p> add <仓库>/plugins/dsh-video-hub`(GitHub 源 `github:zhaojiale001016/video-hub#main:plugins/dsh-video-hub`), 重启 DSH 生效。

## 前置检查

服务未响应时: `cli.py serve` 启动(或 `launchctl kickstart -k gui/$(id -u)/com.videohub.pipeline`)。
全量接口文档: `GET /openapi.json` 或浏览器 `/docs`。

## 状态机(别乱动)

`new → downloaded → ready → published` 旁路 `failed / skipped`。

| 你想做 | 正确做法 |
|---|---|
| 看队列 | `hub_stats` / `hub_list(status)` |
| 发一条 | `hub_publish(id)` → 拿 job_id → `hub_wait_job(job_id)` |
| 发全部 | `hub_publish_all(schedule=true)` 错峰定时 |
| 改标题/简介/标签/定时 | `hub_edit(id, ...)` —— **published 不可改** |
| 补投失败平台 | published 稿件直接 `hub_publish(id)`, 已成功平台自动跳过 |
| 本地文件入库 | `hub_import(path, line, process, cover)` 复制进流水线(cover 可空: 自动用同目录同名图) |
| 平台登录态 | `hub_platforms` 全平台矩阵 / `hub_platform_login(pid)` 拉扫码 / `hub_platform_open(pid,target)` 登录态直达 / `hub_verify_code(code)` 投喂验证码 |
| 失败重来 | `hub_retry(id)`(文件在→ready, 不在→重新下载) |
| 不要了 | `hub_skip(id)`(会删文件) / `hub_skip(id, undo=true)` 撤回 |
| 加源 | `hub_add_source(name,url,line,kind)`, line 任意小写 slug 自定; kind=`channel`(默认)/`search`(`ytsearch5:关键词`)/`douyin`(抖音主页或单条链接) |
| 改配置 | `PUT /api/settings` 传 `{段:{键:值}}`(热更新); 可改项见 `GET /api/settings`。常用: `dub.enabled` 配音、`settings.idle_window` 闲时窗、`settings.notify` 推送渠道 |
| 测推送 | `POST /api/notify/test` → `{sent:{渠道:成功数}}` |

## 关键语义(容易踩)

- **多平台独立**: 每个平台结果记 `extra_pub[platform].ok`; 已成功的平台重试时**绝不重投**
- **删文件规则**: 全部勾选平台成功才自动删; 部分成功文件保留(是补投材料, 别手动删)
- **B站专属字段**: `tid`分区/`mission_id`活动/`copyright`版权/dtime定时——只影响B站通道;
  sau 平台(快手/抖音等)能力差异自动适配(有的没封面/定时)
- **copyright**: 1=自制 2=转载(转载必须 source_url, 禁参加活动)
- **本地原创线**: `hub_import` 进来的稿 `platform=local` 按原创处理——LLM 用创作者口吻(无免责声明)、发布免撞稿预检、默认不配音盖原声; 创作者填的标题/简介/标签原样保留, 处理走独立任务族不排订阅源下载队
- **长任务全异步**: poll/download/publish 返回 job_id, 用 `hub_job`/`hub_wait_job` 收尾,
  别以为调用返回=做完了
- **同族任务串行**: 同一时间只能有一个下载类、一个发布类任务; 冲突返回 409, 等在跑的结束再发
- **下载链路**: 下载 → 黑段修剪 → 封面 → 字幕(转写/翻译/烧录) → 配音(`dub.enabled` 时) → LLM 元数据 → ready;
  长视频烧录/配音要几十分钟属正常, 用 `hub_progress` 看阶段
- **闲时窗**: 配了 `settings.idle_window` 时**自动**下载只在窗内跑; `hub_download` 手动触发不受限
- **抖音源**: 用户主页订阅需要 f2 + `settings.douyin_cookie`, 缺了轮询会在源健康里报错; 单条链接不需要

## 排障

`hub_platforms` 看启用态; `hub_progress` 看在飞进度; `cli.py doctor` 体检登录态。
平台登录失效: `hub_platform_login(pid)` 或 `cli.py login-extra <平台id>` 扫码(弹浏览器, 引导用户操作); B站在控制台「平台」页扫码。
用户想自己看: 控制台 http://127.0.0.1:8600 (总览/内容队列/订阅源/平台/任务/设置)。
