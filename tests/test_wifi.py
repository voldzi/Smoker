"""Network trial and power off regression tests. No system or Wi-Fi changes."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
import json
import subprocess
import uuid

import pytest
from fastapi.testclient import TestClient

from udirna import wifi
from udirna.engine import Rejected
from udirna.web import service_app, password_hash


@pytest.fixture
def lab(tmp_path):
    spec = spec_from_file_location("test_agent", Path(__file__).parents[1] / "deploy/lan/wifi_agent.py")
    m = module_from_spec(spec)
    spec.loader.exec_module(m)
    m.STATE = m.NM = tmp_path
    m.PENDING, m.WPA = tmp_path / "pending.json", tmp_path / "wlan0.conf"
    m.WPA.write_bytes(b'country=CZ\nnetwork={\n ssid="old"\n}\n')
    m.WPA.chmod(0o600)
    call = dict(ip="192.168.3.22", ssid="house", password="dummy-psk", attempt=str(uuid.uuid4()), action="try")
    state = SimpleNamespace(agent=m.Agent(), helper=m, call=call, old=m.WPA.read_bytes(),
                            previous=str(uuid.uuid4()), calls=[], time=10, selected=False, ip=True)
    m.time = SimpleNamespace(monotonic=lambda: state.time)
    m.link = lambda: ("house", -57)
    m.has_ip = lambda _: state.ip
    m.networks = lambda: ["house"]

    def run(*cmd, **kwargs):
        state.calls.append(cmd)
        if cmd[0] == "systemctl":
            raise subprocess.CalledProcessError(1, "systemctl")
        if cmd[0] == "ip":
            return ""
        if cmd[0] == "nmcli":
            return call["attempt"] if state.selected else state.previous
        if cmd[-1] == "status":
            return "wpa_state=COMPLETED\nid_str=" + ("udirna-" + call["attempt"] if state.selected else "old")
        return "PONG" if cmd[-1] == "ping" else "OK"
    m.run = run
    return state


def test_wpa_reply_socket_uses_shared_runtime_directory(lab):
    # The helper and wpa_supplicant have different /tmp mount namespaces.
    m = lab.helper
    m.SOCKET = m.STATE / "runtime" / "control"
    assert lab.agent.handle({"action": "status", "ip": lab.call["ip"]})["available"]
    lab.agent.handle({"action": "scan", "ip": lab.call["ip"]})
    lab.agent.handle(lab.call)
    lab.time += 4
    lab.agent.tick()
    lab.selected = True
    lab.agent.handle(lab.call | {"action": "confirm"})
    calls = [args for args in lab.calls if args[0] == "wpa_cli"]
    assert {"ping", "scan", "reconfigure", "status"} <= {args[-1] for args in calls}
    assert all(args[1:-1] == ("-s", str(m.SOCKET.parent), "-i", m.IFACE) for args in calls)


@pytest.mark.parametrize("event", ["expired", "restart", "cancel", "switch_failure"])
def test_wpa_auto_restore(lab, event):
    agent, m = lab.agent, lab.helper
    result = agent.handle(lab.call)
    assert result["pending"] and m.PENDING.exists() and m.WPA.read_bytes() == lab.old
    assert lab.call["password"] not in str(result) + m.PENDING.read_text()
    if event == "switch_failure":
        m.configure = lambda _: (_ for _ in ()).throw(OSError())
    lab.time += 4
    agent.tick()
    if event != "switch_failure":
        assert m.WPA.read_bytes() != lab.old
        assert lab.call["password"] not in m.WPA.read_text() + str(lab.calls)
    if event == "restart":
        m.Agent().recover()
    elif event == "cancel":
        agent.handle(lab.call | {"action": "cancel"})
        agent.tick()
    elif event == "expired":
        lab.time += 116
        with pytest.raises(ValueError):
            agent.handle(lab.call | {"action": "confirm"})
    assert m.WPA.read_bytes() == lab.old and not m.PENDING.exists()


@pytest.mark.parametrize("driver", ["wpa", "nm"])
def test_only_new_link_and_original_ip_can_confirm(lab, driver):
    agent, m = lab.agent, lab.helper
    m.backend = lambda: driver
    agent.handle(lab.call)
    confirm = lab.call | {"action": "confirm"}
    with pytest.raises(ValueError):
        agent.handle(confirm)
    lab.time += 5
    with pytest.raises(ValueError):  # Identical SSID on old access point
        agent.handle(confirm)
    lab.selected = True
    lab.ip = False
    with pytest.raises(ValueError):
        agent.handle(confirm)
    lab.ip = True
    with pytest.raises(ValueError):
        agent.handle(confirm | {"attempt": str(uuid.uuid4())})
    assert not agent.handle(confirm)["pending"]
    assert not m.PENDING.exists()
    assert lab.call["password"] not in str(lab.calls)
    if driver == "nm":
        assert "autoconnect=false" in m.candidate(lab.call).read_text()
        assert any("connection.autoconnect-priority" in cmd for cmd in lab.calls)
    else:
        assert "id_str" in m.WPA.read_text()
        assert not (m.STATE / "saved.conf").exists()


def test_refuse_existing_nm_file_and_restore_on_timeout(lab):
    agent, m = lab.agent, lab.helper
    m.backend = lambda: "nm"
    path = m.candidate(lab.call)
    path.write_text("existing")
    with pytest.raises(ValueError):
        agent.handle(lab.call)
    assert path.read_text() == "existing"
    lab.call["attempt"] = str(uuid.uuid4())
    agent.handle(lab.call)
    lab.time += 4
    agent.tick()
    assert m.candidate(lab.call).exists()
    lab.time += 120
    agent.tick()
    assert not m.candidate(lab.call).exists()
    assert any("up" in cmd and lab.previous in cmd for cmd in lab.calls)


def test_wifi_guard_and_unavailable(rig, monkeypatch):
    engine = rig.engine
    engine.simulated = False
    access = SimpleNamespace(can_edit=lambda _: True)
    request = SimpleNamespace(url=SimpleNamespace(scheme="https", hostname="192.168.3.22"))
    monkeypatch.setattr(wifi, "SOCKET", SimpleNamespace(is_socket=lambda: False))
    assert not wifi.command(request, engine, access, {"action": "status"})["available"]
    with pytest.raises(Rejected):
        wifi.command(request, engine, None, {"action": "status"})
    with pytest.raises(Rejected):
        wifi.command(request, engine, access, {"action": "try", "password": "short", "attempt": str(uuid.uuid4())})
    monkeypatch.setattr(wifi, "SOCKET", SimpleNamespace(is_socket=lambda: True))
    rig.warm()
    with pytest.raises(Rejected, match="dávku"):
        wifi.command(request, engine, access, {"action": "scan"})


def test_shutdown_scoped_to_idle_local_admin(rig):
    origin = "https://192.168.1.31:9080"
    engine = rig.engine
    engine.simulated = False
    calls = []
    access = SimpleNamespace(can_edit=lambda _: True)
    app = service_app(engine, origin, None, "01" * 16, password_hash("example", "01" * 16),
                      None, network_access=access, shutdown=lambda: calls.append(1))
    client = TestClient(app, base_url=origin, headers={"origin": origin})
    body = {"boot": engine.boot_id, "confirm": True}
    assert client.post("/shutdown", json=body).status_code == 401
    client.post("/login", json={"password": "example"}).raise_for_status()
    access.can_edit = lambda _: False
    assert client.post("/shutdown", json=body).status_code == 403
    access.can_edit = lambda _: True
    assert client.post("/shutdown", json=body | {"boot": "old"}).status_code == 409
    session = rig.warm()
    assert client.post("/shutdown", json=body).status_code == 409
    assert calls == []
    engine.finish(session)
    client.post("/shutdown", json=body).raise_for_status()
    assert client.post("/shutdown", json=body).status_code == 409
    assert calls == [1]


def arm_card(lab, monkeypatch):
    m = lab.helper
    monkeypatch.setattr(m, "boot", lambda: "boot-2")
    m.backend = lambda: "nm"
    m.offline = lambda: True
    p = m.setup_plan(dict(ip="192.168.3.22", clients="192.168.3.0/24"))
    p.update(boot="boot-1", ssid="Udirna-test", key=m.key_for("Udirna-test", "examplepass"), attempt=lab.previous)
    m.atomic(m.STATE / "card.json", json.dumps(p).encode())
    lab.terminated = []
    def dhcp(args, **kw):
        assert "--port=0" in args and "--interface=wlan0" in args
        assert p["client"] != p["ip"] and not any(p["key"] in x for x in args)
        return SimpleNamespace(terminate=lambda: lab.terminated.append(True), wait=lambda **kw: 0, poll=lambda: None)
    monkeypatch.setattr(m.subprocess, "Popen", dhcp)
    return p


def test_setup_card_is_consumed_before_network_and_expires(lab, monkeypatch):
    p = arm_card(lab, monkeypatch)
    m, radio = lab.helper, lab.agent.radio
    radio.start()
    assert not (m.STATE / "card.json").exists()
    assert radio.dhcp and "autoconnect=false" in m.candidate(p).read_text()
    assert "method=manual" in m.candidate(p).read_text()
    lab.time += 600
    lab.agent.tick()
    assert lab.terminated and not m.candidate(p).exists() and radio.plan is None
    m.SetupRadio().start()
    assert not m.candidate(p).exists()


def test_setup_card_refuses_routed_host(lab, monkeypatch):
    p = arm_card(lab, monkeypatch)
    m = lab.helper
    m.offline = lambda: False
    lab.agent.radio.start()
    assert not m.candidate(p).exists() and not (m.STATE / "card.json").exists()
    assert not lab.agent.radio.plan


def test_setup_dhcp_stops_before_trial_and_returns_on_timeout(lab, monkeypatch):
    p = arm_card(lab, monkeypatch)
    m, agent = lab.helper, lab.agent
    agent.radio.start()
    agent.handle(lab.call)
    lab.time += 4
    agent.tick()
    assert lab.terminated and not agent.radio.dhcp
    lab.time += 117
    agent.tick()
    assert agent.radio.dhcp and not agent.pending and m.candidate(p).exists()
    assert not m.candidate(lab.call).exists()
    agent.radio.close()


def test_setup_confirmation_removes_temporary_network(lab, monkeypatch):
    p = arm_card(lab, monkeypatch)
    m, agent = lab.helper, lab.agent
    agent.radio.start()
    agent.handle(lab.call)
    lab.time += 5
    agent.tick()
    lab.selected = True
    assert not agent.handle(lab.call | {"action": "confirm"})["pending"]
    assert m.candidate(lab.call).exists() and not m.candidate(p).exists()
    assert not (m.STATE / "radio.json").exists()
