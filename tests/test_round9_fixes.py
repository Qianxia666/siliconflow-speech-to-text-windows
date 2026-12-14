"""第九轮审计回归用例。

覆盖：
* ``/v1`` 上游 413 的 message 已保留原因，code 仍固定为 ``file_too_large``，
  与本地文件上限自相矛盾；
* 直接启动 waitress 时没有显式 body 上限，``MAX_UPLOAD_MB`` 配到上限时
  waitress 会抢先返回纯文本 413，破坏 JSON 契约与安全响应头。
"""

import io

import pytest

from tests.conftest import AUTH_HEADERS, FakeResponse, audio_upload


def _post_v1(module, client):
    return client.post(
        "/v1/audio/transcriptions",
        data={**audio_upload(), "model": module.MODEL_CALIBRATE},
        headers=AUTH_HEADERS,
        content_type="multipart/form-data",
    )


def test_upstream_413_error_code_matches_message(load_app, fake_upstream):
    module = load_app(RETRY_ATTEMPTS=1)
    fake_upstream(
        module,
        transcribe=FakeResponse(
            413, {"error": {"message": "audio duration exceeds 60s"}}
        ),
    )

    response = _post_v1(module, module.app.test_client())
    body = response.get_json()

    assert response.status_code == 413
    assert body["error"]["code"] == "upstream_rejected"
    assert "audio duration" in body["error"]["message"]


def test_local_size_limit_still_uses_file_too_large(load_app, fake_upstream):
    module = load_app(RETRY_ATTEMPTS=1, MAX_UPLOAD_MB=1)
    fake_upstream(module)

    oversize = b"x" * (module.MAX_UPLOAD_BYTES + 1)
    response = module.app.test_client().post(
        "/v1/audio/transcriptions",
        data={
            "file": (io.BytesIO(oversize), "big.wav"),
            "model": module.MODEL_CALIBRATE,
        },
        headers=AUTH_HEADERS,
        content_type="multipart/form-data",
    )
    body = response.get_json()

    assert response.status_code == 413
    assert body["error"]["code"] == "file_too_large"
    assert body["error"]["message"] == module.OPENAI_FILE_TOO_LARGE_MESSAGE


def test_waitress_body_limit_stays_above_flask_limit(load_app):
    module = load_app()

    assert module.WAITRESS_MAX_REQUEST_BODY_BYTES == 2 * (
        module.MAX_UPLOAD_BYTES + module.MULTIPART_OVERHEAD_BYTES
    )
    assert (
        module.WAITRESS_MAX_REQUEST_BODY_BYTES > module.app.config["MAX_CONTENT_LENGTH"]
    )


@pytest.mark.parametrize("max_upload_mb", [1023, 1024])
def test_config_upper_bound_keeps_flask_as_the_413_source(load_app, max_upload_mb):
    """``MAX_UPLOAD_MB`` 取允许范围上限时，waitress 仍须比 Flask 更宽松。"""
    module = load_app(MAX_UPLOAD_MB=max_upload_mb)

    assert (
        module.WAITRESS_MAX_REQUEST_BODY_BYTES > module.app.config["MAX_CONTENT_LENGTH"]
    )
