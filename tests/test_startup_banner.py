"""``__main__`` 启动段回归（app.py:1689-1766）。

为什么需要这组用例
------------------
启动段是模块级 ``if __name__ == "__main__":`` 块（``app.py:1689``），不是函数，
``load_app`` 之类的 reload 永远走不到它 —— 这正是「改了启动段却拿不出用例」的原因。
这里用 ``runpy.run_module("app", run_name="__main__")`` 真实执行该块，并把三个有
副作用的外设换成探针：

* ``waitress.serve``  → 记录 host/port，立即返回（真身会阻塞监听）；
* ``threading.Timer`` → 记录 interval / daemon / start()，不真的等 1.5 秒；
* ``webbrowser.open`` → 记录调用，避免测试机弹出浏览器。

被测缺陷（上一轮落盘、当时零用例）
----------------------------------
1. ``app.py:1762`` 旧的 ``threading.Timer(1.5, ...).start()`` 是非守护线程，
   用户关掉控制台后进程会被这个 1.5 秒定时器拖住不退出；
2. ``app.py:1744-1745`` 监听地址直接拼进 URL，IPv6 字面量（``::1``）应加方括号，
   否则打印出 ``http://::1:5000`` 这种不可点击的地址；
3. ``app.py:1754`` 通配监听（``0.0.0.0`` / ``::`` / ``*``）要在启动时就提示
   「局域网可访问」，非通配地址不得误报。

打印双通道约定
--------------
配置自检里的告警 / 提示（``警告:`` / ``提示:`` 开头）一律写 stderr，纯信息
（分隔线、``✓`` 项、``服务器正在启动``、``正在打开浏览器``）写 stdout，
脚本化部署时只收 stderr 即可拿到全部告警。用例按 ``out`` / ``err`` 分别断言，
防止有人把告警又改回 stdout。
"""

import runpy
import socket
import threading
import webbrowser

import pytest
import requests
import waitress
from conftest import APP_ENV_KEYS, BASE_ENV

STARTUP_TIMER_SECONDS = 1.5


class _FakeTimer:
    """``threading.Timer`` 探针：记录参数但不真正起线程。"""

    def __init__(self, interval, function, args, kwargs):
        self.interval = interval
        self.function = function
        self.args = args
        self.kwargs = kwargs
        self.daemon = False  # 与真实 threading.Timer 的默认值一致
        self.started = False

    def start(self):
        self.started = True

    def cancel(self):
        self.started = False


class _Probes:
    def __init__(self):
        self.timers = []
        self.serve_calls = []
        self.browser_calls = []
        self.exit_code = None
        self.serve_error = None


@pytest.fixture
def startup(monkeypatch, capsys):
    """按给定环境变量执行一次 ``__main__`` 启动段，返回探针与双通道输出。

    返回的 ``captured`` 带 ``out`` / ``err`` 两个属性：告警类消息在 ``err``，
    纯启动信息在 ``out``。端口占用分支会 ``sys.exit()``，退出码记录在
    ``probes.exit_code`` 上而不是让用例直接崩掉。

    ``_serve_error`` 可注入 ``serve()`` 抛出的异常，用来验证「probe → serve
    之间的 TOCTOU 已被兜底」。
    """

    # 默认让端口探测认为「无人监听」：真实探测取决于开发机上 5000/5099 端口
    # 是否恰好被本服务或别的程序占用，会让这些用例在本地假失败（CI 端口恰好
    # 空闲所以一直绿）。需要「端口被占用」分支的用例在测试体内用
    # ``_occupies_port`` 覆盖这个桩。
    def _refused(*_args, **_kwargs):
        raise ConnectionRefusedError("port closed in tests")

    monkeypatch.setattr(socket, "create_connection", _refused)

    def _run(_serve_error=None, **overrides):
        for key in APP_ENV_KEYS:
            monkeypatch.delenv(key, raising=False)
        for key, value in {**BASE_ENV, **overrides}.items():
            if value is None:
                monkeypatch.delenv(key, raising=False)
            else:
                monkeypatch.setenv(key, str(value))

        probes = _Probes()
        probes.serve_error = _serve_error

        def _fake_timer(interval, function, args=None, kwargs=None):
            timer = _FakeTimer(interval, function, args or (), kwargs or {})
            probes.timers.append(timer)
            return timer

        def _fake_serve(app, **kwargs):
            probes.serve_calls.append({"app": app, **kwargs})
            if probes.serve_error is not None:
                raise probes.serve_error

        monkeypatch.setattr(threading, "Timer", _fake_timer)
        monkeypatch.setattr(webbrowser, "open", probes.browser_calls.append)
        monkeypatch.setattr(waitress, "serve", _fake_serve)

        # 真实执行 `if __name__ == "__main__":` 块；serve 已被替换，不会阻塞。
        try:
            runpy.run_module("app", run_name="__main__")
        except SystemExit as exc:
            probes.exit_code = exc.code

        return probes, capsys.readouterr()

    return _run


def test_startup_serves_on_configured_host_and_port(startup):
    probes, captured = startup(HOST="127.0.0.1", PORT="5099")

    assert len(probes.serve_calls) == 1, "启动段必须调用且只调用一次 serve()"
    call = probes.serve_calls[0]
    assert call["host"] == "127.0.0.1", (
        "serve() 的 host 必须来自 HOST 配置，实际 " + str(call.get("host"))
    )
    assert call["port"] == 5099, "serve() 的 port 必须来自 PORT 配置，实际 " + str(
        call.get("port")
    )
    assert "服务器正在启动，监听 http://127.0.0.1:5099" in captured.out, captured.out
    assert "服务器正在启动" not in captured.err, (
        "启动信息属于纯信息，不得写 stderr：" + captured.err
    )


def test_browser_timer_is_daemon_so_process_can_exit(startup):
    probes, captured = startup()

    assert len(probes.timers) == 1, "默认应创建一个打开浏览器的定时器"
    timer = probes.timers[0]
    assert timer.interval == STARTUP_TIMER_SECONDS, "定时器间隔应为 " + str(
        STARTUP_TIMER_SECONDS
    )
    assert timer.daemon is True, (
        "定时器必须是守护线程，否则关掉控制台后进程退出会被拖延"
    )
    assert timer.started is True, "定时器必须被 start()"
    assert "正在打开浏览器" in captured.out, captured.out
    assert probes.browser_calls == [], "定时器未到点，不得提前打开浏览器"


def test_browser_launch_can_be_disabled(startup):
    probes, captured = startup(S2T_NO_BROWSER="1")

    assert probes.timers == [], "S2T_NO_BROWSER=1 时不得创建定时器"
    assert probes.browser_calls == []
    assert "正在打开浏览器" not in captured.out, captured.out


def test_default_host_binds_loopback_only(startup):
    """安全默认：不配 HOST 时只绑回环，启动横幅不得声称局域网可访问。"""
    probes, captured = startup()

    assert probes.serve_calls[0]["host"] == "127.0.0.1", (
        "默认必须只绑回环（安全默认），实际 " + str(probes.serve_calls[0].get("host"))
    )
    assert "监听 http://127.0.0.1:" in captured.out, captured.out
    assert "局域网内其他机器可访问页面" not in captured.err, (
        "回环监听不得误报局域网暴露：" + captured.err
    )
    # /api/ 无鉴权的告警与回环默认值无关，必须照旧走 stderr。
    assert "无鉴权" in captured.err, captured.err


def test_explicit_wildcard_host_warns_about_lan_and_reports_rate_limit(startup):
    probes, captured = startup(HOST="0.0.0.0", RATE_LIMIT_PER_MINUTE="30")

    assert probes.serve_calls[0]["host"] == "0.0.0.0", (
        "显式 HOST=0.0.0.0 必须原样透传给 serve()"
    )
    assert "监听 http://0.0.0.0:" in captured.out, captured.out
    assert "无鉴权" in captured.err, "启动横幅必须点明 /api/ 无鉴权（走 stderr）"
    assert "无鉴权" not in captured.out, "告警不得混进 stdout：" + captured.out
    assert "30 次/分钟" in captured.err, (
        "横幅必须显示生效的限流阈值，实际：" + captured.err
    )
    assert "局域网内其他机器可访问页面" in captured.err, (
        "通配监听必须给出局域网暴露提示"
    )


def test_non_wildcard_host_has_no_lan_hint_and_ipv6_is_bracketed(startup):
    probes, captured = startup(HOST="::1", RATE_LIMIT_PER_MINUTE="0")

    assert probes.serve_calls[0]["host"] == "::1"
    assert "http://[::1]:" in captured.out, (
        "IPv6 监听地址必须加方括号，实际：" + captured.out
    )
    assert "http://::1:" not in captured.out, "不得打印不可点击的 IPv6 裸地址"
    assert "局域网内其他机器可访问页面" not in captured.err, (
        "非通配监听不得误报局域网暴露"
    )
    assert "已关闭" in captured.err, "RATE_LIMIT_PER_MINUTE=0 时横幅应显示限流已关闭"
    assert "警告:" not in captured.out and "提示:" not in captured.out, (
        "stdout 不得出现任何告警/提示行：" + captured.out
    )


# --- Windows 控制台（GBK）与浏览器 URL ------------------------------------


def test_startup_banner_is_gbk_encodable(startup):
    """`✓` 在 GBK 控制台编不出来，会让启动段直接 UnicodeEncodeError。"""
    probes, captured = startup()

    assert probes.serve_calls, "启动段应正常走到 serve()"
    assert "✓" not in captured.out
    assert "[OK]" in captured.out

    for stream in (captured.out, captured.err):
        stream.encode("gbk")  # 编不出来会抛 UnicodeEncodeError


def test_browser_url_follows_listen_host(load_app):
    module = load_app()

    assert module._browser_url("127.0.0.1", 5000) == "http://127.0.0.1:5000"
    assert module._browser_url("0.0.0.0", 5000) == "http://127.0.0.1:5000"
    assert module._browser_url("*", 5000) == "http://127.0.0.1:5000"
    assert module._browser_url("::", 5000) == "http://[::1]:5000"
    assert module._browser_url("::1", 5000) == "http://[::1]:5000"
    assert module._browser_url("192.168.1.10", 5000) == "http://192.168.1.10:5000"


def test_browser_opens_the_url_of_the_bound_address(startup):
    probes, captured = startup(HOST="127.0.0.2", PORT="5097")

    assert len(probes.timers) == 1
    probes.timers[0].function()

    assert probes.browser_calls == ["http://127.0.0.2:5097"]
    assert "正在打开浏览器: http://127.0.0.2:5097" in captured.out


def test_port_is_open_detects_a_listener(load_app):
    module = load_app()

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        assert module._port_is_open("127.0.0.1", port) is True

    assert module._port_is_open("127.0.0.1", port) is False


class _FakeSocket:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class _FakeHealthResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("not JSON")
        return self._payload


def _occupies_port(monkeypatch):
    """让 TCP 探测认为端口有人在听；真正的归属由 /healthz 探测决定。"""
    monkeypatch.setattr(
        socket, "create_connection", lambda *_args, **_kwargs: _FakeSocket()
    )


def test_port_owned_by_another_program_is_not_treated_as_running(startup, monkeypatch):
    """端口被别的本地程序监听时，必须以退出码 1 结束，不能打开别人的服务。"""
    _occupies_port(monkeypatch)
    monkeypatch.setattr(
        requests,
        "get",
        lambda *_args, **_kwargs: _FakeHealthResponse(200, {"hello": "world"}),
    )

    probes, captured = startup(PORT="5098")

    assert probes.exit_code == 1
    assert probes.serve_calls == [], "端口被占用时不得再调用 serve()"
    assert "端口 5098 已被其它程序占用" in captured.err
    assert "已在运行" not in captured.err
    assert probes.browser_calls == [], "不得把浏览器打开到别人的服务"


def test_port_owned_by_this_service_reuses_the_running_instance(startup, monkeypatch):
    """/healthz 返回本服务的特征字段时才认定为「已在运行」并退出 0。"""
    _occupies_port(monkeypatch)
    monkeypatch.setattr(
        requests,
        "get",
        lambda *_args, **_kwargs: _FakeHealthResponse(
            200,
            {
                "status": "ok",
                "s2t_configured": True,
                "optimization_configured": False,
                "max_upload_mb": 100,
            },
        ),
    )

    probes, captured = startup(PORT="5098")

    assert probes.exit_code == 0
    assert probes.serve_calls == []
    assert "端口 5098 上已有本服务在运行" in captured.err
    assert probes.browser_calls == ["http://127.0.0.1:5098"]


def test_unreachable_healthz_probe_means_foreign_listener(startup, monkeypatch):
    """healthz 探测本身失败（非本服务的协议）同样按「其它程序占用」处理。"""
    _occupies_port(monkeypatch)

    def _cannot_probe(*_args, **_kwargs):
        raise requests.exceptions.ConnectionError("not our service")

    monkeypatch.setattr(requests, "get", _cannot_probe)

    probes, captured = startup(PORT="5098")

    assert probes.exit_code == 1
    assert "已被其它程序占用" in captured.err
    assert probes.browser_calls == []


def test_serve_bind_failure_prints_friendly_message(startup, monkeypatch):
    """probe → serve 的 TOCTOU：绑定失败要给一句人话并以 1 退出。"""
    probes, captured = startup(
        _serve_error=OSError(98, "Address already in use"),
        PORT="5096",
        S2T_NO_BROWSER="1",
    )

    assert probes.exit_code == 1
    assert "无法监听 127.0.0.1:5096" in captured.err
    assert "Address already in use" in captured.err
