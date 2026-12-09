# 测试目录

本项目所有自动化测试都放在这里，被测代码仍在 `duck_rush/` 与 `duck_utils/`。

## 结构

- `python/` — Python 测试（`test_*.py`），用 pytest 运行，仅依赖标准库的测试也可直接 `python <文件>` 运行
- `js/` — JavaScript 测试（`*.test.js`），用 `node <文件>` 运行
- `python/import_test/` — import 行为验证用的辅助文件，不是测试用例

## 路径约定

测试文件通过统一的 `PROJECT_ROOT` 锚点定位被测代码，不依赖测试文件自身的物理位置：

```python
PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
SCRIPT = os.path.join(PROJECT_ROOT, "duck_rush", "text", "duck-json.py")
```

```js
const path = require('path');
const PROJECT_ROOT = path.resolve(__dirname, '../..');
const HERE = path.resolve(PROJECT_ROOT, 'duck_rush/web-tools/js');
```

新增测试请沿用该约定，并把文件放进对应子目录。

## 运行

```bash
python scripts/run_tests.py                 # 全部测试（含覆盖率）
python scripts/run_tests.py tests/python    # 只跑 Python 测试
python scripts/run_tests.py -k dir_util     # 按用例名过滤
python scripts/run_tests.py --no-coverage -v
```
