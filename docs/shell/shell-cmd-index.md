[TOC]

# 常用 Shell 命令索引

记录日常开发与运维中高频使用的 shell 命令，按场景分类，便于快速查阅。示例默认在 **bash / Git Bash（Windows）** 下可运行；标注「Linux/macOS」的命令在 Windows 上需换算或用替代方案。

约定：`<...>` 表示必填参数，`[...]` 表示可选参数。

## 目录与文件

| 命令 | 作用 | 示例 |
|------|------|------|
| `pwd` | 显示当前目录 | `pwd` |
| `ls -lah` | 列出文件（含隐藏、大小、人类可读） | `ls -lah` |
| `cd` | 切换目录 | `cd /path/to/dir`，`cd ..`，`cd ~` |
| `mkdir -p` | 创建多级目录 | `mkdir -p docs/shell` |
| `cp -r` | 递归复制目录 | `cp -r src/ dst/` |
| `mv` | 移动 / 重命名 | `mv old.txt new.txt` |
| `rm -rf` | 递归强制删除（谨慎） | `rm -rf build/` |
| `touch` | 创建空文件 / 更新时间戳 | `touch a.txt` |
| `ln -s` | 创建符号链接 | `ln -s target link` |
| `find` | 按条件查找文件 | `find . -name "*.py"` |
| `du -sh` | 查看目录占用大小 | `du -sh ./*` |
| `df -h` | 查看磁盘剩余空间 | `df -h` |

## 查看文件内容

| 命令 | 作用 | 示例 |
|------|------|------|
| `cat` | 输出整个文件 | `cat file.txt` |
| `less` / `more` | 分页查看 | `less file.txt`（`q` 退出） |
| `head` / `tail` | 查看开头 / 结尾 | `tail -n 50 app.log`，`tail -f app.log` 实时跟随 |
| `wc` | 统计行数 / 单词 / 字节 | `wc -l file.txt` |
| `nl` | 带行号输出 | `nl -ba file.txt` |
| `diff` | 比较两个文件 | `diff a.txt b.txt` |

## 文本处理

| 命令 | 作用 | 示例 |
|------|------|------|
| `grep` | 搜索匹配行 | `grep -rn "TODO" src/`，`-i` 忽略大小写，`-v` 反选 |
| `rg` | ripgrep，更快的递归搜索（默认忽略 `.gitignore` 中的文件） | `rg "TODO" src/`，`rg -n "foo"`，`rg -i "foo"` 忽略大小写，`rg -v "foo"` 反选（同 `grep -v`），`rg -l "foo"` 只列文件名，`rg --files` 列出文件 |
| `sed` | 流式编辑 | `sed 's/foo/bar/g' file`，`sed -i` 原地修改（注意跨平台差异） |
| `awk` | 按列处理 | `awk -F',' '{print $1}' data.csv` |
| `sort` | 排序 | `sort -u file`（去重排序），`sort -k2 -n` 按第 2 列数值排序 |
| `uniq` | 去重（常配合 `sort`） | `sort file \| uniq -c` |
| `cut` | 按单字符分隔符取列，最贴合管道风格 | `cut -d: -f1 /etc/passwd`，`cat a.txt \| cut -d' ' -f1 \| sort \| uniq -c`；连续空格会产生空字段 |
| `duck-cut`（本项目） | 按模板取列，默认按任意空白切分（连续空格自动压缩），`{fN}` 从 1 开始编号 | `cat a.txt \| duck-cut "{f1},{f2}"`，`duck-cut -d, "{f1},{f3}"`，`duck-cut` 默认取第 1 列；越界字段输出空串 |
| `mlr`（Miller） | 现代列处理工具，需另行安装，支持按列名取列；**不自动猜分隔符**，需 `--fs` 指定 | `mlr --nidx cut -f 1 a.txt`，`mlr --csv cut -f name a.csv`，`mlr --csv --fs semicolon cut -f name a.txt` |
| `csvcut`（csvkit） | 自动嗅探分隔符（逗号 / tab / 空格，扫前 1024 字节），最贴近管道风格 | `cat a.txt \| csvcut -c 1 \| sort \| uniq -c`；猜错时用 `--snifflimit 0 --no-inference` 关掉嗅探与类型推断 |
| `duckdb` | SQL 方式读表格，自动检测分隔符（`,` `\|` `;` 制表符）、引号、表头、类型 | `duckdb -c "SELECT Prompt FROM sniff_csv('a.csv')"` 查看识别结果；`duckdb -c "SELECT column0 FROM read_csv_auto('a.txt')"` 取第 1 列 |
| `tr` | 字符替换 | `tr '[:lower:]' '[:upper:]'` |
| `paste` | 按行合并 | `paste a.txt b.txt` |
| `tee` | 输出到屏幕并写文件 | `cmd \| tee out.log` |
| `xargs` | 把标准输出转成参数 | `find . -name "*.log" \| xargs rm` |

## 管道与重定向

```sh
cmd > out.txt        # 标准输出覆盖写文件
cmd >> out.txt       # 追加写
cmd 2> err.txt       # 标准错误写文件
cmd > out.txt 2>&1   # 输出与错误都写文件
cmd | next-cmd       # 管道：前一个的输出作为后一个的输入
cmd1 && cmd2         # 前一个成功才执行后一个
cmd1 || cmd2         # 前一个失败才执行后一个
```

## 压缩与归档

| 命令 | 作用 | 示例 |
|------|------|------|
| `tar` | 打包 / 解包 | `tar -czf a.tar.gz dir/`，`tar -xzf a.tar.gz` |
| `zip` / `unzip` | zip 压缩 / 解压 | `unzip -l a.zip` 查看内容 |
| `gzip` / `gunzip` | gzip 压缩 / 解压 | `gzip file` |

## 进程与系统

| 命令 | 作用 | 示例 |
|------|------|------|
| `ps` | 查看进程 | `ps aux`（Linux/macOS），Windows 用 `tasklist` |
| `top` / `htop` | 查看实时资源占用 | `top` |
| `kill` | 终止进程 | `kill -9 <pid>` |
| `jobs` / `fg` / `bg` | 后台任务管理 | `cmd &` 后台运行 |
| `which` / `where` | 查找命令位置 | `which python`，Windows 用 `where python` |
| `env` | 查看 / 设置环境变量 | `env \| grep PATH` |
| `history` | 查看命令历史 | `history \| tail` |
| `uname -a` | 查看系统信息 | Linux/macOS |

## 网络

| 命令 | 作用 | 示例 |
|------|------|------|
| `curl` | 请求 URL | `curl -I https://example.com` 只看响应头 |
| `wget` | 下载文件 | `wget <url>` |
| `ping` | 测试连通性 | `ping -c 4 example.com`（Windows 用 `-n`） |
| `ssh` | 远程登录 | `ssh user@host` |
| `scp` | 远程拷贝 | `scp file user@host:/path/` |
| `netstat` / `ss` | 查看端口与连接 | `netstat -ano`（Windows），`ss -ltnp`（Linux） |
| `lsof -i` | 查看端口占用进程 | `lsof -i :8000`（Linux/macOS），Windows 用 `netstat -ano \| findstr :8000` |

## Git 相关

Git 的常用命令与示例见 [git-examples.md](../git-examples.md)，这里只列最高频的几条：

```sh
git status                      # 查看工作区状态
git add . && git commit -m "msg"  # 暂存并提交
git pull --rebase               # 拉取并变基
git push                        # 推送
git log --oneline --graph -n 10 # 查看提交历史
git diff <file>                 # 查看未暂存改动
git stash / git stash pop       # 暂存 / 恢复现场
git checkout -- <file>          # 丢弃文件改动（谨慎）
```

## duck-rush 项目常用命令

```sh
python install.py                          # 安装全部工具与依赖
python scripts/run_tests.py                # 运行全量测试（pytest + coverage + JS）
python scripts/run_tests.py -k <关键词>     # 按用例名过滤
python scripts/run_tests.py --no-coverage  # 关覆盖率，避免误触发大批量删除告警
python duck_rush/duck.py list              # 列出所有已注册命令
python duck_rush/web-tools/duck-web-tools.py  # 启动 Web 工具
python -m mypy <改动文件...>                # 类型检查（改动提交前必跑）
```

> 注意：本项目全量测试需要系统 Python 3.11（含 pytest）；托管 Python 3.13 无 pytest，会失败。

## Windows / Git Bash 注意事项

- Windows 上 `rm -rf`、`cp -r`、`grep` 等在 Git Bash 中可用；纯 `cmd.exe` 下语法不同。
- 路径含空格务必加引号：`cd "C:/Program Files"`。
- 用户级 Python 与托管 Python 可能是不同版本/依赖集合，跑脚本前确认解释器：
  ```sh
  which python; python --version
  ```
- 不要把项目数据写到仓库或临时目录，本项目命令数据统一放 `~/.duck-rush/data/`。
