# Video Hub Chrome 采集插件

## 安装

1. 启动本机 Video Hub 控制台（默认 `http://127.0.0.1:8600`）。
2. Chrome 打开 `chrome://extensions`，开启「开发者模式」。
3. 点「加载已解压的扩展程序」，选择本目录 `extension/chrome/`。
4. 在视频页点击扩展图标，或右键页面/链接选择「发送到 Video Hub」。

## 行为

- 调用本机 `POST /api/import-url`，默认立即进入下载/字幕/元数据链。
- 服务地址、内容线、是否立即处理会保存在浏览器本地。
- 只请求 `127.0.0.1/localhost` 权限，不上传任何数据到第三方。
