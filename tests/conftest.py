"""Shared fixtures for the P5 test suite.

Design rules:

* Every test gets a **freshly reloaded** ``app`` module, because the module
  reads all configuration from the environment at import time. Tests therefore
  control config by setting env vars and reloading instead of monkeypatching
  module globals.
* ``requests.post`` is replaced with a tripwire by default, so a test that
  forgets to install a fake upstream fails loudly instead of reaching
  SiliconFlow/OpenAI.
* ``time.sleep`` is stubbed out so retry paths run instantly.
"""

import importlib
import io
import json
import os
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:  # 允许从项目根目录直接 `import app`
    sys.path.insert(0, str(PROJECT_ROOT))

# 应用会读取的全部环境变量，测试前统一清空，避免宿主机环境污染结果。
APP_ENV_KEYS = (
    "S2T_API_URL",
    "S2T_API_KEY",
    "S2T_MODEL",
    "OPT_API_URL",
    "OPT_API_KEY",
    "OPT_MODEL",
    "CALIBRATION_MODEL",
    "SUMMARY_MODEL",
    "NOTES_MODEL",
    "API_ACCESS_TOKEN",
    "CHUNK_TARGET_SIZE",
    "CHUNK_PROCESSING_THRESHOLD",
    "MAX_CONCURRENT_WORKERS",
    "RETRY_ATTEMPTS",
    "API_TIMEOUT_SECONDS",
    "RETRY_BACKOFF_SECONDS",
    "MAX_UPLOAD_MB",
    "MAX_TEXT_CHARS",
    "PORT",
    "HOST",
    "RATE_LIMIT_PER_MINUTE",
    "TRUST_PROXY",
    "S2T_NO_BROWSER",
)


@pytest.fixture(scope="session", autouse=True)
def _clear_host_only_env() -> None:
    """Clear host pollution that ``load_app`` must not wipe mid-test.

    ``ALLOWED_ORIGIN_HOSTS`` tests set the variable *before* calling
    ``load_app``; deleting it inside the loader would erase their setup. Clear
    it once per session instead, so a developer's exported value cannot skew
    the origin-whitelist assertions.
    """
    os.environ.pop("ALLOWED_ORIGIN_HOSTS", None)


ACCESS_TOKEN = "test-access-token"
AUTH_HEADERS = {"Authorization": f"Bearer {ACCESS_TOKEN}"}

BASE_ENV = {
    "S2T_API_URL": "https://s2t.test.invalid/v1/audio/transcriptions",
    "S2T_API_KEY": "test-s2t-key",
    "S2T_MODEL": "test-s2t-model",
    "OPT_API_URL": "https://opt.test.invalid/v1/chat/completions",
    "OPT_API_KEY": "test-opt-key",
    "OPT_MODEL": "test-opt-model",
    "API_ACCESS_TOKEN": ACCESS_TOKEN,
}

RAW_TRANSCRIPTION = "原始转写文本"
CALIBRATED_TEXT = "已校准文本"
SUMMARY_TEXT = "摘要文本"
NOTES_TEXT = "笔记文本"


class FakeResponse:
    """Minimal stand-in for ``requests.Response``."""

    def __init__(self, status_code=200, payload=None, text=None, headers=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = dict(headers or {})
        if text is not None:
            self.text = text
        elif payload is None:
            self.text = ""
        else:
            self.text = json.dumps(payload, ensure_ascii=False)
        self._body = self.text.encode("utf-8")

    def json(self):
        if self._payload is None:
            raise ValueError("response body is not valid JSON")
        return self._payload

    def iter_content(self, chunk_size=8192):
        for start in range(0, len(self._body), chunk_size):
            yield self._body[start : start + chunk_size]

    def close(self):
        pass


def chat_payload(content):
    return {"choices": [{"message": {"content": content}}]}


def audio_upload(name="sample.wav", payload=b"RIFF-fake-audio-bytes"):
    """Build the multipart form used by both transcription endpoints."""
    return {"file": (io.BytesIO(payload), name)}


@pytest.fixture
def load_app(monkeypatch):
    """Reload ``app`` with a controlled environment and no live network."""

    def _forbidden_post(*_args, **_kwargs):
        raise AssertionError("test attempted a real upstream HTTP call")

    def _load(**overrides):
        for key in APP_ENV_KEYS:
            monkeypatch.delenv(key, raising=False)
        for key, value in {**BASE_ENV, **overrides}.items():
            if value is None:
                monkeypatch.delenv(key, raising=False)
            else:
                monkeypatch.setenv(key, str(value))

        module = importlib.reload(importlib.import_module("app"))
        monkeypatch.setattr(module.time, "sleep", lambda *_a, **_k: None)
        monkeypatch.setattr(module.requests, "post", _forbidden_post)
        module.app.config.update(TESTING=True)
        return module

    return _load


@pytest.fixture
def fake_upstream(monkeypatch):
    """Install a scripted fake for every ``requests.post`` the app performs."""

    def _install(module, transcribe=None, chat=None, calls=None):
        recorded = [] if calls is None else calls

        def _post(url, **kwargs):
            recorded.append({"url": url, "kwargs": kwargs})
            if url == module.S2T_API_URL:
                if transcribe is None:
                    return FakeResponse(200, {"text": RAW_TRANSCRIPTION})
                return transcribe(url, kwargs) if callable(transcribe) else transcribe
            if url == module.OPT_API_URL:
                if chat is None:
                    return FakeResponse(200, chat_payload(CALIBRATED_TEXT))
                return chat(url, kwargs) if callable(chat) else chat
            raise AssertionError(f"unexpected upstream URL in test: {url}")

        monkeypatch.setattr(module.requests, "post", _post)
        return recorded

    return _install
