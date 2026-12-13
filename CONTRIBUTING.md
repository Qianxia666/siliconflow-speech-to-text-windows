# 贡献指南 · Contributing

感谢你愿意一起改进 siliconflow-speech-to-text-windows。本文档描述**可复制的本地开发流程**与
**提交前必须通过的五条自查**。提 PR 前请至少把「提交前自查」完整跑一遍，并把输出贴进 PR 描述。

## 1. 开发环境

需要 Python 3.9+（`py -3` 在 Windows 上指向已安装的 Python 3）。

### Windows

```bat
py -3 -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
```

### Linux / macOS

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
```

`requirements-dev.txt` 已包含运行时依赖（`-r requirements.txt`），**不要**再单独安装 `requirements.txt`。

## 2. 本地启动

```bash
python app.py    # 自动打开默认浏览器，默认 http://127.0.0.1:5000
```

若需要不自动开浏览器的生产型启动方式（Windows 由 `build_windows.bat` 打包的 exe 走同一路径）：

```bash
.venv/bin/python -c "from waitress import serve; import app; serve(app.app, host=app.HOST, port=app.SERVER_PORT)"
```

配置项通过 `.env` 或环境变量提供。`.env.example` 当前收录 `HOST`、`PORT`、
`RATE_LIMIT_PER_MINUTE`、`TRUST_PROXY`、`API_ACCESS_TOKEN` 等全部已实现变量。
下表按 `app.py` 实际默认值填写：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `HOST` | `127.0.0.1` | 监听地址（默认只绑回环；对外服务才改 `0.0.0.0` 并加反向代理） |
| `PORT` | `5000` | 监听端口 |
| `RATE_LIMIT_PER_MINUTE` | `60` | `/api/*` 每分钟固定窗口限流上限，`0` 表示关闭 |
| `API_ACCESS_TOKEN` | 空 | 保护 `/v1/*`（OpenAI 兼容接口）：设置后需 `Authorization: Bearer`，留空则 `/v1/*` 一律 `503`。**对 `/api/*` 无效**，`/api/*` 没有鉴权，因此默认只监听 `127.0.0.1` |

## 3. 提交前自查（五条，必须全绿）

Linux / macOS：

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check . --exclude .venv
.venv/bin/python -m compileall -q app.py
.venv/bin/python -m pip_audit -r requirements.txt
node tests/js/cooldown_state.test.mjs
```

Windows 把 `.venv/bin/python` 换成 `.venv\Scripts\python` 即可：

```bat
.venv\Scripts\python -m pytest -q
.venv\Scripts\ruff check . --exclude .venv
.venv\Scripts\python -m compileall -q app.py
.venv\Scripts\python -m pip_audit -r requirements.txt
node tests/js/cooldown_state.test.mjs
```

- 任何一条失败都**不要**提 PR；也不要在 PR 里写「应该能过」。
- 新增依赖后必须同时重跑 `pip_audit`，并在 PR 中贴出审计结论。

### 3.1 前端状态机测试（无需 npm）

`tests/js/cooldown_state.test.mjs` 用 Node 内置 `node:test` + `assert` 直接加载 `static/script.js`
的真实函数体，覆盖 429 限流冷却状态机（**5 个用例**）：

1. 429 后进入 45 秒冷却，提交按钮被禁用；
2. 重选文件（`clearResults()`）不得清零冷却；
3. 倒计时自然结束才解除冷却并恢复按钮；
4. 服务端新的 `Retry-After` 可覆盖冷却且不叠加 interval；
5. `clearResults()` 仍然清空结果文本。

要求 **Node.js 18+**（`node:test` 稳定版）。没有 `package.json`、不需要 `npm install`：

```bash
node --version                              # 需 v18.x 及以上
node tests/js/cooldown_state.test.mjs       # 期望末行：全部断言通过：5/5
```

改动 `static/script.js` 里任何与限流冷却（`startCooldown` / `resetCooldownOnUnload` / `renderCooldownNotice` /
`clearResults` / `updateButtons`）相关的逻辑，都必须先让这 5 个用例保持全绿。
**禁止**为了让用例通过而把 `resetCooldownOnUnload()` 重新加回 `clearResults()`——那等于让「重选文件」绕过 429 限流
（见 CHANGELOG「Fixed」）。

### 3.2 建议的 CI 步骤

若接入 GitHub Actions，按下面顺序执行即可复现本地自查（前 4 步是 Python，最后一步是 Node）：

```yaml
# .github/workflows/ci.yml（建议）
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: '3.11' }
      - uses: actions/setup-node@v4
        with: { node-version: '20' }
      # 1) 安装（运行时 + 开发依赖，含 ruff / pip-audit / pytest）
      - run: python -m pip install --upgrade pip
      - run: pip install -r requirements-dev.txt
      # 2) 后端测试
      - run: python -m pytest -q
      # 3) 静态检查
      - run: ruff check . --exclude .venv
      # 4) 依赖审计
      - run: pip-audit -r requirements.txt
      # 5) 前端状态机测试（无需 npm install）
      - run: node tests/js/cooldown_state.test.mjs
```

顺序固定为「安装 → pytest → ruff check → node 测试」：pytest 最慢且信息量最大，放前面能最快暴露功能性问题；
`ruff` 与 `pip-audit` 失败通常是风格或依赖问题；Node 测试只覆盖 `static/script.js` 的限流状态机，
放最后不阻塞前面步骤的诊断信息。


## 4. 代码风格与硬性约束

- **Flask 单文件结构**：项目刻意保持 `app.py` 单文件，新增路由时：
  - 必须带错误处理，并显式映射 4xx / 5xx 状态码（不允许把异常直接抛成 500 裸栈）；
  - 必须为新增路由补测试（`tests/`），覆盖正常路径与至少一个错误路径。
- **前端不使用 `innerHTML` 插入服务端文本**，一律 `textContent`；需要结构时用 `createElement`。
- **新增环境变量必须三处同步**：`app.py` 中的默认值、`.env.example`、`README.md` 配置说明。
  缺任何一处都视为不完整实现。
- 前端交互改动需覆盖 loading / empty / error 三态，并保持键盘可达与可见焦点。
- 不要引入无上下界的依赖版本约束（见 `requirements.txt` 顶部说明）。

## 5. PR 要求

- **小步提交**：一个 PR 只做一件事（一个修复或一个功能），不混入格式化大改。
- **描述必须含验证输出**：粘贴第 3 节五条命令的真实输出（至少贴 `pytest -q`、`ruff` 与
  `node tests/js/cooldown_state.test.mjs` 的结果行；前端测试的期望末行是「全部断言通过：5/5」）。
- **禁止提交**：`.env`（任何真实密钥）、`dist/`、`*.exe`、`.venv/`、缓存目录。
  这些已在 `.gitignore` 中忽略，若发现被跟踪请先 `git rm --cached`。
- 安全相关问题请按 `SECURITY.md` 的流程私下报告，不要直接开公开 Issue。
- 提交信息建议使用 `feat:` / `fix:` / `docs:` / `test:` / `refactor:` / `chore:` 前缀。
