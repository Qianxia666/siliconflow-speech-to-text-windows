"""第八轮审计回归用例。

覆盖：
* ``/v1`` 把所有 413 都换成本地「超过 N MB」文案，上游 413（时长/额度限制）
  的真实原因被丢掉；
* JSON 请求体按 8 字节/字符估算，代理对（emoji）实际占 12 字节，字符数等于
  ``MAX_TEXT_CHARS`` 的合法请求被 413 误杀。
"""

from conftest import ACCESS_TOKEN, FakeResponse, audio_upload


def _post_v1(module, payload):
    return module.app.test_client().post(
        "/v1/audio/transcriptions",
        data={**payload, "model": module.MODEL_CALIBRATE},
        headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
        content_type="multipart/form-data",
    )


def test_upstream_413_keeps_its_own_reason(load_app, fake_upstream):
    module = load_app()
    fake_upstream(
        module,
        transcribe=FakeResponse(
            413, {"error": {"message": "audio duration exceeds 60s"}}
        ),
    )

    response = _post_v1(module, audio_upload())

    assert response.status_code == 413
    message = response.get_json()["error"]["message"]
    assert "audio duration exceeds 60s" in message
    assert message != module.OPENAI_FILE_TOO_LARGE_MESSAGE


def test_local_per_file_limit_uses_the_shared_message(load_app):
    module = load_app(MAX_UPLOAD_MB=1)

    response = _post_v1(module, audio_upload(payload=b"x" * (1536 * 1024)))

    assert response.status_code == 413
    assert (
        response.get_json()["error"]["message"] == module.OPENAI_FILE_TOO_LARGE_MESSAGE
    )


def test_max_length_emoji_text_is_not_rejected_as_too_large(load_app, fake_upstream):
    module = load_app(MAX_TEXT_CHARS=20000)
    fake_upstream(module)

    # 20000 个 emoji 转义后约 240 KB，旧估算（8 字节/字符 + 64 KB）只有 224 KB。
    text = "😀" * module.MAX_TEXT_CHARS
    response = module.app.test_client().post(
        "/api/summarize", json={"text_to_summarize": text}
    )

    assert response.status_code == 200, response.get_json()
