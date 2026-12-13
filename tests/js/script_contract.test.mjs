#!/usr/bin/env node
/**
 * 前端 P5 三项契约的可执行回归（无浏览器环境）
 * ---------------------------------------------------------------------------
 * 背景：以下三组行为此前只写在 static/script.js 的 `// 自测：...` 注释里
 *      （:195、:369-373、:287 的性能结论同理），只能靠一次性人肉跑 node 证明，
 *      下次改代码没有任何自动拦截。本文件把它们固化成断言。
 *
 * 覆盖：
 *   ① withRetryHint()：后端正文本已含「请在 N 秒后重试」→ 原样透出、不重复；
 *      不含 → 只拼一次「（请在 N 秒后重试）」；空/非串 → 返回裸提示，不产生孤立括号。
 *   ② countCharacters()：按 Unicode 码点计数（'a😀中'=3、''=0、null=0、孤立代理各计 1），
 *      且与 Array.from(text).length 严格等价（含确定性随机样本对拍）。
 *   ③ readRetryAfterSeconds() / 冷却上限：缺失、空、空白、非数字、0、负数、getter 抛异常
 *      → 回落 RATE_LIMIT_WINDOW_SECONDS；超过 RATE_LIMIT_MAX_COOLDOWN_SECONDS → 截断。
 *
 * 做法：从 static/script.js 原文里切出真实函数体，放进 node:vm 沙箱执行；
 *      常量（RATE_LIMIT_WINDOW_SECONDS 的 fallback、RATE_LIMIT_MAX_COOLDOWN_SECONDS、
 *      RETRY_HINT_PATTERN）也从源码解析，避免测试自说自话。**不修改 script.js**。
 *
 * 运行：node tests/js/script_contract.test.mjs
 * 对拍/复现失败：P5_SCRIPT_PATH=/tmp/script.mutant.js node tests/js/script_contract.test.mjs
 */

import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const DEFAULT_SCRIPT_PATH = fileURLToPath(new URL('../../static/script.js', import.meta.url));
const SCRIPT_PATH = process.env.P5_SCRIPT_PATH || DEFAULT_SCRIPT_PATH;
const source = fs.readFileSync(SCRIPT_PATH, 'utf8');

/* ------------------------------------------- 源码抽取（函数体 / 常量） ---- */

/**
 * 从源码里切出 `function <name>(...) { ... }` 的完整原文。
 * 花括号计数必须跳过注释与字符串，否则 `'{'` 之类字面量会把深度算错。
 */
function extractFunctionSource(text, name) {
    const marker = 'function ' + name + '(';
    let start = text.indexOf(marker);
    assert.notEqual(start, -1, '未在 ' + SCRIPT_PATH + ' 中找到函数 ' + name + '()，抽取失败');
    // `async function foo()` 里 'function foo(' 前还有 6 个字符的 'async '，
    // 不带上修饰符会在沙箱里报 "await is only valid in async functions"。
    const ASYNC_PREFIX = 'async ';
    if (start >= ASYNC_PREFIX.length && text.slice(start - ASYNC_PREFIX.length, start) === ASYNC_PREFIX) {
        start -= ASYNC_PREFIX.length;
    }
    const open = text.indexOf('{', start);
    assert.notEqual(open, -1, '函数 ' + name + '() 缺少函数体');

    let depth = 0;
    let state = 'code';
    for (let i = open; i < text.length; i += 1) {
        const ch = text[i];
        const next = text[i + 1];
        if (state === 'code') {
            if (ch === '/' && next === '/') { state = 'line'; i += 1; continue; }
            if (ch === '/' && next === '*') { state = 'block'; i += 1; continue; }
            if (ch === "'" || ch === '"' || ch === '`') { state = ch; continue; }
            if (ch === '{') depth += 1;
            else if (ch === '}') {
                depth -= 1;
                if (depth === 0) return text.slice(start, i + 1);
            }
            continue;
        }
        if (state === 'line') { if (ch === '\n') state = 'code'; continue; }
        if (state === 'block') { if (ch === '*' && next === '/') { state = 'code'; i += 1; } continue; }
        if (ch === '\\') { i += 1; continue; }
        if (ch === state) state = 'code';
    }
    throw new Error('函数 ' + name + '() 的花括号没有正确闭合');
}

function extractMatch(pattern, label) {
    const match = source.match(pattern);
    assert.ok(match, '未在 ' + SCRIPT_PATH + ' 中解析到 ' + label + '，源码结构可能已变更');
    return match[1];
}

const MAX_COOLDOWN_SECONDS = Number(extractMatch(
    /const\s+RATE_LIMIT_MAX_COOLDOWN_SECONDS\s*=\s*(\d+)\s*;/,
    'RATE_LIMIT_MAX_COOLDOWN_SECONDS'
));

const FALLBACK_BLOCK = extractMatch(
    /const\s+APP_CONFIG_FALLBACK\s*=\s*Object\.freeze\(\{([\s\S]*?)\}\);/,
    'APP_CONFIG_FALLBACK 对象'
);
const WINDOW_SECONDS_MATCH = /rate_limit_window_seconds:\s*(\d+)/.exec(FALLBACK_BLOCK);
assert.ok(WINDOW_SECONDS_MATCH, 'APP_CONFIG_FALLBACK 缺少 rate_limit_window_seconds 默认值');
const WINDOW_SECONDS = Number(WINDOW_SECONDS_MATCH[1]);

const RETRY_HINT_PATTERN_LITERAL = extractMatch(
    /const\s+RETRY_HINT_PATTERN\s*=\s*(\/.*?\/)\s*;/,
    'RETRY_HINT_PATTERN 字面量'
);

const HTTP_ERROR_HINTS_LITERAL = extractMatch(
    /const\s+HTTP_ERROR_HINTS\s*=\s*(\{[\s\S]*?\n\s*\});/,
    'HTTP_ERROR_HINTS 对象'
);

assert.ok(Number.isSafeInteger(MAX_COOLDOWN_SECONDS) && MAX_COOLDOWN_SECONDS > 0,
    'RATE_LIMIT_MAX_COOLDOWN_SECONDS 必须是正整数，实际：' + MAX_COOLDOWN_SECONDS);
assert.ok(Number.isSafeInteger(WINDOW_SECONDS) && WINDOW_SECONDS > 0,
    'rate_limit_window_seconds 默认值必须是正整数，实际：' + WINDOW_SECONDS);

const EXTRACTED = [
    'readHeader',
    'readRetryAfterSeconds',
    'withRetryHint',
    'countCharacters',
    'startCooldown',
    // ④ 请求层：429 非 JSON 正文的降级路径（F-P3-2）
    'createRequestError',
    'hasChinese',
    'parseJsonBody',
    'parseJsonBodyForStatus',
    'extractErrorMessage',
    'httpError',
    'networkError',
    'abortError',
    'requestJson',
];
const extractedSource = EXTRACTED.map((name) => extractFunctionSource(source, name)).join('\n\n');

/* ---------------------------------------------------------- vm 沙箱 ---- */

const intervals = new Map();
let intervalSeq = 0;

const windowStub = {
    setInterval(fn) { intervalSeq += 1; intervals.set(intervalSeq, fn); return intervalSeq; },
    clearInterval(id) { intervals.delete(id); },
    setTimeout,
    clearTimeout,
};

const sandboxCode = `
'use strict';
/* --- 从 static/script.js 解析出的真实常量 --- */
const RATE_LIMIT_WINDOW_SECONDS = ${WINDOW_SECONDS};
const RATE_LIMIT_MAX_COOLDOWN_SECONDS = ${MAX_COOLDOWN_SECONDS};
const RETRY_HINT_PATTERN = ${RETRY_HINT_PATTERN_LITERAL};
/* HTTP_ERROR_HINTS[413] 引用 MAX_UPLOAD_MB；本契约不测 413 文案，给个占位值即可 */
const MAX_UPLOAD_MB = 100;
const HTTP_ERROR_HINTS = ${HTTP_ERROR_HINTS_LITERAL};

/* --- startCooldown() 的依赖中被测范围之外的三个，用最小等价实现替换 --- */
let cooldownRemaining = 0;
let cooldownTimer = 0;
function stopCooldownTimer() {
    if (cooldownTimer) { window.clearInterval(cooldownTimer); cooldownTimer = 0; }
}
function renderCooldownNotice() {}
function updateButtons() {}

/* --- 以下为 static/script.js 抽取出的真实函数体 --- */
${extractedSource}

globalThis.__contract = {
    countCharacters,
    withRetryHint,
    readRetryAfterSeconds,
    startCooldown,
    httpError,
    parseJsonBodyForStatus,
    requestJson,
    remaining() { return cooldownRemaining; },
    timerActive() { return cooldownTimer !== 0; },
    constants: {
        windowSeconds: RATE_LIMIT_WINDOW_SECONDS,
        maxCooldownSeconds: RATE_LIMIT_MAX_COOLDOWN_SECONDS
    }
};
`;

const context = vm.createContext({ window: windowStub, console });
vm.runInContext(sandboxCode, context, { filename: SCRIPT_PATH + '#extracted' });

const contract = context.__contract;
assert.ok(contract, '沙箱未暴露探针 __contract');

const { countCharacters, withRetryHint, readRetryAfterSeconds, startCooldown, requestJson } = contract;

/* ------------------------------------------------------------- 断言 ---- */

const results = [];
function check(label, fn) {
    fn();
    results.push('  PASS  ' + label);
}

/* ① withRetryHint：429 文案去重 -------------------------------------- */

check('后端文案已含「请在 N 秒后重试」→ 原样透出，不追加括号', () => {
    const backend = '请求过于频繁，请在 30 秒后重试。';
    assert.equal(withRetryHint(backend, 60), backend);
    assert.equal((withRetryHint(backend, 60).match(/秒后重试/g) || []).length, 1);
});

check('后端文案含提示但秒数与 Retry-After 不同 → 仍只出现一次（保留后端秒数）', () => {
    const backend = '请求过于频繁，请在 30 秒后重试。';
    const out = withRetryHint(backend, 120);
    assert.equal(out, backend);
    assert.equal(out.includes('120'), false, '不得把 Retry-After 的 120 秒拼进已带秒数的文案');
});

check('提示允许「请在60秒后重试」这类无空格写法（RETRY_HINT_PATTERN \\s*）', () => {
    const backend = '请在60秒后重试';
    assert.equal(withRetryHint(backend, 45), backend);
});

check('后端文案不含提示 → 只拼一次全角括号兜底', () => {
    const backend = '请求过于频繁（已触发限流），请稍等片刻再试';
    const out = withRetryHint(backend, 45);
    assert.equal(out, backend + '（请在 45 秒后重试）');
    assert.equal((out.match(/秒后重试/g) || []).length, 1);
    assert.equal((out.match(/（请在/g) || []).length, 1, '兜底括号只允许出现一次：' + out);
});

check('空串正文 → 返回裸提示，不产生孤立括号', () => {
    assert.equal(withRetryHint('', 45), '请在 45 秒后重试');
    assert.equal(withRetryHint('', 45).includes('（）'), false);
    assert.equal(withRetryHint('', 45).startsWith('（'), false);
});

check('非字符串正文（null / undefined / 数字）按空串处理', () => {
    assert.equal(withRetryHint(null, 7), '请在 7 秒后重试');
    assert.equal(withRetryHint(undefined, 7), '请在 7 秒后重试');
    assert.equal(withRetryHint(0, 7), '请在 7 秒后重试');
});

/* ② countCharacters：Unicode 码点计数 -------------------------------- */

check("countCharacters('a😀中') === 3（代理对合并为 1 个码点）", () => {
    assert.equal(countCharacters('a😀中'), 3);
});

check("countCharacters('') === 0，countCharacters(null) === 0", () => {
    assert.equal(countCharacters(''), 0);
    assert.equal(countCharacters(null), 0);
    assert.equal(countCharacters(undefined), 0);
});

check('孤立代理各计 1（高代理 / 低代理 / 连续两个高代理）', () => {
    assert.equal(countCharacters('\uD83D'), 1, '孤立高代理');
    assert.equal(countCharacters('\uDE00'), 1, '孤立低代理');
    assert.equal(countCharacters('\uD83D\uD83D'), 2, '两个未配对高代理');
    assert.equal(countCharacters('\uDE00\uD83D'), 2, '低代理在前、高代理在后，不得合并');
});

check('与 Array.from(text).length 严格等价（确定性随机样本对拍 300 例）', () => {
    // 线性同余生成器：固定种子，保证失败可复现；码元范围覆盖含代理区的整段 BMP。
    let seed = 0x5eed1234;
    const nextCodeUnit = () => {
        seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
        return seed % 0x10000;
    };
    for (let sample = 0; sample < 300; sample += 1) {
        const length = nextCodeUnit() % 13;
        let text = '';
        for (let i = 0; i < length; i += 1) text += String.fromCharCode(nextCodeUnit());
        assert.equal(
            countCharacters(text),
            Array.from(text).length,
            '样本 #' + sample + ' 码点计数与 Array.from 不一致：' + JSON.stringify(text)
        );
    }
});

/* ③ readRetryAfterSeconds / 冷却上限 -------------------------------- */

const windowSeconds = contract.constants.windowSeconds;
const maxCooldownSeconds = contract.constants.maxCooldownSeconds;

function headersReturning(value) {
    return { get(name) { return name === 'Retry-After' ? value : null; } };
}

check('合法 Retry-After → 原值返回（fetch Headers 形态）', () => {
    assert.equal(readRetryAfterSeconds(headersReturning('45')), 45);
    assert.equal(readRetryAfterSeconds(headersReturning(' 45 ')), 45);
});

check('合法 Retry-After → 原值返回（XMLHttpRequest 形态）', () => {
    const xhrHeaders = { getResponseHeader(name) { return name === 'Retry-After' ? '30' : null; } };
    assert.equal(readRetryAfterSeconds(xhrHeaders), 30);
});

check('缺失 / 空 / 空白 / 非数字 / 0 / 负数 / 无 headers → 回落 RATE_LIMIT_WINDOW_SECONDS', () => {
    const cases = [
        ['header 缺失', headersReturning(null)],
        ['空串', headersReturning('')],
        ['纯空白', headersReturning('   ')],
        ['非数字', headersReturning('soon')],
        ['0', headersReturning('0')],
        ['负数', headersReturning('-5')],
        ['headers 为 null', null],
        ['headers 为 undefined', undefined],
    ];
    cases.forEach(([label, headers]) => {
        assert.equal(
            readRetryAfterSeconds(headers),
            windowSeconds,
            label + ' 应回落 ' + windowSeconds + '，实际 ' + readRetryAfterSeconds(headers)
        );
    });
});

check('header getter 抛异常 → 回落 RATE_LIMIT_WINDOW_SECONDS（readHeader 已 try/catch）', () => {
    const throwing = { get() { throw new Error('boom'); } };
    assert.equal(readRetryAfterSeconds(throwing), windowSeconds);
});

check('超出上限的 Retry-After 被 RATE_LIMIT_MAX_COOLDOWN_SECONDS 截断', () => {
    assert.equal(readRetryAfterSeconds(headersReturning(String(maxCooldownSeconds))), maxCooldownSeconds);
    assert.equal(readRetryAfterSeconds(headersReturning(String(maxCooldownSeconds + 1))), maxCooldownSeconds);
    assert.equal(readRetryAfterSeconds(headersReturning('999999')), maxCooldownSeconds);
});

check('startCooldown() 同样对上限截断，并对非法输入回落窗口秒数', () => {
    startCooldown(999999);
    assert.equal(contract.remaining(), maxCooldownSeconds, 'startCooldown 不得接受超过上限的冷却');
    assert.equal(contract.timerActive(), true, 'startCooldown 应启动倒计时');
    assert.equal(intervals.size, 1, '重复 startCooldown 只允许 1 个 interval，实际 ' + intervals.size);

    startCooldown(45);
    assert.equal(contract.remaining(), 45);

    startCooldown('not-a-number');
    assert.equal(contract.remaining(), windowSeconds, '非法秒数应回落 ' + windowSeconds);

    startCooldown(0);
    assert.equal(contract.remaining(), windowSeconds, '0 秒应回落 ' + windowSeconds);
});

/* ④ 非 JSON 错误响应不得吞掉状态码与 Retry-After（F-P3-2） -------- */

// 与 ③ 同一沙箱、同一 check 口径；requestJson 需要 fetch，用最小 stub 注入全局。
function fetchResponse(status, body, retryAfter) {
    return async () => ({
        ok: status >= 200 && status <= 299,
        status,
        headers: { get(name) { return name === 'Retry-After' ? retryAfter : null; } },
        text: async () => body
    });
}

// requestJson 的 deadline 入参只用到 signal.aborted；本用例不触发取消。
const DEADLINE_STUB = { signal: { aborted: false }, reason() { return null; } };

async function checkAsync(label, fn) {
    await fn();
    results.push('  PASS  ' + label);
}

await checkAsync('429 + 非 JSON 正文（HTML）→ 仍映射 code:http 且带 Retry-After，不得退化为 code:parse', async () => {
    const htmlBody = '<!doctype html><html><body><h1>429 Too Many Requests</h1></body></html>';

    context.fetch = fetchResponse(429, htmlBody, '30');
    let rateLimited = null;
    try {
        await requestJson('/api/transcribe', { file: 'x' }, DEADLINE_STUB);
    } catch (error) {
        rateLimited = error;
    }
    assert.ok(rateLimited, '429 响应不应 resolve');
    assert.notEqual(rateLimited.code, 'parse', '非 JSON 正文不得盖掉状态码（实际 message：' + rateLimited.message + '）');
    assert.equal(rateLimited.code, 'http', '429 必须走 httpError 映射，实际 code=' + rateLimited.code);
    assert.equal(rateLimited.status, 429);
    assert.equal(rateLimited.retryAfter, 30, 'Retry-After: 30 必须被读出并挂到 error.retryAfter（冷却据此启动）');
    assert.equal(/请在 30 秒后重试/.test(rateLimited.message), true,
        '文案应带后端冷却秒数，实际：' + rateLimited.message);

    // 反向守卫：成功响应必须是可用 JSON，解析失败仍按 code:parse 报错，不被上面的降级吃成空响应
    context.fetch = fetchResponse(200, htmlBody, null);
    let badSuccess = null;
    try {
        await requestJson('/api/transcribe', {}, DEADLINE_STUB);
    } catch (error) {
        badSuccess = error;
    }
    assert.ok(badSuccess, '200 + 非 JSON 正文不应 resolve');
    assert.equal(badSuccess.code, 'parse', '2xx 解析失败必须保留 code:parse，实际 code=' + badSuccess.code);
    assert.equal(badSuccess.status, 200);
});

/* ------------------------------------------------------------ 汇总 ---- */

console.log('前端契约回归（执行 ' + SCRIPT_PATH + ' 真实函数体）');
console.log('常量：窗口 ' + windowSeconds + 's / 冷却上限 ' + maxCooldownSeconds + 's');
console.log(results.join('\n'));
console.log('\n全部断言通过：' + results.length + '/' + results.length);
