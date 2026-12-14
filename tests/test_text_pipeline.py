"""Pipeline internals: concurrency, reduction, calibration and the UI APIs."""

import io
import threading

import pytest
from conftest import CALIBRATED_TEXT, FakeResponse, audio_upload, chat_payload

# --- bounded worker pool ---------------------------------------------------


def test_map_returns_empty_for_empty_input(load_app):
    module = load_app()
    assert module._map_with_bounded_workers(str, []) == []


def test_map_keeps_input_order_even_when_work_completes_out_of_order(load_app):
    module = load_app()

    def slow_for_first(item):
        # 第一项故意最慢：若实现依赖完成顺序，结果就会乱序。
        threading.Event().wait(0.02 if item == 0 else 0)
        return item * 10

    assert module._map_with_bounded_workers(slow_for_first, [0, 1, 2]) == [0, 10, 20]


def test_map_isolates_a_single_failing_item(load_app):
    module = load_app()

    def explode_on_one(item):
        if item == 1:
            raise RuntimeError("boom")
        return {"status": "success", "content": str(item)}

    results = module._map_with_bounded_workers(explode_on_one, [0, 1, 2])

    assert [result["status"] for result in results] == ["success", "error", "success"]
    assert "RuntimeError" in results[1]["message"]


def test_map_single_item_skips_the_pool(load_app):
    module = load_app()
    assert module._map_with_bounded_workers(lambda item: item, ["only"]) == ["only"]


def test_safe_apply_preserves_service_error_message(load_app):
    module = load_app()

    def fail(_item):
        raise module.ServiceError("明确的错误", 400)

    assert module._safe_apply(fail, None) == {
        "status": "error",
        "message": "明确的错误",
    }


# --- hierarchical reduction ------------------------------------------------


def test_reduce_returns_error_for_empty_fragments(load_app):
    module = load_app()
    result = module._reduce_text_fragments([], "sys", "model", 0.2, "摘要")

    assert result["status"] == "error"
    assert "没有可处理的内容" in result["message"]


def test_reduce_drops_blank_fragments(load_app, fake_upstream):
    module = load_app()
    calls = fake_upstream(module)

    result = module._reduce_text_fragments(
        ["内容", "   ", ""], "sys", "model", 0.2, "摘要"
    )

    assert result["status"] == "success"
    assert len(calls) == 1


def test_reduce_single_fragment_returns_directly(load_app, fake_upstream):
    module = load_app()
    fake_upstream(module)

    result = module._reduce_text_fragments(["短内容"], "sys", "model", 0.2, "摘要")

    assert result == {"status": "success", "content": CALIBRATED_TEXT}


def test_reduce_propagates_chunk_failure(load_app, fake_upstream):
    module = load_app(RETRY_ATTEMPTS=1)
    fake_upstream(module, chat=FakeResponse(500, {"error": {"message": "上游挂了"}}))

    result = module._reduce_text_fragments(["内容"], "sys", "model", 0.2, "摘要")

    assert result["status"] == "error"
    assert "上游挂了" in result["message"]


# --- calibration -----------------------------------------------------------


def test_optimization_outcome_contract_is_four_fields(load_app, fake_upstream):
    module = load_app()
    fake_upstream(module)

    assert module.OptimizationOutcome._fields == (
        "text",
        "message",
        "is_calibrated",
        "skipped",
    )
    outcome = module._perform_text_optimization("有效文本")
    text, message, is_calibrated, skipped = outcome
    assert isinstance(text, str)
    assert isinstance(message, str)
    assert isinstance(is_calibrated, bool)
    assert isinstance(skipped, bool)


def test_optimization_rejects_blank_text(load_app):
    module = load_app()
    text, message, is_calibrated, skipped = module._perform_text_optimization("   ")

    assert text == ""
    assert "校准失败" in message
    assert is_calibrated is False
    assert skipped is False


def test_optimization_skips_oversized_text(load_app):
    module = load_app(MAX_TEXT_CHARS=1000)
    text, message, is_calibrated, skipped = module._perform_text_optimization(
        "字" * 1001
    )

    assert text == "字" * 1001
    assert is_calibrated is False
    assert skipped is True
    assert "校准已跳过" in message


def test_optimization_skips_when_not_configured(load_app, fake_upstream):
    module = load_app(OPT_API_KEY=None, OPT_MODEL=None)
    calls = fake_upstream(module)

    text, _message, is_calibrated, skipped = module._perform_text_optimization("短文本")

    assert text == "短文本"
    assert is_calibrated is False
    assert skipped is True
    assert calls == []


def test_optimization_success_for_short_text(load_app, fake_upstream):
    module = load_app()
    calls = fake_upstream(module)

    text, message, is_calibrated, _skipped = module._perform_text_optimization("短文本")

    assert text == CALIBRATED_TEXT
    assert is_calibrated is True
    assert message == "校准成功！"
    assert len(calls) == 1


def test_optimization_degrades_to_raw_text_on_failure(load_app, fake_upstream):
    module = load_app(RETRY_ATTEMPTS=1)
    fake_upstream(module, chat=FakeResponse(400, {"error": {"message": "模型不存在"}}))

    text, message, is_calibrated, _skipped = module._perform_text_optimization("短文本")

    assert text == "短文本"
    assert is_calibrated is False
    assert "校准失败" in message


def test_optimization_chunks_long_text(load_app, fake_upstream):
    module = load_app(CHUNK_TARGET_SIZE=500, CHUNK_PROCESSING_THRESHOLD=500)
    calls = fake_upstream(module)

    text, message, is_calibrated, _skipped = module._perform_text_optimization(
        "字" * 1200
    )

    assert is_calibrated is True
    assert text == CALIBRATED_TEXT * 3
    assert len(calls) == 3
    assert message == "校准成功！"


def test_optimization_fails_whole_batch_when_one_chunk_fails(load_app, fake_upstream):
    module = load_app(
        CHUNK_TARGET_SIZE=500, CHUNK_PROCESSING_THRESHOLD=500, RETRY_ATTEMPTS=1
    )
    state = {"count": 0}

    def chat(_url, _kwargs):
        state["count"] += 1
        if state["count"] == 2:
            return FakeResponse(500, {"error": {"message": "第二块失败"}})
        return FakeResponse(200, chat_payload(CALIBRATED_TEXT))

    fake_upstream(module, chat=chat)

    text, message, is_calibrated, _skipped = module._perform_text_optimization(
        "字" * 1200
    )

    # 任何一块失败都必须回退到完整原文，而不是返回部分块拼出的文本。
    assert text == "字" * 1200
    assert is_calibrated is False
    assert "校准失败" in message


# --- summarisation / notes -------------------------------------------------


def test_summarization_rejects_blank_text(load_app):
    module = load_app()
    result = module._perform_summarization("   ")

    assert result["status"] == "error"
    assert result["status_code"] == 400


def test_summarization_rejects_oversized_text(load_app):
    module = load_app(MAX_TEXT_CHARS=1000)
    result = module._perform_summarization("字" * 1001)

    assert result["status"] == "error"
    assert result["status_code"] == 413


def test_summarization_requires_configuration(load_app):
    module = load_app(OPT_API_KEY=None, OPT_MODEL=None)
    result = module._perform_summarization("有效文本")

    assert result["status"] == "error"
    assert result["status_code"] == 503


def test_summarization_maps_then_reduces(load_app, fake_upstream):
    module = load_app(CHUNK_TARGET_SIZE=500, CHUNK_PROCESSING_THRESHOLD=500)

    def chat(_url, kwargs):
        system_prompt = kwargs["json"]["messages"][0]["content"]
        if system_prompt == module.PROMPT_SUMMARY_REDUCE:
            return FakeResponse(200, chat_payload("最终摘要"))
        return FakeResponse(200, chat_payload("要点块"))

    calls = fake_upstream(module, chat=chat)

    result = module._perform_summarization("字" * 1200)

    assert result == {"status": "success", "summary": "最终摘要"}
    assert len(calls) == 4  # 3 个 Map 块 + 1 次 Reduce


def test_notes_requires_configuration(load_app):
    module = load_app(OPT_API_KEY=None, OPT_MODEL=None)
    result = module._perform_notes_generation("有效文本")

    assert result["status"] == "error"
    assert result["status_code"] == 503


def test_notes_wraps_each_chunk_and_reduces(load_app, fake_upstream):
    module = load_app(CHUNK_TARGET_SIZE=500, CHUNK_PROCESSING_THRESHOLD=500)
    payloads = []

    def chat(_url, kwargs):
        system_prompt = kwargs["json"]["messages"][0]["content"]
        if system_prompt == module.PROMPT_NOTES_REDUCE:
            return FakeResponse(200, chat_payload("笔记汇总"))
        payloads.append(kwargs["json"]["messages"][-1]["content"])
        return FakeResponse(200, chat_payload("笔记块"))

    fake_upstream(module, chat=chat)

    result = module._perform_notes_generation("字" * 1200)

    assert result == {"status": "success", "notes": "笔记汇总"}
    assert len(payloads) == 3
    for payload in payloads:
        assert payload.startswith("<待处理文本>")
        assert payload.endswith("</待处理文本>")


def test_notes_rejects_empty_chunking(load_app, monkeypatch):
    module = load_app()
    monkeypatch.setattr(module, "_split_text_intelligently", lambda *_a, **_k: [])

    result = module._perform_notes_generation("有效文本")

    assert result["status"] == "error"
    assert result["status_code"] == 400


# --- UI API routes ---------------------------------------------------------


def test_recalibrate_happy_path(load_app, fake_upstream):
    """Regression: the route used to unpack three fields out of four."""
    module = load_app()
    fake_upstream(module)

    response = module.app.test_client().post(
        "/api/recalibrate", json={"raw_transcription": "原始文本"}
    )

    assert response.status_code == 200
    body = response.get_json()
    assert body["transcription"] == CALIBRATED_TEXT
    assert body["is_calibrated"] is True
    assert body["calibration_message"] == "校准成功！"


def test_recalibrate_missing_field_returns_400(load_app):
    module = load_app()
    response = module.app.test_client().post("/api/recalibrate", json={"other": 1})

    assert response.status_code == 400


def test_recalibrate_blank_text_returns_400(load_app):
    module = load_app()
    response = module.app.test_client().post(
        "/api/recalibrate", json={"raw_transcription": "   "}
    )

    assert response.status_code == 400


def test_recalibrate_oversized_text_returns_413(load_app):
    module = load_app(MAX_TEXT_CHARS=1000)
    response = module.app.test_client().post(
        "/api/recalibrate", json={"raw_transcription": "字" * 1001}
    )

    assert response.status_code == 413


def test_summarize_route_happy_path(load_app, fake_upstream):
    module = load_app()
    fake_upstream(module)

    response = module.app.test_client().post(
        "/api/summarize", json={"text_to_summarize": "需要总结的文本"}
    )

    assert response.status_code == 200
    assert response.get_json()["summary"] == CALIBRATED_TEXT


def test_summarize_route_missing_field_returns_400(load_app):
    module = load_app()
    response = module.app.test_client().post("/api/summarize", json={})

    assert response.status_code == 400


def test_generate_note_route_happy_path(load_app, fake_upstream):
    module = load_app()
    fake_upstream(module)

    response = module.app.test_client().post(
        "/api/generatenote", json={"text_to_process": "需要生成笔记的文本"}
    )

    assert response.status_code == 200
    assert response.get_json()["notes"] == CALIBRATED_TEXT


def test_generate_note_route_missing_field_returns_400(load_app):
    module = load_app()
    response = module.app.test_client().post("/api/generatenote", json={})

    assert response.status_code == 400


# --- helpers ---------------------------------------------------------------


def test_uploaded_file_size_restores_stream_position(load_app):
    module = load_app()

    class _Storage:
        def __init__(self):
            self.stream = io.BytesIO(b"12345")
            self.stream.seek(2)

    storage = _Storage()
    assert module._uploaded_file_size(storage) == 5
    assert storage.stream.tell() == 2


def test_uploaded_file_size_returns_none_for_non_seekable_stream(load_app):
    module = load_app()

    class _BrokenStream:
        def tell(self):
            raise OSError("not seekable")

    class _Storage:
        def __init__(self):
            self.stream = _BrokenStream()

    assert module._uploaded_file_size(_Storage()) is None


def test_uploaded_file_size_returns_none_without_stream(load_app):
    module = load_app()
    assert module._uploaded_file_size(object()) is None


def test_truncate_detail_bounds_output(load_app):
    module = load_app()

    assert module._truncate_detail(None) == "上游服务未提供错误详情"
    assert len(module._truncate_detail("x" * 5000)) == module.MAX_ERROR_DETAIL_CHARS


@pytest.mark.parametrize(
    "payload,expected",
    [
        ({"error": {"message": "嵌套消息"}}, "嵌套消息"),
        ({"error": {"code": "invalid_api_key"}}, "invalid_api_key"),
        ({"error": "字符串错误"}, "字符串错误"),
        ({"message": "顶层消息"}, "顶层消息"),
    ],
)
def test_extract_api_error_message_variants(load_app, payload, expected):
    module = load_app()
    assert module._extract_api_error_message(FakeResponse(400, payload)) == expected


def test_extract_api_error_message_falls_back_to_text(load_app):
    module = load_app()
    response = FakeResponse(400, payload=None, text="plain text failure")

    assert module._extract_api_error_message(response) == "plain text failure"


class _StreamedResponse:
    """``stream=True`` 上游响应的最小替身，可声明字符集。"""

    status_code = 200

    def __init__(self, body, encoding=None):
        self.headers = {}
        self.encoding = encoding
        self._body = body

    def iter_content(self, chunk_size=8192):
        yield self._body

    def close(self):
        pass


def test_bounded_response_decodes_with_the_upstream_encoding(load_app):
    """上游声明 GBK 时不得硬按 UTF-8 解码，否则中文会变成替换字符。"""
    module = load_app()

    bounded = module._bounded_upstream_response(
        _StreamedResponse("中文错误详情".encode("gbk"), encoding="gbk")
    )

    assert bounded.text == "中文错误详情"


def test_bounded_response_defaults_to_utf8_without_encoding(load_app):
    module = load_app()

    bounded = module._bounded_upstream_response(
        _StreamedResponse("中文".encode(), encoding=None)
    )

    assert bounded.text == "中文"


def test_validate_text_carries_status_code(load_app):
    module = load_app(MAX_TEXT_CHARS=1000)

    with pytest.raises(module.ServiceError) as blank:
        module._validate_text("   ", "待处理文本")
    assert blank.value.status_code == 400

    with pytest.raises(module.ServiceError) as too_long:
        module._validate_text("字" * 1001, "待处理文本")
    assert too_long.value.status_code == 413

    assert module._validate_text(" 内容 ", "待处理文本") == " 内容 "


def test_upload_helper_shape_is_accepted_by_route(load_app, fake_upstream):
    """Sanity check that the shared upload helper matches what routes expect."""
    module = load_app()
    fake_upstream(module)

    # UI 路由的表单字段名是 audio_file（/v1 才是 file），这里顺带锁住该契约。
    response = module.app.test_client().post(
        "/api/transcribe",
        data={"audio_file": audio_upload(name="note.mp3", payload=b"ID3fake")["file"]},
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
