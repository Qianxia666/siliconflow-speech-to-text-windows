"""前端契约测试（node）接入 pytest 的守卫用例。

背景：``tests/js/script_contract.test.mjs`` 把 static/script.js 的三组行为
（withRetryHint 的「请在 N 秒后重试」去重、countCharacters 的码点计数、
Retry-After / 冷却上限回落）固化成了可执行断言，但它此前**只靠人肉执行**
``node tests/js/script_contract.test.mjs``，CI 里的 ``pytest`` 看不到它，
前端契约回归等于没有门禁。

本用例把它挂进 pytest：pytest 通过 ⇒ node 契约 16 条断言全部通过。
不改动 ``script_contract.test.mjs`` 本体，只负责执行与失败信息透传。

跳过策略：仅当环境里没有 node 可执行文件时跳过（不是 ``skipif`` 掩盖失败）——
node 存在但断言失败时，本用例必须 FAILED。
"""

import shutil
import subprocess
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
JS_CONTRACT_TEST = Path("tests") / "js" / "script_contract.test.mjs"
# 前端契约含 300 例随机对拍，正常 < 1s；给足余量但绝不无限挂住 CI。
NODE_TIMEOUT_SECONDS = 120


def test_js_script_contract_passes_under_node():
    """执行 node 前端契约测试，返回码非 0 即视为后端静态资源契约被破坏。"""
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node 不可用")

    assert (PROJECT_ROOT / JS_CONTRACT_TEST).is_file(), (
        f"缺少前端契约测试文件：{PROJECT_ROOT / JS_CONTRACT_TEST}"
    )

    completed = subprocess.run(
        [node, str(JS_CONTRACT_TEST)],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        # node 输出含中文；不锁定编码时 LANG=C 的 CI runner 会按 ASCII 解码而报错，
        # 把「断言通过」误判成用例 error。
        encoding="utf-8",
        errors="replace",
        timeout=NODE_TIMEOUT_SECONDS,
        check=False,
    )

    assert completed.returncode == 0, (
        f"node {JS_CONTRACT_TEST} 退出码 {completed.returncode}\n"
        f"--- stdout ---\n{completed.stdout}\n"
        f"--- stderr ---\n{completed.stderr}"
    )
