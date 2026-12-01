# 安全策略

## 支持范围

仅最新 `main` 分支与最新 tag 版本获得安全修复。

## 报告漏洞

**请勿公开提 Issue**。通过 GitHub Security Advisory（仓库 Security 页 → Report a vulnerability）私下报告，内容包括：

- 受影响版本与复现步骤
- 潜在影响（cookie 泄露/越权访问/RCE 等）

收到报告后会在合理时间内响应。修复前请保持低调。

## 已知边界（设计上如此）

- 管理台**无鉴权**，仅监听 `127.0.0.1`；暴露到局域网/公网前需自行加反代鉴权
- **来源守卫**：非本机 `Host` 一律 403；写请求（非 GET）的跨源 `Origin` / `Sec-Fetch-Site: cross-site` 一律 403。`VIDEOHUB_ALLOW_REMOTE=1` 只放开 Host 校验
- `data/` 目录含 cookie/登录凭证，注意备份与权限
- 代理串账密在 API 回显时已打码，但本地配置文件为明文
- 推送渠道的 token/webhook、`douyin_cookie` 经设置页保存后以明文写入 `config/overrides.json`（已 gitignore），并会在 `GET /api/settings` 中回显给本机控制台
- TTS / LLM 的 API 密钥只从环境变量读取，配置里存的是变量名

## 会联网到第三方的可选功能

以下功能默认关闭或需要显式配置，开启后会把内容发给对应第三方：

| 功能 | 发出去的内容 | 去向 |
|---|---|---|
| 配音在线后端 `dub.backend: edge / minimax / doubao` | 字幕或解说稿文本 | 对应 TTS 服务 |
| 抖音兜底解析器（F2 失败时） | 视频/图集链接 | DLPanda / HelloTik / PeanutDL 站点 |
| LLM `api` 后端 | 标题、简介、字幕片段 | 你配置的 `base_url` |
| 多渠道推送 `settings.notify` | 任务名与结果摘要（含稿件标题片段） | 你配置的推送服务 |

不希望外发时：配音用 `kokoro` 本地后端或不开；抖音只用 F2；LLM 用本地 `kscc` 后端；不配推送渠道。

## vendored 代码

`vendor/sau/`（social-auto-upload）与 `vendor/douyindl/`（cacity/VideoHub 的抖音模块）为第三方代码的本地副本，本仓的改动登记在各自的 `PATCHES.md`。其上游漏洞同样影响本项目，欢迎一并报告。
