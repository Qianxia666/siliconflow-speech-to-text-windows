"""第十轮审计回归用例。

覆盖：
* 无句末标点的长文本（英文转写常见）作为「上一句」上下文时必须截断，
  否则每个分块请求的输入会接近翻倍；
* 日志里的上游 URL 需要和请求路径一样转义控制字符，避免驱动控制台 ANSI。
"""


def test_context_is_bounded_without_sentence_breaks(load_app):
    module = load_app()
    text = "word " * 3000  # 15k 字符，没有任何句末标点

    context = module._get_last_sentence(text)

    assert len(context) <= module.CONTEXT_SENTENCE_MAX_CHARS
    assert text.strip().endswith(context)


def test_context_keeps_short_last_sentence(load_app):
    module = load_app()

    assert module._get_last_sentence("第一句。第二句。") == "第二句。"


def test_url_for_log_escapes_control_characters(load_app):
    module = load_app()

    rendered = module._url_for_log("ftp://example.com/path\x1b[2J")

    assert "\x1b" not in rendered
    assert "\\x1b" in rendered
