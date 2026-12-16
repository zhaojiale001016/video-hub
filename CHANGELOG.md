# Changelog

## v3.16.2 (2026-12-16) — 官网内容追齐(docs)

**文档**

- **docs(官网)**: 新增「它不只是流水线，还会经营」一节——聚焦线调度/新鲜度打分/库存水位闸门/B站活动雷达/分平台文案自动生成/轮询水位闭环六张卡(v3.13~v3.16 经营主线此前官网完全缺失); 值守区补大文件上传预算/磁盘水位闸门/同人同标题去重/配置原子校验四卡; 每日额度补"补投不重复占额"语义; 节重编号 01~08, 导航加「经营」

## v3.16.1 (2026-12-16) — 一键今日自动下载 + 同人同标题重复自动跳过 (2026-12-16) — 一键今日自动下载 + 同人同标题重复自动跳过

**新功能**

- **feat(手动触发)**: `POST /api/auto-download` 手动触发完整「轮询→下载」流程——重启后自动下载不再干等调度器到点(轮询间隔 12h); 任务名 `download:auto` 与 download 同族防并发双加工, 总览快捷操作加按钮, 任务中心可重跑
- **feat(入库去重)**: 集锦/连载频道给不同视频重用一字不差标题导致的"跳过/已发布视频又回到待发布"根治——轮询入库前三链(频道/RSS/抖音)同口径查 `db.dup_title_exists`: 视频号全新但同UP主同标题已存在(任何状态)即跳过不入队; 空人名不参与防误伤, 同视频再遇不计入 skipped, 手动导入不受限。历史数据回放: 全部重复来自三个集锦频道且全已跳过, 零误伤

**测试**: +7 例, 全量 560 例通过

## v3.16.0 (2026-12-15) — 经营方向感知调度 + B站活动雷达 + 库存水位闭环 (2026-12-15) — 经营方向感知调度 + B站活动雷达 + 库存水位闭环

**运营调度(体育电竞聚焦)**

- **feat(聚焦调度)**: 批量轮询/下载/发布从单纯水量控制升级为经营方向感知——聚焦线优先吃水位和额度, exclusive 模式只跑聚焦批量但保留手动点名能力; 打分补入新鲜度并用首次发现时间兜底, 适配赛事高光强时效; 同清晰度窗口内优先 50/60fps 源; 标题日期新鲜度识别 + 核心线库存调度
- **feat(库存闸门)**: ready 库存容量闸门——按 ready 条数与主文件容量双重 backpressure 暂停自动新稿下载, 防体育/电竞库存积压超过发布出水口后继续占盘放过期; 失败/跳过/孤儿残留自动回收; 烧录/配音/抹水印失败不再留下可被误认为成品的半截文件; evergreen 技巧/盘点库存不再按赛事时效被误清
- **feat(术语表)**: 字幕翻译/解说稿/文案 prompt 按内容线注入术语表——体育/电竞专有名词(武器名/选手名)不再翻错或当人名

**变现(B站活动)**

- **feat(活动雷达)**: 首页活动雷达——相关活动/库存候选/已参与稿数一屏可见; 有奖活动候选在聚焦分区内优先发布, 不再与普通稿同权排队错过活动窗口; 活动高置信预估只认具体项目词(同项目异名互认)
- **fix(活动匹配)**: 扣篮/进球/世锦赛等跨联赛通用词不再充当高置信证据——此前会让 CBA 活动抬 NBA 稿、英超活动抬欧冠稿
- **feat(分平台文案)**: 抖音/快手不再沿用B站长标题——分平台文案自动生成与库存回填, 合并时保留人工版本与封面/定时; `missions.llm` 进设置, `missions.match` 结构校验

**测试**: +48 例, 全量通过

## v3.15.0 (2026-12-08) — sau 大文件超时按大小给预算 + 磁盘水位环境闸门 + 发布防重 (2026-12-08) — sau 大文件超时按大小给预算 + 磁盘水位环境闸门 + 发布防重

**新功能/行为变化**

- **feat(sau 上传超时)**: 单平台腿外层超时从固定 30min 改为按文件大小给预算 `multipub.sau_timeout`——小文件保持 1800s 原语义; 大文件按保守速率 `sau_upload_min_mb_s`(默认 1.5MB/s, 0.3~50)估算传输耗时 + 15min 固定开销 × 1.25 余量, 上限 `sau_upload_timeout_cap_s`(默认 10800s, 1800~21600), 经 env 注入快手/小红书/抖音上传器(#7655: 4.85GB/4K60 快手实传约 30min, 固定 30min 外层超时会误杀进行中的上传)。两个新设置进 UI 并带边界校验
- **feat(磁盘水位)**: 水位不足升级为环境级闸门 `DiskLowError`——不再把整队逐条刷成 failed: 当前条不增加 retries、批处理即时中止、条目留队, 清理磁盘或调水位后下轮直接重跑(与 cookie 环境故障同语义); `min_free_gb` 显式 0 = 关闭(修掉 `or` 把 0 吃成默认值的解析坑); 导入端点共用同一水位解读
- **fix(每日额度)**: 补投已计入今日发布数的同一条目不再重复占 `daily_upload_limit` 名额——此前同日补投一条稿会白白消耗一个配额

**修复(vendor/sau)**

- **fix(快手发布)**: 发布点击去重防重复发帖——初始「发布」/确认点出去后超时等待不再重复点(服务端可能已受理但导航慢, 重复点击有重复发帖风险); 跳转等待 5s→`SAU_KS_PUBLISH_WAIT_TIMEOUT_S`(默认 60s); 重试每轮先认 URL 已到作品管理页即成功
- PATCHES.md 补记小红书/抖音上传器有界循环改造(v3.10 已上线, 文档追齐)

**测试**: +9 例(超时预算下限/缩放/上限/注入/快手发布等待可配/水位关闭语义/水位闸门中止保队), 全量 505 例通过

## v3.14.3 (2026-12-08) — 中文内容观众适配词表扩充 (2026-12-08) — 中文内容观众适配词表扩充

**增强**

- **feat(观众适配)**: 视觉/低语言成本词表补中文内容向关键词(古筝/二胡/琵琶/民乐/国乐/榫卯/非遗/手工艺/匠人/街头艺人/武术/太极等)——中文标题稿件此前完全吃不到视觉加分, 在下载排序里被同质量英文内容系统性压后; 配合中文源方向(民乐演奏/传统手艺/街头现场)打分不再偏科

## v3.14.2 (2026-12-08) — 快手上传限额竞态自愈(vendor/sau)

**修复**

- **fix(快手投递)**: #7622 事故——发布页内置兜底限额 15分钟/4GB, 账号真实限额靠 `/video/pc/upload/config` 异步覆盖; 配置没到就选文件会按兜底校验, 15 分钟以上的片被弹「选择视频时长超过最大限制」拒收→编辑表单永不渲染→外层空转 10 分钟还报「上传通道可能未就绪」假原因。补丁双保险: ①选文件前 `_wait_upload_config_ready` 等规则区「支持时长X以内」文案出现非兜底值(上限 `SAU_KS_CONFIG_WAIT_S` 默认 20s, 超时放行); ②`_wait_desc_form` 加拒收快速失败+自愈——命中拒收 toast 先等配置落地再自动重选文件(默认 2 次), 用尽仍拒带原文抛真实原因; 轮询 3s→2s, 表单超时错误附上曾出现的拒收文案

## v3.14.1 (2026-12-07) — 繁体中文字幕归一简体 (2026-12-07) — 繁体中文字幕归一简体

**修复**

- **fix(字幕)**: 油管自带 zh-TW/zh-Hant 繁体轨通过 `_is_zh` 的中文判定被原样引用, 烧出来是繁体——新增 `_adopt_zh` 归一: 现成中文字幕(外挂/内嵌轨)与 whisper 中文转写稿一律过 OpenCC `t2s` 转简体并标准化为 srt(`video.zh.srt`), 顺带统一 vtt→srt 转制与 ASS 残留清洗; opencc 缺失时回退原文件不阻断链路。新增依赖 `opencc-python-reimplemented`

**测试**: 更新内嵌轨用例适配归一语义 + 新增繁转简用例, 全量通过

## v3.14.0 (2026-12-07) — 配置边界校验+原子提交 + 队列调度修正 + 默认值调整 (2026-12-07) — 配置边界校验+原子提交 + 队列调度修正 + 默认值调整

**新功能**

- **feat(配置校验)**: `PUT /api/settings` 从"类型能解析就收"升级为领域边界校验——数值范围(如 `poll_line_queue_cap` 0~20 / `daily_upload_limit` 0~10 / `max_height` 360~4320)、枚举值(whisper 后端/档速、sponsorblock、submit_api、dub 后端等)、格式(`idle_window` 须 HH:MM-HH:MM、`publish_slots` 定时档须合法 HH:MM 且≤8 个)三层拦误输入; 跨字段逻辑约束: `precheck_autoskip` 不能低于 `precheck_threshold`、`select_w_*` 权重不能同时为 0。整批先验后提交: 深拷贝工作副本验完一整批, 落盘成功才原子换引用——非法批不再半落内存半不落盘; `dub.pitch` 负值(降调)不再被类型层误杀
- **feat(轮询排序)**: 总水位 `poll_queue_cap` 开启时按各线待下载深度升序先补浅水区, 平局按天轮庄, 组内源也轮庄——否则 yaml 靠前的线每轮先吃总水位, 靠后的线长期饿死
- **feat(半成品优先)**: downloaded 中途态(上次中断时已下载/转写了一半的)排在 new 队列前续跑清账——已投入的下载和算力不能被新队列挤到后面; 两档各自保持按线轮转
- **feat(设置项补齐)**: schema 补 `download_mix_lines`/`trim_black_intro`/`sau_headed_platforms` 进 UI; README/example 字幕策略文档对齐现行规则(music/asmr never, 其余 auto)

**修复**

- **fix(打分权重)**: `select_w_*` 手写配成负数/非数值/三项全 0 时回退默认权重——全 0 所有稿件同分, 质量挑选静默失效

**默认值调整**(只影响未显式配置的用户; 已有 yaml/overrides 配置不变)

- `daily_upload_limit` 5→3 —— 养号期防 B站 21566 风控优先
- `daily_download_limit` 0(不限)→5 —— 配合轮询水位闭环, 入库出库同量级
- `auto_download_after_poll` false→true —— 轮询发现即下载加工, 流水线自转
- `delete_after_publish` false→**true** —— 全平台投递成功即清本地文件, 磁盘不再悄悄涨满(片库分集 `series_keep_files` 仍豁免)。**升级用户注意: 想留文件的请在设置里显式关掉**
- `per_source_poll_cap` 30→15; `llm.timeout` 45→120s(长片翻译大批量块不再超时)

**测试**: +5 例(配置边界/原子性+跨字段/半成品优先/浅水优先/权重回退), 全量 495 例通过

## v3.13.0 (2026-12-07) — 轮询水位闭环 + 首映留队重试 + 源限量死键修复 (2026-12-07) — 轮询水位闭环 + 首映留队重试 + 源限量死键修复

**新功能**

- **feat(轮询水位)**: 入库追随出水量——待下载队列是水库, 下载配额是出水口, 不控入库队列无限堆积(实测积到 647 条, 绝大多数放到过期都轮不到下载)。两级水位: 单线 `poll_line_queue_cap`(默认 4, 高产线不能挤占其他线的多样性) + 总量 `poll_queue_cap`(默认 0=关, 作兜底总闸); 水位满该线本轮休渔, 等下载消耗腾出空间再进新货, 队列收敛在数日下载量量级。门内也节水: 源单批次最多补到水位线, 防一个批次越顶超额灌水。设置进 UI(schema+SGROUPS+example 三处同步)
- **feat(首映留队)**: `Premieres in X` 从永久失败移到独立类别 `errfmt.is_upcoming_premiere`——首映尚未开播, 播出后重试可成。留队等播出, 重试窗口放宽到 `_MAX_PREMIERE_RETRIES`=5(首播常在数小时~1天后, 3 次窗口等不到), 满次数才判死; 不计网络连击也不计风控连击——整队都是首映也不熔断

**修复**

- **fix(源限量键)**: 源级限量正典键是 `limit`(UI/文档/轮询链全读它), 但 `poll_limit` 与全局设置同形, 手写容易混——三个轮询实现(youtube/douyin/rss)统一接受别名兜底, 水位钳制读同一套键; 并存时正典 `limit` 优先

**测试**: +11 例(首映分类/留队/不熔断 + 水位休渔/钳制/同轮记账/总闸/关闭语义 + 键解析), 全量 490 例通过

## v3.12.1 (2026-12-07) — 代理语义统一: 未配置强制直连, 不再隐式拾取系统代理

**修复**

- **fix(proxy)**: yt-dlp 不显式传 `proxy` 时会隐式拾取 macOS 系统代理——代理客户端退出但系统设置残留(或系统代理本身坏掉)时, 轮询/下载全部被拖成 `SSL: UNEXPECTED_EOF_WHILE_READING`, 报错完全不指向真实病因。`downloader._base_opts` 改为恒传代理参数: `settings.proxy` > `https_proxy`/`HTTPS_PROXY` 环境变量 > 两者都空时传 `""` 强制直连——没配代理就是直连, 行为不再随系统设置漂
- **fix(precheck)**: 撞稿预检的 ytsearch 此前自建 opts 不走统一代理语义, 系统代理坏掉时会比下载先卡死; 改为复用 `_base_opts`

**测试**: +4 例(未配置强制直连/显式代理优先/环境变量兜底/预检同语义), 全量 479 例通过

## v3.12.0 (2026-12-07) — 控制台整体重做 + 任务可终止 + 片库重新设计

**fix(并发读)**: 控制台后端所有线程共用一条 sqlite 连接, 写有锁读没锁——相同 SQL 命中语句缓存时游标互相重置, 读到 None/空集。线上表现: `/api/stats` 约三成 500(11740 次里 3427 次), 列表查询偶发静默返回空。`db.DB.conn` 改为串行化包装(`_Conn`: 语句持锁执行, 查询在锁内取尽), 并发打 400 次全部 200

**feat(任务控制)**: 新模块 `pipeline/jobctl.py`——任务不再只能看。**终止**(下载/转写/烧录立即停, 条目原样留队不记失败; 正在向平台上传的那条腿等它出结果并记账后再停, 避免半截稿件)、**强制终止**(连上传进程一起杀, 二次确认)、**跳过当前条目**(批处理里本轮不处理这一条, 接着跑下一条)。任务线程起的子进程自动登记, 终止时连带杀掉; aria2 下载任务终止时同步从 aria2 移除。任务详情(全量带时间戳日志/涉及条目/结果/错误堆栈)结束后落盘 `data/job_details/`, 重启后仍可查。API: `POST /api/jobs/{id}/cancel {force?}`、`POST /api/jobs/{id}/skip-item`、`GET /api/jobs/{id}`; `POST /api/items/run {action: download|publish, ids}` 对勾选的条目直接起任务

**feat(控制台重做)**: 前端从零重写——新设计系统(明暗双主题, 全部走 CSS 变量)、侧栏按「工作台 / 内容 / 运营 / 配置」分组、`⌘K` 快速跳转与操作、统一的确认/输入框(不再用浏览器原生弹窗)。
- **总览**: 流水线六段漏斗 + 「需要你处理」待办(登录失效/失败稿/磁盘水位) + 在跑任务(可直接终止)
- **任务中心**: 左列表(进行中+历史, 可筛选) / 右详情(当前条目进度、涉及条目可直接打开或重试、可筛选可复制的完整日志、结果表、失败堆栈); 结束的任务可「重新运行」
- **内容队列**: 卡片/列表两种视图, 每条给出此刻最该做的动作; 勾选后可批量下载加工/发布/重试/跳过
- **条目详情**: 稿件 / 封面 / 分平台文案 / 记录 四个页签; 任何视图都能打开(任务中心、数据页、片库); 处理中的条目可直接查看或终止所属任务; 烧录前校对字幕也在这里
- **设置**: 分组导航 + 搜索设置项 + 未保存提示
- 代码拆为 `app.js`(核心) + `view-*.js`(各视图), 仍是原生 JS 无构建

**feat(片库重新设计)**:
- 不再要求先选类型再建空壳: 一个输入框既搜片库, 也可输入片名查资料库, **点一张海报就建好**(海报/年份/简介/分类跟着资料走); 分类扩为 电视剧/电影/动漫/综艺/纪录片/其他, 只是标签, 随时可改
- **从本机文件夹一步添加**: 目录浏览点选(`GET /api/fs/browse`), 片名从发布名里猜(`Black.Mirror.S03.1080p` → Black Mirror), 集号自动识别, 同名并入已有的剧(`POST /api/series/from-path`)
- **粘贴链接下载**: 磁力/种子/视频页面链接直接下, 不需要配搜索源
- **搜索源可在剧集页直接接入**: 没接源时不再报错, 而是展开接入表单(Torznab / yt-dlp 站内搜索 / 自定义接口)
- 分集按季分组、提示缺集; **点整行就播**, 看完自动接下一集; 资料头「继续看 S03E02」, 首页「继续观看」; 可手动标已看/未看
- 追更开关提到资料头; 上传降为可选的「备份上传」, 平台勾选/字幕策略按剧记住
- 候选海报走后端代理(`/api/showmeta/poster`, 只代白名单图床): 豆瓣图床防盗链导致的裂图修复; 豆瓣部分节点按 TLS 指纹拦 Python 客户端时回退系统 curl

**fix(测试污染)**: 测试一直把假任务记录写进真实 `data/jobs.log`(「片库上传 · 剧 #1」等)——`tests/conftest.py` 统一把落盘目录指到临时目录

**chore**: 任务摘要不再显示 Python 字典原文; CI 的 JS 语法检查覆盖全部前端脚本

**实测**: 线上并发 400 次 `/api/stats` 全 200; 线上起任务并终止 → 状态「已终止」、历史留痕; 真实浏览器走查各视图与明暗主题无 JS 报错; 豆瓣候选海报 6/6 加载。未在线上真实跑的: 终止正在上传的任务(仅单测覆盖 shield/强制两条路径)、从文件夹建剧的完整处理链

**测试**: +28 例(并发读/任务控制/片库入口/目录浏览/海报代理), 全量 475 例通过; 前端冒烟按新界面重写


## v3.11.0 (2026-12-04) — 片库: 追更 + 海报简介资料匹配

**feat(追更)**: 剧集页开「追更」后每 `finder.follow_interval_h`(默认 6 小时, 0=关)自动搜新集 → 下载 → 配字幕烧录, 停在待上传(上传永远手动); 只挑集号比已有更大的候选, 整季包不追, 每轮每部最多 `finder.follow_max`(默认 3)集; 同一资源失败 3 次放弃等搜索源出新的; 自动追更只在闲时下载窗口内跑, 也可在剧集页手动「立即检查」; sqlite v11(`series.follow/follow_q/follow_season/follow_seen/followed_at`)。API: `POST /api/series/{id}/follow-check`; 工具: `hub_series_follow`

**feat(资料匹配)**: `pipeline/showmeta.py`——豆瓣(中文片名命中最高, 给海报/年份/原名)+TVmaze(英文简介)+TMDB(填 `finder.tmdb_key` 才启用)三个资料库, 剧集页「匹配资料」挑候选或新建时自动静默匹配(片名对得上才套用); 海报落盘随剧展示, 外文简介在 LLM 可用时译成中文; 海报只从豆瓣/TVmaze/TMDB 图床下(防任意 URL 落盘), 删剧集时随删。API: `POST /api/series/{id}/meta/search|apply|auto`; 工具: `hub_series_meta`

**fix(设置持久化)**: 搜索源/模型接入等 dict 型设置传 null 删除后, 写回 overrides 时深合并把删除吞掉、重启后复活——改为整体覆盖写回

**fix(片库)**: 删剧集时海报随删(之前变孤儿文件)

**实测**: 豆瓣实时搜「权力的游戏」自动套上 Game of Thrones 海报/2011/中文简介; 假 Torznab 源 + aria2 全链——已有 E01 时只挑 E02, 内嵌字幕抽取→翻译→烧录→ready, 二次检查正确报「没有新集」

**测试**: +15 例, 全量 447 例通过

## v3.10.0 (2026-12-04) — 片库: 本地直接看 + 烧录前校对字幕

**feat(本地观看)**: 片库分集行加播放按钮, 在本机直接看处理好的熟肉; 观看进度存浏览器, 下次从断点续播, 行上显示「看到 12:30 / 已看完」; 关掉预览窗即停播

**feat(字幕校对)**: 导入/下载时可勾「烧录前先让我校对字幕」(`items.sub_hold`, sqlite v10)——译文出来后停在烧录前, 在片库页直接改整份 srt, 「确认并烧录」才继续; 待校对分集不进自动批处理; 烧录后不可再改(原片已删)。API: `GET/PUT /api/items/{id}/subtitle`、`POST /api/items/{id}/subtitle/approve`; `hub_series_import` 加 `review` 参数

**chore**: 核对 biliup 1.3.5 对公开投稿全部参数(自制/转载/活动/定时/封面)的兼容性, 无未知参数

**测试**: +1 例 + 前端冒烟校对/播放断言, 全量 432 例通过

## v3.9.0 (2026-12-04) — 私人片库: 片名找资源 + 生肉转熟肉 + 仅自己可见上传

**feat(片库)**: 新视图「片库」+ `pipeline/series.py`——剧/季/集分组(sqlite v8: `series` 表 + `items.series_id/season/episode/visibility`); 单文件或整季目录导入, 文件名自动识别 S01E03/第3集; 标题固定「剧名 SxxEyy」不经 LLM 改写; 只手动上传、不进 publish-all、不占每日投稿额度; `series_keep_files` 默认保留本地文件

**feat(仅自己可见)**: `multipub.PRIVATE_OK` 能力登记(YouTube `--visibility private`) + B站 `--is-only-self`(探测 biliup 是否支持); 不支持私密的平台/二进制一律拒投该腿, 不降级成公开; 剧集可配合集/播放列表名随投递带上

**feat(熟肉增强)**: 字幕来源 外挂字幕 → 内嵌文本轨抽取 → whisper 转写; 片库翻译带术语表 + 上文译文, 人名称谓全剧一致

**feat(模型接入)**: `llm.profiles.<task>` 按任务(translate/search)单独接模型, API key 可在设置页直接填, 回显掩码

**feat(搜索中台)**: `pipeline/finder.py`——Torznab(Prowlarr/Jackett)/yt-dlp 搜索/自定义 JSON 接口三种搜索源适配, 源全部用户自配不内置站点; LLM 扩展片名; 做种/画质/命中度本地打分; 磁力/种子走 aria2 RPC、其余走 yt-dlp, 下完自动收为分集并处理

**feat(B站私密回读)**: 私密投稿成功后 `biliup show` 回读 `is_only_self` 记入 `extra_pub.bilibili.private`, 未生效时醒目告警; 私密稿跳过公共 API 存活复核(恒 -404 会误判下架)。biliup 升级到 1.3.5 实测私密投稿生效

**fix(影视片源)**: 日语字幕不再被当成中文跳过翻译(`_is_zh` 按行判并排除假名); 烧录时 DTS/无损/多音轨片源只留首条音轨转 AAC、10-bit 压成 8-bit; B站上传时限按体积放宽; 片库分集封面默认不压字; 剧集级 B站分区(sqlite v9); 搜索源断网/被墙时报错而不是显示"没搜到"

**fix(片库交互)**: 单集上传/失败重传/改集号/改剧名联动标题; 私密稿目标平台只含有私密能力的; 抽屉禁选不支持私密的平台; 熟肉链路体检提示

**feat(agent)**: MCP 与 dsh 插件新增 6 个片库工具 `hub_series/hub_series_add/hub_series_import/hub_series_publish/hub_find/hub_fetch`(共 29 个); aria2 装了即自动拉起; 4K 片源烧录降到清晰度上限; 外挂字幕选择顺序 中文→无标记→英文→其他

**实测**: B站私密投稿(biliup 1.3.5)回读确认 is_only_self; 40 分钟整集 转写→翻译(852 条)→烧录约 10 分钟; 种子经 aria2 下载→熟肉→网页端私密上传全链路跑通

**测试**: +38 例(tests/test_series.py) + 前端冒烟片库/设置/抽屉断言, 全量 431 例通过

## v3.8.0 (2026-12-04) — YouTube 登录态直连浏览器 + 人机验证熔断 + 环境故障不刷队

**feat(cookies_browser)**: 新设置直接读取本机浏览器登录态(chrome/edge/firefox/safari, 可 `chrome:Default` 指定 profile)——YouTube 风控不再手工导出 cookies.txt; 与 cookies_file 可同时配置 yt-dlp 合并; 设置边界整体预检(批量 PUT 中它非法不会把前面键热应用成半残状态); README 补 Deno 依赖(yt-dlp-ejs 解 JS 挑战)

**fix(人机验证熔断)**: 连续 3 条 YouTube botwall 判定缺登录态/出口 IP 被风控本轮中止——不再把整队 559 条刷成 failed; 只有真正打进 YouTube 下载器的结果才证实/证伪风控状态(非 YT 稿不干扰计数)

**fix(环境故障不刷队)**: cookies_browser 配置名写错/钥匙串拒绝/浏览器不存在是环境级故障——首条即中止留队, 不逐条刷死; 源列表 enabled 缺省 true 修复

**docs**: AGENTS.md 内容源治理红线——源/内容线的增删停用与版权判断是用户经营决策, agent 只调参数/新增/重归类

**测试**: +10 例(cookies tuple/profile 后缀/设置边界预检/半写回滚/botwall 熔断), 全量 393 例通过

 — B站稿件指标周期采集 + 街球视觉词 + 防假重启文档

## v3.7.0 (2026-12-03) — B站稿件指标周期采集 + 街球视觉词 + 防假重启文档

**feat(指标回流)**: `uploader.collect_bili_metrics`——公共 view API 周期快照已发B站稿件的播放/点赞/投币/收藏/评论/弹幕/分享, 存 `post_metrics` 供趋势与选题分析; 30 天窗口外老稿自动停止追踪; `_metrics_scheduler` 常驻线程启动 5 分钟后首采、之后每 2 小时一轮, 与一次性存活校验解耦。其余平台(sau)暂未回传帖子 id, 暂无法采集

**feat(观众适配词表)**: 街球/单挑/野球/脚踝终结/业余联赛 + streetball/1v1/3v3/ankle breaker/pickup game/aau 进视觉驱动词表

**docs**: AGENTS.md 补服务重启正确流程——`cli.py serve` 对 SIGTERM 可能拖延退出, 必须杀真实监听器(lsof 端口)并确认死透再启动, 否则新实例 bind 失败自杀、老进程继续服役表现为"重启了但配置/代码不生效"; 验证重启生效必须看业务信号不能只看进程在

**测试**: +1 例净增, 全量 383 例通过

 — 撞稿拦截逐腿化: 不勾不检 + 撞B站不再株连全平台

## v3.6.0 (2026-12-03) — 撞稿拦截逐腿化: 不勾不检 + 撞B站不再株连全平台

**实战投诉**: 取消勾选B站仍被B站撞稿拦截(sessdata 强制注入代理探测); 撞B站 81% 直接中断整个发布, 抖音/快手/视频号一个也发不出去

**修复**

- **fix(不勾不检)**: 删除"有B站登录态就强制把B站塞进检测目标"的代理探测逻辑——撞车检测只比对该平台自家语料, 不投B站检测B站毫无意义
- **fix(逐腿拦截)**: 撞稿命中只摘出命中平台那条腿(落账 `extra_pub.<pid>.collision=true` 带相似度和撞车稿链接), 其余平台腿照常投递; B站有重复不代表抖音/快手有——各家语料独立, 一条腿的证据不株连全平台
- **fix(autoskip 收敛)**: 高度相似自动跳过+删文件只在**全部目标腿都撞**时生效(单平台投放的主要保护保留); 多平台稿件不再因单一平台撞稿白丢库存
- **fix(下载前预检同语义)**: 只有可检索目标全覆盖时才下载前整跳; 多平台稿命中只记日志, 留待发布时逐腿精确拦截
- 逃生门不变: 确认非重复后「强制发」跳过预检正常补投全部被拦腿

**测试**

- +4 例逐腿语义端到端: 双投撞B站→快手独投+B站腿落账、唯一腿被撞→拦截报错但不删文件、命中非目标平台→完全忽略; 更新代理探测旧用例; 全量 382 例通过

 — LLM 语义活动匹配 + 系列分集撞稿免疫 + 同源自撞排除

## v3.5.0 (2026-12-03) — LLM 语义活动匹配 + 系列分集撞稿免疫 + 同源自撞排除

**活动匹配(missions)**

- **feat(LLM匹配)**: 活动挑选 LLM 语义优先——关键词匹配解不开词汇鸿沟(风暴↔看世界/荒野↔旅途), 错配成本远高于漏配; 模型判断"内容是否真的贴合活动主题", 明确无贴合返回哨兵`mission_id=0`不再落关键词兜底, LLM 不可用回退关键词严格匹配; `missions.llm=false` 可关
- **fix(关键词收紧)**: 回退路径恢复语境双向门槛——命中活动的关键词必须在稿件语境同现否则宁可不参加; 修马蹄进美食活动这类污染词错配("美食"同挂 relax/factory/food 词表)比漏配危害大得多, 不对称成本决定严格化

**撞稿预检(precheck)**

- **feat(分集免疫)**: `_episode_no` 提取系列分集号(#6/第12集/ep3/Compilation 109)——集锦/合集类共享标题模板归一化后只差1-2个数字字符, 纯文本相似度必然97%+但它们是完全不同的视频; `_collision_sim` 分集号不同直接压 similarity 不误判撞稿, 撞稿预检与发布前同名拦截(uploader 同换)同步生效
- **fix(同源自撞)**: YouTube 后端排除源视频自身——YouTube 来源稿搜自己必然 100% 相似, 一开 YouTube 投递全灭

**测试**

- +13 例: LLM 匹配选/拒/候选外回退/不可用回退、关键词双向门槛、分集号提取各格式、分集不同不误撞、同源自撞排除; 全量 378 例通过

: 观众适配打分 + 全局解说过滤 + 视觉集锦剪辑

## v3.4.0 (2026-12-03) — 低语言成本内容战略: 观众适配打分 + 全局解说过滤 + 视觉集锦剪辑

**内容策略**

- **移除商业/科普线**: 本地订阅配置删除 business/science 及其来源; 存量待处理队列中商业/科普与旧体育/电竞英文分析源共 99 条已批量跳过(操作前已备份 DB)
- **体育/电竞转向高光**: 旧战术分析/纪录片/史评频道替换为 NBA/英超官方高光、LOL/CS/VALORANT 赛事高光与最佳操作搜索源; 不局限"集锦"一种形态, 核心标准是不听懂外语也能获得主要观看价值
- **新增低语言成本线**: `food` 美食过程、`scenic` 风光/自然视觉片、`action` 极限运动/特技动作, 并继续扩展 `dance` 舞蹈直拍、`timelapse` 延时摄影、`asmr` 无人声触发、`visualx` 视觉实验、`weather` 天气/自然力量、`machines` 机械工程、`gaming` 游戏高光、`animal` 动物瞬间; 既有音乐/解压/探险/修复/工厂线全部重洗源级语言成本先验, 音乐/过程/动作/风光类明确低语言成本
- **轻字幕**: 视觉驱动线统一 `subs_only`(只用现成字幕, 不为少数旁白做重度转写), 风光线 `never`; 旧 overrides 覆盖层同步修正, 防 UI 配置遮蔽。清晰度不达标按内容筛选跳过而非失败, 抖音专用链也做下载后高度探测; 本地原创稿的观众适配分取中性, 不被外语搬运策略误伤

**采集与质量**

- **feat(观众适配)**: 新 `pipeline/audience.py`——源级 `language_cost`(low/medium/high) 人工先验 + 标题/简介/分类/tags 关键词评估; 集锦/过程/现场/风光/动作加分, 解说/访谈/纪录片/分析降分
- **feat(下载排序)**: `select_score` 改为播放量×.45 + 时长×.25 + 观众适配×.30(均可配); publish-all 复用同套排序, 发布名额也偏向低语言成本内容
- **feat(入库硬过滤)**: `settings.commentary_filter_lines`(支持 `["*"]`) 在轮询入库前按标题拦截访谈/纪录片/分析/复盘/发布会等解说向内容; `commentary_keywords` 可覆盖词表
- **feat(清晰度底线)**: 源级 `min_height` 成为 yt-dlp 格式硬下限, 不达标宁可失败也不悄悄下载低清版; 现有启用源统一补 720p 底线, UI 添加源可配语言成本/清晰度下限

**剪辑**

- **feat(视觉优先剪辑)**: 低语言成本源的 LLM 选段提示明确避开解说/采访/发布会, 优先进球/击杀/操作/过程变化; 无 LLM 兜底从"字幕密度优先"切为"场景/动作密度优先", 不再把长篇英文旁白当看点

**测试**

- 新增观众适配/硬过滤/wildcard 全局过滤/视觉关键词覆盖 10 例, 剪辑视觉优先提示与兜底 2 例, min_height 格式硬下限 1 例, 源 API 语言成本回显 1 例; 全量 365 例通过。真实试拉新源后移除了英超/LOL/VALORANT 过窄 keyword_include, 防官方高光因标题不含 highlight/goal 被误饿死; 同时修正 Food Kingdom/Aden Films 错误频道 handle

## v3.3.2 (2026-12-03) — 烧录坏帧根治: 抖音"不能大于60分钟"拒收之谜 + 快速失败

**事故还原**: 27min 稿件投抖音被客户端拒收, toast 闪 3 秒消失页面归零, 上传器空转 30min。ffprobe/chromium 复查文件时长全正常, 对照实验(37.8min 历史成功件当场受理)锁定文件本体——全包扫描发现**唯一一个坏帧 PTS=44832s(747min)**: v3.3.0 新烧录管线收尾透明垫写死 43200s(12h), concat 末条 duration 不生效需再压无时长 blank 兜底, 兜底帧 pts=末cue+43200 被 overlay framesync 在视频 EOF flush 时吐进输出。抖音按包时间戳扫描算时长→747>60 拒收; 8s 测试片精确复现(烧出 pts=43203s 坏帧)

**修复**

- **fix(烧录)**: 收尾垫精确覆盖到片尾(`total_sec - 末cue + 0.5s` 余量)——不再产生 12h 坏帧; **每一部经 v3.3.0/v3.3.1 烧录的视频都带此坏帧**, 投抖音必被拒(其他平台未验证, 建议全量重投失败件)
- **fix(上传器)**: 注入后 15s 快速失败监听——客户端拒收 toast 命中即抛带原文, 不再空转等 deadline; 关键词表补`不能大于/无法上传/违规/驳回`(实战拒收文案原表匹配不到, 连超时留证都会抓空)
- **test**: 真实烧录回归测试——成片任一包 pts 不得超源时长+余量(修复前 43203s/修复后干净)

**运维**

- 25827 修复(setts bitstream filter 不重编码钳正坏帧时间戳)后抖音发布成功, 全程 2 分钟
- 三个超时残留僵尸浏览器(25h/20h/19h)已清

## v3.3.1 (2026-12-02) — 抖音死循环卡死根治: 超时留证 + 超时连锅端杀进程树

**背景**: 一条 27min/1GB 稿件投抖音, web 端拒收(或风控拦截)后页面永不跳转, 上传器 `while True` 无界循环空点发布按钮 19 分钟不死(CPU 零占用); 30 分钟超时杀 Python 主进程后 chromium 孙子进程无人收尸, 成 25 小时僵尸浏览器

**修复**

- **fix(上传器)**: vendored 抖音上传器 3 处无界循环全装期限+失败留证(补丁已登记 `vendor/sau/PATCHES.md`)——进发布页 `SAU_DY_ENTER_PUBLISH_TIMEOUT_S`(默认600s)/上传进度 `SAU_DY_UPLOAD_PROGRESS_TIMEOUT_S`(默认1800s)/发布跳转 `SAU_DY_PUBLISH_WAIT_TIMEOUT_S`(默认300s); 超时先抓页面可见报错文案(超长/超限/风控类)+整页截图落调试目录再抛错, 不再无声空转; 发布重试每轮先查 URL 是否已到成功页再决定重试(防重复发帖, 同 xhs 教训)
- **fix(超时杀)**: `multipub` 子进程从 `subprocess.run(timeout=)` 改 Popen+`start_new_session`, 超时 `killpg` 整组连锅端——`run(timeout)` 只杀直接子进程, chromium 孙子变孤儿常驻(实测挂 25h), 现在浏览器进程树一个不留; 超时腿输出带"已杀整个进程组"标记与普通失败区分

**测试**

- `test_multipub` 4 处旧 mock(拦 `subprocess.run`)迁移到新 `_run_sau` 接口, `test_new_ports` declare_original 矩阵同步迁移
- 新增 2 例: 起真孙子进程验证 killpg 连锅端不留僵尸 + 超时标记语义存在性

## v3.3.0 (2026-12-02) — 字幕排版引擎重写: 词级重分句 + 禁则排版 + 烧录性能根治

**字幕质量(重写)**

- **feat(分句)**: whisper 词级时间戳重分句——原生 segment 是 30s 窗口机械切片(句子腰斩/多句挤坨), 逐段翻译出来是读不通的碎片; `_resegment_words` 按句重断(碎句顺并防闪屏, 长征句按子句标点二分递归), 翻译单元完整、cue 时长贴阅读习惯; 词级数据缺失自动退回原 segment 粒度, 不让转写失败
- **feat(排版)**: 中文排版禁则引擎——行首禁闭标点/行尾禁开标点, 拉丁词/数字串原子化不断词(防 Deadlock 断成 Deadl+ock), 全角标点前进宽压 0.55em 逼近铅排半角(测量与逐字渲染同一套规则, 居中不错位), 两行断点按宽度均衡+短语边界评分, 超 2 行自动缩字号适配
- **fix(字体)**: ttc 多 face 合集显式挑简体 face(名字含 SC/GB/Hans)——默认下标 0 在多个系统字体里恰恰是港台 face, 标点悬在字腰垂直居中漂浮; 简体 face 标点沉字脚符合大陆排版规范
- **fix(清洗)**: cue 正文清 ASS 残留——上传者用 ASS 压制的源字幕(油管原样吐出)带出的 `{\an8}` 覆写块、`\h` 硬空格、`\N` 硬换行, 不洗会原样烧进画面/喂给翻译
- **fix(烧录性能)**: 单 overlay+concat 时间线——cue PNG 按显示时长写 concat demuxer 清单、间隙透明 blank, 一次 overlay 完事; 旧 split/select 多 overlay 链每条 cue 挂一个 scaler 上下文, 几百 cue 时资源耗尽(rc=187)且每帧穿几百个 filter; 所有 PNG 画布尺寸逐 cue 一致(2 行封顶画布+文本底部对齐), 防同流尺寸混合导致帧错乱/字幕错位
- **feat(续跑)**: `_reuse_or_transcribe` 中断/重启复用已落盘的 video.orig.srt——不再花十几分钟重转整片

**元数据**

- **fix(metagen)**: LLM 简介入库清洗 `_clean_desc`——"看点点一"类编号叠字修成标准"看点一："格式; 提示词补编号格式约束(搬运/原创两套)

## v3.2.2 (2026-12-02) — RSS 时长过滤真正生效 + 官网勘误

**修复**

- **fix(rss)**: RSS 条目时长解析——摘 `itunes:duration`(秒/MM:SS/HH:MM:SS 三种写法)与 `media:content` 的 duration 属性; 此前入库 `duration=0` 导致源级 `min_duration/max_duration` 过滤对 RSS 恒不触发(表单/hint 承诺了却实际空转), 现在带时长的 feed(RSSHub 播客类/媒体类)真正生效, 时长入库同时喂下载质量打分的时长甜区
- **docs(site)**: llms.txt sqlite 迁移版本号 v6→v7 勘误(v7 随 v3.2.0 `view_count` 引入, 当时漏记); 官网 `<title>`/`og:title` 从老定位"搬运流水线"对齐"AI 视频内容操作系统"(v3.0.1 meta 对齐时只改了 description)

## v3.2.1 (2026-12-02) — 变现链审查修复: 视频号原创声明假生效

**修复**

- **fix(settings)**: `extra_platforms.tencent.declare_original` 被 PUT `/api/settings` 白名单吞掉——平台卡「声明原创」下拉切换提示成功, 实际静默丢弃, 视频号原创声明(v2.8 起的创作者分成前提)从未真正可配。补白名单 + `auto/always/never` 非法值 400 校验
- **fix(frontend)**: 设置页 B站活动匹配文案过时——v2.8 已改单向外匹配, UI 还写"双向匹配"

## v3.2.0 (2026-12-02) — 下载质量打分 + ready积压出水口 + 源持久化修复

**新功能**

- **feat(select)**: 下载挑选从"先到先得"升级为质量打分——`view_count` 发现期捕获+轮询再遇单调回填(backlog 库存条目逐轮获得质量信号), 综合分=播放量(log10 压缩, 新片取中性不歧视)×0.6 + 时长适配(4-35分钟甜区, 超长软惩罚)×0.4; 权重 `select_w_popularity/select_w_duration` 可调。发布侧同样复用打分: 每日名额投当前最优稿而非仅最新
- **feat(mix)**: 混线轮转按天旋转起点线——额度大于线数时的奖励槽位不再永远喂固定前几线, 类型多样性在时间维度摊平; 每日自动下载默认 5→10
- **feat(ready-aging)**: ready 积压老化出水口——加工完毕超 `ready_stale_days`(默认12, 0=关闭)未发布自动跳过+清文件, `ready_stale_by_line` 按线收紧(时效线如 sports/esports 建议 6 天); 此前 new 有出水口 ready 没有, 磁盘占用+时效稿放成废稿

**修复**

- **fix(sources)**: UI 加/改/删源持久化改写回 sources.yaml 而非 overrides——列表型数据进覆盖层会形成快照, 永久遮蔽 yaml 后续手工编辑(实测坑过: UI加源后 yaml 新源全部不生效)
- **fix(frontend)**: 自动化面板首屏竞态——`loadAuto` 仅进视图时渲染一次, 首批 stats 未回时 LLM 元数据恒显示关且不自愈; 现随 stats 刷新(含30s周期)重渲

## v3.1.0 (2026-12-02) — SponsorBlock 净片 + 配音逐词对齐 + 全局审查修复

**新功能**

- **feat(sponsorblock)**: `settings.sponsorblock` 净片——接入 yt-dlp 原生 SponsorBlock(众包广告段库, 仅覆盖 YouTube, 其余源自动跳过): `remove` = 下载时 ffmpeg 直接切掉赞助广告/求三连互动/片头/片尾段, 比片头黑段修剪深一层; `mark` = 只写章节不删(无损零额外耗时); 类别可用 `sponsorblock_cats` 自定义, 默认 sponsor/selfpromo/interaction/intro/outro
- **feat(dubbing)**: edge-tts WordBoundary 逐词对齐——合成改走 stream 边出音频边收词级时间戳(100ns 精度, 已在变速后的输出时间轴上), 按 `_fit` 实际压缩比缩放+放置点平移映射到视频时间轴; commentary 模式解说稿字幕从"整段一 cue"升级为标点断句的短语级 cue, 音字逐词同步; 压缩/截断/非 edge 后端自动退回槽位 cue, 截断不误缩放
- **feat(clips)**: 章节进证据包——yt-dlp 默认把 YouTube 作者标注的章节嵌进下载的 mp4, 证据包现在用 ffprobe 读出 `chapters`(start/end/title)并注入剪辑提示词: LLM 选段可按作者标注的语义分段取舍, 比纯场景边界高一层

**修复(全局审查)**

- **fix(downloader)**: `platform=local` 条目无条件拒绝重下——clip 转条目继承母素材 source_url, skip 清理文件+unskip 回 new 后旧守卫放行, yt-dlp 会把母片全片拉下来覆盖剪辑语义并带着错内容进配音/发布链
- **fix(notify)**: 推送失败日志 `url[:60]` 会把 Bark/钉钉/PushPlus 路径里的 token 写进日志——改为只记 host

## v3.0.1 (2026-12-01) — v3 真实使用审查修复: 素材可见性 + 索引补建 + 长视频剪辑性能

**修复**

- **fix(library)**: 素材库/创作工坊被待下载队列淹没——默认只展示本地文件真实存在的可剪辑素材(`require_file=true`), 悬空历史路径不再占用列表; 可取消勾选查看全部元数据资产。新增 `POST /api/assets/refresh` 与「重建索引」按钮, 服务升级启动时也会自动补建历史媒体信息/QA/FTS
- **fix(clips)**: 证据包按视频+字幕文件签名缓存, 查看证据/生成计划/渲染不再重复跑场景与静音检测; 场景检测降分辨率采样, 长视频首测成本显著下降
- **fix(clips)**: 多段渲染改为每段独立 input seek——旧 trim 方案会完整解码整部母片, 1 小时素材剪 1 分钟短片也要扫完整部; 现在只解码选中窗口, 长视频二创进入可用量级

## v3.0.0 (2026-12-01) — 内容操作系统: 素材库 + AI 剪辑工坊 + 采集扩展 + 发布运营闭环

**定位升级**

video-hub 从「多平台搬运流水线」升级为**本地优先的 AI 视频内容操作系统**: 采集层(订阅/RSS/单链接/浏览器插件/本地) → 资产层(媒体信息/QA/全文索引) → 智能层(字幕/场景/静音证据) → 创作层(AI/人工高光剪辑) → 分发层(分平台文案/12平台逐腿投递) → 反馈层(指标回流/选题建议)。

**新功能**

- **feat(assets)**: 内容资产库底座——`media_info`(分辨率/时长/编码/大小)、`qa_report`(可探测/可解码/流完整性)、`subtitle_text` 入库; SQLite FTS5 trigram 全文索引覆盖标题/简介/标签/UP主/字幕, 两字中文查询自动回退 LIKE+字幕扫描。处理完成与本地导入后自动探测建索引; `POST /api/items/{id}/refresh-asset` 可手工重建
- **feat(clips)**: AI 二创剪辑工坊——`pipeline/clips.py` 生成证据包(字幕 cue/场景边界/静音段/口播密度) → LLM 输出受 schema 约束的 `story_plan` 风格选段 → 本地 validator 拒绝/裁掉越界与重叠段 → ffmpeg 确定性 concat+画幅裁剪渲染 → 完整解码 QA。支持人工时间段跳过 AI, 9:16/16:9/1:1/4:3 四种画幅; clips 落 `clips` 表并挂在母素材下, 可预览/转发布条目接回原有字幕/元数据/审核/投递链
- **feat(ingest)**: `POST /api/import-url` 单链接采集——任意 yt-dlp 支持 URL 直接入队并可立即处理; 链接解析失败时退化为 URL 哈希条目, 把真实错误留给下载层
- **feat(rss)**: 新订阅源 `kind: rss`——兼容 RSS/Atom/RSSHub/博客 feed, 支持包含/排除关键词、时长与限量过滤; YouTube/B站/抖音链接归一真实平台 ID, 与频道订阅共用去重键
- **feat(extension)**: `extension/chrome/` 一键采集插件——当前页/右键链接发送到本机 video-hub, 服务地址/内容线/是否立即处理本地保存; 仅放行 `/api/import-url` 合约口, 不放宽其他控制台写接口
- **feat(platform_meta)**: 分平台文案版本——条目详情可按平台覆盖标题/简介/标签/封面/定时, 未填字段回退通用版本; B站 biliup 腿与 sau 各平台腿统一走 `pipeline/pmeta.py` 生效, `cover=auto` 表示该平台推荐封面接管
- **feat(ops)**: 发布运营闭环——`GET /api/calendar` 发布日历/队列; B站巡检统计同步写入 `post_metrics` 历史快照; `GET /api/analytics/overview` 按平台/内容线/标题风格/封面风格聚合对比并输出 Top 稿件; `GET /api/analytics/suggestions` LLM 生成下周选题建议(不可用则规则兜底)

**控制台**

- 新增三视图: **素材库**(单链接采集/全文搜索/QA/剪辑计数/重探测)、**创作工坊**(证据包/剪辑计划/渲染产物/转发布)、**数据运营**(KPI/建议/日历/维度对比/Top 稿件)
- 条目详情新增「分平台文案」面板; 队列卡片仍保持原有审核/封面/投递工作流
- 订阅源表单支持 RSS 类型及关键词/时长过滤; 导航升级为九个视图
- 前端冒烟同步覆盖新视图骨架、RSS 表单提交体、分平台文案 PATCH 体

**数据与兼容**

- sqlite 迁移 v6(只追加): items 增 `media_info/qa_report/platform_meta/subtitle_text`, 新表 `clips/post_metrics/items_fts`; 旧 `items.stats` 自动兼容进运营聚合
- 新模块: `pipeline/assets.py`、`clips.py`、`rss_src.py`、`ingest.py`、`pmeta.py`; 未 vendored 任何 GPL/AGPL 代码
- API 新增: `GET /api/library`、`GET /api/items/{id}`、`POST /api/items/{id}/evidence|clip-plan|clips`、`GET /api/items/{id}/clips`、`GET /api/clips/{id}/file`、`POST /api/clips/{id}/publish-item`、`POST /api/import-url`、运营三件套

**测试**

- 后端+集成+真实 ffmpeg 渲染用例补齐, 全量 290+ 通过; 前端 node 假 DOM 冒烟继续覆盖内联函数/转义/批量/设置键同步

## v2.8.0 (2026-12-01) — 变现链路放宽 + 文件清理一致性修复

**新功能/增强**

- **feat(missions)**: B站活动匹配放宽——关键词命中活动名/描述即候选(原双向命中制要求同时命中稿件语境, 外语片译制标题字面常常不含关键词, "丛林小屋"不含"探险", 大面积错过同主题活动); 语境命中转为排序权重, 语境一致的活动优先。按同义词簇扩充关键词库建议(旅途/荒野/手搓/非遗/流水线…), 注意别用太泛的词("日常"会把解压视频送进搞笑剧场)
- **feat(视频号)**: 声明原创能力——sau 补丁 `SAU_TENCENT_DECLARE_ORIGINAL`, 创作者分成计划以原创声明为前提(此前从未勾过)。multipub 按稿件来源接线: `extra_platforms.tencent.declare_original` = `auto`(默认, 仅本地原创线勾) / `always` / `never`, 平台页视频号卡片可选; 搬运内容勾原创会被平台处罚, 慎用 always。投递日志打 `[SAU_ORIGINAL] ok|failed` 标记

**修复**

- **fix(pipeline)**: 删文件同步清库路径字段——`_delete_files` 8 个调用点只有手动清理端点清 DB, 跳过/撞稿自动清理/发布后自动删全部留下悬空路径: 前端按"有文件"渲染封面编辑区(按钮全对空气操作), `publish()` 的"缺少视频文件"检查也被骗过。现收 db 时一并清零四字段; `_decorate` 对文件已不在的悬空路径按无文件回话, legacy 脏数据自愈
- **fix(test)**: 撞稿预检测试与私有配置解耦——平台启用名单读本机 `overrides.json`(不入库), CI 干净配置里预检前就被拦, 本机侥幸全绿的环境敏感测试

## v2.7.0 (2026-12-01) — 配音三级判定 + 解说稿音字一致 + 短视频语音探测修复

**新功能/增强**

- **feat(dub)**: 配音从"线级一刀切"改为三级判定——`dub.lines` 线级开关 → 新增 `items.dub_policy` 条目级(详情/导入/cli/mcp 全入口可指定: on 强制配音盖过线关 / off 不配音) → `dubbing.suitability` 自动适配性: 片长<10s、有效口播<30字(音乐符不算)、口播覆盖率<4% 的素材自动判"不适合配音"跳过(纯音乐/ASMR/空镜不再被硬配), `dub_policy=on` 点名时阈值让位
- **feat(dub)**: commentary 模式音字一致——字幕步预测将配音时推迟转写稿烧录(`will_commentary_dub` 共享判定), 配音成功改烧**解说稿字幕**: 听到的和读到逐字一致; 配音未成回落补烧转写稿不裸奔; 输入已是 `video_sub`(上轮转写稿已焊死)时跳过解说稿烧录防双重字幕
- **feat(dub)**: 解说稿 prompt 重写——短句为主/情绪起伏(惊叹反问)/开头必须钩子/标点切节奏, 神经 TTS 对 `!?。` 真的变调, 旧"公文式长句"怎么调音色都平; edge 后端新增 `dub.pitch`(±Hz)音调微调, 男声解说升调更有精气神
- **feat(ui)**: 条目详情新增「字幕策略/配音」两个下拉——`sub_policy` 列此前只在导入时可设, 现在未处理稿件都能改; PATCH 与两处 import 端点、cli `--dub`、mcp/插件 `hub_import` 同步接 `dub` 参数
- **feat(ui)**: 总览自动化卡如实呈现——配音开时徽标带模式·后端、按线关闭数、"自动适配"提示; 字幕开时标线定制数; 闲时窗空值改"全天"

**修复**

- **fix(subtitle)**: `speech_check` cpm 恒按 3 分钟探测窗口做分母——**所有短于 3 分钟的视频被系统性误判"无语音"**(16s 片实测 297cpm 密集中文口播稀释成 23), 不转写不烧录且配音连锁跳过; 英文靠字母基数大常侥幸过线, 中文短视频必死。修复按实际音频时长算(5s 下限防极短样本放大), e2e 实战抓获
- **fix(subtitle)**: 重跑已配音条目二次烧录+二次配音毁稿——烧录守卫只看 `video_sub` 漏了 `video_dub`(必已烧录): 字幕叠两层+音轨叠两层, 音画全毁。补守卫+回归+AGENTS "配音必在烧录后"不变量约定
- **fix(llm)**: `gen_json` 支持按调用覆盖 timeout——commentary 解说稿输出长(最多40段), 慢后端上默认 120s 必然超时导致配音静默跳过
- **fix(sau/ks)**: 快手发布腿偶发"未能定位描述编辑区"——根因不是选择器(实测小文件全流程正常): 文件选择后表单渲染是异步的, ~4s 即开始找描述区, 大文件/慢加载下 36s 窗口内表单没出就判死。新增 `_wait_desc_form` 等表单渲染(10min 预算, 命中扫码验证照常等), 焦点定位失败纳入重试循环不再一击致命


## v2.6.0 (2026-12-01) — 控制台重做 + 配音 / 抖音源 / 多渠道通知 / 闲时窗 / 本地原创线

**新功能**

- **feat(本地原创线)**: `platform=local` 的稿件全程按「原创」对待——控制台顶栏「新建稿件」浏览器直传(XHR 进度条)或填本机路径, `POST /api/import/upload` 流式落盘; LLM 以创作者第一人称口吻写元数据(无搬运腔/免责声明, 创作者填的标题简介标签原样保留); 发布不做撞稿预检(同名自查保留); `dub.enabled_for` 对 local 缺省 false 不盖原声; `new` 积压自动清理豁免; 独立 `import:<id>` 任务族 + `POST /api/items/{id}/process` 端点不占订阅源下载队; 队列新增「订阅搬运/本地原创」来源筛选(`/api/items?origin=`)与统计 `local_counts`

- **feat(pipeline/dubbing)**: TTS 中文配音(可选, 默认关)。`subtitle` 模式逐条读译出的 `video.zh.srt`, 落在原字幕时间点, 超出间隙按比例压缩(上限 `max_speed`); `commentary` 模式由 LLM 读字幕写解说稿再配音, 原声压到 `bg_volume` 垫底。后端可插拔 `edge`(默认, 免费)/`minimax`/`doubao`/`kokoro`。烧录之后只换音轨(`-c:v copy`)出 `video_dub.mp4`; 任一环节失败跳过, 不阻塞流水线; `dub.lines` 可按内容线开关
- **feat(sources/douyin)**: 订阅源新增 `kind: douyin`。单条视频/图集链接走 `vendor/douyindl` 的 F2 → DLPanda → HelloTik → PeanutDL 解析链, 免 cookie; 用户主页订阅需 `pip install f2` + `settings.douyin_cookie`(或环境变量 `DOUYIN_COOKIE`)。产物与 yt-dlp 线同布局, 后续流程完全复用
- **feat(pipeline/notify)**: 多渠道推送 `settings.notify` — Bark / ntfy / Telegram / 钉钉 / 息知 / PushPlus / 邮件, 配哪个推哪个, 与桌面通知并行。新端点 `POST /api/notify/test` 发测试通知
- **feat(scheduler)**: 闲时下载窗口 `settings.idle_window: "HH:MM-HH:MM"`(可跨零点) — 自动下载只在窗内跑; 手动下载/发布/轮询不受限
- **feat(subtitle)**: whisper 资源策略 `subtitles.whisper_profile: eco|balanced|performance` — 控制转写线程数与进程优先级; 换档不用重启

**控制台重做**

- **feat(web)**: 前端从零重写, 去掉 tailwind 运行时编译器与 daisyUI, 改为手写设计系统(CSS 变量, 明暗主题, 零前端依赖)。hash 路由六个视图: 总览 / 内容队列 / 订阅源 / 平台 / 任务 / 设置
- 总览页: 五态计数、今日配额、登录态、自动化开关、进行中任务, 常用与维护操作一键触发
- 队列页: 卡片勾选批量(重试/恢复/跳过, 按 ids), 保留按筛选作用于全部命中条目的批量
- 条目详情: 定时改为日期时间选择器; 可查看历次投递记录(`/api/items/{id}/attempts`); 左右键切换条目; 已清理文件的封面显示占位而不是裂图
- 订阅源页: 启停/增删/轮询健康合并为一张表, 支持添加抖音源、分区与字幕策略
- 设置页: 分组导航, 推送渠道为结构化表单; 补齐此前只能改配置文件的键(`line_icons`、`dub.*` 等)
- **test**: 新增「设置页键 ↔ 后端 `SETTINGS_SCHEMA`」双向核对, 约定的三处同步不再靠人眼

**修复**

- **fix(settings)**: 浮点设置一律被卡在 0~1, `cover_settle_s`(默认 3)在设置页一保存就报 400。语速/压缩比/等待秒数类的键改按名放行
- **fix(sources)**: `POST /api/sources` 的 `kind` 白名单补 `douyin`, 并校验其 url 域名
- **fix(docker)**: 镜像补 `vendor/douyindl`; compose 透传 `DOUYIN_COOKIE` 与配音后端密钥环境变量
- **docs**: CHANGELOG 各版本标题里的年月与 git tag 实际日期不符, 按 tag 日期更正; README / 官网 / llms.txt / SKILL 的平台数统一为 12(B站 + 11 个 sau 平台)

## v2.5.9 (2026-11-30) — 去水印总开关(默认关)

- **feat(settings)**: 新增 `watermark_enabled` 总开关(设置页「去水印总开关」, **默认关**)——关掉时源上配了 `watermark:` 也跳过、原视频一字节不动; 开=按源配置执行。两层门控: 全局开关 × 源级配置
- **fix(watermark/detect)**: auto 检测补「小而紧簇」路径——细文字标边缘少达不到密度富集阈值, 但抱团成簇(bbox 密度≥10% 且不铺满检测区)同样可判; 实测右下 JUNGLE SURVIVAL 细字标检出

## v2.5.8 (2026-11-30) — 源级水印抹除(delogo)

- **feat(pipeline/watermark)**: 新模块——按源配置 `watermark` 抹原视频水印: 显式矩形列表(四角预设/比例/绝对坐标, 多段串一条 delogo 链) 或 `watermark: auto` 四角自动检测。处理时机: 剪片头黑段后、抽封面帧前, 封面拿到的是干净画面
- **auto 检测**: 抽 10 帧→边缘跨帧持久性(半透明水印边缘不动)+角区密度富集(>3×全帧)+**像素值时间方差**(半透明叠层下场景在动 std>0, 静止画面边缘也"持久"但像素值冻死 std≈0 判场景不误报)。三关全过才动手, 宁缺毋滥
- **代价明示**: delogo 必然重编码(H.264/crf20/veryfast)且抹除区留插值糊痕——仅在有水印的源上按源开启, `s_survival`/`s_junglebuild` 已启用 auto
- **实测**: #14418(s_survival) 真实样本检出左上 BushcraftAdventure pill; 静态短片段不误报

## v2.5.7 (2026-11-30) — 封面核验收紧(实战迭代)

- **fix(快手/核验)**: 首跑实战报 unknown(缩略图 src 非直链取不到)——改 **img 元素截图算亮度**(所见即所得), 远程拉图兜底
- **fix(快手/核验)**: 列表顶行文本含描述前缀才算关联到本稿(审核中/排序延迟会读错行), 未关联亮度正常也只报 unknown 不给假确认; suspect 时等 15s 刷新复测才定论(处理中缩略图不误判)
- **实测**: v2.5.6 发布后补发的 #10 快手稿封面成功落账(落账等待生效)

## v2.5.6 (2026-11-30) — 发布后封面结果级核验(不信 toast)

- **feat(快手/核验)**: 「封面应用成功」toast 实测会撒谎(确认后稿件仍挂首帧黑图)。发布成功后页面已跳作品管理列表, 新增 `_verify_live_cover`: 取最新稿缩略图带会话下载, 与预期封面文件比亮度——列表图接近纯黑(≈首帧)而预期封面亮时判 `suspect`, 打 `[SAU_COVER_LIVE] ok|suspect|unknown` 标记
- **feat(记账)**: multipub 解析标记写入 `extra_pub.<pid>.cover_live`; suspect **不判腿失败**(稿已发出, 判失败会重发=重复发帖), 记 `cover_msg` 提示人工核对
- **共享件**: `file_luminance`/`remote_luminance` 入 cover_guard, douyin/tencent/xhs 接核验协议时直接复用(其发布落点非作品列表, 待对照真实页面再接)

## v2.5.5 (2026-11-30) — 封面落账等待

- **feat(cover)**: 封面确认→点发布之间加 `SAU_COVER_SETTLE_S`(默认3s)落账等待, 四平台统一; 弹窗关只代表 UI 受理, 后端处理封面图还要时间, 太快发可能发出无封面稿。新设置 `cover_settle_s` 三处同步

## v2.5.4 (2026-11-30) — 快手风控弹窗防御(无标题稿事故)

- **fix(快手/扫码验证)**: 风控「扫码验证」弹窗挡住发布页时, 上传停在 0% 空转超时、desc/话题键盘输入全落空——稿子以"无标题"发出。新增 `_wait_verify_modal_gone`: 检测到弹窗即等用户扫码(上限15min), 填描述循环和上传等待循环两处检查
- **fix(快手/描述校验)**: 填描述改最多3次重试, 打完回读 `document.activeElement.innerText` 校验非空, 仍空抛错中止发布——不再把空标题稿发出去
- **实测**: 4K AV1 原画质直传 53s 完成(编码非元凶, 纯弹窗遮挡)

## v2.5.3 (2026-11-30) — 默认版权改自制

- **配置**: `default_copyright` 代码兜底 2(转载)→1(自制)——稿件均经过自有字幕/元数据加工, 按自制投递(用户定夺); settings 里显式配置不受影响

## v2.5.2 (2026-11-30) — 封面钩子字回显

- **fix(封面/回显)**: 压上图的钩子字从没入库, 抽屉重开主/副标题输入框总是空的。新列 `cover_text`(迁移 v3)在压字成功时记 `{main,sub}`——下载/本地导入/抽屉改字/发布前自愈四条路径都记账; 压字失败不记(防回显没压上去的字); 去字/上传清空。`_decorate` 解 JSON 下发, 封面面板输入框带 value 回显, 「压字/AI写」后保持新值
- **数据回填**: 从 server.log 恢复 3 条已有钩字记录(#10/#10214/#10261)
- **测试**: +4 例(记账/存清/压败不记/API持久化), 前端冒烟补回显断言 → 192/192

## v2.5.1 (2026-11-30) — 前端缓存根治

- **fix(web)**: 旧 app.js 赖在浏览器启发式缓存里——页面是新的、脚本是旧的, 发版了用户端也不更新。index 现给 `/static/app.js|style.css` 引用拼文件 mtime 版本号(文件一改 URL 即变), `/static/*` 响应统一 `Cache-Control: no-cache`(每次带 ETag 校验, 未变回 304)。硬刷一次后不再复发

## v2.5.0 (2026-11-30) — 健壮性/安全/可操作性一轮补齐

- **fix(下载/熔断)**: 一次断网曾把 391 条待下载全判成 failed(失败不占日额度, 批量任务一路扫完整队)。现在网络类错误(`errfmt.is_transient`: DNS/超时/连接重置/5xx)不改状态留队待重试, 连续 3 条即熔断本轮; 单条累计 3 次才判 failed(新列 `retries`)。登录墙/下架/4xx 仍立即判失败
- **fix(投递/逐腿落盘)**: `multipub.publish_all(on_result=)` 每条平台腿出结果立即写 `extra_pub`, B站腿成功立即落 `bvid`——原先全部投完才写一次, 进程死在中途会丢已成功平台的账, 重试重复发稿。新表 `pub_attempts` 记每次尝试(`GET /api/items/{id}/attempts`)
- **security(来源守卫)**: 新增 HTTP 中间件——非本机 `Host` 一律 403(防 DNS 重绑定); 写请求 `Origin` 不同源或 `Sec-Fetch-Site: cross-site` 一律 403(防任意网页向 127.0.0.1 发 POST 触发 publish-all / skip 删文件)。CLI/MCP/dsh 插件不带 Origin 不受影响; `VIDEOHUB_ALLOW_REMOTE=1` 只放开 Host, Origin 校验保留
- **feat(批量)**: `POST /api/items/bulk` — `retry`/`unskip` 可按 `filter{line,q}` 作用于全部命中条目, `skip`(删文件)只接受显式 `ids`; 管理台失败/已跳过页出「全部重试/全部恢复」
- **feat(搜索)**: `/api/items?q=` 全库搜标题/原标题/UP主/BV号并回 `total`(原先只在已加载的 100 条里前端过滤)
- **feat(封面面板)**: `POST /api/items/{id}/cover?mode=text|llm|plain|frame|upload` + 抽屉封面区(竖版预览/改钩子字/AI重写/换一帧/去字/上传自定义图); 恒从无字底图重压不叠字; 封面 URL 带 `?v=updated_at` 防缓存
- **feat(本地导入封面)**: `import` 支持自带封面——`cover=` 显式指定(API/CLI `--cover`/MCP/dsh 插件/导入弹窗), 否则自动用视频同目录同名图片(`abc.mp4`↔`abc.jpg/png/webp`), 原样使用不压字; 显式封面有问题则整条回滚不留半截条目
- **feat(内容线封面策略)**: `settings.cover_line_policy = {线: auto|plain|manual}` — `plain` 取图不压字; `manual` 不自动抽帧, 无封面留空等人工上传, 发布前拦下(不再悄悄抽一帧顶上)
- **feat(数据回流)**: B站每日巡检顺带存播放/点赞/收藏/评论到新列 `stats`, 卡片与抽屉展示(快手/视频号/抖音无稳定接口, 未做)
- **fix(db)**: 版本化迁移(`PRAGMA user_version` + `MIGRATIONS`); 每日备份改 sqlite 在线 backup API(原先直接拷正在写的文件)
- **fix(任务)**: 在跑任务清单落盘 `data/jobs_running.json`, 重启后把被中断的任务记进任务历史(`interrupted`)并通知
- **fix(前端)**: `esc()` 补 `'`/`>` 转义并补齐漏转义字段; 轮询内容不变不重写 DOM; 搜索防抖+乱序响应丢弃
- **ci**: JS 检查改查 `web/static/app.js`(原正则还在抠 index.html 内联脚本, 拆分后恒败); 测试依赖补全 fastapi/pillow/yt-dlp + ffmpeg/CJK 字体; 新增前端冒烟(node vm + 假 DOM)
- **插件**: dsh-video-hub 0.3.7(`hub_import` 增 `cover` 参数)
- **测试**: +42 例 → 188/188; vendor/sau 测试环境补 pytest(其自带用例 124 过, 6 例既有失败与本次改动无关)

## v2.4.0 (2026-11) — 封面重做: 竖版不裁主体 + 默认钩子字 + 多平台封面守卫

- **fix(封面/竖版)**: 3:4 竖版由"中心裁"改为"整图等宽居中 + 自身模糊压暗作背景"——中心裁只留横图中间 42%, 主体偏置的封面(人脸在左/物体在右)被切得只剩边; 新增回归用例
- **fix(封面/压字)**: 新增 `downloader.build_covers` 总装(替代 `_ai_cover`/`_apply_hook_text`): 先从无字底图出竖版, 再横竖**分别**压字(横版底部渐变条, 竖版顶部留白带且字号放大)——原先先压字再裁竖版, 超过 4~5 字的主标题在竖版被截断; 无字底图另存 `cover_src.jpg`
- **feat(封面)**: `cover_hook_text` 默认 关→开(热门封面基本都带大号中文钩子字, 源站英文封面不压字没有点击钩子); 要源封面原样设 `false`
- **feat(sau/封面守卫)**: 新增 `vendor/sau/utils/cover_guard.py`, 快手/视频号/抖音/小红书 `set_thumbnail` 统一接入——失败收弹窗重试共 3 次, 输出 `[SAU_COVER]` 机读标记, `extra_pub.<pid>.cover` 记账(管理台徽标变黄 🖼); 新设置 `cover_strict`(默认开): 仍失败则发布前中止该腿(未发出可重投), 不再静默带平台首帧发出
- **fix(sau/快手)**: 封面受理选择器 `'text=裁剪比例, text=清空上传'` 被 text 引擎当整串字面量, 永不命中(每次白等 29s 且受理校验形同虚设)——改 `get_by_text("清空上传")` 可见为受理信号, 等不到判失败; 留证截图原先截到 14px 小图标, 改整页
- **fix(sau/抖音)**: 封面弹窗被 Esc 兜底关掉=放弃修改, 原先记成功(假成功), 改判失败重试; 弹窗打不开不再"跳过继续发布"
- **fix(sau/小红书)**: 封面步骤异常不再吞掉继续发布(历史日志 6/6 次封面都没设上却照发), 交守卫重试/中止
- **测试**: 净增 17 例(竖版/分版压字/build_covers 9 例替换旧 `_ai_cover`/`_apply_hook_text` 4 例, 封面守卫 5 例, multipub 封面记账 7 例) → 146/146

## v2.3.1 (2026-11) — 全局审查修复

- **security**: `/media` 静态挂载从整个 `data/` 收敛到 `data/downloads/`——原挂载把 `cookies.json`(B站会话)/`pipeline.db`/playwright storage state 暴露在本地 HTTP
- **fix(uploader)**: `dry_run` 覆盖 sau-only 分支(原 `--dry` 对多平台稿件会真实投递+删文件); 条目级拦截(标题查重/日限额/撞稿预检)移到 sau-only 分支之前(原 sau-only 绕过全部拦截); 勾选平台全未启用且无成功腿时拒绝标 published(原会误标+删文件); biliup 读循环改 select 轮询——静默挂死时 3600s 上限真正生效
- **fix(web)**: run_job 同族冲突改显式 409(原静默折叠丢请求——单条 publish/download 撞上批量任务被吞); `download_one`/`delete_files` 补 `_item_busy` 守卫(防并发下载/在途发布时删文件); `put_settings` 列表元素归一化(非字符串元素会让 poll 崩); `cli.py` 补顶层 `Path` import(doctor 必 NameError); 前端 `orphans` 键名对齐 API
- **fix(平台注册表)**: zhihu/dayu 移出——其 sau 命令必填参数(`--originality`/`--category`/`--source`)未注入, 注册即 rc=2 必败; `--declaration` 限定 douyin(其他平台传参即败); 平台数 13→11
- **fix(统计)**: `platform_pub_counts` 跳过 `ok=None` "未勾选"哨兵(原计为 B站失败, 统计失真); `mark_published` 清空 `fail_reason`
- **fix(封面)**: `_frame_luminance` 解码失败返回 -1(不可评估≠黑帧, PIL 缺失宿主不再误杀全部源封面); 发布前封面自愈补 <480px 宽度检查
- **fix(precheck)**: 探测词去重(单词不搜两遍)
- **配置**: `min_free_gb` 10→15(4K 源瞬态磁盘余量)

## v2.3.0 (2026-11) — 烧录崩溃修复 + AI封面兜底 + 小红书补丁

- **fix(字幕)**: `burn_subtitle` 重写为单 image2 序列输入 + split/select/eof_action=repeat 单遍烧录——原"每 cue 一个 -i 输入"在 ~280+ 输入时触发 ffmpeg `pthread_create EAGAIN`(rc=221)，长解说片烧录静默失败发出无中字稿件(#3664 56min/#3881 44min)；烧录全链路静默路径补日志
- **AI 封面**：封面优先级=源站缩略图→AI封面(抽亮帧+LLM封面文案+底部渐变条压字，热门封面风格)→裸帧；LLM 纯文本模型无法生图，此方案等价复刻搬运号爆款封面套路。B站腿发布前封面自愈同步走 `_ai_cover`
- **fix(sau/小红书)**: 4 处 `while True` 无界循环加截止(上传 1800s/发布 300s，env 可调)超时截图后抛错；发布重试抽 `_click_publish_until_success` 每轮先查 URL 防重复发帖；PATCHES.md 已登记
- **UI**：平台卡封面选项文案「自抽」→「本地」(语义对齐源缩略图/AI兜底)
- **封面质量门**: 源缩略图除亮度<20 外再加低分辨率(<480px 宽)拦截, 弃用走 AI 兜底
- **feat(封面)**: `settings.cover_hook_text`(默认关)—开启后给源封面也压中文钩子字(爆款封面风格, LLM 写文案); AI 封面本就有字不受影响
- **fix(sau/抖音)**: `set_thumbnail` 封面弹窗关闭后落盘 `dy_debug/cover_set_*.png` 留证截图(对齐快手惯例), PATCHES.md 已登记
- **测试**：+14 例（AI封面×8、钩子字/质量门×3、小红书发布重试×3）→ 129/129；vendor xhs 测试 13/13，顺带修复既有 fill_meta 超时断言漂移
- **插件**：dsh-video-hub 0.3.3(烧录+封面) / 0.3.4(小红书补丁)

## v2.2.2 (2026-11-30) — 文档勘误

- AGENTS.md/README 计数勘误: hub_* 23 工具、测试 129 例、前端文件描述修正。与 v2.2.1 无代码差异

## v2.2.1 (2026-11-27) — 控制台对账修复 + 默认调参

- **fix**: doVerifyCode api() 参数序写反致验证码按钮失效；publish() 对 published 条目读表单崩溃(补投按钮失效)；PUT settings 白名单吞掉 extra_platforms 的 cover/offset_min/headed/declaration → 平台页封面下拉假生效，白名单扩全+非法值 400
- **平台卡**：⚙ 参数区(cover/offset_min/headed 可视化) + 🖥 带登录态拉起创作中心
- **调参**：daily_upload_limit 默认 5→3(条目级=每平台限额, 养号安全带)；本地四平台 offset_min 错峰
- **UI**：管理台主色 B站粉→中性黑(对齐工程风)；官网补封面策略
- **tests**：extra_platforms 持久化回归+3 → 118/118

## v2.2.0 (2026-11-27) — 全平台化加固

- **撞稿预检多平台化**：precheck 后端注册表（B站搜索 + YouTube ytsearch 免登录），按条目目标平台逐平台搜、hit 带 platform 标记；抖音/快手/小红书/视频号无公开搜索→本地防线兜底（source_id 唯一键+内容指纹+标题撞库）
- **条目级拦截**：标题撞库/每日限额/撞稿预检从 B站腿专属升级为全平台生效（sau-only 稿件不再绕闸）；已有成功腿的补投不重检
- **封面策略**：`extra_platforms.<pid>.cover="auto"` 用平台自带推荐封面（抖音推荐帧/快手自动封面等），平台页卡片下拉即切；默认 file 兼容
- **B站假设清理**：LLM 人设/schema 全平台化、设置文案修正、版权徽标仅 bvid 显示、login-ks/sph 兼容别名保留
- **测试**：+7 例（平台预检×5、封面策略×2）→ 117/117

## v2.1.3 (2026-11-27) — 整体审计过审版

前后端四层审计全绿：API 调用面/路由对账零悬空、10 端点实况全 200、服务日志零错误、JS 语法+内联 handler 全对上。无代码变更，标记当前完整一致状态。

## v2.1.1 → v2.1.2 (2026-11) — 前端拆分回归修复

- **fix**: index.html 拆分残留 `<style>`/`<script>` 孤儿开标签吞掉后续 HTML → 页面空白/JS 不执行，已删
- **tests**: 页面外壳完整性 + 静态资源可达性回归断言(110例)
- **docs**: SKILL.md 工具表补平台登录/直达/验证码行

## v2.1.1 (2026-11-27) — Agent 工具补齐 + 前端拆分

- **hub_* 工具 20→23**：新增 `hub_platform_login`(拉起 sau 扫码登录) / `hub_platform_open`(登录态直达创作中心) / `hub_verify_code`(投喂验证码)——三个端点此前只通裸 API/前端，mcp+dsh 双端同步，dsh 插件发 0.3.0
- **前端拆分**：index.html(标记)/app.js/style.css 三件套——单文件技术债清偿
- **文档**：全站工具计数同步、官网 docker 部署行+错误归类、目录表对齐、AGENTS 技术债→设计约束

## v2.1.0 (2026-11-27) — 工程化补强

- **Docker 化**：Dockerfile(ffmpeg+CJK字体+双venv+sau chromium) / docker-compose.yml / .dockerignore；数据全卷挂载、端口绑回环、`cli.py serve --host`
- **集成测试层**：`test_integration.py` FastAPI TestClient 端点冒烟 + 状态机流转/保护分支 + extra_pub 逐腿记账（此前零 API 级测试）；`test_errfmt.py` 6 例 → 108/108
- **错误归类**：新增 `pipeline/errfmt.py`，子进程/第三方报错按模式归类（登录失效/风控/超时/磁盘/限流/审核），UI 不再吃原始 stderr；接入 multipub/uploader/downloader 三处
- **文档**：AGENTS.md 技术债清单、README Docker 部署小节

## v2.0.0 (2026-11-27) — 终版

完整功能集封板：订阅源→下载→字幕翻译烧录→LLM 中文元数据→审核→14 平台逐路投递，本地私有、五层防重、逐平台记账、agent 四通道接管。

终版能力全景：
- **平台中枢独立页**：14 平台登录态/投递启用/发稿统计/创作中心直达/扫码登录一页收齐
- **多平台独立投递**：extra_pub 逐平台记账、失败不阻断、补投跳过成功平台、全成才删文件
- **下载处理链**：片头黑段修剪/智能封面/3:4 竖封/字幕翻译烧录/LLM 元数据
- **防重体系**：DB 唯一键 + 本地导入内容指纹 + yt-dlp archive + published 免入 + 撞稿预检 + 同名拦截
- **调度**：墙钟到点制(睡眠唤醒补轮) + 工作日限定 + 内容线混排 + 分平台错峰
- **风控应对**：验证码 Web 通道 / 按平台有头模式 / 自主声明配置 / 登录态直达
- **开源卫生**：私有配置全 gitignored、公共仓库零私有线名

## v1.8.11 (2026-11-27)
### Fixed
- **隐私清污**：公共仓库中泄入的真实私有内容线名(music/relax/adventure)清除——metagen `LINE_STYLE` 内置键删空(走 DEFAULT_LINE_STYLE)、`.b-line-*` 死CSS删除、example/README/测试示例线名全量中性化(vlog/food/tech)

## v1.8.10 (2026-11-27)
### Docs
- README 全面对齐：平台中枢页、分平台进阶配置(account/offset_min/headed/declaration)、验证码Web通道、封面与片头处理、墙钟到点调度、download_mix_lines、本地导入内容指纹判重、流程图投递模型修正
- CHANGELOG 补 v1.8.5~v1.8.9 五版条目；AGENTS.md 模块清单修正

## v1.8.9 (2026-11-27)
### Fixed
- **本地导入重复导入→重复发布**：`source_id` 从 路径|大小|mtime 改为内容指纹（大小+头中尾各2MB采样哈希）——同视频换路径/改名/mtime变动/多副本原全部穿透去重，现按内容判重（已入库旧条目同文件最后一次穿透，之后永久判重）
- **创作中心地址全量勘误**：B站 home `york/home`(404)→`platform/home`、manage→`platform/upload-manager/video`；快手 manage→sau 常量 `article/manage/video?status=2&from=publish`；小红书 manage→`new/note-manager`、publish 补全真实投稿参数
- 创作中心直达不再拉起独立 Chromium（割裂感），全部改为 `target=_blank` 当前浏览器新标签

### Added
- **平台中枢升级独立管理页**（v1.8.8 面板演进）：弹窗废除改整页视图——全平台登录态/投递启用开关(直写 extra_platforms)/发稿成败数/创作中心·作品管理·发布页直达 + 扫码登录(B站QR / sau 平台 `login_cmd` 拉起) 一页收齐
- `POST /api/platforms/{pid}/login`（pid 校验防 glob 注入）与 `POST /api/platforms/{pid}/open`（sau storage_state 拉起带登录态浏览器；B站 biliup→playwright 转换；关窗回写 cookie 续命）
- 导航栏删除单独「🔐 B站登录」按钮，全平台登录收口平台页

## v1.8.8 (2026-11-27)
### Added
- **平台中枢面板**：全部 14 个可投平台的启用态/登录态/发稿成败数/创作中心·作品管理·发布页直达一屏收齐（`PLATFORM_META` + `db.platform_pub_counts` + `/api/platforms` 富字段）

### Fixed
- **`/api/platforms` 端点撞名**：新中枢端点与老端点同路径返回数组形状，抽屉投递勾选框/设置面板/顶栏角标全部渲染失败——合并为字典形状+富字段，全消费方复活（补 dict 形状回归测试）
- `platform_pub_counts` 双计：同时持 bvid+extra_pub.bilibili 的条目 B站重复计数
- 抽屉 B站未勾选时 B站选项框自动灰掉禁点；平台勾选带图标+未登录警示；设置面板平台开关加登录态圆点
- `vendor/sau/logs/` 证据截图纳入 gitignore

## v1.8.7 (2026-11-27)
### Fixed
- **抖音 4:3 横封面漏传**：竖版存在时横版槽被 `elif` 跳过→4:3 回落黑首帧，改横竖双槽各自上传
- **抖音误标"内容由AI生成"**：上游补丁硬编码默认声明，所有稿件被强制标 AI——改为仅显式 `--declaration` 传入才设置；`extra_platforms.<p>.declaration` 配置透传
- **小红书封面假成功**：固定 sleep 后点确定+吞弹窗异常——改等预览渲染+确定键解禁+弹窗真关闭才算成
- **快手封面受理检测修正**：受理信号改真实 DOM 特征（裁剪面板出现），消假阴性；确认键解禁检查；弹窗内+封面预览双证据截图落 `data/debug` 不再随清理删除

### Added
- `extra_platforms.<p>.headed=true` sau 平台有头模式——风控验证码可人工过
- **验证码 Web 通道**：`POST /api/verify-code` + 顶栏📱按钮——抖音短信验证码喂给等待中的投递进程
- `extra_platforms.<p>.offset_min` 分平台错峰——预约发布时间相对 B站后移 N 分钟，防同稿多平台同刻发布被风控画像

## v1.8.5 ~ v1.8.6 (2026-11)
### Added
- `trim_black_intro` 片头纯黑段自动修剪（blackdetect 0.4s~8s 才动防误伤，重编码精确剪除；下载/本地导入双入口，封面也从修剪后视频出帧）
- `download_mix_lines` 每日下载跨内容线轮转均摊（每线轮流一条，耗尽让位），防单线吃满配额

### Fixed
- **调度器墙钟到点制**：`time.sleep` 间隔制被 macOS 睡眠冻结、唤醒后推迟整间隔——改分小段比对 wall-clock deadline，错过的轮次立即补跑（配合 v1.8.4 启动补轮，重启/睡眠两类丢轮全覆盖）
- 快手封面上传竞态：`set_input_files` 后固定 sleep(1) 即确认，大图还在传→封面静默丢弃回落黑首帧——改等上传预览出现+上传中指示消失才点确认，封面区截图存证

## v1.8.4 (2026-11-27)
### Fixed
- **调度器重启丢当轮**：启动后等满一个间隔才首轮轮询——现在启动 2 分钟先补一轮，之后正常间隔（修复反复重启导致当日自动下载不执行的问题）

## v1.8.3 (2026-11-27)
### Fixed
- `_smart_cover` 命中帧的日志漏记亮度分（纯显示修正，选帧逻辑本就正确）

## v1.8.2 (2026-11-27)
### Fixed
- **黑屏开场视频封面黑**：`_smart_cover` 智能抽帧——多候选时间点抽样+灰度亮度评分跳过黑帧(全黑兜底最亮帧)，全分辨率输出
  - 本地导入：替代死抽首帧
  - 下载：源缩略图过暗(<20)或缺失时自动重抽
  - publish 发布前：存量 ready 条目暗封面/缺失自动补救(横版+3:4竖版都重生成)

## v1.8.1 (2026-11-27)
### Fixed
- `extra_platforms` 示例全部默认关闭——全新安装只投 B站（原默认开快手/视频号会致未登录必失败、且造成"仅三平台"错觉）；启用路径：login-extra 扫码→enabled
- README/仓库描述标语改为全平台定位：B站内置 + sau 13 平台可选，不再框死三平台
- `dsh-index.json` 工具计数修正 19→20（hub_import 漏更）；dsh-video-hub 0.2.1

## v1.8.0 (2026-11-27)
### Added
- **Web 端 B站扫码登录**：顶栏「🔐 B站登录」弹二维码，B站APP 扫码确认即完成——复刻 BiliTV 登录流程，产出的 cookies.json 含完整 token_info，与 biliup login 格式完全兼容。**不依赖 biliup 二进制/终端**，Windows/服务器等无终端环境可登录
- `settings.line_icons` 配置项：内容线图标/显示名/徽标配色全部配置驱动 `{slug: ["emoji","名称","badge样式(可选)"]}`，`/api/stats` 下发；未配置线名 🏷+哈希配色兜底
- `cli.py doctor` 新增二进制体检：biliup/ffmpeg/ffprobe/sau venv python 解析结果逐项报告

### Fixed
- **Windows 兼容性全局修复**：`cli renew` 绕过 `_bin()` 兜底（未配置时 `Path(None)` 崩）；子进程输出统一 utf-8+errors（防中文 Windows GBK 解码炸）；`/media` URL `.as_posix()`（反斜杠致预览 404）；全部文件读写显式 utf-8；`abs_path` 支持 `~/`；`_bin` 补 `biliup.exe`+PATH 查找链
- **本地文件预览**：`download_dir` 指到 `data/` 外时预览 URL 为空——新增 `/api/items/{id}/file` 条目作用域文件端点（FileResponse 支持 Range 拖动），data/ 外路径自动回退
- **开源版隐私净化**：example sources 整段注释化（无真实频道 URL/搜索词）、missions.match/字幕注释关键词中性化、metagen 内置 LINE_STYLE 通用化（个人风格走私有 `llm.line_styles`）、前端不再内置线名预设（幽灵选项清除）、官网演示文案去真实稿件号/品类词
- 示例源 `enabled: true`→注释模板：全新安装不再自动抓示例内容
- 官网 0-1 重做：浅色工程文档风，内容按真实功能重写

### Changed
- README：B站登录首选 Web 扫码；Windows 完整运行指引（exe/PATH/ffmpeg/任务计划程序）
- `requirements.txt` 补 `qrcode>=8.0`

## v1.7.4 (2026-11-27)
### Fixed
- `submit_api`/`tencent_content_label` 补进 SETTINGS_SCHEMA——之前设置面板 PUT 会静默丢弃这两个键
- 设置面板新增「📤 投稿」分组展示两键（B站接口 app|web 下拉 + 视频号标注文案）

## v1.7.3 (2026-11-27)
### Added
- **双封面体系**：每条稿件生成 16:9 横版（`video.jpg`，B站用）+ 中心裁剪 3:4 竖版（`cover_portrait.jpg`，ffmpeg 双向 min() 恒出 3:4）；新列 `cover_portrait_path` 自动迁移
- tencent/douyin 双封面位全喂（`--thumbnail-landscape`+`--thumbnail-portrait`）；kuaishou/xiaohongshu 竖版信息流优先喂 3:4

### Fixed
- vendored tencent uploader 封面对话框：`count>0` 即时检查→`wait_for(visible,8s)`（Vue 挂载慢会漏），上传后等待 5s→15s——之前「编辑封面」超时被静默跳过，稿件裸发无封面

## v1.7.2 (2026-11-27)
### Fixed
- **视频号不再自动勾「含AI生成内容」标注**：vendored sau 上游硬编码该标注（其内容是AI生成）；`apply_original_statement` 补丁支持 `SAU_TENCENT_CONTENT_LABEL` 环境变量，`none/off/skip` 整段跳过；multipub 由新设置项 `tencent_content_label`（默认 `none`）注入——已发出去的两条在视频号助手后台可手动改标
- 已标记标注的稿件不受影响（标注是发布时动作，不可追溯改）

## v1.7.1 (2026-11-27)
### Changed
- **B站投稿默认走 `app` 接口**：B站已废弃客户端(web)提交接口，biliup 每次都先吃 WARN 再降级；新增 `submit_api` 设置项（默认 `app`，可改回 `web`）——实测 `app` 接口直接成功
- 前端错误 toast 解析 FastAPI `detail` 字段，不再显示裸 JSON

## v1.7.0 (2026-11-26)
### Added
- **本地文件导入发布**：`downloader.import_local_file()` 把本机视频复制进 `download_dir/<id>/`（`video.<ext>` 归一化，可选封面同步导入 `.webp→.jpg`），`(platform=local, source_id=sha256)` 去重防重复导入；不占每日下载额度
- `POST /api/import`：异步入库（`process=true` 直接进字幕+元数据流水线→ready 返回 job_id；`false` 只入库停 `new`）
- `cli.py import <path>`：本地导入命令，`--line/--title/--no-process` 参数
- 管理台顶栏「📁 导入本地」对话框（路径/内容线/原标题/是否立即处理）
- `hub_import` 第 20 个 agent 工具（MCP + DSH 插件同步）
- `cli.py release-plugin`：DSH 插件发版命令——bump `plugins/dsh-video-hub/package.json` version + 重写 `docs/dsh-index.json` versions 条目（commit 指向当前 HEAD）

### Fixed
- `cli.py import` 文件不存在时输出可读错误而非 traceback

## v1.6.0 (2026-11-26)
### Added
- **DeepSeek Harness 原生插件**：`plugins/dsh-video-hub/` 标准 dsh bundle 包（`dsh.bundle.patch` + `cordis.patch.yml` + 纯 JS host entry），把 19 个 `hub_*` 工具注册进 dsh 原生 `tools` 服务（非外挂 MCP）；`dsh plugin --profile <p> add` 一条命令安装，config.api / `VIDEOHUB_API` 可换 API 地址
- **插件市场索引**：`docs/dsh-index.json` + `docs/icons/` 随 GitHub Pages 发布——用户在 DSH 开「Custom plugin indexes」加源即可 Discover 一键安装（git 源指向 tag commit+子目录）；仓库加 `dsh-plugin`/`deepseek-harness` topic 进社区目录自动收录
- `tests/test_dsh_plugin.py` 5 例：manifest/patch 结构、19 工具齐全、node 沙箱注册+离线错误兜底

## v1.5.0 (2026-11-26)
### Added
- **AI Agent 接入**：`mcp_server.py` 零依赖 stdio MCP server（19 个 `hub_*` 工具），`cli.py mcp` 启动；`skills/video-hub/SKILL.md` 通用 skill；`AGENTS.md` 仓库导引
- README 新章「给 AI Agent 用」（MCP/Skill/裸 API 三选一）

## v1.4.0 (2026-11-26)
### Added
- **测试体系**：49 个 pytest 用例（uploader/multipub/db/precheck/config），CI 新增 pytest job
- 跨平台：字幕字体补 Linux/Windows 候选、`_notify` 分流 notify-send、`_sau_py` 兼容 Windows、`deploy/video-hub.service.example` systemd 单元
- `serve()` 非本机绑定拒绝启动（`VIDEOHUB_ALLOW_REMOTE=1` 显式放开）；`valid_platform_id()` 统一校验收口
- `vendor/sau/PATCHES.md` 补丁清单、本 CHANGELOG

### Fixed
- precheck 相似度加 bigram Jaccard（抗语序重排）；uploader 标题查重复用归一化
- `_next_slot_ts` 计入 failed 条目 dtime；`config` 空节（`settings: null`）不再 AttributeError

## v1.3.7 (2026-11-26)
### Fixed
- 启动调和误删文件：`delete_after_publish` 开启时，部分平台未投完的稿件文件在重启时被删，补投材料全毁。现仅 `all_selected_done` 才自动清理
- 过期/临期 `dtime` 仍传 `--dtime` → B站 API 拒绝，定时稿失败后永远无法重试成功。已加 `>now+600s` 守卫
- `extra_platforms` 键无校验：`../x` 可注入 cookie 文件名、`bilibili` 可致重复投递 → PUT 强制 slug+拒保留字，`account` 同
- `_delete_files` `rmtree(parent)` 无护栏 → 仅整删 `download_dir/<id>/` 约定布局

### Docs
- README/官网 quickstart 补 sau 引擎安装（venv + `pip -e .` + `patchright install chromium`）

## v1.3.6 (2026-11-26)
- PATCH `pub_platforms` 白名单放开为 slug 校验（此前勾选新平台会被静默丢弃）
- 无显式勾选的条目保存后不再固化成显式列表（保留"跟随启用集"语义）
- `doctor` 动态输出全部已启用平台登录态；`fmtPoll` 整点显示修复
- 抽屉分组：通用字段 → 平台勾选 → ⓑ B站专属（分区/版权/活动/定时）

## v1.3.5 (2026-11-26)
- sau 能力矩阵：`_NO_THUMB`/`_NO_TAGS`/`_NO_SCHEDULE`/`_LAND_THUMB` 按平台适配参数（知乎无 tags、微博等无定时）
- 剔除纯图文平台 facebook/xueqiu（无 upload-video）；保留字拦截 bilibili/article
- `stale_days=0` 修复为"关闭积压清理"（此前会瞬间判全部过期）
- 抽屉 `sel` 作用域 bug 修复、`/api/platforms` 懒加载保底

## v1.3.4 (2026-11-26)
- 状态栏重排：登录态合并卡（彩点）+ 配额迷你进度条 + `5h55m` 人性化轮询显示

## v1.3.3 (2026-11-26)
- 设置面板重设计：toggle 开关、number 输入框、字段 hint 带后端默认值、卡片化分组、15 平台三列网格

## v1.3.2 (2026-11-26)
- 「启用多平台」改全量勾选列表：13 个 sau 视频平台中文名+id 直出，不用记 id

## v1.3.1 (2026-11-26)
- 前端观感与后端对齐：副标题/登录卡/补投判定全部走 `/api/platforms` 动态数据

## v1.3.0 (2026-11-26)
- 平台注册开放：`extra_platforms` 通配 schema、`/api/platforms` 端点、`cli.py login-extra <id>` 通用登录
- 阈值参数化：`precheck_threshold`/`precheck_autoskip`/`stale_days`/`publish_slot_gap_h` 进设置面板

## v1.2.0 (2026-11-26)
- 内容线完全自定义：`line` 任意小写 slug，徽标哈希配色，字幕策略/活动匹配/LLM 风格按同名 key 联动

## v1.1.0 (2026-11-26)
- 逐平台投递留痕：`extra_pub` 记录各平台成败，已发平台不重复投
- 抽屉「↻ 补投失败平台」「🗑 清理文件」入口；`DELETE /api/items/{id}/files`
- 删除规则改为全平台成功才删文件（部分成功保留补投材料）

## v1.0.1 (2026-11-26)
- B站域失败（日限额/撞稿临界/biliup报错）不再阻断快手/视频号等其余勾选平台

## v1.0.0 (2026-11-26)
- 开源封板：五步流水线（轮询→下载+字幕→LLM元数据→审核→多平台投递）、五层防重、管理台、launchd 常驻
