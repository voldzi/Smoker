"""Publish the loopback snapshot as independent Home Assistant MQTT devices."""
import json
import logging
import math
import os
import re
import signal
import ssl
import sys
import threading
import time
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

import paho.mqtt.client as mqtt

PROFILES = {"sauna": "Sauna", "smoker": "Udírna"}
ROLES = {"chamber": "Sonda 1", "ambient": "Sonda 2"}
ENGLISH_PROFILES = {"sauna": "Sauna", "smoker": "Smoker"}
ENGLISH_ROLES = {"chamber": "Probe 1", "ambient": "Probe 2"}
LOG = logging.getLogger("udirna-mqtt")


def read_snapshot(opener, request):
    with opener.open(request, timeout=4) as response:
        return json.load(response)


def measurements(snapshot):
    """Only accepted samples from the current profile can be published."""
    interval = snapshot["settings"].get("interval_s", 5)
    sensors = snapshot["sensors"]
    values = {}
    for role in ROLES:
        probe = sensors[role]
        age = probe["sample_age_s"]
        value = probe["value_c"]
        values[role] = (value if probe["quality"] == "valid" and age is not None
                        and 0 <= age <= max(15, 2 * interval) and value is not None
                        and math.isfinite(value) else None)
    cpu = snapshot["health"].get("cpu_temperature_c")
    values["cpu"] = cpu if cpu is not None and math.isfinite(cpu) else None
    return values


def discovery(root, device_id, profile, role, language="cs"):
    english = language == "en"
    profile_name = (ENGLISH_PROFILES if english else PROFILES)[profile]
    names = ENGLISH_ROLES if english else ROLES
    state_topic = f"{root}/{profile}/state"
    return {
        "name": names.get(role, "Processor" if english else "Procesor"),
        "unique_id": f"{device_id}_{profile}_{role}",
        "device": {"identifiers": [f"{device_id}_{profile}"],
                   "name": ("Thermometer" if english else "Teploměr") + f" · {profile_name}"},
        "device_class": "temperature",
        "unit_of_measurement": "°C",
        "state_class": "measurement",
        "suggested_display_precision": 1,
        "state_topic": state_topic,
        "value_template": "{{ value_json." + role + " }}",
        "availability_mode": "all",
        "availability": [
            {"topic": f"{root}/availability"},
            {"topic": state_topic, "value_template":
                "{{ 'online' if value_json." + role + " is number else 'offline' }}"},
        ],
        "expire_after": 45,
        **({"entity_category": "diagnostic"} if role == "cpu" else {}),
    }


def publish_state(client, root, profile=None, values=None):
    unavailable = dict.fromkeys((*ROLES, "cpu"))
    for name in PROFILES:
        payload = values if name == profile else unavailable
        client.publish(f"{root}/{name}/state", json.dumps(payload, allow_nan=False), qos=1)


def run(settings, runtime):
    device_id = settings["device_id"]
    language = settings.get("language", "cs")
    if language not in ("cs", "en"):
        raise ValueError("MQTT label language must be cs or en")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,39}", device_id):
        raise ValueError("Invalid MQTT device identifier")
    root = f"udirna/{device_id}"
    request = Request(f"http://127.0.0.1:{int(runtime.get('core_port', 8765))}/api/v1/status",
                      headers={"Authorization": "Bearer " + runtime["token"]})
    opener = build_opener(ProxyHandler({}))
    stop, connected, rediscover = threading.Event(), threading.Event(), threading.Event()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=device_id,
                         protocol=mqtt.MQTTv311, clean_session=True)
    client.reconnect_delay_set(min_delay=2, max_delay=60)
    client.max_queued_messages_set(32)
    client.max_inflight_messages_set(8)
    if settings.get("username"):
        client.username_pw_set(settings["username"], settings.get("password"))
    if settings.get("tls", True):
        client.tls_set_context(ssl.create_default_context(cafile=settings.get("ca_file")))
    client.will_set(f"{root}/availability", "offline", qos=1, retain=True)

    def announce(_client, _userdata, _flags, reason, _props):
        if reason.is_failure:
            LOG.warning("Broker refused the connection (%s)", reason)
            return
        client.subscribe("homeassistant/status", qos=1)
        rediscover.set()
        connected.set()

    def disconnected(_client, _userdata, _flags, _reason, _props):
        connected.clear()

    def ha_status(_client, _userdata, message):
        if message.payload == b"online":
            rediscover.set()

    client.on_connect = announce
    client.on_disconnect = disconnected
    client.on_message = ha_status
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    client.connect_async(settings["broker"], int(settings.get("port", 8883)), keepalive=20)
    client.loop_start()
    last_cycle = None
    last_progress = 0.0
    try:
        while not stop.is_set():
            if connected.is_set():
                if rediscover.is_set():
                    rediscover.clear()
                    for name in PROFILES:
                        for role in (*ROLES, "cpu"):
                            config = discovery(root, device_id, name, role, language)
                            client.publish(f"homeassistant/sensor/{config['unique_id']}/config",
                                           json.dumps(config, ensure_ascii=False), qos=1, retain=True)
                profile = None
                values = None
                try:
                    snapshot = read_snapshot(opener, request)
                    cycle = (snapshot["boot_id"], snapshot["snapshot_seq"])
                    now = time.monotonic()
                    if cycle != last_cycle:
                        last_cycle, last_progress = cycle, now
                    if snapshot["profile"] in PROFILES and now - last_progress <= 20:
                        values = measurements(snapshot)
                        profile = snapshot["profile"]
                except (OSError, ValueError, KeyError, TypeError):
                    LOG.warning("Local measurement snapshot unavailable")
                if connected.is_set():
                    if profile is not None:
                        publish_state(client, root, profile, values)
                        client.publish(f"{root}/availability", "online", qos=1, retain=True)
                    else:
                        client.publish(f"{root}/availability", "offline", qos=1, retain=True)
            stop.wait(5)
    finally:
        try:
            if connected.is_set():
                notice = client.publish(f"{root}/availability", "offline", qos=1, retain=True)
                notice.wait_for_publish(timeout=2)
        finally:
            client.disconnect()
            client.loop_stop()


if __name__ == "__main__":
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        run(json.loads(Path(sys.argv[1]).read_text()), json.loads(Path(sys.argv[2]).read_text()))
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        LOG.error("Bridge configuration or local service environment is invalid")
        sys.exit(1)
