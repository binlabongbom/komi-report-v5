from __future__ import annotations

import pytest

from tools import run_web_servers


def test_parent_liveness_check_does_not_terminate_a_running_process():
    import subprocess
    import sys

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        assert run_web_servers._process_alive(child.pid)
        assert child.poll() is None
        child.terminate()
        child.wait(timeout=5)
        assert not run_web_servers._process_alive(child.pid)
    finally:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=5)


def test_web_shortcut_refuses_unowned_service_without_starting_duplicate(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(run_web_servers, "_lan_ip", lambda: "192.0.2.20")
    monkeypatch.setattr(run_web_servers, "_port_open", lambda _host, port: port in {3083, 8873})
    monkeypatch.setattr(run_web_servers, "_https_open", lambda _host, port: port == 3083)
    monkeypatch.setattr(run_web_servers.webbrowser, "open", opened.append)

    with pytest.raises(RuntimeError):
        run_web_servers.run(tmp_path / "source", tmp_path / "runtime")
    assert opened == []


def test_web_shortcut_refuses_half_running_service(tmp_path, monkeypatch):
    monkeypatch.setattr(run_web_servers, "_port_open", lambda _host, port: port == 3083)
    monkeypatch.setattr(run_web_servers, "_https_open", lambda _host, _port: False)

    try:
        run_web_servers.run(tmp_path / "source", tmp_path / "runtime")
    except RuntimeError as error:
        assert "ถูกใช้งาน" in str(error)
    else:
        raise AssertionError("partial service must not start a duplicate")


def test_standalone_runtime_requires_node_not_npm(tmp_path, monkeypatch):
    source = tmp_path / "source"
    runtime = tmp_path / "runtime"
    source.mkdir()
    (runtime / ".next").mkdir(parents=True)
    (runtime / ".next" / "BUILD_ID").write_text("build\n", encoding="utf-8")
    (runtime / "server.js").write_text("server\n", encoding="utf-8")
    monkeypatch.setattr(run_web_servers, "_port_open", lambda *_args: False)
    monkeypatch.setattr(run_web_servers, "_https_open", lambda *_args: False)
    monkeypatch.setattr(run_web_servers.shutil, "which", lambda name: None)

    try:
        run_web_servers.run(source, runtime, open_browser=False)
    except RuntimeError as error:
        assert "Node.js runtime" in str(error)
    else:
        raise AssertionError("standalone runtime without node must fail closed")


def test_web_shortcut_uses_persisted_custom_https_port(tmp_path, monkeypatch):
    from services.web_access import update_web_runtime_values

    opened = []
    monkeypatch.setattr(run_web_servers, "_lan_ip", lambda: "192.0.2.20")
    runtime = tmp_path / "runtime"
    update_web_runtime_values(runtime / ".env.local", {"KOMI_V53_WEB_PORT": "3443"})
    monkeypatch.setattr(run_web_servers, "_port_open", lambda _host, port: port in {3443, 8873})
    monkeypatch.setattr(run_web_servers, "_https_open", lambda _host, port: port == 3443)
    monkeypatch.setattr(run_web_servers.webbrowser, "open", opened.append)
    with pytest.raises(RuntimeError):
        run_web_servers.run(tmp_path / "source", runtime)
    assert opened == []


def test_source_worker_passes_runtime_access_and_custom_port_to_next(tmp_path, monkeypatch):
    from services.web_access import update_web_runtime_values

    runtime = tmp_path / "runtime"
    (runtime / ".next").mkdir(parents=True)
    (runtime / ".next" / "BUILD_ID").write_text("build")
    update_web_runtime_values(runtime / ".env.local", {
        "KOMI_V53_WEB_PORT": "3443", "KOMI_WEB_REPORT_PASSWORDLESS": "1",
    })
    monkeypatch.setattr(run_web_servers, "_port_open", lambda *_args: False)
    monkeypatch.setattr(run_web_servers.shutil, "which", lambda name: name)
    monkeypatch.setattr(run_web_servers, "_wait_for_port", lambda *_args: None)
    monkeypatch.setattr(run_web_servers, "_process_alive", lambda _pid: False)
    calls = []
    ready_ports = []

    class Process:
        returncode = None
        def poll(self):
            return self.returncode
        def terminate(self):
            self.returncode = 0
        def wait(self, timeout):
            return self.returncode

    def popen(command, **kwargs):
        calls.append((command, dict(kwargs["env"])))
        return Process()

    monkeypatch.setattr(run_web_servers.subprocess, "Popen", popen)
    monkeypatch.setattr(run_web_servers, "_wait_for_https", lambda _host, port, _process: ready_ports.append(port))
    assert run_web_servers.run(tmp_path / "source", runtime, open_browser=False, parent_pid=123) == 0
    assert calls[1][1]["KOMI_V53_WEB_PORT"] == "3443"
    assert calls[1][1]["KOMI_WEB_REPORT_PASSWORDLESS"] == "1"
    assert ready_ports == [3443]
