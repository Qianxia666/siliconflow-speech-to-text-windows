# Changelog · 变更日志

本项目所有值得记录的变更都写在这里。

格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本 SemVer 2.0.0](https://semver.org/lang/zh-CN/)。
分类固定为：`Added`（新增）、`Changed`（变更）、`Deprecated`（弃用）、
`Removed`（移除）、`Fixed`（修复）、`Security`（安全）。

## [Unreleased]

本轮（2026-12-11）已落地、尚未发版的变更。分类按 Keep a Changelog 固定顺序，未使用的分类不列。

### Added

- **测试套件扩至 186 个用例**（`tests/` 共 11 个文件：`conftest.py` + 10 个测试模块）。
  新增 `test_frontend_contract.py`（`app_config` 字段齐全、`request_timeout_ms` 覆盖整条重试链且为整数毫秒、
  模板确实把配置传给前端）；`test_rate_limit.py` 增补「伪造 `X-Forwarded-For` 换不出新键 / `TRUST_PROXY` 开关语义」；
  `test_health.py:62-63` 断言安全响应头。实测：`pytest -q` → **186 passed in 1.83s**。
- 新增环境变量 **`TRUST_PROXY`**（`app.py:181`，默认空 = 关闭）：是否信任反向代理写回的 `X-Forwarded-For`。
  关闭时限流按 TCP 对端地址计数；仅当服务置于自己可控的反向代理之后、且回源端口不可被客户端直连时，
  才置为 `1` / `true` / `yes`。
- 前端消费限流响应的 **`Retry-After`**（`static/script.js:375-381`）：按服务端给出的秒数进入冷却倒计时
  （冷却状态 `:161-163`、冷却判定 `:607`、冷却提示渲染 `:627-638`，异常大的值有上限保护 `:30`），
  冷却期内禁用提交，不再让用户盲猜等待时长。
- `templates/index.html:10` 新增 `<meta name="app-config" content="{{ app_config|tojson|forceescape }}">`，
  后端配置随页面下发；前端由 `readAppConfig()`（`static/script.js:44`）解析，结果落在 `APP_CONFIG`（`:76`）。

### Changed

- 前端请求超时不再硬编码：改读后端下发的 `app_config.request_timeout_ms`（当前 **960000 ms**，
  即 `(API_TIMEOUT_SECONDS × RETRY_ATTEMPTS + 60) × 1000` = 300×3+60 秒；定义 `app.py:168`，下发 `app.py:1211-1217`）。
  调整后端超时或重试次数时前端自动跟随，避免「后端还在重试、前端已放弃」的假失败。
- `countCharacters()`（`static/script.js:197`）改为索引循环累计，去掉每次输入都新建数组 / `filter` 的分配，
  降低长文本输入时的计时抖动；代理对（emoji）计数行为不变（自测样例见 `:195`）。
- **README**：配置表补 `TRUST_PROXY` 行；删除「`.env.example` 未收录 `HOST` / `RATE_LIMIT_PER_MINUTE`」的临时说明，
  三项现已全部随示例文件提供；「安全与隐私」补「限流 key 默认不信任 `X-Forwarded-For`」；
  基线表与目录结构的用例数由旧值 157 校正为实测的 186（`pytest -q` 实测输出见本节 Added 首条）。

### Fixed

- 复制按钮点击后无视觉反馈：`.cmd.copied-success` / `.cmd.copied-error` 此前缺样式。
  现为 `static/style.css:311-313`、`:319-321`，并用 `:not(:disabled)` 提高特异性，
  避免被通用 `.cmd:hover / :active`（权重 0,2,0，见 `:304` 注释）覆盖。
- **限流冷却期内重新选择文件不再绕过 429 限流**：`clearResults()`（`static/script.js:580-591`）
  原先会连带调用 `clearCooldown()`（历史名，现名 `resetCooldownOnUnload`，定义见 `static/script.js:649`），而它正是 `handleSelectedFile()` 选文件时的必经路径 ——
  用户被 429 拦下后只要再点一次「选择文件」，冷却计数就被清零、提交按钮立刻复活，
  限流形同虚设。现 `clearResults()` 只清结果文本与视图状态，**不再触碰冷却状态**；
  冷却仅剩两条结束路径：`startCooldown()` 倒计时自然归零，或服务端新的 `Retry-After` 覆盖。
  同时补充冷却期提示文案：`renderCooldownNotice()`（`static/script.js:627-638`）把冷却状态渲染成
  独立 `role="status"` + `aria-live="polite"` 的提示条，文案为
  「已触发限流，`N` 秒后可再次提交。」（`:637`），倒计时每秒刷新（`:671`），
  让用户在等待期间看到确切剩余秒数而不是反复点击试错。
  回归：`node tests/js/cooldown_state.test.mjs` → **5/5 PASS**（含「重选文件（clearResults）不得清零冷却」）。

### Security

- **默认监听地址收紧为回环**：`HOST` 默认值由 `0.0.0.0` 改为 `127.0.0.1`（`app.py:172`，改前见 `[0.1.0]` 段），未显式配置时只有本机能访问，启动横幅显示 `http://127.0.0.1:<PORT>/`。
  需要局域网访问必须显式设 `HOST=0.0.0.0`；此时启动横幅会告警并提示配合反向代理与访问控制（`app.py:1740-1766` 启动段逻辑未变，仅默认值变化）。
  回归：`tests/test_rate_limit.py::test_default_host_binds_loopback_only` 断言模块级 `HOST == "127.0.0.1"` 且 `_trusted_origin_hosts()` 只含回环主机名；`tests/test_startup_banner.py` 覆盖默认与显式通配两种横幅。
- **限流 key 不再无条件信任 `X-Forwarded-For`**：默认关闭 `TRUST_PROXY`（`app.py:181`），按 TCP 对端地址计数，
  防止客户端伪造该头把限流键换成任意值从而完全绕过限流；计数器 key 注册表另有上限
  `RATE_LIMIT_MAX_TRACKED_KEYS = 10000`，防止伪造来源头把内存撑爆。
- 跨站 `Origin` 拦截：来自非允许来源的跨站请求返回 `403`（行为不变，本轮补回归用例覆盖）。
- 安全响应头：所有响应统一附加 `X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy` 等
  （行为不变，本轮补回归用例覆盖，见 `test_health.py:62-63`）。
- **上游错误回显脱敏**：`_truncate_detail` 统一经过 `_redact_secrets`（配置的 key 与 `sk-` 形态 token），
  避免未认证的 `/api/*` 调用方从上游错误体里拿到密钥；与 Docker/Linux 版行为对齐。
- **通配监听下的跨站守卫**：`HOST=0.0.0.0/::` 时允许 IP 字面量来源（局域网直连），仍拒绝域名来源
  （防 DNS rebinding）；通过域名访问需在 `ALLOWED_ORIGIN_HOSTS` 显式登记。

### Planned

> 以下为**尚未实现**的待办，不含任何已完成项。

- 在 `app.py` 中引入统一的版本号常量（当前仍无版本号常量，`0.1.0` 仅是 `## [0.1.0]` 的文档快照号）。
- README 补界面截图与 Demo 链接：当前环境无浏览器、无 playwright，无法做真机渲染走查，
  截图须在真实浏览器中产出（缺口记录见 `findings/P5_ui_ux.md` §五-1）。

## [0.1.0] - 2026-12-10

首个基线快照：在原有可运行版本上补齐测试、安全默认值、依赖约束与仓库文档。
此版本尚无 git tag，链接在打 tag 后自动生效（见文末）。

### Added

- 测试套件：新增 `tests/` 共 8 个文件（`conftest.py` + 7 个测试模块，覆盖鉴权、文本分块、
  环境变量解析、健康检查、限流、文本流水线、转写接口）。
  实测：`pytest -q` → **157 passed**。
- 安全默认值：
  - `after_request` 统一附加安全响应头（含 `X-Content-Type-Options`、
    `X-Frame-Options`、`Referrer-Policy` 等）。
  - `/api/*` 固定窗口限流：超限返回 `429` 并带 `Retry-After`；
    由 `RATE_LIMIT_PER_MINUTE` 控制，默认 `60`，设为 `0` 关闭限流。
  - 跨站 `Origin` 拦截：来自非允许来源的跨站请求返回 `403`。
  - 新增 `HOST` 环境变量（默认 `0.0.0.0`），监听地址可通过环境变量覆盖。
- `requirements-dev.txt`：开发依赖与运行时依赖分离，不随产品发布、不打包进 exe。
- 仓库文档：新增 `SECURITY.md`、`CONTRIBUTING.md`、`CHANGELOG.md`。

### Changed

- `requirements.txt`：每个依赖改为「下界 + 上界」约束（如 `Flask>=3.1.3,<4`），
  避免上游破坏性发版或抢注发版在无人察觉时进入发布包。
- `requirements-dev.txt`：钉住 `setuptools>=84.1,<85`（旧版本存在已披露漏洞），
  并加入 `pytest` / `ruff` / `pip-audit`。
- 前端交互：补齐 loading / empty / error 三态与骨架提示，补充可访问性标注与键盘可达性，
  深色模式全量适配。
- README：校正与实际行为不一致的描述；未完成的项如实标注为未完成，不提前写成已完成。

### Security

- 前端渲染服务端文本改用 `textContent`，不再使用 `innerHTML`，消除插入型 XSS 路径。
- 请求取消改用 `AbortController`，避免重复请求与旧响应覆盖新结果。
- 仓库卫生：`.gitignore` 忽略 `dist/`、`*.exe` 与测试/静态检查缓存，防止二进制与缓存入库。

[Unreleased]: https://github.com/Qianxia666/siliconflow-speech-to-text-windows/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Qianxia666/siliconflow-speech-to-text-windows/releases/tag/v0.1.0
