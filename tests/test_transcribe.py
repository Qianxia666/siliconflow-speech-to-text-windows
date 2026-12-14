"""Transcription endpoints: happy paths, boundary cases and upstream failures.

These cover the P0 regression where ``OptimizationOutcome`` grew a fourth field
while the routes still unpacked three, turning every success path into a 500.
"""

import io
import json

import pytest
import requests
from conftest import (
    AUTH_HEADERS,
    CALIBRATED_TEXT,
    RAW_TRANSCRIPTION,
    FakeResponse,
    audio_upload,
    chat_payload,
)


def _post_v1(module, client, payload=None, model=None, response_format=None):
    data = audio_upload() if payload is None else payload
    data = dict(data)
    chosen_model = model if model is not None else module.MODEL_CALIBRATE
    if chosen_model is not False:
        data["model"] = chosen_model
    if response_format is not None:
        data["response_format"] = response_format
    return client.post(
        "/v1/audio/transcriptions",
        data=data,
        headers=AUTH_HEADERS,
        content_type="multipart/form-data",
    )


def test_missing_file_field_returns_400_not_500(load_app, fake_upstream):
    module = load_app()
    fake_upstream(module)
    client = module.app.test_client()

    response = client.post(
        "/v1/audio/transcriptions",
        data={"model": module.MODEL_CALIBRATE},
        headers=AUTH_HEADERS,
        content_type="multipart/form-data",
    )

    assert response.status_code == 400
    assert response.get_json()["error"]["message"] == "No audio file was provided."


def test_missing_model_returns_400(load_app, fake_upstream):
    module = load_app()
    fake_upstream(module)

    response = _post_v1(module, module.app.test_client(), model=False)

    assert response.status_code == 400
    assert "No model was provided" in response.get_json()["error"]["message"]


def test_unsupported_model_returns_400(load_app, fake_upstream):
    module = load_app()
    fake_upstream(module)

    response = _post_v1(module, module.app.test_client(), model="whisper-1")

    assert response.status_code == 400
    assert "whisper-1" in response.get_json()["error"]["message"]


def test_unsupported_response_format_returns_400(load_app, fake_upstream):
    module = load_app()
    fake_upstream(module)

    response = _post_v1(module, module.app.test_client(), response_format="srt")

    assert response.status_code == 400
    assert "srt" in response.get_json()["error"]["message"]


def test_empty_audio_file_returns_400(load_app, fake_upstream):
    module = load_app()
    fake_upstream(module)

    response = _post_v1(
        module, module.app.test_client(), payload=audio_upload(payload=b"")
    )

    assert response.status_code == 400
    body = response.get_json()
    assert "不能为空" in body["error"]["message"]
    assert body["error"]["code"] == "invalid_file"


def test_oversized_upload_returns_413(load_app, fake_upstream):
    module = load_app(MAX_UPLOAD_MB=1)
    fake_upstream(module)
    oversized = b"x" * (3 * 1024 * 1024)

    response = _post_v1(
        module, module.app.test_client(), payload=audio_upload(payload=oversized)
    )

    assert response.status_code == 413
    body = response.get_json()
    assert body["error"]["code"] == "file_too_large"


def test_happy_path_calibration_returns_calibrated_text(load_app, fake_upstream):
    module = load_app()
    calls = fake_upstream(module)

    response = _post_v1(module, module.app.test_client())

    assert response.status_code == 200
    body = response.get_json()
    assert body["text"] == CALIBRATED_TEXT
    assert "x_warning" not in body
    assert len(calls) == 2  # 1 次转写 + 1 次校准


def test_happy_path_response_format_text(load_app, fake_upstream):
    module = load_app()
    fake_upstream(module)

    response = _post_v1(module, module.app.test_client(), response_format="text")

    assert response.status_code == 200
    assert response.mimetype == "text/plain"
    assert response.get_data(as_text=True) == CALIBRATED_TEXT


def test_happy_path_verbose_json_returns_json_object(load_app, fake_upstream):
    module = load_app()
    fake_upstream(module)

    response = _post_v1(
        module, module.app.test_client(), response_format="verbose_json"
    )

    assert response.status_code == 200
    body = response.get_json()
    assert body["text"] == CALIBRATED_TEXT
    # OpenAI Whisper verbose_json 的最小字段集必须齐备。
    assert body["task"] == "transcribe"
    assert body["language"] == ""
    assert body["duration"] == 0.0
    assert body["segments"] == []


def test_verbose_json_reports_upstream_duration(load_app, fake_upstream):
    module = load_app()
    fake_upstream(
        module,
        transcribe=FakeResponse(200, {"text": RAW_TRANSCRIPTION, "duration": 12.5}),
    )

    response = _post_v1(
        module, module.app.test_client(), response_format="verbose_json"
    )

    assert response.status_code == 200
    assert response.get_json()["duration"] == 12.5


def test_huge_integer_duration_is_normalised_to_zero(load_app, fake_upstream):
    """上游 duration 超出 float 范围时不得抛 OverflowError 变成 500。"""
    module = load_app()
    fake_upstream(
        module,
        transcribe=FakeResponse(200, {"text": RAW_TRANSCRIPTION, "duration": 10**400}),
    )

    response = _post_v1(
        module, module.app.test_client(), response_format="verbose_json"
    )

    assert response.status_code == 200
    assert response.get_json()["duration"] == 0.0


def test_text_format_sanitises_lone_surrogates(load_app, fake_upstream):
    """text 响应编码孤立代理字符时不得抛 UnicodeEncodeError。"""
    module = load_app(OPT_API_KEY=None)
    surrogate_body = json.dumps({"text": "hi\ud800there"})
    fake_upstream(
        module,
        transcribe=FakeResponse(
            200, payload={"text": "hi\ud800there"}, text=surrogate_body
        ),
    )

    response = _post_v1(module, module.app.test_client(), response_format="text")

    assert response.status_code == 200
    assert "hi" in response.get_data(as_text=True)
    assert "there" in response.get_data(as_text=True)


def test_summarize_model_returns_summary(load_app, fake_upstream):
    module = load_app()

    def chat(_url, _kwargs):
        return FakeResponse(200, chat_payload("摘要结果"))

    fake_upstream(module, chat=chat)

    response = _post_v1(module, module.app.test_client(), model=module.MODEL_SUMMARIZE)

    assert response.status_code == 200
    assert response.get_json()["text"] == "摘要结果"


def test_summarization_failure_degrades_with_warning(load_app, fake_upstream):
    module = load_app()

    def chat(_url, _kwargs):
        return FakeResponse(400, {"error": {"message": "bad request"}})

    fake_upstream(module, chat=chat)

    response = _post_v1(module, module.app.test_client(), model=module.MODEL_SUMMARIZE)

    assert response.status_code == 200
    body = response.get_json()
    assert body["text"] == RAW_TRANSCRIPTION
    assert body["x_warning"]["code"] == "summarization_failed"


def test_upstream_5xx_maps_to_502(load_app, fake_upstream):
    module = load_app(RETRY_ATTEMPTS=1)
    calls = fake_upstream(
        module, transcribe=FakeResponse(500, {"error": {"message": "boom"}})
    )

    response = _post_v1(module, module.app.test_client())

    assert response.status_code == 502
    body = response.get_json()
    assert body["error"]["type"] == "upstream_error"
    assert "语音转录服务返回错误 500" in body["error"]["message"]
    assert len(calls) == 1


def test_upstream_client_error_is_passed_through_as_400(load_app, fake_upstream):
    module = load_app(RETRY_ATTEMPTS=1)
    calls = fake_upstream(
        module,
        transcribe=FakeResponse(400, {"error": {"message": "unsupported codec"}}),
    )

    response = _post_v1(module, module.app.test_client())

    assert response.status_code == 400
    body = response.get_json()
    assert body["error"]["code"] == "invalid_file"
    assert "unsupported codec" in body["error"]["message"]
    assert len(calls) == 1  # 4xx 不应重试


def test_upstream_413_is_passed_through_as_413(load_app, fake_upstream):
    module = load_app(RETRY_ATTEMPTS=1)
    fake_upstream(
        module, transcribe=FakeResponse(413, {"error": {"message": "too big"}})
    )

    response = _post_v1(module, module.app.test_client())

    assert response.status_code == 413
    # 上游 413 与本地文件大小无关，不能标成 file_too_large
    assert response.get_json()["error"]["code"] == "upstream_rejected"


def test_upstream_timeout_maps_to_504(load_app, fake_upstream):
    module = load_app(RETRY_ATTEMPTS=1)

    def transcribe(_url, _kwargs):
        raise requests.exceptions.Timeout("read timed out")

    fake_upstream(module, transcribe=transcribe)

    response = _post_v1(module, module.app.test_client())

    assert response.status_code == 504
    assert "超时" in response.get_json()["error"]["message"]


def test_upstream_connection_error_maps_to_502(load_app, fake_upstream):
    module = load_app(RETRY_ATTEMPTS=1)

    def transcribe(_url, _kwargs):
        raise requests.exceptions.ConnectionError("dns failure")

    fake_upstream(module, transcribe=transcribe)

    response = _post_v1(module, module.app.test_client())

    assert response.status_code == 502
    assert "无法连接语音转录服务" in response.get_json()["error"]["message"]


def test_retryable_status_is_retried_then_succeeds(load_app, fake_upstream):
    module = load_app(RETRY_ATTEMPTS=2)
    attempts = {"count": 0}

    def transcribe(_url, _kwargs):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return FakeResponse(503, {"error": {"message": "busy"}})
        return FakeResponse(200, {"text": RAW_TRANSCRIPTION})

    fake_upstream(module, transcribe=transcribe)

    response = _post_v1(module, module.app.test_client())

    assert response.status_code == 200
    assert attempts["count"] == 2


def test_retry_after_header_controls_backoff(load_app, fake_upstream, monkeypatch):
    module = load_app(RETRY_ATTEMPTS=2, RETRY_BACKOFF_SECONDS=1)
    delays = []
    monkeypatch.setattr(module.time, "sleep", delays.append)
    attempts = {"count": 0}

    def transcribe(_url, _kwargs):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return FakeResponse(
                503, {"error": {"message": "busy"}}, headers={"Retry-After": "7"}
            )
        return FakeResponse(200, {"text": RAW_TRANSCRIPTION})

    fake_upstream(module, transcribe=transcribe)

    assert _post_v1(module, module.app.test_client()).status_code == 200
    assert delays == [7]


@pytest.mark.parametrize(
    "raw,expected", [("7", 7), ("999", 60), ("-5", None), ("soon", None), (None, None)]
)
def test_retry_after_parsing_is_bounded(load_app, raw, expected):
    module = load_app()
    headers = {} if raw is None else {"Retry-After": raw}

    assert module._retry_after_seconds(FakeResponse(429, headers=headers)) == expected


def test_backoff_is_exponential_and_capped(load_app):
    module = load_app(RETRY_BACKOFF_SECONDS=2)

    assert 2 <= module._retry_delay(0) <= 3
    assert 8 <= module._retry_delay(2) <= 9
    assert module._retry_delay(10) <= module.MAX_RETRY_AFTER_SECONDS


def test_oversized_upstream_body_is_rejected(load_app, fake_upstream, monkeypatch):
    module = load_app(RETRY_ATTEMPTS=1)
    monkeypatch.setattr(module, "MAX_UPSTREAM_RESPONSE_BYTES", 16)
    fake_upstream(module, transcribe=FakeResponse(200, {"text": "x" * 100}))

    response = _post_v1(module, module.app.test_client())

    assert response.status_code == 502
    assert "上游响应过大" in response.get_json()["error"]["message"]


def test_oversized_chat_body_degrades_to_raw_text(load_app, fake_upstream, monkeypatch):
    module = load_app(RETRY_ATTEMPTS=1)
    monkeypatch.setattr(module, "MAX_UPSTREAM_RESPONSE_BYTES", 16)
    fake_upstream(module, chat=FakeResponse(200, chat_payload("y" * 100)))

    text, message, is_calibrated, _skipped = module._perform_text_optimization("短文本")

    assert is_calibrated is False
    assert text == "短文本"
    assert "上游响应过大" in message


def test_invalid_json_from_upstream_maps_to_502(load_app, fake_upstream):
    module = load_app(RETRY_ATTEMPTS=1)
    fake_upstream(module, transcribe=FakeResponse(200, payload=None, text="<html>"))

    response = _post_v1(module, module.app.test_client())

    assert response.status_code == 502
    assert "无效 JSON" in response.get_json()["error"]["message"]


def test_upstream_without_text_maps_to_502(load_app, fake_upstream):
    module = load_app(RETRY_ATTEMPTS=1)
    fake_upstream(module, transcribe=FakeResponse(200, {"segments": []}))

    response = _post_v1(module, module.app.test_client())

    assert response.status_code == 502
    assert "未能识别出有效文本" in response.get_json()["error"]["message"]


def test_upstream_error_detail_is_truncated(load_app, fake_upstream):
    module = load_app(RETRY_ATTEMPTS=1)
    huge_detail = "x" * 5000
    fake_upstream(
        module, transcribe=FakeResponse(500, {"error": {"message": huge_detail}})
    )

    response = _post_v1(module, module.app.test_client())
    message = response.get_json()["error"]["message"]

    assert len(message) < 400
    assert huge_detail not in message


def test_error_bodies_never_leak_stack_traces(load_app, fake_upstream):
    module = load_app(RETRY_ATTEMPTS=1)
    fake_upstream(module, transcribe=FakeResponse(500, text="internal failure"))

    raw = _post_v1(module, module.app.test_client()).get_data(as_text=True)

    assert "Traceback" not in raw
    assert "app.py" not in raw


# --- Web UI transcription endpoint -----------------------------------------


def test_ui_transcribe_missing_file_returns_400(load_app):
    module = load_app()
    response = module.app.test_client().post("/api/transcribe")

    assert response.status_code == 400
    assert "缺少上传的音频文件" in response.get_json()["error"]


def test_ui_transcribe_happy_path_returns_200(load_app, fake_upstream):
    """Regression: a 4-field OptimizationOutcome used to break this route."""
    module = load_app()
    fake_upstream(module)

    response = module.app.test_client().post(
        "/api/transcribe",
        data={"audio_file": (io.BytesIO(b"RIFF-fake"), "sample.wav")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "success"
    assert body["transcription"] == CALIBRATED_TEXT
    assert body["raw_transcription"] == RAW_TRANSCRIPTION
    assert body["is_calibrated"] is True
    assert body["calibration_message"] == "转录完成，校准成功！"


def test_ui_transcribe_without_s2t_key_returns_503(load_app):
    module = load_app(S2T_API_KEY=None)
    response = module.app.test_client().post(
        "/api/transcribe",
        data={"audio_file": (io.BytesIO(b"RIFF-fake"), "sample.wav")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 503
    assert "S2T_API_KEY" in response.get_json()["error"]


def test_ui_transcribe_reports_skipped_calibration(load_app, fake_upstream):
    module = load_app(OPT_API_KEY=None, OPT_MODEL=None)
    fake_upstream(module)

    body = (
        module.app.test_client()
        .post(
            "/api/transcribe",
            data={"audio_file": (io.BytesIO(b"RIFF-fake"), "sample.wav")},
            content_type="multipart/form-data",
        )
        .get_json()
    )

    assert body["is_calibrated"] is False
    assert body["calibration_message"].startswith("转录完成（")
    assert body["transcription"] == RAW_TRANSCRIPTION


@pytest.mark.parametrize("endpoint", ["/api/recalibrate", "/api/summarize"])
def test_api_endpoints_reject_non_json_body(load_app, endpoint):
    module = load_app()
    response = module.app.test_client().post(
        endpoint, data="not-json", content_type="text/plain"
    )

    assert response.status_code == 400


@pytest.mark.parametrize(
    "endpoint,field",
    [
        ("/api/recalibrate", "raw_transcription"),
        ("/api/summarize", "text_to_summarize"),
        ("/api/generatenote", "text_to_process"),
    ],
)
def test_oversized_json_body_is_rejected_before_parsing(load_app, endpoint, field):
    """文本接口在读入正文前就按 MAX_TEXT_CHARS 估算上限拒绝超大 JSON。"""
    module = load_app(MAX_TEXT_CHARS=1000)
    body = json.dumps({field: "x", "padding": "x" * 80000})

    response = module.app.test_client().post(
        endpoint, data=body, content_type="application/json"
    )

    assert response.status_code == 413


def test_json_body_within_limit_is_still_parsed(load_app, fake_upstream):
    module = load_app(MAX_TEXT_CHARS=1000)
    fake_upstream(module)
    body = json.dumps({"text_to_summarize": "x" * 1000})

    response = module.app.test_client().post(
        "/api/summarize", data=body, content_type="application/json"
    )

    assert response.status_code == 200
