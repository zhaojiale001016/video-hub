# AGENTS.md — 给 coding agent 的仓库导引

本地优先 AI 视频内容操作系统: 订阅/RSS/单链接/浏览器插件/本地导入→下载→字幕/配音/元数据→素材资产/AI剪辑→审核→分平台文案→多平台投递→指标回流。
本地私有, 无鉴权(仅 127.0.0.1), 数据全在 `data/`(已 gitignore)。

## 结构速查

| 路径 | 作用 |
|---|---|
| `cli.py` | 全部手动入口(poll/download/publish/login/serve/doctor) |
| `pipeline/` | 23 个模块: config db downloader precheck subtitle metagen llm missions uploader multipub progress errfmt notify dubbing douyin_src + assets(媒体探测/QA/FTS重建) clips(AI剪辑证据包/validator/ffmpeg渲染/转发布) rss_src(RSS/Atom源) ingest(单链接采集) pmeta(分平台文案读取清洗) series(私人片库: 剧/季/集+仅自己可见) finder(片库搜索中台+aria2/yt-dlp 下载后端+追更) showmeta(片库资料匹配: 豆瓣/TVmaze/TMDB) jobctl(任务终止/跳过当前条目/子进程登记) |
| `web/app.py` | FastAPI 控制台后端, 全部 API + 后台任务 + 调度器 + 启动调和 |
| `web/static/` | 控制台前端(index.html 外壳+弹层 / app.js 核心: 工具·路由·外壳·轮询 / view-*.js 各视图 / style.css 设计系统; 原生 JS, 无框架无构建; hash 路由十视图: dashboard/jobs/queue/library/studio/shows/insights/sources/platforms/settings) |
| `mcp_server.py` | MCP stdio server(零协议依赖, 薄封装 HTTP API) |
| `plugins/dsh-video-hub/` | DeepSeek Harness 原生插件包(29 个 hub_* 工具进 dsh 工具系统) |
| `vendor/sau/` | social-auto-upload vendored 副本(见 PATCHES.md 本地补丁清单) |
| `vendor/douyindl/` | cacity/VideoHub 抖音解析链 vendored 副本(见 PATCHES.md; F2→DLPanda→HelloTik→PeanutDL) |
| `config/` | sources.yaml(私有)+example+overrides.json(私有,UI写入) |
| `docs/` | 官网(GitHub Pages): index.html + llms.txt + dsh-index.json(插件市场索引) |

## 关键语义(改代码前必读)

- **多平台独立**: `extra_pub` 记每平台成败; 已成功平台重试时跳过; 全平台成功才自动删文件
- **保留平台id**: `bilibili`(内置 biliup 通道)/`article`; extra_platforms 键必须 slug
- **sau 能力矩阵**: `_NO_THUMB/_NO_TAGS/_NO_SCHEDULE/_LAND_THUMB` —— 加平台先查 sau_commands/*.py 的 argparse; `extra_platforms.<pid>.cover="auto"`=平台推荐封面接管
- **sau 大文件上传预算**: `multipub.sau_timeout` 按文件大小 + `settings.sau_upload_min_mb_s`(默认1.5MB/s)估算单平台腿超时, 下限1800s、上限 `sau_upload_timeout_cap_s`(默认10800s), 并注入抖音/快手/小红书上传器 env; 不要再回到固定1800s——4K长片仍在传时会被误杀。快手发布跳转等待走 `SAU_KS_PUBLISH_WAIT_TIMEOUT_S`(默认60s), 重试前必须先认 manage URL, 防重复点发布
- **封面策略按线**: `downloader.cover_policy(cfg, line)` 读 `settings.cover_line_policy`(auto/plain/manual); `build_covers(as_is=True)` = 用户自带封面原样用。manual 线 publish 不自愈抽帧, 无封面直接 PublishError
- **封面守卫**: sau 四平台(快手/视频号/抖音/小红书) `set_thumbnail` 走 `vendor/sau/utils/cover_guard.py`——重试后打 `[SAU_COVER] ok|failed|partial` 标记, `multipub.cover_result` 解析进 `extra_pub.<pid>.cover`; `cover_strict`(默认开)时失败在发布前中止该腿。新接平台的上传器要么接守卫, 要么 cover 记账为未知(缺键)
- **下载失败分两类**: `errfmt.is_transient` 命中(断网/DNS/超时)→状态不动留队 + `retries`+1, 连续 3 条熔断本轮, 单条满 3 次才 failed; 其余立即 failed。别把网络错误直接 `set_status(failed)`。`DiskLowError`(磁盘水位不足)是环境级闸门不是稿件失败: 首轮到立即中止本轮, 条目状态不动且不加 `retries`
- **同人同标题自动跳过**: 轮询入库前(频道订阅/RSS/抖音三链同口径)查 `db.dup_title_exists`——视频号全新但同UP主同标题(trim+lower, 任何状态)已存在即跳过不入队, 治集锦/连载频道给不同视频重用同一标题造成的"跳过又回来"(唯一键只按 platform+source_id 拦不住)。空人名/空标题不参与; 同视频再遇(find_source 命中)走原静默忽略路径且不计入 skipped; 手动导入/本地导入不受此限
- **代理语义**: yt-dlp 不显式传 `proxy` 时会隐式拾取 macOS 系统代理; `_base_opts` 恒传 `settings.proxy`/`https_proxy`, 两者都空时传 `""` 强制直连——坏系统代理会把轮询/下载拖成 `SSL: UNEXPECTED_EOF_WHILE_READING`
- **投递逐腿落盘**: 每条平台腿出结果立即写 `extra_pub`(`uploader._leg_saver`)并记 `pub_attempts`; B站成功立即落 `bvid`。新增投递路径必须走这个回调, 不能攒到最后一起写
- **来源守卫**: `web/app.py::_origin_guard` 拒非本机 Host 与跨站写请求; 新加有副作用的端点必须用非 GET 方法才受保护
- **SponsorBlock 净片**: `settings.sponsorblock`(off/remove/mark)+`sponsorblock_cats` 注入下载 opts, 仅 YouTube 有效; remove 会重编码, yt-dlp 会同步裁切 srt/vtt 外挂字幕时间轴。商业广告/求三连/外平台引流段会影响活动与激励审核, 体育电竞搬运线建议 remove
- **配音逐词对齐**: edge 后端 stream 收 WordBoundary→`segs[].words`; `_build_narration` 回记 placed_at/time_ratio(截断≠压缩不缩放); `_commentary_srt` 有词出短语级 cue 否则槽位兜底
- **配音在烧录后**: 链序固定 字幕烧录→配音换音轨, `video_dub.mp4` 必然已带烧录字幕; 重跑时两个守卫都按 stem 判断(video_sub/video_dub 都不再烧), 改任一处必须同步另一处
- **烧录单 overlay+concat 时间线**: cue PNG 按显示时长写 concat demuxer 清单, 间隙透明 blank, 一次 overlay 完事——不要退回 split/select 多 overlay 链(每条挂一个 scaler 上下文, 几百 cue 时资源耗尽 rc=187, 且每帧穿几百个 filter)。所有 PNG 画布尺寸必须逐 cue 一致(`_render_cue_png` 固定 2 行封顶画布+文本底部对齐)——同一条流里尺寸混合会让 ffmpeg 帧处理错乱, 字幕错位/成片缺失; cue 文本必须过 `_clean_cue_text`(ASS 残留 `\h`/`{\an8}`/`\N` 油管源字幕原样带出, 不洗会烧进画面); 中断续跑 `_reuse_or_transcribe` 复用已落盘的 video.orig.srt, 别重转整片; `subtitles.burn_crf`(16-28,默认20)控制烧录体积/画质, 失败的 video_sub/video_dub/video_clean 半成品必须随失败路径回收
- **v3 资产/剪辑/运营底座**: sqlite v6 增 `media_info/qa_report/platform_meta/subtitle_text` + `clips/post_metrics/items_fts`; clips 是母素材子资产不替代 items 状态机, 转发布走 `clips.clip_to_item` 复制成 `platform=local` 新条目后接原处理链。LLM 剪辑计划必须经 `clips.validate_plan` 时间越界/重叠校验, 渲染命令只能由本地 `_ffmpeg_concat_cmd` 确定性生成; 该命令必须保持分段 input seek(每段 `-ss/-t` 独立输入), 不能退回整片 trim 解码。证据包走 `build_evidence` 文件签名缓存, 不要绕过缓存重复做场景/静音检测
- **全文索引**: `assets.refresh_item_asset` 是探测+QA+字幕索引统一入口; 批量历史补建走 `assets.refresh_all_assets`/`POST /api/assets/refresh`; 检索走 `db.search_item_ids`(FTS trigram, 短中文查询 LIKE/字幕文件兜底), 不要另写一套搜索语义。素材库默认 `require_file=true` 只展示 Path 真实存在的可剪辑资产, 不能用 DB 悬空 file_path 当作可用
- **分平台文案**: `items.platform_meta` JSON 只能经 `pmeta.clean` 清洗入库; 投递读取统一走 `pmeta.variant(item, platform)`——B站 biliup 与 sau 腿都必须用它, 不能各自直接读 title/description/tags。`settings.platform_meta_auto` 只为启用的 sau 平台自动生成短标题版本; B站主稿沿用审定后的通用文案, 不被二次 LLM 改写污染。合并统一走 `pmeta.merge_variants`: 重生成时只刷新 title/desc/tags, cover/dtime 与 LLM 未返回的平台版本必须保留; 库存回填走 `/api/platform-meta/backfill`, 写入前重读 DB, 已有文案字段不覆盖
- **RSS/单链接/插件**: `kind: rss` 由 `rss_src.poll` 入库; 任意链接入队走 `POST /api/import-url`/`ingest.import_url`; 浏览器扩展 Origin 只对 `/api/import-url` 放行, 其他写接口不得放宽
- **下载/发布质量打分**: `downloader.select_score`(播放量 log10×w_p + 时长甜区×w_d + 观众适配×w_a + 新鲜度×w_r, `select_w_recency` 默认0) → `rank_for_download` 排序, 发布侧 publish-all 复用同套打分+轮转; `items.view_count` 发现期捕获+轮询再遇单调回填(NULL=无数据, 与0区分)。新鲜度半衰期 `recency_half_life_h`, 源级 `freshness_half_life_h` 覆盖, `evergreen: true` 源取中性; YouTube flat 常无 upload_date, 先解析标题里的完整年月日(`December 13, 2026`/`2026-12-13`/中文年月日, 单独赛季年不算), 再用首次发现时间 `created_at` 作时效代理
- **聚焦调度**: `settings.focus_lines`+`focus_mode`(priority/exclusive) 只调自动轮询/批处理/批量发布优先级, 不删不停源, 手动点名不受限; priority=聚焦线先吃水位和额度、其他线补位, exclusive=批量轮询/下载/发布只跑聚焦线。`focus_core_lines`+`focus_core_weight`(1-4) 在聚焦组内给核心主线加权, 加权槽穿插轮转不是连发。轮询源排序/下载队列/发布队列都必须用 focus 分组逻辑, 不能只看 yaml 顺序
- **轮询休渔不是故障**: 聚焦 exclusive 非聚焦线、`poll_line_queue_cap/poll_queue_cap` 水位命中属于有意调度, `poll_all` 结果写 `note` 且 `error` 留空; `error` 只表示源真实失败。`source_health.json`、订阅源页和 poll 任务摘要都必须按这个口径展示, 不要把休渔统计成“源失败”
- **观众语言成本**: `pipeline/audience.py` 统一评估低语言成本/视觉驱动适配。源级 `language_cost`(low/medium/high) 是人工强先验; 标题/简介/分类/tags 里的集锦、过程、现场、风光、动作词加分, 解说、访谈、纪录片、分析词降分。`settings.commentary_filter_lines` 缺省等同 `["*"]`(显式空列表才关闭), 命中的线在轮询入库前按标题硬过滤解说向内容, `commentary_keywords` 可覆盖词表。剪辑侧 `is_visual_first` 会切到动作/场景密度优先, 不把长篇外语旁白当看点。
- **清晰度下限**: 源级 `min_height` 是 yt-dlp 格式硬下限, 与 `max_height` 组成清晰度窗口; 不达标宁可跳过也不悄悄降级到低清; yt-dlp 前置格式窗口 + 下载后 ffprobe 双保险(覆盖抖音专用链), `QualityFloorError` 记 skipped 不进 failed。`prefer_high_fps` 只在同一清晰度窗口内优先 50/60fps 档, 无高帧率必须回退普通格式且仍守 min_height。UI 加源可配 `language_cost/min_height`。
- **字幕策略已反转(2026-12-07 用户定)**: v3.4.0 的「轻字幕」(视觉线 subs_only/风光 never) 已废弃——现规则: **只要有英文解说就必须烧中文字幕**, 全线 `auto`(语音探测驱动, 无解说自然不烧)仅 `music`/`asmr` 两条纯欣赏线 `never`(歌词/耳语是表演不是解说, 转写不可靠)。subs_only 全线不再使用; 不要再把线调回 subs_only/never 来"省转写", 那是已被用户否决的旧战略。源级 `subtitle:` 覆盖已清零, 策略统一走行级。

- **共享连接必须串行化**: `db.DB.conn` 是 `_Conn` 包装——所有语句持锁执行, 查询在锁内取尽(`_Rows`)。多线程共用一条 sqlite 连接时相同 SQL 命中语句缓存会互相重置游标(读到 None/空集, 曾致 `/api/stats` 三成 500); 不要绕过包装直接拿原始连接, 也不要只锁写不锁读
- **多平台合集归集(collections)**: `pipeline/collections.py` 分类器(规则dict键序=优先级, keywords命中+exclude负向, 标题【】前缀速配, line_fallback线名兜底, 片库剧集恒用剧名) → 发布时写入 `item._collection`。B站走 `pipeline/bilicollections.py` API 全自动(list/create/assign, 封面用稿件封面代为上传); 微博/YouTube sau 投稿器内置按名自建; 抖音/快手靠 `POST /api/collections/sync` 调 `sau_collections_cli.py`(仓库根, 必须用 sau venv python 跑——patchright 只在那, 且脚本自包含不得 import pipeline.*)浏览器创建, 投稿时 sau 按名勾选(exact text-is 匹配, 找不到静默跳过不阻断发布)。抖音平台硬约束: 合集创建必须勾 ≥2 个同主题已发布作品(无空合集), 搜索词首选"已发布进该合集稿件的抖音标题片段"(webapp kw_map 构造), 作品不足时创建失败等下轮; 创建表单真正提交按钮是底部「发布」(text-is 精确匹配, 顶部「‹ 创建合集」是返回链, 误点会弹退出确认扔掉表单); 快手无此限制可建空合集(标题≤12字)。合集名平台长度上限在 `saucollections.NAME_LEN`(快手12/抖音20), multipub 传参前必须 `trunc_name` 截断。创建类操作失败只记 extra_pub/日志, 绝不阻断发布主流程。`GET /api/collections/preview` 干跑预览分类结果。
- **任务可终止(jobctl)**: 任务跑在线程里杀不掉, 靠检查点协作停止——`progress.set_stage`/`_job_log`/批处理循环 `jobctl.begin_item`/子进程 `wait` 返回处都是检查点; `jobctl.install()` 把登记版 Popen 装进 subprocess, 任务线程起的子进程终止时连带杀掉。`JobCancelled/ItemSkipped` 继承 **BaseException**: 必须穿透管线里的 `except Exception`(终止不是失败, 条目状态原样留队)——新写批处理循环要显式 `except jobctl.ItemSkipped` 后 continue, 别用裸 `except BaseException` 吞掉。**投递腿在 shield 区内**(`multipub.publish_all` 每条腿 / B站腿从开传到落账): 安全终止等这条腿出结果并记账后才停, 只有 `force` 才打断(可能留半截稿件)——新增投递路径必须把「开传→结果落账」整段罩进 shield, 否则「已发出没记账」→ 重试重复发稿。端点: `POST /api/jobs/{id}/cancel {force?}` / `POST /api/jobs/{id}/skip-item` / `GET /api/jobs/{id}`(全量日志+涉及条目, 结束的任务落盘 `data/job_details/`) / `POST /api/items/run {action: download|publish, ids}`(对点名条目起任务)
- **私人片库(series)**: sqlite v8 增 `series` 表 + `items.series_id/season/episode/visibility`(v9 加 `series.tid` 剧集级 B站分区)。分集是 `platform=local` 的普通条目(走原处理链), 经 `series.add_file` 入库(不剪片头——保字幕时间轴; 同名外挂字幕自动带上)。判片库一律用 `series.is_series(item)`(=有 `series_id`), 语义差异: 标题固定「剧名 SxxEyy」走 `series.meta` 不经 LLM; 免同名自查(整季标题天生相似); 不占/不受 `daily_upload_limit`; 不进 publish-all(Web 与 CLI 都过滤); 封面策略缺省 plain(不花 LLM 压钩子字); 「重生成」对分集=按模板复位; 改剧名/集号时只重算仍是模板标题的未发布分集(手改过的不动); 私密稿的 `required_platforms` 只含有私密能力的平台; `series_keep_files`(默认开)时发布后不删文件——删文件判定统一走 `uploader._should_delete`。`series.KINDS`(tv/movie/anime/show/doc/other)只是分类标签, 唯一行为差异是 movie 标题不带集号; 分类由资料候选或文件自动判断(`guess_kind`), 不要求用户先选。入口三条: 资料候选直接建(`POST /api/series {candidate}`) / 丢文件夹一步建(`POST /api/series/from-path`, 片名走 `series.guess_title`, 同名并入) / 手动建; `GET /api/fs/browse` 只读列目录供点选; 候选海报预览走 `/api/showmeta/poster` 代理(只代 `_IMG_HOSTS` 白名单, 豆瓣图床按 TLS 指纹拦 Python 客户端时回退系统 curl)
- **仅自己可见**: `multipub.is_private(item)`(片库分集恒真, 其余看 `visibility=="private"`)。能力登记在 `multipub.PRIVATE_OK`(当前仅 youtube `--visibility private`) + B站 `uploader._bili_private_args`(探测 biliup 是否有 `--is-only-self`)。**不支持的平台/二进制必须拒投该腿, 绝不能降级成公开发出**——不要走 `--extra-fields is_only_self`(社区有不生效报告)。给新平台加私密: 先在 vendor/sau 上传器实现并实测, 再登记 `PRIVATE_OK`; `/api/series/caps` 是前端禁选依据。B站私密投稿后必经 `_bili_verify_private`(`biliup show` 回读 `is_only_self`)记进 `extra_pub.bilibili.private`, false 时写 fail_reason 醒目告警; 私密稿对公共 view API 恒 -404, `verify_published` 必须跳过它们(否则误判下架)。实测基线: biliup-cli 1.3.5 + `--submit app` 私密生效(0.2.4 无此参数, 备份在 `data/biliup-0.2.4.bak`)
- **烧录前校对**: `items.sub_hold`(v10) 0 不停 / 1 字幕出来后 `ensure_zh_subtitle` 返回 `_held` 不烧、`process_new_items` 留在 downloaded 并写 fail_reason / 2 已确认。待校对条目不进无 item_ids 的自动批处理; 字幕只能在烧录前改(`PUT /api/items/{id}/subtitle` 校验可解析 srt), 烧录后原片已删不可重烧。片库本地播放的观看进度只存浏览器 localStorage(`vh-pos-<id>`), 后端无状态
- **影视片源适配**: 「字幕是不是中文」一律用 `subtitle._is_zh`(按行判, 排除假名)——只看有无汉字(`_has_cjk`)会把日语当中文而跳过翻译; `_is_zh` 不辨简繁——油管 zh-TW 轨是繁体, 现成中文字幕/中文转写稿一律经 `_adopt_zh` 过 OpenCC t2s 归一成简体标准 srt(opencc-python-reimplemented)再烧; 烧录音轨参数走 `subtitle._audio_args`: 单条 aac/mp3 原样 copy, DTS/无损/多音轨只留第一条并转 AAC 立体声(否则 mp4 里播不出声), 输出恒 `-pix_fmt yuv420p`(10-bit 片源)。实测基线: 40 分钟 720p + 852 条字幕 转写→翻译→烧录全程约 10 分钟(M 系 mps + kscc)
- **熟肉增强**: 字幕来源优先级 外挂字幕 → 内嵌文本轨(`subtitle.extract_embedded`, 仅 platform=local) → whisper 转写。片库分集翻译带 `ctx`(术语表 + 上文 6 行译文, `series.with_context` 挂 `_glossary`); 普通条目可按线注入 `llm.line_glossaries`(运动员/战队/英雄/项目术语), 无配置时提示词不变。翻译/片名归一经 `llm.for_task(cfg, task)` 取 `llm.profiles.<task>` 覆盖层——新增 LLM 任务想单独接模型就登记 `llm.TASKS`
- **搜索中台**: `pipeline/finder.py` 只做协议适配(torznab/ytdlp/http 模板), **不内置任何资源站**, 源全在 `finder.providers`(用户自配)。LLM 只扩展检索词, 不产出下载地址; 排序是本地可解释打分。下载: magnet/torrent→aria2 JSON-RPC, 其余→yt-dlp, 产物经 `series.add_file(move=True)` 收入后清临时目录 `data/fetch/<hash>`。密钥类字段(`api_key`/`aria_secret`)回显恒掩码 `***`, PUT 时掩码值不写回(`_merge_keyed`); 设置键名不能含数字(`test_settings_ui_matches_schema` 的正则只认 `[a-z_]`)
- **源列表持久化**: UI 增删改源写回 `sources.yaml`(`_persist_sources`), **不进 overrides**——列表型数据进覆盖层会快照遮蔽 yaml 后续手工编辑; overrides 只放标量/dict 型设置。设置页保存只写用户改过的键, 不能整表快照; PUT 里标量/dict 值为 null = 删除该项 override 并回退 yaml/程序缺省, map 内层值为 null = 删除该 map 条目。设置 PUT 与源增删必须共用 `CFG_LOCK` 串行化, settings 换引用前重并当前 sources——否则并发下不是丢对方设置就是把已落盘的新源从内存覆盖掉。`/media/{path}` 必须按当前 `download_dir` 动态解析并做根目录 containment 检查, 不能回到启动时 StaticFiles 固定根。源级限量键正典是 `limit`(UI/水线/轮询全读它), `poll_limit` 只是容错别名——手写源别用, 曾致 37 个源带死键静默超采
- **ready 出水口**: `_prune_stale_ready` 每日任务, `ready_stale_days`(默认12,0=关)+`ready_stale_by_line` 按线收紧; 只清订阅源稿(origin=feed), 本地导入豁免, 源级 `evergreen: true` 的盘点/技巧/训练库存也豁免。`download_ready_cap`/`download_ready_gb`(默认0=关)是 ready 库存 backpressure: 非片库 ready 达条数或主文件容量上限后自动批处理暂停新稿、只续跑 downloaded 半成品, 手动点名下载不受限; `/api/stats` 必须暴露 `download_gate/ready_stock`, 批级中止行(`id=None`)必须进任务摘要, 否则用户会误判每日下载额度没生效。手动点名/勾选/片库处理下载走 `ignore_cap=True`, 首次下载必须写 `download_quota=0`——它们可越过 `daily_download_limit` 也不新增 `downloaded_today` 占用; 但同一天手工重下已按批量计费的稿件不能把额度退掉(跨天后重下不计), 老库默认1是保守口径。`cleanup_stale_days`(默认0=关)启用后启动/轮询 tick 自动跑 `cleanup_stale`, 只清孤儿目录与 skipped/failed 残留(按内容最新mtime给1-60天重试窗, 已有条目的 clips/ 保留, 孤儿目录整体回收, 清后同步清空 DB 文件路径), 不碰 new/downloaded/ready/published
- **schema 变更**: 只往 `db.MIGRATIONS` 末尾追加(下标+1=版本号), 不改旧条目
- **B站活动变现**: 真正参加活动在 `uploader.publish()` 内由 `missions.pick_mission` 决定(LLM 语义优先, `missions.llm=false` 或 LLM 不可用时关键词严格双向兜底); `settings.publish_mission_boost` 和 `/api/missions/opportunities` 只是高置信预估/排序/雷达, 不能绕过 LLM 复核; 发布排序只在所属聚焦/非聚焦分区内置顶活动候选, 不破坏 focus priority。泛词(赛事/游戏/体育/篮球/足球等 umbrella 词)不能单独证明匹配, 具体项目词异名互认仅限 `missions._MISSION_SYNONYM_GROUPS`
- **内容线自由**: `line` 任意小写 slug, 字幕策略/missions.match/llm.line_styles 同名 key 联动
- **B站域失败不阻断**: B站环节失败只记 extra_pub.bilibili, 其余平台照常; 同名/限额是条目级, 撞稿是**逐腿级**——撞车检测只比对该平台自家语料(B站有≠抖音有), 命中只摘出命中平台腿(记 `extra_pub.<pid>.collision`), 其余腿照常投递; 全部目标腿都撞才拦整个发布; 只搜实际勾选的平台(不勾B站不搜B站); 下载前预检只在可检索目标全覆盖(=单平台投放)时整跳, 多平台稿留待发布逐腿拦
- **published 不可 PATCH**(与线上稿件脱节), publish() 对 published 放行是为补投(去重保护); 已计入今日 `published_at` 的条目补投不重复占 `daily_upload_limit`, 全新条目仍受限额
- **闲时窗**: `settings.idle_window="HH:MM-HH:MM"`(可跨零点)只 gate **自动**下载(process_new_items); 手动下载/发布/轮询不受限。`downloader.idle_window_open` 是判定入口
- **配音腿**: `dub.enabled` 时 process_new_items 烧录后跑 `dubbing.maybe_dub` → 出 `video_dub.mp4` 并换 `file_path`(只换音轨不重编码); `video_dub` 文件名是防重跑守卫。三级开关: `dub.lines` 线级 → `items.dub_policy` 条目级(on盖过线关/off否决) → `dubbing.suitability` 自动适配性(口播过少/太短自动跳过, policy=on 时让位); 后端 edge/minimax/doubao/kokoro 可拔插
- **抖音源**: `sources[].kind: douyin` 或 url 为 douyin.com 域名 → `poll`/`download` 走 `douyin_src` 而非 yt-dlp; 用户主页订阅需 `douyin_cookie`(或环境变量), 单条视频/图集链接免 cookie
- **多渠道推送**: `settings.notify` dict 配哪个推哪个(bark/ntfy/telegram/dingtalk/xizhi/pushplus/email); `notify.push` 由 `web/app.py::_notify` 统一调用, 与 macOS 桌面通知并行不互替
- **whisper 资源策略**: `subtitles.whisper_profile`(eco/balanced/performance)映射 cpu_threads+进程 nice; 改动集中在 `subtitle._model`。模型缓存键必须含 `whisper_model`/`whisper_device`/线程数, 否则设置页热改设备不生效; nice 只降不升, eco 切回 performance 需重启才恢复进程优先级
- **本地原创线**: `platform=local` 即原创——`metagen.is_original` 是判定入口。差异化: 创作者口吻元数据(无免责声明, `SYSTEM_ORIGINAL`)、创作者填的 title/desc/tags 原样保留、发布不做撞稿预检(同名自查保留)、`dub.enabled_for` 缺省 false、`_prune_stale_new` 豁免。入库走 `downloader.import_local_file`(内容指纹判重); 处理走独立 `import:<id>` 任务族(`POST /api/items/{id}/process`, 订阅源条目 400), 不占下载额度。判 local 一律用 `platform=="local"`, 别用 `source_name`/`line` 猜

## 内容源治理红线

**只能优化, 不能停用/删除, 不做版权甄别**——源/内容线的增删停用与版权判断全是用户的经营决策(用户在发布时自行甄别), agent 只允许: 调时长窗/调参数/新增源/重归类。违反此条即越权。

## 重启服务(必按此流程, 否则假重启)

服务由 launchd  agent `com.videohub.pipeline` 托管(`~/Library/LaunchAgents/com.videohub.pipeline.plist`, `KeepAlive=true`, 用 `.venv/bin/python3` 起, 工作目录正确)——**杀掉进程后 launchd 几秒内自动拉起新实例, 不要手动 nohup 启动**: 手动实例会撞 bind 自杀(Errno 48), 两个写者还会把日志写花。运行日志在 `data/server.log`(launchd stdout/stderr), 不是 video-hub.out.log。正确流程:

```bash
L=$(lsof -tiTCP:8600 -sTCP:LISTEN | head -1)   # 杀真实监听器, 别信 pid 文件
[ -n "$L" ] && kill "$L"
for i in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$L" 2>/dev/null || break; sleep 1; done
kill -0 "$L" 2>/dev/null && kill -9 "$L"       # 10秒不死升级SIGKILL
sleep 5                                        # 等 launchd KeepAlive 自动拉起
lsof -tiTCP:8600 -sTCP:LISTEN | head -1 > data/video-hub.pid
```

验证重启生效必须看业务信号(如 /api/sources 反映最新源、/api/stats 200), 不能只看进程在; 新实例启动时间晚于代码提交时间即跑到新代码。仅当 launchd 代理被卸载(launchctl list 查不到)时才回退手动 `nohup .venv/bin/python cli.py serve --port 8600 &`。

## 环境命令

```bash
.venv/bin/python -m pytest tests/ -q          # 单测+集成测试(含 dsh 插件包/TestClient/前端冒烟/设置键双向核对)
.venv/bin/python -m compileall pipeline web cli.py mcp_server.py
node tests/frontend_smoke.mjs                   # 前端冒烟(node vm + 假 DOM; pytest 里也会跑)
(cd vendor/sau && .venv/bin/python -m pytest tests -q -p no:cacheprovider)   # sau 自带用例(起真浏览器, ~45s; 6 例既有失败: article 渲染缺 node 依赖/抖音声明/ins/macOS 路径)
.venv/bin/python3 cli.py doctor                # 体检(登录态/队列/额度)
.venv/bin/python3 cli.py mcp                   # MCP stdio server(给 AI 工具接)
curl -s http://127.0.0.1:8600/api/stats        # 服务在跑时
```

## 提交约定

- 测试先行: 改 `pipeline/` 逻辑先在 tests/ 补用例
- 改 `vendor/` 下 vendored 包必须同步登记对应 `PATCHES.md`(sau/douyindl)
- 涉及新平台: 改 `multipub.SAU_PLATFORMS/PLATFORMS` + 能力矩阵 + 跑 `test_multipub`
- 配置项进 UI: `SETTINGS_SCHEMA` + SGROUPS(前端) + example.yaml 注释三处同步(前两处由 `tests/test_frontend.py::test_settings_ui_matches_schema` 双向核对)
- 改前端: 同步 `tests/frontend_smoke.mjs`(node vm + 假 DOM, 断言渲染产物里的类名/文案); 内联事件引用的函数必须是 app.js / view-*.js 里的顶层函数(`test_frontend.py` 核对); 新增脚本文件要加进 index.html(冒烟会核对清单一致)
- 测试隔离: `tests/conftest.py` 把 `web.app.DATA_DIR` 指到临时目录——测试里不得往真实 `data/` 写任务历史/详情
- 发版: CHANGELOG 加条目 + `docs/index.html` 首屏版本号 + `docs/llms.txt` 版本号; dsh 插件改了才动 `plugins/dsh-video-hub/package.json` 版本与 `docs/dsh-index.json`(需提交后的 commit hash)

## 已知设计约束(非缺陷)

- **sau 上传器异构**: 每平台浏览器自动化特征各异, 风控改版即碎——以"投递结果记账+补投"兜底而非预判全部风控
- **Docker 场景受限**: 容器内跑不了有头浏览器(扫码登录需宿主机先 login-extra 生成 cookie 再挂载); B站 QR 登录走 API 不受限
- **前端无框架**: `web/static/` = index.html(外壳+弹层) / app.js(核心) / view-*.js(视图: queue 含条目抽屉与新建稿件, jobs, home 含总览与数据, library 含工坊, shows, config 含订阅源/平台/设置) / style.css(设计变量+组件)。原生 JS 无构建链, 各文件是共享全局作用域的普通脚本。加视图: 在某个 view-*.js 里 `VIEWS.<id> = {title, icon, sub, render(arg), refresh?(soft), onStats?, onJobs?(finished), badge?, itemIds?, rearg?}` + 把 id 加进 app.js 的 `NAV`。条目动作统一走 `itemAct()`, 条目详情统一走 `openItem(id)`(现取 `/api/items/{id}`, 任何视图都能开); 确认/输入一律用 `ask()` 不用原生 confirm/prompt。颜色只用 CSS 变量(明暗主题共用), 不写死色值; `frontend_smoke.mjs` 同步补断言
- **官网** `docs/`(GitHub Pages 根): index.html 单文件自包含无外链资源; 控制台示意是 CSS 模型+示例数据, 不放含真实账号/稿件的截图
