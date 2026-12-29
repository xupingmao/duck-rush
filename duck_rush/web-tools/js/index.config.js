// 导航菜单配置
const menuConfig = [
    {
        id: 'home',
        name: '首页',
        icon: '🏠',
        description: '查看和搜索工具列表',
        tabs: [
            {
                id: 'tool-index',
                name: '工具索引',
                url: 'pages/home.html',
                description: "查看和搜索所有 Web 工具列表。"
            },
            {
                id: 'tool-hub',
                name: '网址导航',
                url: 'pages/nav/tool-hub.html',
                description: "集成了各种 Web 工具的综合管理界面，支持分类浏览和快速访问。"
            },
            {
                id: 'web-tool-panel',
                name: '工具面板',
                url: 'pages/nav/web-tool-panel.html',
                description: "提供标签页管理功能的 Web 工具面板，方便在多个工具之间快速切换。",
                target: "_blank"
            },
            {
                id: 'awesome-projects',
                name: 'awesome项目',
                url: 'pages/projects/awesome-projects.html',
                description: "用于awsome项目导航"
            }
        ]
    },
    {
        id: "text-tools",
        name: "文本工具",
        icon: "📄",
        tabs: [
            {
                id: 'text-split',
                name: '文本转换工具',
                url: 'pages/text/text-convert.html',
                description: "用于将长文本转换为不同格式的工具，方便阅读和处理。"
            },
            {
                id: "text-shell",
                name: "文本shell工具",
                url: "pages/text/text-shell.html",
                description: "用于使用shell工具处理文本"
            },
            {
                id: "text-codec",
                name: "文本编解码",
                url: "pages/text/text-codec.html",
                description: "常见的文本编解码工具，支持 URL、Base64、HTML实体、Unicode 转义、十六进制与 JSON 转义，按 UTF-8 正确处理中文与 emoji，纯前端离线可用。"
            },
            {
                id: "text-diff",
                name: "文本Diff对比",
                url: "pages/text/text-diff.html",
                description: "按行对比两段文本的差异，基于 jsdiff 算法高亮新增、删除与相同行，支持忽略首尾空白、忽略大小写与仅显示差异。"
            }
        ]
    },
    {
        id: 'json-formatter',
        name: 'JSON工具',
        tabs: [
            {
                id: 'json-formatter',
                name: '格式化提取',
                url: 'pages/json.html',
                description: "用于格式化 JSON 并按树形展开折叠节点、按路径提取字段的工具，支持 $ 前缀、数组下标、* 通配与正则过滤。"
            },
            {
                id: 'json-diff',
                name: 'Diff对比',
                url: 'pages/json/json-diff.html',
                description: "用于对比两份 JSON 数据的差异，高亮新增、删除与修改的字段。"
            }
        ],
        description: "用于格式化、提取和验证 JSON 数据的工具，方便阅读和处理。"
    },
    {
        id: 'scripts',
        name: '运行脚本',
        icon: '📜',
        tabs: [
            {
                id: 'run-js',
                name: 'JavaScript',
                url: 'pages/scripts/scripts.html?lang=js',
                description: "三栏脚本工作台：文件列表、CodeMirror 编辑器与 HTML 输出，JavaScript 由浏览器原生执行。"
            },
            {
                id: 'run-python',
                name: 'Python',
                url: 'pages/scripts/scripts.html?lang=python',
                description: "三栏脚本工作台：文件列表、CodeMirror 编辑器与 HTML 输出，Python 由 Web 服务器当前解释器执行。"
            },
            {
                id: 'run-lua',
                name: 'Lua',
                url: 'pages/scripts/scripts.html?lang=lua',
                description: "三栏脚本工作台：文件列表、CodeMirror 编辑器与 HTML 输出，Lua 由服务端 lupa 引擎执行。"
            }
        ]
    },
    {
        id: 'timestamp-tool',
        name: '时间戳工具',
        url: 'pages/timestamp.html',
        icon: "🕘",
        description: "用于转换和操作时间戳的工具，方便时间计算和显示。"
    },
    {
        id: 'uuid-tool',
        name: 'UUID 生成器',
        url: 'pages/uuid.html',
        icon: "🆔",
        description: "生成与解析 UUID：支持 v1/v3/v4/v5/v7、多种输出格式、命名空间命名与批量校验，与 duck-uuid CLI 共用核心。需要以 HTTP 模式启动。"
    },
    {
        id: 'barcode-tool',
        name: '条码生成器',
        icon: "🔳",
        url: 'pages/barcode.html',
        description: "生成二维码（QR Code）与一维条码：支持纠错级别、11 种一维码制、PNG/SVG 导出、自定义颜色与缩放静区，与 duck-code CLI 共用核心。需要以 HTTP 模式启动。"
    },
    {
        id: 'pass-manager',
        name: '账号密码管理',
        icon: "🔐",
        url: 'pages/pass.html',
        description: "口令加密的账号密码保险箱：录入网站/账号/密码/注册时间/标签/备注，查看密码自动记录访问日志并统计使用频率，与 duck-pass CLI 共享加密数据。需要以 HTTP 模式启动。"
    },
    {
        id: 'calculator',
        name: '计算器',
        icon: "🔢",
        tabs: [
            {
                id: "math-calculator",
                name: "数学计算器",
                url: "pages/calculator/math-calculator.html",
                description: "用于进行基本数学计算的工具，支持加、减、乘、除等操作。"
            },
            {
                id: 'investment-calculator',
                name: '投资计算器',
                url: 'pages/calculator/investment-calculator.html',
                description: "基于长期投资和储蓄的财务规划工具，帮助您预测未来财务状况。"
            },
            {
                id: 'portfolio-calculator',
                name: '组合计算器',
                url: 'pages/calculator/portfolio-calculator.html',
                description: "基于组合资产和利率的财务规划工具，帮助您预测未来财务状况。"
            },
            {
                id: 'calorie-calculator',
                name: '卡路里计算器',
                url: 'pages/calculator/calorie-calculator.html',
                description: "用于计算食物热量的工具，帮助您管理和控制饮食。"
            }
        ]
    },
    {
        id: "img-tools",
        icon: "🖼️",
        name: "图片工具",
        description: "图片处理与设计辅助工具，包括对比、像素绘制、拼接与 Emoji 选择。",
        tabs: [
            {
                id: "img-diff",
                name: "图片diff",
                description: "图片像素对比工具",
                url: "pages/image-diff.html"
            },
            {
                id: "pixel-editor",
                name: "像素编辑器",
                description: "在画布上绘制像素画，支持铅笔/橡皮/填充/取色、网格、撤销重做、缩放，并导出 PNG 或 JSON",
                url: "pages/pixel-editor.html"
            },
            {
                id: "svg-editor",
                name: "SVG 编辑器",
                description: "可视化编辑矢量图形：矩形/椭圆/直线/画笔/多边形/文本、图层与属性面板、缩放平移、网格吸附、撤销重做、SVG 源码编辑与 SVG/PNG 导出，纯前端离线可用。",
                url: "pages/svg-editor.html"
            },
            {
                id: "image-stitch",
                name: "图片拼接",
                description: "将多张图片横向/纵向/网格拼接成一张大图，支持间距、对齐、统一尺寸、背景色与 PNG/JPEG 导出",
                url: "pages/image-stitch.html"
            },
            {
                id: "emoji",
                name: "Emoji 选择器",
                description: "用于选择和复制 Emoji 字符的工具，方便在设计中使用。",
                url: "pages/emoji.html"
            }
        ]
    },
    {
        id: 'examples',
        name: '组件示例',
        url: 'pages/examples/index.html',
        description: "包含常用脚本示例的工具，帮助您快速上手。",
        tabs: [
            {
                id: 'examples-index',
                name: '介绍',
                url: 'pages/examples/index.html',
                description: "包含常用脚本示例的工具，帮助您快速上手。"
            },
            {
                id: 'example-tabs',
                name: 'tab组件',
                url: 'pages/examples/tabs.html',
                description: "包含常用脚本示例的工具，帮助您快速上手。"
            }
        ]
    },
    {
        id: "markdown",
        name: "Markdown 编辑器",
        icon: "📝",
        url: "pages/markdown.html",
        description: "三栏 Markdown 编辑器：左侧文件目录，中间编辑/预览，右侧大纲；附件上传到 md 同级 assets 目录。需要以 --http 模式启动工具中心。"
    },
    {
        id: "file-browser",
        name: "文件浏览器",
        icon: "📂",
        url: "pages/file-browser.html",
        description: "通用本机文件浏览器：复用目录栏组件，支持多格式预览（图片、音视频、PDF、Markdown、JSON、CSV、HTML、代码与二进制）与文本文件编辑保存。需要以 HTTP 模式启动。"
    },
    {
        id: "calendar",
        name: "日历",
        icon: "📅",
        url: "pages/calendar/calendar.html",
        description: "月历视图管理日程，支持新增/编辑/删除与 JSON 查看；与 duck-calendar CLI 共享 SQLite 数据。需要以 HTTP 模式启动。"
    },
    {
        id: "todo",
        name: "待办清单",
        icon: "✅",
        url: "pages/todo/pc.html",
        description: "三栏 Todo 管理（项目 / 任务 / 评论），基于 WSGI 接口与 duck-todo CLI 共享数据；支持移动端切换与深浅主题。需要以 HTTP 模式启动。"
    },
    {
        id: "remind",
        name: "提醒事项",
        icon: "⏰",
        url: "pages/remind.html",
        description: "基于 WSGI 接口的提醒事项，支持增删改查、到期倒计时与浏览器通知；与 duck-remind CLI / 守护进程共享数据。需要以 HTTP 模式启动。"
    },
    {
        id: "git-workbench",
        name: "Git 工作台",
        icon: "🌿",
        url: "pages/git.html",
        description: "可视化查看工作区状态、提交历史、分支、标签与文件 diff，并管理 git config，与 duck-git CLI 共享核心。需要以 HTTP 模式启动。",
        tabs: [
            {
                id: "git-workbench-main",
                name: "Git 工作台",
                url: "pages/git.html",
                description: "可视化查看工作区状态、提交历史、分支、标签与文件 diff，支持暂存/提交/拉取/推送等常用操作，与 duck-git CLI 共享核心。需要以 HTTP 模式启动。"
            },
            {
                id: "git-config",
                name: "Git 配置",
                url: "pages/git-config.html",
                description: "可视化管理 global/local/system 级 git config：常用设置快捷编辑、配置项增删改查、生效链与来源查看、原始配置文件语法校验保存与自动备份。需要以 HTTP 模式启动。"
            }
        ]
    },
    {
        id: "network",
        name: "网络工具",
        icon: "🌐",
        url: "pages/curl.html",
        description: "curl 请求调试器：支持方法、请求头、查询参数、JSON/表单请求体、Basic Auth、重定向跟随与响应查看，与 duck-curl CLI 共享核心。需要以 HTTP 模式启动。"
    },
    {
        id: "clip-history",
        name: "剪贴板历史",
        icon: "📋",
        url: "pages/clip.html",
        description: "查看、搜索、固定与回写剪贴板历史：由 duck-clip 守护进程定时采集系统剪贴板文本，与 CLI 共用 SQLite 历史库。需要以 HTTP 模式启动。"
    },
    {
        id: "cron",
        name: "定时任务",
        icon: "⏱️",
        url: "pages/cron.html",
        description: "统一管理定时任务：支持 5 段 cron 与 @every 间隔表达式，创建/编辑/启停/立即执行、查看执行输出，由 duck-cron 守护进程调度。需要以 HTTP 模式启动。"
    },
    {
        id: "worker-pool",
        name: "Worker 池",
        icon: "🧩",
        url: "pages/pool.html",
        description: "查看与动态调整 HTTP 服务器的 WSGI worker 池：槽位状态、缓存统计、空闲回收、重启与运行参数配置，与 duck-pool CLI 共用后端。需要以 HTTP 模式启动。"
    },
    {
        id: "csv-editor",
        name: "CSV 编辑器",
        icon: "📊",
        url: "pages/csv.html",
        description: "查看与编辑本机 CSV / TSV 文件：单元格编辑、行列增删、编码与分隔符识别、搜索过滤与导出，与 duck-csv CLI 共用后端。需要以 HTTP 模式启动。"
    },
    {
        id: "sqlite-workbench",
        name: "SQLite 工作台",
        icon: "🗃️",
        url: "pages/sqlite.html",
        description: "可视化操作本机 SQLite 数据库：目录浏览、表结构与索引查看、分页数据增删改、受控 SQL 执行与 CSV 导出，仅本机访问。需要以 HTTP 模式启动。"
    },
    {
        id: "userdata",
        name: "用户数据管理",
        icon: "🗂️",
        url: "pages/userdata.html",
        description: "管理 ~/.duck-rush/data 下各命令的用户数据：概览统计、目录浏览、内容预览与编辑、搜索、ZIP 备份恢复与受控删除，与 duck-userdata CLI 共用后端。需要以 HTTP 模式启动。"
    },
    {
        id: "leveldb",
        name: "LevelDB 浏览器",
        icon: "🗄️",
        url: "pages/leveldb.html",
        description: "浏览与编辑本机 LevelDB 数据库：目录选择、前缀与正则筛选、分页、键值增删改、HEX 与多编码查看，基于 duck_leveldb。需要以 HTTP 模式启动。"
    },
    {
        id: "dict",
        name: "字典",
        icon: "📖",
        url: "pages/dict.html",
        description: "字典与生词本管理，与 duck-dict / duck-vocab CLI 共享 JSONL 数据。需要以 HTTP 模式启动。",
        tabs: [
            {
                id: "dict-kv",
                name: "键值字典",
                url: "pages/dict.html",
                description: "查看与编辑 duck-dict 键值字典：按 key 正则/子串搜索、值的追加/覆盖/单行编辑、重命名与删除，与 duck-dict CLI 共享 JSONL 数据。需要以 HTTP 模式启动。"
            },
            {
                id: "vocab",
                name: "生词本",
                url: "pages/vocab.html",
                description: "管理 duck-vocab 生词：关键词/标签/掌握状态筛选、词条增删改、标记掌握与自测复习，与 duck-vocab CLI 共享 JSONL 数据。需要以 HTTP 模式启动。"
            }
        ]
    },
    {
        id: "fav",
        name: "文件收藏夹",
        icon: "⭐",
        url: "pages/fav.html",
        description: "查看与管理 duck-fav 收藏的文件和目录：批量添加、路径搜索与类型筛选、打开/复制路径、跳转文件浏览器预览或 Web 终端打开收藏文件夹、删除与清空，与 duck-fav CLI 共享 JSONL 数据。需要以 HTTP 模式启动。"
    },
    {
        id: "terminal",
        name: "Web 终端",
        icon: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 9l3 3-3 3"/><path d="M12 15h5"/></svg>',
        url: "pages/terminal.html",
        description: "基于 xterm.js 的交互式本机终端：支持 cmd / PowerShell / bash、明暗主题、字号与窗口自适应、多会话恢复，仅本机访问。需要以 HTTP 模式启动。"
    },
    {
        id: "settings",
        name: "设置",
        "tabs": [
            {
                id: 'localstorage-manager',
                name: '本地存储管理',
                url: 'pages/localstorage-manager.html',
                description: "用于管理浏览器LocalStorage数据的工具，支持添加、编辑、删除、清空和导入/导出操作。"
            },
            {
                id: 'install-user-scripts',
                name: '安装油猴脚本',
                url: 'pages/install-user-scripts.html',
                description: "帮助您安装和管理用户脚本，提升浏览器功能。"
            }
        ]
    },
];
