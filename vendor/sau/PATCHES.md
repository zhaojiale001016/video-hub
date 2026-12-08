# vendored social-auto-upload 本地补丁

本目录是 [social-auto-upload](https://github.com/dreammis/social-auto-upload) 的 vendored 副本。
直接 `git pull` 上游会覆盖下列本地改动，升级后需重新打补丁。

## 补丁清单

| 文件 | 改动 | 原因 |
|---|---|---|
| `uploader/ks_uploader/main.py` | `KUAISHOU_UPLOAD_TIMEOUT_SECONDS` 480 → **3600 默认 + `SAU_KS_UPLOAD_TIMEOUT_S` 可覆盖**；multipub 按文件大小注入该 env | 原值对 >400MB 大文件上传不够用；1500 对 ~350MB+慢上行仍不够(实测 25min 未传完)；#7655 4.85GB/4K60 快手实传约30min、抖音30min+仍未完，固定30min外层超时会误杀进行中的上传 |
| `uploader/tencent_uploader/main.py` | `apply_original_statement` 支持 `SAU_TENCENT_CONTENT_LABEL` 环境变量覆盖标注文案；`none/off/skip` 时整段跳过 | 上游硬编码「含AI生成内容」，搬运内容不该勾；multipub 由设置项 `tencent_content_label` 注入 |
| `uploader/tencent_uploader/main.py` | `open_thumbnail_dialog` 改为 `wait_for(visible,8s)` 等 Vue 挂载（原 `count()>0` 即返回会漏慢弹窗）；`upload_thumbnail_in_dialog` 可见等待 5s→15s | 大文件上传后页面卡顿导致「编辑封面」对话框超时，封面被静默跳过 |
| `uploader/xiaohongshu_uploader/main.py` | 4 处 `while True` 无界循环加截止时间: 上传受理 `SAU_XHS_UPLOAD_WAIT_TIMEOUT_S`(默认1800s, multipub 按文件大小注入)/发布跳转 `SAU_XHS_PUBLISH_WAIT_TIMEOUT_S`(默认300s), 超时截图留证后抛错; 发布重试每轮先查 URL 是否已到成功页 | 原实现无限重试点「发布」——弹窗/风控挡住时死循环挂死整腿(实测空转1.5h), 且 URL 检测漏检时重复点击可能重复发帖 |
| `utils/cover_guard.py`(**新增文件**) | `ensure_cover(page, attempt, logger, platform)`: attempt 返回 True 才算设上; 失败 Esc 收弹窗重试共 `SAU_COVER_RETRIES`(默认3)次; 结论打 `[SAU_COVER] ok\|failed ...` 到 stdout; `SAU_COVER_STRICT=1` 时仍失败抛 `CoverNotSetError`(发布前中止); 成功/失败整页留证截图落 `SAU_DEBUG_DIR`; attempt 成功后等 `SAU_COVER_SETTLE_S`(默认3s)落账再返回 | 各平台设封面失败原先只 warning 后照发, 稿件带平台首帧发出且无记账; multipub 解析标记进 `extra_pub.<pid>.cover`; 弹窗关仅代表UI受理, 后端处理封面图要几秒, 太快点发布可能发出无封面稿 |
| `uploader/ks_uploader/main.py` | `set_thumbnail` 拆成守卫包装 + `_set_thumbnail_once()->bool`; 受理信号由 `modal.locator('text=裁剪比例, text=清空上传')` 改 `modal.get_by_text("清空上传")` 可见(30s), 等不到抛错; 弹窗没关返回 False; 重试前先关残留弹窗; 去掉封面区小图截图(改守卫整页截图) | 原选择器被 text 引擎当整串字面量永不命中: 每次白等 29s 且"图没传上就点确认"的假成功拦不住; 原留证截图截到 14px 图标 |
| `uploader/douyin_uploader/main.py` | 注入后 15s 快速失败监听: 客户端拒收(超长/超限/风控)toast 只活~3s, 细粒度轮询命中即抛带原文, 不再空转十分钟等 deadline; `_dy_visible_error_text` 关键词表补`不能大于/无法上传/违规/驳回`(实战拒收文案原表全匹配不到) | 25827 事故: 烧录坏帧致抖音算出747min拒收, toast 闪3s消失, 无快速失败时空转19min+ |
| `uploader/douyin_uploader/main.py` | 视频流 3 处 `while True` 无界循环加截止时间: 进发布页 `SAU_DY_ENTER_PUBLISH_TIMEOUT_S`(默认600s)/上传进度 `SAU_DY_UPLOAD_PROGRESS_TIMEOUT_S`(默认1800s, multipub 按文件大小注入)/发布跳转 `SAU_DY_PUBLISH_WAIT_TIMEOUT_S`(默认300s); 超时先抓页面可见报错文案(超长/超限/风控类)+整页截图落 `SAU_DEBUG_DIR` 再抛错; 抛点必须在循环 try 外(循环体 except Exception 会吞); 发布重试每轮先查 URL 是否已到 manage 成功页再决定重试 | 原实现无限空转: 27min/1GB 视频被客户端拒收(或风控拦截)后页面永不跳转, 循环空点发布 19min+ 不死(CPU 零占用); 重复点击可能重复发帖(同 xhs 教训) |
| `uploader/douyin_uploader/main.py` | `set_thumbnail` 拆成守卫包装 + `_set_thumbnail_once()->bool`; 弹窗打不开/没关返回 False; **Esc 兜底关掉弹窗改判失败**(原记成功); 残留弹窗重试时复用; 原 `dy_debug/cover_set_*.png` 留证改由守卫统一落 `SAU_DEBUG_DIR` | Esc=放弃修改, 记成功是假成功; 原"打不开就跳过继续发布"静默丢封面 |
| `uploader/tencent_uploader/main.py` | `set_thumbnail` 拆成守卫包装 + `_set_thumbnail_once()->bool`; `set_single_thumbnail` 返回 bool; 3:4 竖版为必须项, 4:3 横版设不上只打 `[SAU_COVER] partial ... missing=4:3横版`; 已设上的槽位重试不重复设; 确认后等弹窗收起(超时仅告警) | 历史日志里 4:3 横版弹窗从未打开过(入口选择器疑似随页面改版失效, 待有头模式对照真实 DOM 修), 设为硬性要求会让视频号腿必败 |
| `uploader/xiaohongshu_uploader/main.py` | `set_thumbnail` 拆成守卫包装 + `_set_thumbnail_once()->bool`; 去掉整段 `try/except` 吞异常(函数体整体左移一级缩进), 弹窗没关返回 False | 原实现任何一步失败都 warning 后继续发布(首帧封面); 历史日志 6/6 次都卡在点 `div.upload-cover` 超时——入口选择器疑似已失效, 待对照真实 DOM 修 |
| `uploader/ks_uploader/main.py` | 新增 `_wait_verify_modal_gone`: 检测到「扫码验证」风控弹窗就等用户扫码(上限15min); 填描述循环和上传等待循环两处调用; 填描述改为最多3次重试且打完回读 `document.activeElement.innerText` 校验非空, 仍空抛错中止发布 | 实测风控弹窗挡住页面时上传停 0%、desc/话题打字全落空——稿子以"无标题"发出; 原实现打完字不校验, 弹窗也不识别 |
| `uploader/ks_uploader/main.py` | 发布成功后新增 `_verify_live_cover`/`_check_live_thumb`/`_first_work_thumbnail`: 页面已跳作品管理列表, 取最新稿缩略图算亮度与预期封面比对; 行文本含描述前缀才关联本稿(未关联不报ok); suspect 时等15s刷新列表复测; 亮度取 img 元素截图(不依赖 src 可直连), 带会话远程拉图兜底; 结论打 `[SAU_COVER_LIVE] ok|suspect|unknown` | 实测「封面应用成功」toast 成功但稿件仍挂首帧黑图——UI 信号不可信, 需要结果级核验; suspect 不判腿失败(稿已发出, 判失败会重复发帖) |
| `utils/cover_guard.py` | 新增共享 `file_luminance`/`remote_luminance`(带会话远程图下载算亮度) | 结果级封面核验的共用件, 其他平台上传器接入 `[SAU_COVER_LIVE]` 协议时直接复用(douyin/tencent/xhs 发布后落点非作品列表, 待对照真实页面再接) |

| `uploader/ks_uploader/main.py` | 新增 `_wait_desc_form`: 填描述前等编辑表单渲染出来(上限10min, 命中扫码验证照常等); 描述区定位失败纳入3次重试循环不再直接中止 | 实测大文件/慢加载下表单渲染滞后: 文件选择后~4s即找描述区, 4策略×8s≈36s窗口内表单没出就判死——两次失败后重试又成功, 纯偶发竞速; 定位异常原会直接抛出绕过外层重试 |
| `uploader/ks_uploader/main.py` | 新增 `_wait_upload_config_ready`: 选文件前等上传限额配置生效(上限`SAU_KS_CONFIG_WAIT_S`默认20s, 规则区「支持时长X以内」文案非兜底15分钟即就绪, 超时放行); `_wait_desc_form` 加拒收快速失败+自愈: 命中「超过最大限制/重新选择视频文件」toast(只活~3s)先等4s让配置落地再经 reselect 回调重选文件(`SAU_KS_RESELECT_RETRIES`默认2次), 用尽仍拒带原文抛 `RuntimeError`; 轮询间隔 3s→2s; 超时错误带上曾出现的拒收文案 | #7622 事故: 发布页内置兜底限额15分钟/4GB, 账号真实限额(1小时/12GB)靠 `/video/pc/upload/config` 异步覆盖; 配置没到就选文件按兜底校验, 921s 片(超兜底21s)被弹「选择视频时长超过最大限制」拒收→表单永不渲染→外层空转10分钟还报「上传通道可能未就绪」假原因; 竞态复现证据: 阻断 config 接口后规则文案退化为15分钟/4GB 且选文件即弹拒收 toast |
| `uploader/ks_uploader/main.py` | 发布后等跳作品管理列表 5s→`SAU_KS_PUBLISH_WAIT_TIMEOUT_S`(默认60s); 初始「发布」点出去后重试不再重复点击, 且重试前先看 `page.url` 是否已在 manage 成功页 | #7655 4.85GB 点发布后服务端受理/转码慢, 5s 固定等待连续3次超时误判失败; 过早重复点击还可能重复发帖 |

## 本地集成约定（非补丁，是依赖关系）

`pipeline/multipub.py` 通过子进程调用本目录：

- 入口：`sau_cli.py <platform> upload-video|login ...`
- Python：`.venv/bin/python`（Windows 为 `.venv/Scripts/python.exe`），**独立 venv**，与主项目隔离
- cookie：`cookies/<platform>_<account>.json`（`logged_in()` 按此 glob）
- 能力矩阵：`multipub` 里 `_NO_THUMB`/`_NO_TAGS`/`_NO_SCHEDULE`/`_LAND_THUMB` 记录各平台参数差异，**升级上游后需对照 `sau_commands/*.py` 的 argparse 定义复核**

## 升级步骤

```bash
# 1. 备份本目录 → 覆盖上游新版
# 2. 重打上表补丁
# 3. cd vendor/sau && .venv/bin/pip install -e . && .venv/bin/patchright install chromium
# 4. 跑测试: python -m pytest tests/test_multipub.py  (mock 校验各平台命令合法)
# 5. 每个已启用平台跑一遍 login-extra + 单条试投
```

## tencent_uploader/main.py — 声明原创勾选(2026-12-01)
- 新增 `apply_declare_original`: 仅当 `SAU_TENCENT_DECLARE_ORIGINAL=1` 时勾「声明原创」复选框
  (视频号创作者分成计划前提; 默认绝不勾——搬运内容勾原创会被罚)。
  多策略定位(label 联动/就近控件), 失败只警告不阻断, 日志打 `[SAU_ORIGINAL] ok|failed` 标记。
- 上传主流程在 `apply_original_statement` 之后调用。
- 上游无对应能力, 属 video-hub 私有补丁; 更新上游时注意保留。
