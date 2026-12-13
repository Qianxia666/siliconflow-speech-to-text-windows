# SiliconFlow 语音转文字（Windows 版）

把一段录音变成可编辑的文字，并可选地做**文本校准、智能摘要、学术笔记**。本项目把
[Qianxia666/siliconflow-speech-to-text](https://github.com/Qianxia666/siliconflow-speech-to-text)
的最新功能打包成了 Windows 上可以直接双击运行的 `exe`，不需要自己安装 Python。

- 想直接使用：看 [快速开始](#快速开始5-分钟上手)，下载 `exe` 即可。
- 想自己改代码或重新打包：看 [从源码打包](#从源码打包进阶)。

> 需要联网使用。程序会把音频发送到你自己配置的云端接口（默认是硅基流动 SiliconFlow），不会上传到其他任何地方。

## 这个仓库是什么

本仓库是上游项目的 **Windows 打包版**，代码与上游保持一致，只额外做了 3 处适配，方便普通用户在 Windows 上使用：

1. 启动时自动读取 **exe 同目录下的 `.env`**，不用再手动设置系统环境变量。
2. 兼容 PyInstaller 打包后的资源路径（`templates` / `static` 已打包进 exe）。
3. 启动后自动打开默认浏览器，访问 `http://127.0.0.1:5000`。

## 功能一览

- **语音转录**：上传音频，调用兼容 OpenAI 的转录接口，返回文字稿。
- **文本校准**：去掉口语停顿、重复和语气词，修正错别字与多音字。
- **智能摘要**：长文本自动分段、并发提炼，再整合成连贯摘要。
- **学术笔记**：按“草稿 → 自查 → 优化”三阶段生成结构化笔记。
- **长文本支持**：自动分块、上下文衔接、失败重试，避免超出模型长度限制。
- **专用模型**：转录、校准、摘要、笔记可分别指定不同模型。
- **OpenAI 兼容 API**：提供 `s2t-calibrated`、`s2t-summarized` 两个模型，可接入第三方客户端。
- **轻量网页界面**：启动后用浏览器操作，无需安装额外软件。

## 快速开始（5 分钟上手）

整个流程只有 4 步：**拿 API Key → 下载 exe → 写一个 `.env` → 双击运行**。

### 第 1 步：准备一个 API Key（必做）

语音转录必须有一个 API Key。默认使用硅基流动（SiliconFlow），它提供免费额度，注册即可。

1. 打开 [硅基流动控制台](https://cloud.siliconflow.cn/)，注册并登录。
2. 在左侧菜单或账号设置中找到 **API 密钥**。
3. 点击 **新建 API 密钥**，名称随意（例如 `speech-to-text`）。
4. 创建后**立刻复制**密钥（通常以 `sk-` 开头），稍后要填进配置文件。
5. 如果提示余额不足，按控制台提示充值即可。

> API Key 相当于账号密码，不要发给别人，也不要提交到 GitHub。

可选：如果还需要“文本校准 / 摘要 / 学术笔记”，需要再准备一个**对话模型**的 Key。
可以直接复用上面这个硅基流动账号，见 [启用可选功能](#启用可选功能校准--摘要--学术笔记)。

### 第 2 步：下载 exe

1. 打开本仓库页面：<https://github.com/Qianxia666/siliconflow-speech-to-text-windows>
2. 点进 `dist` 文件夹，点击 `SiliconflowSTT.exe`，再点右上角的 **Download raw file**（下载原始文件）。
3. 建议新建一个单独的文件夹（例如 `D:\SiliconflowSTT`），把 exe 放进去。

> 浏览器可能提示“此文件不常见”。这是 PyInstaller 打包程序常见的误报，选择保留即可。
> 如果 Windows 弹出“Windows 已保护你的电脑”，点 **更多信息 → 仍要运行**。

### 第 3 步：创建配置文件 `.env`

程序启动时会读取 **exe 同目录**下名为 `.env` 的文件。

1. 把仓库里的 [.env.example](.env.example) 复制到 exe 所在文件夹。
2. 将它重命名为 `.env`（注意开头有个点，不是 `env.txt`）。
3. 用记事本打开，至少填写下面 3 行：

   ```ini
   S2T_API_URL=https://api.siliconflow.cn/v1/audio/transcriptions
   S2T_API_KEY=sk-粘贴你的密钥
   S2T_MODEL=FunAudioLLM/SenseVoiceSmall
   ```

4. 保存。若使用记事本，请确认编码为 **UTF-8**（Windows 10/11 默认即是）。

最终目录结构应该像这样：

```text
D:\SiliconflowSTT\
├─ SiliconflowSTT.exe
└─ .env
```

### 第 4 步：双击运行

1. 双击 `SiliconflowSTT.exe`。
2. 会弹出一个黑色命令行窗口，显示配置检查和启动日志，**这个窗口不要关**。
3. 稍等片刻，默认浏览器会自动打开 `http://127.0.0.1:5000`。
4. 如果浏览器没有自动打开，手动在地址栏输入 `http://127.0.0.1:5000` 即可。
5. 页面顶部会显示各项功能是否“可用 / 未配置”，确认“语音转录”为可用后，上传音频开始使用。

> 首次启动若 Windows 防火墙询问是否允许网络访问，允许“专用网络”即可。

### 第 5 步：停止与修改配置

- **停止**：直接关闭那个黑色命令行窗口。
- **修改配置**：编辑 `.env` 后，关闭窗口再重新双击 exe 即可生效（正在运行的进程不会自动读取新配置）。

## 启用可选功能（校准 / 摘要 / 学术笔记）

只配置 `S2T_API_KEY` 时，只能使用「语音转录」。要解锁其余功能，在 `.env` 中追加对话模型配置：

```ini
OPT_API_URL=https://api.siliconflow.cn/v1/chat/completions
OPT_API_KEY=sk-你的密钥
OPT_MODEL=Qwen/Qwen2.5-7B-Instruct
```

- 硅基流动的 `OPT_API_URL` 用上面的地址；如使用 OpenAI，则为 `https://api.openai.com/v1/chat/completions`。
- `OPT_MODEL` 填控制台里可用的对话模型 ID（以控制台为准）。
- 想给不同功能用不同模型，可再分别设置 `CALIBRATION_MODEL`、`SUMMARY_MODEL`、`NOTES_MODEL`，不设置则默认使用 `OPT_MODEL`。

## 配置项说明

所有配置都写在 exe 同目录的 `.env` 中，格式为 `KEY=VALUE`，一行一项，`#` 开头为注释。

| 变量 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `S2T_API_URL` | 是 | `https://api.siliconflow.cn/v1/audio/transcriptions` | 语音转录接口地址 |
| `S2T_API_KEY` | 是 | 空 | 语音转录密钥 |
| `S2T_MODEL` | 是 | `FunAudioLLM/SenseVoiceSmall` | 转录模型 |
| `OPT_API_URL` | 否 | `https://api.openai.com/v1/chat/completions` | 文本处理（对话）接口地址 |
| `OPT_API_KEY` | 否 | 空 | 文本处理密钥，不填则禁用校准/摘要/笔记 |
| `OPT_MODEL` | 否 | 空 | 默认文本处理模型 |
| `CALIBRATION_MODEL` | 否 | 同 `OPT_MODEL` | 校准专用模型 |
| `SUMMARY_MODEL` | 否 | 同 `OPT_MODEL` | 摘要专用模型 |
| `NOTES_MODEL` | 否 | 同 `OPT_MODEL` | 笔记专用模型 |
| `API_ACCESS_TOKEN` | 否 | 空 | 开启 `/v1/*` OpenAI 兼容接口时需要，用于 Bearer 鉴权；留空则 `/v1/*` 一律返回 `503`。**对 `/api/*` 无效**（见 [安全与隐私](#安全与隐私)） |
| `HOST` | 否 | `127.0.0.1` | 监听地址。**默认只绑回环**，仅本机可访问；确需对外服务才改为 `0.0.0.0`，并置于反向代理之后（见 [默认监听地址](#默认监听地址)） |
| `ALLOWED_ORIGIN_HOSTS` | 否 | 空 | 额外允许调用 `/api/*` 的浏览器来源主机名（逗号分隔）。通过域名访问页面时必须配置；回环与 IP 直连默认放行 |
| `PORT` | 否 | `5000` | 本地服务端口，被占用时可改成 `8080` 等 |
| `RATE_LIMIT_PER_MINUTE` | 否 | `60` | `/api/*` 每分钟固定窗口限流上限，超限返回 `429` + `Retry-After`；`0` 表示关闭限流。**仅作用于 `/api/*`**，不影响 `/v1/*` |
| `TRUST_PROXY` | 否 | 空（关闭） | 是否信任反向代理写回的 `X-Forwarded-For`。默认不信任，限流按 **TCP 对端地址**计数。**仅当本服务置于你自己可控的反向代理（Nginx / Caddy 等）之后，且回源端口不可被客户端直连时**才设为 `1`（或 `true` / `yes`）；否则客户端可伪造该头绕过限流 |
| `MAX_UPLOAD_MB` | 否 | `100` | 单个音频上传大小上限（MB） |
| `MAX_TEXT_CHARS` | 否 | `250000` | 单次处理的文本字符上限 |
| `API_TIMEOUT_SECONDS` | 否 | `300` | 单次上游请求超时（秒） |
| `RETRY_ATTEMPTS` | 否 | `3` | 上游请求失败重试次数 |
| `RETRY_BACKOFF_SECONDS` | 否 | `2` | 重试退避基数（秒） |
| `CHUNK_TARGET_SIZE` | 否 | `5000` | 长文本分块目标大小（字符） |
| `CHUNK_PROCESSING_THRESHOLD` | 否 | `5500` | 超过该字符数才启用分块 |
| `MAX_CONCURRENT_WORKERS` | 否 | `3` | 分块处理最大并发数 |
| `S2T_NO_BROWSER` | 否 | 空 | 设为 `1` 时不自动打开浏览器 |

> 上表的默认值是 `app.py` 里的真实默认值，越界会被夹到合法区间（例如 `RATE_LIMIT_PER_MINUTE` 限制在 `0`–`100000`）。
> 示例文件 [.env.example](.env.example) 已收录本表全部运行时可调项，含 `HOST`、`PORT`、`RATE_LIMIT_PER_MINUTE`、`TRUST_PROXY`：
> 把需要的那几行照抄到自己的 `.env` 并按需改值即可生效（改完需重启 exe）。

## HTTP 接口

除网页界面外，程序还暴露以下端点（默认 `http://127.0.0.1:5000`）：

| 方法 | 路径 | 鉴权 | 说明 |
| --- | --- | --- | --- |
| `GET` | `/` | 无 | 内置网页界面 |
| `GET` | `/healthz` | 无 | 健康检查，返回服务状态 |
| `GET` | `/v1/models` | Bearer `API_ACCESS_TOKEN` | OpenAI 兼容的模型列表，含 `s2t-calibrated`、`s2t-summarized` |
| `POST` | `/v1/audio/transcriptions` | Bearer `API_ACCESS_TOKEN` | OpenAI 兼容的转录接口 |
| `POST` | `/api/transcribe` | **无** | 网页界面用：上传音频转写 |
| `POST` | `/api/recalibrate` | **无** | 网页界面用：文本校准 |
| `POST` | `/api/summarize` | **无** | 网页界面用：智能摘要 |
| `POST` | `/api/generatenote` | **无** | 网页界面用：学术笔记 |

> `/v1/*` 未设置 `API_ACCESS_TOKEN` 时返回 `503`（默认关闭）；`/api/*` **没有任何鉴权**，只应在本机或可信内网使用，详见 [安全与隐私](#安全与隐私)。

## 常见问题（FAQ）

**双击后浏览器没有自动打开？**
手动访问 `http://127.0.0.1:5000`。也可以右键 exe →「以管理员身份运行」再试。

**页面显示“未配置”或音频无法转录？**
依次检查：`.env` 是否和 exe 在同一目录；文件名是否为 `.env`（不是 `.env.txt`）；`S2T_API_KEY` 是否已填写并保存；改完后是否重新启动了 exe。

**提示 401 / Token is invalid？**
密钥错误、失效或账户余额不足。重新复制密钥并确认控制台余额。

**端口 5000 被占用怎么办？**
在 `.env` 中加 `PORT=8080`，重新启动后访问 `http://127.0.0.1:8080`。

**杀毒软件报毒 / Windows 拦截？**
未签名的 PyInstaller 程序容易被误报。可加入信任；或按下方步骤从源码自行打包。

**能离线使用吗？**
不能。转录和文本处理都调用云端 API，必须联网。

**支持哪些音频格式？**
常见格式（如 mp3、wav、m4a 等）通常都可，建议先用小文件测试。超过 `MAX_UPLOAD_MB` 会被拒绝。

**公司网络有代理 / 连不上接口？**
请为系统或当前进程配置代理；若接口地址填错也会失败，检查 `S2T_API_URL`。

**修改了 `.env` 但没有生效？**
运行中的进程不会自动重载配置。关闭命令行窗口后重新双击 exe。

## 从源码打包（进阶）

若你想修改代码，或公司环境不允许运行下载的 exe，可以在 Windows 上自行打包。

### 1. 安装 Python

1. 打开 [Python 官方下载页](https://www.python.org/downloads/windows/)，下载 Windows 安装包。
2. 运行安装包，务必勾选 **Add python.exe to PATH**，然后点 **Install Now**。
3. 重新打开 PowerShell，验证：

   ```powershell
   python --version
   ```

   显示 `Python 3.9` 以上版本即可。

### 2. 获取代码

任选一种：

```powershell
git clone https://github.com/Qianxia666/siliconflow-speech-to-text-windows.git
cd siliconflow-speech-to-text-windows
```

或直接在仓库页面点 **Code → Download ZIP**，解压后进入该目录。

### 3. 一键打包

双击仓库中的 `build_windows.bat`，或在 PowerShell 中执行：

```powershell
.\build_windows.bat
```

脚本会自动安装依赖并调用 PyInstaller 打包，完成后产物在 `dist\SiliconflowSTT.exe`。

### 4. 手动打包（等价命令）

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --console --name SiliconflowSTT `
  --add-data "templates;templates" --add-data "static;static" app.py
```

> `--add-data` 的 `;` 分隔符仅适用于 Windows；在 macOS / Linux 上应使用 `:`。

## 开发者指南

想跑测试、改代码、提 PR，按下面走。完整流程（含代码风格硬约束与 PR 要求）见 [CONTRIBUTING.md](CONTRIBUTING.md)。

### 1. 创建虚拟环境并安装开发依赖

需要 Python 3.9+。

Windows（`py -3` 指向已安装的 Python 3）：

```bat
py -3 -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
```

Linux / macOS：

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
```

`requirements-dev.txt` 已通过 `-r requirements.txt` 带上运行时依赖，**不要**再单独安装一遍 `requirements.txt`。

### 2. 提交前自查（四条，必须全绿）

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check . --exclude .venv
.venv/bin/python -m compileall -q app.py
.venv/bin/python -m pip_audit -r requirements.txt
```

Windows 把 `.venv/bin/python` 换成 `.venv\Scripts\python`、`.venv/bin/ruff` 换成 `.venv\Scripts\ruff`。

当前基线（本仓库快照，2026-12-12）：

| 检查项 | 命令 | 结果 |
| --- | --- | --- |
| 测试 | `pytest -q` | `186 passed`（`tests/` 共 11 个文件：`conftest.py` + 10 个测试模块） |
| 静态检查 | `ruff check . --exclude .venv` | 全部通过 |
| 语法编译 | `python -m compileall -q app.py` | 通过（无输出） |
| 依赖审计 | `pip_audit -r requirements.txt` | 需联网查询漏洞库，**以你本地实际输出为准** |

### 3. 本地运行

```bash
.venv/bin/python app.py                                   # 自动打开 http://127.0.0.1:5000
HOST=127.0.0.1 S2T_NO_BROWSER=1 .venv/bin/python app.py    # 仅本机监听、不自动开浏览器
```

### 4. 改动时必须遵守的约束

- 项目刻意保持**单文件** `app.py`：新增路由必须带错误处理、显式映射 4xx / 5xx 状态码，并在 `tests/` 补正常路径 + 至少一个错误路径。
- **新增环境变量必须三处同步**：`app.py` 默认值、`.env.example`、本 README 的「配置项说明」表。
- 前端改动需覆盖 loading / empty / error 三态，保持键盘可达与可见焦点；服务端文本一律 `textContent` 渲染。
- 依赖必须写「下界 + 上界」，新增依赖后重跑 `pip_audit`。

## 目录结构

```text
app.py                 # 应用代码（Flask 单文件，含 Windows 打包适配）
templates/             # 网页模板
static/                # 前端资源（样式、脚本、图标）
tests/                 # 测试套件（11 个文件，186 个用例）
requirements.txt       # 运行依赖（下界 + 上界约束）
requirements-dev.txt   # 开发 / 测试 / 审计依赖（不打包进 exe）
.env.example           # 配置模板（复制为 .env 后填写）
build_windows.bat      # Windows 一键打包脚本
dist/                  # 已编译的 exe（已在 .gitignore 中忽略）
.github/               # CI、Issue / PR 模板、Dependabot
README.md              # 本文件
CONTRIBUTING.md        # 贡献指南
SECURITY.md            # 安全策略
CHANGELOG.md           # 变更记录
LICENSE                # MIT 许可证
```

## 安全与隐私

### 权限模型（先看这一节）

- `/v1/*`（OpenAI 兼容接口）：需要 `Authorization: Bearer <API_ACCESS_TOKEN>`。**未设置该变量时 `/v1/*` 一律返回 `503`**，即“默认关闭”。
- `/api/*`（网页界面调用的 `/api/transcribe`、`/api/recalibrate`、`/api/summarize`、`/api/generatenote`）：**没有任何鉴权**，也没有 Cookie / 会话校验。
  也就是说，**谁能连上这个端口，谁就能调用它们**，从而消耗你配置的上游 API 配额（= 你的钱）并读回该次调用的文本。

### 默认监听地址

- 服务**默认只监听 `127.0.0.1`（回环）**，只有本机能访问，局域网与公网都连不上。这个默认值配合下面的 `/api/*` 无鉴权事实，把「谁能连上端口谁就能花你的钱」的暴露面降到最小。
- 确需从手机／其他机器访问：把 `.env` 里的 `HOST` 改为 `0.0.0.0`（或某个具体网卡地址）并重启。直接用 IP 访问会被 `/api/*` 的跨站守卫放行；若通过**域名**访问，还需把域名写入 `ALLOWED_ORIGIN_HOSTS`（逗号分隔），否则 `POST /api/*` 会返回 403。此时启动横幅会额外打印 `提示: 当前监听所有网卡，局域网内其他机器可访问页面`，请务必同时：
  1. 把服务放在**反向代理（Nginx / Caddy 等）之后**，由代理做 TLS 与访问控制；
  2. 设置 `API_ACCESS_TOKEN` 保护 `/v1/*`；
  3. 代理回源端口不可被客户端直连，必要时再开 `TRUST_PROXY`（见上表）。
- 只想本机使用：保持默认 `HOST=127.0.0.1` 即可，无需任何额外配置。

### 已有的缓解措施

- **限流**：`/api/*` 按固定窗口限流，每个来源每分钟最多 `RATE_LIMIT_PER_MINUTE`（默认 `60`）次，超限返回 `429` 并带 `Retry-After`（前端据此显示倒计时并冷却）；设为 `0` 关闭限流（不建议）。
- **限流 key 不可伪造**：来源地址默认取 **TCP 对端地址**，**不信任 `X-Forwarded-For`**（`TRUST_PROXY` 默认关闭）。否则任何客户端随手伪造该头就能把限流键换成任意值，等同于绕开限流。
- **跨站 Origin 拦截**：来自非允许来源的跨站请求返回 `403`，用于挡住「你浏览的恶意网页偷偷跨站 `POST` 到 `127.0.0.1:5000/api/*`」这类攻击。
- **安全响应头**：所有响应统一附加 `X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy` 等。
- **前端渲染**：服务端文本一律走 `textContent`，不使用 `innerHTML`。

> 这些缓解**不等于鉴权**：限流只提高滥用成本，`Origin` 拦截挡不住非浏览器客户端（`curl`、脚本、局域网内的其他程序）。
> 因此**只应在可信网络中使用**，不要把端口映射到公网。

### 数据流向

- API Key 只保存在你本机的 `.env` 中，仓库已通过 `.gitignore` 忽略 `.env`。
- 音频和文本只会发送到你配置的 API 地址（默认是硅基流动），不会上传到其他任何地方。

### 漏洞报告

- **不要**开公开 issue。请通过 GitHub Security Advisory 私密上报，支持的版本范围、响应时限与已知未修风险见 [SECURITY.md](SECURITY.md)。

## 与上游同步

本仓库会跟随上游 [siliconflow-speech-to-text](https://github.com/Qianxia666/siliconflow-speech-to-text) 更新功能代码，并重新打包 `dist/SiliconflowSTT.exe`。

## 变更记录与贡献

| 文档 | 内容 |
| --- | --- |
| [CHANGELOG.md](CHANGELOG.md) | 版本变更记录，遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) + [SemVer](https://semver.org/lang/zh-CN/)；含当前未完成项（`Planned`） |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 本地开发环境、提交前四条自查、代码风格硬约束、PR 要求 |
| [SECURITY.md](SECURITY.md) | 支持的版本范围、漏洞报告渠道（GitHub Security Advisory）、部署威胁模型、已知未修风险 |
| [LICENSE](LICENSE) | MIT 许可证 |
| [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) | Contributor Covenant 2.1 中文正文，含本项目越界行为清单（公开 API Key、他人音频与转录文本）与报告 / 执行流程 |

- 发现 bug / 想加功能：请先开 Issue，附版本、复现步骤、期望行为与实际行为。
- 提 PR 前请把 [开发者指南](#开发者指南) 里的四条自查跑完，并把真实输出贴进 PR 描述。
- 安全问题**不要**开公开 issue，请按 [SECURITY.md](SECURITY.md) 私密上报。

## 许可证

与上游一致，采用 [MIT](LICENSE) 许可证。
