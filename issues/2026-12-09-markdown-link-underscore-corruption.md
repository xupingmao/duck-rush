# Markdown 链接 URL 含多处下划线时打不开

- 状态：已修复
- 日期：2026-12-09
- 影响范围：`duck_rush/web-tools/js/markdown.js` 的 `renderInline`（预览中的 Markdown 链接）

## 现象

打开 `personal-data-system/data/short-dramas/INDEX.md` 后，点击表格里的 `[index.md](SD_0001/index.md)` 报错：

```
Markdown 文件不存在: C:\workspace\00-myprojects\personal-data-system\data\short-dramas\SD<\em>0001\index.md
```

## 复现

链接目标同时出现在路径和目录参数里，且包含下划线，例如 `SD_0001/index.md`：

```markdown
| `SD_0001` | [index.md](SD_0001/index.md) |
```

渲染后的 `href` 中 `SD_0001` 出现两次。

## 原因

`renderInline` 的处理顺序有问题：

1. 先把链接替换成完整的 `<a href="...">...</a>`；
2. 再对整段字符串执行强调语法的正则。

强调规则 `(^|[^_])_([^_\n]+)_` 把 href 里两个 `SD_0001` 的下划线当成一对斜体标记，在 URL 中间插入了 `<em>`，导致路径变成 `SD<em>0001/index.md`，服务端自然找不到文件。

## 修复

把行内代码、图片、链接先整体占位（`hold()`），强调规则 `applyEmphasis()` 只作用于普通文本和链接文字，最后统一还原占位符。URL 中的 `_`、`*` 等符号不再参与强调匹配。

回归测试：`duck_rush/web-tools/js/markdown.test.js` 增加含下划线链接、行内代码下划线、普通 `_斜体_` 三项断言。

## 验证

- 用问题中的原始 URL（含反斜杠路径和 `mode=preview`）做真实浏览器验证：首个链接 href 完整，点击后成功打开 `SD_0001/index.md`，无页面错误。
- JS 单测 55 项通过；web-tools 全量测试 11/11、mypy 均无问题。
