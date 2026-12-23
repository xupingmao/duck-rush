# 系统自带高频命令行速查（程序员版）

> 与《[程序员最值得装的 10 个第三方命令行工具](./programmer-cli-top10.md)》配套：这一篇只收录**操作系统自带、不用装**的命令，覆盖 Linux / macOS / Windows（`cmd` 与 PowerShell）三端。
> 标注约定：`*nix` 表示 Linux 与 macOS 通用；Windows 命令按 **CMD** 与 **PowerShell** 分列。

## 一、跨平台对照表：同一件事怎么写

| 要做的事 | Linux / macOS | Windows CMD | PowerShell |
|---------|---------------|-------------|------------|
| 当前目录 | `pwd` | `cd`（无参） | `Get-Location`（别名 `pwd`） |
| 切目录 | `cd path` | `cd /d path`（跨盘符要 `/d`） | `Set-Location path`（别名 `cd`） |
| 列目录 | `ls -la` | `dir /a` | `Get-ChildItem -Force`（别名 `ls`/`dir`） |
| 看文件 | `cat file` | `type file` | `Get-Content file`（别名 `cat`/`type`） |
| 复制 | `cp -r a b` | `xcopy a b /E /I` 或 `robocopy` | `Copy-Item -Recurse a b`（别名 `cp`） |
| 移动/改名 | `mv a b` | `move a b` / `ren` | `Move-Item` / `Rename-Item`（别名 `mv`/`ren`） |
| 删除 | `rm -rf dir` | `rmdir /s /q dir` / `del file` | `Remove-Item -Recurse -Force`（别名 `rm`/`del`） |
| 新建目录 | `mkdir -p a/b` | `mkdir a\b` | `New-Item -ItemType Directory a/b` |
| 查找文件 | `find . -name '*.py'` | `dir /s /b *.py` | `Get-ChildItem -Recurse -Filter *.py` |
| 搜文本 | `grep -rn "foo" .` | `findstr /s /n "foo" *` | `Select-String -Path (gci -r) -Pattern foo` |
| 看命令在哪 | `which git` / `command -v` | `where git` | `Get-Command git`（注意 `where` 在 PS 里是 `Where-Object` 别名） |
| 看进程 | `ps aux` / `top` | `tasklist` | `Get-Process`（别名 `ps`） |
| 杀进程 | `kill -9 PID` / `pkill name` | `taskkill /F /PID 123` | `Stop-Process -Id 123 -Force`（别名 `kill`） |
| 环境变量 | `echo $PATH`、`export A=1` | `set`、`set A=1` | `$env:PATH`、`$env:A="1"` |
| 分页查看 | `less file` | `more file` | `Get-Content file \| Out-Host -Paging` |
| 下载文件 | `curl -O URL` | `curl -O URL`（Win10 1803+ 内置） | `Invoke-WebRequest URL -OutFile x`（PS 5.1 的 `curl` 是它的别名！） |
| 看网络配置 | `ifconfig` / `ip addr` | `ipconfig` | `Get-NetIPConfiguration` |
| 端口占用 | `lsof -i:8000` / `ss -ltnp` | `netstat -ano \| findstr 8000` | `Get-NetTCPConnection -LocalPort 8000` |
| 查命令帮助 | `man cmd` / `cmd --help` | `cmd /?` | `Get-Help cmd -Examples` |
| 命令历史 | `history`（bash/zsh） | `doskey /history` | `Get-History`（F7 弹历史） |
| 清屏 | `clear` | `cls` | `Clear-Host`（别名 `cls`） |

> **PowerShell 别名注意**：`curl`、`wget` 在 Windows PowerShell 5.1 里是 `Invoke-WebRequest` 的别名，参数跟原版不兼容；明确要调真 `curl.exe` 时写全名或改用 PowerShell 7。

---

## 二、*nix（Linux / macOS）高频命令 · 按场景

### 1. 文件与目录

```bash
cd -                       # 回上一个目录
ls -laht                   # 大小、时间、人类可读
ls -lh $(which python)     # 看软链/解释器真实路径
mkdir -p a/b/c             # 递归建目录
cp -a src dst              # 保留属性递归复制
rm -rf build/              # 危险：执行前先 ls 确认
touch file                 # 建空文件 / 更新时间戳
ln -s target link          # 软链接
stat file                  # inode、权限、时间戳
du -sh * | sort -h         # 看当前目录谁最占空间
df -h                      # 磁盘剩余
chmod +x run.sh            # 加执行权限（755/644 常用）
```

### 2. 文本查看与处理（管道主力）

```bash
cat file                    # 全量输出（大文件别用）
head -n 20 file             # 前 20 行
tail -n 50 file             # 最后 50 行
tail -f app.log             # 实时跟踪日志（Ctrl+C 退出）
wc -l file                  # 行数 / -c 字节 / -w 词数
sort file | uniq -c | sort -rn   # 频次统计 TopN
cut -d: -f1,3 /etc/passwd   # 按分隔符取列
tr 'A-Z' 'a-z' < in > out   # 字符替换
sed -i 's/old/new/g' file   # 原地替换（macOS 要写 sed -i '' 's/old/new/g'）
sed -n '10,20p' file        # 打印 10~20 行
awk '{print $1, $3}' file   # 按空白取列
awk -F: '$3>1000 {print $1}' passwd   # 条件过滤
grep -rn "TODO" src/        # 递归 + 行号
grep -i -C 2 "error" a.log  # 忽略大小写 + 上下文
grep -v "^#" config         # 反选
diff -u a b                 # 统一格式比较（macOS 内置）
tee out.log                 # 同时写屏幕和文件：cmd | tee out.log
tr -d '\r' < f > clean      # 去掉 Windows CRLF
```

### 3. 查找与批量操作

```bash
find . -name "*.log" -mtime +7          # 7 天前的日志
find . -type f -size +100M              # 大于 100M 的文件
find . -name "*.tmp" -delete            # 批量删除（先去掉 -delete 预演）
find . -name "*.py" -exec wc -l {} +    # 批量统计（+ 表示一次性汇总传参）
grep -rl "old" . | xargs sed -i 's/old/new/g'   # 找到再批量替换
cmd1 && cmd2                            # 前者成功才执行后者
cmd1 || cmd2                            # 前者失败才执行后者
cmd > out 2>&1                          # 标准输出与错误一起重定向
cmd < in > out                          # 重定向输入输出
echo $?                                 # 上条命令退出码（0 成功）
```

### 4. 进程、网络与系统

```bash
ps aux | grep python        # 查进程（grep 自身也会命中，可加 [p]ython 技巧）
ps -ef | awk '{print $2, $8}'   # 取 PID 和命令
kill -9 12345               # 强杀
kill -l                     # 信号列表
top                         # macOS / Linux 自带；htop 需另装
lsof -i:8000                # 谁占了 8000 端口
lsof -p 12345               # 某进程打开的文件
ss -ltnp / netstat -tulnp   # 监听端口（macOS 用 netstat/lsof）
ping -c 4 host              # *nix 用 -c 指定次数（Windows 是 -n）
curl -I https://x.com       # 只看响应头
curl -X POST -d '{}' -H 'Content-Type: application/json' URL
ssh user@host               # 内置 OpenSSH（Win10+ 也有）
scp file user@host:/tmp/    # 远程复制
tar -czf out.tar.gz dir/    # 打包压缩
tar -xzf out.tar.gz         # 解包
ssh-keygen -t ed25519       # 生成密钥
```

### 5. Shell 本身

```bash
history | grep git          # 搜历史
!$                          # 上一条命令的最后一个参数
Ctrl+R                      # 反向增量搜索历史（bash/zsh）
echo $SHELL; echo $PATH
export FOO=bar              # 当前会话环境变量
source ~/.bashrc            # 使配置生效（zsh 为 ~/.zshrc）
alias ll='ls -la'           # 临时别名
run_in_background &         # 后台运行
jobs / fg / bg              # 作业控制
nohup cmd > log 2>&1 &      # 退出终端不挂断
```

### 6. macOS 独有（顺手记）

```bash
open .                      # 访达打开当前目录
open -a "Visual Studio Code" file
pbcopy < file               # 写入剪贴板
pbpaste > file              # 读剪贴板
codesign / xcode-select --install   # 装命令行工具
sw_vers                     # 系统版本
mdfind "keyword"            # Spotlight 命令行版
```

> 注意 macOS 是 BSD 系：`sed -i` 需要空串参数、`date` 用法不同、`grep -P` 默认没有（用 `-E` 或装 GNU grep）。

---

## 三、Windows 内置高频命令

### 1. CMD 常用

```bat
dir /a /s /b *.dll          :: /a 含隐藏 /s 递归 /b 只输出路径
cd /d D:\proj               :: 跨盘符切目录
type file.txt
findstr /s /n /i "error" *.log
tasklist | findstr java
taskkill /F /PID 1234
taskkill /F /IM node.exe
ipconfig /all
netstat -ano | findstr :8080
ping -n 4 host              :: Windows 用 -n 指定次数
tracert host
where python
set                         :: 列环境变量；set X=1 设置（仅当前会话）
setx JAVA_HOME "C:\..."     :: 永久写环境变量（重开终端生效）
whoami
systeminfo
sc query mysql              :: 查服务；sc stop/start 服务名
net start                   :: 列已启动服务
robocopy src dst /MIR /R:1 /W:1   :: 稳健复制/镜像（比 xcopy 可靠）
del /q file                 :: 安静删除
rmdir /s /q dir
mklink /D link target       :: 软链接（目录；/H 硬链接）
certutil -hashfile f SHA256
fc a.txt b.txt              :: 文件比较
start .                     :: 用资源管理器打开当前目录
```

> 通配与引号是 CMD 最大坑：路径含空格要整体加引号；`%VAR%` 立即展开。批量脚本建议直接写 PowerShell 或 Python。

### 2. PowerShell 常用

```powershell
# 文件
Get-ChildItem -Recurse -File | Where-Object Length -gt 1MB | Sort-Object Length -Desc
Get-Content app.log -Tail 50 -Wait        # 等价 tail -f
Select-String -Path .\src\*.py -Pattern "TODO" -Context 2,2
Get-ChildItem -Recurse -Filter *.tmp | Remove-Item -WhatIf   # -WhatIf 预演
# 进程 / 端口
Get-Process | Sort-Object CPU -Descending | Select-Object -First 10
Get-Process -Name node | Stop-Process -Force
Get-NetTCPConnection -State Listen | Select-Object LocalPort, OwningProcess
Get-NetTCPConnection -LocalPort 8000 | Select-Object -Expand OwningProcess
# 环境与命令
$env:Path -split ';'
$env:HTTP_PROXY = "http://127.0.0.1:7890"
Get-Command git -All
Get-Help Get-ChildItem -Examples
# 压缩/解压（Windows 自带）
Compress-Archive -Path .\dist\* -DestinationPath dist.zip
Expand-Archive dist.zip -DestinationPath .\dist
# 网络
Invoke-WebRequest https://example.com -OutFile index.html
Invoke-RestMethod https://api.github.com/repos/cli/cli | ConvertFrom-Json
Test-NetConnection 10.0.0.5 -Port 3389
# 其他
Get-FileHash file -Algorithm SHA256
Get-Command | Where-Object Source   # 找非内置的外部命令
```

**PowerShell 管道是对象，不是文本**：`Get-Process | Where-Object CPU -gt 10 | Select-Object Name, CPU`，所以 `Measure-Object`、`Group-Object`、`ConvertTo-Json`、`Format-Table` 才是它的 `wc/sort/awk` 对应物：

```powershell
Get-ChildItem -Recurse -File | Group-Object Extension | Sort-Object Count -Descending | Select Count, Name
Get-Content data.json -Raw | ConvertFrom-Json | Select-Object -Expand items
Get-Content data.json -Raw | ConvertFrom-Json | ConvertTo-Json -Depth 10
```

### 3. 三端都自带的"基础设施"

| 能力 | 说明 |
|------|------|
| `tar` | Windows 10 1803+ 内置 bsdtar，`tar -xzf` 可解 `.tar.gz`；macOS 同 |
| `curl` | Windows 10 1803+、macOS、主流 Linux 都内置（第三个文档推荐装过，这里也算系统可得） |
| OpenSSH | Windows 10+ 默认启用 `ssh`/`scp`/`ssh-keygen`（设置→可选功能） |
| `git` | **不是**系统自带（Windows 装 Git for Windows、macOS 装 Xcode CLT 后才有），故不列入本篇 |

---

## 四、最常用组合与避坑清单

**高频组合**

```bash
# 找端口占用并定位进程（三端各一版）
lsof -i:8080                                              # macOS / Linux
netstat -ano | findstr :8080                              # CMD
Get-NetTCPConnection -LocalPort 8080 | Select-Object OwningProcess   # PowerShell

# 日志排错三板斧
tail -f app.log | grep -i error          # *nix
Get-Content app.log -Wait | Select-String "error"   # PowerShell

# 统计目录下文件大小 TopN
du -ah . | sort -rh | head -n 10          # *nix
Get-ChildItem -Recurse -File | Sort-Object Length -Desc | Select -First 10 Name, Length   # PowerShell

# 批量重命名（把 *.txt 改成 *.md）
for f in *.txt; do mv "$f" "${f%.txt}.md"; done
Get-ChildItem *.txt | Rename-Item -NewName { $_.Name -replace '\.txt$','.md' }
```

**避坑**

- `rm -rf`、`rmdir /s /q`、`Remove-Item -Recurse -Force` 都不可撤销：先 `ls`/`dir`/`Get-ChildItem` 看清楚，PowerShell 可加 `-WhatIf` 预演。
- 变量中的路径可能含空格，shell 里一律加双引号：`"$file"` / `"$f"`。
- 文本差异：Windows 换行 `CRLF`、nix `LF`，跨端脚本处理可用 `tr -d '\r'` 或 `.gitattributes` 兜底。
- 相对路径 vs 绝对路径：写定时任务/计划任务时用绝对路径。
- `sudo` 只在 *nix 有；Windows 需"以管理员身份运行"终端（`runas` 不保留当前目录也不加载用户配置，慎用）。
- `sed -i`、`date -d`、`stat -c`、`grep -P` 属于 GNU 扩展，macOS 默认不支持，写跨平台脚本时改用 Python 或 `perl`。
