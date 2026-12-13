#!/usr/bin/env node
/**
 * 429 限流冷却状态机回归测试（无浏览器环境）
 * ---------------------------------------------------------------------------
 * 缺陷：clearResults() 无条件调用 resetCooldownOnUnload()，而 clearResults() 又被
 *       handleSelectedFile() 调用 —— 用户在冷却期内重选文件即可把
 *       cooldownRemaining 清零，submitBtn 重新可点，429 冷却被完全绕过。
 *
 * 为什么不用 jsdom/Playwright：本项目无前端构建与浏览器依赖，本机也不提供
 * 浏览器。这里用「源码抽取 + 最小 DOM stub」的方式，把 static/script.js 中
 * 真实的 clearResults / resetCooldownOnUnload / startCooldown / isCoolingDown /
 * updateButtons / renderCooldownNotice 函数体原样取出，放进 vm 沙箱执行。
 * 因此任何一行真实代码被改坏（而不是被测脚本自说自话），断言都会失败。
 *
 * 运行：node tests/js/cooldown_state.test.mjs
 * 对比历史版本（复现修复前失败）：
 *   P5_SCRIPT_PATH=/tmp/script.prefix.js node tests/js/cooldown_state.test.mjs
 */

import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const DEFAULT_SCRIPT_PATH = fileURLToPath(new URL('../../static/script.js', import.meta.url));
const SCRIPT_PATH = process.env.P5_SCRIPT_PATH || DEFAULT_SCRIPT_PATH;
const source = fs.readFileSync(SCRIPT_PATH, 'utf8');

/**
 * 从真实源码里切出 `function <name>(...) { ... }` 的完整原文。
 * 花括号计数需要跳过注释与字符串，否则 `'{'` 之类字面量会把深度算错。
 */
function extractFunctionSource(text, name) {
    const marker = 'function ' + name + '(';
    const start = text.indexOf(marker);
    assert.notEqual(start, -1, '未在 static/script.js 中找到函数 ' + name + '()，抽取失败');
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

const EXTRACTED = [
    'stopCooldownTimer',
    'resetCooldownOnUnload',
    'ensureCooldownNotice',
    'renderCooldownNotice',
    'startCooldown',
    'isCoolingDown',
    'updateButtons',
    'clearResults',
];
const extractedSource = EXTRACTED.map((name) => extractFunctionSource(source, name)).join('\n\n');

/* ------------------------------------------------------------ DOM stub ---- */

const intervals = new Map();
let intervalSeq = 0;

const statusParent = { inserted: [], insertBefore(node) { node.parentNode = statusParent; statusParent.inserted.push(node); } };
const nextSiblingStub = { id: 'statusMessageNextSibling' };
const statusMessage = { hidden: true, parentNode: statusParent, nextSibling: nextSiblingStub };
const body = { appendChild(node) { node.parentNode = body; } };

function makeElement(tag) {
    const node = {
        tagName: String(tag).toUpperCase(),
        className: '',
        hidden: true,
        textContent: '',
        attrs: {},
        parentNode: null,
        setAttribute(key, value) { node.attrs[key] = String(value); },
    };
    return node;
}

const documentStub = {
    body,
    createElement(tag) { return makeElement(tag); },
};

const windowStub = {
    setInterval(fn) { intervalSeq += 1; intervals.set(intervalSeq, fn); return intervalSeq; },
    clearInterval(id) { intervals.delete(id); },
    setTimeout,
    clearTimeout,
};

/** 触发一次所有存活 interval 的回调，模拟 1 秒过去 */
function tick(seconds = 1) {
    for (let i = 0; i < seconds; i += 1) {
        const fns = Array.from(intervals.values());
        fns.forEach((fn) => fn());
    }
}

/* --------------------------------------------------- 执行真实函数体 ---- */

const sandboxCode = `
'use strict';
/* --- 与 static/script.js 中同名的状态变量 / 依赖，值取测试可控的等价物 --- */
let cooldownRemaining = 0;
let cooldownTimer = 0;
let cooldownNotice = null;
const RATE_LIMIT_MAX_COOLDOWN_SECONDS = 900;
const RATE_LIMIT_WINDOW_SECONDS = 60;
const MAX_TEXT_CHARS = 250000;
let busy = false;
let selectedFile = { name: 'demo.wav', size: 1024 * 1024 };
const featureConfigured = { s2t: true, calibration: true, summary: true, notes: true };
let currentRawTranscription = '';
let currentCalibratedText = '';
let summaryText = '';
let notesText = '';
let activeView = 'source';

function countCharacters(text) { return text.length; }
function getDisplayedText() { return currentCalibratedText; }
function updateWorkspaceStatus() {}
function resetCopyFeedback() {}
/* 真实 renderView() 末尾就是 updateButtons()，这里保留这条调用链 */
function renderView() { updateButtons(); }

const submitBtn = { disabled: false };
const recalibrateBtn = { disabled: false };
const summarizeBtn = { disabled: false };
const generateNotesBtn = { disabled: false };
const copyBtn = { disabled: false };
const sourceTab = { disabled: false };
const summaryTab = { disabled: false };
const notesTab = { disabled: false };

/* --- 以上为 stub；以下为 static/script.js 抽取出的真实函数体 --- */
${extractedSource}

globalThis.__p = {
    startCooldown,
    resetCooldownOnUnload,
    clearResults,
    updateButtons,
    isCoolingDown,
    remaining() { return cooldownRemaining; },
    timerActive() { return cooldownTimer !== 0; },
    noticeText() { return cooldownNotice ? cooldownNotice.textContent : null; },
    noticeHidden() { return cooldownNotice ? cooldownNotice.hidden : null; },
    submitDisabled() { return submitBtn.disabled; },
    seedText(text) { currentRawTranscription = text; currentCalibratedText = text; },
    text() { return currentCalibratedText; }
};
`;

const context = vm.createContext({
    window: windowStub,
    document: documentStub,
    statusMessage,
    body,
    console,
});
vm.runInContext(sandboxCode, context, { filename: 'static/script.js#extracted' });

const p = context.__p;
assert.ok(p, '沙箱未暴露探针 __p');

/* ------------------------------------------------------------ 断言 ---- */

const results = [];
function check(label, fn) {
    fn();
    results.push('  PASS  ' + label);
}

// 场景 1：429 进入冷却 → 用户重选文件（handleSelectedFile → clearResults）
p.startCooldown(45);
check('429 后进入 45 秒冷却，提交按钮被禁用', () => {
    assert.equal(p.isCoolingDown(), true, 'startCooldown(45) 后应处于冷却中');
    assert.equal(p.remaining(), 45, '剩余秒数应为 45，实际 ' + p.remaining());
    assert.equal(p.submitDisabled(), true, '冷却期内 submitBtn 必须 disabled');
    assert.equal(p.noticeHidden(), false, '冷却提示条应可见');
    assert.match(String(p.noticeText()), /45 秒后/, '冷却提示应含剩余秒数，实际：' + p.noticeText());
});

p.clearResults();   // 等价于用户重新选择文件
p.updateButtons();  // 真实 renderView() 内部也会调用一次
check('重选文件（clearResults）不得清零冷却', () => {
    assert.equal(
        p.remaining(),
        45,
        'clearResults() 把 cooldownRemaining 清成了 ' + p.remaining() +
        '，用户重选文件即可绕过 429 冷却'
    );
    assert.equal(p.isCoolingDown(), true, 'clearResults 后仍应处于冷却中');
    assert.equal(p.submitDisabled(), true, 'clearResults 后 submitBtn 必须仍为 disabled');
    assert.equal(p.timerActive(), true, 'clearResults 不得 stopCooldownTimer()');
    assert.match(String(p.noticeText()), /45 秒后/, '冷却提示条不得被清空');
});

// 场景 2：冷却由倒计时自然结束（唯一合法的清零路径之一）
check('倒计时自然结束才解除冷却并恢复按钮', () => {
    tick(45);
    assert.equal(p.remaining(), 0, '倒计时结束后应归零，实际 ' + p.remaining());
    assert.equal(p.isCoolingDown(), false, '倒计时结束后应解除冷却');
    assert.equal(p.timerActive(), false, '倒计时结束后 interval 必须被清理');
    assert.equal(intervals.size, 0, '不得残留 interval，实际 ' + intervals.size);
    assert.equal(p.submitDisabled(), false, '解除冷却后 submitBtn 应恢复可用');
    assert.equal(p.noticeHidden(), true, '解除冷却后提示条应隐藏');
});

// 场景 3：服务端新的 Retry-After 覆盖旧冷却（另一条合法路径），且不叠加定时器
check('服务端 Retry-After 可覆盖冷却且不叠加 interval', () => {
    p.startCooldown(300);
    p.startCooldown(10);
    assert.equal(p.remaining(), 10, 'Retry-After=10 应覆盖 300，实际 ' + p.remaining());
    assert.equal(intervals.size, 1, '重复 startCooldown 只允许 1 个 interval，实际 ' + intervals.size);
    tick(10);
    assert.equal(p.isCoolingDown(), false, '10 秒后应解除冷却');
    assert.equal(intervals.size, 0, 'interval 必须被清理');
});

// 场景 4：clearResults 仍然要清结果文本（不要为了修冷却把清空功能改坏）
check('clearResults 仍然清空结果文本', () => {
    p.seedText('一段转写结果');
    assert.equal(p.text(), '一段转写结果');
    p.clearResults();
    assert.equal(p.text(), '', 'clearResults 必须继续清空 currentCalibratedText');
});

console.log('429 冷却状态机回归（执行 static/script.js 真实函数体）');
console.log(results.join('\n'));
console.log('\n全部断言通过：' + results.length + '/' + results.length);
