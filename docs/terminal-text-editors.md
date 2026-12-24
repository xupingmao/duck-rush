# 常用终端文本编辑器

> 范围：在**终端里直接运行**（TUI，不依赖图形界面）的文本编辑器，覆盖服务器上改配置、SSH 远程开发、tmux 工作流与本地命令行编辑四类场景。GUI 编辑器（VS Code、Zed、Sublime 等）不在本文范围，仅在「与 Vim 键位结合」处顺带提及。
> 时效：2026-12 依据各项目官网与主流包管理器整理；版本号与包名迭代较快，本文不钉版本，安装时拉取最新稳定版即可。

---

## 速览：怎么选

| 编辑器 | 编辑模型 | 上手成本 | 开箱能力 | 配置/扩展 | 跨平台 | 一句话定位 |
|---|---|---:|---|---|---:|---|
| **Vim** | 模态（操作符 + 动作） | 高 | 极简，靠配置 | Vimscript / Vim9script，插件生态最老牌 | Win / Mac / Linux | 几乎所有 Unix 机器的保底编辑器 |
| **Neovim** | 模态（兼容 Vim） | 高 | 内置 LSP + Tree-sitter | Lua + 内置包管理，生态最活跃 | Win / Mac / Linux | 现代 Vim，想要 IDE 体验又不想离终端 |
| **Emacs** | 非模态 + 快捷键组合 | 高 | 自带 Org、Magit、Terminal 等 | Emacs Lisp，可编程的「操作系统」 | Win / Mac / Linux | 编辑器即工作环境，一切皆可定制 |
| **nano** | 非模态，底部快捷键提示 | 极低 | 够用 | 少量 `.nanorc` 配置 | Win / Mac / Linux | 服务器上改一行配置的最快选择 |
| **micro** | 非模态，常规 `Ctrl+S` 快捷键 | 极低 | 鼠标、多光标、语法高亮 | Lua 插件 + 颜色方案 | Win / Mac / Linux | 「像 GUI 编辑器一样」的终端编辑器 |
| **Helix** | 模态（选择优先，类 Kakoune） | 中高 | LSP / Tree-sitter / 模糊搜索全内置 | **无插件系统**，配置简单 | Win / Mac / Linux | 零配置就能写代码，不想折腾配置 |
| **Kakoune** | 模态（选择优先、多选） | 中高 | 极简，Unix 工具流 | 脚本 + 插件，客户端/服务端架构 | Mac / Linux（无原生 Win） | 多选与组合命令爱好者的极简编辑器 |

**一句话建议**：临时改服务器配置用 `nano`；日常写代码要可扩展用 `Neovim`；想「装完即战」不配插件用 `Helix`；想要 `Ctrl+C/V/S` 的直觉体验用 `micro`；愿意把编辑器当可编程工作台用 `Emacs`；`Vim` 则是所有机器上的通用语，至少要学会保存和退出。

---

## 一、Vim — 终端编辑器的通用语

**定位**：从 Vi 发展而来的模态编辑器，正常模式 / 插入模式 / 可视模式 / 命令行模式分工明确，编辑动作可组合、可重复（`.` 重复上次修改、宏录制），手不离主键区。Bram Moolenaar 于 2023 年去世后由社区持续维护，Vim 9.x 至今仍在高频更新（含 Vim9script、内置 `:Tutor` 等）。

**为什么值得装**：Debian/Ubuntu 服务器常预装 `vim-tiny`，RHEL 系常预装 `vi`；SSH 到任何一台机器，会 `vim` 就不会被卡住。它体积极小、启动以毫秒计，打开上百 MB 日志也无压力。

**安装**

```bash
# Windows（winget / scoop / chocolatey）
winget install Vim.Vim
# 或 scoop install vim

# macOS（系统自带 vi，建议装完整版）
brew install vim

# Linux
sudo apt install vim          # Debian/Ubuntu（vim-tiny 只够基础编辑）
sudo dnf install vim-enhanced # RHEL/Fedora
```

**最小可用操作**

```text
i             进入插入模式，Esc 回到正常模式
:w            保存       :q 退出       :wq / :x / ZZ 保存并退出
:q!           不保存强制退出
dd / yy / p   删除行 / 复制行 / 粘贴
u / Ctrl+r    撤销 / 重做
/pattern      向下搜索，n 下一个，N 上一个
:%s/old/new/g 全文替换（末尾加 c 逐个确认）
:help tutor   交互式教程（:Tutor）
```

**注意点**：不熟模式时最容易「卡在编辑器里出不来」，记住 `Esc` → `:q!` 即可脱身；配置在 `~/.vimrc`（Windows 为 `%USERPROFILE%\_vimrc`）。

---

## 二、Neovim — 现代 Vim，内置 LSP 的扩展平台

**定位**：Vim 的分支重构版，完全兼容 Vim 的编辑模型与 Vimscript v1，但把可扩展性放在第一位：Lua 一等公民、版本化 API、异步远程插件、内置 LSP 客户端与 Tree-sitter 解析引擎，支持 `--embed` 被 GUI/IDE 嵌入为编辑内核。

**为什么值得装**：想保留 Vim 键位，又不想手搭语言服务器、补全、文件树这套基础设施，Neovim 是当下生态最活跃、社区配置方案（如 LazyVim、AstroNvim、NvChad）最成熟的选择。近年版本已内置插件管理器，开箱所需第三方件更少。

**安装**（命令是 `nvim`，不是 `neovim`）

```bash
# Windows
winget install Neovim.Neovim
# 或 scoop install neovim / choco install neovim

# macOS
brew install neovim

# Linux
sudo apt install neovim
# 或下载 GitHub Releases 的 AppImage / 压缩包
```

**常用入口**

```bash
nvim file.py                 # 打开文件
nvim -u NONE file.py         # 不加载任何配置，排查配置问题
nvim --clean                 # 干净启动
:Tutor                       # 内置教程
:checkhealth                 # 检查环境与插件健康度
```

**注意点**：配置放在 `~/.config/nvim/init.lua`（或 `init.vim`）；不支持 Vim9script，纯 Vim 9 插件可能无法加载；默认配置很朴素，补全/文件树/调试等仍依赖自己挑选插件或选用发行版配置。

---

## 三、GNU Emacs — 可编程的编辑环境

**定位**：不是「编辑器里加脚本」，而是以 Emacs Lisp 为运行时的可编程工作环境：编辑文本只是其中一项能力，Org Mode（笔记/待办/发布）、Magit（Git 面板）、Dired（文件管理）、`eshell`/`vterm`（终端）、邮件与日历都内置或由成熟包提供，配合 Evil 模式还能完整获得 Vim 键位。

**为什么值得装**：需要「在一个进程里长期待着」——写代码、记笔记、管待办、看邮件、操作文件全不离开编辑器时，Emacs 的一体化与可定制性几乎没有对手。

**安装**

```bash
# Windows：GNU 镜像提供安装包与 zip；也可用 winget / scoop
winget install GNU.Emacs

# macOS
brew install emacs

# Linux（无 GUI 版更轻）
sudo apt install emacs-nox   # Debian/Ubuntu，仅终端
sudo dnf install emacs-nox   # RHEL/Fedora
```

**常用入口**

```bash
emacs -nw file.md            # 在终端内打开（no-window）
emacs --daemon               # 后台常驻，配合 emacsclient 秒开
emacsclient -t file.md       # 连接到守护进程，在终端编辑
```

基础键位以 `Ctrl` / `Alt` 组合为主（`C-x C-s` 保存，`C-x C-f` 打开文件，`C-x C-c` 退出）；配置在 `~/.emacs.d/init.el` 或 `~/.emacs`。

**注意点**：默认安装的体积和启动开销明显大于 Vim/nano，推荐用 `emacs --daemon` 常驻化解启动成本；打开超大文件时会先弹确认提示（`large-file-warning-threshold` 可调）；学习曲线陡，但回报是长期可复用的个人工作流。

---

## 四、GNU nano — 服务器的保底选择

**定位**：小巧、非模态、底部常驻快捷键提示的终端编辑器，Debian/Ubuntu 等发行版默认预装，几乎零学习成本。

**为什么值得装**：生产机上临时改 `nginx.conf`、`.env`、`crontab` 或写一条提交信息，打开就能改，不必回想模式切换。约 3 MB 的安装体积，是资源受限环境里最省心的选择。

**安装**

```bash
sudo apt install nano        # Debian/Ubuntu 通常已预装
sudo dnf install nano        # RHEL/Fedora
brew install nano            # macOS
```

**常用操作**（`^` 表示 `Ctrl`，`M-` 表示 `Alt`）

```text
^O  写出（保存）       ^X  退出（有改动会询问是否保存）
^W  搜索              ^\  查找替换
^K  剪切当前行         ^U  粘贴
^R  读入其他文件       ^G  查看帮助
```

启动时加 `-i` 自动缩进、`-c` 显示行号、`-m` 启用鼠标；配置写在 `~/.nanorc`（系统级 `/etc/nanorc`）。

---

## 五、micro — 会用 `Ctrl+S` 就会用的现代终端编辑器

**定位**：Go 编写的终端编辑器，刻意沿用图形编辑器的肌肉记忆：`Ctrl+S` 保存、`Ctrl+C/V` 复制粘贴、`Ctrl+Z` 撤销、`Ctrl+F` 搜索、`Alt+` 分隔窗口，同时支持鼠标、多光标、语法高亮、行号与括号匹配，插件和配色用 Lua 编写。

**为什么值得装**：团队里有人不习惯 Vim 模式，又希望比 nano 更顺手（多文件标签、分屏、补全、主题），micro 是迁移成本最低的一档；Windows PowerShell / WSL / macOS / Linux 表现一致。

**安装**

```bash
# Windows
winget install zyedidia.micro   # 或 scoop install micro

# macOS
brew install micro

# Linux
sudo apt install micro
# 或官方一键脚本：curl https://getmic.ro | bash
```

**常用操作**

```text
Ctrl+S 保存         Ctrl+Q 退出        Ctrl+N 新标签 / Ctrl+W 关闭标签
Ctrl+C / Ctrl+V / Ctrl+X  复制 / 粘贴 / 剪切（需系统剪贴板支持）
Ctrl+E 命令栏（输入 set 选项、plugin 命令等）
Alt+Right / Alt+Up 等按方向分屏
```

**注意点**：终端剪贴板集成依赖 OSC 52 或系统工具，SSH 内跨端复制可能需额外配置；性能与超大文件处理能力不如 Vim/Neovim。

---

## 六、Helix — 零配置开箱的模态编辑器

**定位**：Rust 编写的模态编辑器，借鉴 Kakoune 的「**先选择、后操作**」模型（Vim 是 `dw`：动作+操作符；Helix 是 `wd`：先选中一个词 `w`，再删除 `d`）。LSP、Tree-sitter 高亮与缩进、模糊文件选择器、项目级搜索、包围编辑、多光标**全部内置**，默认配置即可用于日常开发。

**为什么值得装**：喜欢模态编辑效率，但不想维护几百行配置、不想管理插件版本，尤其适合 SSH 远端或临时机器上写代码（命令为 `hx`）。

**安装**

```bash
# Windows
winget install Helix.Helix     # 或 scoop install helix / choco install helix

# macOS
brew install helix

# Linux
sudo apt install helix         # 或 Flatpak / Snap / AppImage
```

**常用操作**

```text
i / a     插入 / 追加，Esc 回到正常模式
w         选中当前词，e 扩选，d 删除选区，c 修改选区
Space+f   模糊查找文件     Space+/ 项目内搜索
Space+k   悬停文档         Space+r 重命名
gy / p    复制 / 粘贴       u / U 撤销 / 重做
:hx --health python   查看某语言的 LSP / Tree-sitter 状态
```

**注意点**：**没有插件系统**（官方称有计划但无时间表），缺少的功能只能等版本更新；键位与 Vim 不同，从 Vim 迁移需要重新训练肌肉记忆；正式版发布节奏较慢，部分修复需自行编译 master。

---

## 七、Kakoune — 选择优先的极简派

**定位**：C++ 编写的模态编辑器，核心设计是「选择优先 + 多选」：任何编辑都先构建一个可见选区，再对选区施加命令；可以一次选中所有匹配项并同时编辑，所见即所得。采用客户端/服务端架构，多个客户端可同时编辑同一会话，窗口管理交给 tmux 或 WM。

**为什么值得装**：欣赏 Unix「小工具组合」哲学、希望多选成为一等公民而非事后补丁的开发者。也是 Helix 的设计灵感来源。

**安装**

```bash
# macOS
brew install kakoune

# Linux
sudo apt install kakoune     # Debian/Ubuntu
sudo dnf install kakoune     # RHEL/Fedora
```

**典型用法**

```text
w            选中一个词，d 删除，c 修改
s<pattern>   选中所有匹配（多光标），然后统一操作
Alt+n        选中当前光标下的下一个匹配项
:write / :quit   保存 / 退出
```

**注意点**：**没有原生 Windows 版本**（官方仅支持 Linux、macOS、Cygwin，且无移植计划）；不内置 LSP，需要外接 `kak-lsp` 等工具；不做内置分屏，需配合 tmux。

---

## 八、其他值得知道的编辑器

| 编辑器 | 特点 | 适用场景 |
|---|---|---|
| **ed** | 最古老的行编辑器，体积极小（约 0.1 MB），按行号与正则操作 | 极端精简环境、脚本化批处理（`ed -s`）；`sed`/`ex` 的血缘祖先 |
| **Joe (Joe's Own Editor)** | 非模态，快捷键风格接近 WordStar/Emacs，底部提示 | 老派 Unix 用户习惯、轻量替代 nano |
| **Zile** | 用 C 实现的轻量 Emacs 兼容编辑器 | 想要 Emacs 少量快捷键但不想装完整 Emacs |
| **mg** | 小巧的 Emacs 键位克隆，启动极快 | 服务器上需要 Emacs 键位又嫌 Emacs 重 |
| **ne (nice editor)** | 非模态、自带菜单与帮助、支持多种语言高亮 | 想比 nano 强一点、又不想学 Vim 的 Unix 环境 |
| **Pico / pine** | nano 的前身，现多由 nano 取代 | 维护老系统时可能遇到 |

---

## 九、按场景快速决策

| 你的情况 | 推荐 |
|---|---|
| 第一次 SSH 上服务器，只改一行配置 | `nano`（`Ctrl+O` 保存、`Ctrl+X` 退出） |
| 想在所有机器上都能顺畅编辑 | 学会 `vim` 基础操作，作为保底技能 |
| 日常写代码，要补全/跳转/重构，愿意配置 | `Neovim` + LSP + 一套发行版配置 |
| 日常写代码，但**不想折腾配置** | `Helix`（`hx`） |
| 团队不习惯模态编辑，需要跨平台一致体验 | `micro` |
| 笔记、待办、长文写作与代码一体化 | `Emacs`（Org Mode / Evil） |
|  Unix 环境、喜欢多光标与组合命令 | `Kakoune` |
| 在 GUI 编辑器里保留 Vim 键位 | VS Code + VSCodeVim / Zed Vim 模式 / Neovide、Firenvim 等 Neovim GUI |

---

## 十、几个通用技巧

**1. 设置默认编辑器**：Git commit、`crontab -e`、`sudoedit` 等工具都会读取 `EDITOR` / `VISUAL`（`VISUAL` 优先）。

```bash
export EDITOR=nano
export VISUAL="nvim -u NONE"   # 需要参数的写法（加引号）
```

Debian/Ubuntu 上还可统一设置系统级 `editor` 替代项，避免 `crontab -e` 意外打开没预料的编辑器：

```bash
sudo update-alternatives --config editor
```

**2. 大文件别用编辑器硬刚**：几百 MB 以上的日志，优先 `less`、`rg`、`tail`、`sed`，Vim/Neovim 虽能应付百 MB 级文件，但 GB 级应交给流式工具。

**3. tmux / SSH 下的注意点**：确认终端 `TERM` 设置正确（如 `screen-256color` / `tmux-256color`），否则可能出现配色错乱、功能键失效；真彩色需终端与 tmux 同时开启 `truecolor`。

**4. 无头脚本化编辑**：Vim/Neovim/Emacs 都能在非交互模式执行替换（`vim -es` / `nvim --headless` / `emacs --batch`），但简单单行替换用 `sed -i` 更直接；注意 `vim -es` 在模式未匹配时返回非零退出码，脚本里可用 `:%s/x/y/ge` 的 `e` 标志抑制该行为。

---

## 参考

- Vim：https://www.vim.org/ ｜ Neovim：https://neovim.io/ ｜ Emacs：https://www.gnu.org/software/emacs/
- GNU nano：https://www.nano-editor.org/ ｜ micro：https://micro-editor.github.io/
- Helix：https://helix-editor.com/ ｜ Kakoune：https://kakoune.org/
