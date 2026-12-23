# Alfred 与 uTools 高频工具整理

> 范围：两者的**内置高频能力** + **社区/官方市场上最常装的插件与 Workflows**，按「每天真会用到」筛选，而不是罗列全部几千个扩展。
> 时效：2026-12 依据 Alfred 官网、Alfred Gallery、uTools 官网必备插件页与高频场景专题整理；版本号、插件数量与价格以客户端/官网实时显示为准。

---

## 速览：定位差异

| 维度 | Alfred | uTools |
|---|---|---|
| 平台 | 仅 macOS | Windows / macOS / Linux |
| 核心形态 | 键盘流搜索框 + 列表 + Workflows 流水线 | 搜索框 + 小程序式插件页面 + 超级面板 + 悬浮球 |
| 高频强项 | 应用/文件模糊搜索、剪贴板历史、文本片段、自定义自动化 | 划词/截图工具箱、OCR、翻译、图片/PDF/文件批量处理 |
| 扩展机制 | Powerpack + Workflows（可视化节点/脚本，Gallery 审核签名） | 插件市场（数千款，UPXS 签名；另有快捷命令、AI 生成应用、MCP） |
| 定价 | 核心免费；Powerpack 一次性买断（约 £34/$34，Mega 约 £59/$59 含永久升级） | 基础与多数插件免费；部分插件高级功能需超能会员 |
| 中文/本土化 | 相对弱，靠社区工作流（有道翻译等）补强 | 原生中文界面 + 国内直连 + 本土化插件最全 |

**一句话选择**：Mac 键盘流与深度自动化选 Alfred；Windows/跨平台、中文办公与随手小工具选 uTools；Mac 上两者可以共存互补。

---

## 一、Alfred 高频工具

### 1.1 内置功能（最常按的那几个）

**免费版即可用**

| 功能 | 高频用法 |
|---|---|
| Find Apps & Files | 输入部分文件名即时命中，排序随使用习惯学习；`Shift` Quick Look 预览不打开 |
| Web Search / Custom Searches | 30+ 默认站点；自定义关键词如 `gh`、`wiki` 直达站内搜索 |
| Calculator | 搜索框直接算，结果一键复制 |
| Spell & Define | `define` / `spell` 查词、拼写检查 |
| System Commands | 睡眠、锁屏、清废纸篓、屏保 |
| Large Type | 手机号/验证码/口令放大上屏 |
| Query History / Recent Documents / Contacts | 找回刚输过的查询、最近文档、通讯录联系人 |

**Powerpack 解锁（付费后真正的高频核心）**

| 功能 | 高频用法 |
|---|---|
| **Clipboard History** | 搜历史复制内容：文本、图片、文件路径、hex 色值（自动识别并预览颜色） |
| **Snippets** | 缩写自动展开成常用文本、邮箱、代码片段、回复模板 |
| **File Navigation / File Buffer** | 全键盘浏览目录、批量移动/复制/在 Finder 中显示 |
| **Universal Actions** | 对选中文本/文件/URL 执行内置或自定义动作 |
| **Hotkeys** | 一键唤出指定应用、文件夹或自动化 |
| **Workflows / Automation Tasks** | 可视化节点串联触发器、过滤器与脚本；不写代码也能搭自动化 |
| **Alfred UI / Text View / Grid View** | Alfred 5.5+ 的脚本化 Markdown 文本窗与缩略图网格；Alfred 6 的 JSON 驱动原生 UI 工具包 |
| **Query History（扩展）** | 新版扩展的历史记录能力；另有主题、设置云同步、1Password 集成 |

### 1.2 高频 Workflows（Gallery / 社区）

| 类别 | 代表工作流 | 做什么 |
|---|---|---|
| 开发文档 | Search ALL the Docs / DevDocs（`alfred-devdocs`） | 一处搜遍 devdocs.io 与各 API 文档；`HTML Element Finder`、`Howdoi` 查代码答案 |
| 翻译查词 | 有道翻译（`whyliam.workflows.youdao`、`YoudaoTranslator`）、DeepL / Google Translate | `yd` 中英互译、查词与历史；中文用户装机率最高的一类 |
| AI | ChatGPT / DALL-E（官方）、Writing Assistant | 搜索框内问答、生图、纠错改写 |
| 开发工具 | `alfred-jetbrains`、Hash / 编码工具、`AJTools`、`CodeVar` | 打开 JetBrains 项目、时间戳/哈希/base64、中文转英文变量名 |
| GitHub / 工作流 | `ghs` / `gls` 搜 GitHub/GitLab、浏览器历史搜索 `bh`、Terminal ↔ Finder 切换 | 高频「搜索 + 跳转」组合 |
| 设计素材 | Placeholder Images、Lorem ipsum、Optimize Images / TinyPNG、Color Picker、Icon Generator | 占位图、假文、压缩图片、取色、emoji/SF Symbols 生成图标 |
| 效率杂项 | 字数统计、Power Thesaurus / WordReference、Shortcuts、1Password、Wolfram Alpha、窗口管理 | 统计选中文本、词典、运行 macOS 快捷指令、切换深色模式 |

> 获取渠道：优先 **Alfred Gallery**（自动+人工安全检查、签名公证），进阶去 Alfred Forum 与 GitHub（`alfred5-awesome-workflow`、`learn-anything/alfred-workflows` 等合集）。写工作流可用 `alfy`（JS）/ `awgo`（Go）框架。

---

## 二、uTools 高频工具

### 2.1 内置高频能力（免费）

| 功能 | 高频用法 |
|---|---|
| **全局唤出 + 万能搜索** | 默认 `Alt+Space`；搜应用、文件、插件、书签；粘贴文件路径或拖入文件自动匹配可处理它的插件 |
| **超级面板** | 长按鼠标右键，按选中的文本/图片/文件/窗口匹配动作（翻译、OCR、重命名、搜索）；可拖拽排序、分组、绑快捷键；新版默认关闭，需在「设置 → 超级面板」开启 |
| **英文快速翻译** | 超级面板中开启后，选中英文即弹出翻译，双击复制 |
| **悬浮球** | 点击唤出、拖文件进来、长按截图，鼠标党入口 |
| **截图与截图悬浮** | 框选/窗口截图，截图置顶在桌面做信息比对，入口直达 OCR/表格/公式识别 |
| 取色、扫码、录屏、锁屏、显示桌面 | 系统级随手小工具 |
| 关键字固定 / `utools://` 协议 | 把常用插件指令固定到搜索框或超级面板 |

### 2.2 官方「必备插件」与高频插件

**第一梯队：官方必备清单（装机率最高）**

| 插件 | 高频用途 |
|---|---|
| **本地搜索**（Win，基于 Everything）/ **文件搜索**（Mac 第三方） | `ss` 搜全盘文件 + 预览，结果可直接拖到其他窗口 |
| **剪贴板** | 历史查找、合并复制（`Shift` 多选）、悬浮中转 |
| **OCR 文字识别** | 提取图片/截图中的文字、表格、公式；超级面板里「截图表格识别」一步到位 |
| **聚合翻译** | 一次输入对照多个翻译引擎结果；划词翻译配合超级面板 |
| **图片批量处理** | 压缩、格式转换、改尺寸、水印、裁剪、合并为图片/PDF/动图 |
| **PDF 处理** | 压缩、合并、拆分、水印、转 Word/PPT/Excel、提取图片 |
| **批量重命名** | 工业级复杂规则批量重命名，也支持 AI 重命名 |
| **网页快开** | 像启动应用一样打开常用网站，并支持「百度搜索 + 关键词」直达 |
| **计算稿纸** | 实时计算并像稿纸一样逐行记录过程 |
| **Markdown 笔记** | 实时预览、导出 MD/HTML/PDF/图片 |
| **备忘快贴** | 收藏常用文本/代码/图片，一键粘贴（近似 Alfred Snippets） |
| **录屏助手 / 视频批量处理** | 全屏/窗口/区域录制；视频压缩、裁剪、转码 |
| **ToDo 待办 / 发票处理** | 待办+桌面便签+番茄钟；电子发票合并、提取信息、自动归档 |

**第二梯队：开发者与进阶高频**

| 场景 | 插件 / 能力 |
|---|---|
| 编码与数据 | JSON 编辑器、正则编辑器、编码小助手（时间戳 / base64 / URL / 哈希 / UUID / 进制）、颜色助手、二维码助手 |
| 自动化 | **快捷命令**（可视化拖拽 + Python/JS/Shell 脚本）、hosts 切换、uTools 开发者工具、浏览器书签搜索 |
| 文本片段与协作 | 超级文本片段（支持动态占位符）、密码管理器（官方开源）、FileShare 局域网传文件 |
| AI | AI 助手（多模型对话）、AI 图像处理（抠图/扩图/修复）、**AI 生成应用（Vibe Coding）**、本地 MCP 服务供 Agent 调用已装插件 |

> 插件市场总数官方不同页面标注 3000+ / 5289+ / 6143+，以客户端内为准；务必在客户端官方市场安装（UPXS 签名），不要装第三方来源包。

---

## 三、同一需求对照表（快速映射）

| 高频需求 | Alfred 做法 | uTools 做法 |
|---|---|---|
| 启动应用 / 搜文件 | 主搜索框（免费）；`Shift` Quick Look | 主搜索框；本地搜索 `ss` + 拖拽文件 |
| 找回复制过的内容 | Clipboard History（Powerpack） | 「剪贴板」插件 |
| 常用文本/代码秒输 | Snippets（Powerpack） | 「备忘快贴」/「超级文本片段」 |
| 划词翻译 / 查词 | 有道 / DeepL Workflow | 超级面板「英文快速翻译」/「聚合翻译」 |
| 截图与识别 | 系统截图 + 相关 Workflow | 内置截图悬浮 + 「OCR 文字识别」/「截图表格识别」 |
| 图片 / PDF / 批量重命名 | 对应 Gallery Workflow | 官方「图片批量处理」「PDF 处理」「批量重命名」 |
| 计算 | 主搜索框直接算 | 主搜索框 /「计算稿纸」 |
| 自动化流水线 | Workflows / Automation Tasks（最强） | 快捷命令（拖拽 + 脚本） |
| AI 能力 | 官方/社区 ChatGPT Workflow | 原生「AI 助手」、AI 生成应用、MCP 连接 |

---

## 四、最小可用安装清单（别一次装几十个）

**Alfred（Mac，建议先买 Powerpack）**
1. 内置：文件搜索（`Shift` 预览）、Clipboard History、Snippets、自定义 Web Search 关键词
2. Workflows：`Search ALL the Docs`、有道翻译（`yd`）、`alfred-jetbrains` 或 Terminal↔Finder、Hash/IP 工具、ChatGPT

**uTools（Windows / 多系统）**
1. 必装 5 个：本地搜索、剪贴板、OCR 文字识别、聚合翻译、网页快开
2. 按需加：图片批量处理、PDF 处理、批量重命名、计算稿纸、备忘快贴、编码小助手、快捷命令、AI 助手

**两者共存时**：Alfred 负责键盘流、文件搜索与多步自动化；uTools 负责中文小工具全家桶、超级面板与批量文件处理，二者不冲突。

**结合本仓库（duck-rush）**：uTools 的「快捷命令」可直接调用 `~/.duck-rush/bin/` 下的命令包装器；Alfred Workflow 的 Run Script 节点同样能调用这些命令，把常用 `duck-*` 工具挂到全局热键或关键词上。

---

## 五、避坑提示

1. 先只装每天真用的 3–5 个，插件/工作流过多会拖慢搜索框并造成选择困难。
2. uTools 新版超级面板默认关闭，想用划词/右键动作需手动开启并配置屏蔽应用。
3. Alfred 新手从 Gallery 装现成工作流改参数入手，比一上来手写脚本省力；注意只装签名/审核过的来源。
4. 付费前先吃透免费能力：Alfred 一次买断无订阅；uTools 仅对确实需要的付费插件能力开会员。

---

## 参考来源

- Alfred 官网与 Powerpack：<https://www.alfredapp.com/>、<https://www.alfredapp.com/help/why-choose-alfred/>
- Alfred 官方工作流文章：<https://www.alfredapp.com/blog/tips-and-tricks/workflows-for-design-and-development/>、Alfred 6 公告：<https://www.alfredapp.com/blog/announcements/alfred-6-is-here/>
- Alfred 定价追踪：<https://toolradar.com/tools/alfred/pricing>
- uTools 必备插件：<https://www.u-tools.cn/plugins/>、高频场景专题：<https://u.tools/plugins/topic/33/>、超级面板专题：<https://www.u-tools.cn/plugins/topic/44>
- 启动器横评：<https://lifeclass.com.cn/launcher-compare/>
