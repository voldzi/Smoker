# Smoker · A Raspberry Pi thermometer for smokers and saunas

**Two probes, live temperatures and a local session log.** The Pi keeps measuring and recording when the internet drops out. All you need to use it is a browser on the same network.

[Česky](README.md) · [Install on a Pi](docs/INSTALL_PI.en.md) · [Settings and help](docs/USE_PI.en.md) · [MIT license](LICENSE)

**Raspberry Pi 0.9.0** · [Release and download](https://github.com/voldzi/Smoker/releases/tag/v0.9.0) · [Upgrade from 0.4.0](docs/INSTALL_PI.en.md#upgrade) · [Screenshots on VCode](https://vcode.zeleznalady.cz/en/apps/udirna/)

When should you check the fire? As the chamber cools, the Pi estimates the time to the lower limit, accounts for the walk to the smoker and learns how long the chamber takes to respond to wood additions. It leaves the estimate blank when there is too little evidence.

![Two live readings and controls for recording a refuel, an open door or a fuel check.](docs/images/monitor.en.png)

*Smoker 0.9.0 web interface with simulated measurements. The operator logs each action.*

## New in 0.9.0

- **Before a session**, save your equipment settings and up to eight phases. The Pi prompts you based on elapsed time or the temperature range. You decide when to advance.
- **During a session**, record adding fuel, opening the door or checking that there is enough fuel. Add the amount of wood and correct the event time in the journal.
- **Afterwards**, open **Expert** in History. Compare two batches, see how much time the chamber spent in range and mark results you would like to repeat.

![Two temperature traces aligned five minutes before and fifteen minutes after a fuel addition.](docs/images/expert.en.png)

*The solid line shows the selected batch. The dashed line shows the reference. The orange line marks the refuel. [Read the analysis and plan your next batch](docs/USE_PI.en.md#analysis).*

## Where to start

| Goal | Guide |
| --- | --- |
| Try a batch without a Pi | [Run the demo](#run-the-demo) |
| Connect two DS18B20 probes | [Wiring, 1-Wire and installation](docs/INSTALL_PI.en.md) |
| Assign probes, set limits or switch to Sauna | [Controls and profiles](docs/USE_PI.en.md) |
| Use an existing VPN, weather or Home Assistant | [Optional features and maintenance](docs/USE_PI.en.md) |
| Build a client | [Application API](ios/openapi.mobile.json) · [Internal API](openapi.json) |

## Run the demo

From the extracted folder containing this README, run these commands in one terminal on macOS or Linux. Use Python **3.11 to 3.14** with `venv`. The demo listens only on this computer.

```sh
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

The browser works on its own. The upcoming **Udírna 1.9.0 for iPhone and iPad (iOS and iPadOS 18+)** and **Udírna 1.9.0 for Apple TV (tvOS 18+)** read the same data from the Pi. This repository includes the Pi service, web interface, tools, an MQTT example and the API specifications. The companion apps are separate and their source code is outside this repository.

The Pi requires no account or AI key. If you enable an assistant in the iPhone or iPad app, review the data and destination before sending each question. [Wi-Fi setup and private QR code](docs/INSTALL_PI.en.md#wi-fi)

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
