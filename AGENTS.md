# duck-rush (冲鸭) — 项目指南

## 快速开始

```bash
python install.py    # 安装全部工具（装依赖 → sdist install → 生成包装脚本 → 收集命令索引）
```

## 项目结构

- `duck_rush/` — 主源码包，约110+个独立CLI脚本，按领域分目录
- `duck_rush/duck.py` — CLI入口，按名称匹配并执行各脚本
- `duck_rush/web-tools/` — 独立Web工具中心，入口 `index.html`
- `duck_rush/gui-tools/floatbar/` — tkinter浮动工具栏
- `duck_utils/` — 独立共享工具包（`fs_util`、`os_util`、`server/` 等），由 `install.py` 安装到本地，脚本通过 `import duck_utils` 使用
  - **服务器相关代码全部在 `duck_utils/server/`**：`webserver_util`（HTTP + 路由）、`cgi_util`（CGI 协议）、`wsgi_util`（WSGI 适配）、`cgi_worker_pool`（worker 池）、`command_cgi_util`（命令执行）、`server_launcher`（启动/停止）、`markdown_util` + `markdown_api` + `scripts_api` + `duck_server`（web-tools 业务）、`cgibin/`（兼容入口）。新代码统一用 `from duck_utils.server.<模块> import ...`；`duck_utils.<模块>` 旧路径仅为薄转发别名，勿在新代码中使用
- `scripts/` — 开发运维脚本：`run_tests.py`（统一测试入口）、`update_duck_utils.py`（更新已安装的 duck_utils）
- `config/requirements.txt` — Python依赖（termcolor, fire, chardet, xlwt, xlrd）
- `install.py` — 构建/安装编排脚本（**无其他构建系统**）
- `lib/` — 第三方库
- `data/` — 运行时生成（命令索引、简介缓存等），已gitignore
- `~/.duck-rush/` — 用户级安装根目录（跨平台统一，不在仓库内）：
  - `bin/` — 各命令的包装脚本（Windows: `*.bat`；Unix: 无扩展名），**已加入 PATH**，直接以命令名调用
  - `data/` — 命令运行时数据存储根目录；每个命令的数据放在 `data/{cmd}/` 子目录下（如 `data/duck-cat/`）
  - `duck.json` — 安装元数据（安装目录、bin/data 路径、Python 解释器路径等）
  - 命令需要持久化数据（缓存、状态文件等）时，统一用
    `duck_utils.os_util.get_command_data_dir("{cmd}")` 获取该命令专属目录，**不要**把数据写到仓库或临时目录

## 关键命令

| 命令 | 说明 |
|------|------|
| `python install.py` | 安装全部（pip install 依赖 → 安装 duck_utils 包 → 生成包装器 → 索引采集） |
| `python scripts/update_duck_utils.py` | 把最新 `duck_utils` 源码构建成 egg 并覆盖安装（含内容一致性校验） |
| `python scripts/update_duck_utils.py --check` | 只检查已安装 egg 是否为最新源码，不改动任何文件 |
| `python scripts/run_tests.py` | 运行全量测试（pytest + coverage，含 JS 的 node 测试） |
| `python duck_rush/duck.py list` | 列出所有已注册命令 |
| `python duck_rush/web-tools/duck-web-tools.py` | 启动Web工具（file:// 或 HTTP :8000） |

## 测试

- 所有自动化测试统一放在 `tests/` 下: Python 测试(`test_*.py`)在 `tests/python/`,
  JavaScript 测试(`*.test.js`)在 `tests/js/`; 被测代码仍在 `duck_rush/`、`duck_utils/`
- 测试通过统一的 `PROJECT_ROOT` 锚点定位源码: Python 用
  `os.path.join(PROJECT_ROOT, ...)`, JS 用 `path.resolve(PROJECT_ROOT, ...)`;
  不要依赖 `__file__`/`__dirname` 就近定位
- FloatBar GUI 含3个手动测试脚本：`gui-tools/floatbar/test_*.py`(人工测试, 不纳入自动化)
- `scripts/run_tests.py` 是**统一测试入口**: 自动发现 `tests/` 下的 Python 测试
  (`test_*.py`/`*_test.py`, 用 pytest 跑, 默认带 coverage 统计 `duck_rush`/`duck_utils`
  覆盖率)与 JavaScript 测试(`*.test.js`, 用 node 跑); 报告写入 `test-report.json`。
  常用参数: `<路径>` 只跑指定文件/目录、`-k EXPR` 过滤用例、`--no-js`/`--no-python`
  跳过某一类、`--no-coverage` 关覆盖率、`--html` 生成 HTML 报告(`htmlcov/`)、
  `--exclude DIR` 额外排除目录。
- 直接 `python tests/python/<脚本>` 或 `node tests/js/<脚本>` 执行单个测试文件

## 开发注意事项

- **WSGI worker 池 + 脚本热加载**：Web 服务器的脚本接口走标准 WSGI 协议——`web-tools/wsgi/**/*.py` 各自导出 `app(environ, start_response)`（由 `duck_utils/server/wsgi_util.py` 的 `make_app` 生成，业务 handler 的 `do_XXX(request)` 接口不变），URL 为 `/api/wsgi/<name>.py?<query>`，可建子目录（如 `/api/wsgi/group/name.py` 对应 `wsgi/group/name.py`）；旧的 `/api/cgi-bin/` 前缀仍兼容指向同一目录。服务器把请求转成 WSGI environ 交给常驻 worker 进程池（`duck_utils/server/cgi_worker_pool.py`）在进程内驱动 app，不再替换 stdin/stdout、不再解析 `Status:` 文本、不再 monkeypatch handler（实测端到端约 404ms → 16ms）。
  - **热加载**：每次请求比对脚本 `(mtime_ns, size)` 指纹，改文件后下次请求用 `importlib` 重新加载并替换缓存 app，无需重启服务；同脚本的 app 在 worker 内复用。
  - **闲置内存释放（真降 RSS）**：worker 空闲超过 `DUCK_CGI_SCRIPT_IDLE`（秒，默认 300）后由池主进程**终止该子进程**，OS 回收其全部内存（区别于进程内 `gc.collect()` 不归还 RSS）；下次请求自动重建 worker。缓存上限 `DUCK_CGI_SCRIPT_MAX`（默认 32）按最久未访问淘汰。
  - 超时或崩溃自动重建 worker。`pool.stats()` 可查看缓存条目/加载/重载/驱逐计数与存活 worker 数。设 `DUCK_CGI_POOL=0` 回退到每请求独立 CGI 子进程（脚本仍可独立运行：`python web-tools/wsgi/xxx.py`，走 `run_wsgi_cgi` 适配输出 CGI 文本）。worker 在第一次请求时才启动（spawn 预热）。
- **更新 duck_utils 安装态**：修改 `duck_utils/` 下源码后，已安装的命令仍会加载旧 egg。
  执行 `python scripts/update_duck_utils.py` 更新：它构建 egg 后**直接覆盖**同名文件（不删除旧 egg，
  避免安全策略拦截删除导致"看似安装成功但代码没更新"），并校验 import 来源与源码内容一致。
  常用参数：`--check` 只检查是否已最新、`--python PATH` 更新指定解释器、`--system` 同时更新系统 Python、
  `--dry-run` 只打印计划。
- **安装后入口**：每个 `.py` 脚本被包装为独立命令，统一安装到 `~/.duck-rush/bin`
  （Win: `~/.duck-rush/bin/*.bat`，Unix: `~/.duck-rush/bin/*` 无扩展名），
  该目录已在安装时加入 PATH，可直接以命令名调用（如 `duck-cat`）。
- **命令命名规范**：所有独立 CLI 工具脚本的文件名**必须以 `duck-` 前缀开头**（如 `duck-set-op.py`、
  `duck-trim.py`、`duck-cat.py`）。命令名 = 去掉扩展名后的文件名（含 `duck-` 前缀），`duck list`
  会原样展示。新建工具脚本时务必遵循此前缀。
  - 例外：`duck_utils` 等共享工具包、纯 Python 2 第三方库（如 `html2text.py`）、`editor/sublime-text/*`
    等插件不属于独立 CLI 命令，不受此前缀约束；以 `__` 或 `test_` 开头的模块及以 `_util.py` 结尾的
    辅助模块本就不会被注册为命令。
- **复杂命令的多文件组织**：当一个命令需要多个文件实现时，**入口脚本（带 `duck-` 前缀的 CLI
  脚本）以外的所有辅助模块都必须放到 `duck_utils` 模块下**（按功能建子包，如 `duck_utils/find_assign/`），
  由入口脚本通过 `from duck_utils.<子包> import ...` 引用。不要把辅助模块散落在命令目录
  （如 `duck_rush/code/code-tools/`）里——它们不以 `duck-` 前缀开头、又不以 `_util.py` 结尾时，
  会被 `install.py` 误当作独立命令安装成"幽灵命令"，并污染 `duck list`。
- **gitignore** 已忽略 `local/`、`data/`、`gui-tools/`、`*.local.json`、构建产物
- **Git远程**：`github` → github.com/xupingmao/duck-rush，`origin` → gitee.com/xupingmao/duck-rush
- **跨平台**：使用 `duck_utils/os_util.py` 的 `is_windows/is_mac/is_linux` 判断平台
- **依赖按需引入**：部分脚本（如图片处理）可能需PIL/numpy等额外包，但 `requirements.txt` 未列出
- **`-h`/`--help` 必须支持**：每个工具/命令脚本（`.py`/`.sh`）都必须支持 `-h` 与 `--help`，
  打印用法说明后以退出码 `0` 结束，且**不得产生任何副作用**（不得执行 git 操作、文件写入、网络请求、
  删除分支、重置代码等）。`duck` 会在安装/列举命令时调用 `{cmd} -h` 获取简介，因此带副作用的脚本一旦
  被 `-h` 触发就会误执行——`git-pull-force.py` 曾因此被 `-h` 触发 `git reset --hard`。
  - Python：在 `if __name__ == "__main__":` 块**最开头**判断 `sys.argv[1] in ("-h", "--help")`，
    打印用法（优先用模块 docstring，其次自述）后 `sys.exit(0)`，再执行原有逻辑；
    切勿在模块顶层（import 之外）或 `__main__` 中无条件执行有副作用的操作。
  - Shell：在脚本开头（`#!` 之后）用 `case "$1" in -h|--help) echo "Usage: ..."; exit 0;; esac` 处理。
  - 例外：`editor/sublime-text/*` 等 Sublime Text 插件、纯 Python 2 第三方库（如 `html2text.py`）
    不在独立 CLI 环境运行，不受此约束。
- **Python版本**: >= 3.6
- **类型注解**: 默认加上类型注解；默认值为 `None` 的参数必须标注为
  `Optional[...]`（如 `fields: Optional[list] = None`、`result: Optional[dict] = None`）
- **mypy 类型检查**: **增量代码必须通过 mypy 检查**（按 mypy 1.x 默认规则，无配置文件）。
  提交/合并前，对本次改动的 `.py` 文件运行：
  `python -m mypy <改动文件1> <改动文件2> ...`，确保输出 `Success: no issues found`。
  新增或修改的函数/方法需补齐类型注解；动态设置的属性（如 `setattr(obj, "x", v)`）
  或 `importlib` 加载等无法静态推断处，用 `assert xxx is not None` 收窄类型而非 `# type: ignore`。
- **代码组织**: 避免过深的嵌套函数调用（如 `SortOp(JsonOnlyOp(FilterOp(...)))`），
  应拆成多行逐步构造，提升可读性
- **参数数量**: 一个函数/类构造器的**位置参数（positional argument）数量最多为 5**。
  超过时，应将相关参数封装成一个对象（如 `dataclass`/`NamedTuple`/`dict`），或改用
  关键字参数（`kwarg`）传递。目的：避免调用处出现难以辨认的长参数列表，提升可读性。
  - 反面：`def f(a, b, c, d, e, f, g): ...` —— 7 个位置参数，调用 `f(1,2,3,4,5,6,7)` 不易理解。
  - 正面（封装对象）：`@dataclass class Opts: a; b; c; d; e; f; g` 然后 `def f(opts: Opts): ...`
  - 正面（关键字参数）：`def f(*, a, b, c, d, e, f, g): ...` 调用 `f(a=1, b=2, ...)` 含义清晰。
  - 说明：`self`/`cls` 及 `*args`/`**kwargs` 不计入位置参数上限。
- **算子/流水线**: 数据处理类脚本可采用 Volcano 模型——`ScanOp` 产出
  `('json', obj)`/`('text', str)` 行，后续 `FilterOp`/`SplitOp`/`GroupByOp`/`SortOp`
  等依次消费上游 `source` 迭代器，最后组装输出
- **终端文字配色**：终端输出/界面文字统一使用**浅色（明亮色）**，不要用深色。
  如使用 prompt_toolkit 的 `Style`，偏好 `ansibrightgreen`/`ansibrightcyan`/
  `ansibrightblue`/`ansibrightyellow`/`ansibrightmagenta` 等 `ansibright*` 变体，
  而非 `ansigreen`/`ansiblue` 等偏暗的默认色（在深色背景下难以辨认）；
  使用 `termcolor` 时同理避免 `grey`/`dark_*` 这类偏暗颜色。

## 技术选型原则
- 复杂的文本处理逻辑避免使用正则表达式，优先考虑使用parser，确保逻辑正确性
- 第三方依赖必须按版本分目录存放，路径格式为 `web-tools/lib/{库名}/{版本}/xxx.js`；HTML 与 JS 中的引用路径必须带版本号。{库名} 取该依赖自己的 npm 包名：插件必须用插件自身的库名（如 `markdown-it-task-lists`），不得放进被扩展库的目录（如 `markdown-it`）

