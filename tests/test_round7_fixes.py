"""第七轮审计回归用例。

覆盖：
* ``_is_valid_http_url`` 从不读取 ``.port``，非法端口被当成可用配置；
* 跨站 403 在限流之前返回，拒绝路径可绕过限流无限写 WARNING 日志；
* 日志转义只处理 CR/LF，ESC/VT/FF 与上游错误详情里的换行仍能进入控制台日志；
* ``/v1`` 的 file_too_large 文案按「超过多少」分叉成中英两种。
"""

import io
import logging

from conftest import ACCESS_TOKEN, FakeResponse, audio_upload


def _post_cross_site(module, path="/api/summarize", origin="https://evil.example"):
    return module.app.test_client().post(
        path,
        json={"text_to_summarize": "x"},
        headers={"Origin": origin},
    )


def _post_v1(module, payload):
    return module.app.test_client().post(
        "/v1/audio/transcriptions",
        data={**payload, "model": module.MODEL_CALIBRATE},
        headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
        content_type="multipart/form-data",
    )


def test_invalid_port_is_not_a_valid_upstream_url(load_app):
    module = load_app()

    assert module._is_valid_http_url("https://api.example.com:99999/v1") is False
    assert module._is_valid_http_url("http://api.example.com:abc/v1") is False
    assert module._is_valid_http_url("https://api.example.com:8443/v1") is True


def test_cross_site_rejections_consume_the_rate_limit(load_app):
    module = load_app(RATE_LIMIT_PER_MINUTE=1)

    first = _post_cross_site(module)
    second = _post_cross_site(module)

    assert first.status_code == 403
    assert second.status_code == 429
    assert second.headers["Retry-After"]


def test_cross_site_log_escapes_control_characters(load_app, caplog):
    module = load_app()

    with caplog.at_level(logging.WARNING, logger="s2t"):
        response = _post_cross_site(module, path="/api/x%1BFAKE")

    assert response.status_code == 403
    assert "\\x1b" in caplog.text
    assert "\x1b" not in caplog.text


def test_upstream_error_detail_newlines_are_escaped_in_logs(
    load_app, fake_upstream, caplog
):
    module = load_app()
    fake_upstream(
        module,
        transcribe=FakeResponse(500, text="boom\nFAKE-STOPPED"),
    )

    with caplog.at_level(logging.WARNING, logger="s2t"):
        response = module.app.test_client().post(
            "/api/transcribe",
            data={"audio_file": (io.BytesIO(b"RIFF-fake-audio-bytes"), "sample.wav")},
            content_type="multipart/form-data",
        )

    assert response.status_code == 502
    assert "\\n" in caplog.text
    assert "\nFAKE-STOPPED" not in caplog.text


def test_v1_413_message_is_identical_for_both_limits(load_app):
    module = load_app(MAX_UPLOAD_MB=1)
    expected = module.OPENAI_FILE_TOO_LARGE_MESSAGE

    per_file = _post_v1(module, audio_upload(payload=b"x" * (1536 * 1024)))
    body_limit = _post_v1(module, audio_upload(payload=b"x" * (3 * 1024 * 1024)))

    assert per_file.status_code == 413
    assert body_limit.status_code == 413
    assert per_file.get_json()["error"]["message"] == expected
    assert body_limit.get_json()["error"]["message"] == expected
