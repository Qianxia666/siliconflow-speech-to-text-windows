"""`/api/*` 暴露面防护：固定窗口限流 + 跨站来源拦截。

`/api/*` 是 Web UI 专用接口，没有 token 鉴权，所以这里验证四件事：
1. 未超限放行、超限 429 + `Retry-After`、`0` 可关闭；
2. 计数按客户端键隔离、线程安全、key 注册表有上限；
3. 带不可信 `Origin` 的 POST 被 403，无 `Origin`（curl/脚本）放行；
4. 限流键来源可信：默认只认 socket 对端地址，伪造 `X-Forwarded-For`
   换不出新键；只有 `TRUST_PROXY` 开启才取最后一跳。
"""

import logging
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import AUTH_HEADERS


def _client(module):
    return module.app.test_client()


def _post_summarize(client, headers=None):
    """任意 `/api/*` POST：请求体非法会返回 400，但限流计数已经发生。"""
    return client.post("/api/summarize", json={}, headers=headers or {})


# --- 限流 ---------------------------------------------------------------


def test_requests_under_limit_are_allowed(load_app):
    module = load_app(RATE_LIMIT_PER_MINUTE=3)
    client = _client(module)

    statuses = [_post_summarize(client).status_code for _ in range(3)]

    # 400 来自业务参数校验，说明请求确实穿过了限流层。
    assert statuses == [400, 400, 400]


def test_requests_over_limit_return_429_with_retry_after(load_app):
    module = load_app(RATE_LIMIT_PER_MINUTE=2)
    client = _client(module)
    assert _post_summarize(client).status_code == 400
    assert _post_summarize(client).status_code == 400

    blocked = _post_summarize(client)

    assert blocked.status_code == 429
    assert blocked.headers["Retry-After"].isdigit()
    assert 1 <= int(blocked.headers["Retry-After"]) <= module.RATE_LIMIT_WINDOW_SECONDS
    assert "请求过于频繁" in blocked.get_json()["error"]


def test_rate_limit_can_be_disabled_with_zero(load_app):
    module = load_app(RATE_LIMIT_PER_MINUTE=0)
    client = _client(module)

    statuses = [_post_summarize(client).status_code for _ in range(10)]

    assert statuses == [400] * 10


def test_rate_limit_isolates_clients_by_trusted_forwarded_hop(load_app):
    """`TRUST_PROXY` 开启后按最后一跳隔离客户端（默认关闭时该头被忽略）。"""
    module = load_app(RATE_LIMIT_PER_MINUTE=1, TRUST_PROXY="1")
    client = _client(module)

    assert _post_summarize(client, {"X-Forwarded-For": "10.0.0.1"}).status_code == 400
    assert _post_summarize(client, {"X-Forwarded-For": "10.0.0.1"}).status_code == 429
    # 最后一跳不同 → 独立计数；左侧可伪造跳不参与 key。
    assert (
        _post_summarize(
            client, {"X-Forwarded-For": "203.0.113.8, 10.0.0.2"}
        ).status_code
        == 400
    )


def test_rate_limit_isolates_clients_by_remote_addr(load_app):
    module = load_app(RATE_LIMIT_PER_MINUTE=1)
    first = module.app.test_client()
    first.environ_base["REMOTE_ADDR"] = "198.51.100.1"
    second = module.app.test_client()
    second.environ_base["REMOTE_ADDR"] = "198.51.100.2"

    assert _post_summarize(first).status_code == 400
    assert _post_summarize(first).status_code == 429
    assert _post_summarize(second).status_code == 400


def _v1_transcription(module, client):
    return client.post(
        "/v1/audio/transcriptions",
        data={"model": module.MODEL_CALIBRATE},
        headers=AUTH_HEADERS,
        content_type="multipart/form-data",
    )


def test_v1_transcription_is_rate_limited_too(load_app):
    """`/v1/*` 有 token 鉴权，但同样不能无限刷上游额度。"""
    module = load_app(RATE_LIMIT_PER_MINUTE=1)
    client = _client(module)

    first = _v1_transcription(module, client)
    blocked = _v1_transcription(module, client)

    assert first.status_code == 400, "缺文件应返回 400，说明已穿过限流层"
    assert blocked.status_code == 429
    assert blocked.headers["Retry-After"].isdigit()
    assert blocked.get_json()["error"]["type"] == "rate_limit_error"
    # UI 路由不参与限流。
    assert client.get("/healthz").status_code == 200


def test_models_probe_does_not_consume_the_v1_bucket(load_app):
    """/v1/models 只是能力探测，不触达上游，不应占用限流额度。"""
    module = load_app(RATE_LIMIT_PER_MINUTE=1)
    client = _client(module)

    statuses = [
        client.get("/v1/models", headers=AUTH_HEADERS).status_code for _ in range(5)
    ]

    assert statuses == [200] * 5


def test_api_and_v1_use_independent_rate_limit_buckets(load_app):
    """泄漏的 token 刷满 /v1 不应把本机 UI 的 /api/* 一起打成 429。"""
    module = load_app(RATE_LIMIT_PER_MINUTE=1)
    client = _client(module)

    assert _v1_transcription(module, client).status_code == 400
    assert _v1_transcription(module, client).status_code == 429
    # /api 使用独立计数桶：上面的 /v1 计数不影响这里。
    assert _post_summarize(client).status_code == 400
    assert _post_summarize(client).status_code == 429


def test_limiter_counts_are_thread_safe(load_app):
    module = load_app()
    # 400 个线程并发打同一个 key，锁到位时恰好放行 100 次。
    limiter = module.FixedWindowRateLimiter(limit=100)
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda _: limiter.check("shared"), range(400)))

    assert sum(1 for result in results if result is None) == 100
    assert sum(1 for result in results if result is not None) == 300


def test_limiter_bounds_tracked_keys(load_app):
    module = load_app()
    clock = [1000.0]
    limiter = module.FixedWindowRateLimiter(
        limit=1, window_seconds=60, max_keys=5, clock=lambda: clock[0]
    )

    for index in range(50):
        limiter.check(f"key-{index}")
        clock[0] += 1

    assert limiter.tracked_key_count <= 5


def test_limiter_prunes_expired_keys_before_evicting(load_app):
    module = load_app()
    clock = [0.0]
    limiter = module.FixedWindowRateLimiter(
        limit=1, window_seconds=60, max_keys=2, clock=lambda: clock[0]
    )
    limiter.check("a")
    limiter.check("b")
    assert limiter.tracked_key_count == 2

    clock[0] = 61.0
    limiter.check("c")

    # 过期的 a/b 被清理，而不是淘汰仍在窗口内的 key。
    assert limiter.tracked_key_count == 1


# --- 跨站来源拦截 -------------------------------------------------------


def test_cross_site_post_is_rejected(load_app):
    module = load_app()
    response = _post_summarize(_client(module), {"Origin": "https://evil.example"})

    assert response.status_code == 403
    assert "跨站" in response.get_json()["error"]


@pytest.mark.parametrize(
    "origin",
    [
        "http://127.0.0.1:5000",
        "http://localhost:5000",
        "http://[::1]:5000",
    ],
)
def test_loopback_origin_is_allowed(load_app, origin):
    module = load_app()

    response = _post_summarize(_client(module), {"Origin": origin})

    # 403 才是被拦截；400 说明已放行到业务校验。
    assert response.status_code == 400


def test_request_without_origin_is_allowed(load_app):
    module = load_app()

    assert _post_summarize(_client(module)).status_code == 400


def test_null_origin_is_treated_as_cross_site(load_app):
    module = load_app()

    response = _post_summarize(_client(module), {"Origin": "null"})

    assert response.status_code == 403


def test_configured_listen_host_is_trusted(load_app):
    module = load_app(HOST="192.168.1.10")

    response = _post_summarize(_client(module), {"Origin": "http://192.168.1.10:5000"})

    assert response.status_code == 400


def test_wildcard_host_allows_lan_ip_literal(load_app):
    module = load_app(HOST="0.0.0.0")

    response = _post_summarize(
        _client(module),
        {"Origin": "http://192.168.1.10:5000", "Host": "192.168.1.10:5000"},
    )

    assert response.status_code == 400


def test_wildcard_host_rejects_domain_origin(load_app):
    module = load_app(HOST="0.0.0.0")

    response = _post_summarize(
        _client(module),
        {"Origin": "http://evil.example:5000", "Host": "evil.example:5000"},
    )

    assert response.status_code == 403


def test_allowed_origin_hosts_env_is_honoured(load_app, monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGIN_HOSTS", "stt.example.com")
    module = load_app(HOST="0.0.0.0")

    response = _post_summarize(
        _client(module),
        {"Origin": "http://stt.example.com:5000", "Host": "stt.example.com:5000"},
    )

    assert response.status_code == 400


def test_port_80_is_not_trusted_when_the_service_listens_elsewhere(load_app):
    """服务跑在 5000 时，127.0.0.1:80 上的另一个本地程序是不同来源，必须拒绝。"""
    module = load_app()

    assert module.SERVER_PORT == 5000
    assert 80 not in module._trusted_origin_ports("127.0.0.1")
    response = _post_summarize(_client(module), {"Origin": "http://127.0.0.1"})

    assert response.status_code == 403


def test_default_http_ports_are_trusted_when_the_service_uses_them(load_app):
    module = load_app(PORT=80)

    assert module._trusted_origin_ports("127.0.0.1") >= {80, 443}


@pytest.mark.parametrize(
    "origin",
    ["http://127.0.0.1:5001", "http://localhost:8080", "http://127.0.0.1:3000"],
)
def test_same_host_different_port_is_cross_site(load_app, origin):
    """同主机不同端口是不同 origin：别的本地页面不得借用本服务的上游额度。"""
    module = load_app()

    response = _post_summarize(_client(module), {"Origin": origin})

    assert response.status_code == 403


def test_allowed_origin_hosts_accepts_port_entries(load_app, monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGIN_HOSTS", "stt.example.com:8443")
    module = load_app(HOST="0.0.0.0")

    allowed = _post_summarize(
        _client(module),
        {"Origin": "https://stt.example.com:8443", "Host": "stt.example.com:8443"},
    )
    other_port = _post_summarize(
        _client(module),
        {"Origin": "https://stt.example.com:9443", "Host": "stt.example.com:9443"},
    )

    assert allowed.status_code == 400
    assert other_port.status_code == 403


def test_default_host_binds_loopback_only(load_app):
    module = load_app()

    # 安全默认：不配 HOST 时只绑回环，不对局域网/公网开放。
    assert module.HOST == "127.0.0.1"
    # 通配监听地址本身不是可信任的 Origin 主机名。
    assert "0.0.0.0" not in module._trusted_origin_hosts()
    # 回环保留，且默认值不会引入额外的可信任主机。
    assert module._trusted_origin_hosts() == {"127.0.0.1", "localhost", "::1"}


def test_cross_site_origin_does_not_apply_to_v1(load_app):
    module = load_app()

    response = _client(module).get(
        "/v1/models", headers={**AUTH_HEADERS, "Origin": "https://evil.example"}
    )

    assert response.status_code == 200


def test_cross_site_origin_only_guards_posts(load_app):
    module = load_app()

    response = _client(module).get(
        "/api/does-not-exist", headers={"Origin": "https://evil.example"}
    )

    assert response.status_code == 404


# --- 限流键来源：代理信任 ------------------------------------------------
# 安全审计实测：修复前连续 6 次 POST 各带不同 X-Forwarded-For，
# 返回 codes=[400]*6，一次 429 都没有 —— 限流被代理头完全绕过。


def test_default_ignores_spoofed_forwarded_for_header(load_app):
    """默认不信任代理：换 XFF 换不出新键，第 4 次必须 429。"""
    module = load_app(RATE_LIMIT_PER_MINUTE=3)
    assert module.TRUST_PROXY is False
    client = _client(module)

    statuses = [
        _post_summarize(client, {"X-Forwarded-For": f"203.0.113.{index}"}).status_code
        for index in range(6)
    ]

    assert statuses[:3] == [400, 400, 400]
    assert statuses[3:] == [429, 429, 429]


def test_default_ignores_x_real_ip_header(load_app):
    module = load_app(RATE_LIMIT_PER_MINUTE=1)
    client = _client(module)

    assert _post_summarize(client, {"X-Real-IP": "203.0.113.5"}).status_code == 400
    assert _post_summarize(client, {"X-Real-IP": "203.0.113.6"}).status_code == 429


def test_trusted_proxy_falls_back_to_peer_when_forwarded_for_is_blank(load_app):
    module = load_app(RATE_LIMIT_PER_MINUTE=1, TRUST_PROXY="1")
    client = _client(module)

    # ", ," 拆不出有效跳 → 回退 socket 对端地址，继续共用同一个键
    assert _post_summarize(client, {"X-Forwarded-For": " , , "}).status_code == 400
    assert _post_summarize(client).status_code == 429


@pytest.mark.parametrize("raw", ["1", "true", "TRUE", " yes "])
def test_trust_proxy_accepts_truthy_values(load_app, raw):
    module = load_app(TRUST_PROXY=raw)

    assert module.TRUST_PROXY is True


@pytest.mark.parametrize("raw", ["0", "false", "off", "on", "2", "", "   "])
def test_trust_proxy_defaults_to_off(load_app, raw):
    module = load_app(TRUST_PROXY=raw)

    assert module.TRUST_PROXY is False


def test_client_key_survives_missing_remote_addr(load_app):
    module = load_app(RATE_LIMIT_PER_MINUTE=1)
    client = module.app.test_client()
    client.environ_base["REMOTE_ADDR"] = ""

    # 没有对端地址也不能抛异常，而是落到固定占位键上继续限流。
    assert _post_summarize(client).status_code == 400
    assert _post_summarize(client).status_code == 429


def test_rate_limit_warning_masks_client_identity(load_app, caplog):
    module = load_app(RATE_LIMIT_PER_MINUTE=1, TRUST_PROXY="1")
    client = _client(module)
    headers = {"X-Forwarded-For": "203.0.113.42"}

    with caplog.at_level(logging.WARNING, logger="s2t"):
        _post_summarize(client, headers)
        blocked = _post_summarize(client, headers)

    assert blocked.status_code == 429
    # 日志里只能留指纹，不能留原始客户端地址。
    assert "203.0.113.42" not in caplog.text
    assert module._client_key_fingerprint("203.0.113.42") in caplog.text


def test_healthz_does_not_expose_client_identity_or_proxy_mode(load_app):
    module = load_app(TRUST_PROXY="1")

    body = module.app.test_client().get("/healthz").get_data(as_text=True)

    assert "203.0.113" not in body
    assert "TRUST_PROXY" not in body
    assert "127.0.0.1" not in body
