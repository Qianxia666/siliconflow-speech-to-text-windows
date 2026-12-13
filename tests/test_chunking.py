"""Text chunking must never lose, duplicate or reorder characters."""

import pytest


def test_empty_text_returns_no_chunks(load_app):
    module = load_app()
    assert module._split_text_intelligently("", chunk_size=100) == []


def test_non_string_input_returns_no_chunks(load_app):
    module = load_app()
    assert module._split_text_intelligently(None, chunk_size=100) == []
    assert module._split_text_intelligently(123, chunk_size=100) == []


def test_short_text_is_returned_verbatim(load_app):
    module = load_app()
    assert module._split_text_intelligently("短文本", chunk_size=100) == ["短文本"]


def test_text_of_exactly_chunk_size_is_one_chunk(load_app):
    module = load_app()
    text = "a" * 100
    assert module._split_text_intelligently(text, chunk_size=100) == [text]


@pytest.mark.parametrize(
    "text",
    [
        "第一句话。第二句话！第三句话？" * 40,
        "no punctuation at all just words " * 40,
        "混合 mixed 内容，带标点；还有换行\n" * 40,
        "字" * 3000,
        "a b" * 900,
    ],
)
def test_chunks_reassemble_to_exact_source(load_app, text):
    module = load_app()
    chunks = module._split_text_intelligently(text, chunk_size=500)

    assert "".join(chunks) == text
    assert all(len(chunk) <= 500 for chunk in chunks)
    assert all(chunk for chunk in chunks)


def test_chunking_prefers_sentence_boundaries(load_app):
    module = load_app()
    text = "甲" * 40 + "。" + "乙" * 40 + "。" + "丙" * 40

    chunks = module._split_text_intelligently(text, chunk_size=50)

    assert chunks[0].endswith("。")
    assert "".join(chunks) == text


@pytest.mark.parametrize("bad_size", [0, -1, 1.5, "10", None, True, False])
def test_invalid_chunk_size_is_rejected(load_app, bad_size):
    module = load_app()
    with pytest.raises(ValueError):
        module._split_text_intelligently("text", chunk_size=bad_size)


def test_terminates_on_text_without_any_separator(load_app):
    module = load_app()
    text = "x" * 5000

    chunks = module._split_text_intelligently(text, chunk_size=500)

    assert len(chunks) == 10
    assert "".join(chunks) == text
