# 日历工具（Duck日历）

Web 界面与 `duck-calendar` CLI 共享同一份 SQLite 日程数据，通过 WSGI 接口读写，
在 CLI 中添加/修改/删除的日程会立即反映到页面，反之亦然。

# 布局

左右布局，左侧展示日历，右侧展示选中日期的日程与当月事件详情；日程的新增与编辑统一通过弹窗完成。

## 左侧布局
- 第一行：日历导航栏
   - 左侧展示当前的年份和月份，支持通过 select 组件切换年份和月份
   - 右侧展示按钮组，包括“上个月”、“本月”、“下个月”
- 第二行：日历表格
    - 展示当前月的日期（周日起始）
    - 标记当前日期与选中日期
    - 如果当日有日程，展示最多 2 条日程的时间与标题，超出显示“等 N 条”；点击单条日程可直接打开编辑弹窗

## 右侧布局
- 顶部显示当前选中日期与当日日程快捷标签（含“＋ 在 YYYY-MM-DD 新建”），点击标签打开编辑弹窗
- 下方展示 Tabs
   - 展示“当月事件”、“JSON”两个选项卡，默认选中“当月事件”
- 对于当月事件
   - 展示当月所有事件的列表，按日期、时间、ID 升序排列
   - 每个事件第一行展示 `#ID 日期 时间` 与“编辑”“删除”按钮；点击“编辑”打开编辑弹窗
   - 第二行展示标题、地点与说明
- 对于 JSON 选项卡
   - 展示当月所有事件的格式化 JSON 字符串（与后端返回结构一致）

## 编辑弹窗
- 顶部“＋ 新建日程”按钮或右侧“＋ 在 YYYY-MM-DD 新建”打开新增弹窗；点击日历日程、当日标签或列表“编辑”打开编辑弹窗
- 表单字段：日期（YYYY-MM-DD）、时间（HH:MM，可选）、标题、地点（可选）、说明（可选）
- 底部“取消”/“添加日程”（或“更新日程”）按钮；支持点击遮罩、右上角 × 或 Esc 关闭

# 功能实现

- 页面：`./calendar.html`，样式 `../../css/calendar.css`，交互 `../../js/calendar.js`
- 后端接口：`../../wsgi/calendar_api.py`（路径 `/api/wsgi/calendar_api.py`，对外 API 路径 `/api/calendar`），
  数据层 `duck_utils/server/calendar_util.py`，数据库默认位于
  `~/.duck-rush/data/duck-calendar/calendar.db`（环境变量 `DUCK_CALENDAR_DB` 可覆盖）
- 页面通过 `../../js/cgi-api.js` 调用接口：
   - `GET /api/calendar?year=YYYY&month=M` 查询当月日程（也支持 `date`、`id`、`upcoming`、`all`）
   - `POST /api/calendar` 新增日程
   - `PATCH /api/calendar` 更新日程
   - `DELETE /api/calendar?id=<id>` 删除日程
- 不使用原生的 alert/confirm/prompt 弹窗，使用自定义弹窗/toast/confirm 组件
- 配色方案：
   - 背景颜色：#f5f5f5
   - 文字颜色：#333
   - 按钮颜色：#4285f4
   - 星期背景颜色：#eee
- 添加/更新成功后的提示使用 toast，删除动作使用自定义 confirm 确认后执行
- HTML 标题展示“Duck日历”
- 支持工具中心明暗主题联动；需要以 HTTP 模式启动（`duck-calendar web` 或 `duck-web-tools.py`）

约束条件
- 不依赖任何外部库
- 使用 ES6 语法实现
- 日程数据不再使用 localStorage，统一由后端 SQLite 存储
