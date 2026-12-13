# Security Policy

本文件说明 siliconflow-speech-to-text-windows 的**漏洞报告渠道**、**部署威胁模型**、**密钥卫生要求**、**已实现的缓解措施**，以及**已知未修风险**。

> **行号基准**：本文所有 `app.py:行号` 对应仓库快照中 **1766 行** 的 `app.py`（文件 mtime `2026-12-12 11:16`）。若你手上的版本行号漂移，请以文中给出的**函数名 / 常量名**为锚点重新定位（例：`grep -n "def guard_api_surface" app.py`）。

---

## 1. 支持的版本与漏洞报告渠道

### 1.1 支持范围

| 版本 | 安全更新 | 说明 |
| --- | --- | --- |
| `main` 分支最新提交 | ✅ 支持 | 只对最新代码提供修复 |
| 最新 GitHub Release 构建（`SiliconflowSTT.exe`） | ✅ 支持 | 修复会随下一个 Release 重新打包 |
| 更早的 Release / 自行修改的分支 | ❌ 不支持 | 请先升级到最新 Release 再复现 |

本项目的发布形态是「单文件 Windows 可执行程序 + 用户本地 `.env` 配置」，不存在常驻服务端多副本升级的问题；升级方式就是下载新的 Release 覆盖旧 exe，并保留原有 `.env`。

### 1.2 报告渠道

**请通过 GitHub Security Advisory 私密上报，不要开公开 issue：**

1. 打开仓库页面 → **Security** → **Advisories** → **Report a vulnerability**（即 GitHub 的私密漏洞报告入口）。
2. 在报告中尽量包含：受影响版本 / 提交号、操作系统与安装方式（源码运行 or exe）、复现步骤、期望行为与实际行为、影响评估（是否可读到他人转写文本、是否可消耗上游 API 配额、是否需要用户交互）。
3. 如果报告涉及**已泄漏的密钥**，请**不要**把密钥原文贴进报告正文，只说明「哪个变量、在哪次提交/哪个截图里出现过」即可。

> 本仓库不提供安全邮箱，也不在 README / issues 中接受漏洞报告 —— 唯一渠道是上面的 GitHub Security Advisory。

### 1.3 响应时限（承诺）

| 阶段 | 目标时间 |
| --- | --- |
| 确认收到并完成初判 | 7 个自然日内 |
| 给出修复方案或临时缓解建议 | 14 个自然日内 |
| 高危问题（可远程触发 / 可泄漏密钥或他人数据）修复发布 | 30 个自然日内 |
| 公开致谢与 advisory 发布 | 修复版本发布后，与报告者协商时间公开 |

若超过 7 天未收到确认，请在原 advisory 里追加一条评论提醒（GitHub 会把通知推给维护者）。

---

## 2. 部署威胁模型

本程序的设计定位是**单用户本机工具**：把本地音频交给上游 ASR 服务转写，再把文本交给上游 LLM 做校准 / 摘要 / 笔记。它不是多租户服务，因此**默认没有任何用户体系**。这个前提决定了下面的暴露面。

### 2.1 `/v1/*`：需要 Bearer 令牌，未配置即关闭

- 鉴权在 `app.py:1283`（`check_openai_auth`，`@app.before_request`）对所有 `/v1/` 前缀请求生效。
- **未设置 `API_ACCESS_TOKEN` 时一律返回 503**（`app.py:1285-1293`，错误体 `API access is not configured on the server.`）—— 即"默认关闭"，而不是"默认放行"。
- 令牌比较使用 `hmac.compare_digest`（`app.py:1300-1303`），常量时间，避免逐字节时序侧信道。
- `/v1/models`、`/v1/audio/transcriptions` 两个端点（`app.py:1367`、`app.py:1390`）都在这层之后。
- 由于鉴权发生在 `before_request`，**跨站预检 `OPTIONS /v1/*` 也会被要求 Bearer**，浏览器跨站 JS 因此拿不到 `Access-Control-Allow-*`，等于顺带阻断了浏览器端跨站调用 `/v1/*`。

### 2.2 `/api/*`：**没有鉴权**，这是本项目最大的部署约束

- `/api/transcribe`、`/api/recalibrate`、`/api/summarize`、`/api/generatenote`（`app.py:1478`、`1518`、`1540`、`1555`）服务于内置网页 UI，**不做任何令牌校验、也不做 cookie 会话**。
- 判定为"只要有网络可达性就能调用"，因此**谁能连上端口，谁就能花你的上游 API 配额（=你的钱），并读到该次调用的转写文本**。

### 2.3 监听地址：默认 `127.0.0.1`（仅回环）

- 默认值见 `app.py:172`（`HOST = _text_env("HOST", "127.0.0.1")`），实际绑定见 `app.py:1766`（`serve(app, host=HOST, port=SERVER_PORT)`），启动横幅见 `app.py:1744-1745`。
- **默认不可从局域网访问**：只有本机回环能连上，同 Wi-Fi / 同办公网段的设备一律连不上。这与 2.2 的「`/api/*` 无鉴权」配合，把默认暴露面压到最小。
- 确需对外服务时必须**显式**把 `HOST` 设为 `0.0.0.0`（或具体网卡地址）。此时启动横幅会额外告警「当前监听所有网卡，局域网内其他机器可访问页面」（`app.py:1754-1758`），请同时置于反向代理之后并配置 `API_ACCESS_TOKEN` 与代理层访问控制。**不要把端口映射到公网。**

### 2.4 跨站请求风险（本地浏览器 + 不可信网页）

攻击链是真实存在的：你一边开着本地服务，一边在同一个浏览器里打开了任意不可信网页，该网页就可以：

1. 向 `http://127.0.0.1:5000/api/transcribe` 发一个**跨站 `POST`**（multipart 表单属于 CORS "simple request"，**不触发预检**，浏览器不会先问你）；
2. 消耗你的 `S2T_API_KEY` / `OPT_API_KEY` 配额；
3. 响应体虽然因为缺少 `Access-Control-Allow-Origin` 而**读不到**（同源策略兜住了"读"），但"写"（发起请求、让服务器替你花钱）已经发生。

**已施加的缓解措施：**

- **跨站来源拦截**：`guard_api_surface` 对 `/api/` 的 `POST` 检查 `Origin`，命中不可信来源直接 `403`。可信集合 = 回环地址族 + 非通配的 `HOST` + `ALLOWED_ORIGIN_HOSTS`；`HOST` 为 `0.0.0.0/::` 时只额外信任 IP 字面量形式的请求主机（局域网直连可用，域名一律拒绝，防 DNS rebinding）。`Origin: null`（`file://`、沙箱 iframe）一律视为跨站（`_is_cross_site_origin`）。
- **每客户端固定窗口限流**：`app.py:170-177`（配置）、`app.py:212`（`FixedWindowRateLimiter`，带锁、窗口清理与 `RATE_LIMIT_MAX_TRACKED_KEYS` 上限）、`app.py:1347-1364`（应用点，超限返回 `429` + `Retry-After`）。默认 60 次/分钟，`RATE_LIMIT_PER_MINUTE=0` 可关闭。
- **限流 key 不可伪造**：`app.py:326`（`_client_key`）在 `TRUST_PROXY`（`app.py:181`）**默认关闭**时只取 `request.remote_addr`，把 `X-Forwarded-For` / `X-Real-IP` 完全忽略——客户端每次换一个伪造的 XFF 值也换不出新的计数桶；只有显式设置 `TRUST_PROXY=1` 时才取 `X-Forwarded-For` 的**最右一跳**。开启前提与反向代理配置见 2.6。
- **响应硬化**：`app.py:1260-1276`（`add_security_headers`，`@app.after_request`）—— `X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`、CSP（`default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'`）。`style-src` 的 `'unsafe-inline'` 是给内联样式块留的口子，`script-src` 不含 `'unsafe-inline'` / `'unsafe-eval'`，脚本注入面仍是收紧的。
- **无 CORS 通配**：项目不引入 `flask-cors`，不返回任何 `Access-Control-Allow-Origin`（`grep -n "CORS" app.py` 无命中），因此跨站**读**响应被浏览器默认拒绝。这是"故意不配"，不是遗漏。

### 2.5 正确的部署姿态（一句话版）

> **只在本机用（`HOST=127.0.0.1`），或者只在你完全信任的内网用；不要暴露到公网；不要在需要处理敏感录音的机器上同时浏览不可信网页。** 需要给别的程序调 `/v1/*` 时，务必设置一个高熵 `API_ACCESS_TOKEN`。

### 2.6 反向代理部署（`TRUST_PROXY` 的正确用法）

`/api/*` 的限流 key 由 `_client_key`（`app.py:326`）决定，其行为**完全取决于** `TRUST_PROXY`（`app.py:181`）：

| 部署形态 | 应设值 | 限流 key 取值 | 说明 |
| --- | --- | --- | --- |
| 直连（本机 / 内网直接访问 `:5000`） | `TRUST_PROXY=`（默认，关闭） | `request.remote_addr` | 只认 TCP 对端地址。客户端自行塞 `X-Forwarded-For` / `X-Real-IP` 一律被忽略，无法换出新计数桶 |
| 置于可信反向代理之后（Nginx / Caddy / Cloudflare Tunnel 等），**且回源端口不可直连** | `TRUST_PROXY=1` | `X-Forwarded-For` 的**最右一跳** | 最右一跳是最近一层代理追加的值；左侧各跳仍可能是调用方自称的，不可信 |

开启 `TRUST_PROXY` 的三条硬性前提，缺一不可：

1. **回源端口必须被防火墙隔离。** 把 `HOST` 设为 `127.0.0.1`，或用 `iptables` / `ufw` / 云安全组只放行反代所在主机的来源 IP。否则攻击者绕过反代直连回源端口后，可以自己写 `X-Forwarded-For` 并拿到任意限流桶——此时开启 `TRUST_PROXY` 不是"适配部署"，而是**把伪造口子重新打开**。
2. **只信任最近一跳。** 本实现固定取最右一跳（`app.py:329-334`），不读 `X-Real-IP`，也不解析多跳信任链。若反代把客户端自带的 `X-Forwarded-For` 原样透传而不是追加，最右一跳就不再可信，属于反代侧配置错误而非本程序缺陷。
3. **反代必须无条件覆写该头。** Nginx 用 `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`（追加语义）；Caddy 默认即追加。不要用 `$http_x_forwarded_for` 这类"透传原值"的写法。

> 判定口径：**"客户端能不能直接连到本进程的监听端口"是唯一判据。** 能 → 保持 `TRUST_PROXY` 关闭；不能（且代理自身可信）→ 才可开启。开启后所有可达本端口的客户端共享同一套 XFF 语义，判断错了等于没有限流。

---

## 3. 密钥卫生

### 3.1 `.env` 不入库

- `.gitignore:19-22` 忽略 `.env` 与 `.env.*`，并用 `!.env.example` 显式放行示例文件。
- 程序读取顺序见 `app.py:71`（`_load_dotenv(os.path.join(_config_root(), ".env"))`，解析实现 `app.py:47`）；`.env` 与 exe 同目录。
- `.env.example` 里所有 `*_KEY` / `*_TOKEN` 必须**永远留空提交**（`.env.example:3-4` 已写明该约定）。

### 3.2 已入 Git 的密钥 = 已泄漏

- **一旦 `S2T_API_KEY` / `OPT_API_KEY` / `API_ACCESS_TOKEN` 的真实值出现在任何一次提交、issue、README、截图、日志、Release 说明里，就必须立即轮换**。后续用 `git rm`/改写历史"删掉"不能补救：克隆过仓库的人、GitHub 的缓存、以及各镜像都已经带走了它。
- 轮换动作：到上游控制台吊销旧 key → 生成新 key → 只写进本地 `.env`（不提交）→ 如已推送过历史，再评估是否需要 `git filter-repo` 清理历史（**清理历史属于破坏性操作，需由仓库所有者自行决定并提前通知协作者**）。
- `API_ACCESS_TOKEN` 等同密钥：请用 `python -c "import secrets;print(secrets.token_urlsafe(32))"` 生成（见 `.env.example:31`），不要复用其他服务口令，不要写进截图或日志。
- 本仓库当前状态：全仓库源码/模板/脚本扫描未发现硬编码密钥（`grep -rInE "sk-[A-Za-z0-9]{16,}|api[_-]?key\s*=\s*[\"'][^\"']{12,}"` 无命中），工作树中不存在 `.env`。历史提交的可核验范围为「无法验证」——本环境没有 `git` 二进制，无法执行 `git log -p` 审计历史，需在本地带 `.git` 的克隆上补做：

  ```sh
  git log -p --all -- .env .env.* | grep -iE "key|token|secret" | head
  git log --all --diff-filter=A --name-only | grep -iE "\.env$" | head
  ```

---

## 4. 已实现的缓解措施（逐条对应代码）

| # | 措施 | 位置（行号对应 1766 行快照；请以函数名/常量名为准） | 实测/说明 |
| --- | --- | --- | --- |
| 1 | 安全响应头（nosniff / DENY / no-referrer / CSP） | `app.py:1260-1276`（`add_security_headers`） | 全部走 `setdefault`，不覆盖业务既有头；CSP 无 `unsafe-inline` 脚本，仅允许 `style-src 'unsafe-inline'` |
| 2 | 请求体大小上限 `MAX_CONTENT_LENGTH` | `app.py:183`（= `MAX_UPLOAD_BYTES` + `MULTIPART_OVERHEAD_BYTES`）；上限来源 `app.py:159`；单文件二次校验 `app.py:1104`；413 处理器 `app.py:1574-1586` | 默认 100 MB（`MAX_UPLOAD_MB`），双保险：框架层拒收 + 业务层显式判断 |
| 3 | 文本长度上限 | `app.py:160`（`MAX_TEXT_CHARS`）、校验 `app.py:652-658`（`_validate_text`） | 默认 250000 字符，超限返回 413 |
| 4 | Bearer 常量时间比较 + 未配置即 503 | `app.py:1300-1303`（`hmac.compare_digest`）、`app.py:1285-1293`（503） | scheme 大小写不敏感、token 前后空白被裁掉；实测 `GET /v1/models` 无头 → 401，`/v1/models/` → 401，`OPTIONS /v1/audio/transcriptions` → 401 |
| 5 | `/api/*` 跨站来源拦截 | `app.py` 的 `guard_api_surface`；辅助 `_trusted_origin_hosts` / `_origin_host` / `_is_cross_site_origin` | 实测：`Origin: https://evil.example` → **403**；`Origin: null` → **403**；`Origin: http://127.0.0.1:5000` → 200 |
| 6 | `/api/*` 每客户端固定窗口限流 | `app.py:212`（`FixedWindowRateLimiter`）、`app.py:1347-1364`（应用点）、`app.py:170-177`（配置） | 实测：`RATE_LIMIT_PER_MINUTE=3` 时第 4 次起 `429` + `Retry-After: 60`；计数表有 `RATE_LIMIT_MAX_TRACKED_KEYS=10000` 上限并清理过期桶 |
| 7 | **限流 key 不可伪造（`X-Forwarded-For` 伪造不再能绕过限流）** | `app.py:326`（`_client_key`）、开关 `app.py:181`（`TRUST_PROXY`，默认关闭） | 默认关闭时限流 key 取 `request.remote_addr`，`X-Forwarded-For` / `X-Real-IP` 被完全忽略。修复前：轮换 6 个不同 XFF 值 → 6 次全 `200`（零限流）；修复后同一载荷 → 第 2 次即 `429`。回归用例 `tests/test_rate_limit.py:236`、`:251`。开启条件见 2.6 |
| 8 | 上游错误详情截断与凭据脱敏（不回显完整上游报文或密钥） | `app.py:22`（`MAX_ERROR_DETAIL_CHARS = 200`）、`_truncate_detail`、`_redact_secrets`、`_extract_api_error_message` | 实测 `_truncate_detail("A"*500)` → 长度 200；空值 → `上游服务未提供错误详情`；`sk-` 形态 token 与已配置 key 被替换为 `***` |
| 9 | 前端不做 HTML 注入 | `static/script.js:5` 明文约定「一律 `textContent`，禁止 `innerHTML`」；全仓库 `grep -rn "innerHTML\|insertAdjacentHTML\|document.write" static templates` 仅命中该注释 | 转写文本、上游错误、模型输出都按纯文本写入 DOM |
| 10 | 无 CORS 通配 | `grep -cn "CORS\|Access-Control-Allow" app.py` → `0` | 跨站读响应被浏览器拒绝 |
| 11 | 依赖版本上下界 + 供应链说明 | `requirements.txt:12-15` | 4 个运行时依赖全部 `>=下界,<上界`；`pip_audit` 结论见 `findings/P5_security.md` |

---

## 5. 已知未修风险（如实列出）

以下问题**当前版本仍然存在**，不是"待补充文档"，而是真实的代码级缺口。请按表中的缓解方式自行权衡使用场景。

> 原 §5.1「`X-Forwarded-For` 可伪造 → 限流可被绕过」**已于 2026-12-11 修复**（`TRUST_PROXY` 默认关闭 + `_client_key` 只认 `remote_addr` + 回归用例），已移入第 4 节第 7 条，证据见 `findings/P5_security.md` 的「修复回填」节。本节不再列出。

> 原 §5.1「默认监听 `0.0.0.0`」**已于 2026-12-12 修复**：`app.py:172` 的 `HOST` 默认值由 `0.0.0.0` 收紧为 `127.0.0.1`（安全默认），仅显式配置 `HOST=0.0.0.0` 时才对外监听并额外打印局域网可达告警（`app.py:1754-1758`）。改造前 md5 `b77a0f02551a6c8649349e4cc265e20e`、改后 `ad9187bc74a91f09e77ea552da32176b`（1766 行不变，`app.py:1740-1766` 启动段未触碰）。回归用例：`tests/test_startup_banner.py::test_default_host_binds_loopback_only`（断言 `serve(host="127.0.0.1")`）、`::test_explicit_wildcard_host_warns_about_lan_and_reports_rate_limit`（断言显式 `0.0.0.0` 原样透传）、`tests/test_rate_limit.py::test_default_host_binds_loopback_only`（断言 `module.HOST == "127.0.0.1"`）。相关说明已并入第 2.3 节。本节编号保持原样，不再单列。

### 5.2 提示词注入面始终存在（中）

- 位置：`app.py:358`（`HARDCODED_OPTIMIZATION_PROMPT`）、`app.py:880`（system 消息）、`app.py:881-884`（把 `context_sentence` 与 `text_chunk` 直接拼进 user 消息）、`app.py:888`（user 消息入列）、摘要 `app.py:722`（`_request_text_transformation`，system/user 拼接在 `:723-726`）与调用点 `:961`、笔记 `:1064`。
- 后果：音频转写文本或 `/api/recalibrate`、`/api/summarize`、`/api/generatenote` 的入参是**用户可控文本**，其中可以夹带「忽略上述指令」一类内容，改变校准/摘要/笔记的输出。影响面限于**本机用户自己的输出内容**（不会跨用户、不触达他人数据），但会让"笔记/摘要"输出不可信，也可能诱导模型输出超长内容从而消耗更多配额。
- 为什么现在不改：这是 LLM 应用的固有面，只能用「分隔符包裹 + 输出后置校验 + 长度上限」降低而不能消除；现有代码已有分隔标记（`---TEXT TO CALIBRATE---`，`app.py:884`）与 250000 字符上限（`MAX_TEXT_CHARS`，`app.py:160` 定义，校验点 `:656`、`:905`、`:970`、`:1035`），进一步加固需要与输出渲染链路一起改，避免影响前端展示。
- 用户侧缓解：不要拿不可信来源的音频/文本喂给校准与笔记功能；把输出当"草稿"而非"事实"。

### 5.3 `dist/*.exe`（11 MB 二进制）在仓库中（低）

- 位置：`dist/SiliconflowSTT.exe`（11064814 字节），来自上游源码快照 `siliconflow-speech-to-text-windows-main/dist/SiliconflowSTT.exe`（`tar tzf` 可证）。
- 后果：仓库体积膨胀、二进制不可 review（无法确认该 exe 是否由当前源码构建）、与「Release 分发」的策略冲突。
- 现状：`.gitignore:4-8` 已加 `dist/`、`*.exe`，**但已被 git 跟踪的文件不会因 `.gitignore` 自动移除**。移除需要 `git rm --cached` 并提交，属于历史/发布流程改动。
- 为什么本轮不改：本环境**没有 `git` 二进制**（`git: not found`），无法执行跟踪状态校验与 `git rm --cached`；且删除会改变仓库分发方式，需仓库所有者确认。

### 5.4 无 CI / 无依赖自动更新 / 无锁文件（低）

- 现状：源码快照中**不存在 `.github/` 目录**（`ls -a` 与 `tar tzf | grep github` 均无命中）→ 没有 GitHub Actions、没有 Dependabot / Renovate、也没有 `requirements.lock`。
- 后果：依赖升级与 CVE 发现全靠人工；当前 4 个运行时依赖无已知漏洞（见 `findings/P5_security.md` 的 `pip_audit` 结论），但这个状态**不会被自动监控**。
- 为什么本轮不改：CI 文件与仓库发布流程强耦合，且需与仓库所有者确认 Windows 打包链（`build_windows.bat`）如何接入。

### 5.5 非浏览器客户端不受 Origin 校验约束（信息）

- `app.py:311`（`_is_cross_site_origin`，其中 `app.py:318-319` 为 `if not origin: return False`）：缺失 `Origin` 视为非同源，因此 `curl` / Python 脚本可以照常 POST `/api/*`。
- 这是**设计上的取舍**（否则本机脚本无法调用），但它意味着 Origin 校验只挡浏览器，**不挡脚本**；脚本侧的唯一屏障是限流——而限流的 key 已不可伪造（第 4 节第 7 条），所以脚本侧仍受固定的每 IP 配额约束。

### 5.6 UI 页面本身无登录（信息）

- `grep -n "UI_ACCESS\|WWW-Authenticate\|Basic" app.py` 无命中：网页 UI（`app.py:1195-1196`，`/`）没有口令保护，端口可达即可用。
- 与 5.1 同源问题：把监听收紧到回环地址，或只在可信网络使用。

### 5.7 上传音频会原样转发给上游服务（信息）

- `app.py:1088`（`_transcribe_audio_file`）+ `app.py:1115`（`headers = {"Authorization": f"Bearer {S2T_API_KEY}"}`）、`app.py:684`（OPT 侧同形）：音频字节直接发给 `S2T_API_URL`，文本直接发给 `OPT_API_URL`。
- 后果：**隐私边界等于你配置的上游服务商**。含敏感信息的录音不要用第三方 ASR/LLM 处理，或改成本地部署的上游服务地址。

---

## 6. 相关文档

- `README.md`「安全与隐私」章节（部署提醒）
- `.env.example`（配置项逐个注释，含默认部署姿态警告）
- `findings/P5_security.md`（P0–P3 问题清单：影响面、利用条件、修复状态、未修原因）
- `requirements.txt` / `requirements-dev.txt`（依赖上下界与供应链策略）

---

_最后更新：2026-12-11。若你发现本文档与实际代码不一致，以代码为准，并请通过 GitHub Security Advisory 或普通 issue 告知我们。_
