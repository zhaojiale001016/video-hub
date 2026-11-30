# AGENTS.md — 给 coding agent 的仓库导引

视频搬运中台: 订阅源→yt-dlp下载→whisper字幕→LLM元数据→审核→多平台投递。
本地私有, 无鉴权(仅 127.0.0.1), 数据全在 `data/`(已 gitignore)。

## 结构速查

| 路径 | 作用 |
|---|---|
| `cli.py` | 全部手动入口(poll/download/publish/login/serve/doctor) |
| `pipeline/` | 12 个模块: config(覆盖层) db(sqlite) downloader(下载+黑段修剪+本地导入+封面:build_covers 源缩略图优先/抽帧兜底→模糊底竖版→横竖分别压钩子字) precheck(撞稿) subtitle(whisper+烧录) metagen(LLM) llm(后端适配) missions(B站活动) uploader(B站投递) multipub(sau多平台+平台中枢) progress errfmt(子进程错误归类) |
| `web/app.py` | FastAPI 管理台, 全部 API + 后台任务 + 启动调和 |
| `web/static/` | 前端(index.html 外壳 + app.js 逻辑 + style.css, vanilla JS + daisyUI) |
| `mcp_server.py` | MCP stdio server(零协议依赖, 薄封装 HTTP API) |
| `plugins/dsh-video-hub/` | DeepSeek Harness 原生插件包(23 个 hub_* 工具进 dsh 工具系统) |
| `vendor/sau/` | social-auto-upload vendored 副本(见 PATCHES.md 本地补丁清单) |
| `config/` | sources.yaml(私有)+example+overrides.json(私有,UI写入) |

## 关键语义(改代码前必读)

- **多平台独立**: `extra_pub` 记每平台成败; 已成功平台重试时跳过; 全平台成功才自动删文件
- **保留平台id**: `bilibili`(内置 biliup 通道)/`article`; extra_platforms 键必须 slug
- **sau 能力矩阵**: `_NO_THUMB/_NO_TAGS/_NO_SCHEDULE/_LAND_THUMB` —— 加平台先查 sau_commands/*.py 的 argparse; `extra_platforms.<pid>.cover="auto"`=平台推荐封面接管
- **封面策略按线**: `downloader.cover_policy(cfg, line)` 读 `settings.cover_line_policy`(auto/plain/manual); `build_covers(as_is=True)` = 用户自带封面原样用。manual 线 publish 不自愈抽帧, 无封面直接 PublishError
- **封面守卫**: sau 四平台(快手/视频号/抖音/小红书) `set_thumbnail` 走 `vendor/sau/utils/cover_guard.py`——重试后打 `[SAU_COVER] ok|failed|partial` 标记, `multipub.cover_result` 解析进 `extra_pub.<pid>.cover`; `cover_strict`(默认开)时失败在发布前中止该腿。新接平台的上传器要么接守卫, 要么 cover 记账为未知(缺键)
- **下载失败分两类**: `errfmt.is_transient` 命中(断网/DNS/超时)→状态不动留队 + `retries`+1, 连续 3 条熔断本轮, 单条满 3 次才 failed; 其余立即 failed。别把网络错误直接 `set_status(failed)`
- **投递逐腿落盘**: 每条平台腿出结果立即写 `extra_pub`(`uploader._leg_saver`)并记 `pub_attempts`; B站成功立即落 `bvid`。新增投递路径必须走这个回调, 不能攒到最后一起写
- **来源守卫**: `web/app.py::_origin_guard` 拒非本机 Host 与跨站写请求; 新加有副作用的端点必须用非 GET 方法才受保护
- **schema 变更**: 只往 `db.MIGRATIONS` 末尾追加(下标+1=版本号), 不改旧条目
- **内容线自由**: `line` 任意小写 slug, 字幕策略/missions.match/llm.line_styles 同名 key 联动
- **B站域失败不阻断**: B站环节失败只记 extra_pub.bilibili, 其余平台照常; 但撞稿/同名/限额是条目级——命中直接拦全部平台腿
- **published 不可 PATCH**(与线上稿件脱节), publish() 对 published 放行是为补投(去重保护)

## 环境命令

```bash
.venv/bin/python -m pytest tests/ -q          # 单测+集成测试(188例, 含 dsh 插件包/TestClient)
.venv/bin/python -m compileall pipeline web cli.py mcp_server.py
node tests/frontend_smoke.mjs                   # 前端冒烟(node vm + 假 DOM; pytest 里也会跑)
(cd vendor/sau && .venv/bin/python -m pytest tests -q -p no:cacheprovider)   # sau 自带用例(起真浏览器, ~45s; 6 例既有失败: article 渲染缺 node 依赖/抖音声明/ins/macOS 路径)
.venv/bin/python3 cli.py doctor                # 体检(登录态/队列/额度)
.venv/bin/python3 cli.py mcp                   # MCP stdio server(给 AI 工具接)
curl -s http://127.0.0.1:8600/api/stats        # 服务在跑时
```

## 提交约定

- 测试先行: 改 `pipeline/` 逻辑先在 tests/ 补用例
- 改 `vendor/sau/` 必须同步登记 `vendor/sau/PATCHES.md`
- 涉及新平台: 改 `multipub.SAU_PLATFORMS/PLATFORMS` + 能力矩阵 + 跑 `test_multipub`
- 配置项进 UI: `SETTINGS_SCHEMA` + SGROUPS(前端) + example.yaml 注释三处同步

## 已知设计约束(非缺陷)

- **sau 上传器异构**: 每平台浏览器自动化特征各异, 风控改版即碎——以"投递结果记账+补投"兜底而非预判全部风控
- **Docker 场景受限**: 容器内跑不了有头浏览器(扫码登录需宿主机先 login-extra 生成 cookie 再挂载); B站 QR 登录走 API 不受限
- **前端无框架**: `web/static/` 已拆 index.html(标记)/app.js(逻辑)/style.css(样式); 原生 JS 无构建链, 加视图直接改对应文件
