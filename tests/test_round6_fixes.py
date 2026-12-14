"""第六轮审计回归用例。

覆盖：
* 归并收敛判据只看批次数：长度在下降但未跨过 CHUNK_TARGET_SIZE 时被误判为
  「无法收敛」，用户拿到 502 而文本本可再跑一层就成功；
* 413 文案把 ``/api/transcribe``（音频上传）也算成「文本过长」，丢掉了唯一
  可执行的「最大 100 MB」提示；
* ``/healthz`` 与首页各自重算可用性判定，与 ``_s2t_configured`` /
  ``_feature_configuration_flags`` 这组「单一真源」脱钩。
"""

from conftest import FakeResponse, chat_payload


def test_reduce_continues_while_total_length_shrinks(load_app, fake_upstream):
    module = load_app(CHUNK_TARGET_SIZE=500)

    def shrink(_url, kwargs):
        text = kwargs["json"]["messages"][-1]["content"]
        return FakeResponse(200, chat_payload(text[: max(50, int(len(text) * 0.7))]))

    fake_upstream(module, chat=shrink)

    result = module._reduce_text_fragments(
        ["甲" * 700], "system", module.OPT_MODEL, 0.1, "笔记"
    )

    assert result["status"] == "success", result
    assert result["content"]


def test_audio_upload_413_keeps_megabyte_hint(load_app):
    module = load_app()

    with module.app.test_request_context("/api/transcribe", method="POST"):
        response, status = module.request_entity_too_large(None)

    message = response.get_json()["error"]
    assert status == 413
    assert "上传文件过大" in message
    assert str(module.MAX_UPLOAD_MB) in message


def test_healthz_reuses_the_single_source_helpers(load_app):
    module = load_app(CALIBRATION_MODEL="")
    client = module.app.test_client()

    payload = client.get("/healthz").get_json()
    flags = module._feature_configuration_flags()

    assert payload["s2t_configured"] == module._s2t_configured()
    assert payload["calibration_configured"] == flags["calibration"]
    assert payload["summary_configured"] == flags["summary"]
    assert payload["notes_configured"] == flags["notes"]
    assert payload["optimization_configured"] == any(flags.values())
