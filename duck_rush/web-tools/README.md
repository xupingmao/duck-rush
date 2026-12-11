# 目录规范

- lib 目录下存放的是第三方的 js 库文件，例如：jquery, bootstrap, font-awesome 等。
- js 目录下存放的是项目的 js 文件。
- css 目录下存放的是项目的 css 文件。
- pages 目录下存放的是项目的 html 文件。
- HTTP 服务返回 HTML 时，会自动给本地 js/css/图片/字体引用追加 `?v=<进程启动时间戳>`（与 duck-files 的做法一致），并给 HTML 本身设置 `Cache-Control: no-store`；每次重启服务资源 URL 都会变化，改了前端代码后刷新页面即可拿到新文件，不会再命中旧缓存。

## Markdown 编辑器

- 启动方式：`duck-web-tools.py`（默认启动 HTTP 服务器并保持运行，Ctrl+C 停止；端口被占用时直接打开浏览器并退出）。附件读写依赖后端，`--file` 模式下功能会被禁用并给出提示。
- 重启服务器：`duck-web-tools.py restart`（可配合 `--port 3000`）。启动时会把**启动器 PID 与服务器 PID 两个**都记录到 `~/.duck-rush/data/duck-web-tools/server-<端口>.pid`（`launcher=...` / `server=...` 两行）；重启时从 PID 文件中逐个读取、校验命令行确属 duck-web-tools 后分别终止，不依赖 Windows 的进程树 kill（`taskkill /T`），跨平台一致、避免残留旧启动器或服务器。PID 文件兼容旧的单 PID 格式；缺失、进程已退出或命令行不匹配时清理文件并回退到按端口扫描（兼容更早版本启动的服务）。`restart` 不能与 `--file` 同时使用。
- 快速打开当前目录：在任意目录执行 `duck-md`（或 `python duck_rush/web-tools/duck-md.py`），会复用/启动工具中心并打开 Markdown 编辑器，URL 的 `path` 参数自动设为执行时的当前目录；可用 `--port 3000` 指定端口。
- 左侧目录默认从用户主目录开始，显示文件夹与所有文件（点开头的隐藏项仍跳过）；面板顶部的 ＋ 新建 Markdown 文件、📁＋ 在当前目录新建文件夹（均在页面内弹窗输入名称，不依赖可能被嵌入式预览屏蔽的浏览器原生 prompt；文件夹名称不能含路径分隔符或以点开头，重名直接报错，创建后只刷新目录、不影响已打开的文件）。Markdown 在编辑器中打开，图片在预览页直接显示，纯文本可编辑/预览。文本支持 UTF-8/UTF-16/GBK 等编码（含 BOM 与无 BOM UTF-16），保存时沿用原编码；真正二进制文件以十六进制视图打开并提供下载，不再报"不是纯文本"。
- URL 用统一的 `path` 参数记录当前资源：目录写 `?path=<目录>`，文件写 `?path=<文件>`（目录由文件路径推导，不再单独用 `dir`）；默认视图是预览，切换到编辑时追加 `mode=edit`（旧链接里的 `mode=preview` 仍识别为预览）。带参数打开可自动恢复资源与模式，每个目录/文件/模式组合都有唯一链接。旧链接中的 `dir` 参数仍可识别并会自动清理。
- 中间默认为预览页，可切换到编辑；Ctrl+S 或"保存"按钮写回原文件。支持拖拽附件到正文区域（编辑/预览均可）、在编辑器中粘贴剪贴板图片上传，成功后自动在光标处插入链接。
- 预览中的相对 md 链接（如 `[说明](../docs/other.md#小节)`）会解析为编辑器链接：支持 `./`、`../`、URL 编码路径与标题锚点；点击后在本编辑器内打开目标文档并滚动到对应标题，外部链接仍在新标签打开。
- 预览渲染基于 markdown-it 15（完整 CommonMark + GFM 表格/删除线，内置 GFM 任务列表插件），第三方脚本按「各自库名 + 各自版本」分目录放在 `lib/{库名}/{版本}/`（markdown-it 15.0.3 MIT 在 `lib/markdown-it/15.0.3/`，任务列表插件 2.1.1 ISC 在 `lib/markdown-it-task-lists/2.1.1/`），无需构建步骤。要加脚注、emoji、目录等扩展：把插件 UMD 放到以插件自身命名的版本目录并在 `pages/markdown.html` 引入，再调用 `MarkdownTool.registerMarkdownPlugin(function () { return window.<插件全局名>; }, options)` 注册。相对路径改写挂在 `link_open` / `image` 渲染规则上，只改输出 HTML，源文件不被改写。
- 右侧大纲来自当前文档的标题，点击可跳转；预览中标题 id 与大纲一一对应。
- 附件规则：上传到当前 md 文件同级的 `assets/` 目录，文件名为 `yyyyMMdd_HHmmss` + 原扩展名；若目标文件已存在则直接报错，不覆盖、不改名。预览中点击 `[文字](assets/...)` 形式的附件链接时，下载文件名取链接文字（自动补原扩展名），而不是接口名 `asset`。
- 后端接口（`/api/md/*`）实现在 `server/markdown_api.py`，由 `server/duck_server.py` 注册；仅允许本机访问。其中 `/api/md/raw` 负责读取图片、文本与二进制文件，`/api/md/stat` 用于判断统一的 `path` 参数是目录还是文件。根目录的 `duck-server.py` 只是兼容入口（转发到 `server/duck_server.py`），`duck-web-tools.py` 的启动方式不变。

