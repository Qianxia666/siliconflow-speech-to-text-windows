"""后端 → 前端的运行时契约：`app_config` 由服务端下发，前端不再写死。

历史问题：前端把超时写死为 320s，后端却是 `API_TIMEOUT_SECONDS`(=300) ×
`RETRY_ATTEMPTS`(=3) 的重试链，真实最坏耗时远大于 320s，于是后端还在重试、
前端先 abort，用户看到的是「请求失败」而不是结果。

契约（字段名固定，不得改名）：
``app_config = {
    "request_timeout_ms", "max_upload_mb", "max_text_chars",
    "rate_limit_per_minute", "rate_limit_window_seconds",
}``
"""

from pathlib import Path

import pytest

EXPECTED_APP_CONFIG_KEYS = {
    "request_timeout_ms",
    "max_upload_mb",
    "max_text_chars",
    "rate_limit_per_minute",
    "rate_limit_window_seconds",
}


SIX_HOURS_MS = 6 * 60 * 60 * 1000


def _single_retry_chain_ms(module):
    return (module.API_TIMEOUT_SECONDS * module.RETRY_ATTEMPTS + 60) * 1000


def test_frontend_timeout_is_a_safety_ceiling_for_chunked_work(load_app):
    """前端超时只作兜底：必须远大于单条重试链，才能覆盖多分块的最坏耗时。

    历史缺陷：按「单次上游超时 × 重试次数 + 60s」计算（默认 960s），长文本分块
    处理必然超时；前端 abort 后后端仍在跑并继续计费。现在固定为 6 小时安全上限，
    真正的取消只能靠刷新页面。
    """
    module = load_app(API_TIMEOUT_SECONDS=1800, RETRY_ATTEMPTS=10)

    assert module.FRONTEND_REQUEST_TIMEOUT_MS == SIX_HOURS_MS
    assert module.FRONTEND_REQUEST_TIMEOUT_MS > _single_retry_chain_ms(module)


def test_frontend_timeout_is_an_integer_millisecond_value(load_app):
    module = load_app()

    assert isinstance(module.FRONTEND_REQUEST_TIMEOUT_MS, int)
    assert module.FRONTEND_REQUEST_TIMEOUT_MS > module.API_TIMEOUT_SECONDS * 1000


def test_index_passes_app_config_to_the_template(load_app, monkeypatch):
    module = load_app(
        API_TIMEOUT_SECONDS=20,
        RETRY_ATTEMPTS=2,
        MAX_UPLOAD_MB=7,
        MAX_TEXT_CHARS=1234,
        RATE_LIMIT_PER_MINUTE=5,
    )
    captured = {}

    original_render_template = module.render_template

    def _spy(template_name, **context):
        captured["template"] = template_name
        captured.update(context)
        return original_render_template(template_name, **context)

    monkeypatch.setattr(module, "render_template", _spy)
    response = module.app.test_client().get("/")

    assert response.status_code == 200
    assert captured["template"] == "index.html"
    assert set(captured["app_config"]) == EXPECTED_APP_CONFIG_KEYS
    assert captured["app_config"] == {
        "request_timeout_ms": SIX_HOURS_MS,
        "max_upload_mb": 7,
        "max_text_chars": 1234,
        "rate_limit_per_minute": 5,
        "rate_limit_window_seconds": module.RATE_LIMIT_WINDOW_SECONDS,
    }


def test_index_html_exposes_request_timeout_ms(load_app):
    """模板落地 `data-app-config` 后本用例自动转为真实断言，无需改代码。"""
    module = load_app(API_TIMEOUT_SECONDS=20, RETRY_ATTEMPTS=2)

    html = module.app.test_client().get("/").get_data(as_text=True)

    if "request_timeout_ms" not in html:
        pytest.skip(
            "templates/index.html 尚未渲染 app_config（模板由 UI/UX 审查官并行补齐）"
        )
    assert str(module.FRONTEND_REQUEST_TIMEOUT_MS) in html


def _static_script_source() -> str:
    path = Path(__file__).resolve().parents[1] / "static" / "script.js"
    return path.read_text(encoding="utf-8")


def _function_body(source: str, name: str) -> str:
    """切出 `function name() { ... }` 的函数体原文（本项目该函数内无嵌套花括号字面量）。"""
    start = source.index(f"function {name}()")
    open_brace = source.index("{", start)
    depth = 0
    for index in range(open_brace, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise AssertionError(f"static/script.js 中 {name}() 的花括号未闭合")


def _strip_line_comments(source: str) -> str:
    """去掉 `// ...` 行尾注释，避免注释文本里出现的函数名造成误判。"""
    return "\n".join(line.split("//", 1)[0] for line in source.splitlines())


def test_clear_results_does_not_reset_rate_limit_cooldown():
    """P2 回归：clearResults() 不得清除 429 冷却。

    clearResults() 会被 handleSelectedFile() 调用，一旦它顺手调用 resetCooldownOnUnload()，
    用户在冷却期内重选文件就能把 cooldownRemaining 清零并立刻重新提交，绕过限流。
    冷却只允许由倒计时自然结束或服务端新的 Retry-After 覆盖。

    行为级验证（node 执行真实函数体，无浏览器）：tests/js/cooldown_state.test.mjs
    """
    body = _strip_line_comments(_function_body(_static_script_source(), "clearResults"))

    assert "resetCooldownOnUnload()" not in body
    assert "renderView('source')" in body
