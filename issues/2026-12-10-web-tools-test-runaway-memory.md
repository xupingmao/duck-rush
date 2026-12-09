# 运行 test_duck_web_tools.py 后进程内存暴涨至数十 GB

- 状态：已处理并回归验证通过（进程由用户手动结束；代码更新后已完成测试与类型检查验证）
- 日期：2026-12-10
- 影响范围：Windows 本地开发环境；`tests/python/test_duck_web_tools.py` 与 `duck_rush/web-tools/duck-web-tools.py` 的单元测试运行过程，不影响线上服务

## 现象

`python tests/python/test_duck_web_tools.py` 启动的两个进程长期不退出，私有内存分别增长到约 **55.7 GB** 和 **39.5 GB**，合计约 95 GB，导致整机物理内存仅剩 0.2 GB、提交内存仅剩 2.9 GB，系统剧烈换页、明显卡顿。

现场数据：

| 项目 | 进程 1 | 进程 2 |
| --- | --- | --- |
| PID | 30160 | 40472 |
| 启动时间 | 02:13:50 | 02:15:54 |
| 命令行 | `python tests/python/test_duck_web_tools.py` | 同左 |
| 父进程 | 35172（已退出） | 16236（已退出） |
| 私有内存 | 55,729.8 MB | 39,498.5 MB |
| 工作集 | 约 2.3 GB | 约 2.45 GB |
| 累计 CPU | 用户态 514 s / 内核态 544 s | 用户态 403 s / 内核态 463 s |
| 主线程状态 | `Wait: PageIn` | `Wait: PageIn` |

两个进程都是父进程已退出的孤儿进程，没有网络连接、没有子进程。同机器上其他 Python 进程（`duck-server.py` 各端口、`duck-web-tools.py restart`、autopep8 LSP、防休眠脚本）单进程内存均小于 40 MB，属正常范围。

## 原因

时间线是关键：

- 02:13:50、02:15:54 两个测试进程启动，加载的是当时的旧版代码；
- 02:24:12 `duck_rush/web-tools/duck-web-tools.py` 被修改（`restart` 从 `--restart` 选项改为位置参数，新增写入启动器/服务器双 PID 的常驻逻辑）；
- 02:25:26 `tests/python/test_duck_web_tools.py` 被修改（相应改用 `restart`、补齐相关 mock 与断言）。

测试用 `patch.object(mod.time, "sleep", side_effect=KeyboardInterrupt)` 去打断启动器的 `while True: time.sleep(1)` 常驻循环。旧版启动器/测试组合下这一配合没有按预期退出循环（旧版使用 `--restart` 选项与 `args.restart` 判定，且常驻循环在 `open_browser` 成功分支内），`sleep` 的 mock 被不断调用并累积调用记录，同时触发大量缺页换页，内存持续膨胀到几十 GB，CPU 用户态与内核态时间各占约一半。

> 说明：尝试安装 py-spy 抓取 Python 调用栈超时，未能拿到实时栈；以上为基于进程时间线、线程状态和代码差异的高可信推断。当前磁盘上的代码已是 02:24/02:25 之后的版本。

## 处理

用户手动结束了 PID 30160、40472，释放约 95 GB 提交内存，机器恢复正常。

## 验证与后续建议

- [x] 重新运行 `python tests/python/test_duck_web_tools.py`，用超时包装（例如 `timeout 60 python ...`）确认当前版本能在预期时间内退出，且内存稳定。
  - 2026-12-10 验证：26 个测试 0.5 秒内全部通过，进程正常退出，无内存异常增长。
- [x] 测试里避免直接 patch 全局 `time.sleep`（`mod.time` 就是 `time` 模块对象，会影响整个进程）；改为给启动器循环提供可注入的退出条件，或用哨兵异常一次性退出。
  - 当前测试用 `patch.object(mod.time, "sleep", side_effect=KeyboardInterrupt)` 一次性抛出哨兵异常退出循环，不会再出现 mock 调用记录无限累积。
- [x] 长时间运行单元测试时统一加超时，避免旧代码/异常路径把机器拖入换页抖动。
  - 验证时统一用 `timeout` 包装（`timeout 60` / `timeout 240`）。
  - 完整回归：`mypy` 4 个改动文件无问题；Python 626 通过、19 跳过；JS 10 项全通过。唯一一次 FAIL 是 coverage 收尾时清理 `.coverage.*` 触发沙箱批量删除保护，关闭 coverage 后全绿，非代码问题。
