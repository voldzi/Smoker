# Install Udírna on a Raspberry Pi

[Česky](INSTALL_PI.cs.md) · [Overview](../README.en.md)

This guide sets up a standalone device on a local network. Use 64-bit Raspberry Pi OS Lite with Python 3.11–3.14. A 32-bit installation needs packages compatible with its OS and Python version. Internet access is useful to download dependencies and set the clock during initial setup. Afterward the Pi measures and stores its history locally.

## 1. Wire the probes

Disconnect power before wiring. Two three-wire DS18B20 probes can share one 1-Wire bus. Follow the probe maker's pin identification, as wire colors vary.

| Probe lead | Raspberry Pi |
| --- | --- |
| VDD | 3.3 V, physical pin 1 |
| GND | Ground, physical pin 6 |
| DQ | GPIO4, physical pin 7 |
| Resistor | One 4.7 kΩ pull-up between DQ and 3.3 V for the shared bus |

Run `sudo raspi-config`, enable **Interface Options → 1-Wire**, and reboot the Pi. List the actual probe IDs.

```sh
ls -d /sys/bus/w1/devices/28-*
```

Wait until you see two distinct IDs beginning with `28-`. If one is missing, turn off the power before checking the shared ground, data wire and pull-up resistor. Use two different IDs during setup. If you are unsure which probe is which, warm one by hand after setup and identify it in the service web interface by its live reading. Check the supplier's temperature ratings for the probe cables and fittings and place the electronics outside the hot area.

## 2. Prepare networking and dependencies

Connect the Pi to your existing Wi-Fi or Ethernet and reserve its private IPv4 address in your router. Connect the iPhone or Apple TV to the same network. Bonjour discovery requires local multicast to reach both devices.

```sh
ip -br -4 address
ip -4 route
python3 --version
sudo apt update
sudo apt install git python3-venv openssl avahi-daemon
timedatectl status
```

Check the system date and time before generating certificates. This installation uses the system clock and systemd-timesyncd's synchronization marker. If the clock is unverified after boot, temperature readings and elapsed time are still recorded. The history indicates that the calendar time is unverified.

## 3. Create a fresh installation

Download the source on the Pi. If you already have a checkout, open its root directory.

```sh
git clone https://github.com/voldzi/Smoker.git
cd Smoker
```

Create a dedicated environment and a service account.

```sh
getent passwd udirna >/dev/null || sudo useradd --system --user-group --no-create-home --shell /usr/sbin/nologin udirna
sudo install -d -m 0755 /opt/udirna
sudo python3 -m venv /opt/udirna/venv
sudo /opt/udirna/venv/bin/python -m pip install -r requirements.lock
sudo /opt/udirna/venv/bin/python -m pip install --no-deps .
```

Replace the example IP, subnet, and probe IDs. The name is shown to apps during discovery. The optional time zone uses an IANA name. The setup command refuses to overwrite an existing `/etc/udirna`.

```sh
sudo /opt/udirna/venv/bin/python -m udirna.setup_lan init \
  --ip 192.168.50.20 --network 192.168.50.0/24 \
  --chamber 28-000000000001 --ambient 28-000000000002 \
  --name "Patio smoker" --timezone Europe/London

sudo chgrp udirna /etc/udirna /etc/udirna/runtime.json /etc/udirna/app.cert.pem \
  /etc/udirna/app.key.pem /etc/udirna/web.cert.pem /etc/udirna/web.key.pem
sudo chmod 0750 /etc/udirna
sudo chmod 0640 /etc/udirna/runtime.json /etc/udirna/app.cert.pem /etc/udirna/app.key.pem \
  /etc/udirna/web.cert.pem /etc/udirna/web.key.pem

sudo install -m 0644 deploy/lan/udirna.service /etc/systemd/system/udirna.service
sudo systemctl daemon-reload
sudo systemctl enable --now udirna.service
sudo install -m 0644 /etc/udirna/udirna.service.xml /etc/avahi/services/udirna.service
sudo systemctl enable --now avahi-daemon.service
systemctl is-active udirna.service avahi-daemon.service
```

If the service fails, check `sudo journalctl -u udirna.service -n 40`. The installation uses its own files in `/etc/udirna`, `/opt/udirna`, and `/var/lib/udirna`. Your network continues to assign the Pi's address.

## 4. Sign in and verify the probes

In a private terminal, display the address and the two distinct passwords.

```sh
sudo /opt/udirna/venv/bin/python -m udirna.setup_lan credentials
```

- **iPhone and Apple TV.** Select the Pi found over Bonjour or enter its IP and port 8444. Use the app password. The app verifies the Pi's identity when pairing and saves it for later. On iPhone, allow Udírna to access the local network if asked.
- **Safari and other browsers.** Open `https://<Pi-IP>:8445/` and use the service password. The browser needs to trust the public root certificate for this installation. Obtain only `/etc/udirna/web-ca.crt` over a trusted local connection such as previously verified SSH. Compare its fingerprint with `sudo openssl x509 -in /etc/udirna/web-ca.crt -noout -fingerprint -sha256` before installing it. On iPhone, enable full trust in **Settings → General → About → Certificate Trust Settings** after installing the certificate. [Apple's instructions](https://support.apple.com/en-us/102390)
- **First batch.** Check both live readings, confirm probe roles, and review your operating limits in Service. Select the Smoker profile, start a test batch, log a fuel addition, finish, and open History. The setup temperatures are example equipment limits for you to review.

The web certificate is valid for 397 days after creation. If the app certificate or Pi address changes, pair the app again if needed. Keep a private backup of the configuration and the database so you can restore the same identity and history. See [customization and maintenance](USE_PI.en.md).

[Raspberry Pi OS and Python documentation](https://www.raspberrypi.com/documentation/computers/os.html)

## 5. Verify standalone operation

Finish the test batch and check **History** for the fuel event. When no session is active, run `sudo systemctl reboot`. After reconnecting, check `systemctl is-active udirna.service avahi-daemon.service`, both fresh readings and the previous history. You can also disconnect the router’s internet uplink while keeping the local network running.

If the web interface is unavailable after a restart, compare `ip -br -4 address` with the installation address. If you see a certificate warning, check the IP, clock and certificate fingerprint before entering the service password.
