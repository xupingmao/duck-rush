# 程序员最值得装的 10 个第三方命令行工具（跨平台）

> 范围限定：**第三方**（非系统自带）、**跨平台**（Windows / macOS / Linux 均可原生运行）、**面向程序员日常**（读代码、搜文件、处理文本、管依赖、配环境）。唯一例外是 `curl`——多数系统已预装，但它的跨平台参数差异与高频用法最值得系统梳理，故单列一节。
> 版本号迭代很快，本文不钉版本，安装命令一律拉取最新稳定版；winget / scoop / brew 的包名以实际搜索为准。

## 速览

| # | 工具 | 一句话定位 | 典型替代对象 | Windows | macOS | Linux |
|---|------|-----------|-------------|:---:|:---:|:---:|
| 1 | [ripgrep](#1-ripgrep--代码搜索事实标准) | 极速递归代码搜索 | `grep -r` | ✅ | ✅ | ✅ |
| 2 | [fd](#2-fd--更好用的-find) | 直觉化的文件查找 | `find` | ✅ | ✅ | ✅ |
| 3 | [fzf](#3-fzf--万能模糊查找器) | 模糊匹配 + 交互式过滤 | 无（补全终端） | ✅ | ✅ | ✅ |
| 4 | [bat](#4-bat--带高亮和行号的-cat) | 语法高亮 + Git 标注的 `cat` | `cat` / `less` | ✅ | ✅ | ✅ |
| 5 | [jq](#5-jq--json-处理的瑞士军刀) | 命令行 JSON 处理器 | 肉眼 + 脚本 | ✅ | ✅ | ✅ |
| 6 | [lazygit](#6-lazygit--终端里的-git-面板) | 终端里的 Git 图形界面 | 手敲 `git add` / `rebase -i` | ✅ | ✅ | ✅ |
| 7 | [curl](#7-curl--命令行-http-与传输瑞士军刀) | 发请求、调接口、下载文件 | 浏览器 / Invoke-WebRequest | ✅ | ✅ | ✅ |
| 8 | [btop](#8-btop--终端系统监控仪表盘) | 一屏看 CPU/内存/磁盘/网络/进程 | `top` / `htop` | ✅ | ✅ | ✅ |
| 9 | [zoxide](#9-zoxide--会学习的-cd) | 记忆常用的 `cd` | `cd` + 历史 | ✅ | ✅ | ✅ |
| 10 | [x-cmd](#10-x-cmd--跨平台的命令行工具集与安装入口) | 统一安装入口 + 命令行工具集 | 到处查包名 / 背各管理器语法 | ✅ | ✅ | ✅ |

---

## 1. ripgrep — 代码搜索事实标准

**定位**：Rust 写的递归搜索工具，默认尊重 `.gitignore`、自动跳过二进制文件和隐藏目录，多线程 + 正则引擎优化，大仓库里快一个数量级。

**为什么值得装**：`grep -r` 会翻遍 `node_modules`、`.git`、构建产物；ripgrep 默认就不翻，还自动处理编码、支持 PCRE2、按语言类型过滤。几乎所有现代编辑器/工具（VS Code、fzf 集成等）都内置或推荐它。

**安装**

```bash
# Windows
winget install BurntSushi.ripgrep.MSVC
# 或 scoop install ripgrep

# macOS
brew install ripgrep

# Linux (Debian/Ubuntu)
sudo apt install ripgrep
```

**常用示例**

```bash
rg "func main"                      # 全仓库搜字面量
rg -i "todo" -t py                   # 忽略大小写、只搜 Python 文件
rg "class\s+\w+Service" -t java      # 类型过滤 + 正则
rg -l "deprecated" | xargs ...       # 只列文件名
rg -C 3 "panic" --glob '!vendor/**'  # 带上下文、排除目录
rg -F -- "-Werror"                   # 固定字符串（不当正则解析）
```

**跨平台注意点**：Windows 下参数引号规则跟 bash 不同（PowerShell 用单引号包字面量更稳）；Linux 下若包名是 `ripgrep` 但命令是 `rg`，别装错同名旧包。

---

## 2. fd — 更好用的 find

**定位**：`find` 的现代替代品，语法直观（`fd 模式 路径`），默认忽略 `.gitignore` 和隐藏文件，彩色输出、并行遍历。

**为什么值得装**：`find` 的参数顺序和 `-name` / `-iname` / 逻辑组合反人类；fd 只需 `fd '\.py$' src/`，还支持并行执行命令（`-x`/`-X`）。

**安装**

```bash
# Windows
winget install sharkdp.fd
# 或 scoop install fd

# macOS
brew install fd

# Linux
sudo apt install fd-find   # 注意可执行文件叫 fdfind，可 ln -s $(which fdfind) ~/.local/bin/fd
```

**常用示例**

```bash
fd                    # 列出当前目录所有文件（已过滤忽略项）
fd -e py               # 按扩展名
fd -t d config         # 只找目录
fd -H -I '\.env'       # 包含隐藏文件(-H)与被忽略文件(-I)
fd -x wc -l {}         # 对每个结果并行执行
fd -X code -g {}       # 一次性把所有结果传给一个命令
fd -d 2 -t f README    # 限制深度
```

**跨平台注意点**：Debian/Ubuntu 的二进制名是 `fdfind`（避免与旧包冲突），做一次软链即可；Windows 下路径分隔符用 `/` 也能正常识别。

---

## 3. fzf — 万能模糊查找器

**定位**：通用模糊匹配过滤器，能把任何列表（文件、分支、进程、历史记录、Docker 容器）变成可交互选择界面。

**为什么值得装**：它本身不做业务，所以能和一切工具组合：`Ctrl+T` 选文件、`Ctrl+R` 搜历史、`git checkout $(git branch | fzf)`。是终端效率提升最大的一件工具。

**安装**

```bash
# Windows
winget install junegunn.fzf
# 或 scoop install fzf

# macOS
brew install fzf

# Linux
sudo apt install fzf   # 或 git clone 后执行 ./install
```

**常用示例**

```bash
fzf                                   # 交互式从当前目录选文件
vim $(fzf -m)                         # 多选（Tab）后一起打开
git checkout $(git branch --list | fzf)          # 切分支
kill -9 $(ps -ef | fzf | awk '{print $2}')       # 选进程杀
history | fzf                          # 翻命令历史
fzf --preview 'bat --color=always {}'  # 右侧预览文件内容
```

**跨平台注意点**：`Ctrl+T` / `Ctrl+R` / `Alt+C` 这组 shell 键绑定在 bash/zsh/fish 下一键启用；**Windows PowerShell** 下需额外配置（`Enable-PSReadLineOption` 加 PSFzf 模块，或直接嵌进 PowerShell 的 `Set-PSReadLineKeyHandler`），不配也能单独调 `fzf`。与 `bat` / `fd` 的联动是官方默认体验。

---

## 4. bat — 带高亮和行号的 cat

**定位**：`cat` 的升级版，语法高亮、行号、显示不可见字符、Git diff 标注、自动分页；还能作为其他工具的 pager 或高亮引擎被调用。

**为什么值得装**：终端看配置、看脚本、看 JSON 时一眼分得清结构；与 fzf 的 `--preview` 组合是标配。二进制名为 `bat`（Debian 系为 `batcat`）。

**安装**

```bash
# Windows
winget install sharkdp.bat
# 或 scoop install bat

# macOS
brew install bat

# Linux
sudo apt install bat   # Ubuntu 上命令名为 batcat
```

**常用示例**

```bash
bat README.md
bat -p app.py              # 纯输出、不带行号/头部（方便管道）
bat -n -r 10:20 app.py     # 指定行号范围
bat -A config.ini          # 显示换行符、制表符等不可见字符
bat -l json data.txt       # 强制按 JSON 高亮
bat --diff file.py         # 只标出被 Git 修改过的行
bat a.txt b.txt > joined   # 多个文件拼接
alias cat='bat -pp'        # 想无痕代替 cat 时用 --plain --paging=never
```

**跨平台注意点**：Windows 下别把 `cat` 别名覆盖掉（会破坏某些脚本的预期），需要无痕替代时用 `bat -pp`；管道中默认不启用分页，TTY 下才分页。

---

## 5. jq — JSON 处理的瑞士军刀

**定位**：声明式 JSON 查询/变换语言，命令行读写、过滤、重组 JSON 的标准工具。YAML / TOML 场景可关注同作者的 `yq`（注意有两个同名项目：mikefarah/yq 与 kislyuk/yq）。

**为什么值得装**：调接口、看日志、改 `package.json`、解析云厂商输出、CI 脚本里拼配置，都绕不开 JSON。`jq` 是唯一一门"随手可用"的 JSON DSL。

**安装**

```bash
# Windows
winget install jqlang.jq
# 或 scoop install jq

# macOS
brew install jq

# Linux
sudo apt install jq
```

**常用示例**

```bash
curl -s https://api.github.com/repos/jqlang/jq | jq .            # 美化
jq '.scripts' package.json                                        # 取字段
jq -r '.[] | "\(.name)\t\(.version)"' packages.json               # 列表转文本
jq '.dependencies | keys[]' package.json                          # 取所有依赖名
jq --arg v "1.2.3" '.version = $v' package.json > tmp && mv tmp package.json
jq '[.items[] | select(.ok == false)]' report.json                # 过滤
jq -c '.' data.json                                                # 紧凑单行
```

**跨平台注意点**：**Windows 的引号是最大坑**——PowerShell 中写 `'[.items[] | select(.ok == false)]'` 单引号更省心，但 PowerShell 传参给原生程序时会吞双引号，复杂表达式建议用 `--arg` / `-f filter.jq` 文件方式，或改用 PowerShell 原生的 `ConvertFrom-Json`。cmd.exe 下双引号需转义，同上。

---

## 6. lazygit — 终端里的 Git 面板

**定位**：Go 写的 Git 终端 TUI：文件暂存、提交、分支、交互式 rebase、cherry-pick、stash、submodule、解决冲突都在一个界面里用快捷键完成，底层调用系统里的 `git`。

**为什么值得装**：多文件分块暂存（hunk staging）、交互式 rebase、看每个分支的提交图，在纯命令行里要么难记要么要敲很长；lazygit 把这些高频操作收进键盘，不用背命令也不改坏仓库。更完整的快捷键与配置见 [git.md](./git.md#lazygit--git-的终端面板)。

**安装**

```bash
# Windows
winget install JesseDuffield.lazygit
# 或 scoop install lazygit

# macOS
brew install lazygit

# Linux
sudo apt install lazygit   # Debian 12+ / Ubuntu 24.04+
# 或 go install github.com/jesseduffield/lazygit@latest
```

**常用示例**

```bash
lazygit            # 在任意 git 仓库内直接启动
lazygit -p ~/repo  # 指定仓库路径
```

界面内要点：`1`~`5` 切换文件/分支/提交/暂存区/标签面板；`space` 暂存整文件或 hunk；`c` 提交；`P` push、`p` pull；`x` 打开菜单查看更多操作；`?` 查看全部快捷键。

**跨平台注意点**：Windows 需先装 Git for Windows（`git` 在 PATH 中），lazygit 会用 `sh` 执行自定义命令；配置在 `~/.config/lazygit/config.yml`（Windows 为 `%APPDATA%\lazygit\config.yml`）。想联动 `delta` 显示 diff 时，在配置里设置 `git.paging.pager: delta --dark --paging=never`。

---

## 7. curl — 命令行 HTTP 与传输瑞士军刀

**定位**：libcurl 的命令行前端，支持 HTTP/HTTPS/FTP/SCP 等协议，用来发请求、调接口、下载上传、探测连通性；几乎每个系统、容器和 CI 镜像里都有它。

**为什么值得装**：调 API、看响应头、带认证与 Cookie、断点续传、失败重试、限速，一条命令就能塞进脚本；`jq` 解析接口返回的 JSON 也通常靠 `curl` 喂数据。虽然多数系统已预装，但各平台在引号、TLS 证书库、PowerShell 别名上的差异最容易踩坑，值得系统掌握。

**安装**

```bash
# Windows（Win10 1803+ 已内置 curl.exe；需要新版时）
winget install curl.curl
# 或 scoop install curl

# macOS（系统已自带；需要新版时）
brew install curl

# Linux
sudo apt install curl
```

**常用示例**

```bash
curl -s https://api.github.com/repos/curl/curl | jq .tag_name         # 调接口 + 解析 JSON
curl -I https://example.com                                          # 只看响应头
curl -i -X POST -H 'Content-Type: application/json' -d '{"a":1}' https://httpbin.org/post
curl -L -C - -o out.zip https://example.com/big.zip                  # 跟随重定向 + 断点续传
curl --retry 3 --retry-delay 2 --max-time 30 -O https://example.com/f.tar.gz
curl -u user:token -F 'file=@a.png' https://example.com/upload        # Basic 认证 + 上传
curl -s -o /dev/null -w '%{http_code}\n' https://example.com          # 只打印状态码
curl -v --connect-timeout 5 https://example.com                      # 排查 TLS / 代理 / 连通性
```

**跨平台注意点**：**Windows PowerShell 的引号是最大坑**——5.1 里用单引号包 JSON，复杂请求更稳的做法是把 body 放进文件再 `-d @body.json`；PowerShell 5.1 的 `curl` 是 `Invoke-WebRequest` 的别名，要调用真正的 curl 请写 `curl.exe`（PowerShell 7 已移除该别名）。Windows 自带版用 Schannel 走系统证书库，macOS/Linux 版多用 OpenSSL，企业自签证书或代理配置方式不同；`curl | sh` 前务必先下载看一遍脚本内容再执行。

---

## 8. btop — 终端系统监控仪表盘

**定位**：C++ 写的跨平台资源监控 TUI，把 CPU、内存、磁盘 IO、网络流量、进程列表和图形化曲线放进一屏，支持鼠标操作与主题配置。

**为什么值得装**：`top` / `htop` 主要看进程和 CPU，btop 把网速、磁盘读写、GPU（部分平台）、进程树一并可视化，排查"机器卡在哪"一眼定位；界面现代、本身资源占用低，本地和 SSH 远程都能用。

**安装**

```bash
# Windows
winget install btop-dev.btop
# 或 scoop install btop

# macOS
brew install btop

# Linux
sudo apt install btop   # Debian 12+ / Ubuntu 24.04+
# 或从 GitHub Releases 下载对应平台二进制
```

**常用示例**

```bash
btop                    # 启动仪表盘
btop --tty              # 兼容老终端 / 串口的纯 ASCII 模式
btop --utf-force        # 强制使用 UTF-8 图形字符
btop --low-color        # 降级为 16 色（配色异常时）
```

界面内要点：`1`~`4` 切换 CPU / 内存 / 磁盘 / 网络视图；`F3` 搜索进程、`F4` 过滤、`F5` 刷新、`F2` 选项、`F1` 帮助、`q` 退出；进程区按 `k` 可终止进程。

**跨平台注意点**：Windows 下建议用 Windows Terminal 等支持真彩色和 UTF-8 的终端；macOS 不显示部分硬件传感器/温度，Windows 的网络与磁盘统计依赖系统计数器，容器内因 `/proc` 信息受限可能少几项指标。长时间跑构建或测试时另开一个窗口挂着 btop，比事后翻日志更容易发现瓶颈。

---

## 9. zoxide — 会学习的 cd

**定位**：记录你访问过的目录并按「频率 + 最近时间」打分，用少量关键词跳转到目标目录；兼容 `autojump` / `z` / `fasd` 的用法。

**为什么值得装**：深层项目目录（`~/work/company/repo/packages/api`）只需 `z api` 或 `z rep pack` 回车即达；不用再背长路径，也不用开文件管理器。

**安装**

```bash
# Windows
winget install ajeetdsouza.zoxide
# 或 scoop install zoxide

# macOS
brew install zoxide

# Linux
curl -sS https://raw.githubusercontent.com/ajeetdsouza/zoxide/main/install.sh | sh
# 或 apt install zoxide
```

**启用 shell 钩子**

```bash
# bash: 写进 ~/.bashrc
eval "$(zoxide init bash)"

# zsh: 写进 ~/.zshrc
eval "$(zoxide init zsh)"

# PowerShell: 写进 $PROFILE
Invoke-Expression (& { (zoxide init powershell | Out-String) })
```

**常用示例**

```bash
z api                 # 跳到最匹配 *api* 的历史目录
z duck rush           # 多关键词依次匹配（不要求连续）
zi                    # 交互式选择（依赖 fzf）
z -                 # 回上一个目录
zoxide query -ls      # 查看目录评分
```

**跨平台注意点**：必须启用对应 shell 的钩子才能自动记录；Windows 下 PowerShell 7 与 Windows PowerShell 5.1 的 `$PROFILE` 路径不同，注意别写错文件。它不替代 `cd`，只是并存。

---

## 10. x-cmd — 跨平台的命令行工具集与安装入口

**定位**：Apache-2.0 的跨平台命令行工具集，核心是 `x install`：一个统一入口收拢 `brew` / `apt` / `dnf` / `winget` / `scoop` / `choco` / `npm` / `pip` / `cargo`，以及自带的 `x eget`、`x env use`、`x pixi` 等渠道，屏蔽各平台包名与安装语法差异；此外还内置 1000+ 实用小模块。

**为什么值得装**：同一个工具在不同平台包名可能不同（如 `fd` 在 Debian/Ubuntu 叫 `fd-find`、在 brew/scoop 叫 `fd`），`x install` 直接按软件名列出所有可用装法，交互式选择或用 `--best` 自动挑最优；自带渠道统一装到 `$HOME`，免 sudo、不污染系统，还能一键切换国内镜像。独立索引仓库 `x-cmd/install` 覆盖 2350+ 软件，中文文档齐全。需要项目级版本锁定与可复现环境时，可搭配下方备选表里的 `mise`。

**安装**

```bash
# Linux / macOS / WSL / Git Bash
eval "$(curl https://get.x-cmd.com)"

# Windows（PowerShell）
[System.Text.Encoding]::GetEncoding("utf-8").GetString(
  $(Invoke-WebRequest -Uri "https://get.x-cmd.com/x-cmd.ps1").RawContentStream.ToArray()
) | Invoke-Expression
```

**常用示例**

```bash
x install                                  # 不加参数，fzf 交互浏览可装软件
x install ripgrep                          # 列出该软件的所有安装方式并交互选择
x install --best bun                       # 自动选最优方式安装（适合 CI / 脚本）
x install brew/jq                          # 前缀直达，指定用 brew
x install --withtool brew vim bun          # 指定包管理器批量装
x install --printinfo ripgrep              # 只列出安装方式，不执行
x install --printcmd bun                   # 只打印安装命令，不执行（便于审查）
x install --available-tool --installed     # 查看本机已有哪些包管理器
x apt mirror set tuna                      # 切换 APT 清华镜像（brew/dnf/pacman 同理）
```

**跨平台注意点**：`x install` 是调度层——走 `x apt` / `x brew` 等系统包管理器时仍可能需要 sudo / 管理员权限；走 `x eget` / `x env use` / `x pixi` 等自带渠道时统一装到 `$HOME`，无需 sudo。主力体验在 bash / zsh / fish 等 POSIX shell（Windows 建议用 WSL 或 Git Bash；PowerShell 也提供安装脚本，但模块覆盖与交互体验以 POSIX shell 更完整）。索引更新用 `x install --update`，国内访问默认走镜像加速。

---

## 组合拳：几条直接照抄的工作流

```bash
# ① 全文搜到代码 -> 模糊选文件 -> 带高亮打开
rg -l "TODO" | fzf --preview 'bat --color=always --line-range :80 {}' | xargs -r code -g

# ② 找某类文件并批量处理
fd -e log -x gzip {}

# ③ 分块暂存、交互式 rebase、切分支一把过
lazygit

# ④ 调接口 + 直接提取需要的字段
curl -s https://api.github.com/repos/jqlang/jq | jq '.stargazers_count'

# ⑤ 跨平台装工具，不背各系统包名与管理器语法
x install --best ripgrep

# ⑥ 长任务卡顿另开一屏看 CPU / 内存 / 磁盘 / 网络
btop
```

## 备选：同样跨平台、按需加装

| 工具 | 用途 | 何时比上面 10 个更合适 |
|------|------|----------------------|
| `yq` | YAML/JSON/XML 处理 | 写 K8s、CI 配置要改 YAML 时 |
| `dust` / `duf` | 磁盘/目录占用可视化 | `du` 看不出大目录时 |
| `eza` / `lsd` | 现代 `ls`（图标、树、Git 状态） | 喜欢彩色列表和 `tree` 时 |
| `httpie`（`http`） | 人类友好的 HTTP 客户端 | 手调 API 比 curl 顺手 |
| `mise` | 多语言运行时版本管理 | 同时管 Node/Python/Go 等多语言版本 |
| `tokei` | 代码行数/语言统计 | 汇报仓库规模、看语言构成时 |
| `tealdeer`（`tldr`） | 命令示例速查 | `man` 太长，只想看几个例子时 |

> Git / GitHub 相关的第三方工具 `gh`、`delta` 见 [git.md](./git.md)；`lazygit` 已收录在第 6 节，详细快捷键也见该文。

## 一次装完（任选其一）

```bash
# 跨平台（x-cmd 统一入口，curl 已内置可按需省略）
eval "$(curl https://get.x-cmd.com)"
x install --best ripgrep fd fzf bat jq lazygit btop zoxide

# Windows（winget，curl 已内置可按需省略）
winget install BurntSushi.ripgrep.MSVC sharkdp.fd junegunn.fzf sharkdp.bat jqlang.jq JesseDuffield.lazygit curl.curl btop-dev.btop ajeetdsouza.zoxide

# macOS（Homebrew，curl 已内置可按需省略）
brew install ripgrep fd fzf bat jq lazygit curl btop zoxide

# Windows（Scoop，建议逐条安装）
scoop install ripgrep fd fzf bat jq lazygit curl btop zoxide
```

## 参考

- ripgrep: https://github.com/BurntSushi/ripgrep
- fd: https://github.com/sharkdp/fd
- fzf: https://github.com/junegunn/fzf
- bat: https://github.com/sharkdp/bat
- jq: https://github.com/jqlang/jq
- lazygit: https://github.com/jesseduffield/lazygit
- curl: https://curl.se/
- btop: https://github.com/aristocratos/btop
- zoxide: https://github.com/ajeetdsouza/zoxide
- x-cmd: https://github.com/x-cmd/x-cmd （官网：https://x-cmd.com/ ）
