// countCharacters 基准：Array.from(text).length vs 现行索引循环（static/script.js:197-209）
// 场景 A：同一 250,000 码元字符串重复计数（tab 切换 / updateButtons 热路径）
// 场景 B：每轮重建字符串（每次拿到新响应文本的最坏情况）
// 各 300 次取中位数；输入含 emoji 代理对，码点数 214,286。
import { performance } from 'node:perf_hooks';

const EMOJI = '\u{1F600}'; // U+1F600 = 2 个码元
const EMOJI_COUNT = 35714; // 35714 * 2 = 71428 码元
const BMP_COUNT = 250000 - EMOJI_COUNT * 2; // 178572 码元
const BMP = '中a'.repeat(Math.ceil(BMP_COUNT / 2)).slice(0, BMP_COUNT);
const text = BMP + EMOJI.repeat(EMOJI_COUNT);

const ITER = 300;

// 与 static/script.js:197-209 逐字符一致（复制，不改源文件）
function countCharacters(t) {
    if (!t) return 0;
    let count = 0;
    for (let i = 0; i < t.length; i += 1) {
        const code = t.charCodeAt(i);
        if (code >= 0xd800 && code <= 0xdbff && i + 1 < t.length) {
            const next = t.charCodeAt(i + 1);
            if (next >= 0xdc00 && next <= 0xdfff) i += 1;
        }
        count += 1;
    }
    return count;
}

const legacyCount = (t) => Array.from(t).length;

function stats(samples) {
    const s = [...samples].sort((a, b) => a - b);
    const median = s[Math.floor(s.length / 2)];
    const mean = s.reduce((a, b) => a + b, 0) / s.length;
    const p95 = s[Math.min(s.length - 1, Math.floor(s.length * 0.95))];
    return { median, mean, p95, min: s[0], max: s[s.length - 1] };
}

function bench(makeInput, fn, label) {
    let sink = 0;
    for (let i = 0; i < 50; i += 1) sink += fn(makeInput()); // 预热，排除 JIT 首次编译
    const samples = [];
    for (let i = 0; i < ITER; i += 1) {
        const input = makeInput();
        const t0 = performance.now();
        sink += fn(input);
        const t1 = performance.now();
        samples.push(t1 - t0);
    }
    if (sink === 0) throw new Error('unreachable');
    const st = stats(samples);
    console.log(
        `${label.padEnd(24)} 中位数 ${st.median.toFixed(4)} ms  均值 ${st.mean.toFixed(4)}  ` +
        `p95 ${st.p95.toFixed(4)}  [${st.min.toFixed(4)}, ${st.max.toFixed(4)}]`
    );
    return st;
}

const sameInput = () => text;
const rebuildInput = () => BMP + EMOJI.repeat(EMOJI_COUNT); // 新引用 + 新内存

console.log(`node ${process.version} | 输入 ${text.length} 码元 / ${legacyCount(text)} 码点（含 emoji 代理对）| 各 ${ITER} 次`);
const eqA = legacyCount(text);
const eqB = countCharacters(text);
console.log(`等价性校验: Array.from=${eqA}  countCharacters=${eqB}  -> ${eqA === eqB ? '一致' : '不一致'}`);

console.log('--- 场景 A：同一字符串重复计数（稳态热路径）---');
const legacyA = bench(sameInput, legacyCount, 'Array.from(t).length');
const currentA = bench(sameInput, countCharacters, '索引循环(现行实现)');
console.log(`A 中位数提速 ${(legacyA.median / currentA.median).toFixed(2)}x；单次节省 ${(legacyA.median - currentA.median).toFixed(4)} ms`);

console.log('--- 场景 B：每轮重建字符串（最坏情况）---');
const legacyB = bench(rebuildInput, legacyCount, 'Array.from(t).length');
const currentB = bench(rebuildInput, countCharacters, '索引循环(现行实现)');
console.log(`B 中位数提速 ${(legacyB.median / currentB.median).toFixed(2)}x`);

// 场景 C：一次视图操作 = updateButtons×2 + renderView×1 = 3 次计数
function viewOps(fn) {
    const t0 = performance.now();
    fn(text); fn(text); fn(text);
    return performance.now() - t0;
}
for (let i = 0; i < 50; i += 1) { viewOps(legacyCount); viewOps(countCharacters); }
const va = [], vb = [];
for (let i = 0; i < ITER; i += 1) { va.push(viewOps(legacyCount)); vb.push(viewOps(countCharacters)); }
const sa = stats(va), sb = stats(vb);
console.log(
    `3 次视图操作 (updateButtons×2 + renderView×1): 改造前 ${sa.median.toFixed(4)} ms -> 改造后 ${sb.median.toFixed(4)} ms` +
    `  (提速 ${(sa.median / sb.median).toFixed(2)}x)`
);

console.log(`边界: 'a😀中'=${countCharacters('a\u{1F600}中')} (期望 3)  ''=${countCharacters('')} (期望 0)  null=${countCharacters(null)} (期望 0)`);
