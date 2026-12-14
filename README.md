<p align="right"><a href="#简体中文">简体中文</a> | <a href="#english">English</a></p>

# 语音转文字 · Windows 单文件版

> 双击一个 exe 在本机启动语音转写服务：上传音频得到文字稿，可选做文本校准、智能摘要与结构化笔记。目标机器无需安装 Python。

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776AB.svg)](requirements.txt)
![Platform: Windows](https://img.shields.io/badge/platform-Windows-0078D6.svg)
[![CI](https://github.com/Qianxia666/siliconflow-speech-to-text-windows/actions/workflows/ci.yml/badge.svg)](https://github.com/Qianxia666/siliconflow-speech-to-text-windows/actions/workflows/ci.yml)

<a id="简体中文"></a>

## 简体中文

### 项目简介

本仓库把上游 [Qianxia666/siliconflow-speech-to-text](https://github.com/Qianxia666/siliconflow-speech-to-text) 的单文件 Flask 应用打包成 Windows 可执行程序：`app.py` 通过 PyInstaller `--onefile` 打成 `SiliconflowSTT.exe`，`templates/` 与 `static/` 用 `--add-data` 一并内嵌。运行时由 waitress 在本地监听，1.5 秒后自动打开默认浏览器访问 `http://127.0.0.1:5000`；音频与文本只发送到你在 `.env` 里配置的 OpenAI 兼容接口，不经过任何第三方中转。

与 Linux 版的差异只在交付方式：

| 维度 | Windows 单文件版（本仓库） | 上游 Linux 版 |
| --- | --- | --- |
| 交付物 | `SiliconflowSTT.exe`（PyInstaller onefile） | Python 源码 |
| 运行前提 | 双击即可，无需 Python | 需 Python 3.9+ 与依赖 |
| 配置位置 | 与 exe 同目录的 `.env` | 工作目录 `.env` 或环境变量 |
| 构建方式 | `build_windows.bat` 调用 PyInstaller | 无 exe 构建步骤 |

### 核心特性

- **双击即用** — 单个 `SiliconflowSTT.exe` 内含模板与静态资源，目标机不需要 Python、pip 或虚拟环境。
- **本地 Web UI** — waitress 启动后自动打开 `http://127.0.0.1:5000`，支持点选或拖拽音频、原文/摘要/笔记三视图切换、一键复制、随时取消进行中的请求。
- **可配置的转录上游** — 用 `S2T_API_URL`、`S2T_API_KEY`、`S2T_MODEL` 指向任意 OpenAI 兼容的转录端点，默认硅基流动与 `FunAudioLLM/SenseVoiceSmall`。
- **文本校准** — 用对话模型消除停顿、重复、语气词与同音错字；校准失败时自动回退到原始转写并附提示。
- **智能摘要** — Map/Reduce 两段式：按 `CHUNK_TARGET_SIZE` 分块并发提要点，再归并成连贯摘要。
- **结构化笔记** — 按「草稿 → 自查 → 优化」的提示词链生成笔记，长文本同样分块后归并。
- **长文本与失败重试** — 超过 `CHUNK_PROCESSING_THRESHOLD` 字符才启用分块；上游返回 408、425、429、500、502、503、504 时按指数退避重试（基数 × 2ⁿ + 抖动，单次最长 60 秒），用尽后返回明确错误。
- **OpenAI 兼容对外接口** — 暴露 `s2t-calibrated`、`s2t-summarized` 两个虚拟模型，供第三方客户端直接调用，Bearer Token 鉴权。
- **默认只监听本机** — `HOST` 默认 `127.0.0.1`；`/api/*` 另有限流、跨站 Origin 拦截与安全响应头。

### 工作原理

```mermaid
flowchart LR
    A["双击 SiliconflowSTT.exe"] --> B["读取 exe 同目录 .env<br/>已存在的环境变量优先"]
    B --> C["waitress 监听 HOST:PORT"]
    C --> D["浏览器打开 Web UI<br/>http://127.0.0.1:5000"]
    D --> E["选择或拖入音频"]
    E --> F["POST /api/transcribe"]
    F --> G["请求 S2T_API_URL"]
    G --> H["上游 STT 返回文本"]
    H --> I{"OPT_API_KEY 已配置?"}
    I -->|是| J["校准 / 摘要 / 笔记"]
    I -->|否| K["仅返回转写文本"]
    J --> L["结果渲染到页面"]
    K --> L
```

第三方客户端走另一条入口：`POST /v1/audio/transcriptions`（Bearer 鉴权）同样进入上游转录，按 `model` 决定是否继续校准或摘要。

### 快速开始

#### 直接使用 exe

1. 到 [Releases](https://github.com/Qianxia666/siliconflow-speech-to-text-windows/releases) 下载 `SiliconflowSTT.exe`。仓库不跟踪构建产物（`dist/`、`*.exe` 已在 `.gitignore` 中忽略），若 Releases 暂无可用的 Windows 版本，请按下一节自行构建。
2. 新建一个专用目录，把 exe 与 `.env` 放在同一层。
3. 复制 [.env.example](.env.example) 为 `.env`，至少填写三项：

   ```ini
   S2T_API_URL=https://api.siliconflow.cn/v1/audio/transcriptions
   S2T_API_KEY=sk-你的密钥
   S2T_MODEL=FunAudioLLM/SenseVoiceSmall
   ```

4. 双击 exe，或从 PowerShell 启动：

   ```powershell
   Start-Process .\SiliconflowSTT.exe
   ```

启动后会弹出一个控制台窗口，打印配置检查与监听地址，**不要关闭**；浏览器随后自动打开 `http://127.0.0.1:5000`。目标目录形如：

```text
D:\SiliconflowSTT\
├─ SiliconflowSTT.exe
└─ .env
```

> exe 只读取自己所在目录的 `.env`，不会去别处查找；`.env` 也不会被打进 exe。
> 未签名程序首次运行可能触发 SmartScreen，选择「更多信息 → 仍要运行」。

#### 从源码构建 exe

需要 Python 3.9+，安装时勾选 **Add python.exe to PATH**。

```powershell
git clone https://github.com/Qianxia666/siliconflow-speech-to-text-windows.git
cd siliconflow-speech-to-text-windows
.\build_windows.bat
```

`build_windows.bat` 依次做三件事：检查 Python、安装 `requirements.txt` 与 `pyinstaller`、调用 PyInstaller。等价的手动命令是：

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --console --name SiliconflowSTT `
  --add-data "templates;templates" --add-data "static;static" app.py
```

产物为 `dist\SiliconflowSTT.exe`。`--add-data` 中的 `;` 是 Windows 分隔符，macOS / Linux 上要换成 `:`；`--console` 保留控制台窗口，便于查看启动日志。

#### 局域网访问

默认 `HOST=127.0.0.1`，仅本机可访问。需要从手机或另一台电脑使用时，在 `.env` 中显式修改并重启 exe：

```ini
HOST=0.0.0.0
PORT=5000
```

用 `ipconfig` 查看本机 IPv4 地址，然后在其他设备访问 `http://192.168.x.x:5000`。

- 用 IP 直连：`HOST` 为通配地址时，跨站守卫放行 IP 字面量来源，无需额外配置。
- 用域名访问（例如反向代理后的 `stt.example.com`）：必须把来源写入 `ALLOWED_ORIGIN_HOSTS=stt.example.com:443`（反向代理对外是 80/443 时必须显式带端口；只写主机名按 `PORT` 解析），否则 `POST /api/*` 返回 `403`。
- `HOST` 设为具体网卡 IP 时，自动打开的 `127.0.0.1` 不可用，请直接访问该 IP。
- 监听所有网卡时启动横幅会额外告警。`/api/*` 没有鉴权，任何能连上端口的人都能消耗你的上游额度，因此对外提供服务时应放在反向代理之后并设置 `API_ACCESS_TOKEN`，详见[安全设计](#安全设计)。

### 配置项

`.env` 必须与 exe 同目录，格式为 `KEY=VALUE` 一行一项，`#` 开头为注释；行首的 `export ` 与包裹值的单/双引号会被去掉。文件须为 UTF-8（允许 BOM）；若用记事本另存为 ANSI（GBK），程序会按 GBK 回退读取并打印告警。解码结果若含 NUL 或替换字符（例如 UTF-16、Big5 被误读），视为编码不可信，整份文件忽略并告警。已存在的同名环境变量优先于 `.env` 中的值。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `S2T_API_URL` | `https://api.siliconflow.cn/v1/audio/transcriptions` | 语音转写接口，必须是 http/https URL |
| `S2T_API_KEY` | 空 | 语音转写密钥；为空时页面显示「未配置」 |
| `S2T_MODEL` | `FunAudioLLM/SenseVoiceSmall` | 随请求发给上游的模型名 |
| `OPT_API_URL` | `https://api.openai.com/v1/chat/completions` | 对话接口；换用硅基流动时须显式改地址 |
| `OPT_API_KEY` | 空 | 文本处理密钥；为空则校准、摘要、笔记全部不可用 |
| `OPT_MODEL` | 空 | 默认对话模型 |
| `CALIBRATION_MODEL` | 同 `OPT_MODEL` | 校准专用模型 |
| `SUMMARY_MODEL` | 同 `OPT_MODEL` | 摘要专用模型 |
| `NOTES_MODEL` | 同 `OPT_MODEL` | 笔记专用模型 |
| `API_ACCESS_TOKEN` | 空 | `/v1/*` 的 Bearer Token；留空时 `/v1/*` 一律 `503`；对 `/api/*` 无效 |
| `HOST` | `127.0.0.1` | 监听地址；只有 `0.0.0.0` 等通配值才监听所有网卡 |
| `PORT` | `5000` | 监听端口，允许 1–65535 |
| `ALLOWED_ORIGIN_HOSTS` | 空 | 允许跨站调用 `/api/*` 的主机名，逗号分隔；可写成 `host:port`，反向代理对外是 80/443 时必须显式写端口 |
| `RATE_LIMIT_PER_MINUTE` | `60` | `/api/*` 与 `/v1/*` 每客户端每分钟的固定窗口上限，两个接口各自独立计数；`0` 关闭；`/v1/models` 不计数 |
| `TRUST_PROXY` | 空（关闭） | 取 `X-Forwarded-For` 最右一跳作为限流键；仅在自己可控的反向代理之后开启 |
| `MAX_UPLOAD_MB` | `100` | 单个音频上传上限（MB），请求体上限另加 1 MB 的 multipart 余量 |
| `MAX_TEXT_CHARS` | `250000` | 单次处理的文本字符上限 |
| `API_TIMEOUT_SECONDS` | `300` | 单次上游请求超时，允许 5–1800 秒 |
| `RETRY_ATTEMPTS` | `3` | 单次上游调用的尝试次数，允许 1–10 |
| `RETRY_BACKOFF_SECONDS` | `2` | 指数退避基数（秒）：第 n 次失败后等待 `基数 × 2ⁿ + 抖动`，单次最长 60 秒；允许 1–60 |
| `CHUNK_TARGET_SIZE` | `5000` | 长文本分块大小，允许 500–50000 字符 |
| `CHUNK_PROCESSING_THRESHOLD` | `5500` | 超过该字符数才启用分块，且不小于 `CHUNK_TARGET_SIZE` |
| `MAX_CONCURRENT_WORKERS` | `3` | 分块并发数，允许 1–16 |
| `S2T_NO_BROWSER` | 空 | 设为 `1` 时启动不自动打开浏览器 |

超出范围的整数会回退到默认值并在控制台打印告警，坏配置不会让服务起不来。[.env.example](.env.example) 收录了核心项（`HOST`、`ALLOWED_ORIGIN_HOSTS` 以注释形式给出）；`RATE_LIMIT_PER_MINUTE`、`TRUST_PROXY`、`S2T_NO_BROWSER` 需自行添加。

启用文本处理时，硅基流动的配置示例：

```ini
OPT_API_URL=https://api.siliconflow.cn/v1/chat/completions
OPT_API_KEY=sk-你的密钥
OPT_MODEL=<控制台可用的对话模型 ID>
```

PowerShell 中可以临时覆盖（不写入 `.env`）：

```powershell
$env:S2T_NO_BROWSER = "1"   # 本次运行不自动开浏览器
$env:PORT = "8080"
.\SiliconflowSTT.exe
```

### 使用指南

#### Web UI

1. 点选或拖入音频；界面提示 MP3、WAV、M4A、FLAC，实际可接受的格式由上游接口决定。
2. 点「开始转录」：先转写，再在 OPT 配置完整时自动校准；校准失败会回退到原始转写并提示原因。
3. 「生成摘要」「生成笔记」基于当前文本继续处理，结果在原文 / 摘要 / 笔记三个标签页间切换。
4. 「复制」复制当前视图文本；处理中可点「取消」中断请求。
5. 左侧「处理能力」面板列出四项功能是否可用，与 `/healthz` 的判定一致。

关闭控制台窗口即停止服务；运行中修改 `.env` 不会热加载，需重启进程。

#### HTTP 路由

| 方法 | 路径 | 鉴权 | 说明 |
| --- | --- | --- | --- |
| `GET` | `/` | 无 | 内置 Web UI |
| `GET` | `/healthz` | 无 | 健康检查，含四项功能的配置状态 |
| `GET` | `/static/*` | 无 | 静态资源；`/style.css`、`/script.js`、`/favicon.svg` 为兼容旧链接的别名 |
| `GET` | `/v1/models` | Bearer | 返回 `s2t-calibrated`、`s2t-summarized` |
| `POST` | `/v1/audio/transcriptions` | Bearer | OpenAI 兼容转录，字段 `file`、`model`、`response_format` |
| `POST` | `/api/transcribe` | 无 | Web UI 用：表单字段 `audio_file`，返回转写 + 校准结果 |
| `POST` | `/api/recalibrate` | 无 | Web UI 用：JSON 字段 `raw_transcription` |
| `POST` | `/api/summarize` | 无 | Web UI 用：JSON 字段 `text_to_summarize` |
| `POST` | `/api/generatenote` | 无 | Web UI 用：JSON 字段 `text_to_process` |

#### OpenAI 兼容接口

`API_ACCESS_TOKEN` 留空时 `/v1/*` 一律返回 `503`；设置后必须携带 `Authorization: Bearer <token>`，缺失或错误返回 `401`。PowerShell 示例：

```powershell
$env:API_ACCESS_TOKEN = "your-local-token"   # 与服务端 .env 中的值一致

curl.exe http://127.0.0.1:5000/v1/models `
  -H "Authorization: Bearer $env:API_ACCESS_TOKEN"

curl.exe http://127.0.0.1:5000/v1/audio/transcriptions `
  -H "Authorization: Bearer $env:API_ACCESS_TOKEN" `
  -F "file=@D:\audio\meeting.m4a" `
  -F "model=s2t-calibrated" `
  -F "response_format=json"
```

- `s2t-calibrated`：转写 + 校准；校准失败时返回原始文本，并附 `x_warning` 说明原因。
- `s2t-summarized`：转写 + 校准 + 摘要；摘要失败时回退到当前最佳文本，同样附 `x_warning`。
- `response_format` 支持 `json`、`text`、`verbose_json`；`text` 返回纯文本，`verbose_json` 在 `json` 基础上补 `task`、`language`、`duration`（上游未提供时为 `0`）与 `segments`（固定为空数组）。
- 请求中的 `model` 只能是这两个虚拟模型名，真实上游模型由服务端 `.env` 决定。

#### Token 鉴权

`API_ACCESS_TOKEN` 只保护 `/v1/*`：未设置时整个前缀返回 `503`，设置后每个请求都必须带 `Authorization: Bearer <token>`。Token 就是 `.env` 里的单个字符串，没有用户体系、多 Token 或过期时间；`/api/*` 不做 Token 校验，只应在可信网络中使用。比对实现见[安全设计](#安全设计)。

### 安全设计

以下机制均在代码中实现，未实现的能力不在此列出：

- **默认回环监听** — `HOST` 默认 `127.0.0.1`，本机之外无法连接，这是 `/api/*` 无鉴权前提下最重要的默认值。
- **两套接口、两种信任模型** — `/v1/*` 依赖 `API_ACCESS_TOKEN`；`/api/*` 只服务内置页面，不做 Token 鉴权，靠来源校验与限流限制滥用。
- **常量时间比较** — `/v1/*` 的 Bearer Token 使用 `hmac.compare_digest` 比对，避免逐字节比较泄露前缀信息。
- **跨站 Origin 拦截** — `POST /api/*` 会校验 `Origin` 主机：回环地址、`HOST` 指定的主机、`ALLOWED_ORIGIN_HOSTS` 中的主机放行；`Origin: null` 视为跨站；缺少 `Origin` 的请求（如 `curl`）放行。通配监听时只放行 IP 字面量来源，域名来源仍需显式登记，以阻挡 DNS rebinding。
- **固定窗口限流** — `/api/*` 与 `/v1/*` 各自一个每客户端每分钟 60 次的计数桶，超限返回 `429` 与 `Retry-After`，前端据此进入冷却倒计时；`/v1/models` 只是能力探测，不计数；连续认证失败仍返回 `401`（附 `Retry-After`）而不是伪装成限流。限流键默认取 TCP 对端地址，不信任 `X-Forwarded-For`（`TRUST_PROXY` 关闭），计数器 key 表另有 10000 条上限防止内存被撑爆。
- **上传与文本上限** — 请求体上限为 `MAX_UPLOAD_MB` 加 1 MB multipart 余量，超限返回 `413`；文本超过 `MAX_TEXT_CHARS` 同样拒绝，避免大请求打满内存。
- **错误详情脱敏** — 回传给客户端的上游错误最多保留 200 字符，且会替换已配置的 `S2T_API_KEY`、`OPT_API_KEY`、`API_ACCESS_TOKEN` 以及 `sk-` 形态的 token。
- **安全响应头与渲染** — 所有响应附加 `X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`；CSP 将脚本、连接、字体、表单限制为同源，`img-src` 额外允许 `data:`，`style-src` 允许内联样式。前端插入服务端文本一律用 `textContent`。
- **密钥不落仓库** — `.env` 已被 `.gitignore` 忽略，密钥只保存在本机。

需要强调：限流与 Origin 拦截都不等于鉴权，挡不住非浏览器客户端。不要把端口直接映射到公网。

### 项目结构

<details>
<summary>展开目录树</summary>

```text
app.py                    单文件 Flask 应用：配置解析、鉴权、路由、文本流水线、启动入口
build_windows.bat         一键打包脚本（检查 Python → 装依赖 → 调 PyInstaller）
templates/index.html      Web UI 模板（含下发给前端的 app_config）
static/style.css          样式
static/script.js          前端逻辑（上传、取消、视图切换、复制、429 冷却）
static/favicon.svg        图标
tests/conftest.py         pytest 公共夹具
tests/test_*.py           16 个测试模块（鉴权、分块、配置、前端契约、健康检查、JS 契约守卫、限流、启动横幅、文本流水线、转写及历轮审计回归）
tests/js/                 Node 契约测试（cooldown_state、script_contract）与基准脚本
requirements.txt          运行时依赖（带上下界）
requirements-dev.txt      pytest / ruff / pip-audit 等（含 -r requirements.txt）
.env.example              配置模板，复制为 .env 后填写
.github/workflows/ci.yml  CI：ruff、pytest + Node 契约、pip-audit
CHANGELOG.md              变更记录（Keep a Changelog + SemVer）
CONTRIBUTING.md           开发流程与提交前自查
SECURITY.md               漏洞报告渠道与威胁模型
CODE_OF_CONDUCT.md        行为准则
LICENSE                   MIT
```

</details>

构建产物 `build/`、`dist/`、`*.spec` 与 `.venv/` 均被 `.gitignore` 忽略，不属于仓库内容。

### 已知限制

- **前端超时只是兜底，不是取消** — `app_config.request_timeout_ms` 固定为 6 小时，仅用于覆盖多分块处理的最坏耗时，避免前端先于后端放弃造成「假失败」。用户点「取消」只会让页面停止等待，服务端线程与上游请求仍会跑完并照常计费。要真正中断后端处理，只能刷新页面（或重启进程）；刷新后即可重新提交。

### 常见问题

**1. `POST /api/*` 返回 403「跨站请求已被拒绝」**

页面是通过域名访问的，或从 `file://` 打开。把访问用的来源写入 `ALLOWED_ORIGIN_HOSTS`（逗号分隔；反向代理对外是 80/443 时写 `域名:443`），重启 exe。用 IP 直连不需要配置。

**2. 端口 5000 被占用，服务起不来**

在 `.env` 里改 `PORT=8080` 后重启，并访问新端口。查看占用进程：

```powershell
Get-NetTCPConnection -LocalPort 5000 -State Listen | Select-Object OwningProcess
```

**3. 局域网能 ping 通，但页面打不开**

Windows 防火墙默认拦截入站连接。首次启动时允许「专用网络」，或以管理员身份添加规则：

```powershell
New-NetFirewallRule -DisplayName "SiliconflowSTT 5000" -Direction Inbound `
  -Protocol TCP -LocalPort 5000 -Action Allow -Profile Private
```

同时确认 `.env` 中是 `HOST=0.0.0.0`，且修改后已重启进程。

**4. 页面显示「未配置」，或改了 `.env` 没生效**

依次检查：`.env` 与 exe 是否同目录；文件名是否为 `.env` 而不是 `.env.txt`；编码是否为 UTF-8（ANSI/GBK 通常会让整个文件被忽略，控制台有告警）；是否存在同名系统环境变量覆盖了文件值；改完是否重启。若返回 `401`，则是 Key 错误、失效或余额不足。

**5. 杀毒软件报毒或 SmartScreen 拦截**

PyInstaller onefile 且未签名的程序常见误报。可加入信任，或按[从源码构建 exe](#从源码构建-exe)自行打包。

### 贡献与许可

本项目采用 [MIT](LICENSE) 许可证，与上游一致。发现 bug 请先开 Issue，附版本、复现步骤与期望结果；安全问题请按 [SECURITY.md](SECURITY.md) 私密上报，不要开公开 Issue。

开发环境与提交前自查（Windows）：

```powershell
py -3 -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
.venv\Scripts\ruff check . --exclude .venv
.venv\Scripts\python -m compileall -q app.py
.venv\Scripts\python -m pip_audit -r requirements.txt
node tests/js/cooldown_state.test.mjs
```

当前快照的本地实测：`pytest -q` → 252 passed（Node 可用时包含前端契约用例；无 Node 时该用例跳过），`node tests/js/cooldown_state.test.mjs` → 5/5，`node tests/js/script_contract.test.mjs` → 17/17。

CI 定义在 `.github/workflows/ci.yml`，在 Ubuntu 上执行 ruff、pytest + Node 契约测试与 pip-audit，不产出 exe；Windows 可执行文件需在 Windows 上用 `build_windows.bat` 构建。代码风格与 PR 要求见 [CONTRIBUTING.md](CONTRIBUTING.md)，版本变更见 [CHANGELOG.md](CHANGELOG.md)。

<a id="english"></a>

## English

### Overview

This repository packages the single-file Flask application from [Qianxia666/siliconflow-speech-to-text](https://github.com/Qianxia666/siliconflow-speech-to-text) as a Windows executable. `app.py` is bundled into `SiliconflowSTT.exe` with PyInstaller `--onefile`, while `templates/` and `static/` are embedded through `--add-data`. At launch, waitress serves the app locally and the default browser opens `http://127.0.0.1:5000` after 1.5 seconds. Audio and text are sent only to the OpenAI-compatible endpoint you configure in `.env` — there is no additional relay.

Compared with the Linux edition, only the delivery format differs:

| Aspect | Windows single-file edition (this repo) | Upstream Linux edition |
| --- | --- | --- |
| Artifact | `SiliconflowSTT.exe` (PyInstaller onefile) | Python source |
| Prerequisite | Double-click; no Python needed | Python 3.9+ and dependencies |
| Configuration | `.env` next to the exe | `.env` in the working directory or environment variables |
| Build | `build_windows.bat` runs PyInstaller | No exe build step |

### Features

- **Double-click deployment** — One `SiliconflowSTT.exe` embeds the templates and static assets; the target machine needs no Python, pip, or virtualenv.
- **Local web UI** — waitress serves the app and opens `http://127.0.0.1:5000` automatically, with file picker and drag-and-drop, source/summary/notes views, one-click copy, and request cancellation.
- **Configurable transcription upstream** — Point `S2T_API_URL`, `S2T_API_KEY`, and `S2T_MODEL` at any OpenAI-compatible transcription endpoint. Defaults to SiliconFlow with `FunAudioLLM/SenseVoiceSmall`.
- **Text calibration** — A chat model removes filler words, repetitions, and homophone errors. If calibration fails, the raw transcript is returned with a warning.
- **Map/Reduce summarization** — Text is chunked at `CHUNK_TARGET_SIZE`, key points are extracted concurrently, then merged into a coherent summary.
- **Structured notes** — A draft → self-check → refine prompt chain produces structured academic notes, with chunked merging for long input.
- **Chunking and retries** — Chunking starts above `CHUNK_PROCESSING_THRESHOLD` characters; upstream 408, 425, 429, 500, 502, 503, and 504 responses retry with exponential backoff (base × 2ⁿ plus jitter, capped at 60 s per wait), then surface a clear error.
- **OpenAI-compatible API** — Exposes the virtual models `s2t-calibrated` and `s2t-summarized` for third-party clients behind Bearer authentication.
- **Loopback by default** — `HOST` defaults to `127.0.0.1`; `/api/*` additionally has rate limiting, cross-site Origin checks, and hardening headers.

### How it works

```mermaid
flowchart LR
    A["Double-click SiliconflowSTT.exe"] --> B["Read .env next to the exe<br/>existing env vars win"]
    B --> C["waitress listens on HOST:PORT"]
    C --> D["Browser opens the web UI<br/>http://127.0.0.1:5000"]
    D --> E["Pick or drop an audio file"]
    E --> F["POST /api/transcribe"]
    F --> G["Request S2T_API_URL"]
    G --> H["Upstream STT returns text"]
    H --> I{"OPT_API_KEY configured?"}
    I -->|Yes| J["Calibrate / summarize / notes"]
    I -->|No| K["Return transcript only"]
    J --> L["Render result"]
    K --> L
```

Third-party clients take a second entry point: `POST /v1/audio/transcriptions` (Bearer auth) feeds the same upstream transcription and uses `model` to decide whether calibration or summarization follows.

### Quick start

#### Use the prebuilt exe

1. Download `SiliconflowSTT.exe` from [Releases](https://github.com/Qianxia666/siliconflow-speech-to-text-windows/releases). Build artifacts are not tracked (`dist/` and `*.exe` are in `.gitignore`); if no Windows build is published yet, build it yourself as described below.
2. Create a dedicated folder and put the exe and `.env` side by side.
3. Copy [.env.example](.env.example) to `.env` and fill in at least these three values:

   ```ini
   S2T_API_URL=https://api.siliconflow.cn/v1/audio/transcriptions
   S2T_API_KEY=sk-your-key
   S2T_MODEL=FunAudioLLM/SenseVoiceSmall
   ```

4. Double-click the exe, or start it from PowerShell:

   ```powershell
   Start-Process .\SiliconflowSTT.exe
   ```

A console window prints the configuration check and the listening address — keep it open. The browser then opens `http://127.0.0.1:5000`. The folder should look like this:

```text
D:\SiliconflowSTT\
├─ SiliconflowSTT.exe
└─ .env
```

> The exe reads only the `.env` in its own directory. The `.env` file is never embedded into the executable.
> Unsigned executables may trigger SmartScreen on first run; choose "More info" → "Run anyway".

#### Build the exe from source

Requires Python 3.9+ with **Add python.exe to PATH** enabled during installation.

```powershell
git clone https://github.com/Qianxia666/siliconflow-speech-to-text-windows.git
cd siliconflow-speech-to-text-windows
.\build_windows.bat
```

`build_windows.bat` checks Python, installs `requirements.txt` plus `pyinstaller`, and invokes PyInstaller. The equivalent manual command:

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --console --name SiliconflowSTT `
  --add-data "templates;templates" --add-data "static;static" app.py
```

The output is `dist\SiliconflowSTT.exe`. The `;` in `--add-data` is the Windows separator — use `:` on macOS or Linux. Keep `--console` so startup logs remain visible.

#### LAN access

`HOST` defaults to `127.0.0.1`, which is reachable only from the local machine. To use the UI from a phone or another computer, edit `.env` and restart the exe:

```ini
HOST=0.0.0.0
PORT=5000
```

Find the machine's IPv4 address with `ipconfig`, then open `http://192.168.x.x:5000` from the other device.

- Direct IP access works without extra configuration: with a wildcard listener, the cross-site guard accepts IP-literal hosts.
- Access through a domain (for example `stt.example.com` behind a reverse proxy) requires listing the origin in `ALLOWED_ORIGIN_HOSTS=stt.example.com:443` (include the port when the proxy exposes 80/443; a bare hostname is matched against `PORT`); otherwise `POST /api/*` returns `403`.
- If `HOST` is set to a specific NIC address, the auto-opened `127.0.0.1` URL will not work; use that IP instead.
- When listening on all interfaces, the startup banner prints an extra warning. `/api/*` has no authentication, so anyone who can reach the port can spend your upstream quota. For anything beyond a trusted LAN, place the service behind a reverse proxy and set `API_ACCESS_TOKEN`; see [Security design](#security-design).

### Configuration

The `.env` file must sit next to the exe, one `KEY=VALUE` per line, with `#` starting a comment. A leading `export ` and surrounding single or double quotes are stripped. The file must be UTF-8 (BOM allowed); if it was saved as ANSI/GBK in Notepad, the app falls back to GBK and logs a warning. If the decoded text contains NUL or replacement characters (for example UTF-16 or Big5 misread), the encoding is treated as unreliable and the whole file is ignored with a warning. Existing environment variables take precedence over `.env` values.

| Variable | Default | Description |
| --- | --- | --- |
| `S2T_API_URL` | `https://api.siliconflow.cn/v1/audio/transcriptions` | Transcription endpoint; must be an http/https URL |
| `S2T_API_KEY` | empty | Transcription key; the UI shows "not configured" when empty |
| `S2T_MODEL` | `FunAudioLLM/SenseVoiceSmall` | Model name sent upstream |
| `OPT_API_URL` | `https://api.openai.com/v1/chat/completions` | Chat endpoint; set it explicitly when using SiliconFlow |
| `OPT_API_KEY` | empty | Text-processing key; calibration, summary, and notes stay disabled without it |
| `OPT_MODEL` | empty | Default chat model |
| `CALIBRATION_MODEL` | same as `OPT_MODEL` | Model used for calibration |
| `SUMMARY_MODEL` | same as `OPT_MODEL` | Model used for summaries |
| `NOTES_MODEL` | same as `OPT_MODEL` | Model used for notes |
| `API_ACCESS_TOKEN` | empty | Bearer token for `/v1/*`; when empty, `/v1/*` returns `503`; no effect on `/api/*` |
| `HOST` | `127.0.0.1` | Listen address; only wildcard values such as `0.0.0.0` bind all interfaces |
| `PORT` | `5000` | Listen port, 1–65535 |
| `ALLOWED_ORIGIN_HOSTS` | empty | Comma-separated hostnames allowed to call `/api/*` cross-site; `host:port` is accepted and required when a reverse proxy exposes the service on 80/443 |
| `RATE_LIMIT_PER_MINUTE` | `60` | Fixed-window limit per client per minute for `/api/*` and `/v1/*`, counted in two independent buckets; `0` disables it; `/v1/models` is not counted |
| `TRUST_PROXY` | empty (off) | Uses the right-most `X-Forwarded-For` hop as the rate-limit key; enable only behind your own proxy |
| `MAX_UPLOAD_MB` | `100` | Per-file upload limit in MB; the request body allows 1 MB of multipart overhead on top |
| `MAX_TEXT_CHARS` | `250000` | Character limit for a single text-processing call |
| `API_TIMEOUT_SECONDS` | `300` | Upstream request timeout, 5–1800 seconds |
| `RETRY_ATTEMPTS` | `3` | Attempts per upstream call, 1–10 |
| `RETRY_BACKOFF_SECONDS` | `2` | Exponential backoff base in seconds: after failure n, wait base × 2ⁿ plus jitter, capped at 60 s per wait; 1–60 |
| `CHUNK_TARGET_SIZE` | `5000` | Chunk size for long text, 500–50000 characters |
| `CHUNK_PROCESSING_THRESHOLD` | `5500` | Chunking starts above this character count and never below `CHUNK_TARGET_SIZE` |
| `MAX_CONCURRENT_WORKERS` | `3` | Concurrent chunk workers, 1–16 |
| `S2T_NO_BROWSER` | empty | Set to `1` to skip opening the browser at startup |

Out-of-range integers fall back to the default with a warning in the console, so a bad config never prevents startup. [.env.example](.env.example) covers the core settings (`HOST` and `ALLOWED_ORIGIN_HOSTS` are provided as comments); add `RATE_LIMIT_PER_MINUTE`, `TRUST_PROXY`, and `S2T_NO_BROWSER` yourself when needed.

SiliconFlow text-processing example:

```ini
OPT_API_URL=https://api.siliconflow.cn/v1/chat/completions
OPT_API_KEY=sk-your-key
OPT_MODEL=<a chat model available in your console>
```

Temporary overrides from PowerShell (nothing is written to `.env`):

```powershell
$env:S2T_NO_BROWSER = "1"   # do not open a browser for this run
$env:PORT = "8080"
.\SiliconflowSTT.exe
```

### Usage

#### Web UI

1. Pick or drop an audio file. The UI mentions MP3, WAV, M4A, and FLAC; the formats actually accepted depend on the upstream endpoint.
2. Click "Start transcription". The app transcribes first and then calibrates when the OPT settings are complete; a calibration failure falls back to the raw transcript with an explanatory message.
3. "Generate summary" and "Generate notes" process the current text; results switch between the source, summary, and notes tabs.
4. "Copy" copies the visible view; "Cancel" aborts the in-flight request.
5. The capability panel in the sidebar shows whether each of the four features is available, matching `/healthz`.

Closing the console window stops the server. `.env` is read at startup only; restart the process after editing it.

#### HTTP routes

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/` | none | Bundled web UI |
| `GET` | `/healthz` | none | Health check with per-feature configuration flags |
| `GET` | `/static/*` | none | Static assets; `/style.css`, `/script.js`, `/favicon.svg` are legacy aliases |
| `GET` | `/v1/models` | Bearer | Lists `s2t-calibrated` and `s2t-summarized` |
| `POST` | `/v1/audio/transcriptions` | Bearer | OpenAI-compatible transcription with `file`, `model`, `response_format` |
| `POST` | `/api/transcribe` | none | Web UI upload via `audio_file`; returns transcript plus calibration result |
| `POST` | `/api/recalibrate` | none | Web UI JSON field `raw_transcription` |
| `POST` | `/api/summarize` | none | Web UI JSON field `text_to_summarize` |
| `POST` | `/api/generatenote` | none | Web UI JSON field `text_to_process` |

#### OpenAI-compatible API

When `API_ACCESS_TOKEN` is empty, every `/v1/*` request returns `503`. Once set, requests must send `Authorization: Bearer <token>` or they get `401`.

```powershell
$env:API_ACCESS_TOKEN = "your-local-token"   # must match the server .env

curl.exe http://127.0.0.1:5000/v1/models `
  -H "Authorization: Bearer $env:API_ACCESS_TOKEN"

curl.exe http://127.0.0.1:5000/v1/audio/transcriptions `
  -H "Authorization: Bearer $env:API_ACCESS_TOKEN" `
  -F "file=@D:\audio\meeting.m4a" `
  -F "model=s2t-calibrated" `
  -F "response_format=json"
```

- `s2t-calibrated`: transcription plus calibration. On failure the raw transcript is returned with an `x_warning` field.
- `s2t-summarized`: transcription, calibration, and summarization. On failure the best available text is returned with an `x_warning` field.
- `response_format` accepts `json`, `text`, and `verbose_json`; `text` returns plain text, while `verbose_json` adds `task`, `language`, `duration` (`0` when the upstream omits it), and `segments` (always an empty array) on top of the `json` shape.
- `model` must be one of the two virtual names; the real upstream model comes from the server's `.env`.

#### Token authentication

`API_ACCESS_TOKEN` protects `/v1/*` only: when unset, the whole prefix returns `503`; when set, every request must carry `Authorization: Bearer <token>`. The token is a single string from `.env` — there are no user accounts, multiple tokens, or expiry. `/api/*` performs no token check and belongs on a trusted network only. See [Security design](#security-design) for the comparison implementation.

### Security design

Only mechanisms that exist in the code are listed here:

- **Loopback by default** — `HOST` defaults to `127.0.0.1`, so nothing outside the machine can connect. This is the primary control for an unauthenticated `/api/*` surface.
- **Two surfaces, two trust models** — `/v1/*` requires `API_ACCESS_TOKEN`; `/api/*` serves the bundled page, has no token auth, and relies on origin checks and rate limiting.
- **Constant-time comparison** — Bearer tokens on `/v1/*` are compared with `hmac.compare_digest`, avoiding byte-by-byte prefix leakage.
- **Cross-site Origin guard** — `POST /api/*` validates the `Origin` host against loopback hosts, the configured `HOST`, and `ALLOWED_ORIGIN_HOSTS`. `Origin: null` is treated as cross-site; requests without `Origin` (such as `curl`) are allowed. With a wildcard listener only IP-literal hosts pass, so a DNS-rebinding page still fails.
- **Fixed-window rate limiting** — `/api/*` and `/v1/*` each get their own 60-requests-per-client-per-minute bucket; excess requests get `429` with `Retry-After`, which the UI turns into a countdown. `/v1/models` is a capability probe and is not counted, and repeated authentication failures keep returning `401` (with `Retry-After`) instead of masquerading as rate limiting. The key is the TCP peer address by default; `X-Forwarded-For` is ignored unless `TRUST_PROXY` is enabled, and the key table is capped at 10000 entries.
- **Upload and text limits** — Request bodies are capped at `MAX_UPLOAD_MB` plus 1 MB of multipart overhead and rejected with `413`; text longer than `MAX_TEXT_CHARS` is rejected as well.
- **Error redaction** — Upstream error details returned to clients are truncated to 200 characters, with configured keys and `sk-`-shaped tokens replaced by a placeholder.
- **Hardening headers and rendering** — Every response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: no-referrer`; the CSP restricts scripts, connections, fonts, and form actions to the same origin, allows `data:` images, and permits inline styles. Server-provided text is rendered via `textContent` only.
- **Secrets stay local** — `.env` is git-ignored; keys are stored only on your machine.

Rate limiting and Origin checks are not authentication and do not stop non-browser clients. Do not expose the port directly to the public internet.

### Project layout

<details>
<summary>Expand the directory tree</summary>

```text
app.py                    Single-file Flask app: config, auth, routes, text pipeline, entry point
build_windows.bat         One-shot build script (check Python, install deps, run PyInstaller)
templates/index.html      Web UI template (also carries app_config for the frontend)
static/style.css          Styles
static/script.js          Frontend logic (upload, cancel, view switching, copy, 429 cooldown)
static/favicon.svg        Icon
tests/conftest.py         Shared pytest fixtures
tests/test_*.py           Sixteen test modules (auth, chunking, config, frontend contract, health, JS contract, rate limit, banner, pipeline, transcription, and per-round audit regressions)
tests/js/                 Node contract tests (cooldown_state, script_contract) and a benchmark
requirements.txt          Runtime dependencies with lower and upper bounds
requirements-dev.txt      pytest / ruff / pip-audit and friends (includes -r requirements.txt)
.env.example              Configuration template to copy as .env
.github/workflows/ci.yml  CI: ruff, pytest + Node contracts, pip-audit
CHANGELOG.md              Change log (Keep a Changelog + SemVer)
CONTRIBUTING.md           Development workflow and pre-submit checks
SECURITY.md               Vulnerability reporting and threat model
CODE_OF_CONDUCT.md        Code of conduct
LICENSE                   MIT
```

</details>

Build outputs `build/`, `dist/`, `*.spec`, and `.venv/` are ignored by `.gitignore` and are not part of the repository.

### Known limitations

- **The frontend timeout is a fallback, not a cancellation** — `app_config.request_timeout_ms` is fixed at 6 hours and only exists to cover the worst-case duration of chunked processing, so the page does not give up before the backend does. Clicking "Cancel" only stops the page from waiting; the server thread and the upstream request keep running and are still billed. To really stop backend work, refresh the page (or restart the process) and resubmit.

### FAQ

**1. `POST /api/*` returns 403**

The page was opened through a domain or from `file://`, and the service rejected the cross-site request. Add that origin to `ALLOWED_ORIGIN_HOSTS` (comma separated; use `host:443` when a reverse proxy exposes 80/443) and restart the exe. Direct IP access needs no configuration.

**2. Port 5000 is already in use**

Set `PORT=8080` in `.env`, restart, and use the new port. Inspect the current listener:

```powershell
Get-NetTCPConnection -LocalPort 5000 -State Listen | Select-Object OwningProcess
```

**3. The machine answers ping but the page does not load**

Windows Firewall blocks inbound connections by default. Allow access on the private network on first launch, or add a rule from an elevated PowerShell:

```powershell
New-NetFirewallRule -DisplayName "SiliconflowSTT 5000" -Direction Inbound `
  -Protocol TCP -LocalPort 5000 -Action Allow -Profile Private
```

Also confirm that `.env` sets `HOST=0.0.0.0` and that the process was restarted.

**4. The UI says "not configured", or `.env` edits have no effect**

Check in order: is `.env` in the same folder as the exe; is the file named `.env` rather than `.env.txt`; is it UTF-8 (ANSI/GBK usually makes the whole file ignored, with a console warning); does an environment variable of the same name override it; was the process restarted. A `401` instead means the key is wrong, revoked, or out of quota.

**5. Antivirus flags the exe, or SmartScreen blocks it**

This is a common false positive for unsigned PyInstaller onefile builds. Add an exception, or [build from source](#build-the-exe-from-source) yourself.

### Contributing and license

Licensed under [MIT](LICENSE), matching upstream. File bugs through GitHub Issues with the version, reproduction steps, and expected behavior. Report security issues privately as described in [SECURITY.md](SECURITY.md); do not open a public issue for them.

Development setup and pre-submit checks on Windows:

```powershell
py -3 -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
.venv\Scripts\ruff check . --exclude .venv
.venv\Scripts\python -m compileall -q app.py
.venv\Scripts\python -m pip_audit -r requirements.txt
node tests/js/cooldown_state.test.mjs
```

Measured on the current snapshot: `pytest -q` reports 252 passed (the frontend contract test is included when Node is available and skipped otherwise), `node tests/js/cooldown_state.test.mjs` passes 5/5, and `node tests/js/script_contract.test.mjs` passes 17/17.

CI lives in `.github/workflows/ci.yml` and runs ruff, pytest with the Node contract tests, and pip-audit on Ubuntu; it does not produce an exe. Build the Windows binary with `build_windows.bat` on Windows. Style rules and PR requirements are in [CONTRIBUTING.md](CONTRIBUTING.md); changes are tracked in [CHANGELOG.md](CHANGELOG.md).
