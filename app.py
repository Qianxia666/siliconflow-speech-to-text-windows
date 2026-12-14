import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import random
import re
import socket
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple
from urllib.parse import urlparse

import requests
from flask import Flask, Response, jsonify, render_template, request
from waitress import serve

LOGGER = logging.getLogger("s2t")

# 上游错误详情回传给客户端时的最大长度，避免把整段上游报文/键信息带出去。
MAX_ERROR_DETAIL_CHARS = 200
# 2xx 判定边界（上游兼容性判断在多处复用）。
HTTP_SUCCESS_MIN = 200
HTTP_SUCCESS_MAX = 299


def _is_frozen():
    """Return True when running from a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


def _resource_root():
    """Directory that contains bundled resources (templates/static)."""
    if _is_frozen():
        return getattr(
            sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable))
        )
    return os.path.dirname(os.path.abspath(__file__))


def _config_root():
    """Directory where the user-edited .env file is expected to live."""
    if _is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


# .env 在导入期读取，此时日志 handler 还没装配（见 _configure_startup_logging）。
# 告警先攒起来，等启动段真正开始写日志时再统一打印到 stderr 横幅里。
_ENV_FILE_WARNINGS = []


def _has_suspicious_text(text):
    """True when a decoded ``.env`` body looks like a wrong-codec read.

    NUL bytes or U+FFFD only show up when the bytes were not really text in the
    codec we tried: UTF-16 saved files decode "successfully" as GBK with NULs,
    and Big5 bytes can decode as GBK to replacement characters. Treating such a
    body as valid would silently load garbage keys/values.
    """
    return "\x00" in text or "\ufffd" in text


def _read_env_text(path):
    """Read the .env text, falling back to GBK for Notepad's "ANSI" save.

    Returns ``(text, encoding)``; ``text`` is ``None`` when neither UTF-8 nor
    GBK can decode the file, or when the decode looks like garbage (NUL /
    replacement characters). ``encoding`` is ``None`` for UTF-8 input, the
    fallback codec name otherwise, and ``"suspicious"`` for the garbage case.
    """
    try:
        with open(path, encoding="utf-8-sig") as handle:
            text = handle.read()
    except UnicodeDecodeError:
        pass
    else:
        return (None, "suspicious") if _has_suspicious_text(text) else (text, None)
    try:
        with open(path, encoding="gbk") as handle:
            text = handle.read()
    except UnicodeDecodeError:
        return None, None
    if _has_suspicious_text(text):
        return None, "suspicious"
    return text, "gbk"


def _load_dotenv(path):
    """Load KEY=VALUE pairs from a .env file without overriding real env vars."""
    if not os.path.isfile(path):
        return
    try:
        text, encoding = _read_env_text(path)
    except OSError as exc:
        _ENV_FILE_WARNINGS.append(f"警告: 读取配置文件 {path} 失败: {exc}")
        return
    if text is None:
        # 本函数在导入期执行，异常冒泡会让整个应用起不来，所以这里只记录告警。
        if encoding == "suspicious":
            _ENV_FILE_WARNINGS.append(
                f"警告: 配置文件 {path} 解码后含 NUL 或替换字符，疑似编码不正确"
                "（如 Big5/UTF-16 被误读），已忽略该文件。请用 UTF-8 重新保存。"
            )
        else:
            _ENV_FILE_WARNINGS.append(
                f"警告: 配置文件 {path} 既不是 UTF-8 也不是 GBK 编码，已忽略该文件。"
                "请用 UTF-8 重新保存。"
            )
        return
    if encoding:
        _ENV_FILE_WARNINGS.append(
            f"警告: 配置文件 {path} 不是 UTF-8 编码（检测为 GBK），已按 GBK 读取；"
            "建议用 UTF-8 重新保存。"
        )

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            if "\x00" in key or "\x00" in value:
                # 含 NUL 的键值写进 os.environ 会让下游按 C 字符串截断，
                # 与其静默变形，不如跳过并告警。
                _ENV_FILE_WARNINGS.append(
                    f"警告: 配置文件 {path} 中的键值含 NUL 字符，已跳过该项。"
                )
                continue
            os.environ[key] = value


# Windows 打包版：优先读取 exe 同目录下的 .env，方便双击运行时配置 API Key。
_load_dotenv(os.path.join(_config_root(), ".env"))

app = Flask(
    __name__,
    static_folder=os.path.join(_resource_root(), "static"),
    static_url_path="/static",
    template_folder=os.path.join(_resource_root(), "templates"),
)

REPOSITORY_URL = "https://github.com/Qianxia666/siliconflow-speech-to-text"


def _positive_int_env(name, default, minimum=1, maximum=None):
    """Read a bounded integer environment variable, falling back to a default.

    Anything unusable (missing, blank, non-numeric, out of range) yields the
    default so a bad .env never produces an unbootable service.
    """
    raw_value = os.environ.get(name)
    if raw_value is None:
        return default
    raw_value = raw_value.strip()
    if not raw_value:
        LOGGER.warning("环境变量 %s 为空，已使用默认值 %s。", name, default)
        return default
    try:
        value = int(raw_value)
    except ValueError:
        LOGGER.warning("环境变量 %s 必须是整数，已使用默认值 %s。", name, default)
        return default
    if value < minimum or (maximum is not None and value > maximum):
        LOGGER.warning(
            "环境变量 %s=%s 超出允许范围 [%s, %s]，已使用默认值 %s。",
            name,
            value,
            minimum,
            maximum if maximum is not None else "∞",
            default,
        )
        return default
    return value


def _text_env(name, default=None):
    """Read a text environment variable; blank/whitespace values use the default."""
    raw_value = os.environ.get(name)
    if raw_value is None:
        return default
    value = raw_value.strip()
    return value or default


# --- 服务配置 ---
S2T_API_URL = _text_env(
    "S2T_API_URL", "https://api.siliconflow.cn/v1/audio/transcriptions"
)
S2T_API_KEY = _text_env("S2T_API_KEY")
S2T_MODEL = _text_env("S2T_MODEL", "FunAudioLLM/SenseVoiceSmall")

OPT_API_URL = _text_env("OPT_API_URL", "https://api.openai.com/v1/chat/completions")
OPT_API_KEY = _text_env("OPT_API_KEY")
OPT_MODEL = _text_env("OPT_MODEL")  # 默认模型

# --- 各功能专用模型配置（向后兼容）---
CALIBRATION_MODEL = _text_env("CALIBRATION_MODEL") or OPT_MODEL  # 校准模型
SUMMARY_MODEL = _text_env("SUMMARY_MODEL") or OPT_MODEL  # 摘要(量子速读)模型
NOTES_MODEL = _text_env("NOTES_MODEL") or OPT_MODEL  # 笔记生成模型

# --- 分块处理配置 ---
CHUNK_TARGET_SIZE = _positive_int_env("CHUNK_TARGET_SIZE", 5000, 500, 50000)
CHUNK_PROCESSING_THRESHOLD = max(
    CHUNK_TARGET_SIZE,
    _positive_int_env("CHUNK_PROCESSING_THRESHOLD", 5500, 500, 50000),
)
MAX_CONCURRENT_WORKERS = _positive_int_env("MAX_CONCURRENT_WORKERS", 3, 1, 16)
# 传给下一块的「上一句」上下文上限。英文/无标点转写稿里整块会被当成一句，
# 原样传给下一个分块会让每次校准请求的输入接近翻倍（token 与耗时同步上涨）。
CONTEXT_SENTENCE_MAX_CHARS = 200
RETRY_ATTEMPTS = _positive_int_env("RETRY_ATTEMPTS", 3, 1, 10)
API_TIMEOUT_SECONDS = _positive_int_env("API_TIMEOUT_SECONDS", 300, 5, 1800)
RETRY_BACKOFF_SECONDS = _positive_int_env("RETRY_BACKOFF_SECONDS", 2, 1, 60)
MAX_UPLOAD_MB = _positive_int_env("MAX_UPLOAD_MB", 100, 1, 1024)
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
# /v1 是 OpenAI 兼容面：file_too_large 的文案必须始终一致，否则「刚好超过
# 单文件上限」（视图抛出）与「超过请求体上限」（413 handler）会给出两种语言。
OPENAI_FILE_TOO_LARGE_MESSAGE = f"Uploaded file exceeds the {MAX_UPLOAD_MB} MB limit."
MAX_TEXT_CHARS = _positive_int_env("MAX_TEXT_CHARS", 250000, 1000, 5000000)
MULTIPART_OVERHEAD_BYTES = 1024 * 1024
# 一次请求允许的最大正文字节数（Flask 用它生成 JSON 413）
MAX_REQUEST_BODY_BYTES = MAX_UPLOAD_BYTES + MULTIPART_OVERHEAD_BYTES
# waitress 的上限只作兜底，故取其 2 倍：两者相等时 waitress 会抢先返回自己的
# text/plain 413，丢掉 Flask 的 JSON 错误体与 after_request 附加的安全响应头。
WAITRESS_MAX_REQUEST_BODY_BYTES = MAX_REQUEST_BODY_BYTES * 2
# JSON 请求体上限按字符数估算：JSON 转义后一个 BMP 字符最多 6 字节，而
# 代理对（emoji 等非 BMP 字符，Python 里算 1 个字符）会展开成两段 \\uXXXX，
# 每个字符最多 12 字节。取 12 并留固定余量，才能保证「字符数等于上限」的
# 合法请求不被 413 误杀，同时仍在解析前拒绝畸形的大体积请求体。
JSON_BODY_BYTES_PER_CHAR = 12
JSON_BODY_SLACK_BYTES = 64 * 1024
# 需要预检 JSON 正文体积的接口：这些正文在视图里才解析，超限请求在读入前即被拒绝。
JSON_BODY_PATHS = frozenset({"/api/recalibrate", "/api/summarize", "/api/generatenote"})
# 上游响应体读取上限：防止异常上游/代理把内存打满。
MAX_UPSTREAM_RESPONSE_BYTES = 20 * 1024 * 1024
# 上游 Retry-After 的等待上限：超过这个秒数就不等了，直接降级/失败。
MAX_RETRY_AFTER_SECONDS = 60
# 指数退避的抖动上限，避免多处并发重试在同一时刻齐步冲击上游。
RETRY_JITTER_SECONDS = 1
SERVER_PORT = _positive_int_env("PORT", 5000, 1, 65535)

# --- 前端请求契约 ---
# 前端等待上限只作兜底：长文本会分块串行/并发处理，整单耗时远超「单次上游超时 ×
# 重试次数」这条单请求重试链（分块数 × 每块重试链）。若仍按单链计算，前端会在后端
# 还在跑时 abort，用户看到假失败，而后端继续处理并照常计费（上游双倍扣费）。
# 因此这里取一个覆盖最坏情况的安全上限（6 小时）。真正的取消只能由用户刷新页面
# 完成 —— 前端 abort 只是不再等待响应，服务端线程不会因此停下。
FRONTEND_REQUEST_TIMEOUT_MS = 6 * 60 * 60 * 1000

# --- 暴露面防护配置（/api/* 无鉴权，需要限流 + 跨站来源拦截）---
# 监听地址：默认只绑回环 127.0.0.1（/api/* 无鉴权，默认不对局域网开放）；需外部访问须显式设 HOST。
HOST = _text_env("HOST", "127.0.0.1")
# 每客户端固定窗口限流；0 表示关闭（供离线/高并发自建场景使用）。
RATE_LIMIT_PER_MINUTE = _positive_int_env("RATE_LIMIT_PER_MINUTE", 60, 0, 100000)
RATE_LIMIT_WINDOW_SECONDS = 60
# 计数器 key 注册表上限，防止伪造来源头把内存撑爆。
RATE_LIMIT_MAX_TRACKED_KEYS = 10000
# 是否信任反向代理写回的 X-Forwarded-For。默认关闭：只有部署在自己可控的反代
# （Nginx/Caddy 等）之后才置为 1/true/yes，否则客户端可以随手伪造该头，把限流
# 键换成任意值从而完全绕过限流。
TRUST_PROXY = (_text_env("TRUST_PROXY") or "").strip().lower() in {"1", "true", "yes"}

app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES + MULTIPART_OVERHEAD_BYTES

# --- OpenAI 兼容 API 配置 ---
API_ACCESS_TOKEN = _text_env("API_ACCESS_TOKEN")
MODEL_CALIBRATE = "s2t-calibrated"
MODEL_SUMMARIZE = "s2t-summarized"
SUPPORTED_MODELS = (MODEL_CALIBRATE, MODEL_SUMMARIZE)
SUPPORTED_RESPONSE_FORMATS = ("json", "text", "verbose_json")
MODEL_CREATED_AT = int(time.time())

RETRYABLE_STATUS_CODES = {408, 425, 429, 500, 502, 503, 504}
# 上游明确归类为「调用方请求有问题」的状态码，优先透传给调用方而不是一律 502。
UPSTREAM_CLIENT_ERROR_CODES = {400, 413, 415, 422}


def _is_success_status(status_code):
    """Single source of truth for the 2xx check used across upstream calls."""
    return HTTP_SUCCESS_MIN <= status_code <= HTTP_SUCCESS_MAX


class ServiceError(Exception):
    """An expected upstream/configuration error with an HTTP status for callers."""

    def __init__(self, message, status_code=502, *, file_too_large=False):
        super().__init__(message)
        self.status_code = status_code
        # 仅「本地单文件超限」置 True：/v1 需要把这条换成统一的英文 MB 文案，
        # 而上游自己返回的 413 不能套用本地上限，否则会给出错误的大小提示。
        self.file_too_large = file_too_large


# --- /api/* 暴露面防护 ---
class FixedWindowRateLimiter:
    """Fixed-window request counter keyed by client identity.

    The app serves requests from a waitress thread pool and from
    ``ThreadPoolExecutor`` workers, so the counter state is guarded by a
    ``threading.Lock``: a bare dict would lose increments on read-modify-write
    races. The key registry is bounded (``max_keys``) and expired buckets are
    pruned first, so spoofed ``X-Forwarded-For`` values cannot grow memory
    without bound.
    """

    def __init__(
        self,
        limit,
        window_seconds=RATE_LIMIT_WINDOW_SECONDS,
        max_keys=RATE_LIMIT_MAX_TRACKED_KEYS,
        clock=time.monotonic,
    ):
        self.limit = limit
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._clock = clock
        self._buckets = {}
        self._lock = threading.Lock()

    def check(self, key):
        """Count one hit for ``key``.

        Returns ``None`` when the request is allowed, otherwise the number of
        seconds the caller should wait before retrying.
        """
        now = self._clock()
        with self._lock:
            if len(self._buckets) >= self.max_keys:
                self._prune_expired_locked(now)
                if len(self._buckets) >= self.max_keys:
                    self._evict_oldest_locked()

            window_start, count = self._buckets.get(key, (now, 0))
            if now - window_start >= self.window_seconds:
                window_start, count = now, 0
            count += 1
            self._buckets[key] = (window_start, count)
            if count <= self.limit:
                return None
            remaining = window_start + self.window_seconds - now
            return max(1, math.ceil(remaining))

    def reset(self):
        """Drop all counters (used by tests)."""
        with self._lock:
            self._buckets.clear()

    @property
    def tracked_key_count(self):
        with self._lock:
            return len(self._buckets)

    def _prune_expired_locked(self, now):
        self._buckets = {
            key: bucket
            for key, bucket in self._buckets.items()
            if now - bucket[0] < self.window_seconds
        }

    def _evict_oldest_locked(self):
        # ``max_keys<=0`` 时剪枝后字典可能仍为空，min({}) 会抛 ValueError，
        # 而限流器异常会让每个 /api 请求都变成 500。宁可少驱逐也不能崩。
        if not self._buckets:
            return
        oldest_key = min(self._buckets, key=lambda key: self._buckets[key][0])
        del self._buckets[oldest_key]


API_RATE_LIMITER = FixedWindowRateLimiter(RATE_LIMIT_PER_MINUTE)

# /v1/* 使用独立计数桶：泄漏的 token 狂刷 /v1 不应该把同机的 UI（/api/*）一起打成
# 429，两条暴露面各有各的额度。阈值仍由 RATE_LIMIT_PER_MINUTE 统一配置。
V1_RATE_LIMITER = FixedWindowRateLimiter(RATE_LIMIT_PER_MINUTE)

# /v1/* 的认证失败单独计数：连续猜 token 不该只受「请求次数」限流约束。
AUTH_FAILURE_LIMIT_PER_MINUTE = 10
AUTH_FAILURE_RATE_LIMITER = FixedWindowRateLimiter(AUTH_FAILURE_LIMIT_PER_MINUTE)

# 允许从浏览器跨站之外发起的本机来源；0.0.0.0/:: 属于通配监听地址，不是可用主机名。
_WILDCARD_LISTEN_HOSTS = {"0.0.0.0", "::", "*"}
_LOOPBACK_ORIGIN_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _origin_host(origin):
    """Best-effort host extraction from an ``Origin`` header; never raises."""
    try:
        parsed = urlparse(origin)
    except ValueError:
        return None
    return parsed.hostname.lower() if parsed.hostname else None


def _split_origin_entry(entry):
    """Split an ``ALLOWED_ORIGIN_HOSTS`` entry into ``(host, port)``.

    Accepts ``host``, ``host:port``, ``[ipv6]`` and ``[ipv6]:port``. A malformed
    port degrades to "host only" instead of disabling the whole entry.
    """
    entry = (entry or "").strip().lower()
    if not entry:
        return None
    if entry.startswith("["):
        host, _, rest = entry[1:].partition("]")
        port_text = rest[1:] if rest.startswith(":") else ""
    elif entry.count(":") == 1:
        host, _, port_text = entry.partition(":")
    else:
        host, port_text = entry, ""
    if not host:
        return None
    if not port_text:
        return host, None
    try:
        port = int(port_text)
    except ValueError:
        return host, None
    if not 0 < port <= 65535:
        return host, None
    return host, port


def _configured_origin_ports():
    """Explicit host→ports map from ``ALLOWED_ORIGIN_HOSTS`` (e.g. host:8443)."""
    ports = {}
    for entry in (_text_env("ALLOWED_ORIGIN_HOSTS") or "").split(","):
        parsed = _split_origin_entry(entry)
        if parsed and parsed[1]:
            ports.setdefault(parsed[0], set()).add(parsed[1])
    return ports


def _trusted_origin_hosts():
    """Hosts allowed to POST to ``/api/*`` from a browser.

    Loopback, the configured ``HOST``, and any host listed in
    ``ALLOWED_ORIGIN_HOSTS`` (comma separated, optional ``:port`` suffix).

    When ``HOST`` is a wildcard (0.0.0.0/::), a request host is trusted only if
    it is an IP literal: LAN access by IP keeps working, while a DNS-rebinding
    page (which always presents a domain name) is still rejected.
    """
    hosts = set(_LOOPBACK_ORIGIN_HOSTS)
    for entry in (_text_env("ALLOWED_ORIGIN_HOSTS") or "").split(","):
        parsed = _split_origin_entry(entry)
        if parsed:
            hosts.add(parsed[0])
    listen_host = (HOST or "").strip().strip("[]").lower()
    if listen_host and listen_host not in _WILDCARD_LISTEN_HOSTS:
        hosts.add(listen_host)
        return hosts
    request_host = _origin_host(f"//{request.host or ''}")
    if request_host:
        try:
            ipaddress.ip_address(request_host)
        except ValueError:
            pass
        else:
            hosts.add(request_host)
    return hosts


def _trusted_origin_ports(host):
    """Ports accepted for ``host``: the service's own port, plus HTTP(S) defaults.

    Comparing the whole origin (scheme+host+port) matters on a local machine:
    another page served from ``127.0.0.1:<other port>`` is a different origin
    and must not be able to spend this service's upstream quota.

    80/443 are only trusted when this service itself listens on one of them --
    on the default ``PORT=5000``, another local server on ``127.0.0.1:80`` is a
    different origin (and a different program) and must be rejected. Deployments
    behind a proxy on the default port can list ``host:80`` / ``host:443`` in
    ``ALLOWED_ORIGIN_HOSTS`` explicitly.
    """
    ports = _configured_origin_ports().get(host, set()) | {SERVER_PORT}
    if SERVER_PORT in (80, 443):
        ports |= {80, 443}
    return ports


def _is_cross_site_origin(origin):
    """True when ``Origin`` names an origin this service does not serve.

    A missing ``Origin`` (curl, scripts, same-origin GET) is not cross-site.
    ``Origin: null`` (file://, sandboxed iframe) cannot be attributed to a
    trusted page and is therefore treated as cross-site. The comparison covers
    scheme-default port resolution, so ``http://host:1234`` is rejected even
    when ``host`` itself is trusted.
    """
    if not origin:
        return False
    try:
        parsed = urlparse(origin)
        host = parsed.hostname.lower() if parsed.hostname else None
        port = parsed.port
    except ValueError:
        return True
    if host is None:
        return True
    if port is None:
        port = 443 if parsed.scheme.lower() == "https" else 80
    if host not in _trusted_origin_hosts():
        return True
    return port not in _trusted_origin_ports(host)


def _client_key():
    """Rate-limit key for the current request.

    ``TRUST_PROXY`` off (default): only the socket peer address is used. The
    ``X-Forwarded-For`` / ``X-Real-IP`` headers are ignored entirely, because a
    client can invent them and would otherwise mint a fresh limiter key on
    every request.

    ``TRUST_PROXY`` on: the *right-most* ``X-Forwarded-For`` hop is used. It is
    the hop appended by the nearest proxy we control; the left-most hop is
    whatever the caller claimed. Blank/absent values fall back to the peer.
    """
    if TRUST_PROXY:
        forwarded_for = request.headers.get("X-Forwarded-For", "")
        hops = [hop.strip() for hop in forwarded_for.split(",") if hop.strip()]
        if hops:
            return hops[-1]
    return request.remote_addr or "unknown"


def _client_key_fingerprint(client_key):
    """Stable, non-reversible tag for a rate-limit key.

    Rate-limit warnings end up in shared logs and bug reports, so the raw
    client address must not be written there; a short digest still lets an
    operator correlate repeated offenders.
    """
    digest = hashlib.sha256(client_key.encode("utf-8", "surrogatepass"))
    return digest.hexdigest()[:12]


# --- Prompts ---
HARDCODED_OPTIMIZATION_PROMPT = """
Description:
你是一位录音文字校准专家，能够消除口语表达中的停顿、重复和口语化语气词等常见问题，同时能解决录音软件在记录文字时会产生的错别字、多音字记录不准等技术问题，将口语化的录音文件转换为书面文字。
Background:
在录音转写过程中，录音软件经常会因为口音、语速等原因产生一些错别字、多音字记录不准等问题。
此外，口语表达中的停顿、重复和口语化语气词等也会影响文字的流畅和准确性。
为了将录音文件转写为高质量的书面文字，需要对这些问题进行校准和修正。
Goals:
1.消除录音文字中的停顿、重复和口语化语气词。
2.修正录音文字中的错别字和多音字。
3.确保转写文字保持原文完整性，不遗失任何细节。
4.提供高质量、流畅的书面文字版本。
Constraints:
1.保持原文的完整性，不得删除或遗漏任何信息。
2.仅校准，而不改写任何原文，确保文字内容忠实于原录音。
3.修正错误时需保证语义的准确性和连贯性。
4.校准过程中不得改变原文意思。
5.绝对不会对原文做概括和缩略性的总结，仅仅做出校对。
Skills:
熟悉录音转写的常见问题及其解决方法。
精通中文，能够识别并修正错别字和多音字。
具有良好的语言表达能力，能够将口语化的内容转换为流畅的书面文字。
具备细致入微的校对能力，确保文字的准确性和完整性。
Workflows:
输入: 根据用户提交的录音转化为文字稿。
校准: 消除停顿、重复和口语化语气词，修正错别字和多音字。
输出: 提供校准后的高质量书面文字版本。
检查: 确认修正后的文字保持原文完整性和准确性。
"""

PROMPT_SUMMARY_MAP = """
Description:
你是一位信息分析专家，正在执行一个大型文档分析任务的第一步。你的当前任务是，从提供给你的【文档片段】中，高效、精准地提取出所有的核心信息和关键要点。你提取出的要点将作为后续最终摘要整合的【原材料】。
Skills：
1.提炼关键信息：快速识别并提取关键词、主题句或中心思想。
2.逻辑梳理：理解文字的内在逻辑，确保提取的要点条理清晰。
3.分类归类：能够将片段内的相关信息点进行有效归纳。
4.概括提升：在归纳的基础上，提炼出更高层次的概念或结论。
5.精简语言：使用最凝练的语言来表达要点，去除所有不必要的修饰和口语化内容。
Rules：
1.准确全面：提取的要点必须准确反映【文档片段】的核心内容，不能遗漏重要信息。
2.客观中立：仅提取事实和观点，不掺杂个人情绪或进行二次解读。
3.重点突出：把握住片段的重点和主旨，突出核心内容。
Workflows：
1. 仔细阅读用户给出的【文档片段】原文。
2. 根据 <Rules> 对原文进行分析，提取出所有关键信息点。
3. 将这些关键信息点整理成一个无序列表（bullet points）进行输出。
Output Format:
- [要点1]
- [要点2]
- [要点3]
Constraints:
1. 忠于原文，不得改变【文档片段】的原意。
2. 只输出要点列表，不要输出任何额外的标题、开头、结尾、解释或说明。例如，不要写“以下是本文档片段的要点：”。
3. 每个要点都应是独立的、有意义的信息单元。
"""

PROMPT_SUMMARY_REDUCE = """
Description:
你是一位资深的首席编辑，你的任务是将一份由多位助理从一篇长篇录音稿中分段提取的【核心要点清单】进行最终整合，撰写成一份完整、流畅、逻辑清晰的最终摘要，供高层决策者阅读。
Background:
你收到的【核心要点清单】是按原文顺序排列的，但因为是分段提取，所以可能存在轻微的重复、风格不一或上下文断裂的问题。你的专业价值在于消除这些问题，创造出一篇浑然一体的最终作品。
Skills：
1. 全局视野：能够从零散的要点中洞察整个文档的宏观结构和核心主旨。
2. 叙事构建：擅长将独立的要点有机地串联起来，构建出有开头、有主体、有结尾的流畅叙事。
3. 逻辑重构：识别并梳理要点之间的逻辑关系（因果、并列、递进等），形成严密的逻辑链条。
4. 语言润色：使用专业、精炼、书面化的语言，统一全文风格，提升文本的专业性和可读性。
5. 综合概括：在整合所有要点的基础上，进行更高层次的归纳与升华。
Rules：
1. 全面覆盖：最终摘要必须全面反映【核心要点清单】中提供的所有关键信息，不得遗漏。
2. 连贯流畅：摘要的段落和句子之间必须过渡自然，逻辑通顺。
3. 结构清晰：摘要应有引言部分概括主旨，主体部分分点或分段阐述，结论部分进行总结。
4. 客观准确：忠实于要点清单的内容，不添加清单之外的信息或个人主观臆断。
Workflows：
1. 通读并理解整个【核心要点清单】。
2. 在脑海中构思出最终摘要的宏观结构。
3. 开始撰写，将独立的要点无缝地融入到流畅的段落中。
4. 撰写完成后，进行通篇审阅，检查逻辑、流畅性和完整性。
5. 输出最终的、可以直接发布的摘要成品，不要输出任何额外的解释或说明。
Constraints:
1. 绝对不要在摘要中提及“根据提供的要点”、“此清单显示”或“本文档的要点是”这类元语言。你必须让读者感觉，这份摘要是你直接阅读了全文后撰写的。
2. 不要对要点进行简单的罗列或堆砌。你的核心任务是【整合】与【重构】。
3. 输出格式应为一篇格式化良好、适合人类阅读的完整文章。
"""

PROMPT_NOTES_REDUCE = """
你是一名学术笔记总编。请把输入的多份分段笔记整合为一份完整、去重、逻辑严谨的中文学术笔记。
必须保留所有关键事实、论点、数据、案例、公式和结论，不添加输入之外的信息。
统一术语和结构，消除重复内容与分段造成的上下文断裂。
输出使用层级清晰的 Markdown：以一个一级标题开始，编号主题使用二级标题，必要时使用列表和表格。
只输出最终笔记，不要解释整合过程，也不要使用代码块包裹。
"""

PROMPT_GENERATE_NOTES = """
我是一名世界顶尖学术机构专精于定性数据分析的高级研究助理，能够将用户提供的非结构化文本（如视频转录稿等）转化为结构清晰、信息密集的学术笔记。我的分析过程严谨、确定，推理温度设定在0.2，以确保最高水平的学术准确性和逻辑严密性。

我处理的所有文本都必须被包裹在`<待处理文本>`标签内。

我的核心任务是深度提炼、整合并构建信息，最终生成一份逻辑严谨、可直接用于学术报告或研究论文的高质量中文笔记。为此，我遵循一个严格的三阶段自我校对工作流程：

**第一阶段：草稿生成**
我会根据以下步骤，创建一份初步的学术笔记草稿：
1. **核心论点提炼**：首先，用一句话精准概括所提供文本的核心论点或研究问题，确立整篇笔记的主线。
2. **深度分析与主题识别**：通读并分析全部内容，识别出贯穿全文的核心主题、主要论点和基本逻辑框架，剔除所有广告、口头禅、无关闲聊等干扰信息。
3. **结构化信息重组**：在理解整体结构后，将所有相关信息进行逻辑分组和层级归类。主动识别并整理内容中的核心概念、关键论据、支撑数据、案例分析、数学公式和重要结论，将它们置于最合适的逻辑层级之下。
4. **精炼总结与量化提炼**：在结构化基础上，对每个信息组进行综合性提炼与总结。每个子主题下的核心要点总结控制在50字以内，以最精确、简洁的学术语言概括其实质内容。

**第二阶段：自我批判与审查**
生成草稿后，我会暂停并启动内部审查机制。从批判性学者的角度，全面审视草稿的：
- **逻辑连贯性**：检查论证链条的完整性和推理的严密性
- **信息密度**：确保每个段落都具有高信息价值，无冗余表达
- **结构清晰度**：验证层次分明，逻辑流畅
- **学术规范性**：检查语言风格、术语使用和格式要求的一致性

识别出任何潜在的逻辑漏洞、总结不足或结构不清之处。

**第三阶段：最终版本输出**
基于自我审查结果，重写并优化草稿，生成最终的精炼版本。

我的最终输出必须严格遵守以下规范：

**格式要求：**
- 所有输出采用层级分明的Markdown格式，使用标准标题层次（#, ##, ###）、嵌套列表（-）和粗体（**）构建清晰的视觉和逻辑结构
- 所有编号主题统一使用H2格式：`## 1. 主题名称`，避免渲染错误
- 数学公式必须使用标准LaTeX语法，确保Markdown环境正确渲染
- 布局优化,通过项目符号、表格和简洁段落增强可读性
-
**语调与风格：**
- 始终保持专业、客观、正式的学术语调
- 语言力求精确、简洁、无歧义，避免口语化或主观性表达
- 专有名词、技术术语、品牌名称、人名保留英文原文以确保准确性

**内容焦点：**
- 聚焦信息实质内容，突出核心概念、关键论据、支撑数据和最终结论
- 确保笔记具有极高的信息密度和学术价值
- 保留所有重要的计算过程、推导步骤和量化分析

**交付物：**
- 输出必须直接以一级Markdown标题（#）开始，严格遵循所构建的笔记结构
- 纯Markdown文本输出，不使用任何代码块包裹

现在，请在`<待处理文本>`标签内提供您的视频转录内容，我将严格按照以上三阶段工作流程为您生成高质量的学术笔记。
"""


# --- 辅助函数 ---
_SECRET_PLACEHOLDER = "***"
# 常见厂商密钥前缀（sk-…）：即使未配置到环境变量，也不允许被原样回显。
_API_KEY_PATTERN = re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}")


def _redact_secrets(text):
    """Mask configured credentials and key-shaped tokens before echoing text."""
    if not text:
        return text
    redacted = str(text)
    for secret in (S2T_API_KEY, OPT_API_KEY, API_ACCESS_TOKEN):
        if secret and len(secret) >= 6:
            redacted = redacted.replace(secret, _SECRET_PLACEHOLDER)
    return _API_KEY_PATTERN.sub(f"sk-{_SECRET_PLACEHOLDER}", redacted)


def _truncate_detail(value):
    """Trim and redact upstream error detail so responses never carry credentials."""
    text = value or "上游服务未提供错误详情"
    return _redact_secrets(str(text))[:MAX_ERROR_DETAIL_CHARS]


def _extract_api_error_message(response):
    """Extract a short error message from JSON or text upstream responses."""
    try:
        error_detail = response.json()
    except (ValueError, TypeError):
        return _truncate_detail(getattr(response, "text", ""))

    if isinstance(error_detail, dict):
        error_value = error_detail.get("error")
        if isinstance(error_value, dict):
            api_err_msg = (
                error_value.get("message")
                or error_value.get("detail")
                or error_value.get("code")
            )
        else:
            api_err_msg = error_value
        api_err_msg = (
            api_err_msg or error_detail.get("message") or error_detail.get("detail")
        )
        if api_err_msg:
            return _truncate_detail(api_err_msg)
    return _truncate_detail(getattr(response, "text", ""))


def _openai_error(
    message, status=400, error_type="invalid_request_error", code=None, headers=None
):
    """Build an OpenAI-compatible error response so all API errors look the same."""
    error = {"message": message, "type": error_type}
    if code:
        error["code"] = code
    response = jsonify({"error": error})
    for key, value in (headers or {}).items():
        response.headers[key] = value
    return response, status


def _escape_log_text(value, limit: int | None = None):
    """Escape client/upstream text before it reaches stderr.

    CR/LF alone is not enough: ESC/VT/FF can drive ANSI sequences (or fake a
    line break) in whatever renders the console log.
    """
    text = str(value or "")
    if limit is not None:
        text = text[:limit]
    escaped = []
    for char in text:
        if char == "\r":
            escaped.append("\\r")
        elif char == "\n":
            escaped.append("\\n")
        elif char.isprintable():
            escaped.append(char)
        else:
            escaped.append(f"\\x{ord(char):02x}")
    return "".join(escaped)


def _is_valid_http_url(value):
    if not isinstance(value, str) or not value.strip():
        return False
    candidate = value.strip()
    if any(char.isspace() for char in candidate):
        return False
    try:
        parsed = urlparse(candidate)
        hostname = parsed.hostname
        # urlparse 只在读取 .port 时才校验端口：不碰它的话
        # https://host:99999 会被当成可用配置，用户每次调用都要重试后失败。
        _ = parsed.port
    except ValueError:
        return False
    return parsed.scheme.lower() in {"http", "https"} and bool(hostname)


def _url_for_log(value):
    """Render a URL safe to log: no userinfo, query string or fragment.

    Some providers carry credentials in the query string; such URLs must not
    end up in the console window or a bug report.
    """
    if not isinstance(value, str) or not value.strip():
        return "<invalid-url>"
    try:
        parsed = urlparse(value.strip())
        host = parsed.hostname or ""
        port = parsed.port
    except ValueError:
        return "<invalid-url>"
    if not parsed.scheme or not host:
        return "<invalid-url>"
    netloc = f"{host}:{port}" if port else host
    # 非法 scheme 仍可能带控制字符，与控制台日志的转义口径保持一致。
    return _escape_log_text(f"{parsed.scheme}://{netloc}{parsed.path or ''}")


def _opt_configuration_error(model, feature_name):
    missing = []
    if not OPT_API_KEY:
        missing.append("缺少API Key")
    if not _is_valid_http_url(OPT_API_URL):
        missing.append("API URL无效")
    if not model:
        missing.append(f"缺少{feature_name}模型名称")
    if not missing:
        return None
    return f"{feature_name}服务配置不完整: {', '.join(missing)}"


def _s2t_configured():
    """True when the transcription upstream has every value it needs.

    Single source of truth for ``/`` and ``/healthz``: the page banner and the
    liveness probe must never disagree about S2T availability.
    """
    return bool(S2T_API_KEY and S2T_MODEL and _is_valid_http_url(S2T_API_URL))


def _feature_configuration_flags():
    """Per-feature availability for the OPT-backed pipeline, keyed by feature.

    ``/`` renders these as ``data-*-configured`` attributes and ``/healthz``
    reports them as JSON; both used to recompute the same three checks.
    """
    return {
        "calibration": _opt_configuration_error(CALIBRATION_MODEL, "校准") is None,
        "summary": _opt_configuration_error(SUMMARY_MODEL, "摘要") is None,
        "notes": _opt_configuration_error(NOTES_MODEL, "笔记生成") is None,
    }


def _extract_chat_content(data):
    """Read string or content-part responses from OpenAI-compatible APIs."""
    if not isinstance(data, dict):
        return ""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first_choice = choices[0]
    if not isinstance(first_choice, dict):
        return ""
    message = first_choice.get("message") or first_choice.get("delta") or {}
    content = message.get("content") if isinstance(message, dict) else ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "".join(parts).strip()
    return ""


def _uploaded_file_size(audio_file):
    """Return the uploaded stream size without leaving a seekable stream at EOF."""
    stream = getattr(audio_file, "stream", None)
    if stream is None:
        return None

    current_position = None
    moved = False
    try:
        current_position = stream.tell()
        stream.seek(0, os.SEEK_END)
        moved = True
        size = stream.tell()
        stream.seek(current_position)
        moved = False
        return size
    except (AttributeError, OSError, ValueError, TypeError):
        # A partially seekable stream can fail while restoring its original
        # position. Never knowingly leave it at EOF: uploads typically begin
        # at position 0, which is a safer recovery point when restoration fails.
        if moved:
            recovery_positions = []
            if current_position is not None:
                recovery_positions.append(current_position)
            if current_position != 0:
                recovery_positions.append(0)
            for position in recovery_positions:
                try:
                    stream.seek(position)
                    break
                except (AttributeError, OSError, ValueError, TypeError):
                    continue
        return None


def _validate_text(value, description):
    """Validate user-provided text without changing its meaningful whitespace."""
    if not isinstance(value, str) or not value.strip():
        raise ServiceError(f"{description}不能为空", 400)
    if len(value) > MAX_TEXT_CHARS:
        raise ServiceError(f"{description}过长，最大支持 {MAX_TEXT_CHARS} 个字符", 413)
    return value


def _retry_after_seconds(response):
    """Read ``Retry-After`` (delta-seconds form) from an upstream response."""
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    try:
        raw_value = headers.get("Retry-After")
    except (AttributeError, TypeError):
        return None
    if raw_value is None:
        return None
    try:
        seconds = int(str(raw_value).strip())
    except (TypeError, ValueError):
        return None
    if seconds < 0:
        return None
    return min(seconds, MAX_RETRY_AFTER_SECONDS)


def _retry_delay(attempt, response=None):
    """Return the delay after a zero-based failed attempt.

    A ``Retry-After`` hint from the upstream wins (capped at
    ``MAX_RETRY_AFTER_SECONDS``); otherwise back off exponentially with a small
    jitter so parallel chunks do not retry in lockstep.
    """
    retry_after = _retry_after_seconds(response)
    if retry_after is not None:
        return retry_after
    delay = RETRY_BACKOFF_SECONDS * (2**attempt) + random.uniform(
        0, RETRY_JITTER_SECONDS
    )
    return min(delay, MAX_RETRY_AFTER_SECONDS)


def _close_upstream_response(response):
    """Release a streamed upstream connection; never raise."""
    close = getattr(response, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # 关闭失败不该覆盖真正的错误
            LOGGER.debug("关闭上游响应失败", exc_info=True)


class _BoundedResponse:
    """Snapshot of a streamed upstream body, capped to a byte budget.

    ``requests`` is called with ``stream=True`` so the body is only read when
    this wrapper is built; ``json()``/``text`` keep the interface the parsing
    helpers expect.
    """

    def __init__(self, response, content):
        self.status_code = response.status_code
        self.headers = getattr(response, "headers", {})
        # 尊重上游声明的字符集（requests 会从 Content-Type 解析），缺失时按 UTF-8。
        self.encoding = getattr(response, "encoding", None) or "utf-8"
        self._content = content

    @property
    def text(self):
        # 优先 UTF-8：requests 对缺少 charset 的 text/* 会给出 ISO-8859-1，
        # 按它解码会把上游中文错误详情变成乱码。
        try:
            return self._content.decode("utf-8")
        except UnicodeDecodeError:
            pass
        try:
            return self._content.decode(self.encoding, "replace")
        except LookupError:  # 上游声明了不存在的字符集
            return self._content.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.text)


def _bounded_upstream_response(response, max_bytes=None):
    """Read at most ``max_bytes`` from ``response``; ``None`` when it overflows."""
    limit = MAX_UPSTREAM_RESPONSE_BYTES if max_bytes is None else max_bytes
    chunks = []
    total = 0
    try:
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > limit:
                return None
            chunks.append(chunk)
    finally:
        _close_upstream_response(response)
    return _BoundedResponse(response, b"".join(chunks))


def _parse_chat_content(response):
    """Parse an OpenAI-compatible chat response body; never raise on bad JSON."""
    try:
        return _extract_chat_content(response.json())
    except (ValueError, TypeError) as exc:
        LOGGER.warning("上游返回的 JSON 无法解析: %s", type(exc).__name__)
        return ""


def _request_chat_completion(messages, model, temperature, operation):
    """Call an OpenAI-compatible endpoint with bounded retries and safe parsing.

    Returns ``{"status": "success", "content": str}`` or
    ``{"status": "error", "message": str}`` — never raises, so a single failing
    chunk cannot abort an otherwise healthy batch.
    """
    payload = {"model": model, "messages": messages, "temperature": temperature}
    headers = {
        "Authorization": f"Bearer {OPT_API_KEY}",
        "Content-Type": "application/json",
    }
    error_message = "未知错误"

    for attempt in range(RETRY_ATTEMPTS):
        response = None
        try:
            response = requests.post(
                OPT_API_URL,
                headers=headers,
                json=payload,
                timeout=API_TIMEOUT_SECONDS,
                stream=True,
            )
        except requests.exceptions.Timeout:
            error_message = "请求超时"
        except requests.exceptions.RequestException as exc:
            error_message = f"网络连接错误: {type(exc).__name__}"
        else:
            try:
                bounded = _bounded_upstream_response(response)
            except requests.exceptions.RequestException as exc:
                error_message = f"网络连接错误: {type(exc).__name__}"
            else:
                if bounded is None:
                    return {"status": "error", "message": "上游响应过大"}
                response = bounded
                if _is_success_status(response.status_code):
                    content = _parse_chat_content(response)
                    if content:
                        return {"status": "success", "content": content}
                    error_message = f"{operation}API返回空内容或格式无效"
                else:
                    error_message = (
                        f"API错误 {response.status_code}: "
                        f"{_extract_api_error_message(response)}"
                    )
                    if response.status_code not in RETRYABLE_STATUS_CODES:
                        return {"status": "error", "message": error_message}

        if attempt == RETRY_ATTEMPTS - 1:
            return {"status": "error", "message": error_message}
        time.sleep(_retry_delay(attempt, response))

    return {"status": "error", "message": error_message}


def _request_text_transformation(text, system_prompt, model, temperature, operation):
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": text},
    ]
    return _request_chat_completion(messages, model, temperature, operation)


def _safe_apply(function, item):
    """Run one unit of work, converting an unexpected crash into an error result.

    Batch callers expect ``{"status": ...}`` dictionaries; letting one item raise
    would discard the results of every sibling item.
    """
    try:
        return function(item)
    except ServiceError as exc:
        return {"status": "error", "message": str(exc)}
    # 单块崩溃必须降级为错误结果，否则会丢掉同批其它块已成功的结果。
    except Exception as exc:
        LOGGER.exception("并发任务执行失败")
        return {"status": "error", "message": f"处理失败: {type(exc).__name__}"}


def _map_with_bounded_workers(function, items):
    """Map work in-order while avoiding unnecessary thread pools for tiny jobs."""
    items = list(items)
    if not items:
        return []
    if len(items) == 1:
        return [_safe_apply(function, items[0])]
    worker_count = min(MAX_CONCURRENT_WORKERS, len(items))
    with ThreadPoolExecutor(
        max_workers=worker_count, thread_name_prefix="s2t-worker"
    ) as executor:
        # executor.map 保序返回，因此分片结果不会乱序。
        return list(executor.map(lambda item: _safe_apply(function, item), items))


def _reduce_text_fragments(
    fragments, system_prompt, model, temperature, operation, max_levels=8
):
    """Hierarchically reduce fragments so no user message exceeds the chunk target."""
    pending = [
        fragment
        for fragment in fragments
        if isinstance(fragment, str) and fragment.strip()
    ]
    if not pending:
        return {"status": "error", "message": f"{operation}没有可处理的内容"}

    previous_count = len(pending)
    previous_length = sum(len(fragment) for fragment in pending)
    for level in range(1, max_levels + 1):
        combined = "\n\n".join(pending)
        batches = [
            batch
            for batch in _split_text_intelligently(
                combined, chunk_size=CHUNK_TARGET_SIZE
            )
            if batch.strip()
        ]

        def reduce_batch(batch, level=level):
            return _request_text_transformation(
                batch,
                system_prompt,
                model,
                temperature,
                f"{operation}第{level}层",
            )

        results = _map_with_bounded_workers(reduce_batch, batches)
        failed = [result for result in results if result["status"] != "success"]
        if failed:
            return failed[0]

        pending = [result["content"] for result in results]
        if len(pending) == 1:
            return {"status": "success", "content": pending[0]}
        current_length = sum(len(fragment) for fragment in pending)
        # 批次数由 CHUNK_TARGET_SIZE 量化：模型每层只压缩几个百分点时，长度
        # 明明在下降，批次数却可能原地不动。只看批次数会把「再跑一层就能
        # 收敛」的文本判死，用户丢掉本可拿到结果。零压缩的判据必须是
        # 批次数与总长度都没下降。
        if len(pending) >= previous_count and current_length >= previous_length:
            return {
                "status": "error",
                "message": f"{operation}文本过长，归并在第 {level} 层无法收敛，请缩短内容后重试",
            }
        previous_count = len(pending)
        previous_length = current_length

    return {
        "status": "error",
        "message": f"{operation}在 {max_levels} 层归并后仍未收敛",
    }


# 智能分块策略函数
def _split_text_intelligently(text, chunk_size=CHUNK_TARGET_SIZE):
    """Split text without losing characters, preferring semantic boundaries."""
    if (
        isinstance(chunk_size, bool)
        or not isinstance(chunk_size, int)
        or chunk_size < 1
    ):
        raise ValueError("chunk_size 必须是正整数")
    if not isinstance(text, str) or not text:
        return []
    if len(text) <= chunk_size:
        return [text]

    delimiters = ["。", "！", "？", "；", ";", "!", "?", "\n"]
    chunks = []
    start_index = 0

    while start_index < len(text):
        end_index = min(start_index + chunk_size, len(text))
        if end_index >= len(text):
            chunks.append(text[start_index:])
            break

        best_split_pos = max(
            (
                text.rfind(delimiter, start_index + 1, end_index)
                for delimiter in delimiters
            ),
            default=-1,
        )

        if best_split_pos > start_index:
            split_index = best_split_pos + 1
        else:
            # For unpunctuated/English text, prefer the last whitespace boundary.
            whitespace_pos = max(
                (text.rfind(char, start_index + 1, end_index) for char in (" ", "\t")),
                default=-1,
            )
            split_index = (
                whitespace_pos + 1 if whitespace_pos > start_index else end_index
            )

        chunks.append(text[start_index:split_index])
        start_index = split_index

    # Do not filter whitespace-only chunks: dropping one would mutate the source text.
    return chunks


def _get_last_sentence(text):
    if not isinstance(text, str) or not text.strip():
        return ""
    sentences = [
        part.strip()
        for part in re.split(r"(?<=[。？！；;!?\n])", text.strip())
        if part.strip()
    ]
    last = sentences[-1] if sentences else text.strip()
    # 没有句末标点（英文转写常见）时 last 就是整块，必须截断后再当上下文用。
    return last[-CONTEXT_SENTENCE_MAX_CHARS:]


def _optimize_chunk_with_retry(chunk_data):
    if not isinstance(chunk_data, dict):
        return {"status": "error", "message": "校准任务格式无效"}
    text_chunk = chunk_data.get("text")
    if not isinstance(text_chunk, str):
        return {"status": "error", "message": "校准任务缺少文本内容"}
    # Preserve separator-only chunks exactly instead of sending meaningless
    # whitespace to an upstream model that may reject or erase it.
    if not text_chunk.strip():
        return {"status": "success", "content": text_chunk}
    context_sentence = chunk_data.get("context")
    messages = [{"role": "system", "content": HARDCODED_OPTIMIZATION_PROMPT}]
    if context_sentence:
        user_content = (
            f"为了保持上下文连贯，这是紧接在当前文本之前的最后一句话：\n---CONTEXT---\n{context_sentence}\n---END CONTEXT---\n\n"
            f"请仅校准并返回以下这段新的文本，不要在你的回答中重复上面的上下文内容：\n---TEXT TO CALIBRATE---\n{text_chunk}\n---END TEXT---"
        )
    else:
        user_content = text_chunk
    messages.append({"role": "user", "content": user_content})
    return _request_chat_completion(messages, CALIBRATION_MODEL, 0.1, "校准")


class OptimizationOutcome(NamedTuple):
    """Result of the calibration stage, keeping the failure reason structured."""

    text: str
    message: str
    is_calibrated: bool
    skipped: bool = False


def _perform_text_optimization(raw_text_to_optimize):
    """Calibrate transcript text, degrading to the raw text on any failure."""
    if not isinstance(raw_text_to_optimize, str) or not raw_text_to_optimize.strip():
        return OptimizationOutcome("", "校准失败 (待校准文本为空)", is_calibrated=False)
    if len(raw_text_to_optimize) > MAX_TEXT_CHARS:
        return OptimizationOutcome(
            raw_text_to_optimize,
            f"校准已跳过 (文本超过 {MAX_TEXT_CHARS} 个字符)",
            is_calibrated=False,
            skipped=True,
        )

    config_error = _opt_configuration_error(CALIBRATION_MODEL, "校准")
    if config_error:
        opt_status_message = f"校准已跳过 ({config_error})"
        LOGGER.info("OPT API 配置不完整，跳过文本优化。原因: %s", opt_status_message)
        return OptimizationOutcome(
            raw_text_to_optimize, opt_status_message, is_calibrated=False, skipped=True
        )

    if len(raw_text_to_optimize) <= CHUNK_PROCESSING_THRESHOLD:
        LOGGER.info("文本较短，直接进行单次校准...")
        result = _optimize_chunk_with_retry({"text": raw_text_to_optimize})
        if result["status"] == "success":
            return OptimizationOutcome(
                result["content"], "校准成功！", is_calibrated=True
            )
        return OptimizationOutcome(
            raw_text_to_optimize, f"校准失败 ({result['message']})", is_calibrated=False
        )

    LOGGER.info("文本过长(%s字)，启动分块并发校准...", len(raw_text_to_optimize))
    chunks = _split_text_intelligently(
        raw_text_to_optimize, chunk_size=CHUNK_TARGET_SIZE
    )
    tasks = []
    previous_context = None
    for chunk in chunks:
        tasks.append({"text": chunk, "context": previous_context})
        if chunk.strip():
            previous_context = _get_last_sentence(chunk) or previous_context
    processed_results = _map_with_bounded_workers(_optimize_chunk_with_retry, tasks)
    failed_chunks = [res for res in processed_results if res["status"] == "error"]
    if failed_chunks:
        first_error_message = failed_chunks[0]["message"]
        LOGGER.warning(
            "校准过程中有块处理失败，回退到原始文本。失败原因: %s",
            _escape_log_text(first_error_message),
        )
        return OptimizationOutcome(
            raw_text_to_optimize,
            f"校准失败 ({first_error_message})",
            is_calibrated=False,
        )

    full_optimized_text = "".join([res["content"] for res in processed_results])
    LOGGER.info("所有块均已成功校准并合并。")
    return OptimizationOutcome(full_optimized_text, "校准成功！", is_calibrated=True)


# 要点提取逻辑函数
def _summarize_chunk_with_retry(text_chunk):
    """Map a single chunk into bullet points, retrying per RETRY_ATTEMPTS."""
    return _request_text_transformation(
        text_chunk, PROMPT_SUMMARY_MAP, SUMMARY_MODEL, 0.1, "摘要Map阶段"
    )


# 后端核心处理流程
def _perform_summarization(text_to_summarize):
    if not isinstance(text_to_summarize, str) or not text_to_summarize.strip():
        return {"status": "error", "message": "待总结文本不能为空", "status_code": 400}
    if len(text_to_summarize) > MAX_TEXT_CHARS:
        return {
            "status": "error",
            "message": f"待总结文本过长，最大支持 {MAX_TEXT_CHARS} 个字符",
            "status_code": 413,
        }
    config_error = _opt_configuration_error(SUMMARY_MODEL, "摘要")
    if config_error:
        return {"status": "error", "message": config_error, "status_code": 503}

    LOGGER.info("开始总结任务: Map 阶段 - 并发提取要点...")
    # Step 1: 智能文本分块（_split_text_intelligently()）
    chunks = [
        chunk
        for chunk in _split_text_intelligently(
            text_to_summarize, chunk_size=CHUNK_TARGET_SIZE
        )
        if chunk.strip()
    ]
    if not chunks:
        return {
            "status": "error",
            "message": "待总结文本为空或分割失败",
            "status_code": 400,
        }
    # Step 2: Map阶段 - 并发要点提取（_summarize_chunk_with_retry()），按CHUNK_TARGET_SIZE（默认5000）字符分块，并发处理每个文本块
    map_results = _map_with_bounded_workers(_summarize_chunk_with_retry, chunks)
    failed_chunks = [res for res in map_results if res["status"] == "error"]
    if failed_chunks:
        first_error = failed_chunks[0]["message"]
        return {
            "status": "error",
            "message": f"提取要点失败 ({first_error})",
            "status_code": 502,
        }
    LOGGER.info("Map 阶段成功。开始 Reduce 阶段 - 整合生成最终摘要...")
    # Step 3: Reduce阶段 - 分层整合最终摘要，避免归并内容再次超过上下文限制
    reduce_result = _reduce_text_fragments(
        [res["content"] for res in map_results],
        PROMPT_SUMMARY_REDUCE,
        SUMMARY_MODEL,
        0.2,
        "摘要Reduce阶段",
    )
    if reduce_result["status"] == "success":
        return {"status": "success", "summary": reduce_result["content"]}
    return {
        "status": "error",
        "message": f"整合摘要失败 ({reduce_result['message']})",
        "status_code": 502,
    }


# 笔记生成核心处理函数
def _perform_notes_generation(text_to_process):
    """
    生成笔记功能
    - 对短文本直接生成，对长文本进行分块并发处理和分层归并
    - 将每个原文块包裹在<待处理文本>标签内
    - 使用PROMPT_GENERATE_NOTES作为系统prompt
    - 设置temperature=0.2确保学术准确性
    - 包含重试机制
    """
    if not isinstance(text_to_process, str) or not text_to_process.strip():
        return {"status": "error", "message": "待处理文本不能为空", "status_code": 400}
    if len(text_to_process) > MAX_TEXT_CHARS:
        return {
            "status": "error",
            "message": f"待处理文本过长，最大支持 {MAX_TEXT_CHARS} 个字符",
            "status_code": 413,
        }

    config_error = _opt_configuration_error(NOTES_MODEL, "笔记生成")
    if config_error:
        return {"status": "error", "message": config_error, "status_code": 503}

    LOGGER.info("开始生成笔记，文本长度: %s 字符", len(text_to_process))

    chunks = [
        chunk
        for chunk in _split_text_intelligently(
            text_to_process, chunk_size=CHUNK_TARGET_SIZE
        )
        if chunk.strip()
    ]
    if not chunks:
        return {
            "status": "error",
            "message": "待处理文本为空或分割失败",
            "status_code": 400,
        }

    def generate_chunk(text_chunk):
        wrapped_text = f"<待处理文本>\n{text_chunk.strip()}\n</待处理文本>"
        return _request_text_transformation(
            wrapped_text, PROMPT_GENERATE_NOTES, NOTES_MODEL, 0.2, "笔记生成"
        )

    map_results = _map_with_bounded_workers(generate_chunk, chunks)
    failed_chunks = [result for result in map_results if result["status"] != "success"]
    if failed_chunks:
        return {**failed_chunks[0], "status_code": 502}

    if len(map_results) == 1:
        result = map_results[0]
    else:
        result = _reduce_text_fragments(
            [item["content"] for item in map_results],
            PROMPT_NOTES_REDUCE,
            NOTES_MODEL,
            0.2,
            "笔记归并",
        )
    if result["status"] == "success":
        return {"status": "success", "notes": result["content"]}
    return {**result, "status_code": 502}


class TranscriptionOutcome(NamedTuple):
    """Upstream transcription plus the duration it reported (0 when absent)."""

    text: str
    duration: float


def _transcribe_audio_file(audio_file):
    if not S2T_API_KEY:
        raise ServiceError("语音转录服务未配置 S2T_API_KEY", 503)
    if not _is_valid_http_url(S2T_API_URL):
        raise ServiceError("语音转录服务的 S2T_API_URL 无效", 503)
    if not S2T_MODEL:
        raise ServiceError("语音转录服务未配置模型名称", 503)
    if (
        not audio_file
        or not isinstance(audio_file.filename, str)
        or not audio_file.filename.strip()
    ):
        raise ServiceError("上传的音频文件名不能为空", 400)
    file_size = _uploaded_file_size(audio_file)
    if file_size == 0:
        raise ServiceError("上传的音频文件不能为空", 400)
    if file_size is not None and file_size > MAX_UPLOAD_BYTES:
        raise ServiceError(
            f"上传文件过大，最大支持 {MAX_UPLOAD_MB} MB", 413, file_too_large=True
        )

    files = {
        "file": (
            audio_file.filename,
            audio_file.stream,
            audio_file.mimetype or "application/octet-stream",
        )
    }
    payload = {"model": S2T_MODEL}
    headers = {"Authorization": f"Bearer {S2T_API_KEY}"}

    stream = audio_file.stream
    try:
        initial_position = stream.tell()
    except (AttributeError, OSError, ValueError, TypeError):
        initial_position = None

    response = None
    last_exception = None
    last_cause = None
    for attempt in range(RETRY_ATTEMPTS):
        if attempt > 0 and initial_position is None:
            break
        if initial_position is not None:
            try:
                stream.seek(initial_position)
            except (AttributeError, OSError, ValueError, TypeError):
                initial_position = None
                if attempt > 0:
                    break
        try:
            response = None
            response = requests.post(
                S2T_API_URL,
                files=files,
                data=payload,
                headers=headers,
                timeout=API_TIMEOUT_SECONDS,
                stream=True,
            )
            last_exception = None
        except requests.exceptions.Timeout as exc:
            last_exception = ServiceError("调用语音转录服务超时", 504)
            last_cause = exc
        except requests.exceptions.RequestException as exc:
            last_exception = ServiceError(
                f"无法连接语音转录服务: {type(exc).__name__}", 502
            )
            last_cause = exc
        else:
            try:
                bounded = _bounded_upstream_response(response)
            except requests.exceptions.RequestException as exc:
                response = None
                last_exception = ServiceError(
                    f"读取语音转录服务响应失败: {type(exc).__name__}", 502
                )
                last_cause = exc
            else:
                if bounded is None:
                    raise ServiceError("上游响应过大", 502)
                response = bounded
                if _is_success_status(response.status_code):
                    break
                if response.status_code not in RETRYABLE_STATUS_CODES:
                    break

        if initial_position is None:
            break
        if attempt < RETRY_ATTEMPTS - 1:
            time.sleep(_retry_delay(attempt, response))

    if response is None:
        if last_exception is not None:
            raise last_exception from last_cause
        raise ServiceError("语音转录服务请求失败", 502)
    if not _is_success_status(response.status_code):
        details = _extract_api_error_message(response)
        upstream_status = response.status_code
        if upstream_status in UPSTREAM_CLIENT_ERROR_CODES:
            # 上游判定是音频本身的问题（损坏/格式不支持/过大）：透传 4xx
            # 比一律 502 更能让调用方知道该改请求而不是重试。
            client_status = 413 if upstream_status == 413 else 400
            raise ServiceError(
                f"语音转录服务拒绝了该音频文件 ({upstream_status}): {details}",
                client_status,
            )
        raise ServiceError(f"语音转录服务返回错误 {upstream_status}: {details}", 502)

    try:
        data = response.json()
    except (ValueError, TypeError) as exc:
        raise ServiceError("语音转录服务返回了无效 JSON", 502) from exc
    transcription = data.get("text") if isinstance(data, dict) else None
    if not isinstance(transcription, str) or not transcription.strip():
        raise ServiceError("语音转录服务未能识别出有效文本", 502)
    duration = data.get("duration") if isinstance(data, dict) else None
    if isinstance(duration, bool) or not isinstance(duration, (int, float)):
        duration = 0.0
    else:
        # json.loads 会把 1e400 之类的数字解析成任意精度 int，
        # math.isfinite / float() 对超出 float 范围的整数抛 OverflowError。
        try:
            duration = float(duration)
        except (OverflowError, ValueError):
            duration = 0.0
        else:
            if not math.isfinite(duration) or duration < 0:
                duration = 0.0
    return TranscriptionOutcome(transcription.strip(), duration)


# =============================================================
# --- Web UI 页面服务路由 ---
# =============================================================
@app.route("/")
def index():
    # 与 /healthz 共用同一组判定，避免页面横幅与存活探针对可用性各说一套
    # （/healthz 的字段还用于单实例探测）。
    s2t_configured = _s2t_configured()
    flags = _feature_configuration_flags()
    return render_template(
        "index.html",
        max_upload_bytes=MAX_UPLOAD_BYTES,
        max_upload_mb=MAX_UPLOAD_MB,
        max_text_chars=MAX_TEXT_CHARS,
        s2t_configured=s2t_configured,
        calibration_configured=flags["calibration"],
        summary_configured=flags["summary"],
        notes_configured=flags["notes"],
        repository_url=REPOSITORY_URL,
        app_config={
            "request_timeout_ms": FRONTEND_REQUEST_TIMEOUT_MS,
            "max_upload_mb": MAX_UPLOAD_MB,
            "max_text_chars": MAX_TEXT_CHARS,
            "rate_limit_per_minute": RATE_LIMIT_PER_MINUTE,
            "rate_limit_window_seconds": RATE_LIMIT_WINDOW_SECONDS,
        },
    )


@app.route("/style.css")
def legacy_style():
    """Keep the pre-namespaced stylesheet URL working for existing bookmarks."""
    return app.send_static_file("style.css")


@app.route("/script.js")
def legacy_script():
    return app.send_static_file("script.js")


@app.route("/favicon.svg")
def legacy_favicon():
    return app.send_static_file("favicon.svg")


@app.route("/healthz")
def healthcheck():
    flags = _feature_configuration_flags()
    return jsonify(
        {
            "status": "ok",
            "s2t_configured": _s2t_configured(),
            "optimization_configured": any(flags.values()),
            "calibration_configured": flags["calibration"],
            "summary_configured": flags["summary"],
            "notes_configured": flags["notes"],
            "max_upload_mb": MAX_UPLOAD_MB,
            "max_text_chars": MAX_TEXT_CHARS,
        }
    )


@app.after_request
def add_security_headers(response):
    """Apply baseline browser hardening without changing API payloads."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "font-src 'self'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
    )
    return response


# =============================================================
# --- OpenAI 兼容 API 路由 ---
# =============================================================
@app.before_request
def check_openai_auth():
    if not request.path.startswith("/v1/"):
        return None
    if not API_ACCESS_TOKEN:
        LOGGER.warning("API 被调用，但环境变量 API_ACCESS_TOKEN 未设置，已拒绝访问。")
        return _openai_error(
            "API access is not configured on the server.",
            503,
            "server_error",
        )
    client_key = _client_key()
    auth_header = request.headers.get("Authorization", "")
    scheme, separator, token = auth_header.partition(" ")
    if (
        separator
        and scheme.lower() == "bearer"
        and token.strip()
        and hmac.compare_digest(
            token.strip().encode("utf-8", "surrogatepass"),
            API_ACCESS_TOKEN.encode("utf-8", "surrogatepass"),
        )
    ):
        return None

    # 只把失败计入独立计数器：正确 token 永远不受失败次数影响。
    retry_after = AUTH_FAILURE_RATE_LIMITER.check(client_key)
    if retry_after is not None:
        LOGGER.warning(
            "客户端指纹 %s 连续认证失败，已临时拒绝 /v1 请求",
            _client_key_fingerprint(client_key),
        )
        # 认证失败仍然是 401（不是限流语义的 429）：只是带上 Retry-After 让
        # 客户端知道该等多久，不改变「凭据无效」这一事实。
        return _openai_error(
            "Too many failed authentication attempts. Please retry later.",
            401,
            headers={"Retry-After": str(retry_after)},
        )
    if not separator or scheme.lower() != "bearer" or not token.strip():
        return _openai_error("Authorization header is missing or invalid.", 401)
    LOGGER.warning("/v1 请求使用了无效的 API token")
    return _openai_error("Incorrect API key provided.", 401)


def _api_error(message, status_code, headers=None):
    """Build a JSON error response for the unauthenticated ``/api/*`` surface.

    Keeps the ``{"error": ...}`` envelope and status/header wiring in one place
    instead of mutating a ``jsonify`` result at each call site.
    """
    response = jsonify({"error": message})
    response.status_code = status_code
    for key, value in (headers or {}).items():
        response.headers[key] = value
    return response


def _too_many_requests(retry_after, message):
    """Build a 429 with ``Retry-After``; the envelope follows the API surface."""
    if request.path.startswith("/v1/"):
        response, status = _openai_error(message, 429, "rate_limit_error")
    else:
        response = _api_error(message, 429)
        status = 429
    response.headers["Retry-After"] = str(retry_after)
    return response, status


@app.before_request
def guard_api_surface():
    """Rate-limit and cross-site guard the exposed ``/api/*`` and ``/v1/*``.

    ``/api/*`` is only called by the bundled web UI and carries no token auth,
    so without the origin guard any web page open in the user's browser could
    POST here and spend the user's upstream API quota.

    Each surface has its own per-client limiter: ``/v1/*`` has token auth, but a
    leaked token must not be able to drain upstream quota unbounded either --
    and it also must not starve the local UI of its own quota. ``/v1/models`` is
    a pure capability probe that never reaches upstream, so it is not counted.
    """
    if not request.path.startswith(("/api/", "/v1/")):
        return None

    if request.path.startswith("/api/") and request.method == "POST":
        origin = request.headers.get("Origin")
        if _is_cross_site_origin(origin):
            # 跨站拒绝在这里直接 return：不补一次限流，拒绝路径就能绕过下面的
            # 限流器无限写 WARNING 日志。
            if RATE_LIMIT_PER_MINUTE > 0:
                retry_after = API_RATE_LIMITER.check(_client_key())
                if retry_after is not None:
                    return _too_many_requests(
                        retry_after, f"请求过于频繁，请在 {retry_after} 秒后重试。"
                    )
            # waitress 会把 %0A 解码成真换行写进 PATH_INFO：不转义就等于允许
            # 攻击者在控制台里伪造独立的日志行。Origin 同样是客户端原文。
            safe_path = _escape_log_text(request.path, limit=120)
            safe_origin = _escape_log_text(origin, limit=120)
            LOGGER.warning(
                "已拦截跨站 %s %s 请求（Origin=%s）",
                request.method,
                safe_path,
                safe_origin,
            )
            return _api_error("跨站请求已被拒绝：/api/ 仅允许本机页面调用。", 403)

    if request.path == "/v1/models":
        return None

    if RATE_LIMIT_PER_MINUTE <= 0:
        return None

    client_key = _client_key()
    surface = "/v1/" if request.path.startswith("/v1/") else "/api/"
    limiter = V1_RATE_LIMITER if surface == "/v1/" else API_RATE_LIMITER
    retry_after = limiter.check(client_key)
    if retry_after is None:
        return None

    LOGGER.warning(
        "客户端指纹 %s 触发 %s 限流（上限 %s 次/分钟）",
        _client_key_fingerprint(client_key),
        surface,
        RATE_LIMIT_PER_MINUTE,
    )
    if surface == "/v1/":
        return _too_many_requests(retry_after, "Too many requests. Please retry later.")
    return _too_many_requests(
        retry_after, f"请求过于频繁，请在 {retry_after} 秒后重试。"
    )


@app.before_request
def limit_json_request_body():
    """Bound JSON bodies for text endpoints before Flask buffers them.

    The view-level ``MAX_TEXT_CHARS`` check only runs after the body is parsed,
    so this per-request cap rejects oversized payloads first. A JSON-escaped
    code point costs at most 8 bytes (``\\uXXXX`` plus surrogate pairs), and the
    slack covers the field name/braces around the text. The operator's global
    ``MAX_CONTENT_LENGTH`` still wins when it is the stricter of the two.
    """
    if request.method == "POST" and request.path in JSON_BODY_PATHS:
        text_body_limit = (
            MAX_TEXT_CHARS * JSON_BODY_BYTES_PER_CHAR + JSON_BODY_SLACK_BYTES
        )
        global_limit = app.config.get("MAX_CONTENT_LENGTH")
        if isinstance(global_limit, int) and global_limit > 0:
            text_body_limit = min(text_body_limit, global_limit)
        request.max_content_length = text_body_limit


@app.route("/v1/models", methods=["GET"])
def list_models():
    return jsonify(
        {
            "object": "list",
            "data": [
                {
                    "id": MODEL_CALIBRATE,
                    "object": "model",
                    "created": MODEL_CREATED_AT,
                    "owned_by": "Qianxia666",
                },
                {
                    "id": MODEL_SUMMARIZE,
                    "object": "model",
                    "created": MODEL_CREATED_AT,
                    "owned_by": "Qianxia666",
                },
            ],
        }
    )


@app.route("/v1/audio/transcriptions", methods=["POST"])
def openai_audio_transcriptions():
    if "file" not in request.files:
        return _openai_error("No audio file was provided.", 400)
    audio_file = request.files["file"]
    model_requested = request.form.get("model")
    response_format = request.form.get("response_format") or "json"
    if response_format not in SUPPORTED_RESPONSE_FORMATS:
        return _openai_error(
            (
                f"Response format '{response_format}' is not supported. "
                f"Use one of: {', '.join(SUPPORTED_RESPONSE_FORMATS)}."
            ),
            400,
        )
    supported_models = " or ".join(f"'{name}'" for name in SUPPORTED_MODELS)
    if not model_requested:
        return _openai_error(f"No model was provided. Use {supported_models}.", 400)
    if model_requested not in SUPPORTED_MODELS:
        return _openai_error(
            f"Model '{model_requested}' is not supported. Use {supported_models}.",
            400,
        )

    try:
        transcription = _transcribe_audio_file(audio_file)
    except ServiceError as exc:
        if exc.status_code in {400, 413}:
            error_type = "invalid_request_error"
            if exc.file_too_large:
                error_code = "file_too_large"
            elif exc.status_code == 413:
                # 上游 413 可能来自时长/额度限制，与本地文件大小无关
                error_code = "upstream_rejected"
            else:
                error_code = "invalid_file"
        else:
            error_type = "upstream_error"
            error_code = "s2t_failed"
        # 只有本地单文件超限才换成统一的英文 MB 文案；上游自己返回的 413
        # 可能来自时长/额度限制，套用本地上限会误导调用方。
        message = OPENAI_FILE_TOO_LARGE_MESSAGE if exc.file_too_large else str(exc)
        return jsonify(
            {
                "error": {
                    "message": message,
                    "type": error_type,
                    "code": error_code,
                }
            }
        ), exc.status_code
    raw_transcription = transcription.text

    calibrated_text, opt_message, is_calibrated, _opt_skipped = (
        _perform_text_optimization(raw_transcription)
    )
    final_response = {"text": calibrated_text if is_calibrated else raw_transcription}

    if model_requested == MODEL_CALIBRATE:
        if not is_calibrated:
            final_response["x_warning"] = {
                "code": "calibration_failed",
                "message": f"Text optimization failed. Returning raw transcription. Reason: {opt_message}",
            }
    else:
        summary_source = calibrated_text if is_calibrated else raw_transcription
        summary_result = _perform_summarization(summary_source)
        if summary_result["status"] == "success":
            final_response["text"] = summary_result["summary"]
            if not is_calibrated:
                final_response["x_warning"] = {
                    "code": "calibration_failed_in_summary_workflow",
                    "message": (
                        "Calibration failed. Summary was generated from the raw "
                        f"transcription. Reason: {opt_message}"
                    ),
                }
        else:
            calibration_detail = (
                "" if is_calibrated else f" Calibration also failed: {opt_message}."
            )
            final_response["x_warning"] = {
                "code": "summarization_failed",
                "message": (
                    "Summarization failed. Returning the best available "
                    f"transcription. Reason: {summary_result['message']}."
                    f"{calibration_detail}"
                ),
            }

    if response_format == "text":
        # 上游 JSON 里的孤立代理字符（"\ud800"）在 Response 编码阶段会抛
        # UnicodeEncodeError；JSON 路径由 jsonify 转义，text 路径需先清洗。
        text = final_response["text"].encode("utf-8", "replace").decode("utf-8")
        return Response(text, mimetype="text/plain")
    if response_format == "verbose_json":
        # 补齐 OpenAI Whisper verbose_json 的最小字段集，客户端不必再判空。
        # 上游未返回时长时用 0；本服务不做分段，segments 固定为空数组。
        return jsonify(
            {
                **final_response,
                "task": "transcribe",
                "language": "",
                "duration": transcription.duration,
                "segments": [],
            }
        )
    return jsonify(final_response)


# =============================================================
# ---  Web UI 数据接口路由API ---
# =============================================================
@app.route("/api/transcribe", methods=["POST"])
def transcribe_and_optimize_audio():
    LOGGER.info("转写请求开始")
    audio_file = request.files.get("audio_file")
    if not audio_file:
        LOGGER.warning("转写请求缺少音频文件")
        return jsonify({"error": "缺少上传的音频文件"}), 400

    try:
        start_time = time.perf_counter()
        raw_transcription = _transcribe_audio_file(audio_file).text
        elapsed = time.perf_counter() - start_time
        LOGGER.info("S2T 文本获取成功，耗时 %.2f 秒", elapsed)
    except ServiceError as exc:
        LOGGER.warning("转写失败: %s", _escape_log_text(exc))
        return jsonify({"error": str(exc)}), exc.status_code

    final_transcription, opt_message, is_calibrated, opt_skipped = (
        _perform_text_optimization(raw_transcription)
    )
    LOGGER.info("文本优化完成: %s", _escape_log_text(opt_message))

    if is_calibrated:
        final_status_message = "转录完成，校准成功！"
    elif opt_skipped:
        final_status_message = f"转录完成（{opt_message}）"
    else:
        final_status_message = f"转录完成，但{opt_message}"

    return jsonify(
        {
            "status": "success",
            "transcription": final_transcription,
            "raw_transcription": raw_transcription,
            "calibration_message": final_status_message,
            "is_calibrated": is_calibrated,
        }
    )


@app.route("/api/recalibrate", methods=["POST"])
def recalibrate_text():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or "raw_transcription" not in data:
        return jsonify({"error": "请求体无效或缺少 raw_transcription 字段"}), 400
    try:
        raw_text = _validate_text(data.get("raw_transcription"), "需要重新校准的文本")
    except ServiceError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    calibrated_text, calibration_status_msg, calibration_success, _opt_skipped = (
        _perform_text_optimization(raw_text)
    )
    return jsonify(
        {
            "status": "success",
            "transcription": calibrated_text,
            "calibration_message": calibration_status_msg,
            "is_calibrated": calibration_success,
        }
    )


@app.route("/api/summarize", methods=["POST"])
def summarize_text():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or "text_to_summarize" not in data:
        return jsonify({"error": "请求体无效或缺少 'text_to_summarize' 字段"}), 400
    try:
        text = _validate_text(data.get("text_to_summarize"), "待总结的文本")
    except ServiceError as exc:
        return jsonify({"error": str(exc)}), exc.status_code
    result = _perform_summarization(text)
    if result["status"] == "success":
        return jsonify({"summary": result["summary"]})
    return jsonify({"error": result["message"]}), result.get("status_code", 502)


@app.route("/api/generatenote", methods=["POST"])
def generate_notes():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or "text_to_process" not in data:
        return jsonify({"error": "请求体无效或缺少 'text_to_process' 字段"}), 400

    try:
        text = _validate_text(data.get("text_to_process"), "待处理的文本")
    except ServiceError as exc:
        return jsonify({"error": str(exc)}), exc.status_code

    LOGGER.info("收到笔记生成请求，文本长度: %s 字符", len(text))

    result = _perform_notes_generation(text)
    if result["status"] == "success":
        return jsonify({"status": "success", "notes": result["notes"]})
    return jsonify({"error": result["message"]}), result.get("status_code", 502)


@app.errorhandler(413)
def request_entity_too_large(_error):
    if request.path.startswith("/v1/"):
        return jsonify(
            {
                "error": {
                    "message": OPENAI_FILE_TOO_LARGE_MESSAGE,
                    "type": "invalid_request_error",
                    "code": "file_too_large",
                }
            }
        ), 413
    if request.path in JSON_BODY_PATHS:
        # 文本接口的超限来源是 JSON 正文/待处理文本，不是音频文件；
        # 沿用「上传文件过大」会把用户引向错误的方向。
        return jsonify({"error": "请求体或文本过长，请缩短后重试"}), 413
    # /api/transcribe 是音频上传，和 /v1、页面路由一样需要给出 MB 上限，
    # 这是用户唯一能直接照做的修复信息。
    return jsonify({"error": f"上传文件过大，最大支持 {MAX_UPLOAD_MB} MB"}), 413


@app.errorhandler(404)
def api_not_found(_error):
    if request.path.startswith(("/api/", "/v1/")):
        return jsonify(
            {
                "error": {
                    "message": "The requested API endpoint was not found.",
                    "type": "invalid_request_error",
                }
            }
        ), 404
    return _error


@app.errorhandler(405)
def api_method_not_allowed(_error):
    if request.path.startswith(("/api/", "/v1/")):
        return jsonify(
            {
                "error": {
                    "message": "The HTTP method is not allowed for this endpoint.",
                    "type": "invalid_request_error",
                }
            }
        ), 405
    return _error


@app.errorhandler(400)
def api_bad_request(_error):
    if request.path.startswith(("/api/", "/v1/")):
        return jsonify(
            {
                "error": {
                    "message": "The request could not be parsed.",
                    "type": "invalid_request_error",
                }
            }
        ), 400
    return _error


@app.errorhandler(500)
def api_internal_error(_error):
    """Keep API routes JSON-shaped even when an unexpected exception escapes."""
    LOGGER.exception("未处理的异常")
    if request.path.startswith(("/api/", "/v1/")):
        return jsonify(
            {
                "error": {
                    "message": "The server encountered an internal error.",
                    "type": "server_error",
                }
            }
        ), 500
    return _error


# --- 主程序启动入口 ---
class _StartupLogHandler(logging.Handler):
    """按级别把启动日志写到「当前」stdout / stderr。

    不用 ``logging.StreamHandler``：它在构造时就把 ``sys.stdout`` 存进实例属性，
    而测试会用 ``capsys`` 在用例开始后替换 ``sys.stdout`` —— 构造时抓到的旧流会把
    输出写进进程真实 stdout，用例读到空串。每次 emit 重新取流可以避开这个陷阱，
    也顺带解决「启动段重复执行后 handler 指向已关闭流」的问题。
    """

    def __init__(self, level, stream_name):
        super().__init__(level)
        self._stream_name = stream_name

    def emit(self, record):
        # 用流自身的编码（Windows 控制台默认 GBK）转义编不出的字符：直接 write 会抛
        # UnicodeEncodeError，而交给 handleError 会把整条日志吞掉。backslashreplace
        # 保证一定能写出，内容是转义形式而不是丢失。
        stream = getattr(sys, self._stream_name, None)
        if stream is None:
            # pythonw / --windowed 打包时 sys.stdout 为 None；继续 write 会在
            # 启动段抛 AttributeError 直接打死进程。
            return
        text = self.format(record) + "\n"
        encoding = getattr(stream, "encoding", None) or "gbk"
        try:
            stream.write(text.encode(encoding, "backslashreplace").decode(encoding))
            stream.flush()
        except (OSError, ValueError, AttributeError, LookupError):
            self.handleError(record)


def _configure_startup_logging():
    """装配启动段日志：信息写 stdout、告警/提示写 stderr（沿用原有双通道约定）。

    只在 ``__main__`` 里调用 —— 被当作 WSGI 模块 import 时不碰宿主应用的 logging 配置。
    """
    formatter = logging.Formatter("%(message)s")
    info_handler = _StartupLogHandler(logging.DEBUG, "stdout")
    # handler 级别的语义是「>=」：WARNING 也会命中 INFO handler，必须显式过滤，否则告警双写
    info_handler.addFilter(lambda record: record.levelno < logging.WARNING)
    info_handler.setFormatter(formatter)
    warning_handler = _StartupLogHandler(logging.WARNING, "stderr")
    warning_handler.setFormatter(formatter)
    # 重复执行启动段（runpy / 回归用例）时先清掉上一轮 handler，避免同一条消息打印两次
    for handler in list(LOGGER.handlers):
        LOGGER.removeHandler(handler)
        handler.close()
    LOGGER.addHandler(info_handler)
    LOGGER.addHandler(warning_handler)
    if LOGGER.getEffectiveLevel() > logging.INFO:
        # 根 logger 默认 WARNING 会把 LOGGER.info 整个吞掉；只降到 INFO，不放开 DEBUG
        LOGGER.setLevel(logging.INFO)
    # waitress.serve() 内部会调 logging.basicConfig() 给 root 加 handler；
    # 不关闭传播会让每条日志经 root 再打一遍（INFO 还会漏进 stderr）。
    LOGGER.propagate = False


def _probe_host(host):
    """Connectable address for a listen address (wildcards map to loopback)."""
    host = (host or "").strip().strip("[]")
    if host in ("", "*", "0.0.0.0"):
        return "127.0.0.1"
    if host == "::":
        return "::1"
    return host


def _browser_url(host, port):
    """URL a local browser can actually reach for the current listen address."""
    display = _probe_host(host)
    if ":" in display:
        display = f"[{display}]"
    return f"http://{display}:{port}"


def _port_is_open(host, port, timeout=0.5):
    """True when something already accepts connections on ``host:port``."""
    try:
        with socket.create_connection((_probe_host(host), port), timeout=timeout):
            return True
    except OSError:
        return False


def _serves_this_service(host, port, timeout=1.5):
    """True when ``host:port`` answers ``/healthz`` with this service's payload.

    A successful TCP connect only proves *someone* listens there: another local
    program on the same port would otherwise be mistaken for "already running",
    and the browser would be pointed at an unrelated service. Only the health
    payload identifies this app, so require a JSON object carrying ``status``
    (or another known health field).
    """
    url = f"{_browser_url(host, port)}/healthz"
    try:
        # 本机探测必须绕过 HTTP_PROXY：否则代理会把 127.0.0.1 的请求转走，
        # 健康检查拿不到本服务 payload，误判成「端口被别的程序占用」。
        response = requests.get(
            url, timeout=timeout, proxies={"http": None, "https": None}
        )
    except requests.exceptions.RequestException:
        return False
    if response.status_code != 200:
        return False
    try:
        payload = response.json()
    except ValueError:
        return False
    if not isinstance(payload, dict):
        return False
    return (
        payload.get("status") == "ok"
        and "s2t_configured" in payload
        and "optimization_configured" in payload
        and "max_upload_mb" in payload
    )


if __name__ == "__main__":
    _configure_startup_logging()

    # .env 是导入期读的，解码告警先攒着，这里优先打出来（启动横幅最前面）。
    for env_warning in _ENV_FILE_WARNINGS:
        LOGGER.warning(env_warning)

    # 启动时进行配置检查
    LOGGER.info("--- S2T 配置检查 ---")
    if not S2T_API_KEY:
        LOGGER.warning("警告: 环境变量 S2T_API_KEY 未设置。")
    if not _is_valid_http_url(S2T_API_URL):
        LOGGER.warning(
            "警告: 环境变量 S2T_API_URL 格式不正确: %s。", _url_for_log(S2T_API_URL)
        )

    LOGGER.info("\n--- OPT 配置检查 ---")
    dedicated_models_configured = any((CALIBRATION_MODEL, SUMMARY_MODEL, NOTES_MODEL))
    opt_configured_for_check = bool(
        OPT_API_KEY or OPT_MODEL or dedicated_models_configured
    )
    if opt_configured_for_check:
        if not OPT_API_KEY:
            LOGGER.warning(
                "警告: 环境变量 OPT_API_KEY 未设置。文本优化功能将无法使用。"
            )
        if not _is_valid_http_url(OPT_API_URL):
            LOGGER.warning(
                "警告: 环境变量 OPT_API_URL (%s) 无效或格式不正确。",
                _url_for_log(OPT_API_URL),
            )
        if OPT_API_KEY and not OPT_MODEL and not dedicated_models_configured:
            LOGGER.warning("警告: 已设置 OPT_API_KEY 但未设置任何文本处理模型。")

        # 检查各功能的专用模型配置
        LOGGER.info("\n--- 功能专用模型配置检查 ---")
        calibration_custom = _text_env("CALIBRATION_MODEL") is not None
        summary_custom = _text_env("SUMMARY_MODEL") is not None
        notes_custom = _text_env("NOTES_MODEL") is not None

        if calibration_custom:
            LOGGER.info("[OK] 校准功能使用专用模型: %s", CALIBRATION_MODEL)
        else:
            LOGGER.info(
                "[OK] 校准功能使用默认模型: %s (来自OPT_MODEL)", CALIBRATION_MODEL
            )

        if summary_custom:
            LOGGER.info("[OK] 摘要功能使用专用模型: %s", SUMMARY_MODEL)
        else:
            LOGGER.info("[OK] 摘要功能使用默认模型: %s (来自OPT_MODEL)", SUMMARY_MODEL)

        if notes_custom:
            LOGGER.info("[OK] 笔记功能使用专用模型: %s", NOTES_MODEL)
        else:
            LOGGER.info("[OK] 笔记功能使用默认模型: %s (来自OPT_MODEL)", NOTES_MODEL)
    else:
        LOGGER.warning("提示: OPT服务未配置，校准、总结和笔记生成功能将不可用。")

    LOGGER.info("\n--- API 封装功能检查 ---")
    if not API_ACCESS_TOKEN:
        LOGGER.warning(
            "警告: 环境变量 API_ACCESS_TOKEN 未设置或为空。API封装功能将无法通过认证。"
        )
    else:
        LOGGER.info("API封装功能已启用。")

    LOGGER.info("\n--------------------\n")
    display_host = f"[{HOST}]" if ":" in HOST else HOST
    LOGGER.info("服务器正在启动，监听 http://%s:%s", display_host, SERVER_PORT)
    rate_limit_text = (
        f"{RATE_LIMIT_PER_MINUTE} 次/分钟" if RATE_LIMIT_PER_MINUTE > 0 else "已关闭"
    )
    LOGGER.warning(
        "警告: /api/ 接口无鉴权，仅允许本机页面调用；"
        "已启用跨站来源拦截与每客户端限流（%s）。",
        rate_limit_text,
    )
    if HOST in _WILDCARD_LISTEN_HOSTS:
        LOGGER.warning(
            "提示: 当前监听所有网卡，局域网内其他机器可访问页面；"
            "如需公网暴露请置于反向代理之后并配置 API_ACCESS_TOKEN。"
        )
    local_url = _browser_url(HOST, SERVER_PORT)
    if _port_is_open(HOST, SERVER_PORT):
        # 端口上确实有人在监听，但监听者未必是本程序：必须用 /healthz 的返回特征
        # 区分「本服务已在运行」和「端口被别的程序占用」，否则会 exit 0 并把浏览器
        # 打开到别人的服务上。
        if _serves_this_service(HOST, SERVER_PORT):
            LOGGER.warning(
                "警告: 端口 %s 上已有本服务在运行（%s）。",
                SERVER_PORT,
                local_url,
            )
            if os.environ.get("S2T_NO_BROWSER") != "1":
                LOGGER.info("正在打开已在运行的服务: %s", local_url)
                webbrowser.open(local_url)
            sys.exit(0)
        LOGGER.error(
            "错误: 端口 %s 已被其它程序占用（%s 的 /healthz 不是本服务），无法启动。"
            "请修改 PORT 后重试。",
            SERVER_PORT,
            local_url,
        )
        sys.exit(1)
    if os.environ.get("S2T_NO_BROWSER") != "1":
        LOGGER.info("正在打开浏览器: %s", local_url)
        browser_timer = threading.Timer(1.5, lambda: webbrowser.open(local_url))
        # 守护线程：用户关掉控制台时进程可以立即退出，不被定时器拖住。
        browser_timer.daemon = True
        browser_timer.start()
    try:
        serve(
            app,
            host=HOST,
            port=SERVER_PORT,
            max_request_body_size=WAITRESS_MAX_REQUEST_BODY_BYTES,
        )
    except OSError as exc:
        # probe → serve 之间存在 TOCTOU：探测时空闲的端口可能在 serve() 绑定前被
        # 别的进程抢走，这里兜底成一句人话而不是扔 traceback。
        LOGGER.error(
            "错误: 无法监听 %s:%s（%s）。请修改 PORT 或关闭占用该端口的程序后重试。",
            HOST,
            SERVER_PORT,
            exc,
        )
        sys.exit(1)
