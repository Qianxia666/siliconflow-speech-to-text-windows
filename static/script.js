/* ==========================================================================
   语音转写 · Windows 桌面版 — 前端交互
   --------------------------------------------------------------------------
   约定：
   1) 服务端返回的文本一律用 textContent 写入，禁止 innerHTML（防 XSS）；
   2) 每个请求都有超时 + 可取消句柄，busy 期间重复触发一律短路；
   3) 错误文案按 HTTP 状态码分流（400 / 413 / 429 / 5xx 各不相同）；
   4) 状态变化同时写视觉与 aria-live 区域，键盘与读屏行为一致。
   ========================================================================== */
(function () {
    'use strict';

    function boot() {
        const body = document.body;

        function readPositiveInt(raw, fallback) {
            const parsed = Number.parseInt(raw, 10);
            return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : fallback;
        }

        // 服务端下发的运行参数；任何缺失/非法都回退内置默认值，绝不因配置问题中断 boot()。
        const APP_CONFIG_FALLBACK = Object.freeze({
            // 仅兜底：与后端 FRONTEND_REQUEST_TIMEOUT_MS 一致（6 小时），覆盖多分块最坏耗时
            request_timeout_ms: 21600000,
            max_upload_mb: 100,
            max_text_chars: 250000,
            rate_limit_per_minute: 60,
            rate_limit_window_seconds: 60
        });
        // 冷却上限：避免异常大的 Retry-After 把界面锁死
        const RATE_LIMIT_MAX_COOLDOWN_SECONDS = 900;

        function readConfigSource() {
            const meta = document.querySelector('meta[name="app-config"]');
            if (meta && typeof meta.content === 'string' && meta.content.trim()) {
                return { label: 'meta[name="app-config"]', text: meta.content };
            }
            const holder = document.getElementById('app-config');
            if (holder && typeof holder.textContent === 'string' && holder.textContent.trim()) {
                return { label: '#app-config', text: holder.textContent };
            }
            return null;
        }

        function readAppConfig() {
            const config = Object.assign({}, APP_CONFIG_FALLBACK);
            const source = readConfigSource();
            if (!source) {
                console.warn('[app-config] 页面未提供应用配置，全部使用内置默认值。');
                return config;
            }
            let parsed;
            try {
                parsed = JSON.parse(source.text);
            } catch (error) {
                console.warn('[app-config] ' + source.label + ' 不是合法 JSON，使用内置默认值。', error);
                return config;
            }
            if (!parsed || typeof parsed !== 'object') {
                console.warn('[app-config] ' + source.label + ' 不是对象，使用内置默认值。');
                return config;
            }
            Object.keys(APP_CONFIG_FALLBACK).forEach(function (key) {
                const value = Number(parsed[key]);
                if (Number.isFinite(value) && value > 0) {
                    config[key] = value;
                } else if (parsed[key] !== undefined) {
                    console.warn(
                        '[app-config] 字段 ' + key + ' 非法（' + String(parsed[key]) + '），回退为 ' +
                        APP_CONFIG_FALLBACK[key] + '。'
                    );
                }
            });
            return config;
        }

        const APP_CONFIG = readAppConfig();
        const RATE_LIMIT_WINDOW_SECONDS = APP_CONFIG.rate_limit_window_seconds;

        const MAX_UPLOAD_BYTES = readPositiveInt(body.dataset.maxUploadBytes, 100 * 1024 * 1024);
        const MAX_UPLOAD_MB = readPositiveInt(
            body.dataset.maxUploadMb,
            Math.ceil(MAX_UPLOAD_BYTES / (1024 * 1024))
        );
        const MAX_TEXT_CHARS = readPositiveInt(body.dataset.maxTextChars, APP_CONFIG.max_text_chars);
        // 超时不再硬编码：由服务端 app_config.request_timeout_ms 下发（后端取覆盖多分块
        // 最坏耗时的 6 小时安全上限）。前端 abort 只是不再等待，服务端仍会继续跑。
        const REQUEST_TIMEOUT_MS = APP_CONFIG.request_timeout_ms;
        const COPY_FEEDBACK_MS = 2000;

        const transcriptionForm = document.getElementById('transcriptionForm');
        const audioFileInput = document.getElementById('audioFile');
        const audioFileLabel = document.getElementById('audioFileLabel');
        const fileSummary = document.getElementById('fileSummary');
        const fileNameDisplay = document.getElementById('fileNameDisplay');
        const fileMetaDisplay = document.getElementById('fileMetaDisplay');
        const fileAnnounce = document.getElementById('fileAnnounce');
        const submitBtn = document.getElementById('submitBtn');
        const cancelBtn = document.getElementById('cancelBtn');
        const statusMessage = document.getElementById('statusMessage');
        const workspaceStatus = document.getElementById('workspaceStatus');
        const resultContent = document.getElementById('resultContent');
        const emptyState = document.getElementById('emptyState');
        const activeViewLabel = document.getElementById('activeViewLabel');
        const resultStats = document.getElementById('resultStats');
        const transcriptionResult = document.getElementById('transcriptionResult');
        const copyBtn = document.getElementById('copyBtn');
        const recalibrateBtn = document.getElementById('recalibrateBtn');
        const summarizeBtn = document.getElementById('summarizeBtn');
        const generateNotesBtn = document.getElementById('generateNotesBtn');
        const capHint = document.getElementById('capHint');
        const uploadProgress = document.getElementById('uploadProgress');
        const uploadProgressTrack = document.getElementById('uploadProgressTrack');
        const uploadProgressFill = document.getElementById('uploadProgressFill');
        const uploadProgressText = document.getElementById('uploadProgressText');
        const tablist = document.querySelector('.tabs');
        const sourceTab = document.getElementById('sourceTab');
        const summaryTab = document.getElementById('summaryTab');
        const notesTab = document.getElementById('notesTab');
        const viewTabs = [sourceTab, summaryTab, notesTab];
        const resultsWorkspace = document.querySelector('.workspace');

        const featureConfigured = {
            s2t: body.dataset.s2tConfigured === 'true',
            calibration: body.dataset.calibrationConfigured === 'true',
            summary: body.dataset.summaryConfigured === 'true',
            notes: body.dataset.notesConfigured === 'true'
        };

        const viewLabels = { source: '原文', summary: '摘要', notes: '笔记' };
        const viewTabIds = { source: 'sourceTab', summary: 'summaryTab', notes: 'notesTab' };

        // 后端 /api 的中文错误本身就面向用户，直接展示；
        // 框架层兜底（400/404/405/500）返回英文，这里换成中文提示。
        const HTTP_ERROR_HINTS = {
            400: '请求无效，请检查所选文件或输入内容后重试',
            401: '鉴权失败，请检查 API_ACCESS_TOKEN 配置',
            403: '没有权限访问该接口',
            404: '接口不存在，前端与服务端版本可能不一致',
            405: '请求方法不被允许',
            408: '请求超时，请重试',
            413: '音频文件过大，最大支持 ' + MAX_UPLOAD_MB + ' MB',
            415: '不支持的文件类型',
            422: '请求内容无法处理，请检查后重试',
            429: '请求过于频繁（已触发限流），请稍等片刻再试',
            500: '本地服务内部错误，请查看命令行窗口的日志',
            502: '上游接口返回错误，请稍后重试',
            503: '服务暂时不可用（可能尚未配置或正在重启）',
            504: '上游接口响应超时，请稍后重试'
        };

        let selectedFile = null;
        let currentRawTranscription = '';
        let currentCalibratedText = '';
        let summaryText = '';
        let notesText = '';
        let activeView = 'source';
        let busy = false;
        let lastFailed = false;
        let activeDeadline = null;
        let copyResetTimer = 0;
        let cooldownRemaining = 0;
        let cooldownTimer = 0;
        let cooldownNotice = null;

        /* ------------------------------------------------------------ 工具 */

        function getButtonLabel(button) {
            const label = button.querySelector('[data-button-label]');
            return label ? label.textContent : button.textContent;
        }

        function setButtonLabel(button, text) {
            const label = button.querySelector('[data-button-label]');
            if (label) {
                label.textContent = text;
            } else {
                button.textContent = text;
            }
        }

        function formatFileSize(bytes) {
            if (!Number.isFinite(bytes) || bytes < 0) return '大小未知';
            if (bytes < 1024) return bytes + ' B';
            if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
            return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
        }

        function getFileType(file) {
            const extension = file.name.includes('.') ? file.name.split('.').pop() : '';
            return extension ? extension.toUpperCase() : '音频';
        }

        // 与 Array.from(text).length 严格等价：按 Unicode 码点计数，成对的高/低代理
        // 合并为 1 个码点（如 😀 = U+D83D U+DE00 计 1），孤立代理各计 1；空串为 0。
        // 自测：countCharacters('a😀中') === 3；countCharacters('') === 0；countCharacters(null) === 0。
        // 用索引循环替代 Array.from 的一次性数组分配，250k 字符下从 ~24ms 降到 <1ms。
        function countCharacters(text) {
            if (!text) return 0;
            let count = 0;
            for (let i = 0; i < text.length; i += 1) {
                const code = text.charCodeAt(i);
                if (code >= 0xd800 && code <= 0xdbff && i + 1 < text.length) {
                    const next = text.charCodeAt(i + 1);
                    if (next >= 0xdc00 && next <= 0xdfff) i += 1;
                }
                count += 1;
            }
            return count;
        }

        function hasChinese(text) {
            return /[\u4e00-\u9fff]/.test(text);
        }

        function createRequestError(message, extra) {
            const error = new Error(message);
            if (extra) {
                Object.keys(extra).forEach(function (key) {
                    error[key] = extra[key];
                });
            }
            return error;
        }

        /* ------------------------------------------------------- 状态与播报 */

        function updateStatus(message, type) {
            statusMessage.className = 'status-message';
            if (!message || !type) {
                statusMessage.textContent = '';
                statusMessage.hidden = true;
                return;
            }
            statusMessage.classList.add(type);
            statusMessage.hidden = false;
            statusMessage.textContent = String(message);
        }

        function updateWorkspaceStatus() {
            const hasText = Boolean(currentCalibratedText.trim());
            let text = '等待音频';
            let state = 'idle';
            if (busy) {
                text = '正在处理';
                state = 'busy';
            } else if (hasText) {
                text = '处理完成';
                state = 'done';
            } else if (lastFailed) {
                text = '请求失败';
                state = 'error';
            } else if (selectedFile) {
                text = '待开始';
                state = 'ready';
            }
            workspaceStatus.textContent = text;
            workspaceStatus.dataset.state = state;
            // 主操作强调只在"有文件待转录 / 已出结果"时切换，避免失败后按钮失去主次
            body.dataset.stage = busy ? 'busy' : hasText ? 'done' : selectedFile ? 'ready' : 'idle';
        }

        function setProgressVisible(visible) {
            uploadProgress.hidden = !visible;
            if (!visible) {
                uploadProgressFill.style.width = '0%';
                uploadProgressText.textContent = '上传 0%';
                uploadProgressTrack.setAttribute('aria-valuenow', '0');
                uploadProgressTrack.removeAttribute('aria-valuetext');
            }
        }

        function setProgress(ratio) {
            const percent = Math.max(0, Math.min(100, Math.round((Number(ratio) || 0) * 100)));
            uploadProgressFill.style.width = percent + '%';
            uploadProgressTrack.setAttribute('aria-valuenow', String(percent));
            if (percent >= 100) {
                uploadProgressText.textContent = '上传完成…';
                uploadProgressTrack.setAttribute('aria-valuetext', '上传完成，正在等待转录');
            } else {
                uploadProgressText.textContent = '上传 ' + percent + '%';
                uploadProgressTrack.setAttribute('aria-valuetext', '已上传 ' + percent + '%');
            }
        }

        /* ------------------------------------------------------- 请求封装 */

        function createDeadline(timeoutMs) {
            const controller = new AbortController();
            const timer = window.setTimeout(function () {
                controller.abort('timeout');
            }, timeoutMs);
            return {
                controller: controller,
                signal: controller.signal,
                reason: function () {
                    return controller.signal.aborted ? controller.signal.reason : null;
                },
                abort: function (reason) {
                    window.clearTimeout(timer);
                    if (!controller.signal.aborted) {
                        controller.abort(reason || 'user');
                    }
                },
                dispose: function () {
                    window.clearTimeout(timer);
                }
            };
        }

        function abortError(reason) {
            if (reason === 'timeout') {
                return createRequestError(
                    '请求超时，已停止等待。请稍后重试，或换用更短的音频。',
                    { code: 'timeout' }
                );
            }
            return createRequestError('已取消本次请求。', { code: 'abort' });
        }

        function networkError() {
            return createRequestError(
                '无法连接到本地服务，请确认命令行窗口仍在运行。',
                { code: 'network' }
            );
        }

        function parseJsonBody(text, status) {
            if (!text) return null;
            try {
                return JSON.parse(text);
            } catch (_error) {
                throw createRequestError(
                    '服务返回了无法解析的响应（状态 ' + status + '），请重试。',
                    { status: status, code: 'parse' }
                );
            }
        }

        // 非 2xx 的响应体未必是 JSON（网关/反代常见 429/502 的 HTML 错误页）。解析失败不能
        // 盖掉状态码与 Retry-After，否则 httpError() 的 429 分支（withRetryHint /
        // readRetryAfterSeconds / 冷却启动）永远走不到。这里降级为 null 交给
        // httpError(status, null, headers) 做状态映射；只有 2xx 才保留 parse 异常，
        // 因为成功响应必须给出可用的 JSON 对象。
        // 自测：429 + HTML 正文 + Retry-After: 30 → 抛 { code:'http', status:429, retryAfter:30 }，
        //       而不是 { code:'parse' }；200 + 非 JSON 正文 → 仍抛 { code:'parse' }。
        function parseJsonBodyForStatus(text, status) {
            try {
                return parseJsonBody(text, status);
            } catch (error) {
                if (status >= 200 && status <= 299) throw error;
                return null;
            }
        }

        function extractErrorMessage(data, fallback) {
            if (typeof data === 'string') return data;
            if (typeof data?.error === 'string') return data.error;
            if (typeof data?.error?.message === 'string') return data.error.message;
            if (typeof data?.message === 'string') return data.message;
            return fallback;
        }

        // headers 兼容两种形态：fetch 的 Headers（有 get）与 XMLHttpRequest（有 getResponseHeader）
        function readHeader(headers, name) {
            if (!headers) return null;
            try {
                if (typeof headers.get === 'function') return headers.get(name);
                if (typeof headers.getResponseHeader === 'function') return headers.getResponseHeader(name);
            } catch (_error) {
                return null;
            }
            return null;
        }

        function readRetryAfterSeconds(headers) {
            const raw = readHeader(headers, 'Retry-After');
            if (typeof raw !== 'string' || !raw.trim()) return RATE_LIMIT_WINDOW_SECONDS;
            const seconds = Number.parseInt(raw, 10);
            if (!Number.isFinite(seconds) || seconds <= 0) return RATE_LIMIT_WINDOW_SECONDS;
            return Math.min(seconds, RATE_LIMIT_MAX_COOLDOWN_SECONDS);
        }

        // 后端 429 正文已自带「请在 N 秒后重试」；前端兜底文案与它互斥，二者只出现一次，
        // 既不重复拼接，也不会丢掉秒数（优先采用后端给出的秒数）。
        // 自测：withRetryHint('请求过于频繁，请在 30 秒后重试。', 60)
        //          === '请求过于频繁，请在 30 秒后重试。'（后端文案原样透出，秒数只出现一次）
        //       withRetryHint('请求过于频繁（已触发限流），请稍等片刻再试', 45)
        //          === '请求过于频繁（已触发限流），请稍等片刻再试（请在 45 秒后重试）'（兜底拼接一次）
        //       withRetryHint('', 45) === '请在 45 秒后重试'（正文为空时不产生孤立括号）
        const RETRY_HINT_PATTERN = /请在\s*\d+\s*秒后重试/;

        function withRetryHint(message, retryAfter) {
            const text = typeof message === 'string' ? message : '';
            if (!text) return '请在 ' + retryAfter + ' 秒后重试';
            if (RETRY_HINT_PATTERN.test(text)) return text;
            return text + '（请在 ' + retryAfter + ' 秒后重试）';
        }

        function httpError(status, data, headers) {
            const detail = extractErrorMessage(data, '');
            const hint = HTTP_ERROR_HINTS[status] ||
                (status >= 500 ? HTTP_ERROR_HINTS[500] : '请求失败（状态 ' + status + '）');
            const message = detail && hasChinese(detail) ? detail : hint;
            if (status !== 429) {
                return createRequestError(message, { status: status, code: 'http' });
            }
            // 后端正文（中文限流提示）通常已含「请在 N 秒后重试」，交给 withRetryHint 去重
            const retryAfter = readRetryAfterSeconds(headers);
            return createRequestError(
                withRetryHint(message, retryAfter),
                { status: status, code: 'http', retryAfter: retryAfter }
            );
        }

        async function requestJson(url, payload, deadline) {
            let response;
            try {
                response = await fetch(url, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload),
                    signal: deadline.signal
                });
            } catch (_error) {
                if (deadline.signal.aborted) throw abortError(deadline.reason());
                throw networkError();
            }

            let text;
            try {
                text = await response.text();
            } catch (_error) {
                if (deadline.signal.aborted) throw abortError(deadline.reason());
                throw networkError();
            }

            const data = parseJsonBodyForStatus(text, response.status);
            if (!response.ok) throw httpError(response.status, data, response.headers);
            if (!data || typeof data !== 'object') {
                throw createRequestError('服务返回了空响应，请重试。', { status: response.status });
            }
            return data;
        }

        // fetch 无上传进度，转录单独用 XHR；取消/超时共用同一个 deadline。
        function requestUpload(url, formData, deadline) {
            return new Promise(function (resolve, reject) {
                const xhr = new XMLHttpRequest();
                let settled = false;

                function finish(callback, value) {
                    if (settled) return;
                    settled = true;
                    deadline.dispose();
                    deadline.signal.removeEventListener('abort', handleAbort);
                    callback(value);
                }

                function handleAbort() {
                    xhr.abort();
                }

                xhr.open('POST', url, true);
                xhr.responseType = 'text';

                xhr.upload.addEventListener('progress', function (event) {
                    if (event.lengthComputable && event.total > 0) {
                        setProgress(event.loaded / event.total);
                    }
                });

                xhr.upload.addEventListener('load', function () {
                    setProgress(1);
                });

                xhr.addEventListener('load', function () {
                    let data;
                    try {
                        data = parseJsonBodyForStatus(xhr.responseText, xhr.status);
                    } catch (error) {
                        finish(reject, error);
                        return;
                    }
                    if (xhr.status < 200 || xhr.status > 299) {
                        finish(reject, httpError(xhr.status, data, xhr));
                        return;
                    }
                    if (!data || typeof data !== 'object') {
                        finish(reject, createRequestError('服务返回了空响应，请重试。', { status: xhr.status }));
                        return;
                    }
                    finish(resolve, data);
                });

                xhr.addEventListener('error', function () {
                    finish(reject, networkError());
                });

                xhr.addEventListener('abort', function () {
                    finish(reject, abortError(deadline.reason()));
                });

                if (deadline.signal.aborted) {
                    finish(reject, abortError(deadline.reason()));
                    return;
                }

                deadline.signal.addEventListener('abort', handleAbort);
                xhr.send(formData);
            });
        }

        /* ------------------------------------------------------- 结果渲染 */

        function getDisplayedText() {
            if (activeView === 'summary') return summaryText;
            if (activeView === 'notes') return notesText;
            return currentCalibratedText;
        }

        function updateButtons() {
            const hasSource = Boolean(currentCalibratedText.trim());
            const rawWithinLimit = countCharacters(currentRawTranscription) <= MAX_TEXT_CHARS;
            const sourceWithinLimit = countCharacters(currentCalibratedText) <= MAX_TEXT_CHARS;
            // 429 冷却期内禁止再次提交（否则用户可立刻重发 100 MB 被二次限流）
            const locked = busy || isCoolingDown();

            submitBtn.disabled = locked || !selectedFile || !featureConfigured.s2t;
            recalibrateBtn.disabled = locked || !featureConfigured.calibration ||
                !currentRawTranscription.trim() || !rawWithinLimit;
            summarizeBtn.disabled = locked || !featureConfigured.summary || !hasSource || !sourceWithinLimit;
            generateNotesBtn.disabled = locked || !featureConfigured.notes || !hasSource || !sourceWithinLimit;
            copyBtn.disabled = busy || !getDisplayedText().trim();

            sourceTab.disabled = !hasSource;
            summaryTab.disabled = !summaryText.trim();
            notesTab.disabled = !notesText.trim();

            updateWorkspaceStatus();
        }

        function renderView(requested) {
            let view = requested;
            if (view === 'summary' && !summaryText.trim()) view = 'source';
            if (view === 'notes' && !notesText.trim()) view = 'source';
            if (!viewLabels[view]) view = 'source';
            activeView = view;

            const displayedText = getDisplayedText();
            const hasText = Boolean(displayedText.trim());

            transcriptionResult.textContent = displayedText;
            activeViewLabel.textContent = viewLabels[activeView];
            resultStats.textContent = countCharacters(displayedText).toLocaleString('zh-CN') + ' 字符';
            emptyState.hidden = hasText;
            resultContent.hidden = !hasText;
            resultContent.setAttribute('aria-labelledby', viewTabIds[activeView]);

            viewTabs.forEach(function (tab) {
                const selected = tab.dataset.view === activeView;
                tab.classList.toggle('is-active', selected);
                tab.setAttribute('aria-selected', String(selected));
                // roving tabindex：整组只留一个 Tab 停靠点，组内用方向键移动
                tab.tabIndex = selected ? 0 : -1;
            });

            setButtonLabel(summarizeBtn, summaryText ? '重新生成摘要' : '生成摘要');
            setButtonLabel(generateNotesBtn, notesText ? '重新生成笔记' : '生成笔记');

            updateButtons();
        }

        function resetDerivedResults() {
            summaryText = '';
            notesText = '';
            activeView = 'source';
            renderView('source');
        }

        function clearResults() {
            currentRawTranscription = '';
            currentCalibratedText = '';
            summaryText = '';
            notesText = '';
            activeView = 'source';
            resetCopyFeedback();
            // 这里刻意不调用 resetCooldownOnUnload()：clearResults() 会被 handleSelectedFile() 调用，
            // 冷却期内重选文件就会把 cooldownRemaining 清零、按钮重新可点，等于绕过 429 限流。
            // 冷却只允许两条路径结束：startCooldown() 的倒计时自然归零，或服务端新的 Retry-After 覆盖。
            renderView('source');
        }

        function setBusy(next) {
            busy = next;
            audioFileInput.disabled = next;
            audioFileLabel.classList.toggle('is-disabled', next);
            transcriptionForm.setAttribute('aria-busy', String(next));
            resultsWorkspace.setAttribute('aria-busy', String(next));
            cancelBtn.hidden = !next;
            if (!next) setProgressVisible(false);
            updateButtons();
        }

        /* --------------------------------------------------- 限流冷却（429） */

        function isCoolingDown() {
            return cooldownRemaining > 0;
        }

        // 冷却提示单独占一个 aria-live 区域，避免覆盖 #statusMessage 里的后端错误正文
        function ensureCooldownNotice() {
            if (cooldownNotice) return cooldownNotice;
            cooldownNotice = document.createElement('p');
            cooldownNotice.className = 'status-message cooldown-notice';
            cooldownNotice.setAttribute('role', 'status');
            cooldownNotice.setAttribute('aria-live', 'polite');
            cooldownNotice.setAttribute('aria-atomic', 'true');
            cooldownNotice.hidden = true;
            if (statusMessage.parentNode) {
                statusMessage.parentNode.insertBefore(cooldownNotice, statusMessage.nextSibling);
            } else {
                body.appendChild(cooldownNotice);
            }
            return cooldownNotice;
        }

        function renderCooldownNotice() {
            if (cooldownRemaining <= 0) {
                if (cooldownNotice) {
                    cooldownNotice.textContent = '';
                    cooldownNotice.hidden = true;
                }
                return;
            }
            const notice = ensureCooldownNotice();
            notice.hidden = false;
            notice.textContent = '已触发限流，' + cooldownRemaining + ' 秒后可再次提交。';
        }

        function stopCooldownTimer() {
            if (cooldownTimer) {
                window.clearInterval(cooldownTimer);
                cooldownTimer = 0;
            }
        }

        // 唯一调用点是 pagehide（页面卸载 / 进入 bfcache）。命名据实描述用途：
        // 它重置的是「卸载时的冷却残留」，不是通用的「清冷却」入口（clearResults 明确不许调用它）。
        function resetCooldownOnUnload() {
            stopCooldownTimer();
            if (cooldownRemaining > 0) {
                cooldownRemaining = 0;
                renderCooldownNotice();
            }
        }

        function startCooldown(seconds) {
            const parsedSeconds = Number.parseInt(seconds, 10);
            // 非法/缺失回退默认窗口，随后夹到 [1, 上限]：clamped 即「已夹紧」，名字与语义一致。
            const clampedSeconds = Math.max(
                1,
                Math.min(
                    Number.isFinite(parsedSeconds) && parsedSeconds > 0 ? parsedSeconds : RATE_LIMIT_WINDOW_SECONDS,
                    RATE_LIMIT_MAX_COOLDOWN_SECONDS
                )
            );
            stopCooldownTimer(); // 再次触发前先清旧定时器，避免叠加多个倒计时
            cooldownRemaining = clampedSeconds;
            renderCooldownNotice();
            updateButtons();
            cooldownTimer = window.setInterval(function () {
                cooldownRemaining -= 1;
                if (cooldownRemaining <= 0) {
                    cooldownRemaining = 0;
                    stopCooldownTimer();
                    renderCooldownNotice();
                    updateButtons();
                    return;
                }
                renderCooldownNotice();
            }, 1000);
        }

        /* ------------------------------------------------------- 业务流程 */

        function handleTranscriptionSuccess(data, operationType) {
            if (typeof data.transcription !== 'string' || !data.transcription.trim()) {
                throw createRequestError(operationType + '返回了空文本，请重试。', { code: 'empty' });
            }
            if (typeof data.raw_transcription === 'string' && data.raw_transcription.trim()) {
                currentRawTranscription = data.raw_transcription;
            }
            currentCalibratedText = data.transcription;
            lastFailed = false;
            resetDerivedResults();

            const overLimit = countCharacters(currentCalibratedText) > MAX_TEXT_CHARS;
            const baseMessage = data.calibration_message || (operationType + '完成。');
            updateStatus(
                overLimit
                    ? baseMessage + ' 文本超过 ' + MAX_TEXT_CHARS.toLocaleString('zh-CN') +
                        ' 字符，已禁用校准、摘要和笔记处理。'
                    : baseMessage,
                overLimit ? 'info' : data.is_calibrated ? 'success' : 'info'
            );
        }

        function handleRequestFailure(error, operationType) {
            if (error && error.code === 'abort') {
                lastFailed = false;
                updateStatus('已取消' + operationType + '，可以重新开始。', 'info');
                return;
            }
            lastFailed = true;
            console.error(operationType + '失败:', error);
            const message = error && error.message ? error.message : '未知错误';
            updateStatus(operationType + '失败：' + message, 'error');
            // 429：按 Retry-After（缺失/非法时用 rate_limit_window_seconds）进入冷却
            if (error && (error.status === 429 || Number.isFinite(error.retryAfter))) {
                startCooldown(error.retryAfter || RATE_LIMIT_WINDOW_SECONDS);
            }
        }

        function announceFile(file) {
            fileAnnounce.textContent = file
                ? '已选择音频文件 ' + file.name + '，大小 ' + formatFileSize(file.size) + '。'
                : '已清除所选音频文件。';
        }

        function handleSelectedFile(file) {
            lastFailed = false;
            clearResults();

            if (!file) {
                selectedFile = null;
                fileSummary.hidden = true;
                audioFileLabel.classList.remove('has-file');
                updateStatus('', null);
                announceFile(null);
                updateButtons();
                return;
            }

            if (file.size === 0) {
                selectedFile = null;
                audioFileInput.value = '';
                fileSummary.hidden = true;
                audioFileLabel.classList.remove('has-file');
                updateStatus('音频文件不能为空（0 字节），请重新选择。', 'error');
                announceFile(null);
                updateButtons();
                return;
            }

            if (file.size > MAX_UPLOAD_BYTES) {
                selectedFile = null;
                audioFileInput.value = '';
                fileSummary.hidden = true;
                audioFileLabel.classList.remove('has-file');
                updateStatus(
                    '音频文件过大：' + formatFileSize(file.size) + '，最大支持 ' + MAX_UPLOAD_MB + ' MB。',
                    'error'
                );
                announceFile(null);
                updateButtons();
                return;
            }

            selectedFile = file;
            fileNameDisplay.textContent = file.name;
            fileMetaDisplay.textContent = getFileType(file) + ' · ' + formatFileSize(file.size);
            fileSummary.hidden = false;
            audioFileLabel.classList.add('has-file');
            // 冷却期内选文件不再清除冷却（见 clearResults），所以文案不能再诱导用户点「开始转录」
            const coolingDown = isCoolingDown();
            updateStatus(
                coolingDown
                    ? '已选择 ' + file.name + '，但仍处于限流冷却中，请在 ' + cooldownRemaining + ' 秒后再提交。'
                    : '已选择 ' + file.name + '，点击「开始转录」上传。',
                coolingDown ? 'error' : 'info'
            );
            announceFile(file);
            updateButtons();
        }

        async function runTranscription() {
            if (busy) return;
            if (isCoolingDown()) {
                updateStatus('请求过于频繁，请在 ' + cooldownRemaining + ' 秒后重试。', 'error');
                return;
            }
            if (!selectedFile) {
                updateStatus('请先选择音频文件。', 'error');
                return;
            }
            if (!featureConfigured.s2t) {
                updateStatus('语音转录服务尚未配置，请先填写 S2T_API_KEY 后重启服务。', 'error');
                return;
            }

            const formData = new FormData();
            formData.append('audio_file', selectedFile);
            const previousLabel = getButtonLabel(submitBtn);
            const deadline = createDeadline(REQUEST_TIMEOUT_MS);
            activeDeadline = deadline;

            lastFailed = false;
            setButtonLabel(submitBtn, '转录中');
            setProgress(0);
            setProgressVisible(true);
            updateStatus('正在上传音频…', 'info');
            setBusy(true);

            try {
                const data = await requestUpload('/api/transcribe', formData, deadline);
                if (data.status !== 'success') {
                    throw createRequestError(
                        extractErrorMessage(data, '转录结果格式无效。'),
                        { code: 'payload' }
                    );
                }
                handleTranscriptionSuccess(data, '转录');
            } catch (error) {
                handleRequestFailure(error, '转录');
            } finally {
                activeDeadline = null;
                deadline.dispose();
                setButtonLabel(submitBtn, previousLabel);
                setBusy(false);
            }
        }

        async function runTextOperation(options) {
            if (busy) return;
            if (isCoolingDown()) {
                updateStatus('请求过于频繁，请在 ' + cooldownRemaining + ' 秒后重试。', 'error');
                return;
            }
            const text = options.getText();
            if (!text.trim()) {
                updateStatus(options.emptyMessage, 'info');
                return;
            }
            if (!options.configured()) {
                updateStatus(options.unconfiguredMessage, 'error');
                return;
            }

            const previousLabel = getButtonLabel(options.button);
            const deadline = createDeadline(REQUEST_TIMEOUT_MS);
            activeDeadline = deadline;

            lastFailed = false;
            setButtonLabel(options.button, '生成中');
            updateStatus(options.pendingMessage, 'info');
            setBusy(true);

            try {
                const data = await requestJson(options.url, options.payload(text), deadline);
                if (data.status !== undefined && data.status !== 'success') {
                    throw createRequestError(
                        extractErrorMessage(data, options.failureFallback),
                        { code: 'payload' }
                    );
                }
                options.onSuccess(data);
                lastFailed = false;
            } catch (error) {
                if (!(error && error.code === 'abort')) {
                    // 失败时退回原文视图，避免停留在过期结果上
                    renderView('source');
                }
                handleRequestFailure(error, options.operationName);
            } finally {
                activeDeadline = null;
                deadline.dispose();
                setButtonLabel(options.button, previousLabel);
                options.afterLabel && options.afterLabel();
                setBusy(false);
            }
        }

        /* --------------------------------------------------------- 复制 */

        function resetCopyFeedback() {
            if (copyResetTimer) {
                window.clearTimeout(copyResetTimer);
                copyResetTimer = 0;
            }
            copyBtn.classList.remove('copied-success', 'copied-error');
            setButtonLabel(copyBtn, '复制');
        }

        async function writeToClipboard(text) {
            if (navigator.clipboard && window.isSecureContext) {
                try {
                    await navigator.clipboard.writeText(text);
                    return;
                } catch (_error) {
                    // 安全上下文下也可能被拒绝，继续走 textarea 兜底
                }
            }
            const textarea = document.createElement('textarea');
            textarea.value = text;
            textarea.setAttribute('readonly', '');
            textarea.style.position = 'fixed';
            textarea.style.opacity = '0';
            document.body.appendChild(textarea);
            textarea.select();
            let copied = false;
            try {
                copied = document.execCommand('copy');
            } catch (_error) {
                copied = false;
            }
            document.body.removeChild(textarea);
            if (!copied) throw new Error('浏览器不支持复制操作');
        }

        /* --------------------------------------------------------- 事件 */

        audioFileInput.addEventListener('change', function (event) {
            handleSelectedFile(event.target.files && event.target.files[0]);
        });

        ['dragenter', 'dragover'].forEach(function (eventName) {
            audioFileLabel.addEventListener(eventName, function (event) {
                event.preventDefault();
                if (!busy) audioFileLabel.classList.add('is-dragging');
            });
        });

        ['dragleave', 'dragend', 'drop'].forEach(function (eventName) {
            audioFileLabel.addEventListener(eventName, function (event) {
                event.preventDefault();
                audioFileLabel.classList.remove('is-dragging');
            });
        });

        audioFileLabel.addEventListener('drop', function (event) {
            if (busy) return;
            const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
            if (!file) return;
            try {
                const transfer = new DataTransfer();
                transfer.items.add(file);
                audioFileInput.files = transfer.files;
            } catch (_error) {
                // 浏览器不支持构造 DataTransfer 时仍按拖入的文件走流程
                audioFileInput.value = '';
            }
            handleSelectedFile(file);
        });

        viewTabs.forEach(function (tab) {
            tab.addEventListener('click', function () {
                renderView(tab.dataset.view);
            });
        });

        if (tablist) tablist.addEventListener('keydown', function (event) {
            const keys = ['ArrowLeft', 'ArrowRight', 'Home', 'End'];
            if (keys.indexOf(event.key) === -1) return;
            const enabled = viewTabs.filter(function (tab) {
                return !tab.disabled;
            });
            if (!enabled.length) return;
            event.preventDefault();
            const currentIndex = enabled.indexOf(document.activeElement);
            let nextIndex = 0;
            if (event.key === 'Home') {
                nextIndex = 0;
            } else if (event.key === 'End') {
                nextIndex = enabled.length - 1;
            } else if (currentIndex === -1) {
                nextIndex = 0;
            } else if (event.key === 'ArrowLeft') {
                nextIndex = (currentIndex - 1 + enabled.length) % enabled.length;
            } else {
                nextIndex = (currentIndex + 1) % enabled.length;
            }
            const nextTab = enabled[nextIndex];
            nextTab.focus();
            renderView(nextTab.dataset.view);
        });

        transcriptionForm.addEventListener('submit', function (event) {
            event.preventDefault();
            runTranscription();
        });

        cancelBtn.addEventListener('click', function () {
            if (!activeDeadline) return;
            activeDeadline.abort('user');
        });

        recalibrateBtn.addEventListener('click', function () {
            runTextOperation({
                button: recalibrateBtn,
                operationName: '重新校准',
                url: '/api/recalibrate',
                emptyMessage: '没有可校准的原始转录。',
                unconfiguredMessage: '校准服务尚未配置，请补全 OPT_API_KEY 与模型后重启。',
                pendingMessage: '正在重新校准文本…',
                failureFallback: '重新校准失败。',
                configured: function () { return featureConfigured.calibration; },
                getText: function () { return currentRawTranscription; },
                payload: function (text) { return { raw_transcription: text }; },
                onSuccess: function (data) { handleTranscriptionSuccess(data, '重新校准'); }
            });
        });

        summarizeBtn.addEventListener('click', function () {
            runTextOperation({
                button: summarizeBtn,
                operationName: '摘要生成',
                url: '/api/summarize',
                emptyMessage: '没有可生成摘要的文本。',
                unconfiguredMessage: '摘要服务尚未配置，请补全 OPT_API_KEY 与模型后重启。',
                pendingMessage: '正在生成摘要…',
                failureFallback: '服务未返回有效摘要。',
                configured: function () { return featureConfigured.summary; },
                getText: function () { return currentCalibratedText; },
                payload: function (text) { return { text_to_summarize: text }; },
                onSuccess: function (data) {
                    if (typeof data.summary !== 'string' || !data.summary.trim()) {
                        throw createRequestError('服务未返回有效摘要。', { code: 'empty' });
                    }
                    summaryText = data.summary;
                    renderView('summary');
                    updateStatus('摘要已生成，共 ' + countCharacters(summaryText).toLocaleString('zh-CN') + ' 字符。', 'success');
                },
                afterLabel: function () {
                    setButtonLabel(summarizeBtn, summaryText ? '重新生成摘要' : '生成摘要');
                }
            });
        });

        generateNotesBtn.addEventListener('click', function () {
            runTextOperation({
                button: generateNotesBtn,
                operationName: '笔记生成',
                url: '/api/generatenote',
                emptyMessage: '没有可生成笔记的文本。',
                unconfiguredMessage: '笔记服务尚未配置，请补全 OPT_API_KEY 与模型后重启。',
                pendingMessage: '正在生成结构化笔记…',
                failureFallback: '服务未返回有效笔记。',
                configured: function () { return featureConfigured.notes; },
                getText: function () { return currentCalibratedText; },
                payload: function (text) { return { text_to_process: text }; },
                onSuccess: function (data) {
                    if (typeof data.notes !== 'string' || !data.notes.trim()) {
                        throw createRequestError('服务未返回有效笔记。', { code: 'empty' });
                    }
                    notesText = data.notes;
                    renderView('notes');
                    updateStatus('笔记已生成，共 ' + countCharacters(notesText).toLocaleString('zh-CN') + ' 字符。', 'success');
                },
                afterLabel: function () {
                    setButtonLabel(generateNotesBtn, notesText ? '重新生成笔记' : '生成笔记');
                }
            });
        });

        copyBtn.addEventListener('click', async function () {
            const textToCopy = getDisplayedText();
            if (!textToCopy.trim()) {
                updateStatus('当前视图没有可复制的内容。', 'info');
                return;
            }
            if (copyResetTimer) {
                window.clearTimeout(copyResetTimer);
                copyResetTimer = 0;
            }
            copyBtn.classList.remove('copied-success', 'copied-error');
            try {
                await writeToClipboard(textToCopy);
                setButtonLabel(copyBtn, '已复制');
                copyBtn.classList.add('copied-success');
                updateStatus('已复制' + viewLabels[activeView] + '文本到剪贴板。', 'success');
            } catch (error) {
                console.error('无法复制文本:', error);
                setButtonLabel(copyBtn, '复制失败');
                copyBtn.classList.add('copied-error');
                updateStatus('复制失败：浏览器拒绝了剪贴板访问，请手动选中文本复制。', 'error');
            }
            copyResetTimer = window.setTimeout(resetCopyFeedback, COPY_FEEDBACK_MS);
        });

        // 页面卸载 / 进入 bfcache 时清掉所有计时器与冷却状态，避免残留 interval 泄漏
        window.addEventListener('pagehide', function () {
            resetCooldownOnUnload();
            if (copyResetTimer) {
                window.clearTimeout(copyResetTimer);
                copyResetTimer = 0;
            }
        });

        /* --------------------------------------------------------- 初始化 */

        if (!featureConfigured.s2t) {
            submitBtn.title = '语音转录服务尚未配置';
        }
        if (!featureConfigured.calibration) {
            recalibrateBtn.title = '校准服务尚未配置';
        }
        if (!featureConfigured.summary) {
            summarizeBtn.title = '摘要服务尚未配置';
        }
        if (!featureConfigured.notes) {
            generateNotesBtn.title = '笔记服务尚未配置';
        }

        const missing = [];
        if (!featureConfigured.calibration) missing.push('文本校准');
        if (!featureConfigured.summary) missing.push('智能摘要');
        if (!featureConfigured.notes) missing.push('结构笔记');
        if (!featureConfigured.s2t) {
            capHint.textContent = '语音转录未配置：在 .env 中填写 S2T_API_KEY 后重启程序即可启用。';
            capHint.hidden = false;
        } else if (missing.length) {
            capHint.textContent = '未配置：' + missing.join('、') +
                '。在 .env 中补全 OPT_API_KEY 与对应模型后重启程序即可启用。';
            capHint.hidden = false;
        }

        clearResults();
        updateButtons();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot, { once: true });
    } else {
        boot();
    }
})();
