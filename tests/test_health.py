"""``/healthz`` must stay a cheap liveness probe with no secrets in it."""

import logging

import pytest


@pytest.mark.parametrize("path", ["/healthz"])
def test_healthz_reports_ok_without_calling_upstream(load_app, path):
    module = load_app()  # requests.post 已被 tripwire 替换，一旦出网即失败
    response = module.app.test_client().get(path)

    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "ok"
    assert body["s2t_configured"] is True
    assert body["optimization_configured"] is True
    assert body["calibration_configured"] is True
    assert body["summary_configured"] is True
    assert body["notes_configured"] is True
    assert body["max_upload_mb"] == module.MAX_UPLOAD_MB
    assert body["max_text_chars"] == module.MAX_TEXT_CHARS


def test_healthz_never_leaks_secrets(load_app):
    module = load_app()
    raw_body = module.app.test_client().get("/healthz").get_data(as_text=True)

    for secret in ("test-s2t-key", "test-opt-key", "test-access-token"):
        assert secret not in raw_body
    assert "s2t.test.invalid" not in raw_body


def test_healthz_reflects_missing_s2t_configuration(load_app):
    module = load_app(S2T_API_KEY=None)
    body = module.app.test_client().get("/healthz").get_json()

    assert body["status"] == "ok"
    assert body["s2t_configured"] is False


def test_healthz_reflects_missing_optimizer_configuration(load_app):
    module = load_app(OPT_API_KEY=None, OPT_MODEL=None)
    body = module.app.test_client().get("/healthz").get_json()

    assert body["optimization_configured"] is False
    assert body["calibration_configured"] is False
    assert body["summary_configured"] is False
    assert body["notes_configured"] is False


def test_index_page_renders(load_app):
    module = load_app()
    response = module.app.test_client().get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["Content-Type"]


def test_security_headers_are_applied(load_app):
    module = load_app()
    response = module.app.test_client().get("/healthz")

    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]


def test_internal_error_handler_logs_the_traceback(load_app, caplog):
    """500 的响应体保持脱敏，但服务端日志必须留下 traceback 才能排障。"""
    module = load_app()

    with (
        caplog.at_level(logging.ERROR, logger="s2t"),
        module.app.test_request_context("/api/summarize"),
    ):
        response = module.api_internal_error(RuntimeError("boom"))

    assert response[1] == 500
    assert response[0].get_json()["error"]["type"] == "server_error"
    assert "未处理的异常" in caplog.text
