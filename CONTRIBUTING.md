# 贡献指南

感谢对 video-hub 的兴趣！

## 提 Issue

- **Bug**：附上 `cli.py doctor` 输出、相关日志片段（脱敏 cookie/路径）、复现步骤
- **功能建议**：说明使用场景和期望行为
- 涉及账号/cookie/私有路径的信息请打码后再贴

## 本地开发

```bash
cp config/sources.example.yaml config/sources.yaml
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python3 cli.py serve
# http://127.0.0.1:8600
```

`config/sources.yaml`/`overrides.json`/`data/` 均为本地私有文件，不会被提交。

前端在 `web/static/`（`index.html` 外壳 + `app.js` 核心 + `view-*.js` 各视图 + `style.css` 设计系统），原生 JS、无框架、无构建链——改完刷新即可。

## 提交前检查

```bash
.venv/bin/python -m pytest tests/ -q
.venv/bin/python -m compileall -q pipeline web cli.py mcp_server.py vendor/douyindl
node tests/frontend_smoke.mjs
```

## 提 PR

1. Fork + 新分支，改动保持小步快跑
2. 遵循现有代码风格（紧凑、少注释、跟随周边惯例）
3. 测试先行：改 `pipeline/` 逻辑先在 `tests/` 补用例
4. 不引入新的硬依赖；可选功能的依赖用惰性导入，缺了只是该功能不可用
5. **新增配置项三处同步**：后端 `SETTINGS_SCHEMA`（`web/app.py`）+ 设置页 `SGROUPS`（`web/static/view-config.js`）+ `config/sources.example.yaml` 注释。前两处由 `tests/test_frontend.py` 自动核对
6. 改 `vendor/` 下的 vendored 包必须同步登记对应的 `PATCHES.md`（`vendor/sau/`、`vendor/douyindl/`）
7. 有副作用的新端点必须用非 GET 方法（来源守卫只保护写方法）
8. 涉及发布链路的改动请在 PR 描述里说明回归范围

给 coding agent 的仓库导引与关键语义见 [AGENTS.md](AGENTS.md)。
