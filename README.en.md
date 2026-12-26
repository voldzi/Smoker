# Smoker · A Raspberry Pi thermometer for smokers and saunas

**Two probes, live temperatures and a local session log.** The Pi keeps measuring and recording when the internet drops out. All you need to use it is a browser on the same network.

[Česky](README.md) · [Install on a Pi](docs/INSTALL_PI.en.md) · [Settings and help](docs/USE_PI.en.md) · [MIT license](LICENSE)

**[Version 0.3.2](https://github.com/voldzi/Smoker/releases/tag/v0.3.2)** · [Upgrade from 0.3.1](docs/INSTALL_PI.en.md#upgrade)

History now shows the end of a session even when the event was logged just after the timer stopped. The fix also applies to past batches. Saved readings, probe assignments and pairing stay intact.

![Simulator showing an active Pastrami batch, both probe readings, sample ages, fuel controls and temperature limits.](docs/images/monitor.en.png)

*The web interface running in the simulator. The demo deliberately flags the wall clock as unverified. Session duration is measured separately.*

## Where to start

| Goal | Guide |
| --- | --- |
| Try a batch without a Pi | [Run the demo](#run-the-demo) |
| Connect two DS18B20 probes | [Wiring, 1-Wire and installation](docs/INSTALL_PI.en.md) |
| Assign probes, set limits or switch to Sauna | [Controls and profiles](docs/USE_PI.en.md) |
| Use an existing VPN, weather or Home Assistant | [Optional features and maintenance](docs/USE_PI.en.md) |
| Build a client | [Application API](ios/openapi.mobile.json) · [Internal API](openapi.json) |

## Run the demo

On macOS or Linux, install Git, Python **3.11–3.14** and the `venv` module. Run these commands in the same terminal. The demo listens only on your computer.

```sh
git clone --depth 1 --branch v0.3.2 https://github.com/voldzi/Smoker.git Smoker-0.3.2 &&
cd Smoker-0.3.2 &&
python3 -m venv .venv &&
.venv/bin/python -m pip install -r requirements.lock &&
PYTHONPATH=src .venv/bin/python -m simulator.run --speed 30
```

1. Open the [local demo](http://127.0.0.1:8080/). Use the service password generated in the terminal for this run.
2. In **Overview**, name the batch and start the session. Ten real seconds represent five minutes in the demo.
3. Choose **I added fuel**. Wait for a few readings, end the session and select the batch in **History**. Look for both temperature curves and the recorded event. You can download the data as CSV or JSON.

Press `Ctrl+C` to stop. To keep test history between runs, append `--directory "$HOME/.smoker-demo"` to the simulator command. The default storage is temporary.

## Build your own

Start with Raspberry Pi OS Lite 64-bit, two three-wire DS18B20 probes, a suitable power supply and a local network. The [installation guide](docs/INSTALL_PI.en.md) covers wiring the shared bus and pull-up resistor, mapping the probes, creating certificates, signing in and testing after a reboot.

- **Smoker** records the batch name, optional weight, temperatures and interventions. The estimate for reaching the lower limit appears when enough usable data is available.
- **Sauna** monitors two locations. Each session retains its profile. Finish the current session before switching.
- **History** leaves gaps where readings are missing. The Pi stores measurements and events in SQLite.

This is a monitoring tool. It cannot control a fire or heater. The example temperatures are illustrative and do not establish food safety. Keep electronics outside the hot area.

## Access and data

| Interface | Default address on a fresh install | Access |
| --- | --- | --- |
| Overview, history and service | `https://<Pi-IP>:8445/` | Verified Pi certificate and service password |
| Companion apps | `https://<Pi-IP>:8444` | Bonjour or manual address and separate app password |
| Internal API | `http://127.0.0.1:8765` | Pi loopback only, separate token |

The browser works on its own. Optional iPhone (iOS 18+) and Apple TV (tvOS 18+) clients use the same data. This repository includes the Pi service, web interface, tools, MQTT example and API specifications. The Apple client source code is outside this repository.

**Keep the ports private.** Use your VPN for remote access. Weather is off by default. Enabling it sends the selected coordinates to Open-Meteo. The optional MQTT bridge publishes data to the broker you configure. [Backups and data management](docs/USE_PI.en.md)

## Troubleshooting

| Symptom | First check |
| --- | --- |
| A probe is missing | Run `ls -d /sys/bus/w1/devices/28-*` on the Pi and compare both IDs with the service settings. |
| Cannot start a batch | Confirm the operating limits, check for a fresh chamber reading and verify that history is recording. |
| Discovery fails | Check the local network and enter the reserved IP with port 8444. Use the IP directly over a VPN. |
| Browser certificate warning | Verify the IP, clock, certificate validity and fingerprint using the [guide](docs/INSTALL_PI.en.md). |

## Development and testing

Use the environment from the demo. Chart tests require Node.js 20 or later. The final command creates a source archive and SHA-256 checksum in `dist/`.

```sh
.venv/bin/python -m pip install -r requirements-test.lock
.venv/bin/python -m pytest -q
node --test tests/history.test.mjs
.venv/bin/python deploy/lan/export_source.py
```

When [reporting an issue](https://github.com/voldzi/Smoker/issues), include the version, Pi model, reproduction steps and expected outcome. Keep passwords, tokens, private keys, configuration files and databases private.
