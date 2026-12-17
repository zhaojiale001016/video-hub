# video-hub · 本地优先的 AI 视频内容操作系统

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-%E2%89%A53.11-blue.svg)]()
[![Release](https://img.shields.io/github/v/release/zhaojiale001016/video-hub)](https://github.com/zhaojiale001016/video-hub/releases)
[![CI](https://github.com/zhaojiale001016/video-hub/actions/workflows/ci.yml/badge.svg)](https://github.com/zhaojiale001016/video-hub/actions)

外网优质视频（YouTube 等 yt-dlp 站点 / 抖音 / RSS / 单链接 / 浏览器插件 / 本地文件）→ 自动下载 → 字幕翻译烧录 → 可选 TTS 中文配音 → LLM 生成中文标题/简介 → **素材库长期沉淀** → **AI 二创剪辑工坊** → Web 控制台审核 → 一键发布 **B站**（内置）→ 可选同步 **sau 平台**（快手/视频号/抖音/小红书/微博/YouTube 等 11 个，逐平台独立投递互不影响）→ 数据回流反哺下一轮选题。

官网：<https://zhaojiale001016.github.io/video-hub/> · 更新日志：[CHANGELOG.md](CHANGELOG.md)

## 流程

```
订阅源/RSS/单链接/浏览器插件/本地文件
   │
采集入库             频道/搜索/抖音/RSS 轮询 + 单链接采集 → 撞稿预检 → status=new
   │
加工流水线           下载(SponsorBlock净片) → 修剪/封面 → 字幕 → (可选)TTS配音(逐词对齐字幕) → LLM元数据 → status=ready
   │
内容资产层           媒体信息探测 + QA + 标题/简介/标签/字幕全文索引(FTS5)
   │
AI 创作层            证据包(字幕/场景/静音/密度/内嵌章节) → LLM/人工选段 → 本地校验 → ffmpeg 确定性渲染 → QA → 转发布条目
   │
分发与反馈           审核 → 分平台文案版本 → 12平台逐腿投递 → 发布日历 → 指标回流 → 选题建议
```

## 常用命令

```bash
cd ~/video-hub        # 项目目录

# ── 服务常驻（macOS launchd, 登录自启+崩溃自愈; Linux 用 deploy/video-hub.service.example 的 systemd 单元）──
launchctl kickstart -k gui/$(id -u)/com.videohub.pipeline   # 重启服务
launchctl print    gui/$(id -u)/com.videohub.pipeline       # 查看运行状态
launchctl bootout  gui/$(id -u)/com.videohub.pipeline       # 停止
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.videohub.pipeline.plist  # 重新载入
#   plist 模板: deploy/com.videohub.pipeline.plist.example

# ── 日常 ──
.venv/bin/python3 cli.py doctor        # 体检: cookie/登录态/队列/今日额度
.venv/bin/python3 cli.py jobs          # 查看任务日志
.venv/bin/python3 cli.py reconcile     # 调和: 清理发布残留/提示中途断档条目
.venv/bin/python3 cli.py verify        # 巡检: 已发布稿件存活状态
.venv/bin/python3 cli.py stats         # 今日额度/磁盘/登录概览

# ── 手动流水线 ──
.venv/bin/python3 cli.py poll                 # 拉新视频
.venv/bin/python3 cli.py download             # 批量下载+处理(占当日额度)
.venv/bin/python3 cli.py download --id 123    # 单条续跑/手动下载(不占额度)
.venv/bin/python3 cli.py publish 123          # 单条发布(B站+勾选的多平台)
.venv/bin/python3 cli.py import ~/V/x.mp4     # 本地文件入库→字幕+元数据→ready(不占额度)
.venv/bin/python3 cli.py import ~/V/x.mp4 --line vlog --no-process   # 指定内容线/只入库
.venv/bin/python3 cli.py import ~/V/x.mp4 --cover ~/V/cover.png       # 自带封面(不给则自动用同目录同名图 x.jpg/png/webp)

# ── 登录态 ──
# B站首选: 控制台「平台」页 → B站卡片「扫码登录」弹二维码, B站APP扫(无需终端/
# 二进制, Windows/服务器也能登; 写 cookies.json 与 biliup 格式完全兼容)。
# 其他平台同页「扫码登录」直接拉起扫码浏览器, 与下方 CLI 等价
.venv/bin/python3 cli.py login         # B站扫码(终端版, 需已装 biliup)
.venv/bin/python3 cli.py renew         # B站 cookie 刷新
.venv/bin/python3 cli.py login-ks      # 快手扫码(浏览器弹窗)
.venv/bin/python3 cli.py login-sph     # 视频号扫码
.venv/bin/python3 cli.py login-extra douyin   # 任意 sau 平台扫码(抖音/小红书/百家号…)
.venv/bin/python3 cli.py missions      # 查看可参加的投稿活动
```

控制台：**http://127.0.0.1:8600**

## 快速开始

```bash
# 1. 环境（Python ≥3.11 + ffmpeg + Deno + 字体见下）
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
#   YouTube JS 挑战求解还需 Deno 在 PATH: macOS `brew install deno`

# 2. 配置文件
cp config/sources.example.yaml config/sources.yaml   # 首启缺省时也会自动复制
#   改配置建议全程走控制台「设置」页 → 写入 config/overrides.json,
#   sources.yaml 保持出厂便于升级；两边都做深合并(源列表为整体替换)

# 3. 安装 biliup（B站投稿器, 第三方二进制不入库）
#   https://github.com/biliup/biliup-rs/releases → 下载对应平台二进制
#   放到 bin/ 下: bin/biliup (mac/Linux, chmod +x) 或 bin/biliup.exe (Windows)
#   也会自动找 PATH 里的 biliup; 自定义路径可在设置 biliup_bin 里改

# 4. sau 投递引擎（快手/抖音/视频号等 11 个平台; 只用B站可跳过）
cd vendor/sau && python3 -m venv .venv && .venv/bin/pip install -e . \
  && .venv/bin/patchright install chromium && cd ../..
#   国内拉浏览器慢可加镜像: PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright

# 5. 登录（扫码; 也可以先起服务, 在控制台「平台」页点扫码登录）
.venv/bin/python3 cli.py login                  # B站
.venv/bin/python3 cli.py login-extra douyin     # 任意 sau 平台(快手 kuaishou / 视频号 tencent ...)
#   login-ks / login-sph 是快手/视频号的兼容别名

# 6. 跑起来
.venv/bin/python3 cli.py serve --port 8600   # 或交给 launchd 常驻(见下)
.venv/bin/python3 cli.py doctor              # 体检
```

## 依赖清单

| 依赖 | 用途 | 安装 |
|---|---|---|
| Python ≥3.11 | 主程序 | 系统/pyenv |
| ffmpeg | 音频探测/字幕烧录 | `brew install ffmpeg` |
| Deno | YouTube JS 挑战求解(配合 yt-dlp-ejs) | macOS `brew install deno`; 其他平台见 deno.land, 需在 PATH |
| whisper.cpp / faster-whisper | 语音探测+转写 | `pip install` 随 requirements |
| bin/biliup | B站投稿 | biliup-rs releases 手动放 bin/ |
| vendor/sau + 其 .venv | 快手/视频号投递 | 见 vendor/sau/README(上游 social-auto-upload) |
| LLM | 标题/简介/标签/封面钩子字/解说稿 | 默认 kscc CLI；或 api 后端 + `export LLM_API_KEY` |
| edge-tts | 配音默认后端（可选功能） | 随 requirements；minimax/doubao 后端另配密钥环境变量 |
| requests | 抖音解析链 `vendor/douyindl` | 随 requirements |
| f2 | 抖音**用户主页**订阅（可选） | `.venv/bin/pip install f2`；单条链接不需要 |
| 中文字体 | 烧录字幕 | macOS 自带 PingFang；Linux `fonts-noto-cjk`；Windows 自带 msyh |
| 代理 | YouTube 下载 | `settings.proxy` 或 `https_proxy` |

> **平台支持**：macOS/Linux/Windows 均可运行。
> **Windows 注意**：① B站登录走控制台「平台」页 B站卡片的「扫码登录」(无需终端)；② biliup 放 `bin/biliup.exe` 或 PATH 或设置 `biliup_bin`；③ ffmpeg/ffprobe 需装好加入 PATH；④ 常驻用任务计划程序(Task Scheduler)跑 `python cli.py serve`，或直接前台跑；⑤ `cli.py doctor` 会逐项体检二进制解析是否成功。

## 目录

| 路径 | 作用 |
|---|---|
| `config/sources.yaml` | **本地私有**（gitignore）：出厂底包配置；首启从 example 复制 |
| `config/sources.example.yaml` | 配置模板(入库) |
| `config/overrides.json` | **本地私有**（gitignore）：UI 写入的覆盖层，与 yaml 深合并 |
| `config/tids.json` | B站分区号映射 |
| `bin/biliup` | biliup-rs 投稿工具(B站) |
| `pipeline/` | 采集/下载/字幕/配音/元数据/投稿/多平台投递/素材资产/AI剪辑/运营指标/通知模块 |
| `pipeline/errfmt.py` | 子进程/第三方报错归类器(登录失效/风控/超时等→UI单行原因) |
| `vendor/sau/` | social-auto-upload(sau 11 平台投递引擎,独立venv; 本地补丁见 PATCHES.md) |
| `vendor/douyindl/` | 抖音解析链(F2→DLPanda→HelloTik→PeanutDL; 来源与补丁见 PATCHES.md) |
| `web/` | FastAPI 控制台(`web/static/` 原生 JS + 手写 CSS, 无构建链) |
| `extension/chrome/` | Chrome 一键采集插件源码(开发者模式加载) |
| `Dockerfile` / `docker-compose.yml` | 全栈容器化部署(可选) |
| `tests/` | 单测+FastAPI 集成测试 + 前端冒烟(node) |
| `data/` | sqlite 队列 + 下载文件 + cookies + server.log |

## 多平台发布（平台平等 + 可扩展）

- **B站 + extra_platforms 里启用的所有平台是平等的可选目标**；抽屉勾选框按 `/api/platforms` 动态生成，无写死平台
- **平台页**：控制台侧栏入口——全部 12 个平台（B站 + 11 个 sau 平台）一屏收齐：登录态/启用开关/发稿成败数/创作中心·作品管理·发布页直达(浏览器新tab) + 扫码登录(B站QR / sau平台拉扫码浏览器)，开新平台不用碰配置文件
- `extra_platforms` 支持 **sau 视频平台**（11 个）：`kuaishou` 快手 / `tencent` 视频号 / `douyin` 抖音 / `xiaohongshu` 小红书 / `baijiahao` 百家号 / `weibo` 微博 / `youtube` / `facebook-page` Facebook主页 / `instagram` / `alipay` 支付宝 / `hupu` 虎扑。新增平台：设置面板或平台页勾选 → `cli.py login-extra <平台id>` 扫码登录。各平台能力有差异（封面/定时参数按 sau 支持自动适配，FB主页不支持封面，微博/小红书…不支持定时）。知乎/大鱼号暂不收录——其 sau 命令必填参数（`--originality`/`--category`/`--source`）未注入，注册即必败
- `pub_platforms` 语义：空/`""`=启用平台全发；`["kuaishou"]`=只发快手(B站完全不碰)；`[]`=拒绝发布
- 不勾 B站的稿件跳过全部 B站域流程（活动匹配/biliup/bvid），只走 sau 多平台投递；≥1 成功即 `published`。撞稿预检/同名拦截/每日限额是**条目级**——全平台腿都生效
- 每条 `extra_pub` JSON 记录**逐平台结果**（含B站），抽屉里以徽标展示成功/失败/未勾选；重试/补投自动跳过已成功平台，文件在全平台成功前保留
- `sources.yaml` 的 `extra_platforms` 里 `enabled` 为总开关；条目勾选是在启用平台上的过滤
- **分平台配置**（`extra_platforms.<平台id>.<key>`，在「平台」页每张平台卡上直接改）：
  - `account` 账号槽（cookie 文件名后缀，多账号隔离）
  - `offset_min` 该平台预约时间相对 B站后移 N 分钟——同稿五平台同刻发布易被风控画像
  - `headed: true` 该平台投递走有头浏览器——抖音类严风控弹验证码时可人工过码
  - `declaration` 抖音等平台"自主声明"文本（不显式配置则不设声明）
- **验证码 Web 通道**：抖音等投递触发短信验证时，总览页「投喂验证码」输入收到的码即可喂给等待中的投递进程（`POST /api/verify-code`）；快手/视频号/小红书无验证码检测，被挑战时先给该平台配 `headed: true` 人工过
- sau 引擎独立 venv 隔离；本仓对它的全部改动（快手上传超时 3600s、封面守卫等）登记在 `vendor/sau/PATCHES.md`

## 版权类型（重要）

- `default_copyright: 1` 自制 / `2` 转载；卡片上每条可单独改
- **转载**必须填 `source_url` 且**不能参加活动**（B站硬规则 code 21071）
- **自制**无 source 要求、活动匹配自动生效、流量权重高——但声明"这是你做的"，被举报查实会下架扣分；烧录中文字幕是目前的加工缓冲
- 简介为纯内容介绍 + 结尾「视频仅供学习交流，如有侵权请联系删除」，不含来源链接/原作者（转载稿的出处由投稿表单 `--source` 字段体现）；DB 中 `source_url` 仍留档

## 养号守则

- 新号每日 2-3 条，`daily_upload_limit` 控制上限（条目级全局闸——每平台实际发帖量同值）；短时间连投触发限流(各平台风控规则不同)，用「错峰定时发布」+ `offset_min` 平台间错峰
- 被退稿/下架是常态，`failed` 里看原因，高危源就 disable
- cookies 几个月会过期：`cli.py renew` / `login-ks` / `login-sph` 重新登录
- YouTube 风控出验证码 → 配 `cookies_browser`(如 `chrome`)直接读浏览器登录态, 或导出 cookies.txt 填 `cookies_file`

## 投稿活动

- **仅自制稿(copyright=1)可参加**，转载稿 B站直接拒绝(21071)
- 发布前按业务线关键词(`missions.match`)自动匹配活动：命中活动名/描述即候选, 语境一致的优先，话题 tag 自动并入标签
- `cli.py missions` 手动查看；卡片"活动ID"框可手动指定（空=自动）
- 创作激励/电磁力等账号级计划无需配置，账号开通后投稿自动累计
- **视频号声明原创**：创作者分成计划前提。本地原创线稿件投递时自动勾选(`extra_platforms.tencent.declare_original=auto`), 平台页可改 always/never——搬运内容勾原创会被平台处罚

## 投稿命令等价物

```
biliup -u data/cookies.json upload video.mp4 \
  --copyright 1 --tid 29 \
  --title "标题" --desc "简介" --tag a,b,c --cover cover.jpg --submit app
# 转载稿: --copyright 2 --source <原链接> (不可加 --mission-id)
# 自制稿可附带: --mission-id <活动id>
```

## 中文字幕（生肉→熟肉）

```yaml
subtitles:
  enabled: true            # 下载后自动生成中文字幕并烧入画面
  whisper_model: "small"   # 探测+转写共用, 模型存 data/models/hf
  whisper_device: "mps"    # Apple Silicon GPU; 不稳改回 "cpu"
  burn: true               # 烧进画面(B站不认外挂srt)
  font_size: 0             # 0=按高度自适应(1080p≈60, 720p≈40)
  margin_v: 0              # 0=自适应(画面高7.5%); >0=固定px
  policy:                  # 业务线默认策略; 源上可加 subtitle: 字段覆盖
    music: "never"         # 歌词/现场是表演不是解说, whisper 对唱歌不可靠
    asmr: "never"          # 耳语/触发音是表演不是解说, 转写不可靠
    food: "auto"           # 其余线建议 auto: 有解说就配中字, 纯画面自然不烧
```

- 策略取值：`always` 强制whisper转写 | `auto` 探测有语音才配 | `subs_only` 仅翻译官方字幕 | `never` 不配
- 探测逻辑：whisper 对前3分钟试转写（VAD 过滤幻觉），字符/分钟 ≥60 判定有解说才全片转写
- 典型配置：`music`/`asmr` 两条纯欣赏线 `"never"`；其余线 `"auto"`，全程旁白解说的源可显式 `"always"`
- 烧录样式：底部居中白字黑边，字幕组惯例字号≈画面高1/18、距底≈7.5%高度，`margin_v`/`font_size` 可覆盖
- 注意：硬字幕不可逆；whisper 对唱歌/耳语不可靠，因此 music/asmr 线默认不转写

## 控制台

`cli.py serve` 起服后打开 <http://127.0.0.1:8600>。十个视图按「工作台 / 内容 / 运营 / 配置」分组，明暗主题跟随系统可手动切换：

| 视图 | 用来做什么 |
|---|---|
| 总览 | 流水线六段漏斗、「需要你处理」待办（登录失效/失败稿/磁盘水位）、在跑任务（可直接终止）、今日配额、平台登录态、自动化开关；轮询/下载加工/发布全部/错峰定时/新建稿件/投喂验证码、巡检/调和/清理 |
| 任务 | 左列表（进行中 + 跨重启的历史，可筛选）/ 右详情（当前条目进度、涉及条目、带时间戳的完整日志、结果、失败堆栈）；**终止**（上传中的平台腿等落账后再停）、**强制终止**、**跳过当前条目**、重新运行 |
| 内容队列 | 卡片/列表视图，按状态、内容线、来源筛选，全库搜索；每条给出最该做的动作；勾选后批量下载加工/发布/重试/跳过；点开进条目详情（稿件 / 封面 / 分平台文案 / 记录 四个页签） |
| 素材库 | 单链接采集；标题/简介/标签/UP主/字幕全文搜索；媒体信息、QA、剪辑子资产一览；一键重探测 |
| 创作工坊 | 选母素材 → 查看证据包 → AI/人工剪辑计划 → 渲染 9:16/16:9/1:1/4:3 短片 → QA → 预览/转发布 |
| 数据运营 | 发布日历/队列、B站指标回流聚合，按平台/内容线/标题风格/封面风格对比，LLM/规则生成下周建议 |
| 片库 | 私人影视库：输入片名挑海报即建，或选一个下载好的文件夹一步添加（片名、集号自动识别；分类 电视剧/电影/动漫/综艺/纪录片 自动判断）→ 内容来自本机文件、粘贴的磁力/种子/视频链接，或按片名搜自己接入的搜索源（可在剧集页直接接入；可开**追更**定时自动搜新集）→ 现成字幕优先、否则转写翻译（术语表保人名一致）并烧录 → 手动上传，一律**仅自己可见**（当前支持 B站，需 biliup ≥ 带 `--is-only-self` 的版本；上传后回读确认私密）；不进批量发布、不占每日投稿额度；自动匹配海报/原名/简介（豆瓣+TVmaze，可选 TMDB）；分集按季分组并提示缺集，点一行就播、续播、看完接下一集，可选「烧录前校对字幕」 |
| 订阅源 | 启停/增删源，查看每个源最近一轮的发现/新增/跳过数与报错；支持 RSS/Atom 及关键词/时长过滤 |
| 平台 | 登录态、启用开关、扫码登录、创作中心直达、分平台参数 |
| 设置 | 全部可热更新配置，分组导航 + 搜索设置项，保存即生效并写入 `config/overrides.json` |

快捷键：`⌘K` / `Ctrl+K` 快速跳转与操作，`/` 聚焦当前页搜索框，`Esc` 关闭条目详情，`←`/`→` 在详情里切换上一条/下一条。

## v3 内容资产、AI 剪辑与运营闭环

### 素材库 + 全文检索

- 每条入库视频都是长期资产：媒体分辨率/时长/编码/大小、轻量 QA（文件存在/可解码/有无音视频流）、字幕文本索引都随条目保存
- SQLite FTS5 trigram 索引覆盖标题、简介、标签、UP主、字幕文本；两字中文查询自动回退 LIKE/字幕扫描兜底
- 控制台「素材库」支持单链接采集、全文搜索、按线/来源筛选、重新探测资产；默认只显示本地文件真实存在的可剪辑素材，可一键重建历史 QA/媒体信息/全文索引

### AI 二创剪辑工坊

- 证据包先行：字幕 cue、场景切换点、静音段、口播/静音占比全部来自真实文件，并按视频+字幕签名缓存；LLM 只能基于这些时间证据选段
- 本地 validator 硬约束：时间越界裁掉、重叠段丢弃、有效时长不足直接拒绝——模型不碰 ffmpeg 命令
- 可人工输入时间段跳过 AI；输出 9:16 / 16:9 / 1:1 / 4:3，分段 input seek 只解码选中窗口，重编码 H.264+AAC 并做完整解码 QA
- 剪辑产物可预览，点「转发布」复制成新的本地原创条目，接回字幕/元数据/审核/12平台投递链；若启用 commentary 配音，会继续走既有解说稿配音能力

### 采集扩展：RSS / 单链接 / 浏览器插件

- `POST /api/import-url`：粘贴任意 yt-dlp 支持链接直接入队，可选择立即下载处理
- `kind: rss` 订阅源兼容 RSSHub/博客/频道 feed，支持包含/排除关键词、最短/最长时长、每源限量；能识别 YouTube/B站/抖音链接并归一真实平台 ID 去重
- `extension/chrome/` 是免安装包 Chrome 扩展源码：`chrome://extensions` 开发者模式加载后，可一键把当前页/右键链接发送到本机 video-hub

### 分平台文案 + 数据运营

- 条目详情新增「分平台文案」：每个平台可单独覆盖标题、简介、标签、封面（`auto`=平台推荐）与定时；未填字段回退通用版本
- B站巡检抓播放/点赞/收藏/评论时同时写入 `post_metrics` 历史快照；`items.stats` 旧数据兼容进聚合
- 「数据运营」页提供发布日历、平台/内容线/标题风格/封面风格表现对比、Top 稿件和下周选题建议（LLM 可用时模型生成，否则本地规则兜底）

## 中文配音（可选）

```yaml
dub:
  enabled: true
  mode: "subtitle"       # subtitle=逐条中字配音 | commentary=LLM 写解说稿再配音
  backend: "edge"        # edge(免费默认) | minimax | doubao | kokoro(本地)
  voice: ""              # 留空=后端默认(edge: zh-CN-YunxiNeural)
  speed: 1.0
  pitch: 0               # 音调微调±Hz(仅edge); 男声解说 +8~+15 更有精气神
  bg_volume: 0.10        # 原声垫底音量 0~1; 0=全静
  max_speed: 1.6         # 配音超出字幕间隙时的最大加速倍率, 再超则截断
  lines: {music: false}  # 按内容线开关, 缺省全开(本地原创稿缺省关)
```

- 时机在字幕烧录之后：只换音轨不重编码画面，产出 `video_dub.mp4` 并替换为发布文件
- `subtitle` 模式只认**译出来的** `video.zh.srt`（它存在说明原片是外语）；原片本就是中文、或翻译没成功时不配音
- `commentary` 模式需要启用 LLM；音字一致——会配音的片不烧转写稿字幕，改烧**解说稿字幕**（听到的=读到的）；`mute_orig: true` 可让原声全静只留解说
- **条目级指定**：详情/导入（控制台、cli `--dub`、`hub_import`）可按条选「强制配音 / 不配音」，on 盖过线级开关；空=跟随内容线
- **自动适配性**：不是每条素材都适合配——片长 <10s、有效口播 <30 字（音乐标记不算）、口播覆盖率 <4% 的自动判不适合跳过（纯音乐/ASMR/空镜不会被硬配）；按条点名「强制配音」时阈值让位
- 配音是增强项：TTS 不可用、网络失败、混音失败都只是跳过这一步，条目照常进入待发布
- minimax / doubao 的密钥走环境变量（`MINIMAX_API_KEY`、`DOUBAO_TTS_APP_ID` + `DOUBAO_TTS_ACCESS_TOKEN`），配置里只存变量名

## 抖音源

```yaml
sources:
  - name: dy_someone
    kind: douyin
    url: "https://www.douyin.com/user/MS4wLjAB..."   # 用户主页 → 轮询新作品
    line: vlog
    tid: 21
    limit: 10
```

- **用户主页订阅**需要 `pip install f2` 和抖音 cookie（设置页「抖音源」或环境变量 `DOUYIN_COOKIE`）
- `url` 也可以直接填**单条视频/图集链接**：每轮只入队这一条，不需要 cookie 和 f2，走 F2 → DLPanda → HelloTik → PeanutDL 解析链
- 下载产物与 yt-dlp 线同布局，黑段修剪/封面/字幕/配音流程完全复用；也可在控制台「订阅源」页添加
- 状态：解析链依赖第三方站点与抖音接口，随对方改版可能失效——失败会按普通下载失败处理并留原因

## 本地原创线（自己拍/剪的视频）

自己的视频走同一条 字幕→元数据→审核→多平台投递 流水线，但全程按「原创」区别对待：

- **入口**：控制台顶栏「新建稿件」——浏览器直接上传（大文件带进度条）或填本机路径；`cli.py import`；`hub_import`；`POST /api/import`（路径）/ `POST /api/import/upload`（浏览器上传，流式落盘）
- **入库**：复制进 `download_dir/<id>/` 统一管理，`platform=local`、版权默认**自制**、不占每日下载额度；走独立 `import:<id>` 任务族，不排在订阅源下载后面
- **判重**：按**内容指纹**（大小+头中尾采样哈希），同视频换路径/改名/多副本都挡
- **元数据**：你填的标题/简介/标签**原样保留**，没填的才交给 LLM——以**创作者第一人称口吻**写，不出现搬运/转载/原作者字样，不加搬运稿的固定免责声明
- **防线**：不拿你的标题去做撞稿预检（那道防的是"搬别人搬过的稿"，对原创只会误拦）；与自己已发布稿件的同名自查照常——防你自己重投
- **配音**：默认不启用（你的原声就是成片）；要配可在 `dub.lines` 把该线显式开 `true`，或导入时/详情里按条指定「强制配音」
- **字幕**：导入时可按条覆盖策略（如纯画面/音乐类选「不加字幕」），空则跟随内容线
- **队列**：内容队列可按「订阅搬运 / 本地原创」筛选；`new` 积压自动清理解免本地稿
- 发布走同一套勾选/逐平台记账/补投；全部勾选平台成功后同样按 `delete_after_publish` 清文件

## 通知、闲时窗口与资源策略

- **多渠道推送** `settings.notify`：Bark / ntfy / Telegram / 钉钉 / 息知 / PushPlus / 邮件，配哪个推哪个，与桌面通知并行。任务完成/失败、巡检发现稿件下架时推送。设置页可「发送测试通知」（`POST /api/notify/test`）
- **闲时下载窗口** `settings.idle_window: "02:00-07:00"`：自动下载（连带转写/烧录/配音这些重活）只在窗内跑，支持跨零点（`22:00-06:00`）。轮询、发布、手动下载不受限；窗口内已经开跑的任务不会因为出窗被打断
- **转写资源策略** `subtitles.whisper_profile`：`eco`（30% CPU + 最低优先级）/ `balanced`（50%，默认）/ `performance`（80%）。注意优先级是对整个服务进程降的，且只降不升——从 eco 切回 performance 要重启服务才恢复优先级

## 健壮性与安全

- **断网不判死**：下载遇到网络类错误（DNS/超时/连接重置/5xx）条目留在原状态待重试，连续 3 条即中止本轮；单条累计 3 次才标失败。登录墙/下架等确定性失败仍立即标失败
- **投递逐平台落盘**：每个平台投完立即记账（含 B站 bvid），进程中途被杀后重试只补投没成功的平台，不会重复发稿；每次尝试另记 `pub_attempts` 历史
- **来源守卫**：只接受本机 `Host`，写请求拒绝跨站 `Origin`——浏览器里其他网页无法借你的登录态触发发布/删文件。CLI/MCP/插件不受影响
- **批量与搜索**：失败/已跳过页「全部重试/全部恢复」按当前线+搜索词作用于全部命中条目；卡片勾选后可对点名条目批量重试/恢复/跳过；搜索框走后端全库搜索（标题/原标题/UP主/BV号）
- **数据库**：版本化迁移（`PRAGMA user_version`）；每日快照用 sqlite 在线备份 API；被重启打断的任务会在任务历史里标 `interrupted`
- **B站数据回流**：每日巡检顺带记录播放/点赞/收藏/评论，卡片上直接看

## 封面与片头处理

- **封面优先级**：源站缩略图直接抓（webp 自动转 jpg）→ 过暗(亮度<20)或低分辨率(<480px)弃用，改多点抽帧（跳过黑帧）→ 全挂则无封面参数；产出横版 `video.jpg` + 3:4 竖版 `cover_portrait.jpg`（供快手/小红书信息流位、抖音/视频号竖封位）
- **竖版不裁主体**：竖版 = 整张横图等宽居中 + 自身放大模糊压暗作背景（旧的中心裁只留中间 42%，偏置的人脸/物体会被切掉）；源图本身比 3:4 更竖时才等价于居中裁
- **封面钩子字**：`settings.cover_hook_text`（默认开）——LLM 写中文爆款标题（主标题≤8字+副题），横版压底部渐变条、竖版压顶部模糊留白带（两版分别压，字不会被裁断）；抽帧兜底封面恒压字。LLM 不可用则保留无字图；压字前的无字底图另存 `cover_src.jpg`
- **片头黑段修剪**：`trim_black_intro`（默认开）——blackdetect 探测片头纯黑段（0.4s~8s 才动，防误伤）并重编码剪掉；下载/本地导入双入口生效，封面也从修剪后视频出帧。否则平台"无封面取首帧"兜底会黑
- 抖音/视频号横竖双封面槽各自上传；快手/小红书喂竖封
- **本地导入的封面**：导入时可指定封面图；不指定则自动用视频同目录的同名图片（`foo.mp4` 旁的 `foo.jpg/png/webp`），自带封面原样使用不压字；都没有才按该线策略处理
- **内容线封面策略**：`settings.cover_line_policy`，如 `{"local": "manual", "music": "plain"}`——`auto`(默认) 取图+压钩子字；`plain` 取图不压字；`manual` 不自动抽帧，没封面就留空等你在封面面板上传，发布前会拦下
- **封面面板**（条目抽屉）：横/竖版预览，改钩子字、AI 重写、换一帧、去字、上传自定义图；改完横竖版一起重出并立即生效
- **封面必须设上**：`settings.cover_strict`（默认开）——快手/视频号/抖音/小红书设封面失败先收弹窗重试（共 3 次），仍失败则在点「发布」前中止该平台腿（稿件未发出，可重投），不再带着平台首帧发出去；关掉则照发，投递结果里标 `cover:false`（控制台里该平台徽标变黄并标「封面」）。成功/失败留证截图落 `data/debug/<平台>_cover_ok|failed_*.png`。视频号 4:3 横版位入口时有时无，只记"部分未设上"不拦截。某平台封面流程因改版持续失败时，平台卡把封面切到「平台推荐」即可绕开

## 发布前自动校验

- **撞稿预检**：按条目目标平台逐平台搜——B站（登录态在时始终参与，中文最大公开语料作代理探测）+ YouTube（ytsearch 免登录）；抖音/快手/小红书/视频号无公开搜索 API，靠本地防线兜底。相似度≥72% 判撞稿拦截（全平台腿生效）；自动排除自己已发的稿；`--force`/卡片「强制发」可绕过
- **标题撞车**：与本地已发布稿件同名的直接拦下
- **转载校验**：copyright=2 必须有 source_url；标题≤80字、简介≤1500字自动截断

## 定时与调度

- 服务由 **launchd 常驻托管**（`~/Library/LaunchAgents/com.videohub.pipeline.plist`）：登录自启 + 崩溃自愈；重启前先确认页面无在跑任务
- `publish_slots: ["12:00","18:00","19:30","21:00","22:30"]` — 「错峰定时发布」自动分稿到 ≥4h 的档位（快手/视频号同步对齐该时刻）
- `extra_platforms.<pid>.cover` — 封面策略：`file`(默认)=上传本机封面(源缩略图/AI兜底)；`auto`=不传文件, 用平台自带推荐封面系统（抖音推荐帧/快手自动封面/视频号推荐帧/小红书自选帧）。平台页卡片下拉即切，B站固定文件封面
- `auto_poll_interval_min: 360` + `auto_download_after_poll: true` — 每 6h 自动拉新+下载+处理
- **墙钟到点调度**：启动 ~2 分钟先补一轮；按 wall-clock deadline 走表——系统睡眠唤醒后错过的轮次立即补跑，不推迟整个间隔
- `auto_workdays_only: true` — **仅工作日自动执行**，周末整 tick 跳过（手动按钮不受影响）
- `whisper_device: mps` — Apple Silicon GPU 转写（约2x速，初始化失败自动回退 cpu）

## Docker 部署（可选）

```bash
docker compose up -d --build          # 镜像内含 ffmpeg/CJK字体/双venv/sau chromium
# 宿主机先放好 bin/biliup(对应架构) 与 config/sources.yaml
```

- 数据全走卷：`config/`(私有源) `data/`(db/下载件) `vendor/sau/cookies/` `vendor/sau/logs/` `bin/`
- 端口只绑 `127.0.0.1:8600`（管理台无鉴权，公网需自加反代+鉴权）
- **容器内跑不了有头浏览器**：sau 平台扫码登录先在宿主机 `cli.py login-extra <pid>` 生成 cookie 再挂载；B站 QR 登录走 API 不受限
- 备选常驻方式仍是 macOS `launchd` / Linux `deploy/video-hub.service.example` systemd
- `delete_after_publish` — **全部勾选平台投递成功**才删本地视频；部分成功保留文件供补投，也可在条目详情里手动「清理本地文件」（跳过条目总是删文件、留去重记录）
- `cli.py doctor` — 体检：cookie/登录态/活动数/队列/今日已投

## 防重复 & 每日额度

**五层防重**（已发视频绝不可能再下载/重投）：
1. DB 唯一键 `UNIQUE(platform, source_id)` —— 同一视频(按视频ID)只入队一次，频道源和搜索源命中同一视频也会去重；**本地导入按内容指纹**（大小+头中尾采样哈希）判重，同视频换路径/改名/多副本都挡
2. yt-dlp `download_archive` —— 下载过的视频即使重置状态也跳过下载
3. 已 `published` 的条目永远不再进入下载/发布流程
4. 发布前撞稿预检：按目标平台搜相似稿（B站/YouTube 可搜，其余平台本地防线兜底）相似度≥72% 拦截
5. 同名标题拦截：与已发布稿件同名的直接拒绝

**额度**：
- `daily_download_limit: 5` —— 批量下载/自动调度每天最多处理 5 条，额度用完自动停，明天继续
- `daily_upload_limit: 3` —— 每日投稿上限(条目级=每平台限额; 5 平台全开时全站合计≤15帖/天, 养号期 2-3 成熟后≤5)
- `download_mix_lines: true` —— 每日下载额度按内容线轮转均摊（每线轮流一条，耗尽让位），避免单条内容线吃满全天配额
- 手动触发不受影响：**卡片上的「下载」按钮** / 队列勾选「下载加工」/ `cli.py download --id <id>` 想下哪条下哪条，不占额度

**手动 vs 自动的区别**（仅此两点）：
| | 自动(调度器/批量按钮) | 手动(卡片/勾选下载/--id) |
|---|---|---|
| 每日额度 | 受 `daily_download_limit` 限制并计入今日用量 | 不受限，也不计入今日用量 |
| 处理范围 | 按队列顺序取 new | 指定单条 |
| 流水线 | 完全相同：下载→字幕判定→LLM标题→ready | 相同 |

其余（失败重试、撞稿预检、活动匹配、转载来源）手动自动完全一致。

## 给 AI Agent 用（DSH 插件 / MCP / Skill / 裸 API 四选一）

video-hub 不止有 Web 控制台——四种方式让 AI 工具直接驱动整条流水线：

**1. DeepSeek Harness 原生插件（dsh 用户首选）**

`plugins/dsh-video-hub/` 是标准 dsh bundle 包，装到你的 DSH 后 29 个 `hub_*` 工具进原生工具系统（非外挂 MCP），会话里直接说"把 ready 队列发掉""1372 改个标题"：

- **插件市场**：DSH Plugins → 开「Custom plugin indexes」→ Discover 添加源 `https://zhaojiale001016.github.io/video-hub/dsh-index.json` → 搜 video-hub 一键安装
- **命令行**：`dsh plugin --profile <p> add 'zhaojiale001016/video-hub#path:/plugins/dsh-video-hub'`
- **本地**：`dsh plugin --profile <p> add ./plugins/dsh-video-hub`

装完重启 DSH 生效。默认连 `http://127.0.0.1:8600`，改端口在 profile 的 `cordis.patch.yml`
覆盖 `video-hub` 条目 `config.api`，或设 `VIDEOHUB_API` 环境变量。
详见 [plugins/dsh-video-hub/README.md](plugins/dsh-video-hub/README.md)。

**2. MCP Server（一次接入全 MCP 生态）**

`mcp_server.py` 是零依赖 stdio MCP server（只需 httpx），暴露 29 个 `hub_*` 工具。
要求管理服务在跑（`cli.py serve`/常驻）。客户端配置：

```json
{"mcpServers": {"video-hub": {
  "command": "/path/to/video-hub/.venv/bin/python3",
  "args": ["/path/to/video-hub/cli.py", "mcp"]}}}
```

配进 `claude_desktop_config.json` / `.mcp.json` / Cursor / Devin / Windsurf 等任意 MCP 客户端，
agent 即可查队列、改元数据、发布、补投、加源、追任务进度。

**3. Agent Skill（免 MCP 配置的轻量方案）**

`skills/video-hub/SKILL.md` 是通用 skill 定义——教会 agent 用 REST API/CLI 驱动中台。
安装：复制或软链到对应目录即可——

```bash
ln -s ~/video-hub/skills/video-hub ~/.claude/skills/video-hub   # Claude Code
ln -s ~/video-hub/skills/video-hub ~/.codex/skills/video-hub    # Codex
ln -s ~/video-hub/skills/video-hub ~/.devin/skills/video-hub    # Devin
```

**4. 裸 API / CLI**

FastAPI 自带 OpenAPI：`http://127.0.0.1:8600/openapi.json`（在线文档 `/docs`），
agent 可自行生成调用；CLI 全功能 `cli.py --help`。给 coding agent 的仓库导引见 [AGENTS.md](AGENTS.md)。

## 测试与发布

```bash
.venv/bin/python -m pytest tests/ -q                          # 单测 + FastAPI 集成测试(含前端冒烟与设置键双向核对)
.venv/bin/python -m compileall -q pipeline web cli.py mcp_server.py vendor/douyindl
node tests/frontend_smoke.mjs                                  # 前端冒烟(node vm + 假 DOM)
```

发布流程：`git tag vX.Y.Z && git push --tags` → `gh release create`。版本历史见 [CHANGELOG.md](CHANGELOG.md)。

## 法律与免责（务必阅读）

本项目是**第三方内容的中转/发布工具**。使用前请自行确认：

- 你对搬运的视频拥有合法使用权（原作者授权/CC 许可/合理使用抗辩），并遵守来源站与各发布平台的条款
- 简介中的「如有侵权请联系删除」不是免责金牌——**收到权利人通知必须立即配合下架**
- B站投稿选「转载」必须如实填写出处；选「自制」构成原创声明，被查实搬运会下架扣分甚至封号
- 请尊重原作者：保留可识别的作者信息、不冒充原创、不在原作者已入驻的平台抢发其内容
- 本项目按 MIT 协议提供，使用者对自身发布行为负全部责任

## 隐私与安全

- 所有 cookie/凭证存于 `data/`（已 gitignore），**绝不入库**；代理串里的账密在 API 回显时自动打码
- 推送渠道的 token/webhook 与 `douyin_cookie` 经设置页保存后以**明文**写入 `config/overrides.json`（已 gitignore），注意文件权限与备份去向
- **会联网到第三方的可选功能**：配音在线后端（edge/minimax/doubao）会把字幕或解说稿文本发给对应 TTS 服务；抖音兜底解析器（DLPanda/HelloTik/PeanutDL）会把视频链接发给这些第三方站点；LLM `api` 后端会把标题与字幕片段发给你配置的接口。介意就用本地方案（kokoro / kscc）或不开对应功能
- 管理台无鉴权——**仅监听 127.0.0.1**；如需暴露到局域网请先自行加反代鉴权
- `config/sources.yaml`、`config/overrides.json`、`data/` 整目录均为本地私有
