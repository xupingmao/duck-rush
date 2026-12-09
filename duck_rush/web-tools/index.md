# 工具中心

功能：工具中心，用于展示所有可用的工具。

# 布局

左右布局
- 左侧：二级导航栏
  - 一级菜单：包含图标和文字
  - 一级菜单可以展开二级菜单
  - 二级菜单可以是单个工具，也可以是Tabs+多个工具
  - 最底部是一个展开/收起图标，用于展开和收起左侧菜单
- 右侧：
    - 工具标题栏
        - 工具栏右侧展示按钮“新Tab页打开”
        - 如果是单个工具，展示工具名称
        - 如果是Tabs+多个工具，展示Tabs导航
    - 工具iframe页面
        - 展示工具的具体功能页面
        - 宽度100%，高度100%

# 功能实现

- 功能实现文件 `./index.html`
- 配置文件 `./js/index.config.js`
- JavaScript实现文件 `./js/index.js`

约束条件
- 不依赖任何外部库

# 示例

菜单数据示例

```javascript
const menuConfig = [
    {
        id: 'home',
        name: '首页',
        icon: '🏠',
        tabs: [
            {
                id: 'tool-index',
                name: '工具索引',
                url: 'index.html',
                description: '查看和搜索所有 Web 工具列表。'
            },
            {
                id: 'tool-hub',
                name: '网址导航',
                url: 'pages/nav/tool-hub.html',
                description: "集成了各种 Web 工具的综合管理界面，支持分类浏览和快速访问。"
            },
        ],
        comment: '首页与导航合并为一级菜单，通过 Tabs 切换'
    },
    {
        id: 'development',
        name: '开发工具',
        icon: '💻',
        comment: '二级菜单+Tabs导航',
        children: [
            {
                id: 'text-split',
                name: '文本转换工具',
                url: 'pages/text/text-convert.html',
                description: "用于将长文本转换为不同格式的工具，方便阅读和处理。"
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
        ]
    }
]
```