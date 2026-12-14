"""第五轮审计回归用例。

覆盖：
* 归并阶段没有收敛保证：模型输出与输入等长时会跑满 8 层、打出成倍的上游调用；
* ``/api/*`` 的 413 文案写成「上传文件过大」，文本接口用户会被引向错误方向；
* 跨站拦截日志直接拼接 ``request.path``，``%0A`` 可伪造独立日志行。
"""

import logging

from conftest import FakeResponse, chat_payload


def test_reduce_stops_when_model_output_does_not_shrink(load_app, fake_upstream):
    module = load_app(CHUNK_TARGET_SIZE=500)
    fragments = ["甲" * 500 for _ in range(4)]

    def echo(_url, kwargs):
        text = kwargs["json"]["messages"][-1]["content"]
        return FakeResponse(200, chat_payload(text))

    calls = fake_upstream(module, chat=echo)

    result = module._reduce_text_fragments(
        fragments, "system", module.OPT_MODEL, 0.1, "笔记"
    )

    expected_first_level = len(
        [
            batch
            for batch in module._split_text_intelligently(
                "\n\n".join(fragments), chunk_size=500
            )
            if batch.strip()
        ]
    )
    # 只应执行第一层：输出不缩短时继续跑满 8 层只是在成倍烧上游调用。
    assert result["status"] == "error"
    assert "无法收敛" in result["message"]
    assert "第 1 层" in result["message"]
    assert len(calls) == expected_first_level


def test_api_413_message_mentions_text_instead_of_file(load_app):
    module = load_app()

    with module.app.test_request_context("/api/summarize", method="POST"):
        response, status = module.request_entity_too_large(None)

    assert status == 413
    assert "文本" in response.get_json()["error"]

    with module.app.test_request_context("/upload", method="POST"):
        response, status = module.request_entity_too_large(None)

    assert status == 413
    assert "上传文件过大" in response.get_json()["error"]


def test_cross_site_log_escapes_newlines_from_path(load_app, caplog):
    module = load_app()

    with caplog.at_level(logging.WARNING, logger="s2t"):
        response = module.app.test_client().post(
            "/api/x%0AFAKE-STOPPED",
            data=b"",
            headers={"Origin": "https://evil.example"},
        )

    assert response.status_code == 403
    assert "\\n" in caplog.text
    assert "\nFAKE-STOPPED" not in caplog.text
