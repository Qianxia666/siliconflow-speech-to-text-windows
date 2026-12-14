"""Environment-variable parsing: bad input must never make the app unbootable."""

import os

import pytest


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "abc", "1.5", "1e3", "0", "-3", "101", "12abc", "0x10"],
)
def test_invalid_ints_fall_back_to_default(load_app, monkeypatch, raw):
    module = load_app()
    monkeypatch.setenv("S2T_TEST_INT", raw)

    assert module._positive_int_env("S2T_TEST_INT", 7, 1, 100) == 7


@pytest.mark.parametrize(
    "raw,expected", [("5", 5), ("+5", 5), (" 42 ", 42), ("1", 1), ("100", 100)]
)
def test_valid_ints_are_parsed(load_app, monkeypatch, raw, expected):
    module = load_app()
    monkeypatch.setenv("S2T_TEST_INT", raw)

    assert module._positive_int_env("S2T_TEST_INT", 7, 1, 100) == expected


def test_missing_env_uses_default(load_app, monkeypatch):
    module = load_app()
    monkeypatch.delenv("S2T_TEST_INT", raising=False)

    assert module._positive_int_env("S2T_TEST_INT", 7, 1, 100) == 7


def test_no_upper_bound_when_maximum_is_none(load_app, monkeypatch):
    module = load_app()
    monkeypatch.setenv("S2T_TEST_INT", "999999")

    assert module._positive_int_env("S2T_TEST_INT", 7, 1) == 999999


@pytest.mark.parametrize(
    "raw,expected",
    [(None, "dflt"), ("", "dflt"), ("   ", "dflt"), ("  v  ", "v"), ("0", "0")],
)
def test_text_env_normalisation(load_app, monkeypatch, raw, expected):
    module = load_app()
    monkeypatch.delenv("S2T_TEST_TEXT", raising=False)
    if raw is not None:
        monkeypatch.setenv("S2T_TEST_TEXT", raw)

    assert module._text_env("S2T_TEST_TEXT", "dflt") == expected


def test_upload_size_configuration_is_consistent(load_app):
    module = load_app(MAX_UPLOAD_MB=2)

    assert module.MAX_UPLOAD_BYTES == 2 * 1024 * 1024
    assert (
        module.app.config["MAX_CONTENT_LENGTH"]
        == module.MAX_UPLOAD_BYTES + module.MULTIPART_OVERHEAD_BYTES
    )


def test_chunk_threshold_never_drops_below_chunk_size(load_app):
    module = load_app(CHUNK_TARGET_SIZE=2000, CHUNK_PROCESSING_THRESHOLD=500)

    assert module.CHUNK_TARGET_SIZE == 2000
    assert module.CHUNK_PROCESSING_THRESHOLD >= module.CHUNK_TARGET_SIZE


@pytest.mark.parametrize(
    "overrides,attribute,expected",
    [
        ({"CHUNK_TARGET_SIZE": "100"}, "CHUNK_TARGET_SIZE", 5000),
        ({"CHUNK_TARGET_SIZE": "abc"}, "CHUNK_TARGET_SIZE", 5000),
        ({"MAX_CONCURRENT_WORKERS": "32"}, "MAX_CONCURRENT_WORKERS", 3),
        ({"MAX_CONCURRENT_WORKERS": "0"}, "MAX_CONCURRENT_WORKERS", 3),
        ({"RETRY_ATTEMPTS": "0"}, "RETRY_ATTEMPTS", 3),
        ({"MAX_TEXT_CHARS": "999"}, "MAX_TEXT_CHARS", 250000),
        ({"PORT": "70000"}, "SERVER_PORT", 5000),
        ({"PORT": "8080"}, "SERVER_PORT", 8080),
        ({"MAX_UPLOAD_MB": "0"}, "MAX_UPLOAD_MB", 100),
    ],
)
def test_module_level_bounds(load_app, overrides, attribute, expected):
    module = load_app(**overrides)

    assert getattr(module, attribute) == expected


# --- .env 编码 ---------------------------------------------------------------


def test_dotenv_saved_as_gbk_is_still_loaded(load_app, monkeypatch, tmp_path):
    """记事本「另存为 ANSI」会写出 GBK，整份忽略会让配置静默失效。"""
    module = load_app()
    env_path = tmp_path / ".env"
    env_path.write_bytes("S2T_TEST_GBK_KEY=中文值\n".encode("gbk"))
    monkeypatch.delenv("S2T_TEST_GBK_KEY", raising=False)
    module._ENV_FILE_WARNINGS.clear()

    module._load_dotenv(str(env_path))

    assert os.environ.pop("S2T_TEST_GBK_KEY", None) == "中文值"
    assert any("GBK" in warning for warning in module._ENV_FILE_WARNINGS)


def test_dotenv_with_unknown_encoding_is_ignored_with_warning(
    load_app, monkeypatch, tmp_path
):
    module = load_app()
    env_path = tmp_path / ".env"
    env_path.write_bytes(b"\xff\xff=\xff\xff\n")
    monkeypatch.delenv("S2T_TEST_BROKEN_KEY", raising=False)
    module._ENV_FILE_WARNINGS.clear()

    module._load_dotenv(str(env_path))

    assert "S2T_TEST_BROKEN_KEY" not in os.environ
    assert any(
        "既不是 UTF-8 也不是 GBK" in warning for warning in module._ENV_FILE_WARNINGS
    )


def test_dotenv_with_nul_bytes_is_ignored_as_suspicious(
    load_app, monkeypatch, tmp_path
):
    """UTF-16 另存的文件能被 UTF-8 解码成功但满是 NUL，必须整份丢弃并告警。"""
    module = load_app()
    env_path = tmp_path / ".env"
    env_path.write_bytes("S2T_TEST_UTF16_KEY=值\n".encode("utf-16-le"))
    monkeypatch.delenv("S2T_TEST_UTF16_KEY", raising=False)
    module._ENV_FILE_WARNINGS.clear()

    module._load_dotenv(str(env_path))

    assert "S2T_TEST_UTF16_KEY" not in os.environ
    assert any("NUL" in warning for warning in module._ENV_FILE_WARNINGS)


def test_dotenv_skips_key_values_containing_nul(load_app, monkeypatch, tmp_path):
    """兜底：含 NUL 的键值不得写入 os.environ（会被下游按 C 字符串截断）。"""
    module = load_app()
    env_path = tmp_path / ".env"
    env_path.write_text("placeholder", encoding="utf-8")
    monkeypatch.delenv("S2T_TEST_IDLE_KEY", raising=False)
    module._ENV_FILE_WARNINGS.clear()
    monkeypatch.setattr(
        module,
        "_read_env_text",
        lambda _path: ("S2T_TEST_IDLE_KEY=ok\nS2T_TEST_NUL\x00KEY=bad\n", None),
    )

    module._load_dotenv(str(env_path))

    assert os.environ.pop("S2T_TEST_IDLE_KEY", None) == "ok"
    assert not any("\x00" in key for key in os.environ)
    assert any("NUL" in warning for warning in module._ENV_FILE_WARNINGS)


# --- 日志脱敏 ---------------------------------------------------------------


def test_url_for_log_strips_userinfo_and_query(load_app):
    module = load_app()

    assert (
        module._url_for_log("https://user:secret@api.example.com/v1/x?key=secret")
        == "https://api.example.com/v1/x"
    )
    assert module._url_for_log("not a url") == "<invalid-url>"
    assert module._url_for_log(None) == "<invalid-url>"
